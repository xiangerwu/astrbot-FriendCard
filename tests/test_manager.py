import asyncio
from io import BytesIO
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

from PIL import Image
import pytest
from quart import Quart
from werkzeug.datastructures import FileStorage

from astrbot_plugin_friend_card.checkin import favour_bridge
from astrbot_plugin_friend_card.checkin.manager_api import ManagerApi, PLUGIN
from astrbot_plugin_friend_card.checkin.store import CheckinStore
from test_favour_bridge import FavourDBManager


@pytest.mark.asyncio
async def test_local_shop_and_rice_adjustments_are_atomic_and_idempotent(tmp_path):
    store = CheckinStore(tmp_path)
    await store.checkin(user_id="123", username="朋友", bot_name="鯨")
    await store.add_coins(user_id="123", amount=1000)
    before = await store.get_profile("123")
    order = dict(user_id="123", request_id="purchase-001", kind="affection", price=100)
    results = await asyncio.gather(store.balance_operation(**order), store.balance_operation(**order))
    assert sorted(r["duplicate"] for r in results) == [False, True]
    after = await store.get_profile("123")
    assert after.coins == before.coins - 100
    assert after.affection == round(before.affection + 1, 2)
    with pytest.raises(ValueError, match="白飯不足"):
        await store.balance_operation(user_id="123", request_id="rice-underflow", kind="rice", rice_delta=-10000)
    assert (await store.get_profile("123")).coins == after.coins
    adjust = dict(user_id="123", request_id="rice-adjustment", kind="rice", rice_delta=20)
    await store.balance_operation(**adjust)
    assert (await store.balance_operation(**adjust))["duplicate"]
    assert (await store.get_profile("123")).coins == after.coins + 20
    assert len((await store.manager_data())["operations"]) == 2
    assert store._db_path.with_name("checkin.before-manager-v1.sqlite3").exists()


@pytest.mark.asyncio
async def test_favour_purchase_rolls_back_on_cap_and_post_grant_failure(tmp_path, monkeypatch):
    db = FavourDBManager(tmp_path / "favour")
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("CREATE TABLE favour_records (id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, session_id TEXT NOT NULL, favour REAL NOT NULL, relationship TEXT NOT NULL DEFAULT '', is_unique BOOLEAN NOT NULL DEFAULT 0, username TEXT NOT NULL DEFAULT '', created_at DATETIME, updated_at DATETIME, last_interaction DATETIME)")
    await db.init_db()
    await db.update_favour("123", "大肥魚:123", favour=999.9)
    star = SimpleNamespace(db_manager=db, min_favour_value=-200, max_favour_value=1000, default_favour=0)
    monkeypatch.setattr(favour_bridge, "_default", None)
    bridge = favour_bridge.FavourBridge(SimpleNamespace(get_registered_star=lambda _: SimpleNamespace(star_cls=star, activated=True)))
    store = CheckinStore(tmp_path / "card", bridge)
    await store.get_profile("123")
    await store.add_coins(user_id="123", amount=4000)
    order = dict(user_id="123", request_id="cap-order-001", kind="affection", price=100)
    with pytest.raises(ValueError, match="上限"):
        await store.balance_operation(**order)
    assert bridge.read("123") == 999.9
    assert (await store.get_profile("123")).coins == 4000
    await db.update_favour("123", "大肥魚:123", favour=299.5)
    with pytest.raises(ValueError, match="300"):
        await store.balance_operation(**order)
    assert bridge.read("123") == 299.5
    await db.update_favour("123", "大肥魚:123", favour=299)
    grant = bridge.grant
    def fail_after_grant(*args):
        grant(*args)
        raise RuntimeError("injected write failure")
    monkeypatch.setattr(bridge, "grant", fail_after_grant)
    with pytest.raises(RuntimeError):
        await store.balance_operation(**order)
    assert bridge.read("123") == 299
    assert (await store.get_profile("123")).coins == 4000
    monkeypatch.setattr(bridge, "grant", grant)
    result = await store.balance_operation(**order)
    assert result["coins"] == 1000 and bridge.read("123") == 300
    assert (await store.balance_operation(**order))["duplicate"]


@pytest.mark.asyncio
async def test_manager_api_validates_settings_uploads_and_balances(tmp_path):
    class Config(dict):
        def save_config(self):
            self.saved = True
    config = Config(checkin_basic={"checkin_enabled": True})
    store = CheckinStore(tmp_path)
    await store.checkin(user_id="123", username="<script>朋友</script>", bot_name="鯨")
    context = SimpleNamespace(registered_web_apis=[], _star_manager=SimpleNamespace(reload=AsyncMock(return_value=(True, None))), get_registered_star=lambda _: SimpleNamespace(name=PLUGIN))
    context.register_web_api = lambda *args: context.registered_web_apis.append(args)
    from astrbot_plugin_friend_card.main import FriendCardPlugin
    plugin = object.__new__(FriendCardPlugin)
    plugin.checkin_store, plugin.config, plugin.context, plugin.data_dir = store, config, context, tmp_path
    api = ManagerApi(plugin)
    api.register()
    app = Quart(__name__)
    for index, (route, handler, methods, _) in enumerate(context.registered_web_apis):
        app.add_url_rule(route, str(index), handler, methods=methods)
    client = app.test_client()
    prefix = f"/{PLUGIN}"
    before = await store.export_manager_data()
    catalog = await (await client.get(prefix + "/background/catalog")).get_json()
    assert len(catalog["backgrounds"]) == 7
    gold = next(b for b in catalog["backgrounds"] if b["id"] == "gold")
    assert gold["price"] == 500 and "30" in gold["restriction"]
    import base64
    with Image.open(BytesIO(base64.b64decode(gold["image"].split(",", 1)[1]))) as image:
        assert image.size == (720, 240)
    farm = await (await client.get(prefix + "/farm")).get_json()
    assert len(farm["stations"]) == 9 and farm["members"][0]["levels"] == [0] * 9
    dashboard = (Path(__file__).parents[1] / "pages/dashboard/app.js").read_text(encoding="utf-8")
    assert 'action: "maintain"' not in dashboard and "member.maintenance_cost" not in dashboard
    assert 'action: "claim"' in dashboard and "factory_maintain" in dashboard
    assert await store.export_manager_data() == before  # Viewing never purchases or creates land.
    coins = await store.find_coins("123")
    order = {"user_id": "123", "request_id": "manager-farm-first", "action": "buy", "value": 0,
             "expected_level": 0, "expected_price": 5}
    assert (await client.post(prefix + "/farm/action", json=order | {"expected_price": 4})).status_code == 400
    assert await store.find_coins("123") == coins
    for _ in range(2):
        assert (await client.post(prefix + "/farm/action", json=order)).status_code == 200
    assert await store.find_coins("123") == coins - 5
    farm = await (await client.get(prefix + "/farm")).get_json()
    assert farm["members"][0]["levels"][0] == 1
    for change in ({"expected_level": True}, {"user_id": None}, {"action": "reset"},
                   {"action": "maintain"}, {"expected_price": None}):
        assert (await client.post(prefix + "/farm/action", json=order | change)).status_code == 400
    response = await client.post(prefix + "/achievements/patron", json={"user_id": "123", "enabled": True})
    assert response.status_code == 200
    response = await client.get(prefix + "/achievements")
    assert (await response.get_json())["members"][0]["patron"] is True
    response = await client.post(prefix + "/achievements/progress", json={"user_id": "123", "achievement": "ciallo", "value": 9})
    assert response.status_code == 200
    response = await client.get(prefix + "/achievements")
    assert (await response.get_json())["members"][0]["ciallo_count"] == 9
    response = await client.post(prefix + "/achievements/progress", json={"user_id": "123", "achievement": "friendly", "value": 150})
    assert response.status_code == 400
    response = await client.post(prefix + "/achievements/member", json={"user_id": "123", "achievement": "patron", "value": False})
    assert response.status_code == 200
    response = await client.post(prefix + "/achievements/member", json={"user_id": "123", "achievement": "ciallo", "value": 8})
    assert response.status_code == 200
    response = await client.get(prefix + "/achievements")
    achievements = (await response.get_json())["members"][0]["achievements"]
    assert achievements["patron"] == {"value": False, "unlocked": False}
    assert achievements["ciallo"] == {"value": 8, "unlocked": False}
    for achievement in ("friendly", "unknown"):
        response = await client.post(prefix + "/achievements/member", json={"user_id": "123", "achievement": achievement, "value": 150})
        assert response.status_code == 400
    response = await client.post(prefix + "/achievements/patron", json={"user_id": "123", "enabled": "true"})
    assert response.status_code == 400
    response = await client.get(prefix + "/manager")
    assert (await response.get_json())["members"][0]["username"] == "<script>朋友</script>"
    invalid = await client.post(prefix + "/settings/update", json={"groups": {"checkin_shop": {"checkin_affection_price": -1}}})
    assert invalid.status_code == 400 and not getattr(config, "saved", False)
    for end in ("2026-12-30", "2026-12-32", "20261231", "bad-date"):
        invalid = await client.post(prefix + "/settings/update", json={"groups": {"checkin_shop": {"checkin_christmas_end": end}}})
        assert invalid.status_code == 400 and not getattr(config, "saved", False)
    for fields in ({"checkin_rice_min": 101}, {"checkin_affection_max": 0.01}, {"checkin_affection_min": 0.123}, {"checkin_rice_max": -1}):
        invalid = await client.post(prefix + "/settings/update", json={"groups": {"checkin_basic": fields}})
        assert invalid.status_code == 400 and not getattr(config, "saved", False)
    for zone in ("Invalid/Zone", "", "../UTC"):
        invalid = await client.post(prefix + "/settings/update", json={"groups": {"general": {"checkin_shop_timezone": zone}}})
        assert invalid.status_code == 400 and not getattr(config, "saved", False)
    settings = await (await client.get(prefix + "/settings")).get_json()
    assert settings["values"]["general"]["checkin_shop_timezone"] == "Asia/Taipei"
    valid = await client.post(prefix + "/settings/update", json={"groups": {"checkin_shop": {"checkin_affection_price": 150, "checkin_background_gold_price": 500, "checkin_christmas_end": "2026-12-31"}, "general": {"checkin_shop_timezone": "Asia/Taipei"}, "checkin_basic": {"checkin_rice_min": 77, "checkin_rice_max": 77, "checkin_affection_min": 1.23, "checkin_affection_max": 1.23}}})
    assert valid.status_code == 200 and config["checkin_shop"]["checkin_affection_price"] == 150
    assert config["general"]["checkin_shop_timezone"] == "Asia/Taipei"
    assert config["checkin_shop"]["checkin_christmas_end"] == "2026-12-31"
    assert config["checkin_basic"]["checkin_affection_max"] == 1.23
    context._star_manager.reload.assert_awaited_once_with(PLUGIN)
    assert (await client.post(prefix + "/rice/update", json={"user_id": "123", "delta": "10", "request_id": "invalid-delta"})).status_code == 400
    invalid_file = FileStorage(stream=BytesIO(b"not image"), filename="bad.png", content_type="image/png")
    assert (await client.post(prefix + "/background/upload", files={"file": invalid_file})).status_code == 400
    raw = BytesIO()
    Image.new("RGB", (20, 20), "blue").save(raw, format="PNG")
    raw.seek(0)
    result = await client.post(prefix + "/background/upload", files={"file": FileStorage(stream=raw, filename="海洋.png", content_type="image/png")})
    uploaded = await result.get_json()
    assert result.status_code == 200 and uploaded["draft_only"]
    result = await client.post(prefix + "/background/update", json={"id": uploaded["id"], "name": "海洋背景", "price": 300})
    assert result.status_code == 200
    assert (await store.manager_data())["backgrounds"][0]["price"] == 300
    assert len(list((tmp_path / "background_drafts").glob("*.png"))) == 1
    api.unregister()
    assert context.registered_web_apis == []


def test_image_quota_links_only_active_generation_plugin():
    from astrbot_plugin_friend_card.checkin.image_quota import quota_status, PLUGIN
    from unittest.mock import Mock
    manager = SimpleNamespace(is_daily_limit_enabled=lambda: True, get_daily_limit=lambda: 8)
    context = SimpleNamespace(get_registered_star=Mock(return_value=SimpleNamespace(activated=True, star_cls=SimpleNamespace(usage_manager=manager))))
    assert not quota_status(context, False)["connected"]
    context.get_registered_star.assert_not_called()
    assert quota_status(context, True)["daily_limit"] == 8
    context.get_registered_star.assert_called_once_with(PLUGIN)
    context.get_registered_star.return_value.activated = False
    assert not quota_status(context, True)["connected"]

@pytest.mark.asyncio
async def test_affection_purchase_limits_and_prices(tmp_path):
    store = CheckinStore(tmp_path)
    await store.get_profile("u")
    await store.add_coins(user_id="u", amount=100000)
    store.now_iso = lambda: "2026-12-05T23:59:59+08:00"
    async def buy(key, quote=None):
        return await store.balance_operation(user_id="u", request_id="purchase-" + str(key),
                                             kind="affection", price=200, quoted_price=quote)
    for i in range(20):
        await buy(i)
    assert (await buy(19))["duplicate"]
    with pytest.raises(ValueError, match="20"):
        await buy(20)
    store.now_iso = lambda: "2026-12-06T00:00:00+08:00"
    for current, price in [(150, 200), (150.01, 1000), (199.99, 1000), (200, 1500),
                           (249.99, 1500), (250, 3000), (299, 3000)]:
        with sqlite3.connect(store._db_path) as conn:
            conn.execute("UPDATE checkin_users SET affection=? WHERE user_id='u'", (current,))
        before = await store.find_coins("u")
        with pytest.raises(ValueError, match="售價"):
            await buy(current, price + 1)
        result = await buy(current, price)
        assert result["coins"] == before - price
        assert result["affection"] == round(current + 1, 2)
    with pytest.raises(ValueError, match="300"):
        await buy("overcap")
    assert await store.find_coins("u") == result["coins"]
