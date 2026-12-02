"""Totals and balance on WhatsApp (docs/totals-round): engine figures, free and with no model."""

from datetime import timedelta
from unittest.mock import MagicMock

from finboy.core.clock import today_ist
from finboy.db.models.ledger import Transaction
from finboy.db.models.money import Budget
from finboy.services.money.engine import PeriodSpec, money_summary
from finboy.services.whatsapp import cfo, english, pilot
from finboy.services.whatsapp.statement import Statement

from .conftest import Household


def confirm(home: Household, *, amount: int = 50000, out: bool = True) -> None:
    row = home.session.get(Transaction, home.record(amount=amount, out=out))
    row.status = "confirmed"
    home.session.commit()


def no_reader(monkeypatch) -> None:
    """Totals are answered before the diary reader, so no model is ever asked."""
    monkeypatch.setattr(pilot.statement, "read_statements", MagicMock(side_effect=AssertionError))


def replies_in(home: Household, language: str) -> None:
    home.binding.language = language
    home.session.commit()


def test_total_shows_today_this_week_and_this_month(household, monkeypatch) -> None:
    no_reader(monkeypatch)
    confirm(household, amount=50000)
    confirm(household, amount=30000)
    confirm(household, amount=200000, out=False)
    household.record()  # still waiting for a check: never counted
    assert household.say("कुल खर्च कितना हुआ?") is None
    assert household.texts()[-1].splitlines() == [
        "📒 अब तक का कुल खर्च",
        "💸 आज ₹800 · इस हफ्ते ₹800 · इस महीने ₹800",
        "💰 इस महीने आए: ₹2,000",
        "🏷️ इस महीने सबसे ज़्यादा: राशन-किराना ₹800",
    ]
    assert household.spoke() == 1


def test_balance_is_money_in_minus_spending_and_never_the_bank_balance(
    household, monkeypatch
) -> None:
    no_reader(monkeypatch)
    replies_in(household, "en")
    confirm(household, amount=50000)
    confirm(household, amount=200000, out=False)
    assert household.say("what's my balance?") is None
    assert household.texts()[-1] == (
        "🧮 Left this month: ₹1,500\n💰 In ₹2,000 · 💸 Out ₹500\n"
        "From your FinBoy records, not your bank balance."
    )


def test_balance_shows_the_budget_left_when_one_is_set(household, monkeypatch) -> None:
    no_reader(monkeypatch)
    replies_in(household, "ml")
    household.session.add(Budget(user_id=household.user_id, category="total", limit_minor=100000))
    household.session.commit()
    confirm(household, amount=30000)
    assert household.say("ബാക്കി എത്ര?") is None
    assert household.texts()[-1].splitlines() == [
        "🎯 ഈ മാസത്തെ ബജറ്റ് ₹1,000: ബാക്കി ₹700",
        "💸 ചെലവ്: ₹300",
    ]


def test_balance_without_money_in_asks_for_income(household, monkeypatch) -> None:
    no_reader(monkeypatch)
    replies_in(household, "en")
    confirm(household, amount=30000)
    household.say("balance")
    text = household.texts()[-1]
    assert text.startswith("🧮 No money in is recorded this month yet")
    assert "💸 Spent so far: ₹300" in text


def test_a_named_period_gets_that_periods_figures(household, monkeypatch) -> None:
    no_reader(monkeypatch)
    replies_in(household, "en")
    row = household.session.get(Transaction, household.record(amount=50000))
    row.status, row.occurred_at = "confirmed", row.occurred_at - timedelta(days=7)
    household.session.commit()
    household.say("total last week")
    day = today_ist()
    monday = day - timedelta(days=day.weekday() + 7)
    last_week = PeriodSpec(kind="range", start_date=monday, end_date=monday + timedelta(days=6))
    summary = money_summary(household.session, user_id=household.user_id, period=last_week)
    lines = household.texts()[-1].splitlines()
    assert lines[0].startswith("📒 ") and lines[1] == "💸 Out: ₹500 · 1 entry"
    assert summary.confirmed_outflows_minor == 50000


def test_a_total_for_today_this_week_or_this_month_is_that_check_up() -> None:
    assert cfo.asked("total today") is cfo.today
    assert cfo.asked("कितना खर्च हुआ इस हफ्ते") is cfo.week
    assert cfo.asked("ഈ മാസം ആകെ എത്ര") is cfo.month


def test_an_empty_month_says_how_to_start(household, monkeypatch) -> None:
    no_reader(monkeypatch)
    replies_in(household, "en")
    household.say("total")
    assert household.texts()[-1] == english.MONTH_EMPTY


def test_a_total_with_an_amount_is_still_an_entry(household, monkeypatch) -> None:
    reader = MagicMock(return_value=[Statement("unclear")])
    monkeypatch.setattr(pilot.statement, "read_statements", reader)
    household.say("total 500")
    assert reader.called
    assert cfo.asked("total 500") is None and cfo.asked("total") is not None
