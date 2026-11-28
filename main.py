"""朋友卡：每日簽到、Favour Ultra 好感度與白飯商店。"""
import asyncio
from contextlib import suppress
from pathlib import Path
import weakref

from astrbot.api import logger
from astrbot.api.all import AstrBotConfig
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star
from astrbot.core.star.star_tools import StarTools

from .checkin import CheckinStore
from .checkin.application import CheckinApplicationMixin
from .checkin.artwork import CheckinArtworkMixin
from .checkin.cache import CheckinCardCache
from .checkin.commands import CheckinCommandMixin
from .checkin.favour_bridge import create_affection_bridge
from .checkin.greeting import CheckinGreetingGenerator
from .checkin.holiday import HolidayCalendar
from .checkin.media import AvatarDownloader
from .checkin.network import normalize_proxy_url
from .checkin.shop import CheckinShopMixin
from .checkin.migration import copy_legacy_database, snapshot_digest
from .checkin.manager_api import ManagerApi
from .checkin.discord_shop import DiscordMenuPrivacyLink, open_friend_card, handle_shop_button
from .checkin.image_quota import ImageQuotaLink, PLUGIN as IMAGE_PLUGIN

PLUGIN_NAME = "astrbot_plugin_friend_card"
PLUGIN_VERSION = "v0.7.17"
LOG_PREFIX = "[FriendCard]"
CHECKIN_REGEX_PATTERN = r"^(?!/)(?:签到|簽到)$"


class FriendCardPlugin(CheckinApplicationMixin, CheckinCommandMixin, CheckinShopMixin, CheckinArtworkMixin, Star):
    _CONFIG_GROUP_KEYS = ("general", "checkin_basic", "checkin_shop", "checkin_omnidraw", "runtime")

    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context, config)
        self.config = config
        self.data_dir = None
        self.checkin_store = None
        self.checkin_cache = None
        self.downloader = None
        self.holiday_calendar = None
        self._holiday_refresh_task = None
        self._omnidraw_bridge = None
        self._status_handler = None
        self.manager_api = ManagerApi(self)
        self.image_quota = None
        self.discord_menu_privacy = None
        self._checkin_flow_locks = weakref.WeakValueDictionary()
        self.proxy_url = normalize_proxy_url(self._cfg_str("network_proxy_url", ""))
        self.checkin_greeting = CheckinGreetingGenerator(context, proxy_url=self.proxy_url)

    async def initialize(self):
        self.data_dir = Path(StarTools.get_data_dir(PLUGIN_NAME))
        try:
            target = self.data_dir / "checkin.sqlite3"
            source = self.data_dir.parent / "astrbot_plugin_get_px/checkin.sqlite3"
            if not target.exists() and source.exists():
                metadata = self.context.get_registered_star("astrbot_plugin_get_px")
                old = getattr(metadata, "star_cls", None)
                if old is None or old._cfg_bool("checkin_enabled", True):
                    raise RuntimeError("請先關閉舊插件簽到，再載入朋友卡以搬移資料")
                async with old.checkin_store._lock:
                    await asyncio.to_thread(copy_legacy_database, source, target)
            bridge = create_affection_bridge(
                self.context,
                self._cfg_str("checkin_affection_source", "搭配其他插件"),
                self._cfg_str("checkin_affection_plugin", "Favour Ultra"),
            )
            zone = self._cfg_str("checkin_shop_timezone", "Asia/Taipei")
            self.checkin_store = await asyncio.to_thread(CheckinStore, self.data_dir, bridge, zone,
                (self._cfg_get("checkin_rice_min", 50), self._cfg_get("checkin_rice_max", 100)),
                (self._cfg_get("checkin_affection_min", 0.05), self._cfg_get("checkin_affection_max", 0.50)))
            self.image_quota = ImageQuotaLink(self.context, self.checkin_store,
                self._cfg_str("checkin_shop_timezone", "Asia/Taipei"))
            self.image_quota.install()
            self.discord_menu_privacy = DiscordMenuPrivacyLink(self.context)
            self.discord_menu_privacy.install()
            self.checkin_cache = CheckinCardCache(self.data_dir / "checkin_card_cache", timezone=zone)
            await asyncio.to_thread(self.checkin_cache.cleanup_expired, force=True)
            self.downloader = AvatarDownloader(self.data_dir / "temp", proxy_url=self.proxy_url)
            self.holiday_calendar = HolidayCalendar(self.data_dir, plugin_version=PLUGIN_VERSION, proxy_url=self.proxy_url)
            self._holiday_refresh_task = asyncio.create_task(self._refresh_holiday_calendar())
            self._status_handler = self.migration_status
            self.context.register_web_api(f"/{PLUGIN_NAME}/status", self._status_handler, ["GET"], "Read friend-card migration and balance status")
            self.manager_api.register()
        except BaseException:
            await self.terminate()
            raise
        logger.info(f"{LOG_PREFIX} 朋友卡已載入: version={PLUGIN_VERSION}")

    async def _refresh_holiday_calendar(self):
        try:
            await self.holiday_calendar.refresh_if_due()
        except Exception as exc:
            logger.warning(f"{LOG_PREFIX} 節日資料更新失敗: error_type={type(exc).__name__}")

    async def terminate(self):
        if self.discord_menu_privacy is not None:
            self.discord_menu_privacy.close()
        if self.image_quota is not None:
            self.image_quota.close()
        self.manager_api.unregister()
        if self._status_handler is not None:
            # AstrBot exposes registration but no public unregister method.
            routes = self.context.registered_web_apis
            routes[:] = [r for r in routes if r[1] is not self._status_handler]
            self._status_handler = None
        if self._holiday_refresh_task is not None:
            self._holiday_refresh_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._holiday_refresh_task
            self._holiday_refresh_task = None
        await self.checkin_greeting.close()
        if self.downloader is not None:
            await self.downloader.close()
            self.downloader = None

    @filter.on_astrbot_loaded()
    async def connect_image_quota(self):
        if self.image_quota is not None:
            self.image_quota.install()
        if self.discord_menu_privacy is not None:
            self.discord_menu_privacy.install()

    @filter.on_plugin_loaded(priority=-100)
    async def image_plugin_loaded(self, metadata):
        if metadata.name == IMAGE_PLUGIN and self.image_quota is not None:
            self.image_quota.install()

    @filter.command("朋友卡")
    async def cmd_friend_card(self, event: AstrMessageEvent):
        """開啟朋友卡選單，使用簽到、商店、成就、農田與展示功能。"""
        try:
            await open_friend_card(self, event)
        finally:
            event.stop_event()

    @filter.event_message_type(filter.EventMessageType.ALL, priority=1)
    async def track_ciallo(self, event: AstrMessageEvent):
        """Count received human greetings without replying or consuming the event."""
        message_obj = getattr(event, "message_obj", None)
        raw = getattr(message_obj, "raw_message", None)
        if getattr(getattr(raw, "author", None), "bot", False):
            return
        if str(event.get_sender_id()) == str(event.get_self_id()):
            return
        message_text = getattr(event, "message_str", None)
        if not isinstance(message_text, str) or not message_text:
            return
        message_id = str(getattr(message_obj, "message_id", "") or "")
        if message_id and self.checkin_store is not None:
            await self.checkin_store.count_ciallo(str(event.get_sender_id()),
                f"{event.get_platform_name()}:{event.get_group_id()}:{message_id}", message_text)

    @filter.button_action("friend_card.shop")
    async def friend_shop_button(self, event: AstrMessageEvent):
        try:
            await handle_shop_button(self, event)
        finally:
            event.stop_event()

    async def migration_status(self):
        from quart import jsonify
        from astrbot.core.star.star_handler import star_handlers_registry
        snapshot = await self.checkin_store.export_snapshot()
        members = []
        for row in snapshot["users"]:
            profile = await self.checkin_store.find_profile(row["user_id"])
            members.append({"user_id": profile.user_id, "coins": profile.coins,
                "affection": profile.affection, "total_days": profile.total_days})
        return jsonify({"version": PLUGIN_VERSION,
            "affection_source": self._cfg_str("checkin_affection_source", "搭配其他插件"),
            "snapshot_digest": snapshot_digest(snapshot),
            "counts": {k: len(v) for k, v in snapshot.items() if isinstance(v, list)},
            "members": members,
            "migration_backup": (self.data_dir / "checkin.before-migration.sqlite3").exists(),
            "handlers": [{"name": h.handler_name, "enabled": h.enabled, "module": h.handler_module_path}
                for h in star_handlers_registry if h.handler_module_path in
                (self.__class__.__module__, "data.plugins.astrbot_plugin_get_px.main")]})

    @filter.command("签到", alias={"簽到"})
    async def cmd_checkin(self, event: AstrMessageEvent):
        """每日簽到並傳送朋友卡。"""
        event.stop_event()
        async for result in self._handle_checkin(event):
            yield result


    @filter.command("签到状态", alias={"簽到狀態"})
    async def cmd_checkin_status(self, event: AstrMessageEvent):
        """查看白飯、好感度與連續簽到狀態。"""
        event.stop_event()
        async for result in self._handle_checkin_status(event):
            yield result


    @filter.regex(CHECKIN_REGEX_PATTERN)
    async def checkin_auto_trigger(self, event: AstrMessageEvent):
        """純文字觸發簽到。"""
        if not self._cfg_bool("checkin_enabled", True):
            return
        event.stop_event()
        async for result in self._handle_checkin(event, silent_when_disabled=True):
            yield result


    @filter.command_group("签到管理", alias={"簽到管理"})
    @filter.permission_type(filter.PermissionType.ADMIN)
    def checkin_admin(self):
        """管理員簽到維護功能。"""


    @filter.permission_type(filter.PermissionType.ADMIN)
    @checkin_admin.command("预览", alias={"預覽"})
    async def cmd_checkin_preview(self, event: AstrMessageEvent):
        """使用真實使用者資料與問候設定預覽朋友卡，不寫入簽到資料。"""
        event.stop_event()
        async for result in self._handle_checkin_preview(event):
            yield result


    def _checkin_flow_lock(self, user_id: str) -> asyncio.Lock:
        locks = getattr(self, "_checkin_flow_locks", None)
        if locks is None:
            locks = weakref.WeakValueDictionary()
            self._checkin_flow_locks = locks
        lock = locks.get(user_id)
        if lock is None:
            lock = asyncio.Lock()
            locks[user_id] = lock
        return lock


    def _cfg_get(self, key: str, default=None):
        config = getattr(self, "config", None)
        if config is None:
            return default
        for group_key in self._CONFIG_GROUP_KEYS:
            try:
                group = config.get(group_key)
            except Exception:
                group = None
            if group is None:
                continue
            try:
                if key in group:
                    return group[key]
            except Exception:
                pass
        try:
            return config.get(key, default)
        except Exception:
            return default


    def _cfg_contains(self, key: str) -> bool:
        config = getattr(self, "config", None)
        if config is None:
            return False
        for group_key in self._CONFIG_GROUP_KEYS:
            try:
                group = config.get(group_key)
            except Exception:
                group = None
            if group is None:
                continue
            try:
                if key in group:
                    return True
            except Exception:
                pass
        try:
            return key in config
        except Exception:
            return False


    def _cfg_str(self, key: str, default: str = "") -> str:
        val = self._cfg_get(key, default)
        return str(val).strip() if val is not None else default


    def _cfg_int(self, key: str, default: int, lo: int, hi: int) -> int:
        raw = self._cfg_get(key, default)
        if isinstance(raw, (bool, float)):
            return default
        try:
            val = int(raw)
        except (TypeError, ValueError):
            return default
        return val if lo <= val <= hi else default


    def _cfg_float(self, key: str, default: float, lo: float, hi: float) -> float:
        try:
            val = float(self._cfg_get(key, default))
        except (TypeError, ValueError):
            return default
        return val if lo <= val <= hi else default


    def _cfg_bool(self, key: str, default: bool) -> bool:
        val = self._cfg_get(key, default)
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            return val.lower() in ("true", "1", "yes")
        return bool(val) if val is not None else default
