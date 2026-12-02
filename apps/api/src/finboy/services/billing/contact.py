"""Read encrypted legacy billing contacts for the audited admin view."""

import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from finboy.core.config import Settings
from finboy.core.errors import AccessError
from finboy.db.models.billing import BillingProfile
from finboy.db.models.whatsapp import WhatsAppBinding
from finboy.services.mail.security import MailError, decrypt


@dataclass(frozen=True)
class Contact:
    email: str | None
    phone: str | None
    phone_from_whatsapp: bool = False

    @property
    def masked_email(self) -> str | None:
        if self.email is None:
            return None
        local, _, domain = self.email.partition("@")
        return f"{local[:1]}•••@{domain}"

    @property
    def masked_phone(self) -> str | None:
        return None if self.phone is None else "•••• " + self.phone[-4:]


def clean_phone(text: str) -> str | None:
    """An Indian mobile as 10 digits; other countries' numbers keep their country code."""
    digits = re.sub(r"[\s()+-]", "", text.strip())
    if not digits.isdigit():
        return None
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        return digits if digits[0] in "6789" else None
    return digits if 11 <= len(digits) <= 15 and not digits.startswith(("0", "91")) else None


def _key(settings: Settings) -> str:
    if settings.token_encryption_key is None:
        raise AccessError("billing_unavailable")
    return settings.token_encryption_key.get_secret_value()


def _open(key: str, value: bytes | None) -> str | None:
    if value is None:
        return None
    try:
        return decrypt(key, value)
    except MailError:
        return None


def stored(session: Session, settings: Settings, user_id: UUID) -> Contact:
    """Read a saved contact, falling back to the linked WhatsApp number."""
    if settings.token_encryption_key is None:
        return Contact(None, None)
    key = _key(settings)
    profile = session.get(BillingProfile, user_id)
    email = _open(key, profile.encrypted_email) if profile else None
    phone = _open(key, profile.encrypted_phone) if profile else None
    if phone is not None:
        return Contact(email, phone)
    sender = session.scalar(
        select(WhatsAppBinding.encrypted_sender)
        .where(WhatsAppBinding.user_id == user_id, WhatsAppBinding.encrypted_sender.is_not(None))
        .limit(1)
    )
    phone = clean_phone(_open(key, sender) or "") if sender is not None else None
    return Contact(email, phone, phone_from_whatsapp=phone is not None)


def linked_whatsapp_number(session: Session, settings: Settings, user_id: UUID) -> str | None:
    """Return an E.164 contact only for an enabled, confirmed WhatsApp binding."""
    if settings.token_encryption_key is None:
        return None
    encrypted = session.scalar(
        select(WhatsAppBinding.encrypted_sender)
        .where(
            WhatsAppBinding.user_id == user_id,
            WhatsAppBinding.enabled.is_(True),
            WhatsAppBinding.consented_at.is_not(None),
            WhatsAppBinding.encrypted_sender.is_not(None),
        )
        .order_by(WhatsAppBinding.last_inbound_at.desc().nulls_last(), WhatsAppBinding.id)
        .limit(1)
    )
    digits = _open(_key(settings), encrypted)
    return "+" + digits if digits and re.fullmatch(r"[1-9][0-9]{6,14}", digits) else None
