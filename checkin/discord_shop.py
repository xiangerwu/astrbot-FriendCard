"""Discord Embed storefront; orders always travel through AstrBot command filters."""
from astrbot.api import logger
from astrbot.api.message_components import BaseMessageComponent
from astrbot.core.platform.sources.discord.components import DiscordEmbed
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


async def handle_shop(plugin, event, product, quantity):
    if event.get_platform_name() != "discord":
        return event.plain_result(tw_output("朋友卡商店目前在 Discord 開放。"))
    try:
        if not plugin._cfg_bool("checkin_enabled", True):
            raise ValueError("朋友卡目前暫停營業")
        uid = str(event.get_sender_id())
        if not product or product == "查看":
            profile = await plugin.checkin_store.find_profile(uid)
            rice = profile.coins if profile else 0
            price = plugin._cfg_int("checkin_affection_price", 100, 1, 1_000_000)
            amount = plugin._cfg_float("checkin_affection_amount", 0.1, 0.01, 1000)
            cost = plugin._cfg_int("checkin_omnidraw_quota_cost", 75, 0, 300)
            cap = plugin._cfg_int("checkin_omnidraw_quota_daily_max", 10, 0, 30)
            affection = f"**{price} 白飯** → 好感度 **+{amount:.2f}**\n`/商店 好感`" if plugin._cfg_bool("checkin_affection_product_enabled", False) else "暫未上架"
            quota = f"**{cost} 白飯／張** · 每日購買上限：{cap or '不限'}\n`/商店 生圖 1`\n依生圖插件日期當日有效，成功生成才消耗。" if plugin._cfg_bool("checkin_omnidraw_link_enabled", False) else "暫未上架"
            embed = shop_embed("🐳 小鯨魚白飯小舖", f"你的白飯：**{rice}**\n先簽到領取白飯，再挑選喜歡的商品。", [
                {"name": "💗 好感度", "value": affection, "inline": True},
                {"name": "🎨 通用生圖額度", "value": quota, "inline": True},
                {"name": "🖼️ 卡片背景", "value": "準備中，尚未開放購買。", "inline": False},
            ])
            return event.chain_result([embed])
        message_id = str(getattr(event.message_obj, "message_id", "") or "")
        if not message_id:
            raise ValueError("訊息缺少交易識別碼，未扣白飯")
        order = dict(user_id=uid, request_id=f"shop:{event.get_platform_name()}:{uid}:{message_id}")
        if product == "好感":
            if quantity:
                raise ValueError("好感度每次購買一份，請使用 /商店 好感")
            if not plugin._cfg_bool("checkin_affection_product_enabled", False):
                raise ValueError("好感度商品尚未上架")
            result = await plugin.checkin_store.balance_operation(**order, kind="affection",
                price=plugin._cfg_int("checkin_affection_price", 100, 1, 1_000_000),
                amount=plugin._cfg_float("checkin_affection_amount", 0.1, 0.01, 1000))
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
            detail = f"生圖額度 **+{result['quota_added']} 張**\n有效日期：**{result['quota_date']}**（依生圖插件日期）"
        else:
            raise ValueError("可購買「好感」或「生圖」；使用 /商店 查看商品")
        title = "這筆訂單已完成" if result["duplicate"] else "購買完成"
        embed = shop_embed(title, f"{detail}\n白飯餘額：**{result['coins']}**" + ("\n同一則訊息不會重複扣款。" if result["duplicate"] else ""))
    except ValueError as exc:
        embed = shop_embed("暫時無法購買", str(exc), error=True)
    except Exception as exc:
        logger.error(f"[FriendCard] 商店處理失敗: error_type={type(exc).__name__}")
        embed = shop_embed("商店暫時忙碌", "請稍後查詢白飯與交易紀錄；同一則訊息重送不會重複扣款。", error=True)
    return event.chain_result([embed])
