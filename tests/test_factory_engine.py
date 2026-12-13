"""Pure factory accounting, including operation frequency and local midnight."""
import copy
from datetime import datetime
from zoneinfo import ZoneInfo

from astrbot_plugin_friend_card.checkin.factory_engine import (
    ACTIVE_DURATION,
    DAY,
    advance,
    claim_fee,
    daily_production,
    new_state,
    preservation_cost,
    upgrade_cost,
)

TZ = ZoneInfo("Asia/Taipei")
START = int(datetime(2026, 12, 5, 0, tzinfo=TZ).timestamp())


def test_two_day_production_from_empty_factory():
    for level, recipe, first, steady in [
        (1, 0, 0, 1), (2, 0, 3, 4), (3, 1, 10, 12),
        (4, 1, 22, 25), (5, 2, 46, 50), (6, 2, 94, 100),
    ]:
        state = new_state(START)
        state.update(levels=[level] * 9, recipe=recipe,
                     active_until=START + DAY)
        advance(state, START + DAY - 1, TZ)
        assert state["pending"] == first
        state["pending"] = 0
        advance(state, START + DAY, TZ)
        state["active_until"] = START + 2 * DAY
        advance(state, START + 2 * DAY - 1, TZ)
        assert state["pending"] == steady
        assert steady - claim_fee(steady) == (1, 4, 12, 25, 47, 88)[level - 1]


def test_offline_matches_repeated_views_through_expiry_and_midnights():
    state = new_state(START)
    state.update(levels=[4] * 9, active_until=START + DAY + 349, maintained_until=START + DAY + 197,
                 preserved=True, claimed=19)
    single = copy.deepcopy(state)
    advance(single, START + 3 * DAY + 17, TZ)
    for t in range(START, START + 3 * DAY, 599):
        advance(state, t, TZ)
    advance(state, START + 3 * DAY + 17, TZ)
    assert state == single
    assert state["last"] >= state["maintained_until"] and not state["preserved"] and state["claimed"] == 0
    assert (claim_fee(30), claim_fee(53), claim_fee(100)) == (1, 3, 12)


def test_station_prices_from_purchase_through_level_six():
    for station, first in enumerate((10, 9, 10, 8, 12, 9, 11, 7, 13)):
        assert [upgrade_cost(station, level) for level in range(6)] == [
            5, first, first * 4, first * 9, first * 16, first * 25,
        ]


def test_transport_clock_full_storage_and_cold_chain():
    state = new_state(START)
    state.update(levels=[1] * 9, active_until=0)
    advance(state, START + DAY // 4, TZ)
    assert state["work"] == [0] * 9
    state["active_until"] = START + DAY
    state["levels"][0] = 0
    state["stock"]["field"] = 9
    advance(state, START + DAY // 2, TZ)
    assert state["stock"]["field"] == 7 and state["work"][1] == DAY // 2
    state["stock"]["frozen"] = [60, 0, 0]
    state["stock"]["milled"] = [10, 0, 0]
    state["levels"][7] = 0
    advance(state, START + DAY, TZ)
    assert state["stock"]["frozen"] == [60, 0, 0]
    assert state["stock"]["milled"][0] >= 8


def test_legacy_preserved_flag_and_estimated_capacity():
    state = new_state(START)
    state.update(levels=[1] * 9, pending=10, preserved=True, active_until=START + DAY)
    assert daily_production(state) == 1
    state["levels"] = [6] * 9
    state.update(recipe=2, maintained_until=START + DAY + 197)
    assert daily_production(state) == 100
    state.update(active_until=0, pending=99)
    advance(state, START + DAY, TZ)
    assert state["pending"] == 99 and not state["preserved"]
    advance(state, START + 2 * DAY, TZ)
    assert state["pending"] == 99 and daily_production(state) == 0


def test_recipe_switch_preserves_kind_until_cooked():
    state = new_state(START)
    state.update(levels=[0] + [6] * 8, active_until=START + DAY, recipe=2)
    state["stock"]["milled"] = [10, 0, 0]
    advance(state, START + DAY - 1, TZ)
    assert state["pending"] == 8
    assert state["pot_quarters"] == 0


def test_checkin_stops_entire_line_after_25_hours():
    assert ACTIVE_DURATION == 90_000
    expiry = START + ACTIVE_DURATION
    state = new_state(START)
    state.update(levels=[6] * 9, active_until=expiry, maintained=True,
                 maintained_until=expiry + DAY)
    offline = copy.deepcopy(state)
    advance(state, expiry - 1, TZ)
    assert daily_production(state) > 0
    advance(state, expiry, TZ)
    assert daily_production(state) == 0 and state["pending"] > 0
    stopped = copy.deepcopy(state)
    advance(state, expiry + 3600, TZ)
    advance(offline, expiry + 3600, TZ)
    assert state == offline == dict(stopped, last=expiry + 3600)
    state["active_until"] = state["last"] + ACTIVE_DURATION
    advance(state, state["last"] + 3600, TZ)
    assert state["pending"] > stopped["pending"]


def test_pending_rice_survives_midnight_without_charge():
    for level in range(1, 7):
        for bowls in (0, 8, 9, 10, 11):
            state = new_state(START)
            state["levels"][8] = level
            state["pending"] = bowls
            advance(state, START + DAY, TZ)
            assert state["pending"] == bowls
            assert preservation_cost(state) == 0
