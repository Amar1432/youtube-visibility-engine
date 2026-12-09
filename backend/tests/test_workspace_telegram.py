import asyncio
import logging
from datetime import UTC, datetime, timedelta
from itertools import count
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

from httpx import ASGITransport, AsyncClient, MockTransport, Response
from sqlalchemy import select, update

from app.config import get_settings
from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.main import app
from app.models import (
    AppSettings,
    Comment,
    CommentReply,
    OAuthAccount,
    TelegramAlert,
    TelegramBinding,
    TelegramUpdate,
    Video,
)
from app.security import token_digest
from app.services.oauth import decrypt_token
from app.services.publishing import dispatch_due_comments
from app.services.replies import sync_comment_replies
from app.services.telegram import TelegramError, telegram_api
from app.services.workspace_telegram import _review_data, deliver_telegram_alerts, enqueue_alert
from app.services.youtube import CommentReplyInfo
from tests.test_shared_websub import setup_workspaces
from tests.test_workspace_api import sign_in
from tests.test_workspace_processing import DRAFT_TEXT, deliver_upload, draft_output, metadata
from tests.test_workspace_publishing import seed_queue

PATH = "/api/settings/telegram"
FIRST_TOKEN = "501:synthetic-test-token-for-first-bot"
SECOND_TOKEN = "502:synthetic-test-token-for-second-bot"
ROTATED_TOKEN = "501:synthetic-rotated-token-for-first-bot"
PAIR_UPDATES = count(1000)


class FakeTelegram:
    def __init__(self, monkeypatch):
        self.webhooks = {}
        self.fail = set()
        self.request = AsyncMock(side_effect=self.respond)
        monkeypatch.setattr("app.routes.workspace_telegram.telegram_api", self.request)
        monkeypatch.setattr("app.services.workspace_telegram.telegram_api", self.request)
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

    def deliveries(self):
        return [
            (call.args[0], call.args[2])
            for call in self.request.await_args_list
            if call.args[1] == "sendMessage"
        ]


async def connect(api, headers, token):
    return await api.put(PATH, headers=headers, json={"token": token})


async def pairing(api, headers):
    response = await api.post(f"{PATH}/pairing", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["command"]


async def deliver(
    api, webhook, command, *, chat_id=900, chat_type="private", sender_id=None, update_id=None
):
    url, headers = webhook
    return await api.post(
        url,
        headers=headers,
        json={
            "update_id": next(PAIR_UPDATES) if update_id is None else update_id,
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


async def connect_chat(api, headers, telegram, token, chat_id):
    assert (await connect(api, headers, token)).status_code == 200
    bot_id = int(token.partition(":")[0])
    assert telegram.webhooks[bot_id]["allowed_updates"] == ["message", "callback_query"]
    webhook = telegram.webhook(bot_id)
    command = await pairing(api, headers)
    assert (await deliver(api, webhook, command, chat_id=chat_id)).status_code == 204
    await approve_chat(api, headers, chat_id)
    return webhook


async def click(api, webhook, data, update_id, *, chat_id=900, sender_id=900, age=0):
    url, headers = webhook
    return await api.post(
        url,
        headers=headers,
        json={
            "update_id": update_id,
            "callback_query": {
                "id": str(update_id),
                "data": data,
                "from": {"id": sender_id, "is_bot": False},
                "message": {
                    "date": int(datetime.now(UTC).timestamp()) - age,
                    "chat": {"id": chat_id, "type": "private"},
                },
            },
        },
    )


async def test_shared_upload_alerts_and_review_are_isolated_and_replay_safe(client, monkeypatch):
    telegram = FakeTelegram(monkeypatch)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        _, first_headers, second_headers, uploaded, _, _ = await deliver_upload(
            client, other, monkeypatch
        )
        first_hook = await connect_chat(client, first_headers, telegram, FIRST_TOKEN, 900)
        second_hook = await connect_chat(other, second_headers, telegram, SECOND_TOKEN, 900)
        monkeypatch.setattr(
            "app.jobs.fetch_video_metadata", AsyncMock(return_value=metadata(uploaded))
        )
        generate = AsyncMock(return_value=draft_output("Balcony herbs"))
        monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", generate)
        assert await process_pending_videos() == 3
        assert telegram.deliveries() == []
        await deliver_telegram_alerts()
        await deliver_telegram_alerts()
        [(first_token, first_alert), (second_token, second_alert)] = telegram.deliveries()
        assert (first_token, second_token) == (FIRST_TOKEN, SECOND_TOKEN)
        async with async_session_factory() as db:
            video = await db.scalar(select(Video))
            assert video is not None
        for payload in (first_alert, second_alert):
            assert payload["chat_id"] == 900 and DRAFT_TEXT in payload["text"]
            assert payload["reply_markup"]["inline_keyboard"][-1][0]["url"].endswith(
                f"/queue?video={video.id}"
            )

        first_buttons = first_alert["reply_markup"]["inline_keyboard"][0]
        second_buttons = second_alert["reply_markup"]["inline_keyboard"][0]
        approve = first_buttons[0]["callback_data"]
        reject = first_buttons[1]["callback_data"]
        assert (await click(client, first_hook, approve, 42, sender_id=901)).status_code == 204
        assert (await click(client, first_hook, approve, 42, chat_id=901)).status_code == 204
        wrong_bot = await click(other, second_hook, approve, 42)
        assert "expired" in wrong_bot.json()["text"]
        assert (
            (await click(client, first_hook, approve, 42, age=3 * 86400))
            .json()["text"]
            .startswith("This review")
        )
        async with async_session_factory() as db:
            first_binding = await db.scalar(
                select(TelegramBinding).where(TelegramBinding.bot_id == 501)
            )
        other_id = int(second_buttons[0]["callback_data"].split(":")[1])
        forged = _review_data(first_binding, "r", other_id)
        assert "no longer" in (await click(client, first_hook, forged, 43)).json()["text"]

        first_click, repeated_click = await asyncio.gather(
            click(client, first_hook, approve, 42), click(client, first_hook, approve, 42)
        )
        assert {r.json()["text"] for r in (first_click, repeated_click)} == {
            "Draft approved. Open the web queue to confirm publishing.",
            "This review was already handled.",
        }
        async with async_session_factory() as db:
            first, second = (await db.scalars(select(Comment).order_by(Comment.id))).all()
            assert first.state == "approved" and first.approved_text == DRAFT_TEXT
            assert first.due_at is None and second.state == "pending_review"
            assert await db.get(TelegramUpdate, (first.workspace_id, first_binding.webhook_id, 42))

        # Lower, previously unseen update IDs remain valid. Replays cannot change the result.
        assert "rejected" in (await click(client, first_hook, reject, 41)).json()["text"]
        assert "already handled" in (await click(client, first_hook, approve, 42)).json()["text"]
        new_pair = await pairing(client, first_headers)
        await deliver(client, first_hook, new_pair)
        await approve_chat(client, first_headers, 900)
        assert "expired" in (await click(client, first_hook, approve, 44)).json()["text"]


async def test_reply_alerts_respect_preferences_and_stop_retrying(client, monkeypatch):
    telegram = FakeTelegram(monkeypatch)
    [[first_id], [second_id]] = await seed_queue()
    first_headers = await sign_in(client, username="legacy")
    await connect_chat(client, first_headers, telegram, FIRST_TOKEN, 900)
    now = datetime.now(UTC)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        second_headers = await sign_in(other, email="new@example.test")
        await connect_chat(other, second_headers, telegram, SECOND_TOKEN, 902)
        await other.patch(
            PATH, headers=second_headers, json={"draft_alerts": True, "reply_alerts": False}
        )
        async with async_session_factory.begin() as db:
            for local_id, parent, own_channel in (
                (first_id, "first-parent", "UC_POSTER_0"),
                (second_id, "second-parent", "UC_POSTER_1"),
            ):
                comment = await db.get(Comment, local_id)
                comment.state = "posted"
                comment.youtube_comment_id = parent
                comment.posting_channel_id = own_channel
                comment.posted_at = now
            first = await db.get(Comment, first_id)
            second = await db.get(Comment, second_id)
        fetched = AsyncMock(
            return_value={
                "first-parent": [
                    CommentReplyInfo(
                        "viewer-one", "Viewer one", "UC_VIEWER", "First owner only", now
                    ),
                    CommentReplyInfo("self-one", "Owner", "UC_POSTER_0", "Self reply", now),
                ],
                "second-parent": [
                    CommentReplyInfo(
                        "viewer-two", "Viewer two", "UC_VIEWER", "Second owner only", now
                    )
                ],
            }
        )
        monkeypatch.setattr("app.services.replies.fetch_comment_replies", fetched)
        assert (await sync_comment_replies(workspace_id=first.workspace_id))["new_replies"] == 2
        assert (await sync_comment_replies(workspace_id=second.workspace_id))["new_replies"] == 1
        assert (await sync_comment_replies(workspace_id=first.workspace_id))["new_replies"] == 0

        telegram.fail.add("sendMessage")
        for attempt in range(1, 4):
            await deliver_telegram_alerts()
            await deliver_telegram_alerts()
            assert len(telegram.deliveries()) == attempt
            async with async_session_factory.begin() as db:
                alert = await db.scalar(select(TelegramAlert))
                if attempt < 3:
                    assert alert.attempts == attempt and alert.due_at > now
                    alert.due_at = now
                else:
                    assert alert is None
        assert all(token == FIRST_TOKEN for token, _ in telegram.deliveries())
        assert all(
            "First owner only" in payload["text"] and payload["chat_id"] == 900
            for _, payload in telegram.deliveries()
        )
        assert (await client.get(PATH)).json()["last_error"]
        async with async_session_factory() as db:
            replies = (await db.scalars(select(CommentReply))).all()
            assert len(replies) == 3 and all(reply.notified_at is None for reply in replies)

        fetched.return_value["first-parent"].append(
            CommentReplyInfo("new-reply", "New viewer", "UC_VIEWER", "A new reply", now)
        )
        telegram.fail.remove("sendMessage")
        assert (await sync_comment_replies(workspace_id=first.workspace_id))["new_replies"] == 1
        await deliver_telegram_alerts()
        token, payload = telegram.deliveries()[-1]
        assert token == FIRST_TOKEN and "A new reply" in payload["text"]
        assert "/queue?video=" in payload["reply_markup"]["inline_keyboard"][-1][0]["url"]
        assert (await client.get(PATH)).json()["last_error"] is None
        async with async_session_factory() as db:
            reply = await db.scalar(
                select(CommentReply).where(CommentReply.youtube_reply_id == "new-reply")
            )
            assert reply.notified_at is not None


async def test_pending_alerts_recheck_pairing_preferences_and_old_webhooks(client, monkeypatch):
    telegram = FakeTelegram(monkeypatch)
    [[comment_id], _] = await seed_queue()
    headers = await sign_in(client, username="legacy")
    hook = await connect_chat(client, headers, telegram, FIRST_TOKEN, 900)

    async def queue_drafts():
        async with async_session_factory.begin() as db:
            comment = await db.get(Comment, comment_id)
            await enqueue_alert(db, comment.workspace_id, "drafts", comment.video_id)
            return comment.video_id

    video_id = await queue_drafts()
    # A previously registered message-only webhook still delivers the queue link.
    async with async_session_factory.begin() as db:
        await db.execute(update(TelegramBinding).values(review_callbacks_enabled=False))
    await deliver_telegram_alerts()
    assert telegram.deliveries()[0][1]["reply_markup"]["inline_keyboard"] == [
        [{"text": "Open review queue", "url": f"https://app.example.test/queue?video={video_id}"}]
    ]
    await queue_drafts()
    await client.patch(PATH, headers=headers, json={"draft_alerts": False, "reply_alerts": True})
    await deliver_telegram_alerts()
    await client.patch(PATH, headers=headers, json={"draft_alerts": True, "reply_alerts": True})
    await queue_drafts()
    new_pair = await pairing(client, headers)
    await deliver(client, hook, new_pair)
    await approve_chat(client, headers, 900)
    await deliver_telegram_alerts()
    await queue_drafts()
    assert (await connect(client, headers, ROTATED_TOKEN)).status_code == 200
    await deliver_telegram_alerts()
    assert len(telegram.deliveries()) == 1
    async with async_session_factory() as db:
        assert await db.scalar(select(TelegramAlert)) is None


async def test_legacy_buttons_and_commands_are_retired_on_workspace_webhooks(client, monkeypatch):
    telegram = FakeTelegram(monkeypatch)
    [[comment_id], _] = await seed_queue()
    headers = await sign_in(client, username="legacy")
    hook = await connect_chat(client, headers, telegram, FIRST_TOKEN, 900)

    # Legacy callback buttons on a review-enabled workspace webhook cannot approve, reject, or like.
    for data, expected in (
        (f"approve:{comment_id}", "expired"),
        (f"reject:{comment_id}", "expired"),
        ("like:vid123", "unavailable"),
    ):
        resp = await click(client, hook, data, 100)
        assert resp.status_code == 200
        assert expected in resp.json()["text"].lower()

    # Legacy callback buttons on a message-only workspace webhook also do zero writes.
    async with async_session_factory.begin() as db:
        await db.execute(update(TelegramBinding).values(review_callbacks_enabled=False))
    for data, expected in (
        (f"approve:{comment_id}", "web review queue"),
        (f"reject:{comment_id}", "web review queue"),
        ("like:vid123", "unavailable"),
    ):
        resp = await click(client, hook, data, 101)
        assert resp.status_code == 200
        assert expected in resp.json()["text"].lower()

    # Legacy /comment and /like commands guide the owner to the web queue and are replay-safe.
    comment_cmd = await deliver(
        client, hook, "/comment@MyBot vid123 custom text", chat_id=900, update_id=102
    )
    assert comment_cmd.status_code == 200
    assert comment_cmd.json()["method"] == "sendMessage"
    assert comment_cmd.json()["text"].endswith("/queue")
    replay = await deliver(
        client, hook, "/comment vid123 custom text", chat_id=900, update_id=102
    )
    assert replay.status_code == 204

    like_cmd = await deliver(client, hook, "/like vid123", chat_id=900, update_id=103)
    assert like_cmd.status_code == 200
    assert "unavailable" in like_cmd.json()["text"].lower()

    # Wrong chat or sender is ignored.
    wrong_chat = await deliver(
        client, hook, "/comment vid123 text", chat_id=901, update_id=104
    )
    assert wrong_chat.status_code == 204

    async with async_session_factory() as db:
        comment = await db.get(Comment, comment_id)
        assert comment.state == "pending_review"
        assert comment.approved_at is None
        assert comment.due_at is None


async def test_telegram_approve_auto_schedules_when_enabled_and_falls_back_cleanly(
    client, monkeypatch
):
    telegram = FakeTelegram(monkeypatch)
    [[first_id], _] = await seed_queue()
    headers = await sign_in(client, username="legacy")
    hook = await connect_chat(client, headers, telegram, FIRST_TOKEN, 900)
    now = datetime.now(UTC)

    async with async_session_factory.begin() as db:
        first_comment = await db.get(Comment, first_id)
        acc = await db.scalar(
            select(OAuthAccount).where(OAuthAccount.workspace_id == first_comment.workspace_id)
        )
        acc.publishing_enabled = False
        db.add(
            AppSettings(
                workspace_id=first_comment.workspace_id,
                publish_delay_seconds=45,
            )
        )

    async with async_session_factory() as db:
        first_binding = await db.scalar(
            select(TelegramBinding).where(TelegramBinding.bot_id == 501)
        )

    # Publishing disabled -> keeps draft in approved state with Settings instruction.
    approve_disabled = _review_data(first_binding, "a", first_id)
    disabled_resp = await click(client, hook, approve_disabled, 200)
    assert disabled_resp.status_code == 200
    assert "enable youtube publishing in settings" in disabled_resp.json()["text"].lower()
    async with async_session_factory() as db:
        first = await db.get(Comment, first_id)
        assert first.state == "approved"
        assert first.due_at is None

    # Enable publishing and reset first comment to test direct Approve -> auto-schedule.
    async with async_session_factory.begin() as db:
        first = await db.get(Comment, first_id)
        first.state = "pending_review"
        first.approved_at = None
        first.approved_text = None
        acc = await db.scalar(
            select(OAuthAccount).where(OAuthAccount.workspace_id == first.workspace_id)
        )
        acc.publishing_enabled = True

    before = datetime.now(UTC)
    approve_enabled = _review_data(first_binding, "a", first_id)
    first_click, duplicate_click = await asyncio.gather(
        click(client, hook, approve_enabled, 201),
        click(client, hook, approve_enabled, 201),
    )
    assert {r.json()["text"] for r in (first_click, duplicate_click)} == {
        "Draft approved & scheduled to post in 45s as Poster 0.",
        "This review was already handled.",
    }

    async with async_session_factory() as db:
        scheduled = await db.get(Comment, first_id)
        assert scheduled.state == "scheduled"
        assert scheduled.confirmed_text == scheduled.text
        assert scheduled.posting_channel_id == "UC_POSTER_0"
        assert scheduled.posting_identity == "Poster 0"
        assert before + timedelta(seconds=40) <= scheduled.due_at <= datetime.now(UTC) + timedelta(
            seconds=60
        )

    # Make it due now and verify scheduler dispatches cleanly to YouTube.
    post_mock = AsyncMock(return_value="yt_from_telegram_1")
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post_mock)
    async with async_session_factory.begin() as db:
        scheduled = await db.get(Comment, first_id)
        scheduled.due_at = now - timedelta(seconds=5)
    async with async_session_factory() as db:
        assert await dispatch_due_comments(db, include_legacy=False) == 1
    post_mock.assert_awaited_once()
    async with async_session_factory() as db:
        posted = await db.get(Comment, first_id)
        assert posted.state == "posted"
        assert posted.youtube_comment_id == "yt_from_telegram_1"
