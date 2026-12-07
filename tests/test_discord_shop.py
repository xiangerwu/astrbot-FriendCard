import asyncio
import time
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock
from datetime import datetime, timezone

import pytest

from astrbot_plugin_friend_card.main import FriendCardPlugin
from astrbot_plugin_friend_card.checkin.store import CheckinStore
from astrbot_plugin_friend_card.checkin.image_quota import ImageQuotaLink


@pytest.mark.asyncio
async def test_card_buttons_share_cooldown_across_actions_and_menus(monkeypatch):
    from astrbot_plugin_friend_card.checkin.discord_shop import handle_shop_button
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []
    async def render(e, **kwargs):
        calls.append(e.get_sender_id())
        entered.set()
        await release.wait()
        yield "card image"
    plugin = SimpleNamespace(_handle_checkin=render, _handle_checkin_status=render)
    def click(action="display", uid="123"):
        e = event(uid=uid)
        e.message_obj.raw_message = SimpleNamespace(followup=SimpleNamespace(send=AsyncMock()))
        e.get_button_interaction = lambda: SimpleNamespace(data={"uid":uid,"page":0,"action":action})
        return e
    first, repeated = click(), click("checkin")
    task = asyncio.create_task(handle_shop_button(plugin, first))
    await entered.wait()
    second = asyncio.create_task(handle_shop_button(plugin, repeated))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(task, second)
    assert calls == ["123"]
    assert repeated.send.await_count == 0
    assert repeated.message_obj.raw_message.followup.send.await_args.kwargs["ephemeral"]
    another_menu = click()
    await handle_shop_button(plugin, another_menu)
    assert calls == ["123"]
    await handle_shop_button(plugin, click(uid="456"))
    assert calls == ["123", "456"]
    plugin._card_button_cooldowns["123"] = time.monotonic() - 1
    await handle_shop_button(plugin, click())
    assert calls == ["123", "456", "123"]


@pytest.fixture(autouse=True)
def quota_clock(monkeypatch):
    from astrbot_plugin_friend_card.checkin import image_quota

    class Clock:
        instant = datetime(2026, 11, 26, 15, 59, tzinfo=timezone.utc)

        @classmethod
        def now(cls, zone):
            return cls.instant.astimezone(zone)

    monkeypatch.setattr(image_quota, "datetime", Clock)
    return Clock


class Usage:
    def __init__(self):
        self._usage_data = {"2026-11-26": {"user:discord:123": 5}}
        self.seen = []

    def _today(self):
        return "2026-11-26"

    def check_rate_limit(self, user_id, *, usage_scope=None, **kwargs):
        self.seen.append((user_id, dict(self._usage_data[self._today()]), kwargs))
        return "native-result"

    def is_daily_limit_enabled(self):
        return True

    def is_session_blocked(self, session):
        return session == "blocked"

    def is_limit_exempt(self, session, *, is_admin=False):
        return is_admin


def event(message="order-1", uid="123"):
    return SimpleNamespace(
        get_sender_id=lambda: uid, get_platform_name=lambda: "discord",
        unified_msg_origin="group:one", message_obj=SimpleNamespace(message_id=message),
        stop_event=lambda: None, is_slash_command=lambda: False, chain_result=lambda chain: chain,
        plain_result=lambda text: text, send=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_embed_orders_atomic_replay_caps_scope_and_reload(tmp_path, monkeypatch):
    store = CheckinStore(tmp_path)
    await store.checkin(user_id="123", username="測試朋友", bot_name="鯨")
    await store.add_coins(user_id="123", amount=1000)
    usage = Usage()
    star = SimpleNamespace(usage_manager=usage, get_usage_scope=lambda e: f"user:discord:{e.get_sender_id()}", is_usage_limit_admin=lambda e: False)
    context = SimpleNamespace(get_registered_star=lambda _: SimpleNamespace(activated=True, star_cls=star))
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {"checkin_affection_price": 100, "checkin_affection_amount": 0.1, "checkin_affection_product_enabled": True, "checkin_omnidraw_link_enabled": True, "checkin_omnidraw_quota_daily_max": 3}
    plugin.checkin_store = store
    plugin.image_quota = ImageQuotaLink(context, store)
    e = event()
    catalog = await collect(plugin, e)
    assert catalog[0][0].title == "🐳 小鯨魚白飯小舖"
    assert catalog[0][0].fields[0]["name"] == "💗 好感度"
    assert len(catalog[0][1].buttons) == 3
    from astrbot.api.event import MessageChain
    from astrbot.core.platform.sources.discord.discord_platform_event import DiscordPlatformEvent
    parsed = await DiscordPlatformEvent._parse_to_discord(None, MessageChain(catalog[0]))
    assert len(parsed[3]) == 1 and len(parsed[3][0].fields) == 1
    assert len(parsed[2].children) == 4
    assert parsed[3][0].to_dict()["title"] == catalog[0][0].title
    from astrbot.api.event import AstrMessageEvent
    monkeypatch.setattr(AstrMessageEvent, "send", AsyncMock())
    transport = object.__new__(DiscordPlatformEvent)
    transport.interaction_followup_webhook = SimpleNamespace(send=AsyncMock())
    await transport.send(MessageChain(catalog[0]))
    transport.interaction_followup_webhook.send.assert_awaited_once()
    assert transport.interaction_followup_webhook.send.await_args.kwargs["embeds"][0].title == catalog[0][0].title
    before = await store.get_profile("123")
    orders = await asyncio.gather(*[collect(plugin, event(), "生圖", "2") for _ in range(2)])
    assert {r[0][0].title for r in orders} == {"購買完成", "這筆訂單已完成"}
    assert (await store.get_profile("123")).coins == before.coins - 150
    assert store.quota_bonus("user:discord:123", "2026-11-26") == 2
    assert store.quota_bonus("user:discord:456", "2026-11-26") == 0
    assert store.quota_bonus("user:discord:123", "2026-11-27") == 0
    assert usage.check_rate_limit("group:one", usage_scope="user:discord:123", requested_count=2) == "native-result"
    assert usage.seen[-1][1]["user:discord:123"] == 3
    assert usage._usage_data["2026-11-26"]["user:discord:123"] == 5
    plugin.image_quota.close()
    plugin.image_quota = ImageQuotaLink(context, CheckinStore(tmp_path))
    assert plugin.image_quota.install()
    usage.check_rate_limit("group:other", usage_scope="user:discord:123")
    assert usage.seen[-1][1]["user:discord:123"] == 3
    denied = await collect(plugin, event("over-cap"), "生圖", "2")
    assert "上限" in denied[0][0].description
    assert (await store.get_profile("123")).coins == before.coins - 150
    for text in ("0", "-1", "51", "1.5", "abc"):
        denied = await collect(plugin, event("invalid-" + text), "生圖", text)
        assert denied[0][0].title == "暫時無法購買"
    bought = await collect(plugin, event("affection-1"), "好感")
    assert bought[0][0].title == "購買完成"
    assert (await store.get_profile("123")).affection == round(before.affection + 1, 2)
    assert (await store.get_profile("123")).coins == before.coins - 250
    denied = await collect(plugin, event("background-1"), "背景")
    assert denied[0][0].title == "暫時無法購買"
    e.send.assert_not_called()
    plugin.image_quota.close()


async def collect(plugin, e, *args):
    from astrbot_plugin_friend_card.checkin.discord_shop import handle_shop
    return [await handle_shop(plugin, e, args[0] if args else "", args[1] if len(args) > 1 else "")]


@pytest.mark.asyncio
async def test_shop_timezone_midnight_and_provider_clock_restore(tmp_path, quota_clock, monkeypatch):
    from astrbot_plugin_friend_card.checkin import store as store_module
    monkeypatch.setattr(store_module, "datetime", quota_clock)
    store = CheckinStore(tmp_path)
    await store.get_profile("123")
    await store.add_coins(user_id="123", amount=500)
    usage = Usage()
    original_today = usage._today
    star = SimpleNamespace(usage_manager=usage, get_usage_scope=lambda e: "user:discord:123", is_usage_limit_admin=lambda e: False)
    context = SimpleNamespace(get_registered_star=lambda _: SimpleNamespace(activated=True, star_cls=star))
    link = ImageQuotaLink(context, store, "Asia/Taipei")
    key, day = link.purchase_context(event())
    assert day == usage._today() == "2026-11-26"
    assert store.today_key() == day
    signed = await store.checkin(user_id="123", username="test", bot_name="test")
    assert signed.record.date_key == day
    assert (await store.checkin(user_id="123", username="test", bot_name="test")).duplicate
    order = dict(user_id="123", kind="quota", price=75, amount=1, quota_scope=key, daily_max=1)
    await store.balance_operation(**order, request_id="before-midnight", quota_date=day)
    with pytest.raises(ValueError, match="上限"):
        await store.balance_operation(**order, request_id="same-day-limit", quota_date=day)
    usage.check_rate_limit("group:one", usage_scope=key)
    assert usage.seen[-1][1][key] == 4
    quota_clock.instant = datetime(2026, 11, 26, 16, 0, tzinfo=timezone.utc)
    assert link.purchase_context(event())[1] == usage._today() == "2026-11-27"
    assert store.today_key() == usage._today()
    assert not (await store.checkin(user_id="123", username="test", bot_name="test")).duplicate
    usage._usage_data[usage._today()] = {key: 5}
    usage.check_rate_limit("group:one", usage_scope=key)
    assert usage.seen[-1][1][key] == 5
    await store.balance_operation(**order, request_id="after-midnight", quota_date=usage._today())
    usage.check_rate_limit("group:one", usage_scope=key)
    assert usage.seen[-1][1][key] == 4
    link.close()
    assert usage._today == original_today
    utc_link = ImageQuotaLink(context, store, "UTC")
    assert utc_link.purchase_context(event())[1] == usage._today() == "2026-11-26"
    utc_link.close()


@pytest.mark.asyncio
async def test_quota_insufficient_balance_and_policy_never_charge(tmp_path):
    store = CheckinStore(tmp_path)
    await store.get_profile("123")
    with pytest.raises(ValueError, match="白飯不足"):
        await store.balance_operation(user_id="123", request_id="insufficient", kind="quota", price=75,
                                      amount=1, quota_scope="user:discord:123", quota_date="2026-11-26", daily_max=10)
    assert store.quota_bonus("user:discord:123", "2026-11-26") == 0
    await store.add_coins(user_id="123", amount=200)
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("CREATE TRIGGER fail_quota BEFORE INSERT ON friend_card_operations WHEN NEW.kind='quota' BEGIN SELECT RAISE(ABORT,'injected ledger failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        await store.balance_operation(user_id="123", request_id="failed-ledger", kind="quota", price=75,
                                      amount=1, quota_scope="user:discord:123", quota_date="2026-11-26", daily_max=10)
    assert (await store.get_profile("123")).coins == 200
    assert store.quota_bonus("user:discord:123", "2026-11-26") == 0
    usage = Usage()
    star = SimpleNamespace(usage_manager=usage, get_usage_scope=lambda e: "user:discord:123", is_usage_limit_admin=lambda e: True)
    link = ImageQuotaLink(SimpleNamespace(get_registered_star=lambda _: SimpleNamespace(activated=True, star_cls=star)), store)
    with pytest.raises(ValueError, match="不限額"):
        link.purchase_context(event())
    e = event()
    e.unified_msg_origin = "blocked"
    with pytest.raises(ValueError, match="停用生圖"):
        link.purchase_context(e)
    link.close()


@pytest.mark.asyncio
async def test_shop_native_scheduler_sends_embed_before_stopping(monkeypatch):
    from astrbot.api.event import AstrMessageEvent
    from astrbot.core.message.message_event_result import MessageEventResult
    from astrbot.core.pipeline.context_utils import call_handler
    from astrbot.core.pipeline.scheduler import PipelineScheduler
    from astrbot.core.pipeline.respond.stage import RespondStage
    from astrbot.core.platform.sources.discord.discord_platform_event import DiscordPlatformEvent

    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {"checkin_affection_source": "自己"}
    plugin.checkin_store = SimpleNamespace(favour_bridge=None, find_profile=AsyncMock(return_value=SimpleNamespace(coins=100, affection=0)))
    e = event()
    e.stopped = False
    e.stop_event = lambda: setattr(e, "stopped", True)
    e.is_stopped = lambda: e.stopped
    e.chain_result = lambda chain: MessageEventResult(chain=chain)
    e.set_result = lambda result: setattr(e, "result", result)
    e.get_result = lambda: getattr(e, "result", None)
    monkeypatch.setattr(AstrMessageEvent, "send", AsyncMock())
    transport = object.__new__(DiscordPlatformEvent)
    transport.interaction_followup_webhook = SimpleNamespace(send=AsyncMock())

    async def send(result):
        assert not e.stopped
        await transport.send(result)

    e.send = AsyncMock(side_effect=send)

    class Handler:
        async def process(self, event):
            async for result in call_handler(event, plugin.cmd_friend_card):
                yield result

    scheduler = object.__new__(PipelineScheduler)
    scheduler.stages = [Handler(), RespondStage()]
    await scheduler._process_stages(e)
    e.send.assert_awaited_once()
    transport.interaction_followup_webhook.send.assert_awaited_once()
    assert transport.interaction_followup_webhook.send.await_args.kwargs["embeds"][0].title == "🐳 小鯨魚朋友卡"
    assert transport.interaction_followup_webhook.send.await_args.kwargs["view"].children[0].label == "簽到"
    assert e.stopped
    assert e.get_result() is None


@pytest.mark.asyncio
async def test_native_button_pages_purchases_owner_and_stale_offer(tmp_path, monkeypatch):
    notify = AsyncMock(return_value=True)
    monkeypatch.setattr('astrbot_plugin_friend_card.checkin.quota_notice.notify_quota_purchase', notify)
    from astrbot.api.event import MessageChain
    from astrbot.api.platform import PlatformMetadata
    from astrbot.core.pipeline.context_utils import call_handler
    from astrbot.core.pipeline.scheduler import PipelineScheduler
    from astrbot.core.platform.sources.discord.discord_platform_adapter import DiscordPlatformAdapter
    from astrbot.core.platform.sources.discord.discord_platform_event import DiscordPlatformEvent
    from astrbot.core.star.filter.button_action import ButtonActionFilter
    from astrbot_plugin_friend_card.checkin.discord_shop import shop_page

    store = CheckinStore(tmp_path)
    await store.checkin(user_id="123", username="測試", bot_name="鯨")
    await store.add_coins(user_id="123", amount=1000)
    before = await store.get_profile("123")
    usage = Usage()
    star = SimpleNamespace(usage_manager=usage, get_usage_scope=lambda e: f"user:discord:{e.get_sender_id()}", is_usage_limit_admin=lambda e: False)
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {"checkin_affection_price": 100, "checkin_affection_amount": 0.1, "checkin_affection_product_enabled": True, "checkin_omnidraw_link_enabled": True, "checkin_omnidraw_quota_daily_max": 1}
    plugin.checkin_store = store
    plugin.image_quota = ImageQuotaLink(SimpleNamespace(get_registered_star=lambda _: SimpleNamespace(activated=True, star_cls=star)), store)
    adapter = object.__new__(DiscordPlatformAdapter)
    adapter.bot_self_id = "999"

    async def click(button, click_id, uid=123, private=True):
        raw = SimpleNamespace(data={"custom_id": button.custom_id}, id=click_id,
            guild_id=1, channel_id=2, user=SimpleNamespace(id=uid, display_name="測試"),
            message=SimpleNamespace(id=3, flags=SimpleNamespace(ephemeral=private)), followup=SimpleNamespace(send=AsyncMock()),
            edit_original_response=AsyncMock())
        message = await adapter.convert_message({"type": "interaction", "interaction": raw})
        e = DiscordPlatformEvent(message.message_str, message, PlatformMetadata("discord", "test", "test"),
            message.session_id, client=None, interaction_followup_webhook=raw.followup)
        assert ButtonActionFilter("friend_card.shop").filter(e, {})

        class Handler:
            async def process(self, event):
                async for result in call_handler(event, plugin.friend_shop_button):
                    yield result

        scheduler = object.__new__(PipelineScheduler)
        scheduler.stages = [Handler()]
        await scheduler._process_stages(e)
        assert e.is_stopped()
        return raw

    pages = []
    for page in range(3):
        chain = await shop_page(plugin, event(), page)
        parsed = await DiscordPlatformEvent._parse_to_discord(None, MessageChain(chain))
        pages.append(parsed[2])
        assert f"{page + 1}/3" in parsed[3][0].footer.text
        assert len(parsed[2].children) == (11 if page == 2 else 4)
        if page == 2:
            assert parsed[3][0].image.url == "attachment://01-basic.webp"
            assert parsed[1][0].filename == "01-basic.webp"
    for page in range(3):
        raw = await click(pages[0].children[page], 10 + page)
        raw.edit_original_response.assert_awaited_once()
        assert f"{page + 1}/3" in raw.edit_original_response.await_args.kwargs["embed"].footer.text
        raw.followup.send.assert_not_called()
    assert (await store.get_profile("123")).coins == before.coins

    stranger = await click(pages[0].children[-1], 20, uid=456)
    assert stranger.followup.send.await_args.kwargs["ephemeral"]
    stranger.edit_original_response.assert_not_called()
    assert (await store.get_profile("123")).coins == before.coins

    old = await click(pages[0].children[-1], 21, private=False)
    assert "舊版公開商店" in old.followup.send.await_args.args[0]
    old.edit_original_response.assert_not_called()
    assert (await store.get_profile("123")).coins == before.coins

    receipts = await asyncio.gather(click(pages[0].children[-1], 30), click(pages[0].children[-1], 30))
    assert {r.followup.send.await_args.kwargs["embed"].title for r in receipts} == {"購買完成", "這筆訂單已完成"}
    assert all(r.followup.send.await_args.kwargs["ephemeral"] for r in receipts)
    assert (await store.get_profile("123")).coins == before.coins - 100
    assert (await store.get_profile("123")).affection == round(before.affection + 1, 2)

    bought = await click(pages[1].children[-1], 40)
    bought.followup.send.assert_not_awaited()
    notify.assert_awaited_once()
    assert store.quota_bonus("user:discord:123", "2026-11-26") == 1
    denied = await click(pages[1].children[-1], 41)
    assert "上限" in denied.followup.send.await_args.kwargs["embed"].description
    assert (await store.get_profile("123")).coins == before.coins - 175

    plugin.config["checkin_affection_price"] = 200
    stale = await click(pages[0].children[-1], 50)
    assert "商品已更新" in stale.followup.send.await_args.args[0]
    assert "200" in stale.edit_original_response.await_args.kwargs["view"].children[-1].label
    plugin.config["checkin_enabled"] = False
    disabled = await click(pages[0].children[-1], 51)
    assert len(disabled.edit_original_response.await_args.kwargs["view"].children) == 3
    assert (await store.get_profile("123")).coins == before.coins - 175
    plugin.image_quota.close()


@pytest.mark.asyncio
async def test_slash_shop_private_after_public_defer_and_no_purchase_arguments():
    import inspect
    from astrbot.core.message.message_event_result import MessageEventResult
    from astrbot.core.platform.button_interaction import decode_button_callback
    from astrbot_plugin_friend_card.checkin.discord_shop import handle_shop_button
    assert list(inspect.signature(FriendCardPlugin.cmd_friend_card).parameters) == ["self", "event"]
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {"checkin_affection_price": 100, "checkin_affection_amount": 0.1, "checkin_affection_product_enabled": True}
    plugin.checkin_store = SimpleNamespace(favour_bridge=None,
        find_profile=AsyncMock(return_value=SimpleNamespace(coins=138, affection=0)), balance_operation=AsyncMock())
    e = event()
    e.chain_result = lambda chain: MessageEventResult(chain=chain)
    e.is_slash_command = lambda: True
    steps = []

    async def followup(**kwargs):
        if not steps:
            assert set(kwargs) == {"content", "wait"}
            assert "138" not in kwargs["content"]
            steps.append("public_placeholder")
        else:
            assert steps == ["public_placeholder", "deleted"]
            assert kwargs["ephemeral"] is True
            assert "138" not in kwargs["embed"].description
            assert [b.label for b in kwargs["view"].children] == ["簽到", "商店", "成就", "農田", "展示"]
            steps.append("private_shop")

    async def delete():
        assert steps == ["public_placeholder"]
        steps.append("deleted")

    raw = SimpleNamespace(followup=SimpleNamespace(send=AsyncMock(side_effect=followup)),
        delete_original_response=AsyncMock(side_effect=delete))
    e.message_obj.raw_message = raw
    await plugin.cmd_friend_card(e)
    assert steps == ["public_placeholder", "deleted", "private_shop"]
    e.send.assert_not_called()
    plugin.checkin_store.balance_operation.assert_not_called()

    # Ordinary text can only expose a balance-free launcher; its click opens a private page.
    e.is_slash_command = lambda: False
    await plugin.cmd_friend_card(e)
    launcher = e.send.await_args.args[0]
    from astrbot.core.platform.sources.discord.discord_platform_event import DiscordPlatformEvent
    parsed = await DiscordPlatformEvent._parse_to_discord(None, launcher)
    assert parsed[3][0].title == "🐳 小鯨魚朋友卡"
    action, data = decode_button_callback(parsed[2].children[1].custom_id)
    assert action == "friend_card.shop" and data["action"] == "open"
    e.get_button_interaction = lambda: SimpleNamespace(data=data)
    raw.followup.send = AsyncMock()
    await handle_shop_button(plugin, e)
    assert raw.followup.send.await_args.kwargs["ephemeral"] is True
    assert "138" in raw.followup.send.await_args.kwargs["embed"].description
    plugin.checkin_store.balance_operation.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("page,action", [(1,"achievements"),(1,"unavailable"),(2,"unavailable")])
async def test_achievement_and_farm_buttons_never_access_balances(page, action):
    from astrbot_plugin_friend_card.checkin.discord_shop import handle_shop_button
    e = event()
    raw = SimpleNamespace(followup=SimpleNamespace(send=AsyncMock()))
    e.message_obj.raw_message = raw
    e.get_button_interaction = lambda: SimpleNamespace(data={"uid": "123", "page": page, "action": action})
    await handle_shop_button(SimpleNamespace(), e)
    raw.followup.send.assert_awaited_once()
    assert raw.followup.send.await_args.kwargs["ephemeral"] is True
    text = raw.followup.send.await_args.args[0]
    if page == 1:
        from astrbot_plugin_friend_card.checkin.achievements import FRIEND_ACHIEVEMENTS
        for d in FRIEND_ACHIEVEMENTS:
            assert d["name"] in text and f"[{d['description']}]" in text and d["rule"] in text
        assert "embed" not in raw.followup.send.await_args.kwargs
    else:
        assert "新版農田入口" in text


@pytest.mark.asyncio
async def test_card_button_cooldown_not_locked_when_disabled_or_failed():
    from astrbot_plugin_friend_card.checkin.discord_shop import handle_shop_button

    def click(action="checkin", uid="123"):
        e = event(uid=uid)
        e.message_obj.raw_message = SimpleNamespace(followup=SimpleNamespace(send=AsyncMock()))
        e.get_button_interaction = lambda: SimpleNamespace(data={"uid": uid, "page": 0, "action": action})
        return e

    # 1. Check-in disabled -> must NOT lock 60s cooldown.
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {"checkin_enabled": False}
    plugin._handle_checkin = AsyncMock()
    plugin._handle_checkin_status = AsyncMock()
    for action in ("checkin", "display"):
        e = click(action)
        await handle_shop_button(plugin, e)
        assert "已關閉" in e.message_obj.raw_message.followup.send.await_args.args[0]
        assert e.message_obj.raw_message.followup.send.await_args.kwargs["ephemeral"] is True
        assert getattr(plugin, "_card_button_cooldowns", {}).get("123") is None

    # 2. Unexpected exception during execution -> clear lock instead of locking 60s.
    calls = []
    async def flaky_render(e, **kwargs):
        calls.append(len(calls))
        if len(calls) == 1:
            raise RuntimeError("boom")
        yield "ok"

    plugin.config = {"checkin_enabled": True}
    plugin._handle_checkin = flaky_render
    plugin._handle_checkin_status = flaky_render
    with pytest.raises(RuntimeError, match="boom"):
        await handle_shop_button(plugin, click("checkin"))
    assert "123" not in plugin._card_button_cooldowns

    # Immediately retrying after failure succeeds and then sets 60s cooldown.
    retry_event = click("display")
    await handle_shop_button(plugin, retry_event)
    assert calls == [0, 1]
    assert plugin._card_button_cooldowns["123"] > time.monotonic()


@pytest.mark.asyncio
async def test_friend_shop_buttons_when_favour_ultra_unavailable(tmp_path, monkeypatch):
    notify = AsyncMock(return_value=True)
    monkeypatch.setattr('astrbot_plugin_friend_card.checkin.quota_notice.notify_quota_purchase', notify)
    from astrbot.api.event import MessageChain
    from astrbot.api.platform import PlatformMetadata
    from astrbot.core.platform.sources.discord.discord_platform_adapter import DiscordPlatformAdapter
    from astrbot.core.platform.sources.discord.discord_platform_event import DiscordPlatformEvent
    from astrbot_plugin_friend_card.checkin import favour_bridge as fb
    from astrbot_plugin_friend_card.checkin.favour_bridge import FavourBridge
    from astrbot_plugin_friend_card.checkin.discord_shop import shop_page

    monkeypatch.setattr(fb, "_default", None)
    store = CheckinStore(tmp_path)
    await store.checkin(user_id="123", username="測試", bot_name="鯨")
    await store.add_coins(user_id="123", amount=500)
    before_coins = await store.find_coins("123")

    # Attach a FavourBridge whose Favour Ultra plugin is NOT ready.
    bridge = FavourBridge.__new__(FavourBridge)
    bridge.context = SimpleNamespace(
        get_registered_star=lambda name: SimpleNamespace(star_cls=None, activated=False)
    )
    bridge.checkin_backup = tmp_path / "missing.bak"
    store.favour_bridge = bridge

    usage = Usage()
    star = SimpleNamespace(
        usage_manager=usage,
        get_usage_scope=lambda e: f"user:discord:{e.get_sender_id()}",
        is_usage_limit_admin=lambda e: False,
    )
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {
        "checkin_enabled": True,
        "checkin_affection_price": 100,
        "checkin_affection_amount": 0.1,
        "checkin_affection_product_enabled": True,
        "checkin_omnidraw_link_enabled": True,
        "checkin_omnidraw_quota_daily_max": 3,
    }
    plugin.checkin_store = store
    plugin.checkin_cache = None
    plugin.image_quota = ImageQuotaLink(
        SimpleNamespace(get_registered_star=lambda _: SimpleNamespace(activated=True, star_cls=star)),
        store,
    )
    plugin._render_checkin_card = AsyncMock(side_effect=RuntimeError("no renderer"))

    adapter = object.__new__(DiscordPlatformAdapter)
    adapter.bot_self_id = "999"

    async def press(data, click_id=100):
        from astrbot.api.message_components import ActionRow, Button
        chain = [ActionRow(buttons=[Button(id="friend_card.shop", label="x", action=Button.CallbackAction(data=data))])]
        parsed = await DiscordPlatformEvent._parse_to_discord(None, MessageChain(chain))
        button = parsed[2].children[0]
        raw = SimpleNamespace(
            data={"custom_id": button.custom_id}, id=click_id, guild_id=1, channel_id=2,
            user=SimpleNamespace(id=123, display_name="測試"),
            message=SimpleNamespace(id=3, flags=SimpleNamespace(ephemeral=True)),
            followup=SimpleNamespace(send=AsyncMock()),
            edit_original_response=AsyncMock(),
        )
        message = await adapter.convert_message({"type": "interaction", "interaction": raw})
        e = DiscordPlatformEvent(
            message.message_str, message, PlatformMetadata("discord", "test", "test"),
            message.session_id, client=None, interaction_followup_webhook=raw.followup,
        )
        e.send = AsyncMock()
        await plugin.friend_shop_button(e)
        assert e.is_stopped()
        return raw, e

    try:
        # Non-affection buttons must succeed even when Favour Ultra is unavailable:
        # 1. Achievements
        raw, _ = await press({"uid": "123", "page": 1, "action": "achievements"}, 101)
        assert raw.followup.send.await_args.kwargs["ephemeral"] is True
        # 2. Farm
        raw, _ = await press({"uid": "123", "page": 2, "action": "unavailable"}, 102)
        assert "新版農田入口" in raw.followup.send.await_args.args[0]
        # 3. Open shop (reads coins without touching Favour Ultra)
        raw, _ = await press({"uid": "123", "page": 0, "action": "open"}, 103)
        assert str(before_coins) in raw.followup.send.await_args.kwargs["embed"].description
        # 4. Switch page
        raw, _ = await press({"uid": "123", "page": 1, "action": "page"}, 104)
        raw.edit_original_response.assert_awaited_once()
        # 5. Buy image quota
        page1_chain = await shop_page(plugin, event(), 1)
        quota_offer = page1_chain[2].buttons[0].action.data["offer"]
        raw, _ = await press({"uid": "123", "page": 1, "action": "buy", "offer": quota_offer}, 105)
        raw.followup.send.assert_not_awaited()
        notify.assert_awaited_once()
        assert store.quota_bonus("user:discord:123", "2026-11-26") == 1
        coins_after_quota = await store.find_coins("123")
        assert coins_after_quota == before_coins - 75

        # Affection-dependent buttons must fail cleanly and stop_event():
        # 6. Buy affection -> private error embed, no rice debited.
        page0_chain = await shop_page(plugin, event(), 0)
        aff_offer = page0_chain[2].buttons[0].action.data["offer"]
        raw, _ = await press({"uid": "123", "page": 0, "action": "buy", "offer": aff_offer}, 106)
        embed = raw.followup.send.await_args.kwargs["embed"]
        assert raw.followup.send.await_args.kwargs["ephemeral"] is True
        assert embed.title == "暫時無法購買"
        assert "Favour Ultra 尚未就緒" in embed.description
        assert await store.find_coins("123") == coins_after_quota

        # 7. Check-in button -> failure result, no exception, stop_event() called.
        _, ev_ci = await press({"uid": "123", "page": 0, "action": "checkin"}, 107)
        ev_ci.send.assert_awaited_once()
        assert "簽到失敗" in ev_ci.send.await_args.args[0].get_plain_text()

        # 8. Display button -> clear error result, no exception, stop_event() called.
        plugin._card_button_cooldowns["123"] = 0
        _, ev_disp = await press({"uid": "123", "page": 0, "action": "display"}, 108)
        ev_disp.send.assert_awaited_once()
        assert "Favour Ultra 尚未就緒" in ev_disp.send.await_args.args[0].get_plain_text()
    finally:
        plugin.image_quota.close()


@pytest.mark.asyncio
async def test_open_friend_card_ephemeral_slash_and_guild_text_privacy():
    from astrbot.core.message.message_event_result import MessageEventResult
    from astrbot_plugin_friend_card.checkin.discord_shop import _mark_ephemeral_deferred

    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {}

    # 1. Ephemeral-deferred slash command (including __slots__-only Pycord Interaction)
    # sends an ephemeral menu directly in the channel with zero public placeholder flash.
    class SlottedInteraction:
        __slots__ = ("id", "extras", "followup", "delete_original_response")

        def __init__(self):
            self.id = 987654321
            self.extras = {}
            self.followup = SimpleNamespace(send=AsyncMock())
            self.delete_original_response = AsyncMock()

    e_slash = event()
    e_slash.chain_result = lambda chain: MessageEventResult(chain=chain)
    e_slash.is_slash_command = lambda: True
    e_slash.get_group_id = lambda: "channel-1"
    raw_slash = SlottedInteraction()
    _mark_ephemeral_deferred(raw_slash)
    e_slash.message_obj.raw_message = raw_slash
    await plugin.cmd_friend_card(e_slash)
    raw_slash.delete_original_response.assert_not_awaited()
    raw_slash.followup.send.assert_awaited_once()
    assert raw_slash.followup.send.await_args.kwargs["ephemeral"] is True
    assert raw_slash.followup.send.await_args.kwargs["embed"].title == "🐳 小鯨魚朋友卡"
    assert [b.label for b in raw_slash.followup.send.await_args.kwargs["view"].children] == [
        "簽到", "商店", "成就", "農田", "展示"
    ]
    e_slash.send.assert_not_called()

    # 2. Plain text /朋友卡 in a guild channel never sends a DM and never posts the menu publicly;
    # it only sends a short auto-deleting hint pointing to the native /朋友卡 slash command.
    e_guild = event()
    e_guild.get_group_id = lambda: "channel-1"
    dm_send = AsyncMock()
    channel_send = AsyncMock()
    e_guild.message_obj.raw_message = SimpleNamespace(
        author=SimpleNamespace(send=dm_send),
        channel=SimpleNamespace(send=channel_send),
    )
    await plugin.cmd_friend_card(e_guild)
    dm_send.assert_not_called()
    channel_send.assert_awaited_once()
    assert "/朋友卡" in channel_send.await_args.args[0]
    assert "僅限你可見" in channel_send.await_args.args[0]
    assert channel_send.await_args.kwargs["delete_after"] == 15.0
    assert "embed" not in channel_send.await_args.kwargs
    assert "view" not in channel_send.await_args.kwargs
    e_guild.send.assert_not_called()


@pytest.mark.asyncio
async def test_discord_menu_privacy_link_hooks_ephemeral_defer_and_syncs_individually():
    from astrbot_plugin_friend_card.checkin.discord_shop import DiscordMenuPrivacyLink, _consume_ephemeral_deferred

    class FakeClient:
        def __init__(self):
            self.user = SimpleNamespace(id=999)
            self.pending_application_commands = []
            self.sync_calls = []

        def add_application_command(self, cmd):
            self.pending_application_commands.append(cmd)

        def remove_application_command(self, cmd):
            if cmd in self.pending_application_commands:
                self.pending_application_commands.remove(cmd)
                return cmd
            return None

        async def sync_commands(self, **kwargs):
            self.sync_calls.append(kwargs)
            for cmd in kwargs.get("commands", []):
                cmd.id = 777

    client = FakeClient()
    handled = []

    class FakeAdapter:
        enable_command_register = True
        guild_id = None
        bot_self_id = "999"

        def __init__(self):
            self.client = client

        def meta(self):
            return SimpleNamespace(name="discord")

        def _create_dynamic_callback(self, cmd_name):
            return f"original:{cmd_name}"

        def _get_message_type(self, channel, guild_id=None):
            from astrbot.api.platform import MessageType
            return MessageType.GROUP_MESSAGE if guild_id is not None else MessageType.FRIEND_MESSAGE

        def _get_channel_id(self, channel):
            return str(channel.id)

        def _get_group_name(self, channel):
            return "guild-chan"

        async def handle_msg(self, abm, followup):
            handled.append((abm, followup))

    class SlottedInteraction:
        __slots__ = ("id", "extras")

        def __init__(self, interaction_id):
            self.id = interaction_id
            self.extras = {}

    adapter = FakeAdapter()
    original_factory = adapter._create_dynamic_callback
    context = SimpleNamespace(platform_manager=SimpleNamespace(platform_insts=[adapter]))
    link = DiscordMenuPrivacyLink(context)
    try:
        assert link.install(sync_live=False) is True
        assert adapter._create_dynamic_callback("帮助") == "original:帮助"
        ephemeral_cb = adapter._create_dynamic_callback("朋友卡")
        assert callable(ephemeral_cb)

        defer = AsyncMock()
        interaction = SlottedInteraction(555)
        followup = SimpleNamespace(send=AsyncMock())
        ctx = SimpleNamespace(
            defer=defer,
            interaction=interaction,
            channel=SimpleNamespace(id=222),
            guild_id=111,
            channel_id=222,
            author=SimpleNamespace(id=123, display_name="測試朋友"),
            followup=followup,
        )
        await ephemeral_cb(ctx)
        defer.assert_awaited_once_with(ephemeral=True)
        assert _consume_ephemeral_deferred(interaction) is True
        assert len(handled) == 1
        abm, passed_followup = handled[0]
        assert abm.message_str == "朋友卡"
        assert abm.group_id == "222"
        assert abm.raw_message is interaction
        assert passed_followup is followup

        # Live hot-reload sync registers /朋友卡 individually with zero options and without deleting other commands.
        assert await link.sync_slash_command(adapter) is True
        assert len(client.sync_calls) == 1
        assert client.sync_calls[0]["method"] == "individual"
        assert client.sync_calls[0]["delete_existing"] is False
        synced_cmd = client.sync_calls[0]["commands"][0]
        assert synced_cmd.name == "朋友卡"
        assert synced_cmd.options == []
        # Second sync is a no-op once synced with our zero-option ephemeral callback.
        assert await link.sync_slash_command(adapter) is True
        assert len(client.sync_calls) == 1
    finally:
        link.close()
    assert adapter._create_dynamic_callback == original_factory
