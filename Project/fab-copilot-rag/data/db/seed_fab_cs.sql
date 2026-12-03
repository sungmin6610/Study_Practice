-- FabCopilot MySQL-compatible seed dump
-- Generated automatically by scripts/seed_fab_db.py

SET FOREIGN_KEY_CHECKS = 0;

DROP TABLE IF EXISTS escalation_logs;
DROP TABLE IF EXISTS maintenance_history;
DROP TABLE IF EXISTS alarm_part_mapping;
DROP TABLE IF EXISTS parts_inventory;
DROP TABLE IF EXISTS alarm_master;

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
    );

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
    );

CREATE TABLE alarm_part_mapping (
        mapping_id INT PRIMARY KEY,
        alarm_code VARCHAR(32) NOT NULL,
        part_no VARCHAR(64) NOT NULL,
        check_priority INT NOT NULL,
        failure_probability DECIMAL(4, 2) NOT NULL,
        verify_method TEXT NOT NULL,
        FOREIGN KEY (alarm_code) REFERENCES alarm_master(alarm_code),
        FOREIGN KEY (part_no) REFERENCES parts_inventory(part_no)
    );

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
    );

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
    );

INSERT INTO alarm_master VALUES ('AL01', 'Chiller', 'SMC', 'HRS', 'Circulating Fluid Low Level', 'HIGH', 0, 'Slip hazard / Coolant leak', 'Tank circulating fluid level dropped below float switch minimum threshold.', 'SMC_HRS.pdf', 42);
INSERT INTO alarm_master VALUES ('AL02', 'Chiller', 'SMC', 'HRS', 'High Discharge Pressure', 'CRITICAL', 1, 'High voltage / Refrigerant pressure', 'Refrigeration circuit discharge pressure exceeded safety cutoff limit.', 'SMC_HRS.pdf', 38);
INSERT INTO alarm_master VALUES ('AL21', 'Chiller', 'SMC', 'HRS', 'DC Fuse Blown / DC 퓨즈 단선', 'CRITICAL', 1, 'High voltage DC bus / Electrical shock', 'Internal DC link fuse opened due to inverter or pump motor overcurrent fault.', 'SMC_HRS.pdf', 46);
INSERT INTO alarm_master VALUES ('Err006', 'Turbopump', 'Pfeiffer', 'HiPace', 'Drive Unit Overtemperature / Electronic Fault', 'CRITICAL', 1, 'High-speed rotating rotor / 48V-208V Drive hazard', 'TC 400 electronic drive unit reported thermal or phase fault during turbopump operation.', 'Pfeiffer_HiPace.pdf', 58);
INSERT INTO alarm_master VALUES ('W010', 'Turbopump', 'Pfeiffer', 'HiPace', 'Forevacuum Pressure High Warning', 'MEDIUM', 0, 'Process vacuum degradation', 'Backing pressure exceeded warning threshold while rotor at nominal speed.', 'Pfeiffer_HiPace.pdf', 54);
INSERT INTO alarm_master VALUES ('E017', 'Turbopump', 'Pfeiffer', 'HiPace', 'Rotor Speed Drop Fault', 'CRITICAL', 1, 'High-energy kinetic rotor hazard', 'Turbopump failed to maintain nominal rotation speed under gas load.', 'Pfeiffer_HiPace.pdf', 61);
INSERT INTO alarm_master VALUES ('NXDS-FLT-03', 'Dry Pump', 'Edwards', 'nXDS', 'Motor Overcurrent / Scroll Overload', 'CRITICAL', 1, '480V/208V Electrical hazard / Scroll lock', 'Inverter detected sustained phase overcurrent indicating mechanical scroll drag.', 'Edwards_nXDS.pdf', 33);
INSERT INTO alarm_master VALUES ('NXDS-WRN-04', 'Dry Pump', 'Edwards', 'nXDS', 'Exhaust Pressure High / Tip Seal Wear', 'MEDIUM', 0, 'Process exhaust backpressure', 'Tip seal dust accumulation or exhaust restriction increased foreline pressure.', 'Edwards_nXDS.pdf', 29);
INSERT INTO alarm_master VALUES ('NXDS-FLT-09', 'Dry Pump', 'Edwards', 'nXDS', 'Inverter Overtemperature', 'HIGH', 1, 'Electrical energy / Fan pinch hazard', 'Pump controller heatsink exceeded thermal trip threshold due to cooling loss.', 'Edwards_nXDS.pdf', 35);
INSERT INTO alarm_master VALUES ('MFC-ZERO-01', 'MFC', 'MKS', '1479A', 'Zero-Point Drift Out of Spec', 'MEDIUM', 0, 'Gas dosing inaccuracy', 'Sensor zero reading drifted beyond +/-1.0% full scale at zero flow.', 'MKS_1479A.pdf', 21);
INSERT INTO alarm_master VALUES ('MFC-VAL-02', 'MFC', 'MKS', '1479A', 'Control Valve Flow Deviation', 'HIGH', 1, 'Hazardous process gas line isolation', 'Measured mass flow failed to track setpoint due to proportional valve binding.', 'MKS_1479A.pdf', 25);
INSERT INTO alarm_master VALUES ('MFC-COM-03', 'MFC', 'MKS', '1479A', 'Digital Bus Communication Timeout', 'LOW', 0, 'Loss of remote telemetry', 'Host controller lost RS-485/DeviceNet heartbeat response from MFC electronics.', 'MKS_1479A.pdf', 18);

INSERT INTO parts_inventory VALUES ('PT-CHL-001', 'Level Switch Float Assembly', 'SMC', 'HRS', 6, 2, 3, 145.0, 'FAB1-WH-A1');
INSERT INTO parts_inventory VALUES ('PT-CHL-002', 'Magnetic Circulating Pump Seal Kit', 'SMC', 'HRS', 1, 2, 7, 380.0, 'FAB1-WH-A2');
INSERT INTO parts_inventory VALUES ('PT-CHL-003', 'Auto-Fill Solenoid Valve 24VDC', 'SMC', 'HRS', 0, 2, 14, 210.0, 'FAB1-WH-A3');
INSERT INTO parts_inventory VALUES ('PT-TMP-001', 'Forced Air Cooling Fan Unit 24V', 'Pfeiffer', 'HiPace', 5, 2, 4, 135.0, 'FAB1-WH-B1');
INSERT INTO parts_inventory VALUES ('PT-TMP-002', 'TC 400 Drive Electronics Module', 'Pfeiffer', 'HiPace', 0, 2, 10, 1650.0, 'FAB1-WH-B2');
INSERT INTO parts_inventory VALUES ('PT-TMP-003', 'Hybrid Ceramic Bearing Cartridge', 'Pfeiffer', 'HiPace', 1, 2, 7, 920.0, 'FAB1-WH-B3');
INSERT INTO parts_inventory VALUES ('PT-DRY-001', 'nXDS Tip Seal & Bearing Service Kit', 'Edwards', 'nXDS', 5, 2, 4, 490.0, 'FAB1-WH-C1');
INSERT INTO parts_inventory VALUES ('PT-DRY-002', 'Exhaust Silencer & Filter Element', 'Edwards', 'nXDS', 2, 3, 6, 175.0, 'FAB1-WH-C2');
INSERT INTO parts_inventory VALUES ('PT-DRY-003', 'Brushless DC Inverter Drive PCB', 'Edwards', 'nXDS', 0, 1, 21, 1280.0, 'FAB1-WH-C3');
INSERT INTO parts_inventory VALUES ('PT-MFC-001', 'Kalrez Elastomer O-Ring Seal Kit', 'MKS', '1479A', 12, 4, 2, 85.0, 'FAB1-WH-D1');
INSERT INTO parts_inventory VALUES ('PT-MFC-002', 'Proportional Valve Actuator Coil', 'MKS', '1479A', 1, 2, 12, 540.0, 'FAB1-WH-D2');
INSERT INTO parts_inventory VALUES ('PT-MFC-003', 'Sensor Bridge & DAC Control Board', 'MKS', '1479A', 0, 1, 18, 760.0, 'FAB1-WH-D3');

INSERT INTO alarm_part_mapping VALUES (1, 'AL01', 'PT-CHL-001', 1, 0.55, 'Measure float switch continuity across open/closed states with DMM.');
INSERT INTO alarm_part_mapping VALUES (2, 'AL01', 'PT-CHL-002', 2, 0.3, 'Inspect circulating pump seal housing for coolant weeping under 2 bar.');
INSERT INTO alarm_part_mapping VALUES (3, 'AL01', 'PT-CHL-003', 3, 0.15, 'Apply 24VDC test signal to auto-fill solenoid and check inline strainer.');
INSERT INTO alarm_part_mapping VALUES (4, 'Err006', 'PT-TMP-001', 1, 0.45, 'Verify 24V cooling fan tachometer RPM and airflow clearance on TC 400.');
INSERT INTO alarm_part_mapping VALUES (5, 'Err006', 'PT-TMP-002', 2, 0.35, 'Check TC 400 drive DC link voltage and MOSFET stage thermal fault log.');
INSERT INTO alarm_part_mapping VALUES (6, 'Err006', 'PT-TMP-003', 3, 0.2, 'Inspect drive current waveform for elevated bearing friction drag.');
INSERT INTO alarm_part_mapping VALUES (7, 'AL02', 'PT-CHL-003', 1, 0.6, 'Verify condenser cooling water bypass valve actuation.');
INSERT INTO alarm_part_mapping VALUES (8, 'AL02', 'PT-CHL-002', 2, 0.4, 'Inspect pump cavitation or restricted return flow.');
INSERT INTO alarm_part_mapping VALUES (9, 'AL21', 'PT-CHL-002', 1, 0.85, 'After LOTO and DC bus discharge, check DC fuse continuity and pump motor insulation.');
INSERT INTO alarm_part_mapping VALUES (10, 'W010', 'PT-DRY-002', 1, 0.65, 'Measure backing line exhaust filter differential pressure.');
INSERT INTO alarm_part_mapping VALUES (11, 'W010', 'PT-TMP-003', 2, 0.35, 'Check turbopump lower bearing acoustic signature during coast-down.');
INSERT INTO alarm_part_mapping VALUES (12, 'E017', 'PT-TMP-002', 1, 0.55, 'Inspect TC 400 drive output stage and DC bus stability.');
INSERT INTO alarm_part_mapping VALUES (13, 'E017', 'PT-TMP-003', 2, 0.45, 'Measure rotor spin-up current slope to detect bearing drag.');
INSERT INTO alarm_part_mapping VALUES (14, 'NXDS-FLT-03', 'PT-DRY-001', 1, 0.65, 'Rotate scroll shaft manually after LOTO to detect tip-seal binding.');
INSERT INTO alarm_part_mapping VALUES (15, 'NXDS-FLT-03', 'PT-DRY-003', 2, 0.35, 'Measure inverter IGBT phase-to-phase resistance after LOTO.');
INSERT INTO alarm_part_mapping VALUES (16, 'NXDS-WRN-04', 'PT-DRY-001', 1, 0.7, 'Inspect scroll tip seal wear thickness and polymer dust buildup.');
INSERT INTO alarm_part_mapping VALUES (17, 'NXDS-WRN-04', 'PT-DRY-002', 2, 0.3, 'Check exhaust silencer filter pressure drop at full gas ballast.');
INSERT INTO alarm_part_mapping VALUES (18, 'NXDS-FLT-09', 'PT-DRY-003', 1, 0.75, 'Read inverter heatsink NTC thermistor value and inspect cooling fins.');
INSERT INTO alarm_part_mapping VALUES (19, 'MFC-ZERO-01', 'PT-MFC-001', 1, 0.6, 'Helium leak-check inlet/outlet VCR O-ring seals before zero calibration.');
INSERT INTO alarm_part_mapping VALUES (20, 'MFC-VAL-02', 'PT-MFC-002', 1, 0.7, 'Measure proportional valve coil resistance and inspect plunger travel.');
INSERT INTO alarm_part_mapping VALUES (21, 'MFC-COM-03', 'PT-MFC-003', 1, 0.85, 'Verify RS-485/DeviceNet termination resistance (120 ohm) and transceiver.');

INSERT INTO maintenance_history VALUES ('HIST-2026-0001', 'AL01', 'CHL-01', 'FAB1-ETCH', '2026-11-28 13:09:59', NULL, 'Minor evaporation over 4-week run', 'Topped up DI/EG coolant to MAX mark and cleared alarm', 20, 'ENG-105', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0002', 'AL01', 'CHL-02', 'FAB1-ETCH', '2026-11-08 13:09:59', 'PT-CHL-001', 'Float switch jammed by DI scale', 'BKM: Flushed tank, replaced PT-CHL-001 float switch, calibrated level', 45, 'ENG-101', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0003', 'AL01', 'CHL-03', 'FAB1-CVD', '2026-10-21 13:09:59', 'PT-CHL-002', 'Pump mechanical seal weeping', 'Replaced magnetic pump seal kit and ran 30-min leak test', 90, 'ENG-102', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0004', 'AL01', 'CHL-04', 'FAB1-PVD', '2026-10-06 13:09:59', 'PT-CHL-003', 'Auto-fill solenoid valve stuck closed', 'Replaced PT-CHL-003 valve and cleaned inline strainer', 115, 'ENG-104', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0005', 'AL01', 'CHL-01', 'FAB1-ETCH', '2026-09-16 13:09:59', 'PT-CHL-001', 'Reed switch intermittent open', 'BKM: Replaced level switch assembly and sealed harness', 40, 'ENG-103', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0006', 'Err006', 'TMP-02', 'FAB1-CVD', '2026-11-27 13:09:59', 'PT-TMP-001', 'Cooling fan seized from dust accumulation', 'LOTO applied; replaced 24V cooling fan unit PT-TMP-001', 45, 'ENG-104', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0007', 'Err006', 'TMP-04', 'FAB1-ETCH', '2026-11-22 13:09:59', 'PT-TMP-002', 'TC 400 MOSFET stage overtemperature trip', 'LOTO applied; awaiting PT-TMP-002 replacement (stockout)', 160, 'ENG-103', 0, 'ESCALATED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0008', 'Err006', 'TMP-01', 'FAB1-ETCH', '2026-11-15 13:09:59', 'PT-TMP-002', 'TC 400 drive DC bus fault', 'LOTO applied; swapped TC 400 drive electronics module', 80, 'ENG-101', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0009', 'Err006', 'TMP-05', 'FAB1-PVD', '2026-11-06 13:09:59', 'PT-TMP-003', 'Bearing cage wear increasing drive current', 'LOTO applied; vented chamber and replaced bearing cartridge', 190, 'ENG-102', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0010', 'Err006', 'TMP-03', 'FAB1-PVD', '2026-10-15 13:09:59', 'PT-TMP-001', 'Fan tachometer signal lost', 'LOTO applied; replaced cooling fan unit and cleaned shroud', 55, 'ENG-105', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0011', 'Err006', 'TMP-01', 'FAB1-ETCH', '2026-09-19 13:09:59', 'PT-TMP-003', 'Dry hybrid bearing generating excess heat', 'LOTO applied; replaced PT-TMP-003 and verified 900 Hz lock', 170, 'ENG-101', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0012', 'AL02', 'CHL-02', 'FAB1-ETCH', '2026-11-20 13:09:59', 'PT-CHL-003', 'Condenser cooling water valve stuck', 'LOTO applied; replaced solenoid valve and verified pressure', 105, 'ENG-101', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0013', 'AL02', 'CHL-04', 'FAB1-PVD', '2026-10-27 13:09:59', 'PT-CHL-002', 'Low coolant circulation causing head pressure spike', 'LOTO applied; replaced pump seal kit and bled air', 95, 'ENG-102', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0014', 'AL02', 'CHL-01', 'FAB1-ETCH', '2026-10-01 13:09:59', NULL, 'Facility PCW supply valve partially closed', 'LOTO applied; restored facility PCW valve and reset trip', 55, 'ENG-105', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0015', 'AL21', 'CHL-05', 'FAB1-CMP', '2026-11-18 13:09:59', 'PT-CHL-002', 'DC bus surge from seized pump stator', 'LOTO & discharge verified; replaced DC fuse and pump seal kit', 120, 'ENG-103', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0016', 'AL21', 'CHL-03', 'FAB1-CVD', '2026-10-19 13:09:59', 'PT-CHL-002', 'Shorted pump winding tripped DC fuse', 'LOTO & discharge verified; rebuilt pump with PT-CHL-002', 115, 'ENG-101', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0017', 'AL21', 'CHL-06', 'FAB1-DIFF', '2026-09-23 13:09:59', 'PT-CHL-002', 'Seal failure leaked fluid into stator', 'LOTO & discharge verified; replaced seal kit and DC fuse', 135, 'ENG-104', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0018', 'W010', 'TMP-01', 'FAB1-ETCH', '2026-11-21 13:09:59', 'PT-DRY-002', 'Clogged backing pump exhaust filter', 'Replaced exhaust filter element; foreline dropped to 4 Pa', 35, 'ENG-102', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0019', 'W010', 'TMP-03', 'FAB1-PVD', '2026-10-23 13:09:59', 'PT-DRY-002', 'Condensate fouling in exhaust silencer', 'Replaced PT-DRY-002 and purged N2 ballast', 40, 'ENG-105', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0020', 'W010', 'TMP-02', 'FAB1-CVD', '2026-09-11 13:09:59', 'PT-TMP-003', 'Lower bearing drag raising foreline load', 'Scheduled PM bearing cartridge swap', 150, 'ENG-101', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0021', 'E017', 'TMP-03', 'FAB1-PVD', '2026-11-16 13:09:59', 'PT-TMP-002', 'TC 400 MOSFET stage degradation', 'LOTO applied; swapped TC 400 drive electronics module', 80, 'ENG-105', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0022', 'E017', 'TMP-01', 'FAB1-ETCH', '2026-10-17 13:09:59', 'PT-TMP-002', 'DC bus capacitor ripple fault', 'LOTO applied; replaced PT-TMP-002 and verified 900 Hz lock', 75, 'ENG-104', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0023', 'E017', 'TMP-04', 'FAB1-ETCH', '2026-09-06 13:09:59', 'PT-TMP-003', 'Bearing drag prevented reaching nominal rpm', 'LOTO applied; replaced bearing cartridge and tested ramp', 170, 'ENG-101', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0024', 'NXDS-FLT-03', 'DRY-06', 'FAB1-CVD', '2026-11-26 13:09:59', 'PT-DRY-003', 'Seized scroll damaged inverter IGBT stage', 'LOTO applied; escalated for vendor overhaul & inverter swap', 260, 'ENG-103', 0, 'ESCALATED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0025', 'NXDS-FLT-03', 'DRY-02', 'FAB1-CVD', '2026-11-11 13:09:59', 'PT-DRY-001', 'Delaminated tip seal wedged fixed scroll', 'LOTO applied; stripped scroll and installed PT-DRY-001 kit', 210, 'ENG-104', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0026', 'NXDS-FLT-03', 'DRY-05', 'FAB1-ETCH', '2026-10-24 13:09:59', 'PT-DRY-001', 'Heavy byproduct accumulation locking rotor', 'LOTO applied; cleaned chamber and replaced tip seals', 225, 'ENG-102', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0027', 'NXDS-FLT-03', 'DRY-01', 'FAB1-ETCH', '2026-09-29 13:09:59', 'PT-DRY-003', 'Current sense shunt failure on inverter', 'LOTO applied; replaced inverter drive PCB', 95, 'ENG-101', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0028', 'NXDS-FLT-03', 'DRY-04', 'FAB1-PVD', '2026-08-27 13:09:59', 'PT-DRY-001', 'Scroll tip seal debris binding rotor', 'LOTO applied; rebuilt scroll with tip seal kit', 195, 'ENG-105', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0029', 'NXDS-WRN-04', 'DRY-01', 'FAB1-ETCH', '2026-11-19 13:09:59', 'PT-DRY-001', 'Tip seal PTFE wear beyond service interval', 'Installed nXDS tip seal service kit and vacuum tested', 140, 'ENG-102', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0030', 'NXDS-WRN-04', 'DRY-02', 'FAB1-CVD', '2026-10-28 13:09:59', 'PT-DRY-001', 'Process polymer buildup on scroll tips', 'Replaced tip seals and cleaned scroll flutes', 155, 'ENG-103', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0031', 'NXDS-WRN-04', 'DRY-04', 'FAB1-PVD', '2026-10-03 13:09:59', 'PT-DRY-002', 'Exhaust silencer media saturated', 'Replaced PT-DRY-002 filter and verified ultimate pressure', 30, 'ENG-105', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0032', 'NXDS-WRN-04', 'DRY-03', 'FAB1-DIFF', '2026-09-03 13:09:59', 'PT-DRY-002', 'Backpressure spike from clogged exhaust', 'Replaced exhaust filter element', 35, 'ENG-101', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0033', 'NXDS-FLT-09', 'DRY-03', 'FAB1-DIFF', '2026-11-14 13:09:59', 'PT-DRY-003', 'Inverter thermistor drift / heatsink trip', 'LOTO applied; replaced PT-DRY-003 drive PCB', 90, 'ENG-105', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0034', 'NXDS-FLT-09', 'DRY-04', 'FAB1-PVD', '2026-10-13 13:09:59', 'PT-DRY-003', 'Failed internal driver cooling circuit', 'LOTO applied; replaced inverter PCB and cleaned ducts', 100, 'ENG-104', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0035', 'NXDS-FLT-09', 'DRY-01', 'FAB1-ETCH', '2026-09-17 13:09:59', NULL, 'Enclosure cabinet filter mat blocked airflow', 'LOTO applied; cleaned cabinet intake filter and reset', 25, 'ENG-102', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0036', 'NXDS-FLT-09', 'DRY-02', 'FAB1-CVD', '2026-08-20 13:09:59', NULL, 'Ambient cabinet fan tripped breaker', 'LOTO applied; reset fan breaker and cleared dust', 30, 'ENG-101', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0037', 'MFC-ZERO-01', 'MFC-01', 'FAB1-ETCH', '2026-11-24 13:09:59', 'PT-MFC-001', 'Elastomer O-ring micro-leak at fitting', 'Replaced O-ring kit, helium leak checked, and re-zeroed', 40, 'ENG-101', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0038', 'MFC-ZERO-01', 'MFC-04', 'FAB1-CVD', '2026-10-22 13:09:59', 'PT-MFC-001', 'Thermal seal permeation drift', 'Replaced PT-MFC-001 and calibrated zero point', 45, 'ENG-103', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0039', 'MFC-ZERO-01', 'MFC-02', 'FAB1-DIFF', '2026-09-21 13:09:59', NULL, 'Ambient temperature shift after PM', 'Executed N2 purge and auto-zero calibration', 20, 'ENG-105', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0040', 'MFC-VAL-02', 'MFC-03', 'FAB1-ETCH', '2026-11-17 13:09:59', 'PT-MFC-002', 'Proportional valve coil shorted', 'LOTO & N2 purge; replaced proportional valve coil', 75, 'ENG-102', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0041', 'MFC-VAL-02', 'MFC-05', 'FAB1-CVD', '2026-10-16 13:09:59', 'PT-MFC-002', 'Valve plunger binding from gas residue', 'LOTO & N2 purge; replaced PT-MFC-002 actuator assembly', 85, 'ENG-104', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0042', 'MFC-VAL-02', 'MFC-01', 'FAB1-ETCH', '2026-09-13 13:09:59', 'PT-MFC-001', 'Swollen seat O-ring restricting orifice', 'LOTO & N2 purge; replaced PT-MFC-001 seal kit', 55, 'ENG-101', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0043', 'MFC-COM-03', 'MFC-02', 'FAB1-DIFF', '2026-11-12 13:09:59', 'PT-MFC-003', 'RS-485 transceiver ESD damage', 'Replaced PT-MFC-003 control board and verified node ID', 65, 'ENG-103', 1, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0044', 'MFC-COM-03', 'MFC-06', 'FAB1-PVD', '2026-10-09 13:09:59', 'PT-MFC-003', 'DAC/bus controller intermittent watchdog', 'Replaced sensor bridge & DAC board and ran loop test', 70, 'ENG-105', 0, 'CLOSED');
INSERT INTO maintenance_history VALUES ('HIST-2026-0045', 'MFC-COM-03', 'MFC-04', 'FAB1-CVD', '2026-08-30 13:09:59', NULL, 'Loose DeviceNet drop cable connector', 'Reseated bus connector and verified 500 kbps comms', 20, 'ENG-104', 0, 'CLOSED');

INSERT INTO escalation_logs VALUES ('ESC-2026-0001', 'HIST-2026-0007', 'Err006', 'TMP-04', 'L2_VENDOR', 'PT-TMP-002 stock depleted (OUT_OF_STOCK, lead time 10d); emergency vendor consignment requested.', '2026-11-22 13:09:59', 'OPEN');
INSERT INTO escalation_logs VALUES ('ESC-2026-0002', 'HIST-2026-0024', 'NXDS-FLT-03', 'DRY-06', 'L3_FAB_ENG', 'Repeated scroll seizure damaged inverter IGBT stage (PT-DRY-003 out of stock); LOTO locked out.', '2026-11-26 13:09:59', 'IN_PROGRESS');

SET FOREIGN_KEY_CHECKS = 1;
