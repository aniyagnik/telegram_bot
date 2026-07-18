"""Regression tests for the opt-in auto_invoice_on_finalize preference.

This deliberately defaults to OFF: the assignment treats 'send me that
bill as a PDF' as its own on-demand capability, separate from finalizing —
auto-generating (and writing to disk) an invoice for every single cash
sale isn't clearly wanted by default. Implemented in agent/loop.py as
actual code (checked via get_preference), not left to the model to
remember to do 'because the prompt said so' — prompt-only reliability for
this kind of 'always do X after Y' instruction has repeatedly proven
insufficient in real testing during this project."""
import os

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


def _finalize_script(update_id):
    return [
        _FakeResponse(None, [_FakeFunctionCall("start_bill", {})]),
        _FakeResponse(None, [_FakeFunctionCall("add_item_to_bill", {
            "bill_id": 1, "sku": "PARLE-G", "qty": 2,
        })]),
        _FakeResponse(None, [_FakeFunctionCall("finalize_bill", {
            "bill_id": 1, "payment_mode": "cash", "idempotency_key": update_id,
        })]),
        _FakeResponse("Bill finalized.", None),
    ]


def _run(monkeypatch, script, update_id):
    monkeypatch.setattr(loop, "_create_gemini_chat", lambda chat_id, recover: _FakeChat(script))
    session = loop.ConversationSession(chat_id=1)
    return loop.run_turn(session, "add 2 parle-g and finalize cash", telegram_update_id=update_id)


def test_no_auto_invoice_by_default(isolated_db, monkeypatch, tmp_path):
    monkeypatch.setenv("INVOICE_OUTPUT_DIR", str(tmp_path))
    result = _run(monkeypatch, _finalize_script("inv-off"), "inv-off")
    assert result.generated_files == []


def test_auto_invoice_generated_when_preference_enabled(isolated_db, monkeypatch, tmp_path):
    monkeypatch.setenv("INVOICE_OUTPUT_DIR", str(tmp_path))
    preferences = isolated_db_get_preferences_module()
    preferences.set_preference("auto_invoice_on_finalize", "true")

    result = _run(monkeypatch, _finalize_script("inv-on"), "inv-on")

    assert len(result.generated_files) == 1
    assert result.generated_files[0].endswith(".pdf")
    assert os.path.exists(result.generated_files[0])


def test_no_duplicate_invoice_if_model_already_generated_one(isolated_db, monkeypatch, tmp_path):
    monkeypatch.setenv("INVOICE_OUTPUT_DIR", str(tmp_path))
    preferences = isolated_db_get_preferences_module()
    preferences.set_preference("auto_invoice_on_finalize", "true")

    script = _finalize_script("inv-dup")[:-1] + [
        _FakeResponse(None, [_FakeFunctionCall("generate_invoice_pdf", {"bill_id": 1})]),
        _FakeResponse("Bill finalized, here is your receipt.", None),
    ]
    result = _run(monkeypatch, script, "inv-dup")
    assert len(result.generated_files) == 1


def isolated_db_get_preferences_module():
    # conftest's isolated_db fixture reloads preferences.py per test, so we
    # need the SAME reloaded module instance the fixture set up, not a
    # fresh top-level import that could point at a stale DB connection.
    import src.tools.preferences as preferences
    return preferences
