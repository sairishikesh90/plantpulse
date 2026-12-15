"""PlantPulse Assistant: answers shop-floor questions with immediate actions, using the live
risk list + past maintenance history. Works offline (rule-based); uses Claude if ANTHROPIC_API_KEY is set."""
import json
import os
import re
import urllib.request

from . import engine as E

ICON = {"Machine": "⚙️", "Material": "📦", "Quality": "🧪", "Workforce": "👥"}
TOPICS = {
    "Material": ["material", "stock", "supplier", "coil", "shortage", "delivery", "inventory"],
    "Workforce": ["staff", "operator", "shift", "absent", "worker", "people", "manpower"],
    "Quality": ["quality", "defect", "scrap", "reject", "burr"],
    "Machine": ["machine", "breakdown", "maintenance", "failure", "downtime"],
}
SYMPTOMS = {
    "noise": ["noise", "grinding", "sound"], "vibration": ["vibration", "vibrating", "shaking"],
    "overheating": ["overheat", "hot", "heating", "temperature", "burning"], "leak": ["leak", "oil", "coolant"],
    "defects": ["burr", "defect"], "misfire": ["misfire", "torch"], "slip": ["slip", "belt", "conveyor"],
}
SUGGESTIONS = ["What should I do right now?", "Is CNC-03 safe to run?", "Which orders will be late?",
               "Steel coil status?", "Machine making grinding noise, what to do?", "Show past failures"]


def _when(r):
    return "happening NOW" if r["tti"] == 0 else f"in ~{r['tti']:.0f} hrs" if r["tti"] else "next shift"


def _card(r, n_actions=2):
    acts = "\n".join(f"   → {a}" for a in r["actions"][:n_actions])
    return (f"{ICON[r['type']]} **{r['title']}** (Line {r['line']}) – {r['prob']:.0%} risk, "
            f"{E.inr(r['impact'])} at stake, {_when(r)}. Owner: {r['owner']}\n{acts}")


def _history(log, rows):
    return "\n".join(f"   • {x.date} {x.machine}: {x.issue_note} → cause: {x.root_cause}; fix: {x.fix} ({x.downtime_hrs} h down)"
                     for x in rows.itertuples())


def rule_answer(q, risks, d):
    ql = q.lower()
    machines, log = d["machines"], d["maintenance_log"]

    # 1) a specific machine
    for m in machines.itertuples():
        if m.name.lower() in ql or re.search(rf"\b{m.machine.lower()}\b", ql):
            r = next((r for r in risks if r["key"] == m.machine), None)
            past = log[log.machine == m.machine]
            head = _card(r, 3) if r else f"✅ **{m.name}** shows no warning signs right now – safe to run."
            if r and r["prob"] >= 0.5:
                head = f"⚠️ **Not safe to run unattended.**\n" + head
            hist = f"\n\n📜 **Past events on {m.name}:**\n{_history(log, past)}" if len(past) else ""
            return head + hist

    # 2) a specific order
    mo = re.search(r"so-?(\d+)", ql)
    if mo:
        oid = f"SO-{mo.group(1)}"
        o = d["orders"][d["orders"].order_id == oid]
        if o.empty:
            return f"I can't find order {oid}."
        o = o.iloc[0]
        hit = [r for r in risks if oid in set(r["late"].order_id)]
        if not hit:
            return f"✅ **{oid}** ({o.customer}, {o.priority}) is on track – due in {o.due_in_hrs} hrs."
        return f"⚠️ **{oid}** ({o.customer}, {o.priority}, {E.inr(o.value_inr)}) will be late because of:\n" + "\n".join(_card(r) for r in hit)

    # 3) late orders in general
    if "order" in ql or "late" in ql or "customer" in ql or "delivery" in ql and "supplier" not in ql:
        rows = [(o, r) for r in risks for o in r["late"].itertuples()]
        if not rows:
            return "✅ No customer orders are at risk of being late right now."
        return "📦 **Orders at risk of being late:**\n" + "\n".join(
            f"   • {o.order_id} – {o.customer} ({o.priority}, {E.inr(o.value_inr)}) due in {o.due_in_hrs:.0f} hrs ← {r['title']}. Do: {r['actions'][0]}"
            for o, r in rows)

    # 4) a symptom -> match with past fixes
    hits = [k for k, words in SYMPTOMS.items() if any(re.search(rf"\b{w}", ql) for w in words)]
    if hits:
        words = [w for k in hits for w in SYMPTOMS[k]]
        mask = log.apply(lambda x: any(w in f"{x.issue_note} {x.root_cause}".lower() for w in words), axis=1)
        past = log[mask]
        ans = f"🔎 Symptom: **{', '.join(hits)}**. Immediate steps:\n   1. Reduce speed/load, and stop the machine if it gets worse\n" \
              f"   2. Report it in **👷 Report an observation** so the risk score updates\n   3. Call the Maintenance Lead for an inspection"
        if len(past):
            ans += f"\n\n📜 **Same symptom seen before – what fixed it:**\n{_history(log, past)}"
            ans += f"\n\n💡 Most likely cause from history: **{past.root_cause.mode()[0]}** → keep spare parts for: {past.fix.iloc[-1]}"
        return ans

    # 5) past failures
    if any(w in ql for w in ["history", "past", "before", "previous", "failed"]):
        return f"📜 **Maintenance history ({len(log)} events):**\n{_history(log, log)}"

    # 6) a line or topic
    for l in d["lines"].itertuples():
        if re.search(rf"\b{l.line.lower()}\b", ql) or l.process.lower() in ql:
            lr = [r for r in risks if r["line"] == l.line]
            return (f"**Line {l.line} – {l.process}:**\n" + "\n".join(_card(r) for r in lr)) if lr else f"✅ Line {l.line} ({l.process}) is healthy."
    for typ, words in TOPICS.items():
        if any(w in ql for w in words):
            tr = [r for r in risks if r["type"] == typ]
            return "\n".join(_card(r) for r in tr) if tr else f"✅ No {typ.lower()} risks right now."

    # 7) default: priorities
    top = [r for r in risks if r["prob"] >= 0.25][:3]
    if not top:
        return "✅ All lines healthy. Nothing urgent."
    return "🚨 **Do these now, in this order (highest ₹ risk first):**\n" + "\n".join(
        f"{i}. {_card(r, 1)}" for i, r in enumerate(top, 1))


def answer(q, risks, d):
    """Returns (text, source)."""
    base = rule_answer(q, risks, d)
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return base, "PlantPulse rules + plant history"
    ctx = [{k: r[k] for k in ("title", "line", "owner", "actions", "evidence")} | {"prob": round(r["prob"], 2), "impact_inr": round(r["impact"])}
           for r in risks[:6]]
    prompt = (f"You are PlantPulse, a manufacturing plant assistant. Answer the user's question in max 6 short lines with "
              f"immediate actions. Use ONLY the facts below; never invent numbers.\nLive risks: {json.dumps(ctx, default=str)}\n"
              f"Maintenance history: {d['maintenance_log'].to_dict('records')}\nDraft answer: {base}\nQuestion: {q}")
    body = json.dumps({"model": os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5"), "max_tokens": 400,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.loads(resp.read())["content"][0]["text"], "Claude + plant data"
    except Exception:
        return base, "PlantPulse rules + plant history (AI offline)"
