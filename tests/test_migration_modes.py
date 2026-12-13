import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from astrbot_plugin_friend_card.checkin import favour_bridge
from astrbot_plugin_friend_card.checkin.migration import copy_legacy_database, snapshot_digest
from astrbot_plugin_friend_card.checkin.store import CheckinStore
from astrbot_plugin_friend_card.checkin.rules import affection_level


@pytest.mark.asyncio
async def test_local_mode_and_migration_preserve_records_without_awarding_twice(tmp_path, monkeypatch):
    monkeypatch.setattr(favour_bridge, "_default", object())
    context = SimpleNamespace(get_registered_star=Mock(side_effect=AssertionError("local mode must not call Favour")))
    assert favour_bridge.create_affection_bridge(context, "自己") is None
    source = CheckinStore(tmp_path / "old")
    first = await source.checkin(user_id="123", username="朋友", bot_name="小鯨魚")
    assert 0.05 <= first.record.affection_reward <= 0.5
    before = await source.export_snapshot()
    target_path = tmp_path / "new/checkin.sqlite3"
    copy_legacy_database(source._db_path, target_path)
    backup_path = target_path.with_name("checkin.before-migration.sqlite3")
    initial_backup = backup_path.read_bytes()
    target = CheckinStore(target_path.parent)
    assert snapshot_digest(await target.export_snapshot()) == snapshot_digest(before)
    duplicate = await target.checkin(user_id="123", username="朋友", bot_name="小鯨魚")
    assert duplicate.duplicate
    assert duplicate.profile == first.profile
    assert affection_level(0)["name"] == "陌生"
    await target.add_coins(user_id="123", amount=1)
    copy_legacy_database(source._db_path, target_path)
    assert (await target.get_profile("123")).coins == first.profile.coins + 1
    assert snapshot_digest(await source.export_snapshot()) == snapshot_digest(before)
    assert backup_path.read_bytes() == initial_backup


def test_unknown_external_provider_does_not_fall_back():
    with pytest.raises(ValueError):
        favour_bridge.create_affection_bridge(None, "搭配其他插件", "unknown")


def test_retired_plugin_disables_only_its_checkin_handlers(monkeypatch):
    from astrbot.core.star.star_handler import star_handlers_registry
    workspace = Path(__file__).resolve().parents[2]
    if workspace.name == "projects":
        workspace = workspace.parent
    old_main = workspace / "private_plugins/astrbot_plugin_get_px/main.py"
    if not old_main.parent.exists():
        pytest.skip("Retired astrbot_plugin_get_px checkout is absent")
    tree = ast.parse(old_main.read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GetPxPlugin")
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_disable_retired_checkin_handlers")
    namespace = {}
    exec(compile(ast.Module(body=[method], type_ignores=[]), str(old_main), "exec"), namespace)
    handlers = [SimpleNamespace(handler_name=n, enabled=True) for n in ("cmd_checkin", "checkin_auto_trigger", "cmd_buy_checkin_boost", "cmd_p")]
    monkeypatch.setattr(star_handlers_registry, "get_handlers_by_module_name", lambda module: handlers)
    namespace[method.name](SimpleNamespace(_cfg_bool=lambda *args: False))
    assert [h.enabled for h in handlers] == [False, False, False, True]
