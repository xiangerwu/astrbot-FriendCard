import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from astrbot_plugin_friend_card.main import FriendCardPlugin
from astrbot_plugin_friend_card.checkin.store import CheckinStore
from astrbot_plugin_friend_card.checkin.image_quota import ImageQuotaLink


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
        stop_event=lambda: None, chain_result=lambda chain: chain,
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
    plugin.config = {"checkin_affection_product_enabled": True, "checkin_omnidraw_link_enabled": True, "checkin_omnidraw_quota_daily_max": 3}
    plugin.checkin_store = store
    plugin.image_quota = ImageQuotaLink(context, store)
    e = event()
    catalog = [r async for r in plugin.cmd_friend_shop(e)]
    assert catalog[0][0].title == "🐳 小鯨魚白飯小舖"
    assert "準備中" in catalog[0][0].fields[2]["value"]
    from astrbot.api.event import MessageChain
    from astrbot.core.platform.sources.discord.discord_platform_event import DiscordPlatformEvent
    parsed = await DiscordPlatformEvent._parse_to_discord(None, MessageChain(catalog[0]))
    assert len(parsed[3]) == 1 and len(parsed[3][0].fields) == 3
    assert parsed[3][0].to_dict()["title"] == catalog[0][0].title
    from astrbot.api.event import AstrMessageEvent
    monkeypatch.setattr(AstrMessageEvent, "send", AsyncMock())
    transport = object.__new__(DiscordPlatformEvent)
    transport.interaction_followup_webhook = SimpleNamespace(send=AsyncMock())
    await transport.send(MessageChain(catalog[0]))
    transport.interaction_followup_webhook.send.assert_awaited_once()
    assert transport.interaction_followup_webhook.send.await_args.kwargs["embeds"][0].title == catalog[0][0].title
    before = await store.get_profile("123")
    orders = await asyncio.gather(*[collect(plugin.cmd_friend_shop(e, "生圖", "2")) for _ in range(2)])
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
    denied = await collect(plugin.cmd_friend_shop(event("over-cap"), "生圖", "2"))
    assert "上限" in denied[0][0].description
    assert (await store.get_profile("123")).coins == before.coins - 150
    for text in ("0", "-1", "51", "1.5", "abc"):
        denied = await collect(plugin.cmd_friend_shop(event("invalid-" + text), "生圖", text))
        assert denied[0][0].title == "暫時無法購買"
    bought = await collect(plugin.cmd_friend_shop(event("affection-1"), "好感"))
    assert bought[0][0].title == "購買完成"
    assert (await store.get_profile("123")).affection == round(before.affection + 0.1, 2)
    assert (await store.get_profile("123")).coins == before.coins - 250
    denied = await collect(plugin.cmd_friend_shop(event("background-1"), "背景"))
    assert denied[0][0].title == "暫時無法購買"
    e.send.assert_not_called()
    plugin.image_quota.close()


async def collect(generator):
    return [item async for item in generator]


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
