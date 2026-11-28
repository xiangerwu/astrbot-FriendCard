import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from astrbot_plugin_friend_card.main import FriendCardPlugin
from test_checkin_card import _profile, _record


ROOT = Path(__file__).resolve().parents[1]


def test_fork_has_independent_identity_and_no_removed_runtime_modules():
    main = importlib.import_module("astrbot_plugin_friend_card.main")
    assert main.PLUGIN_NAME == "astrbot_plugin_friend_card"
    assert main.PLUGIN_VERSION == "v0.7.16"
    assert "discord" in (ROOT / "metadata.yaml").read_text(encoding="utf-8")
    for directory in ("pixiv", "tools", "plugin_api"):
        assert not (ROOT / directory).exists()
    assert (ROOT / "pages/dashboard/index.html").is_file()
    for path in (ROOT / "checkin").glob("*.py"):
        importlib.import_module(f"astrbot_plugin_friend_card.checkin.{path.stem}")
    schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
    assert not {"pixiv_source", "image_output", "content_dedupe"} & schema.keys()


@pytest.mark.asyncio
async def test_uncached_card_survives_until_caller_sends_and_has_png_extension(tmp_path):
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {"checkin_avatar_enabled": False}
    output = tmp_path / "t2i-result.jpg"
    Image.new("RGBA", (3080, 945), "white").save(output, format="PNG")
    plugin.html_render = AsyncMock(return_value=str(output))
    path, tier = await plugin._render_checkin_card_with_fallback(
        SimpleNamespace(), profile=_profile(), record=_record(), background=None,
        bot_name="小鯨魚", preferred_tier="省流量",
    )
    assert tier == "省流量" and path.is_file() and path.suffix == ".png"
    with Image.open(path) as image:
        assert image.size == (3080, 945) and image.format == "PNG"


@pytest.mark.asyncio
async def test_initialized_plugin_signin_duplicate_status_and_shutdown(tmp_path, monkeypatch):
    import sqlite3
    from astrbot_plugin_friend_card import main
    from astrbot_plugin_friend_card.checkin import favour_bridge
    from test_favour_bridge import FavourDBManager

    db = FavourDBManager(tmp_path / "favour")
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("CREATE TABLE favour_records (id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, session_id TEXT NOT NULL, favour REAL NOT NULL, relationship TEXT NOT NULL DEFAULT '', is_unique BOOLEAN NOT NULL DEFAULT 0, username TEXT NOT NULL DEFAULT '', created_at DATETIME, updated_at DATETIME, last_interaction DATETIME)")
    await db.init_db()
    await db.update_favour("123", "大肥魚:123", favour=63.0)
    master = SimpleNamespace(
        db_manager=db, min_favour_value=-200, max_favour_value=1000, default_favour=0,
        favour_levels=[{"min": -200, "name": "普通"}],
        _get_session_id=lambda event, target_uid: "大肥魚:" + target_uid,
    )
    routes = []
    context = SimpleNamespace(get_registered_star=lambda name: SimpleNamespace(star_cls=master, activated=True),
        registered_web_apis=routes, register_web_api=lambda *args: routes.append(args))
    def data_dir(name):
        assert name == "astrbot_plugin_friend_card"
        return tmp_path / "friend-data"
    monkeypatch.setattr(main.StarTools, "get_data_dir", data_dir)
    monkeypatch.setattr(main.HolidayCalendar, "refresh_if_due", AsyncMock(return_value=False))
    previous = favour_bridge._default
    plugin = FriendCardPlugin(context, {"checkin_avatar_enabled": False, "checkin_greeting_mode": "local"})
    rendered = []
    async def render(template, data, **kwargs):
        rendered.append(data)
        output = tmp_path / f"render-{len(rendered)}.jpg"
        Image.new("RGBA", (3080, 945), "white").save(output, format="PNG")
        return str(output)
    plugin.html_render = render
    extra = {}
    event = SimpleNamespace(
        get_sender_id=lambda: "123", get_sender_name=lambda: "測試朋友",
        get_group_id=lambda: "456", get_platform_name=lambda: "discord",
        stop_event=lambda: None, set_extra=extra.__setitem__, get_extra=extra.get,
        chain_result=lambda chain: chain, plain_result=lambda text: text, send=AsyncMock(),
    )
    try:
        await plugin.initialize()
        event.message_obj = SimpleNamespace(raw_message=SimpleNamespace())
        event.get_button_interaction = lambda: SimpleNamespace(data={"uid": "123", "page": 0, "action": "checkin"})
        await plugin.friend_shop_button(event)
        first = await plugin.checkin_store.get_profile("123")
        assert 63.05 <= first.affection <= 63.5 and first.total_days == 1
        assert [item async for item in plugin.cmd_checkin(event)] == []
        repeated = await plugin.checkin_store.get_profile("123")
        assert (repeated.affection, repeated.coins, repeated.total_days) == (first.affection, first.coins, 1)
        assert [item async for item in plugin.cmd_checkin_status(event)] == []
        assert event.send.await_count == 3
        assert [data["checkin_stamp"] for data in rendered] == ["已簽到", "今日已簽到"]
        # Status reuses the duplicate card already rendered for today's record.
        assert event.send.await_args_list[1].args == event.send.await_args_list[2].args
        before_display = await plugin.checkin_store.export_snapshot()
        plugin._card_button_cooldowns["123"] = 0
        event.get_button_interaction = lambda: SimpleNamespace(data={"uid": "123", "page": 0, "action": "display"})
        await plugin.friend_shop_button(event)
        from astrbot.api.message_components import Image as ImageComponent
        displayed = event.send.await_args.args[0]
        assert len(displayed) == 1 and isinstance(displayed[0], ImageComponent)
        assert await plugin.checkin_store.export_snapshot() == before_display
        await plugin.checkin_store.balance_operation(user_id="123", request_id="manager-rice-001", kind="rice", rice_delta=20)
        assert [item async for item in plugin.cmd_checkin(event)] == []
        assert len(rendered) == 3
        assert rendered[-1]["coins_total"] == first.coins + 20
        assert not (plugin.data_dir / "image_index.sqlite3").exists()
    finally:
        await plugin.terminate()
        favour_bridge._default = previous
    assert plugin.downloader is None and plugin._holiday_refresh_task is None
