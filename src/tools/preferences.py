"""
Owner preferences — the durable-memory hard part. This is deliberately a
plain key/value table read via a tool call, NOT baked into a persistent
system prompt string. The agent calls get_preferences() near the start of
every session (see agent/system_prompt.py) so a /new chat still knows
"always UPI unless I say cash" or "default atta = Aashirvaad 5kg" — the
knowledge lives in the DB, not in conversation history.
"""
from src.db.models import OwnerPreference
from src.db.session import get_session

KNOWN_KEYS = {
    "default_payment_mode", "default_atta_sku", "shop_name", "shop_gstin",
    "shop_address", "auto_invoice_on_finalize",
}


def set_preference(key: str, value: str) -> dict:
    with get_session() as session:
        pref = session.query(OwnerPreference).filter_by(key=key).one_or_none()
        if pref is None:
            pref = OwnerPreference(key=key, value=value)
            session.add(pref)
        else:
            pref.value = value
        session.flush()
        return {"key": key, "value": value}


def get_preferences() -> dict:
    with get_session() as session:
        rows = session.query(OwnerPreference).all()
        return {row.key: row.value for row in rows}


def get_preference(key: str, default: str | None = None) -> str | None:
    with get_session() as session:
        row = session.query(OwnerPreference).filter_by(key=key).one_or_none()
        return row.value if row else default
