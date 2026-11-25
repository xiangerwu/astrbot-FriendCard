"""Discord Embed storefront; orders always travel through AstrBot command filters."""
from astrbot.api import logger
from astrbot.api.message_components import ActionRow, BaseMessageComponent, Button
from astrbot.core.platform.sources.discord.components import DiscordEmbed, action_rows_to_discord_view
from ..tw_output import tw_output


class ShopEmbed(DiscordEmbed):
    # AstrBot 4.29's legacy DiscordEmbed assigns undeclared Pydantic fields.
    # Declare them and initialize the base model; keep native adapter conversion.
    title: str | None = None
    description: str | None = None
    color: int | None = None
    url: str | None = None
    thumbnail: str | None = None
    image: str | None = None
    footer: str | None = None
    fields: list[dict] = []

    def __init__(self, **data):
        BaseMessageComponent.__init__(self, **data)


def shop_embed(title, description, fields=(), *, error=False):
    return ShopEmbed(title=title, description=description,
                        color=0xD36565 if error else 0x54B8D1,
                        fields=list(fields), footer="小鯨魚朋友卡 · 白飯小舖")


async def open_shop(plugin, event):
    if event.get_platform_name() != "discord":
        await event.send(event.plain_result(tw_output("朋友卡商店目前在 Discord 開放。")))
        return
    if event.is_slash_command():
        interaction = event.message_obj.raw_message
        # AstrBot defers slash commands publicly. Consume that first response
        # without personal data, remove it, then create a new ephemeral followup.
        await interaction.followup.send(content="正在開啟私人商店…", wait=True)
        await interaction.delete_original_response()
        result = await handle_shop(plugin, event, "", "")
        await send_private_page(interaction, result.chain)
    else:
        # Plain messages have no interaction token; this launcher contains no balance.
        await event.send(event.chain_result([ActionRow(buttons=[Button(
            id="friend_card.shop", label="開啟私人商店", style=Button.Style.PRIMARY,
            action=Button.CallbackAction(data={"uid": str(event.get_sender_id()), "page": 0, "action": "open"}))])]))


async def send_private_page(interaction, chain):
    kwargs = {"embed": chain[0].to_discord_embed(), "ephemeral": True}
    if len(chain) > 1:
        kwargs["view"] = action_rows_to_discord_view(chain[1:])
    await interaction.followup.send(**kwargs)


async def handle_shop(plugin, event, product, quantity):
    if event.get_platform_name() != "discord":
        return event.plain_result(tw_output("朋友卡商店目前在 Discord 開放。"))
    try:
        if not plugin._cfg_bool("checkin_enabled", True):
            raise ValueError("朋友卡目前暫停營業")
        uid = str(event.get_sender_id())
        if not product or product == "查看":
            return event.chain_result(await shop_page(plugin, event, 0))
        message_id = str(getattr(event.message_obj, "message_id", "") or "")
        if not message_id:
            raise ValueError("訊息缺少交易識別碼，未扣白飯")
        order = dict(user_id=uid, request_id=f"shop:{event.get_platform_name()}:{uid}:{message_id}")
        if product == "好感":
            if quantity:
                raise ValueError("好感度每次購買一份，請使用商店購買按鈕")
            if not plugin._cfg_bool("checkin_affection_product_enabled", False):
                raise ValueError("好感度商品尚未上架")
            result = await plugin.checkin_store.balance_operation(**order, kind="affection",
                price=plugin._cfg_int("checkin_affection_price", 200, 1, 1_000_000),
                amount=plugin._cfg_float("checkin_affection_amount", 1.0, 0.01, 1000))
            detail = f"好感度 **+{result['affection_added']:.2f}**\n目前好感度：**{result['affection']:.2f}**"
        elif product in ("生圖", "生图"):
            if not plugin._cfg_bool("checkin_omnidraw_link_enabled", False):
                raise ValueError("生圖額度商品尚未上架")
            if quantity and (not quantity.isascii() or not quantity.isdigit()):
                raise ValueError("張數須為 1～50 的整數")
            count = int(quantity) if quantity else plugin._cfg_int("checkin_omnidraw_quota_default", 1, 1, 50)
            scope, day = plugin.image_quota.purchase_context(event)
            result = await plugin.checkin_store.balance_operation(**order, kind="quota", amount=count,
                price=plugin._cfg_int("checkin_omnidraw_quota_cost", 75, 0, 300), quota_scope=scope, quota_date=day,
                daily_max=plugin._cfg_int("checkin_omnidraw_quota_daily_max", 10, 0, 30))
            zone = plugin._cfg_str("checkin_shop_timezone", "Asia/Taipei")
            detail = f"生圖額度 **+{result['quota_added']} 張**\n有效日期：**{result['quota_date']}**（{zone}，當日午夜到期）"
        else:
            raise ValueError("請使用商店內的購買按鈕")
        title = "這筆訂單已完成" if result["duplicate"] else "購買完成"
        embed = shop_embed(title, f"{detail}\n白飯餘額：**{result['coins']}**" + ("\n同一則訊息不會重複扣款。" if result["duplicate"] else ""))
    except ValueError as exc:
        embed = shop_embed("暫時無法購買", str(exc), error=True)
    except Exception as exc:
        logger.error(f"[FriendCard] 商店處理失敗: error_type={type(exc).__name__}")
        embed = shop_embed("商店暫時忙碌", "請稍後查詢白飯與交易紀錄；同一則訊息重送不會重複扣款。", error=True)
    return event.chain_result([embed])


async def shop_page(plugin, event, page):
    uid = str(event.get_sender_id())
    profile = await plugin.checkin_store.find_profile(uid)
    rice = profile.coins if profile else 0
    names = ("💗 好感度", "🎨 生圖額度", "🖼️ 卡片背景")
    enabled = False
    offer = None
    if page == 0:
        price = plugin._cfg_int("checkin_affection_price", 200, 1, 1_000_000)
        amount = plugin._cfg_float("checkin_affection_amount", 1.0, 0.01, 1000)
        enabled = plugin._cfg_bool("checkin_affection_product_enabled", False)
        detail = f"售價　**{price} 白飯／份**\n內容　好感度 **+{amount:.2f}**"
        label = f"購買一份 · {price} 白飯"
        offer = [price, amount]
    elif page == 1:
        price = plugin._cfg_int("checkin_omnidraw_quota_cost", 75, 0, 300)
        cap = plugin._cfg_int("checkin_omnidraw_quota_daily_max", 10, 0, 30)
        enabled = plugin._cfg_bool("checkin_omnidraw_link_enabled", False)
        limit = f"每日 {cap} 張" if cap else "不限張數"
        zone = plugin._cfg_str("checkin_shop_timezone", "Asia/Taipei")
        detail = f"售價　**{price} 白飯／張**\n限購　{limit}\n效期　限當日，依 {zone} 午夜換日\n　　　成功生成才消耗"
        label = f"購買一張 · {price} 白飯"
        offer = [price, 1]
    else:
        detail = "準備中\n背景將分階段設計、分階段開放。"
    enabled = enabled and plugin._cfg_bool("checkin_enabled", True)
    if page < 2 and not enabled:
        detail += "\n**暫未上架**"
    embed = shop_embed("🐳 小鯨魚白飯小舖", f"🍚 白飯餘額　**{rice}**\n選擇下方分類，點擊購買即可結帳。", [
        {"name": names[page], "value": detail, "inline": False},
    ])
    embed.footer = f"小鯨魚朋友卡 · {page + 1}/3 · 僅本人可見"
    rows = [ActionRow(buttons=[Button(id="friend_card.shop", label=name,
        style=Button.Style.PRIMARY if index == page else Button.Style.DEFAULT,
        action=Button.CallbackAction(data={"uid": uid, "page": index, "action": "page"}))
        for index, name in enumerate(names)])]
    if enabled:
        rows.append(ActionRow(buttons=[Button(id="friend_card.shop", label=label,
            style=Button.Style.SUCCESS, action=Button.CallbackAction(data={
                "uid": uid, "page": page, "action": "buy", "offer": offer}))]))
    return [embed, *rows]


async def handle_shop_button(plugin, event):
    if event.get_platform_name() != "discord":
        return
    interaction = event.message_obj.raw_message
    data = event.get_button_interaction().data
    if not isinstance(data, dict) or data.get("uid") != str(event.get_sender_id()):
        await interaction.followup.send("這是另一位朋友的商店，輸入 /商店 開啟自己的頁面。", ephemeral=True)
        return
    page = data.get("page")
    action = data.get("action")
    if type(page) is not int or page not in (0, 1, 2) or action not in ("open", "page", "buy"):
        await interaction.followup.send("商店按鈕資料無效，請重新開啟 /商店。", ephemeral=True)
        return
    if action == "open":
        result = await handle_shop(plugin, event, "", "")
        await send_private_page(interaction, result.chain)
        return
    if not interaction.message.flags.ephemeral:
        # Old public storefronts must never refresh balances or accept purchases.
        await interaction.followup.send("這是舊版公開商店，請重新使用 /商店 開啟私人頁面。", ephemeral=True)
        return
    current = await shop_page(plugin, event, page)
    if action == "buy":
        # Compare the displayed offer before charging after a settings change.
        if len(current) < 3 or data.get("offer") != current[2].buttons[0].action.data["offer"]:
            await interaction.followup.send("商品已更新或暫停販售，請查看更新後的頁面。", ephemeral=True)
        else:
            result = await handle_shop(plugin, event, "好感" if page == 0 else "生圖", "" if page == 0 else "1")
            await interaction.followup.send(embed=result.chain[0].to_discord_embed(), ephemeral=True)
            current = await shop_page(plugin, event, page)
    # Discord has already deferred the component interaction; edit its source message.
    await interaction.edit_original_response(embed=current[0].to_discord_embed(),
        view=action_rows_to_discord_view(current[1:]))
