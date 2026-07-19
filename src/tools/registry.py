"""
Tool registry — the ONLY place that translates between Gemini's function
declaration schema and our skill functions. Deliberately a flat list of
small, verb-named tools (not one big "run_store" tool) so the model
composes them itself instead of us hardcoding an intent router.

Schema shape here is Gemini's function-declaration format (`parameters`,
not `input_schema` — see src/agent/loop.py for why we're on Gemini).
"""
from src.tools import analytics, billing, billing_finalize, documents_deck
from src.tools import documents_invoice, inventory, khata, preferences

TOOLS = [
    {
        "name": "list_catalog",
        "description": "List the FULL product catalog with prices and stock. Use this for broad questions like 'what do you have', 'what things are in store', 'what food options are there' — anything asking for everything, not a specific item. For a specific item or category, use get_stock instead.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_stock",
        "description": "Look up current stock AND price for a product by name or SKU substring (fuzzy match). Use this to answer ANY question about an item — stock level, price, or both — and use it before adding anything to a bill. Never add an item to a bill just to find out its price; this tool already tells you. If it returns more than one match for a vague name (e.g. 'atta' matching both a branded and loose product), that means the request is genuinely ambiguous — ask the owner which one they mean instead of picking one.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Product name or SKU fragment, e.g. 'sugar' or 'MAGGI'"},
        }, "required": ["query"]},
    },
    {
        "name": "get_low_stock",
        "description": "List all products at or below their reorder level. Use for 'what's running out?'.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "receive_stock",
        "description": "Record stock coming in. If the SKU is new, you MUST supply name, unit_type, gst_slab_percent, hsn_code (ask the owner if any are missing rather than guessing).",
        "parameters": {"type": "object", "properties": {
            "sku": {"type": "string"},
            "qty": {"type": "number"},
            "cost_price_rupees": {"type": "number"},
            "name": {"type": "string"},
            "unit_type": {"type": "string", "enum": ["kg", "g", "litre", "ml", "packet", "dozen", "piece"]},
            "mrp_rupees": {"type": "number"},
            "sell_price_rupees": {"type": "number"},
            "hsn_code": {"type": "string"},
            "gst_slab_percent": {"type": "number"},
            "reorder_level": {"type": "number"},
        }, "required": ["sku", "qty", "cost_price_rupees"]},
    },
    {
        "name": "start_bill",
        "description": "Begin a new draft bill. Call this once at the start of 'make a bill: ...'.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "add_item_to_bill",
        "description": "Add (or increment) a line item on a draft bill. Rejects if requested qty exceeds current stock.",
        "parameters": {"type": "object", "properties": {
            "bill_id": {"type": "integer"}, "sku": {"type": "string"}, "qty": {"type": "number"},
        }, "required": ["bill_id", "sku", "qty"]},
    },
    {
        "name": "remove_item_from_bill",
        "description": "Remove a line item entirely from a draft bill (e.g. 'drop the butter').",
        "parameters": {"type": "object", "properties": {
            "bill_id": {"type": "integer"}, "sku": {"type": "string"},
        }, "required": ["bill_id", "sku"]},
    },
    {
        "name": "edit_item_qty",
        "description": "Change the quantity of an existing line item (e.g. 'make it 6 Maggi').",
        "parameters": {"type": "object", "properties": {
            "bill_id": {"type": "integer"}, "sku": {"type": "string"}, "new_qty": {"type": "number"},
        }, "required": ["bill_id", "sku", "new_qty"]},
    },
    {
        "name": "preview_bill",
        "description": "Show current draft bill contents and running GST-inclusive total.",
        "parameters": {"type": "object", "properties": {"bill_id": {"type": "integer"}}, "required": ["bill_id"]},
    },
    {
        "name": "finalize_bill",
        "description": "Finalize a draft bill: atomically decrements stock, computes final GST breakup, and locks in payment. payment_mode='credit' finalizes it as a real sale given on credit (khata) — pass customer_name in that case, and finalize_bill will decrement stock, compute GST, and charge the total to that customer's khata (linked to this bill) automatically, all in one call. Don't call charge_khata separately for a bill finalized this way — that would double-charge them. ALWAYS pass idempotency_key (use the incoming Telegram update id) so a redelivered message can't double-bill.",
        "parameters": {"type": "object", "properties": {
            "bill_id": {"type": "integer"},
            "payment_mode": {"type": "string", "enum": ["cash", "upi", "card", "credit"]},
            "payment_ref": {"type": "string"},
            "customer_name": {"type": "string", "description": "Required when payment_mode is 'credit' — the khata customer this sale is charged to."},
            "idempotency_key": {"type": "string"},
        }, "required": ["bill_id", "payment_mode", "idempotency_key"]},
    },
    {
        "name": "charge_khata",
        "description": "Put an amount directly on a customer's credit tab (khata) as a standalone entry NOT tied to any specific bill — e.g. a manual balance adjustment or an unpriced favor. For an actual sale of priced item(s) given on credit, use finalize_bill with payment_mode='credit' instead: it decrements stock, computes GST, and links the khata charge to that bill for you. Creates the khata account if it doesn't exist.",
        "parameters": {"type": "object", "properties": {
            "customer_name": {"type": "string"}, "amount_rupees": {"type": "number"},
            "ref_bill_id": {"type": "integer"}, "note": {"type": "string"},
        }, "required": ["customer_name", "amount_rupees"]},
    },
    {
        "name": "settle_khata",
        "description": "Record a payment against an existing khata balance. Refuses if the account doesn't exist or the payment would overpay.",
        "parameters": {"type": "object", "properties": {
            "customer_name": {"type": "string"}, "amount_rupees": {"type": "number"},
        }, "required": ["customer_name", "amount_rupees"]},
    },
    {
        "name": "list_khata_accounts",
        "description": "List every customer's khata (credit) account and their current balance, sorted highest balance first. Use for 'list all credits', 'how many credits are set', 'who owes money' — anything asking for ALL accounts rather than one specific customer.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_khata_balance",
        "description": "Get a customer's current khata balance.",
        "parameters": {"type": "object", "properties": {"customer_name": {"type": "string"}}, "required": ["customer_name"]},
    },
    {
        "name": "close_day",
        "description": "End-of-day report: total sales, tax collected, cash vs UPI vs card vs credit, top items, for a given date (default today).",
        "parameters": {"type": "object", "properties": {"date": {"type": "string", "description": "ISO date, defaults to today"}}},
    },
    {
        "name": "generate_invoice_pdf",
        "description": "Generate a GST-correct PDF invoice for a FINALIZED bill.",
        "parameters": {"type": "object", "properties": {"bill_id": {"type": "integer"}}, "required": ["bill_id"]},
    },
    {
        "name": "generate_analysis_deck",
        "description": "Generate a PPTX sales analysis deck with charts for a date range. Prefer 'range' for anything relative ('this week', 'today', 'this month') — it's resolved from the actual current date in code, so you don't need to compute exact dates yourself. Only use start_date/end_date for a range the owner names with EXACT dates.",
        "parameters": {"type": "object", "properties": {
            "range": {"type": "string", "enum": ["today", "yesterday", "this_week", "last_7_days", "this_month"],
                      "description": "Use this for any relative time period the owner names."},
            "start_date": {"type": "string", "description": "ISO date — only for an explicit custom range, ignored if 'range' is set"},
            "end_date": {"type": "string", "description": "ISO date — only for an explicit custom range, ignored if 'range' is set"},
        }},
    },
    {
        "name": "get_preferences",
        "description": "Read all durable owner preferences (default payment mode, preferred brand, shop name/GSTIN). Call this near the start of a session so standing preferences apply.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "set_preference",
        "description": "Persist an owner preference so it's remembered across future sessions/chats.",
        "parameters": {"type": "object", "properties": {
            "key": {"type": "string", "enum": sorted(preferences.KNOWN_KEYS)}, "value": {"type": "string"},
        }, "required": ["key", "value"]},
    },
]

_IMPLEMENTATIONS = {
    "list_catalog": inventory.list_catalog,
    "get_stock": inventory.get_stock,
    "get_low_stock": inventory.get_low_stock,
    "receive_stock": inventory.receive_stock,
    "start_bill": billing.start_bill,
    "add_item_to_bill": billing.add_item_to_bill,
    "remove_item_from_bill": billing.remove_item_from_bill,
    "edit_item_qty": billing.edit_item_qty,
    "preview_bill": billing.preview_bill,
    "finalize_bill": billing_finalize.finalize_bill,
    "charge_khata": khata.charge_khata,
    "settle_khata": khata.settle_khata,
    "get_khata_balance": khata.get_khata_balance,
    "list_khata_accounts": khata.list_khata_accounts,
    "close_day": lambda **kw: analytics.close_day(
        __import__("datetime").date.fromisoformat(kw["date"]) if kw.get("date") else None
    ),
    "generate_invoice_pdf": documents_invoice.generate_invoice_pdf,
    "generate_analysis_deck": lambda **kw: documents_deck.generate_analysis_deck(
        *(
            analytics.resolve_date_range(kw["range"])
            if kw.get("range")
            else (
                __import__("datetime").date.fromisoformat(kw["start_date"]),
                __import__("datetime").date.fromisoformat(kw["end_date"]),
            )
        )
    ),
    "get_preferences": preferences.get_preferences,
    "set_preference": preferences.set_preference,
}


def call_tool(name: str, tool_input: dict):
    """Dispatch a tool_use block to its implementation. Raises KeyError for
    an unknown tool name — callers should catch and report as a tool error
    result rather than crashing the whole turn."""
    if name not in _IMPLEMENTATIONS:
        raise KeyError(f"Unknown tool: {name}")
    return _IMPLEMENTATIONS[name](**tool_input)
