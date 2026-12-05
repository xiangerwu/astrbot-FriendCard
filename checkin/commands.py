from __future__ import annotations
from datetime import datetime
from zoneinfo import ZoneInfo

if "." in __package__:
    from ..tw_output import tw_output
    from .media import cleanup
else:  # Existing standalone imports used by upstream tests.
    from tw_output import tw_output
    from checkin.media import cleanup

from dataclasses import replace
from datetime import date, timedelta
from html import escape

from astrbot.api import logger
from astrbot.api.all import Plain, Image
from astrbot.api.event import AstrMessageEvent

from .card import checkin_card_components
from .favour_bridge import FavourUnavailableError, bind_favour_context
from .models import (
    BOOST_MULTIPLIER,
    CheckinProfile,
    CheckinRecord,
    CheckinResult,
)
from .rules import (
    affection_level,
    boost_status_text,
    daily_note,
    is_boost_active,
    parse_date,
)
from .themes import get_checkin_theme


LOG_PREFIX = "[FriendCard]"


class CheckinCommandMixin:
    """Actions used by the retained sign-in, status, and preview commands."""

    async def _handle_checkin_preview(self, event: AstrMessageEvent):
        if self.checkin_store is None:
            yield event.plain_result(tw_output("签到数据尚未初始化，请稍后再试"))
            return
        user_id = str(event.get_sender_id() or "debug")
        username = self._event_username(event, user_id)
        bot_name = self._cfg_str("checkin_bot_name", "小鯨魚") or "neko"
        date_key = self.checkin_store.today_key()
        now = self.checkin_store.now_iso()
        try:
            async with bind_favour_context(self, event):
                profile = await self.checkin_store.find_profile(user_id)
                if profile is None:
                    profile = CheckinProfile(
                        user_id=user_id,
                        coins=0,
                        affection=0.0,
                        total_days=0,
                        streak_days=0,
                        last_checkin_date="",
                        boost_start_date="",
                        boost_until_date="",
                        repeat_penalty_date="",
                        repeat_penalty_total=0.0,
                        created_at=now,
                        updated_at=now,
                    )
                if self.checkin_store.favour_bridge is not None:
                    profile = replace(
                        profile,
                        affection=self.checkin_store.favour_bridge.read(user_id),
                    )
                existing = await self.checkin_store.get_today_record(user_id)
                record = (
                    replace(
                        existing,
                        username=username,
                        bot_name=bot_name,
                        greeting="",
                        event_key="",
                        event_label="",
                        secondary_note="",
                        total_coins_after=profile.coins,
                        total_affection_after=profile.affection,
                        total_days_after=profile.total_days,
                        streak_days_after=profile.streak_days,
                    )
                    if existing is not None
                    else self._build_checkin_preview_record(
                        profile=profile,
                        date_key=date_key,
                        now=now,
                        username=username,
                        bot_name=bot_name,
                    )
                )
                content = await self._compose_checkin_content(event, record)
                greeting, source, attribution = await self._generate_checkin_greeting(
                    event, content
                )
                record = replace(
                    record,
                    event_key=content.event_key,
                    event_label=content.event_label,
                    greeting=greeting,
                    greeting_source=source,
                    greeting_attribution=attribution,
                    secondary_note=content.secondary_note,
                )
                preview_profile = self._checkin_profile_from_record(record, profile.daily_rice_production)
                result = CheckinResult(
                    profile=preview_profile,
                    record=record,
                    duplicate=existing is not None,
                )
                event.set_extra(
                    "friend_card_checkin_state", "duplicate" if existing is not None else "unsigned"
                )
                background = await self._prepare_checkin_background(
                    event, record, claim_usage=False
                )
                card_path, _tier = await self._render_checkin_card_with_fallback(
                    event,
                    profile=preview_profile,
                    record=record,
                    background=background,
                    bot_name=bot_name,
                    preferred_tier=self._configured_checkin_render_tier(),
                )
                message = checkin_card_components(event, str(card_path))
                if event.get_platform_name() != "discord":
                    message.insert(0, Plain(tw_output("签到测试预览（仅管理员，不写入数据）")))
                await event.send(event.chain_result(message))
        except FavourUnavailableError as exc:
            logger.warning(
                f"{LOG_PREFIX} 签到预览失败: error_type={type(exc).__name__}"
            )
            yield event.plain_result(tw_output(str(exc)))
        except Exception as exc:
            logger.warning(
                f"{LOG_PREFIX} 签到预览失败: error_type={type(exc).__name__}"
            )
            yield event.plain_result(
                tw_output("签到测试预览失败，请稍后再试")
            )
        else:
            return
        finally:
            if "card_path" in locals():
                cleanup(str(card_path))

    def _build_checkin_preview_record(
        self, *,
        profile: CheckinProfile,
        date_key: str,
        now: str,
        username: str,
        bot_name: str,
    ) -> CheckinRecord:
        today = date.fromisoformat(date_key)
        previous_date = parse_date(profile.last_checkin_date)
        streak_days = (
            profile.streak_days + 1
            if previous_date == today - timedelta(days=1)
            else 1
        )
        boost_active = is_boost_active(profile, date_key)
        base_coins, bonus_coins, coins_reward, base_affection, bonus_affection, affection_reward = self.checkin_store.daily_reward(profile.user_id, date_key, streak_days, boost_active)
        if self.checkin_store.favour_bridge:
            maximum = self.checkin_store.favour_bridge.plugin().max_favour_value
            affection_reward = round(max(0, min(affection_reward, maximum - profile.affection)), 2)
        return CheckinRecord(
            date_key=date_key,
            user_id=profile.user_id,
            username=username,
            bot_name=bot_name,
            base_coins=base_coins,
            bonus_coins=bonus_coins,
            coins_reward=coins_reward,
            base_affection=base_affection,
            bonus_affection=bonus_affection,
            affection_reward=affection_reward,
            boost_active=boost_active,
            boost_multiplier=BOOST_MULTIPLIER if boost_active else 1.0,
            total_coins_after=profile.coins + coins_reward,
            total_affection_after=round(profile.affection + affection_reward, 2),
            total_days_after=profile.total_days + 1,
            streak_days_after=streak_days,
            note=daily_note(profile.user_id, date_key, streak_days),
            background_mode="fallback",
            background_source="fallback",
            background_illust_id="",
            background_title="",
            background_author="",
            created_at=now,
            updated_at=now,
        )

    async def _render_checkin_failure_card(self, event: AstrMessageEvent):
        from pathlib import Path
        from .cache import is_valid_card_png
        from .quality import get_checkin_render_tier

        data = {
            "checkin_state": "failed",
            "checkin_stamp": "簽到失敗",
            "username": escape(self._event_username(event, "朋友")),
            "date_label": datetime.now(ZoneInfo(self._cfg_str("checkin_shop_timezone", "Asia/Taipei"))).date().isoformat(),
            "avatar_url": "",
            "total_days": "—",
            "streak_days": "—",
            "coins_reward": "—",
            "coins_total": "—",
            "affection_level": "暫無資料",
            "affection_level_label": "LV.—",
            "affection_progress": 0,
            "greeting": "這次簽到未完成，請稍後再試。",
        }
        rendered_path = ""
        card_path = None
        keep_path = False
        try:
            rendered_path = await self._render_checkin_card(
                event,
                profile=None,
                record=None,
                background=None,
                bot_name=self._cfg_str("checkin_bot_name", "小鯨魚"),
                prepared_data=data,
                render_tier="省流量",
            )
            card_path = Path(rendered_path)
            if not is_valid_card_png(
                card_path, get_checkin_render_tier("省流量").expected_size
            ):
                raise ValueError("invalid failure card")
            if card_path.suffix.lower() != ".png":
                card_path = card_path.replace(card_path.with_suffix(".png"))
                rendered_path = str(card_path)
            keep_path = True
            return card_path
        finally:
            if not keep_path:
                cleanup(str(card_path) if card_path is not None else rendered_path)

    async def _checkin_failure_result(self, event: AstrMessageEvent):
        card_path = None
        try:
            card_path = await self._render_checkin_failure_card(event)
            return event.chain_result(checkin_card_components(event, str(card_path)))
        except Exception as exc:
            if card_path is not None:
                cleanup(str(card_path))
            logger.warning(
                f"{LOG_PREFIX} 签到失败卡无法生成: "
                f"error_type={type(exc).__name__}"
            )
            return event.plain_result(tw_output("签到失败，请稍后再试"))

    async def _send_checkin_failure(self, event: AstrMessageEvent):
        card_path = None
        try:
            card_path = await self._render_checkin_failure_card(event)
            components = checkin_card_components(event, str(card_path))
            await event.send(event.chain_result(components))
            return
        except Exception as exc:
            logger.warning(
                f"{LOG_PREFIX} 签到失败卡无法生成: "
                f"error_type={type(exc).__name__}"
            )
            yield event.plain_result(tw_output("签到失败，请稍后再试"))
        finally:
            if card_path is not None:
                cleanup(str(card_path))

    async def _handle_checkin_status(self, event: AstrMessageEvent, *, image_only=False):
        if not self._cfg_bool("checkin_enabled", True):
            yield event.plain_result(tw_output("签到功能已关闭"))
            return
        if self.checkin_store is None:
            yield event.plain_result(tw_output("签到数据尚未初始化，请稍后再试"))
            return
        user_id = str(event.get_sender_id() or "")
        if not user_id:
            yield event.plain_result(tw_output("无法识别用户 ID，暂时不能查看签到状态"))
            return
        try:
            async with bind_favour_context(self, event):
                async for item in self._run_checkin_status(
                    event, user_id, image_only=image_only
                ):
                    yield item
        except FavourUnavailableError as exc:
            logger.warning(
                f"{LOG_PREFIX} 读取签到状态失败: error_type={type(exc).__name__}"
            )
            yield event.plain_result(tw_output(str(exc)))
        except Exception as exc:
            logger.warning(
                f"{LOG_PREFIX} 读取签到状态失败: error_type={type(exc).__name__}"
            )
            yield event.plain_result(tw_output("读取签到状态失败，请稍后再试"))

    async def _run_checkin_status(
        self, event: AstrMessageEvent, user_id: str, *, image_only=False
    ):
        find_profile = getattr(self.checkin_store, "find_profile", None)
        if callable(find_profile):
            profile = await find_profile(user_id)
        else:
            profile = await self.checkin_store.get_profile(user_id)
        profile_existed = profile is not None
        if profile is None:
            now = self.checkin_store.now_iso()
            profile = CheckinProfile(
                user_id=user_id,
                coins=0,
                affection=0.0,
                total_days=0,
                streak_days=0,
                last_checkin_date="",
                boost_start_date="",
                boost_until_date="",
                repeat_penalty_date="",
                repeat_penalty_total=0.0,
                created_at=now,
                updated_at=now,
            )
        find_pref = getattr(self.checkin_store, "find_user_preference", None)
        if callable(find_pref):
            preference = await find_pref(user_id)
        elif profile_existed and callable(getattr(self.checkin_store, "get_user_preference", None)):
            preference = await self.checkin_store.get_user_preference(user_id)
        else:
            preference = None
        current_theme_id = preference.current_theme_id if preference is not None else "default"
        if self.checkin_store.favour_bridge is not None:
            profile = replace(
                profile,
                affection=self.checkin_store.favour_bridge.read(user_id),
            )

        today = self.checkin_store.today_key()
        yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
        signed_today = profile.last_checkin_date == today
        effective_streak = (
            profile.streak_days
            if profile.last_checkin_date in (today, yesterday)
            else 0
        )
        try:
            record = await self.checkin_store.get_today_record(user_id)
        except Exception as exc:
            logger.warning(
                f"{LOG_PREFIX} 读取当日签到记录失败: "
                f"error_type={type(exc).__name__}"
            )
            yield event.plain_result(tw_output("读取签到状态失败，请稍后再试"))
            return
        if record is None:
            record = self._build_checkin_preview_record(
                profile=profile,
                date_key=today,
                now=self.checkin_store.now_iso(),
                username=self._event_username(event, "朋友"),
                bot_name=self._cfg_str("checkin_bot_name", "小鯨魚"),
            )
            record = replace(
                record,
                coins_reward=0,
                affection_reward=0,
                greeting="今天还没签到，明天见。",
            )
        record = replace(
            record,
            total_coins_after=profile.coins,
            total_affection_after=profile.affection,
            total_days_after=profile.total_days,
            streak_days_after=effective_streak,
        )
        event.set_extra(
            "friend_card_checkin_state", "duplicate" if signed_today else "unsigned"
        )

        path = ""
        cached = False
        try:
            background = await self._prepare_checkin_background(
                event, record, claim_usage=False
            )
            preferred_tier = (
                self._record_checkin_render_tier(record)
                if signed_today
                else self._configured_checkin_render_tier()
            )
            cache = getattr(self, "checkin_cache", None)
            if cache is not None:
                rendered, _tier = await self._get_cached_checkin_card(
                    event,
                    cache=cache,
                    profile=self._checkin_profile_from_record(record, profile.daily_rice_production),
                    record=record,
                    background=background,
                    bot_name=self._cfg_str("checkin_bot_name", "小鯨魚"),
                    preferred_tier=preferred_tier,
                )
                cached = rendered is not None
                if rendered is None:
                    rendered, _tier = await self._render_checkin_card_with_fallback(
                        event,
                        profile=self._checkin_profile_from_record(record, profile.daily_rice_production),
                        record=record,
                        background=background,
                        bot_name=self._cfg_str("checkin_bot_name", "小鯨魚"),
                        preferred_tier=preferred_tier,
                        cache=cache,
                    )
                    cached = True
                path = str(rendered)
            else:
                rendered, _tier = await self._render_checkin_card_with_fallback(
                    event,
                    profile=self._checkin_profile_from_record(record, profile.daily_rice_production),
                    record=record,
                    background=background,
                    bot_name=self._cfg_str("checkin_bot_name", "小鯨魚"),
                    preferred_tier=preferred_tier,
                )
                path = str(rendered)
            components = [Image.fromFileSystem(path)] if image_only else checkin_card_components(event, path)
            await event.send(event.chain_result(components))
            return
        except Exception as exc:
            logger.warning(
                f"{LOG_PREFIX} 签到状态卡回退文字: error_type={type(exc).__name__}"
            )
        finally:
            if path and not cached:
                cleanup(path)

        lines = [
            "签到状态",
            f"UID: {profile.user_id}",
            f"今日: {'已签到' if signed_today else '未签到'}",
            f"累计签到: {profile.total_days} 天",
            f"连续签到: {effective_streak} 天",
            f"金币: {profile.coins}",
            f"签到主题: {get_checkin_theme(current_theme_id).name}",
            f"好感度: {profile.affection:.2f}（{affection_level(profile.affection)['name']}）",
            f"好感度加持: {boost_status_text(profile, today)}",
        ]
        quota_line = await self._omnidraw_quota_status(event, user_id)
        if quota_line:
            lines.append(quota_line)
        yield event.plain_result(tw_output("\n".join(lines)))

    async def _omnidraw_quota_status(
        self, event: AstrMessageEvent, user_id: str
    ) -> str:
        bridge = getattr(self, "_omnidraw_bridge", None)
        if bridge is None:
            return ""
        try:
            status = bridge.snapshot(user_id, str(event.get_group_id() or ""))
        except Exception:
            return ""
        if not status.available:
            return ""
        if status.unlimited:
            return "生图额度: 不限额"
        base_left = max(0, status.base_limit - status.used)
        bonus_left = max(0, status.remaining - base_left)
        if base_left > 0:
            return f"生图额度: 基础 {base_left} 张，今日限时 {bonus_left} 张，当日有效"
        return f"生图额度: 今日额度 {bonus_left} 张，当日有效"
