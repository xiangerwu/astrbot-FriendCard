"""Atomic background ownership and selection, separate from legacy themes."""
import asyncio
from contextlib import closing
import json

from .backgrounds import BACKGROUNDS, christmas_available, purchase_block
from .management_store import integer


class BackgroundStoreMixin:
    def _init_background_schema(self):
        with closing(self._connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS friend_card_owned_backgrounds (
                    user_id TEXT NOT NULL REFERENCES checkin_users(user_id) ON DELETE CASCADE,
                    background_id TEXT NOT NULL, price_paid INTEGER NOT NULL,
                    acquired_at TEXT NOT NULL, PRIMARY KEY(user_id,background_id)
                );
                CREATE TABLE IF NOT EXISTS friend_card_background_selection (
                    user_id TEXT PRIMARY KEY REFERENCES checkin_users(user_id) ON DELETE CASCADE,
                    background_id TEXT NOT NULL DEFAULT 'basic',
                    christmas_until TEXT NOT NULL DEFAULT ''
                );
            """)

    async def background_status(self, user_id, settings):
        async with self._lock:
            return await asyncio.to_thread(self._background_status_sync, user_id, settings)

    def _background_status_sync(self, user_id, settings):
        with closing(self._connect()) as conn:
            return self._background_state(conn, user_id, settings)

    def _background_state(self, conn, uid, settings):
        row = conn.execute("SELECT coins,affection,streak_days,last_checkin_date FROM checkin_users WHERE user_id=?", (uid,)).fetchone()
        owned = {"basic"} | {r[0] for r in conn.execute("SELECT background_id FROM friend_card_owned_backgrounds WHERE user_id=?", (uid,))}
        selection = conn.execute("SELECT * FROM friend_card_background_selection WHERE user_id=?", (uid,)).fetchone()
        current = selection["background_id"] if selection else "basic"
        seasonal = christmas_available(self.today_key(), settings)
        if seasonal:
            owned.add("christmas")
            if selection and selection["christmas_until"] >= self.today_key():
                current = "christmas"
        return {"owned": sorted(owned), "current": current, "coins": row["coins"] if row else 0,
                "affection": row["affection"] if row else 0, "streak_days": row["streak_days"] if row else 0,
                "last_checkin_date": row["last_checkin_date"] if row else ""}

    async def background_action(self, *, user_id, request_id, background_id, action, settings, quoted_price=None):
        if not isinstance(user_id, str) or not user_id.strip() or len(user_id) > 128:
            raise ValueError("使用者 ID 無效")
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 200:
            raise ValueError("交易識別碼無效")
        if not isinstance(background_id, str) or background_id not in BACKGROUNDS or action not in ("buy", "select"):
            raise ValueError("卡面操作無效")
        if quoted_price is not None:
            integer(quoted_price, "卡面價格", 0, 1_000_000)
        async with self._lock:
            return await asyncio.to_thread(self._background_action_sync, user_id, request_id,
                                          background_id, action, settings, quoted_price)

    def _background_action_sync(self, uid, request_id, bid, action, settings, quoted_price):
        background = BACKGROUNDS[bid]
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                prior = conn.execute("SELECT user_id,kind,result FROM friend_card_operations WHERE request_id=?", (request_id,)).fetchone()
                if prior:
                    result = json.loads(prior["result"])
                    if prior["user_id"] != uid or prior["kind"] != "background" or result.get("background_id") != bid or result.get("action") != action:
                        raise ValueError("交易識別碼已用於其他操作")
                    return {**result, "duplicate": True}
                if not conn.execute("SELECT 1 FROM checkin_users WHERE user_id=?", (uid,)).fetchone():
                    raise ValueError("尚無成員資料，請先簽到")
                state = self._background_state(conn, uid, settings)
                price = 0
                if action == "buy":
                    if not background.price or not settings["enabled"]:
                        raise ValueError("卡面尚未上架")
                    if bid in state["owned"]:
                        raise ValueError("已持有此卡面，請直接套用")
                    affection = self.favour_bridge.read(uid) if self.favour_bridge else state["affection"]
                    reason = purchase_block(background, state, affection, self.today_key())
                    if reason:
                        raise ValueError(reason)
                    price = settings["prices"][bid]
                    if quoted_price != price:
                        raise ValueError("卡面售價已更新，請重新確認")
                    if state["coins"] < price:
                        raise ValueError("白飯不足")
                    conn.execute("UPDATE checkin_users SET coins=coins-?,updated_at=? WHERE user_id=?", (price, self.now_iso(), uid))
                    conn.execute("INSERT INTO friend_card_owned_backgrounds VALUES (?,?,?,?)", (uid, bid, price, self.now_iso()))
                elif bid not in state["owned"]:
                    raise ValueError("尚未持有此卡面，或聖誕活動已結束")
                if bid == "christmas":
                    conn.execute("INSERT INTO friend_card_background_selection VALUES (?,'basic',?) ON CONFLICT(user_id) DO UPDATE SET christmas_until=excluded.christmas_until", (uid, settings["christmas_end"]))
                else:
                    conn.execute("INSERT INTO friend_card_background_selection VALUES (?,?,'') ON CONFLICT(user_id) DO UPDATE SET background_id=excluded.background_id,christmas_until=''", (uid, bid))
                result = {"user_id": uid, "background_id": bid, "action": action, "coins": state["coins"] - price}
                conn.execute("INSERT INTO friend_card_operations VALUES (?,?, 'background',?,0,?,?)", (request_id, uid, -price, json.dumps(result), self.now_iso()))
                conn.commit()
                return {**result, "duplicate": False}
            except Exception:
                conn.rollback()
                raise
