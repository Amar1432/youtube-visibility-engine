import asyncio
import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

from httpx import ASGITransport, AsyncClient, MockTransport, Response
from sqlalchemy import select, update

from app.config import get_settings
from app.db import async_session_factory
from app.main import app
from app.models import TelegramBinding
from app.security import token_digest
from app.services.oauth import decrypt_token
from app.services.telegram import TelegramError, telegram_api
from tests.test_shared_websub import setup_workspaces
from tests.test_workspace_api import sign_in

PATH = "/api/settings/telegram"
FIRST_TOKEN = "501:synthetic-test-token-for-first-bot"
SECOND_TOKEN = "502:synthetic-test-token-for-second-bot"
ROTATED_TOKEN = "501:synthetic-rotated-token-for-first-bot"


class FakeTelegram:
    def __init__(self, monkeypatch):
        self.webhooks = {}
        self.fail = set()
        self.request = AsyncMock(side_effect=self.respond)
        monkeypatch.setattr("app.routes.workspace_telegram.telegram_api", self.request)
        monkeypatch.setattr(get_settings(), "public_base_url", "https://app.example.test")
        monkeypatch.setattr(get_settings(), "cookie_secure", False)

    async def respond(self, token, method, payload=None):
        bot_id = int(token.partition(":")[0])
        if method in self.fail:
            raise TelegramError("synthetic failure")
        if method == "getMe":
            return {"id": bot_id, "is_bot": True, "username": f"test_bot_{bot_id}"}
        if method == "getWebhookInfo":
            return {"url": self.webhooks.get(bot_id, {}).get("url", "")}
        if method == "setWebhook":
            self.webhooks[bot_id] = payload
            return True
        if method == "deleteWebhook":
            self.webhooks.pop(bot_id, None)
            return True
        assert method == "sendMessage"
        return {"message_id": 42}

    def webhook(self, bot_id):
        webhook = self.webhooks[bot_id]
        return urlsplit(webhook["url"]).path, {
            "X-Telegram-Bot-Api-Secret-Token": webhook["secret_token"]
        }


async def connect(api, headers, token):
    return await api.put(PATH, headers=headers, json={"token": token})


async def pairing(api, headers):
    response = await api.post(f"{PATH}/pairing", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["command"]


async def deliver(api, webhook, command, *, chat_id=900, chat_type="private", sender_id=None):
    url, headers = webhook
    return await api.post(
        url,
        headers=headers,
        json={
            "update_id": 15,
            "message": {
                "chat": {"id": chat_id, "type": chat_type},
                "from": {
                    "id": chat_id if sender_id is None else sender_id,
                    "is_bot": False,
                    "username": "test_owner",
                },
                "text": command,
            },
        },
    )


async def approve_chat(api, headers, chat_id):
    state = (await api.get(PATH)).json()
    assert state["status"] == "verify_chat"
    assert state["chat_id"] == str(chat_id)
    confirmed = await api.post(
        f"{PATH}/pairing/confirm",
        headers=headers,
        json={
            "pairing_id": state["pairing_id"],
        },
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "connected"
    return confirmed.json()


async def test_two_workspaces_pair_private_chats_and_choose_separate_preferences(
    client, monkeypatch
):
    telegram = FakeTelegram(monkeypatch)
    await setup_workspaces()
    headers = await sign_in(client, username="legacy")
    assert (await connect(client, {}, FIRST_TOKEN)).status_code == 403
    result = await connect(client, headers, FIRST_TOKEN)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "unpaired"
    assert FIRST_TOKEN not in result.text
    first_hook = telegram.webhook(501)
    first_pair = await pairing(client, headers)
    assert first_pair not in (await client.get(PATH)).text

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        other_headers = await sign_in(other, email="new@example.test")
        assert (await connect(other, other_headers, FIRST_TOKEN)).status_code == 409
        assert (await connect(other, other_headers, SECOND_TOKEN)).status_code == 200
        second_hook = telegram.webhook(502)
        second_pair = await pairing(other, other_headers)
        wrong_secret = (first_hook[0], second_hook[1])
        assert (await deliver(client, wrong_secret, first_pair)).status_code == 403
        for hook, phrase, chat_type, sender in (
            (first_hook, second_pair, "private", 900),
            (first_hook, first_pair, "group", 900),
            (first_hook, first_pair, "private", 999),
        ):
            assert (
                await deliver(client, hook, phrase, chat_type=chat_type, sender_id=sender)
            ).status_code == 204
        assert (await client.get(PATH)).json()["status"] == "pairing"
        assert (await client.post(f"{PATH}/test", headers=headers)).status_code == 409
        assert (await deliver(client, first_hook, first_pair)).status_code == 204
        assert (await deliver(client, first_hook, first_pair, chat_id=903)).status_code == 204
        assert (await client.post(f"{PATH}/test", headers=headers)).status_code == 409
        await approve_chat(client, headers, 900)
        assert (await deliver(other, second_hook, second_pair, chat_id=902)).status_code == 204
        await approve_chat(other, other_headers, 902)
        preferences = await client.patch(
            PATH, headers=headers, json={"draft_alerts": False, "reply_alerts": True}
        )
        assert preferences.json()["draft_alerts"] is False
        assert (await other.get(PATH)).json()["draft_alerts"] is True
        for api, owner_headers in ((client, headers), (other, other_headers)):
            assert (await api.post(f"{PATH}/test", headers=owner_headers)).json()[
                "last_error"
            ] is None
        deliveries = [
            call.args for call in telegram.request.await_args_list if call.args[1] == "sendMessage"
        ]
        assert [(token, payload["chat_id"]) for token, _, payload in deliveries] == [
            (FIRST_TOKEN, 900),
            (SECOND_TOKEN, 902),
        ]
        assert (await client.post(f"{PATH}/test", headers=headers)).status_code == 429

    async with async_session_factory() as db:
        binding = await db.scalar(select(TelegramBinding).where(TelegramBinding.bot_id == 501))
        assert binding.encrypted_token != FIRST_TOKEN
        assert decrypt_token(binding.encrypted_token) == FIRST_TOKEN
        assert binding.pairing_code_digest is None
        assert binding.webhook_secret_digest == token_digest(next(iter(first_hook[1].values())))


async def test_expiry_token_rotation_and_failed_webhook_removal(client, monkeypatch):
    telegram = FakeTelegram(monkeypatch)
    await setup_workspaces()
    headers = await sign_in(client, username="legacy")
    assert (await connect(client, headers, FIRST_TOKEN)).status_code == 200
    initial_hook = telegram.webhook(501)
    expired = await pairing(client, headers)
    async with async_session_factory.begin() as db:
        await db.execute(
            update(TelegramBinding).values(
                pairing_expires_at=datetime.now(UTC) - timedelta(seconds=1)
            )
        )
    assert (await deliver(client, initial_hook, expired)).status_code == 204
    assert (await client.get(PATH)).json()["status"] == "unpaired"

    initial = await pairing(client, headers)
    await deliver(client, initial_hook, initial)
    stale = (await client.get(PATH)).json()["pairing_id"]
    replacement = await pairing(client, headers)
    await deliver(client, initial_hook, replacement, chat_id=904)
    assert (
        await client.post(f"{PATH}/pairing/confirm", headers=headers, json={"pairing_id": stale})
    ).status_code == 409
    await approve_chat(client, headers, 904)
    telegram.fail.add("sendMessage")
    state = (await client.post(f"{PATH}/test", headers=headers)).json()
    assert state["status"] == "connected" and "confirm delivery" in state["last_error"]

    telegram.fail.add("setWebhook")
    assert (await connect(client, headers, ROTATED_TOKEN)).status_code == 502
    assert (await client.get(PATH)).json()["status"] == "connected"
    telegram.fail.remove("setWebhook")
    assert (await connect(client, headers, ROTATED_TOKEN)).json()["status"] == "unpaired"
    assert (await deliver(client, initial_hook, replacement)).status_code == 403
    assert (await client.post(f"{PATH}/test", headers=headers)).status_code == 409
    rotated_hook = telegram.webhook(501)
    fresh = await pairing(client, headers)
    await deliver(client, rotated_hook, fresh)
    await approve_chat(client, headers, 900)

    telegram.fail.add("deleteWebhook")
    response = await client.delete(PATH, headers=headers)
    assert "did not confirm webhook removal" in response.json()["last_error"]
    assert (await client.get(PATH)).json()["status"] == "disconnected"
    assert (await deliver(client, rotated_hook, fresh)).status_code == 403


async def test_concurrent_setup_has_one_bot_owner_and_preserves_external_webhook(
    client, monkeypatch
):
    telegram = FakeTelegram(monkeypatch)
    await setup_workspaces()
    headers = await sign_in(client, username="legacy")
    telegram.webhooks[502] = {"url": "https://other.example.test/my-callback"}
    assert (await connect(client, headers, SECOND_TOKEN)).status_code == 409
    assert telegram.webhooks[502]["url"] == "https://other.example.test/my-callback"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        other_headers = await sign_in(other, email="new@example.test")
        statuses = await asyncio.gather(
            connect(client, headers, FIRST_TOKEN), connect(other, other_headers, FIRST_TOKEN)
        )
        assert sorted(response.status_code for response in statuses) == [200, 409]
    setups = [call for call in telegram.request.await_args_list if call.args[1] == "setWebhook"]
    assert len(setups) == 1


async def test_bot_token_is_excluded_from_httpx_logs_and_validation_errors(client, caplog):
    with caplog.at_level(logging.INFO, logger="httpx"):
        async with AsyncClient(
            transport=MockTransport(lambda _: Response(200, json={"ok": True, "result": True}))
        ) as provider:
            assert await telegram_api(FIRST_TOKEN, "deleteWebhook", client=provider)
    assert FIRST_TOKEN not in caplog.text
    await setup_workspaces()
    headers = await sign_in(client, username="legacy")
    malformed = await client.put(PATH, headers=headers, json={"token": {"unexpected": FIRST_TOKEN}})
    assert malformed.status_code == 422 and FIRST_TOKEN not in malformed.text
