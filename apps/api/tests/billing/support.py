"""Synthetic settings shared by billing tests."""

from cryptography.fernet import Fernet
from finboy.core.config import Settings

KEY = "rzp_test_demo"
SECRET = "test-api-secret"
WEBHOOK = "test-webhook-secret"
PLAN = "plan_monthly99"
ACCOUNT = "acc_finboy"
ENCRYPTION_KEY = Fernet.generate_key().decode()

GATEWAY = {
    "razorpay_key_id": KEY,
    "razorpay_key_secret": SECRET,
    "razorpay_plan_id": PLAN,
    "razorpay_account_id": ACCOUNT,
    "razorpay_webhook_secret": WEBHOOK,
}


def billing_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "database_url": "postgresql+psycopg://test:test@127.0.0.1:1/finboy_test",
        "cors_origins": ["http://127.0.0.1:3071"],
        "environment": "test",
        "web_app_url": "http://127.0.0.1:3071",
        "token_encryption_key": ENCRYPTION_KEY,
        "billing_enabled": True,
        "billing_checkout_enabled": True,
        "billing_owner_included": False,
        **GATEWAY,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]
