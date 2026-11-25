"""Read the active image-generation plugin's quota without issuing images."""
from astrbot.api import logger

PLUGIN = "astrbot_plugin_image_generation"


def quota_status(context, enabled: bool) -> dict:
    result = {"plugin": PLUGIN, "enabled": enabled, "connected": False,
              "daily_limit_enabled": False, "daily_limit": None}
    if not enabled:
        return result
    try:
        metadata = context.get_registered_star(PLUGIN)
        if metadata is None or not metadata.activated:
            return result
        manager = metadata.star_cls.usage_manager
        result.update(connected=True,
                      daily_limit_enabled=manager.is_daily_limit_enabled(),
                      daily_limit=manager.get_daily_limit())
    except Exception as exc:
        logger.warning(f"[FriendCard] 生圖額度連線失敗: error_type={type(exc).__name__}")
    return result
