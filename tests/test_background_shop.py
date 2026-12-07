import asyncio
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from astrbot_plugin_friend_card.main import FriendCardPlugin
from astrbot_plugin_friend_card.checkin.backgrounds import BACKGROUNDS, background_settings
from astrbot_plugin_friend_card.checkin.background_ui import background_page
from astrbot_plugin_friend_card.checkin.discord_shop import handle_shop_button, shop_message_kwargs
from astrbot_plugin_friend_card.checkin.store import CheckinStore


def plugin_for(store):
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {}
    plugin.checkin_store = store
    return plugin


def event(data=None, message_id="click-0001", private=True):
    return SimpleNamespace(
        get_sender_id=lambda: "123", get_platform_name=lambda: "discord",
        get_button_interaction=lambda: SimpleNamespace(data=data),
        message_obj=SimpleNamespace(message_id=message_id, raw_message=SimpleNamespace(
            followup=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock(),
            message=SimpleNamespace(flags=SimpleNamespace(ephemeral=private)))),
    )


async def funded_store(tmp_path):
    store = CheckinStore(tmp_path)
    await store.get_profile("123")
    await store.add_coins(user_id="123", amount=30000)
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET affection=300,streak_days=30,last_checkin_date=? WHERE user_id='123'", (store.today_key(),))
    return store


@pytest.mark.asyncio
async def test_background_ladder_atomicity_replay_and_permanent_ownership(tmp_path):
    store = await funded_store(tmp_path)
    settings = background_settings(plugin_for(store))
    async def buy(bid, request=None, price=None):
        return await store.background_action(user_id="123", request_id=request or "buy-" + bid,
            background_id=bid, action="buy", settings=settings,
            quoted_price=BACKGROUNDS[bid].price if price is None else price)
    with pytest.raises(ValueError, match="先購買"):
        await buy("platinum")
    with pytest.raises(ValueError, match="售價已更新"):
        await buy("gold", price=499)
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET affection=29.99 WHERE user_id='123'")
    with pytest.raises(ValueError, match="好感度不足"):
        await buy("gold")
    assert await store.find_coins("123") == 30000
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET affection=300 WHERE user_id='123'")
    orders = await asyncio.gather(buy("gold"), buy("gold"))
    assert {r["duplicate"] for r in orders} == {False, True}
    assert await store.find_coins("123") == 29500
    with pytest.raises(ValueError, match="已持有"):
        await buy("gold", request="second-gold")
    for bid in ("platinum", "titanium", "signature", "infinite"):
        await buy(bid)
    assert await store.find_coins("123") == 9000
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET affection=-10,streak_days=0 WHERE user_id='123'")
    store = CheckinStore(tmp_path)
    await store.background_action(user_id="123", request_id="select-owned", background_id="signature", action="select", settings=settings)
    state = await store.background_status("123", settings)
    assert state["current"] == "signature" and "infinite" in state["owned"]
    settings["enabled"] = False
    await store.background_action(user_id="123", request_id="closed-shop-owned", background_id="gold", action="select", settings=settings)
    backup = await store.export_manager_data()
    assert len(backup["owned_backgrounds"]) == 5 and backup["background_selection"][0]["background_id"] == "gold"


@pytest.mark.asyncio
async def test_insufficient_rice_broken_streak_and_ledger_failure_never_charge(tmp_path):
    store = await funded_store(tmp_path)
    settings = background_settings(plugin_for(store))
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET coins=499 WHERE user_id='123'")
    order = dict(user_id="123", request_id="gold-order", background_id="gold", action="buy", settings=settings, quoted_price=500)
    with pytest.raises(ValueError, match="白飯不足"):
        await store.background_action(**order)
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET coins=30000 WHERE user_id='123'")
        conn.execute("CREATE TRIGGER fail_background BEFORE INSERT ON friend_card_operations WHEN NEW.kind='background' BEGIN SELECT RAISE(ABORT,'injected'); END")
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        await store.background_action(**order)
    state = await store.background_status("123", settings)
    assert state["coins"] == 30000 and "gold" not in state["owned"] and state["current"] == "basic"
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("DROP TRIGGER fail_background")
        conn.execute("INSERT INTO friend_card_owned_backgrounds VALUES ('123','signature',6000,?)", (store.now_iso(),))
        conn.execute("UPDATE checkin_users SET last_checkin_date='2000-01-01' WHERE user_id='123'")
    with pytest.raises(ValueError, match="連續簽到"):
        await store.background_action(**(order | {"background_id": "infinite", "quoted_price": 10000}))


@pytest.mark.asyncio
async def test_christmas_free_entitlement_expires_at_local_midnight_and_restores_paid_card(tmp_path, monkeypatch):
    from astrbot_plugin_friend_card.checkin import store as store_module
    class Clock:
        instant = datetime(2026, 12, 31, 15, 59, 59, tzinfo=timezone.utc)
        @classmethod
        def now(cls, zone):
            return cls.instant.astimezone(zone)
    monkeypatch.setattr(store_module, "datetime", Clock)
    store = await funded_store(tmp_path)
    plugin = plugin_for(store)
    settings = background_settings(plugin)
    await store.background_action(user_id="123", request_id="buy-gold", background_id="gold", action="buy", settings=settings, quoted_price=500)
    before = await store.find_coins("123")
    await store.background_action(user_id="123", request_id="select-xmas", background_id="christmas", action="select", settings=settings)
    assert (await store.background_status("123", settings))["current"] == "christmas"
    assert await store.find_coins("123") == before
    record = SimpleNamespace(user_id="123")
    assert (await plugin._prepare_checkin_background(event(), record)).source == "christmas"
    disabled = settings | {"christmas_enabled": False}
    assert (await store.background_status("123", disabled))["current"] == "gold"
    with pytest.raises(ValueError, match="活動已結束"):
        await store.background_action(user_id="123", request_id="disabled-xmas", background_id="christmas", action="select", settings=disabled)
    Clock.instant = datetime(2026, 12, 31, 16, 0, tzinfo=timezone.utc)
    assert (await store.background_status("123", settings))["current"] == "gold"
    assert "christmas" not in (await store.background_status("123", settings))["owned"]
    assert (await plugin._restore_checkin_background(event(), record)).source == "gold"
    with pytest.raises(ValueError, match="活動已結束"):
        await store.background_action(user_id="123", request_id="expired-xmas", background_id="christmas", action="select", settings=settings)
    Clock.instant = datetime(2027, 12, 25, tzinfo=timezone.utc)
    assert "christmas" not in (await store.background_status("123", settings))["owned"]


@pytest.mark.asyncio
async def test_discord_preview_attachment_restrictions_and_private_purchase(tmp_path):
    store = await funded_store(tmp_path)
    plugin = plugin_for(store)
    chain = await background_page(plugin, event(), "gold")
    kwargs = await shop_message_kwargs(chain)
    assert kwargs["embed"].image.url == "attachment://02-gold.webp"
    assert kwargs["files"][0].filename == "02-gold.webp"
    header = kwargs["files"][0].fp.read(12)
    assert header[:4] == b"RIFF" and header[8:] == b"WEBP"
    detail = kwargs["embed"].fields[0].value
    assert "500 白飯" in detail and "好感度 ≥ 30" in detail and "永久持有" in detail
    buy = chain[-2].buttons[0].action.data
    assert buy["op"] == "buy"
    # Old public storefronts and another user's buttons cannot buy.
    for e in (event(buy, private=False), event(buy | {"uid": "456"})):
        await handle_shop_button(plugin, e)
        assert await store.find_coins("123") == 30000
    # A changed price requires the user to preview the updated offer first.
    plugin.config["checkin_background_gold_price"] = 600
    stale = event(buy)
    await handle_shop_button(plugin, stale)
    assert "售價已更新" in stale.message_obj.raw_message.followup.send.await_args.kwargs["embed"].description
    assert await store.find_coins("123") == 30000
    updated = await background_page(plugin, event(), "gold")
    e = event(updated[-2].buttons[0].action.data, "new-gold-order")
    await handle_shop_button(plugin, e)
    assert await store.find_coins("123") == 29400
    assert e.message_obj.raw_message.edit_original_response.await_args.kwargs["files"][0].filename == "02-gold.webp"
    # Previewing later tiers keeps the purchase visible but disabled.
    locked = await background_page(plugin, event(), "infinite")
    assert "須先購買御璽卡" in locked[0].fields[0]["value"]
    assert locked[-2].buttons[0].action.data["disabled"]


@pytest.mark.asyncio
async def test_owned_and_christmas_cards_work_without_external_affection(tmp_path, monkeypatch):
    store = await funded_store(tmp_path)
    monkeypatch.setattr(store, "today_key", lambda: "2026-12-25")
    class OfflineBridge:
        async def bind(self, event):
            from astrbot_plugin_friend_card.checkin.favour_bridge import FavourUnavailableError
            raise FavourUnavailableError("Favour Ultra 尚未就緒")
    store.favour_bridge = OfflineBridge()
    plugin = plugin_for(store)
    for bid in ("basic", "gold", "christmas"):
        chain = await background_page(plugin, event(), bid)
        assert chain[0].image.endswith(BACKGROUNDS[bid].filename)
        if bid == "gold":
            assert "Favour Ultra 尚未就緒" in chain[0].fields[0]["value"]
        if bid == "christmas":
            e = event(chain[-2].buttons[0].action.data)
            await handle_shop_button(plugin, e)
            assert (await store.background_status("123", background_settings(plugin)))["current"] == "christmas"


@pytest.mark.asyncio
async def test_dark_card_render_uses_selected_background_and_tier(tmp_path):
    from PIL import Image
    from astrbot_plugin_friend_card.checkin.local_card import render_card
    store = await funded_store(tmp_path)
    result = await store.checkin(user_id="123", username="測試朋友", bot_name="小鯨魚")
    plugin = plugin_for(store)
    plugin.config["checkin_avatar_enabled"] = False
    from astrbot_plugin_friend_card.checkin.card import CardBackground
    bg = BACKGROUNDS["infinite"]
    data = await plugin._prepare_checkin_card_data(event(), profile=result.profile, record=result.record,
        background=CardBackground(image_path=str(bg.path), mode="shop", source=bg.id), bot_name="小鯨魚")
    assert data["background_dark"] and data["background_tier"] == "無限卡"
    path = Path(render_card(data, (3080, 945)))
    try:
        with Image.open(path) as im:
            assert im.size == (3080, 945) and im.mode == "RGBA"
            assert im.getpixel((1540, 472))[3] == 0
            assert max(im.getpixel((750, 130))[:3]) < 100
    finally:
        path.unlink()


@pytest.mark.asyncio
async def test_background_purchase_uses_external_numeric_affection_not_local_balance(tmp_path, monkeypatch):
    from test_favour_bridge import FavourDBManager
    from astrbot_plugin_friend_card.checkin import favour_bridge
    db = FavourDBManager(tmp_path / "favour")
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("CREATE TABLE favour_records (id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, session_id TEXT NOT NULL, favour REAL NOT NULL, relationship TEXT NOT NULL DEFAULT '', is_unique BOOLEAN NOT NULL DEFAULT 0, username TEXT NOT NULL DEFAULT '', created_at DATETIME, updated_at DATETIME, last_interaction DATETIME)")
    await db.init_db()
    await db.update_favour("123", "大肥魚:123", favour=29)
    star = SimpleNamespace(db_manager=db, default_favour=0)
    monkeypatch.setattr(favour_bridge, "_default", None)
    bridge = favour_bridge.FavourBridge(SimpleNamespace(get_registered_star=lambda _: SimpleNamespace(star_cls=star, activated=True)))
    store = CheckinStore(tmp_path / "card", bridge)
    await store.get_profile("123")
    await store.add_coins(user_id="123", amount=1000)
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET affection=300 WHERE user_id='123'")
    settings = background_settings(plugin_for(store))
    order = dict(user_id="123", request_id="external-gold", background_id="gold", action="buy", settings=settings, quoted_price=500)
    with pytest.raises(ValueError, match="好感度不足"):
        await store.background_action(**order)
    await db.update_favour("123", "大肥魚:123", favour=30)
    assert (await store.background_action(**order))["coins"] == 500
    assert bridge.read("123") == 30


@pytest.mark.asyncio
async def test_preview_never_buys_and_locked_purchase_button_stays_visible(tmp_path):
    store = await funded_store(tmp_path)
    plugin = plugin_for(store)
    before = await store.export_manager_data()
    for bid in BACKGROUNDS:
        click = event({"uid": "123", "page": 2, "action": "background", "op": "preview", "bid": bid})
        await handle_shop_button(plugin, click)
    assert await store.find_coins("123") == 30000
    assert await store.export_manager_data() == before
    locked = await shop_message_kwargs(await background_page(plugin, event(), "infinite"))
    purchase = [b for b in locked["view"].children if "購買" in b.label]
    assert len(purchase) == 1 and purchase[0].disabled
    ready = await shop_message_kwargs(await background_page(plugin, event(), "gold"))
    purchase = [b for b in ready["view"].children if "購買" in b.label]
    assert len(purchase) == 1 and not purchase[0].disabled
