from __future__ import annotations

import copy
import sqlite3
import tempfile
from contextlib import closing

import pytest

from checkin import CheckinStore
from checkin.snapshot import validate_checkin_snapshot


@pytest.mark.asyncio
async def test_global_events_support_once_annual_priority_and_uniqueness() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = CheckinStore(tmp)
        annual = await store.add_global_event(
            event_type="annual", date_value="07-11", name="相遇纪念日", created_by="1"
        )
        once = await store.add_global_event(
            event_type="once", date_value="2026-07-11", name="特别活动", created_by="1"
        )
        events = await store.events_for_date("2026-07-11")
        assert [item.event_id for item in events] == [once.event_id, annual.event_id]
        with pytest.raises(ValueError, match="已存在"):
            await store.add_global_event(
                event_type="annual", date_value="07-11", name="重复", created_by="1"
            )
        assert await store.delete_global_event(once.event_id)


@pytest.mark.asyncio
async def test_snapshot_preserves_feature_tables() -> None:
    with (
        tempfile.TemporaryDirectory() as source_tmp,
        tempfile.TemporaryDirectory() as target_tmp,
    ):
        source = CheckinStore(source_tmp)
        await source.get_profile("10001")
        # Legacy fields remain round-trippable even though their commands are gone.
        with closing(sqlite3.connect(source._db_path)) as conn:
            conn.execute("UPDATE checkin_users SET birthday_month=7, birthday_day=11, birthday_source='manual' WHERE user_id='10001'")
            conn.execute("INSERT INTO checkin_achievements VALUES (?, ?, ?)", ("10001", "first_meeting", source.now_iso()))
            conn.commit()
        await source.add_global_event(
            event_type="annual", date_value="07-11", name="相遇纪念日", created_by="1"
        )
        snapshot = await source.export_snapshot()
        assert snapshot["schema_version"] == 7

        target = CheckinStore(target_tmp)
        summary = await target.import_snapshot(snapshot)
        assert summary["users"] == 1
        assert summary["global_events"] == 1
        assert summary["achievements"] == 1
        assert (await target.get_user_preference("10001")).birthday_label == "07-11"
        assert (await target.export_snapshot())["achievements"] == snapshot["achievements"]
        assert len(await target.list_global_events()) == 1




@pytest.mark.asyncio
async def test_snapshot_requires_all_arrays_and_rejects_bool_version() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = CheckinStore(tmp)
        snapshot = await store.export_snapshot()
        missing = dict(snapshot)
        missing.pop("user_themes")
        with pytest.raises(ValueError, match="user_themes"):
            await store.import_snapshot(missing)
        invalid = dict(snapshot)
        invalid["schema_version"] = True
        with pytest.raises(ValueError, match="不支持"):
            await store.import_snapshot(invalid)


@pytest.mark.asyncio
async def test_snapshot_rejects_blank_fractional_and_nonfinite_values() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = CheckinStore(tmp)
        await store.checkin(user_id="10001", username="tester", bot_name="neko")
        snapshot = await store.export_snapshot()

        invalid_cases = (
            ("不能为空", "users", 0, "user_id", "   "),
            ("必须是整数", "users", 0, "coins", 1.5),
            ("必须是数字", "users", 0, "affection", float("nan")),
            ("必须是布尔值", "records", 0, "boost_active", 0.5),
        )
        for message, table, index, key, value in invalid_cases:
            invalid = copy.deepcopy(snapshot)
            invalid[table][index][key] = value
            with pytest.raises(ValueError, match=message):
                validate_checkin_snapshot(invalid)




@pytest.mark.asyncio
async def test_global_event_name_removes_control_characters() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = CheckinStore(tmp)
        event = await store.add_global_event(
            event_type="annual",
            date_value="07-11",
            name="相遇\x00\x07 纪念日",
            created_by="1",
        )
        assert event.name == "相遇 纪念日"
