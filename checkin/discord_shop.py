"""Discord Embed storefront; orders always travel through AstrBot command filters."""
import asyncio
import math
import time
from contextlib import suppress
from inspect import isawaitable

from astrbot.api import logger
from astrbot.api.message_components import (
    ActionRow,
    BaseMessageComponent,
    Button,
    Plain,
)
from astrbot.api.platform import AstrBotMessage, MessageMember, MessageType
from astrbot.core.platform.sources.discord.components import (
    DiscordEmbed,
    action_rows_to_discord_view,
)

from ..tw_output import tw_output
from .favour_bridge import FavourUnavailableError, bind_favour_context
from .management_store import affection_price

FRIEND_CARD_COMMAND = "朋友卡"
FRIEND_CARD_DESCRIPTION = "開啟朋友卡選單，使用簽到、商店、成就、農田與展示功能。"
PUBLIC_FALLBACK_HINT = "請使用 Discord 原生斜線指令 /朋友卡（輸入 / 後點選指令），選單就會以「僅限你可見」顯示在頻道中。"
PUBLIC_FALLBACK_DELETE_AFTER = 15.0
_EPHEMERAL_DEFERRED_TTL_SECONDS = 300.0
_EPHEMERAL_DEFERRED_IDS: dict[str, float] = {}


def _mark_ephemeral_deferred(interaction) -> None:
    if interaction is None:
        return
    now = time.monotonic()
    for key, expiry in list(_EPHEMERAL_DEFERRED_IDS.items()):
        if expiry <= now:
            _EPHEMERAL_DEFERRED_IDS.pop(key, None)
    interaction_id = getattr(interaction, "id", None)
    if interaction_id is not None:
        _EPHEMERAL_DEFERRED_IDS[str(interaction_id)] = now + _EPHEMERAL_DEFERRED_TTL_SECONDS
    extras = getattr(interaction, "extras", None)
    if isinstance(extras, dict):
        extras["friend_card_ephemeral_deferred"] = True


def _consume_ephemeral_deferred(interaction) -> bool:
    if interaction is None:
        return False
    marked = bool(getattr(interaction, "_friend_card_ephemeral_deferred", False))
    extras = getattr(interaction, "extras", None)
    if isinstance(extras, dict) and extras.pop("friend_card_ephemeral_deferred", False):
        marked = True
    interaction_id = getattr(interaction, "id", None)
    if interaction_id is not None:
        expiry = _EPHEMERAL_DEFERRED_IDS.pop(str(interaction_id), None)
        if expiry is not None and expiry >= time.monotonic():
            marked = True
    return marked


class DiscordMenuPrivacyLink:
    """Keep /朋友卡 ephemeral on Discord and ensure it is synced on hot reload."""

    def __init__(self, context):
        self.context = context
        self._hooks = {}
        self._sync_tasks = set()

    def _discord_adapters(self):
        manager = getattr(self.context, "platform_manager", None)
        instances = getattr(manager, "platform_insts", None) or ()
        adapters = []
        for adapter in instances:
            meta = getattr(adapter, "meta", None)
            if not callable(meta):
                continue
            try:
                if getattr(meta(), "name", None) == "discord":
                    adapters.append(adapter)
            except Exception:
                continue
        return adapters

    @staticmethod
    async def _dispatch_ephemeral_friend_card(adapter, ctx, params=None):
        try:
            await asyncio.wait_for(ctx.defer(ephemeral=True), timeout=2.5)
        except asyncio.TimeoutError:
            logger.warning("[FriendCard] Discord 斜線指令 /朋友卡 defer 逾時")
            return
        except Exception as exc:
            logger.warning(
                f"[FriendCard] Discord 斜線指令 /朋友卡 defer 失敗: error_type={type(exc).__name__}"
            )
            return

        interaction = getattr(ctx, "interaction", None)
        _mark_ephemeral_deferred(interaction)

        message_str = FRIEND_CARD_COMMAND if not params else f"{FRIEND_CARD_COMMAND} {params}"
        channel = getattr(ctx, "channel", None)
        abm = AstrBotMessage()
        if channel is not None:
            abm.type = adapter._get_message_type(channel, getattr(ctx, "guild_id", None))
            if abm.type == MessageType.GROUP_MESSAGE:
                abm.group_id = adapter._get_channel_id(channel)
                group_name = adapter._get_group_name(channel)
                if abm.group and group_name:
                    abm.group.group_name = group_name
        else:
            abm.type = (
                MessageType.GROUP_MESSAGE
                if getattr(ctx, "guild_id", None) is not None
                else MessageType.FRIEND_MESSAGE
            )
            if abm.type == MessageType.GROUP_MESSAGE:
                abm.group_id = str(getattr(ctx, "channel_id", ""))

        abm.message_str = message_str
        abm.sender = MessageMember(
            user_id=str(ctx.author.id),
            nickname=ctx.author.display_name,
        )
        abm.message = [Plain(text=tw_output(message_str))]
        abm.raw_message = interaction
        bot_id = getattr(adapter, "bot_self_id", None) or getattr(
            getattr(getattr(adapter, "client", None), "user", None), "id", None
        )
        abm.self_id = str(bot_id) if bot_id is not None else ""
        abm.session_id = str(getattr(ctx, "channel_id", ""))
        abm.message_id = str(getattr(interaction, "id", ""))
        await adapter.handle_msg(abm, getattr(ctx, "followup", None))

    @classmethod
    def _build_ephemeral_callback(cls, adapter, *, accept_params: bool = True):
        if accept_params:
            async def private_friend_card_callback(ctx, params=None):
                await cls._dispatch_ephemeral_friend_card(adapter, ctx, params)
        else:
            async def private_friend_card_callback(ctx):
                await cls._dispatch_ephemeral_friend_card(adapter, ctx)

        private_friend_card_callback._friend_card_ephemeral = True
        return private_friend_card_callback

    def install(self, *, sync_live: bool = True) -> bool:
        installed = False
        for adapter in self._discord_adapters():
            key = id(adapter)
            if key not in self._hooks:
                original = getattr(adapter, "_create_dynamic_callback", None)
                if callable(original):
                    def wrapped(cmd_name, _adapter=adapter, _original=original):
                        if cmd_name == FRIEND_CARD_COMMAND:
                            return self._build_ephemeral_callback(_adapter)
                        return _original(cmd_name)

                    adapter._create_dynamic_callback = wrapped
                    self._hooks[key] = (adapter, original, wrapped)
            installed = True
            if sync_live:
                self._schedule_live_sync(adapter)
        return installed

    def _schedule_live_sync(self, adapter) -> None:
        if not getattr(adapter, "enable_command_register", True):
            return
        client = getattr(adapter, "client", None)
        if client is None or getattr(client, "user", None) is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.sync_slash_command(adapter))
        self._sync_tasks.add(task)
        task.add_done_callback(self._sync_tasks.discard)

    async def sync_slash_command(self, adapter) -> bool:
        if not getattr(adapter, "enable_command_register", True):
            return False
        client = getattr(adapter, "client", None)
        if client is None or getattr(client, "user", None) is None:
            return False
        try:
            import discord
        except Exception:
            return False
        if not hasattr(discord, "SlashCommand"):
            return False

        guild_id = getattr(adapter, "guild_id", None)
        guild_ids = [guild_id] if guild_id else None
        callback = self._build_ephemeral_callback(adapter, accept_params=False)
        existing = [
            cmd
            for cmd in list(getattr(client, "pending_application_commands", ()) or ())
            if getattr(cmd, "name", None) == FRIEND_CARD_COMMAND
        ]
        if any(
            getattr(cmd, "id", None)
            and getattr(getattr(cmd, "callback", None), "_friend_card_ephemeral", False)
            and not getattr(cmd, "options", None)
            for cmd in existing
        ):
            return True
        for cmd in existing:
            with suppress(Exception):
                client.remove_application_command(cmd)
        slash_command = discord.SlashCommand(
            name=FRIEND_CARD_COMMAND,
            description=FRIEND_CARD_DESCRIPTION,
            func=callback,
            options=[],
            guild_ids=guild_ids,
        )
        client.add_application_command(slash_command)
        try:
            await client.sync_commands(
                commands=[slash_command],
                method="individual",
                delete_existing=False,
            )
            logger.info("[FriendCard] 已同步 Discord 私密斜線指令 /朋友卡")
            return True
        except Exception as exc:
            logger.warning(
                f"[FriendCard] 同步 Discord 斜線指令 /朋友卡 失敗: error_type={type(exc).__name__}"
            )
            return False

    def close(self) -> None:
        for task in list(self._sync_tasks):
            task.cancel()
        self._sync_tasks.clear()
        for adapter, original, wrapped in list(self._hooks.values()):
            if getattr(adapter, "_create_dynamic_callback", None) is wrapped:
                adapter._create_dynamic_callback = original
        self._hooks.clear()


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


async def _send_public_privacy_hint(event, raw_message) -> None:
    hint = tw_output(PUBLIC_FALLBACK_HINT)
    channel = getattr(raw_message, "channel", None)
    channel_send = getattr(channel, "send", None)
    if callable(channel_send):
        try:
            await channel_send(hint, delete_after=PUBLIC_FALLBACK_DELETE_AFTER)
            return
        except TypeError:
            pass
        except Exception as exc:
            logger.warning(f"[FriendCard] 朋友卡私密提示發送失敗: error_type={type(exc).__name__}")
    await event.send(event.plain_result(tw_output(PUBLIC_FALLBACK_HINT)))


def friend_card_menu(uid):
    embed = shop_embed("🐳 小鯨魚朋友卡", "簽到領取今日獎勵、查看成就或展示自己的雙面朋友卡，也能在農田經營白飯工廠。")
    embed.footer = "小鯨魚朋友卡"
    return [embed, ActionRow(buttons=[
        Button(id="friend_card.shop", label=label,
            style=Button.Style.PRIMARY if index == 0 else Button.Style.DEFAULT,
            action=Button.CallbackAction(data={"uid": uid, "page": page, "action": action}))
        for index, (label, action, page) in enumerate((
            ("簽到", "checkin", 0), ("商店", "open", 0),
            ("成就", "achievements", 1), ("農田", "factory", 0),
            ("展示", "display", 0)))
    ])]


async def open_friend_card(plugin, event):
    if event.get_platform_name() != "discord":
        await event.send(event.plain_result(tw_output("朋友卡商店目前在 Discord 開放。")))
        return
    uid = str(event.get_sender_id())
    menu = friend_card_menu(uid)
    if event.is_slash_command():
        interaction = event.message_obj.raw_message
        if _consume_ephemeral_deferred(interaction):
            await send_private_page(interaction, menu)
            return
        # Fallback if AstrBot deferred publicly: consume that first response
        # without personal data, remove it, then create a new ephemeral followup.
        await interaction.followup.send(content="正在開啟朋友卡…", wait=True)
        await interaction.delete_original_response()
        await send_private_page(interaction, menu)
        return
    group_id = getattr(event, "get_group_id", lambda: "")()
    if group_id:
        raw = getattr(getattr(event, "message_obj", None), "raw_message", None)
        await _send_public_privacy_hint(event, raw)
        return
    await event.send(event.chain_result(menu))


async def discord_view(rows):
    view = action_rows_to_discord_view(rows)
    return await view if isawaitable(view) else view


async def send_private_page(interaction, chain):
    await interaction.followup.send(**await shop_message_kwargs(chain), ephemeral=True)


async def shop_message_kwargs(chain):
    from astrbot.api.event import MessageChain
    from astrbot.core.platform.sources.discord.discord_platform_event import DiscordPlatformEvent
    _, files, view, embeds, _ = await DiscordPlatformEvent._parse_to_discord(None, MessageChain(chain))
    # AstrBot's portable Button has no disabled field; apply it to native Discord buttons.
    buttons = [button for row in chain if isinstance(row, ActionRow) for button in row.buttons]
    if view:
        for source, target in zip(buttons, view.children):
            if isinstance(source.action, Button.CallbackAction) and isinstance(source.action.data, dict):
                target.disabled = bool(source.action.data.get("disabled", False))
    kwargs = {"embed": embeds[0], "view": view}
    if files:
        kwargs["files"] = files
    return kwargs


async def handle_shop(plugin, event, product, quantity, *, public_quota=False, quoted_price=None):
    if event.get_platform_name() != "discord":
        return event.plain_result(tw_output("朋友卡商店目前在 Discord 開放。"))
    notice = None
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
            async with bind_favour_context(plugin, event):
                result = await plugin.checkin_store.balance_operation(**order, kind="affection",
                    price=plugin._cfg_int("checkin_affection_price", 200, 1, 1_000_000), quoted_price=quoted_price)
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
            if public_quota and not result['duplicate']:
                notice = (result, zone)
        else:
            raise ValueError("請使用商店內的購買按鈕")
        title = "這筆訂單已完成" if result["duplicate"] else "購買完成"
        embed = shop_embed(title, f"{detail}\n白飯餘額：**{result['coins']}**" + ("\n同一則訊息不會重複扣款。" if result["duplicate"] else ""))
    except FavourUnavailableError as exc:
        logger.warning(f"[FriendCard] 商店好感度服務未就緒: error_type={type(exc).__name__}")
        embed = shop_embed("暫時無法購買", f"{exc}，本次未扣白飯。", error=True)
    except ValueError as exc:
        embed = shop_embed("暫時無法購買", str(exc), error=True)
    except Exception as exc:
        logger.error(f"[FriendCard] 商店處理失敗: error_type={type(exc).__name__}")
        embed = shop_embed("商店暫時忙碌", "請稍後查詢白飯與交易紀錄；同一則訊息重送不會重複扣款。", error=True)
    if notice:
        from .quota_notice import notify_quota_purchase
        if await notify_quota_purchase(plugin, event, *notice):
            return None
    return event.chain_result([embed])


async def shop_page(plugin, event, page):
    if page == 2:
        from .background_ui import background_page
        return await background_page(plugin, event)
    uid = str(event.get_sender_id())
    find_coins = getattr(plugin.checkin_store, "find_coins", None)
    if callable(find_coins):
        rice = await find_coins(uid)
    else:
        profile = await plugin.checkin_store.find_profile(uid)
        rice = profile.coins if profile else 0
    names = ("💗 好感度", "🎨 生圖額度", "🖼️ 卡片背景")
    enabled = False
    offer = None
    if page == 0:
        price = plugin._cfg_int("checkin_affection_price", 200, 1, 1_000_000)
        enabled = plugin._cfg_bool("checkin_affection_product_enabled", False)
        unavailable = False
        if enabled:
            try:
                async with bind_favour_context(plugin, event):
                    profile = await plugin.checkin_store.find_profile(uid)
                    price = affection_price(profile.affection if profile else 0, price)
            except FavourUnavailableError:
                unavailable = True
        detail = f"售價　**{price} 白飯／份**\n內容　好感度 **+1**\n限購　每日 20 點，買完最多 300 點"
        label = f"購買一份 · {price} 白飯"
        if unavailable:
            detail, label = "Favour Ultra 尚未就緒，暫時無法報價。", "查看好感度商品"
            price = None
        offer = [price, 1]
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
        await interaction.followup.send("這是另一位朋友的商店，輸入 /朋友卡 開啟自己的頁面。", ephemeral=True)
        return
    page = data.get("page")
    action = data.get("action")
    if action in ("checkin", "display") and type(page) is int and page == 0:
        cfg_bool = getattr(plugin, "_cfg_bool", None)
        if callable(cfg_bool) and not cfg_bool("checkin_enabled", True):
            followup = getattr(interaction, "followup", None)
            if followup is not None:
                await followup.send("簽到功能已關閉。", ephemeral=True)
            else:
                await event.send(event.plain_result(tw_output("签到功能已关闭")))
            return
        uid = str(event.get_sender_id())
        if not hasattr(plugin, "_card_button_cooldowns"):
            plugin._card_button_cooldowns = {}
        cooldowns = plugin._card_button_cooldowns
        now = time.monotonic()
        deadline = cooldowns.get(uid, 0)
        if deadline is None or deadline > now:
            notice = "卡片正在處理，請稍候。" if deadline is None else f"請等 {math.ceil(deadline - now)} 秒後再使用簽到／展示。"
            await interaction.followup.send(notice, ephemeral=True)
            return
        # Shared across menus and actions; claim before the first await.
        for key, expiry in list(cooldowns.items()):
            if expiry is not None and expiry <= now:
                del cooldowns[key]
        cooldowns[uid] = None
        completed = False
        try:
            results = plugin._handle_checkin(event) if action == "checkin" else plugin._handle_checkin_status(event, image_only=True)
            async for result in results:
                await event.send(result)
            completed = True
        finally:
            if completed:
                cooldowns[uid] = time.monotonic() + 60
            else:
                cooldowns.pop(uid, None)
        return
    if action in ("achievements", "unavailable") and type(page) is int and page == 1:
        from .achievements import FRIEND_ACHIEVEMENTS
        text = "\n\n".join(f"{d['name']} [{d['description']}]\n（{d['rule']}）" for d in FRIEND_ACHIEVEMENTS)
        await interaction.followup.send(text, ephemeral=True)
        return
    if action == "factory":
        from .factory_ui import handle_factory
        await handle_factory(plugin, event, interaction, data)
        return
    if action == "unavailable" and type(page) is int and page == 2:
        await interaction.followup.send("請重新使用 /朋友卡，從新版農田入口開啟工廠。", ephemeral=True)
        return
    if type(page) is not int or page not in (0, 1, 2) or action not in ("open", "page", "buy", "background"):
        await interaction.followup.send("商店按鈕資料無效，請重新開啟 /朋友卡。", ephemeral=True)
        return
    if action == "open":
        result = await handle_shop(plugin, event, "", "")
        await send_private_page(interaction, result.chain)
        return
    if not interaction.message.flags.ephemeral:
        # Old public storefronts must never refresh balances or accept purchases.
        await interaction.followup.send("這是舊版公開商店，請重新使用 /朋友卡 開啟私人頁面。", ephemeral=True)
        return
    if action == "background":
        if page != 2:
            await interaction.followup.send("卡面按鈕資料無效。", ephemeral=True)
            return
        from .background_ui import handle_background_button
        await handle_background_button(plugin, event, data)
        return
    if action == "buy" and page == 2:
        await interaction.followup.send("請使用新版卡面購買按鈕。", ephemeral=True)
        return
    current = await shop_page(plugin, event, page)
    if action == "buy":
        # Compare the displayed offer before charging after a settings change.
        if len(current) < 3 or data.get("offer") != current[2].buttons[0].action.data["offer"]:
            await interaction.followup.send("商品已更新或暫停販售，請查看更新後的頁面。", ephemeral=True)
        else:
            result = await handle_shop(plugin, event, "好感" if page == 0 else "生圖", "" if page == 0 else "1", public_quota=page == 1, quoted_price=data["offer"][0] if page == 0 else None)
            if result is not None:
                await interaction.followup.send(embed=result.chain[0].to_discord_embed(), ephemeral=True)
            current = await shop_page(plugin, event, page)
    # Discord has already deferred the component interaction; edit its source message.
    await interaction.edit_original_response(**await shop_message_kwargs(current), attachments=[])
