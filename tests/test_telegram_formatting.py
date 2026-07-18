"""Regression test for _telegram_safe_text — reproduces the exact garbled
table from a real captured transcript, where the model used GFM pipe
tables and **bold** markers that Telegram's default (no parse_mode) send
mode renders as literal characters, not formatting."""
import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token-not-real")

from src.bot.telegram_bot import _telegram_safe_text  # noqa: E402


def test_real_transcript_table_is_cleaned_up():
    raw = (
        "Here is the breakdown of your order:\n"
        "| Item | Qty | Base Price (ea) | Total (incl. tax) |\n"
        "|---|---|---|---|\n"
        "| Amul Butter 100g | 1 | Rs.60.00 | Rs.67.20 |\n"
        "|  |  |  |  |\n"
        "| Tata Salt 1kg | 1 | Rs.21.00 | Rs.22.04 |\n"
        "**Subtotal:** Rs.409.00\n"
        "**Total Payable:** Rs.422.64\n"
        "Shall I finalize this?"
    )
    cleaned = _telegram_safe_text(raw)

    assert "|" not in cleaned, "no raw pipe characters should remain"
    assert "**" not in cleaned, "no raw bold-asterisk markers should remain"
    assert "---" not in cleaned, "the separator row must be dropped entirely"
    assert "Amul Butter 100g — 1 — Rs.60.00 — Rs.67.20" in cleaned
    assert "Subtotal: Rs.409.00" in cleaned
    assert "Total Payable: Rs.422.64" in cleaned
    # the fully-blank row ("|  |  |  |") must vanish, not become a bare "— — —"
    assert "— — —" not in cleaned


def test_plain_text_passes_through_unchanged():
    plain = "Maggi 70g: 100 packets in stock."
    assert _telegram_safe_text(plain) == plain


def test_lone_unpaired_asterisk_is_left_alone():
    text = "Use qty * price for the subtotal."
    assert _telegram_safe_text(text) == text


def test_non_table_bullet_list_untouched():
    bullets = "- Maggi 70g: 100\n- Parle-G: 120"
    assert _telegram_safe_text(bullets) == bullets


def test_html_entities_are_unescaped():
    """A real transcript showed literal &#39;/&quot; as visible text in a
    reply — this bot never sets an HTML parse_mode, so entities should
    never survive to the owner as raw text regardless of where they
    originated."""
    raw = (
        "I couldn&#39;t find &quot;salk&quot; or &quot;biscuit&quot;. "
        "Did you mean Tata Salt 1kg or Parle-G?"
    )
    cleaned = _telegram_safe_text(raw)
    assert "&#39;" not in cleaned
    assert "&quot;" not in cleaned
    assert "couldn't find \"salk\" or \"biscuit\"" in cleaned
