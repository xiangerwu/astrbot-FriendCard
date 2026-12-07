"""Authenticated AstrBot Plugin Pages endpoints, scoped to friend-card."""
import asyncio
import base64
from datetime import date
from copy import deepcopy
from io import BytesIO
import json
import math
from pathlib import Path
import uuid

from astrbot.api import logger
from PIL import Image
from quart import jsonify, request

from .management_store import integer
from .greeting import HITOKOTO_CATEGORY_CODES
from .image_quota import quota_status
from .rules import validate_reward_ranges
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PLUGIN = "astrbot_plugin_friend_card"
SCHEMA = Path(__file__).resolve().parents[1] / "_conf_schema.json"


class ManagerApi:
    def __init__(self, plugin):
        self.plugin = plugin
        self.routes = []

    def register(self):
        for endpoint, handler, methods in (
            ("manager", self.overview, ["GET"]),
            ("settings", self.settings, ["GET"]),
            ("settings/update", self.save_settings, ["POST"]),
            ("rice/update", self.update_rice, ["POST"]),
            ("background/upload", self.upload_background, ["POST"]),
            ("background/update", self.update_background, ["POST"]),
            ("background/catalog", self.background_catalog, ["GET"]),
            ("farm", self.farm, ["GET"]),
            ("farm/action", self.farm_action, ["POST"]),
            ("data-export", self.export, ["GET"]),
            ("achievements", self.achievements, ["GET"]),
            ("achievements/patron", self.set_patron, ["POST"]),
            ("achievements/progress", self.set_achievement_progress, ["POST"]),
            ("achievements/member", self.set_member_achievement, ["POST"]),
        ):
            async def wrapped(handler=handler):
                try:
                    return await handler()
                except ValueError as exc:
                    return jsonify({"success": False, "error": str(exc)}), 400
                except Exception as exc:
                    logger.error(f"[FriendCard] 管理頁操作失敗: error_type={type(exc).__name__}")
                    return jsonify({"success": False, "error": "操作失敗，請查看插件日誌；交易失敗不會部分扣款。"}), 500
            route = f"/{PLUGIN}/{endpoint}"
            self.plugin.context.register_web_api(route, wrapped, methods, "Friend-card manager")
            self.routes.append(wrapped)

    def unregister(self):
        registry = self.plugin.context.registered_web_apis
        registry[:] = [r for r in registry if r[1] not in self.routes]
        self.routes.clear()

    async def overview(self):
        data = await self.plugin.checkin_store.manager_data()
        return jsonify({"success": True, **data,
            "source": self.plugin._cfg_str("checkin_affection_source", "搭配其他插件"),
            "image_quota": quota_status(self.plugin.context, bool(self.plugin._cfg_get("checkin_omnidraw_link_enabled", False)),
                self.plugin._cfg_str("checkin_shop_timezone", "Asia/Taipei")),
            "shop_admin_only": False})

    def settings_data(self):
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        values = {group: {key: self.plugin._cfg_get(key, spec.get("default")) for key, spec in entry["items"].items()}
            for group, entry in schema.items()}
        labels = {HITOKOTO_CATEGORY_CODES.get(v): v for v in schema["checkin_basic"]["items"]["checkin_hitokoto_categories"]["options"]}
        values["checkin_basic"]["checkin_hitokoto_categories"] = [labels.get(HITOKOTO_CATEGORY_CODES.get(v), v) for v in values["checkin_basic"]["checkin_hitokoto_categories"]]
        return {"success": True, "schema": schema, "values": values}

    async def settings(self):
        return jsonify(self.settings_data())

    async def background_catalog(self):
        from .backgrounds import BACKGROUNDS, background_settings, christmas_available
        settings = background_settings(self.plugin)

        def catalog():
            result = []
            for background in BACKGROUNDS.values():
                with Image.open(background.path) as image:
                    image.thumbnail((720, 240))
                    output = BytesIO()
                    image.convert("RGB").save(output, format="JPEG", quality=85)
                available = christmas_available(self.plugin.checkin_store.today_key(), settings) if background.id == "christmas" else not background.price or settings["enabled"]
                result.append({"id": background.id, "name": background.name,
                               "price": settings["prices"].get(background.id, 0),
                               "restriction": background.restriction, "available": available,
                               "expires": settings["christmas_end"] if background.id == "christmas" else None,
                               "image": "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")})
            return result

        return jsonify({"success": True, "backgrounds": await asyncio.to_thread(catalog),
                        "timezone": self.plugin._cfg_str("checkin_shop_timezone", "Asia/Taipei")})

    async def farm(self):
        from .factory_engine import STATIONS, RECIPE_NAMES, RECIPE_LEVELS
        from .factory_ui import UNITS
        return jsonify({"success": True, "members": await self.plugin.checkin_store.factory_manager_data(),
                        "stations": [{"name": name, "unit": unit} for name, unit in zip(STATIONS, UNITS)],
                        "recipes": [{"name": name, "level": level} for name, level in zip(RECIPE_NAMES, RECIPE_LEVELS)],
                        "enabled": self.plugin._cfg_bool("checkin_enabled", True),
                        "timezone": self.plugin._cfg_str("checkin_shop_timezone", "Asia/Taipei")})

    async def farm_action(self):
        body = await self.payload()
        uid = body.get("user_id")
        if not isinstance(uid, str) or not uid.strip() or len(uid) > 128:
            raise ValueError("使用者 ID 無效")
        if not self.plugin._cfg_bool("checkin_enabled", True):
            raise ValueError("朋友卡目前暫停營業")
        action = body.get("action")
        if action not in ("buy", "upgrade", "recipe", "claim", "maintain", "preserve"):
            raise ValueError("未知的工廠操作")
        value = body.get("value")
        quotes = {}
        if action in ("buy", "upgrade", "recipe"):
            integer(value, "設施或配方", 0, 8 if action != "recipe" else 2)
        if action in ("buy", "upgrade"):
            quotes["expected_level"] = integer(body.get("expected_level"), "設施等級", 0, 6)
        if action in ("buy", "upgrade", "maintain", "preserve"):
            quotes["expected_price"] = integer(body.get("expected_price"), "確認價格", 0, 2_000_000_000)
        if action == "claim":
            integer(value, "領取量", 1, 100)
            quotes["expected_fee"] = integer(body.get("expected_fee"), "手續費", 0, 100)
        request_id = body.get("request_id")
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 160:
            raise ValueError("交易識別碼無效")
        result = await self.plugin.checkin_store.factory_action(uid, "manager-farm:" + request_id, action, value, **quotes)
        return jsonify({"success": True, **result})

    async def payload(self):
        payload = await request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise ValueError("請提供 JSON 物件")
        return payload

    async def save_settings(self):
        payload = await self.payload()
        groups = payload.get("groups")
        schema = self.settings_data()["schema"]
        if not isinstance(groups, dict) or not groups:
            raise ValueError("沒有設定變更")
        for group, fields in groups.items():
            if group not in schema or not isinstance(fields, dict):
                raise ValueError("設定分組無效")
            for key, value in fields.items():
                spec = schema[group]["items"].get(key)
                if spec is None:
                    raise ValueError("未知設定欄位")
                kind = spec["type"]
                valid = ((kind == "bool" and type(value) is bool)
                    or (kind == "int" and type(value) is int)
                    or (kind == "float" and type(value) in (int, float) and math.isfinite(value))
                    or (kind in ("string", "text") and isinstance(value, str))
                    or (kind == "list" and isinstance(value, list) and all(isinstance(v, str) for v in value)))
                if not valid:
                    raise ValueError(f"{spec['description']}格式錯誤")
                if key == "checkin_shop_timezone":
                    try:
                        ZoneInfo(value)
                    except (ValueError, ZoneInfoNotFoundError) as exc:
                        raise ValueError("通用時區無效，請輸入 Asia/Taipei 等 IANA 時區名稱") from exc
                if key == "checkin_christmas_end":
                    try:
                        end = date.fromisoformat(value)
                        if value != end.isoformat() or (end.month, end.day) != (12, 31):
                            raise ValueError()
                    except ValueError as exc:
                        raise ValueError("聖誕卡面最後有效日須為 YYYY-12-31") from exc
                options = spec.get("options", [])
                if options and any(v not in options for v in (value if isinstance(value, list) else [value])):
                    raise ValueError(f"{spec['description']}選項無效")
                limits = spec.get("slider", {})
                if limits and not limits["min"] <= value <= limits["max"]:
                    raise ValueError(f"{spec['description']}超出範圍")
        rewards = self.settings_data()["values"]["checkin_basic"] | groups.get("checkin_basic", {})
        validate_reward_ranges((rewards["checkin_rice_min"], rewards["checkin_rice_max"]),
            (rewards["checkin_affection_min"], rewards["checkin_affection_max"]))
        manager = self.plugin.context._star_manager
        metadata = self.plugin.context.get_registered_star(PLUGIN)
        if manager is None or metadata is None or getattr(metadata, "name", None) != PLUGIN:
            raise ValueError("無法確認朋友卡重載服務，設定未儲存")
        config = self.plugin.config
        before = deepcopy(dict(config))
        try:
            for group, fields in groups.items():
                config.setdefault(group, {}).update(fields)
            config.save_config()
        except Exception:
            config.clear()
            config.update(before)
            raise
        success, error = await manager.reload(PLUGIN)
        if not success:
            return jsonify({"success": False, "error": "設定已儲存，但插件重載失敗，請在插件列表檢查。", "reload_error": str(error)}), 500
        return jsonify({"success": True, "message": "設定已儲存並套用"})

    async def update_rice(self):
        body = await self.payload()
        result = await self.plugin.checkin_store.balance_operation(user_id=body.get("user_id"), request_id=body.get("request_id"), kind="rice", rice_delta=body.get("delta"))
        return jsonify({"success": True, **result})

    async def achievements(self):
        from .achievements import achievement_image
        data = await self.plugin.checkin_store.achievement_data()
        data["definitions"] = [{**d, "image": achievement_image(d["id"])} for d in data["definitions"]]
        return jsonify({"success": True, **data})

    async def set_patron(self):
        body = await self.payload()
        await self.plugin.checkin_store.set_patron(body.get("user_id"), body.get("enabled"))
        return jsonify({"success": True})

    async def set_achievement_progress(self):
        body = await self.payload()
        await self.plugin.checkin_store.set_achievement_progress(body.get("user_id"), body.get("achievement"), body.get("value"))
        return jsonify({"success": True})

    async def set_member_achievement(self):
        from .achievements import FRIEND_ACHIEVEMENTS
        body = await self.payload()
        definition = next((d for d in FRIEND_ACHIEVEMENTS if d["id"] == body.get("achievement")), None)
        if definition is None or definition["editor"] == "readonly":
            raise ValueError("成就不存在或進度由外部來源管理")
        if definition["id"] == "patron":
            await self.plugin.checkin_store.set_patron(body.get("user_id"), body.get("value"))
        else:
            await self.plugin.checkin_store.set_achievement_progress(body.get("user_id"), definition["id"], body.get("value"))
        return jsonify({"success": True})

    async def upload_background(self):
        files = await request.files
        uploaded = files.get("file")
        if uploaded is None:
            raise ValueError("請選擇背景圖片")
        raw = uploaded.read(5 * 1024 * 1024 + 1)
        if len(raw) > 5 * 1024 * 1024:
            raise ValueError("背景圖片上限為 5 MB")
        try:
            with Image.open(BytesIO(raw)) as image:
                fmt = image.format
                if fmt not in ("PNG", "JPEG", "WEBP") or image.width * image.height > 20_000_000:
                    raise ValueError("請使用 2000 萬像素以下的 PNG、JPEG 或 WebP")
                image.verify()
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError("圖片內容無效") from exc
        draft_id = uuid.uuid4().hex
        filename = draft_id + {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}[fmt]
        directory = self.plugin.data_dir / "background_drafts"
        directory.mkdir(exist_ok=True)
        path = directory / filename
        await asyncio.to_thread(path.write_bytes, raw)
        try:
            await self.plugin.checkin_store.add_background_draft(draft_id, Path(uploaded.filename or "背景").stem[:80], 0, filename)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return jsonify({"success": True, "id": draft_id, "draft_only": True})

    async def update_background(self):
        body = await self.payload()
        name = body.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError("商品名稱須為 1～80 字")
        price = integer(body.get("price"), "背景價格", 0, 1_000_000)
        draft_id = body.get("id")
        if not isinstance(draft_id, str) or len(draft_id) != 32:
            raise ValueError("背景商品 ID 無效")
        store = self.plugin.checkin_store
        async with store._lock:
            await asyncio.to_thread(self._update_draft, draft_id, name.strip(), price)
        return jsonify({"success": True, "draft_only": True})

    def _update_draft(self, draft_id, name, price):
        from contextlib import closing
        with closing(self.plugin.checkin_store._connect()) as conn:
            cursor = conn.execute("UPDATE friend_card_backgrounds SET name=?,price=? WHERE id=?", (name, price, draft_id))
            if cursor.rowcount != 1:
                raise ValueError("找不到背景商品")
            conn.commit()

    async def export(self):
        return jsonify({"snapshot": await self.plugin.checkin_store.export_snapshot(),
            "manager": await self.plugin.checkin_store.export_manager_data()})
