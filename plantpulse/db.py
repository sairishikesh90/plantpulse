"""PlantPulse database layer (SQLite – built into Python, single file: data/plantpulse.db).

Holds two kinds of data:
  • Plant data (master + time-series): lines, machines, sensors, quality, production, materials,
    shifts, orders, maintenance log, and the public UCI AI4I 2020 training records.
  • App data written by users: escalation tickets, floor observations, alert feedback, chat history.

CLI:
  python -m plantpulse.db            # create the database if missing (seed from data/*.csv)
  python -m plantpulse.db --reset    # delete and rebuild everything (clears tickets/chat too)
  python -m plantpulse.db --info     # show tables and row counts
"""
import sqlite3
import sys
import threading
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DB_PATH = DATA / "plantpulse.db"
AI4I_CSV = DATA / "external" / "ai4i2020.csv"
AI4I_URL = "https://archive.ics.uci.edu/ml/machine-learning-databases/00601/ai4i2020.csv"
_write_lock = threading.Lock()

SCHEMA = """
-- ───────────── master data ─────────────
CREATE TABLE IF NOT EXISTS lines (
    line               TEXT PRIMARY KEY,
    process            TEXT NOT NULL,
    units_per_hr       INTEGER NOT NULL,
    value_per_unit_inr REAL NOT NULL,
    utilization        REAL
);
CREATE TABLE IF NOT EXISTS machines (
    machine          TEXT PRIMARY KEY,
    name             TEXT NOT NULL UNIQUE,
    line             TEXT NOT NULL REFERENCES lines(line),
    base_temp        REAL,
    base_vib         REAL,
    pm_interval_hrs  INTEGER,
    last_pm_hrs_ago  INTEGER
);
CREATE TABLE IF NOT EXISTS materials (
    material               TEXT PRIMARY KEY,
    line                   TEXT NOT NULL REFERENCES lines(line),
    supplier               TEXT,
    stock_now              REAL,
    consumption_per_hr     REAL,
    eta_hrs_from_now       REAL,
    delay_hrs              REAL,
    delay_notified_hrs_ago REAL
);
CREATE TABLE IF NOT EXISTS shift_schedule (
    line                TEXT PRIMARY KEY REFERENCES lines(line),
    next_shift          TEXT,
    starts_in_hrs       REAL,
    planned_ops         INTEGER,
    confirmed_ops       INTEGER,
    certified_needed    INTEGER,
    certified_confirmed INTEGER,
    notified_hrs_ago    REAL
);
CREATE TABLE IF NOT EXISTS orders (
    order_id   TEXT PRIMARY KEY,
    customer   TEXT NOT NULL,
    line       TEXT NOT NULL REFERENCES lines(line),
    qty        INTEGER,
    value_inr  REAL,
    due_in_hrs REAL,
    slack_hrs  REAL,
    priority   TEXT CHECK (priority IN ('VIP', 'Normal'))
);
CREATE TABLE IF NOT EXISTS maintenance_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    machine      TEXT NOT NULL REFERENCES machines(machine),
    date         TEXT NOT NULL,
    issue_note   TEXT,
    root_cause   TEXT,
    fix          TEXT,
    downtime_hrs REAL
);
-- ───────────── time-series (hourly) ─────────────
CREATE TABLE IF NOT EXISTS machine_sensors (
    timestamp      TEXT NOT NULL,
    machine        TEXT NOT NULL REFERENCES machines(machine),
    line           TEXT NOT NULL REFERENCES lines(line),
    temperature_c  REAL,
    vibration_mm_s REAL,
    micro_stops    INTEGER,
    status         TEXT CHECK (status IN ('RUN', 'DOWN')),
    PRIMARY KEY (machine, timestamp)
);
CREATE TABLE IF NOT EXISTS quality_inspection (
    timestamp TEXT NOT NULL,
    line      TEXT NOT NULL REFERENCES lines(line),
    inspected INTEGER,
    defects   INTEGER,
    PRIMARY KEY (line, timestamp)
);
CREATE TABLE IF NOT EXISTS production_log (
    timestamp     TEXT NOT NULL,
    line          TEXT NOT NULL REFERENCES lines(line),
    planned_units INTEGER,
    actual_units  INTEGER,
    PRIMARY KEY (line, timestamp)
);
CREATE INDEX IF NOT EXISTS ix_sensors_time ON machine_sensors(timestamp);
CREATE INDEX IF NOT EXISTS ix_quality_time ON quality_inspection(timestamp);
-- ───────────── ML training data (public UCI AI4I 2020) ─────────────
CREATE TABLE IF NOT EXISTS ai4i_records (
    udi             INTEGER PRIMARY KEY,
    product_id      TEXT,
    type            TEXT CHECK (type IN ('L', 'M', 'H')),
    air_temp_k      REAL,
    process_temp_k  REAL,
    rpm             REAL,
    torque_nm       REAL,
    tool_wear_min   REAL,
    machine_failure INTEGER,
    twf INTEGER, hdf INTEGER, pwf INTEGER, osf INTEGER, rnf INTEGER
);
-- ───────────── app data written by users ─────────────
CREATE TABLE IF NOT EXISTS tickets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    severity   TEXT,
    risk       TEXT,
    risk_key   TEXT,
    line       TEXT REFERENCES lines(line),
    owner      TEXT,
    action     TEXT,
    impact     TEXT,
    status     TEXT NOT NULL DEFAULT 'New'
               CHECK (status IN ('New', 'Acknowledged', 'In progress', 'Resolved'))
);
CREATE TABLE IF NOT EXISTS observations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,
    asset       TEXT NOT NULL,
    symptom     TEXT NOT NULL,
    note        TEXT,
    reported_by TEXT
);
CREATE TABLE IF NOT EXISTS alert_feedback (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    risk_key   TEXT NOT NULL,
    vote       INTEGER NOT NULL CHECK (vote IN (-1, 1)),
    given_by   TEXT
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    role       TEXT,
    question   TEXT NOT NULL,
    answer     TEXT,
    source     TEXT
);
"""

PLANT_TABLES = ["lines", "machines", "materials", "shift_schedule", "orders", "maintenance_log",
                "machine_sensors", "quality_inspection", "production_log"]
APP_TABLES = ["tickets", "observations", "alert_feedback", "chat_messages"]
AI4I_COLS = {"UDI": "udi", "Product ID": "product_id", "Type": "type", "Air temperature [K]": "air_temp_k",
             "Process temperature [K]": "process_temp_k", "Rotational speed [rpm]": "rpm", "Torque [Nm]": "torque_nm",
             "Tool wear [min]": "tool_wear_min", "Machine failure": "machine_failure",
             "TWF": "twf", "HDF": "hdf", "PWF": "pwf", "OSF": "osf", "RNF": "rnf"}


@contextmanager
def connect():
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ───────────────────────────── setup ─────────────────────────────
def init(reset=False):
    """Create the schema and seed plant + AI4I data from the CSV files in data/."""
    if reset and DB_PATH.exists():
        DB_PATH.unlink()
    if not (DATA / "machine_sensors.csv").exists():
        from . import generate_data
        generate_data.main()
    if not AI4I_CSV.exists():
        AI4I_CSV.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(AI4I_URL, AI4I_CSV)
    with _write_lock, connect() as con:
        con.executescript(SCHEMA)
        for t in PLANT_TABLES:  # parents before children (foreign keys)
            if con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0:
                pd.read_csv(DATA / f"{t}.csv").to_sql(t, con, if_exists="append", index=False)
        if con.execute("SELECT COUNT(*) FROM ai4i_records").fetchone()[0] == 0:
            pd.read_csv(AI4I_CSV).rename(columns=AI4I_COLS).to_sql("ai4i_records", con, if_exists="append", index=False)


def ensure():
    """Build the database on first run."""
    if not DB_PATH.exists():
        init()
        return
    with connect() as con:
        have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not set(PLANT_TABLES + APP_TABLES + ["ai4i_records"]) <= have:
        init()


# ───────────────────────────── reads ─────────────────────────────
def load_plant():
    """All plant tables as pandas DataFrames (timestamps parsed)."""
    with connect() as con:
        d = {t: pd.read_sql(f"SELECT * FROM {t}", con) for t in PLANT_TABLES}
    for t in ("machine_sensors", "quality_inspection", "production_log"):
        d[t]["timestamp"] = pd.to_datetime(d[t]["timestamp"])
    return d


def load_ai4i():
    with connect() as con:
        return pd.read_sql("SELECT * FROM ai4i_records ORDER BY udi", con)


def info():
    """Tables with row counts and columns – for the database viewer."""
    out = []
    with connect() as con:
        for (name, sql) in con.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid"):
            n = con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            cols = [(c[1], c[2], bool(c[5])) for c in con.execute(f"PRAGMA table_info({name})")]
            group = "App data (users)" if name in APP_TABLES else "ML training (UCI AI4I)" if name == "ai4i_records" else "Plant data"
            out.append(dict(name=name, rows=n, cols=cols, group=group))
    return out


def preview(table, limit=50):
    if table not in PLANT_TABLES + APP_TABLES + ["ai4i_records"]:
        raise ValueError("unknown table")
    with connect() as con:
        return pd.read_sql(f"SELECT * FROM {table} ORDER BY rowid DESC LIMIT ?", con, params=(limit,))


def read_table(table):
    """Full table (used by the Excel export)."""
    if table not in PLANT_TABLES + APP_TABLES + ["ai4i_records"]:
        raise ValueError("unknown table")
    with connect() as con:
        return pd.read_sql(f"SELECT * FROM {table} ORDER BY rowid", con)


def observations():
    with connect() as con:
        return [dict(asset=r["asset"], symptom=r["symptom"], note=r["note"] or "", by=r["reported_by"], at=r["created_at"][11:16])
                for r in con.execute("SELECT * FROM observations ORDER BY id")]


def feedback():
    with connect() as con:
        return {r[0]: r[1] for r in con.execute("SELECT risk_key, SUM(vote) FROM alert_feedback GROUP BY risk_key")}


def tickets():
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM tickets ORDER BY id")]


def chat():
    with connect() as con:
        return [dict(q=r["question"], a=r["answer"], src=r["source"], at=r["created_at"][11:16])
                for r in con.execute("SELECT * FROM chat_messages ORDER BY id")]


# ───────────────────────────── writes ─────────────────────────────
def _write(sql, params=()):
    with _write_lock, connect() as con:
        return con.execute(sql, params).lastrowid


def add_observation(asset, symptom, note, by):
    return _write("INSERT INTO observations (created_at, asset, symptom, note, reported_by) VALUES (?,?,?,?,?)",
                  (_now(), asset, symptom, note, by))


def add_feedback(risk_key, vote, by):
    return _write("INSERT INTO alert_feedback (created_at, risk_key, vote, given_by) VALUES (?,?,?,?)",
                  (_now(), risk_key, int(vote), by))


def add_ticket(severity, risk, risk_key, line, owner, action, impact):
    return _write("INSERT INTO tickets (created_at, updated_at, severity, risk, risk_key, line, owner, action, impact) "
                  "VALUES (?,?,?,?,?,?,?,?,?)", (_now(), _now(), severity, risk, risk_key, line, owner, action, impact))


def update_ticket(ticket_id, status):
    _write("UPDATE tickets SET status = ?, updated_at = ? WHERE id = ?", (status, _now(), int(ticket_id)))


def add_chat(role, question, answer, source):
    return _write("INSERT INTO chat_messages (created_at, role, question, answer, source) VALUES (?,?,?,?,?)",
                  (_now(), role, question, answer, source))


def clear_chat():
    _write("DELETE FROM chat_messages")


if __name__ == "__main__":
    if "--reset" in sys.argv:
        init(reset=True)
        print(f"Database rebuilt: {DB_PATH}")
    else:
        ensure()
    for t in info():
        print(f"{t['group']:<24} {t['name']:<20} {t['rows']:>7,} rows")
