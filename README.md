# Supermarket Ops Agent

A conversational agent that runs an Indian kirana store end-to-end from Telegram —
stock, billing, khata (credit), daily close, GST-correct invoices, and analysis
decks, all through plain-language chat. No web app, no admin panel.

## Harness

- Runs on the **Gemini Developer API** (`google-genai` SDK),
using Gemini's native chats + automatic function calling. 
- The project started on the
Anthropic API directly but had to switch to Gemini because Anthropic's free-tier trial credit
wasn't usable for this project in practice. 
- The loop's shape carried over
unchanged: observe → reason → act (tool call) → feed result back → continue,
chaining multiple tool calls per turn
- Swapping providers only touched two files — `src/agent/loop.py` (API calls)
and `src/tools/registry.py` (JSON-schema key rename, `input_schema` →
`parameters`) — every skill in `src/tools/*.py` and the whole DB layer is
provider-agnostic and was untouched.

## Delivery mode: webhook (with polling fallback for local dev)

Telegram supports both long polling and webhooks. Polling needs zero infra —
no public HTTPS URL, no TLS cert, no exposed port — so it's what this ran on
first, for local iteration. Production runs on **webhooks** instead: lower
latency, no long-held connection, and it's the expected shape for a bot.

**Try it:** [@ay_kirana_bot](https://web.telegram.org/a/#8857961328)  
**Demo:** https://drive.google.com/file/d/1ARwGj4Ywc4yEFGIbWWUIU5Y9Y1nVvM62/view?usp=sharing

## Architecture

```
Telegram (src/bot/telegram_bot.py)
        |  one ConversationSession per chat_id (in-memory, cleared by /new)
        v
Agent loop (src/agent/loop.py)
        |  system prompt (src/agent/system_prompt.py) + tool registry (src/tools/registry.py)
        v
Skills - thin, verb-named tools, one file per domain:
  inventory.py    - receive_stock, get_stock, get_low_stock
  billing.py      - start_bill, add/remove/edit_item_qty, preview_bill  (draft-only, no stock effect)
  billing_finalize.py - finalize_bill                                   (atomic stock decrement)
  khata.py        - charge_khata, settle_khata, get_khata_balance
  analytics.py    - close_day, sales_summary
  documents_invoice.py / documents_deck.py - PDF / PPTX generation
  preferences.py  - get/set_preference                                  (durable memory)
        v
SQLAlchemy models (src/db/models.py) -> SQLite (Postgres-compatible, one env var swap)
```

## Skill/tool design

17 tools, one purpose each (see `src/tools/registry.py` for the full JSON
schemas). A flat
set of narrow verbs is what lets the model compose novel combinations for
messy real requests ("drop the butter, make it 6 Maggi, UPI" → `remove_item_from_bill`
+ `edit_item_qty` + implicit default from `get_preferences()`, no special-casing
required). Business rules (oversell, GST math, idempotency, khata guardrails)
live inside the tool implementations, never in the system prompt.

## The hard parts — how each is solved

| Hard part | Mechanism | Where |
|---|---|---|
| **Grounding** | Every price/stock/GST fact comes from a tool call against the DB; new products require the model to supply GST slab + HSN explicitly (`receive_stock` refuses to guess) | `inventory.py` |
| **Oversell guard** | Draft-time soft check, then a single atomic `UPDATE ... WHERE stock_qty >= qty` at finalize — the WHERE clause IS the guard, no separate read-then-write | `billing_finalize.py` |
| **GST correctness** | Pure calc engine, isolated from DB/IO; rounds per line then sums (matches real invoice conventions); CGST/SGST 50/50 split per slab | `gst.py`, tested in `test_gst.py` |
| **Multi-turn bills** | Draft `Bill`/`BillItem` rows are pure CRUD; stock is untouched until `finalize_bill` | `billing.py` |
| **Idempotency** | Telegram's `update_id` is passed through as `idempotency_key`; `Bill.idempotency_key` has a DB-level UNIQUE constraint; a retried finalize returns the cached result instead of re-running the decrement | `billing_finalize.py`, tested in `test_idempotency.py` |
| **Concurrency** | The atomic `UPDATE ... WHERE` above is safe under concurrent finalize calls for the same SKU on both SQLite (WAL + busy_timeout) and Postgres (row-level locking) — no explicit `SELECT ... FOR UPDATE` needed | `billing_finalize.py`, tested in `test_concurrency.py` (real `threading` race test) |
| **Guardrails** | Sell-below-cost and settle-a-nonexistent-khata are hard `raise`s inside the tool, re-checked live — never left to the prompt | `billing_finalize.py`, `khata.py` |
| **Real artifacts** | PDF invoice via `reportlab` (GST breakup table); PPTX deck via `python-pptx` with **native** bar/pie charts (not screenshots or matplotlib images) | `documents_invoice.py`, `documents_deck.py` |
| **Cross-session memory** | `OwnerPreference` key/value table, read via `get_preferences()` at session start — lives in the DB, not the conversation, so it survives `/new chat` | `preferences.py` |

## Running it on Local

```bash
cp .env.example .env   # fill in GEMINI_API_KEY and TELEGRAM_BOT_TOKEN
pip install -r requirements.txt
python -m src.db.seed          # creates tables + realistic catalog
python -m src.bot.telegram_bot # polling locally (WEBHOOK_URL unset)
```

Or via Docker:
```bash
cd docker && docker compose up --build
```

## Tests

```bash
pytest tests/ -v
```
## Data model notes

- All money is stored as **integer paise** (not floats/decimals-as-float) to
  avoid rounding drift; conversion to rupees happens only at the tool
  boundary facing the model/chat.
- Every stock mutation is mirrored into an append-only `StockLedgerEntry` and
  every khata mutation into `KhataTransaction`, independent of the running
  totals on `Product`/`KhataAccount` — lets a real deployment reconcile
  discrepancies rather than trusting the running total blindly.

## Known limitations / stretch not implemented

Voice-note orders, barcode/photo product ID, Hindi/Tamil, expiry/FEFO tracking,
and scheduled auto-sent decks are not implemented — out of scope for the time
available. Reorder-suggestion-from-velocity would be a straightforward addition
on top of `sales_summary()`.
