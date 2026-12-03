"""Structured SQL database service for FabCopilot alarm, parts, history, and escalation data."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from backend.config import DB_PATH

# Match equipment alarm codes regardless of surrounding Korean/English characters.
_ALARM_REGEX = re.compile(
    r"(?<![A-Za-z0-9_-])("
    r"NXDS-[A-Z]+-\d+"
    r"|MFC-[A-Z]+-\d+"
    r"|MFC_[A-Z0-9_]+"
    r"|ERR\d+"
    r"|WRN\d+"
    r"|AL\d+"
    r"|E-\d+"
    r"|W-\d+"
    r"|[EW]\d{3}"
    r")(?!([A-Za-z0-9_-]))",
    re.IGNORECASE,
)


def _normalize_alarm_code(raw_code: str) -> str:
    upper = raw_code.strip().upper()
    if upper.startswith("ERR") and upper[3:].isdigit():
        return f"Err{upper[3:]}"
    if upper.startswith("WRN") and upper[3:].isdigit():
        return f"Wrn{upper[3:]}"
    return upper


def parse_alarm_code(query: str) -> Optional[str]:
    """Extract and normalize an alarm code from a natural-language troubleshooting query."""
    if not query or not query.strip():
        return None
    match = _ALARM_REGEX.search(query)
    if not match:
        return None
    return _normalize_alarm_code(match.group(1))


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _empty_context(alarm_code: str) -> dict[str, Any]:
    return {
        "found": False,
        "alarm_code": alarm_code,
        "alarm_info": None,
        "maintenance_history": [],
        "recur_cnt": 0,
        "suspected_parts": [],
    }


def get_troubleshooting_context(
    alarm_code: str,
    db_path: Path = DB_PATH,
    days: int = 30,
) -> dict[str, Any]:
    """Fetch alarm metadata, BKM-prioritized history, 30-day recurrence count, and prioritized parts."""
    normalized_code = _normalize_alarm_code(alarm_code) if alarm_code else ""
    if not normalized_code or not Path(db_path).exists():
        return _empty_context(normalized_code)

    conn = _connect(Path(db_path))
    try:
        master_row = conn.execute(
            """
            SELECT
                alarm_code,
                equipment_type,
                manufacturer,
                model_series,
                alarm_name,
                severity,
                requires_loto,
                safety_hazard,
                description,
                manual_file,
                manual_page_hint
            FROM alarm_master
            WHERE LOWER(alarm_code) = LOWER(?)
            LIMIT 1;
            """,
            (normalized_code,),
        ).fetchone()

        if master_row is None:
            return _empty_context(normalized_code)

        alarm_info = dict(master_row)
        canonical_code = str(alarm_info["alarm_code"])

        history_rows = conn.execute(
            """
            SELECT
                history_id,
                alarm_code,
                equipment_id,
                fab_line,
                occurred_at,
                part_no_replaced,
                root_cause,
                action_taken,
                mttr_minutes,
                engineer_id,
                is_verified_bkm,
                resolved_status
            FROM maintenance_history
            WHERE alarm_code = ?
            ORDER BY is_verified_bkm DESC, occurred_at DESC
            LIMIT 5;
            """,
            (canonical_code,),
        ).fetchall()

        cutoff_dt = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        recur_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM maintenance_history
            WHERE alarm_code = ?
              AND occurred_at >= ?;
            """,
            (canonical_code, cutoff_dt),
        ).fetchone()
        recur_cnt = int(recur_row["cnt"]) if recur_row is not None else 0

        parts_rows = conn.execute(
            """
            SELECT
                apm.check_priority,
                apm.failure_probability,
                apm.verify_method,
                pi.part_no,
                pi.part_name,
                pi.stock_qty,
                pi.min_safety_stock,
                pi.lead_time_days,
                pi.unit_cost_usd,
                pi.warehouse_loc,
                CASE
                    WHEN pi.stock_qty <= 0 THEN 'OUT_OF_STOCK'
                    WHEN pi.stock_qty <= pi.min_safety_stock THEN 'LOW_STOCK'
                    ELSE 'AVAILABLE'
                END AS stock_status,
                COUNT(mh.history_id) AS replacement_count,
                ROUND(AVG(mh.mttr_minutes), 1) AS avg_mttr_min
            FROM alarm_part_mapping apm
            JOIN parts_inventory pi
                ON apm.part_no = pi.part_no
            LEFT JOIN maintenance_history mh
                ON mh.alarm_code = apm.alarm_code
               AND mh.part_no_replaced = pi.part_no
            WHERE apm.alarm_code = ?
            GROUP BY
                apm.check_priority,
                apm.failure_probability,
                apm.verify_method,
                pi.part_no,
                pi.part_name,
                pi.stock_qty,
                pi.min_safety_stock,
                pi.lead_time_days,
                pi.unit_cost_usd,
                pi.warehouse_loc
            ORDER BY apm.check_priority ASC, pi.part_no ASC;
            """,
            (canonical_code,),
        ).fetchall()

        return {
            "found": True,
            "alarm_code": canonical_code,
            "alarm_info": alarm_info,
            "maintenance_history": [dict(r) for r in history_rows],
            "recur_cnt": recur_cnt,
            "suspected_parts": [dict(r) for r in parts_rows],
        }
    finally:
        conn.close()


def _next_sequence_id(
    conn: sqlite3.Connection,
    table: str,
    id_column: str,
    prefix: str,
    year: int,
) -> str:
    rows = conn.execute(
        f"SELECT {id_column} FROM {table} WHERE {id_column} LIKE ?;",
        (f"{prefix}-{year}-%",),
    ).fetchall()
    max_seq = 0
    for row in rows:
        parts = str(row[0]).split("-")
        if len(parts) == 3 and parts[2].isdigit():
            max_seq = max(max_seq, int(parts[2]))
    return f"{prefix}-{year:04d}-{max_seq + 1:04d}"


def insert_maintenance_history(
    alarm_code: str,
    equipment_id: str,
    fab_line: str,
    root_cause: str,
    action_taken: str,
    mttr_minutes: int,
    engineer_id: str,
    part_no_replaced: Optional[str] = None,
    is_verified_bkm: int = 0,
    resolved_status: str = "CLOSED",
    occurred_at: Optional[str] = None,
    history_id: Optional[str] = None,
    db_path: Path = DB_PATH,
) -> str:
    """Insert a new maintenance history record and return its history_id."""
    now = datetime.now().replace(microsecond=0)
    timestamp = occurred_at or now.strftime("%Y-%m-%d %H:%M:%S")
    year = int(timestamp[:4]) if len(timestamp) >= 4 and timestamp[:4].isdigit() else now.year
    normalized_code = _normalize_alarm_code(alarm_code)

    conn = _connect(Path(db_path))
    try:
        row = conn.execute(
            "SELECT alarm_code FROM alarm_master WHERE LOWER(alarm_code) = LOWER(?);",
            (normalized_code,),
        ).fetchone()
        canonical_code = str(row["alarm_code"]) if row else normalized_code
        record_id = history_id or _next_sequence_id(
            conn, "maintenance_history", "history_id", "HIST", year
        )
        conn.execute(
            """
            INSERT INTO maintenance_history (
                history_id,
                alarm_code,
                equipment_id,
                fab_line,
                occurred_at,
                part_no_replaced,
                root_cause,
                action_taken,
                mttr_minutes,
                engineer_id,
                is_verified_bkm,
                resolved_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                record_id,
                canonical_code,
                equipment_id,
                fab_line,
                timestamp,
                part_no_replaced,
                root_cause,
                action_taken,
                int(mttr_minutes),
                engineer_id,
                int(bool(is_verified_bkm)),
                resolved_status,
            ),
        )
        conn.commit()
        return record_id
    finally:
        conn.close()


def log_escalation(
    alarm_code: str,
    equipment_id: str,
    escalation_level: str,
    reason: str,
    history_id: Optional[str] = None,
    status: str = "OPEN",
    created_at: Optional[str] = None,
    escalation_id: Optional[str] = None,
    db_path: Path = DB_PATH,
) -> str:
    """Record an engineering/vendor escalation event and return its escalation_id."""
    now = datetime.now().replace(microsecond=0)
    timestamp = created_at or now.strftime("%Y-%m-%d %H:%M:%S")
    year = int(timestamp[:4]) if len(timestamp) >= 4 and timestamp[:4].isdigit() else now.year
    normalized_code = _normalize_alarm_code(alarm_code)

    conn = _connect(Path(db_path))
    try:
        row = conn.execute(
            "SELECT alarm_code FROM alarm_master WHERE LOWER(alarm_code) = LOWER(?);",
            (normalized_code,),
        ).fetchone()
        canonical_code = str(row["alarm_code"]) if row else normalized_code
        record_id = escalation_id or _next_sequence_id(
            conn, "escalation_logs", "escalation_id", "ESC", year
        )
        conn.execute(
            """
            INSERT INTO escalation_logs (
                escalation_id,
                history_id,
                alarm_code,
                equipment_id,
                escalation_level,
                reason,
                created_at,
                status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                record_id,
                history_id,
                canonical_code,
                equipment_id,
                escalation_level,
                reason,
                timestamp,
                status,
            ),
        )
        conn.commit()
        return record_id
    finally:
        conn.close()


def check_db_health(db_path: Path = DB_PATH) -> dict[str, Any]:
    """Check SQLite DB connectivity and return core table counts."""
    path = Path(db_path)
    if not path.exists():
        return {"connected": False, "alarm_count": 0, "history_count": 0}
    conn = _connect(path)
    try:
        alarm_cnt = int(conn.execute("SELECT COUNT(*) FROM alarm_master;").fetchone()[0])
        hist_cnt = int(conn.execute("SELECT COUNT(*) FROM maintenance_history;").fetchone()[0])
        return {"connected": True, "alarm_count": alarm_cnt, "history_count": hist_cnt}
    except sqlite3.Error:
        return {"connected": False, "alarm_count": 0, "history_count": 0}
    finally:
        conn.close()


def get_recent_escalations(
    limit: int = 20, db_path: Path = DB_PATH
) -> list[dict[str, Any]]:
    """Return the most recent escalation_logs records."""
    path = Path(db_path)
    if not path.exists():
        return []
    conn = _connect(path)
    try:
        rows = conn.execute(
            """
            SELECT
                escalation_id,
                history_id,
                alarm_code,
                equipment_id,
                escalation_level,
                reason,
                created_at,
                status
            FROM escalation_logs
            ORDER BY created_at DESC, escalation_id DESC
            LIMIT ?;
            """,
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_alarm_stats(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    """Return per-alarm occurrence counts and average MTTR metrics."""
    path = Path(db_path)
    if not path.exists():
        return []
    conn = _connect(path)
    try:
        rows = conn.execute(
            """
            SELECT
                am.alarm_code,
                am.alarm_name,
                am.equipment_type,
                am.manufacturer,
                am.model_series,
                am.severity,
                am.requires_loto,
                COUNT(mh.history_id) AS total_occurrences,
                COALESCE(ROUND(AVG(mh.mttr_minutes), 1), 0.0) AS avg_mttr_min
            FROM alarm_master am
            LEFT JOIN maintenance_history mh
                ON am.alarm_code = mh.alarm_code
            GROUP BY
                am.alarm_code,
                am.alarm_name,
                am.equipment_type,
                am.manufacturer,
                am.model_series,
                am.severity,
                am.requires_loto
            ORDER BY total_occurrences DESC, am.alarm_code ASC;
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
