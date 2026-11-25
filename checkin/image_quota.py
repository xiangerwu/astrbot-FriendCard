"""Apply purchased daily quota while retaining the generation plugin's policies."""
from copy import copy
import inspect
from types import MethodType
from datetime import datetime
from zoneinfo import ZoneInfo

from astrbot.api import logger

PLUGIN = "astrbot_plugin_image_generation"


class ImageQuotaLink:
    def __init__(self, context, store, timezone="Asia/Taipei"):
        self.context, self.store = context, store
        self.timezone = ZoneInfo(timezone)
        self.manager = self.original = self.wrapper = None
        self.original_today = self.today_wrapper = None

    def today(self):
        return datetime.now(self.timezone).date().isoformat()

    def install(self):
        metadata = self.context.get_registered_star(PLUGIN)
        star = getattr(metadata, "star_cls", None)
        manager = getattr(star, "usage_manager", None)
        if not getattr(metadata, "activated", False) or manager is None:
            return False
        if self.manager is manager and manager.check_rate_limit is self.wrapper:
            return True
        original = manager.check_rate_limit
        if not hasattr(original, "__func__") or "usage_scope" not in inspect.signature(original).parameters or not callable(getattr(star, "get_usage_scope", None)):
            return False
        self.close()

        def with_purchased_quota(current, user_id, **kwargs):
            scope = kwargs.get("usage_scope") or user_id
            day = current._today()
            bonus = self.store.quota_bonus(scope, day)
            if not bonus:
                return original(user_id, **kwargs)
            # Reuse native blacklist/whitelist/cooldown/reservation logic on a
            # read-only accounting view. Never rewrite actual usage or global limits.
            shadow = copy(current)
            counts = dict(current._usage_data.get(day, {}))
            counts[scope] = counts.get(scope, 0) - bonus
            shadow._usage_data = {**current._usage_data, day: counts}
            return original.__func__(shadow, user_id, **kwargs)

        self.manager, self.original = manager, original
        self.original_today = manager._today
        self.today_wrapper = self.today
        manager._today = self.today_wrapper
        self.wrapper = MethodType(with_purchased_quota, manager)
        manager.check_rate_limit = self.wrapper
        return True

    def close(self):
        if self.manager is not None and self.manager.check_rate_limit is self.wrapper:
            self.manager.check_rate_limit = self.original
        if self.manager is not None and self.manager._today is self.today_wrapper:
            self.manager._today = self.original_today
        self.manager = self.original = self.wrapper = None
        self.original_today = self.today_wrapper = None

    def purchase_context(self, event):
        if not self.install():
            raise ValueError("通用生圖額度連動尚未就緒，未扣白飯")
        star = self.context.get_registered_star(PLUGIN).star_cls
        manager = self.manager
        scope = star.get_usage_scope(event)
        expected = f"user:{event.get_platform_name()}:{event.get_sender_id()}"
        if scope != expected:
            raise ValueError("通用生圖尚未啟用個人額度，未扣白飯")
        if not manager.is_daily_limit_enabled():
            raise ValueError("通用生圖未啟用每日限制，無須購買額度")
        session = event.unified_msg_origin
        if manager.is_session_blocked(session):
            raise ValueError("此會話目前停用生圖，未扣白飯")
        if manager.is_limit_exempt(session, is_admin=star.is_usage_limit_admin(event)):
            raise ValueError("你目前享有不限額生圖，無須購買額度")
        return scope, manager._today()


def quota_status(context, enabled: bool, timezone="Asia/Taipei") -> dict:
    result = {"plugin": PLUGIN, "enabled": enabled, "connected": False,
              "daily_limit_enabled": False, "daily_limit": None, "timezone": timezone}
    if not enabled:
        return result
    try:
        metadata = context.get_registered_star(PLUGIN)
        if metadata is None or not metadata.activated:
            return result
        manager = metadata.star_cls.usage_manager
        result.update(connected=True,
                      daily_limit_enabled=manager.is_daily_limit_enabled(),
                      daily_limit=manager.get_daily_limit(),
                      purchases_ready=getattr(getattr(manager, "check_rate_limit", None), "__name__", "") == "with_purchased_quota")
    except Exception as exc:
        logger.warning(f"[FriendCard] 生圖額度連線失敗: error_type={type(exc).__name__}")
    return result
