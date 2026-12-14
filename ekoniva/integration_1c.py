"""Export confirmed recommendations to the isolated local 1C REST mock."""

import json
import os
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException as HTTPClientError
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from . import database
from .auth import CONFIRM_ROLES, get_current_user

router = APIRouter(tags=["1C mock"])


class ExportDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")
    semen_code: Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")]
    quantity: Annotated[int, Field(strict=True, ge=1, le=100)]


class MockUnavailable(Exception):
    pass


def utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def send_application(payload):
    token = os.getenv("ONEC_SERVICE_TOKEN")
    if not token:
        raise MockUnavailable("Integration not configured")
    # Fixed internal Compose destination; no user-controlled URLs or redirects.
    conn = HTTPConnection("mock-1c", 8000, timeout=5)
    try:
        conn.request("POST", "/applications", body=json.dumps(payload).encode("utf-8"), headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {token}",
        })
        response = conn.getresponse()
        raw = response.read(16385)
        if response.status not in (200, 201) or len(raw) > 16384:
            raise MockUnavailable("Mock rejected the request")
        result = json.loads(raw)
        expected = "created" if response.status == 201 else "already_created"
        if (result["status"] != expected or result["cow_id"] != payload["cow_id"]
                or result["alert_ts"] != payload["alert_ts"]):
            raise ValueError("Invalid mock response")
        return expected, str(UUID(result["technician_task_id"])), str(UUID(result["semen_order_id"]))
    except (OSError, HTTPClientError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise MockUnavailable("Mock unavailable or invalid response") from error
    finally:
        conn.close()


def audit(conn, user, cow_id, alert_ts, outcome):
    conn.execute("""
        INSERT INTO audit_log (username, role, action, cow_id, alert_ts, outcome)
        VALUES (%s, %s, %s, %s, %s, %s)
    """, (user["username"], user["role"], "export_1c", cow_id, alert_ts, outcome))


@router.post("/alerts/{cow_id}/export-1c", responses={201: {"description": "Created"},
                    409: {"description": "Confirmation required or conflicting details"},
                    503: {"description": "Mock unavailable; retry the same request"}})
def export_1c(cow_id: Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")],
              alert_ts: AwareDatetime, details: ExportDetails, response: Response,
              user=Depends(get_current_user)):
    key = (cow_id, alert_ts)
    if user["role"] not in CONFIRM_ROLES:
        with database.connect() as conn:
            audit(conn, user, *key, "denied")
        raise HTTPException(403, "Permission denied")

    # Persist immutable intent before calling the external service. No network
    # call is made unless the alert exists and has been acknowledged.
    failure = None
    with database.connect() as conn:
        alert = conn.execute("""
            SELECT a.window_start, a.window_end, c.confirmed_by
            FROM alerts a LEFT JOIN alert_confirmations c USING (cow_id, alert_ts)
            WHERE a.cow_id = %s AND a.alert_ts = %s
        """, key).fetchone()
        if alert is None:
            failure = (404, "Alert not found", "not_found")
        elif alert[2] is None:
            failure = (409, "Confirm the alert first", "not_confirmed")
        elif not os.getenv("ONEC_SERVICE_TOKEN"):
            failure = (503, "Integration not configured", "unavailable")
        else:
            conn.execute("""
                INSERT INTO onec_exports (cow_id, alert_ts, window_start, window_end, semen_code, quantity)
                VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (cow_id, alert_ts) DO NOTHING
            """, (*key, alert[0], alert[1], details.semen_code, details.quantity))
            stored = conn.execute("""
                SELECT semen_code, quantity FROM onec_exports WHERE cow_id = %s AND alert_ts = %s
            """, key).fetchone()
            if stored != (details.semen_code, details.quantity):
                failure = (409, "Application already requested with different details", "conflict")
        if failure:
            audit(conn, user, *key, failure[2])
    if failure:
        raise HTTPException(failure[0], failure[1])

    # Serialize concurrent retries for the same alert. If the external service
    # committed but our transaction did not, the mock deduplicates the retry.
    with database.connect() as conn:
        row = conn.execute("""
            SELECT window_start, window_end, semen_code, quantity, technician_task_id, semen_order_id
            FROM onec_exports WHERE cow_id = %s AND alert_ts = %s FOR UPDATE
        """, key).fetchone()
        task_id, order_id = row[4:6]
        if task_id is not None:
            outcome = "already_created"
        else:
            payload = dict(cow_id=cow_id, alert_ts=utc(alert_ts), window_start=utc(row[0]),
                           window_end=utc(row[1]), semen_code=row[2], quantity=row[3])
            try:
                outcome, task_id, order_id = send_application(payload)
            except MockUnavailable:
                outcome = "unavailable"
            else:
                conn.execute("""
                    UPDATE onec_exports SET technician_task_id = %s, semen_order_id = %s, sent_at = NOW()
                    WHERE cow_id = %s AND alert_ts = %s
                """, (task_id, order_id, *key))
        audit(conn, user, *key, outcome)
    if outcome == "unavailable":
        raise HTTPException(503, "1C mock unavailable; retry with the same details")
    response.status_code = 201 if outcome == "created" else 200
    return {"status": outcome, "cow_id": cow_id, "alert_ts": utc(alert_ts),
            "technician_task_id": task_id, "semen_order_id": order_id}
