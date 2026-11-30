import hashlib
import hmac
import json
import logging
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from finboy.api.v1 import whatsapp as routes
from finboy.core.config import LOCAL_USER_ID, Settings
from finboy.main import create_app
from finboy.services.whatsapp.config import ChannelConfig, ChannelUnavailable, channel_config
from finboy.services.whatsapp.events import InvalidWebhook, parse_events, verify_signature
from httpx import ASGITransport, AsyncClient

from .conftest import payload


def signed(raw: bytes, config: ChannelConfig) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": "sha256="
        + hmac.new(config.app_secret.encode(), raw, hashlib.sha256).hexdigest(),
    }


@pytest.mark.parametrize(
    "text",
    [
        "Food this month?",
        "इस महीने खाने पर कितना खर्च हुआ?",
        "ഈ മാസം ഭക്ഷണത്തിന് എത്ര?",
        "khane pe kitna?",
        "ee masam foodinu ethra poyi?",
    ],
)
def test_language_input_is_passed_without_channel_reasoning(
    config: ChannelConfig, text: str
) -> None:
    raw = json.dumps(payload(text=text)).encode()
    questions, statuses = parse_events(raw, config)
    assert questions[0].text == text
    assert not statuses
    assert text not in repr(questions)
    assert verify_signature(raw, signed(raw, config)["X-Hub-Signature-256"], config)
    assert not verify_signature(raw + b" ", signed(raw, config)["X-Hub-Signature-256"], config)


def test_a_body_that_is_not_whatsapp_is_rejected(config: ChannelConfig) -> None:
    data = payload()
    data.update(object="other")
    with pytest.raises(InvalidWebhook):
        parse_events(json.dumps(data).encode(), config)
    with pytest.raises(InvalidWebhook):
        parse_events(b"{not json", config)


@pytest.mark.parametrize(
    ("mutate", "stage", "outcome"),
    [
        (lambda d: d["entry"][0].update(id="wrong"), "entry", "other_account"),
        (
            lambda d: d["entry"][0]["changes"][0]["value"]["metadata"].update(
                phone_number_id="wrong"
            ),
            "change",
            "other_number",
        ),
        (
            lambda d: d["entry"][0]["changes"][0]["value"]["messages"][0].update(
                timestamp="999999999999"
            ),
            "message",
            "invalid_time",
        ),
    ],
)
def test_events_for_another_account_or_number_or_time_are_skipped(
    config: ChannelConfig, caplog: pytest.LogCaptureFixture, mutate, stage: str, outcome: str
) -> None:
    data = payload()
    mutate(data)
    with caplog.at_level(logging.WARNING, logger="finboy.services.whatsapp.events"):
        questions, statuses = parse_events(json.dumps(data).encode(), config)
    assert questions == [] and statuses == []
    [record] = caplog.records
    assert (record.msg, record.stage, record.outcome) == (
        "whatsapp.webhook_item_skipped",
        stage,
        outcome,
    )


def test_one_unreadable_message_does_not_cost_the_others(
    config: ChannelConfig, caplog: pytest.LogCaptureFixture
) -> None:
    data = payload(text="chaya 20")
    messages = data["entry"][0]["changes"][0]["value"]["messages"]
    long_text = "x" * 2001
    messages.append({**messages[0], "id": "wamid.long", "text": {"body": long_text}})
    messages.append({**messages[0], "id": "wamid.odd", "from": "a.username"})
    with caplog.at_level(logging.WARNING, logger="finboy.services.whatsapp.events"):
        questions, _ = parse_events(json.dumps(data).encode(), config)
    assert [question.text for question in questions] == ["chaya 20"]
    skipped = [(record.stage, record.field, record.error_type) for record in caplog.records]
    assert skipped == [
        ("message", "text.body", "string_too_long"),
        ("message", "from", "string_pattern_mismatch"),
    ]
    # Logs carry where a message failed, never what it said or who sent it.
    logged = " ".join(str(record.__dict__) for record in caplog.records)
    assert long_text not in logged and "a.username" not in logged


def test_a_status_for_an_unusual_recipient_is_skipped(
    config: ChannelConfig, caplog: pytest.LogCaptureFixture
) -> None:
    data = payload()
    value = data["entry"][0]["changes"][0]["value"]
    value["messages"] = []
    value["statuses"] = [
        {"id": "wamid.a", "status": "read", "recipient_id": "919000000001"},
        {"id": "wamid.b", "status": "delivered", "recipient_id": "a.username"},
        {"id": "wamid.c", "status": "played", "recipient_id": "919000000001"},
    ]
    with caplog.at_level(logging.WARNING, logger="finboy.services.whatsapp.events"):
        _, statuses = parse_events(json.dumps(data).encode(), config)
    assert [status.id for status in statuses] == ["wamid.a"]
    [record] = caplog.records
    assert (record.stage, record.field) == ("status", "recipient_id")


def test_image_messages_use_only_media_id_and_mime(config: ChannelConfig) -> None:
    questions, _ = parse_events(json.dumps(payload(kind="image")).encode(), config)
    assert len(questions) == 1
    image = questions[0]
    assert (image.kind, image.media_id, image.mime_type) == ("image", "5678", "image/jpeg")
    # The caption is never treated as a question, command or instruction.
    assert image.text == "" and image.command is None
    assert "ignore" not in repr(image) and "evil.test" not in repr(image)


@pytest.mark.parametrize("image", [{"id": "not-digits", "mime_type": "image/png"}, {"id": "1"}])
def test_malformed_image_messages_are_skipped(config: ChannelConfig, image: dict) -> None:
    data = payload(kind="image")
    data["entry"][0]["changes"][0]["value"]["messages"][0]["image"] = image
    questions, _ = parse_events(json.dumps(data).encode(), config)
    assert questions == []


def test_status_only_and_unsupported_events(config: ChannelConfig) -> None:
    data = payload()
    value = data["entry"][0]["changes"][0]["value"]
    value["messages"] = [
        {"type": kind, kind: {"id": "private"}} for kind in ("sticker", "video", "document")
    ]
    value["statuses"] = [
        {"id": "wamid.synthetic", "status": "delivered", "recipient_id": "919000000001"}
    ]
    questions, statuses = parse_events(json.dumps(data).encode(), config)
    assert not questions and statuses[0].status == "delivered"


def test_pilot_households_are_configurable_but_bounded(wa_settings: Settings) -> None:
    from pydantic import SecretStr

    pilots = {f"9190000001{index:02}": str(uuid4()) for index in range(10)}
    allowlist = {"919000000001": str(LOCAL_USER_ID), **pilots}
    settings = Settings(
        **{
            **wa_settings.model_dump(),
            "whatsapp_sender_allowlist_json": SecretStr(json.dumps(allowlist)),
        },
        _env_file=None,
    )
    config = channel_config(settings)
    assert len(config.allowlist) == 11
    assert {str(user) for user in config.allowlist.values()} - {str(LOCAL_USER_ID)} == set(
        pilots.values()
    )


@pytest.mark.parametrize(
    "override",
    [
        {"whatsapp_enabled": False},
        {"whatsapp_app_id": "another-app"},
        {"whatsapp_sender_allowlist_json": "{}"},
        {
            # docs/pilot/contract.md: at most 10 pilot households besides the owner.
            "whatsapp_sender_allowlist_json": json.dumps(
                {f"9190000001{index:02}": str(uuid4()) for index in range(11)}
            )
        },
        {"whatsapp_graph_api_version": "../../attack"},
        {"whatsapp_access_token": None},
    ],
)
def test_configuration_fails_closed(wa_settings: Settings, override: dict) -> None:
    from pydantic import SecretStr

    if isinstance(override.get("whatsapp_sender_allowlist_json"), str):
        override["whatsapp_sender_allowlist_json"] = SecretStr(
            override["whatsapp_sender_allowlist_json"]
        )
    with pytest.raises(ChannelUnavailable):
        channel_config(wa_settings.model_copy(update=override))


@pytest.mark.anyio
async def test_challenge_and_fixed_failures(wa_settings: Settings) -> None:
    app = create_app(wa_settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        params = {
            "hub.mode": "subscribe",
            "hub.verify_token": "synthetic-verify",
            "hub.challenge": "12345",
        }
        good = await client.get("/api/v1/whatsapp/webhook", params=params)
        assert good.status_code == 200 and good.text == "12345"
        for change in [
            {"hub.mode": "invalid"},
            {"hub.verify_token": "wrong"},
            {"hub.challenge": "x" * 129},
        ]:
            bad = await client.get("/api/v1/whatsapp/webhook", params={**params, **change})
            assert bad.status_code == 403
            assert "synthetic-verify" not in bad.text
        duplicate = await client.get(
            "/api/v1/whatsapp/webhook", params=[*params.items(), ("hub.challenge", "123")]
        )
        assert duplicate.status_code == 403


@pytest.mark.anyio
async def test_signature_before_parse_and_body_limits(
    wa_settings: Settings, config: ChannelConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    parse = MagicMock(side_effect=AssertionError("must not parse"))
    monkeypatch.setattr(routes, "parse_events", parse)
    app = create_app(wa_settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        invalid = await client.post(
            "/api/v1/whatsapp/webhook", content=b"not-json", headers=signed(b"other", config)
        )
        assert invalid.status_code == 403
        too_big = await client.post(
            "/api/v1/whatsapp/webhook",
            content=b"x" * (config.max_body + 1),
            headers=signed(b"x", config),
        )
        assert too_big.status_code == 413
        mime = await client.post(
            "/api/v1/whatsapp/webhook", content=b"x", headers={"content-type": "text/plain"}
        )
        assert mime.status_code == 415
        assert not parse.called


@pytest.mark.anyio
async def test_durable_admission_failure_returns_retryable_fixed_error(
    wa_settings: Settings, config: ChannelConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = MagicMock()
    monkeypatch.setattr(routes, "sessionmaker", factory)
    monkeypatch.setattr(
        routes, "admit", MagicMock(side_effect=RuntimeError("private question and credential"))
    )
    process = MagicMock()
    monkeypatch.setattr(routes, "process_question", process)
    app = create_app(wa_settings)
    raw = json.dumps(payload()).encode()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/whatsapp/webhook", content=raw, headers=signed(raw, config)
        )
    assert response.status_code == 503 and "private" not in response.text
    assert not process.called


@pytest.mark.anyio
async def test_a_call_with_one_unreadable_message_is_accepted_for_the_rest(
    wa_settings: Settings, config: ChannelConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Meta resends rejected calls, so one odd item must not turn a whole call into a 400."""
    monkeypatch.setattr(routes, "sessionmaker", MagicMock())
    admitted: list[list[str]] = []

    def admit(_session, _config, questions, _statuses, **_kwargs) -> list:
        admitted.append([question.text for question in questions])
        return []

    monkeypatch.setattr(routes, "admit", admit)
    data = payload(text="chaya 20")
    messages = data["entry"][0]["changes"][0]["value"]["messages"]
    messages.append({**messages[0], "id": "wamid.long", "text": {"body": "x" * 2001}})
    raw = json.dumps(data).encode()
    app = create_app(wa_settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/whatsapp/webhook", content=raw, headers=signed(raw, config)
        )
    assert response.status_code == 200 and admitted == [["chaya 20"]]
