from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, field
from datetime import date
from functools import lru_cache
from html import escape
from math import floor
from pathlib import Path
import time
from typing import Any, Iterable

from astrbot.api import logger

from .content import CheckinContent, MILESTONES
from .models import ACHIEVEMENTS, CheckinProfile, CheckinRecord
from .rules import affection_level, boost_remaining_days
from .themes import DEFAULT_CHECKIN_THEME_ID, get_checkin_theme


LOG_PREFIX = "[FriendCard]"
CHECKIN_CARD_WIDTH = 3080
CHECKIN_CARD_HEIGHT = 945

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_CSS_MARKER = "/*__CHECKIN_CARD_CSS__*/"
_FONT_DATA_MARKER = "__CHECKIN_CARD_FONT_DATA__"
_SEASON_ART_MARKER = "<!--__CHECKIN_CARD_ARTWORK__-->"
# 背景图以 base64 内联进模板后整体 POST 给 T2I 端点；原图过大时请求体可达
# 10MB 以上，远端网关会直接 504，签到卡随后因拿不到 JPEG 而全部降档失败。
# 因此超过阈值（边长或字节数）的艺术图先等比压缩再内联。
# 卡片与日历的输出分辨率不同，调用方各自传入 max_edge。
_DATA_URL_MAX_EDGE = 1920
# 输入直传与重编码输出共用 1.5MB 背景预算，base64 部分最多约 2MB；非网关上限。
_DATA_URL_MAX_SOURCE_BYTES = 1_500_000
_DATA_URL_JPEG_QUALITY = 88
# 解码前的像素预算：超过后放弃该背景（回退占位图），避免原图解码撑爆内存。
_DATA_URL_MAX_PIXELS = 40_000_000


@lru_cache(maxsize=16)
def get_checkin_card_template(theme_id: str = DEFAULT_CHECKIN_THEME_ID) -> str:
    # All check-in cards share the compact layout; saved theme ownership is retained.
    template_dir = _PLUGIN_ROOT / "templates" / "checkin_themes" / "default"
    html = (template_dir / "banner.html").read_text(encoding="utf-8")
    css = (template_dir / "banner.css").read_text(encoding="utf-8")
    font_data = base64.b64encode((template_dir / "fonts" / "NotoSansTC-banner.woff2").read_bytes()).decode("ascii")
    css = css.replace(_FONT_DATA_MARKER, font_data)
    background = base64.b64encode((template_dir / "ocean-banner.webp").read_bytes()).decode("ascii")
    return html.replace(_CSS_MARKER, css).replace("__CHECKIN_BANNER_BACKGROUND__", background)


class BackgroundEncodingError(ValueError):
    """已选择的背景无法内联，必须撤销选择或回退占位图。"""


@dataclass(frozen=True)
class CardBackground:
    image_path: str = ""
    mode: str = ""
    source: str = ""
    illust_id: str = ""
    title: str = ""
    author: str = ""
    illust: dict[str, Any] | None = None
    quality: str = ""
    file_size: int = 0
    # 付费刷新在扣费前验证，渲染时复用，避免再次读取和压缩。
    data_url: str | None = field(default=None, repr=False, compare=False)



@dataclass(frozen=True)
class CheckinCardViewModel:
    date_label: str
    title: str
    badges: tuple[str, ...]
    event_label: str
    username: str
    avatar_url: str
    user_title: str
    bot_name: str
    greeting: str
    greeting_source: str
    secondary_note: str
    coins_reward: int
    affection_reward: float
    boost_multiplier: float
    boost_status_text: str
    streak_days: int
    total_days: int
    coins_total: int
    affection_value: float
    affection_level: str
    affection_next_text: str
    milestone_next_text: str
    artwork_title: str
    artwork_author: str
    artwork_id: str
    artwork_url: str
    artwork_aspect_ratio: float | None


_NEXT_AFFECTION_LEVEL = {
    "排斥": "陌生",
    "陌生": "熟悉",
    "熟悉": "亲近",
    "亲近": "信赖",
    "信赖": "挚友",
}


def _one_line(value: object) -> str:
    return " ".join(str(value or "").split())


def _truncate_display(value: object, limit: int) -> str:
    text = _one_line(value)
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _date_label(date_key: str) -> str:
    weekdays = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
    try:
        day = date.fromisoformat(date_key)
    except ValueError:
        return _one_line(date_key)
    return f"{date_key} · {weekdays[day.weekday()]}"


def _card_title(event_key: str, event_label: str) -> str:
    if event_key == "birthday":
        return "生日纪念"
    if event_key == "custom":
        return "纪念日相遇"
    if event_key == "milestone":
        return "签到纪念"
    if event_key == "streak":
        return "连续相遇"
    if event_label:
        return _truncate_display(event_label.removesuffix("节") + "相遇", 12)
    return "今日签到"


def _default_badges(record: CheckinRecord) -> tuple[str, ...]:
    badges: list[str] = []
    if record.total_days_after in MILESTONES and record.event_key != "milestone":
        badges.append(f"{record.total_days_after}天")
    elif (
        record.streak_days_after > 0
        and record.streak_days_after % 7 == 0
        and record.event_key != "streak"
    ):
        badges.append(f"连签{record.streak_days_after}天")
    return tuple(badges[:1])


def _affection_next_text(value: float, level: dict[str, Any]) -> str:
    next_value = level["next"]
    if next_value is None:
        return "已达最高关系等级"
    next_name = _NEXT_AFFECTION_LEVEL.get(str(level["name"]), "下一等级")
    return f"距离“{next_name}”还需 {max(0.0, float(next_value) - value):.2f}"


def _milestone_next_text(total_days: int) -> str:
    for definition in ACHIEVEMENTS.values():
        if definition["kind"] != "total":
            continue
        threshold = int(definition["threshold"])
        if threshold > total_days:
            return f"{definition['title']} · 还差 {threshold - total_days} 天"
    return "已解锁全部签到成就"


def _artwork_aspect_ratio(background: CardBackground) -> float | None:
    illust = background.illust or {}
    try:
        width = float(illust.get("width") or 0)
        height = float(illust.get("height") or 0)
        if width > 0 and height > 0:
            return width / height
    except (TypeError, ValueError):
        pass
    return None


def build_checkin_card_view_model(
    *,
    profile: CheckinProfile,
    record: CheckinRecord,
    bot_name: str,
    avatar_url: str = "",
    background: CardBackground | None = None,
    user_title: str = "",
    content: CheckinContent | None = None,
) -> CheckinCardViewModel:
    background = background or CardBackground()
    event_label = content.event_label if content else record.event_label
    greeting = content.greeting if content else record.greeting
    secondary_note = content.secondary_note if content else record.secondary_note
    title = content.title if content else _card_title(record.event_key, event_label)
    badges: Iterable[str] = content.badges if content else _default_badges(record)

    from .favour_bridge import current_affection, current_reward
    snapshot_affection = float(current_affection(record.user_id, record.total_affection_after))
    level = affection_level(snapshot_affection)
    remaining = boost_remaining_days(profile, record.date_key)
    boost_status = ""
    if record.boost_active:
        boost_status = (
            f"加持剩余 {remaining} 天"
            if remaining > 0
            else f"好感度奖励 ×{record.boost_multiplier:g}"
        )

    artwork_url = (
        background.data_url
        if background.data_url is not None
        else _file_to_data_url(background.image_path, source_type=background.mode)
    )
    if background.image_path and not artwork_url:
        raise BackgroundEncodingError("selected background could not be encoded")
    placeholder = background.mode == "fallback"
    artwork_title = "" if placeholder else background.title or record.background_title
    artwork_author = "" if placeholder else background.author or record.background_author
    artwork_id = "" if placeholder else background.illust_id or record.background_illust_id

    return CheckinCardViewModel(
        date_label=_date_label(record.date_key),
        title=_truncate_display(title, 12),
        badges=tuple(_truncate_display(badge, 8) for badge in badges)[:1],
        event_label=_one_line(event_label),
        username=_one_line(record.username or "访客"),
        avatar_url=_one_line(avatar_url),
        user_title=_truncate_display(user_title, 16),
        bot_name=_truncate_display(
            (record.greeting_attribution or "一言")
            if record.greeting_source == "hitokoto"
            else (bot_name or record.bot_name or "neko"),
            20,
        ),
        greeting=_truncate_display(greeting or record.note or "明天也要来哦", 44),
        greeting_source=_one_line(record.greeting_source or "local"),
        secondary_note=_truncate_display(secondary_note, 44),
        coins_reward=int(record.coins_reward),
        affection_reward=float(current_reward(record.user_id, record.date_key, record.affection_reward)),
        boost_multiplier=float(record.boost_multiplier or 1.0),
        boost_status_text=boost_status,
        streak_days=int(record.streak_days_after),
        total_days=int(record.total_days_after),
        coins_total=int(record.total_coins_after),
        affection_value=snapshot_affection,
        affection_level=str(level["name"]),
        affection_next_text=_affection_next_text(snapshot_affection, level),
        milestone_next_text=_milestone_next_text(int(record.total_days_after)),
        artwork_title=_truncate_display(artwork_title, 18),
        artwork_author=_truncate_display(artwork_author, 12),
        artwork_id=_truncate_display(artwork_id, 24),
        artwork_url=artwork_url,
        artwork_aspect_ratio=_artwork_aspect_ratio(background),
    )


def build_checkin_card_data(
    *,
    profile: CheckinProfile,
    record: CheckinRecord,
    bot_name: str,
    avatar_url: str = "",
    background: CardBackground | None = None,
    user_title: str = "",
    content: CheckinContent | None = None,
    width: int = CHECKIN_CARD_WIDTH,
    height: int = CHECKIN_CARD_HEIGHT,
    checkin_state: str = "signed",
) -> dict[str, object]:
    if (width, height) != (CHECKIN_CARD_WIDTH, CHECKIN_CARD_HEIGHT):
        raise ValueError(
            f"check-in card canvas must be {CHECKIN_CARD_WIDTH}x{CHECKIN_CARD_HEIGHT}"
        )
    view_model = build_checkin_card_view_model(
        profile=profile,
        record=record,
        bot_name=bot_name,
        avatar_url=avatar_url,
        background=background,
        user_title=user_title,
        content=content,
    )
    data = asdict(view_model)
    for key, value in tuple(data.items()):
        if isinstance(value, str):
            data[key] = escape(value)
    data["badges"] = tuple(escape(badge) for badge in view_model.badges)
    theme = get_checkin_theme(getattr(record, "theme_id", DEFAULT_CHECKIN_THEME_ID))
    data.update(
        {
            "checkin_state": checkin_state,
            "daily_rice_production": profile.daily_rice_production,
            "checkin_stamp": {"signed": "已簽到", "duplicate": "今日已簽到", "unsigned": "", "failed": "簽到失敗"}[checkin_state],
            "width": int(width),
            "height": int(height),
            "avatar_initial": escape((view_model.username or "?")[:1]),
            "affection_progress": round((view_model.affection_value - floor(view_model.affection_value)) * 100),
            "affection_level_label": f"LV.{floor(view_model.affection_value)}",
            "affection_value_label": f"{view_model.affection_value:.2f}",
            "affection_reward_label": f"{view_model.affection_reward:.2f}",
            "boost_multiplier_label": f"{view_model.boost_multiplier:g}",
            "theme_code": escape(theme.code),
            "theme_name": escape(theme.name),
            "theme_kicker": escape(theme.kicker),
            "theme_seal": escape(theme.seal),
            "artwork_placeholder_title": escape(theme.placeholder_title),
        }
    )
    return data




def _file_to_data_url(
    path: str, *, max_edge: int = _DATA_URL_MAX_EDGE, source_type: str = "unknown"
) -> str:
    """验证背景并限制内联体积；处理失败时返回空背景。"""
    if not path:
        return ""
    file_path = Path(path)
    if not file_path.is_file():
        return ""
    started = time.perf_counter()
    try:
        from io import BytesIO

        from PIL import Image as PILImage

        source_bytes = file_path.read_bytes()
        with PILImage.open(BytesIO(source_bytes)) as img:
            width, height = img.size
            mime_type = PILImage.MIME.get(str(img.format or "").upper(), "")
            if width <= 0 or height <= 0 or not mime_type.startswith("image/"):
                return ""
            img.verify()
        if (
            len(source_bytes) <= _DATA_URL_MAX_SOURCE_BYTES
            and max(width, height) <= max_edge
        ):
            data = base64.b64encode(source_bytes).decode("ascii")
            output_bytes = len(source_bytes)
            data = f"data:{mime_type};base64,{data}"
        else:
            data, output_bytes = _compress_artwork_for_card(
                source_bytes, max_edge=max_edge
            )
        if source_type != "achievement":
            logger.info(
                f"{LOG_PREFIX} background(背景)處理完成: source_type={source_type} "
                f"original_size={width}x{height} original_bytes={len(source_bytes)} "
                f"output_bytes={output_bytes} max_edge={max_edge} "
                f"elapsed_ms={(time.perf_counter() - started) * 1000:.1f}"
            )
        return data
    except Exception as e:
        logger.warning(
            f"{LOG_PREFIX} background(背景)處理失敗: source_type={source_type} "
            f"reason={type(e).__name__} "
            f"elapsed_ms={(time.perf_counter() - started) * 1000:.1f}"
        )
        return ""


def _artwork_keeps_alpha(img) -> bool:
    """透明图（RGBA/LA/PA，或带 transparency 信息的 P/RGB/L）保留透明通道。"""
    if img.mode in ("RGBA", "LA", "PA"):
        return True
    return "transparency" in img.info


def _artwork_to_srgb(img, keeps_alpha: bool):
    """重编码时应用 ICC 色彩配置，并保留已有 alpha。"""
    output_mode = "RGBA" if keeps_alpha else "RGB"
    profile = img.info.get("icc_profile")
    if not profile:
        return img.convert(output_mode)

    from io import BytesIO

    from PIL import ImageCms

    alpha = img.getchannel("A") if keeps_alpha else None
    if keeps_alpha:
        color = img.convert("L" if img.mode == "LA" else "RGB")
    else:
        color = img.convert("RGB") if img.mode == "P" else img
    prepared = ImageCms.profileToProfile(
        color,
        ImageCms.ImageCmsProfile(BytesIO(profile)),
        ImageCms.createProfile("sRGB"),
        outputMode="RGB",
    )
    if alpha is not None:
        prepared.putalpha(alpha)
    return prepared


def _compress_artwork_for_card(
    source_bytes: bytes, *, max_edge: int = _DATA_URL_MAX_EDGE
) -> tuple[str, int]:
    """按目标边长和字节预算重编码背景，保留透明度、方向和 ICC 颜色。"""
    from io import BytesIO

    from PIL import Image as PILImage
    from PIL import ImageOps

    with PILImage.open(BytesIO(source_bytes)) as img:
        width, height = img.size
        if width * height > _DATA_URL_MAX_PIXELS:
            raise ValueError(f"artwork too large: {width}x{height}")
        if str(img.format or "").upper() == "JPEG":
            img.draft(img.mode, (max_edge, max_edge))
        keeps_alpha = _artwork_keeps_alpha(img)
        # 透明色必须先生成 alpha，否则重采样混色后不再匹配透明色。
        if keeps_alpha and img.mode not in ("RGBA", "LA"):
            img = img.convert("LA" if img.mode == "L" else "RGBA")
        img.thumbnail((max_edge, max_edge), PILImage.LANCZOS)
        img = ImageOps.exif_transpose(img)
        prepared = _artwork_to_srgb(img, keeps_alpha)
        mime = "png" if keeps_alpha else "jpeg"
        while True:
            buffer = BytesIO()
            if keeps_alpha:
                prepared.save(buffer, format="PNG", optimize=True)
            else:
                prepared.save(
                    buffer,
                    format="JPEG",
                    quality=_DATA_URL_JPEG_QUALITY,
                    optimize=True,
                )
            payload = buffer.getvalue()
            if len(payload) <= _DATA_URL_MAX_SOURCE_BYTES:
                break
            if prepared.size == (1, 1):
                raise ValueError("artwork cannot fit inline byte budget")
            scale = (_DATA_URL_MAX_SOURCE_BYTES / len(payload)) ** 0.5
            next_size = tuple(max(1, int(edge * scale)) for edge in prepared.size)
            logger.debug(
                f"{LOG_PREFIX} 签到背景图片超过编码预算，继续缩小: "
                f"encoded_bytes={len(payload)} byte_budget={_DATA_URL_MAX_SOURCE_BYTES} "
                f"target_width={next_size[0]} target_height={next_size[1]}"
            )
            prepared = prepared.resize(next_size, PILImage.LANCZOS)
    encoded = base64.b64encode(payload).decode("ascii")
    return f"data:image/{mime};base64,{encoded}", len(payload)


def checkin_card_components(event, path: str) -> list:
    from astrbot.api.message_components import Image
    return [Image.fromFileSystem(path)]
