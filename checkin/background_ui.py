"""Private Discord background previews, requirements, purchases and selection."""
from contextlib import nullcontext

from astrbot.api import logger
from astrbot.api.message_components import ActionRow, Button, File

from .backgrounds import BACKGROUNDS, background_settings, purchase_block
from .favour_bridge import FavourUnavailableError, bind_favour_context


async def background_page(plugin, event, background_id=None):
    from .discord_shop import shop_embed
    uid = str(event.get_sender_id())
    settings = background_settings(plugin)
    state = await plugin.checkin_store.background_status(uid, settings)
    background = BACKGROUNDS.get(background_id or state["current"])
    if background is None:
        raise ValueError("卡面不存在")
    owned = background.id in state["owned"]
    price = settings["prices"].get(background.id, 0)
    detail = f"售價　**{price} 白飯**\n限制　{background.restriction}"
    if background.id == "christmas":
        zone = plugin._cfg_str("checkin_shop_timezone", "Asia/Taipei")
        detail += f"\n效期　**{settings['christmas_end']} 23:59:59**（{zone}）\n到期回復先前卡面，不扣白飯。"
    elif background.price:
        detail += "\n買後永久持有，好感度下降不收回；僅換外觀，不增加獎勵。"
    reason = ""
    if not owned:
        if background.id == "christmas":
            reason = "聖誕活動尚未開始或已結束"
        elif not settings["enabled"]:
            reason = "卡面暫未上架"
        else:
            try:
                async with bind_favour_context(plugin, event):
                    profile = await plugin.checkin_store.find_profile(uid)
                    reason = purchase_block(background, state, profile.affection if profile else 0, plugin.checkin_store.today_key())
            except FavourUnavailableError:
                reason = "Favour Ultra 尚未就緒，暫時無法確認好感度門檻"
            if not reason and state["coins"] < price:
                reason = "白飯不足"
    active = state["current"] == background.id
    detail += "\n狀態　**" + ("套用中" if active else "已持有，可自由切換" if owned else reason or "符合條件，可購買") + "**"
    if not plugin._cfg_bool("checkin_enabled", True):
        reason = "朋友卡目前暫停營業"
        detail += "\n**" + reason + "**"
    embed = shop_embed("🐳 小鯨魚白飯小舖", f"🍚 白飯餘額　**{state['coins']}**\n選卡面只會預覽，不扣款。按「確認購買並套用」才會扣白飯。", [
        {"name": f"🖼️ {background.name}", "value": detail, "inline": False},
    ])
    embed.image = f"attachment://{background.filename}"
    embed.footer = "小鯨魚朋友卡 · 3/3 · 僅本人可見"
    rows = [ActionRow(buttons=[Button(id="friend_card.shop", label=name,
        style=Button.Style.PRIMARY if index == 2 else Button.Style.DEFAULT,
        action=Button.CallbackAction(data={"uid": uid, "page": index, "action": "page"}))
        for index, name in enumerate(("💗 好感度", "🎨 生圖額度", "🖼️ 卡片背景"))])]
    buttons = [Button(id="friend_card.shop", label="預覽 · " + b.name,
        style=Button.Style.PRIMARY if b.id == background.id else Button.Style.DEFAULT,
        action=Button.CallbackAction(data={"uid": uid, "page": 2, "action": "background", "op": "preview", "bid": b.id}))
        for b in BACKGROUNDS.values()]
    rows.extend(ActionRow(buttons=buttons[i:i + 5]) for i in range(0, len(buttons), 5))
    label = "目前套用中" if active else "免費套用聖誕款" if background.id == "christmas" else "套用已持有卡面" if owned else f"確認購買並套用 · {price} 白飯"
    rows.append(ActionRow(buttons=[Button(id="friend_card.shop", label=label,
        style=Button.Style.DEFAULT if active or reason else Button.Style.SUCCESS, action=Button.CallbackAction(data={
            "uid": uid, "page": 2, "action": "background", "op": "select" if owned or background.id == "christmas" else "buy",
            "bid": background.id, "price": price, "disabled": bool(active or reason)}))]))
    return [embed, *rows, File(name=background.filename, file=str(background.path))]


async def handle_background_button(plugin, event, data):
    from .discord_shop import shop_embed, shop_message_kwargs
    interaction = event.message_obj.raw_message
    bid, action = data.get("bid"), data.get("op")
    if not isinstance(bid, str) or bid not in BACKGROUNDS or action not in ("preview", "buy", "select"):
        await interaction.followup.send("卡面按鈕資料無效，請重新開啟商店。", ephemeral=True)
        return
    if action != "preview":
        try:
            if not plugin._cfg_bool("checkin_enabled", True):
                raise ValueError("朋友卡目前暫停營業")
            message_id = str(getattr(event.message_obj, "message_id", "") or "")
            if not message_id:
                raise ValueError("訊息缺少交易識別碼，未扣白飯")
            async with bind_favour_context(plugin, event) if action == "buy" else nullcontext():
                result = await plugin.checkin_store.background_action(
                    user_id=str(event.get_sender_id()), request_id=f"background:{event.get_sender_id()}:{message_id}",
                    background_id=bid, action=action, settings=background_settings(plugin), quoted_price=data.get("price"))
            embed = shop_embed("這筆訂單已完成" if result["duplicate"] else "卡面已套用",
                               f"{BACKGROUNDS[bid].name}\n白飯餘額：**{result['coins']}**")
        except (ValueError, FavourUnavailableError) as exc:
            embed = shop_embed("暫時無法套用", str(exc), error=True)
        except Exception as exc:
            logger.error(f"[FriendCard] 卡面操作失敗: error_type={type(exc).__name__}")
            embed = shop_embed("卡面操作失敗", "請稍後重試並查詢交易紀錄，本次交易不會部分扣款。", error=True)
        await interaction.followup.send(embed=embed.to_discord_embed(), ephemeral=True)
    chain = await background_page(plugin, event, bid)
    await interaction.edit_original_response(**await shop_message_kwargs(chain), attachments=[])
