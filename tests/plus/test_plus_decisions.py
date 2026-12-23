"""Offline contract tests for plus_decisions.get_pending_decisions.

No game, HTTP or Tuner is touched. The Dynamic class runs the real _BASE + _QUERY
under a local Lua 5.3 fixture (lupa, memory only).
"""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
from civ_mcp.plus import luacheck_min, plus_decisions
from civ_mcp.plus.plus_observe import _BASE
from lupa.lua53 import LuaRuntime

GAME = dict(phase="PLAYER_TURN", player=0, turn=55, boot="fixture-boot")


class Contract(unittest.TestCase):
    def test_tool_schema(self):
        self.assertEqual([t["name"] for t in plus_decisions.TOOLS], ["get_pending_decisions"])
        schema = plus_decisions.TOOLS[0]["inputSchema"]
        self.assertEqual(schema["type"], "object")
        self.assertEqual(schema["properties"], {})
        self.assertEqual(schema["required"], [])
        self.assertFalse(schema["additionalProperties"])
        self.assertIn("只读", plus_decisions.TOOLS[0]["description"])
        self.assertIn("unknown", plus_decisions.TOOLS[0]["description"])

    def test_invalid_inputs_never_touch_api(self):
        api = Mock()
        for name, args in [
            ("get_pending_decisions", {"x": 1}),
            ("get_pending_decisions", None),
            ("get_other", {}),
        ]:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                plus_decisions.dispatch(name, args, api)
        self.assertFalse(api.mock_calls)

    def test_static_lua_contract(self):
        code = _BASE + plus_decisions._QUERY
        self.assertEqual(luacheck_min.check(Mock(read_text=Mock(return_value=code))), [])
        for forbidden in ("RequestPlayerOperation", "RequestOperation", "RequestCommand",
                          "RequestAction", "FinishMoves", "RemoveAt", "SetGoldBalance",
                          "ChangeGoldBalance", "GetNextEscapingSpyID", "SET_ESCAPE_ROUTE",
                          "GetWinningTeam", "---END---", "/api/"):
            self.assertNotIn(forbidden, code)
        for token in ("GetAllEndTurnBlocking", "GetList(me)", "LookUpControl",
                      "GetNextExtractingArchaeologist", "GetArtifactByIndex",
                      "GetNumBeliefsEarned", "GetReligionTypeCreated", "GetReligions()",
                      "IsInSomePantheon", "IsInSomeReligion", "IsTooManyForReligion",
                      "BELIEF_CLASS_PANTHEON", "GetBuildQueue", "GetAt(i)",
                      "HeroesPopup", "CreateCorporationPopup", "SecretSocietyPopup",
                      "TreatWithTribePopup", "ReligionScreen", "PantheonChooser"):
            self.assertIn(token, plus_decisions._QUERY)

    def test_probe_turn_mismatch_is_discarded(self):
        api = Mock()
        api.session.return_value = GAME
        api.lua.return_value = [
            "OBS|turn|number|56", "OBS|player|number|0",
            "OBS|blockers.available|boolean|true",
        ]
        with self.assertRaises(ValueError):
            plus_decisions.dispatch("get_pending_decisions", {}, api)
        self.assertEqual(api.lua.call_count, 2)


_FIXTURE = r'''
state = {}

Game = {
    GetLocalPlayer = function() return 0 end,
    GetCurrentGameTurn = function() return 55 end,
    GetReligion = function() return state.grel end,
    GetArtifactByIndex = function(i) if state.artifact_index_error then error('artifact') end return state.artifact end,
}
GameInfo = { Yields = {} }

-- End-turn blockers.
EndTurnBlockingTypes = {
    NO_ENDTURN_BLOCKING = 0, ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS = 2,
    ENDTURN_BLOCKING_PRODUCTION = 5, ENDTURN_BLOCKING_BELIEF = 9,
    ENDTURN_BLOCKING_ARTIFACT = 12, ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE = 14,
}
state.first_blocker = 5
state.blockers = { 5, 2, 9 }

-- Notifications.
state.notice_ids = { 10, 11, 12 }
state.notices = {
    [10] = { dismissed = false, type = 'NOTIFICATION_CHOOSE_ARTIFACT_PLAYER',
             message = 'LOC_NOTIFICATION_CHOOSE_ARTIFACT_PLAYER_MESSAGE', turn = 54, blocker = 12 },
    [11] = { dismissed = true, type = 'NOTIFICATION_GENERIC', message = 'LOC_X', turn = 50, blocker = 0 },
    [12] = { dismissed = false, type = 'NOTIFICATION_CHOOSE_BELIEF',
             message = 'LOC_NOTIFICATION_CHOOSE_BELIEF_MESSAGE', turn = 55, blocker = 9 },
}
NotificationManager = {
    GetFirstEndTurnBlocking = function(me) if state.blocker_api_error then error('blockers') end return state.first_blocker end,
    GetAllEndTurnBlocking = function(me) if state.blocker_api_error then error('blockers') end return state.blockers end,
    GetList = function(me) if state.notice_api_error then error('notices') end return state.notice_ids end,
    Find = function(me, id)
        local row = state.notices[id]
        if not row then return nil end
        return {
            IsDismissed = function() return row.dismissed end,
            GetTypeName = function() return row.type end,
            GetMessage = function() return row.message end,
            GetAddedTurn = function() return row.turn end,
            GetEndTurnBlocking = function() return row.blocker end,
        }
    end,
}

-- Popup controls under /InGame.
state.controls = {
    ['/InGame/ChooseArtifact'] = { IsHidden = function() return false end, IsVisible = function() return true end },
    ['/InGame/EspionageEscape'] = { IsHidden = function() return true end, IsVisible = function() return false end },
    ['/InGame/PopupDialog'] = { IsHidden = function() return true end, IsVisible = function() return nil end },
    ['/InGame/HeroesPopup'] = { IsHidden = function() return false end, IsVisible = function() return true end },
    ['/InGame/SecretSocietyPopup'] = { IsHidden = function() return true end, IsVisible = function() return false end },
    ['/InGame/ReligionScreen'] = { IsHidden = function() return false end, IsVisible = function() return true end },
    ['/InGame/TreatWithTribePopup'] = { IsHidden = function() return true end, IsVisible = function() return false end },
}
ContextPtr = { LookUpControl = function(self, path) return state.controls[path] end }

-- Artifact.
state.artifact = { Type = 0, ActingPlayerID = 2, TargetPlayerID = 3, ActingPlayerEra = 1, TargetPlayerEra = 2 }
state.archaeologist = {
    GetID = function() return 555 end, GetX = function() return 3 end, GetY = function() return 4 end,
    GetArchaeology = function() return { GetArtifactIndex = function() return 9 end } end,
}
PlayerConfigurations = {
    [2] = { GetPlayerName = function() return 'LOC_ACTING' end },
    [3] = { GetPlayerName = function() return 'LOC_TARGET' end },
}

-- Religion.
state.earned, state.created, state.pantheon = 2, 61, 40
state.in_religion = { [41] = true }
state.too_many = {}
state.religion_api_error = false
state.religions = { { Founder = 0, Religion = 61, Beliefs = { 41 } } }
state.grel = {
    GetReligions = function() return state.religions end,
    IsInSomePantheon = function(self, idx) if state.religion_api_error then error('x') end return false end,
    IsInSomeReligion = function(self, idx) if state.religion_api_error then error('x') end return state.in_religion[idx] == true end,
    IsTooManyForReligion = function(self, idx, rel) if state.religion_api_error then error('x') end return state.too_many[idx] == true end,
}
state.preligion = {
    GetNumBeliefsEarned = function() return state.earned end,
    GetReligionTypeCreated = function() return state.created end,
    GetPantheon = function() return state.pantheon end,
}
local belief_rows = {
    { Index = 41, BeliefType = 'BELIEF_WORK_ETHIC', BeliefClassType = 'BELIEF_CLASS_FOLLOWER', Name = 'LOC_B1', Description = 'LOC_D1' },
    { Index = 42, BeliefType = 'BELIEF_TITHE', BeliefClassType = 'BELIEF_CLASS_FOUNDER', Name = 'LOC_B2', Description = 'LOC_D2' },
    { Index = 43, BeliefType = 'BELIEF_DANCE_OF_THE_AURORA', BeliefClassType = 'BELIEF_CLASS_PANTHEON', Name = 'LOC_B3', Description = 'LOC_D3' },
}
local beliefs = {}
for _, r in ipairs(belief_rows) do beliefs[r.Index] = r end
GameInfo.Beliefs = setmetatable(beliefs, { __call = function()
    local i = 0
    return function() i = i + 1; return belief_rows[i] end
end })
GameInfo.Religions = { [61] = { ReligionType = 'RELIGION_CUSTOM_1' } }
GameInfo.Units = { UNIT_WARRIOR = { UnitType = 'UNIT_WARRIOR' } }
GameInfo.Buildings = { BUILDING_MONUMENT = { BuildingType = 'BUILDING_MONUMENT' } }
GameInfo.Districts = {}
GameInfo.Projects = {}
Locale = { Lookup = function(v) return v end }

-- City queues.
state.queue_error = false
state.queue_size = 2
state.entries = { [0] = { UnitType = 'UNIT_WARRIOR' }, [1] = { BuildingType = 'BUILDING_MONUMENT' } }
state.queue = {
    GetSize = function() if state.queue_error then error('queue') end return state.queue_size end,
    GetAt = function(self, i) return state.entries[i] end,
}
state.city = {
    GetID = function() return 7 end, GetName = function() return 'LOC_CITY' end,
    GetBuildQueue = function() return state.queue end,
}
state.city_list = { state.city }
state.units = {
    GetNextExtractingArchaeologist = function() if state.arch_api_error then error('arch') end return state.archaeologist end,
}
state.cities = { Members = function() return ipairs(state.city_list) end }

Players = { [0] = {
    GetUnits = function() return state.units end,
    GetReligion = function() return state.preligion end,
    GetCities = function() return state.cities end,
} }
'''


@unittest.skipIf(LuaRuntime is None, "optional lupa.lua53 not installed")
class Dynamic(unittest.TestCase):
    def setUp(self):
        self.vm = LuaRuntime()
        self.vm.execute(_FIXTURE)
        self.api = Mock()
        self.api.session.return_value = GAME
        self.api.lua.side_effect = self.lua

    def lua(self, code, state="InGame"):
        self.assertEqual(state, "InGame")
        lines = []
        self.vm.globals().print = lines.append
        self.vm.execute(code)
        return lines

    def call(self):
        result = plus_decisions.dispatch("get_pending_decisions", {}, self.api)
        json.dumps(result, allow_nan=False)
        return result

    def test_full_pending_panel(self):
        r = self.call()
        self.assertEqual(r["source"], "InGame")
        self.assertEqual(r["turn"], 55)
        self.assertEqual(r["blockers"], {
            "available": True, "first": "ENDTURN_BLOCKING_PRODUCTION",
            "all": ["ENDTURN_BLOCKING_BELIEF", "ENDTURN_BLOCKING_PRODUCTION",
                    "ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS"], "count": 3})
        self.assertTrue(r["notifications"]["available"])
        self.assertTrue(r["notifications"]["complete"])
        self.assertEqual([n["id"] for n in r["notifications"]["active"]], [10, 12])
        first = r["notifications"]["active"][0]
        self.assertEqual(first["type"], "NOTIFICATION_CHOOSE_ARTIFACT_PLAYER")
        self.assertEqual(first["message"], "LOC_NOTIFICATION_CHOOSE_ARTIFACT_PLAYER_MESSAGE")
        self.assertEqual(first["turn"], 54)
        self.assertEqual(first["blocker"], "ENDTURN_BLOCKING_ARTIFACT")
        self.assertEqual(r["notifications"]["active"][1]["blocker"], "ENDTURN_BLOCKING_BELIEF")
        self.assertEqual(r["popups"]["open"], ["ChooseArtifact", "HeroesPopup", "ReligionScreen"])
        self.assertEqual(r["popups"]["present"], ["ChooseArtifact", "EspionageEscape", "HeroesPopup",
                                                  "PopupDialog", "ReligionScreen", "SecretSocietyPopup",
                                                  "TreatWithTribePopup"])
        self.assertTrue(r["popups"]["available"])
        a = r["artifact"]
        self.assertEqual((a["api_ok"], a["pending"], a["type"]), (True, True, 0))
        self.assertEqual((a["acting_player"], a["target_player"]), (2, 3))
        self.assertEqual((a["acting_name"], a["target_name"]), ("LOC_ACTING", "LOC_TARGET"))
        self.assertEqual((a["acting_era"], a["target_era"]), (1, 2))
        self.assertTrue(a["choice"])
        self.assertEqual(a["options"], [{"role": "acting", "player_id": 2}, {"role": "target", "player_id": 3}])
        rel = r["religion"]
        self.assertTrue(rel["available"])
        self.assertEqual((rel["beliefs_earned"], rel["beliefs_equipped"], rel["religion_created"]), (2, 1, 61))
        self.assertTrue(rel["additional_belief_due"])
        self.assertEqual(rel["existing"], ["BELIEF_WORK_ETHIC"])
        self.assertTrue(rel["offered_available"])
        self.assertEqual([b["belief"] for b in rel["offered"]], ["BELIEF_TITHE"])
        self.assertEqual(rel["offered"][0]["class"], "BELIEF_CLASS_FOUNDER")
        self.assertEqual(rel["offered"][0]["name"], "LOC_B2")
        self.assertEqual(len(r["cities"]), 1)
        c = r["cities"][0]
        self.assertEqual((c["city_id"], c["name"], c["queue_available"], c["queue_size"]), (7, "LOC_CITY", True, 2))
        self.assertEqual(c["queue"], [
            {"index": 0, "kind": "unit", "item": "UNIT_WARRIOR"},
            {"index": 1, "kind": "building", "item": "BUILDING_MONUMENT"}])
        self.assertEqual(r["unknown"], [])
        self.assertEqual(r["writes"]["artifact"], "choose_artifact")
        self.assertEqual(r["writes"]["belief"], "add_belief")
        self.assertNotIn("set_escape_route", r["writes"])
        self.assertEqual(self.vm.eval("state.first_blocker"), 5)

    def test_artifact_no_choice_types_offer_only_acting(self):
        for art_type in (1, 2, 5):
            self.vm.execute("state.artifact.Type = %d" % art_type)
            a = self.call()["artifact"]
            self.assertIs(a["choice"], False)
            self.assertEqual(a["options"], [{"role": "acting", "player_id": 2}])
            self.assertEqual(a["option_count"], 1)

    def test_artifact_choice_types_offer_both(self):
        for art_type in (0, 3, 4):
            self.vm.execute("state.artifact.Type = %d" % art_type)
            a = self.call()["artifact"]
            self.assertIs(a["choice"], True)
            self.assertEqual([o["player_id"] for o in a["options"]], [2, 3])

    def test_artifact_missing_or_unreadable_is_explicit_unknown(self):
        self.vm.execute("state.archaeologist = nil")
        r = self.call()
        self.assertEqual((r["artifact"]["api_ok"], r["artifact"]["pending"]), (True, False))
        self.assertEqual(r["artifact"]["options"], [])
        self.assertEqual(r["unknown"], [])
        self.assertIsNone(r["writes"]["artifact"])

        self.vm.execute("state.arch_api_error = true")
        r = self.call()
        self.assertEqual((r["artifact"]["api_ok"], r["artifact"]["pending"]), (False, None))
        self.assertIn("artifact", r["unknown"])

        self.vm.execute("state.arch_api_error = false; state.artifact = nil;"
                        " state.archaeologist = { GetID = function() return 555 end,"
                        " GetArchaeology = function() return { GetArtifactIndex = function() return 9 end } end }")
        r = self.call()
        self.assertEqual((r["artifact"]["pending"], r["artifact"]["object_ok"]), (True, False))
        self.assertIn("artifact_object", r["unknown"])

    def test_artifact_index_failure_is_explicit_unknown(self):
        self.vm.execute("state.archaeologist = { GetID = function() return 555 end,"
                        " GetArchaeology = function() error('idx') end }")
        r = self.call()
        self.assertEqual((r["artifact"]["pending"], r["artifact"]["index_ok"]), (True, False))
        self.assertIn("artifact_object", r["unknown"])

    def test_religion_not_founded_has_nothing_due(self):
        self.vm.execute("state.created = -1; state.religions = {}")
        r = self.call()
        rel = r["religion"]
        self.assertIs(rel["additional_belief_due"], False)
        self.assertEqual(rel["offered"], [])
        self.assertEqual(r["unknown"], [])
        self.assertIsNone(r["writes"]["belief"])

    def test_religion_beliefs_complete_has_nothing_due(self):
        self.vm.execute("state.earned = 1")
        rel = self.call()["religion"]
        self.assertIs(rel["additional_belief_due"], False)
        self.assertEqual(rel["offered"], [])

    def test_religion_offer_filter_errors_are_unknown(self):
        self.vm.execute("state.religion_api_error = true")
        r = self.call()
        rel = r["religion"]
        self.assertIs(rel["additional_belief_due"], True)
        self.assertIs(rel["offered_available"], False)
        self.assertEqual(rel["offered"], [])
        self.assertGreater(rel["offered_unknown"], 0)
        self.assertIn("religion_offered", r["unknown"])

    def test_religion_missing_api_is_unknown(self):
        self.vm.execute("state.preligion.GetNumBeliefsEarned = function() error('x') end")
        r = self.call()
        self.assertIsNone(r["religion"]["beliefs_earned"])
        self.assertIn("religion_belief_state", r["unknown"])

    def test_notification_find_failure_marks_incomplete(self):
        self.vm.execute("state.notices[12] = nil")
        r = self.call()
        self.assertTrue(r["notifications"]["available"])
        self.assertFalse(r["notifications"]["complete"])
        self.assertEqual([n["id"] for n in r["notifications"]["active"]], [10])
        self.assertIn("notifications", r["unknown"])

    def test_blocker_api_failure_is_unknown(self):
        self.vm.execute("state.blocker_api_error = true")
        r = self.call()
        self.assertEqual(r["blockers"], {"available": False, "first": None, "all": [], "count": None})
        self.assertIn("blockers", r["unknown"])

    def test_popup_api_missing_is_unknown(self):
        self.vm.execute("ContextPtr = nil")
        r = self.call()
        self.assertFalse(r["popups"]["available"])
        self.assertEqual(r["popups"]["open"], [])
        self.assertIn("popups", r["unknown"])

    def test_city_queue_failure_is_unknown(self):
        self.vm.execute("state.queue_error = true")
        r = self.call()
        self.assertIsNone(r["cities"][0]["queue_size"])
        self.assertEqual(r["cities"][0]["queue"], [])
        self.assertIn("city_queue:7", r["unknown"])

    def test_empty_queue_is_known(self):
        self.vm.execute("state.queue_size = 0")
        r = self.call()
        self.assertEqual(r["cities"][0]["queue_size"], 0)
        self.assertEqual(r["cities"][0]["queue"], [])
        self.assertEqual(r["unknown"], [])
