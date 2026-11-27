"""Manager balances, auditable purchases and background product drafts."""
import asyncio
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3


def integer(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label}須為 {low}～{high} 的整數")
    return value


def affection_amount(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0.01 <= value <= 1000 or round(value, 2) != value:
        raise ValueError("好感度增加量須為 0.01～1000，最多兩位小數")
    return float(value)


class ManagementStoreMixin:
    def _init_management_schema(self):
        with closing(self._connect()) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='friend_card_manager_schema'").fetchone():
                if conn.execute("SELECT version FROM friend_card_manager_schema").fetchone()[0] not in (1, 2, 3):
                    raise RuntimeError("不支援的朋友卡管理資料版本")
                return
            if Path(self._db_path).stat().st_size > 100_000_000:
                raise RuntimeError("資料庫超過 100 MB，請先確認管理頁升級備份方式")
            backup = self._db_path.with_name("checkin.before-manager-v1.sqlite3")
            if not backup.exists():
                with closing(sqlite3.connect(backup)) as target:
                    conn.backup(target)
            conn.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE friend_card_manager_schema (version INTEGER NOT NULL);
                INSERT INTO friend_card_manager_schema VALUES (1);
                CREATE TABLE friend_card_operations (
                    request_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                    kind TEXT NOT NULL, rice_delta INTEGER NOT NULL,
                    affection_delta REAL NOT NULL, result TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE friend_card_backgrounds (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, price INTEGER NOT NULL,
                    filename TEXT NOT NULL, created_at TEXT NOT NULL
                );
                COMMIT;
            """)

    def _init_achievement_schema(self):
        with closing(self._connect()) as conn:
            if conn.execute("SELECT version FROM friend_card_manager_schema").fetchone()[0] >= 2:
                return
            if self._db_path.stat().st_size > 100_000_000:
                raise RuntimeError("資料庫超過 100 MB，請先確認成就升級備份方式")
            backup = self._db_path.with_name("checkin.before-manager-v2.sqlite3")
            if not backup.exists():
                with closing(sqlite3.connect(backup)) as target:
                    conn.backup(target)
            conn.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE friend_card_patrons (
                    user_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE friend_card_ciallo (
                    user_id TEXT NOT NULL, message_key TEXT NOT NULL,
                    created_at TEXT NOT NULL, PRIMARY KEY(user_id, message_key)
                );
                UPDATE friend_card_manager_schema SET version=2;
                COMMIT;
            """)

    def _init_achievement_progress_schema(self):
        with closing(self._connect()) as conn:
            if conn.execute("SELECT version FROM friend_card_manager_schema").fetchone()[0] == 3:
                return
            if self._db_path.stat().st_size > 100_000_000:
                raise RuntimeError("資料庫超過 100 MB，請先確認成就進度升級備份方式")
            backup = self._db_path.with_name("checkin.before-manager-v3.sqlite3")
            if not backup.exists():
                with closing(sqlite3.connect(backup)) as target:
                    conn.backup(target)
            conn.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE friend_card_achievement_progress (
                    user_id TEXT PRIMARY KEY, streak_days INTEGER,
                    streak_date TEXT NOT NULL DEFAULT '',
                    ciallo_offset INTEGER NOT NULL DEFAULT 0,
                    ciallo_unlocked INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                UPDATE friend_card_manager_schema SET version=3;
                COMMIT;
            """)

    async def manager_data(self):
        async with self._lock:
            return await asyncio.to_thread(self._manager_data_sync)

    def _manager_data_sync(self):
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT u.*, (SELECT username FROM checkin_records r WHERE r.user_id=u.user_id ORDER BY date_key DESC LIMIT 1) AS username FROM checkin_users u ORDER BY u.user_id").fetchall()
            members = []
            for row in rows:
                members.append({"user_id": row["user_id"], "username": row["username"] or row["user_id"],
                    "coins": row["coins"], "total_days": row["total_days"], "streak_days": row["streak_days"],
                    "last_checkin_date": row["last_checkin_date"]})
            records = [dict(r) for r in conn.execute("SELECT date_key,user_id,username,coins_reward,affection_reward FROM checkin_records ORDER BY date_key DESC,user_id LIMIT 200")]
            operations = [dict(r) for r in conn.execute("SELECT user_id,kind,rice_delta,affection_delta,created_at FROM friend_card_operations ORDER BY created_at DESC LIMIT 100")]
            drafts = [dict(r) for r in conn.execute("SELECT * FROM friend_card_backgrounds ORDER BY created_at DESC")]
            today = conn.execute("SELECT count(*) FROM checkin_records WHERE date_key=?", (self.today_key(),)).fetchone()[0]
        return {"members": members, "records": records, "operations": operations, "backgrounds": drafts, "today_count": today}

    async def balance_operation(self, *, user_id, request_id, kind, rice_delta=0, price=0, amount=0,
                                quota_scope="", quota_date="", daily_max=0):
        if not isinstance(user_id, str) or not user_id.strip() or len(user_id) > 128:
            raise ValueError("使用者 ID 無效")
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 200:
            raise ValueError("交易識別碼無效")
        if kind == "rice":
            integer(rice_delta, "白飯調整", -1_000_000, 1_000_000)
            if rice_delta == 0:
                raise ValueError("請輸入非零的白飯調整量")
        elif kind == "affection":
            integer(price, "商品價格", 1, 1_000_000)
            amount = affection_amount(amount)
            rice_delta = -price
        elif kind == "quota":
            integer(price, "每張價格", 0, 300)
            integer(amount, "購買張數", 1, 50)
            integer(daily_max, "每日購買上限", 0, 30)
            if not quota_scope.startswith("user:") or not quota_scope.endswith(":" + user_id):
                raise ValueError("生圖額度使用者識別無效")
            from datetime import date
            date.fromisoformat(quota_date)
            rice_delta = -price * amount
        else:
            raise ValueError("不支援的交易種類")
        async with self._lock:
            return await asyncio.to_thread(self._balance_operation_sync, user_id, request_id, kind, rice_delta, amount, quota_scope, quota_date, daily_max)

    def _balance_operation_sync(self, uid, request_id, kind, delta, amount, quota_scope="", quota_date="", daily_max=0):
        with closing(self._connect()) as conn:
            if kind == "affection" and self.favour_bridge:
                self.favour_bridge.attach(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                prior = conn.execute("SELECT user_id,kind,result FROM friend_card_operations WHERE request_id=?", (request_id,)).fetchone()
                if prior:
                    if prior["user_id"] != uid or prior["kind"] != kind:
                        raise ValueError("交易識別碼已用於其他操作")
                    return {**json.loads(prior["result"]), "duplicate": True}
                row = conn.execute("SELECT coins,affection FROM checkin_users WHERE user_id=?", (uid,)).fetchone()
                if row is None:
                    raise ValueError("尚無成員資料，請先簽到")
                coins = row["coins"] + delta
                if not 0 <= coins <= 2_000_000_000:
                    raise ValueError("白飯不足或餘額超出範圍")
                if kind == "quota":
                    purchased = self._quota_total(conn, quota_scope, quota_date)
                    if daily_max and purchased + amount > daily_max:
                        raise ValueError(f"超過每日購買上限 {daily_max} 張，今天已購買 {purchased} 張")
                favour = None
                if kind == "affection":
                    if self.favour_bridge:
                        favour, granted = self.favour_bridge.grant(conn, uid, amount, self.now_iso())
                        if abs(granted - amount) > 0.000001:
                            raise ValueError("超過外部好感度上限，本次不扣白飯")
                    else:
                        favour = round(float(row["affection"]) + amount, 2)
                        conn.execute("UPDATE checkin_users SET affection=? WHERE user_id=?", (favour, uid))
                conn.execute("UPDATE checkin_users SET coins=?,updated_at=? WHERE user_id=?", (coins, self.now_iso(), uid))
                result = {"user_id": uid, "coins": coins, "affection": favour, "affection_added": amount if kind == "affection" else 0}
                if kind == "quota":
                    result.update(quota_scope=quota_scope, quota_date=quota_date, quota_added=amount)
                conn.execute("INSERT INTO friend_card_operations VALUES (?,?,?,?,?,?,?)", (request_id, uid, kind, delta, result["affection_added"], json.dumps(result), self.now_iso()))
                conn.commit()
                return {**result, "duplicate": False}
            except Exception:
                conn.rollback()
                raise

    @staticmethod
    def _quota_total(conn, scope, day):
        return conn.execute("SELECT coalesce(sum(json_extract(result,'$.quota_added')),0) FROM friend_card_operations WHERE kind='quota' AND json_extract(result,'$.quota_scope')=? AND json_extract(result,'$.quota_date')=?", (scope, day)).fetchone()[0]

    def quota_bonus(self, scope, day):
        # The debit and entitlement share this ledger transaction; no second balance file.
        with closing(self._connect()) as conn:
            return self._quota_total(conn, scope, day)

    async def add_background_draft(self, draft_id, name, price, filename):
        async with self._lock:
            await asyncio.to_thread(self._add_background_draft_sync, draft_id, name, price, filename)

    async def export_manager_data(self):
        async with self._lock:
            return await asyncio.to_thread(self._export_manager_data_sync)

    def _export_manager_data_sync(self):
        with closing(self._connect()) as conn:
            return {"version": 3,
                "achievement_progress": [dict(r) for r in conn.execute("SELECT * FROM friend_card_achievement_progress ORDER BY user_id")],
                "patrons": [dict(r) for r in conn.execute("SELECT * FROM friend_card_patrons ORDER BY user_id")],
                "ciallo": [dict(r) for r in conn.execute("SELECT * FROM friend_card_ciallo ORDER BY user_id,message_key")],
                "operations": [dict(r) for r in conn.execute("SELECT * FROM friend_card_operations ORDER BY created_at")],
                "backgrounds": [dict(r) for r in conn.execute("SELECT * FROM friend_card_backgrounds ORDER BY created_at")]}

    def _add_background_draft_sync(self, draft_id, name, price, filename):
        with closing(self._connect()) as conn:
            conn.execute("INSERT INTO friend_card_backgrounds VALUES (?,?,?,?,?)", (draft_id, name, price, filename, self.now_iso()))
            conn.commit()
