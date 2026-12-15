"""Generates 14 days of synthetic plant data with planted disruption scenarios.

Plant: auto-parts factory, 4 lines, 8 machines.
Planted scenarios (visible at the end of the timeline = "now"):
  1. CNC-03 (L2) vibration + temperature drifting up -> breakdown risk (failed twice before with same pattern)
  2. Steel coil for Welding (L3) running out, supplier delivery delayed -> material shortage
  3. Stamping (L1) defect rate creeping up, PRESS-01 die heating -> quality drift
  4. Assembly (L4) next shift short of certified operators -> workforce gap
  5. ASSY-07 (L4) preventive maintenance overdue, slow wear -> watch item
"""
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data"
START = datetime(2026, 12, 1)
HOURS = 14 * 24
NOW = START + timedelta(hours=HOURS - 1)

LINES = pd.DataFrame(
    [
        ("L1", "Stamping", 120, 180, 0.82),
        ("L2", "CNC Machining", 80, 650, 0.88),
        ("L3", "Welding", 100, 320, 0.75),
        ("L4", "Assembly", 60, 1400, 0.70),
    ],
    columns=["line", "process", "units_per_hr", "value_per_unit_inr", "utilization"],
)

MACHINES = pd.DataFrame(
    [
        ("M1", "PRESS-01", "L1", 58, 2.2, 200, 90),
        ("M2", "PRESS-02", "L1", 57, 2.1, 200, 40),
        ("M3", "CNC-03", "L2", 65, 1.6, 240, 110),
        ("M4", "CNC-04", "L2", 64, 1.7, 240, 60),
        ("M5", "WELD-05", "L3", 72, 1.2, 300, 150),
        ("M6", "WELD-06", "L3", 71, 1.3, 300, 70),
        ("M7", "ASSY-07", "L4", 45, 1.0, 200, 290),
        ("M8", "ASSY-08", "L4", 46, 1.0, 200, 30),
    ],
    columns=["machine", "name", "line", "base_temp", "base_vib", "pm_interval_hrs", "last_pm_hrs_ago"],
)


def gen_sensors(rng):
    ts = pd.date_range(START, periods=HOURS, freq="h")
    frames = []
    for m in MACHINES.itertuples():
        temp = m.base_temp + rng.normal(0, 1.0, HOURS)
        vib = m.base_vib + rng.normal(0, 0.10, HOURS)
        micro = rng.poisson(0.3, HOURS).astype(float)
        status = np.array(["RUN"] * HOURS, dtype=object)

        if m.machine == "M3":
            # two past failures preceded by the same 10-hour drift
            for fail_h in (4 * 24 + 10, 9 * 24 + 14):
                ramp = np.linspace(0, 1, 10)
                vib[fail_h - 10:fail_h] += ramp * 2.8
                temp[fail_h - 10:fail_h] += ramp * 12
                micro[fail_h - 10:fail_h] += rng.poisson(2, 10)
                status[fail_h:fail_h + 6] = "DOWN"
                vib[fail_h:fail_h + 6] = 0
                temp[fail_h:fail_h + 6] = m.base_temp - 25
            # current drift: last 9 hours
            ramp = np.linspace(0, 1, 9) ** 1.2
            vib[-9:] += ramp * 1.5
            temp[-9:] += ramp * 9
            micro[-9:] += rng.poisson(2, 9)
        if m.machine == "M7":  # slow wear, PM overdue
            vib += np.linspace(0, 0.6, HOURS)
        if m.machine == "M1":  # die heating in last 12 hours
            temp[-12:] += np.linspace(0, 5, 12)

        frames.append(pd.DataFrame({
            "timestamp": ts, "machine": m.machine, "line": m.line,
            "temperature_c": temp.round(2), "vibration_mm_s": vib.round(3),
            "micro_stops": micro.astype(int), "status": status,
        }))
    return pd.concat(frames, ignore_index=True)


def gen_quality(rng):
    ts = pd.date_range(START, periods=HOURS, freq="h")
    base = {"L1": 0.015, "L2": 0.012, "L3": 0.018, "L4": 0.010}
    frames = []
    for line, p in base.items():
        probs = np.full(HOURS, p)
        if line == "L1":
            probs[-12:] = np.linspace(p, 0.048, 12)
        inspected = np.full(HOURS, 100)
        frames.append(pd.DataFrame({
            "timestamp": ts, "line": line, "inspected": inspected,
            "defects": rng.binomial(100, probs),
        }))
    return pd.concat(frames, ignore_index=True)


def gen_production(rng, sensors):
    ts = pd.date_range(START, periods=HOURS, freq="h")
    down = sensors[sensors.status == "DOWN"].groupby(["line", "timestamp"]).size()
    frames = []
    for l in LINES.itertuples():
        planned = np.full(HOURS, l.units_per_hr)
        actual = (planned * rng.uniform(0.93, 1.0, HOURS)).round()
        for i, t in enumerate(ts):
            if (l.line, t) in down.index:
                actual[i] = round(actual[i] * 0.5)
        frames.append(pd.DataFrame({"timestamp": ts, "line": l.line, "planned_units": planned, "actual_units": actual}))
    return pd.concat(frames, ignore_index=True)


MATERIALS = pd.DataFrame(
    [
        # material, line, supplier, stock_now, consumption_per_hr, eta_hrs_from_now, delay_hrs, delay_notified_hrs_ago
        ("Sheet metal 2mm", "L1", "Shakti Steels", 4200, 110, 20, 0, 0),
        ("Aluminium bar 40mm", "L2", "Metro Alloys", 2600, 75, 18, 0, 0),
        ("Steel coil CR-1.2", "L3", "Bharat Coils", 350, 50, 4, 10, 3),
        ("Fastener kit FK-7", "L4", "Nut & Bolt Co", 1900, 60, 12, 0, 0),
    ],
    columns=["material", "line", "supplier", "stock_now", "consumption_per_hr", "eta_hrs_from_now", "delay_hrs", "delay_notified_hrs_ago"],
)

SHIFTS = pd.DataFrame(
    [
        # line, next_shift, starts_in_hrs, planned_ops, confirmed_ops, certified_needed, certified_confirmed, notified_hrs_ago
        ("L1", "Shift A 06:00", 7, 10, 10, 2, 2, 0),
        ("L2", "Shift A 06:00", 7, 8, 8, 2, 2, 0),
        ("L3", "Shift A 06:00", 7, 9, 9, 2, 2, 0),
        ("L4", "Shift A 06:00", 7, 12, 8, 3, 1, 4),
    ],
    columns=["line", "next_shift", "starts_in_hrs", "planned_ops", "confirmed_ops", "certified_needed", "certified_confirmed", "notified_hrs_ago"],
)

ORDERS = pd.DataFrame(
    [
        # order, customer, line, qty, value_inr, due_in_hrs (from now), slack_hrs, priority
        ("SO-1042", "Apex Motors", "L2", 1200, 780000, 20, 2, "VIP"),
        ("SO-1043", "Nova Auto", "L2", 800, 520000, 40, 10, "Normal"),
        ("SO-1051", "Zenith Tractors", "L3", 2000, 640000, 16, 4, "VIP"),
        ("SO-1052", "Kaveri Engg", "L3", 900, 290000, 36, 12, "Normal"),
        ("SO-1060", "Apex Motors", "L1", 2000, 360000, 24, 6, "Normal"),
        ("SO-1061", "Delta Parts", "L1", 1100, 200000, 60, 20, "Normal"),
        ("SO-1070", "Orion EV", "L4", 700, 980000, 18, 2, "VIP"),
        ("SO-1071", "Nova Auto", "L4", 400, 560000, 44, 14, "Normal"),
    ],
    columns=["order_id", "customer", "line", "qty", "value_inr", "due_in_hrs", "slack_hrs", "priority"],
)

MAINT_LOG = pd.DataFrame(
    [
        ("M1", "2026-11-18", "Burrs on stamped parts, defects up", "Die wear / overheating", "Die reground + cooling check", 2.0),
        ("M3", "2026-12-05", "High vibration, grinding noise, spindle stopped", "Spindle bearing wear", "Replaced spindle bearing", 6.5),
        ("M3", "2026-12-10", "Vibration + overheating before stop", "Spindle bearing wear", "Replaced bearing, re-lubricated", 5.5),
        ("M5", "2026-12-07", "Torch misfire", "Worn contact tip", "Replaced contact tip", 1.0),
        ("M7", "2026-11-20", "Conveyor slip", "Belt tension low", "Tensioned belt", 1.5),
    ],
    columns=["machine", "date", "issue_note", "root_cause", "fix", "downtime_hrs"],
)


def main():
    rng = np.random.default_rng(42)
    DATA.mkdir(exist_ok=True)
    sensors = gen_sensors(rng)
    sensors.to_csv(DATA / "machine_sensors.csv", index=False)
    gen_quality(rng).to_csv(DATA / "quality_inspection.csv", index=False)
    gen_production(rng, sensors).to_csv(DATA / "production_log.csv", index=False)
    LINES.to_csv(DATA / "lines.csv", index=False)
    MACHINES.to_csv(DATA / "machines.csv", index=False)
    MATERIALS.to_csv(DATA / "materials.csv", index=False)
    SHIFTS.to_csv(DATA / "shift_schedule.csv", index=False)
    ORDERS.to_csv(DATA / "orders.csv", index=False)
    MAINT_LOG.to_csv(DATA / "maintenance_log.csv", index=False)
    print(f"Data written to {DATA} (now = {NOW})")


if __name__ == "__main__":
    main()
