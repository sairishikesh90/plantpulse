"""Risk engine: detects early disruption signals, estimates business impact, ranks risks,
explains them and recommends actions. Everything is computed at a chosen time `t`
so the dashboard can replay the plant hour by hour."""
import json
import math
import os
import urllib.request
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data"
VIB_LIMIT = 4.5          # mm/s, failure / trip threshold
HORIZON = 48             # hrs: orders inside this window are "at risk"
PLANNED_PM_HRS = 1.5     # planned stop instead of breakdown
VIP_PENALTY, NORMAL_PENALTY = 0.15, 0.05

OWNER = {"Machine": "Maintenance Lead", "Material": "Stores / Procurement",
         "Quality": "Quality Lead", "Workforce": "Shift Supervisor"}
EFFECTIVENESS = {"Machine": 0.8, "Material": 0.7, "Quality": 0.6, "Workforce": 0.75}


def load():
    if not (DATA / "machine_sensors.csv").exists():
        from . import generate_data
        generate_data.main()
    d = {f.stem: pd.read_csv(f) for f in DATA.glob("*.csv")}
    for k in ("machine_sensors", "quality_inspection", "production_log"):
        d[k]["timestamp"] = pd.to_datetime(d[k]["timestamp"])
    d["now"] = d["machine_sensors"]["timestamp"].max()
    return d


def inr(x):
    if x >= 1e5:
        return f"₹{x / 1e5:.1f}L"
    return f"₹{x / 1e3:.0f}K"


def sigmoid(x):
    return 1 / (1 + math.exp(-x))


def severity(prob, impact):
    if prob >= 0.7 and impact >= 2e5:
        return "Critical"
    if prob >= 0.5:
        return "High"
    if prob >= 0.25:
        return "Medium"
    return "Watch"


def orders_at_risk(d, line, lost_hrs, back):
    o = d["orders"][d["orders"].line == line].copy()
    o["due_in_hrs"] = o["due_in_hrs"] + back
    o = o[o.due_in_hrs <= HORIZON]
    late = o[o.slack_hrs < lost_hrs].copy()
    late["penalty"] = np.where(late.priority == "VIP", VIP_PENALTY, NORMAL_PENALTY) * late.value_inr
    return o, late


def line_value_hr(d, line):
    l = d["lines"].set_index("line").loc[line]
    return l.units_per_hr * l.value_per_unit_inr, l


# ---------------------------------------------------------------- detectors
def machine_risks(d, t, back):
    out = []
    s = d["machine_sensors"]
    for m in d["machines"].itertuples():
        hist = s[(s.machine == m.machine) & (s.timestamp <= t)]
        latest = hist.iloc[-1]
        run = hist[hist.status == "RUN"]
        base = run[run.timestamp <= t - timedelta(hours=24)]
        med_v, med_t = base.vibration_mm_s.median(), base.temperature_c.median()
        recent = run.tail(3)
        v, temp = recent.vibration_mm_s.mean(), recent.temperature_c.mean()
        last6 = run.tail(6)
        slope = np.polyfit(range(len(last6)), last6.vibration_mm_s, 1)[0]
        tti = (VIB_LIMIT - v) / slope if slope > 0.03 else None
        since_pm = m.last_pm_hrs_ago - back
        overdue = since_pm - m.pm_interval_hrs
        log = d["maintenance_log"][d["maintenance_log"].machine == m.machine]
        past = log[pd.to_datetime(log.date) <= t]
        failures = past[past.downtime_hrs >= 4]
        mttr = failures.downtime_hrs.mean() if len(failures) else 4.0
        ratio = v / med_v

        if latest.status == "DOWN":
            prob, tti, title = 1.0, 0, f"{m.name} is DOWN now"
        else:
            logit = (max(0, ratio - 1) * 2.5 + max(0, temp - med_t) / 10
                     + ((24 - tti) / 24 * 1.5 if tti is not None and tti < 24 else 0)
                     + min(max(overdue, 0) / 100, 1)
                     + (0.3 * len(failures) if ratio > 1.3 else 0) - 3.0)
            prob = sigmoid(logit)
            title = f"{m.name} breakdown risk"

        lost = mttr * 0.5  # one of two machines on the line -> ~half line capacity
        val_hr, l = line_value_hr(d, m.line)
        orders, late = orders_at_risk(d, m.line, lost, back)
        impact = lost * val_hr + late.penalty.sum()
        planned_cost = PLANNED_PM_HRS * 0.5 * val_hr

        ev = [f"Vibration {v:.2f} mm/s vs normal {med_v:.2f} ({ratio:.1f}x), trend {slope:+.2f} mm/s per hr",
              f"Temperature {temp:.1f}°C vs normal {med_t:.1f}°C ({temp - med_t:+.1f}°C)",
              f"Micro-stops last 3 hrs: {int(recent.micro_stops.sum())}"]
        if overdue > 0:
            ev.append(f"Preventive maintenance overdue by {overdue:.0f} hrs (interval {m.pm_interval_hrs} hrs)")
        if len(failures):
            ev.append(f"Failed {len(failures)}x before with same pattern: " + "; ".join(
                f"{r.date} – {r.root_cause}" for r in failures.itertuples()))

        cause = failures.root_cause.iloc[-1] if len(failures) else ("Wear due to overdue PM" if overdue > 0 else "Mechanical wear")
        sister = d["machines"][(d["machines"].line == m.line) & (d["machines"].machine != m.machine)].name.iloc[0]
        actions = [
            f"Plan a {PLANNED_PM_HRS} hr maintenance stop at the next shift change instead of a ~{mttr:.0f} hr breakdown (saves {inr(max(impact - planned_cost, 0))})",
            f"Keep spare kit ready for '{cause}' (past fix: {failures.fix.iloc[-1] if len(failures) else 'inspect & lubricate'})",
        ]
        if len(late):
            actions.append(f"Move {', '.join(late.order_id)} to sister machine {sister} first to protect delivery")
        out.append(dict(type="Machine", line=m.line, asset=m.name, title=title, prob=prob,
                        tti=tti, lost_hrs=lost, impact=impact, evidence=ev, cause=cause,
                        actions=actions, orders=orders, late=late, key=m.machine))
    return out


def quality_risks(d, t, back):
    out = []
    q = d["quality_inspection"]
    for line in d["lines"].line:
        h = q[(q.line == line) & (q.timestamp <= t)].copy()
        h["rate"] = h.defects / h.inspected
        base = h[h.timestamp <= t - timedelta(hours=24)].rate.median()
        recent = h.tail(6).rate.mean()
        slope = np.polyfit(range(12), h.tail(12).rate, 1)[0]
        ratio = recent / max(base, 0.005)
        prob = sigmoid(min(ratio - 1, 3) * 1.2 + (1 if slope > 0.001 else 0) - 2.5)
        if prob < 0.35:
            continue
        val_hr, l = line_value_hr(d, line)
        excess = max(recent - base, 0)
        scrap = excess * l.units_per_hr * 24 * l.value_per_unit_inr
        orders, _ = orders_at_risk(d, line, 0, back)
        impact = scrap + 0.10 * orders.value_inr.sum()  # rejection exposure

        # root-cause hint: which machine on this line is drifting?
        s = d["machine_sensors"]
        hint, best = None, 0
        for m in d["machines"][d["machines"].line == line].itertuples():
            mh = s[(s.machine == m.machine) & (s.timestamp <= t) & (s.status == "RUN")]
            dt = mh.tail(6).temperature_c.mean() - mh[mh.timestamp <= t - timedelta(hours=24)].temperature_c.median()
            if dt > best:
                best, hint = dt, m
        ev = [f"Defect rate last 6 hrs {recent:.1%} vs normal {base:.1%} ({ratio:.1f}x)",
              f"Trend {'rising' if slope > 0.001 else 'flat'} over last 12 hrs ({slope * 100:+.2f} pts/hr)"]
        cause = "Process drift"
        if hint is not None and best > 2:
            ev.append(f"{hint.name} temperature up {best:+.1f}°C in same window")
            log = d["maintenance_log"][d["maintenance_log"].machine == hint.machine]
            cause = log.root_cause.iloc[-1] if len(log) else f"{hint.name} overheating"
            if len(log):
                ev.append(f"Past event on {hint.name}: {log.issue_note.iloc[-1]} → {log.root_cause.iloc[-1]}")
        actions = [f"Stop & inspect {hint.name if hint is not None else 'tooling'} for '{cause}' at next break",
                   "Raise inspection to 100% and quarantine last 6 hrs of output",
                   f"Hold shipment checks on {', '.join(orders.order_id) or 'open orders'} before dispatch"]
        out.append(dict(type="Quality", line=line, asset=f"Line {line}", title=f"Quality drift on {l.process}",
                        prob=prob, tti=6, lost_hrs=excess * 24, impact=impact, evidence=ev, cause=cause,
                        actions=actions, orders=orders, late=orders.iloc[0:0].assign(penalty=0.0), key=line))
    return out


def material_risks(d, t, back):
    out = []
    for r in d["materials"].itertuples():
        stock = r.stock_now + r.consumption_per_hr * back
        cover = stock / r.consumption_per_hr
        delay_known = back <= r.delay_notified_hrs_ago and r.delay_hrs > 0
        arrival = r.eta_hrs_from_now + back + (r.delay_hrs if delay_known else 0)
        gap = arrival - cover
        prob = 0.95 if gap > 2 else 0.6 if gap > 0 else 0.3 if gap > -3 else 0
        if prob < 0.25:
            continue
        lost = max(gap, 0.5)
        val_hr, l = line_value_hr(d, r.line)
        orders, late = orders_at_risk(d, r.line, lost, back)
        impact = lost * val_hr + late.penalty.sum()
        ev = [f"Stock {stock:.0f} units = {cover:.1f} hrs of cover at {r.consumption_per_hr}/hr",
              f"Next delivery from {r.supplier} in {arrival:.1f} hrs" + (f" (delayed by {r.delay_hrs} hrs, notified {r.delay_notified_hrs_ago} hrs ago)" if delay_known else ""),
              f"Line {r.line} would starve for ~{max(gap, 0):.1f} hrs"]
        actions = [f"Call {r.supplier} to expedite / split delivery; arrange alternate supplier for {r.material}",
                   f"Resequence {l.process}: run jobs not using {r.material} after {cover:.0f} hrs",
                   f"Prioritise remaining stock for {', '.join(late.order_id) or 'VIP orders'}"]
        out.append(dict(type="Material", line=r.line, asset=r.material, title=f"{r.material} shortage",
                        prob=prob, tti=cover, arrival=arrival, lost_hrs=lost, impact=impact, evidence=ev,
                        cause="Supplier delivery delay", actions=actions, orders=orders, late=late, key=r.material))
    return out


def workforce_risks(d, t, back):
    out = []
    for r in d["shift_schedule"].itertuples():
        known = back <= r.notified_hrs_ago
        confirmed = r.confirmed_ops if known else r.planned_ops
        cert = r.certified_confirmed if known else r.certified_needed
        ratio = confirmed / r.planned_ops
        cert_short = r.certified_needed - cert
        loss = max(1 - ratio, cert_short / r.certified_needed * 0.5)
        if loss < 0.1:
            continue
        lost = loss * 8
        val_hr, l = line_value_hr(d, r.line)
        orders, late = orders_at_risk(d, r.line, lost, back)
        impact = lost * val_hr + late.penalty.sum()
        ev = [f"{r.next_shift}: {confirmed}/{r.planned_ops} operators confirmed ({ratio:.0%})",
              f"Certified operators for critical stations: {cert}/{r.certified_needed}",
              f"Expected capacity loss {loss:.0%} ≈ {lost:.1f} line-hours"]
        actions = [f"Call in {r.planned_ops - confirmed} operators on overtime / borrow from lines with spare capacity",
                   f"Move {cert_short} certified operator(s) from another line to {l.process} critical stations",
                   f"Run {', '.join(late.order_id) or 'VIP orders'} first in the shift"]
        out.append(dict(type="Workforce", line=r.line, asset=f"{r.next_shift} – {l.process}",
                        title=f"Staff shortage on {l.process} next shift", prob=0.85, tti=r.starts_in_hrs + back,
                        lost_hrs=lost, impact=impact, evidence=ev, cause="Absenteeism / skill gap",
                        actions=actions, orders=orders, late=late, key=f"{r.line}-shift"))
    return out


def explain(r):
    when = "now" if r["tti"] == 0 else (f"in ~{r['tti']:.0f} hrs" if r["tti"] is not None else "in the coming shift")
    late = r["late"]
    txt = (f"**{r['title']}** – {r['prob']:.0%} chance of disruption {when}. "
           f"Likely cause: **{r['cause']}**. If nothing is done, Line {r['line']} loses about "
           f"{r['lost_hrs']:.1f} line-hours, putting **{inr(r['impact'])}** at risk")
    if len(late):
        txt += f" and delaying {', '.join(f'{o.order_id} ({o.customer}, {o.priority})' for o in late.itertuples())}"
    return txt + f". Owner: **{OWNER[r['type']]}**."


def analyse(d, t, obs=(), fb=None):
    """obs: user observations [{asset, symptom, note, by, at}]; fb: {risk key: +confirmed / -false alarms}"""
    fb = fb or {}
    back = (d["now"] - t) / timedelta(hours=1)
    risks = machine_risks(d, t, back) + quality_risks(d, t, back) + material_risks(d, t, back) + workforce_risks(d, t, back)
    for r in risks:  # human-in-the-loop: user reports and alert feedback shift the probability
        logit = math.log(min(max(r["prob"], 1e-3), 0.999) / (1 - min(max(r["prob"], 1e-3), 0.999)))
        mine = [o for o in obs if o["asset"] == r["asset"]]
        for o in mine:
            r["evidence"].insert(0, f"👷 {o['by']} reported at {o['at']}: {o['symptom']}" + (f" – {o['note']}" if o["note"] else ""))
        n = fb.get(r["key"], 0)
        if n:
            r["evidence"].append(f"🧠 Team feedback on this alert: {'+' if n > 0 else ''}{n} ({'confirmed' if n > 0 else 'false alarm'})")
        r["prob"] = sigmoid(logit + 1.5 * min(len(mine), 2) + 0.8 * n)
    risks = [r for r in risks if r["prob"] >= 0.12]
    for r in risks:
        r["score"] = r["prob"] * r["impact"]
        r["severity"] = severity(r["prob"], r["impact"])
        r["owner"] = OWNER[r["type"]]
        r["protectable"] = r["score"] * EFFECTIVENESS[r["type"]]
        r["explanation"] = explain(r)
    return sorted(risks, key=lambda r: r["score"], reverse=True)


def ask_claude(r, role):
    """Optional deeper AI analysis. Needs ANTHROPIC_API_KEY; numbers come only from the engine."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    facts = {k: r[k] for k in ("title", "type", "line", "asset", "cause", "evidence", "actions", "owner")}
    facts.update(prob=round(r["prob"], 2), hours_to_impact=r["tti"], impact_inr=round(r["impact"]),
                 late_orders=r["late"][["order_id", "customer", "priority"]].to_dict("records"))
    prompt = (f"You are a manufacturing plant copilot. Explain this disruption risk to a {role} in 4 short bullet points: "
              f"what is happening, why, business impact, what to do in the next hour. Use ONLY these facts, do not invent numbers.\n"
              f"{json.dumps(facts, default=str)}")
    body = json.dumps({"model": os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5"), "max_tokens": 400,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())["content"][0]["text"]
    except Exception as e:  # network at hackathons is flaky; never break the demo
        return f"(AI call failed: {e})"
