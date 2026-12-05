"""A committed quota purchase becomes a public reply and conversation fact."""
import asyncio
import re

from astrbot.api import logger

from ..tw_output import tw_output


async def notify_quota_purchase(plugin, event, purchase, zone):
    uid = str(event.get_sender_id())
    amount, day = purchase['quota_added'], purchase['quota_date']
    fact = (f"朋友卡已確認交易：Discord 使用者 {uid} 購買生圖額度 +{amount} 張，"
            f"已入帳，有效日期 {day}（{zone}，當日午夜到期）。"
            "這是新增額度，不是目前剩餘總額。先前額度不足的結果已過時；"
            "之後收到這位使用者的生圖要求，應呼叫生圖工具重新檢查即時額度。")
    reply = "收到，新增額度已入帳！想畫什麼就告訴我。"
    cid = None
    manager = plugin.context.conversation_manager
    try:
        cid = await manager.get_curr_conversation_id(event.unified_msg_origin)
        if not cid:
            cid = await manager.new_conversation(event.unified_msg_origin)
        conversation = await manager.get_conversation(event.unified_msg_origin, cid)
        _, persona, _, _ = await plugin.context.persona_manager.resolve_selected_persona(
            umo=event.unified_msg_origin,
            conversation_persona_id=getattr(conversation, 'persona_id', None),
            platform_name='discord')
        provider = await plugin.context.get_current_chat_provider_id(event.unified_msg_origin)
        response = await asyncio.wait_for(plugin.context.llm_generate(
            chat_provider_id=provider, prompt=fact,
            system_prompt=(persona or {}).get('prompt', '') + '\n'
            '請用繁體中文以原本人格簡短確認這筆已完成的購買。只回一句自然對話，'
            '不輸出情緒、好感度、內部控制標籤或工具指令；不聲稱已生圖，不推測剩餘總額。'), timeout=25)
        text = tw_output(str(response.completion_text or '')).strip()
        if text and len(text) <= 160 and not re.search(r'ASTRBOT_|SKIP_REPLY|PAUSE_REPLY|好感度|&&|&[a-z_]+&', text, re.IGNORECASE):
            reply = text
    except Exception as exc:
        logger.exception(f"[FriendCard] 購買通知採用確認文案: error_type={type(exc).__name__}")
    public = f"<@{uid}> 生圖額度 **+{amount} 張**已入帳，有效至 **{day} 午夜**（{zone}）。\n{reply}"
    # Use the channel, not an ephemeral-deferred interaction's first followup.
    try:
        await event.message_obj.raw_message.channel.send(public)
    except Exception as exc:
        logger.exception(f"[FriendCard] 購買已完成但公開通知失敗: user_id={uid} error_type={type(exc).__name__}")
        sent = False
    else:
        sent = True
    if cid:
        try:
            await manager.add_message_pair(cid,
                {'role': 'user', 'content': fact},
                {'role': 'assistant', 'content': public if sent else '購買已入帳，公開通知未送達。'})
        except Exception as exc:
            logger.exception(f"[FriendCard] 購買通知對話寫入失敗: user_id={uid} error_type={type(exc).__name__}")
    logger.info(f"[FriendCard] 生圖額度購買通知: user_id={uid} added={amount} date={day} public_sent={sent}")
    return sent
