"""Stop provider collection before exposing cancellation, suspension or erasure."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from finboy.core.config import Settings
from finboy.core.errors import AccessError
from finboy.db.models.billing import Subscription
from finboy.db.models.core import User
from finboy.services.billing import checkout, razorpay


def turn_off(session: Session, settings: Settings, user_id: UUID) -> None:
    revoke_before_erasure(session, settings, user_id)
    session.commit()


def revoke_before_erasure(session: Session, settings: Settings, user_id: UUID) -> None:
    """Keep the household lock through the caller's cancellation or erasure transaction."""
    session.get(User, user_id, with_for_update=True)
    enrollment = checkout.open_enrollment(session, user_id)
    if enrollment is None:
        plan = session.get(Subscription, user_id)
        if plan and plan.renewal == "autopay":
            raise AccessError("billing_unavailable")
        return
    now = datetime.now(UTC)
    try:
        with razorpay.Client(settings) as client:
            snapshot = client.subscription(enrollment.subscription_id)
            if snapshot.status not in razorpay.TERMINAL:
                snapshot = client.cancel(enrollment.subscription_id)
            if snapshot.status not in razorpay.TERMINAL:
                raise razorpay.Unavailable
            checkout.reconcile(
                session, client, enrollment, now, cancelled=snapshot, settings=settings
            )
    except razorpay.Unavailable:
        session.rollback()
        raise AccessError("billing_unavailable") from None
