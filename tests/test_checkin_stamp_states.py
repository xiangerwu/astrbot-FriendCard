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
async def test_failure_card_cleans_up_invalid_and_sent_temp_pngs(tmp_path):
    from astrbot_plugin_friend_card.checkin.store import CheckinStore

    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {"checkin_enabled": True}
    plugin.checkin_store = CheckinStore(tmp_path / "store")
    plugin.checkin_store.checkin = AsyncMock(side_effect=RuntimeError("db write failed"))

    # Invalid PNG produced by renderer must be removed on validation failure.
    bad_path = tmp_path / "bad_failure.png"
    Image.new("RGBA", (100, 100), (255, 255, 255, 0)).save(bad_path)
    plugin._render_checkin_card = AsyncMock(return_value=str(bad_path))
    event = SimpleNamespace(
        get_platform_name=lambda: "aiocqhttp",
        get_sender_id=lambda: "123",
        get_sender_name=lambda: "測試朋友",
        get_group_id=lambda: "",
        chain_result=lambda chain: chain,
        plain_result=lambda text: text,
        send=AsyncMock(),
    )
    assert await plugin._checkin_failure_result(event) == "簽到失敗，請稍後再試"
    assert not bad_path.exists()

    # Valid failure card sent by _handle_checkin must be deleted after event.send.
    good_path = tmp_path / "good_failure.jpg"
    Image.new("RGBA", (3080, 945), (255, 255, 255, 0)).save(good_path, format="PNG")
    plugin._render_checkin_card = AsyncMock(return_value=str(good_path))
    outputs = [item async for item in plugin._handle_checkin(event)]
    assert outputs == []
    event.send.assert_awaited_once()
    assert not good_path.exists()
    assert not good_path.with_suffix(".png").exists()

    # If sending fails, temp PNG is still deleted and plain text is yielded.
    good_path2 = tmp_path / "good_failure2.png"
    Image.new("RGBA", (3080, 945), (255, 255, 255, 0)).save(good_path2)
    plugin._render_checkin_card = AsyncMock(return_value=str(good_path2))
    event.send = AsyncMock(side_effect=RuntimeError("network error"))
    outputs = [item async for item in plugin._handle_checkin(event)]
    assert outputs == ["簽到失敗，請稍後再試"]
    assert not good_path2.exists()


@pytest.mark.asyncio
async def test_status_resets_broken_streak_and_stays_read_only_for_new_users(tmp_path):
    import sqlite3
    from astrbot_plugin_friend_card.checkin.store import CheckinStore
    from astrbot_plugin_friend_card.checkin.card import CardBackground

    store = CheckinStore(tmp_path / "store")
    store.today_key = lambda: "2026-11-28"
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {"checkin_enabled": True}
    plugin.checkin_store = store
    plugin.checkin_cache = None
    plugin._prepare_checkin_background = AsyncMock(return_value=CardBackground(mode="fallback"))

    def make_event(uid):
        state = {}
        return SimpleNamespace(
            get_platform_name=lambda: "discord",
            get_sender_id=lambda: uid,
            get_sender_name=lambda: "新朋友",
            get_group_id=lambda: "",
            set_extra=state.__setitem__,
            get_extra=state.get,
            chain_result=lambda value: value,
            plain_result=lambda text: text,
            send=AsyncMock(),
        )

    # 1. New user: status and image_only display must NOT insert any DB rows.
    for image_only in (False, True):
        card_path = tmp_path / f"new-{image_only}.png"
        Image.new("RGBA", (3080, 945)).save(card_path)
        plugin._render_checkin_card_with_fallback = AsyncMock(return_value=(card_path, "省流量"))
        ev = make_event("brand_new_user")
        assert [item async for item in plugin._handle_checkin_status(ev, image_only=image_only)] == []
        ev.send.assert_awaited_once()
        record = plugin._render_checkin_card_with_fallback.await_args.kwargs["record"]
        assert record.total_days_after == 0 and record.streak_days_after == 0
        assert await store.find_profile("brand_new_user") is None
        assert await store.find_user_preference("brand_new_user") is None

    # 2. User with broken streak (last check-in 2 days ago): card & text show 0 streak.
    store.today_key = lambda: "2026-11-26"
    await store.checkin(user_id="streak_user", username="老朋友", bot_name="小鯨魚")
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE checkin_users SET streak_days=12 WHERE user_id='streak_user'")
        conn.commit()

    # Yesterday (2026-11-27): streak still intact (12).
    store.today_key = lambda: "2026-11-27"
    card_yest = tmp_path / "yest.png"
    Image.new("RGBA", (3080, 945)).save(card_yest)
    plugin._render_checkin_card_with_fallback = AsyncMock(return_value=(card_yest, "省流量"))
    ev_yest = make_event("streak_user")
    assert [item async for item in plugin._handle_checkin_status(ev_yest)] == []
    assert plugin._render_checkin_card_with_fallback.await_args.kwargs["record"].streak_days_after == 12

    # Two days later (2026-11-28): streak broken -> card and text fallback both show 0.
    store.today_key = lambda: "2026-11-28"
    card_broken = tmp_path / "broken.png"
    Image.new("RGBA", (3080, 945)).save(card_broken)
    plugin._render_checkin_card_with_fallback = AsyncMock(return_value=(card_broken, "省流量"))
    ev_broken = make_event("streak_user")
    assert [item async for item in plugin._handle_checkin_status(ev_broken, image_only=True)] == []
    assert plugin._render_checkin_card_with_fallback.await_args.kwargs["record"].streak_days_after == 0

    plugin._render_checkin_card_with_fallback = AsyncMock(side_effect=RuntimeError("render fail"))
    ev_text = make_event("streak_user")
    text_out = [item async for item in plugin._handle_checkin_status(ev_text)]
    assert len(text_out) == 1 and "連續簽到: 0 天" in text_out[0]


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


@pytest.mark.asyncio
async def test_render_deadline_cancels_hung_renderer(monkeypatch):
    import asyncio
    from astrbot_plugin_friend_card.checkin import artwork
    plugin = object.__new__(FriendCardPlugin)
    plugin._prepare_checkin_card_data = AsyncMock(return_value={})
    cancelled = []
    async def hung(*args, **kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(True)
    plugin._render_checkin_card = hung
    timeout = asyncio.timeout
    def short_timeout(seconds):
        assert seconds == 60
        return timeout(0.01)
    monkeypatch.setattr(artwork.asyncio, "timeout", short_timeout)
    with pytest.raises(TimeoutError):
        await plugin._render_checkin_card_with_fallback(
            SimpleNamespace(), profile=_profile(), record=_record(),
            background=None, bot_name="test", preferred_tier="极致")
    assert cancelled == [True]
