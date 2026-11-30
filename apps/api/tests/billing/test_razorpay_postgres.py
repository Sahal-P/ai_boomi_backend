from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from finboy.core.errors import AccessError
from finboy.db.models.billing import BillingPayment, RazorpayEnrollment, RazorpayEvent, Subscription
from finboy.services.billing import checkout, mandates, razorpay, renewals
from sqlalchemy import func, select

from .database import household
from .support import PLAN

pytestmark = pytest.mark.integration


class Gateway:
    status = "created"
    invoice_rows = ()
    created = 0
    unavailable = False

    def __init__(self, _settings):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def require_plan(self, plan, amount):
        assert plan == PLAN and amount == 9900

    def create(self, _plan, start, expires):
        assert start is None or expires <= start
        Gateway.created += 1
        return self.subscription("sub_test")

    def subscription(self, sub_id):
        if self.unavailable:
            raise razorpay.Unavailable
        return razorpay.SubscriptionState(id=sub_id, status=self.status, plan_id=PLAN, quantity=1)

    def invoices(self, _id):
        return self.invoice_rows

    def payment(self, payment_id):
        inv = next(row for row in self.invoice_rows if row.payment_id == payment_id)
        return razorpay.Payment(
            id=payment_id,
            invoice_id=inv.id,
            status="captured",
            amount=inv.amount,
            currency=inv.currency,
            method="upi",
        )

    def cancel(self, sub_id):
        Gateway.status = "cancelled"
        return self.subscription(sub_id)


@pytest.fixture(autouse=True)
def gateway(monkeypatch):
    Gateway.status = "created"
    Gateway.invoice_rows = ()
    Gateway.created = 0
    Gateway.unavailable = False
    monkeypatch.setattr(razorpay, "Client", Gateway)


def test_async_trial_activation_renewal_and_cancellation(world):
    settings, factory = world
    user_id = household(factory, joined_days_ago=10)

    def create(via):
        with factory() as session:
            return checkout.start(session, settings, user_id, via=via).id

    with ThreadPoolExecutor(max_workers=2) as pool:
        web, link = list(pool.map(create, ["web", "link"]))
    assert web == link and Gateway.created == 1

    with factory() as session:
        enrollment = session.get(RazorpayEnrollment, web)
        assert enrollment and enrollment.first_charge_at > datetime.now(UTC)
        Gateway.status = "authenticated"
        assert not checkout.queue_event(session, "other", "sub_other", PLAN)
        assert not checkout.queue_event(
            session, "bad_plan", enrollment.subscription_id, "plan_other"
        )
        assert checkout.queue_event(session, "evt1", enrollment.subscription_id, PLAN)
        assert checkout.queue_event(session, "evt1", enrollment.subscription_id, PLAN)
        assert session.scalar(select(func.count()).select_from(RazorpayEvent)) == 1
        with Gateway(settings) as provider:
            assert renewals.run(session, settings, provider)["failed"] == 0
        plan = session.get(Subscription, user_id)
        assert plan and plan.renewal == "autopay" and plan.paid_through is None
        with pytest.raises(AccessError):
            renewals.grant(session, user_id, 2)
        session.rollback()
        Gateway.status = "active"
        start = enrollment.first_charge_at
        end = start + timedelta(days=30)
        Gateway.invoice_rows = (
            razorpay.Invoice(
                id="inv_first",
                status="paid",
                payment_id="pay_first",
                currency="INR",
                amount=9900,
                amount_paid=9900,
                billing_start=int(start.timestamp()),
                billing_end=int(end.timestamp()),
            ),
        )
        for event in ("evt2", "evt3"):
            checkout.queue_event(session, event, enrollment.subscription_id, PLAN)
            with Gateway(settings) as provider:
                renewals.run(session, settings, provider)
        session.expire_all()
        assert session.get(Subscription, user_id).paid_through == end
        assert (
            session.scalar(
                select(func.count())
                .select_from(BillingPayment)
                .where(BillingPayment.user_id == user_id)
            )
            == 1
        )
        mandates.turn_off(session, settings, user_id)
        assert session.get(Subscription, user_id).renewal == "off"
        assert session.get(Subscription, user_id).paid_through == end


def test_amount_mismatch_and_cancellation_outage(world):
    settings, factory = world
    user_id = household(factory, joined_days_ago=40)
    with factory() as session:
        enrollment = checkout.start(session, settings, user_id, via="web")
        Gateway.status = "active"
        now = datetime.now(UTC)
        Gateway.invoice_rows = (
            razorpay.Invoice(
                id="inv_wrong",
                status="paid",
                payment_id="pay_wrong",
                currency="INR",
                amount=100,
                amount_paid=100,
                billing_start=int(now.timestamp()),
                billing_end=int((now + timedelta(days=30)).timestamp()),
            ),
        )
        checkout.queue_event(session, "evt_wrong", enrollment.subscription_id, PLAN)
        assert renewals.run(session, settings, Gateway(settings))["failed"] == 1
        assert session.get(Subscription, user_id) is None
        Gateway.unavailable = True
        with pytest.raises(AccessError):
            mandates.revoke_before_erasure(session, settings, user_id)
        assert session.get(RazorpayEnrollment, enrollment.id) is not None


def test_retry_uses_fixed_grace_and_keeps_paid_coverage(world):
    settings, factory = world
    user_id = household(factory, joined_days_ago=40)
    with factory() as session:
        enrollment = checkout.start(session, settings, user_id, via="web")
        now = datetime.now(UTC)
        cutoff = now - timedelta(hours=1)
        session.add(Subscription(user_id=user_id, paid_through=cutoff))
        session.commit()
        Gateway.status = "pending"
        provider = Gateway(settings)
        checkout.reconcile(session, provider, enrollment, now, settings=settings)
        session.commit()
        assert session.get(Subscription, user_id).grace_until == cutoff + timedelta(days=3)
        Gateway.status = "halted"
        checkout.reconcile(
            session, provider, enrollment, now + timedelta(hours=4), settings=settings
        )
        session.commit()
        assert session.get(Subscription, user_id).grace_until == cutoff + timedelta(days=3)
        assert session.get(Subscription, user_id).paid_through == cutoff
        mandates.turn_off(session, settings, user_id)
        assert session.get(Subscription, user_id).grace_until is None
        assert session.get(Subscription, user_id).paid_through == cutoff
