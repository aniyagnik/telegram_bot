"""
Khata (credit ledger) skill. Customer names are normalized (trimmed,
title-cased) to a single canonical account so "ramesh", "Ramesh", "RAMESH "
all resolve to the same ledger — a common real-world messiness point.
"""
from src.db.models import KhataAccount, KhataTransaction
from src.db.session import get_session


class KhataError(Exception):
    pass


def _normalize(name: str) -> str:
    return " ".join(name.strip().split()).title()


def charge_khata(customer_name: str, amount_rupees: float, ref_bill_id: int | None = None,
                  note: str | None = None) -> dict:
    """Put money on a customer's credit tab. Creates the account on first
    use — a charge is how a khata relationship typically starts."""
    if amount_rupees <= 0:
        raise KhataError("Charge amount must be positive.")
    name = _normalize(customer_name)
    amount_paise = round(amount_rupees * 100)

    with get_session() as session:
        account = session.query(KhataAccount).filter_by(customer_name=name).one_or_none()
        if account is None:
            account = KhataAccount(customer_name=name, balance_paise=0)
            session.add(account)
            session.flush()
        account.balance_paise += amount_paise
        session.add(KhataTransaction(
            account_id=account.id, txn_type="charge", amount_paise=amount_paise,
            ref_bill_id=ref_bill_id, note=note,
        ))
        session.flush()
        return {"customer_name": name, "new_balance_rupees": account.balance_paise / 100}


def settle_khata(customer_name: str, amount_rupees: float) -> dict:
    """Record a payment against an existing khata. Refuses (rather than
    guessing) if the account doesn't exist, or if the payment would push
    the balance negative by more than a token amount — a real shopkeeper
    would want to confirm an overpayment rather than silently record a
    negative balance / advance."""
    if amount_rupees <= 0:
        raise KhataError("Payment amount must be positive.")
    name = _normalize(customer_name)
    amount_paise = round(amount_rupees * 100)

    with get_session() as session:
        account = session.query(KhataAccount).filter_by(customer_name=name).one_or_none()
        if account is None:
            raise KhataError(f"No khata account exists for '{name}' — nothing to settle.")
        if amount_paise > account.balance_paise:
            raise KhataError(
                f"{name}'s balance is only ₹{account.balance_paise/100:.2f} — "
                f"₹{amount_rupees:.2f} would overpay. Confirm with the owner before recording this."
            )
        account.balance_paise -= amount_paise
        session.add(KhataTransaction(
            account_id=account.id, txn_type="payment", amount_paise=amount_paise,
        ))
        session.flush()
        return {"customer_name": name, "new_balance_rupees": account.balance_paise / 100}


def get_khata_balance(customer_name: str) -> dict:
    name = _normalize(customer_name)
    with get_session() as session:
        account = session.query(KhataAccount).filter_by(customer_name=name).one_or_none()
        if account is None:
            return {"customer_name": name, "balance_rupees": 0.0, "account_exists": False}
        return {"customer_name": name, "balance_rupees": account.balance_paise / 100, "account_exists": True}


def list_khata_accounts() -> list[dict]:
    """Every khata account and its current balance, in one real DB query.

    Without this, 'list all credits' / 'how many credits are set' could
    only ever be answered by the model recalling which customers it
    happened to create earlier IN THE SAME conversation — which works by
    coincidence when everything happened in one chat, and silently fails
    (or hallucinates) in a fresh session, after a restart, or if another
    chat created some of those accounts. This is a real query against
    khata_accounts, so the answer is always correct regardless of how or
    when each account was created."""
    with get_session() as session:
        accounts = session.query(KhataAccount).order_by(KhataAccount.balance_paise.desc()).all()
        return [
            {"customer_name": a.customer_name, "balance_rupees": a.balance_paise / 100}
            for a in accounts
        ]
