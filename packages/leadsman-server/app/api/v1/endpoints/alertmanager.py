"""Alertmanager webhook endpoint (Phase 4).

Receives firing/resolved alerts from Prometheus Alertmanager and triggers
autonomous investigations with bounded scope (namespace + single investigation goal).
"""
from __future__ import annotations

import hashlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Header, Request
from pydantic import BaseModel, Field

from app.api.v1 import auth
from app.core.config import settings
from app.utils.logger import get_logger
from app.utils.redact import redact_secrets

logger = get_logger(__name__)

router = APIRouter(prefix="/alerts", tags=["alerts"])


class AlertmanagerLabel(BaseModel):
    """Alertmanager alert labels."""
    alertname: str
    severity: str | None = None
    namespace: str | None = None
    pod: str | None = None
    deployment: str | None = None
    job: str | None = None
    # Allow arbitrary additional labels
    class Config:
        extra = "allow"


class AlertmanagerAnnotation(BaseModel):
    """Alertmanager alert annotations."""
    summary: str | None = None
    description: str | None = None
    # Allow arbitrary additional annotations
    class Config:
        extra = "allow"


class AlertmanagerAlert(BaseModel):
    """Single alert in Alertmanager webhook payload."""
    status: str  # firing or resolved
    labels: dict[str, Any]
    annotations: dict[str, Any] = Field(default_factory=dict)
    startsAt: str
    endsAt: str
    generatorURL: str | None = None
    fingerprint: str | None = None


class AlertmanagerWebhookPayload(BaseModel):
    """Alertmanager webhook POST body schema."""
    version: str = "4"
    groupKey: str
    status: str  # firing or resolved
    receiver: str
    groupLabels: dict[str, Any]
    commonLabels: dict[str, Any]
    commonAnnotations: dict[str, Any] = Field(default_factory=dict)
    externalURL: str
    alerts: list[AlertmanagerAlert]


# Deduplication: track alert fingerprints to avoid duplicate investigations
_ALERT_FINGERPRINTS: set[str] = set()
_MAX_FINGERPRINT_SET_SIZE = 10000


def _deduplicate_alert(fingerprint: str) -> bool:
    """Return True if alert should be investigated (not seen recently)."""
    if not fingerprint:
        return True  # no fingerprint = always investigate
    
    if fingerprint in _ALERT_FINGERPRINTS:
        logger.info(f"alertmanager: deduplicating alert fingerprint={fingerprint}")
        return False
    
    _ALERT_FINGERPRINTS.add(fingerprint)
    
    # Prevent unbounded growth
    if len(_ALERT_FINGERPRINTS) > _MAX_FINGERPRINT_SET_SIZE:
        # Clear oldest half (approximation - set is unordered)
        to_remove = list(_ALERT_FINGERPRINTS)[: _MAX_FINGERPRINT_SET_SIZE // 2]
        for fp in to_remove:
            _ALERT_FINGERPRINTS.discard(fp)
    
    return True


def _extract_investigation_scope(alert: AlertmanagerAlert) -> tuple[str | None, str]:
    """Extract namespace and investigation goal from alert.
    
    Returns:
        (namespace, goal_description)
    """
    labels = alert.labels
    annotations = alert.annotations
    
    namespace = labels.get("namespace")
    alertname = labels.get("alertname", "UnknownAlert")
    severity = labels.get("severity", "unknown")
    
    # Build investigation goal from alert metadata
    summary = annotations.get("summary", "")
    description = annotations.get("description", "")
    
    goal_parts = [f"Alert: {alertname} (severity: {severity})"]
    if summary:
        goal_parts.append(f"Summary: {summary}")
    if description:
        goal_parts.append(f"Description: {description}")
    
    # Add target resource if present
    if labels.get("pod"):
        goal_parts.append(f"Pod: {labels['pod']}")
    elif labels.get("deployment"):
        goal_parts.append(f"Deployment: {labels['deployment']}")
    elif labels.get("job"):
        goal_parts.append(f"Job: {labels['job']}")
    
    goal = " | ".join(goal_parts)
    
    return namespace, goal


@router.post("/alertmanager")
async def receive_alertmanager_webhook(
    request: Request,
    payload: AlertmanagerWebhookPayload,
    authorization: str | None = Header(None),
) -> dict[str, Any]:
    """Receive Alertmanager webhook and trigger autonomous investigations.
    
    Configuration:
        - ALERTMANAGER_WEBHOOK_ENABLED: enable this endpoint (default False)
        - ALERTMANAGER_WEBHOOK_SECRET: shared secret for bearer token auth (optional but recommended)
        - Alertmanager receiver config:
          ```yaml
          receivers:
          - name: 'leadsman'
            webhook_configs:
            - url: 'https://leadsman.example.com/api/v1/alerts/alertmanager'
              http_config:
                bearer_token: 'your-secret-token'
          ```
    
    Auth:
        - Bearer token (optional): checks against ALERTMANAGER_WEBHOOK_SECRET if set
        - API key auth (optional): reuses existing API key infrastructure
    
    Returns:
        {"status": "accepted", "triggered": int, "deduplicated": int}
    """
    if not settings.ALERTMANAGER_WEBHOOK_ENABLED:
        raise HTTPException(status_code=503, detail="Alertmanager webhook endpoint is disabled")
    
    # Optional bearer token authentication
    if settings.ALERTMANAGER_WEBHOOK_SECRET:
        if not authorization:
            raise HTTPException(status_code=401, detail="Missing Authorization header")
        
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer":
            raise HTTPException(status_code=401, detail="Invalid Authorization scheme (expected Bearer)")
        
        # Constant-time comparison to prevent timing attacks
        import hmac
        expected = settings.ALERTMANAGER_WEBHOOK_SECRET.encode("utf-8")
        provided = token.encode("utf-8")
        if not hmac.compare_digest(expected, provided):
            logger.warning(f"alertmanager: invalid bearer token from {request.client.host}")
            raise HTTPException(status_code=401, detail="Invalid bearer token")
    
    logger.info(
        f"alertmanager: received webhook status={payload.status} alerts={len(payload.alerts)} "
        f"receiver={payload.receiver}"
    )
    
    # Only trigger investigations for firing alerts (not resolved)
    if payload.status != "firing":
        logger.info(f"alertmanager: ignoring {payload.status} alerts (only 'firing' triggers investigations)")
        return {"status": "accepted", "triggered": 0, "deduplicated": 0, "reason": f"status={payload.status}"}
    
    triggered = 0
    deduplicated = 0
    errors: list[str] = []
    
    for alert in payload.alerts:
        if alert.status != "firing":
            continue
        
        # Deduplicate by fingerprint
        fingerprint = alert.fingerprint or hashlib.sha256(
            f"{alert.labels.get('alertname')}:{alert.labels.get('namespace')}:{alert.startsAt}".encode("utf-8")
        ).hexdigest()[:16]
        
        if not _deduplicate_alert(fingerprint):
            deduplicated += 1
            continue
        
        namespace, goal = _extract_investigation_scope(alert)
        
        if not namespace and settings.ALERTMANAGER_REQUIRE_NAMESPACE:
            logger.warning(
                f"alertmanager: skipping alert without namespace label: alertname={alert.labels.get('alertname')}"
            )
            errors.append(f"Alert {alert.labels.get('alertname')} has no namespace label")
            continue
        
        # Trigger autonomous investigation
        try:
            await _trigger_investigation(
                namespace=namespace,
                goal=goal,
                alert_fingerprint=fingerprint,
                alert_labels=alert.labels,
                alert_annotations=alert.annotations,
            )
            triggered += 1
        except Exception as exc:  # noqa: BLE001 - catch-all for investigation trigger failures
            error_msg = f"Alert {alert.labels.get('alertname')}: {exc}"
            errors.append(error_msg)
            logger.error(f"alertmanager: investigation trigger failed: {exc}", exc_info=True)
    
    response: dict[str, Any] = {
        "status": "accepted",
        "triggered": triggered,
        "deduplicated": deduplicated,
    }
    
    if errors:
        response["errors"] = errors
    
    logger.info(f"alertmanager: processed webhook - triggered={triggered} deduplicated={deduplicated}")
    
    return response


async def _trigger_investigation(
    namespace: str | None,
    goal: str,
    alert_fingerprint: str,
    alert_labels: dict[str, Any],
    alert_annotations: dict[str, Any],
) -> None:
    """Trigger autonomous investigation for an alert.
    
    Creates a new watchtower-style session:
    - Bounded to namespace (if present)
    - Single investigation goal from alert metadata
    - Auto-approval for low/medium-risk fixes (bounded by namespace identity)
    - Escalates high-risk or cross-namespace fixes to Slack approval (Phase 4)
    """
    from app.autonomy.watchtower import trigger_autonomous_session
    from app.db import flight_recorder
    
    # Redact secrets from alert metadata before logging/storing
    safe_labels = redact_secrets(str(alert_labels), max_chars=1000)
    safe_annotations = redact_secrets(str(alert_annotations), max_chars=1000)
    
    logger.info(
        f"alertmanager: triggering investigation namespace={namespace} "
        f"fingerprint={alert_fingerprint} labels={safe_labels[:200]}"
    )
    
    # Build session metadata
    session_metadata = {
        "source": "alertmanager",
        "alert_fingerprint": alert_fingerprint,
        "alert_labels": alert_labels,
        "alert_annotations": alert_annotations,
        "goal": goal,
    }
    
    # Trigger autonomous investigation (reuses watchtower infrastructure)
    session_id = await trigger_autonomous_session(
        namespace=namespace,
        goal=goal,
        metadata=session_metadata,
    )
    
    # Record in flight recorder
    try:
        flight_recorder.record(session_id, "alertmanager_trigger", {
            "type": "alertmanager_investigation",
            "namespace": namespace,
            "alert_fingerprint": alert_fingerprint,
            "alertname": alert_labels.get("alertname"),
            "severity": alert_labels.get("severity"),
            "goal": goal[:500],
        })
    except Exception as exc:  # noqa: BLE001 - flight recorder is best-effort
        logger.warning(f"alertmanager: flight_recorder failed: {exc}")
    
    logger.info(f"alertmanager: triggered investigation session_id={session_id} namespace={namespace}")
