"""Safe approval preflight, cryptographic action+resourceVersion binding, and recovery verification.

Phase 1 safety guarantees for human-in-the-loop (HITL) cluster mutations:
1. Pre-approval inspection: compute a server-side dry-run diff, risk level, and concrete
   rollback plan, plus snapshot each target object's live ``metadata.resourceVersion``.
2. Exact binding on resume: bind the approval to both the exact action digest (command argv,
   stdin YAML, cluster context) and the captured ``resourceVersion`` map. Reject execution
   if the action changes, if the resume payload drops/mismatches the binding, or if the
   target's live ``resourceVersion`` changed between approval request and execution.
3. Post-execution recovery verification: poll the target workload via ``app.autonomy.verify``
   or confirm deletion so the operator and agent observe actual cluster recovery.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any

import yaml

from app.agent import refusal as turn_refusal
from app.autonomy.verify import _JUDGED_KINDS, Target, _healthy, _restarts
from app.core.config import settings
from app.tools.aci.mutating import (
    DECLARATIVE_REVERT,
    IRREVERSIBLE,
    VERSIONED_WORKLOAD,
    classify_rollback,
    fold_kind,
)
from app.utils.logger import get_logger
from app.utils.redact import redact_secrets

logger = get_logger(__name__)

_DIFF_MAX_CHARS = 3000
_ABSENT_RV = "<absent>"

_VALUE_FLAGS = frozenset({
    "-n", "--namespace", "-o", "--output", "--context", "--cluster", "--user", "--kubeconfig",
    "--server", "-s", "--token", "--as", "--as-group", "--as-uid", "--request-timeout",
    "--cache-dir", "-l", "--selector", "--field-selector", "--certificate-authority",
    "--client-certificate", "--client-key", "--tls-server-name", "--username", "--password",
    "-f", "--filename", "--log-flush-frequency", "--v", "--profile", "--profile-output",
    "--chunk-size", "-v", "--vmodule", "--kuberc", "--proxy-url", "--as-user-extra",
    "-p", "--patch", "--patch-file", "--type", "--replicas", "--to-revision",
    "--field-manager", "--grace-period", "--timeout", "--cascade", "-c", "--container",
    "--dry-run",
})
_SUBCOMMAND_VERBS = frozenset({"rollout", "set", "certificate", "auth", "config"})
_NODE_VERBS = frozenset({"cordon", "uncordon", "drain", "taint"})
_YAML_DIFF_VERBS = frozenset({"patch", "scale", "set", "label", "annotate", "create", "apply", "replace"})
_DRY_RUN_VERBS = frozenset({
    "apply", "create", "delete", "patch", "replace", "scale", "annotate", "label",
    "set", "expose", "run", "autoscale", "drain", "cordon", "uncordon", "taint", "rollout",
})
_STRIP_DIFF_META = frozenset({
    "managedFields", "generation", "creationTimestamp", "uid", "selfLink",
})
_SERVER_REJECTION_MARKERS = (
    "is invalid", "(Invalid)", "(BadRequest)", "failed to create typed patch",
    "cannot unmarshal", "unrecognized type", "Forbidden", "(Forbidden)", "denied the request",
)


@dataclass(frozen=True)
class TargetRef:
    """Normalized Kubernetes object reference targeted by a mutating command."""

    kind: str
    name: str
    namespace: str | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}/{self.namespace or '_'}/{self.name}"

    def get_argv(self, output_format: str = "json") -> list[str]:
        argv = ["kubectl", "get", self.kind, self.name]
        if self.namespace:
            argv.extend(["-n", self.namespace])
        argv.extend(["-o", output_format])
        return argv


@dataclass(frozen=True)
class RollbackPlan:
    """Structured rollback guidance presented to the approver."""

    rollback_class: str
    summary: str
    commands: tuple[str, ...] = ()
    reversible: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "rollback_class": self.rollback_class,
            "summary": self.summary,
            "commands": list(self.commands),
            "reversible": self.reversible,
        }

    def render_text(self) -> str:
        lines = [f"[{self.rollback_class}] {self.summary}"]
        for cmd in self.commands:
            lines.append(f"  - `{cmd}`")
        return "\n".join(lines)


@dataclass(frozen=True)
class ApprovalPreflight:
    """Pre-approval inspection + exact binding metadata for one HITL gate."""

    action_digest: str
    risk_level: str
    dry_run_diff: str
    dry_run_ok: bool
    rollback_plan: RollbackPlan
    resource_versions: dict[str, str] = field(default_factory=dict)
    resource_versions_captured: bool = False
    targets: tuple[TargetRef, ...] = ()
    prior_objects: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class RecoveryResult:
    """Outcome of post-execution recovery verification."""

    status: str  # "recovered" | "not_recovered" | "unknown"
    summary: str
    target_key: str = ""
    uid_pinned: str = ""


def _extract_namespace_arg(args: list[str]) -> str | None:
    for i, tok in enumerate(args):
        if tok in ("-n", "--namespace") and i + 1 < len(args):
            return args[i + 1]
        if tok.startswith("--namespace="):
            return tok.split("=", 1)[1] or None
        if tok.startswith("-n=") and len(tok) > 3:
            return tok[3:]
        if tok.startswith("-n") and not tok.startswith("--") and len(tok) > 2:
            return tok[2:]
    return None


def _positional_tokens(args: list[str]) -> list[str]:
    """Return positional operands after the kubectl verb (excluding flags and flag values)."""
    tokens = list(args[1:] if args and args[0] == "kubectl" else args)
    out: list[str] = []
    i = 0
    seen_verb = False
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            break
        if tok.startswith("-") and tok != "-":
            name, eq, _ = tok.partition("=")
            if not eq and name in _VALUE_FLAGS and i + 1 < len(tokens):
                i += 2
            else:
                i += 1
            continue
        if not seen_verb:
            seen_verb = True
            i += 1
            continue
        out.append(tok)
        i += 1
    return out


def extract_targets(verb: str, args: list[str], stdin: str | None = None) -> tuple[TargetRef, ...]:
    """Extract concrete Kubernetes target references from stdin YAML or kubectl args."""
    cli_ns = _extract_namespace_arg(args)
    seen: dict[str, TargetRef] = {}

    if stdin:
        try:
            docs = list(yaml.safe_load_all(stdin))
        except yaml.YAMLError:
            docs = []
        stack = [d for d in docs if isinstance(d, dict)]
        while stack:
            doc = stack.pop(0)
            items = doc.get("items")
            if isinstance(items, list):
                stack.extend(item for item in items if isinstance(item, dict))
                continue
            raw_kind = str(doc.get("kind") or "").strip()
            meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
            name = str(meta.get("name") or "").strip()
            ns = str(meta.get("namespace") or cli_ns or "").strip() or None
            if raw_kind and name:
                ref = TargetRef(kind=fold_kind(raw_kind), name=name, namespace=ns)
                seen.setdefault(ref.key, ref)
        if seen:
            return tuple(seen.values())

    positionals = _positional_tokens(args)
    if verb in _SUBCOMMAND_VERBS and positionals:
        positionals = positionals[1:]
    # Strip key=value or key- assignment tokens (set image, label, annotate, taint).
    operands = [
        tok for tok in positionals
        if not (("=" in tok or (tok.endswith("-") and len(tok) > 1)) and "/" not in tok)
    ]
    if not operands:
        return ()

    if verb in _NODE_VERBS:
        for tok in operands:
            kind, _, name = tok.partition("/")
            node_name = name if _ == "/" else kind
            if node_name:
                ref = TargetRef(kind="node", name=node_name, namespace=None)
                seen.setdefault(ref.key, ref)
        return tuple(seen.values())

    slashed = [o for o in operands if "/" in o]
    if slashed:
        for tok in slashed:
            raw_kind, _, name = tok.partition("/")
            if raw_kind and name:
                ref = TargetRef(kind=fold_kind(raw_kind), name=name, namespace=cli_ns)
                seen.setdefault(ref.key, ref)
        return tuple(seen.values())

    if len(operands) >= 2:
        kinds = [fold_kind(k) for k in operands[0].split(",") if k.strip()]
        names = [n for n in operands[1:] if n.strip()]
        for k in kinds:
            for n in names:
                ref = TargetRef(kind=k, name=n, namespace=cli_ns)
                seen.setdefault(ref.key, ref)
    return tuple(seen.values())


def compute_action_digest(args: list[str], stdin: str | None, context: str | None = None) -> str:
    """Compute a deterministic SHA-256 digest binding exact argv, stdin YAML, and cluster context."""
    cleaned: list[str] = []
    resolved_ctx = context or ""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--context" and i + 1 < len(args):
            if not resolved_ctx:
                resolved_ctx = args[i + 1]
            i += 2
            continue
        if tok.startswith("--context="):
            if not resolved_ctx:
                resolved_ctx = tok.split("=", 1)[1]
            i += 1
            continue
        cleaned.append(tok)
        i += 1
    body = json.dumps(
        {"args": cleaned, "stdin": stdin or "", "context": resolved_ctx},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def build_rollback_plan(
    verb: str,
    args: list[str],
    stdin: str | None,
    targets: tuple[TargetRef, ...],
    prior_objects: dict[str, dict[str, Any]] | None = None,
) -> RollbackPlan:
    """Build a human-readable rollback plan and commands for a proposed mutation."""
    cmd_str = " ".join(args)
    if verb == "delete" and targets:
        rb_class = classify_rollback(
            "kubectl delete " + ",".join(t.kind for t in targets)
        )
    elif verb == "create" and targets:
        rb_class = classify_rollback(
            "kubectl create " + ",".join(t.kind for t in targets)
        )
    else:
        rb_class = classify_rollback(cmd_str)

    prior = prior_objects or {}
    commands: list[str] = []

    if rb_class == IRREVERSIBLE:
        return RollbackPlan(
            rollback_class=IRREVERSIBLE,
            summary=(
                "No safe automatic rollback exists for this action. "
                "Verify backups or snapshots before approving."
            ),
            commands=(),
            reversible=False,
        )

    if rb_class == VERSIONED_WORKLOAD:
        if verb == "scale":
            for t in targets:
                obj = prior.get(t.key) or {}
                replicas = (obj.get("spec") or {}).get("replicas")
                ns_flag = f" -n {t.namespace}" if t.namespace else ""
                rep = replicas if replicas is not None else "<previous-replicas>"
                commands.append(f"kubectl scale {t.kind}/{t.name} --replicas={rep}{ns_flag}")
            summary = "Scale workload back to its pre-approval replica count."
        elif verb == "delete":
            summary = "Controller (ReplicaSet/StatefulSet/DaemonSet) will recreate the deleted pod."
        else:
            for t in targets:
                ns_flag = f" -n {t.namespace}" if t.namespace else ""
                commands.append(f"kubectl rollout undo {t.kind}/{t.name}{ns_flag}")
            summary = "Roll back workload to the previous revision via `kubectl rollout undo`."
        return RollbackPlan(
            rollback_class=VERSIONED_WORKLOAD,
            summary=summary,
            commands=tuple(commands),
            reversible=True,
        )

    # DECLARATIVE_REVERT
    if verb == "create":
        for t in targets:
            ns_flag = f" -n {t.namespace}" if t.namespace else ""
            commands.append(f"kubectl delete {t.kind}/{t.name}{ns_flag}")
        summary = "Delete the newly created resource(s) if recovery fails."
    else:
        for t in targets:
            ns_flag = f" -n {t.namespace}" if t.namespace else ""
            commands.append(f"kubectl apply -f <pre-state:{t.kind}/{t.name}>{ns_flag}")
        summary = "Re-apply the pre-change manifest captured in the flight recorder."
    return RollbackPlan(
        rollback_class=DECLARATIVE_REVERT,
        summary=summary,
        commands=tuple(commands),
        reversible=True,
    )


def _strip_noise_for_diff(obj: dict[str, Any]) -> str:
    clean = json.loads(json.dumps(obj))
    meta = clean.get("metadata")
    if isinstance(meta, dict):
        for k in _STRIP_DIFF_META:
            meta.pop(k, None)
    clean.pop("status", None)
    return yaml.safe_dump(clean, sort_keys=False, default_flow_style=False)


def _verb_index(args: list[str]) -> int:
    i = 1 if args and args[0] == "kubectl" else 0
    while i < len(args):
        tok = args[i]
        if not tok.startswith("-"):
            return i
        if "=" not in tok and tok in _VALUE_FLAGS:
            i += 2
        else:
            i += 1
    return len(args)


def _with_flag_after_verb(args: list[str], flag: str) -> list[str]:
    end = args.index("--") if "--" in args else len(args)
    kept = [a for a in args[:end] if not a.startswith("--dry-run")] + args[end:]
    verb_at = _verb_index(kept)
    return [*kept[: verb_at + 1], flag, *kept[verb_at + 1 :]]


def _has_output_flag(args: list[str]) -> bool:
    return any(
        a in ("-o", "--output") or a.startswith(("--output=", "-o="))
        or (a.startswith("-o") and not a.startswith("--") and len(a) > 2)
        for a in args
    )


def _run_kubectl_raw(
    argv: list[str],
    *,
    stdin: str | None = None,
    env: dict[str, str] | None = None,
    timeout: int | None = None,
) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            argv,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout or settings.KUBECTL_TIMEOUT_SECONDS,
            env=env,
            shell=False,
        )
    except Exception as exc:  # noqa: BLE001 - preflight failure is surfaced cleanly
        logger.warning("safe_approval: kubectl subprocess failed for %r: %s", argv[:3], exc)
        return None


def capture_target_versions(
    targets: tuple[TargetRef, ...],
    env: dict[str, str] | None,
) -> tuple[dict[str, str], dict[str, dict[str, Any]], bool]:
    """Fetch live ``metadata.resourceVersion`` for every target object.

    Returns ``(versions_by_key, objects_by_key, all_captured)``. Missing objects
    (``NotFound``) record ``"<absent>"`` so concurrent creation before approval
    is also detected and rejected.
    """
    if not targets:
        return {}, {}, False

    versions: dict[str, str] = {}
    objects: dict[str, dict[str, Any]] = {}
    all_captured = True

    for ref in targets:
        proc = _run_kubectl_raw(ref.get_argv("json"), env=env, timeout=5)
        if proc is None:
            all_captured = False
            continue
        if proc.returncode == 0 and proc.stdout:
            try:
                doc = json.loads(proc.stdout)
            except ValueError:
                all_captured = False
                continue
            if isinstance(doc, dict):
                meta = doc.get("metadata")
                rv = meta.get("resourceVersion") if isinstance(meta, dict) else None
                if rv is not None and str(rv):
                    versions[ref.key] = str(rv)
                    objects[ref.key] = doc
                    continue
            all_captured = False
        elif "(NotFound)" in (proc.stderr or ""):
            versions[ref.key] = _ABSENT_RV
        else:
            all_captured = False

    return versions, objects, all_captured and len(versions) == len(targets)


def compute_dry_run_diff(
    verb: str,
    args: list[str],
    stdin: str | None,
    env: dict[str, str] | None,
    targets: tuple[TargetRef, ...] = (),
    prior_objects: dict[str, dict[str, Any]] | None = None,
) -> tuple[bool, str]:
    """Compute a redacted server-side dry-run diff or preview for the HITL prompt."""
    if verb not in _DRY_RUN_VERBS:
        return True, f"(server-side dry-run not supported for `kubectl {verb}`)"

    if verb in ("apply", "replace") and stdin:
        verb_at = _verb_index(args)
        if verb_at < len(args):
            tail = [a for a in args[verb_at + 1 :] if a not in ("--server-side", "--force-conflicts")]
            diff_argv = [*args[:verb_at], "diff", *tail]
            diff_proc = _run_kubectl_raw(diff_argv, stdin=stdin, env=env)
            if diff_proc is not None:
                if diff_proc.returncode == 0:
                    return True, "(no change — live cluster already matches manifest)"
                if diff_proc.returncode == 1 and (diff_proc.stdout or "").strip():
                    return True, redact_secrets(diff_proc.stdout.strip(), max_chars=_DIFF_MAX_CHARS)

    dry_argv = _with_flag_after_verb(args, "--dry-run=server")
    want_yaml = verb in _YAML_DIFF_VERBS and not _has_output_flag(dry_argv)
    if want_yaml:
        dry_argv = [*dry_argv, "-o", "yaml"]

    proc = _run_kubectl_raw(dry_argv, stdin=stdin, env=env)
    if proc is None:
        return False, "(server-side dry-run could not execute)"

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0:
        err_text = stderr or stdout or f"kubectl exited {proc.returncode}"
        low = err_text.lower()
        if "unknown flag" in low or "unknown shorthand flag" in low:
            return True, f"(server-side dry-run unsupported for `kubectl {verb}`)"
        return False, redact_secrets(
            f"[server dry-run rejected (exit {proc.returncode})] {err_text}",
            max_chars=_DIFF_MAX_CHARS,
        )

    if want_yaml and stdout and prior_objects and len(targets) == 1:
        before_obj = prior_objects.get(targets[0].key)
        if before_obj is not None:
            try:
                after_obj = yaml.safe_load(stdout)
            except yaml.YAMLError:
                after_obj = None
            if isinstance(after_obj, dict) and after_obj.get("kind"):
                before_yaml = _strip_noise_for_diff(before_obj).splitlines()
                after_yaml = _strip_noise_for_diff(after_obj).splitlines()
                diff_lines = list(difflib.unified_diff(
                    before_yaml,
                    after_yaml,
                    fromfile=f"live/{targets[0].key}",
                    tofile=f"dry-run=server/{targets[0].key}",
                    lineterm="",
                ))
                diff_body = "\n".join(diff_lines) if diff_lines else "(no change)"
                return True, redact_secrets(diff_body, max_chars=_DIFF_MAX_CHARS)

    preview = stdout or "(server dry-run succeeded with no output)"
    return True, redact_secrets(preview, max_chars=_DIFF_MAX_CHARS)


def prepare_preflight(
    verb: str,
    args: list[str],
    stdin: str | None,
    env: dict[str, str] | None,
    *,
    risk_level: str,
    context: str | None = None,
    run_cluster_checks: bool | None = None,
) -> ApprovalPreflight:
    """Gather dry-run diff, risk level, rollback plan, and resourceVersion bindings."""
    targets = extract_targets(verb, args, stdin)
    action_digest = compute_action_digest(args, stdin, context=context)
    live_checks = settings.APPROVAL_PREFLIGHT_ENABLED if run_cluster_checks is None else run_cluster_checks

    if live_checks:
        rvs, prior_objects, captured = capture_target_versions(targets, env)
        dry_ok, dry_diff = compute_dry_run_diff(
            verb, args, stdin, env, targets=targets, prior_objects=prior_objects,
        )
    else:
        rvs, prior_objects, captured = {}, {}, False
        dry_ok, dry_diff = True, "(dry-run preflight disabled)"

    rollback = build_rollback_plan(verb, args, stdin, targets, prior_objects=prior_objects)
    return ApprovalPreflight(
        action_digest=action_digest,
        risk_level=risk_level,
        dry_run_diff=dry_diff,
        dry_run_ok=dry_ok,
        rollback_plan=rollback,
        resource_versions=rvs,
        resource_versions_captured=captured,
        targets=targets,
        prior_objects=prior_objects,
    )


def apply_preflight_to_prompt(prompt: dict[str, Any], preflight: ApprovalPreflight) -> dict[str, Any]:
    """Attach Phase 1 dry-run diff, rollback plan, and binding fields to an HITL prompt dict."""
    prompt["action_digest"] = preflight.action_digest
    prompt["dry_run_diff"] = preflight.dry_run_diff
    prompt["dry_run_ok"] = preflight.dry_run_ok
    prompt["rollback_plan"] = preflight.rollback_plan.as_dict()
    prompt["resource_versions"] = dict(preflight.resource_versions)
    prompt["resource_versions_captured"] = preflight.resource_versions_captured
    return prompt


def verify_approval_binding(
    prompt: dict[str, Any],
    resume_value: Any,
    args: list[str],
    stdin: str | None,
    env: dict[str, str] | None,
    *,
    context: str | None = None,
    require_bound: bool | None = None,
) -> str | None:
    """Verify the resume payload and live resourceVersions before executing an approved write.

    Returns ``None`` when valid, :data:`turn_refusal.CANCELLED` on explicit denial,
    or a ``[Rejected] ...`` explanation when action/resourceVersion binding fails.
    """
    strict = settings.APPROVAL_REQUIRE_BOUND_RESUME if require_bound is None else require_bound

    if isinstance(resume_value, dict):
        if resume_value.get("approved") is not True:
            return turn_refusal.CANCELLED
    elif resume_value is not True:
        return turn_refusal.CANCELLED

    expected_digest = prompt.get("action_digest")
    current_digest = compute_action_digest(args, stdin, context=context)
    if expected_digest and expected_digest != current_digest:
        return (
            "[Rejected] Pending action changed since approval was requested. "
            "Nothing was executed."
        )

    if isinstance(resume_value, dict):
        presented_digest = resume_value.get("action_digest")
        if presented_digest is not None:
            if presented_digest != current_digest:
                return (
                    "[Rejected] Approval does not match the exact action "
                    "(mismatched action_digest). Nothing was executed."
                )
        elif strict:
            return (
                "[Rejected] Approval does not match the exact action "
                "(missing action_digest). Nothing was executed."
            )
        if prompt.get("resource_versions_captured"):
            expected_rvs = prompt.get("resource_versions") or {}
            presented_rvs = resume_value.get("resource_versions")
            if presented_rvs is not None:
                if not isinstance(presented_rvs, dict) or presented_rvs != expected_rvs:
                    return (
                        "[Rejected] Approval resourceVersion binding is mismatched. "
                        "Nothing was executed."
                    )
            elif strict:
                return (
                    "[Rejected] Approval resourceVersion binding is missing. "
                    "Nothing was executed."
                )
    elif strict:
        return (
            "[Rejected] Approval carries no action/resourceVersion binding. "
            "Nothing was executed."
        )

    # Re-check live cluster resourceVersions immediately before execution (TOCTOU protection).
    if prompt.get("resource_versions_captured") and prompt.get("resource_versions"):
        expected_rvs = dict(prompt["resource_versions"])
        verb_idx = _verb_index(args)
        verb = args[verb_idx] if verb_idx < len(args) else ""
        targets = extract_targets(verb, args, stdin)
        live_rvs, _, live_captured = capture_target_versions(targets, env)
        if not live_captured:
            return (
                "[Rejected] Could not re-verify live target resourceVersion before execution; "
                "failing closed. Nothing was executed."
            )
        for key, expected_rv in expected_rvs.items():
            live_rv = live_rvs.get(key)
            if live_rv != expected_rv:
                return (
                    f"[Rejected] Target '{key}' resourceVersion changed since approval "
                    f"(approved={expected_rv!r}, live={live_rv!r}). "
                    "Re-inspect the resource and request a fresh approval."
                )

    return None


def _get_json_with_env(ref: TargetRef, env: dict[str, str] | None) -> tuple[bool, dict[str, Any] | None]:
    """Return ``(not_found, parsed_dict_or_none)``."""
    proc = _run_kubectl_raw(ref.get_argv("json"), env=env, timeout=10)
    if proc is None:
        return False, None
    if proc.returncode != 0:
        if "(NotFound)" in (proc.stderr or ""):
            return True, None
        return False, None
    try:
        doc = json.loads(proc.stdout or "")
    except ValueError:
        return False, None
    return False, doc if isinstance(doc, dict) else None


def _workload_restarts_with_env(
    target: Target, obj: dict[str, Any], env: dict[str, str] | None,
) -> int | None:
    labels = ((obj.get("spec") or {}).get("selector") or {}).get("matchLabels") or {}
    if not labels:
        return None
    selector = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
    proc = _run_kubectl_raw(
        ["kubectl", "get", "pods", "-n", target.namespace, "-l", selector, "-o", "json"],
        env=env,
        timeout=10,
    )
    if proc is None or proc.returncode != 0:
        return None
    try:
        pods = json.loads(proc.stdout or "")
    except ValueError:
        return None
    if not isinstance(pods, dict):
        return None
    return sum(_restarts(p) for p in pods.get("items") or [] if isinstance(p, dict))


def verify_recovery_sync(
    verb: str,
    targets: tuple[TargetRef, ...],
    prior_objects: dict[str, dict[str, Any]],
    env: dict[str, str] | None,
    *,
    timeout_seconds: float = 30.0,
    poll_interval: float = 2.0,
) -> RecoveryResult:
    """Poll target workload health after an approved mutation."""
    if not targets or timeout_seconds <= 0:
        return RecoveryResult(status="unknown", summary="recovery verification skipped")

    primary = targets[0]
    if verb == "delete":
        not_found, obj = _get_json_with_env(primary, env)
        if not_found:
            return RecoveryResult(
                status="recovered",
                summary=f"{primary.key} deleted (NotFound).",
                target_key=primary.key,
            )
        if obj is not None:
            meta = obj.get("metadata") or {}
            if meta.get("deletionTimestamp"):
                return RecoveryResult(
                    status="recovered",
                    summary=f"{primary.key} terminating (deletionTimestamp set).",
                    target_key=primary.key,
                )
            prior_uid = str((prior_objects.get(primary.key) or {}).get("metadata", {}).get("uid") or "")
            live_uid = str(meta.get("uid") or "")
            if primary.kind == "pod" and prior_uid and live_uid and prior_uid != live_uid:
                return RecoveryResult(
                    status="recovered",
                    summary=f"{primary.key} deleted and replaced by controller (new uid={live_uid}).",
                    target_key=primary.key,
                    uid_pinned=live_uid,
                )
            return RecoveryResult(
                status="not_recovered",
                summary=f"{primary.key} still exists after delete.",
                target_key=primary.key,
                uid_pinned=live_uid,
            )
        return RecoveryResult(
            status="unknown",
            summary=f"could not verify deletion of {primary.key}",
            target_key=primary.key,
        )

    if primary.kind not in _JUDGED_KINDS:
        return RecoveryResult(
            status="unknown",
            summary=f"no health oracle for kind '{primary.kind}'",
            target_key=primary.key,
        )

    prior_uid = str((prior_objects.get(primary.key) or {}).get("metadata", {}).get("uid") or "")
    target = Target(
        kind=primary.kind,
        name=primary.name,
        namespace=primary.namespace or "default",
        uid=prior_uid,
    )

    deadline = time.monotonic() + timeout_seconds
    healthy_in_a_row = 0
    last_restarts: int | None = None
    saw_json = False

    while True:
        not_found, obj = _get_json_with_env(primary, env)
        if not_found:
            return RecoveryResult(
                status="not_recovered",
                summary=f"{primary.key} disappeared (NotFound) after mutation.",
                target_key=primary.key,
                uid_pinned=prior_uid,
            )
        if obj is None:
            if not saw_json:
                # Non-JSON / unreachable on first check: don't spin waiting on mocks or dead APIs.
                return RecoveryResult(
                    status="unknown",
                    summary=f"could not read live JSON state for {primary.key}",
                    target_key=primary.key,
                    uid_pinned=prior_uid,
                )
        else:
            saw_json = True
            live_uid = str((obj.get("metadata") or {}).get("uid") or "")
            if prior_uid and live_uid and live_uid != prior_uid:
                return RecoveryResult(
                    status="not_recovered",
                    summary=f"{primary.key} UID changed ({prior_uid} -> {live_uid}); original workload replaced.",
                    target_key=primary.key,
                    uid_pinned=live_uid,
                )
            if not target.uid and live_uid:
                target = Target(target.kind, target.name, target.namespace, live_uid)
            health = _healthy(target, obj)
            if health is False:
                return RecoveryResult(
                    status="not_recovered",
                    summary=f"{primary.key} reported terminal failure.",
                    target_key=primary.key,
                    uid_pinned=target.uid,
                )
            if primary.kind == "pod":
                restarts: int | None = _restarts(obj)
            elif primary.kind == "job":
                restarts = 0
            elif health is True:
                restarts = _workload_restarts_with_env(target, obj, env)
            else:
                restarts = None
            unverified = health is True and restarts is None
            steady = not unverified and (last_restarts is None or restarts == last_restarts)
            healthy_in_a_row = healthy_in_a_row + 1 if (health is True and steady) else 0
            if restarts is not None:
                last_restarts = restarts
            if healthy_in_a_row >= 2:
                return RecoveryResult(
                    status="recovered",
                    summary=f"{primary.key} verified healthy across 2 samples (restarts={last_restarts}).",
                    target_key=primary.key,
                    uid_pinned=target.uid,
                )

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if saw_json:
                return RecoveryResult(
                    status="not_recovered",
                    summary=f"{primary.key} did not reach steady healthy state within {timeout_seconds:.0f}s.",
                    target_key=primary.key,
                    uid_pinned=target.uid,
                )
            return RecoveryResult(
                status="unknown",
                summary=f"could not verify recovery of {primary.key}",
                target_key=primary.key,
                uid_pinned=target.uid,
            )
        if poll_interval > 0:
            time.sleep(min(poll_interval, remaining))
