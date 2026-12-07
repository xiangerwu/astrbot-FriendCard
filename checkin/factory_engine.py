"""Rice factory flow. All times are epoch seconds and all saved quantities are integers."""
from datetime import datetime, time, timedelta

DAY = 86_400
STATIONS = ("農田", "運輸列車", "乾燥穀倉", "3 噸半", "碾米廠", "肥魚貨運", "冷凍艙", "輸送帶", "食品加工廠")
FIRST_UPGRADE_PRICES = (10, 9, 10, 8, 12, 9, 11, 7, 13)
ACRES = (0, 1, 2, 3, 4, 6, 8)
RECIPE_NAMES = ("糙米", "精米", "胚芽米")
RECIPE_LEVELS = (1, 3, 5)
COOK_RATE = (0, 1, 4, 12, 25, 50, 100)
# Dry kg per portion, cooking loss %, cooked quarter-bowls per surviving portion.
RECIPES = ((5, 20, 4), (6, 10, 5), (7, 5, 6))


def new_state(now):
    return {
        "last": now, "active_until": 0, "levels": [0] * 9, "recipe": 0,
        "stock": {"field": 0, "wet": 0, "dry": 0, "grain": 0,
                  "milled": [0] * 3, "frozen": [0] * 3, "kitchen": [0] * 3},
        "work": [0] * 9, "loss_progress": [0] * 9, "cook_loss": [0] * 3,
        "pot_quarters": 0, "pending": 0, "claimed": 0, "day_output": 0,
        "maintained_until": 0, "preserved": False,
    }


def upgrade_cost(station, current_level):
    if not 0 <= current_level < 6:
        raise ValueError("設備已達最高等級")
    return 5 if current_level == 0 else FIRST_UPGRADE_PRICES[station] * 10 ** (current_level - 1)


def maintenance_cost(state):
    return max(0, max(state["levels"]) - 1)


def preservation_cost(state):
    return max(1, state["levels"][8])


def claim_fee(cumulative_gross):
    middle = min(40, max(0, cumulative_gross - 20))
    return (middle + 2 * max(0, cumulative_gross - 60)) // 10


def station_rates(state):
    field, train, silo, truck, mill, fish, cold, belt, cook = state["levels"]
    return [5 * ACRES[field], 10 * train, 400 * silo, 300 * truck, 60 * mill,
            30 * fish, 60 * cold, 60 * belt, COOK_RATE[cook]]


def daily_production(state):
    """Gross full-day capacity for this active line, excluding fees and carry-in stock."""
    if (state["last"] >= state["active_until"]
            or (maintenance_cost(state) and state["last"] >= state["maintained_until"])):
        return 0
    field, train, silo, truck, mill, fish, cold, belt, cook = station_rates(state)
    if not cold:
        return 0
    bags = min(field, train)
    wet = min((bags - bags * 5 // 100) * 20, silo)
    dry = min(wet - wet * 20 // 100, truck)
    kg, loss, quarters = RECIPES[state["recipe"]]
    milled = min((dry - dry * 2 // 100) // kg, mill, fish)
    delivered = min(milled - milled * 5 // 100, belt)
    return min(cook, (delivered - delivered * loss // 100) * quarters // 4)


def _delivered(progress, slot, percent):
    lost, progress[slot] = divmod(progress[slot] + percent, 100)
    return 1 - lost


def _next_kind(portions):
    return next(i for i, count in enumerate(portions) if count)


def _flow(state, until):
    stock, levels, work = state["stock"], state["levels"], state["work"]
    rates = station_rates(state)
    recipe = state["recipe"]
    kg = RECIPES[recipe][0]
    powered = state["last"] < state["maintained_until"] or not maintenance_cost(state)
    while state["last"] < until:
        cooking = powered and levels[8] and state["pending"] < 100 * levels[8]
        while cooking and state["pot_quarters"] < 4 and any(stock["kitchen"]):
            kind = _next_kind(stock["kitchen"])
            stock["kitchen"][kind] -= 1
            _, loss, quarters = RECIPES[kind]
            state["pot_quarters"] += quarters * _delivered(state["cook_loss"], kind, loss)
        # Each elapsed second accrues work only for stations able to run at its start.
        running = [
            state["last"] < state["active_until"] and stock["field"] < 40 * levels[0],
            stock["field"] and stock["wet"] + stock["dry"] + 20 <= 800 * levels[2],
            stock["wet"],
            stock["dry"] and stock["grain"] < 700 * levels[4],
            stock["grain"] >= kg and sum(stock["milled"]) < 100 * levels[4],
            any(stock["milled"]) and sum(stock["frozen"]) < rates[6],
            False,  # Cold storage has capacity but no processing time.
            any(stock["frozen"]) and sum(stock["kitchen"]) < 2 * levels[8],
            cooking and state["pot_quarters"] >= 4,
        ]
        step = until - state["last"]
        active = []
        for i, rate in enumerate(rates):
            if rate and running[i] and (i == 0 or powered):
                active.append(i)
                step = min(step, (DAY - work[i] + rate - 1) // rate)
        for i in reversed(active):
            work[i] += step * rates[i]
            if work[i] < DAY:
                continue
            work[i] -= DAY
            loss = state["loss_progress"]
            if i == 0:
                stock["field"] += 1
            elif i == 1:
                stock["field"] -= 1
                stock["wet"] += 20 * _delivered(loss, i, 5)
            elif i == 2:
                stock["wet"] -= 1
                stock["dry"] += _delivered(loss, i, 20)
            elif i == 3:
                stock["dry"] -= 1
                stock["grain"] += _delivered(loss, i, 2)
            elif i == 4:
                stock["grain"] -= kg
                stock["milled"][recipe] += 1
            elif i == 5 or i == 7:
                src, dest = ("milled", "frozen") if i == 5 else ("frozen", "kitchen")
                kind = _next_kind(stock[src])
                stock[src][kind] -= 1
                stock[dest][kind] += _delivered(loss, i, 5) if i == 5 else 1
            elif i == 8:
                state["pot_quarters"] -= 4
                state["pending"] += 1
                state["day_output"] += 1
        state["last"] += step


def _midnight(state):
    stock = state["stock"]
    levels = state["levels"]
    stock["field"] = max(0, stock["field"] - ACRES[levels[0]])
    # Dry/wet grain share the silo and one nightly spoilage allowance.
    spoil = 10 * levels[2]
    dry_loss = min(stock["dry"], spoil)
    stock["dry"] -= dry_loss
    stock["wet"] = max(0, stock["wet"] - (spoil - dry_loss))
    spoil = 2 * levels[4]
    for kind in range(3):
        lost = min(stock["milled"][kind], spoil)
        stock["milled"][kind] -= lost
        spoil -= lost
    if state["pending"] >= 10 and not state["preserved"]:
        state["pending"] = max(0, state["pending"] - 2 * levels[8])
    state.update(claimed=0, day_output=0, preserved=False,
                 loss_progress=[0] * 9, cook_loss=[0] * 3)


def advance(state, now, timezone):
    """Replay completed work, then midnight, before any operation at that instant."""
    if "maintained_until" not in state:
        # Older payments covered the rest of the local day; their purchase time was not saved.
        day = datetime.fromtimestamp(state["last"], timezone).date()
        midnight = datetime.combine(day + timedelta(days=1), time.min, timezone)
        state["maintained_until"] = int(midnight.timestamp()) if state.pop("maintained", False) else 0
    while state["last"] < now:
        day = datetime.fromtimestamp(state["last"], timezone).date()
        midnight = int(datetime.combine(day + timedelta(days=1), time.min, timezone).timestamp())
        until = min(now, midnight)
        for expiry in (state["active_until"], state["maintained_until"]):
            if state["last"] < expiry < until:
                until = expiry
        _flow(state, until)
        if until == midnight:
            _midnight(state)
