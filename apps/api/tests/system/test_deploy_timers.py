"""Every deploy timer's OnCalendar holds one systemd calendar time. systemd refuses the whole
timer otherwise, as it did for "14:30,15:00:00": two times need two OnCalendar lines."""

import re
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[4] / "deploy"
NUMBERS = r"\d{1,2}(?:\.\.\d{1,2})?(?:/\d{1,2})?"
PART = rf"(?:\*|{NUMBERS}(?:,{NUMBERS})*)"
TIME = re.compile(rf"{PART}:{PART}(?::{PART})?")
SHORTHANDS = {"minutely", "hourly", "daily", "weekly", "monthly"}


def test_every_timer_time_is_one_calendar_time() -> None:
    timers = sorted(DEPLOY.glob("*.timer"))
    assert timers
    for timer in timers:
        for line in timer.read_text(encoding="utf-8").splitlines():
            if not line.startswith("OnCalendar="):
                continue
            value = line.removeprefix("OnCalendar=")
            if value in SHORTHANDS:
                continue
            times = [part for part in value.split() if ":" in part]
            assert len(times) == 1 and TIME.fullmatch(times[0]), f"{timer.name}: {value}"


def test_the_broken_evening_spec_is_caught() -> None:
    assert not TIME.fullmatch("14:30,15:00:00")
    assert TIME.fullmatch("02..14:00,30:00")
