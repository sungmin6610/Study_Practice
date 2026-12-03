"""Initialize and seed the FabCopilot SQLite database and MySQL-compatible SQL dump."""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from backend.config import DATA_DIR, DB_PATH  # noqa: E402

DEFAULT_SQL_OUT_PATH: Path = DATA_DIR / "db" / "seed_fab_cs.sql"

TABLE_NAMES: tuple[str, ...] = (
    "alarm_master",
    "parts_inventory",
    "alarm_part_mapping",
    "maintenance_history",
    "escalation_logs",
)

DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE alarm_master (
        alarm_code VARCHAR(32) PRIMARY KEY,
        equipment_type VARCHAR(64) NOT NULL,
        manufacturer VARCHAR(64) NOT NULL,
        model_series VARCHAR(64) NOT NULL,
        alarm_name VARCHAR(128) NOT NULL,
        severity VARCHAR(16) NOT NULL,
        requires_loto TINYINT NOT NULL,
        safety_hazard VARCHAR(128) NOT NULL,
        description TEXT NOT NULL,
        manual_file VARCHAR(64) NOT NULL,
        manual_page_hint INT NOT NULL
    )
    """.strip(),
    """
    CREATE TABLE parts_inventory (
        part_no VARCHAR(64) PRIMARY KEY,
        part_name VARCHAR(128) NOT NULL,
        manufacturer VARCHAR(64) NOT NULL,
        model_series VARCHAR(64) NOT NULL,
        stock_qty INT NOT NULL,
        min_safety_stock INT NOT NULL,
        lead_time_days INT NOT NULL,
        unit_cost_usd DECIMAL(10, 2) NOT NULL,
        warehouse_loc VARCHAR(64) NOT NULL
    )
    """.strip(),
    """
    CREATE TABLE alarm_part_mapping (
        mapping_id INT PRIMARY KEY,
        alarm_code VARCHAR(32) NOT NULL,
        part_no VARCHAR(64) NOT NULL,
        check_priority INT NOT NULL,
        failure_probability DECIMAL(4, 2) NOT NULL,
        verify_method TEXT NOT NULL,
        FOREIGN KEY (alarm_code) REFERENCES alarm_master(alarm_code),
        FOREIGN KEY (part_no) REFERENCES parts_inventory(part_no)
    )
    """.strip(),
    """
    CREATE TABLE maintenance_history (
        history_id VARCHAR(32) PRIMARY KEY,
        alarm_code VARCHAR(32) NOT NULL,
        equipment_id VARCHAR(64) NOT NULL,
        fab_line VARCHAR(32) NOT NULL,
        occurred_at VARCHAR(32) NOT NULL,
        part_no_replaced VARCHAR(64),
        root_cause TEXT NOT NULL,
        action_taken TEXT NOT NULL,
        mttr_minutes INT NOT NULL,
        engineer_id VARCHAR(32) NOT NULL,
        is_verified_bkm TINYINT NOT NULL DEFAULT 0,
        resolved_status VARCHAR(32) NOT NULL,
        FOREIGN KEY (alarm_code) REFERENCES alarm_master(alarm_code),
        FOREIGN KEY (part_no_replaced) REFERENCES parts_inventory(part_no)
    )
    """.strip(),
    """
    CREATE TABLE escalation_logs (
        escalation_id VARCHAR(32) PRIMARY KEY,
        history_id VARCHAR(32),
        alarm_code VARCHAR(32) NOT NULL,
        equipment_id VARCHAR(64) NOT NULL,
        escalation_level VARCHAR(16) NOT NULL,
        reason TEXT NOT NULL,
        created_at VARCHAR(32) NOT NULL,
        status VARCHAR(32) NOT NULL,
        FOREIGN KEY (history_id) REFERENCES maintenance_history(history_id)
    )
    """.strip(),
)

ALARM_MASTER_ROWS: list[tuple[Any, ...]] = [
    # SMC HRS Chiller (3)
    (
        "AL01",
        "Chiller",
        "SMC",
        "HRS",
        "Circulating Fluid Low Level",
        "HIGH",
        0,
        "Slip hazard / Coolant leak",
        "Tank circulating fluid level dropped below float switch minimum threshold.",
        "SMC_HRS.pdf",
        42,
    ),
    (
        "AL02",
        "Chiller",
        "SMC",
        "HRS",
        "High Discharge Pressure",
        "CRITICAL",
        1,
        "High voltage / Refrigerant pressure",
        "Refrigeration circuit discharge pressure exceeded safety cutoff limit.",
        "SMC_HRS.pdf",
        38,
    ),
    (
        "AL21",
        "Chiller",
        "SMC",
        "HRS",
        "DC Fuse Blown / DC 퓨즈 단선",
        "CRITICAL",
        1,
        "High voltage DC bus / Electrical shock",
        "Internal DC link fuse opened due to inverter or pump motor overcurrent fault.",
        "SMC_HRS.pdf",
        46,
    ),
    # Pfeiffer HiPace Turbopump (3)
    (
        "Err006",
        "Turbopump",
        "Pfeiffer",
        "HiPace",
        "Drive Unit Overtemperature / Electronic Fault",
        "CRITICAL",
        1,
        "High-speed rotating rotor / 48V-208V Drive hazard",
        "TC 400 electronic drive unit reported thermal or phase fault during turbopump operation.",
        "Pfeiffer_HiPace.pdf",
        58,
    ),
    (
        "W010",
        "Turbopump",
        "Pfeiffer",
        "HiPace",
        "Forevacuum Pressure High Warning",
        "MEDIUM",
        0,
        "Process vacuum degradation",
        "Backing pressure exceeded warning threshold while rotor at nominal speed.",
        "Pfeiffer_HiPace.pdf",
        54,
    ),
    (
        "E017",
        "Turbopump",
        "Pfeiffer",
        "HiPace",
        "Rotor Speed Drop Fault",
        "CRITICAL",
        1,
        "High-energy kinetic rotor hazard",
        "Turbopump failed to maintain nominal rotation speed under gas load.",
        "Pfeiffer_HiPace.pdf",
        61,
    ),
    # Edwards nXDS Dry Pump (3)
    (
        "NXDS-FLT-03",
        "Dry Pump",
        "Edwards",
        "nXDS",
        "Motor Overcurrent / Scroll Overload",
        "CRITICAL",
        1,
        "480V/208V Electrical hazard / Scroll lock",
        "Inverter detected sustained phase overcurrent indicating mechanical scroll drag.",
        "Edwards_nXDS.pdf",
        33,
    ),
    (
        "NXDS-WRN-04",
        "Dry Pump",
        "Edwards",
        "nXDS",
        "Exhaust Pressure High / Tip Seal Wear",
        "MEDIUM",
        0,
        "Process exhaust backpressure",
        "Tip seal dust accumulation or exhaust restriction increased foreline pressure.",
        "Edwards_nXDS.pdf",
        29,
    ),
    (
        "NXDS-FLT-09",
        "Dry Pump",
        "Edwards",
        "nXDS",
        "Inverter Overtemperature",
        "HIGH",
        1,
        "Electrical energy / Fan pinch hazard",
        "Pump controller heatsink exceeded thermal trip threshold due to cooling loss.",
        "Edwards_nXDS.pdf",
        35,
    ),
    # MKS 1479A MFC (3)
    (
        "MFC-ZERO-01",
        "MFC",
        "MKS",
        "1479A",
        "Zero-Point Drift Out of Spec",
        "MEDIUM",
        0,
        "Gas dosing inaccuracy",
        "Sensor zero reading drifted beyond +/-1.0% full scale at zero flow.",
        "MKS_1479A.pdf",
        21,
    ),
    (
        "MFC-VAL-02",
        "MFC",
        "MKS",
        "1479A",
        "Control Valve Flow Deviation",
        "HIGH",
        1,
        "Hazardous process gas line isolation",
        "Measured mass flow failed to track setpoint due to proportional valve binding.",
        "MKS_1479A.pdf",
        25,
    ),
    (
        "MFC-COM-03",
        "MFC",
        "MKS",
        "1479A",
        "Digital Bus Communication Timeout",
        "LOW",
        0,
        "Loss of remote telemetry",
        "Host controller lost RS-485/DeviceNet heartbeat response from MFC electronics.",
        "MKS_1479A.pdf",
        18,
    ),
]

PARTS_INVENTORY_ROWS: list[tuple[Any, ...]] = [
    # SMC HRS (3): AVAILABLE, LOW_STOCK, OUT_OF_STOCK
    ("PT-CHL-001", "Level Switch Float Assembly", "SMC", "HRS", 6, 2, 3, 145.00, "FAB1-WH-A1"),
    ("PT-CHL-002", "Magnetic Circulating Pump Seal Kit", "SMC", "HRS", 1, 2, 7, 380.00, "FAB1-WH-A2"),
    ("PT-CHL-003", "Auto-Fill Solenoid Valve 24VDC", "SMC", "HRS", 0, 2, 14, 210.00, "FAB1-WH-A3"),
    # Pfeiffer HiPace (3): AVAILABLE, OUT_OF_STOCK (PT-TMP-002), LOW_STOCK
    ("PT-TMP-001", "Forced Air Cooling Fan Unit 24V", "Pfeiffer", "HiPace", 5, 2, 4, 135.00, "FAB1-WH-B1"),
    ("PT-TMP-002", "TC 400 Drive Electronics Module", "Pfeiffer", "HiPace", 0, 2, 10, 1650.00, "FAB1-WH-B2"),
    ("PT-TMP-003", "Hybrid Ceramic Bearing Cartridge", "Pfeiffer", "HiPace", 1, 2, 7, 920.00, "FAB1-WH-B3"),
    # Edwards nXDS (3): AVAILABLE, LOW_STOCK, OUT_OF_STOCK
    ("PT-DRY-001", "nXDS Tip Seal & Bearing Service Kit", "Edwards", "nXDS", 5, 2, 4, 490.00, "FAB1-WH-C1"),
    ("PT-DRY-002", "Exhaust Silencer & Filter Element", "Edwards", "nXDS", 2, 3, 6, 175.00, "FAB1-WH-C2"),
    ("PT-DRY-003", "Brushless DC Inverter Drive PCB", "Edwards", "nXDS", 0, 1, 21, 1280.00, "FAB1-WH-C3"),
    # MKS 1479A (3): AVAILABLE, LOW_STOCK, OUT_OF_STOCK
    ("PT-MFC-001", "Kalrez Elastomer O-Ring Seal Kit", "MKS", "1479A", 12, 4, 2, 85.00, "FAB1-WH-D1"),
    ("PT-MFC-002", "Proportional Valve Actuator Coil", "MKS", "1479A", 1, 2, 12, 540.00, "FAB1-WH-D2"),
    ("PT-MFC-003", "Sensor Bridge & DAC Control Board", "MKS", "1479A", 0, 1, 18, 760.00, "FAB1-WH-D3"),
]

ALARM_PART_MAPPING_ROWS: list[tuple[Any, ...]] = [
    # AL01 (SMC HRS)
    (1, "AL01", "PT-CHL-001", 1, 0.55, "Measure float switch continuity across open/closed states with DMM."),
    (2, "AL01", "PT-CHL-002", 2, 0.30, "Inspect circulating pump seal housing for coolant weeping under 2 bar."),
    (3, "AL01", "PT-CHL-003", 3, 0.15, "Apply 24VDC test signal to auto-fill solenoid and check inline strainer."),
    # Err006 (Pfeiffer HiPace) -> includes PT-TMP-002 OUT_OF_STOCK
    (4, "Err006", "PT-TMP-001", 1, 0.45, "Verify 24V cooling fan tachometer RPM and airflow clearance on TC 400."),
    (5, "Err006", "PT-TMP-002", 2, 0.35, "Check TC 400 drive DC link voltage and MOSFET stage thermal fault log."),
    (6, "Err006", "PT-TMP-003", 3, 0.20, "Inspect drive current waveform for elevated bearing friction drag."),
    # Remaining 10 alarms
    (7, "AL02", "PT-CHL-003", 1, 0.60, "Verify condenser cooling water bypass valve actuation."),
    (8, "AL02", "PT-CHL-002", 2, 0.40, "Inspect pump cavitation or restricted return flow."),
    (9, "AL21", "PT-CHL-002", 1, 0.85, "After LOTO and DC bus discharge, check DC fuse continuity and pump motor insulation."),
    (10, "W010", "PT-DRY-002", 1, 0.65, "Measure backing line exhaust filter differential pressure."),
    (11, "W010", "PT-TMP-003", 2, 0.35, "Check turbopump lower bearing acoustic signature during coast-down."),
    (12, "E017", "PT-TMP-002", 1, 0.55, "Inspect TC 400 drive output stage and DC bus stability."),
    (13, "E017", "PT-TMP-003", 2, 0.45, "Measure rotor spin-up current slope to detect bearing drag."),
    (14, "NXDS-FLT-03", "PT-DRY-001", 1, 0.65, "Rotate scroll shaft manually after LOTO to detect tip-seal binding."),
    (15, "NXDS-FLT-03", "PT-DRY-003", 2, 0.35, "Measure inverter IGBT phase-to-phase resistance after LOTO."),
    (16, "NXDS-WRN-04", "PT-DRY-001", 1, 0.70, "Inspect scroll tip seal wear thickness and polymer dust buildup."),
    (17, "NXDS-WRN-04", "PT-DRY-002", 2, 0.30, "Check exhaust silencer filter pressure drop at full gas ballast."),
    (18, "NXDS-FLT-09", "PT-DRY-003", 1, 0.75, "Read inverter heatsink NTC thermistor value and inspect cooling fins."),
    (19, "MFC-ZERO-01", "PT-MFC-001", 1, 0.60, "Helium leak-check inlet/outlet VCR O-ring seals before zero calibration."),
    (20, "MFC-VAL-02", "PT-MFC-002", 1, 0.70, "Measure proportional valve coil resistance and inspect plunger travel."),
    (21, "MFC-COM-03", "PT-MFC-003", 1, 0.85, "Verify RS-485/DeviceNet termination resistance (120 ohm) and transceiver."),
]

# Tuple format:
# (days_ago, alarm_code, eq_id, fab_line, part_no, root_cause, action, mttr, eng_id, is_verified_bkm, status)
# Total: 45 rows
_HISTORY_BLUEPRINT: list[tuple[int, str, str, str, str | None, str, str, int, str, int, str]] = [
    # AL01 (5 rows): newer non-BKM (2d ago) + older verified BKM (22d ago) to test BKM priority ordering
    (2, "AL01", "CHL-01", "FAB1-ETCH", None, "Minor evaporation over 4-week run", "Topped up DI/EG coolant to MAX mark and cleared alarm", 20, "ENG-105", 0, "CLOSED"),
    (22, "AL01", "CHL-02", "FAB1-ETCH", "PT-CHL-001", "Float switch jammed by DI scale", "BKM: Flushed tank, replaced PT-CHL-001 float switch, calibrated level", 45, "ENG-101", 1, "CLOSED"),
    (40, "AL01", "CHL-03", "FAB1-CVD", "PT-CHL-002", "Pump mechanical seal weeping", "Replaced magnetic pump seal kit and ran 30-min leak test", 90, "ENG-102", 0, "CLOSED"),
    (55, "AL01", "CHL-04", "FAB1-PVD", "PT-CHL-003", "Auto-fill solenoid valve stuck closed", "Replaced PT-CHL-003 valve and cleaned inline strainer", 115, "ENG-104", 0, "CLOSED"),
    (75, "AL01", "CHL-01", "FAB1-ETCH", "PT-CHL-001", "Reed switch intermittent open", "BKM: Replaced level switch assembly and sealed harness", 40, "ENG-103", 1, "CLOSED"),
    # Err006 (6 rows): 4 within last 30 days (days_ago <= 30) + 2 older (> 30 days)
    (3, "Err006", "TMP-02", "FAB1-CVD", "PT-TMP-001", "Cooling fan seized from dust accumulation", "LOTO applied; replaced 24V cooling fan unit PT-TMP-001", 45, "ENG-104", 1, "CLOSED"),
    (8, "Err006", "TMP-04", "FAB1-ETCH", "PT-TMP-002", "TC 400 MOSFET stage overtemperature trip", "LOTO applied; awaiting PT-TMP-002 replacement (stockout)", 160, "ENG-103", 0, "ESCALATED"),
    (15, "Err006", "TMP-01", "FAB1-ETCH", "PT-TMP-002", "TC 400 drive DC bus fault", "LOTO applied; swapped TC 400 drive electronics module", 80, "ENG-101", 1, "CLOSED"),
    (24, "Err006", "TMP-05", "FAB1-PVD", "PT-TMP-003", "Bearing cage wear increasing drive current", "LOTO applied; vented chamber and replaced bearing cartridge", 190, "ENG-102", 0, "CLOSED"),
    (46, "Err006", "TMP-03", "FAB1-PVD", "PT-TMP-001", "Fan tachometer signal lost", "LOTO applied; replaced cooling fan unit and cleaned shroud", 55, "ENG-105", 0, "CLOSED"),
    (72, "Err006", "TMP-01", "FAB1-ETCH", "PT-TMP-003", "Dry hybrid bearing generating excess heat", "LOTO applied; replaced PT-TMP-003 and verified 900 Hz lock", 170, "ENG-101", 0, "CLOSED"),
    # AL02 (3 rows)
    (10, "AL02", "CHL-02", "FAB1-ETCH", "PT-CHL-003", "Condenser cooling water valve stuck", "LOTO applied; replaced solenoid valve and verified pressure", 105, "ENG-101", 1, "CLOSED"),
    (34, "AL02", "CHL-04", "FAB1-PVD", "PT-CHL-002", "Low coolant circulation causing head pressure spike", "LOTO applied; replaced pump seal kit and bled air", 95, "ENG-102", 0, "CLOSED"),
    (60, "AL02", "CHL-01", "FAB1-ETCH", None, "Facility PCW supply valve partially closed", "LOTO applied; restored facility PCW valve and reset trip", 55, "ENG-105", 0, "CLOSED"),
    # AL21 (3 rows)
    (12, "AL21", "CHL-05", "FAB1-CMP", "PT-CHL-002", "DC bus surge from seized pump stator", "LOTO & discharge verified; replaced DC fuse and pump seal kit", 120, "ENG-103", 1, "CLOSED"),
    (42, "AL21", "CHL-03", "FAB1-CVD", "PT-CHL-002", "Shorted pump winding tripped DC fuse", "LOTO & discharge verified; rebuilt pump with PT-CHL-002", 115, "ENG-101", 0, "CLOSED"),
    (68, "AL21", "CHL-06", "FAB1-DIFF", "PT-CHL-002", "Seal failure leaked fluid into stator", "LOTO & discharge verified; replaced seal kit and DC fuse", 135, "ENG-104", 0, "CLOSED"),
    # W010 (3 rows)
    (9, "W010", "TMP-01", "FAB1-ETCH", "PT-DRY-002", "Clogged backing pump exhaust filter", "Replaced exhaust filter element; foreline dropped to 4 Pa", 35, "ENG-102", 1, "CLOSED"),
    (38, "W010", "TMP-03", "FAB1-PVD", "PT-DRY-002", "Condensate fouling in exhaust silencer", "Replaced PT-DRY-002 and purged N2 ballast", 40, "ENG-105", 0, "CLOSED"),
    (80, "W010", "TMP-02", "FAB1-CVD", "PT-TMP-003", "Lower bearing drag raising foreline load", "Scheduled PM bearing cartridge swap", 150, "ENG-101", 0, "CLOSED"),
    # E017 (3 rows)
    (14, "E017", "TMP-03", "FAB1-PVD", "PT-TMP-002", "TC 400 MOSFET stage degradation", "LOTO applied; swapped TC 400 drive electronics module", 80, "ENG-105", 1, "CLOSED"),
    (44, "E017", "TMP-01", "FAB1-ETCH", "PT-TMP-002", "DC bus capacitor ripple fault", "LOTO applied; replaced PT-TMP-002 and verified 900 Hz lock", 75, "ENG-104", 0, "CLOSED"),
    (85, "E017", "TMP-04", "FAB1-ETCH", "PT-TMP-003", "Bearing drag prevented reaching nominal rpm", "LOTO applied; replaced bearing cartridge and tested ramp", 170, "ENG-101", 0, "CLOSED"),
    # NXDS-FLT-03 (5 rows)
    (4, "NXDS-FLT-03", "DRY-06", "FAB1-CVD", "PT-DRY-003", "Seized scroll damaged inverter IGBT stage", "LOTO applied; escalated for vendor overhaul & inverter swap", 260, "ENG-103", 0, "ESCALATED"),
    (19, "NXDS-FLT-03", "DRY-02", "FAB1-CVD", "PT-DRY-001", "Delaminated tip seal wedged fixed scroll", "LOTO applied; stripped scroll and installed PT-DRY-001 kit", 210, "ENG-104", 1, "CLOSED"),
    (37, "NXDS-FLT-03", "DRY-05", "FAB1-ETCH", "PT-DRY-001", "Heavy byproduct accumulation locking rotor", "LOTO applied; cleaned chamber and replaced tip seals", 225, "ENG-102", 0, "CLOSED"),
    (62, "NXDS-FLT-03", "DRY-01", "FAB1-ETCH", "PT-DRY-003", "Current sense shunt failure on inverter", "LOTO applied; replaced inverter drive PCB", 95, "ENG-101", 0, "CLOSED"),
    (95, "NXDS-FLT-03", "DRY-04", "FAB1-PVD", "PT-DRY-001", "Scroll tip seal debris binding rotor", "LOTO applied; rebuilt scroll with tip seal kit", 195, "ENG-105", 0, "CLOSED"),
    # NXDS-WRN-04 (4 rows)
    (11, "NXDS-WRN-04", "DRY-01", "FAB1-ETCH", "PT-DRY-001", "Tip seal PTFE wear beyond service interval", "Installed nXDS tip seal service kit and vacuum tested", 140, "ENG-102", 1, "CLOSED"),
    (33, "NXDS-WRN-04", "DRY-02", "FAB1-CVD", "PT-DRY-001", "Process polymer buildup on scroll tips", "Replaced tip seals and cleaned scroll flutes", 155, "ENG-103", 0, "CLOSED"),
    (58, "NXDS-WRN-04", "DRY-04", "FAB1-PVD", "PT-DRY-002", "Exhaust silencer media saturated", "Replaced PT-DRY-002 filter and verified ultimate pressure", 30, "ENG-105", 0, "CLOSED"),
    (88, "NXDS-WRN-04", "DRY-03", "FAB1-DIFF", "PT-DRY-002", "Backpressure spike from clogged exhaust", "Replaced exhaust filter element", 35, "ENG-101", 0, "CLOSED"),
    # NXDS-FLT-09 (4 rows)
    (16, "NXDS-FLT-09", "DRY-03", "FAB1-DIFF", "PT-DRY-003", "Inverter thermistor drift / heatsink trip", "LOTO applied; replaced PT-DRY-003 drive PCB", 90, "ENG-105", 1, "CLOSED"),
    (48, "NXDS-FLT-09", "DRY-04", "FAB1-PVD", "PT-DRY-003", "Failed internal driver cooling circuit", "LOTO applied; replaced inverter PCB and cleaned ducts", 100, "ENG-104", 0, "CLOSED"),
    (74, "NXDS-FLT-09", "DRY-01", "FAB1-ETCH", None, "Enclosure cabinet filter mat blocked airflow", "LOTO applied; cleaned cabinet intake filter and reset", 25, "ENG-102", 0, "CLOSED"),
    (102, "NXDS-FLT-09", "DRY-02", "FAB1-CVD", None, "Ambient cabinet fan tripped breaker", "LOTO applied; reset fan breaker and cleared dust", 30, "ENG-101", 0, "CLOSED"),
    # MFC-ZERO-01 (3 rows)
    (6, "MFC-ZERO-01", "MFC-01", "FAB1-ETCH", "PT-MFC-001", "Elastomer O-ring micro-leak at fitting", "Replaced O-ring kit, helium leak checked, and re-zeroed", 40, "ENG-101", 1, "CLOSED"),
    (39, "MFC-ZERO-01", "MFC-04", "FAB1-CVD", "PT-MFC-001", "Thermal seal permeation drift", "Replaced PT-MFC-001 and calibrated zero point", 45, "ENG-103", 0, "CLOSED"),
    (70, "MFC-ZERO-01", "MFC-02", "FAB1-DIFF", None, "Ambient temperature shift after PM", "Executed N2 purge and auto-zero calibration", 20, "ENG-105", 0, "CLOSED"),
    # MFC-VAL-02 (3 rows)
    (13, "MFC-VAL-02", "MFC-03", "FAB1-ETCH", "PT-MFC-002", "Proportional valve coil shorted", "LOTO & N2 purge; replaced proportional valve coil", 75, "ENG-102", 1, "CLOSED"),
    (45, "MFC-VAL-02", "MFC-05", "FAB1-CVD", "PT-MFC-002", "Valve plunger binding from gas residue", "LOTO & N2 purge; replaced PT-MFC-002 actuator assembly", 85, "ENG-104", 0, "CLOSED"),
    (78, "MFC-VAL-02", "MFC-01", "FAB1-ETCH", "PT-MFC-001", "Swollen seat O-ring restricting orifice", "LOTO & N2 purge; replaced PT-MFC-001 seal kit", 55, "ENG-101", 0, "CLOSED"),
    # MFC-COM-03 (3 rows)
    (18, "MFC-COM-03", "MFC-02", "FAB1-DIFF", "PT-MFC-003", "RS-485 transceiver ESD damage", "Replaced PT-MFC-003 control board and verified node ID", 65, "ENG-103", 1, "CLOSED"),
    (52, "MFC-COM-03", "MFC-06", "FAB1-PVD", "PT-MFC-003", "DAC/bus controller intermittent watchdog", "Replaced sensor bridge & DAC board and ran loop test", 70, "ENG-105", 0, "CLOSED"),
    (92, "MFC-COM-03", "MFC-04", "FAB1-CVD", None, "Loose DeviceNet drop cable connector", "Reseated bus connector and verified 500 kbps comms", 20, "ENG-104", 0, "CLOSED"),
]


def _build_maintenance_history_rows(ref_now: datetime | None = None) -> list[tuple[Any, ...]]:
    now = ref_now or datetime.now().replace(microsecond=0)
    rows: list[tuple[Any, ...]] = []
    for idx, item in enumerate(_HISTORY_BLUEPRINT, start=1):
        (
            days_ago,
            alarm_code,
            eq_id,
            fab_line,
            part_no,
            root_cause,
            action,
            mttr,
            eng_id,
            is_bkm,
            status,
        ) = item
        dt = now - timedelta(days=days_ago)
        history_id = f"HIST-{dt.year:04d}-{idx:04d}"
        occurred_at = dt.strftime("%Y-%m-%d %H:%M:%S")
        rows.append(
            (
                history_id,
                alarm_code,
                eq_id,
                fab_line,
                occurred_at,
                part_no,
                root_cause,
                action,
                mttr,
                eng_id,
                is_bkm,
                status,
            )
        )
    return rows


def _build_escalation_rows(history_rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    err006_hist = next(r for r in history_rows if r[1] == "Err006" and r[11] == "ESCALATED")
    nxds_hist = next(r for r in history_rows if r[1] == "NXDS-FLT-03" and r[11] == "ESCALATED")
    return [
        (
            "ESC-2026-0001",
            err006_hist[0],
            "Err006",
            err006_hist[2],
            "L2_VENDOR",
            "PT-TMP-002 stock depleted (OUT_OF_STOCK, lead time 10d); emergency vendor consignment requested.",
            err006_hist[4],
            "OPEN",
        ),
        (
            "ESC-2026-0002",
            nxds_hist[0],
            "NXDS-FLT-03",
            nxds_hist[2],
            "L3_FAB_ENG",
            "Repeated scroll seizure damaged inverter IGBT stage (PT-DRY-003 out of stock); LOTO locked out.",
            nxds_hist[4],
            "IN_PROGRESS",
        ),
    ]


def _sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return str(value)
    escaped = str(value).replace("'", "''")
    return f"'{escaped}'"


def _export_mysql_seed_sql(
    sql_out_path: Path,
    history_rows: list[tuple[Any, ...]],
    escalation_rows: list[tuple[Any, ...]],
) -> None:
    lines: list[str] = [
        "-- FabCopilot MySQL-compatible seed dump",
        "-- Generated automatically by scripts/seed_fab_db.py",
        "",
        "SET FOREIGN_KEY_CHECKS = 0;",
        "",
    ]

    for table in reversed(TABLE_NAMES):
        lines.append(f"DROP TABLE IF EXISTS {table};")
    lines.append("")

    for ddl in DDL_STATEMENTS:
        lines.append(f"{ddl};")
        lines.append("")

    datasets: tuple[tuple[str, list[tuple[Any, ...]]], ...] = (
        ("alarm_master", ALARM_MASTER_ROWS),
        ("parts_inventory", PARTS_INVENTORY_ROWS),
        ("alarm_part_mapping", ALARM_PART_MAPPING_ROWS),
        ("maintenance_history", history_rows),
        ("escalation_logs", escalation_rows),
    )

    for table, rows in datasets:
        for row in rows:
            values_sql = ", ".join(_sql_literal(val) for val in row)
            lines.append(f"INSERT INTO {table} VALUES ({values_sql});")
        lines.append("")

    lines.append("SET FOREIGN_KEY_CHECKS = 1;")
    lines.append("")

    sql_out_path.parent.mkdir(parents=True, exist_ok=True)
    sql_out_path.write_text("\n".join(lines), encoding="utf-8")


def seed_database(
    db_path: Path = DB_PATH,
    sql_out_path: Path = DEFAULT_SQL_OUT_PATH,
) -> dict[str, int]:
    """Recreate all 5 tables, load seed data into SQLite, and export MySQL SQL."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    history_rows = _build_maintenance_history_rows()
    escalation_rows = _build_escalation_rows(history_rows)

    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = OFF;")
        for table in reversed(TABLE_NAMES):
            conn.execute(f"DROP TABLE IF EXISTS {table};")
        conn.execute("PRAGMA foreign_keys = ON;")

        for ddl in DDL_STATEMENTS:
            conn.execute(ddl)

        conn.executemany(
            "INSERT INTO alarm_master VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
            ALARM_MASTER_ROWS,
        )
        conn.executemany(
            "INSERT INTO parts_inventory VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);",
            PARTS_INVENTORY_ROWS,
        )
        conn.executemany(
            "INSERT INTO alarm_part_mapping VALUES (?, ?, ?, ?, ?, ?);",
            ALARM_PART_MAPPING_ROWS,
        )
        conn.executemany(
            "INSERT INTO maintenance_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
            history_rows,
        )
        conn.executemany(
            "INSERT INTO escalation_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            escalation_rows,
        )
        conn.commit()

        counts: dict[str, int] = {}
        for table in TABLE_NAMES:
            cur = conn.execute(f"SELECT COUNT(*) FROM {table};")
            counts[table] = int(cur.fetchone()[0])
    finally:
        conn.close()

    _export_mysql_seed_sql(sql_out_path, history_rows, escalation_rows)
    return counts


def query_alarm_parts_summary(
    conn: sqlite3.Connection, alarm_code: str
) -> list[dict[str, Any]]:
    """Return prioritized parts, inventory status, and avg MTTR for an alarm."""
    sql = """
        SELECT
            am.alarm_code,
            am.alarm_name,
            am.equipment_type,
            am.requires_loto,
            apm.check_priority,
            apm.failure_probability,
            apm.verify_method,
            pi.part_no,
            pi.part_name,
            pi.stock_qty,
            pi.min_safety_stock,
            pi.lead_time_days,
            pi.warehouse_loc,
            CASE
                WHEN pi.stock_qty <= 0 THEN 'OUT_OF_STOCK'
                WHEN pi.stock_qty <= pi.min_safety_stock THEN 'LOW_STOCK'
                ELSE 'AVAILABLE'
            END AS stock_status,
            COUNT(mh.history_id) AS replacement_count,
            ROUND(AVG(mh.mttr_minutes), 1) AS avg_mttr_min
        FROM alarm_master am
        JOIN alarm_part_mapping apm
            ON am.alarm_code = apm.alarm_code
        JOIN parts_inventory pi
            ON apm.part_no = pi.part_no
        LEFT JOIN maintenance_history mh
            ON mh.alarm_code = am.alarm_code
           AND mh.part_no_replaced = pi.part_no
        WHERE LOWER(am.alarm_code) = LOWER(?)
        GROUP BY
            am.alarm_code,
            am.alarm_name,
            am.equipment_type,
            am.requires_loto,
            apm.check_priority,
            apm.failure_probability,
            apm.verify_method,
            pi.part_no,
            pi.part_name,
            pi.stock_qty,
            pi.min_safety_stock,
            pi.lead_time_days,
            pi.warehouse_loc
        ORDER BY apm.check_priority ASC, pi.part_no ASC;
    """
    prev_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, (alarm_code,)).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.row_factory = prev_factory


def main() -> None:
    counts = seed_database(DB_PATH, DEFAULT_SQL_OUT_PATH)
    print(f"[OK] Seeded SQLite DB: {DB_PATH}")
    print(f"[OK] Exported MySQL SQL: {DEFAULT_SQL_OUT_PATH}")
    print("\n=== Table Record Counts ===")
    for table, count in counts.items():
        print(f"  - {table}: {count}")

    conn = sqlite3.connect(DB_PATH)
    try:
        summary = query_alarm_parts_summary(conn, "Err006")
    finally:
        conn.close()

    print("\n=== Join Query Check: Alarm 'Err006' Parts Priority / Stock / Avg MTTR ===")
    for row in summary:
        print(
            f"  [P{row['check_priority']}] {row['part_no']} ({row['part_name']}) | "
            f"stock={row['stock_qty']} ({row['stock_status']}, lead={row['lead_time_days']}d) | "
            f"replacements={row['replacement_count']} | avg_mttr={row['avg_mttr_min']} min"
        )


if __name__ == "__main__":
    main()
