"""Rice factory state, settlement and wallet transactions."""
import asyncio
import json
from contextlib import closing
from datetime import datetime

from . import factory_engine as engine


def _epoch(instant):
    return int(datetime.fromisoformat(instant).timestamp())


def _upgrade_price(state, station):
    level = state["levels"][station]
    if level >= 6:
        return None
    upgraded = {**state, "levels": state["levels"].copy()}
    upgraded["levels"][station] += 1
    price = engine.upgrade_cost(station, level)
    if state["maintained_until"] > state["last"]:
        price += engine.maintenance_cost(upgraded) - engine.maintenance_cost(state)
    if state["preserved"]:
        price += engine.preservation_cost(upgraded) - engine.preservation_cost(state)
    return price


def _view(state, coins):
    return {**state, "coins": coins, "daily_production": engine.daily_production(state),
            "maintenance_cost": engine.maintenance_cost(state),
            "maintained": state["maintained_until"] > state["last"],
            "preservation_cost": engine.preservation_cost(state),
            "upgrade_prices": [_upgrade_price(state, i) for i in range(len(engine.STATIONS))]}


class FactoryStoreMixin:
    async def factory_manager_data(self):
        async with self._lock:
            return await asyncio.to_thread(self._factory_manager_data_sync)

    def _factory_manager_data_sync(self):
        now = _epoch(self.now_iso())
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT u.user_id,u.coins,f.state, "
                                "(SELECT username FROM checkin_records r WHERE r.user_id=u.user_id "
                                "ORDER BY date_key DESC LIMIT 1) AS username FROM checkin_users u "
                                "LEFT JOIN friend_card_factories f ON f.user_id=u.user_id ORDER BY u.user_id").fetchall()
        members = []
        for row in rows:
            state = json.loads(row["state"]) if row["state"] else engine.new_state(now)
            # Viewing the manager projects current production without writing member state.
            engine.advance(state, now, self.timezone)
            gross = min(state["pending"], 100 - state["claimed"])
            fee = engine.claim_fee(state["claimed"] + gross) - engine.claim_fee(state["claimed"])
            members.append({"user_id": row["user_id"], "username": row["username"] or row["user_id"],
                            **_view(state, row["coins"]), "rates": engine.station_rates(state),
                            "claimable": gross, "claim_fee": fee})
        return members

    def _init_factory_schema(self):
        with closing(self._connect()) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS friend_card_factories "
                         "(user_id TEXT PRIMARY KEY, state TEXT NOT NULL)")

    def _load_factory(self, conn, uid, now):
        row = conn.execute("SELECT state FROM friend_card_factories WHERE user_id=?", (uid,)).fetchone()
        if row is None:
            return None
        state = json.loads(row["state"])
        engine.advance(state, now, self.timezone)
        return state

    @staticmethod
    def _save_factory(conn, uid, state):
        conn.execute("INSERT INTO friend_card_factories VALUES (?,?) ON CONFLICT(user_id) "
                     "DO UPDATE SET state=excluded.state", (uid, json.dumps(state, separators=(",", ":"))))

    def _activate_factory(self, conn, uid, instant):
        now = _epoch(instant)
        state = self._load_factory(conn, uid, now)
        if state is not None:
            state["active_until"] = max(state["active_until"], now + 86400)
            self._save_factory(conn, uid, state)

    def _factory_card_rate(self, uid):
        # The card shows today's sustainable rate. Inventories do not affect this value.
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT state FROM friend_card_factories WHERE user_id=?", (uid,)).fetchone()
        if row is None:
            return 0
        state = json.loads(row["state"])
        now = datetime.fromisoformat(self.now_iso())
        if "maintained_until" not in state:
            engine.advance(state, state["last"], self.timezone)
        state["last"] = max(state["last"], int(now.timestamp()))
        return engine.daily_production(state)

    async def factory_status(self, user_id):
        async with self._lock:
            return await asyncio.to_thread(self._factory_status_sync, str(user_id))

    def _factory_status_sync(self, uid):
        # Viewing projects current production without writing; the next real action settles it.
        with closing(self._connect()) as conn:
            instant = self.now_iso()
            row = conn.execute("SELECT coins FROM checkin_users WHERE user_id=?", (uid,)).fetchone()
            return _view(self._current_factory(conn, uid, _epoch(instant)), row["coins"] if row else 0)

    def _current_factory(self, conn, uid, now):
        state = self._load_factory(conn, uid, now)
        if state is None:
            state = engine.new_state(now)
            # A recent check-in also activates land purchased later the same day.
            record = conn.execute("SELECT created_at FROM checkin_records WHERE user_id=? "
                                  "ORDER BY date_key DESC LIMIT 1", (uid,)).fetchone()
            if record:
                state["active_until"] = _epoch(record[0]) + 86400
        return state

    async def factory_action(self, user_id, request_id, action, value=None, *, expected_level=None, expected_price=None,
                             expected_fee=None):
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 200:
            raise ValueError("缺少工廠交易識別碼")
        if action not in ("buy", "upgrade", "recipe", "claim", "maintain", "preserve"):
            raise ValueError("未知的工廠操作")
        async with self._lock:
            return await asyncio.to_thread(self._factory_transaction, str(user_id), request_id, action,
                                           value, expected_level, expected_price, expected_fee)

    def _factory_transaction(self, uid, request_id, action, value, expected_level, expected_price, expected_fee):
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            kind = "factory_" + action
            prior = conn.execute("SELECT user_id,kind,result FROM friend_card_operations WHERE request_id=?",
                                 (request_id,)).fetchone()
            if prior:
                result = json.loads(prior["result"])
                if prior["user_id"] != uid or prior["kind"] != kind or result.get("value") != value:
                    raise ValueError("交易識別碼已用於其他操作")
                return {**result, "duplicate": True}
            instant = self.now_iso()
            now = _epoch(instant)
            row = conn.execute("SELECT coins FROM checkin_users WHERE user_id=?", (uid,)).fetchone()
            coins = row["coins"] if row else 0
            state = self._current_factory(conn, uid, now)
            if row is None:
                raise ValueError("請先簽到取得白飯，再購買農田")
            if not state["levels"][0] and (action != "buy" or value != 0):
                raise ValueError("請先購買一甲農田")
            delta, receipt = self._apply_factory_action(state, action, value, expected_level)
            if action == "claim" and expected_fee is not None and receipt["fee"] != expected_fee:
                raise ValueError("本次領取手續費已更新，請重新確認")
            if expected_price is not None and expected_price != -delta:
                raise ValueError("價格已更新，請重新確認")
            if coins + delta < 0:
                raise ValueError("白飯不足，本次未扣款")
            if coins + delta > 2_000_000_000:
                raise ValueError("錢包餘額超出範圍")
            conn.execute("UPDATE checkin_users SET coins=?,updated_at=? WHERE user_id=?",
                         (coins + delta, instant, uid))
            self._save_factory(conn, uid, state)
            result = {**_view(state, coins + delta), **receipt, "value": value, "duplicate": False}
            conn.execute("INSERT INTO friend_card_operations VALUES (?,?,?,?,?,?,?)",
                         (request_id, uid, kind, delta, 0, json.dumps(result, ensure_ascii=False), instant))
            return result

    @staticmethod
    def _apply_factory_action(state, action, value, expected_level):
        if action in ("buy", "upgrade"):
            if type(value) is not int or not 0 <= value < len(engine.STATIONS):
                raise ValueError("設施不存在")
            level = state["levels"][value]
            if expected_level is not None and level != expected_level:
                raise ValueError("設施等級已更新，請重新確認")
            if (action == "buy") != (level == 0):
                raise ValueError("請依目前等級選擇購置或升級")
            price = _upgrade_price(state, value)
            if price is None:
                raise ValueError("設施已滿級")
            state["levels"][value] += 1
            return -price, {"message": f"{engine.STATIONS[value]} 已升至 {level + 1} 級，花費 {price} 碗"}
        if action == "recipe":
            if type(value) is not int or not 0 <= value <= 2 or state["levels"][4] < engine.RECIPE_LEVELS[value]:
                raise ValueError("米廠等級尚未解鎖此米種")
            state["recipe"] = value
            return 0, {"message": "已切換米廠配方，既有成米保留原米種"}
        if action == "claim":
            available = min(state["pending"], 100 - state["claimed"])
            gross = available if value is None else value
            if type(gross) is not int or not 1 <= gross <= available:
                raise ValueError(f"目前可領 {available} 碗（含手續費）")
            fee = engine.claim_fee(state["claimed"] + gross) - engine.claim_fee(state["claimed"])
            state["pending"] -= gross
            state["claimed"] += gross
            return gross - fee, {"gross": gross, "fee": fee, "net": gross - fee,
                                 "message": f"領取 {gross} 碗，手續費 {fee} 碗，實領 {gross-fee} 碗"}
        if action == "maintain":
            price = engine.maintenance_cost(state)
            if price == 0 or state["maintained_until"] > state["last"]:
                raise ValueError("目前無須再繳設備維持費")
            state["maintained_until"] = state["last"] + engine.DAY
            return -price, {"message": f"已付 {price} 碗設備維持費，從現在起維護 24 小時"}
        if not state["levels"][8] or state["preserved"]:
            raise ValueError("尚無加工廠或今晚已經保鮮")
        price = engine.preservation_cost(state)
        state["preserved"] = True
        return -price, {"message": f"已付 {price} 碗保鮮費，今晚待領白飯免扣"}
