from types import SimpleNamespace
from unittest.mock import AsyncMock
import sqlite3

import pytest

from astrbot_plugin_friend_card.checkin.store import CheckinStore
from astrbot_plugin_friend_card.main import FriendCardPlugin


def test_badge_sources_have_identical_complete_silhouettes():
    from pathlib import Path
    from PIL import Image
    from astrbot_plugin_friend_card.checkin.achievements import FRIEND_ACHIEVEMENTS
    root = Path(__file__).resolve().parents[1]
    alpha = None
    for definition in FRIEND_ACHIEVEMENTS:
        with Image.open(root / "assets/achievements" / (definition["id"] + ".webp")) as image:
            assert image.size == (512, 512)
            channel = image.getchannel("A")
            assert channel.getbbox() == (42, 10, 470, 502)
            if alpha is None:
                alpha = channel.tobytes()
            assert channel.tobytes() == alpha
    template = (root / "templates/checkin_themes/default/banner.html").read_text(encoding="utf-8")
    assert 'class="achievement-frame"' not in template


@pytest.mark.asyncio
async def test_achievement_lifecycle_and_persistence(tmp_path):
    store = CheckinStore(tmp_path)
    store.today_key = lambda: "2026-11-28"
    await store.checkin(user_id="123", username="朋友", bot_name="鯨")
    before = await store.export_snapshot()
    await store.set_patron("123", True)
    for i in range(9):
        await store.count_ciallo("123", str(i), "Ciallo (∠·ω )⌒★ ciallo")
    await store.count_ciallo("123", "8", "ciallo")
    await store.count_ciallo("123", "other", "ciallox")
    row = (await store.achievement_data())["members"][0]
    assert row["patron"] and row["ciallo_count"] == 9 and not row["ciallo"]
    await store.count_ciallo("123", "9", "你好CIALLO！")
    await store.count_ciallo("123", "10", "ciallo")
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET streak_days=10,affection=150,last_checkin_date='2026-11-27' WHERE user_id='123'")
    row = (await store.achievement_data())["members"][0]
    assert row["month_friend"] and row["friendly"] and row["ciallo"]
    assert row["ciallo_count"] == 10
    from astrbot_plugin_friend_card.checkin.achievements import achievement_image, FRIEND_ACHIEVEMENTS
    from jinja2 import Template
    from astrbot_plugin_friend_card.checkin.card import get_checkin_card_template
    plugin = object.__new__(FriendCardPlugin)
    plugin.checkin_store = store
    badges = plugin._friend_card_achievements("123")
    assert len(badges) == 4 and all(b["image"].startswith("data:image/png;base64,") for b in badges)
    html = Template(get_checkin_card_template()).render(friend_achievements=badges)
    assert html.count('class="achievement-badge"') == 4
    assert html.count('<svg class="achievement-slot"') == 1
    assert all(achievement_image(d["id"]) for d in FRIEND_ACHIEVEMENTS)
    store.today_key = lambda: "2026-11-29"
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET affection=149.99 WHERE user_id='123'")
    await store.set_patron("123", False)
    row = (await store.achievement_data())["members"][0]
    assert not row["month_friend"] and not row["friendly"] and not row["patron"] and row["ciallo"]
    assert [b["id"] for b in plugin._friend_card_achievements("123") if b["image"]] == ["ciallo"]
    store = CheckinStore(tmp_path)
    store.today_key = lambda: "2026-11-29"
    row = (await store.achievement_data())["members"][0]
    assert row["ciallo"] and not row["patron"]
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET streak_days=10,last_checkin_date='2026-11-29' WHERE user_id='123'")
    store.favour_bridge = SimpleNamespace(read=lambda uid: 150)
    assert (await store.achievement_data())["members"][0]["friendly"]
    assert (await store.achievement_data())["members"][0]["month_friend"]
    store.favour_bridge = SimpleNamespace(read=lambda uid: 149)
    assert not (await store.achievement_data())["members"][0]["friendly"]
    backup = store._db_path.with_name("checkin.before-manager-v2.sqlite3")
    assert backup.exists()
    exported = await store.export_manager_data()
    assert exported["version"] == 3 and len(exported["ciallo"]) == 10
    after = await store.export_snapshot()
    assert after["records"] == before["records"]
    assert after["achievements"] == before["achievements"]
    assert after["users"][0]["coins"] == before["users"][0]["coins"]


@pytest.mark.asyncio
async def test_ciallo_hook_ignores_bots_and_does_not_send():
    plugin = object.__new__(FriendCardPlugin)
    plugin.checkin_store = SimpleNamespace(count_ciallo=AsyncMock())
    event = SimpleNamespace(message_obj=SimpleNamespace(raw_message=SimpleNamespace(author=SimpleNamespace(bot=True)), message_id="message"),
        get_sender_id=lambda: "123", get_self_id=lambda: "bot", get_group_id=lambda: "channel",
        get_platform_name=lambda: "discord", message_str="ciallo")
    await plugin.track_ciallo(event)
    plugin.checkin_store.count_ciallo.assert_not_called()
    event.message_obj.raw_message.author.bot = False
    await plugin.track_ciallo(event)
    plugin.checkin_store.count_ciallo.assert_awaited_once_with("123", "discord:channel:message", "ciallo")

    # Non-string or None message_str must be ignored without raising TypeError.
    for bad in (None, "", 123):
        event.message_str = bad
        await plugin.track_ciallo(event)
    assert plugin.checkin_store.count_ciallo.await_count == 1


@pytest.mark.asyncio
async def test_count_ciallo_guards_non_string_and_none(tmp_path):
    store = CheckinStore(tmp_path)
    for bad in (None, "", 42, ["ciallo"]):
        await store.count_ciallo("123", "discord:ch:msg1", bad)
    assert (await store.achievement_data())["members"] == []


@pytest.mark.asyncio
async def test_patron_validation(tmp_path):
    store = CheckinStore(tmp_path)
    for uid, enabled in (("", True), (123, True), ("123", "true")):
        with pytest.raises(ValueError):
            await store.set_patron(uid, enabled)


@pytest.mark.asyncio
async def test_upgrade_keeps_v1_records_and_backs_up_before_migration(tmp_path):
    class V1Store(CheckinStore):
        def _init_achievement_schema(self):
            pass
        def _init_achievement_progress_schema(self):
            pass
        def _checkin_badge_order(self, *args):
            pass
    old = V1Store(tmp_path)
    await old.checkin(user_id="123", username="朋友", bot_name="鯨")
    before = await old.export_snapshot()
    current = CheckinStore(tmp_path)
    assert await current.export_snapshot() == before
    with sqlite3.connect(current._db_path.with_name("checkin.before-manager-v2.sqlite3")) as conn:
        assert conn.execute("SELECT version FROM friend_card_manager_schema").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM checkin_records").fetchone()[0] == 1


@pytest.mark.asyncio
async def test_manual_progress_follows_rules_without_changing_balances(tmp_path):
    store = CheckinStore(tmp_path)
    store.today_key = lambda: "2026-11-28"
    await store.checkin(user_id="123", username="朋友", bot_name="鯨")
    before = await store.export_snapshot()
    await store.set_achievement_progress("123", "month_friend", 9)
    assert (await store.achievement_data())["members"][0]["streak_days"] == 9
    assert not (await store.achievement_data())["members"][0]["achievements"]["month_friend"]["unlocked"]
    for i in range(5):
        await store.count_ciallo("123", str(i), "ciallo")
    await store.set_achievement_progress("123", "ciallo", 2)
    await store.count_ciallo("123", "4", "ciallo")
    assert (await store.achievement_data())["members"][0]["ciallo_count"] == 2
    for i in range(5, 13):
        await store.count_ciallo("123", str(i), "ciallo")
    assert (await store.achievement_data())["members"][0]["ciallo"]
    with pytest.raises(ValueError, match="永久"):
        await store.set_achievement_progress("123", "ciallo", 9)
    after = await store.export_snapshot()
    assert {k:v for k,v in after.items() if k != "exported_at"} == {k:v for k,v in before.items() if k != "exported_at"}
    store.today_key = lambda: "2026-11-29"
    await store.checkin(user_id="123", username="朋友", bot_name="鯨")
    assert (await store.achievement_data())["members"][0]["month_friend"]
    store.today_key = lambda: "2026-12-01"
    assert not (await store.achievement_data())["members"][0]["month_friend"]
    await store.checkin(user_id="123", username="朋友", bot_name="鯨")
    assert (await store.achievement_data())["members"][0]["streak_days"] == 1
    for kind, value in (("friendly", 150), ("ciallo", -1), ("month_friend", 11), ("ciallo", True)):
        with pytest.raises(ValueError):
            await store.set_achievement_progress("123", kind, value)
    await store.set_achievement_progress("new", "month_friend", 10)
    assert (await store.achievement_data())["members"][1]["month_friend"]
    assert await store.find_profile("new") is None
    assert store._db_path.with_name("checkin.before-manager-v3.sqlite3").exists()


@pytest.mark.asyncio
async def test_card_packs_badges_in_acquisition_order(tmp_path):
    store = CheckinStore(tmp_path)
    store.now_iso = lambda: "2026-12-05T12:00:00+08:00"
    await store.set_achievement_progress("u", "ciallo", 10)
    await store.set_patron("u", True)
    await store.set_achievement_progress("u", "month_friend", 10)
    plugin = object.__new__(FriendCardPlugin)
    plugin.checkin_store = CheckinStore(tmp_path)

    def displayed():
        return [badge["id"] for badge in plugin._friend_card_achievements("u")]

    assert displayed() == ["ciallo", "patron", "month_friend"]
    await store.set_patron("u", False)
    assert displayed() == ["ciallo", "month_friend"]
    await store.set_patron("u", True)
    assert displayed() == ["ciallo", "month_friend", "patron"]
