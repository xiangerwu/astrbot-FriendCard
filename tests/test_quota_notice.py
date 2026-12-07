from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from astrbot_plugin_friend_card.checkin.quota_notice import notify_quota_purchase


@pytest.mark.asyncio
@pytest.mark.parametrize('model_fails', [False, True])
async def test_public_purchase_is_shared_with_model_and_history(model_fails):
    manager = NS(get_curr_conversation_id=AsyncMock(return_value='conversation'),
                 get_conversation=AsyncMock(return_value=NS(persona_id='whale')),
                 add_message_pair=AsyncMock())
    model = AsyncMock(return_value=NS(completion_text='白飯收到啦，想畫什麼？'))
    if model_fails:
        model.side_effect = TimeoutError()
    context = NS(conversation_manager=manager, llm_generate=model,
                 get_current_chat_provider_id=AsyncMock(return_value='existing-provider'),
                 persona_manager=NS(resolve_selected_persona=AsyncMock(return_value=(
                     'whale', {'prompt': '小鯨魚人格'}, False))))
    channel = NS(send=AsyncMock())
    event = NS(get_sender_id=lambda: '123', unified_msg_origin='bot:GroupMessage:456',
               message_obj=NS(raw_message=NS(channel=channel)))
    result = await notify_quota_purchase(NS(context=context), event,
        {'quota_added': 1, 'quota_date': '2026-12-01', 'coins': 192}, 'Asia/Taipei')
    assert result is True
    text = channel.send.await_args.args[0]
    assert '<@123>' in text and '+1 張' in text and '2026-12-01' in text
    assert '192' not in text
    assert model.await_args.kwargs['chat_provider_id'] == 'existing-provider'
    context.persona_manager.resolve_selected_persona.assert_awaited_once_with(
        umo=event.unified_msg_origin, platform_name='discord')
    assert '使用者 123' in model.await_args.kwargs['prompt']
    assert '重新檢查即時額度' in manager.add_message_pair.await_args.args[1]['content']
    assert manager.add_message_pair.await_args.args[2]['content'] == text


@pytest.mark.asyncio
async def test_paid_order_notifies_once_after_commit(tmp_path, monkeypatch):
    from astrbot_plugin_friend_card.checkin import quota_notice
    from astrbot_plugin_friend_card.checkin.discord_shop import handle_shop
    from astrbot_plugin_friend_card.checkin.store import CheckinStore
    from astrbot_plugin_friend_card.main import FriendCardPlugin
    store = CheckinStore(tmp_path)
    await store.checkin(user_id='123', username='test', bot_name='bot')
    await store.add_coins(user_id='123', amount=1000)
    plugin = object.__new__(FriendCardPlugin)
    plugin.config = {'checkin_omnidraw_link_enabled': True}
    plugin.checkin_store = store
    plugin.image_quota = NS(purchase_context=lambda e: ('user:discord:123', '2026-12-01'))
    event = NS(get_platform_name=lambda:'discord', get_sender_id=lambda:'123',
               message_obj=NS(message_id='one-order'), chain_result=lambda chain:NS(chain=chain))
    async def notify(*args):
        assert store.quota_bonus('user:discord:123', '2026-12-01') == 1
        return True
    notifier = AsyncMock(side_effect=notify)
    monkeypatch.setattr(quota_notice, 'notify_quota_purchase', notifier)
    assert await handle_shop(plugin, event, '生圖', '1', public_quota=True) is None
    repeated = await handle_shop(plugin, event, '生圖', '1', public_quota=True)
    assert repeated.chain[0].title == '這筆訂單已完成'
    notifier.assert_awaited_once()
