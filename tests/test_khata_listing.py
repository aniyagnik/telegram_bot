"""Regression test: 'list all credits' had no real tool backing it — the
bot could only answer by recalling which customers it happened to create
earlier in the SAME conversation, which is fragile (fails in a fresh
session, after a restart, or if accounts were created elsewhere)."""


def test_list_khata_accounts_returns_all_accounts_sorted_by_balance(isolated_db):
    khata = isolated_db["khata"]
    khata.charge_khata("Sharma", 1000)
    khata.charge_khata("Kumar", 500)
    khata.charge_khata("Pamy", 700)
    khata.settle_khata("Sharma", 200)

    accounts = khata.list_khata_accounts()

    assert len(accounts) == 3
    assert accounts[0] == {"customer_name": "Sharma", "balance_rupees": 800.0}
    assert accounts[1] == {"customer_name": "Pamy", "balance_rupees": 700.0}
    assert accounts[2] == {"customer_name": "Kumar", "balance_rupees": 500.0}


def test_list_khata_accounts_empty_when_none_exist(isolated_db):
    khata = isolated_db["khata"]
    assert khata.list_khata_accounts() == []


def test_list_khata_accounts_independent_of_conversation_memory(isolated_db):
    """The whole point of this tool: it must reflect real DB state, not
    require anything to have 'remembered' who was created and when."""
    khata = isolated_db["khata"]
    khata.charge_khata("Old Customer", 300)
    # A completely fresh call, as if from a brand-new session with zero
    # conversation history, must still see this account.
    accounts = khata.list_khata_accounts()
    assert any(a["customer_name"] == "Old Customer" for a in accounts)
