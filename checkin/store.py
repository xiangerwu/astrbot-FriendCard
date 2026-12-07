from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

from .backup_store import BackupStoreMixin
from .background_store import BackgroundStoreMixin
from .factory_store import FactoryStoreMixin
from .feature_store import FeatureStoreMixin
from zoneinfo import ZoneInfo
from .record_store import RecordStoreMixin
from .schema import SchemaMixin
from .management_store import ManagementStoreMixin
from .achievements import AchievementStoreMixin
from .rules import daily_reward, validate_reward_ranges


class CheckinStore(
    BackgroundStoreMixin,
    FactoryStoreMixin,
    RecordStoreMixin,
    FeatureStoreMixin,
    BackupStoreMixin,
    SchemaMixin,
    ManagementStoreMixin,
    AchievementStoreMixin,
):
    def __init__(self, data_dir: Path | str, favour_bridge=None, timezone="Asia/Taipei",
                 coin_range=(50, 100), affection_range=(0.05, 0.50)):
        validate_reward_ranges(coin_range, affection_range)
        self.coin_range, self.affection_range = coin_range, affection_range
        self.timezone = ZoneInfo(timezone)
        self._db_path = Path(data_dir) / "checkin.sqlite3"
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self.favour_bridge = favour_bridge
        if favour_bridge:
            favour_bridge.prepare(self._db_path)
        self._lock = asyncio.Lock()
        self._init_db()
        self._init_management_schema()
        self._init_achievement_schema()
        self._init_achievement_progress_schema()
        self._init_badge_order()
        self._init_factory_schema()
        self._init_background_schema()
        if favour_bridge:
            favour_bridge.prepare(self._db_path)

    def today_key(self) -> str:
        return datetime.now(self.timezone).date().isoformat()

    def now_iso(self) -> str:
        return datetime.now(self.timezone).isoformat(timespec="seconds")

    def daily_reward(self, user_id, date_key, streak_days, boost_active):
        return daily_reward(user_id, date_key, streak_days, boost_active, self.coin_range, self.affection_range)
