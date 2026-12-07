from __future__ import annotations

if "." in __package__:
    from ..tw_output import tw_output
else:  # Existing standalone imports used by upstream tests.
    from tw_output import tw_output

import asyncio
from pathlib import Path
import time

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent
from astrbot.core.star.star_tools import StarTools
from yarl import URL

from .card import (
    BackgroundEncodingError,
    CardBackground,
    build_checkin_card_data,
)
from .cache import is_valid_card_png
from .media import AVATAR_MAX_EDGE, AVATAR_TOTAL_TIMEOUT, avatar_file_to_data_url, cleanup
from .quality import (
    DEFAULT_CHECKIN_RENDER_TIER,
    CheckinRenderTier,
    checkin_render_fallbacks,
    get_checkin_render_tier,
    normalize_checkin_render_tier,
)


LOG_PREFIX = "[FriendCard]"
PLUGIN_NAME = "astrbot_plugin_friend_card"


class CheckinArtworkMixin:
    """Prepare optional local artwork and render friend cards."""

    def _friend_card_achievements(self, user_id):
        from .achievements import FRIEND_ACHIEVEMENTS, achievement_image
        store = getattr(self, "checkin_store", None)
        if store is None:
            return []
        members = store._achievement_data_sync(str(user_id))["members"]
        definitions = {d["id"]: d for d in FRIEND_ACHIEVEMENTS}
        return [{"id": badge, "name": definitions[badge]["name"], "image": achievement_image(badge)}
                for badge in members[0]["badge_order"]] if members else []

    async def _prepare_checkin_card_data(
        self,
        event: AstrMessageEvent,
        *,
        profile,
        record,
        background,
        bot_name,
        user_title: str = "",
    ) -> dict[str, object]:
        avatar_url = ""
        source = (
            self._checkin_avatar_url(event)
            if self._cfg_bool("checkin_avatar_enabled", True)
            else ""
        )
        if source and self.downloader is not None:
            path = ""
            started = time.perf_counter()
            platform = event.get_platform_name()
            try:
                # Own deadline so a stuck avatar never eats the whole card budget.
                async with asyncio.timeout(AVATAR_TOTAL_TIMEOUT):
                    path, _size = await self.downloader.download(
                        source,
                        timeout=self._cfg_float("request_timeout", 30.0, 5.0, 120.0),
                    )
                    avatar_url = await asyncio.to_thread(
                        avatar_file_to_data_url, path, platform
                    )
            except Exception as exc:
                logger.warning(
                    f"{LOG_PREFIX} avatar(頭像)失敗，降級為預設頭像: "
                    f"source_type={platform} reason={type(exc).__name__} "
                    f"elapsed_ms={(time.perf_counter() - started) * 1000:.1f}"
                )
            finally:
                cleanup(path)
        data = await asyncio.to_thread(
            build_checkin_card_data,
            checkin_state=getattr(event, "get_extra", lambda *_: "signed")(
                "friend_card_checkin_state", "signed"
            ),
            profile=profile,
            record=record,
            bot_name=bot_name,
            avatar_url=avatar_url,
            background=background,
            user_title=user_title,
        )
        data["friend_achievements"] = await asyncio.to_thread(self._friend_card_achievements, profile.user_id)
        from .backgrounds import BACKGROUNDS
        selected = BACKGROUNDS.get(background.source) if background and background.mode == "shop" else None
        data["background_tier"] = selected.name if selected else "基礎款"
        data["background_dark"] = bool(selected and selected.dark)
        return data

    async def _render_checkin_card(
        self,
        event: AstrMessageEvent,
        *,
        profile,
        record,
        background: CardBackground | None,
        bot_name: str,
        user_title: str = "",
        render_tier: str | None = None,
        prepared_data: dict[str, object] | None = None,
    ) -> str:
        spec = get_checkin_render_tier(
            render_tier or self._configured_checkin_render_tier()
        )
        data = prepared_data or await self._prepare_checkin_card_data(
            event,
            profile=profile,
            record=record,
            background=background,
            bot_name=bot_name,
            user_title=user_title,
        )
        return await self._draw_card(tw_output(data), spec.expected_size)

    async def _draw_card(self, data, size):
        from .local_card import render_card
        return await asyncio.to_thread(render_card, data, size)

    def _configured_checkin_render_tier(self) -> str:
        return normalize_checkin_render_tier(
            self._cfg_str("checkin_card_quality_tier", DEFAULT_CHECKIN_RENDER_TIER)
        )

    @staticmethod
    def _record_checkin_render_tier(record) -> str:
        return normalize_checkin_render_tier(
            getattr(record, "render_tier", DEFAULT_CHECKIN_RENDER_TIER)
        )

    @staticmethod
    def _cache_get_for_tier(cache, date_key: str, cache_key: str, spec):
        return cache.get(date_key, cache_key, expected_size=spec.expected_size)

    @staticmethod
    async def _cache_store_for_tier(
        cache,
        date_key: str,
        cache_key: str,
        renderer,
        spec: CheckinRenderTier,
    ):
        return await cache.store(
            date_key, cache_key, renderer, expected_size=spec.expected_size
        )

    async def _get_cached_checkin_card(
        self,
        event: AstrMessageEvent,
        *,
        cache,
        profile,
        record,
        background: CardBackground | None,
        bot_name: str,
        preferred_tier: str,
    ) -> tuple[Path | None, str]:
        for spec in checkin_render_fallbacks(preferred_tier):
            key = await asyncio.to_thread(
                self._checkin_card_cache_key,
                event,
                profile=profile,
                record=record,
                background=background,
                bot_name=bot_name,
                render_tier=spec.name,
            )
            cached = await asyncio.to_thread(
                self._cache_get_for_tier, cache, record.date_key, key, spec
            )
            if cached is not None:
                return Path(cached), spec.name
        return None, normalize_checkin_render_tier(preferred_tier)

    async def _render_checkin_card_with_fallback(
        self,
        event: AstrMessageEvent,
        *,
        profile,
        record,
        background: CardBackground | None,
        bot_name: str,
        preferred_tier: str,
        cache=None,
    ) -> tuple[Path, str]:
        # Bound all quality tiers together so the saved result can fall back to text.
        async with asyncio.timeout(60):
            last_error: Exception | None = None
            prepared_data = None
            for spec in checkin_render_fallbacks(preferred_tier):
                renderer_path = ""
                keep_renderer_path = False
                try:
                    async def render_card() -> str:
                        nonlocal prepared_data, renderer_path
                        if prepared_data is None:
                            prepared_data = await self._prepare_checkin_card_data(
                                event,
                                profile=profile,
                                record=record,
                                background=background,
                                bot_name=bot_name,
                            )
                        renderer_path = await self._render_checkin_card(
                            event,
                            profile=profile,
                            record=record,
                            background=background,
                            bot_name=bot_name,
                            render_tier=spec.name,
                            prepared_data=prepared_data,
                        )
                        return renderer_path

                    if cache is None:
                        path = Path(await render_card())
                        if not is_valid_card_png(path, spec.expected_size):
                            raise ValueError(
                                f"renderer output must be a valid {spec.expected_size[0]}x{spec.expected_size[1]} PNG"
                            )
                        if path.suffix.lower() != ".png":
                            path = path.replace(path.with_suffix(".png"))
                        keep_renderer_path = True
                        return path, spec.name

                    key = await asyncio.to_thread(
                        self._checkin_card_cache_key,
                        event,
                        profile=profile,
                        record=record,
                        background=background,
                        bot_name=bot_name,
                        render_tier=spec.name,
                    )
                    path = await self._cache_store_for_tier(
                        cache, record.date_key, key, render_card, spec
                    )
                    return Path(path), spec.name
                except BackgroundEncodingError:
                    raise
                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        f"{LOG_PREFIX} 签到卡渲染失败: tier={spec.name} "
                        f"error_type={type(exc).__name__}"
                    )
                finally:
                    if cache is not None or not keep_renderer_path:
                        cleanup(renderer_path)
            raise RuntimeError("all check-in card render tiers failed") from last_error

    async def _prepare_checkin_background(
        self,
        event: AstrMessageEvent,
        record,
        *,
        claim_usage: bool = True,
    ) -> CardBackground:
        from .backgrounds import BACKGROUNDS, background_settings
        store = getattr(self, "checkin_store", None)
        if callable(getattr(store, "background_status", None)):
            state = await store.background_status(str(record.user_id), background_settings(self))
            selected = BACKGROUNDS[state["current"]]
            # Explicit personal choices take priority; a custom default still works for basic users.
            if selected.id != "basic" or not self._cfg_str("checkin_custom_background", ""):
                return CardBackground(image_path=str(selected.path), mode="shop", source=selected.id, title=selected.name)
        custom_path = self._resolve_custom_background_path(
            self._cfg_str("checkin_custom_background", "")
        )
        if custom_path is not None:
            return CardBackground(
                image_path=str(custom_path), mode="custom", source="custom"
            )
        return CardBackground(mode="fallback", source="fallback")

    async def _restore_checkin_background(
        self, event: AstrMessageEvent, record
    ) -> CardBackground:
        return await self._prepare_checkin_background(event, record, claim_usage=False)

    def _resolve_custom_background_path(self, value: str) -> Path | None:
        raw = str(value or "").strip().strip('"')
        if not raw:
            return None
        path = Path(raw)
        if not path.is_absolute():
            data_dir = getattr(self, "data_dir", None) or StarTools.get_data_dir(PLUGIN_NAME)
            path = Path(data_dir) / raw
        try:
            resolved = path.resolve()
        except OSError:
            return None
        if not resolved.is_file() or resolved.suffix.lower() not in {
            ".jpg", ".jpeg", ".png", ".webp"
        }:
            return None
        return resolved

    def _checkin_avatar_url(self, event: AstrMessageEvent) -> str:
        user_id = str(event.get_sender_id() or "")
        if not user_id:
            return ""
        platform = event.get_platform_name()
        if platform == "discord":
            raw = getattr(getattr(event, "message_obj", None), "raw_message", None)
            user = getattr(raw, "author", None) or getattr(raw, "user", None)
            avatar = getattr(user, "display_avatar", None)
            if avatar is not None:
                return str(URL(str(avatar.url)).update_query(size=AVATAR_MAX_EDGE))
            return ""
        if platform == "aiocqhttp" and user_id.isdigit():
            return f"https://q1.qlogo.cn/g?b=qq&nk={user_id}&s=640"
        return ""
