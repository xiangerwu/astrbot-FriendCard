"""Discord private factory panels, with the same short pages as the player manual."""
from functools import lru_cache
from pathlib import Path

from astrbot.api.message_components import ActionRow, Button

from .discord_shop import discord_view, friend_card_menu, send_private_page, shop_embed
from .factory_engine import (
    ACRES,
    RECIPE_LEVELS,
    RECIPE_NAMES,
    STATIONS,
    claim_fee,
    station_rates,
)

TABS = {"總覽": 0, "產線": 2, "米種": 11, "每日": 13, "領取": 14}
STATION_STRIP = ("農田", "列車", "穀倉", "貨車", "米廠", "肥魚", "冷凍", "輸送", "加工")
STATION_ICONS = ("🌾", "🚂", "🏚️", "🚚", "🏭", "🐟", "❄️", "⚙️", "🍚")
UNITS = ("袋／日", "袋／日", "公斤／日", "公斤／日", "份／日", "份／日", "份", "份／日", "碗／日")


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
    lines = []
    for group, indices in enumerate(((0, 1, 2, 3, 4), (8, 7, 6, 5))):
        # Each station spans six display columns, with three more for its arrow.
        indent = " " * 9 if group else ""
        arrow = " ← " if group else " → "
        lines.append(indent + arrow.join(STATION_ICONS[i] + STATION_STRIP[i] for i in indices))
        lines.append(indent + "    ".join(f"{'▲' if i == selected else ' '}LV {levels[i]}" for i in indices))
        if group == 0:
            lines.append(" " * 38 + "↓")
    return "```\n" + "\n".join(lines) + "\n```"


def factory_page(uid, state, page, receipt=""):
    title = _manual_pages()[page][0]
    tab = title.split()[0]
    buttons = []
    fields = []
    status = f"🍚 錢包 **{state['coins']}** 碗　·　預估日產 **{state['daily_production']}** 碗"
    if page == 0:
        owned = sum(level > 0 for level in state["levels"])
        status = f"已建設施　**{owned} / 9**"
        fields = [
            {"name": label, "value": f"**{value}** {unit}", "inline": True}
            for label, value, unit in (("錢包", state["coins"], "碗"),
                                       ("預估日產", state["daily_production"], "碗／日"),
                                       ("待領白飯", state["pending"], "碗"))
        ]
    elif tab == "產線":
        index = page - TABS[tab]
        level = state["levels"][index]
        rate = station_rates(state)[index]
        status = production_map(state["levels"], index)
        fields = [
            {"name": "設施等級", "value": f"LV {level} / 6", "inline": True},
            {"name": "容量" if index == 6 else "產能", "value": f"{rate} {UNITS[index]}", "inline": True},
            {"name": "錢包", "value": f"{state['coins']} 碗", "inline": True},
        ]
        stock = state["stock"]
        if index in (0, 1):
            inventory = f"田地 {ACRES[state['levels'][0]]} 甲　·　田邊 {stock['field']} 袋"
        elif index in (2, 3):
            inventory = f"濕穀 {stock['wet']} 公斤　·　乾穀 {stock['dry']} 公斤"
        elif index in (4, 5):
            inventory = f"乾穀 {stock['grain']} 公斤　·　成米 {sum(stock['milled'])} 份"
        elif index in (6, 7):
            inventory = f"冷凍艙 {sum(stock['frozen'])}/{station_rates(state)[6]} 份"
        else:
            inventory = f"待下鍋 {sum(stock['kitchen'])} 份　·　待領 {state['pending']} 碗"
        fields.extend([
            {"name": "站內庫存", "value": inventory, "inline": True},
            {"name": "全廠預估日產", "value": f"{state['daily_production']} 碗／日", "inline": True},
        ])
        if index == 4:
            buttons.append(_button(uid, TABS["米種"], "米種"))
        cost = state["upgrade_prices"][index]
        if cost is not None:
            word = "購入" if level == 0 else "升級"
            buttons.append(_button(uid, page, f"{word} · {cost} 碗", "buy" if not level else "upgrade",
                                   value=index, level=level, price=cost))
    elif tab == "米種":
        status += f"\n碾製中　{RECIPE_NAMES[state['recipe']]}"
        for i, (name, unlock) in enumerate(zip(RECIPE_NAMES, RECIPE_LEVELS)):
            if state["levels"][4] >= unlock and i != state["recipe"]:
                buttons.append(_button(uid, page, f"改碾{name}", "recipe", value=i))
    elif tab == "每日":
        expiry = state["active_until"]
        status += f"\n農田開工至 <t:{expiry}:t>" if expiry > state["last"] else "\n農田休耕中，請簽到"
        cost = state["maintenance_cost"]
        if cost and not state["maintained"]:
            status += "\n設備等待維護"
        elif cost and state.get("maintained_until"):
            status += f"\n維護有效至 <t:{state['maintained_until']}:f>"
        else:
            status += "\n設備已維護" if cost else "\n初級設備免維護費"
        if state["preserved"]:
            status += "\n待領白飯今晚已保鮮"
        elif state["levels"][8]:
            status += "\n今晚尚未保鮮"
    elif tab == "領取":
        claimed = state["claimed"]
        gross = min(100 - claimed, state["pending"])
        fee = claim_fee(claimed + gross) - claim_fee(claimed)
        status += f"\n待領 {state['pending']} 碗　·　今日剩餘額度 {100 - claimed} 碗"
        status += f"\n本次 {gross} 碗　·　費用 {fee} 碗　·　入帳 {gross-fee} 碗"
        if gross:
            buttons.append(_button(uid, page, f"領 {gross} 碗", "claim", value=gross, fee=fee))
            if gross > 1:
                one_fee = claim_fee(claimed + 1) - claim_fee(claimed)
                buttons.append(_button(uid, page, f"領 1 碗 · 費 {one_fee}", "claim", value=1, fee=one_fee))
    if page == 0:
        status = production_map(state["levels"]) + "\n" + status
        cost = state["maintenance_cost"]
        if cost and not state["maintained"]:
            buttons.append(_button(uid, page, f"維護 24 小時 · {cost} 碗", "maintain", price=cost))
        if state["levels"][8] and not state["preserved"]:
            cost = state["preservation_cost"]
            buttons.append(_button(uid, page, f"今晚保鮮 · {cost} 碗", "preserve", price=cost))
        hint = ""
        if not owned:
            hint = "🌱 從「設施」買第一甲田 · 5 碗"
        elif state["maintenance_cost"] and not state["maintained"]:
            hint = "🔧 設備等待維護 · 點下方維護按鈕恢復運轉"
        elif state["last"] >= state["active_until"]:
            hint = "🌾 農田休耕中，簽到後恢復生產"
        elif state["stock"]["field"] and station_rates(state)[0] > station_rates(state)[1]:
            hint = f"🚂 田邊堆了 {state['stock']['field']} 袋，列車運量低於農田產量"
        if hint:
            fields.append({"name": "運轉狀態", "value": hint, "inline": False})
    embed = shop_embed("🍚 " + (STATIONS[page - 2] if tab == "產線" else ("白飯工廠" if page == 0 else tab)), status, fields)
    if receipt:
        embed.fields.append({"name": "本次操作", "value": receipt, "inline": False})
    rows = []
    if page == 0:
        rows.append(ActionRow(buttons=[_button(uid, start, "設施" if name == "產線" else name) for name, start in TABS.items() if start and name != "米種"]))
    elif tab == "產線":
        station_buttons = [_button(uid, TABS[tab] + i, f"{STATION_ICONS[i]} {name}", selected=i == index)
                           for i, name in enumerate(STATION_STRIP)]
        rows.extend([ActionRow(buttons=station_buttons[:5]), ActionRow(buttons=station_buttons[5:])])
        previous = TABS[tab] + (index - 1) % len(STATIONS)
        following = TABS[tab] + (index + 1) % len(STATIONS)
        rows.append(ActionRow(buttons=[_button(uid, previous, "◀ 上一站"),
                                      *buttons, _button(uid, following, "下一站 ▶")]))
    if buttons and tab != "產線":
        rows.append(ActionRow(buttons=buttons))
    back = _button(uid, 0, "回總覽" if tab == "產線" else "回上層") if page else _button(uid, 0, "回上層", home=True)
    if tab == "米種":
        back = _button(uid, TABS["產線"] + 4, "回米廠")
    rows.append(ActionRow(buttons=[_button(uid, page, "手冊", origin=page), back]))
    embed.footer = "白飯工廠 · 僅本人可見"
    return [embed, *rows]


def manual_page(uid, page, origin):
    pages = _manual_pages()
    title, body = pages[page]
    embed = shop_embed("📖 " + title, body)
    embed.footer = f"白飯工廠手冊 · {page + 1}/{len(pages)}"
    tabs = [_button(uid, start, name, origin=origin) for name, start in TABS.items()]
    nav = []
    if page:
        nav.append(_button(uid, page - 1, "◀ 上一頁", origin=origin))
    if page + 1 < len(pages):
        nav.append(_button(uid, page + 1, "下一頁 ▶", origin=origin))
    nav.append(_button(uid, origin, "回上層"))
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
    receipt = ""
    try:
        if operation:
            if operation not in ("buy", "upgrade", "recipe", "maintain", "preserve", "claim"):
                raise ValueError("工廠操作無效")
            kwargs = {}
            if operation in ("buy", "upgrade"):
                if data.get("value") != page - TABS["產線"] or type(data.get("level")) is not int:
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
            receipt = state["message"]
            chain = factory_page(uid, state, page, receipt)
        elif data.get("home"):
            chain = friend_card_menu(uid)
        elif "origin" in data:
            origin = data["origin"]
            if type(origin) is not int or not 0 <= origin < len(_manual_pages()):
                raise ValueError("請重新開啟工廠手冊")
            chain = manual_page(uid, page, origin)
        else:
            chain = factory_page(uid, await store.factory_status(uid), page)
    except ValueError as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    if not private:
        await send_private_page(interaction, chain)
        return
    await interaction.edit_original_response(embed=chain[0].to_discord_embed(),
                                            view=await discord_view(chain[1:]))
