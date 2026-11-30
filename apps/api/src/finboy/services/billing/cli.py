"""Operator CLI for FinBoy Premium. Prints IDs, dates and counts only, never contact details.

python -m finboy.services.billing.cli run
python -m finboy.services.billing.cli status <household-uuid>
python -m finboy.services.billing.cli grant <household-uuid> --days 30
python -m finboy.services.billing.cli check-provider
python -m finboy.services.billing.cli link <household-uuid> --language hi

Locally, prefix each with `uv run --package finboy-api`.
"""

import argparse
import json
import sys
from collections import Counter
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from finboy.core.clock import IST
from finboy.core.config import Settings
from finboy.db.models.billing import BillingPayment
from finboy.db.models.core import User
from finboy.db.session import build_engine
from finboy.services.accounts import households
from finboy.services.billing import links, plans, razorpay, renewals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="finboy-billing",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="reconcile Razorpay subscriptions (the timer)")
    status = commands.add_parser("status", help="one household's plan and payment counts")
    status.add_argument("household", type=UUID)
    grant = commands.add_parser("grant", help="add days of Premium without a payment (support)")
    grant.add_argument("household", type=UUID)
    grant.add_argument("--days", type=int, choices=range(1, 367), required=True, metavar="1-366")
    commands.add_parser("check-provider", help="verify the configured monthly plan")
    pay = commands.add_parser("link", help="print a household's 7-day pay link, to send privately")
    pay.add_argument("household", type=UUID)
    pay.add_argument("--language", choices=["en", "hi", "ml"], default="en")
    args = parser.parse_args(argv)

    settings = Settings()
    if args.command in {"run", "check-provider"} and not settings.razorpay_configured:
        return 2
    if args.command not in {"run", "check-provider"} and not settings.billing_enabled:
        print("Billing is off (BILLING_ENABLED=false); nothing to do.")
        return 0
    engine = build_engine(settings)
    factory = sessionmaker(engine, expire_on_commit=False)
    try:
        with factory() as session:
            if args.command == "run":
                with razorpay.Client(settings) as client:
                    summary = renewals.run(session, settings, client)
                print(json.dumps(summary))
                return int(summary["failed"] > 0)
            elif args.command == "status":
                plan = plans.plan_for(session, settings, args.household)
                counts = Counter(
                    session.scalars(
                        select(BillingPayment.status).where(
                            BillingPayment.user_id == args.household
                        )
                    )
                )
                print(
                    json.dumps(
                        {
                            "state": plan.state,
                            "trial_ends": _day(plan.trial_ends_at),
                            "paid_through": _day(plan.paid_through),
                            "renewal": plan.renewal,
                            "next_charge_on": str(plan.next_charge_on or "") or None,
                            "payments": dict(counts),
                        }
                    )
                )
            elif args.command == "grant":
                until = renewals.grant(session, args.household, args.days)
                print(f"Premium until {until.astimezone(IST):%d %b %Y %H:%M} IST")
            elif args.command == "link":
                user = session.get(User, args.household)
                if user is None or not households.active(user) or user.pilot:
                    print("No such self-serve household.", file=sys.stderr)
                    return 2
                print(links.link(settings, user.id, user.session_epoch, args.language))
            else:
                try:
                    with razorpay.Client(settings) as client:
                        client.require_plan(settings.razorpay_plan_id or "", plans.PRICE_MINOR)
                except razorpay.Unavailable:
                    print("Configured Razorpay plan could not be verified.", file=sys.stderr)
                    return 2
                print("Razorpay monthly INR plan verified.")
    finally:
        engine.dispose()
    return 0


def _day(value: object) -> str | None:
    return None if value is None else f"{value.astimezone(IST):%Y-%m-%d}"  # type: ignore[attr-defined]


if __name__ == "__main__":
    raise SystemExit(main())
