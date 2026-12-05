from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from astrbot.core.platform.button_interaction import decode_button_callback
from astrbot_plugin_friend_card.checkin.discord_shop import handle_shop_button
from astrbot_plugin_friend_card.checkin.factory_ui import factory_page
from astrbot_plugin_friend_card.checkin.store import CheckinStore


@pytest.mark.asyncio
async def test_factory_private_pages_and_purchase(tmp_path):
    store = CheckinStore(tmp_path)
    await store.checkin(user_id="123", username="玩家", bot_name="鯨")
    plugin = SimpleNamespace(checkin_store=store, _cfg_bool=lambda key, default: True)
    before = await store.find_coins("123")
    state = await store.factory_status("123")
    for i in range(16):
        panel = factory_page("123", state, i)
        assert 0 < len(panel[0].fields[0]["value"]) <= 300
        assert [b.label for b in panel[1].buttons] == ["總覽", "產線", "米種", "每日", "領取"]

    async def press(data, private=True, sender="123", click_id=789):
        raw = SimpleNamespace(id=click_id, followup=SimpleNamespace(send=AsyncMock()),
                              message=SimpleNamespace(flags=SimpleNamespace(ephemeral=private)),
                              edit_original_response=AsyncMock())
        event = SimpleNamespace(get_platform_name=lambda: "discord", get_sender_id=lambda: sender,
                                get_button_interaction=lambda: SimpleNamespace(data=data),
                                message_obj=SimpleNamespace(raw_message=raw))
        await handle_shop_button(plugin, event)
        return raw

    raw = await press({"uid": "123", "action": "factory", "page": 2})
    native = raw.edit_original_response.await_args.kwargs["view"]
    _, buy = decode_button_callback(next(b.custom_id for b in native.children if "購入" in b.label))
    assert buy["price"] == 5
    assert (await press(buy, private=False)).followup.send.await_args.kwargs["ephemeral"]
    assert (await press(buy, sender="456")).followup.send.await_args.kwargs["ephemeral"]
    assert await store.find_coins("123") == before
    await press(buy)
    await press(buy)
    stale = await press(buy, click_id=790)
    assert stale.followup.send.await_args.kwargs["ephemeral"]
    assert await store.find_coins("123") == before - 5
