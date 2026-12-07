"""Friend-card achievement definitions and persistent manual/message progress."""
import asyncio
from contextlib import closing
from datetime import date, timedelta
import re
from functools import lru_cache
from pathlib import Path


FRIEND_ACHIEVEMENTS = (
    {"id": "patron", "name": "金主", "description": "偉大的乾爹", "rule": "管理員親自授予", "editor": "boolean", "threshold": 1, "unit": "", "source": "patron", "permanent": False},
    {"id": "month_friend", "name": "十天的偷摸友", "description": "天天都需要你愛，我的心思由你猜", "rule": "連續簽到 10 天；漏簽一天失去，可重新取得", "editor": "number", "threshold": 10, "unit": "天", "source": "streak_days", "permanent": False},
    {"id": "ciallo", "name": "柚子廚", "description": "柚子廚 蒸鵝心", "rule": "累積喊十次 ciallo，永久保留", "editor": "number", "threshold": 10, "unit": "次", "source": "ciallo_count", "permanent": True},
    {"id": "friendly", "name": "友善的人", "description": "真心為你", "rule": "目前好感度 ≥150；低於 150 失去", "editor": "readonly", "threshold": 150, "unit": "好感度", "source": "affection", "permanent": False},
)
CIALLO = re.compile(r"(?<![a-z0-9_])ciallo(?![a-z0-9_])", re.IGNORECASE)


@lru_cache(maxsize=4)
def achievement_image(achievement_id):
    from .card import _file_to_data_url
    if achievement_id not in {d["id"] for d in FRIEND_ACHIEVEMENTS}:
        return ""
    return _file_to_data_url(str(Path(__file__).resolve().parents[1] / "assets" / "achievements" / f"{achievement_id}.webp"), max_edge=256, source_type="achievement")


def streak_progress(row, adjustment, today):
    yesterday = (today - timedelta(days=1)).isoformat()
    actual = row["streak_days"] if row and row["last_checkin_date"] in (today.isoformat(), yesterday) else 0
    if not adjustment or adjustment["streak_days"] is None:
        return actual
    anchor = date.fromisoformat(adjustment["streak_date"])
    last = date.fromisoformat(row["last_checkin_date"]) if row and row["last_checkin_date"] else anchor
    if last <= anchor:
        return adjustment["streak_days"] if today <= anchor + timedelta(days=1) else 0
    start = last - timedelta(days=row["streak_days"] - 1)
    if not actual or start > anchor + timedelta(days=1):
        return actual
    return adjustment["streak_days"] + (last - anchor).days


class AchievementStoreMixin:
    def _init_badge_order(self):
        with closing(self._connect()) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS friend_card_badge_order (
                user_id TEXT NOT NULL, badge TEXT NOT NULL, acquired_at TEXT NOT NULL,
                UNIQUE(user_id, badge))""")

    def _record_badge(self, conn, uid, badge, owned, acquired_at=None):
        if owned:
            conn.execute("INSERT OR IGNORE INTO friend_card_badge_order VALUES (?,?,?)",
                         (uid, badge, acquired_at or self.now_iso()))
        else:
            conn.execute("DELETE FROM friend_card_badge_order WHERE user_id=? AND badge=?", (uid, badge))

    def _checkin_badge_order(self, conn, row, today, affection):
        uid = row["user_id"]
        progress = conn.execute("SELECT * FROM friend_card_achievement_progress WHERE user_id=?", (uid,)).fetchone()
        self._record_badge(conn, uid, "month_friend", streak_progress(row, progress, today) >= 10)
        self._record_badge(conn, uid, "friendly", affection >= 150)

    async def achievement_data(self):
        async with self._lock:
            return await asyncio.to_thread(self._achievement_data_sync)

    def _achievement_data_sync(self, user_id=None):
        today = date.fromisoformat(self.today_key())
        with closing(self._connect()) as conn:
            if user_id is not None:
                conn.execute("BEGIN IMMEDIATE")
            users = conn.execute("SELECT user_id FROM checkin_users UNION SELECT user_id FROM friend_card_patrons UNION SELECT user_id FROM friend_card_ciallo UNION SELECT user_id FROM friend_card_achievement_progress ORDER BY user_id").fetchall()
            members = []
            for user in users:
                uid = user[0]
                if user_id is not None and uid != user_id:
                    continue
                row = conn.execute("SELECT * FROM checkin_users WHERE user_id=?", (uid,)).fetchone()
                name = conn.execute("SELECT username FROM checkin_records WHERE user_id=? ORDER BY date_key DESC LIMIT 1", (uid,)).fetchone()
                patron = conn.execute("SELECT enabled FROM friend_card_patrons WHERE user_id=?", (uid,)).fetchone()
                count = conn.execute("SELECT count(*) FROM friend_card_ciallo WHERE user_id=?", (uid,)).fetchone()[0]
                progress = conn.execute("SELECT * FROM friend_card_achievement_progress WHERE user_id=?", (uid,)).fetchone()
                count = max(0, count + (progress["ciallo_offset"] if progress else 0))
                if progress and progress["ciallo_unlocked"]:
                    count = 10
                # Today is still available to check in; a missed full day breaks the streak.
                streak = streak_progress(row, progress, today)
                affection = self.favour_bridge.read(uid) if self.favour_bridge else (float(row["affection"]) if row else 0)
                members.append({"user_id": uid, "username": name[0] if name else uid,
                    "patron": bool(patron and patron[0]), "month_friend": streak >= 10,
                    "ciallo": count >= 10, "friendly": affection >= 150,
                    "streak_days": streak, "ciallo_count": count, "affection": affection})
                if user_id is not None:
                    members[-1]["badge_order"] = self._ordered_badges(conn, uid, members[-1])
            if user_id is not None:
                conn.commit()
        for member in members:
            member["achievements"] = {definition["id"]: {
                "value": member[definition["source"]],
                "unlocked": member[definition["source"]] >= definition["threshold"],
            } for definition in FRIEND_ACHIEVEMENTS}
        return {"definitions": FRIEND_ACHIEVEMENTS, "members": members}

    def _ordered_badges(self, conn, uid, member):
        # Recover dated evidence for badges earned before acquisition tracking.
        owned = {d["id"]: member[d["id"]] for d in FRIEND_ACHIEVEMENTS}
        recorded = {r[0] for r in conn.execute(
            "SELECT badge FROM friend_card_badge_order WHERE user_id=?", (uid,))}
        history = {
            "patron": "SELECT updated_at FROM friend_card_patrons WHERE user_id=?",
            "ciallo": "SELECT max(created_at) FROM friend_card_ciallo WHERE user_id=?",
            "month_friend": "SELECT max(created_at) FROM checkin_records WHERE user_id=? AND streak_days_after=10",
            "friendly": "SELECT min(created_at) FROM checkin_records WHERE user_id=? AND total_affection_after>=150",
        }
        for badge, active in owned.items():
            if active != (badge in recorded):
                stamp = conn.execute(history[badge], (uid,)).fetchone() if active and (badge != "friendly" or not self.favour_bridge) else None
                self._record_badge(conn, uid, badge, active, stamp[0] if stamp else None)
        return [r[0] for r in conn.execute(
            "SELECT badge FROM friend_card_badge_order WHERE user_id=? ORDER BY acquired_at,rowid", (uid,))]

    async def set_achievement_progress(self, user_id, achievement, value):
        if not isinstance(user_id, str) or not user_id.strip() or len(user_id) > 128:
            raise ValueError("使用者 ID 無效")
        if achievement not in ("month_friend", "ciallo"):
            raise ValueError("只可調整簽到成就與 ciallo 進度；好感度請至 Favour 設定")
        maximum = next(d["threshold"] for d in FRIEND_ACHIEVEMENTS if d["id"] == achievement)
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError(f"進度須為 0～{maximum} 的整數")
        async with self._lock:
            await asyncio.to_thread(self._set_achievement_progress_sync, user_id.strip(), achievement, value)

    def _set_achievement_progress_sync(self, uid, achievement, value):
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT OR IGNORE INTO friend_card_achievement_progress (user_id,updated_at) VALUES (?,?)", (uid, self.now_iso()))
            if achievement == "month_friend":
                conn.execute("UPDATE friend_card_achievement_progress SET streak_days=?,streak_date=?,updated_at=? WHERE user_id=?",
                    (value, self.today_key(), self.now_iso(), uid))
            else:
                raw = conn.execute("SELECT count(*) FROM friend_card_ciallo WHERE user_id=?", (uid,)).fetchone()[0]
                progress = conn.execute("SELECT * FROM friend_card_achievement_progress WHERE user_id=?", (uid,)).fetchone()
                if (progress["ciallo_unlocked"] or raw + progress["ciallo_offset"] >= 10) and value < 10:
                    raise ValueError("柚子廚已永久取得，進度維持 10 次")
                conn.execute("UPDATE friend_card_achievement_progress SET ciallo_offset=?,ciallo_unlocked=?,updated_at=? WHERE user_id=?",
                    (value - raw, int(value >= 10), self.now_iso(), uid))
            self._record_badge(conn, uid, achievement, value >= 10)
            conn.commit()

    async def set_patron(self, user_id, enabled):
        if not isinstance(user_id, str) or not user_id.strip() or len(user_id) > 128:
            raise ValueError("使用者 ID 無效")
        if type(enabled) is not bool:
            raise ValueError("金主狀態須為布林值")
        async with self._lock:
            await asyncio.to_thread(self._set_patron_sync, user_id.strip(), enabled)

    def _set_patron_sync(self, uid, enabled):
        with closing(self._connect()) as conn:
            conn.execute("INSERT INTO friend_card_patrons VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,updated_at=excluded.updated_at",
                (uid, int(enabled), self.now_iso()))
            self._record_badge(conn, uid, "patron", enabled)
            conn.commit()

    async def count_ciallo(self, user_id, message_key, text):
        # One human message counts once; repeated delivery and repeated words do not.
        if not user_id or not message_key or not isinstance(text, str) or not CIALLO.search(text):
            return
        async with self._lock:
            await asyncio.to_thread(self._count_ciallo_sync, user_id, message_key)

    def _count_ciallo_sync(self, uid, key):
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            count = conn.execute("SELECT count(*) FROM friend_card_ciallo WHERE user_id=?", (uid,)).fetchone()[0]
            progress = conn.execute("SELECT * FROM friend_card_achievement_progress WHERE user_id=?", (uid,)).fetchone()
            count += progress["ciallo_offset"] if progress else 0
            if count < 10 and not (progress and progress["ciallo_unlocked"]):
                inserted = conn.execute("INSERT OR IGNORE INTO friend_card_ciallo VALUES (?, ?, ?)", (uid, key, self.now_iso()))
                if inserted.rowcount and count == 9:
                    self._record_badge(conn, uid, "ciallo", True)
            conn.commit()
