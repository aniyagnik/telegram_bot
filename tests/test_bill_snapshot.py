"""Regression tests for the deterministic bill-snapshot fix in agent/loop.py.

A real transcript showed the model's own free-text recollection of bill
contents becoming unreliable over a long conversation: an item ("vanishing"
from what it displayed after being added), and a duplicated line for the
same item on finalize. These tests confirm TurnResult.bill_snapshot is
built fresh from the DB (via preview_bill) at the end of every turn that
touched a bill, independent of whatever text the model produced."""
import src.agent.loop as loop


class _FakeFunctionCall:
    def __init__(self, name, args):
        self.name = name
        self.args = args


class _FakeResponse:
    def __init__(self, text, function_calls):
        self.text = text
        self.function_calls = function_calls


class _FakeChat:
    def __init__(self, script):
        self.script = script
        self.n = 0

    def send_message(self, message):
        r = self.script[self.n]
        self.n += 1
        return r


def _run_scripted_turn(monkeypatch, script, message="do something", update_id="u-test"):
    monkeypatch.setattr(loop, "_create_gemini_chat", lambda chat_id, recover: _FakeChat(script))
    session = loop.ConversationSession(chat_id=1)
    return loop.run_turn(session, message, telegram_update_id=update_id)


def test_snapshot_is_correct_even_when_model_text_omits_an_item(isolated_db, monkeypatch):
    script = [
        _FakeResponse(None, [_FakeFunctionCall("start_bill", {})]),
        _FakeResponse(None, [_FakeFunctionCall("add_item_to_bill", {
            "bill_id": 1, "sku": "AASHIRVAAD-ATTA-5KG", "qty": 2,
        })]),
        _FakeResponse(None, [_FakeFunctionCall("add_item_to_bill", {
            "bill_id": 1, "sku": "AMUL-BUTTER-100G", "qty": 1,
        })]),
        # Deliberately wrong/incomplete — never mentions the atta at all.
        _FakeResponse("Added Amul Butter to your bill. Anything else?", None),
    ]
    result = _run_scripted_turn(monkeypatch, script)

    assert "Aashirvaad Atta 5kg" not in result.text  # confirms the test setup is really this adversarial
    assert result.bill_snapshot is not None
    assert "Aashirvaad Atta 5kg" in result.bill_snapshot
    assert "Amul Butter 100g" in result.bill_snapshot
    assert "Rs.504.00" in result.bill_snapshot  # 2 x Rs.240.00


def test_snapshot_never_duplicates_a_line_even_if_model_text_does(isolated_db, monkeypatch):
    script = [
        _FakeResponse(None, [_FakeFunctionCall("start_bill", {})]),
        _FakeResponse(None, [_FakeFunctionCall("add_item_to_bill", {"bill_id": 1, "sku": "PARLE-G", "qty": 3})]),
        _FakeResponse(None, [_FakeFunctionCall("finalize_bill", {
            "bill_id": 1, "payment_mode": "card", "idempotency_key": "u-dup",
        })]),
        _FakeResponse(
            "Bill finalized.\nParle 3 x Rs.10.00 = Rs.35.40\nParle-G-3 x Rs.10.00 = Rs.35.40", None,
        ),
    ]
    result = _run_scripted_turn(monkeypatch, script)

    parle_lines = [line for line in result.bill_snapshot.splitlines() if "Parle" in line]
    assert len(parle_lines) == 1, f"expected exactly one Parle-G line, got {parle_lines}"
    assert "finalized" in result.bill_snapshot.lower()
    assert "CARD" in result.bill_snapshot


def test_no_snapshot_appended_for_a_turn_that_never_touches_a_bill(isolated_db, monkeypatch):
    script = [
        _FakeResponse(None, [_FakeFunctionCall("list_catalog", {})]),
        _FakeResponse("Here is the catalog: ...", None),
    ]
    result = _run_scripted_turn(monkeypatch, script)
    assert result.bill_snapshot is None
