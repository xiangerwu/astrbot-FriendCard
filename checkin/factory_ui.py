"""Discord private factory panels, with the same short pages as the player manual."""
from functools import lru_cache
from pathlib import Path

from astrbot.api.message_components import ActionRow, Button

from .discord_shop import discord_view, send_private_page, shop_embed
from .factory_engine import (
    ACRES,
    RECIPE_LEVELS,
    RECIPE_NAMES,
    STATIONS,
    claim_fee,
    station_rates,
)

TABS = {"總覽": 0, "產線": 2, "米種": 11, "每日": 13, "領取": 14}
UNITS = ("袋／日", "袋／日", "公斤／日", "公斤／日", "份／日", "份／日", "份", "份／日", "碗／日")


@lru_cache(maxsize=1)
def _manual_pages():
    manual = Path(__file__).resolve().parents[1] / "docs/user/rice-factory.md"
    pages = []
    for block in manual.read_text(encoding="utf-8").split("\n---\n")[1:]:
        heading, body = block.strip().split("\n", 1)
        pages.append((heading.removeprefix("## "), body.strip()))
    return pages


def _button(uid, page, label, operation=None, **args):
    data = {"uid": uid, "action": "factory", "page": page}
    if operation:
        data["op"] = operation
    data.update(args)
    return Button(id="friend_card.shop", label=label,
                  style=Button.Style.SUCCESS if operation else Button.Style.DEFAULT,
                  action=Button.CallbackAction(data=data))


def factory_page(uid, state, page, receipt=""):
    title, instructions = _manual_pages()[page]
    tab = title.split()[0]
    buttons = []
    status = f"錢包 **{state['coins']}** 碗　·　日產 **{state['daily_production']}** 碗"
    if page == 0:
        owned = sum(level > 0 for level in state["levels"])
        status += f"\n已建 {owned}/9 站　·　待領 {state['pending']} 碗"
    elif tab == "產線":
        index = page - TABS[tab]
        level = state["levels"][index]
        rate = station_rates(state)[index]
        status += f"\n{STATIONS[index]}　等級 {level}/6　·　{rate} {UNITS[index]}"
        stock = state["stock"]
        if index in (0, 1):
            status += f"\n田地 {ACRES[state['levels'][0]]} 甲　·　田邊 {stock['field']} 袋"
        elif index in (2, 3):
            status += f"\n穀倉濕穀 {stock['wet']} 公斤　·　乾穀 {stock['dry']} 公斤"
        elif index in (4, 5):
            status += f"\n米廠乾穀 {stock['grain']} 公斤　·　成米 {sum(stock['milled'])} 份"
        elif index in (6, 7):
            status += f"\n冷凍艙 {sum(stock['frozen'])}/{station_rates(state)[6]} 份"
        else:
            status += f"\n待下鍋 {sum(stock['kitchen'])} 份　·　待領 {state['pending']} 碗"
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
            buttons.append(_button(uid, page, f"維護 24 小時 · {cost} 碗", "maintain", price=cost))
        elif cost and state.get("maintained_until"):
            status += f"\n維護有效至 <t:{state['maintained_until']}:f>"
        else:
            status += "\n設備已維護" if cost else "\n初級設備免維護費"
        if state["preserved"]:
            status += "\n待領白飯今晚已保鮮"
        elif state["levels"][8]:
            cost = state["preservation_cost"]
            buttons.append(_button(uid, page, f"今晚保鮮 · {cost} 碗", "preserve", price=cost))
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
    embed = shop_embed("🍚 " + title, status,
                       [{"name": "玩家手冊", "value": instructions, "inline": False}])
    embed.footer = "白飯工廠 · 僅本人可見"
    if receipt:
        embed.fields.append({"name": "本次操作", "value": receipt, "inline": False})
    rows = [ActionRow(buttons=[_button(uid, start, name) for name, start in TABS.items()])]
    nav = []
    if page > TABS[tab]:
        nav.append(_button(uid, page - 1, "◀"))
    if page + 1 < len(_manual_pages()) and page + 1 not in TABS.values():
        nav.append(_button(uid, page + 1, "▶"))
    if nav:
        rows.append(ActionRow(buttons=nav))
    if buttons:
        rows.append(ActionRow(buttons=buttons))
    return [embed, *rows]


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
        else:
            state = await store.factory_status(uid)
        chain = factory_page(uid, state, page, receipt)
    except ValueError as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    if not private:
        await send_private_page(interaction, chain)
        return
    await interaction.edit_original_response(embed=chain[0].to_discord_embed(),
                                            view=await discord_view(chain[1:]))
