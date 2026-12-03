"""FinBoy Premium on WhatsApp through real PostgreSQL and the real processor.

docs/subscription-round/contract.md. Meta is a recording fake; no message reaches a phone, and no
audio or photo is downloaded on the Free plan. Synthetic numbers only.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from finboy.db.models.billing import (
    BillingPayment,
    BillingProfile,
    RazorpayEnrollment,
    Subscription,
)
from finboy.db.models.core import User
from finboy.db.models.ledger import Transaction
from finboy.db.models.whatsapp import WhatsAppReceipt
from finboy.main import create_app
from finboy.services.billing import checkout, cli, links, plans, razorpay
from finboy.services.whatsapp import english, hindi, malayalam
from finboy.services.whatsapp.events import InboundQuestion
from sqlalchemy import delete, func, select

from .support import FIRST, SECOND, Phone, sign_in_with_whatsapp

pytestmark = pytest.mark.integration


def billing(settings):
    return settings.model_copy(
        update={
            "billing_enabled": True,
            "billing_launch_date": None,
            "web_app_url": "http://127.0.0.1:3071",
            "cors_origins": [*settings.cors_origins, "http://127.0.0.1:3071"],
        }
    )


def joined(pg, settings, config, number: str, *, days_ago: int) -> Phone:
    """A household that signed up on WhatsApp `days_ago` days ago."""
    phone = Phone(pg, settings, config, number)
    phone.say("Hi FinBoy")
    with pg() as session:
        user = session.get(User, phone.household())
        user.consented_at = datetime.now(UTC) - timedelta(days=days_ago)
        session.commit()
    return phone


def media(phone: Phone, kind: str) -> list[dict]:
    return phone.send(
        InboundQuestion(
            "wamid." + uuid4().hex,
            phone.number,
            datetime.now(UTC),
            kind,
            media_id="1234567890",
            mime_type={"audio": "audio/ogg", "image": "image/jpeg", "document": "application/pdf"}[
                kind
            ],
        )
    )


@pytest.fixture
def cleanup(world):
    yield world
    _settings, pg, _config = world
    with pg() as session:
        for number in (FIRST, SECOND):
            user_id = Phone(pg, _settings, _config, number).household()
            if user_id is not None:
                session.execute(delete(BillingPayment).where(BillingPayment.user_id == user_id))
                session.execute(
                    delete(RazorpayEnrollment).where(RazorpayEnrollment.user_id == user_id)
                )
                session.execute(delete(BillingProfile).where(BillingProfile.user_id == user_id))
                session.execute(delete(Subscription).where(Subscription.user_id == user_id))
        session.commit()


def test_the_free_plan_explains_premium_instead_of_a_dead_end(cleanup) -> None:
    settings, pg, config = cleanup
    settings = billing(settings)
    phone = joined(pg, settings, config, FIRST, days_ago=40)
    (voice,) = media(phone, "audio")
    assert voice["text"].startswith(english.PREMIUM_VOICE.split("{link}")[0])
    token = voice["text"].rsplit("/pay#", 1)[1]
    with pg() as session:
        assert links.read(session, settings, token).user_id == phone.household()
        errors = session.scalars(
            select(WhatsAppReceipt.error_code).order_by(WhatsAppReceipt.received_at.desc())
        ).first()
        assert errors == "premium_required"
    (photo,) = media(phone, "image")
    assert photo["text"].startswith(english.PREMIUM_PHOTO.split("{link}")[0])
    (question,) = phone.say("How much did I spend on food?")
    assert question["text"].startswith(english.PREMIUM_ASK.split("{link}")[0])
    # Typed entries and check-ups stay free.
    saved = phone.say("milk 200")
    assert saved and "Premium" not in saved[0]["text"]
    today = phone.say("today")
    assert today and "Premium" not in today[0]["text"]


def test_the_trial_nudge_comes_once_in_the_persons_language(cleanup) -> None:
    settings, pg, config = cleanup
    settings = billing(settings)
    phone = joined(pg, settings, config, SECOND, days_ago=28)
    phone.say("hindi")
    first = phone.say("दूध 200")
    nudges = [reply for reply in first if reply["text"].startswith("⭐")]
    assert len(nudges) == 1
    assert nudges[0]["text"].startswith(hindi.TRIAL_ENDING.split("{days}")[0])
    # Premium features still work in the trial, and the nudge is not repeated.
    second = phone.say("चाय 20")
    assert not [reply for reply in second if reply["text"].startswith("⭐")]
    with pg() as session:
        profile = session.get(BillingProfile, phone.household())
        assert profile is not None and profile.last_nudge == "trial_3d"


def test_nothing_changes_while_billing_is_off(cleanup) -> None:
    settings, pg, config = cleanup
    settings = settings.model_copy(update={"billing_enabled": False})
    phone = joined(pg, settings, config, FIRST, days_ago=400)
    replies = phone.say("How much did I spend on food?")
    assert replies and all("Premium" not in reply["text"] for reply in replies)


def test_premium_command_offers_the_household_checkout(cleanup) -> None:
    settings, pg, config = cleanup
    settings = billing(settings).model_copy(update={"billing_checkout_enabled": True})
    phone = joined(pg, settings, config, FIRST, days_ago=2)
    assert english.AUTOPAY_HINT in phone.say("milk 200")[0]["text"]
    assert english.AUTOPAY_HINT not in phone.say("tea 20")[0]["text"]
    (offer,) = phone.say("Premium")
    title, url = offer["url_button"]
    assert title == "Pay and Continue"
    assert offer["text"] == "FinBoy Premium is ₹99/month."
    with pg() as session:
        assert links.read(session, settings, url.split("#", 1)[1]).user_id == phone.household()


def test_expiry_gate_covers_diary_but_keeps_account_access(cleanup) -> None:
    settings, pg, config = cleanup
    settings = billing(settings).model_copy(update={"billing_checkout_enabled": True})
    phone = joined(pg, settings, config, FIRST, days_ago=2)
    other = joined(pg, settings, config, SECOND, days_ago=45)
    saved = phone.say("milk 200")
    user_id = phone.household()
    settings = settings.model_copy(
        update={
            "whatsapp_trial_gate": "tester",
            "whatsapp_trial_gate_household_id": user_id,
        }
    )
    phone.settings = other.settings = settings
    with pg() as session:
        user = session.get(User, user_id)
        original_consent = user.consented_at
        cli.set_trial_end(session, user_id, restore=False)
        plan = plans.plan_for(session, settings, user_id)
        assert plan.state == "free"
        assert plan.paid_through is None
        assert session.get(User, user_id).consented_at == original_consent

    for replies in (
        phone.say("coffee 35"),
        phone.say("today"),
        phone.tap(saved, "undo"),
        media(phone, "audio"),
        media(phone, "image"),
        media(phone, "document"),
    ):
        (offer,) = replies
        assert offer["text"] == (
            "Your free trial has ended 💛\n\n"
            "Keep tracking your expenses and managing your money, right here on WhatsApp.\n\n"
            "*FinBoy Premium — ₹99/month*"
        )
        label, url = offer["url_button"]
        assert label == "Unlock Premium"
        with pg() as session:
            assert links.read(session, settings, url.split("#", 1)[1]).user_id == user_id
    with pg() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(Transaction)
                .where(Transaction.user_id == user_id, Transaction.status == "confirmed")
            )
            == 1
        )
    assert other.say("tea 40")[0]["text"].startswith("✅ Saved")
    assert phone.say("stop")[0]["text"] == english.STOP_REPLY
    assert phone.say("start") and phone.say("hindi")
    (offer,) = phone.say("दूध 200")
    assert offer["text"].startswith(hindi.AUTOPAY_TRIAL_ENDED)
    assert offer["url_button"][0] == hindi.TRIAL_CHECKOUT_BUTTON
    assert phone.say("ml")
    (offer,) = phone.say("ചായ 20")
    assert offer["text"].startswith(malayalam.AUTOPAY_TRIAL_ENDED)
    assert offer["url_button"][0] == malayalam.TRIAL_CHECKOUT_BUTTON

    with TestClient(create_app(settings)) as browser:
        sign_in_with_whatsapp(browser, phone)
        assert browser.post("/api/v1/auth/whatsapp/complete").status_code == 200
        assert browser.get("/api/v1/auth/session").json()["plan"]["state"] == "free"
        assert browser.get("/api/v1/money/summary").status_code == 200
    with pg() as session:
        cli.set_trial_end(session, user_id, restore=True)
        assert plans.plan_for(session, settings, user_id).state == "trial"


def test_expired_diary_resumes_after_a_captured_invoice(cleanup) -> None:
    settings, pg, config = cleanup
    settings = billing(settings).model_copy(
        update={
            "billing_checkout_enabled": True,
            "whatsapp_trial_gate": "all",
        }
    )
    phone = joined(pg, settings, config, FIRST, days_ago=40)
    user_id = phone.household()
    now = datetime.now(UTC)
    sub_id = "sub_" + uuid4().hex
    inv_id, pay_id = "inv_" + uuid4().hex, "pay_" + uuid4().hex
    with pg() as session:
        enrollment = RazorpayEnrollment(
            user_id=user_id,
            subscription_id=sub_id,
            plan_id="plan_Fake",
            status="authenticated",
            started_via="link",
            expires_at=now + timedelta(hours=2),
        )
        session.add(enrollment)
        session.commit()
        with pytest.raises(ValueError, match="open checkout"):
            cli.set_trial_end(session, user_id, restore=False)

    (pending,) = phone.say("milk 200")
    assert pending["text"].startswith(english.AUTOPAY_TRIAL_ENDED)
    assert english.AUTOPAY_ON in pending["text"] and "url_button" not in pending
    with pg() as session:
        enrollment = checkout.open_enrollment(session, user_id)
        assert enrollment is not None
        invoice = razorpay.Invoice(
            id=inv_id,
            payment_id=pay_id,
            status="paid",
            currency="INR",
            amount=9900,
            amount_paid=9900,
            billing_start=int(now.timestamp()),
            billing_end=int((now + timedelta(days=30)).timestamp()),
        )
        provider = SimpleNamespace(
            payment=lambda _: razorpay.Payment(
                id=pay_id,
                invoice_id=inv_id,
                status="captured",
                currency="INR",
                amount=9900,
                method="upi",
            )
        )
        assert checkout.apply_invoice(session, provider, enrollment, invoice, now)
        session.commit()
    (saved,) = phone.say("milk 200")
    assert saved["text"].startswith("✅ Saved")


def test_checkout_prefill_requires_the_matching_signed_in_household(cleanup, monkeypatch) -> None:
    settings, pg, config = cleanup
    settings = billing(settings).model_copy(
        update={
            "billing_checkout_enabled": True,
            "razorpay_key_id": "rzp_test_checkout",
        }
    )
    phone = joined(pg, settings, config, FIRST, days_ago=2)
    other = joined(pg, settings, config, SECOND, days_ago=2)
    with pg() as session:
        user = session.get(User, phone.household())
        pay_token = links.token(settings, user.id, user.session_epoch, "en")
    checkout_view = {
        "id": uuid4(),
        "subscription_id": "sub_checkout",
        "first_charge_at": None,
    }
    monkeypatch.setattr(checkout, "start", lambda *args, **kwargs: SimpleNamespace(**checkout_view))
    url = "/api/v1/billing/link"
    consent = {"token": pay_token, "provider": "razorpay", "prefill_whatsapp": True}
    with TestClient(create_app(settings)) as anonymous:
        assert (
            anonymous.post(url, json={"token": pay_token}).json()["can_prefill_whatsapp"] is False
        )
        assert anonymous.post(url + "/checkout", json=consent).json()["prefill_contact"] is None
    with TestClient(create_app(settings)) as wrong:
        sign_in_with_whatsapp(wrong, other)
        assert wrong.post("/api/v1/auth/whatsapp/complete").status_code == 200
        assert wrong.post(url + "/checkout", json=consent).json()["prefill_contact"] is None
    with TestClient(create_app(settings)) as matching:
        sign_in_with_whatsapp(matching, phone)
        assert matching.post("/api/v1/auth/whatsapp/complete").status_code == 200
        assert matching.post(url, json={"token": pay_token}).json()["can_prefill_whatsapp"] is True
        declined = {**consent, "prefill_whatsapp": False}
        assert matching.post(url + "/checkout", json=declined).json()["prefill_contact"] is None
        result = matching.post(url + "/checkout", json=consent)
        assert result.json()["prefill_contact"] == "+" + FIRST
        assert "no-store" in result.headers["Cache-Control"]


@pytest.mark.parametrize(
    ("command", "words", "language"),
    [("english", english, "en"), ("hindi", hindi, "hi"), ("ml", malayalam, "ml")],
)
def test_direct_whatsapp_signup_waits_for_trial_setup(cleanup, command, words, language):
    settings, pg, config = cleanup
    settings = billing(settings).model_copy(
        update={"billing_checkout_enabled": True, "whatsapp_trial_setup_required": True}
    )
    phone = Phone(pg, settings, config, FIRST)
    (welcome,) = phone.say("Hi FinBoy")
    assert welcome["url_button"][0] == english.START_TRIAL_BUTTON
    assert phone.say(command)
    for replies in (phone.say("today"), *(media(phone, k) for k in ("audio", "image", "document"))):
        (offer,) = replies
        label, url = offer["url_button"]
        assert label == words.START_TRIAL_BUTTON and len(label) <= 20
        with pg() as session:
            holder = links.read(session, settings, url.split("#", 1)[1])
            assert holder.user_id == phone.household()
            assert holder.language == language
    with TestClient(create_app(settings)) as browser:
        sign_in_with_whatsapp(browser, phone)
        assert browser.post("/api/v1/auth/whatsapp/complete").status_code == 200
        plan = browser.get("/api/v1/auth/session").json()["plan"]
        assert plan["state"] == "free" and plan["awaiting_trial"]
        assert browser.get("/api/v1/money/summary").status_code == 200
    assert phone.say("stop")
    assert phone.say("start")
    with pg() as session:
        now = datetime.now(UTC)
        end = now.replace(microsecond=0) + timedelta(days=30)
        enrollment = RazorpayEnrollment(
            user_id=phone.household(),
            subscription_id="sub_" + uuid4().hex,
            plan_id="plan_Fake",
            status="created",
            started_via="link",
            expires_at=now + timedelta(hours=2),
            first_charge_at=end,
            starts_trial=True,
        )
        session.add(enrollment)
        checkout.apply_snapshot(
            session,
            enrollment,
            razorpay.SubscriptionState(
                id=enrollment.subscription_id,
                plan_id=enrollment.plan_id,
                status="authenticated",
                quantity=1,
                start_at=int(end.timestamp()),
            ),
            now,
        )
        session.commit()
    assert phone.say("english")
    assert phone.say("milk 50")[0]["text"].startswith("✅ Saved")


def test_web_whatsapp_signup_keeps_the_existing_trial(cleanup):
    settings, pg, config = cleanup
    settings = billing(settings).model_copy(
        update={"billing_checkout_enabled": True, "whatsapp_trial_setup_required": True}
    )
    phone = Phone(pg, settings, config, SECOND)
    with TestClient(create_app(settings)) as browser:
        sign_in_with_whatsapp(browser, phone)
        assert browser.post("/api/v1/auth/whatsapp/complete").status_code == 200
    assert phone.say("milk 200")[0]["text"].startswith("✅ Saved")
    with pg() as session:
        user = session.get(User, phone.household())
        assert not user.trial_requires_setup
        assert plans.plan_for(session, settings, user.id).state == "trial"


def test_fresh_handset_rollout_only_changes_the_selected_signup(cleanup):
    settings, pg, config = cleanup
    settings = billing(settings).model_copy(
        update={
            "billing_checkout_enabled": True,
            "whatsapp_trial_setup_required": True,
            "whatsapp_trial_setup_tester_hash": config.digest("sender", FIRST),
        }
    )
    tester = Phone(pg, settings, config, FIRST)
    other = Phone(pg, settings, config, SECOND)
    assert tester.say("Hi FinBoy")[0]["url_button"][0] == english.START_TRIAL_BUTTON
    assert "url_button" not in other.say("Hi FinBoy")[0]
    assert other.say("milk 30")[0]["text"].startswith("✅ Saved")
