"""Regression tests for a serious bug: a real test session showed the bot
computing 'this week' as January 2025 — over a year and a half off the
actual date — because it had no grounding for the current date at all.
Fixed two ways: (1) the real current date is injected into every turn's
message, and (2) common relative terms ("this_week", "today", etc.) are
resolved deterministically in code via resolve_date_range, removing the
need for the model to do date arithmetic itself at all."""
from datetime import date, timedelta

import src.agent.loop as loop
from src.tools.analytics import resolve_date_range


def test_current_date_is_injected_into_every_message(monkeypatch):
    class _FakeResponse:
        def __init__(self, text, function_calls):
            self.text = text
            self.function_calls = function_calls

    class _FakeChat:
        def __init__(self):
            self.captured = None

        def send_message(self, message):
            self.captured = message
            return _FakeResponse("ok", None)

    monkeypatch.setattr(loop, "_create_gemini_chat", lambda chat_id, recover: _FakeChat())
    session = loop.ConversationSession(chat_id=1)
    loop.run_turn(session, "hello", telegram_update_id="u-date-test")

    assert "[current_date=" in session.chat.captured
    # Must be today's real date, not a hardcoded/stale value.
    today_str = date.today().strftime("%Y-%m-%d")
    assert today_str in session.chat.captured


def test_this_week_resolves_to_the_real_current_week_not_a_guess():
    start, end = resolve_date_range("this_week")
    today = date.today()
    assert end == today
    assert start.weekday() == 0  # Monday
    assert (today - start).days < 7


def test_today_and_yesterday_resolve_correctly():
    today = date.today()
    assert resolve_date_range("today") == (today, today)
    yesterday = today - timedelta(days=1)
    assert resolve_date_range("yesterday") == (yesterday, yesterday)


def test_unknown_range_keyword_raises_clear_error():
    import pytest
    with pytest.raises(ValueError, match="Unknown range"):
        resolve_date_range("next_week")


def test_generate_analysis_deck_range_keyword_uses_real_current_week(isolated_db, tmp_path, monkeypatch):
    from src.tools.registry import call_tool
    monkeypatch.setenv("DECK_OUTPUT_DIR", str(tmp_path))

    path = call_tool("generate_analysis_deck", {"range": "this_week"})
    start, end = resolve_date_range("this_week")

    assert start.isoformat() in path
    assert end.isoformat() in path
    # This is the exact failure mode from the transcript: the deck must
    # NOT be generated for some unrelated/wrong year.
    assert str(date.today().year) in path
