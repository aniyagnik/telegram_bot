# Supermarket Ops Agent

A conversational agent that runs an Indian kirana store end-to-end from Telegram —
stock, billing, khata (credit), daily close, GST-correct invoices, and analysis
decks, all through plain-language chat. No web app, no admin panel.

## Harness

Runs on the **Gemini Developer API** (`google-genai` SDK) via `src/agent/loop.py`,
using Gemini's native chats + automatic function calling. This started on the
Anthropic API directly (bypassing `claude-agent-sdk`, which shells out to the
Claude Code CLI and is built around filesystem/bash-style tools this project
doesn't need) — switched to Gemini because Anthropic's free-tier trial credit
wasn't usable for this project in practice. The loop's shape carried over
unchanged: observe → reason → act (tool call) → feed result back → continue,
chaining multiple tool calls per turn, implemented explicitly in ~100 lines
(`run_turn` in `src/agent/loop.py`) rather than hidden inside a framework.
Swapping providers only touched two files — `src/agent/loop.py` (API calls)
and `src/tools/registry.py` (JSON-schema key rename, `input_schema` →
`parameters`) — every skill in `src/tools/*.py` and the whole DB layer is
provider-agnostic and was untouched.

## Delivery mode: webhook (with polling fallback for local dev)

Telegram supports both long polling and webhooks. Polling needs zero infra —
no public HTTPS URL, no TLS cert, no exposed port — so it's what this ran on
first, for local iteration. Production runs on **webhooks** instead: lower
latency, no long-held connection, and it's the expected shape for a bot
that's supposed to stay up for review — and since the deploy target (Railway/
Fly.io/etc.) hands out a public HTTPS domain automatically, there's no real
cost to it. `src/bot/telegram_bot.py` is dual-mode: set `WEBHOOK_URL` and it
runs on webhooks; leave it unset and it falls back to polling automatically,
so local development still needs no extra setup.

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

No intent router, no regex keyword matching anywhere in this codebase — the
model decides which tools to call and in what order, for every message.

## Skill/tool design

17 tools, one purpose each (see `src/tools/registry.py` for the full JSON
schemas). Deliberately NOT one big `run_store(action, params)` tool — a flat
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

## Running it

```bash
cp .env.example .env   # fill in GEMINI_API_KEY and TELEGRAM_BOT_TOKEN
pip install -r requirements.txt
python -m src.db.seed          # creates tables + realistic catalog
python -m src.bot.telegram_bot # polling locally (WEBHOOK_URL unset)
```

For production, set `WEBHOOK_URL` in `.env` to your deployment's public HTTPS
URL (see the "Delivery mode" section above) — the same command then starts in
webhook mode instead.

Or via Docker:
```bash
cd docker && docker compose up --build
```

## Tests

```bash
pytest tests/ -v
```

Covers the graded hard parts directly: oversell (draft-time, finalize-time
against a stale draft, sell-below-cost), idempotency (retried finalize),
concurrency (real threads racing for the last units of stock, plus a
simultaneous sale + stock-in), and GST correctness (slabs, rounding, CGST/SGST
split). All 12 tests pass as of the last commit.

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

## Deliverables checklist (per assignment brief)

- [x] Skills & tool surface — `src/tools/*`
- [x] PDF invoices — `documents_invoice.py`
- [x] PPTX analysis deck — `documents_deck.py`
- [x] README — this file
- [ ] Live Telegram bot handle — deploy and add `@handle` here before submitting
- [ ] 4-5 min demo recording — record after deploying, following the flow in
      the assignment brief §6 (receive stock -> multi-item bill with edit ->
      oversell guard -> khata cycle -> PDF invoice -> analysis deck -> set a
      preference, `/new chat`, show it's remembered)
