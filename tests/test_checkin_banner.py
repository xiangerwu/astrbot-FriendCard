from types import SimpleNamespace
from unittest.mock import AsyncMock
from dataclasses import replace

import pytest

from test_checkin_card import _profile, _record
from astrbot_plugin_friend_card.main import FriendCardPlugin
from astrbot_plugin_friend_card.checkin.card import CHECKIN_CARD_HEIGHT, CHECKIN_CARD_WIDTH
from astrbot_plugin_friend_card.checkin.quality import CHECKIN_RENDER_TIERS


@pytest.mark.parametrize("score,level,progress", [(63.0, "LV.63", 0), (63.25, "LV.63", 25), (63.99, "LV.63", 99), (64.0, "LV.64", 0), (-0.25, "LV.-1", 75)])
def test_member_level_uses_fractional_progress(score, level, progress):
    from astrbot_plugin_friend_card.checkin.card import build_checkin_card_data
    data = build_checkin_card_data(profile=_profile(), record=replace(_record(), total_affection_after=score), bot_name="小鯨魚")
    assert data["affection_level_label"] == level
    assert data["affection_progress"] == progress


@pytest.mark.asyncio
async def test_fixed_banner_restores_old_checkin_without_online_fetch():
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {"checkin_background_mode": "custom", "checkin_custom_background": "", "checkin_avatar_enabled": False}
    plugin.html_render = AsyncMock(return_value="banner.jpg")
    background = await plugin._restore_checkin_background(SimpleNamespace(), _record())
    assert background.mode == "fallback"
    assert background.illust_id == ""
    assert not background.image_path
    selected = await plugin._prepare_checkin_background(SimpleNamespace(), _record())
    assert selected == background
    from PIL import Image
    from pathlib import Path
    for tier in CHECKIN_RENDER_TIERS.values():
        path = await plugin._render_checkin_card(SimpleNamespace(), profile=_profile(), record=_record(), background=background, bot_name="小鯨魚", render_tier=tier.name)
        with Image.open(path) as im:
            assert im.size == tier.expected_size
            assert im.getpixel((0,0))[3] == im.getpixel((im.width//2,im.height//2))[3] == 0
            assert im.getpixel((im.width//4,im.height//2))[3] == 255
        Path(path).unlink()
    plugin.html_render.assert_not_awaited()
    assert (CHECKIN_CARD_WIDTH, CHECKIN_CARD_HEIGHT) == (3080, 945)
    assert [tier.expected_size for tier in CHECKIN_RENDER_TIERS.values()] == [(3080, 945), (4004, 1229), (5544, 1701)]


@pytest.mark.parametrize("field", ["author", "user"])
def test_discord_avatar_and_default_slot(field):
    from jinja2 import Template
    from astrbot_plugin_friend_card.checkin.card import get_checkin_card_template
    plugin = object.__new__(FriendCardPlugin)
    user = SimpleNamespace(display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/avatars/123/test.png?size=1024&keep=1"))
    event = SimpleNamespace(get_sender_id=lambda: "123", get_platform_name=lambda: "discord", message_obj=SimpleNamespace(raw_message=SimpleNamespace(**{field: user})))
    assert plugin._checkin_avatar_url(event) == "https://cdn.discordapp.com/avatars/123/test.png?size=512&keep=1"
    event.message_obj.raw_message = None
    assert plugin._checkin_avatar_url(event) == ""
    template = Template(get_checkin_card_template())
    assert 'aria-label="預設頭像"' in template.render(avatar_url="")
    rendered = template.render(avatar_url="data:image/png;base64,test")
    assert 'alt="使用者頭像"' in rendered
    assert 'aria-label="預設頭像"' not in rendered


@pytest.mark.asyncio
async def test_discord_card_uses_plain_image(tmp_path):
    from astrbot_plugin_friend_card.checkin.card import checkin_card_components
    from astrbot.api.event import MessageChain
    from astrbot.core.platform.sources.discord.discord_platform_event import DiscordPlatformEvent
    path = tmp_path / "card.png"
    from PIL import Image
    Image.new("RGBA", (3080, 945)).save(path)
    event = SimpleNamespace(get_platform_name=lambda: "discord")
    components = checkin_card_components(event, str(path))
    parser = object.__new__(DiscordPlatformEvent)
    content, files, view, embeds, reference = await parser._parse_to_discord(MessageChain(chain=components))
    try:
        assert not content and view is None and reference is None
        assert len(files) == 1 and not embeds
        assert files[0].fp.read() == path.read_bytes()
    finally:
        for file in files:
            file.close()

@pytest.mark.parametrize("state", ["signed", "duplicate", "unsigned", "failed"])
def test_duplex_back_is_present_without_activating_future_features(state):
    from jinja2 import Template
    from astrbot_plugin_friend_card.checkin.card import get_checkin_card_template, build_checkin_card_data
    data = build_checkin_card_data(profile=_profile(), record=_record(), bot_name="小鯨魚", checkin_state=state)
    html = Template(get_checkin_card_template()).render(**data)
    assert html.count('class="achievement-slot"') == 5
    assert '背景階級｜基礎款' in html
    assert '每日白飯產量' in html and '<strong>0/日</strong>' in html
    assert '施工中' not in html
    assert '金主' not in html and '一個月的招呼' not in html and '友善的人' not in html
    assert 'class="banner card-back"' in html
    assert 'width:3080px' in html and 'left:1580px' in html

def test_daily_rice_production_changes_the_rendered_back_panel():
    from pathlib import Path
    from PIL import Image, ImageChops
    from astrbot_plugin_friend_card.checkin.card import build_checkin_card_data
    from astrbot_plugin_friend_card.checkin.local_card import render_card

    panels = []
    for amount in (0, 37):
        data = build_checkin_card_data(profile=replace(_profile(), daily_rice_production=amount),
                                       record=_record(), bot_name="小鯨魚")
        assert data["daily_rice_production"] == amount
        path = Path(render_card(data, (3080, 945)))
        try:
            with Image.open(path) as card:
                panels.append(card.crop((1650, 600, 2290, 820)).convert("RGB"))
        finally:
            path.unlink()
    assert ImageChops.difference(*panels).getbbox() is not None
