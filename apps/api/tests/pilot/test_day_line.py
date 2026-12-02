"""The day line after the third record of a day (docs/totals-round, Jira SCRUM-64)."""

from finboy.core.clock import today_ist
from finboy.services.whatsapp import english, hindi, pilot
from finboy.services.whatsapp.capture import Capture
from finboy.services.whatsapp.statement import Statement

from .conftest import Household

LINE = "📊 आज अब तक"


def entry(household: Household, monkeypatch, *amounts: int) -> None:
    """The next message reads as these payments, and the pipeline saves each as a new record."""
    readings = [
        Statement("spent", amount, None, "unknown", today_ist(), "groceries")  # type: ignore[arg-type]
        for amount in amounts
    ]
    monkeypatch.setattr(pilot.statement, "read_statements", lambda *_args: list(readings))
    records = iter([household.record(amount=amount) for amount in amounts])
    monkeypatch.setattr(
        pilot.capture,
        "record_voice",
        lambda *_args, **_kwargs: Capture("saved", 0, None, next(records)),
    )


def test_three_records_in_one_message_show_the_day_so_far(household, monkeypatch) -> None:
    entry(household, monkeypatch, 2000, 5000, 12000)
    assert household.say("चाय 20, ऑटो 50, खाना 120") is None
    text = household.texts()[-1]
    assert text.endswith(hindi.day_line(19000, 3, ("groceries", 19000)))
    assert text.count(LINE) == 1


def test_the_third_record_of_the_day_shows_it_once(household, monkeypatch) -> None:
    for amount in (2000, 5000):
        entry(household, monkeypatch, amount)
        household.say("चाय 20")
        assert LINE not in household.texts()[-1]
    entry(household, monkeypatch, 12000)
    household.say("खाना 120")
    assert LINE in household.texts()[-1]
    # Undo and a new record: the line has been shown today, so it stays away.
    assert household.tap("undo") is None
    entry(household, monkeypatch, 3000)
    household.say("ऑटो 30")
    assert LINE not in household.texts()[-1]


def test_the_day_line_in_english() -> None:
    assert english.day_line(19000, 3, ("food_dining", 12000)) == (
        "📊 Today so far: ₹190 on 3 things. Most on Food & dining: ₹120."
    )
    assert english.day_line(2000, 1, None) == "📊 Today so far: ₹20 on 1 thing."
