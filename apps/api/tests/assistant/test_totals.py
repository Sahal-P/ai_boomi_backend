"""Total and balance questions (docs/totals-round): read by rules, answered from the engine."""

import re
from datetime import date
from unittest.mock import MagicMock

import pytest
from finboy.core.config import LOCAL_USER_ID
from finboy.services.assistant import totals
from finboy.services.money.budgets import BudgetStatus, MonthPlan
from finboy.services.money.engine import CategoryTotal, MoneySummary, PeriodSpec

TODAY = date(2026, 12, 1)
LANGUAGE = {"en": "en", "hi": "hi", "ml": "ml", "hinglish": "hi", "manglish": "ml"}


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("total", "total"),
        ("Total?", "total"),
        ("my total", "total"),
        ("how much did I spend", "total"),
        ("what's my balance", "balance"),
        ("how much is left", "balance"),
        ("कुल", "total"),
        ("कितना खर्च हुआ", "total"),
        ("मेरा कुल खर्च बताओ", "total"),
        ("बाकी कितना है", "balance"),
        ("kitna kharch hua", "total"),
        ("baaki kitna hai", "balance"),
        ("ആകെ തുക", "total"),
        ("ഇതുവരെ എത്ര", "total"),
        ("ടോട്ടൽ", "total"),
        ("എത്ര ചെലവായി", "total"),
        ("ബാക്കി", "balance"),
        ("aake ethra", "total"),
    ],
)
def test_total_and_balance_questions_in_three_languages(text: str, kind: str) -> None:
    found = totals.asked(text, TODAY)
    assert found is not None and found.kind == kind and found.period is None


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("total last week", date(2026, 11, 23), date(2026, 11, 29)),
        ("कितना खर्च हुआ पिछले हफ्ते", date(2026, 11, 23), date(2026, 11, 29)),
        ("how much did I spend this week?", date(2026, 11, 30), date(2026, 12, 1)),
    ],
)
def test_a_question_that_names_a_period_gets_that_period(text: str, start: date, end: date) -> None:
    found = totals.asked(text, TODAY)
    assert found is not None and found.period is not None
    assert (found.period.start_date, found.period.end_date) == (start, end)


def test_a_named_month_and_this_month() -> None:
    october = totals.asked("October total", TODAY)
    assert october is not None and october.period is not None and october.period.month == 10
    current = totals.asked("ഈ മാസം ആകെ എത്ര ചെലവായി?", TODAY)
    assert current is not None and current.period == PeriodSpec()


@pytest.mark.parametrize(
    "text",
    [
        # Entries keep the diary: an amount is never a question.
        "total 500",
        "ടോട്ടൽ 500",
        "balance 2000",
        "kitna bacha 500",
        "ബാക്കി 200 കൊടുക്കണം",
        # A category or a payee is the advisor's.
        "how much did I spend on food",
        "swiggy total",
        "total for rent",
        # Check-ups, chat and the future.
        "today",
        "how much",
        "chai 20",
        "total next month",
    ],
)
def test_entries_categories_and_other_questions_are_left_alone(text: str) -> None:
    assert totals.asked(text, TODAY) is None


def summary(spent: int, income: int = 0, categories: tuple = ()) -> MoneySummary:
    return MoneySummary(
        period_start=date(2026, 12, 1),
        period_end=date(2026, 12, 1),
        as_of=TODAY,
        tracked_income_minor=income,
        confirmed_outflows_minor=spent,
        upcoming_commitments_minor=0,
        estimated_unallocated_minor=0,
        pending_review_count=0,
        pending_review_minor=0,
        income_transaction_count=0,
        outflow_transaction_count=3,
        commitment_count=0,
        categories=[
            CategoryTotal(category=name, amount_minor=amount, transaction_count=1)
            for name, amount in categories
        ],
        evidence_transaction_ids=[],
    )


def plan(income: int, spent: int, budget: int | None = None) -> MonthPlan:
    return MonthPlan(
        start=date(2026, 12, 1),
        end=date(2026, 12, 31),
        as_of=TODAY,
        income_minor=income,
        spent_minor=spent,
        saved_minor=income - spent,
        goal_minor=None,
        budgets=[] if budget is None else [BudgetStatus("total", budget, spent)],
        top=[],
        waiting=0,
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> None:
    month = summary(
        1_250_000,
        3_000_000,
        (("food_dining", 600_000), ("investments", 500_000), ("transport", 150_000)),
    )

    def money_summary(_session, *, user_id, period: PeriodSpec) -> MoneySummary:
        if period.kind == "range":
            return summary(4_000 if period.start_date == period.end_date else 90_000)
        return month

    monkeypatch.setattr(totals, "money_summary", money_summary)
    monkeypatch.setattr(totals, "data_version", lambda *_args: "7")
    monkeypatch.setattr(totals, "today_ist", lambda: TODAY)


@pytest.mark.parametrize("style", ["en", "hi", "ml", "hinglish", "manglish"])
def test_the_total_answer_carries_engine_figures_in_every_style(engine, style: str) -> None:
    answer = totals.answer(
        totals.Engine(MagicMock(), LOCAL_USER_ID),
        session=MagicMock(),
        user_id=LOCAL_USER_ID,
        question=totals.TotalAsk("total"),
        style=style,
        language=LANGUAGE[style],
    )
    assert answer.policy == "answer" and answer.intent == "total_query"
    assert [fact.amount_minor for fact in answer.facts] == [4_000, 90_000, 1_250_000, 3_000_000]
    assert all(fact.label for fact in answer.facts)
    for figure in ("₹40", "₹900", "₹12,500", "₹30,000", "₹6,000", "₹1,500"):
        assert figure in answer.display_text
    assert "₹5,000" not in answer.display_text  # money put into savings is not "most spent on"
    if style in {"hi", "hinglish"}:
        assert re.search(r"[ऀ-ॿ]", answer.speech_text)
        assert not re.search(r"[A-Za-z]", answer.speech_text)
    if style in {"ml", "manglish"}:
        assert re.search(r"[ഀ-ൿ]", answer.speech_text)
        assert not re.search(r"[A-Za-z]", answer.speech_text)


@pytest.mark.parametrize(
    ("month", "key", "figures"),
    [
        (plan(3_000_000, 1_250_000), "left_this_period", ("₹17,500", "bank balance")),
        (plan(1_000_000, 1_250_000), "left_this_period", ("₹2,500 more went out",)),
        (plan(3_000_000, 1_250_000, 2_000_000), "budget_left", ("₹20,000", "₹7,500 left")),
        (plan(3_000_000, 2_500_000, 2_000_000), "budget_left", ("over by ₹5,000",)),
        (plan(0, 1_250_000), "confirmed_outflows_minor", ("No money in", "₹12,500")),
    ],
)
def test_the_balance_answer_says_which_balance_it_is(
    engine, monkeypatch, month: MonthPlan, key: str, figures: tuple[str, ...]
) -> None:
    monkeypatch.setattr(totals.budgets, "month_plan", lambda *_args: month)
    answer = totals.answer(
        totals.Engine(MagicMock(), LOCAL_USER_ID),
        session=MagicMock(),
        user_id=LOCAL_USER_ID,
        question=totals.TotalAsk("balance"),
        style="en",
        language="en",
    )
    assert answer.intent == "balance_query" and answer.facts[0].key == key
    for figure in figures:
        assert figure in answer.display_text
