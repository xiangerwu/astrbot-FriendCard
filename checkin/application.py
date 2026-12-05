from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent

if "." in __package__:
    from ..tw_output import tw_output
    from .delivery import DeliveryStatus, send_once
else:  # Existing standalone imports used by upstream tests.
    from tw_output import tw_output
    from checkin.delivery import DeliveryStatus, send_once

from .card import BackgroundEncodingError, CardBackground, build_checkin_card_data, checkin_card_components
from .content import CheckinContent, resolve_checkin_content
from .favour_bridge import bind_favour_context
from .greeting import DEFAULT_CHECKIN_GREETING_PROMPT
from .models import CheckinProfile, CheckinRecord
from .quality import CHECKIN_JPEG_QUALITY, get_checkin_render_tier
from .themes import get_checkin_theme


LOG_PREFIX = "[FriendCard]"


class CheckinApplicationMixin:
    """Run the daily sign-in flow and render its saved friend card."""

    @staticmethod
    def _event_username(event: AstrMessageEvent, default: str) -> str:
        try:
            value = event.get_sender_name()
        except Exception:
            value = None
        if value:
            return str(value)

        sender = getattr(getattr(event, "message_obj", None), "sender", None)
        for attr in ("nickname", "name", "user_name"):
            value = getattr(sender, attr, None)
            if value:
                return str(value)
        return default

    @staticmethod
    def _event_group_context(event: AstrMessageEvent) -> tuple[str, str, str]:
        try:
            group_id = str(event.get_group_id() or "").strip()
            platform = str(event.get_platform_name() or "").strip()
        except Exception:
            return "", "", ""
        if not group_id:
            return "", "", platform

        message_obj = getattr(event, "message_obj", None)
        group_name = getattr(message_obj, "group_name", "")
        if not group_name:
            raw_message = getattr(message_obj, "raw_message", None)
            group_name = (
                raw_message.get("group_name") or raw_message.get("groupName")
                if isinstance(raw_message, dict)
                else getattr(raw_message, "group_name", "")
            )
        return group_id, str(group_name or group_id).strip(), platform

    async def _handle_checkin(
        self,
        event: AstrMessageEvent,
        *,
        silent_when_disabled: bool = False,
        _flow_locked: bool = False,
    ):
        if not self._cfg_bool("checkin_enabled", True):
            if not silent_when_disabled:
                yield event.plain_result(tw_output("签到功能已关闭"))
            return
        store = self.checkin_store
        if store is None:
            yield event.plain_result(tw_output("签到数据尚未初始化，请稍后再试"))
            return

        user_id = str(event.get_sender_id() or "")
        if not user_id:
            yield event.plain_result(tw_output("无法识别用户 ID，暂时不能签到"))
            return
        if not _flow_locked:
            async with self._checkin_flow_lock(user_id):
                outputs = [
                    item
                    async for item in self._handle_checkin(
                        event,
                        silent_when_disabled=silent_when_disabled,
                        _flow_locked=True,
                    )
                ]
            for output in outputs:
                yield output
            return

        try:
            async with bind_favour_context(self, event):
                async for output in self._run_checkin_locked(event, user_id):
                    yield output
        except Exception as exc:
            logger.error(
                f"{LOG_PREFIX} 签到写入失败: error_type={type(exc).__name__}"
            )
            async for output in self._send_checkin_failure(event):
                yield output

    async def _run_checkin_locked(self, event: AstrMessageEvent, user_id: str):
        store = self.checkin_store
        username = self._event_username(event, user_id)
        bot_name = self._cfg_str("checkin_bot_name", "小鯨魚") or "neko"
        group_id, group_name, platform = self._event_group_context(event)
        try:
            preference = await store.get_user_preference(user_id)
            theme = get_checkin_theme(preference.current_theme_id)
            result = await store.checkin(
                user_id=user_id,
                username=username,
                bot_name=bot_name,
                theme_id=theme.theme_id,
                template_version=theme.template_version,
                group_id=group_id,
                group_name=group_name,
                platform=platform,
            )
        except Exception as exc:
            logger.error(
                f"{LOG_PREFIX} 签到写入失败: error_type={type(exc).__name__}"
            )
            async for output in self._send_checkin_failure(event):
                yield output
            return

        record = result.record
        if record is None:
            yield event.plain_result(tw_output(self._format_checkin_plain_text(result)))
            return
        if store.favour_bridge is not None:
            affection = store.favour_bridge.read(user_id)
            result = replace(
                result,
                profile=replace(result.profile, affection=affection),
                record=replace(record, total_affection_after=affection),
            )
            record = result.record

        if result.duplicate:
            record = replace(record, total_coins_after=result.profile.coins,
                total_affection_after=result.profile.affection)
            result = replace(result, record=record)

        event.set_extra("friend_card_checkin_state", "duplicate" if result.duplicate else "signed")
        try:
            record = await self._prepare_checkin_record_content(
                event, record, allow_ai=not result.duplicate
            )
            result = replace(result, record=record)
        except Exception as exc:
            logger.warning(
                f"{LOG_PREFIX} 签到内容保存失败，回退文字: error_type={type(exc).__name__}"
            )
            yield event.plain_result(tw_output(self._format_checkin_plain_text(result)))
            return

        cache = getattr(self, "checkin_cache", None)
        if cache is None:
            yield event.plain_result(tw_output(self._format_checkin_plain_text(result)))
            return

        stage = "background_selection"
        try:
            background = await self._prepare_checkin_background(
                event, record, claim_usage=False
            )
            if not result.duplicate and background is not None:
                await store.update_record_background(
                    user_id=user_id,
                    date_key=record.date_key,
                    mode=background.mode,
                    source=background.source,
                    illust_id="",
                    title="",
                    author="",
                    quality="",
                )
                record = replace(
                    record,
                    background_mode=background.mode,
                    background_source=background.source,
                    background_illust_id="",
                    background_title="",
                    background_author="",
                    background_quality="",
                )

            profile = self._checkin_profile_from_record(record, result.profile.daily_rice_production)
            preferred_tier = (
                self._record_checkin_render_tier(record)
                if result.duplicate
                else self._configured_checkin_render_tier()
            )
            cached_path, actual_tier = await self._get_cached_checkin_card(
                event,
                cache=cache,
                profile=profile,
                record=record,
                background=background,
                bot_name=bot_name,
                preferred_tier=preferred_tier,
            )
            if cached_path is None:
                stage = "card_render"
                try:
                    cached_path, actual_tier = await self._render_checkin_card_with_fallback(
                        event,
                        profile=profile,
                        record=record,
                        background=background,
                        bot_name=bot_name,
                        preferred_tier=preferred_tier,
                        cache=cache,
                    )
                except BackgroundEncodingError:
                    background = CardBackground(mode="fallback", source="fallback")
                    cached_path, actual_tier = await self._render_checkin_card_with_fallback(
                        event,
                        profile=profile,
                        record=record,
                        background=background,
                        bot_name=bot_name,
                        preferred_tier=preferred_tier,
                        cache=cache,
                    )

            if not result.duplicate:
                record = await self._persist_checkin_render_tier(record, actual_tier)
                result = replace(result, record=record)
            content = checkin_card_components(event, str(cached_path))
            if not result.duplicate:
                quota_line = await self._grant_checkin_omnidraw_quota(event, user_id)
                if quota_line and event.get_platform_name() != "discord":
                    from astrbot.api.all import Plain
                    content.append(Plain(tw_output(quota_line)))

            stage = "card_send"
            delivery_status = await send_once(event, content, context="feature=checkin")
            if delivery_status is DeliveryStatus.FAILED:
                raise RuntimeError("签到卡尚未提交")
            logger.info(
                f"{LOG_PREFIX} 签到卡发送完成: tier={actual_tier} "
                f"delivery_status={delivery_status.value}"
            )
            if delivery_status is DeliveryStatus.UNKNOWN:
                logger.warning(f"{LOG_PREFIX} 签到卡送达未知，不重发")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                f"{LOG_PREFIX} 签到卡回退文字: stage={stage} "
                f"error_type={type(exc).__name__}"
            )
            yield event.plain_result(tw_output(self._format_checkin_plain_text(result)))

    async def _grant_checkin_omnidraw_quota(
        self, event: AstrMessageEvent, user_id: str
    ) -> str:
        bridge = getattr(self, "_omnidraw_bridge", None)
        if bridge is None:
            return ""
        try:
            status = bridge.snapshot(user_id, str(event.get_group_id() or ""))
        except Exception as exc:
            logger.warning(
                f"{LOG_PREFIX} 签到联动额度预检失败: "
                f"error_type={type(exc).__name__}"
            )
            return ""
        if not status.available or not status.checkin_enabled:
            return ""
        granted = await bridge.grant_daily_checkin_bonus(
            user_id, display_name=str(event.get_sender_name() or "")
        )
        if not granted.granted:
            return ""
        return f"\n{granted.message}（当日有效，剩余 {granted.remaining} 张）"

    async def _prepare_checkin_record_content(
        self, event: AstrMessageEvent, record: CheckinRecord, *, allow_ai: bool
    ) -> CheckinRecord:
        if record.greeting:
            return record
        content = await self._compose_checkin_content(event, record)
        greeting, source, attribution = content.greeting, "local", ""
        if allow_ai:
            try:
                greeting, source, attribution = await self._generate_checkin_greeting(
                    event, content
                )
            except Exception as exc:
                logger.warning(
                    f"{LOG_PREFIX} AI 问候失败，使用本地文案: "
                    f"error_type={type(exc).__name__}"
                )
        return await self.checkin_store.update_record_content(
            user_id=record.user_id,
            date_key=record.date_key,
            event_key=content.event_key,
            event_label=content.event_label,
            greeting=greeting,
            greeting_source=source,
            greeting_attribution=attribution,
            secondary_note=content.secondary_note,
            template_version=record.template_version or "default:1",
        )

    async def _compose_checkin_content(
        self, event: AstrMessageEvent, record: CheckinRecord
    ) -> CheckinContent:
        profile = self._checkin_profile_from_record(record)
        events = await self.checkin_store.events_for_date(record.date_key)
        holiday_calendar = getattr(self, "holiday_calendar", None)
        content = resolve_checkin_content(
            record,
            profile,
            custom_event_label=events[0].name if events else "",
            online_holiday=(
                holiday_calendar.lookup(record.date_key)
                if holiday_calendar is not None
                else None
            ),
            secondary_event_labels=tuple(item.name for item in events[1:]),
        )
        return content

    async def _generate_checkin_greeting(
        self, event: AstrMessageEvent, content: CheckinContent
    ) -> tuple[str, str, str]:
        mode = self._cfg_str("checkin_greeting_mode", "hitokoto").lower()
        if mode == "hitokoto":
            return await self.checkin_greeting.generate_hitokoto(
                content.context,
                timeout=self._cfg_float("checkin_hitokoto_timeout", 5.0, 1.0, 15.0),
                categories=self._cfg_get("checkin_hitokoto_categories", ["全部"]),
            )
        if mode != "ai":
            return content.greeting, "local", ""
        greeting, source = await self.checkin_greeting.generate(
            event,
            content.context,
            enabled=True,
            provider_id=self._cfg_str("checkin_ai_greeting_provider_id", ""),
            prompt=self._cfg_str(
                "checkin_ai_greeting_prompt", DEFAULT_CHECKIN_GREETING_PROMPT
            ),
            timeout=self._cfg_float("checkin_ai_greeting_timeout", 8.0, 1.0, 30.0),
        )
        return greeting, source, ""

    def _checkin_profile_from_record(self, record: CheckinRecord, daily_rice_production: int = 0) -> CheckinProfile:
        bridge = getattr(self.checkin_store, "favour_bridge", None)
        affection = (
            bridge.read(record.user_id)
            if bridge is not None
            else record.total_affection_after
        )
        return CheckinProfile(
            user_id=record.user_id,
            coins=record.total_coins_after,
            daily_rice_production=daily_rice_production,
            affection=affection,
            total_days=record.total_days_after,
            streak_days=record.streak_days_after,
            last_checkin_date=record.date_key,
            boost_start_date="",
            boost_until_date="",
            repeat_penalty_date="",
            repeat_penalty_total=0.0,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )

    @staticmethod
    def _checkin_background_from_record(record: CheckinRecord) -> CardBackground:
        return CardBackground(
            mode=record.background_mode or "fallback",
            source=record.background_source,
            illust_id=record.background_illust_id,
            title=record.background_title,
            author=record.background_author,
            quality=str(getattr(record, "background_quality", "") or ""),
        )

    def _checkin_card_cache_key(
        self,
        event: AstrMessageEvent,
        *,
        profile: CheckinProfile,
        record: CheckinRecord,
        background: CardBackground | None,
        bot_name: str,
        render_tier: str | None = None,
    ) -> str:
        background = background or self._checkin_background_from_record(record)
        background_identity = CardBackground(
            mode=background.mode,
            source=background.source,
            illust_id=background.illust_id,
            title=background.title,
            author=background.author,
            quality=background.quality,
        )
        if background.image_path:
            path = Path(background.image_path)
            try:
                stat = path.stat()
                background_identity = replace(
                    background_identity,
                    source=f"{background.source}:{path.resolve()}:{stat.st_mtime_ns}:{stat.st_size}",
                )
            except OSError:
                pass
        avatar_url = (
            self._checkin_avatar_url(event)
            if self._cfg_bool("checkin_avatar_enabled", True)
            else ""
        )
        view_model = build_checkin_card_data(
            checkin_state=getattr(event, "get_extra", lambda *_: "signed")(
                "friend_card_checkin_state", "signed"
            ),
            profile=profile,
            record=record,
            bot_name=bot_name,
            avatar_url=avatar_url,
            background=background_identity,
        )
        spec = get_checkin_render_tier(render_tier or self._record_checkin_render_tier(record))
        view_model.update(
            {
                "render_tier": spec.name,
                "resource_version": 32,
                "friend_achievements": self._friend_card_achievements(profile.user_id),
                "render_quality": CHECKIN_JPEG_QUALITY,
                "background_quality": background.quality or spec.background_quality,
            }
        )
        return self.checkin_cache.cache_key(
            date_key=record.date_key,
            user_id=record.user_id,
            template_version=get_checkin_theme(record.theme_id).template_version,
            view_model=view_model,
        )

    async def _persist_checkin_render_tier(
        self, record: CheckinRecord, render_tier: str
    ) -> CheckinRecord:
        normalized = get_checkin_render_tier(render_tier).name
        if self._record_checkin_render_tier(record) == normalized:
            return record
        updater = getattr(self.checkin_store, "update_record_render_tier", None)
        if callable(updater):
            return await updater(
                user_id=record.user_id,
                date_key=record.date_key,
                render_tier=normalized,
            )
        return replace(record, render_tier=normalized)

    @staticmethod
    def _format_checkin_plain_text(result) -> str:
        record = result.record
        if record is None:
            return "签到成功"
        from .favour_bridge import current_affection, current_reward
        from .rules import affection_level

        affection = current_affection(record.user_id, record.total_affection_after)
        reward = current_reward(record.user_id, record.date_key, record.affection_reward)
        level = affection_level(affection)
        heading = (
            f"{record.username} 今日签到记录"
            if result.duplicate
            else f"{record.username} 签到成功"
        )
        return "\n".join(
            [
                heading,
                f"日期: {record.date_key}",
                f"今日奖励: 金币 +{record.coins_reward}，好感度 +{reward:.2f}",
                f"累计签到: {record.total_days_after} 天，连续签到: {record.streak_days_after} 天",
                f"金币: {record.total_coins_after}，好感度: {affection:.2f}（{level['name']}）",
                record.greeting or record.note,
            ]
        )
