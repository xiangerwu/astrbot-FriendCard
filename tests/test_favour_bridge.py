import asyncio
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from astrbot_plugin_friend_card.checkin.store import CheckinStore
from astrbot_plugin_friend_card.checkin import favour_bridge as module
from astrbot_plugin_friend_card.checkin.favour_bridge import FavourBridge
from astrbot_plugin_friend_card.checkin.rules import affection_level
from datetime import datetime


class FavourDBManager:
    """External-plugin boundary: SQLite schema/read access, no reward logic."""
    def __init__(self, root, *_):
        root.mkdir(parents=True)
        self.db_path = root / "favour.db"

    async def init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("CREATE UNIQUE INDEX favour_identity ON favour_records(user_id, session_id)")

    async def update_favour(self, uid, sid, *, favour):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("INSERT INTO favour_records(user_id,session_id,favour) VALUES (?,?,?) ON CONFLICT(user_id,session_id) DO UPDATE SET favour=excluded.favour", (uid,sid,favour))
        return True

    async def get_favour(self, uid, sid):
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT favour,updated_at FROM favour_records WHERE user_id=? AND session_id=?", (uid,sid)).fetchone()
        return SimpleNamespace(favour=row[0], updated_at=datetime.fromisoformat(row[1]) if row[1] else None) if row else None



@pytest.mark.asyncio
async def test_decimal_master_duplicate_and_rollback(tmp_path):
    db = FavourDBManager(tmp_path / "favour", -200, 1000)
    # Exercise the deployed SQLite INTEGER-affinity table without rebuilding it.
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("CREATE TABLE favour_records (id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, session_id TEXT NOT NULL, favour INTEGER NOT NULL, relationship TEXT NOT NULL DEFAULT '', is_unique BOOLEAN NOT NULL DEFAULT 0, username TEXT NOT NULL DEFAULT '', created_at DATETIME, updated_at DATETIME, last_interaction DATETIME)")
    await db.init_db()
    uid = "123456789"
    sid = f"大肥魚:{uid}"
    assert await db.update_favour(uid, sid, favour=-12.25)
    assert await db.update_favour(uid, f"webchat:{uid}", favour=88.75)
    star = SimpleNamespace(db_manager=db, min_favour_value=-200, max_favour_value=1000, default_favour=0,
        favour_levels=[{"min": -200, "max": -1, "name": "反感"}, {"min": 0, "max": 1000, "name": "一般"}],
        _get_session_id=lambda event, target_uid: event.unified_msg_origin.split(":")[0] + ":" + target_uid)
    context = SimpleNamespace(get_registered_star=lambda name: SimpleNamespace(star_cls=star, activated=True))
    old_default = module._default
    bridge = FavourBridge(context)
    event = SimpleNamespace(get_sender_id=lambda: uid, unified_msg_origin="大肥魚:GroupMessage:123")
    token = await bridge.bind(event)
    try:
        store = CheckinStore(tmp_path / "getpx", bridge)
        args = dict(user_id=uid, username="測試", bot_name="測試機器人")
        first, repeated = await asyncio.gather(store.checkin(**args), store.checkin(**args))
        assert first.duplicate is False and repeated.duplicate is True
        reward = first.record.affection_reward
        assert 0.05 <= reward <= 0.5
        assert (await db.get_favour(uid, sid)).favour == round(-12.25 + reward, 2)
        assert (await db.get_favour(uid, sid)).updated_at.tzinfo is None
        assert (await db.get_favour(uid, f"webchat:{uid}")).favour == 88.75
        assert (await store.get_profile(uid)).affection == round(-12.25 + reward, 2)
        assert affection_level(-0.05)["name"] == "反感"
        with sqlite3.connect(store._db_path) as conn:
            assert conn.execute("SELECT affection FROM checkin_users WHERE user_id=?", (uid,)).fetchone()[0] == 0
        coins = first.profile.coins
        assert repeated.profile.coins == coins
        assert bridge.reward_for_record(uid, first.record.date_key, reward) == reward
        restarted = CheckinStore(tmp_path / "getpx", bridge)
        assert (await restarted.checkin(**args)).duplicate
        assert bridge.read(uid) == round(-12.25 + reward, 2)
        assert db.db_path.with_name(db.db_path.name + ".before-friend-card-v1.bak").exists()
        # A failure after changing the master must roll back both databases.
        original_grant = bridge.grant
        def fail_after_grant(*args):
            original_grant(*args)
            raise RuntimeError("injected transaction failure")
        balance = bridge.read(uid)
        with patch.object(store, "today_key", return_value="2099-01-02"), patch.object(bridge, "grant", side_effect=fail_after_grant):
            with pytest.raises(RuntimeError):
                await store.checkin(**args)
        assert bridge.read(uid) == balance
        assert (await store.get_profile(uid)).coins == coins
        # A later Favour change is reflected immediately, without copying it back.
        assert await db.update_favour(uid, sid, favour=-0.05)
        assert (await store.get_profile(uid)).affection == -0.05
        assert await db.update_favour(uid, sid, favour=999.98)
        with patch.object(store, "today_key", return_value="2099-01-02"):
            capped = await store.checkin(**args)
        assert capped.record.affection_reward == 0.02
        assert bridge.read(uid) == 1000
    finally:
        module._active.reset(token)
        module._default = old_default




def test_pre_bridge_checkin_is_not_presented_as_favour_reward(tmp_path):
    path = tmp_path / "before.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE checkin_records (user_id TEXT, date_key TEXT)")
        conn.execute("INSERT INTO checkin_records VALUES ('123', '2026-11-25')")
    bridge = FavourBridge.__new__(FavourBridge)
    bridge.checkin_backup = path
    assert bridge.reward_for_record('123', '2026-11-25', 1.2) == 0
    assert bridge.reward_for_record('123', '2026-11-26', 0.25) == 0.25


@pytest.mark.asyncio
@pytest.mark.parametrize("external", [False, True])
async def test_configured_rewards_reach_balance_card_preview_and_survive_reload(tmp_path, monkeypatch, external):
    from astrbot_plugin_friend_card.main import FriendCardPlugin
    from astrbot_plugin_friend_card.checkin.card import build_checkin_card_data
    monkeypatch.setattr(module, "_default", None)
    bridge = None
    if external:
        db = FavourDBManager(tmp_path / "favour")
        with sqlite3.connect(db.db_path) as conn:
            conn.execute("CREATE TABLE favour_records (user_id TEXT,session_id TEXT,favour REAL,relationship TEXT,is_unique BOOLEAN,username TEXT,created_at TEXT,updated_at TEXT,last_interaction TEXT)")
        await db.init_db()
        await db.update_favour("123", "大肥魚:123", favour=63)
        star = SimpleNamespace(db_manager=db, min_favour_value=-200, max_favour_value=1000, default_favour=0, favour_levels=[])
        bridge = FavourBridge(SimpleNamespace(get_registered_star=lambda _: SimpleNamespace(activated=True, star_cls=star)))
    store = CheckinStore(tmp_path / "card", bridge, coin_range=(77, 77), affection_range=(1.23, 1.23))
    profile = await store.get_profile("123")
    plugin = object.__new__(FriendCardPlugin)
    plugin.checkin_store = store
    preview = plugin._build_checkin_preview_record(profile=profile, date_key=store.today_key(), now=store.now_iso(), username="test", bot_name="test")
    assert (preview.coins_reward, preview.affection_reward) == (77, 1.23)
    result = await store.checkin(user_id="123", username="test", bot_name="test")
    assert result.profile.coins == profile.coins + 77
    assert result.profile.affection == round(profile.affection + 1.23, 2)
    card = build_checkin_card_data(profile=result.profile, record=result.record, bot_name="test")
    assert card["coins_reward"] == 77 and card["affection_reward_label"] == "1.23"
    if external:
        assert bridge.read("123") == result.profile.affection
    changed = CheckinStore(tmp_path / "card", bridge, coin_range=(88, 88), affection_range=(0.2, 0.2))
    duplicate = await changed.checkin(user_id="123", username="test", bot_name="test")
    assert duplicate.duplicate and duplicate.profile.coins == result.profile.coins
    assert duplicate.record.affection_reward == 1.23
    if external:
        star.max_favour_value = round(result.profile.affection + 0.07, 2)
    with patch.object(changed, "today_key", return_value="2099-01-01"):
        tomorrow = await changed.checkin(user_id="123", username="test", bot_name="test")
    assert tomorrow.record.coins_reward == 88
    assert tomorrow.record.affection_reward == (0.07 if external else 0.2)
    card = build_checkin_card_data(profile=tomorrow.profile, record=tomorrow.record, bot_name="test")
    assert card["affection_reward_label"] == ("0.07" if external else "0.20")


def test_random_reward_ranges_include_caps_and_zero():
    from astrbot_plugin_friend_card.checkin.rules import daily_reward
    samples = [daily_reward(str(uid), "2026-11-26", 1, False, (70, 80), (1.01, 1.05)) for uid in range(100)]
    assert {row[2] for row in samples} == set(range(70, 81))
    assert {row[5] for row in samples} == {1.01, 1.02, 1.03, 1.04, 1.05}
    boosted = daily_reward("123", "2026-11-26", 365, True, (70, 80), (1.01, 1.05))
    assert boosted[2] == 80 and boosted[5] == 1.05
    assert daily_reward("123", "2026-11-26", 365, True, (0, 0), (0, 0)) == (0, 0, 0, 0, 0, 0)
