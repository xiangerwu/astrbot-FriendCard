"""Discord private factory panels: one dashboard, nine station pages and the player manual."""
from functools import lru_cache
from pathlib import Path

from astrbot.api.message_components import ActionRow, Button

from .discord_shop import discord_view, friend_card_menu, shop_embed
from .factory_engine import (
    ACRES,
    RECIPE_LEVELS,
    RECIPE_NAMES,
    STATIONS,
    claim_fee,
    station_rates,
)

# Factory pages reuse manual section indices: 0 is the dashboard, 2-10 are stations.
TABS = {"總覽": 0, "產線": 2, "米種": 11, "每日": 13, "領取": 14}
STATION_STRIP = ("農田", "列車", "穀倉", "貨車", "米廠", "肥魚", "冷凍", "輸送", "加工")
STATION_ICONS = ("🌾", "🚂", "🏚️", "🚚", "🏭", "🐟", "❄️", "⚙️", "🍚")
UNITS = ("袋／日", "袋／日", "公斤／日", "公斤／日", "份／日", "份／日", "份", "份／日", "碗／日")
FIRST = TABS["產線"]


@lru_cache(maxsize=1)
def _manual_pages():
    manual = Path(__file__).resolve().parents[1] / "docs/user/rice-factory.md"
    pages = []
    for block in manual.read_text(encoding="utf-8").split("\n---\n")[1:]:
        heading, body = block.strip().split("\n", 1)
        pages.append((heading.removeprefix("## "), body.strip()))
    return pages


def _button(uid, page, label, operation=None, *, selected=False, **args):
    # AstrBot derives custom_id from the payload. Shortcuts can share a destination.
    data = {"uid": uid, "action": "factory", "page": page, "control": label}
    if operation:
        data["op"] = operation
    data.update(args)
    style = Button.Style.PRIMARY if selected else Button.Style.DEFAULT
    return Button(id="friend_card.shop", label=label,
                  style=Button.Style.SUCCESS if operation else style,
                  action=Button.CallbackAction(data=data))


def production_map(levels, selected=None):
    """One left-to-right line; each station carries its own level, so wrapping cannot misalign them."""
    # ponytail: word joiners and a no-break space keep icon, name and level on one line;
    # Discord may only wrap at the arrows between stations.
    units = [STATION_ICONS[i] + "\u2060" + "\u2060".join(name) + "\u00a0"
             + (f"LV{level}" if level else "未\u2060建") for i, (name, level) in enumerate(zip(STATION_STRIP, levels))]
    if selected is not None:
        units[selected] = f"__**{units[selected]}**__"
    return " → ".join(units)


def _station_rows(uid, selected=None):
    buttons = [_button(uid, FIRST + i, f"{STATION_ICONS[i]} {name}", selected=i == selected)
               for i, name in enumerate(STATION_STRIP)]
    return [ActionRow(buttons=buttons[:5]), ActionRow(buttons=buttons[5:])]


def _overview(uid, state):
    levels = state["levels"]
    claimed = state["claimed"]
    gross = min(100 - claimed, state["pending"])
    fee = claim_fee(claimed + gross) - claim_fee(claimed)
    cost = state["maintenance_cost"]
    if state["last"] < state["active_until"]:
        farm = f"開工至 <t:{state['active_until']}:t>"
    else:
        farm = "休耕，簽到後開工"
    if not cost:
        upkeep = "免維護"
    elif not state["maintained"]:
        upkeep = f"停機，待付 {cost} 碗"
    elif state.get("maintained_until"):
        upkeep = f"有效至 <t:{state['maintained_until']}:t>"
    else:
        upkeep = "已維護"
    if not levels[8]:
        fresh = "未建加工廠"
    else:
        fresh = "今晚已保鮮" if state["preserved"] else "今晚未保鮮"
    fields = [
        {"name": "錢包", "value": f"**{state['coins']}** 碗", "inline": True},
        {"name": "預估日產", "value": f"**{state['daily_production']}** 碗／日", "inline": True},
        {"name": "待領", "value": f"**{state['pending']}** 碗 · 今日還可領 {100 - claimed}", "inline": True},
        {"name": "農田", "value": farm, "inline": True},
        {"name": "維護", "value": upkeep, "inline": True},
        {"name": "保鮮", "value": fresh, "inline": True},
    ]
    missing = [STATION_STRIP[i] for i, level in enumerate(levels) if not level]
    rates = station_rates(state)
    if len(missing) == 9:
        hint = "點下方 🌾 農田，購入第一甲田 · 5 碗"
    elif missing:
        hint = f"產線還缺{'、'.join(missing)}，建齊九站才會出飯"
    elif cost and not state["maintained"]:
        hint = "設備停機中，付維護費後恢復運轉"
    elif state["last"] >= state["active_until"]:
        hint = "農田休耕中，簽到後恢復生產"
    elif state["stock"]["field"] and rates[0] > rates[1]:
        hint = f"田邊堆了 {state['stock']['field']} 袋，列車運量低於農田產量"
    else:
        hint = ""
    if hint:
        fields.append({"name": "下一步", "value": hint, "inline": False})
    actions = []
    if gross:
        free_left = max(0, 20 - claimed)
        if fee > 0 and 0 < free_left < gross:
            actions.append(_button(uid, 0, f"免費領 {free_left} 碗", "claim", value=free_left, fee=0))
            actions.append(_button(uid, 0, f"全領 {gross} 碗 · 費 {fee}", "claim", value=gross, fee=fee))
        else:
            actions.append(_button(uid, 0, f"領 {gross} 碗 · 費 {fee}", "claim", value=gross, fee=fee))
    if cost and not state["maintained"]:
        actions.append(_button(uid, 0, f"維護 24 小時 · {cost} 碗", "maintain", price=cost))
    if levels[8] and not state["preserved"]:
        price = state["preservation_cost"]
        actions.append(_button(uid, 0, f"今晚保鮮 · {price} 碗", "preserve", price=price))
    embed = shop_embed("🍚 白飯工廠", None, fields)
    rows = _station_rows(uid)
    if actions:
        rows.append(ActionRow(buttons=actions))
    rows.append(ActionRow(buttons=[_button(uid, 0, "📖 手冊", origin=0),
                                   _button(uid, 0, "回朋友卡", home=True)]))
    return embed, rows


def _station(uid, state, index):
    page = FIRST + index
    level = state["levels"][index]
    rates = station_rates(state)
    cost = state["upgrade_prices"][index]
    unit = UNITS[index]
    capacity = f"{rates[index]} {unit}"
    if cost is None:
        capacity += " · 已滿級"
    else:
        upgraded = {**state, "levels": [*state["levels"]]}
        upgraded["levels"][index] += 1
        capacity += f" · {'下一級' if level else '購入後'} {station_rates(upgraded)[index]} {unit}"
    stock = state["stock"]
    if index in (0, 1):
        inventory = f"{ACRES[state['levels'][0]]} 甲田 · 田邊 {stock['field']} 袋"
    elif index in (2, 3):
        inventory = f"濕穀 {stock['wet']} 公斤 · 乾穀 {stock['dry']} 公斤"
    elif index in (4, 5):
        inventory = f"乾穀 {stock['grain']} 公斤 · 成米 {sum(stock['milled'])} 份"
    elif index in (6, 7):
        inventory = f"冷凍艙 {sum(stock['frozen'])} / {rates[6]} 份"
    else:
        inventory = f"待下鍋 {sum(stock['kitchen'])} 份 · 待領 {state['pending']} 碗"
    lines = [f"**等級**　{f'LV{level} / 6' if level else '未建'}",
             f"**{'容量' if index == 6 else '產能'}**　{capacity}",
             f"**庫存**　{inventory}"]
    if index == 4:
        lines.append(f"**米種**　碾製{RECIPE_NAMES[state['recipe']]}")
    nav = [_button(uid, FIRST + (index - 1) % 9, "◀ 上一站")]
    if cost is not None:
        word = "升級" if level else "購入"
        nav.append(_button(uid, page, f"{word} · {cost} 碗", "upgrade" if level else "buy",
                           value=index, level=level, price=cost))
    if index == 4:
        nav.extend(_button(uid, page, f"改碾{name}", "recipe", value=i)
                   for i, (name, unlock) in enumerate(zip(RECIPE_NAMES, RECIPE_LEVELS))
                   if level >= unlock and i != state["recipe"])
    nav.append(_button(uid, FIRST + (index + 1) % 9, "下一站 ▶"))
    embed = shop_embed(f"{STATION_ICONS[index]} {STATIONS[index]} · {index + 1}/9", "\n".join(lines))
    rows = [*_station_rows(uid, index), ActionRow(buttons=nav),
            ActionRow(buttons=[_button(uid, page, "📖 手冊", origin=page), _button(uid, 0, "回總覽")])]
    return embed, rows


def factory_page(uid, state, page, receipt=""):
    """Return (content, chain); stale links to retired 米種/每日/領取 pages land on the dashboard."""
    index = page - FIRST if FIRST <= page < FIRST + 9 else None
    embed, rows = _overview(uid, state) if index is None else _station(uid, state, index)
    if receipt:
        embed.fields.append({"name": "本次操作", "value": receipt, "inline": False})
    embed.footer = ("僅本人可見" if index is None else
                    f"錢包 {state['coins']} 碗 · 全廠日產 {state['daily_production']} 碗／日 · 僅本人可見")
    return production_map(state["levels"], index), [embed, *rows]


def manual_page(uid, page, origin):
    pages = _manual_pages()
    heading, body = pages[page]
    # Headings read "產線 1/9：農田"; the selected tab already names the chapter.
    chapter, rest = heading.split(maxsplit=1)
    counter, title = rest.split("：", 1)
    if not counter.endswith("/1"):
        title += f" · {counter}"
    embed = shop_embed("📖 " + title, body)
    embed.footer = "白飯工廠手冊"
    tabs = [_button(uid, start, name, selected=name == chapter, origin=origin) for name, start in TABS.items()]
    nav = []
    if page:
        nav.append(_button(uid, page - 1, "◀ 上一頁", origin=origin))
    if page + 1 < len(pages):
        nav.append(_button(uid, page + 1, "下一頁 ▶", origin=origin))
    nav.append(_button(uid, origin, "回工廠"))
    return [embed, ActionRow(buttons=tabs), ActionRow(buttons=nav)]


async def handle_factory(plugin, event, interaction, data):
    page = data.get("page")
    uid = str(event.get_sender_id())
    if not plugin._cfg_bool("checkin_enabled", True):
        await interaction.followup.send("朋友卡目前暫停營業。", ephemeral=True)
        return
    if type(page) is not int or not 0 <= page < len(_manual_pages()):
        await interaction.followup.send("工廠頁面已更新，請重新開啟農田。", ephemeral=True)
        return
    private = bool(getattr(getattr(getattr(interaction, "message", None), "flags", None), "ephemeral", False))
    operation = data.get("op")
    if operation and not private:
        await interaction.followup.send("請從 /朋友卡 的私人農田面板操作。", ephemeral=True)
        return
    store = plugin.checkin_store
    content = None
    try:
        if operation:
            if operation not in ("buy", "upgrade", "recipe", "maintain", "preserve", "claim"):
                raise ValueError("工廠操作無效")
            kwargs = {}
            if operation in ("buy", "upgrade"):
                if data.get("value") != page - FIRST or type(data.get("level")) is not int:
                    raise ValueError("設施報價無效，請重新開啟農田")
                kwargs["expected_level"] = data["level"]
            if operation == "claim":
                if type(data.get("fee")) is not int:
                    raise ValueError("領取報價已更新，請重新開啟農田")
                kwargs["expected_fee"] = data["fee"]
            if operation in ("buy", "upgrade", "maintain", "preserve"):
                if type(data.get("price")) is not int:
                    raise ValueError("設施報價無效，請重新開啟農田")
                kwargs["expected_price"] = data["price"]
            state = await store.factory_action(uid, f"factory:{interaction.id}", operation,
                                               data.get("value"), **kwargs)
            content, chain = factory_page(uid, state, page, state["message"])
        elif data.get("home"):
            chain = friend_card_menu(uid)
        elif "origin" in data:
            origin = data["origin"]
            if type(origin) is not int or not 0 <= origin < len(_manual_pages()):
                raise ValueError("請重新開啟工廠手冊")
            chain = manual_page(uid, page, origin)
        else:
            content, chain = factory_page(uid, await store.factory_status(uid), page)
    except ValueError as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    view = await discord_view(chain[1:])
    if not private:
        await interaction.followup.send(content=content, embed=chain[0].to_discord_embed(), view=view, ephemeral=True)
        return
    # content=None clears the production map when leaving for the manual or the card menu.
    await interaction.edit_original_response(content=content, embed=chain[0].to_discord_embed(), view=view)
