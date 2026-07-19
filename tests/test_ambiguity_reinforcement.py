"""Regression test for a persistent issue: 'give atta' sometimes got
silently assumed to one type instead of asked about, even with system
prompt rules in place — prompt-only reliability for this exact case has
proven insufficient across multiple rounds of testing. This adds a second,
stronger mechanism: the ambiguity warning is appended directly onto
get_stock's own tool result (what the model reads at the exact moment it
decides what to do next), not just stated once in a much longer system
prompt."""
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
        self.fed_back = []

    def send_message(self, message):
        if self.n > 0:
            self.fed_back.append(message)
        r = self.script[self.n]
        self.n += 1
        return r


def _run(monkeypatch, script, message, update_id):
    chat = _FakeChat(script)
    monkeypatch.setattr(loop, "_create_gemini_chat", lambda chat_id, recover: chat)
    session = loop.ConversationSession(chat_id=1)
    loop.run_turn(session, message, telegram_update_id=update_id)
    return chat.fed_back[0][0].function_response.response["result"]


def test_ambiguous_query_gets_system_warning_appended(isolated_db, monkeypatch):
    script = [
        _FakeResponse(None, [_FakeFunctionCall("get_stock", {"query": "atta"})]),
        _FakeResponse("Which atta would you like?", None),
    ]
    result = _run(monkeypatch, script, "give atta", "amb-1")
    assert "SYSTEM:" in result
    assert "ambiguous" in result.lower()
    assert "2 different products" in result


def test_unambiguous_single_match_gets_no_warning(isolated_db, monkeypatch):
    script = [
        _FakeResponse(None, [_FakeFunctionCall("get_stock", {"query": "maggi"})]),
        _FakeResponse("Maggi is Rs.14.00.", None),
    ]
    result = _run(monkeypatch, script, "how much is maggi", "amb-2")
    assert "SYSTEM:" not in result


def test_zero_match_query_gets_no_warning(isolated_db, monkeypatch):
    script = [
        _FakeResponse(None, [_FakeFunctionCall("get_stock", {"query": "gadget"})]),
        _FakeResponse("I do not have that.", None),
    ]
    result = _run(monkeypatch, script, "do you have a gadget", "amb-3")
    assert "SYSTEM:" not in result
