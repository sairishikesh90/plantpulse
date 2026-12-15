"""PlantPulse web UI – zero extra installs (Python stdlib http.server + SQLite + pandas + plotly).
Run: python run.py  ->  http://localhost:8501"""
import html
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs

from . import chatbot
from . import db
from . import engine as E
from . import excel_export as X
from .ml_model import FailureModel

D = E.load()            # plant data from the SQLite database
MODEL = FailureModel()  # trained on the ai4i_records table
PLOTLY_JS = get_plotlyjs().encode()


def live_risks(t, role=None):
    """Risks at plant time t, including user observations and feedback stored in the database."""
    rs = E.analyse(D, t, db.observations(), db.feedback())
    return [r for r in rs if role is None or r["type"] in ROLE_TYPES[role]]
SYMPTOMS = ["Unusual noise / grinding", "Burning smell / overheating", "Oil or coolant leak",
            "Running slow / jerky", "Defects seen on parts", "Abnormal vibration felt"]
SEV = {"Critical": ("#d93025", "#fce8e6", "Act now – high chance & big ₹ impact"),
       "High": ("#e8710a", "#feefe3", "Likely – plan action this shift"),
       "Medium": ("#c49000", "#fef7e0", "Possible – keep an eye"),
       "Watch": ("#5f6368", "#f1f3f4", "Early sign – monitor")}
ICON = {"Machine": "⚙️", "Material": "📦", "Quality": "🧪", "Workforce": "👥"}
ROLE_TYPES = {"Plant Manager": ["Machine", "Material", "Quality", "Workforce"],
              "Maintenance Lead": ["Machine", "Quality"],
              "Shift Supervisor": ["Workforce", "Material", "Quality", "Machine"],
              "Stores / Procurement": ["Material"]}
TIMES = list(pd.date_range(D["now"] - timedelta(hours=24), D["now"], freq="h"))
esc = html.escape

CSS = """
*{box-sizing:border-box}body{font-family:'Segoe UI',Roboto,Arial,sans-serif;margin:0;background:#eef2f6;color:#1f2933}
header{background:linear-gradient(90deg,#0b3d5c,#12608f);color:#fff;padding:14px 24px;display:flex;align-items:center;gap:18px;flex-wrap:wrap;position:sticky;top:0;z-index:5;box-shadow:0 2px 6px #0003}
.brand h1{font-size:20px;margin:0}.brand small{opacity:.8}
header form{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-left:auto}header label{font-size:13px}
select,button,input{padding:7px 11px;border-radius:8px;border:1px solid #cfd6de;font-size:14px;font-family:inherit}
button{cursor:pointer;background:#fff}button:hover{filter:brightness(.95)}.primary{background:#0b57d0;color:#fff;border:none}.play{background:#1e8e3e;color:#fff;border:none}
.dl{display:inline-block;background:#1d6f42;color:#fff;padding:7px 13px;border-radius:8px;text-decoration:none;font-size:13px;font-weight:600;white-space:nowrap}
.dl:hover{background:#185c37}.dl::before{content:'⬇ ';font-weight:700}
main{padding:16px 24px;max-width:1400px;margin:auto}
nav{display:flex;gap:8px;flex-wrap:wrap;margin:6px 0 14px}nav a{padding:8px 14px;border-radius:20px;background:#fff;color:#0b3d5c;text-decoration:none;font-weight:600;font-size:14px;box-shadow:0 1px 2px #0001}
nav a.on{background:#0b3d5c;color:#fff}
.grid{display:grid;gap:14px}.g4{grid-template-columns:repeat(auto-fit,minmax(210px,1fr))}.g2{grid-template-columns:repeat(auto-fit,minmax(380px,1fr))}
.box{background:#fff;border-radius:12px;padding:14px 18px;box-shadow:0 1px 3px #0001}
.kpi .v{font-size:28px;font-weight:700}.kpi .l{font-weight:600}.kpi .h{color:#66727f;font-size:12px}
.legend{display:flex;gap:8px;flex-wrap:wrap;font-size:12px;margin:2px 0 12px}.chip{border-radius:14px;padding:3px 10px;font-size:12px;font-weight:600;display:inline-block}
.bar{height:8px;background:#e6eaee;border-radius:6px;overflow:hidden}.bar>div{height:100%}
.now li{margin:8px 0}.now b{color:#0b3d5c}
.line{border-left:6px solid;}.line .st{font-weight:700}
.card{background:#fff;border-radius:12px;margin:14px 0;box-shadow:0 1px 3px #0001;border-top:5px solid}
.card summary{padding:14px 18px;cursor:pointer;list-style:none}.card summary::-webkit-details-marker{display:none}
.ttl{font-size:16px;font-weight:700}.chips{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.cbody{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px;padding:0 18px 16px}
.sec{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:#66727f;font-weight:700;margin:10px 0 4px}
.todo{background:#e8f0fe;border-radius:10px;padding:10px 16px;grid-column:1/-1}.todo li{margin:5px 0}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #eee;padding:6px 8px;text-align:left}th{background:#f4f6f8}
.ai{background:#fef7e0;border-radius:8px;padding:10px 14px;white-space:pre-wrap;margin-top:8px}.note{color:#66727f;font-size:13px}
.chat{max-height:520px;overflow:auto;display:flex;flex-direction:column;gap:10px;padding:6px}
.msg{max-width:85%;padding:10px 14px;border-radius:14px;line-height:1.5;font-size:14px}.me{align-self:flex-end;background:#0b57d0;color:#fff;border-bottom-right-radius:4px}
.bot{align-self:flex-start;background:#f1f4f8;border-bottom-left-radius:4px}.src{font-size:11px;color:#66727f;margin-top:4px}
.sugg button{border-radius:16px;margin:3px;font-size:13px;background:#e8f0fe;border:none;color:#0b3d5c}
.fab{position:fixed;right:22px;bottom:22px;background:#0b57d0;color:#fff;padding:14px 18px;border-radius:30px;text-decoration:none;font-weight:700;box-shadow:0 4px 12px #0004}
@media(max-width:700px){header form{margin-left:0}main{padding:12px}}
"""


# ---------------------------------------------------------------- helpers
def md(s):
    s = esc(s)
    parts = s.split("**")
    return "".join(f"<b>{p}</b>" if i % 2 else p for i, p in enumerate(parts)).replace("\n", "<br>")


def table(df):
    head = "".join(f"<th>{esc(str(c))}</th>" for c in df.columns)
    rows = "".join("<tr>" + "".join(f"<td>{esc(str(v))}</td>" for v in row) + "</tr>" for row in df.values)
    return f"<table><tr>{head}</tr>{rows}</table>"


def chip(text, fg, bg):
    return f"<span class='chip' style='color:{fg};background:{bg}'>{text}</span>"


def when(r):
    return "NOW" if r["tti"] == 0 else f"in ~{r['tti']:.0f} h" if r["tti"] else "next shift"


def fig_html(fig, h=250):
    fig.update_layout(height=h, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=-0.3),
                      plot_bgcolor="#fff", paper_bgcolor="#fff", font=dict(size=11))
    return fig.to_html(full_html=False, include_plotlyjs=False, config={"displayModeBar": False})


def chart(r, t):
    lo = t - timedelta(hours=48)
    fig = go.Figure()
    if r["type"] == "Machine":
        s = D["machine_sensors"]
        h = s[(s.machine == r["key"]) & (s.timestamp.between(lo, t))]
        fig.add_scatter(x=h.timestamp, y=h.vibration_mm_s, name="Vibration (mm/s)", line=dict(color="#0b57d0", width=2.5))
        fig.add_scatter(x=h.timestamp, y=h.temperature_c, name="Temperature (°C)", yaxis="y2", line=dict(color="#e8710a", dash="dot"))
        fig.add_hline(y=E.VIB_LIMIT, line_color="#d93025", line_dash="dash", annotation_text="breakdown limit")
        fig.update_layout(yaxis2=dict(overlaying="y", side="right", showgrid=False), yaxis_title="mm/s")
    elif r["type"] == "Quality":
        q = D["quality_inspection"]
        h = q[(q.line == r["key"]) & (q.timestamp.between(lo, t))]
        fig.add_scatter(x=h.timestamp, y=h.defects / h.inspected * 100, name="Defect rate %", mode="lines+markers", line=dict(color="#c49000"))
        fig.update_layout(yaxis_title="% defective")
    elif r["type"] == "Material":
        m = D["materials"].set_index("material").loc[r["key"]]
        stock = r["tti"] * m.consumption_per_hr
        xs = [t + timedelta(hours=h) for h in range(25)]
        fig.add_scatter(x=xs, y=[max(stock - m.consumption_per_hr * h, 0) for h in range(25)], name="Stock left", fill="tozeroy", line=dict(color="#0b57d0"))
        fig.add_vline(x=t + timedelta(hours=r["arrival"]), line_color="#1e8e3e", line_dash="dash")
        fig.add_annotation(x=t + timedelta(hours=r["arrival"]), y=stock, text="🚚 truck arrives", showarrow=False)
        fig.update_layout(yaxis_title="units")
    else:
        w = D["shift_schedule"].set_index("line").loc[r["line"]]
        conf = [float(e.split(": ")[1].split("/")[0]) for e in r["evidence"][:2] if ": " in e and "/" in e][:2]
        fig.add_bar(x=["All operators", "Certified operators"], y=[w.planned_ops, w.certified_needed], name="Needed", marker_color="#c5cbd3")
        fig.add_bar(x=["All operators", "Certified operators"], y=conf, name="Confirmed", marker_color="#d93025")
    return fig_html(fig)


def matrix(active):
    fig = go.Figure()
    for r in active:
        c = SEV[r["severity"]][0]
        fig.add_scatter(x=[r["prob"] * 100], y=[r["impact"] / 1e5], mode="markers+text", text=[r["asset"]], textposition="top center",
                        marker=dict(size=18, color=c, line=dict(color="#fff", width=2)), name=r["title"], showlegend=False,
                        hovertemplate=f"{esc(r['title'])}<br>%{{x:.0f}}% chance · ₹%{{y:.1f}}L<extra></extra>")
    fig.add_shape(type="rect", x0=50, x1=100, y0=2, y1=max([r["impact"] / 1e5 for r in active] + [4]) * 1.2, fillcolor="#fce8e6", opacity=0.5, line_width=0, layer="below")
    fig.add_annotation(x=97, y=max([r["impact"] / 1e5 for r in active] + [4]) * 1.15, text="ACT FIRST", showarrow=False, xanchor="right", font=dict(color="#d93025"))
    fig.update_layout(xaxis=dict(title="Chance of disruption (%)", range=[0, 105]), yaxis=dict(title="₹ impact (lakhs)", rangemode="tozero"))
    return fig_html(fig, 280)


# ---------------------------------------------------------------- tabs
def tab_overview(q, t, role, risks, active, hidden, base):
    tti = [r["tti"] for r in active if r["tti"] is not None]
    kpis = [("🚨", len(active), "Active risks", f"{sum(r['severity'] == 'Critical' for r in active)} critical – need action"),
            ("💰", E.inr(sum(r["score"] for r in active)) if active else "₹0", "Expected ₹ at risk", "chance × impact, next 48 h"),
            ("⏱", f"{min(tti):.0f} h" if tti else "—", "Time to first impact", "your window to act"),
            ("🛡", E.inr(sum(r["protectable"] for r in active)) if active else "₹0", "₹ you can save", "if recommended actions are taken now")]
    out = "<div class='grid g4'>" + "".join(
        f"<div class='box kpi'><div class='l'>{i} {l}</div><div class='v'>{v}</div><div class='h'>{h}</div></div>" for i, v, l, h in kpis) + "</div>"

    top = active[:3]
    now_list = "".join(f"<li><b>{ICON[r['type']]} {esc(r['actions'][0])}</b><br><span class='note'>{esc(r['title'])} · owner: {esc(r['owner'])} · "
                       f"impact {when(r)} · {E.inr(r['impact'])}</span></li>" for r in top) or "<li>✅ Nothing urgent. All lines healthy.</li>"
    out += (f"<div class='grid g2' style='margin-top:14px'><div class='box now'><div class='ttl'>🔥 Do this now</div>"
            f"<p class='note'>Top actions ranked by ₹ risk. Click a card below for details.</p><ol>{now_list}</ol></div>"
            f"<div class='box'><div class='ttl'>🎯 Risk matrix</div><p class='note'>Top-right = likely <b>and</b> expensive → handle first.</p>"
            f"{matrix(active) if active else '<p>No active risks.</p>'}</div></div>")

    lines = ""
    for l in D["lines"].itertuples():
        lr = [r for r in active if r["line"] == l.line]
        sev = lr[0]["severity"] if lr else None
        c, bg, _ = SEV.get(sev, ("#1e8e3e", "#e6f4ea", ""))
        health = 100 - int(max([r["prob"] for r in lr] + [0]) * 100)
        lines += (f"<div class='box line' style='border-color:{c}'><b>{l.line} · {l.process}</b><div class='st' style='color:{c}'>{sev or 'Healthy'}"
                  f" · {len(lr)} risk(s)</div><div class='note'>Health {health}%</div><div class='bar'><div style='width:{health}%;background:{c}'></div></div></div>")
    out += f"<h3 style='margin:18px 0 8px'>🏭 Production lines</h3><div class='grid g4'>{lines}</div>"

    assets = "".join(f"<option>{esc(n)}</option>" for n in D["machines"].name)
    syms = "".join(f"<option>{esc(s)}</option>" for s in SYMPTOMS)
    out += (f"<div class='box' style='margin-top:14px;border-left:6px solid #1e8e3e'><b>👷 Seen something on the floor? Report it</b> "
            f"<span class='note'>– sensors can miss noise, smell or leaks. Your report raises the risk score immediately.</span>"
            f"<form method='post' action='/observe' style='margin-top:8px;display:flex;gap:8px;flex-wrap:wrap'>{hidden}"
            f"<select name='asset'>{assets}</select><select name='symptom'>{syms}</select>"
            f"<input name='note' placeholder='Short note (optional)' style='flex:1;min-width:200px'><button class='primary'>Submit report</button></form></div>")

    out += (f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin:18px 0 4px'>"
            f"<h3 style='margin:0'>📋 All risks – ranked by ₹ risk</h3>"
            f"<a class='dl' href='/export?{urlencode({**base, 'kind': 'risks'})}'>Download risk report (Excel)</a></div><div class='legend'>") + "".join(
        chip(f"{k}: {v[2]}", v[0], v[1]) for k, v in SEV.items()) + "</div>"
    if not risks:
        out += "<p>✅ No disruption signals for this view.</p>"
    ai_for = q.get("ai", [None])[0]
    for i, r in enumerate(risks, 1):
        c, bg, _ = SEV[r["severity"]]
        late = table(r["late"][["order_id", "customer", "priority", "value_inr", "due_in_hrs", "slack_hrs"]]) if len(r["late"]) else ""
        ai = ""
        if ai_for == r["key"]:
            ans = E.ask_claude(r, role) or "Set ANTHROPIC_API_KEY before starting the server to enable the AI deep-dive."
            ai = f"<div class='ai'>🤖 {esc(ans)}</div>"
        chips = (chip(r["severity"], "#fff", c) + chip(f"⏱ impact {when(r)}", c, bg) + chip(f"💰 {E.inr(r['impact'])}", c, bg)
                 + chip(f"👤 {r['owner']}", "#0b3d5c", "#e8f0fe") + chip(f"Line {r['line']}", "#3c4043", "#f1f3f4"))
        out += f"""
<details class='card' style='border-color:{c}' {'open' if i <= 2 or ai_for == r['key'] else ''}>
<summary><div class='ttl'>{ICON[r['type']]} #{i} {esc(r['title'])}</div><div class='chips'>{chips}</div>
<div style='display:flex;align-items:center;gap:10px;margin-top:8px'><span class='note' style='width:150px'>Chance: <b>{r['prob']:.0%}</b></span>
<div class='bar' style='flex:1'><div style='width:{r['prob'] * 100:.0f}%;background:{c}'></div></div></div></summary>
<div class='cbody'><div><div class='sec'>What's happening</div><p>{md(r['explanation'])}</p>
<div class='sec'>Why we think so</div><ul>{''.join(f'<li>{esc(e)}</li>' for e in r['evidence'])}</ul>
{('<div class="sec">Customer orders that will be late</div>' + late) if late else ''}</div>
<div><div class='sec'>Trend</div>{chart(r, t)}</div>
<div class='todo'><div class='sec'>✅ What to do</div><ol>{''.join(f'<li>{esc(a)}</li>' for a in r['actions'])}</ol>
<form method='post' action='/escalate' style='display:inline'>{hidden}<input type='hidden' name='key' value='{esc(r['key'])}'>
<button class='primary'>📣 Escalate to {esc(r['owner'])}{' + Plant Manager' if r['severity'] == 'Critical' else ''}</button></form>
<a href='/?{urlencode({**base, 'ai': r['key']})}'><button>🤖 AI deep-dive</button></a>
<form method='post' action='/feedback' style='display:inline;margin-left:10px'>{hidden}<input type='hidden' name='key' value='{esc(r['key'])}'>
<span class='note'>Was this alert right?</span> <button name='v' value='1'>👍 Yes</button> <button name='v' value='-1'>👎 False alarm</button></form>{ai}</div></div></details>"""
    return out


def tab_chat(hidden):
    msgs = "".join(f"<div class='msg me'>{esc(m['q'])}</div><div class='msg bot'>{md(m['a'])}<div class='src'>source: {esc(m['src'])} · {m['at']}</div></div>"
                   for m in db.chat()) or "<div class='msg bot'>👋 Hi! I'm the PlantPulse assistant. Ask me what to do now, about a machine, an order, a symptom, or past failures. I answer from the live risk list and the plant's maintenance history.</div>"
    sugg = "".join(f"<button name='q' value='{esc(s)}'>{esc(s)}</button>" for s in chatbot.SUGGESTIONS)
    return (f"<div class='box'><div class='ttl'>💬 PlantPulse Assistant – immediate actions from live data + past history</div>"
            f"<div class='chat' id='chat'>{msgs}</div>"
            f"<form method='post' action='/chat' class='sugg' style='margin-top:8px'>{hidden}{sugg}</form>"
            f"<form method='post' action='/chat' style='display:flex;gap:8px;margin-top:8px'>{hidden}"
            f"<input name='q' autofocus placeholder='e.g. CNC-03 is making noise, what should I do?' style='flex:1'><button class='primary'>Send</button></form>"
            f"<form method='post' action='/chat_clear' style='margin-top:6px'>{hidden}<button>Clear chat</button></form></div>"
            f"<script>var c=document.getElementById('chat');c.scrollTop=c.scrollHeight</script>")


def tab_check(q, role):
    f = {k: q.get(k, [v])[0] for k, v in dict(typ="M", air="300", proc="310", rpm="1500", torque="40", wear="100").items()}
    res = ""
    if "go" in q:
        p = MODEL.predict(f["typ"], float(f["air"]), float(f["proc"]), float(f["rpm"]), float(f["torque"]), float(f["wear"]))
        c = "#d93025" if p["prob"] >= 0.5 else "#e8710a" if p["prob"] >= 0.25 else "#1e8e3e"
        verdict = "🔴 Likely to fail – stop & fix" if p["prob"] >= 0.5 else "🟠 Watch closely" if p["prob"] >= 0.25 else "🟢 Healthy – safe to run"
        res = (f"<div class='box' style='border-top:5px solid {c};margin-top:14px'><div class='ttl' style='color:{c}'>{verdict}</div>"
               f"<div style='display:flex;align-items:center;gap:10px;margin:8px 0'><b style='font-size:26px;color:{c}'>{p['prob']:.0%}</b>"
               f"<div class='bar' style='flex:1'><div style='width:{p['prob'] * 100:.0f}%;background:{c}'></div></div></div>"
               f"<b>Main drivers:</b> {esc(', '.join(p['top']) or 'none – readings look normal')}<br>"
               + ("<div class='sec'>Likely failure mode → action</div><ul>" + "".join(f"<li>{esc(m)}</li>" for m in p["modes"]) + "</ul>" if p["modes"] else "<p>✅ No known failure mode triggered.</p>")
               + "</div>")
    m = MODEL.metrics
    inp = lambda n, lab, hint: f"<label><b>{lab}</b><br><input name='{n}' value='{esc(f[n])}' style='width:120px'><br><span class='note'>{hint}</span></label>"
    typ = "".join(f"<option {'selected' if x == f['typ'] else ''}>{x}</option>" for x in "LMH")
    return (f"<div class='box'><div class='ttl'>🔧 Machine health check – type in the readings, the AI model predicts failure risk</div>"
            f"<p class='note'>Model trained on the public <b>UCI AI4I 2020 Predictive Maintenance</b> dataset: {m['records']:,} records with {m['failures']} real failure labels. "
            f"Tested on {m['test_rows']:,} unseen records → accuracy <b>{m['accuracy']:.1%}</b>, precision <b>{m['precision']:.0%}</b> (alarms that were real), recall <b>{m['recall']:.0%}</b> (failures caught).</p>"
            f"<form method='get' action='/' style='display:flex;gap:14px;flex-wrap:wrap;align-items:start'>"
            f"<input type='hidden' name='tab' value='check'><input type='hidden' name='role' value='{esc(role)}'><input type='hidden' name='go' value='1'>"
            f"<label><b>Product grade</b><br><select name='typ'>{typ}</select><br><span class='note'>L / M / H</span></label>"
            f"{inp('air', 'Air temp (K)', 'normal ~300')}{inp('proc', 'Process temp (K)', 'normal ~310')}{inp('rpm', 'Speed (rpm)', 'normal 1400–1600')}"
            f"{inp('torque', 'Torque (Nm)', 'normal 30–50')}{inp('wear', 'Tool wear (min)', 'replace near 200')}<button class='primary' style='margin-top:20px'>Predict</button></form>"
            f"<p class='note'>Try: <a href='/?tab=check&role={esc(role)}&go=1&typ=L&air=302&proc=310.5&rpm=1300&torque=55&wear=180'>cooling problem</a> · "
            f"<a href='/?tab=check&role={esc(role)}&go=1&typ=M&air=298&proc=308&rpm=1500&torque=40&wear=215'>worn tool</a> · "
            f"<a href='/?tab=check&role={esc(role)}&go=1&typ=M&air=300&proc=310&rpm=1500&torque=40&wear=50'>healthy machine</a></p></div>{res}")


def tab_esc(hidden):
    tks = db.tickets()
    if not tks:
        return "<div class='box'><p class='note'>No escalations yet. Use <b>📣 Escalate</b> on a risk card. Tickets are saved in the database.</p></div>"
    colors = {"New": "#d93025", "Acknowledged": "#e8710a", "In progress": "#0b57d0", "Resolved": "#1e8e3e"}
    rows = ""
    for tk in tks:
        opts = "".join(f"<option {'selected' if s == tk['status'] else ''}>{s}</option>" for s in colors)
        rows += (f"<tr><td>#{tk['id']}</td><td>{tk['created_at'][5:16]}</td><td>{chip(tk['severity'], '#fff', SEV[tk['severity']][0])}</td><td>{esc(tk['risk'])}</td>"
                 f"<td>{esc(tk['owner'])}</td><td>{esc(tk['action'])}</td><td>{tk['impact']}</td><td><form method='post' action='/status'>{hidden}"
                 f"<input type='hidden' name='id' value='{tk['id']}'><select name='status' style='color:{colors[tk['status']]};font-weight:700' onchange='this.form.submit()'>{opts}</select></form>"
                 f"<span class='note'>updated {tk['updated_at'][11:16]}</span></td></tr>")
    done = sum(tk["status"] == "Resolved" for tk in tks)
    return (f"<div class='box'><div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px'>"
            f"<div class='ttl'>📣 Escalations – {done}/{len(tks)} resolved</div>"
            f"<a class='dl' href='/export?kind=table&table=tickets'>Download tickets (Excel)</a></div><div class='bar' style='margin:8px 0 12px'>"
            f"<div style='width:{done / len(tks) * 100:.0f}%;background:#1e8e3e'></div></div>"
            f"<table><tr><th>ID</th><th>Created</th><th>Severity</th><th>Risk</th><th>Owner</th><th>First action</th><th>Impact</th><th>Status</th></tr>{rows}</table></div>")


def tab_data(q, role):
    tabs = db.info()
    size = db.DB_PATH.stat().st_size / 1e6
    out = (f"<div class='box'><div class='ttl'>🗄 Database – SQLite</div>"
           f"<p class='note'>File: <code>data/plantpulse.db</code> · {size:.1f} MB · {len(tabs)} tables · "
           f"{sum(t['rows'] for t in tabs):,} rows. The app reads plant data and the AI training data from here, and saves "
           f"tickets, floor reports, alert feedback and chat here, so nothing is lost on restart. Rebuild: <code>python -m plantpulse.db --reset</code></p>"
           f"<p><a class='dl' href='/export?kind=db'>Download full database (Excel, {len(tabs)} sheets)</a> "
           f"<span class='note'>one formatted sheet per table, with an index sheet</span></p>")
    for group in ("Plant data", "ML training (UCI AI4I)", "App data (users)"):
        out += f"<div class='sec'>{group}</div><div class='grid g4'>"
        for t in (x for x in tabs if x["group"] == group):
            out += (f"<a style='text-decoration:none;color:inherit' href='/?{urlencode({'tab': 'data', 'role': role, 'table': t['name']})}'>"
                    f"<div class='box' style='border-left:5px solid #0b3d5c'><b>{t['name']}</b><div class='note'>{t['rows']:,} rows · {len(t['cols'])} columns</div></div></a>")
        out += "</div>"
    out += "</div>"
    sel = q.get("table", [None])[0]
    if sel:
        t = next((x for x in tabs if x["name"] == sel), None)
        if t:
            cols = "".join(f"<tr><td>{esc(c)}</td><td>{esc(ty)}</td><td>{'🔑' if pk else ''}</td></tr>" for c, ty, pk in t["cols"])
            out += (f"<div class='box' style='margin-top:14px'><div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px'>"
                    f"<div class='ttl'>📄 {esc(sel)} – {t['rows']:,} rows (latest 50 shown)</div>"
                    f"<a class='dl' href='/export?{urlencode({'kind': 'table', 'table': sel})}'>Download {esc(sel)} (Excel)</a></div>"
                    f"<div class='grid g2'><div><div class='sec'>Columns</div><table><tr><th>Column</th><th>Type</th><th>Key</th></tr>{cols}</table></div>"
                    f"<div style='overflow:auto'><div class='sec'>Data</div>{table(db.preview(sel))}</div></div></div>")
    return out


def page(q):
    role = q.get("role", ["Plant Manager"])[0]
    t = pd.Timestamp(q.get("t", [str(D["now"])])[0])
    play = q.get("play", ["0"])[0] == "1"
    tab = q.get("tab", ["risks"])[0]
    risks = live_risks(t, role)
    active = [r for r in risks if r["prob"] >= 0.25]
    base = {"role": role, "t": str(t)}
    hidden = f"<input type='hidden' name='role' value='{esc(role)}'><input type='hidden' name='t' value='{t}'>"

    refresh = ""
    if play and t < D["now"]:
        refresh = f'<meta http-equiv="refresh" content="1.5;url=/?{urlencode({**base, "t": str(t + timedelta(hours=1)), "play": 1})}">'

    body = {"chat": lambda: tab_chat(hidden), "check": lambda: tab_check(q, role), "esc": lambda: tab_esc(hidden),
            "data": lambda: tab_data(q, role)}.get(tab, lambda: tab_overview(q, t, role, risks, active, hidden, base))()
    navs = [("risks", "🚨 Risk overview"), ("chat", "💬 Ask assistant"), ("check", "🔧 Machine check (AI)"),
            ("esc", f"📣 Escalations ({len(db.tickets())})"), ("data", "🗄 Database")]
    nav = "<nav>" + "".join(f"<a class='{'on' if k == tab else ''}' href='/?{urlencode({**base, 'tab': k})}'>{v}</a>" for k, v in navs) + "</nav>"
    role_opts = "".join(f"<option {'selected' if r == role else ''}>{esc(r)}</option>" for r in ROLE_TYPES)
    time_opts = "".join(f"<option value='{x}' {'selected' if x == t else ''}>{x:%d %b %H:%M}</option>" for x in TIMES)
    start = urlencode({"role": role, "t": str(D["now"] - timedelta(hours=10)), "play": 1})
    fab = "" if tab == "chat" else f"<a class='fab' href='/?{urlencode({**base, 'tab': 'chat'})}'>💬 Ask PlantPulse</a>"
    return f"""<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>PlantPulse – Disruption Early Warning</title>{refresh}<script src='/plotly.js'></script><style>{CSS}</style></head><body>
<header><div class='brand'><h1>🏭 PlantPulse</h1><small>Predict · Prioritise · Act – before production stops</small></div>
<form method='get' action='/'><input type='hidden' name='tab' value='{esc(tab)}'><label>👤 Role <select name='role' onchange='this.form.submit()'>{role_opts}</select></label>
<label>🕒 Plant time <select name='t' onchange='this.form.submit()'>{time_opts}</select></label></form>
<a href='/?{start}'><button class='play'>▶ Replay last 10 h</button></a><a href='/?{urlencode({'role': role, 'tab': tab})}'><button>⏭ Now</button></a></header>
<main><p class='note'>Viewing as <b>{esc(role)}</b> at plant time <b>{t:%d %b %Y, %H:%M}</b>{' · ▶ replaying… watch risks build up' if refresh else ''}</p>
{nav}{body}</main>{fab}</body></html>"""


class H(BaseHTTPRequestHandler):
    def send(self, body, ctype="text/html; charset=utf-8", code=200, loc=None, headers=None):
        self.send_response(code)
        if loc:
            self.send_header("Location", loc)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def export(self, q):
        """Excel download, built from the database at request time."""
        kind = q.get("kind", ["db"])[0]
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        if kind == "risks":
            role = q.get("role", ["Plant Manager"])[0]
            t = pd.Timestamp(q.get("t", [str(D["now"])])[0])
            body, name = X.risk_report_xlsx(live_risks(t, role), t, role), f"plantpulse_risk_report_{stamp}.xlsx"
        elif kind == "table":
            table = q.get("table", [""])[0]
            body, name = X.table_xlsx(table), f"plantpulse_{table}_{stamp}.xlsx"
        else:
            body, name = X.database_xlsx(), f"plantpulse_database_{stamp}.xlsx"
        self.send(body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                  headers={"Content-Disposition": f'attachment; filename="{name}"'})

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/plotly.js":
            return self.send(PLOTLY_JS, "application/javascript")
        if u.path == "/export":
            try:
                return self.export(parse_qs(u.query))
            except Exception as e:
                return self.send(f"Export failed: {e!r}".encode(), "text/plain; charset=utf-8", code=500)
        if u.path != "/":
            return self.send(b"not found", code=404)
        try:
            self.send(page(parse_qs(u.query)).encode())
        except Exception as e:
            self.send(f"<pre>Error: {esc(repr(e))}</pre>".encode(), code=500)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        f = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
        t = pd.Timestamp(f["t"])
        back = {"role": f["role"], "t": f["t"]}
        if self.path == "/observe":
            db.add_observation(f["asset"], f["symptom"], f.get("note", ""), f["role"])
        elif self.path == "/feedback":
            db.add_feedback(f["key"], int(f["v"]), f["role"])
        elif self.path in ("/chat", "/chat_clear"):
            if self.path == "/chat_clear":
                db.clear_chat()
            elif f.get("q", "").strip():
                a, src = chatbot.answer(f["q"], live_risks(t, f["role"]), D)
                db.add_chat(f["role"], f["q"], a, src)
            back["tab"] = "chat"
        elif self.path == "/escalate":
            r = next(r for r in live_risks(t) if r["key"] == f["key"])
            db.add_ticket(r["severity"], r["title"], r["key"], r["line"],
                          r["owner"] + (" + Plant Manager" if r["severity"] == "Critical" else ""), r["actions"][0], E.inr(r["impact"]))
            back["tab"] = "esc"
        elif self.path == "/status":
            db.update_ticket(f["id"], f["status"])
            back["tab"] = "esc"
        self.send(b"", code=303, loc="/?" + urlencode(back))

    def log_message(self, *a):
        pass


def main(host="127.0.0.1", port=8501):
    print(f"PlantPulse running at http://localhost:{port}")
    ThreadingHTTPServer((host, port), H).serve_forever()


if __name__ == "__main__":
    main()
