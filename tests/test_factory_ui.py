from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from astrbot.core.platform.button_interaction import decode_button_callback
from astrbot_plugin_friend_card.checkin.discord_shop import (
    discord_view,
    handle_shop_button,
)
from astrbot_plugin_friend_card.checkin.factory_engine import STATIONS
from astrbot_plugin_friend_card.checkin.factory_ui import (
    STATION_ICONS,
    STATION_STRIP,
    factory_page,
    manual_page,
    production_map,
)
from astrbot_plugin_friend_card.checkin.store import CheckinStore


def units(content):
    """Station units of the production map; Discord may only wrap at the plain spaces around arrows."""
    parts = content.split(" → ")
    assert len(parts) == 9 and all(" " not in part and "\n" not in part for part in parts)
    return [part.replace("\u2060", "").replace("\u00a0", " ") for part in parts]


def test_production_map_keeps_each_level_beside_its_station():
    shown = units(production_map([3, 2, 0, 1, 1, 1, 1, 1, 6], 2))
    assert shown == ["🌾農田 LV3", "🚂列車 LV2", "__**🏚️穀倉 未建**__", "🚚貨車 LV1", "🏭米廠 LV1",
                     "🐟肥魚 LV1", "❄️冷凍 LV1", "⚙️輸送 LV1", "🍚加工 LV6"]
    # Word joiners never split an emoji from its variation selector.
    assert "\u2060\ufe0f" not in production_map([1] * 9)


def test_manual_titles_drop_redundant_counters():
    daily = manual_page("123", 13, 0)[0]
    assert daily.title == "📖 每日流程" and daily.footer == "白飯工廠手冊"
    assert "24 小時" in daily.description and "10 碗" in daily.description
    assert manual_page("123", 2, 0)[0].title == "📖 農田 · 1/9"


@pytest.mark.asyncio
async def test_factory_private_pages_and_purchase(tmp_path):
    store = CheckinStore(tmp_path)
    await store.checkin(user_id="123", username="玩家", bot_name="鯨")
    plugin = SimpleNamespace(checkin_store=store, _cfg_bool=lambda key, default: True)
    before = await store.find_coins("123")
    state = await store.factory_status("123")
    for i in range(16):
        content, panel = factory_page("123", state, i)
        for chain in (panel, manual_page("123", i, 2)):
            view = await discord_view(chain[1:])
            ids = [button.custom_id for button in view.children]
            assert len(ids) == len(set(ids)), f"Duplicate Discord button ID on page {i}"
            assert all(len(custom_id) <= 100 for custom_id in ids)
            assert len(chain) <= 6 and all(len(row.buttons) <= 5 for row in chain[1:])
        assert content.count("→") == 8 and content.count("未\u2060建") == 9
        fields = [f.name for f in panel[0].to_discord_embed().fields]
        if 2 <= i <= 10:
            lines = panel[0].description.splitlines()
            assert [line.split("　")[0] for line in lines[:3]] == [
                "**等級**", "**容量**" if i == 8 else "**產能**", "**庫存**"]
            assert lines[1].endswith(("／日", "份")) and "購入後" in lines[1]
            assert [b.label for b in panel[-1].buttons] == ["📖 手冊", "回總覽"]
        else:
            assert fields == ["錢包", "預估日產", "待領", "農田", "維護", "保鮮", "下一步"]
            assert [b.label for b in panel[-1].buttons] == ["📖 手冊", "回朋友卡"]

    async def press(data, private=True, sender="123", click_id=789):
        raw = SimpleNamespace(id=click_id, followup=SimpleNamespace(send=AsyncMock()),
                              message=SimpleNamespace(flags=SimpleNamespace(ephemeral=private)),
                              edit_original_response=AsyncMock())
        event = SimpleNamespace(get_platform_name=lambda: "discord", get_sender_id=lambda: sender,
                                get_button_interaction=lambda: SimpleNamespace(data=data),
                                message_obj=SimpleNamespace(raw_message=raw))
        await handle_shop_button(plugin, event)
        return raw

    async def follow(view, label):
        _, data = decode_button_callback(next(b.custom_id for b in view.children if b.label == label))
        return (await press(data)).edit_original_response.await_args.kwargs

    # New player: the card menu opens the dashboard, which points at the farm button.
    opened = (await press({"uid": "123", "action": "factory", "page": 0}, private=False)).followup.send.await_args.kwargs
    assert opened["ephemeral"] and units(opened["content"])[:2] == ["🌾農田 未建", "🚂列車 未建"]
    overview = (await press({"uid": "123", "action": "factory", "page": 0})).edit_original_response.await_args.kwargs
    assert "🌾 農田" in overview["embed"].fields[-1].value
    native = await follow(overview["view"], "🌾 農田")
    assert native["embed"].title == "🌾 農田 · 1/9"
    assert units(native["content"])[0] == "__**🌾農田 未建**__"
    _, buy = decode_button_callback(next(b.custom_id for b in native["view"].children if "購入" in b.label))
    manual = await follow(native["view"], "📖 手冊")
    assert manual["content"] is None and "農田" in manual["embed"].title
    next_page = await follow(manual["view"], "下一頁 ▶")
    restored = await follow(next_page["view"], "回工廠")
    assert restored["embed"].title == native["embed"].title and restored["content"]
    for index, name in enumerate(STATIONS):
        label = f"{STATION_ICONS[index]} {STATION_STRIP[index]}"
        station = await follow(native["view"], label)
        assert name in station["embed"].title
        assert [i for i, unit in enumerate(units(station["content"])) if "**" in unit] == [index]
        selected = next(b for b in station["view"].children if b.label == label)
        assert selected.style.name in ("primary", "blurple")
    last = await follow(native["view"], "◀ 上一站")
    assert STATIONS[-1] in last["embed"].title
    assert STATIONS[0] in (await follow(last["view"], "下一站 ▶"))["embed"].title
    home = await follow((await follow(native["view"], "回總覽"))["view"], "回朋友卡")
    assert "朋友卡" in home["embed"].title and home["content"] is None
    reopened = await follow(home["view"], "農田")
    assert reopened["embed"].title == "🍚 白飯工廠" and units(reopened["content"])[0] == "🌾農田 未建"

    assert buy["price"] == 5
    assert (await press(buy, private=False)).followup.send.await_args.kwargs["ephemeral"]
    assert (await press(buy, sender="456")).followup.send.await_args.kwargs["ephemeral"]
    assert await store.find_coins("123") == before
    bought = (await press(buy)).edit_original_response.await_args.kwargs
    assert bought["embed"].fields[-1].name == "本次操作" and units(bought["content"])[0] == "__**🌾農田 LV1**__"
    await press(buy)
    stale = await press(buy, click_id=790)
    assert stale.followup.send.await_args.kwargs["ephemeral"]
    assert await store.find_coins("123") == before - 5


@pytest.mark.asyncio
async def test_established_factory_puts_daily_actions_on_dashboard(tmp_path):
    store = CheckinStore(tmp_path)
    await store.checkin(user_id="123", username="玩家", bot_name="鯨")
    state = await store.factory_status("123")
    operating = dict(state, levels=[3] * 9, maintained=False, preserved=False, maintenance_cost=2,
                     preservation_cost=3, pending=30, claimed=0)
    content, chain = factory_page("123", operating, 0)
    assert all(unit.endswith(" LV3") for unit in units(content))
    actions = [b.action.data for row in chain[1:] for b in row.buttons if "op" in b.action.data]
    assert [(a["op"], a["control"]) for a in actions] == [
        ("claim", "免費領 20 碗"),
        ("claim", "全領 30 碗 · 費 1"),
        ("maintain", "維護 24 小時 · 2 碗"),
        ("preserve", "今晚保鮮 · 3 碗")]
    assert all(a["page"] == 0 for a in actions)
    assert {f.name: f.value for f in chain[0].to_discord_embed().fields}["維護"] == "停機，待付 2 碗"
    # Recipes belong to the mill; the retired 米種/每日/領取 pages fall back to the dashboard.
    _, mill = factory_page("123", operating, 6)
    assert [b.label for b in mill[3].buttons] == ["◀ 上一站", f"升級 · {operating['upgrade_prices'][4]} 碗",
                                                 "改碾精米", "下一站 ▶"]
    assert mill[0].description.splitlines() == [
        "**等級**　LV3 / 6", "**產能**　180 份／日 · 下一級 240 份／日",
        "**庫存**　乾穀 0 公斤 · 成米 0 份", "**米種**　碾製糙米"]
    top = dict(operating, levels=[6] * 9, upgrade_prices=[None] * 9)
    assert factory_page("123", top, 2)[1][0].description.splitlines()[1] == "**產能**　40 袋／日 · 已滿級"
    for retired in (11, 13, 14):
        assert factory_page("123", operating, retired)[1][0].title == "🍚 白飯工廠"
