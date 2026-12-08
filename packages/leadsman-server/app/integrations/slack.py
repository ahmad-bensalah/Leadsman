"""Slack interactive approval workflow (Phase 4).

Sends Block Kit messages with investigation evidence, dry-run diff, rollback plan,
and Approve/Deny action buttons. Verifies Slack request signatures with HMAC-SHA256
and enforces RBAC mapping from Slack user IDs to Leadsman roles.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import httpx
from pydantic import BaseModel

from app.core.config import settings
from app.utils.logger import get_logger
from app.utils.redact import redact_secrets

logger = get_logger(__name__)


class SlackApprovalPayload(BaseModel):
    """Approval data embedded in Slack button payload."""
    session_id: str
    action_id: str
    action_digest: str
    resource_versions: dict[str, str]  # target UID -> resourceVersion
    command: str
    risk_level: str


class SlackMessageResponse(BaseModel):
    """Response from posting a Slack message."""
    success: bool
    ts: str | None = None  # message timestamp (for updates)
    channel: str | None = None
    error: str | None = None


def verify_slack_signature(
    body: bytes,
    timestamp: str,
    signature: str,
    signing_secret: str,
) -> bool:
    """Verify Slack request signature with HMAC-SHA256.
    
    Args:
        body: Raw request body bytes
        timestamp: X-Slack-Request-Timestamp header value
        signature: X-Slack-Signature header value (format: "v0=<hex>")
        signing_secret: Slack app signing secret
    
    Returns:
        True if signature is valid and timestamp is fresh
    
    Security:
        - Uses constant-time comparison (hmac.compare_digest)
        - Rejects stale timestamps (> 5 minutes old) to prevent replay attacks
        - Fails closed: missing headers or invalid format returns False
    
    Reference:
        https://api.slack.com/authentication/verifying-requests-from-slack
    """
    # Reject missing headers
    if not timestamp or not signature:
        logger.warning("slack: missing timestamp or signature header")
        return False
    
    # Reject stale timestamps (replay attack prevention)
    try:
        req_timestamp = int(timestamp)
    except ValueError:
        logger.warning(f"slack: invalid timestamp format: {timestamp!r}")
        return False
    
    now = int(time.time())
    if abs(now - req_timestamp) > 60 * 5:  # 5 minute window
        logger.warning(f"slack: stale timestamp: {req_timestamp} (now={now}, diff={abs(now - req_timestamp)}s)")
        return False
    
    # Verify signature format
    if not signature.startswith("v0="):
        logger.warning(f"slack: invalid signature format: {signature[:20]}")
        return False
    
    provided_sig = signature[3:]  # strip "v0=" prefix
    
    # Compute expected signature
    sig_basestring = f"v0:{timestamp}:".encode("utf-8") + body
    expected_sig = hmac.new(
        signing_secret.encode("utf-8"),
        sig_basestring,
        hashlib.sha256,
    ).hexdigest()
    
    # Constant-time comparison
    if not hmac.compare_digest(expected_sig, provided_sig):
        logger.warning(
            f"slack: signature mismatch (expected={expected_sig[:16]}... "
            f"provided={provided_sig[:16]}...)"
        )
        return False
    
    return True


def map_slack_user_to_role(slack_user_id: str, slack_email: str | None = None) -> str | None:
    """Map Slack user ID or email to Leadsman RBAC role.
    
    Args:
        slack_user_id: Slack user.id (e.g., "U01234ABCD")
        slack_email: Optional email from Slack user profile
    
    Returns:
        Role string ("readonly", "operator", "admin", "superadmin") or None if unmapped
    
    Configuration:
        SLACK_RBAC_MAPPING env var (JSON dict):
        {
          "U01234ABCD": "admin",
          "U56789EFGH": "operator",
          "user@example.com": "admin"
        }
    """
    if not settings.SLACK_RBAC_MAPPING:
        logger.warning("slack: SLACK_RBAC_MAPPING not configured, all users unmapped")
        return None
    
    try:
        mapping = json.loads(settings.SLACK_RBAC_MAPPING)
    except json.JSONDecodeError as exc:
        logger.error(f"slack: invalid SLACK_RBAC_MAPPING JSON: {exc}")
        return None
    
    # Try user ID first (more reliable than email)
    if slack_user_id in mapping:
        return str(mapping[slack_user_id])
    
    # Fallback to email
    if slack_email and slack_email in mapping:
        return str(mapping[slack_email])
    
    logger.warning(f"slack: unmapped user slack_id={slack_user_id} email={slack_email}")
    return None


async def post_slack_approval_message(
    channel: str,
    session_id: str,
    alert_summary: str,
    evidence: str,
    dry_run_diff: str | None,
    rollback_plan: str | None,
    risk_level: str,
    approval_payload: SlackApprovalPayload,
    gitops_pr_url: str | None = None,
) -> SlackMessageResponse:
    """Post interactive approval message to Slack with Approve/Deny buttons.
    
    Args:
        channel: Slack channel ID (e.g., "#ops-alerts", "C01234ABCD")
        session_id: Investigation session ID
        alert_summary: One-line alert summary
        evidence: Root-cause findings (truncated if too long)
        dry_run_diff: Server-side dry-run diff (or None for GitOps PR)
        rollback_plan: Rollback commands (or None)
        risk_level: "low", "medium", "high"
        approval_payload: Approval binding data for buttons
        gitops_pr_url: GitOps PR URL if routing to PR instead of live mutation
    
    Returns:
        SlackMessageResponse with success status and message timestamp
    
    Message format:
        - Severity-colored header (red=high, yellow=medium, green=low)
        - Alert summary and session ID
        - Evidence section (collapsible if long)
        - Dry-run diff or GitOps PR link
        - Rollback plan
        - Approve / Deny buttons with bound payload (no secrets)
    """
    if not settings.SLACK_BOT_TOKEN:
        logger.error("slack: SLACK_BOT_TOKEN not configured")
        return SlackMessageResponse(success=False, error="SLACK_BOT_TOKEN not configured")
    
    # Redact secrets from evidence/diff before sending to Slack
    safe_evidence = redact_secrets(evidence, max_chars=2000)
    safe_diff = redact_secrets(dry_run_diff or "(no diff available)", max_chars=2000)
    safe_rollback = redact_secrets(rollback_plan or "(no rollback plan)", max_chars=1000)
    safe_command = redact_secrets(approval_payload.command, max_chars=500)
    
    # Severity emoji and color
    severity_map = {
        "high": {"emoji": ":red_circle:", "color": "#ff0000"},
        "medium": {"emoji": ":large_orange_circle:", "color": "#ffa500"},
        "low": {"emoji": ":large_green_circle:", "color": "#00ff00"},
    }
    severity = severity_map.get(risk_level, severity_map["medium"])
    
    # Build Block Kit message
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"{severity['emoji']} Leadsman Approval Required",
                "emoji": True,
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*Alert:* {alert_summary}\n"
                    f"*Session:* `{session_id}`\n"
                    f"*Risk Level:* {risk_level.upper()}"
                ),
            },
        },
        {"type": "divider"},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Root Cause Findings:*\n```{safe_evidence[:800]}```",
            },
        },
    ]
    
    # Add GitOps PR link or dry-run diff
    if gitops_pr_url:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*GitOps PR Created:*\n<{gitops_pr_url}|View Pull Request>\n\n"
                    "This resource is managed by Argo CD/Flux. Review and merge the PR "
                    "to apply the fix through the GitOps workflow."
                ),
            },
        })
    elif dry_run_diff:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Server-Side Dry-Run Diff:*\n```{safe_diff[:1000]}```",
            },
        })
    
    # Add rollback plan
    if rollback_plan:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Rollback Plan:*\n```{safe_rollback[:600]}```",
            },
        })
    
    # Add command preview (redacted)
    blocks.append({
        "type": "section",
        "text": {
            "type": "mrkdwn",
            "text": f"*Command:* `{safe_command}`",
        },
    })
    
    blocks.append({"type": "divider"})
    
    # Action buttons with approval payload embedded
    # Payload is serialized to JSON and base64-encoded to fit Slack's value limit
    import base64
    payload_json = approval_payload.model_dump_json()
    payload_b64 = base64.b64encode(payload_json.encode("utf-8")).decode("ascii")
    
    blocks.append({
        "type": "actions",
        "elements": [
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "✅ Approve"},
                "style": "primary",
                "action_id": "leadsman_approve",
                "value": payload_b64,
            },
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "❌ Deny"},
                "style": "danger",
                "action_id": "leadsman_deny",
                "value": payload_b64,
            },
        ],
    })
    
    # Post to Slack
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                "https://slack.com/api/chat.postMessage",
                headers={
                    "Authorization": f"Bearer {settings.SLACK_BOT_TOKEN}",
                    "Content-Type": "application/json; charset=utf-8",
                },
                json={
                    "channel": channel,
                    "blocks": blocks,
                    "text": f"Leadsman approval required: {alert_summary}",  # fallback text
                },
            )
            response.raise_for_status()
            data = response.json()
            
            if not data.get("ok"):
                error = data.get("error", "unknown Slack API error")
                logger.error(f"slack: chat.postMessage failed: {error}")
                return SlackMessageResponse(success=False, error=error)
            
            logger.info(
                f"slack: posted approval message channel={channel} ts={data.get('ts')} "
                f"session_id={session_id}"
            )
            
            return SlackMessageResponse(
                success=True,
                ts=data.get("ts"),
                channel=data.get("channel"),
            )
    
    except httpx.HTTPError as exc:
        logger.error(f"slack: HTTP error posting message: {exc}")
        return SlackMessageResponse(success=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - catch-all for Slack API failures
        logger.error(f"slack: unexpected error posting message: {exc}", exc_info=True)
        return SlackMessageResponse(success=False, error=str(exc))


async def update_slack_message(
    channel: str,
    ts: str,
    outcome: str,
    details: str,
) -> bool:
    """Update Slack approval message with execution outcome.
    
    Args:
        channel: Slack channel ID
        ts: Message timestamp from original post
        outcome: "approved", "denied", "executed", "failed"
        details: Outcome details (recovery status, error message, etc.)
    
    Returns:
        True if update succeeded
    """
    if not settings.SLACK_BOT_TOKEN:
        logger.error("slack: SLACK_BOT_TOKEN not configured")
        return False
    
    # Redact secrets from outcome details
    safe_details = redact_secrets(details, max_chars=1000)
    
    # Outcome emoji
    emoji_map = {
        "approved": ":white_check_mark:",
        "denied": ":x:",
        "executed": ":rocket:",
        "failed": ":warning:",
    }
    emoji = emoji_map.get(outcome, ":grey_question:")
    
    # Build update blocks
    blocks: list[dict[str, Any]] = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"{emoji} *{outcome.upper()}*\n{safe_details}",
            },
        },
    ]
    
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                "https://slack.com/api/chat.update",
                headers={
                    "Authorization": f"Bearer {settings.SLACK_BOT_TOKEN}",
                    "Content-Type": "application/json; charset=utf-8",
                },
                json={
                    "channel": channel,
                    "ts": ts,
                    "blocks": blocks,
                    "text": f"{outcome.upper()}: {safe_details}",
                },
            )
            response.raise_for_status()
            data = response.json()
            
            if not data.get("ok"):
                error = data.get("error", "unknown Slack API error")
                logger.error(f"slack: chat.update failed: {error}")
                return False
            
            logger.info(f"slack: updated message channel={channel} ts={ts} outcome={outcome}")
            return True
    
    except Exception as exc:  # noqa: BLE001 - catch-all for Slack API failures
        logger.error(f"slack: failed to update message: {exc}", exc_info=True)
        return False
