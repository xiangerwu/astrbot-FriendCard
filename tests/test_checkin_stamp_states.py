from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock
from PIL import Image
from dataclasses import replace

import pytest
from jinja2 import Template

from test_checkin_card import _profile, _record
from astrbot_plugin_friend_card.checkin.card import build_checkin_card_data, get_checkin_card_template
from astrbot_plugin_friend_card.checkin.cache import CheckinCardCache
from astrbot_plugin_friend_card.main import FriendCardPlugin


@pytest.mark.parametrize("state,stamp", [("signed", "已簽到"), ("duplicate", "今日已簽到"), ("unsigned", ""), ("failed", "簽到失敗")])
def test_state_controls_stamp(state, stamp):
    data = build_checkin_card_data(profile=_profile(), record=_record(), bot_name="小鯨魚", checkin_state=state)
    assert data["checkin_stamp"] == stamp
    html = Template(get_checkin_card_template()).render(**data)
    result = html.split('<section class="result ', 1)[1].split('</section>', 1)[0]
    if stamp:
        assert f"<strong>{stamp}</strong>" in result
    else:
        assert "<strong>" not in result and "<span>" not in result


def test_repeat_checkin_does_not_reuse_success_stamp_cache():
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {"checkin_avatar_enabled": False}
    with TemporaryDirectory() as temp:
        plugin.checkin_cache = CheckinCardCache(Path(temp))
        keys = []
        for state in ("signed", "duplicate", "unsigned", "failed"):
            event = SimpleNamespace(get_extra=lambda *_, state=state: state)
            keys.append(plugin._checkin_card_cache_key(event, profile=_profile(), record=_record(), background=None, bot_name="小鯨魚"))
        assert len(set(keys)) == 4


@pytest.mark.asyncio
async def test_failed_write_card_has_no_invented_balance_and_falls_back_to_text(tmp_path):
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {}
    path = tmp_path / "failure.png"
    Image.new("RGBA", (3080, 945), (255, 255, 255, 0)).save(path)
    plugin._render_checkin_card = AsyncMock(return_value=str(path))
    event = SimpleNamespace(get_platform_name=lambda: "aiocqhttp", get_sender_name=lambda: "測試朋友", chain_result=lambda chain: chain, plain_result=lambda text: text)
    result = await plugin._checkin_failure_result(event)
    assert len(result) == 1
    data = plugin._render_checkin_card.await_args.kwargs["prepared_data"]
    assert data["checkin_stamp"] == "簽到失敗"
    assert data["coins_total"] == "—"
    plugin._render_checkin_card.side_effect = RuntimeError("renderer unavailable")
    assert await plugin._checkin_failure_result(event) == "簽到失敗，請稍後再試"


@pytest.mark.asyncio
@pytest.mark.parametrize("signed", [False, True])
async def test_status_card_reads_current_totals_without_checking_in(tmp_path, signed):
    from astrbot_plugin_friend_card.checkin.store import CheckinStore
    from astrbot_plugin_friend_card.checkin.card import CardBackground
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {}
    clock_store = CheckinStore(tmp_path / "clock")
    profile = replace(_profile(), last_checkin_date=clock_store.today_key() if signed else "")
    plugin.checkin_store = SimpleNamespace(
        favour_bridge=None, today_key=clock_store.today_key, now_iso=clock_store.now_iso, daily_reward=clock_store.daily_reward,
        get_profile=AsyncMock(return_value=profile),
        get_user_preference=AsyncMock(return_value=SimpleNamespace(current_theme_id="default")),
        get_today_record=AsyncMock(return_value=_record() if signed else None),
        checkin=AsyncMock(),
    )
    plugin._prepare_checkin_background = AsyncMock(return_value=CardBackground(mode="custom"))
    path = tmp_path / "status.png"
    Image.new("RGBA", (3080, 945)).save(path)
    plugin._render_checkin_card_with_fallback = AsyncMock(return_value=(path, "省流量"))
    state = {}
    event = SimpleNamespace(get_platform_name=lambda: "discord", get_sender_id=lambda: profile.user_id, get_sender_name=lambda: "朋友", set_extra=state.__setitem__, chain_result=lambda value: value, send=AsyncMock())
    assert [item async for item in plugin._handle_checkin_status(event)] == []
    plugin.checkin_store.checkin.assert_not_awaited()
    event.send.assert_awaited_once()
    assert state["friend_card_checkin_state"] == ("duplicate" if signed else "unsigned")
    record = plugin._render_checkin_card_with_fallback.await_args.kwargs["record"]
    assert record.total_coins_after == profile.coins
    assert record.total_days_after == profile.total_days
    if not signed:
        assert record.coins_reward == 0 and record.affection_reward == 0
