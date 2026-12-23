"""Offline contract tests: no HTTP, game, Tuner or persistent user data."""
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from civ_mcp.plus import luacheck_min, plus_observe as observe


def records(fields):
    kinds = {int: "number", float: "number", bool: "boolean", str: "string", type(None): "nil"}
    return ["OBS|{}|{}|{}".format(k, kinds[type(v)], str(v).lower() if type(v) is bool else v)
            for k, v in fields.items()]


class Fake:
    def __init__(self, root):
        self.data = root
        self.game = dict(phase="PLAYER_TURN", leader="LEADER_TRAJAN", turn=3, player=0,
                         gameSeed=0, mapSeed=-441, run="GC_PLUS_" + "c" * 24, boot="a")
        self.calls = []
        self.frames = []
        self.brief = {"overview.gold": 0, "overview.score": None, "overview.science": 2.5,
                      "overview.gold_per_turn": -2, "notifications_available": True,
                      "blockers_available": True, "first_blocker": "NONE",
                      "victory.science_enabled": True, "victory.players.1.science": 40,
                      "victory.players.1.science_needed": 50, "automation.auto_end_turn": False,
                      "cities.65536.loyalty_per_turn": -1}
        self.city = {"city_id": 65536, "found": True, "name": "罗马", "growth.Food": 2,
                     "yields.food": 6, "yield_tooltips.food": "+3 | 地形", "power.required": None}
        self.tiles = {state: {"x": 2, "y": 0, "index": 2, "visibility": "visible",
                              "yields.food": food, "yields.gold": 0, "yields.culture": None}
                      for state, food in (("GameCore_Tuner", 3), ("InGame", 6))}
        self.snapshot = {"players": [{"pid": 0, "cities": 1, "pop": 2, "science": 0},
                                     {"pid": 1, "cities": 2, "pop": 0, "science": None}],
                         "cities": [{"pid": 0, "production": 7}, {"pid": 1, "production": 2}]}

    def session(self):
        self.calls.append("session")
        if self.frames:
            self.game.update(self.frames.pop(0))
        return self.game.copy()

    def require_lab(self, run):
        self.calls.append("require_lab")
        if run != self.game["run"]:
            raise ValueError("wrong run")
        return self.session()

    def get(self, path):
        self.calls.append(path)
        if path != "/api/test/ai-observation":
            raise AssertionError("unexpected GET")
        return {"snapshot": self.snapshot}

    def lua(self, code, state="InGame"):
        self.calls.append(state)
        if "Map.GetGridSize" in code:
            values = self.tiles[state]
        elif "GetCommandTargets" in code:
            values = self.city
        else:
            values = self.brief
        if isinstance(values, Exception):
            raise values
        return ["unrelated output", *records({"turn": self.game["turn"], "player": 0, **values})]


class ObservationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.api = Fake(Path(tmp.name))

    def call(self, name, **args):
        result = observe.dispatch(name, args, self.api)
        json.dumps(result, allow_nan=False)
        return result

    def test_tool_contract_and_static_lua(self):
        self.assertEqual({t["name"] for t in observe.TOOLS}, {
            "get_turn_brief", "inspect_city", "inspect_tile", "watch_effect", "compare_state",
            "get_civilization_performance"})
        for script in (observe._BRIEF, observe._CITY_QUERY, observe._TILE_QUERY):
            code = observe._BASE + script
            self.assertNotRegex(code, r"---END---|RemoveAt|RequestAction|RequestOperation|\bSet[A-Z]")
            self.assertEqual(luacheck_min.check(Mock(read_text=Mock(return_value=code))), [])
        self.assertIn("IsResourceVisible(row.Hash)", observe._TILE_QUERY)
        self.assertLess(observe._TILE_QUERY.index("if visible~=true"), observe._TILE_QUERY.index("plot:GetOwner"))

    def test_input_validation_before_probing(self):
        for name, args in [("inspect_tile", {"x": "1;return", "y": 0}), ("inspect_city", {"city_id": True}),
                           ("watch_effect", {"x": 1}), ("watch_effect", {"scope": "city"}),
                           ("get_turn_brief", {"since": -1}), ("compare_state", {"before": "../state"}),
                           ("get_turn_brief", {"perspective": "omniscient"}), ("inspect_city", {"city_id": 1, "pid": 3})]:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                self.call(name, **args)
        self.assertFalse(self.api.calls)

    def test_stable_baseline_events_and_resolved_blockers(self):
        first = self.call("get_turn_brief")
        self.assertIsNone(first["changes"])
        self.assertEqual(len(first["risks"]), 2)
        self.assertEqual(first["victory_alerts"][0]["value"], 40)
        self.api.game["turn"] = 4
        clean = self.api.brief.copy()
        self.api.brief.update({"overview.gold": 5, "first_blocker": "PRODUCTION", "blocking.1": "PRODUCTION",
                               "notifications.7.message": "罗马 | 选生产", "notifications.7.blocker": "PRODUCTION"})
        current = self.call("get_turn_brief")
        self.assertEqual(current["blockers"], ["PRODUCTION"])
        self.api.brief = {**clean, "overview.gold": 9, "overview.score": 0}
        again = self.call("get_turn_brief")
        self.assertEqual(again["baseline_turn"], 3)
        self.assertEqual(again["events"][0]["message"], "罗马 | 选生产")
        self.assertEqual(again["blockers"], [])
        self.assertEqual(again["blockers_seen"], ["PRODUCTION"])
        changes = {d["path"]: d for d in again["changes"]}
        self.assertEqual(changes["overview.gold"]["delta"], 9)
        self.assertIsNone(changes["overview.score"]["delta"])
        self.assertNotIn("/api/test/ai-observation", self.api.calls)
        self.api.game["turn"] = 6
        history = self.call("get_turn_brief", since=3)
        self.assertEqual(history["baseline_turn"], 3)
        self.assertEqual(history["unsampled_turn_count"], 1)
        self.assertEqual(history["observations_since"][0]["events"], again["events"])
        self.assertEqual(again["active_event_ids"], [])
        self.assertEqual(self.call("get_turn_brief", since=5)["history_status"], "baseline_missing")

    def test_isolate_games_and_perspectives(self):
        self.call("get_turn_brief", perspective="developer", run=self.api.game["run"])
        self.api.game["turn"] += 1
        self.assertIsNone(self.call("get_turn_brief")["baseline_turn"])
        for field, value in (("mapSeed", 12), ("run", None), ("gameSeed", 13), ("boot", "b")):
            self.api.game[field] = value
            self.api.game["turn"] += 1
            self.assertIsNone(self.call("get_turn_brief")["baseline_turn"], field)
        self.api.game.update(gameSeed=None, mapSeed=None, boot=None)
        self.assertFalse(self.call("get_turn_brief")["persisted"])
        with self.assertRaises(ValueError):
            self.call("watch_effect")

    def test_cross_turn_discard_and_retry_once(self):
        self.api.frames = [{}, {"turn": 4}, {"turn": 4}]
        row = self.call("get_turn_brief")
        self.assertEqual(row["turn"], 4)
        self.assertIsNone(row["baseline_turn"])
        self.assertEqual(self.api.calls.count("InGame"), 2)
        self.api.frames = [{}, {"turn": 5}, {"turn": 6}]
        with self.assertRaises(ValueError):
            self.call("get_turn_brief")
        self.assertEqual(self.call("get_turn_brief")["baseline_turn"], 4)
        self.api.frames = [{}, {"run": "GC_OTHER"}]
        with self.assertRaises(ValueError):
            self.call("watch_effect")

    def test_missing_ui_turn_can_fall_back_but_mismatched_turn_cannot(self):
        self.api.brief["turn"] = None
        result = self.call("get_turn_brief")
        self.assertEqual(result["turn_check"], "session_only")
        self.assertEqual(result["turn"], 3)
        self.assertEqual(self.api.calls, ["session", "InGame", "session"])
        self.api.brief["turn"] = 4
        with self.assertRaises(ValueError):
            self.call("get_turn_brief")

    def test_rewind_does_not_merge_abandoned_future_events(self):
        self.api.game.update(turn=9)
        self.api.brief["notifications.3.message"] = "已撤回的旧时间线"
        self.call("get_turn_brief")
        self.api.game.update(turn=5)
        self.api.brief.pop("notifications.3.message")
        self.assertTrue(self.call("get_turn_brief")["rewind_detected"])
        self.api.game.update(turn=9)
        result = self.call("get_turn_brief")
        self.assertEqual(result["events"], [])
        self.assertEqual(result["baseline_turn"], 5)

    def test_unknown_blockers_are_not_all_clear(self):
        self.api.brief.update(blockers_available=False, notifications_available=False, first_blocker=None)
        result = self.call("get_turn_brief")
        self.assertIsNone(result["blockers"])
        self.assertIsNone(result["active_event_ids"])

    def test_unavailable_session_no_probe(self):
        self.api.game = {"phase": "OFFLINE"}
        with self.assertRaises(ValueError):
            self.call("get_turn_brief")
        self.assertEqual(self.api.calls, ["session"])

    def test_city_and_invalid_city(self):
        city = self.call("inspect_city", city_id=65536)["city"]
        self.assertEqual(city["yield_tooltips"]["food"], "+3 | 地形")
        self.assertIsNone(city["power"]["required"])
        with self.assertRaises(ValueError):
            self.call("inspect_city", city_id=0)

    def test_same_plot_two_contexts_and_unknown(self):
        tile = self.call("inspect_tile", x=2, y=0)["tile"]
        self.assertEqual(self.api.calls, ["session", "GameCore_Tuner", "InGame", "session"])
        self.assertEqual(tile["InGame_minus_GameCore"]["food"], 3)
        self.assertEqual(tile["InGame_minus_GameCore"]["gold"], 0)
        self.assertIsNone(tile["InGame_minus_GameCore"]["culture"])
        self.api.tiles["InGame"]["index"] = 3
        with self.assertRaises(ValueError):
            self.call("inspect_tile", x=2, y=0)

    def test_fog_and_partial_capture(self):
        self.api.tiles["InGame"]["visibility"] = "revealed"
        tile = self.call("inspect_tile", x=2, y=0)["tile"]
        for state in self.api.tiles:
            self.assertNotIn("yields", tile[state])
        self.api.tiles["GameCore_Tuner"] = RuntimeError("unavailable")
        self.api.tiles["InGame"]["visibility"] = "visible"
        tile = self.call("inspect_tile", x=2, y=0)["tile"]
        self.assertEqual(tile["InGame"]["yields"]["food"], 6)
        self.assertIsNone(tile["InGame_minus_GameCore"]["food"])
        self.assertIn("GameCore_Tuner", tile["errors"])

    def test_effect_implicit_resample_then_compare_offline(self):
        snap = self.call("watch_effect", label="基尔瓦", x=2, y=0, city_id=65536, condition="沿海")
        self.api.game["turn"] += 1
        self.api.tiles["InGame"]["yields.food"] = 3
        self.api.city["growth.Food"] = 5
        result = self.call("compare_state", before=snap["snapshot_id"])
        self.assertEqual(result["turn_delta"], 1)
        self.assertFalse(result["causality_verified"])
        changes = {d["path"]: d for d in result["changes"]}
        self.assertEqual(changes["tile.InGame.yields.food"]["delta"], -3)
        self.assertEqual(changes["city.growth.Food"]["delta"], 3)
        self.api = Fake(self.api.data)
        self.api.game = {"phase": "OFFLINE"}
        same = self.call("compare_state", before=snap["snapshot_id"], after=result["after"]["snapshot_id"])
        self.assertEqual(same, result)
        self.assertEqual(self.api.calls, [])

    def test_snapshots_must_match_game_and_target(self):
        a = self.call("watch_effect")["snapshot_id"]
        b = self.call("watch_effect", city_id=65536)["snapshot_id"]
        self.api.game["mapSeed"] += 1
        c = self.call("watch_effect")["snapshot_id"]
        for args in ({"before": a, "after": b}, {"before": a, "after": c}, {"before": a}):
            with self.assertRaises(ValueError):
                self.call("compare_state", **args)

    def test_tampered_snapshot_never_interpolated_into_lua(self):
        snapshot = self.call("watch_effect", x=2, y=0)
        snapshot["target"]["x"] = "1;return"
        db = sqlite3.connect(self.api.data / "observations.sqlite3")
        try:
            with db:
                db.execute("UPDATE watches SET data=?", (json.dumps(snapshot),))
        finally:
            db.close()
        self.api.calls.clear()
        with self.assertRaises(ValueError):
            self.call("compare_state", before=snapshot["snapshot_id"])
        self.assertFalse(self.api.calls)

    def test_lab_must_precede_omniscient_get(self):
        for cmd, args in (("get_civilization_performance", {}), ("get_turn_brief", {"perspective": "developer"})):
            with self.assertRaises(ValueError):
                self.call(cmd, **args)
            with self.assertRaises(ValueError):
                self.call(cmd, run="GC_WRONG", **args)
        self.assertNotIn("/api/test/ai-observation", self.api.calls)
        self.api.calls.clear()
        row = self.call("get_civilization_performance", run=self.api.game["run"])
        self.assertEqual(self.api.calls[0], "require_lab")
        self.assertEqual(self.api.calls.count("require_lab"), 2)
        self.assertEqual(row["players"]["0"]["production_per_pop"], 3.5)
        self.assertEqual(row["players"]["0"]["science_per_pop"], 0)
        self.assertIsNone(row["players"]["1"]["production"])
        self.assertIsNone(row["players"]["1"]["science_per_pop"])
        filtered = self.call("get_civilization_performance", run=self.api.game["run"], player_id=0)
        self.assertEqual(list(filtered["players"]), ["0"])


if __name__ == "__main__":
    unittest.main()
