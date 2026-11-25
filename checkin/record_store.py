from __future__ import annotations

import asyncio
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
import sqlite3

from .models import (
    BOOST_MULTIPLIER,
    BOOST_PRODUCTS,
    STREAK_AFFECTION_BONUS,
    STREAK_AFFECTION_BONUS_MAX,
    STREAK_COIN_BONUS,
    STREAK_COIN_BONUS_MAX,
    STREAK_STEP_DAYS,
    BoostPurchaseResult,
    CheckinProfile,
    CheckinRecord,
    CheckinResult,
    CoinSpendResult,
)
from .rules import (
    daily_base_reward as _daily_base_reward,
    daily_note as _daily_note,
    is_boost_active,
    parse_date as _parse_date,
)
from .snapshot import validate_greeting_source as _validate_greeting_source
from .quality import validate_checkin_render_tier


class RecordStoreMixin:


    async def find_profile(self, user_id: str) -> CheckinProfile | None:
        user_id = str(user_id or "")
        if not user_id:
            return None
        async with self._lock:
            return await asyncio.to_thread(self._find_profile_sync, user_id)

    async def get_profile(self, user_id: str) -> CheckinProfile:
        user_id = str(user_id or "")
        async with self._lock:
            return await asyncio.to_thread(self._get_or_create_profile_sync, user_id)



    async def get_today_record(self, user_id: str) -> CheckinRecord | None:
        user_id = str(user_id or "")
        date_key = self.today_key()
        async with self._lock:
            return await asyncio.to_thread(
                self._get_record_sync, date_key=date_key, user_id=user_id
            )

    async def checkin(
        self,
        *,
        user_id: str,
        username: str,
        bot_name: str,
        theme_id: str = "default",
        template_version: str = "default:1",
        group_id: str = "",
        group_name: str = "",
        platform: str = "",
    ) -> CheckinResult:
        user_id = str(user_id or "")
        if not user_id:
            raise ValueError("user_id is required")
        date_key = self.today_key()
        now = self.now_iso()
        async with self._lock:
            return await asyncio.to_thread(
                self._checkin_sync,
                date_key,
                now,
                user_id,
                str(username or user_id),
                str(bot_name or "neko"),
                str(theme_id or "default"),
                str(template_version or "default:1"),
                str(group_id or ""),
                str(group_name or ""),
                str(platform or ""),
            )

    async def purchase_boost(self, *, user_id: str, days: int) -> BoostPurchaseResult:
        user_id = str(user_id or "")
        if days not in BOOST_PRODUCTS:
            profile = await self.get_profile(user_id)
            return BoostPurchaseResult(
                success=False,
                profile=profile,
                days=days,
                cost=0,
                message="可购买的加持天数只有 1、3、7 天。",
            )
        date_key = self.today_key()
        now = self.now_iso()
        async with self._lock:
            return await asyncio.to_thread(
                self._purchase_boost_sync, date_key, now, user_id, days
            )

    async def update_record_background(
        self,
        *,
        user_id: str,
        date_key: str,
        mode: str,
        source: str = "",
        illust_id: str = "",
        title: str = "",
        author: str = "",
        quality: str = "",
    ) -> None:
        async with self._lock:
            await asyncio.to_thread(
                self._update_record_background_sync,
                str(user_id or ""),
                str(date_key or ""),
                str(mode or ""),
                str(source or ""),
                str(illust_id or ""),
                str(title or ""),
                str(author or ""),
                str(quality or ""),
                self.now_iso(),
            )

    async def update_record_render_tier(
        self,
        *,
        user_id: str,
        date_key: str,
        render_tier: str,
    ) -> CheckinRecord:
        validated_tier = validate_checkin_render_tier(render_tier)
        async with self._lock:
            return await asyncio.to_thread(
                self._update_record_render_tier_sync,
                str(user_id or ""),
                str(date_key or ""),
                validated_tier,
                self.now_iso(),
            )


    async def spend_coins(self, *, user_id: str, cost: int) -> CoinSpendResult:
        if isinstance(cost, bool) or not isinstance(cost, int) or cost < 0:
            raise ValueError("coin cost must be a non-negative integer")
        async with self._lock:
            return await asyncio.to_thread(
                self._spend_coins_sync, str(user_id or ""), int(cost)
            )

    def _spend_coins_sync(self, user_id: str, cost: int) -> CoinSpendResult:
        if not user_id:
            raise ValueError("user_id is required")
        now = self.now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                # 新用户在同一连接上创建 0 币档案，避免另开连接触发写锁死锁。
                conn.execute(
                    """
                    INSERT OR IGNORE INTO checkin_users (
                        user_id, coins, affection, total_days, streak_days,
                        last_checkin_date, boost_start_date, boost_until_date,
                        repeat_penalty_date, repeat_penalty_total,
                        created_at, updated_at
                    )
                    VALUES (?, 0, 0, 0, 0, '', '', '', '', 0, ?, ?)
                    """,
                    (user_id, now, now),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO checkin_user_themes
                        (user_id, theme_id, price_paid, acquired_at)
                    VALUES (?, 'default', 0, ?)
                    """,
                    (user_id, now),
                )
                profile_row = conn.execute(
                    "SELECT * FROM checkin_users WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                profile = self._row_to_profile(profile_row)
                if profile.coins < cost:
                    conn.commit()  # 空事务提交以释放写锁
                    return CoinSpendResult(
                        success=False,
                        profile=profile,
                        cost=cost,
                        message=f"金币不足，需要 {cost}，当前只有 {profile.coins}。",
                    )
                remaining = profile.coins - cost
                conn.execute(
                    "UPDATE checkin_users SET coins = ?, updated_at = ? "
                    "WHERE user_id = ?",
                    (remaining, now, user_id),
                )
                conn.commit()
                # 提交后不得再回读档案：回读一旦失败会被调用方误报为“本次不扣费”。
                updated_profile = replace(profile, coins=remaining)
            except Exception:
                conn.rollback()
                raise
        return CoinSpendResult(
            success=True, profile=updated_profile, cost=cost, message="扣费成功"
        )

    async def add_coins(self, *, user_id: str, amount: int) -> CoinSpendResult:
        """退回金币，用于跨插件发放失败后的补偿。"""
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ValueError("coin amount must be a positive integer")
        async with self._lock:
            return await asyncio.to_thread(
                self._add_coins_sync, str(user_id or ""), int(amount)
            )

    def _add_coins_sync(self, user_id: str, amount: int) -> CoinSpendResult:
        if not user_id:
            raise ValueError("user_id is required")
        now = self.now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO checkin_users (
                        user_id, coins, affection, total_days, streak_days,
                        last_checkin_date, boost_start_date, boost_until_date,
                        repeat_penalty_date, repeat_penalty_total,
                        created_at, updated_at
                    )
                    VALUES (?, 0, 0, 0, 0, '', '', '', '', 0, ?, ?)
                    """,
                    (user_id, now, now),
                )
                conn.execute(
                    "UPDATE checkin_users SET coins = coins + ?, updated_at = ? "
                    "WHERE user_id = ?",
                    (amount, now, user_id),
                )
                row = conn.execute(
                    "SELECT * FROM checkin_users WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return CoinSpendResult(
            success=True,
            profile=self._row_to_profile(row),
            cost=amount,
            message="金币已退回",
        )

    async def get_omnidraw_quota_purchased(
        self, *, user_id: str, date_key: str
    ) -> int:
        async with self._lock:
            return await asyncio.to_thread(
                self._get_omnidraw_quota_purchased_sync,
                str(user_id or ""),
                str(date_key or ""),
            )

    def _get_omnidraw_quota_purchased_sync(
        self, user_id: str, date_key: str
    ) -> int:
        if not user_id or not date_key:
            return 0
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT purchased FROM omnidraw_quota_purchases "
                "WHERE date_key = ? AND user_id = ?",
                (date_key, user_id),
            ).fetchone()
        return int(row["purchased"]) if row else 0

    async def add_omnidraw_quota_purchase(
        self, *, user_id: str, date_key: str, amount: int
    ) -> int:
        async with self._lock:
            return await asyncio.to_thread(
                self._add_omnidraw_quota_purchase_sync,
                str(user_id or ""),
                str(date_key or ""),
                max(0, int(amount)),
                self.now_iso(),
            )

    def _add_omnidraw_quota_purchase_sync(
        self, user_id: str, date_key: str, amount: int, now: str
    ) -> int:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "INSERT INTO omnidraw_quota_purchases (date_key, user_id, purchased) "
                    "VALUES (?, ?, ?) "
                    "ON CONFLICT(date_key, user_id) DO UPDATE SET "
                    "purchased = purchased + excluded.purchased "
                    "RETURNING purchased",
                    (date_key, user_id, amount),
                ).fetchone()
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return int(row["purchased"])

    async def update_record_content(
        self,
        *,
        user_id: str,
        date_key: str,
        event_key: str,
        event_label: str,
        greeting: str,
        greeting_source: str,
        secondary_note: str,
        template_version: str,
        greeting_attribution: str = "",
    ) -> CheckinRecord:
        """Persist local content once and permit only one remote-source upgrade."""
        validated_source = _validate_greeting_source(greeting_source, "greeting_source")
        async with self._lock:
            return await asyncio.to_thread(
                self._update_record_content_sync,
                str(user_id or ""),
                str(date_key or ""),
                str(event_key or ""),
                str(event_label or ""),
                str(greeting or ""),
                validated_source,
                str(secondary_note or ""),
                str(template_version or "default:1"),
                str(greeting_attribution or ""),
                self.now_iso(),
            )

    async def refresh_record_greeting(
        self,
        *,
        user_id: str,
        date_key: str,
        greeting: str,
        greeting_source: str,
        greeting_attribution: str = "",
    ) -> CheckinRecord:
        """Refresh an already remote-generated greeting without reopening content upgrades."""
        validated_source = _validate_greeting_source(greeting_source, "greeting_source")
        if validated_source not in {"ai", "hitokoto"}:
            raise ValueError("greeting_source must be ai or hitokoto")
        async with self._lock:
            return await asyncio.to_thread(
                self._refresh_record_greeting_sync,
                str(user_id or ""),
                str(date_key or ""),
                str(greeting or ""),
                validated_source,
                str(greeting_attribution or ""),
                self.now_iso(),
            )

    def _get_or_create_profile_sync(self, user_id: str) -> CheckinProfile:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM checkin_users WHERE user_id = ?", (user_id,)
            ).fetchone()
            if row is not None:
                return self._row_to_profile(row)
            now = self.now_iso()
            conn.execute(
                """
                INSERT INTO checkin_users (
                    user_id, coins, affection, total_days, streak_days,
                    last_checkin_date, boost_start_date, boost_until_date,
                    repeat_penalty_date, repeat_penalty_total, created_at, updated_at
                )
                VALUES (?, 0, 0, 0, 0, '', '', '', '', 0, ?, ?)
                """,
                (user_id, now, now),
            )
            conn.execute(
                """
                INSERT INTO checkin_user_themes
                    (user_id, theme_id, price_paid, acquired_at)
                VALUES (?, 'default', 0, ?)
                """,
                (user_id, now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM checkin_users WHERE user_id = ?", (user_id,)
            ).fetchone()
        return self._row_to_profile(row)

    def _find_profile_sync(self, user_id: str) -> CheckinProfile | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM checkin_users WHERE user_id = ?", (user_id,)
            ).fetchone()
        return self._row_to_profile(row) if row is not None else None



    def _checkin_sync(
        self,
        date_key: str,
        now: str,
        user_id: str,
        username: str,
        bot_name: str,
        theme_id: str,
        template_version: str,
        group_id: str,
        group_name: str,
        platform: str,
    ) -> CheckinResult:
        with closing(self._connect()) as conn:
            if self.favour_bridge:
                self.favour_bridge.attach(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO checkin_users (
                        user_id, coins, affection, total_days, streak_days,
                        last_checkin_date, boost_start_date, boost_until_date,
                        repeat_penalty_date, repeat_penalty_total,
                        created_at, updated_at
                    )
                    VALUES (?, 0, 0, 0, 0, '', '', '', '', 0, ?, ?)
                    """,
                    (user_id, now, now),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO checkin_user_themes
                        (user_id, theme_id, price_paid, acquired_at)
                    VALUES (?, 'default', 0, ?)
                    """,
                    (user_id, now),
                )
                profile_row = conn.execute(
                    "SELECT * FROM checkin_users WHERE user_id = ?", (user_id,)
                ).fetchone()
                profile = self._row_to_profile(profile_row)
                record_row = conn.execute(
                    """
                    SELECT * FROM checkin_records
                    WHERE date_key = ? AND user_id = ?
                    """,
                    (date_key, user_id),
                ).fetchone()
                if record_row is not None:
                    conn.commit()
                    return CheckinResult(
                        profile=profile,
                        record=self._row_to_record(record_row),
                        duplicate=True,
                    )

                previous_date = _parse_date(profile.last_checkin_date)
                today = date.fromisoformat(date_key)
                if previous_date == today - timedelta(days=1):
                    streak_days = profile.streak_days + 1
                else:
                    streak_days = 1

                total_days = profile.total_days + 1
                base_coins, base_affection = _daily_base_reward(user_id, date_key)
                streak_steps = streak_days // STREAK_STEP_DAYS
                bonus_coins = min(
                    streak_steps * STREAK_COIN_BONUS, STREAK_COIN_BONUS_MAX
                )
                bonus_affection = min(
                    streak_steps * STREAK_AFFECTION_BONUS,
                    STREAK_AFFECTION_BONUS_MAX,
                    max(0.0, round(0.5 - base_affection, 2)),
                )
                boost_active = is_boost_active(profile, date_key)
                affection_reward = round(base_affection + bonus_affection, 2)
                if boost_active:
                    affection_reward = round(affection_reward * BOOST_MULTIPLIER, 2)
                affection_reward = min(0.5, affection_reward)
                coins_reward = base_coins + bonus_coins
                new_coins = profile.coins + coins_reward
                new_affection = round(profile.affection + affection_reward, 2)
                if self.favour_bridge:
                    from .favour_bridge import favour_reward
                    base_affection, bonus_affection, affection_reward = favour_reward(user_id, date_key, bonus_affection, boost_active)
                    new_affection, affection_reward = self.favour_bridge.grant(conn, user_id, affection_reward, now)
                note = _daily_note(user_id, date_key, streak_days)

                conn.execute(
                    """
                    UPDATE checkin_users
                    SET coins = ?, affection = ?, total_days = ?, streak_days = ?,
                        last_checkin_date = ?, updated_at = ?
                    WHERE user_id = ?
                    """,
                    (
                        new_coins,
                        float(profile_row["affection"]) if self.favour_bridge else new_affection,
                        total_days,
                        streak_days,
                        date_key,
                        now,
                        user_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO checkin_records (
                        date_key, user_id, username, bot_name,
                        base_coins, bonus_coins, coins_reward,
                        base_affection, bonus_affection, affection_reward,
                        boost_active, boost_multiplier,
                        total_coins_after, total_affection_after,
                        total_days_after, streak_days_after,
                        note, theme_id, template_version, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        date_key,
                        user_id,
                        username,
                        bot_name,
                        base_coins,
                        bonus_coins,
                        coins_reward,
                        base_affection,
                        bonus_affection,
                        affection_reward,
                        1 if boost_active else 0,
                        BOOST_MULTIPLIER if boost_active else 1.0,
                        new_coins,
                        new_affection,
                        total_days,
                        streak_days,
                        note,
                        theme_id,
                        template_version,
                        now,
                        now,
                    ),
                )
                updated_row = conn.execute(
                    "SELECT * FROM checkin_users WHERE user_id = ?", (user_id,)
                ).fetchone()
                record_row = conn.execute(
                    """
                    SELECT * FROM checkin_records
                    WHERE date_key = ? AND user_id = ?
                    """,
                    (date_key, user_id),
                ).fetchone()
                conn.commit()
            except Exception:
                conn.rollback()
                raise

        return CheckinResult(
            profile=self._row_to_profile(updated_row),
            record=self._row_to_record(record_row),
            duplicate=False,
        )

    def _purchase_boost_sync(
        self, date_key: str, now: str, user_id: str, days: int
    ) -> BoostPurchaseResult:
        cost = BOOST_PRODUCTS[days]
        profile = self._get_or_create_profile_sync(user_id)
        if profile.coins < cost:
            return BoostPurchaseResult(
                success=False,
                profile=profile,
                days=days,
                cost=cost,
                message=f"金币不足，需要 {cost}，当前只有 {profile.coins}。",
            )

        today = date.fromisoformat(date_key)
        signed_today = profile.last_checkin_date == date_key
        requested_start = today + timedelta(days=1 if signed_today else 0)
        current_until = _parse_date(profile.boost_until_date)
        current_start = _parse_date(profile.boost_start_date)
        if current_until is not None and current_until >= requested_start:
            start_date = current_start or requested_start
            until_date = current_until + timedelta(days=days)
        else:
            start_date = requested_start
            until_date = requested_start + timedelta(days=days - 1)

        with closing(self._connect()) as conn:
            remaining = profile.coins - cost
            conn.execute(
                """
                UPDATE checkin_users
                SET coins = ?, boost_start_date = ?, boost_until_date = ?,
                    updated_at = ?
                WHERE user_id = ?
                """,
                (
                    remaining,
                    start_date.isoformat(),
                    until_date.isoformat(),
                    now,
                    user_id,
                ),
            )
            conn.execute(
                """
                UPDATE checkin_records
                SET total_coins_after = ?, updated_at = ?
                WHERE date_key = ? AND user_id = ?
                """,
                (remaining, now, date_key, user_id),
            )
            conn.commit()

        updated = self._get_or_create_profile_sync(user_id)
        start_label = "今天" if start_date == today else start_date.isoformat()
        message = (
            f"购买成功，消耗 {cost} 金币。好感度双倍加持从 {start_label} "
            f"生效，到 {until_date.isoformat()} 结束。"
        )
        return BoostPurchaseResult(True, updated, days, cost, message)


    def _get_record_sync(self, *, date_key: str, user_id: str) -> CheckinRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT * FROM checkin_records
                WHERE date_key = ? AND user_id = ?
                """,
                (date_key, user_id),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def _update_record_background_sync(
        self,
        user_id: str,
        date_key: str,
        mode: str,
        source: str,
        illust_id: str,
        title: str,
        author: str,
        quality: str,
        now: str,
    ) -> None:
        if not user_id or not date_key:
            return
        with closing(self._connect()) as conn:
            conn.execute(
                """
                UPDATE checkin_records
                SET background_mode = ?, background_source = ?,
                    background_illust_id = ?, background_title = ?,
                    background_author = ?, background_quality = ?, updated_at = ?
                WHERE user_id = ? AND date_key = ?
                """,
                (
                    mode,
                    source,
                    illust_id,
                    title,
                    author,
                    quality,
                    now,
                    user_id,
                    date_key,
                ),
            )
            conn.commit()

    def _update_record_render_tier_sync(
        self,
        user_id: str,
        date_key: str,
        render_tier: str,
        now: str,
    ) -> CheckinRecord:
        if not user_id or not date_key:
            raise ValueError("user_id and date_key are required")
        with closing(self._connect()) as conn:
            conn.execute(
                """
                UPDATE checkin_records
                SET render_tier = ?, updated_at = ?
                WHERE user_id = ? AND date_key = ?
                """,
                (render_tier, now, user_id, date_key),
            )
            updated_row = conn.execute(
                "SELECT * FROM checkin_records WHERE user_id = ? AND date_key = ?",
                (user_id, date_key),
            ).fetchone()
            if updated_row is None:
                raise ValueError("check-in record not found")
            conn.commit()
        return self._row_to_record(updated_row)

    def _update_record_content_sync(
        self,
        user_id: str,
        date_key: str,
        event_key: str,
        event_label: str,
        greeting: str,
        greeting_source: str,
        secondary_note: str,
        template_version: str,
        greeting_attribution: str,
        now: str,
    ) -> CheckinRecord:
        if not user_id or not date_key:
            raise ValueError("user_id and date_key are required")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    UPDATE checkin_records
                    SET event_key = ?, event_label = ?, greeting = ?,
                        greeting_source = ?, greeting_attribution = ?,
                        secondary_note = ?,
                        template_version = ?, updated_at = ?
                    WHERE user_id = ? AND date_key = ?
                      AND NOT (? = '' AND ? = '' AND ? = '' AND ? = '')
                      AND (
                        (
                            ? = 'local'
                            AND greeting = ''
                            AND (
                                (
                                    greeting_source = 'local'
                                    AND event_key = '' AND event_label = ''
                                    AND secondary_note = ''
                                )
                                OR greeting_source IN ('ai', 'hitokoto')
                            )
                        )
                        OR
                        (
                            ? IN ('ai', 'hitokoto') AND greeting_source = 'local'
                            AND NOT (
                                event_key = '' AND event_label = ''
                                AND greeting = '' AND secondary_note = ''
                            )
                        )
                      )
                    """,
                    (
                        event_key,
                        event_label,
                        greeting,
                        greeting_source,
                        greeting_attribution,
                        secondary_note,
                        template_version,
                        now,
                        user_id,
                        date_key,
                        event_key,
                        event_label,
                        greeting,
                        secondary_note,
                        greeting_source,
                        greeting_source,
                    ),
                )
                updated_row = conn.execute(
                    """
                    SELECT * FROM checkin_records
                    WHERE user_id = ? AND date_key = ?
                    """,
                    (user_id, date_key),
                ).fetchone()
                if updated_row is None:
                    raise ValueError("check-in record not found")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return self._row_to_record(updated_row)

    def _refresh_record_greeting_sync(
        self,
        user_id: str,
        date_key: str,
        greeting: str,
        greeting_source: str,
        greeting_attribution: str,
        now: str,
    ) -> CheckinRecord:
        if not user_id or not date_key:
            raise ValueError("user_id and date_key are required")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    UPDATE checkin_records
                    SET greeting = ?, greeting_source = ?,
                        greeting_attribution = ?, updated_at = ?
                    WHERE user_id = ? AND date_key = ?
                      AND greeting_source IN ('local', 'ai', 'hitokoto')
                    """,
                    (
                        greeting,
                        greeting_source,
                        greeting_attribution,
                        now,
                        user_id,
                        date_key,
                    ),
                )
                updated_row = conn.execute(
                    """
                    SELECT * FROM checkin_records
                    WHERE user_id = ? AND date_key = ?
                    """,
                    (user_id, date_key),
                ).fetchone()
                if updated_row is None:
                    raise ValueError("check-in record not found")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return self._row_to_record(updated_row)

    def _row_to_profile(self, row: sqlite3.Row) -> CheckinProfile:
        return CheckinProfile(
            user_id=str(row["user_id"]),
            coins=int(row["coins"] or 0),
            affection=self.favour_bridge.read(str(row["user_id"])) if self.favour_bridge else round(float(row["affection"] or 0), 2),
            total_days=int(row["total_days"] or 0),
            streak_days=int(row["streak_days"] or 0),
            last_checkin_date=str(row["last_checkin_date"] or ""),
            boost_start_date=str(row["boost_start_date"] or ""),
            boost_until_date=str(row["boost_until_date"] or ""),
            repeat_penalty_date=str(row["repeat_penalty_date"] or ""),
            repeat_penalty_total=round(float(row["repeat_penalty_total"] or 0), 2),
            created_at=str(row["created_at"] or ""),
            updated_at=str(row["updated_at"] or ""),
        )


    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> CheckinRecord:
        return CheckinRecord(
            date_key=str(row["date_key"]),
            user_id=str(row["user_id"]),
            username=str(row["username"] or ""),
            bot_name=str(row["bot_name"] or ""),
            base_coins=int(row["base_coins"] or 0),
            bonus_coins=int(row["bonus_coins"] or 0),
            coins_reward=int(row["coins_reward"] or 0),
            base_affection=round(float(row["base_affection"] or 0), 2),
            bonus_affection=round(float(row["bonus_affection"] or 0), 2),
            affection_reward=round(float(row["affection_reward"] or 0), 2),
            boost_active=bool(row["boost_active"]),
            boost_multiplier=round(float(row["boost_multiplier"] or 1), 2),
            total_coins_after=int(row["total_coins_after"] or 0),
            total_affection_after=round(float(row["total_affection_after"] or 0), 2),
            total_days_after=int(row["total_days_after"] or 0),
            streak_days_after=int(row["streak_days_after"] or 0),
            note=str(row["note"] or ""),
            background_mode=str(row["background_mode"] or ""),
            background_source=str(row["background_source"] or ""),
            background_illust_id=str(row["background_illust_id"] or ""),
            background_title=str(row["background_title"] or ""),
            background_author=str(row["background_author"] or ""),
            background_quality=str(row["background_quality"] or ""),
            created_at=str(row["created_at"] or ""),
            updated_at=str(row["updated_at"] or ""),
            event_key=str(row["event_key"] or ""),
            event_label=str(row["event_label"] or ""),
            greeting=str(row["greeting"] or ""),
            greeting_source=str(row["greeting_source"] or "local"),
            greeting_attribution=str(row["greeting_attribution"] or ""),
            secondary_note=str(row["secondary_note"] or ""),
            template_version=str(row["template_version"] or "default:1"),
            theme_id=str(row["theme_id"] or "default"),
            render_tier=str(row["render_tier"] or "省流量"),
        )
