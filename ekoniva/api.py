import os
from datetime import timedelta
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from psycopg import Error
from psycopg.rows import dict_row
from pydantic import AwareDatetime

from . import database, stream
from .accounts import read_accounts
from .auth import get_current_user, CONFIRM_ROLES
from .demo import load_run
from .integration_1c import router as onec_router

app = FastAPI(
    title="Ekoniva API",
    description="Cattle monitoring and estrus detection",
    version="0.1.0",
)
app.include_router(onec_router)
WEB = Path(__file__).with_name("web")
app.mount("/assets", StaticFiles(directory=WEB), name="assets")


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(WEB / "index.html")


@app.get("/workspace/config")
def workspace_config(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"named_accounts": bool(os.getenv("API_USERS_FILE"))}


@app.get("/workspace/session")
def workspace_session(response: Response, user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store"
    return {
        **user,
        "can_confirm": user["role"] in CONFIRM_ROLES,
        "mode": "replay" if os.getenv("DEMO_RUN_DIR") else "live",
    }


@app.get("/demo/run")
def demo_run(response: Response, user=Depends(get_current_user)):
    run_dir = os.getenv("DEMO_RUN_DIR")
    if not run_dir:
        raise HTTPException(status_code=503, detail="Запустите стенд с compose.demo.yaml.")
    try:
        run = load_run(Path(run_dir))
    except (OSError, ValueError, KeyError) as error:
        raise HTTPException(status_code=503, detail="Выгрузка демо недоступна. Проверьте лог сервиса demo.") from error
    response.headers["Cache-Control"] = "no-store"
    return {**run, "can_confirm": user["role"] in CONFIRM_ROLES}


@app.get("/health")
def health():
    named_path = os.getenv("API_USERS_FILE")
    if named_path:
        try:
            accounts = read_accounts(Path(named_path))
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=503, detail="Accounts not ready") from error
        if not accounts:
            raise HTTPException(status_code=503, detail="Accounts not ready")
    try:
        with database.connect() as conn:
            ready, = conn.execute(
                """
                SELECT to_regclass('public.cows') IS NOT NULL
                   AND to_regclass('public.readings') IS NOT NULL
                   AND to_regclass('public.alerts') IS NOT NULL
                   AND to_regclass('public.alert_confirmations') IS NOT NULL
                   AND to_regclass('public.audit_log') IS NOT NULL
                """
            ).fetchone()
    except Error:
        ready = False
    if not ready:
        raise HTTPException(status_code=503, detail="Database not ready")
    return {"status": "ok"}


@app.get("/alerts")
def alerts(user=Depends(get_current_user)):
    with database.connect() as conn:
        conn.row_factory = dict_row

        return conn.execute(
            """
            SELECT a.*, c.confirmed_by, c.confirmed_at
            FROM alerts a
            LEFT JOIN alert_confirmations c
                ON a.cow_id = c.cow_id
                AND a.alert_ts = c.alert_ts
            ORDER BY a.alert_ts DESC
            """
        ).fetchall()


@app.get("/cows/{cow_id}")
def cow_card(cow_id: str, user=Depends(get_current_user)):
    with database.connect() as conn:
        conn.row_factory = dict_row

        cow = conn.execute(
            "SELECT cow_id FROM cows WHERE cow_id = %s",
            (cow_id,),
        ).fetchone()

        if cow is None:
            raise HTTPException(
                status_code=404,
                detail="Cow not found",
            )

        readings = conn.execute(
            """
            SELECT *
            FROM readings
            WHERE cow_id = %s
            ORDER BY ts
            """,
            (cow_id,),
        ).fetchall()

        alerts = conn.execute(
            """
            SELECT *
            FROM alerts
            WHERE cow_id = %s
            ORDER BY alert_ts DESC
            """,
            (cow_id,),
        ).fetchall()

        return {
            "cow_id": cow_id,
            "readings": readings,
            "alerts": alerts,
        }


@app.get("/cows/{cow_id}/readings")
def recent_readings(cow_id: str, through: AwareDatetime, user=Depends(get_current_user)):
    with database.connect() as conn:
        conn.row_factory = dict_row
        return conn.execute(
            """
            SELECT ts, activity, rumination, quality_flag
            FROM readings
            WHERE cow_id = %s AND ts BETWEEN %s AND %s
            ORDER BY ts
            """,
            (cow_id, through - timedelta(hours=24), through),
        ).fetchall()


def write_audit(conn, user, cow_id, alert_ts, outcome):
    conn.execute(
        """
        INSERT INTO audit_log (
            username, role, action,
            cow_id, alert_ts, outcome
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (
            user["username"],
            user["role"],
            "confirm_alert",
            cow_id,
            alert_ts,
            outcome,
        ),
    )


@app.post("/alerts/{cow_id}/confirm")
def confirm_alert(
    cow_id: str,
    alert_ts: AwareDatetime,
    user=Depends(get_current_user),
):
    if user["role"] not in CONFIRM_ROLES:
        with database.connect() as conn:
            write_audit(
                conn, user, cow_id, alert_ts, "denied"
            )

        raise HTTPException(
            status_code=403,
            detail="Permission denied",
        )

    with database.connect() as conn:
        alert = conn.execute(
            """
            SELECT cow_id FROM alerts
            WHERE cow_id = %s AND alert_ts = %s
            """,
            (cow_id, alert_ts),
        ).fetchone()

        if alert is None:
            raise HTTPException(
                status_code=404,
                detail="Alert not found",
            )

        result = conn.execute(
            """
            INSERT INTO alert_confirmations (
                cow_id, alert_ts, confirmed_by
            )
            VALUES (%s, %s, %s)
            ON CONFLICT (cow_id, alert_ts)
                DO NOTHING
            RETURNING confirmed_by
            """,
            (cow_id, alert_ts, user["username"]),
        ).fetchone()

        outcome = (
            "success" if result else "already_confirmed"
        )
        if result is None:
            result = conn.execute(
                "SELECT confirmed_by FROM alert_confirmations WHERE cow_id = %s AND alert_ts = %s",
                (cow_id, alert_ts),
            ).fetchone()

        write_audit(
            conn, user, cow_id, alert_ts, outcome
        )

        return {
            "cow_id": cow_id,
            "status": outcome,
            "confirmed": True,
            "confirmed_by": result[0],
        }


@app.get("/audit")
def audit(user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(
            status_code=403,
            detail="Permission denied",
        )

    with database.connect() as conn:
        conn.row_factory = dict_row

        return conn.execute(
            """
            SELECT *
            FROM audit_log
            ORDER BY id DESC
            LIMIT 100
            """
        ).fetchall()


@app.get("/stream/health")
def stream_health(response: Response, user=Depends(get_current_user)):
    try:
        with database.connect() as conn:
            status = stream.health(conn, stream.utc_now())
    except Error:
        status = {"ready": False}
    if not status["ready"]:
        response.status_code = 503
    return status


def stream_snapshot(cow_id=None):
    with database.connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        now, = conn.execute("SELECT NOW()").fetchone()
        return now, stream.health(conn, now), stream.cow_statuses(conn, cow_id)


@app.get("/stream/cows/{cow_id}")
def stream_cow(cow_id: str, user=Depends(get_current_user)):
    now, status, rows = stream_snapshot(cow_id)
    if not rows:
        raise HTTPException(status_code=404, detail="Cow not registered in stream")
    cow, = stream.queue_rows(rows, now)
    del cow["rank"]
    return {"as_of": now, "stream": status, "cow": cow}


@app.get("/stream/queue")
def stream_queue(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    q: str = Query("", max_length=80),
    state: Literal["all", "open", "no_data", "pending"] = "all",
    user=Depends(get_current_user),
):
    now, status, rows = stream_snapshot()
    queue = stream.queue_rows(rows, now)
    query = q.strip().casefold()
    visible = [row for row in queue if query in row["cow_id"].casefold() and (
        state == "all"
        or (state == "open" and row["window_status"] == "open")
        or (state == "no_data" and row["status"] == "no_data")
        or (state == "pending" and row["alert_ts"] is not None and row["confirmed_by"] is None)
    )]
    return {
        "as_of": now, "stream": status, "total": len(visible),
        "summary": {
            "cows": len(queue),
            "open": sum(row["window_status"] == "open" for row in queue),
            "offline": sum(row["status"] == "no_data" for row in queue),
        },
        "items": visible[offset:offset + limit],
    }
