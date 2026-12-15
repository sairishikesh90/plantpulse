# How PlantPulse works – behind the scenes

Run with `python run.py` (or F5 in VS Code).

This guide explains every process that runs behind the dashboard, from data to the decision on screen.

```
 ┌──────────────┐   ┌──────────────┐   ┌──────────────┐   ┌──────────────┐   ┌──────────────┐
 │ 1. Data      │──▶│ 2. Detectors │──▶│ 3. Impact &  │──▶│ 4. Explain & │──▶│ 5. Act       │
 │ plant + UCI  │   │ per risk type│   │ ranking      │   │ recommend    │   │ escalate/chat│
 └──────────────┘   └──────────────┘   └──────────────┘   └──────────────┘   └──────────────┘
        ▲                                                                            │
        └──────────── 6. Human feedback loop (observations, 👍/👎) ◀──────────────────┘
```

| File | Role |
|---|---|
| `plantpulse/generate_data.py` | Creates 14 days of hourly plant data (synthetic) |
| `plantpulse/db.py` | SQLite database: schema, seeding, all reads & writes |
| `plantpulse/excel_export.py` | Formatted Excel downloads built from the database |
| `plantpulse/ml_model.py` | Trains the failure model on the public UCI AI4I 2020 dataset |
| `plantpulse/engine.py` | The brain: detectors, impact, ranking, explanations, feedback loop |
| `plantpulse/chatbot.py` | Assistant that answers questions with immediate actions |
| `plantpulse/server.py` | Web server + all screens (no framework, Python standard library) |

---

## 1. Data layer

### a) Plant data – `generate_data.py` → `data/*.csv`
A real plant would stream this from MES / SCADA / ERP. Here we simulate an auto-parts plant: 4 lines (Stamping, CNC, Welding, Assembly) and 8 machines, hourly for 14 days.

| File | What it represents | Real-world source |
|---|---|---|
| `machine_sensors.csv` | temperature, vibration, micro-stops, RUN/DOWN status | SCADA / IoT sensors |
| `quality_inspection.csv` | parts inspected vs defective per hour | QC system |
| `production_log.csv` | planned vs actual units | MES |
| `materials.csv` | stock, consumption rate, supplier ETA, delay | ERP / stores |
| `shift_schedule.csv` | planned vs confirmed operators, certified operators | HR / attendance |
| `orders.csv` | customer, value, due time, slack, VIP flag | ERP sales orders |
| `maintenance_log.csv` | past issues, root cause, fix, downtime | CMMS / logbook |

**Planted scenarios** (so the demo has a story):
- **CNC-03:** vibration and temperature have been drifting up for 9 hours. It failed on 5 Dec and 10 Dec after the same pattern.
- **Steel coil:** 7 hours of stock left, but the supplier truck is delayed by 10 hours.
- **Stamping:** defects are climbing from 1.5% to 4.8%, and PRESS-01's die is heating up.
- **Assembly:** the next shift has only 8 of 12 operators, and only 1 of the 3 certified ones.
- **ASSY-07:** preventive maintenance is overdue (slow wear).

The generator uses a fixed random seed (42), so every run produces identical data and the demo is repeatable.

### b) Public dataset – `data/external/ai4i2020.csv`
**UCI AI4I 2020 Predictive Maintenance Dataset**: 10,000 machine records with air temperature, process temperature, speed, torque, tool wear and a real **machine failure** label (339 failures). Source: UCI Machine Learning Repository, CC BY 4.0. It is used to train the machine-check model (section 7).

### c) SQLite database – `data/plantpulse.db`
The CSV files are only **seed files**. On first start, `db.py` creates a SQLite database with 14 tables and loads them in:
- 9 plant tables
- `ai4i_records` (the model's training data)
- 4 app tables that users write to: `tickets`, `observations`, `alert_feedback`, `chat_messages`

The engine and the model **read** from the database, and the web app **writes** user actions to it, so nothing is lost on restart. See **[DATABASE.md](DATABASE.md)** for every table, the relationships and example SQL.

---

## 2. Detectors (`engine.py`)

Everything is computed **at a chosen plant time `t`**, using only data up to `t`. That's how the replay works: the same logic runs hour by hour, with no peeking into the future.

### ⚙️ Machine detector – `machine_risks()`
1. **Learn "normal" from history.** Take the median of every RUN reading older than 24 hours. Use the median, not the mean, so past breakdown spikes don't distort it.
2. **Current state.** Average of the last 3 hours.
3. **Trend.** Fit a straight line (`np.polyfit`) through the last 6 hours of vibration to get the slope in mm/s per hour.
4. **Time to failure.** `(4.5 mm/s limit − current) / slope`. 4.5 mm/s is a typical vibration trip level.
5. **Preventive maintenance.** Hours since the last PM vs the PM interval.
6. **Memory.** Count the past failures of this machine in the maintenance log.
7. **Combine** into a probability with a logistic (sigmoid) function:
   ```
   logit = 2.5·(vibration ratio − 1) + (temp rise / 10) + 1.5·urgency(time-to-failure)
         + PM overdue factor + 0.3·past failures − 3
   probability = 1 / (1 + e^−logit)
   ```
   For example, CNC-03 now: ratio 1.8, +7.7 °C, about 8 h to the limit, 2 past failures, which gives **78%**.

### 🧪 Quality detector – `quality_risks()`
- Defect rate over the last 6 hours vs the line's normal rate (median of history).
- SPC-style trend check: the slope over the last 12 hours.
- **Root-cause linking:** finds the machine on that line whose temperature drifted in the same window, then looks up that machine's past root cause in the maintenance log. For example, Stamping defects are linked to PRESS-01's die heating, which caused the same problem on 18 Nov.

### 📦 Material detector – `material_risks()`
```
hours of cover = stock ÷ consumption per hour
arrival        = supplier ETA + known delay
gap            = arrival − cover      (> 0 means the line will starve)
```
A delay only counts after the supplier has notified it, so the replay is realistic.

### 👥 Workforce detector – `workforce_risks()`
`capacity loss = max(1 − confirmed/planned, ½ × missing certified operators / needed)`. Lines can't run critical stations without certified operators.

---

## 3. Business impact & ranking

For each risk:
```
lost line-hours = machine: MTTR × 0.5   (1 of 2 machines; MTTR from past repairs)
                  material: gap hours
                  workforce: capacity loss × 8-hour shift
                  quality: excess defect rate × 24 h

impact (₹) = lost hours × line value per hour (units/hr × ₹/unit)
           + late penalties: orders due in 48 h whose slack < lost hours
             (VIP 15% of order value, normal 5%)

risk score   = probability × impact      ← the ranking key
₹ protectable = risk score × action effectiveness (60–80%)
```
**Severity:**
- **Critical:** probability ≥ 70% and impact ≥ ₹2L
- **High:** probability ≥ 50%
- **Medium:** probability ≥ 25%
- **Watch:** anything lower

This is why a likely problem on a line with a VIP order due tomorrow ranks above a scarier-looking problem on a line with no deadline.

---

## 4. Explanations & recommendations

- `explain()` turns the computed facts into one plain-English paragraph: what, why, ₹, which orders, and the owner.
- Each detector writes **specific actions** from the data. For example, "plan a 1.5 h stop instead of a ~6 h breakdown (saves ₹2.3L)", "move SO-1042 to sister machine CNC-04", or "call Bharat Coils to expedite".
- **Optional LLM deep-dive** (`ask_claude`): if `ANTHROPIC_API_KEY` is set, the computed facts (JSON) go to Claude, which rewrites them for the selected role. The LLM only explains; it never calculates. That prevents invented numbers. Without a key, or if the network fails, the rule-based text is shown.

---

## 5. Action layer

- **Escalate:** creates a ticket for the owner (Maintenance Lead, Quality Lead, Stores or Shift Supervisor). Critical risks also go to the Plant Manager. The status moves New → Acknowledged → In progress → Resolved.
- **Download to Excel:** the risk report, any table, or the whole database is built live from the database as a formatted .xlsx. See DATABASE.md.
- **Role views:** each role only sees the risk types it owns.
- **Replay:** the page reloads every 1.5 s with `t + 1 hour`, showing warnings appear hours before impact.

---

## 6. Human-in-the-loop (feedback loop)

`analyse(d, t, obs, fb)` adjusts every probability on the logit scale:
```
new logit = old logit + 1.5 × (operator observations on this asset, max 2)
                      + 0.8 × (👍 confirmations − 👎 false alarms)
```
- **👷 Observation** ("grinding noise on WELD-05"): the risk rises immediately and the report appears as evidence. A healthy machine can show up on the radar this way.
- **👍 / 👎 feedback:** confirmed alerts become stronger, false alarms weaker. In production these labels would be stored and used to retrain the model.

---

## 7. Machine-check model (`ml_model.py`)

1. **Load** the 10,000 AI4I records from the `ai4i_records` table in the database.
2. **Feature engineering**, turning domain knowledge into inputs:
   - temperature gap
   - power = torque × speed
   - low/high-power flags
   - low cooling gap at low speed
   - overstrain = wear × torque ÷ grade limit
   - tool worn out (≥ 200 min)
3. **Split:** 8,000 records for training, 2,000 for testing (never seen in training).
4. **Train:** logistic regression written in numpy (gradient descent, 3,000 steps, L2 regularisation). Failures are only 3.4% of the data, so they are **up-weighted** (class balancing).
5. **Pick the alert threshold** that maximises F1 on the test set.
6. **Results:** accuracy **99.2%**, precision **95%** (alarms that were real) and recall **75%** (failures caught).
7. **Predict:** the user enters readings, and the model returns a failure %, the top drivers (feature × weight), and the failure mode with its fix (tool wear, heat dissipation, power, overstrain).

---

## 8. Chatbot (`chatbot.py`)

It works **offline**: a rule-based intent router over live risks and maintenance history.

| You ask about… | It does |
|---|---|
| A machine (`CNC-03`) | Risk verdict ("not safe to run unattended"), actions, past failures of that machine |
| An order (`SO-1042`) | Whether it will be late and which risk causes it |
| "orders" / "late" | All orders at risk with the fixing action |
| A symptom ("noise", "leak", "overheating") | Immediate safety steps, plus **what fixed the same symptom before** (searches the maintenance log), and the most likely cause |
| "history" / "past" | Full maintenance history |
| A line or topic (material, staff, quality) | Matching risks with actions |
| Anything else / "what should I do now" | Top 3 actions ranked by ₹ risk |

If `ANTHROPIC_API_KEY` is set, Claude rewrites the answer using the same facts. Otherwise the rule answer is used. Each answer shows its source.

---

## 9. Web server (`server.py`)

- Python's built-in `http.server` (no Flask or Streamlit), so it runs anywhere pandas and plotly are installed.
- `GET /` renders the page for the given `role`, `t` and `tab`. Charts are Plotly, with the JS served locally from `/plotly.js` so it works offline.
- `POST` routes: `/observe`, `/feedback`, `/chat`, `/escalate` and `/status`. Each changes in-memory state, then redirects back.
- Every user action (tickets, chat, observations, feedback) is saved in the SQLite database through `db.py`, so it survives restarts. The **🗄 Database** tab shows all tables, their columns and the latest rows.

---

## 10. Limitations & next steps

| Now (hackathon) | Production |
|---|---|
| Synthetic plant data | Live MES / SCADA / ERP connectors |
| Transparent scoring rules for plant risks | ML model trained on the plant's own failure history; the feedback labels become training data |
| SQLite file database | PostgreSQL / cloud database for many users + WhatsApp / SMS / email alerts |
| Single plant | Multi-plant, with role logins |
