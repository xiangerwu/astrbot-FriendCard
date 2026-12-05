from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from astrbot.core.platform.button_interaction import decode_button_callback
from astrbot_plugin_friend_card.checkin.discord_shop import discord_view, handle_shop_button
from astrbot_plugin_friend_card.checkin.factory_engine import STATIONS
from astrbot_plugin_friend_card.checkin.factory_ui import STATION_ICONS, STATION_STRIP, factory_page, manual_page
from astrbot_plugin_friend_card.checkin.store import CheckinStore


@pytest.mark.asyncio
async def test_factory_private_pages_and_purchase(tmp_path):
    store = CheckinStore(tmp_path)
    await store.checkin(user_id="123", username="玩家", bot_name="鯨")
    plugin = SimpleNamespace(checkin_store=store, _cfg_bool=lambda key, default: True)
    before = await store.find_coins("123")
    state = await store.factory_status("123")
    for i in range(16):
        panel = factory_page("123", state, i)
        for chain in (panel, manual_page("123", i, 2)):
            view = await discord_view(chain[1:])
            ids = [button.custom_id for button in view.children]
            assert len(ids) == len(set(ids)), f"Duplicate Discord button ID on page {i}"
        if i == 0:
            fields = panel[0].to_discord_embed().fields
            assert [f.name for f in fields] == ["錢包", "預估日產", "待領白飯", "運轉狀態"]
            assert [f.inline for f in fields] == [True, True, True, False]
        elif 2 <= i <= 10:
            assert "站內庫存" in [f.name for f in panel[0].to_discord_embed().fields]
            diagram = panel[0].to_discord_embed().description.split("\n")
            assert diagram[1].count("→") == 4 and diagram[4].count("←") == 3
        else:
            assert not panel[0].fields
        assert [b.label for b in panel[-1].buttons] == ["手冊", "回總覽" if 2 <= i <= 10 else "回米廠" if i in (11, 12) else "回上層"]

    async def press(data, private=True, sender="123", click_id=789):
        raw = SimpleNamespace(id=click_id, followup=SimpleNamespace(send=AsyncMock()),
                              message=SimpleNamespace(flags=SimpleNamespace(ephemeral=private)),
                              edit_original_response=AsyncMock())
        event = SimpleNamespace(get_platform_name=lambda: "discord", get_sender_id=lambda: sender,
                                get_button_interaction=lambda: SimpleNamespace(data=data),
                                message_obj=SimpleNamespace(raw_message=raw))
        await handle_shop_button(plugin, event)
        return raw

    raw = await press({"uid": "123", "action": "factory", "page": 2})
    native = raw.edit_original_response.await_args.kwargs["view"]
    _, buy = decode_button_callback(next(b.custom_id for b in native.children if "購入" in b.label))
    async def follow(view, label):
        _, data = decode_button_callback(next(b.custom_id for b in view.children if b.label == label))
        return (await press(data)).edit_original_response.await_args.kwargs
    manual = await follow(native, "手冊")
    assert "農田" in manual["embed"].title
    next_page = await follow(manual["view"], "下一頁 ▶")
    restored = await follow(next_page["view"], "回上層")
    assert restored["embed"].title == "🍚 農田"
    for index, name in enumerate(STATIONS):
        label = f"{STATION_ICONS[index]} {STATION_STRIP[index]}"
        station = await follow(native, label)
        assert station["embed"].title.endswith(name)
        assert station["embed"].description.count("LV 0") == 9
        assert station["embed"].description.count("▲") == 1
        selected = next(b for b in station["view"].children if b.label == label)
        assert selected.style.name in ("primary", "blurple")
    last = await follow(native, "◀ 上一站")
    assert last["embed"].title.endswith(STATIONS[-1])
    first = await follow(last["view"], "下一站 ▶")
    assert first["embed"].title.endswith(STATIONS[0])
    overview = await follow(restored["view"], "回總覽")
    assert (await follow(overview["view"], "設施"))["embed"].title.endswith(STATIONS[0])
    assert "米種" not in [b.label for b in overview["view"].children]
    mill = await follow(native, "🏭 米廠")
    recipes = await follow(mill["view"], "米種")
    assert (await follow(recipes["view"], "回米廠"))["embed"].title == mill["embed"].title
    operating = dict(state, levels=[2] * 9, maintained=False, preserved=False, maintenance_cost=1)
    for page, expected in ((0, {"maintain", "preserve"}), (13, set())):
        view = await discord_view(factory_page("123", operating, page)[1:])
        actions = [decode_button_callback(b.custom_id)[1] for b in view.children]
        assert {a["op"] for a in actions if "op" in a} == expected
        assert all(a["page"] == 0 and isinstance(a["price"], int) for a in actions if "op" in a)
    home = await follow(overview["view"], "回上層")
    assert "朋友卡" in home["embed"].title
    assert buy["price"] == 5
    assert (await press(buy, private=False)).followup.send.await_args.kwargs["ephemeral"]
    assert (await press(buy, sender="456")).followup.send.await_args.kwargs["ephemeral"]
    assert await store.find_coins("123") == before
    await press(buy)
    await press(buy)
    stale = await press(buy, click_id=790)
    assert stale.followup.send.await_args.kwargs["ephemeral"]
    assert await store.find_coins("123") == before - 5
