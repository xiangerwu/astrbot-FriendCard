"""Use Favour Ultra's existing records as the only live affection balance."""
from contextlib import closing
from contextvars import ContextVar
from functools import wraps
from datetime import datetime
import inspect
import hashlib
from pathlib import Path
import sqlite3

_active = ContextVar("friend_card_favour_context", default=None)
_default = None


def create_affection_bridge(context, source, provider="Favour Ultra"):
    """Choose an explicit balance owner; a failed external link never falls back."""
    global _default
    if source == "自己":
        _default = None
        return None
    if source != "搭配其他插件" or provider != "Favour Ultra":
        raise ValueError("好感度來源無效；外部插件目前支援 Favour Ultra")
    return FavourBridge(context)


class FavourBridge:
    def __init__(self, context):
        global _default
        self.context = context
        _default = self

    def plugin(self):
        metadata = self.context.get_registered_star("astrbot_plugin_Favour_Ultra")
        plugin = getattr(metadata, "star_cls", None)
        if not plugin or not getattr(metadata, "activated", False):
            raise RuntimeError("Favour Ultra 尚未就緒，請稍後再試")
        return plugin

    @property
    def db_path(self):
        return Path(self.plugin().db_manager.db_path)

    def scope(self, user_id):
        state = _active.get()
        if state and state[0] is self:
            _, event, initial = state
            base = initial if str(user_id) == str(event.get_sender_id()) else self.plugin().default_favour
            return self.plugin()._get_session_id(event, target_uid=str(user_id)) or "global", base
        # The management page has no message event; it manages the requested master adapter.
        return f"大肥魚:{user_id}", self.plugin().default_favour

    async def bind(self, event):
        plugin = self.plugin()
        uid = str(event.get_sender_id())
        sid = plugin._get_session_id(event, target_uid=uid)
        record = await plugin.db_manager.get_favour(uid, sid)
        initial = record.favour if record else await plugin._get_initial_favour(event)
        return _active.set((self, event, initial))

    def read(self, user_id):
        sid, initial = self.scope(user_id)
        with closing(sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True)) as conn:
            row = conn.execute("SELECT favour FROM favour_records WHERE user_id=? AND session_id=?", (str(user_id), sid)).fetchone()
        return round(float(row[0] if row else initial), 2)

    def prepare(self, checkin_path):
        self.checkin_backup = Path(checkin_path).with_name(Path(checkin_path).name + ".before-friend-card-v1.bak")
        # Snapshot both databases before enabling the bridge; never overwrite this backup.
        for path in (Path(checkin_path), self.db_path):
            if not path.exists():
                continue
            backup = path.with_name(path.name + ".before-friend-card-v1.bak")
            if backup.exists():
                continue
            if path.stat().st_size > 100_000_000:
                raise RuntimeError("資料庫備份超過 100 MB，需先確認備份方式")
            with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(backup)) as dst:
                src.backup(dst)

    def reward_for_record(self, user_id, date_key, reward):
        if not self.checkin_backup.exists():
            return reward
        with closing(sqlite3.connect(f"file:{self.checkin_backup.as_posix()}?mode=ro", uri=True)) as conn:
            old = conn.execute("SELECT 1 FROM checkin_records WHERE user_id=? AND date_key=?", (str(user_id), date_key)).fetchone()
        return 0.0 if old else reward

    def attach(self, conn):
        conn.execute("ATTACH DATABASE ? AS favour_master", (str(self.db_path),))

    def grant(self, conn, user_id, amount, now):
        """Called inside the same transaction as the unique daily check-in record."""
        sid, initial = self.scope(user_id)
        plugin = self.plugin()
        # Favour uses naive local datetimes for inactivity and decay calculations.
        now = datetime.now().isoformat(sep=" ", timespec="microseconds")
        conn.execute(
            "INSERT OR IGNORE INTO favour_master.favour_records "
            "(user_id,session_id,favour,relationship,is_unique,username,created_at,updated_at,last_interaction) "
            "VALUES (?,?,?,'',0,'',?,?,?)", (user_id, sid, initial, now, now, now),
        )
        before = float(conn.execute("SELECT favour FROM favour_master.favour_records WHERE user_id=? AND session_id=?", (user_id, sid)).fetchone()[0])
        after = round(max(plugin.min_favour_value, min(plugin.max_favour_value, before + amount)), 2)
        conn.execute("UPDATE favour_master.favour_records SET favour=?,updated_at=? WHERE user_id=? AND session_id=?", (after, now, user_id, sid))
        return after, round(after - before, 2)


def favour_context(handler):
    if inspect.isasyncgenfunction(handler):
        @wraps(handler)
        async def wrapped(self, event, *args, **kwargs):
            bridge = getattr(getattr(self, "checkin_store", None), "favour_bridge", None)
            token = await bridge.bind(event) if bridge else None
            try:
                async for result in handler(self, event, *args, **kwargs):
                    yield result
            finally:
                if token is not None:
                    _active.reset(token)
    else:
        @wraps(handler)
        async def wrapped(self, event, *args, **kwargs):
            bridge = getattr(getattr(self, "checkin_store", None), "favour_bridge", None)
            token = await bridge.bind(event) if bridge else None
            try:
                return await handler(self, event, *args, **kwargs)
            finally:
                if token is not None:
                    _active.reset(token)
    return wrapped


def current_affection(user_id, fallback):
    state = _active.get()
    bridge = state[0] if state else _default
    return bridge.read(user_id) if bridge else fallback


def current_reward(user_id, date_key, reward):
    state = _active.get()
    bridge = state[0] if state else _default
    return bridge.reward_for_record(user_id, date_key, reward) if bridge else reward


def favour_reward(user_id, date_key, bonus, boosted):
    if _default is None:
        return None
    seed = hashlib.sha256(f"favour-checkin|{date_key}|{user_id}".encode()).digest()
    base = (5 + int.from_bytes(seed[:8], "big") % 46) / 100
    bonus = min(bonus, max(0.0, round(0.5 - base, 2)))
    return base, bonus, round(min(0.5, (base + bonus) * (2 if boosted else 1)), 2)


def favour_level(value):
    state = _active.get()
    bridge = state[0] if state else _default
    if bridge is None:
        return None
    plugin = bridge.plugin()
    levels = sorted(plugin.favour_levels, key=lambda item: item.get("min", -999))
    if not levels:
        return {"name": "Favour", "lower": plugin.min_favour_value, "upper": None, "next": None, "progress": 100}
    selected = max((i for i, item in enumerate(levels) if value >= item.get("min", -999)), default=0)
    item = levels[selected]
    lower = float(item.get("min", plugin.min_favour_value))
    upper = float(levels[selected + 1]["min"]) if selected + 1 < len(levels) else None
    progress = 100 if upper is None else int(max(0, min(100, (value - lower) / max(upper - lower, 0.01) * 100)))
    return {"name": str(item.get("name", "Favour")), "lower": lower, "upper": upper, "next": upper, "progress": progress}
