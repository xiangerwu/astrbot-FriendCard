from types import SimpleNamespace

from astrbot_plugin_friend_card.main import FriendCardPlugin  # noqa: F401 - registers handlers
from astrbot.core.star.star_handler import EventType, star_handlers_registry
from astrbot.core.star.filter.permission import PermissionTypeFilter
from astrbot.core.star.filter.command import CommandFilter
from astrbot.core.star.filter.command_group import CommandGroupFilter


def test_registered_commands_allow_only_checkin_and_status_for_members():
    public = {"cmd_checkin", "cmd_checkin_status", "cmd_friend_card"}
    found = set()
    for handler in star_handlers_registry.get_handlers_by_event_type(EventType.AdapterMessageEvent):
        if "astrbot_plugin_friend_card" not in str(handler.handler_module_path):
            continue
        if not any(isinstance(f, (CommandFilter, CommandGroupFilter)) for f in handler.event_filters):
            continue
        found.add(handler.handler_name)
        permissions = [f for f in handler.event_filters if isinstance(f, PermissionTypeFilter)]
        member = SimpleNamespace(is_admin=lambda: False)
        admin = SimpleNamespace(is_admin=lambda: True)
        assert all(f.filter(admin, {}) for f in permissions), handler.handler_name
        assert all(f.filter(member, {}) for f in permissions) == (handler.handler_name in public), handler.handler_name
    assert public <= found
    assert {"checkin_admin", "cmd_checkin_preview"} <= found
    assert not {"checkin_shop", "checkin_theme", "cmd_checkin_shop", "cmd_buy_checkin_affection", "cmd_buy_checkin_quota", "cmd_buy_checkin_boost", "cmd_buy_checkin_theme"} & found

    assert not {"cmd_p", "cmd_pd", "cmd_pr", "checkin_ranking", "cmd_checkin_calendar", "cmd_refresh_checkin_background"} & found


def test_friend_card_replaces_all_shop_command_names():
    names = set()
    for handler in star_handlers_registry.get_handlers_by_event_type(EventType.AdapterMessageEvent):
        if "astrbot_plugin_friend_card" not in str(handler.handler_module_path):
            continue
        for f in handler.event_filters:
            if isinstance(f, CommandFilter):
                names.add(f.command_name)
    assert "朋友卡" in names
    assert not {"商店", "簽到商店", "签到商店"} & names
