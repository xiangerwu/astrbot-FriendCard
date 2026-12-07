"""Exercise factory operations with the same persisted wallet as shop/check-in."""
import asyncio
import json
import sqlite3
from datetime import datetime, timedelta

import pytest
from astrbot_plugin_friend_card.checkin.store import CheckinStore


@pytest.mark.asyncio
async def test_manager_farm_projection_keeps_existing_state_and_wallet_unchanged(tmp_path):
    store = CheckinStore(tmp_path)
    now = datetime.fromisoformat("2026-12-05T23:59:59+08:00")
    store.now_iso = lambda: now.isoformat()
    await store.get_profile("u")
    await store.add_coins(user_id="u", amount=5)
    await store.factory_action("u", "first-field", "buy", 0)
    before = store._db_path.read_bytes()

    now += timedelta(seconds=1)
    members = await store.factory_manager_data()
    assert [(row["user_id"], row["last"], row["coins"]) for row in members] == [
        ("u", int(now.timestamp()), 0),
    ]
    assert store._db_path.read_bytes() == before


@pytest.mark.asyncio
async def test_status_view_is_live_and_read_only_then_next_action_settles(tmp_path):
    store = CheckinStore(tmp_path)
    now = datetime.fromisoformat("2026-12-05T10:00:00+08:00")
    store.now_iso = lambda: now.isoformat()
    store.today_key = lambda: now.date().isoformat()
    await store.checkin(user_id="u", username="農夫", bot_name="鯨")
    await store.factory_action("u", "field", "buy", 0)
    start = int(now.timestamp())
    before = store._db_path.read_bytes()

    now += timedelta(hours=6)
    traced_sql = []
    orig_connect = store._connect

    def traced_connect():
        conn = orig_connect()
        conn.set_trace_callback(traced_sql.append)
        return conn

    store._connect = traced_connect
    try:
        viewed = await store.factory_status("u")
    finally:
        store._connect = orig_connect

    assert not any(
        any(tok in sql.upper() for tok in ("BEGIN IMMEDIATE", "INSERT", "UPDATE", "DELETE", "REPLACE"))
        for sql in traced_sql
    )
    assert viewed["last"] == int(now.timestamp()) > start
    assert viewed["stock"]["field"] > 0
    assert store._db_path.read_bytes() == before
    with sqlite3.connect(store._db_path) as conn:
        saved = json.loads(conn.execute("SELECT state FROM friend_card_factories WHERE user_id='u'").fetchone()[0])
    assert saved["last"] == start

    acted = await store.factory_action("u", "train", "buy", 1)
    assert acted["last"] == viewed["last"] and acted["stock"] == viewed["stock"]


@pytest.mark.asyncio
async def test_factory_wallet_restart_and_receipts(tmp_path):
    store = CheckinStore(tmp_path)
    now = datetime.fromisoformat("2026-12-05T10:00:00+08:00")
    store.now_iso = lambda: now.isoformat()
    store.today_key = lambda: now.date().isoformat()
    await store.checkin(user_id="a", username="農夫", bot_name="鯨")
    initial = await store.find_coins("a")
    empty = await store.factory_status("a")
    assert empty["levels"] == [0] * 9
    assert (await store.factory_status("b"))["coins"] == 0
    with pytest.raises(ValueError, match="農田"):
        await store.factory_action("a", "wrong-station", "buy", 1)
    for i in range(9):
        request = ("a", f"new-{i}", "buy", i)
        bought = await store.factory_action(*request, expected_level=0, expected_price=5)
        repeat = await store.factory_action(*request, expected_level=0, expected_price=5)
        assert bought["levels"][i] == 1 and repeat["duplicate"]
    assert (await store.find_profile("a")).daily_rice_production == 1
    now += timedelta(hours=26)
    snapshot = await store.factory_status("a")
    assert snapshot["daily_production"] == 0
    await store.checkin(user_id="a", username="農夫", bot_name="鯨")
    assert (await store.find_profile("a")).daily_rice_production == 1
    assert bought["coins"] == initial - 45
    fresh = CheckinStore(tmp_path)
    fresh.now_iso = store.now_iso
    assert (await fresh.factory_status("a"))["levels"] == [1] * 9
    assert (await fresh.factory_action("a", "new-0", "buy", 0))["duplicate"]

    # Seed a two-day harvest to isolate settlement/currency boundaries from production speed.
    with sqlite3.connect(store._db_path) as conn:
        state = json.loads(conn.execute("SELECT state FROM friend_card_factories WHERE user_id='a'").fetchone()[0])
        state["pending"] = 100
        conn.execute("UPDATE friend_card_factories SET state=? WHERE user_id='a'", (json.dumps(state),))
    before = await store.find_coins("a")
    first, repeat = await asyncio.gather(
        store.factory_action("a", "first-claim", "claim", 53),
        fresh.factory_action("a", "first-claim", "claim", 53))
    assert sorted([first["duplicate"], repeat["duplicate"]]) == [False, True]
    assert first["net"] == 50
    with pytest.raises(ValueError, match="手續費已更新"):
        await store.factory_action("a", "stale", "claim", 30, expected_fee=1)
    assert await store.find_coins("a") == before + 50
    second = await store.factory_action("a", "rest", "claim")
    assert second["fee"] == 9 and second["coins"] == before + 88 and second["claimed"] == 100
    with pytest.raises(ValueError, match="目前可領 0"):
        await store.factory_action("a", "empty", "claim")
    now += timedelta(days=1)
    assert (await store.factory_status("a"))["claimed"] == 0


@pytest.mark.asyncio
async def test_factory_upgrades_maintenance_and_freshness(tmp_path):
    store = CheckinStore(tmp_path)
    now = datetime.fromisoformat("2026-12-05T23:00:00+08:00")
    store.now_iso = lambda: now.isoformat()
    await store.get_profile("p")
    await store.add_coins(user_id="p", amount=100)
    async def buy(key, action, station=None, **kwargs):
        return await store.factory_action("p", key, action, station, **kwargs)
    await buy("field", "buy", 0)
    await buy("cook", "buy", 8)
    await buy("field2", "upgrade", 0, expected_level=1)
    with pytest.raises(ValueError, match="等級已更新"):
        await buy("bad-level", "upgrade", 0, expected_level=1)
    paid = await buy("power", "maintain")
    assert paid["maintained_until"] == int(now.timestamp()) + 86400
    assert (await buy("power", "maintain"))["duplicate"]
    with pytest.raises(ValueError, match="無須再繳"):
        await buy("power-again", "maintain")
    assert (await buy("ice", "preserve"))["preserved"]
    with pytest.raises(ValueError, match="已經保鮮"):
        await buy("again", "preserve")
    before = await store.find_coins("p")
    with pytest.raises(ValueError, match="價格已更新"):
        await buy("bad-price", "upgrade", 8, expected_price=10)
    upgraded = await buy("cook2", "upgrade", 8, expected_price=14)
    assert upgraded["coins"] == before - 14
    with pytest.raises(ValueError, match="解鎖"):
        await buy("recipe", "recipe", 1)
    now += timedelta(hours=1)
    result = await store.factory_status("p")
    assert not result["preserved"] and result["maintained"]
    now += timedelta(hours=23)
    assert not (await store.factory_status("p"))["maintained"]
    await store.spend_coins(user_id="p", cost=await store.find_coins("p"))
    with pytest.raises(ValueError, match="白飯不足"):
        await buy("renew", "maintain")
    assert not (await store.factory_status("p"))["maintained"]
    await store.add_coins(user_id="p", amount=1)
    renewed = await buy("renew", "maintain")
    assert renewed["coins"] == 0 and renewed["maintained_until"] == int(now.timestamp()) + 86400
