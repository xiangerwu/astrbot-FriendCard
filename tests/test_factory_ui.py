import unicodedata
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


def columns(line):
    """Start column of each space-separated token; CJK and emoji (incl. VS16 forms) are two wide."""
    starts, col, prev = [], 0, " "
    for i, char in enumerate(line):
        if char == "️":
            continue
        if char != " " and prev == " ":
            starts.append(col)
        col += 2 if unicodedata.east_asian_width(char) in "WF" or line[i + 1:i + 2] == "️" else 1
        prev = char
    return starts, col


def test_production_map_puts_each_level_under_its_station():
    names, marks = production_map([3, 2, 0, 1, 1, 1, 1, 1, 6], 2).splitlines()[1:3]
    name_starts, total = columns(names)
    assert total == 9 * 6 + 8 * 3 and names.count("→") == 8
    tokens = marks.split()
    assert tokens == ["LV", "3", "LV", "2", "▲未建", *["LV", "1"] * 5, "LV", "6"]
    # Unselected cells start with a space; the selected one swaps that space for ▲.
    level_starts = [start - (token != "▲未建") for start, token in zip(columns(marks)[0], tokens)
                    if not token.isdigit()]
    assert level_starts == name_starts[::2]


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
        assert content.count("→") == 8 and content.count("未建") == 9
        fields = [f.name for f in panel[0].to_discord_embed().fields]
        if 2 <= i <= 10:
            assert fields[:3] == ["等級", "容量" if i == 8 else "產能", "庫存"]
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
    assert opened["ephemeral"] and "🌾農田 → 🚂列車" in opened["content"]
    overview = (await press({"uid": "123", "action": "factory", "page": 0})).edit_original_response.await_args.kwargs
    assert "🌾 農田" in overview["embed"].fields[-1].value
    native = await follow(overview["view"], "🌾 農田")
    assert native["embed"].title == "🌾 農田 · 1/9"
    assert native["content"].count("▲") == 1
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
        assert station["content"].split("\n")[2].split().index(
            next(m for m in station["content"].split("\n")[2].split() if "▲" in m)) == index
        selected = next(b for b in station["view"].children if b.label == label)
        assert selected.style.name in ("primary", "blurple")
    last = await follow(native["view"], "◀ 上一站")
    assert STATIONS[-1] in last["embed"].title
    assert STATIONS[0] in (await follow(last["view"], "下一站 ▶"))["embed"].title
    home = await follow((await follow(native["view"], "回總覽"))["view"], "回朋友卡")
    assert "朋友卡" in home["embed"].title and home["content"] is None
    reopened = await follow(home["view"], "農田")
    assert reopened["embed"].title == "🍚 白飯工廠" and "🌾農田 → 🚂列車" in reopened["content"]

    assert buy["price"] == 5
    assert (await press(buy, private=False)).followup.send.await_args.kwargs["ephemeral"]
    assert (await press(buy, sender="456")).followup.send.await_args.kwargs["ephemeral"]
    assert await store.find_coins("123") == before
    bought = (await press(buy)).edit_original_response.await_args.kwargs
    assert bought["embed"].fields[-1].name == "本次操作" and "▲LV 1" in bought["content"]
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
    assert content.count("LV 3") == 9
    actions = [b.action.data for row in chain[1:] for b in row.buttons if "op" in b.action.data]
    assert [(a["op"], a["control"]) for a in actions] == [
        ("claim", "領 30 碗 · 費 1"),
        ("maintain", "維護 24 小時 · 2 碗"), ("preserve", "今晚保鮮 · 3 碗")]
    assert all(a["page"] == 0 for a in actions)
    assert {f.name: f.value for f in chain[0].to_discord_embed().fields}["維護"] == "停機，待付 2 碗"
    # Recipes belong to the mill; the retired 米種/每日/領取 pages fall back to the dashboard.
    _, mill = factory_page("123", operating, 6)
    assert [b.label for b in mill[3].buttons] == ["◀ 上一站", f"升級 · {operating['upgrade_prices'][4]} 碗",
                                                 "改碾精米", "下一站 ▶"]
    assert {f.name: f.value for f in mill[0].to_discord_embed().fields}["米種"] == "碾製糙米"
    for retired in (11, 13, 14):
        assert factory_page("123", operating, retired)[1][0].title == "🍚 白飯工廠"
