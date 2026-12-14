"""Local REST mock of a technician task and a semen order (FR-12)."""

import os
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

app = FastAPI(title="Ekoniva 1C mock", version="0.1.0")
bearer = HTTPBearer(auto_error=False)
Identifier = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")]


class Application(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cow_id: Identifier
    alert_ts: AwareDatetime
    window_start: AwareDatetime
    window_end: AwareDatetime
    semen_code: Identifier
    quantity: Annotated[int, Field(strict=True, ge=1, le=100)]

    @model_validator(mode="after")
    def check_window(self):
        if self.window_start > self.window_end:
            raise ValueError("Invalid window")
        return self


def require_service(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    expected = os.getenv("ONEC_SERVICE_TOKEN")
    if not expected:
        raise HTTPException(503, "Mock authentication not configured")
    if credentials is None or not secrets.compare_digest(
        credentials.credentials.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(401, "Invalid service credentials", headers={"WWW-Authenticate": "Bearer"})


def utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def connect():
    path = Path(os.getenv("ONEC_DB_PATH", "/demo/1c.sqlite"))
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                cow_id TEXT NOT NULL, alert_ts TEXT NOT NULL,
                window_start TEXT NOT NULL, window_end TEXT NOT NULL,
                semen_code TEXT NOT NULL, quantity INTEGER NOT NULL,
                task_id TEXT NOT NULL UNIQUE, order_id TEXT NOT NULL UNIQUE,
                PRIMARY KEY (cow_id, alert_ts)
            )
        """)
        conn.commit()
    except BaseException:
        conn.close()
        raise
    return conn


@app.get("/health")
def health():
    if not os.getenv("ONEC_SERVICE_TOKEN"):
        raise HTTPException(503, "Mock authentication not configured")
    try:
        with closing(connect()) as conn:
            conn.execute("SELECT 1").fetchone()
    except sqlite3.Error as error:
        raise HTTPException(503, "Mock storage unavailable") from error
    return {"status": "ok"}


@app.post("/applications", dependencies=[Depends(require_service)])
def create_application(application: Application, response: Response):
    key = (application.cow_id, utc(application.alert_ts))
    payload = (utc(application.window_start), utc(application.window_end),
               application.semen_code, application.quantity)
    try:
        with closing(connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM applications WHERE cow_id = ? AND alert_ts = ?", key
            ).fetchone()
            if existing is None:
                task_id, order_id = str(uuid4()), str(uuid4())
                conn.execute("INSERT INTO applications VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (*key, *payload, task_id, order_id))
                status = "created"
                response.status_code = 201
            else:
                if tuple(existing[name] for name in ("window_start", "window_end", "semen_code", "quantity")) != payload:
                    raise HTTPException(409, "Application already exists with different details")
                task_id, order_id = existing["task_id"], existing["order_id"]
                status = "already_created"
                response.status_code = 200
    except sqlite3.Error as error:
        raise HTTPException(503, "Mock storage unavailable") from error
    return {"status": status, "cow_id": key[0], "alert_ts": key[1],
            "technician_task_id": task_id, "semen_order_id": order_id}
