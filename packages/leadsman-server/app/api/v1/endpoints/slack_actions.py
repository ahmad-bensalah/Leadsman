"""Slack interactive actions endpoint (Phase 4).

Handles Approve/Deny button clicks from Slack approval messages.
Verifies Slack signatures, maps users to RBAC roles, and resumes paused HITL graphs.
"""
from __future__ import annotations

import base64
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Header, Request
from fastapi.responses import JSONResponse

from app.integrations.slack import (
    SlackApprovalPayload,
    verify_slack_signature,
    map_slack_user_to_role,
    update_slack_message,
)
from app.core.config import settings
from app.utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/integrations/slack", tags=["integrations"])


@router.post("/actions")
async def handle_slack_actions(
    request: Request,
    x_slack_request_timestamp: str | None = Header(None),
    x_slack_signature: str | None = Header(None),
) -> JSONResponse:
    """Handle Slack interactive action (Approve/Deny button clicks).
    
    Security:
        - Verifies Slack request signature with HMAC-SHA256
        - Rejects stale timestamps (> 5 minutes) to prevent replay attacks
        - Maps Slack user to RBAC role (readonly/operator/admin/superadmin)
        - Enforces role permissions (readonly cannot approve, operator cannot approve high-risk)
    
    Flow:
        1. Verify Slack signature
        2. Parse button payload (approval binding data)
        3. Map Slack user to Leadsman RBAC role
        4. Enforce role-based approval permissions
        5. Resume paused HITL graph with approval/denial
        6. Update Slack message with outcome
    
    Returns:
        200 OK with ephemeral message (Slack requirement)
    """
    if not settings.SLACK_SIGNING_SECRET:
        raise HTTPException(status_code=503, detail="Slack integration is not configured")
    
    # Read raw body for signature verification
    body = await request.body()
    
    # Verify Slack signature
    if not verify_slack_signature(
        body=body,
        timestamp=x_slack_request_timestamp or "",
        signature=x_slack_signature or "",
        signing_secret=settings.SLACK_SIGNING_SECRET,
    ):
        logger.warning(f"slack_actions: invalid signature from {request.client.host}")
        raise HTTPException(status_code=401, detail="Invalid Slack signature")
    
    # Parse Slack payload (application/x-www-form-urlencoded)
    form_data = await request.form()
    payload_str = form_data.get("payload")
    if not payload_str:
        raise HTTPException(status_code=400, detail="Missing payload field")
    
    try:
        slack_payload = json.loads(payload_str)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}")
    
    # Extract action and user info
    action_type = slack_payload.get("type")
    if action_type != "block_actions":
        logger.warning(f"slack_actions: unsupported action type: {action_type}")
        return JSONResponse(
            content={"text": "Unsupported action type"},
            status_code=200,
        )
    
    actions = slack_payload.get("actions", [])
    if not actions:
        raise HTTPException(status_code=400, detail="No actions in payload")
    
    action = actions[0]  # Slack sends one action per interaction
    action_id = action.get("action_id")
    action_value = action.get("value")
    
    if action_id not in ("leadsman_approve", "leadsman_deny"):
        logger.warning(f"slack_actions: unknown action_id: {action_id}")
        return JSONResponse(
            content={"text": "Unknown action"},
            status_code=200,
        )
    
    # Parse approval payload (base64-encoded JSON from button value)
    try:
        approval_json = base64.b64decode(action_value).decode("utf-8")
        approval_payload = SlackApprovalPayload.model_validate_json(approval_json)
    except Exception as exc:  # noqa: BLE001 - broad catch for decoding/validation failures
        logger.error(f"slack_actions: failed to parse approval payload: {exc}")
        return JSONResponse(
            content={"text": "Invalid approval payload - this approval link may have expired"},
            status_code=200,
        )
    
    # Extract Slack user info
    user = slack_payload.get("user", {})
    slack_user_id = user.get("id")
    slack_username = user.get("username", "unknown")
    
    # Optional: fetch user email from Slack API for email-based RBAC mapping
    # (skipped here for simplicity - real implementation would call users.info)
    slack_email = None
    
    # Map Slack user to Leadsman RBAC role
    user_role = map_slack_user_to_role(slack_user_id, slack_email)
    
    if not user_role:
        logger.warning(
            f"slack_actions: unmapped Slack user attempted approval: "
            f"slack_id={slack_user_id} username={slack_username}"
        )
        return JSONResponse(
            content={
                "text": (
                    f"❌ You are not authorized to approve Leadsman actions. "
                    f"Your Slack user ID ({slack_user_id}) is not mapped to a Leadsman role. "
                    f"Contact your administrator to configure SLACK_RBAC_MAPPING."
                ),
                "response_type": "ephemeral",
            },
            status_code=200,
        )
    
    # Enforce role-based approval permissions
    if user_role == "readonly":
        logger.warning(
            f"slack_actions: readonly user attempted approval: "
            f"slack_id={slack_user_id} role={user_role}"
        )
        return JSONResponse(
            content={
                "text": (
                    f"❌ Your role ({user_role}) does not have permission to approve changes. "
                    f"Only operator, admin, or superadmin roles can approve."
                ),
                "response_type": "ephemeral",
            },
            status_code=200,
        )
    
    # Enforce operator vs admin risk permissions
    if user_role == "operator" and approval_payload.risk_level == "high":
        logger.warning(
            f"slack_actions: operator attempted high-risk approval: "
            f"slack_id={slack_user_id} risk={approval_payload.risk_level}"
        )
        return JSONResponse(
            content={
                "text": (
                    f"❌ Your role ({user_role}) cannot approve high-risk changes. "
                    f"This action requires an admin or superadmin."
                ),
                "response_type": "ephemeral",
            },
            status_code=200,
        )
    
    # Determine approval decision
    approved = (action_id == "leadsman_approve")
    
    logger.info(
        f"slack_actions: {('approved' if approved else 'denied')} by slack_user={slack_username} "
        f"role={user_role} session={approval_payload.session_id} risk={approval_payload.risk_level}"
    )
    
    # Resume paused HITL graph
    try:
        outcome = await _resume_hitl_graph(
            session_id=approval_payload.session_id,
            approved=approved,
            approval_payload=approval_payload,
            approver_role=user_role,
            approver_id=slack_username,
        )
        
        # Update Slack message with outcome
        message_info = slack_payload.get("message", {})
        channel = slack_payload.get("channel", {}).get("id")
        message_ts = message_info.get("ts")
        
        if channel and message_ts:
            await update_slack_message(
                channel=channel,
                ts=message_ts,
                outcome="executed" if outcome.get("success") else "failed",
                details=outcome.get("details", "No details available"),
            )
        
        # Return ephemeral response to Slack
        return JSONResponse(
            content={
                "text": (
                    f"✅ {'Approved' if approved else 'Denied'} - "
                    f"{outcome.get('summary', 'Processing...')}"
                ),
                "response_type": "ephemeral",
            },
            status_code=200,
        )
    
    except Exception as exc:  # noqa: BLE001 - catch-all for graph resume failures
        logger.error(f"slack_actions: graph resume failed: {exc}", exc_info=True)
        
        # Update Slack message with failure
        message_info = slack_payload.get("message", {})
        channel = slack_payload.get("channel", {}).get("id")
        message_ts = message_info.get("ts")
        
        if channel and message_ts:
            await update_slack_message(
                channel=channel,
                ts=message_ts,
                outcome="failed",
                details=f"Graph resume failed: {exc}",
            )
        
        return JSONResponse(
            content={
                "text": f"❌ Failed to process approval: {exc}",
                "response_type": "ephemeral",
            },
            status_code=200,
        )


async def _resume_hitl_graph(
    session_id: str,
    approved: bool,
    approval_payload: SlackApprovalPayload,
    approver_role: str,
    approver_id: str,
) -> dict[str, Any]:
    """Resume paused HITL graph with Slack approval/denial.
    
    Args:
        session_id: Session/thread ID
        approved: True if approved, False if denied
        approval_payload: Approval binding data (action_digest, resource_versions, etc.)
        approver_role: Leadsman RBAC role of approver
        approver_id: Slack username/ID for audit
    
    Returns:
        {"success": bool, "summary": str, "details": str}
    
    Flow:
        1. Reconstruct HITL resume value with approval binding
        2. Resume graph execution (reuses existing workflow.py resume_for logic)
        3. verify_approval_binding checks action_digest + resourceVersion TOCTOU
        4. kubectl/helm executes if approved and binding verified
        5. verify_recovery_sync polls for post-fix recovery
        6. Return outcome
    """
    from app.tools.safe_approval import verify_approval_binding
    from app.agent.workflow import resume_session_for_approval
    
    # Build HITL resume value (matches format from effect_guard/kubectl_tool)
    if not approved:
        # Denial: return cancel signal
        resume_value = {"approved": False, "reason": f"Denied by {approver_id} via Slack"}
        
        logger.info(
            f"slack_actions: denial processing session={session_id} approver={approver_id}"
        )
        
        # Resume graph with denial (graph will return refusal message)
        result = await resume_session_for_approval(session_id, resume_value)
        
        return {
            "success": True,
            "summary": f"Denied by {approver_id}",
            "details": f"Session {session_id} was denied and will not execute the proposed change.",
        }
    
    # Approval: reconstruct full HITL resume value with binding
    resume_value = {
        "approved": True,
        "approver": approver_id,
        "approver_role": approver_role,
        "approval_source": "slack",
        "action_id": approval_payload.action_id,
        "action_digest": approval_payload.action_digest,
        "resource_versions": approval_payload.resource_versions,
    }
    
    logger.info(
        f"slack_actions: approval processing session={session_id} approver={approver_id} "
        f"digest={approval_payload.action_digest[:16]}..."
    )
    
    # Resume graph with approval
    # The graph's kubectl_tool/helm_tool will call verify_approval_binding to check:
    # - action_digest matches current command+stdin+args (no tampering)
    # - resource_versions match current cluster state (no TOCTOU race)
    result = await resume_session_for_approval(session_id, resume_value)
    
    # Parse outcome from result
    success = result.get("status") == "completed"
    recovery_status = result.get("recovery_status", "unknown")
    
    if success:
        details = (
            f"Executed by {approver_id} with role {approver_role}. "
            f"Recovery status: {recovery_status}."
        )
        if recovery_status == "recovered":
            details += " ✅ Cluster verified recovered."
        elif recovery_status == "not_recovered":
            details += " ⚠️ Cluster did not recover within timeout."
        
        return {
            "success": True,
            "summary": f"Approved and executed by {approver_id}",
            "details": details,
        }
    else:
        error = result.get("error", "unknown error")
        return {
            "success": False,
            "summary": "Execution failed",
            "details": f"Approved by {approver_id} but execution failed: {error}",
        }
