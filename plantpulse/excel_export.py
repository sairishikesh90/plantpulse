"""Excel (.xlsx) exports built straight from the SQLite database, formatted for business users:
title rows, styled headers, frozen header, filters, ₹ / % / date formats, severity colours, sized columns."""
from datetime import datetime
from io import BytesIO

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import db
from . import engine as E

NAVY, GREY = "0B3D5C", "66727F"
HEAD_FILL = PatternFill("solid", fgColor=NAVY)
ZEBRA = PatternFill("solid", fgColor="F4F6F8")
SEV_FILL = {"Critical": "FCE8E6", "High": "FEEFE3", "Medium": "FEF7E0", "Watch": "F1F3F4"}
SEV_FONT = {"Critical": "D93025", "High": "E8710A", "Medium": "C49000", "Watch": "5F6368"}
STATUS_FONT = {"New": "D93025", "Acknowledged": "E8710A", "In progress": "0B57D0", "Resolved": "1E8E3E"}

DESCRIPTIONS = {
    "lines": "Production lines – process, output per hour, ₹ value per unit",
    "machines": "Machines – line, baseline temperature/vibration, maintenance interval",
    "materials": "Raw material stock, consumption, supplier ETA and delay",
    "shift_schedule": "Next shift – planned vs confirmed operators",
    "orders": "Customer orders – value, due time, slack, priority",
    "maintenance_log": "Past breakdowns – issue, root cause, fix, downtime",
    "machine_sensors": "Hourly machine readings – temperature, vibration, micro-stops, status",
    "quality_inspection": "Hourly quality checks – inspected vs defective parts",
    "production_log": "Hourly planned vs actual output",
    "ai4i_records": "Public UCI AI4I 2020 dataset – AI model training data",
    "tickets": "Escalation tickets raised in the app",
    "observations": "Floor observations reported by users",
    "alert_feedback": "👍 / 👎 feedback on alerts",
    "chat_messages": "Assistant chat history",
}
DATE_COLS = {"timestamp", "created_at", "updated_at", "date"}


def _fmt_for(col):
    c = col.lower()
    if c in DATE_COLS:
        return "dd-mmm-yyyy" if c == "date" else "dd-mmm-yyyy hh:mm"
    if c.endswith("_inr") or c in ("impact (₹)", "expected loss (₹)", "₹ protectable"):
        return '"₹"#,##0'
    if c in ("utilization", "chance") or c.endswith("rate"):
        return "0.0%"
    if c.endswith("_hrs") or "hrs" in c or c.endswith("_c") or c.endswith("_mm_s") or c.endswith("_k"):
        return "0.0#"
    return None


def _clean(df):
    df = df.copy()
    for c in df.columns:
        if c.lower() in DATE_COLS:
            df[c] = pd.to_datetime(df[c], errors="coerce")
    return df


def _write_sheet(wb, title, df, heading=None, note=None, color_col=None):
    """One formatted sheet. Returns the worksheet."""
    ws = wb.create_sheet(title[:31])
    r0 = 1
    if heading:
        ws.cell(1, 1, heading).font = Font(size=14, bold=True, color=NAVY)
        ws.cell(2, 1, note or "").font = Font(italic=True, color=GREY)
        r0 = 4
    df = _clean(df)
    cols = list(df.columns)
    for j, c in enumerate(cols, 1):
        cell = ws.cell(r0, j, c.replace("_", " ").title() if c.islower() else c)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[r0].height = 30
    fmts = [_fmt_for(c) for c in cols]
    big = len(df) > 3000  # keep huge sheets fast: no zebra striping
    for i, row in enumerate(df.itertuples(index=False), r0 + 1):
        for j, v in enumerate(row, 1):
            if v is pd.NaT or (isinstance(v, float) and pd.isna(v)):
                v = None
            elif isinstance(v, pd.Timestamp):
                v = v.to_pydatetime()
            cell = ws.cell(i, j, v)
            if fmts[j - 1]:
                cell.number_format = fmts[j - 1]
            if not big and i % 2 == 0:
                cell.fill = ZEBRA
        if color_col and color_col in cols:
            val = row[cols.index(color_col)]
            k = cols.index(color_col) + 1
            if val in SEV_FILL:
                ws.cell(i, k).fill = PatternFill("solid", fgColor=SEV_FILL[val])
                ws.cell(i, k).font = Font(bold=True, color=SEV_FONT[val])
            elif val in STATUS_FONT:
                ws.cell(i, k).font = Font(bold=True, color=STATUS_FONT[val])
    for j, c in enumerate(cols, 1):  # column widths from content
        sample = [len(str(x)) for x in df[c].head(200).tolist()] + [len(c)]
        width = 18 if fmts[j - 1] and "yyyy" in fmts[j - 1] else min(max(sample) + 3, 60)
        ws.column_dimensions[get_column_letter(j)].width = max(width, 10)
        if width >= 60:
            for i in range(r0 + 1, r0 + 1 + len(df)):
                ws.cell(i, j).alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = ws.cell(r0 + 1, 1)
    if len(df):
        ws.auto_filter.ref = f"A{r0}:{get_column_letter(len(cols))}{r0 + len(df)}"
    return ws


def _save(wb):
    if "Sheet" in wb.sheetnames:
        del wb["Sheet"]
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _stamp():
    return datetime.now().strftime("%d %b %Y, %H:%M")


# ───────────────────────────── exports ─────────────────────────────
def table_xlsx(table):
    wb = Workbook()
    df = db.read_table(table)
    color = "status" if table == "tickets" else None
    _write_sheet(wb, table, df, f"PlantPulse – {table}", f"{DESCRIPTIONS.get(table, '')} · {len(df):,} rows · "
                 f"exported from data/plantpulse.db on {_stamp()}", color_col=color)
    return _save(wb)


def database_xlsx():
    wb = Workbook()
    about = wb.create_sheet("About")
    about["A1"] = "PlantPulse – full database export"
    about["A1"].font = Font(size=16, bold=True, color=NAVY)
    about["A2"] = f"Source: SQLite data/plantpulse.db · exported {_stamp()} · click a table name to open its sheet"
    about["A2"].font = Font(italic=True, color=GREY)
    for j, h in enumerate(["Sheet / table", "Group", "Rows", "Description"], 1):
        c = about.cell(4, j, h)
        c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD_FILL
    for i, t in enumerate(db.info(), 5):
        name = t["name"]
        df = db.read_table(name)
        _write_sheet(wb, name, df, f"{name}", f"{DESCRIPTIONS.get(name, '')} · {len(df):,} rows",
                     color_col="status" if name == "tickets" else None)
        link = about.cell(i, 1, name)
        link.hyperlink = f"#'{name[:31]}'!A1"
        link.font = Font(color="0B57D0", underline="single")
        about.cell(i, 2, t["group"])
        about.cell(i, 3, t["rows"]).number_format = "#,##0"
        about.cell(i, 4, DESCRIPTIONS.get(name, ""))
    for col, w in zip("ABCD", (22, 24, 10, 70)):
        about.column_dimensions[col].width = w
    return _save(wb)


def risk_report_xlsx(risks, t, role):
    """Management report: summary KPIs, ranked risks, action plan, late orders, tickets."""
    wb = Workbook()
    active = [r for r in risks if r["prob"] >= 0.25]
    s = wb.create_sheet("Summary")
    s["A1"] = "PlantPulse – Production Disruption Risk Report"
    s["A1"].font = Font(size=16, bold=True, color=NAVY)
    s["A2"] = f"Plant time {t:%d %b %Y %H:%M} · view: {role} · generated {_stamp()} · source: data/plantpulse.db"
    s["A2"].font = Font(italic=True, color=GREY)
    tti = [r["tti"] for r in active if r["tti"] is not None]
    kpis = [("Active risks", len(active), "0"),
            ("Critical risks", sum(r["severity"] == "Critical" for r in active), "0"),
            ("Expected ₹ at risk (next 48 h)", sum(r["score"] for r in active), '"₹"#,##0'),
            ("₹ protectable if acted now", sum(r["protectable"] for r in active), '"₹"#,##0'),
            ("Earliest impact (hours)", min(tti) if tti else None, "0.0")]
    for i, (k, v, f) in enumerate(kpis, 4):
        s.cell(i, 1, k).font = Font(bold=True)
        c = s.cell(i, 2, v)
        c.number_format, c.font = f, Font(size=12, bold=True, color=NAVY)
    s.column_dimensions["A"].width, s.column_dimensions["B"].width = 34, 18

    rows = [{"Rank": i, "Severity": r["severity"], "Risk": r["title"], "Type": r["type"], "Line": r["line"],
             "Asset": r["asset"], "Chance": r["prob"], "Impact (₹)": round(r["impact"]),
             "Expected loss (₹)": round(r["score"]), "₹ protectable": round(r["protectable"]),
             "Hits in (hrs)": r["tti"], "Owner": r["owner"], "Likely cause": r["cause"],
             "First action": r["actions"][0], "Explanation": r["explanation"].replace("**", "")}
            for i, r in enumerate(risks, 1)]
    _write_sheet(wb, "Risks", pd.DataFrame(rows), "Ranked risks (by expected ₹ loss)",
                 "Chance × impact = expected loss. Severity colours match the app.", color_col="Severity")
    acts = [{"Risk": r["title"], "Severity": r["severity"], "Owner": r["owner"], "Step": n, "Action": a, "Done?": ""}
            for r in risks for n, a in enumerate(r["actions"], 1)]
    _write_sheet(wb, "Action plan", pd.DataFrame(acts), "Action plan", "Tick 'Done?' as actions are completed.", color_col="Severity")
    late = [{"Order": o.order_id, "Customer": o.customer, "Priority": o.priority, "Value (₹)": o.value_inr,
             "Due in (hrs)": o.due_in_hrs, "Slack (hrs)": o.slack_hrs, "At risk because of": r["title"], "Owner": r["owner"]}
            for r in risks for o in r["late"].itertuples()]
    if late:
        ws = _write_sheet(wb, "Late orders", pd.DataFrame(late), "Customer orders that will be late", "")
        for row in ws.iter_rows(min_row=5, min_col=4, max_col=4):
            row[0].number_format = '"₹"#,##0'
    tk = db.read_table("tickets")
    if len(tk):
        _write_sheet(wb, "Tickets", tk, "Escalation tickets", "From the tickets table", color_col="status")
    return _save(wb)
