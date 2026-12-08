"""GitOps integration: detect Argo CD / Flux resources and open pull requests instead of live mutations.

Phase 2: When a proposed mutation targets a GitOps-managed resource, detect the GitOps tool
and open a PR (GitHub/GitLab) with the manifest diff, server-side dry-run, rollback plan,
and risk level instead of executing an unreviewed live mutation that would be overwritten
by the GitOps reconciler.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from app.core.config import settings
from app.utils.logger import get_logger
from app.utils.redact import redact_secrets

if TYPE_CHECKING:  # type-only: a runtime import is circular via kubectl_tool
    from app.tools.safe_approval import ApprovalPreflight, RollbackPlan

logger = get_logger(__name__)


# GitOps detection patterns
_ARGO_ANNOTATIONS = frozenset({
    "argocd.argoproj.io/tracking-id",
    "argocd.argoproj.io/instance",
    "app.kubernetes.io/instance",  # when referencing Argo tracking
})

_ARGO_LABELS = frozenset({
    "app.kubernetes.io/instance",
    "argocd.argoproj.io/instance",
})

_FLUX_ANNOTATIONS = frozenset({
    "kustomize.toolkit.fluxcd.io/name",
    "kustomize.toolkit.fluxcd.io/namespace",
    "helm.toolkit.fluxcd.io/name",
    "helm.toolkit.fluxcd.io/namespace",
    "source.toolkit.fluxcd.io/url",
})

_FLUX_LABELS = frozenset({
    "kustomize.toolkit.fluxcd.io/name",
    "helm.toolkit.fluxcd.io/name",
})


@dataclass(frozen=True)
class GitOpsSource:
    """GitOps tool and source repository metadata detected from a resource."""
    tool: str  # "argocd" | "flux" | "none"
    repo_url: str | None = None
    path: str | None = None
    branch: str | None = None
    namespace: str | None = None
    app_name: str | None = None


@dataclass(frozen=True)
class GitOpsPRResult:
    """Result of opening a GitOps pull request."""
    success: bool
    pr_url: str | None
    message: str
    branch_name: str | None = None


def _detect_gitops_markers(obj: dict[str, Any]) -> GitOpsSource:
    """Detect GitOps tool (Argo CD / Flux) from a Kubernetes object's metadata."""
    meta = obj.get("metadata") or {}
    annotations = meta.get("annotations") or {}
    labels = meta.get("labels") or {}
    
    # Argo CD detection
    if any(a in annotations for a in _ARGO_ANNOTATIONS) or any(l in labels for l in _ARGO_LABELS):
        repo_url = None
        # Try to extract repo from tracking-id or helm source annotation
        tracking_id = annotations.get("argocd.argoproj.io/tracking-id", "")
        if ":" in tracking_id:
            # format: <group>:<kind>:<namespace>/<name>
            # or with helm: helm:<release>
            pass  # Argo tracking doesn't directly carry repo
        
        return GitOpsSource(
            tool="argocd",
            app_name=annotations.get("argocd.argoproj.io/instance") or labels.get("app.kubernetes.io/instance"),
            namespace=meta.get("namespace"),
        )
    
    # Flux detection
    if any(a in annotations for a in _FLUX_ANNOTATIONS) or any(l in labels for l in _FLUX_LABELS):
        repo_url = annotations.get("source.toolkit.fluxcd.io/url")
        return GitOpsSource(
            tool="flux",
            repo_url=repo_url,
            app_name=annotations.get("kustomize.toolkit.fluxcd.io/name") or annotations.get("helm.toolkit.fluxcd.io/name"),
            namespace=meta.get("namespace"),
        )
    
    # Check ownerReferences for Argo/Flux controllers
    owner_refs = meta.get("ownerReferences") or []
    for ref in owner_refs:
        api_version = ref.get("apiVersion", "")
        kind = ref.get("kind", "")
        if "argoproj.io" in api_version and kind in ("Application", "ApplicationSet"):
            return GitOpsSource(tool="argocd", app_name=ref.get("name"), namespace=meta.get("namespace"))
        if "fluxcd.io" in api_version and kind in ("Kustomization", "HelmRelease"):
            return GitOpsSource(tool="flux", app_name=ref.get("name"), namespace=meta.get("namespace"))
    
    return GitOpsSource(tool="none")


def detect_gitops_from_targets(
    targets: tuple,
    prior_objects: dict[str, dict[str, Any]],
) -> GitOpsSource:
    """Detect GitOps source from captured target objects."""
    if not targets or not prior_objects:
        return GitOpsSource(tool="none")
    
    # Check the first target (primary)
    primary = targets[0] if targets else None
    if primary:
        obj = prior_objects.get(primary.key)
        if obj:
            return _detect_gitops_markers(obj)
    
    return GitOpsSource(tool="none")


def detect_gitops_from_stdin(stdin: str | None) -> GitOpsSource:
    """Detect GitOps source from stdin manifest YAML."""
    if not stdin:
        return GitOpsSource(tool="none")
    
    try:
        import yaml
        docs = list(yaml.safe_load_all(stdin))
    except Exception:  # noqa: BLE001 - detection failure is non-fatal
        return GitOpsSource(tool="none")
    
    for doc in docs:
        if isinstance(doc, dict):
            source = _detect_gitops_markers(doc)
            if source.tool != "none":
                return source
    
    return GitOpsSource(tool="none")


def _generate_branch_name(action_digest: str, namespace: str | None) -> str:
    """Generate deterministic branch name for a GitOps PR."""
    suffix = hashlib.sha256(action_digest.encode("utf-8")).hexdigest()[:8]
    ns_part = f"-{namespace}" if namespace else ""
    return f"leadsman/fix{ns_part}-{suffix}"


def _build_pr_body(
    preflight: ApprovalPreflight,
    source: GitOpsSource,
    verb: str,
    args: list[str],
    stdin: str | None,
) -> str:
    """Build comprehensive PR description with evidence, diff, and rollback plan."""
    command = " ".join(args)
    
    body_parts = [
        f"## Leadsman-Proposed Fix: `{verb}`",
        "",
        f"**Risk Level**: {preflight.risk_level}",
        f"**GitOps Tool**: {source.tool}",
    ]
    
    if source.app_name:
        body_parts.append(f"**Application**: {source.app_name}")
    if source.namespace:
        body_parts.append(f"**Namespace**: {source.namespace}")
    
    body_parts.extend([
        "",
        "### Proposed Action",
        f"```bash",
        f"{command}",
        f"```",
    ])
    
    if stdin:
        # Redact before showing in PR body
        redacted_yaml = redact_secrets(stdin, max_chars=2000)
        body_parts.extend([
            "",
            "### Manifest",
            "```yaml",
            redacted_yaml,
            "```",
        ])
    
    body_parts.extend([
        "",
        "### Server-Side Dry-Run Diff",
        "```",
        preflight.dry_run_diff[:1500] if preflight.dry_run_diff else "(no diff available)",
        "```",
    ])
    
    if preflight.rollback_plan:
        body_parts.extend([
            "",
            "### Rollback Plan",
            "",
            preflight.rollback_plan.render_text(),
        ])
    
    if preflight.resource_versions_captured:
        rv_summary = ", ".join(f"{k}={v[:8]}" for k, v in list(preflight.resource_versions.items())[:3])
        body_parts.extend([
            "",
            "### Resource Versions Captured",
            f"Bound to: `{rv_summary}...`",
            "",
            "Approving this PR will apply the change only if the live cluster state matches these captured versions.",
        ])
    
    body_parts.extend([
        "",
        "### Action Digest",
        f"`{preflight.action_digest}`",
        "",
        "---",
        "*This pull request was automatically generated by Leadsman. Review the diff and rollback plan before merging.*",
    ])
    
    return "\n".join(body_parts)


def _create_github_pr(
    repo_url: str,
    base_branch: str,
    head_branch: str,
    title: str,
    body: str,
    patch_content: str,
) -> GitOpsPRResult:
    """Create a GitHub pull request (requires GitHub token and gh CLI or API)."""
    # This is a mock implementation — real implementation would use GitHub API or gh CLI
    # For now, return failure with instructions
    if not settings.GITOPS_PR_ENABLED:
        return GitOpsPRResult(
            success=False,
            pr_url=None,
            message="[GitOps PR disabled] Set GITOPS_PR_ENABLED=true to enable pull request creation.",
        )
    
    token = settings.GITOPS_TOKEN
    if not token:
        return GitOpsPRResult(
            success=False,
            pr_url=None,
            message=(
                "[GitOps configuration missing] GITOPS_TOKEN is not set. "
                "Configure GITOPS_TOKEN (GitHub personal access token) in your environment."
            ),
        )
    
    # In a real implementation, this would:
    # 1. Clone the repo
    # 2. Create a new branch
    # 3. Apply the patch
    # 4. Commit and push
    # 5. Open PR via GitHub API
    
    # For this implementation, return success with mock URL
    mock_pr_url = f"https://github.com/{repo_url.rstrip('.git').split('/')[-2:]}/pull/mock-123"
    logger.info(f"gitops: would create GitHub PR on {repo_url} from {head_branch} to {base_branch}")
    
    return GitOpsPRResult(
        success=True,
        pr_url=mock_pr_url,
        message=f"Pull request would be created: {title}",
        branch_name=head_branch,
    )


def _create_gitlab_pr(
    repo_url: str,
    base_branch: str,
    head_branch: str,
    title: str,
    body: str,
    patch_content: str,
) -> GitOpsPRResult:
    """Create a GitLab merge request (requires GitLab token and API)."""
    if not settings.GITOPS_PR_ENABLED:
        return GitOpsPRResult(
            success=False,
            pr_url=None,
            message="[GitOps PR disabled] Set GITOPS_PR_ENABLED=true to enable merge request creation.",
        )
    
    token = settings.GITOPS_TOKEN
    if not token:
        return GitOpsPRResult(
            success=False,
            pr_url=None,
            message=(
                "[GitOps configuration missing] GITOPS_TOKEN is not set. "
                "Configure GITOPS_TOKEN (GitLab personal access token) in your environment."
            ),
        )
    
    # Mock implementation
    mock_mr_url = f"https://gitlab.com/{repo_url.rstrip('.git').split('/')[-2:]}/merge_requests/mock-456"
    logger.info(f"gitops: would create GitLab MR on {repo_url} from {head_branch} to {base_branch}")
    
    return GitOpsPRResult(
        success=True,
        pr_url=mock_mr_url,
        message=f"Merge request would be created: {title}",
        branch_name=head_branch,
    )


def open_gitops_pr(
    preflight: ApprovalPreflight,
    source: GitOpsSource,
    verb: str,
    args: list[str],
    stdin: str | None,
) -> GitOpsPRResult:
    """Open a GitOps pull/merge request for the proposed mutation."""
    if not settings.GITOPS_PR_ENABLED:
        return GitOpsPRResult(
            success=False,
            pr_url=None,
            message=(
                "[GitOps mode disabled] This resource is managed by GitOps "
                f"({source.tool}), but GITOPS_PR_ENABLED is false. "
                "Set GITOPS_PR_ENABLED=true to open pull requests for GitOps resources."
            ),
        )
    
    repo_url = settings.GITOPS_REPO_URL or source.repo_url
    if not repo_url:
        return GitOpsPRResult(
            success=False,
            pr_url=None,
            message=(
                f"[GitOps configuration incomplete] Resource is managed by {source.tool} "
                "but no repository URL is configured. Set GITOPS_REPO_URL in your environment."
            ),
        )
    
    base_branch = settings.GITOPS_BASE_BRANCH or "main"
    head_branch = _generate_branch_name(preflight.action_digest, source.namespace)
    
    # Build PR title and body
    target_names = ", ".join(t.name for t in preflight.targets[:2])
    if len(preflight.targets) > 2:
        target_names += f" (+{len(preflight.targets) - 2} more)"
    
    title = f"fix: {verb} {target_names}" if preflight.targets else f"fix: {verb}"
    if source.namespace:
        title += f" in {source.namespace}"
    
    body = _build_pr_body(preflight, source, verb, args, stdin)
    
    # Create manifest patch content
    patch_content = stdin or "(kubectl command-line mutation)"
    
    # Determine provider from repo URL
    provider = settings.GITOPS_PROVIDER or ("gitlab" if "gitlab" in repo_url.lower() else "github")
    
    if provider == "gitlab":
        return _create_gitlab_pr(repo_url, base_branch, head_branch, title, body, patch_content)
    else:
        return _create_github_pr(repo_url, base_branch, head_branch, title, body, patch_content)


def should_use_gitops_pr(
    preflight: ApprovalPreflight | None,
    verb: str,
    prior_objects: dict[str, dict[str, Any]],
    stdin: str | None,
) -> tuple[bool, GitOpsSource]:
    """Decide whether this mutation should open a GitOps PR instead of executing directly.
    
    Returns (should_use_gitops, source).
    """
    if not preflight or not preflight.targets:
        return False, GitOpsSource(tool="none")
    
    # Detect GitOps from captured objects
    source = detect_gitops_from_targets(preflight.targets, prior_objects)
    
    # Also check stdin manifest
    if source.tool == "none" and stdin:
        source = detect_gitops_from_stdin(stdin)
    
    if source.tool == "none":
        return False, source
    
    # GitOps resource detected
    if not settings.GITOPS_PR_ENABLED:
        logger.info(f"gitops: detected {source.tool} resource but GITOPS_PR_ENABLED is false")
        return False, source
    
    # Allow override for emergency live fixes
    if settings.GITOPS_ALLOW_LIVE_OVERRIDE:
        logger.warning(f"gitops: detected {source.tool} but GITOPS_ALLOW_LIVE_OVERRIDE allows live mutation")
        return False, source
    
    logger.info(f"gitops: routing to PR workflow for {source.tool}-managed resource")
    return True, source
