# PlantPulse database

PlantPulse uses **SQLite**: a full SQL database that is built into Python and stored in one file, `data/plantpulse.db`. You don't need to install a database server.

## Why a database?
| Before (files + memory) | Now (SQLite) |
|---|---|
| Plant data read from loose CSV files | One structured database with keys, constraints and indexes |
| Tickets, reports, feedback and chat lost on restart | **Saved permanently**, and survive restarts |
| No link between tables | Foreign keys link machines → lines, orders → lines, and so on |
| Hard to query | Standard SQL, and you can open the file in any SQLite viewer |

## How data flows
```
 data/*.csv  (seed files: generated plant data + UCI AI4I)
      │   python -m plantpulse.db   (runs automatically on first start)
      ▼
 data/plantpulse.db  ──read──▶ engine.py (risk detection), ml_model.py (training)
      ▲
      └──write── server.py  (tickets, observations, feedback, chat)
```

## Tables (14)

### Plant data: master tables
| Table | Key | What it stores |
|---|---|---|
| `lines` | line | Production lines: process, output/hour, ₹ per unit |
| `machines` | machine | 8 machines: line, baseline temp/vibration, PM interval |
| `materials` | material | Stock, consumption/hour, supplier ETA and delay |
| `shift_schedule` | line | Next shift: planned vs confirmed operators |
| `orders` | order_id | Customer orders: value, due time, slack, VIP flag |
| `maintenance_log` | id | Past breakdowns: issue, root cause, fix, downtime |

### Plant data: hourly time-series
| Table | Key | What it stores |
|---|---|---|
| `machine_sensors` | (machine, timestamp) | Temperature, vibration, micro-stops, RUN/DOWN |
| `quality_inspection` | (line, timestamp) | Parts inspected vs defective |
| `production_log` | (line, timestamp) | Planned vs actual units |

### ML training data
| Table | Key | What it stores |
|---|---|---|
| `ai4i_records` | udi | 10,000 public UCI AI4I 2020 records with failure labels |

### App data (written by users)
| Table | Written when | Used for |
|---|---|---|
| `tickets` | someone clicks **📣 Escalate**; status changes | Escalation workflow (New → Acknowledged → In progress → Resolved) |
| `observations` | someone submits **👷 Report an observation** | Raises the risk of that machine |
| `alert_feedback` | someone clicks **👍 / 👎** | Makes alerts stronger or weaker |
| `chat_messages` | someone asks the assistant | Chat history |

## Relationships
```mermaid
erDiagram
    lines ||--o{ machines : has
    lines ||--o{ materials : consumes
    lines ||--|| shift_schedule : staffed_by
    lines ||--o{ orders : produces
    lines ||--o{ quality_inspection : inspected
    lines ||--o{ production_log : logs
    machines ||--o{ machine_sensors : reads
    machines ||--o{ maintenance_log : repaired
    lines ||--o{ tickets : escalated
```

## Rules the database enforces
- `machine_sensors.status` must be `RUN` or `DOWN`
- `orders.priority` must be `VIP` or `Normal`
- `tickets.status` must be one of `New`, `Acknowledged`, `In progress`, `Resolved`
- `alert_feedback.vote` must be `+1` or `-1`
- Foreign keys are on, so a machine must belong to an existing line
- Indexes on timestamps keep time queries fast

## Commands
```bash
python -m plantpulse.db            # create if missing and print table sizes
python -m plantpulse.db --info     # print table sizes
python -m plantpulse.db --reset    # delete & rebuild (also clears tickets/chat)
```
In VS Code: **Run and Debug → "Rebuild database"**. To browse the tables, open `data/plantpulse.db` with the recommended *SQLite Viewer* extension, or use the **🗄 Database** tab in the app.

## Example queries
```sql
-- open tickets by owner
SELECT owner, COUNT(*) FROM tickets WHERE status != 'Resolved' GROUP BY owner;

-- machine CNC-03 vibration in the last 12 hours
SELECT timestamp, vibration_mm_s FROM machine_sensors
WHERE machine = 'M3' ORDER BY timestamp DESC LIMIT 12;

-- VIP orders due in the next 24 hours
SELECT order_id, customer, value_inr FROM orders WHERE priority = 'VIP' AND due_in_hrs <= 24;
```

## Download to Excel
Every export is built **live from the database** when you click the button, so it always matches what's in `plantpulse.db`.

| Button | Where | What you get |
|---|---|---|
| ⬇ **Download risk report (Excel)** | 🚨 Risk overview | Management report with these sheets: **Summary** (KPIs), **Risks** (ranked, severity-coloured), **Action plan** (with a "Done?" column), **Late orders**, **Tickets** |
| ⬇ **Download full database (Excel)** | 🗄 Database | An **About** index sheet (with links) plus **one sheet per table** (14 sheets) |
| ⬇ **Download <table> (Excel)** | 🗄 Database → click a table | That one table |
| ⬇ **Download tickets (Excel)** | 📣 Escalations | All escalation tickets, with status colours |

Formatting in every sheet:
- title and source rows
- navy header row that stays visible when scrolling
- filter on every column
- ₹ currency, % and date/time formats
- columns sized to their content, with long text wrapped
- severity/status colours that match the app

Code: [`plantpulse/excel_export.py`](../plantpulse/excel_export.py) (uses `openpyxl`). Server route: `GET /export?kind=risks|db|table&table=<name>`.

## Code
All database code is in [`plantpulse/db.py`](../plantpulse/db.py):
- `SCHEMA`: table definitions
- `init()` / `ensure()`: build and seed the database
- `load_plant()` / `load_ai4i()`: reads used by the engine and the model
- `add_ticket()`, `update_ticket()`, `add_observation()`, `add_feedback()`, `add_chat()`: writes from the app

Writes are protected by a lock, and each request opens its own connection, so it's safe with the multi-threaded web server.

**Moving to production:** swap SQLite for PostgreSQL by changing `connect()` in `db.py`. The SQL is standard.
