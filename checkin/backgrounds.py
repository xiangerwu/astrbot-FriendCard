"""Built-in card backgrounds and their shared purchase rules."""
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "assets/card-backgrounds"
CHRISTMAS_END = "2026-12-31"


@dataclass(frozen=True)
class Background:
    id: str
    name: str
    filename: str
    price: int = 0
    affection: int = 0
    previous: str = ""
    streak: int = 0
    dark: bool = False

    @property
    def path(self):
        return ROOT / self.filename

    @property
    def restriction(self):
        if self.id == "basic":
            return "預設免費持有"
        if self.id == "christmas":
            return "全員免費，限期使用，到期自動收回"
        text = f"好感度 ≥ {self.affection}，須先持有{BACKGROUNDS[self.previous].name}"
        return text + (f"，連續簽到 ≥ {self.streak} 天" if self.streak else "")


BACKGROUNDS = {b.id: b for b in (
    Background("basic", "普卡", "01-basic.webp"),
    Background("gold", "金卡", "02-gold.webp", 500, 30, "basic"),
    Background("platinum", "白金卡", "03-platinum.webp", 1500, 70, "gold"),
    Background("titanium", "鈦金卡", "04-titanium.webp", 3000, 150, "platinum", dark=True),
    Background("signature", "御璽卡", "05-signature.webp", 6000, 200, "titanium", dark=True),
    Background("infinite", "無限卡", "06-infinite.webp", 10000, 250, "signature", 30, True),
    Background("christmas", "聖誕款", "07-christmas.webp"),
)}


def background_settings(plugin):
    return {
        "enabled": plugin._cfg_bool("checkin_background_shop_enabled", True),
        "christmas_enabled": plugin._cfg_bool("checkin_christmas_enabled", True),
        "christmas_end": plugin._cfg_str("checkin_christmas_end", CHRISTMAS_END),
        "prices": {b.id: plugin._cfg_int(f"checkin_background_{b.id}_price", b.price, 1, 1_000_000)
                   for b in BACKGROUNDS.values() if b.price},
    }


def christmas_available(day, settings):
    end = date.fromisoformat(settings["christmas_end"])
    today = date.fromisoformat(day)
    return settings["christmas_enabled"] and date(end.year, 12, 1) <= today <= end


def purchase_block(background, state, affection, day):
    if background.previous not in state["owned"]:
        return f"須先購買{BACKGROUNDS[background.previous].name}"
    if affection < background.affection:
        return f"好感度不足，需達到 {background.affection}"
    # A streak from before yesterday has already broken, even before the next check-in.
    if background.streak and (state["streak_days"] < background.streak or
            state["last_checkin_date"] < (date.fromisoformat(day) - timedelta(days=1)).isoformat()):
        return f"需連續簽到 {background.streak} 天"
    return ""
