"""Mocked tests for Phase 1 safe approvals: dry-run diff, rollback plan, binding, and recovery."""
from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from leadsman_protocol import wire
from leadsman_protocol.events import parse_event

from app.agent import refusal as turn_refusal
from app.agent import workflow
from app.api.v1 import change_details
from app.api.v1.endpoints import chat_completions
from app.core.config import settings
from app.tools import effect_guard, kubectl_tool, safe_approval
from app.tools.aci.mutating import DECLARATIVE_REVERT, IRREVERSIBLE, VERSIONED_WORKLOAD


def _proc(returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["kubectl"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _deployment_json(
    *,
    name: str = "web",
    namespace: str = "prod",
    rv: str = "101",
    uid: str = "uid-deploy-1",
    replicas: int = 2,
    updated: int = 2,
    ready: int = 2,
    available: int = 2,
    image: str = "ghcr.io/example/web:v2",
) -> str:
    return json.dumps({
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "resourceVersion": rv,
            "uid": uid,
            "generation": 3,
        },
        "spec": {
            "replicas": replicas,
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {"labels": {"app": name}},
                "spec": {"containers": [{"name": name, "image": image}]},
            },
        },
        "status": {
            "observedGeneration": 3,
            "replicas": replicas,
            "updatedReplicas": updated,
            "readyReplicas": ready,
            "availableReplicas": available,
        },
    })


def _pod_list_json(restarts: int = 0) -> str:
    return json.dumps({
        "apiVersion": "v1",
        "kind": "PodList",
        "items": [{
            "metadata": {"name": "web-abc", "namespace": "prod", "uid": "uid-pod-1"},
            "status": {
                "phase": "Running",
                "containerStatuses": [{"name": "web", "ready": True, "restartCount": restarts}],
            },
        }],
    })


class TestPreflightDiffAndRollbackPlan:
    def test_extract_targets_from_yaml_and_cli(self) -> None:
        yaml_doc = (
            "apiVersion: apps/v1\n"
            "kind: Deployment\n"
            "metadata:\n"
            "  name: api\n"
            "  namespace: payments\n"
        )
        targets = safe_approval.extract_targets("apply", ["kubectl", "apply", "-f", "-"], yaml_doc)
        assert len(targets) == 1
        assert targets[0].key == "deployment/payments/api"

        scale_targets = safe_approval.extract_targets(
            "scale",
            ["kubectl", "scale", "deployment/web", "-n", "prod", "--replicas=4"],
            None,
        )
        assert [t.key for t in scale_targets] == ["deployment/prod/web"]

    def test_apply_diff_uses_kubectl_diff_and_redacts_secrets(self) -> None:
        secret_diff = "--- live\n+++ proposed\n+TOKEN=ghp_1234567890abcdefghijklmnopqrstuvwx"

        def fake_run(argv, **kwargs):
            if argv[1] == "diff":
                return _proc(returncode=1, stdout=secret_diff)
            return _proc(returncode=0, stdout="")

        with patch("subprocess.run", side_effect=fake_run):
            ok, diff = safe_approval.compute_dry_run_diff(
                "apply",
                ["kubectl", "apply", "-f", "-", "-n", "prod"],
                "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: cfg\n",
                env=None,
            )

        assert ok is True
        assert "ghp_1234567890" not in diff
        assert "--- live" in diff

    def test_scale_dry_run_server_produces_unified_diff_and_replicas_rollback(self) -> None:
        live_obj = json.loads(_deployment_json(replicas=4, rv="200"))
        dry_obj = _deployment_json(replicas=1, rv="200")
        targets = safe_approval.extract_targets(
            "scale",
            ["kubectl", "scale", "deployment/web", "-n", "prod", "--replicas=1"],
            None,
        )

        with patch("subprocess.run", return_value=_proc(returncode=0, stdout=dry_obj)):
            ok, diff = safe_approval.compute_dry_run_diff(
                "scale",
                ["kubectl", "scale", "deployment/web", "-n", "prod", "--replicas=1"],
                None,
                env=None,
                targets=targets,
                prior_objects={targets[0].key: live_obj},
            )

        assert ok is True
        assert "-  replicas: 4" in diff
        assert "+  replicas: 1" in diff

        plan = safe_approval.build_rollback_plan(
            "scale",
            ["kubectl", "scale", "deployment/web", "-n", "prod", "--replicas=1"],
            None,
            targets,
            prior_objects={targets[0].key: live_obj},
        )
        assert plan.rollback_class == VERSIONED_WORKLOAD
        assert plan.reversible is True
        assert "kubectl scale deployment/web --replicas=4 -n prod" in plan.commands

    def test_server_rejection_surfaced_cleanly(self) -> None:
        with patch(
            "subprocess.run",
            return_value=_proc(returncode=1, stderr='Deployment.apps "web" is invalid: spec.replicas: negative'),
        ):
            ok, diff = safe_approval.compute_dry_run_diff(
                "patch",
                ["kubectl", "patch", "deployment", "web", "-n", "prod", "-p", '{"spec":{"replicas":-1}}'],
                None,
                env=None,
            )
        assert ok is False
        assert "Server dry-run rejected" in diff

    def test_rollback_plan_covers_declarative_and_irreversible(self) -> None:
        cm_targets = safe_approval.extract_targets(
            "apply",
            ["kubectl", "apply", "-f", "-", "-n", "default"],
            "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: settings\n",
        )
        cm_plan = safe_approval.build_rollback_plan(
            "apply", ["kubectl", "apply", "-f", "-"], None, cm_targets,
        )
        assert cm_plan.rollback_class == DECLARATIVE_REVERT
        assert cm_plan.reversible is True
        assert any("pre-state:configmap/settings" in c for c in cm_plan.commands)

        pvc_targets = safe_approval.extract_targets(
            "delete", ["kubectl", "delete", "pvc", "pg-data", "-n", "db"], None,
        )
        pvc_plan = safe_approval.build_rollback_plan(
            "delete", ["kubectl", "delete", "pvc", "pg-data", "-n", "db"], None, pvc_targets,
        )
        assert pvc_plan.rollback_class == IRREVERSIBLE
        assert pvc_plan.reversible is False
        assert pvc_plan.commands == ()


class TestBindingAndTOCTOU:
    def test_exact_binding_passes_and_mutations_fail_closed(self) -> None:
        args = ["kubectl", "scale", "deployment/web", "-n", "prod", "--replicas=1"]
        live_json = _deployment_json(replicas=4, rv="555")

        def fake_run(argv, **kwargs):
            if argv[:4] == ["kubectl", "get", "deployment", "web"]:
                return _proc(returncode=0, stdout=live_json)
            if "--dry-run=server" in argv:
                return _proc(returncode=0, stdout=_deployment_json(replicas=1, rv="555"))
            return _proc(returncode=0)

        with patch("subprocess.run", side_effect=fake_run):
            preflight = safe_approval.prepare_preflight(
                "scale", args, None, env=None, risk_level="high", enabled=True,
            )
            prompt: dict = {"type": "hitl", "command": " ".join(args)}
            safe_approval.apply_preflight_to_prompt(prompt, preflight)

            assert prompt["resource_versions"] == {"deployment/prod/web": "555"}
            assert prompt["resource_versions_captured"] is True

            # Bare bool is rejected when strict binding is required.
            err_bare = safe_approval.verify_approval_binding(
                prompt, True, args, None, env=None, require_bound=True,
            )
            assert err_bare and err_bare.startswith("[Rejected]")

            # Explicit denial returns CANCELLED.
            err_deny = safe_approval.verify_approval_binding(
                prompt, False, args, None, env=None, require_bound=True,
            )
            assert err_deny == turn_refusal.CANCELLED

            # Changed action argument is rejected.
            tampered_args = ["kubectl", "scale", "deployment/web", "-n", "prod", "--replicas=0"]
            valid_resume = {
                "approved": True,
                "action_digest": preflight.action_digest,
                "resource_versions": {"deployment/prod/web": "555"},
            }
            err_action = safe_approval.verify_approval_binding(
                prompt, valid_resume, tampered_args, None, env=None, require_bound=True,
            )
            assert err_action and "action changed" in err_action

            # Mismatched resourceVersion in resume payload is rejected.
            err_rv_resume = safe_approval.verify_approval_binding(
                prompt,
                {"approved": True, "action_digest": preflight.action_digest, "resource_versions": {"deployment/prod/web": "554"}},
                args,
                None,
                env=None,
                require_bound=True,
            )
            assert err_rv_resume and "resourceVersion" in err_rv_resume

            # Valid bound resume + unchanged live resourceVersion succeeds.
            assert safe_approval.verify_approval_binding(
                prompt, valid_resume, args, None, env=None, require_bound=True,
            ) is None

        # Concurrent cluster modification between approval and execution is rejected.
        stale_json = _deployment_json(replicas=3, rv="556")
        with patch("subprocess.run", return_value=_proc(returncode=0, stdout=stale_json)):
            err_toctou = safe_approval.verify_approval_binding(
                prompt, valid_resume, args, None, env=None, require_bound=True,
            )
        assert err_toctou and "changed since approval" in err_toctou

    def test_absent_object_created_before_execution_is_rejected(self) -> None:
        args = ["kubectl", "apply", "-f", "-", "-n", "prod"]
        stdin = "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: new-cfg\n  namespace: prod\n"

        def before_approval(argv, **kwargs):
            if argv[1] == "get":
                return _proc(returncode=1, stderr='Error from server (NotFound): configmaps "new-cfg" not found')
            if argv[1] == "diff":
                return _proc(returncode=1, stdout="+ new ConfigMap")
            return _proc(returncode=0)

        with patch("subprocess.run", side_effect=before_approval):
            preflight = safe_approval.prepare_preflight(
                "apply", args, stdin, env=None, risk_level="medium", enabled=True,
            )
        assert preflight.resource_versions == {"configmap/prod/new-cfg": "<absent>"}
        prompt = safe_approval.apply_preflight_to_prompt({"type": "hitl"}, preflight)
        resume = {
            "approved": True,
            "action_digest": preflight.action_digest,
            "resource_versions": {"configmap/prod/new-cfg": "<absent>"},
        }

        created_concurrently = json.dumps({
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "new-cfg", "namespace": "prod", "resourceVersion": "9"},
        })
        with patch("subprocess.run", return_value=_proc(returncode=0, stdout=created_concurrently)):
            err = safe_approval.verify_approval_binding(
                prompt, resume, args, stdin, env=None, require_bound=True,
            )
        assert err and "changed since approval" in err


class TestRecoveryVerification:
    def test_recovery_succeeds_after_two_healthy_samples(self) -> None:
        ref = safe_approval.TargetRef(kind="deployment", name="web", namespace="prod")
        prior = {ref.key: json.loads(_deployment_json(rv="100", uid="uid-deploy-1"))}

        def fake_run(argv, **kwargs):
            if argv[:4] == ["kubectl", "get", "deployment", "web"]:
                return _proc(returncode=0, stdout=_deployment_json(rv="101", uid="uid-deploy-1"))
            if argv[:4] == ["kubectl", "get", "pods", "-n"]:
                return _proc(returncode=0, stdout=_pod_list_json(restarts=0))
            return _proc(returncode=1)

        with patch("subprocess.run", side_effect=fake_run), patch("time.sleep"):
            result = safe_approval.verify_recovery_sync(
                "set", (ref,), prior, env=None, timeout_seconds=5.0, poll_interval=0.0,
            )
        assert result.status == "recovered"
        assert "2 samples" in result.summary

    def test_recovery_detects_uid_swap_and_delete_not_found(self) -> None:
        ref = safe_approval.TargetRef(kind="deployment", name="web", namespace="prod")
        prior = {ref.key: json.loads(_deployment_json(rv="100", uid="uid-old"))}
        swapped = _deployment_json(rv="101", uid="uid-new")

        with patch("subprocess.run", return_value=_proc(returncode=0, stdout=swapped)):
            res_swap = safe_approval.verify_recovery_sync(
                "patch", (ref,), prior, env=None, timeout_seconds=5.0, poll_interval=0.0,
            )
        assert res_swap.status == "not_recovered"
        assert "UID changed" in res_swap.summary

        with patch(
            "subprocess.run",
            return_value=_proc(returncode=1, stderr='Error from server (NotFound): deployments.apps "web" not found'),
        ):
            res_del = safe_approval.verify_recovery_sync(
                "delete", (ref,), prior, env=None, timeout_seconds=5.0, poll_interval=0.0,
            )
        assert res_del.status == "recovered"
        assert "NotFound" in res_del.summary


class TestKubectlAndEffectGuardIntegration:
    def test_run_kubectl_full_safe_approval_and_recovery(self, monkeypatch) -> None:
        monkeypatch.setattr(settings, "APPROVAL_PREFLIGHT_ENABLED", True)
        monkeypatch.setattr(settings, "APPROVAL_REQUIRE_BOUND_RESUME", True)
        monkeypatch.setattr(settings, "APPROVAL_VERIFY_RECOVERY_SECONDS", 2)
        monkeypatch.setattr(settings, "APPROVAL_VERIFY_POLL_SECONDS", 0.01)
        monkeypatch.setattr(settings, "SELF_GOVERN_ENABLED", False)

        captured_prompts: list[dict] = []
        executed_cmds: list[list[str]] = []

        def fake_interrupt(prompt: dict) -> dict:
            captured_prompts.append(prompt)
            return {
                "approved": True,
                "action_digest": prompt["action_digest"],
                "resource_versions": prompt["resource_versions"],
            }

        def fake_run(argv, **kwargs):
            if argv[:4] == ["kubectl", "get", "deployment", "web"]:
                return _proc(returncode=0, stdout=_deployment_json(rv="77", replicas=3, updated=3, ready=3, available=3))
            if argv[:4] == ["kubectl", "get", "pods", "-n"]:
                return _proc(returncode=0, stdout=_pod_list_json(restarts=0))
            if "--dry-run=server" in argv:
                return _proc(returncode=0, stdout=_deployment_json(rv="77", replicas=2))
            executed_cmds.append(list(argv))
            return _proc(returncode=0, stdout="deployment.apps/web scaled")

        cfg = {"configurable": {"user_role": "admin", "thread_id": "t-safe-ok"}}
        with (
            patch("app.tools.kubectl_tool.interrupt", side_effect=fake_interrupt),
            patch("subprocess.run", side_effect=fake_run),
            patch("time.sleep"),
        ):
            out = kubectl_tool.run_kubectl.invoke(
                {"command": "kubectl scale deployment/web -n prod --replicas=2"},
                config=cfg,
            )

        assert len(captured_prompts) == 1
        prompt = captured_prompts[0]
        assert prompt["risk_level"] == "medium"
        assert prompt["resource_versions"] == {"deployment/prod/web": "77"}
        assert "dry_run_diff" in prompt and "replicas" in prompt["dry_run_diff"]
        assert prompt["rollback_plan"]["rollback_class"] == VERSIONED_WORKLOAD
        assert "deployment.apps/web scaled" in out
        assert "[Recovery verification: recovered]" in out
        assert any(cmd[:2] == ["kubectl", "scale"] and "--dry-run=server" not in cmd for cmd in executed_cmds)

    def test_run_kubectl_blocks_execution_when_live_rv_drifts(self, monkeypatch) -> None:
        monkeypatch.setattr(settings, "APPROVAL_PREFLIGHT_ENABLED", True)
        monkeypatch.setattr(settings, "APPROVAL_REQUIRE_BOUND_RESUME", True)
        monkeypatch.setattr(settings, "APPROVAL_VERIFY_RECOVERY_SECONDS", 0)
        monkeypatch.setattr(settings, "SELF_GOVERN_ENABLED", False)

        phase = {"approved_once": False}
        mutated: list[list[str]] = []

        def fake_interrupt(prompt: dict) -> dict:
            phase["approved_once"] = True
            return {
                "approved": True,
                "action_digest": prompt["action_digest"],
                "resource_versions": prompt["resource_versions"],
            }

        def fake_run(argv, **kwargs):
            if argv[:4] == ["kubectl", "get", "deployment", "web"]:
                rv = "88" if phase["approved_once"] else "87"
                return _proc(returncode=0, stdout=_deployment_json(rv=rv))
            if "--dry-run=server" in argv:
                return _proc(returncode=0, stdout=_deployment_json(replicas=2, rv="87"))
            mutated.append(list(argv))
            return _proc(returncode=0, stdout="should not run")

        cfg = {"configurable": {"user_role": "admin", "thread_id": "t-safe-drift"}}
        with (
            patch("app.tools.kubectl_tool.interrupt", side_effect=fake_interrupt),
            patch("subprocess.run", side_effect=fake_run),
        ):
            out = kubectl_tool.run_kubectl.invoke(
                {"command": "kubectl scale deployment/web -n prod --replicas=2"},
                config=cfg,
            )

        assert out.startswith("[Rejected]")
        assert "87" in out and "88" in out
        assert mutated == []

    def test_run_kubectl_denial_returns_refused_without_running(self, monkeypatch) -> None:
        monkeypatch.setattr(settings, "APPROVAL_PREFLIGHT_ENABLED", True)
        monkeypatch.setattr(settings, "APPROVAL_REQUIRE_BOUND_RESUME", True)
        monkeypatch.setattr(settings, "SELF_GOVERN_ENABLED", False)

        mutated: list[list[str]] = []

        def fake_run(argv, **kwargs):
            if argv[:4] == ["kubectl", "get", "deployment", "web"]:
                return _proc(returncode=0, stdout=_deployment_json(rv="10"))
            if "--dry-run=server" in argv:
                return _proc(returncode=0, stdout=_deployment_json(replicas=1, rv="10"))
            mutated.append(list(argv))
            return _proc(returncode=0)

        cfg = {"configurable": {"user_role": "admin", "thread_id": "t-safe-deny"}}
        with (
            patch("app.tools.kubectl_tool.interrupt", return_value=False),
            patch("subprocess.run", side_effect=fake_run),
        ):
            out = kubectl_tool.run_kubectl.invoke(
                {"command": "kubectl scale deployment/web -n prod --replicas=1"},
                config=cfg,
            )

        assert out == turn_refusal.REFUSED
        assert mutated == []

    def test_effect_guard_rejects_mismatched_rv_even_with_valid_token(self, monkeypatch) -> None:
        monkeypatch.setattr(settings, "SELF_GOVERN_ENABLED", True)
        monkeypatch.setattr(settings, "APPROVAL_REQUIRE_BOUND_RESUME", True)
        monkeypatch.setattr("app.tools.effect_guard.effect_log.get_store", lambda: None)

        args = ["kubectl", "delete", "pvc", "pg-data", "-n", "db"]
        pvc_json = json.dumps({
            "apiVersion": "v1",
            "kind": "PersistentVolumeClaim",
            "metadata": {"name": "pg-data", "namespace": "db", "resourceVersion": "40"},
        })
        with patch("subprocess.run", return_value=_proc(returncode=0, stdout=pvc_json)):
            preflight = safe_approval.prepare_preflight(
                "delete", args, None, env=None, risk_level="high", enabled=True,
            )

        def bad_resume(prompt: dict) -> dict:
            return {
                "approved": True,
                "approval_token": prompt["approval_token"],
                "action_digest": prompt["action_digest"],
                "resource_versions": {"persistentvolumeclaim/db/pg-data": "39"},
            }

        with patch("app.tools.effect_guard.interrupt", side_effect=bad_resume):
            admission = effect_guard.admit(
                " ".join(args),
                args,
                None,
                {"configurable": {"thread_id": "t-eg"}},
                has_dry_run=False,
                hitl_bypass=False,
                always_confirm=True,
                preflight=preflight,
                env=None,
            )

        assert admission.approved is False
        assert admission.response is not None
        assert admission.response.startswith("[Rejected]")


class TestProtocolWorkflowAndRBACRedaction:
    def test_wire_to_client_hitl_event_roundtrip(self) -> None:
        event = wire.HitlRequestEvent(
            action_id="act-1",
            risk_level="high",
            command="kubectl scale deployment/web -n prod --replicas=2",
            dry_run_diff="- replicas: 4\n+ replicas: 2",
            rollback_plan="kubectl scale deployment/web --replicas=4 -n prod",
            action_digest="abc123",
            resource_versions={"deployment/prod/web": "77"},
            session_id="sess-1",
        )
        parsed = parse_event(event.model_dump())
        assert parsed is not None
        assert parsed.data.dry_run_diff == "- replicas: 4\n+ replicas: 2"
        assert parsed.data.rollback_plan == "kubectl scale deployment/web --replicas=4 -n prod"
        assert parsed.data.action_digest == "abc123"
        assert parsed.data.resource_versions == {"deployment/prod/web": "77"}

    def test_workflow_translate_and_resume_binding(self, monkeypatch) -> None:
        monkeypatch.setattr(settings, "SELF_GOVERN_ENABLED", False)
        raw = {
            "kind": "on_hitl_interrupt",
            "data": {
                "command": "kubectl scale deployment/web -n prod --replicas=2",
                "risk_level": "high",
                "dry_run_diff": "- replicas: 4\n+ replicas: 2",
                "rollback_plan": {
                    "rollback_class": VERSIONED_WORKLOAD,
                    "summary": "Scale back to 4",
                    "commands": ["kubectl scale deployment/web --replicas=4 -n prod"],
                    "reversible": True,
                },
                "action_digest": "digest-xyz",
                "resource_versions": {"deployment/prod/web": "77"},
            },
        }
        wire_evt = workflow._translate_raw_event(raw, "sess-1")
        assert isinstance(wire_evt, wire.HitlRequestEvent)
        assert wire_evt.action_digest == "digest-xyz"
        assert wire_evt.resource_versions == {"deployment/prod/web": "77"}
        assert wire_evt.rollback_plan is not None
        assert "Scale back to 4" in wire_evt.rollback_plan
        assert "kubectl scale deployment/web --replicas=4 -n prod" in wire_evt.rollback_plan

        intr = SimpleNamespace(
            id="intr-1",
            value={
                "type": "hitl",
                "action_digest": "digest-xyz",
                "resource_versions": {"deployment/prod/web": "77"},
                "resource_versions_captured": True,
            },
        )
        state = SimpleNamespace(tasks=[SimpleNamespace(interrupts=[intr])])
        resumed = workflow._resume_for(True, state)
        assert resumed == {
            "approved": True,
            "action_digest": "digest-xyz",
            "resource_versions": {"deployment/prod/web": "77"},
        }

    def test_chat_completions_renders_preflight_and_change_details_redacts_for_readonly(self) -> None:
        frame = {
            "type": "hitl_request",
            "action_id": "act-1",
            "risk_level": "high",
            "command": "kubectl rollout undo deployment/web -n prod",
            "dry_run_diff": "- image: bad\n+ image: good",
            "rollback_plan": "kubectl rollout undo deployment/web -n prod",
            "action_digest": "abcdef1234567890",
            "resource_versions": {"deployment/prod/web": "99"},
        }
        chunk = chat_completions._serialise_event("comp-1", frame)
        assert "Server-side dry-run diff:" in chunk
        assert "Rollback plan:" in chunk
        assert "Bound to:" in chunk
        assert "deployment/prod/web=99" in chunk

        recovery_frame = {
            "type": "recovery_verification",
            "command": "kubectl rollout undo deployment/web -n prod",
            "status": "recovered",
            "summary": "deployment/prod/web verified healthy",
            "target": "deployment/prod/web",
        }
        redacted = change_details.for_role([frame, recovery_frame], "readonly")
        assert redacted[0]["dry_run_diff"] == change_details.WITHHELD
        assert redacted[0]["rollback_plan"] == change_details.WITHHELD
        assert redacted[0]["action_digest"] == change_details.WITHHELD
        assert redacted[0]["resource_versions"] == {"target": change_details.WITHHELD}
        assert redacted[1]["command"] == change_details.WITHHELD
        assert redacted[1]["summary"] == change_details.WITHHELD
        assert redacted[1]["target"] == change_details.WITHHELD

        admin_view = change_details.for_role([frame, recovery_frame], "admin")
        assert admin_view[0]["action_digest"] == "abcdef1234567890"
        assert admin_view[1]["summary"] == "deployment/prod/web verified healthy"
