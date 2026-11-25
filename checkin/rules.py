from __future__ import annotations

from datetime import date, datetime
import hashlib
import random
import math
from typing import Any

from .models import (
    BASE_AFFECTION_MAX,
    BASE_AFFECTION_MIN,
    BASE_COIN_MAX,
    BASE_COIN_MIN,
    MIN_AFFECTION,
    SHANGHAI_TZ,
    CheckinProfile,
    BOOST_MULTIPLIER,
    STREAK_STEP_DAYS,
    STREAK_COIN_BONUS,
    STREAK_COIN_BONUS_MAX,
    STREAK_AFFECTION_BONUS,
    STREAK_AFFECTION_BONUS_MAX,
)


def affection_level(value: float) -> dict[str, Any]:
    from .favour_bridge import favour_level
    linked = favour_level(value)
    if linked is not None:
        return linked
    levels = [
        (MIN_AFFECTION, 0.0, "排斥"),
        (0.0, 10.0, "陌生"),
        (10.0, 30.0, "熟悉"),
        (30.0, 70.0, "亲近"),
        (70.0, 140.0, "信赖"),
        (140.0, None, "挚友"),
    ]
    for lower, upper, name in levels:
        if upper is None or value < upper:
            if upper is None:
                progress = 100
                next_value = None
            else:
                span = upper - lower
                progress = int(max(0, min(100, ((value - lower) / span) * 100)))
                next_value = upper
            return {
                "name": name,
                "lower": lower,
                "upper": upper,
                "next": next_value,
                "progress": progress,
            }
    return {
        "name": "挚友",
        "lower": 140.0,
        "upper": None,
        "next": None,
        "progress": 100,
    }


def _today_key() -> str:
    return datetime.now(SHANGHAI_TZ).date().isoformat()


def is_boost_active(profile: CheckinProfile, date_key: str | None = None) -> bool:
    today = date.fromisoformat(date_key or _today_key())
    start = parse_date(profile.boost_start_date)
    until = parse_date(profile.boost_until_date)
    return bool(start and until and start <= today <= until)


def boost_remaining_days(profile: CheckinProfile, date_key: str | None = None) -> int:
    today = date.fromisoformat(date_key or _today_key())
    until = parse_date(profile.boost_until_date)
    if until is None or until < today:
        return 0
    return (until - today).days + 1


def boost_status_text(profile: CheckinProfile, date_key: str | None = None) -> str:
    today = date.fromisoformat(date_key or _today_key())
    start = parse_date(profile.boost_start_date)
    until = parse_date(profile.boost_until_date)
    if start is None or until is None or until < today:
        return "无加持"
    remaining = (until - max(today, start)).days + 1
    if start > today:
        return f"{start.isoformat()} 生效，剩余 {remaining} 天"
    return f"生效中，剩余 {remaining} 天"


def validate_reward_ranges(coin_range, affection_range):
    if any(type(v) is not int or not 0 <= v <= 1_000_000 for v in coin_range):
        raise ValueError("簽到白飯區間須為 0～1000000 的整數")
    if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1000 or round(v, 2) != v for v in affection_range):
        raise ValueError("簽到好感度區間須為 0～1000，最多兩位小數")
    if coin_range[0] > coin_range[1] or affection_range[0] > affection_range[1]:
        raise ValueError("簽到獎勵最低值不得大於最高值")


def daily_base_reward(user_id: str, date_key: str,
                      coin_range=(BASE_COIN_MIN, BASE_COIN_MAX),
                      affection_range=(BASE_AFFECTION_MIN, BASE_AFFECTION_MAX)) -> tuple[int, float]:
    seed_text = f"checkin-reward|{date_key}|{user_id}"
    seed = int.from_bytes(hashlib.sha256(seed_text.encode("utf-8")).digest()[:8], "big")
    rng = random.Random(seed)
    coins = rng.randint(*coin_range)
    affection = rng.randint(round(affection_range[0] * 100), round(affection_range[1] * 100)) / 100
    return coins, affection


def daily_reward(user_id, date_key, streak_days, boost_active, coin_range, affection_range):
    base_coins, base_affection = daily_base_reward(user_id, date_key, coin_range, affection_range)
    steps = streak_days // STREAK_STEP_DAYS
    bonus_coins = min(steps * STREAK_COIN_BONUS, STREAK_COIN_BONUS_MAX, coin_range[1] - base_coins)
    bonus_affection = round(min(steps * STREAK_AFFECTION_BONUS,
        STREAK_AFFECTION_BONUS_MAX, affection_range[1] - base_affection), 2)
    affection = (base_affection + bonus_affection) * (BOOST_MULTIPLIER if boost_active else 1)
    return (base_coins, bonus_coins, base_coins + bonus_coins,
        base_affection, bonus_affection, round(min(affection_range[1], affection), 2))


def daily_note(user_id: str, date_key: str, streak_days: int) -> str:
    notes = [
        "明天也要来哦",
        "今天也有好好见面",
        "脚步很轻，但确实在靠近",
        "连续记录被认真收好了",
        "今天的心情也闪了一下",
    ]
    if streak_days and streak_days % 7 == 0:
        return f"连续 {streak_days} 天，奖励加成已生效"
    seed_text = f"checkin-note|{date_key}|{user_id}"
    seed = int.from_bytes(hashlib.sha256(seed_text.encode("utf-8")).digest()[:8], "big")
    return notes[seed % len(notes)]


def parse_date(value: str) -> date | None:
    value = str(value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None
