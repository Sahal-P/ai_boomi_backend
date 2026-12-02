"""Total and balance questions, answered from the money engine with no model (docs/totals-round).

"total", "ആകെ തുക", "कितना खर्च हुआ", "balance" and "ബാക്കി" are what households ask most. A message
counts only when each of its words is a total or balance phrase, a period or a filler word, and it
states no amount ("total 500" stays a diary entry). A category, a payee or anything else leaves the
question to the advisor. WhatsApp (whatsapp/cfo.py) and Ask (service.py) share this reading and
these figures, which come from the same engine as Reports.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal, Protocol
from uuid import UUID

from sqlalchemy.orm import Session

from finboy.core.clock import today_ist
from finboy.core.languages import Language
from finboy.services.assistant import periods
from finboy.services.assistant.labels import local_label
from finboy.services.assistant.language import (
    display_language,
    display_script,
    money,
    normalize_speech,
)
from finboy.services.assistant.models import AssistantAnswer, AssistantFact, ResolvedPeriod
from finboy.services.assistant.templates import CATEGORY_NAMES, render
from finboy.services.ingestion.hindi_numbers import find_amounts
from finboy.services.money import budgets
from finboy.services.money.budgets import BudgetStatus, MonthPlan
from finboy.services.money.engine import MoneySummary, PeriodSpec, money_summary
from finboy.services.ux.state import data_version

Kind = Literal["total", "balance"]
MAX_WORDS = 12

TOTAL = (
    # English
    "total",
    "totals",
    "my total",
    "grand total",
    "total spent",
    "total spend",
    "total spending",
    "total expense",
    "total expenses",
    "expenses",
    "my expenses",
    "my spending",
    "spent so far",
    "spending so far",
    "how much did i spend",
    "how much did i spent",
    "how much have i spent",
    "how much i spent",
    "how much i have spent",
    "how much did we spend",
    "how much have we spent",
    "how much spent",
    # Hindi and Hinglish
    "कुल",
    "कुल खर्च",
    "कुल खर्चा",
    "टोटल",
    "पूरा खर्च",
    "कितना खर्च हुआ",
    "कितना खर्चा हुआ",
    "कितना खर्च किया",
    "कितना खर्चा किया",
    "कितने खर्च हुए",
    "खर्च कितना हुआ",
    "खर्चा कितना हुआ",
    "अब तक कितना",
    "कितना गया",
    "कितने गए",
    "kul",
    "kul kharch",
    "kul kharcha",
    "total kharch",
    "total kharcha",
    "kitna kharch hua",
    "kitna kharcha hua",
    "kitna kharch kiya",
    "kitna kharcha kiya",
    "kharch kitna hua",
    "kharcha kitna hua",
    "ab tak kitna",
    "kitna gaya",
    # Malayalam and Manglish
    "ആകെ",
    "ആകെ തുക",
    "ആകെ ചെലവ്",
    "ആകെ ചിലവ്",
    "ആകെ എത്ര",
    "ടോട്ടൽ",
    "മൊത്തം",
    "മൊത്തം ചെലവ്",
    "ഇതുവരെ എത്ര",
    "എത്ര ചെലവായി",
    "എത്ര ചിലവായി",
    "എത്ര ചെലവാക്കി",
    "എത്ര ചിലവാക്കി",
    "എത്ര പോയി",
    "ചെലവ് എത്ര",
    "ചിലവ് എത്ര",
    "ചെലവ് എത്രയായി",
    "aake",
    "aake thuka",
    "aake chelavu",
    "aake ethra",
    "mottham",
    "ithuvare ethra",
    "ethra chelavayi",
    "ethra chilavayi",
    "ethra poyi",
    "chelavu ethra",
    "total ethra",
)
BALANCE = (
    # English
    "balance",
    "my balance",
    "remaining",
    "remaining money",
    "money left",
    "left over",
    "leftover",
    "what's left",
    "whats left",
    "what is left",
    "how much is left",
    "how much left",
    "how much money is left",
    "how much money left",
    "how much money do i have",
    "how much do i have",
    # Hindi and Hinglish
    "बाकी",
    "बाक़ी",
    "बाकी पैसा",
    "बाकी पैसे",
    "बैलेंस",
    "कितना बचा",
    "कितने बचे",
    "कितना बाकी",
    "बचा कितना",
    "baaki",
    "baki",
    "baaki paisa",
    "kitna bacha",
    "kitne bache",
    "kitna baaki",
    "bacha kitna",
    # Malayalam and Manglish
    "ബാക്കി",
    "ബാക്കി എത്ര",
    "എത്ര ബാക്കി",
    "ബാക്കി തുക",
    "ബാക്കി എത്രയുണ്ട്",
    "എത്ര ബാക്കിയുണ്ട്",
    "ബാലൻസ്",
    "ബാലൻസ് എത്ര",
    "baakki",
    "bakki",
    "baakki ethra",
    "ethra baakki",
    "balance ethra",
)
PERIOD = (
    *periods.TODAY,
    *periods.YESTERDAY,
    *periods.THIS_WEEK,
    *periods.LAST_WEEK,
    *periods.THIS_MONTH,
    *periods.LAST_MONTH,
    *periods.THIS_YEAR,
    *periods.LAST_YEAR,
)
# Words that may stand around a total or balance phrase without changing what is asked.
FILLER_WORDS = (
    "my me i we our the it so far till until now up to is was are what whats what's how much",
    "tell show please pls plz of for in since from spending spent money all overall whole full",
    "do have hi hey ok okay finboy sir bro",
    "मेरा मेरे मेरी हमारा अब तक का की के है हैं हुआ हुए था क्या जी बताओ बताइए बताइये बता दो",
    "दिखाओ कितना कितने कितनी पैसा पैसे खर्च खर्चा में से तो भाई",
    "mera meri mere ab tak ka ki ke hai hua kya ji batao bataiye bata dikhao kitna kitne",
    "paisa paise kharch kharcha mein se bhai yaar",
    "എന്റെ ഇതുവരെ ഇത് എത്ര എത്രയാ എത്രയാണ് എത്രയായി ആണ് ആയി ഉണ്ട് പറയൂ പറ പറയാമോ",
    "കാണിക്കൂ ഒന്ന് രൂപ പൈസ ചെലവ് ചിലവ് ചെലവായി ചിലവായി തുക ഒക്കെ",
    "ente ithuvare ethra ethraya ethrayanu aanu aayi undu parayu para onnu roopa paisa",
    "chelavu chilavu chelavayi thuka",
)
FILLER = frozenset(word for line in FILLER_WORDS for word in line.split())
WORD = re.compile(r"[^\s?？!¡.,।॥:;\"“”()\[\]{}…]+")


def _phrases() -> dict[tuple[str, ...], str]:
    table: dict[tuple[str, ...], str] = {}
    for kind, phrases in (("period", PERIOD), ("total", TOTAL), ("balance", BALANCE)):
        for phrase in phrases:
            table[tuple(WORD.findall(periods.normalized(phrase)))] = kind
    return table


PHRASES = _phrases()
LONGEST = max(len(key) for key in PHRASES)


@dataclass(frozen=True)
class TotalAsk:
    kind: Kind
    # None asks for today, this week and this month together; otherwise the period named.
    period: PeriodSpec | None = None


def asked(text: str, today: date) -> TotalAsk | None:
    """The total or balance question a whole message asks, if it is one."""
    plain = periods.strip_dates(periods.normalized(text))
    words = WORD.findall(plain)
    if not words or len(words) > MAX_WORDS or find_amounts(plain):
        return None
    kinds: set[str] = set()
    index = 0
    while index < len(words):
        for size in range(min(LONGEST, len(words) - index), 0, -1):
            found = PHRASES.get(tuple(words[index : index + size]))
            if found is not None:
                kinds.add(found)
                index += size
                break
        else:
            if words[index] not in FILLER:
                return None
            index += 1
    if not kinds & {"total", "balance"}:
        return None
    read = periods.read_period(text, today)
    if read.problem is not None:
        return None  # a future or unclear period: the advisor asks about it
    return TotalAsk("balance" if "balance" in kinds else "total", read.period)


def this_month(period: PeriodSpec | None) -> bool:
    return period is None or period == PeriodSpec()


@dataclass(frozen=True)
class Overview:
    """What went out today, Monday to today and this month, and what came in this month."""

    today_minor: int
    week_minor: int
    month_minor: int
    income_minor: int
    top: list[tuple[str, int]]


@dataclass(frozen=True)
class Span:
    start: date
    end: date
    spent_minor: int
    income_minor: int
    count: int
    top: list[tuple[str, int]]


@dataclass(frozen=True)
class Left:
    """Money in and out for the period, and the overall budget when one is set (this month)."""

    start: date
    end: date
    income_minor: int
    spent_minor: int
    budget: BudgetStatus | None


def _top(summary: MoneySummary) -> list[tuple[str, int]]:
    """The largest spending categories, at most three, as the month summary shows them."""
    return [
        (item.category, item.amount_minor)
        for item in summary.categories
        if item.amount_minor > 0 and item.category != "investments"
    ][:3]


class Figures(Protocol):
    """Where figures come from: the money engine, or the advisor's toolbox, which reads the same
    engine (and a synthetic household in `pnpm eval:advisor`)."""

    def money_summary(self, period: PeriodSpec) -> MoneySummary: ...
    def month_plan(self, period: PeriodSpec) -> MonthPlan: ...


@dataclass(frozen=True)
class Engine:
    """The money engine for one household, as WhatsApp and the rules answer read it."""

    session: Session
    user_id: UUID

    def money_summary(self, period: PeriodSpec) -> MoneySummary:
        return money_summary(self.session, user_id=self.user_id, period=period)

    def month_plan(self, period: PeriodSpec) -> MonthPlan:
        return budgets.month_plan(self.session, self.user_id, period)


def overview(source: Figures, today: date) -> Overview:
    def spent_since(start: date) -> int:
        period = PeriodSpec(kind="range", start_date=start, end_date=today)
        return source.money_summary(period).confirmed_outflows_minor

    month = source.money_summary(PeriodSpec())
    return Overview(
        today_minor=spent_since(today),
        week_minor=spent_since(today - timedelta(days=today.weekday())),
        month_minor=month.confirmed_outflows_minor,
        income_minor=month.tracked_income_minor,
        top=_top(month),
    )


def span(source: Figures, period: PeriodSpec) -> Span:
    summary = source.money_summary(period)
    return Span(
        start=summary.period_start,
        end=summary.period_end,
        spent_minor=summary.confirmed_outflows_minor,
        income_minor=summary.tracked_income_minor,
        count=summary.outflow_transaction_count,
        top=_top(summary),
    )


def left(source: Figures, period: PeriodSpec | None) -> Left:
    if this_month(period):
        plan = source.month_plan(PeriodSpec())
        overall = next((item for item in plan.budgets if item.category == "total"), None)
        return Left(plan.start, plan.end, plan.income_minor, plan.spent_minor, overall)
    summary = source.money_summary(period or PeriodSpec())
    return Left(
        summary.period_start,
        summary.period_end,
        summary.tracked_income_minor,
        summary.confirmed_outflows_minor,
        None,
    )


def _category(category: str, style: str) -> str:
    names = CATEGORY_NAMES.get(category)
    if names is None:
        return category.replace("_", " ")
    return names[{"en": 0, "hi": 1, "ml": 2}.get(style, 0)]


def answer(
    source: Figures,
    *,
    session: Session,
    user_id: UUID,
    question: TotalAsk,
    style: str,
    language: Language,
) -> AssistantAnswer:
    """The Ask answer: engine figures in the question's style, with no model and no evidence."""
    today = today_ist()
    top: list[tuple[str, int]] = []
    top_key = "totals_top_span"
    suffix = True
    if question.kind == "total" and question.period is None:
        found = overview(source, today)
        intent, key, top, top_key, suffix = "total_query", "totals", found.top, "totals_top", False
        start, end = today.replace(day=1), today
        values = {
            "today": found.today_minor,
            "week": found.week_minor,
            "month": found.month_minor,
            "income": found.income_minor,
        }
        facts = [
            ("spent_today", found.today_minor),
            ("spent_this_week", found.week_minor),
            ("spent_this_month", found.month_minor),
            ("income_this_month", found.income_minor),
        ]
    elif question.kind == "total":
        part = span(source, question.period or PeriodSpec())
        intent, key, top, start, end = "total_query", "totals_span", part.top, part.start, part.end
        values = {"spent": part.spent_minor, "income": part.income_minor}
        facts = [
            ("confirmed_outflows_minor", part.spent_minor),
            ("tracked_income_minor", part.income_minor),
        ]
    else:
        rest = left(source, question.period)
        intent, start, end = "balance_query", rest.start, rest.end
        suffix = not this_month(question.period)
        if rest.budget is not None:
            remaining = rest.budget.limit_minor - rest.budget.spent_minor
            key = "budget_left" if remaining >= 0 else "budget_over"
            values = {
                "left": max(remaining, 0),
                "over": max(-remaining, 0),
                "limit": rest.budget.limit_minor,
                "spent": rest.budget.spent_minor,
            }
            facts = [("budget_left", remaining), ("spent_this_month", rest.budget.spent_minor)]
        elif rest.income_minor <= 0:
            key = "balance_no_income"
            values = {"spent": rest.spent_minor}
            facts = [("confirmed_outflows_minor", rest.spent_minor)]
        else:
            remaining = rest.income_minor - rest.spent_minor
            key = "balance_left" if remaining >= 0 else "balance_short"
            key += "" if this_month(question.period) else "_span"
            values = {
                "left": max(remaining, 0),
                "short": max(-remaining, 0),
                "income": rest.income_minor,
                "spent": rest.spent_minor,
            }
            facts = [
                ("left_this_period", remaining),
                ("tracked_income_minor", rest.income_minor),
                ("confirmed_outflows_minor", rest.spent_minor),
            ]
    display = render(key, style, language, values=values)
    speech = render(key, style, language, values=values, speech=True)
    if suffix:
        display += f" ({start.isoformat()} – {end.isoformat()})"
    if top:
        named = " · ".join(
            f"{_category(category, style)} {money(amount)}" for category, amount in top
        )
        display += f" {render(top_key, style, language)} {named}."
    return AssistantAnswer(
        data_version=data_version(session, user_id),
        resolved_period=ResolvedPeriod(
            start=start, end=end, label=f"{start.isoformat()} – {end.isoformat()}"
        ),
        display_language=display_language(style),
        display_script=display_script(style),
        intent=intent,
        policy="answer",
        display_text=display,
        speech_text=normalize_speech(speech, language),
        speech_language=language,
        facts=[
            AssistantFact(
                key=name, label=local_label(name, style), amount_minor=amount, currency="INR"
            )
            for name, amount in facts
        ],
        simulation=None,
        evidence_transactions=[],
        warnings=[],
    )
