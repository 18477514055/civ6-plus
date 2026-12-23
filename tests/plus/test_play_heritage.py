"""Offline tests for plus_heritage (heritage, culture victory, theming).

Uses small lupa.lua53 fixtures only; no game, HTTP or FireTuner is touched.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
from civ_mcp.plus import luacheck_min, plus_heritage, plus_lenses, plus_observe

SESSION = dict(
    phase="PLAYER_TURN", player=0, turn=42, boot="012345678901234567890123",
    run=None, gameSeed=111, mapSeed=222, leader="LEADER_CUSTOM_A",
    ruleset="RULESET_EXPANSION_2",
)


def _exec_lua(lua, code):
    """Execute one _BASE+query chunk against the fixture and return OBS lines."""
    lua.execute("lines = {}")
    lua.execute("function __heritage_run()\n" + code + "\nend")
    lua.globals().__heritage_run()
    lines = lua.globals().lines
    return [str(lines[i]) for i in range(1, len(lines) + 1)]


class LupaAPI:
    """Resident-shaped API backed by a lupa fixture instead of a game."""

    def __init__(self, lua):
        self.runtime = lua
        self.calls = 0

    def session(self):
        return dict(SESSION)

    def lua(self, code, state="InGame"):
        assert state == "InGame"
        self.calls += 1
        return _exec_lua(self.runtime, code)


# ---------------------------------------------------------------------------
# Tool schemas / validation / read-only static checks
# ---------------------------------------------------------------------------

def test_tool_schemas_and_invalid_inputs_never_touch_api():
    assert [t["name"] for t in plus_heritage.TOOLS] == [
        "get_civ_heritage", "get_culture_victory", "get_theming_helper",
    ]
    for tool in plus_heritage.TOOLS:
        assert tool["inputSchema"] == {
            "type": "object", "properties": {}, "required": [],
            "additionalProperties": False,
        }
    desc = {t["name"]: t["description"] for t in plus_heritage.TOOLS}
    for word in ("只读", "本地", "LeaderTraits", "CivilizationTraits", "TraitType",
                 "InheritFrom", "自定义文明", "截断"):
        assert word in desc["get_civ_heritage"]
    for word in ("只读", "GetTourismToolTip", "GetStaycationers", "GetTouristsTo",
                 "GetTurnsUntilVictory", "已相遇", "未遇对手不"):
        assert word in desc["get_culture_victory"]
    for word in ("只读", "get_great_works", "Building_GreatWorks", "EraType",
                 "GetCreatorNameFromIndex", "GetGreatWorkPlayer", "未知", "不移动"):
        assert word in desc["get_theming_helper"]

    api = Mock()
    for name, args in [
        ("get_civ_heritage", {"x": 1}), ("get_culture_victory", {"x": 1}),
        ("get_theming_helper", {"x": 1}), ("get_culture_victory", None),
        ("get_unknown", {}), ("get_civ_heritage", []),
    ]:
        with pytest.raises(ValueError):
            plus_heritage.dispatch(name, args, api)
    assert not api.mock_calls


def test_static_lua_is_balanced_and_read_only():
    sample_targets = [{"city_id": 2, "building": "BUILDING_MUSEUM_ART",
                       "slots": [{"pos": 0, "expected": 101}, {"pos": 2, "expected": -1}]}]
    queries = [
        plus_heritage._heritage_query(), plus_heritage._culture_query(),
        plus_heritage._theme_query(sample_targets),
        plus_observe._BASE + plus_heritage._heritage_query(),
        plus_observe._BASE + plus_heritage._culture_query(),
        plus_observe._BASE + plus_heritage._theme_query(sample_targets),
    ]
    for code in queries:
        assert luacheck_min.check(Mock(read_text=Mock(return_value=code))) == []
    forbidden = (
        "RequestPlayerOperation", "RequestOperation", "RequestAction", "ACTION_",
        "RemoveAt", "SetValue", "GameCore_Tuner", "ChangeGold", "SetProduction",
        "Queue", "---END---", "/api/", "Game.PlaySound",
    )
    for query in (plus_heritage._heritage_query(), plus_heritage._culture_query(),
                  plus_heritage._theme_query(sample_targets)):
        assert not any(word in query for word in forbidden)

    heritage = plus_heritage._heritage_query()
    for token in ("GetLeaderTypeName", "GetCivilizationTypeName", "GameInfo.LeaderTraits()",
                  "GameInfo.CivilizationTraits()", "GameInfo.Traits", "InheritFrom",
                  "GameInfo.Units()", "GameInfo.Buildings()", "GameInfo.Districts()",
                  "GameInfo.Improvements()", "row.TraitType", "InternalOnly"):
        assert token in heritage
    culture = plus_heritage._culture_query()
    for token in ("GetTourism()", "GetTourismToolTip()", "GetStaycationers()",
                  "GetTouristsTo()", "GetTurnsUntilVictory()", "HasMet(i)",
                  "GetTouristsFrom(i)", "IsAlive()", "IsMajor()", "PlayerConfigurations[i]"):
        assert token in culture
    theme = plus_heritage._theme_query(sample_targets)
    for token in ("GameInfo.Building_GreatWorks()", "ThemingUniquePerson",
                  "ThemingSameObjectType", "ThemingUniqueCivs", "ThemingSameEras",
                  "ThemingYieldMultiplier", "ThemingTourismMultiplier", "row.Hash",
                  "IsAutoThemedEligible", "GetAutoThemedBuilding", "IsBuildingThemedCorrectly",
                  "GetGreatWorkInSlot", "GetGreatWorkTypeFromIndex", "GetGreatWorkDataFromIndex",
                  "GetCreatorNameFromIndex", "GetGreatWorkPlayer", "owner_visible", "EraType",
                  "LOC_BUILDING_THEMINGBONUS_FULL_MUSEUM", "HasMet(owner)"):
        assert token in theme


def test_probe_turn_mismatch_is_discarded():
    for name in ("get_civ_heritage", "get_culture_victory"):
        api = Mock()
        api.session.return_value = dict(SESSION)
        api.lua.return_value = ["OBS|turn|number|43", "OBS|player|number|0"]
        with pytest.raises(ValueError):
            plus_heritage.dispatch(name, {}, api)
        assert api.lua.call_count == 2
        assert api.lua.call_args.kwargs == {"state": "InGame"}


# ---------------------------------------------------------------------------
# get_civ_heritage fixture (custom civilization + inherited leader traits)
# ---------------------------------------------------------------------------

_HERITAGE_FIXTURE = r'''
lines = {}
print = function(s) lines[#lines + 1] = s end
function __iter(rows)
    local i = 0
    return function() i = i + 1; return rows[i] end
end
local loc = {
    LOC_LEADER_CUSTOM_A_NAME = 'Custom Leader',
    LOC_LEADER_BASE_B_NAME = 'Base Leader',
    LOC_CIV_CUSTOM_NAME = 'Custom Civilization',
    LOC_CIV_CUSTOM_ADJ = 'Custom Adj',
    LOC_TRAIT_BASE = 'Inherited Base Ability',
    LOC_TRAIT_CUSTOM_LEADER = 'Custom Leader Ability',
    LOC_TRAIT_CUSTOM_CIV = 'Custom Civilization Ability',
    LOC_TRAIT_HIDDEN = 'Hidden Trait',
    LOC_UNIT_CIV_UNIQUE = 'Custom Unique Unit',
    LOC_UNIT_LEADER_UNIQUE = 'Leader Unique Unit',
    LOC_UNIT_OTHER = 'Other Unit',
    LOC_BUILDING_CIV_UNIQUE = 'Custom Unique Building',
    LOC_DISTRICT_CIV_UNIQUE = 'Custom Unique District',
    LOC_IMPROVEMENT_CIV_UNIQUE = 'Custom Unique Improvement',
}
Locale = { Lookup = function(v) if v == nil then return nil end return loc[v] or v end }
local function collection(rows, key)
    local map = {}
    for _, r in ipairs(rows) do map[r[key]] = r end
    return setmetatable(map, { __call = function() return __iter(rows) end })
end
Game = {
    GetLocalPlayer = function() return 0 end,
    GetCurrentGameTurn = function() return 42 end,
}
Players = { [0] = {} }
PlayerConfigurations = {
    [0] = {
        GetLeaderTypeName = function() return 'LEADER_CUSTOM_A' end,
        GetCivilizationTypeName = function() return 'CIVILIZATION_CUSTOM' end,
    },
}
GameInfo = {
    Leaders = collection({
        { LeaderType = 'LEADER_CUSTOM_A', Name = 'LOC_LEADER_CUSTOM_A_NAME', InheritFrom = 'LEADER_BASE_B' },
        { LeaderType = 'LEADER_BASE_B', Name = 'LOC_LEADER_BASE_B_NAME' },
        { LeaderType = 'LEADER_OTHER', Name = 'LOC_LEADER_OTHER_NAME' },
    }, 'LeaderType'),
    Civilizations = collection({
        { CivilizationType = 'CIVILIZATION_CUSTOM', Name = 'LOC_CIV_CUSTOM_NAME', Adjective = 'LOC_CIV_CUSTOM_ADJ' },
        { CivilizationType = 'CIVILIZATION_OTHER', Name = 'LOC_CIV_OTHER_NAME', Adjective = 'LOC_CIV_OTHER_ADJ' },
    }, 'CivilizationType'),
    Traits = collection({
        { TraitType = 'TRAIT_LEADER_BASE_ABILITY', Name = 'LOC_TRAIT_BASE', Description = 'LOC_TRAIT_BASE_DESC', InternalOnly = false },
        { TraitType = 'TRAIT_LEADER_CUSTOM_ABILITY', Name = 'LOC_TRAIT_CUSTOM_LEADER', Description = 'LOC_TRAIT_CUSTOM_LEADER_DESC', InternalOnly = false },
        { TraitType = 'TRAIT_CIV_CUSTOM_ABILITY', Name = 'LOC_TRAIT_CUSTOM_CIV', Description = 'LOC_TRAIT_CUSTOM_CIV_DESC', InternalOnly = false },
        { TraitType = 'TRAIT_CIV_HIDDEN', Name = 'LOC_TRAIT_HIDDEN', Description = 'LOC_TRAIT_HIDDEN_DESC', InternalOnly = true },
        { TraitType = 'TRAIT_LEADER_UNIQUE_UNIT', Name = 'LOC_TRAIT_LEADER_UNIT', Description = 'LOC_TRAIT_LEADER_UNIT_DESC', InternalOnly = false },
        { TraitType = 'TRAIT_CIV_UNIQUE_UNIT', Name = 'LOC_TRAIT_CIV_UNIT', Description = 'LOC_TRAIT_CIV_UNIT_DESC', InternalOnly = false },
        { TraitType = 'TRAIT_CIV_UNIQUE_BUILDING', Name = 'LOC_TRAIT_CIV_BUILDING', Description = 'LOC_TRAIT_CIV_BUILDING_DESC', InternalOnly = false },
        { TraitType = 'TRAIT_CIV_UNIQUE_DISTRICT', Name = 'LOC_TRAIT_CIV_DISTRICT', Description = 'LOC_TRAIT_CIV_DISTRICT_DESC', InternalOnly = false },
        { TraitType = 'TRAIT_CIV_UNIQUE_IMPROVEMENT', Name = 'LOC_TRAIT_CIV_IMPROVEMENT', Description = 'LOC_TRAIT_CIV_IMPROVEMENT_DESC', InternalOnly = false },
        { TraitType = 'TRAIT_OTHER_LEADER_ABILITY', Name = 'LOC_TRAIT_OTHER_LEADER', Description = 'LOC_TRAIT_OTHER_LEADER_DESC', InternalOnly = false },
        { TraitType = 'TRAIT_OTHER_CIV_UNIT', Name = 'LOC_TRAIT_OTHER_CIV', Description = 'LOC_TRAIT_OTHER_CIV_DESC', InternalOnly = false },
    }, 'TraitType'),
    LeaderTraits = collection({
        { LeaderType = 'LEADER_BASE_B', TraitType = 'TRAIT_LEADER_BASE_ABILITY' },
        { LeaderType = 'LEADER_BASE_B', TraitType = 'TRAIT_LEADER_UNIQUE_UNIT' },
        { LeaderType = 'LEADER_CUSTOM_A', TraitType = 'TRAIT_LEADER_CUSTOM_ABILITY' },
        { LeaderType = 'LEADER_OTHER', TraitType = 'TRAIT_OTHER_LEADER_ABILITY' },
    }, 'TraitType'),
    CivilizationTraits = collection({
        { CivilizationType = 'CIVILIZATION_CUSTOM', TraitType = 'TRAIT_CIV_CUSTOM_ABILITY' },
        { CivilizationType = 'CIVILIZATION_CUSTOM', TraitType = 'TRAIT_CIV_UNIQUE_UNIT' },
        { CivilizationType = 'CIVILIZATION_CUSTOM', TraitType = 'TRAIT_CIV_UNIQUE_BUILDING' },
        { CivilizationType = 'CIVILIZATION_CUSTOM', TraitType = 'TRAIT_CIV_UNIQUE_DISTRICT' },
        { CivilizationType = 'CIVILIZATION_CUSTOM', TraitType = 'TRAIT_CIV_UNIQUE_IMPROVEMENT' },
        { CivilizationType = 'CIVILIZATION_CUSTOM', TraitType = 'TRAIT_CIV_HIDDEN' },
        { CivilizationType = 'CIVILIZATION_OTHER', TraitType = 'TRAIT_OTHER_CIV_UNIT' },
    }, 'TraitType'),
    Units = collection({
        { UnitType = 'UNIT_CIV_UNIQUE', Name = 'LOC_UNIT_CIV_UNIQUE', Description = 'LOC_UNIT_CIV_UNIQUE_DESC', TraitType = 'TRAIT_CIV_UNIQUE_UNIT' },
        { UnitType = 'UNIT_LEADER_UNIQUE', Name = 'LOC_UNIT_LEADER_UNIQUE', Description = 'LOC_UNIT_LEADER_UNIQUE_DESC', TraitType = 'TRAIT_LEADER_UNIQUE_UNIT' },
        { UnitType = 'UNIT_OTHER', Name = 'LOC_UNIT_OTHER', Description = 'LOC_UNIT_OTHER_DESC', TraitType = 'TRAIT_OTHER_CIV_UNIT' },
        { UnitType = 'UNIT_BASE', Name = 'LOC_UNIT_BASE', Description = 'LOC_UNIT_BASE_DESC' },
    }, 'UnitType'),
    Buildings = collection({
        { BuildingType = 'BUILDING_CIV_UNIQUE', Name = 'LOC_BUILDING_CIV_UNIQUE', Description = 'LOC_BUILDING_CIV_UNIQUE_DESC', TraitType = 'TRAIT_CIV_UNIQUE_BUILDING' },
    }, 'BuildingType'),
    Districts = collection({
        { DistrictType = 'DISTRICT_CIV_UNIQUE', Name = 'LOC_DISTRICT_CIV_UNIQUE', Description = 'LOC_DISTRICT_CIV_UNIQUE_DESC', TraitType = 'TRAIT_CIV_UNIQUE_DISTRICT' },
    }, 'DistrictType'),
    Improvements = collection({
        { ImprovementType = 'IMPROVEMENT_CIV_UNIQUE', Name = 'LOC_IMPROVEMENT_CIV_UNIQUE', Description = 'LOC_IMPROVEMENT_CIV_UNIQUE_DESC', TraitType = 'TRAIT_CIV_UNIQUE_IMPROVEMENT' },
    }, 'ImprovementType'),
}
'''


def _new_lua():
    return pytest.importorskip("lupa.lua53").LuaRuntime()


def _heritage_result(lua, max_items=None):
    query = plus_heritage._heritage_query() if max_items is None else plus_heritage._heritage_query(max_items)
    lines = _exec_lua(lua, plus_observe._BASE + query)
    return plus_observe._parse(lines)


def test_heritage_follows_live_gameinfo_and_trait_relationships():
    lua = _new_lua()
    lua.execute(_HERITAGE_FIXTURE)
    row = _heritage_result(lua)
    result = plus_heritage._format_heritage(row, 0)
    json.dumps(result, allow_nan=False)

    assert result["leader"] == {
        "type": "LEADER_CUSTOM_A", "name": "Custom Leader",
        "leader_chain": ["LEADER_CUSTOM_A", "LEADER_BASE_B"],
    }
    assert result["civilization"] == {
        "type": "CIVILIZATION_CUSTOM", "name": "Custom Civilization",
        "adjective": "Custom Adj",
    }
    traits = {t["type"]: t for t in result["traits"]}
    assert set(traits) == {
        "TRAIT_LEADER_BASE_ABILITY", "TRAIT_LEADER_CUSTOM_ABILITY",
        "TRAIT_LEADER_UNIQUE_UNIT", "TRAIT_CIV_CUSTOM_ABILITY",
        "TRAIT_CIV_UNIQUE_UNIT", "TRAIT_CIV_UNIQUE_BUILDING",
        "TRAIT_CIV_UNIQUE_DISTRICT", "TRAIT_CIV_UNIQUE_IMPROVEMENT",
        "TRAIT_CIV_HIDDEN",
    }
    assert "TRAIT_OTHER_LEADER_ABILITY" not in traits
    assert "TRAIT_OTHER_CIV_UNIT" not in traits
    # Inherited leader trait is included and marked leader-sourced.
    assert traits["TRAIT_LEADER_BASE_ABILITY"]["from_leader"] is True
    assert traits["TRAIT_LEADER_BASE_ABILITY"]["from_civilization"] is False
    assert traits["TRAIT_LEADER_BASE_ABILITY"]["name"] == "Inherited Base Ability"
    assert traits["TRAIT_CIV_UNIQUE_BUILDING"]["infrastructure_trait"] is True
    assert traits["TRAIT_CIV_HIDDEN"]["internal_only"] is True
    assert traits["TRAIT_CIV_CUSTOM_ABILITY"]["infrastructure_trait"] is False

    assert [a["type"] for a in result["abilities"]] == [
        "TRAIT_CIV_CUSTOM_ABILITY", "TRAIT_LEADER_BASE_ABILITY",
        "TRAIT_LEADER_CUSTOM_ABILITY",
    ]
    assert [u["type"] for u in result["unique_units"]] == [
        "UNIT_CIV_UNIQUE", "UNIT_LEADER_UNIQUE",
    ]
    units = {u["type"]: u for u in result["unique_units"]}
    assert units["UNIT_CIV_UNIQUE"]["from_civilization"] is True
    assert units["UNIT_CIV_UNIQUE"]["from_leader"] is False
    assert units["UNIT_CIV_UNIQUE"]["name"] == "Custom Unique Unit"
    assert units["UNIT_LEADER_UNIQUE"]["from_leader"] is True
    assert units["UNIT_LEADER_UNIQUE"]["from_civilization"] is False
    assert [b["type"] for b in result["unique_buildings"]] == ["BUILDING_CIV_UNIQUE"]
    assert [d["type"] for d in result["unique_districts"]] == ["DISTRICT_CIV_UNIQUE"]
    assert [i["type"] for i in result["unique_improvements"]] == ["IMPROVEMENT_CIV_UNIQUE"]
    assert result["counts"] == {
        "leader_chain": 2, "traits": 9, "abilities": 3,
        "unique_units": 2, "unique_buildings": 1,
        "unique_districts": 1, "unique_improvements": 1,
    }
    assert result["truncated"] == []


def test_heritage_limits_and_dispatch_capture_metadata():
    lua = _new_lua()
    lua.execute(_HERITAGE_FIXTURE)
    row = _heritage_result(lua, max_items=1)
    limited = plus_heritage._format_heritage(row, 0)
    assert len(limited["traits"]) == 1
    assert limited["counts"]["traits"] == 9
    assert "traits" in limited["truncated"] and "abilities" in limited["truncated"]
    assert len(limited["unique_units"]) == 1
    assert limited["counts"]["unique_units"] == 2
    assert "unique_units" in limited["truncated"]
    json.dumps(limited, allow_nan=False)

    # Full-size dispatch through _capture/_probe.
    row = _heritage_result(lua)
    lines = _exec_lua(lua, plus_observe._BASE + plus_heritage._heritage_query())
    api = LupaAPI(lua)
    api.lua = Mock(return_value=lines)
    api.session = Mock(return_value=dict(SESSION))
    result = plus_heritage.dispatch("get_civ_heritage", {}, api)
    assert result["turn"] == 42 and result["phase"] == "PLAYER_TURN"
    assert result["game"]["player"] == 0 and result["game"]["boot"] == SESSION["boot"]
    assert result["player"] == 0 and result["source"] == "InGame"
    assert result["leader"]["type"] == "LEADER_CUSTOM_A"
    assert result["turn_check"] == "session_and_probe"
    json.dumps(result, allow_nan=False)


# ---------------------------------------------------------------------------
# get_culture_victory fixture (tourists, sources, met-only rivals)
# ---------------------------------------------------------------------------

_CULTURE_FIXTURE = r'''
lines = {}
print = function(s) lines[#lines + 1] = s end
state = {
    stats_ok = true, culture_ok = true, diplo_ok = true,
    rate = 42.5, stay = 7, visit = 5, turns = 12,
    tip = '[ICON_TourismLarge] From Great Works +3[NEWLINE][ICON_TourismLarge] From Wonders +2\nNational Parks +1',
    met = { [2] = true, [3] = false, [4] = true, [5] = true },
    alive = { [2] = true, [3] = true, [4] = false, [5] = true },
    major = { [2] = true, [3] = true, [4] = true, [5] = false },
    from = { [2] = 3 }, from_calls = {}, met_calls = {},
}
for i = 10, 30 do
    state.met[i] = true; state.alive[i] = true; state.major[i] = true; state.from[i] = i
end
local function loc_now(v) return v end
local loc = { LOC_CIV_B = 'Met Civilization B', LOC_LEADER_B = 'Met Leader B' }
Locale = { Lookup = function(v) if v == nil then return nil end return loc[v] or v end }
local function mkplayer(pid, alive, major)
    return {
        IsAlive = function() return state.alive[pid] == true end,
        IsMajor = function() return state.major[pid] == true end,
    }
end
Players = {
    [0] = {}, [2] = mkplayer(2, true, true), [3] = mkplayer(3, true, true),
    [4] = mkplayer(4, false, true), [5] = mkplayer(5, true, false),
}
for i = 10, 30 do Players[i] = mkplayer(i, true, true) end
local stats = {
    GetTourism = function() return state.rate end,
    GetTourismToolTip = function() return state.tip end,
}
local culture = {
    GetStaycationers = function() return state.stay end,
    GetTouristsTo = function() return state.visit end,
    GetTurnsUntilVictory = function() return state.turns end,
    GetTouristsFrom = function(_, pid)
        state.from_calls[pid] = (state.from_calls[pid] or 0) + 1
        return state.from[pid]
    end,
}
local diplo = {
    HasMet = function(_, pid)
        state.met_calls[pid] = (state.met_calls[pid] or 0) + 1
        return state.met[pid] == true
    end,
}
local local_player = mkplayer(0, true, true)
function local_player:GetStats() if state.stats_ok then return stats end end
function local_player:GetCulture() if state.culture_ok then return culture end end
function local_player:GetDiplomacy() if state.diplo_ok then return diplo end end
Players[0] = local_player
Game = {
    GetLocalPlayer = function() return 0 end,
    GetCurrentGameTurn = function() return 42 end,
}
local cfg_b = {
    GetCivilizationShortDescription = function() return 'LOC_CIV_B' end,
    GetLeaderName = function() return 'LOC_LEADER_B' end,
}
PlayerConfigurations = { [2] = cfg_b }
for i = 10, 30 do PlayerConfigurations[i] = cfg_b end
'''


def test_culture_victory_player_perspective_and_met_filter():
    lua = _new_lua()
    lua.execute(_CULTURE_FIXTURE)
    lines = _exec_lua(lua, plus_observe._BASE + plus_heritage._culture_query(max_rivals=50))
    row = plus_observe._parse(lines)
    result = plus_heritage._format_culture(row, 0)
    json.dumps(result, allow_nan=False)

    assert result["available"] == {
        "stats": True, "culture": True, "diplomacy": True, "tourism_tooltip": True,
    }
    assert result["tourism_rate"] == 42.5
    assert result["domestic_tourists"] == 7
    assert result["visiting_tourists"] == 5
    assert result["turns_until_victory"] == 12
    assert result["tourism_sources"] == [
        "From Great Works +3", "From Wonders +2", "National Parks +1",
    ]
    assert result["tourism_sources_total"] == 3
    assert result["tourism_sources_truncated"] is False
    assert result["tourism_tooltip"] == (
        "[ICON_TourismLarge] From Great Works +3[NEWLINE]"
        "[ICON_TourismLarge] From Wonders +2[NEWLINE]National Parks +1"
    )
    assert result["tourism_tooltip_truncated"] is False

    rivals = result["rivals"]
    ids = [r["player_id"] for r in rivals]
    assert ids == [2] + list(range(10, 31))
    assert 3 not in ids   # unmet
    assert 4 not in ids   # dead
    assert 5 not in ids   # minor
    assert rivals[0] == {
        "player_id": 2, "civ_name": "Met Civilization B",
        "leader_name": "Met Leader B", "tourists_from_them": 3,
    }
    assert result["rivals_total"] == 22
    assert result["rivals_truncated"] is False
    calls = lua.globals().state.from_calls
    assert calls[2] == 1
    assert calls[3] is None and calls[4] is None and calls[5] is None
    assert 3 not in dict(calls.items())

    # Default query applies the player-facing cap.
    lines = _exec_lua(lua, plus_observe._BASE + plus_heritage._culture_query())
    result = plus_heritage._format_culture(plus_observe._parse(lines), 0)
    assert len(result["rivals"]) == 16
    assert result["rivals_total"] == 22 and result["rivals_truncated"] is True
    assert [r["player_id"] for r in result["rivals"]] == [2] + list(range(10, 25))


def test_culture_victory_missing_apis_and_limits_stay_null():
    lua = _new_lua()
    lua.execute(_CULTURE_FIXTURE)
    lua.execute("state.stats_ok = false; state.culture_ok = false; state.diplo_ok = false")
    lines = _exec_lua(lua, plus_observe._BASE + plus_heritage._culture_query())
    result = plus_heritage._format_culture(plus_observe._parse(lines), 0)
    assert result["available"] == {
        "stats": False, "culture": False, "diplomacy": False, "tourism_tooltip": False,
    }
    for key in ("tourism_rate", "domestic_tourists", "visiting_tourists",
                "turns_until_victory", "tourism_tooltip", "tourism_tooltip_truncated",
                "tourism_sources", "tourism_sources_total", "tourism_sources_truncated",
                "rivals", "rivals_total", "rivals_truncated"):
        assert result[key] is None, key
    json.dumps(result, allow_nan=False)

    # Available APIs but missing tooltip / negative turns / many source lines.
    lua = _new_lua()
    lua.execute(_CULTURE_FIXTURE)
    lua.execute(
        "state.tip = nil; state.turns = -1; "
        "state.diplo_ok = false; state.stats_ok = true; state.culture_ok = true"
    )
    lines = _exec_lua(lua, plus_observe._BASE + plus_heritage._culture_query())
    result = plus_heritage._format_culture(plus_observe._parse(lines), 0)
    assert result["tourism_rate"] == 42.5 and result["domestic_tourists"] == 7
    assert result["turns_until_victory"] is None
    assert result["tourism_tooltip"] is None and result["tourism_sources"] is None
    assert result["available"]["tourism_tooltip"] is False
    assert result["rivals"] is None and result["rivals_total"] is None

    lua = _new_lua()
    lua.execute(_CULTURE_FIXTURE)
    long_tip = "[NEWLINE]".join(
        ("Line %d " % i) + ("x" * 150) for i in range(1, 41)
    )
    lua.globals().state.tip = long_tip
    lua.globals().state.rate = None
    lines = _exec_lua(lua, plus_observe._BASE + plus_heritage._culture_query())
    result = plus_heritage._format_culture(plus_observe._parse(lines), 0)
    assert result["tourism_rate"] is None
    assert len(result["tourism_sources"]) == plus_heritage.MAX_TOURISM_SOURCE_LINES
    assert result["tourism_sources_total"] == 40
    assert result["tourism_sources_truncated"] is True
    assert len(result["tourism_tooltip"]) == plus_heritage.MAX_TOURISM_TOOLTIP_CHARS
    assert result["tourism_tooltip_truncated"] is True


def test_culture_dispatch_capture_metadata():
    lua = _new_lua()
    lua.execute(_CULTURE_FIXTURE)
    lines = _exec_lua(lua, plus_observe._BASE + plus_heritage._culture_query())
    api = Mock()
    api.session.return_value = dict(SESSION)
    api.lua.return_value = lines
    result = plus_heritage.dispatch("get_culture_victory", {}, api)
    assert result["turn"] == 42 and result["phase"] == "PLAYER_TURN"
    assert result["game"]["player"] == 0 and result["player"] == 0
    assert result["tourism_rate"] == 42.5
    assert len(result["rivals"]) == 16 and result["rivals_total"] == 22
    assert result["turn_check"] == "session_and_probe"
    json.dumps(result, allow_nan=False)


# ---------------------------------------------------------------------------
# get_theming_helper fixture: real plus_lenses.get_great_works + enrichment
# ---------------------------------------------------------------------------

_THEMING_FIXTURE = r'''
lines = {}
print = function(s) lines[#lines + 1] = s end
function __iter(rows)
    local i = 0
    return function() i = i + 1; return rows[i] end
end
state = {
    auto_building = -1, auto_eligible = {}, themed = { [10] = false, [11] = false },
    slots = { [10] = { 101, 102, -1 }, [11] = { 301 } },
    met = { [2] = true, [3] = false },
}
local loc = {
    LOC_CITY_CAPITAL = 'Rome',
    LOC_BUILDING_MUSEUM_ART_NAME = 'Art Museum',
    LOC_BUILDING_BROADCAST_CENTER_NAME = 'Broadcast Center',
    LOC_BUILDING_MONUMENT_NAME = 'Monument',
    LOC_BUILDING_THEMINGBONUS_ART = 'Art theme bonus: different artists, same type',
    LOC_BUILDING_THEMINGBONUS_ARCH = 'Artifact theme bonus: same era, different civs',
    LOC_BUILDING_THEMINGBONUS_FULL_MUSEUM = 'Auto-themed full museum',
    LOC_GREATWORK_STARRY_NIGHT_NAME = 'The Starry Night',
    LOC_GREATWORK_REMBRANDT_NAME = 'Self-Portrait',
    LOC_GREATWORK_WRITING_1_NAME = 'Iliad',
    LOC_GREATWORKOBJECT_LANDSCAPE_ERA_RENAISSANCE = 'Renaissance Landscape',
    LOC_GREATWORKOBJECT_PORTRAIT_ERA_RENAISSANCE = 'Renaissance Portrait',
    LOC_GREATWORKOBJECT_WRITING = 'Great Work of Writing',
    LOC_GREATWORKOBJECT_LANDSCAPE = 'Landscape',
    LOC_CREATOR_VAN_GOGH = 'Vincent van Gogh',
    LOC_CREATOR_REMBRANDT = 'Rembrandt',
    LOC_CREATOR_HOMER = 'Homer',
    LOC_CIV_ME = 'Rome', LOC_CIV_B = 'Greece',
    LOC_LEADER_ME = 'Trajan', LOC_LEADER_B = 'Pericles',
}
Locale = { Lookup = function(v) if v == nil then return nil end return loc[v] or v end }

local gw1 = { Index = 1001, GreatWorkType = 'GREATWORK_STARRY_NIGHT', GreatWorkObjectType = 'GREATWORKOBJECT_LANDSCAPE', EraType = 'ERA_RENAISSANCE', Name = 'LOC_GREATWORK_STARRY_NIGHT_NAME' }
local gw2 = { Index = 1002, GreatWorkType = 'GREATWORK_REMBRANDT', GreatWorkObjectType = 'GREATWORKOBJECT_PORTRAIT', EraType = 'ERA_RENAISSANCE', Name = 'LOC_GREATWORK_REMBRANDT_NAME' }
local gw3 = { Index = 1003, GreatWorkType = 'GREATWORK_WRITING_1', GreatWorkObjectType = 'GREATWORKOBJECT_WRITING', EraType = nil, Name = 'LOC_GREATWORK_WRITING_1_NAME' }
local b_art = { Index = 10, Hash = 555, BuildingType = 'BUILDING_MUSEUM_ART', Name = 'LOC_BUILDING_MUSEUM_ART_NAME' }
local b_bc = { Index = 11, Hash = 556, BuildingType = 'BUILDING_BROADCAST_CENTER', Name = 'LOC_BUILDING_BROADCAST_CENTER_NAME' }
local b_mon = { Index = 12, Hash = 557, BuildingType = 'BUILDING_MONUMENT', Name = 'LOC_BUILDING_MONUMENT_NAME' }
local building_rows = { b_art, b_bc, b_mon }
local building_map = {}
for _, r in ipairs(building_rows) do building_map[r.BuildingType] = r end

local slot_rows = {
    [1] = { GreatWorkSlotType = 'GREATWORKSLOT_ART' },
    [2] = { GreatWorkSlotType = 'GREATWORKSLOT_ARTIFACT' },
    [3] = { GreatWorkSlotType = 'GREATWORKSLOT_WRITING' },
}
local rules = {
    { BuildingType = 'BUILDING_MUSEUM_ART', GreatWorkSlotType = 'GREATWORKSLOT_ART',
      ThemingUniquePerson = true, ThemingSameObjectType = true, ThemingUniqueCivs = false,
      ThemingSameEras = false, ThemingYieldMultiplier = 100, ThemingTourismMultiplier = 100,
      ThemingBonusDescription = 'LOC_BUILDING_THEMINGBONUS_ART' },
    { BuildingType = 'BUILDING_MUSEUM_ART', GreatWorkSlotType = 'GREATWORKSLOT_ARTIFACT',
      ThemingUniquePerson = false, ThemingSameObjectType = false, ThemingUniqueCivs = true,
      ThemingSameEras = true, ThemingYieldMultiplier = 100, ThemingTourismMultiplier = 100,
      ThemingBonusDescription = 'LOC_BUILDING_THEMINGBONUS_ARCH' },
}
GameInfo = {
    GreatWorks = {
        GREATWORK_STARRY_NIGHT = gw1, GREATWORK_REMBRANDT = gw2, GREATWORK_WRITING_1 = gw3,
        [1001] = gw1, [1002] = gw2, [1003] = gw3,
    },
    GreatWorkSlotTypes = {
        GREATWORKSLOT_ART = slot_rows[1], GREATWORKSLOT_ARTIFACT = slot_rows[2],
        GREATWORKSLOT_WRITING = slot_rows[3],
        [1] = slot_rows[1], [2] = slot_rows[2], [3] = slot_rows[3],
    },
    Buildings = setmetatable(building_map, { __call = function() return __iter(building_rows) end }),
    Building_GreatWorks = function() return __iter(rules) end,
}
local work_type_index = { [101] = 1001, [102] = 1002, [301] = 1003 }
local inst = {
    [101] = { GreatWorkType = 'GREATWORK_STARRY_NIGHT', CreatorName = 'LOC_CREATOR_VAN_GOGH', TurnCreated = 88 },
    [102] = { GreatWorkType = 'GREATWORK_REMBRANDT', CreatorName = 'LOC_CREATOR_REMBRANDT', TurnCreated = 90 },
    [301] = { GreatWorkType = 'GREATWORK_WRITING_1', CreatorName = 'LOC_CREATOR_HOMER', TurnCreated = 60 },
}
local owners = { [101] = 0, [102] = 3, [301] = 0 }
Game = {
    GetLocalPlayer = function() return 0 end,
    GetCurrentGameTurn = function() return 42 end,
    GetGreatWorkDataFromIndex = function(i) return inst[i] end,
    GetGreatWorkPlayer = function(i) return owners[i] end,
    GetGreatWorkType = function(i) return work_type_index[i] end,
}
local slot_types = { [10] = { 1, 1, 1 }, [11] = { 3 } }
local city_buildings = {}
function city_buildings:HasBuilding(id) return id == 10 or id == 11 or id == 12 end
function city_buildings:GetNumGreatWorkSlots(id)
    if id == 10 then return 3 elseif id == 11 then return 1 end
    return nil
end
function city_buildings:IsBuildingThemedCorrectly(id) return state.themed[id] == true end
function city_buildings:GetGreatWorkInSlot(id, pos)
    local t = state.slots[id]
    if not t then return -1 end
    local v = t[pos + 1]
    if v == nil then return -1 end
    return v
end
function city_buildings:GetGreatWorkSlotType(id, pos)
    local t = slot_types[id]
    if not t then return -1 end
    return t[pos + 1] or -1
end
function city_buildings:GetGreatWorkTypeFromIndex(work) return work_type_index[work] end
function city_buildings:GetCreatorNameFromIndex(work)
    local i = inst[work]
    if i then return i.CreatorName end
    return nil
end
local city = { ID = 2 }
function city:GetID() return 2 end
function city:GetName() return 'LOC_CITY_CAPITAL' end
function city:GetBuildings() return city_buildings end
local city_list = { city }
local cities = {}
function cities:Members() return ipairs(city_list) end
function cities:FindID(id)
    for _, c in ipairs(city_list) do if c:GetID() == id then return c end end
    return nil
end
local culture_api = {}
function culture_api:GetAutoThemedBuilding() return state.auto_building end
function culture_api:IsAutoThemedEligible(hash) return state.auto_eligible[hash] == true end
local diplo = {}
function diplo:HasMet(pid) return state.met[pid] == true end
local player = {}
function player:GetID() return 0 end
function player:GetCities() return cities end
function player:GetCulture() return culture_api end
function player:GetDiplomacy() return diplo end
Players = { [0] = player, [2] = {}, [3] = {} }
PlayerConfigurations = {
    [0] = {
        GetCivilizationTypeName = function() return 'CIVILIZATION_ME' end,
        GetCivilizationShortDescription = function() return 'LOC_CIV_ME' end,
    },
    [2] = {
        GetCivilizationTypeName = function() return 'CIVILIZATION_B' end,
        GetCivilizationShortDescription = function() return 'LOC_CIV_B' end,
    },
}
'''


def _theming_dispatch(lua):
    api = LupaAPI(lua)
    result = plus_heritage.dispatch("get_theming_helper", {}, api)
    return api, result


def test_theming_helper_reuses_get_great_works_and_exposes_official_fields():
    lua = _new_lua()
    lua.execute(_THEMING_FIXTURE)
    api, result = _theming_dispatch(lua)
    json.dumps(result, allow_nan=False)

    # One get_great_works probe plus one enrichment probe; no writes.
    assert api.calls == 2
    assert result["reused"] == "get_great_works"
    assert result["source"] == "InGame" and result["player"] == 0
    assert result["turn"] == 42 and result["game"]["player"] == 0
    theming = result["theming"]
    assert theming["buildings_total"] == 2
    assert theming["buildings_returned"] == 2
    assert theming["buildings_truncated"] is False
    assert theming["unknown_buildings"] == 1
    assert theming["limits"] == {
        "buildings": plus_heritage.MAX_THEME_BUILDINGS,
        "slots_per_building": plus_heritage.MAX_THEME_SLOTS,
        "rules_per_building": plus_heritage.MAX_THEME_RULES,
    }
    by_type = {b["building_type"]: b for b in theming["buildings"]}
    assert list(by_type) == ["BUILDING_BROADCAST_CENTER", "BUILDING_MUSEUM_ART"]

    museum = by_type["BUILDING_MUSEUM_ART"]
    assert museum["city_id"] == 2 and museum["building_name"] == "Art Museum"
    assert museum["capacity"] == 3 and museum["filled"] == 2
    assert museum["themed"] is False
    assert museum["theming_available"] is True
    assert museum["theme_description"] == "Art theme bonus: different artists, same type"
    assert museum["auto_themed_eligible"] is False
    assert museum["rules_total"] == 2 and museum["rules_truncated"] is False
    art_rule, arch_rule = museum["rules"]
    assert art_rule == {
        "slot_type": "GREATWORKSLOT_ART", "unique_person": True,
        "same_object_type": True, "unique_civs": False, "same_eras": False,
        "yield_multiplier": 100, "tourism_multiplier": 100,
        "description": "Art theme bonus: different artists, same type",
    }
    assert arch_rule["slot_type"] == "GREATWORKSLOT_ARTIFACT"
    assert arch_rule["unique_civs"] is True and arch_rule["same_eras"] is True
    assert museum["slots_total"] == 3 and museum["slots_truncated"] is False
    assert [s["work_index"] for s in museum["slots"]] == [101, 102, None]
    s0, s1, s2 = museum["slots"]
    assert s0["slot_type"] == "GREATWORKSLOT_ART"
    assert s0["work"] == {
        "work_index": 101, "type": "GREATWORK_STARRY_NIGHT",
        "name": "The Starry Night", "object_type": "GREATWORKOBJECT_LANDSCAPE",
        "era_type": "ERA_RENAISSANCE", "type_label": "Renaissance Landscape",
        "author_key": "LOC_CREATOR_VAN_GOGH", "author": "Vincent van Gogh",
        "owner_player_id": 0, "owner_visible": True,
        "owner_civ_type": "CIVILIZATION_ME", "owner_civ": "Rome",
        "turn_created": 88,
    }
    # Second work belongs to an unmet player: attribution names stay hidden.
    assert s1["work"]["author"] == "Rembrandt"
    assert s1["work"]["owner_player_id"] == 3
    assert s1["work"]["owner_visible"] is False
    assert s1["work"]["owner_civ_type"] is None and s1["work"]["owner_civ"] is None
    assert s2["work_index"] is None and s2["work"] is None

    bc = by_type["BUILDING_BROADCAST_CENTER"]
    assert bc["building_name"] == "Broadcast Center"
    assert bc["capacity"] == 1 and bc["filled"] == 1 and bc["themed"] is False
    assert bc["theming_available"] is False and bc["theme_description"] is None
    assert bc["rules_total"] == 0 and bc["rules"] == []
    slot = bc["slots"][0]
    assert slot["slot_type"] == "GREATWORKSLOT_WRITING"
    work = slot["work"]
    assert work["type"] == "GREATWORK_WRITING_1" and work["name"] == "Iliad"
    assert work["object_type"] == "GREATWORKOBJECT_WRITING"
    assert work["era_type"] is None and work["type_label"] == "Great Work of Writing"
    assert work["author"] == "Homer" and work["turn_created"] == 60
    assert work["owner_visible"] is True and work["owner_civ"] == "Rome"


def test_theming_helper_auto_theme_and_output_caps(monkeypatch):
    lua = _new_lua()
    lua.execute(_THEMING_FIXTURE)
    lua.execute("state.auto_eligible[555] = true")
    _, result = _theming_dispatch(lua)
    museum = {b["building_type"]: b for b in result["theming"]["buildings"]}["BUILDING_MUSEUM_ART"]
    assert museum["auto_themed_eligible"] is True
    assert museum["theme_description"] == "Auto-themed full museum"
    assert museum["theming_available"] is True

    # Cap slots and rules while keeping both buildings.
    lua = _new_lua()
    lua.execute(_THEMING_FIXTURE)
    monkeypatch.setattr(plus_heritage, "MAX_THEME_SLOTS", 2)
    monkeypatch.setattr(plus_heritage, "MAX_THEME_RULES", 1)
    _, result = _theming_dispatch(lua)
    theming = result["theming"]
    assert theming["limits"]["slots_per_building"] == 2
    assert theming["limits"]["rules_per_building"] == 1
    museum = {b["building_type"]: b for b in theming["buildings"]}["BUILDING_MUSEUM_ART"]
    assert len(museum["slots"]) == 2 and museum["slots_total"] == 3
    assert museum["slots_truncated"] is True
    assert museum["filled"] == 2  # counted from the full base slot list
    assert museum["rules_total"] == 2 and len(museum["rules"]) == 1
    assert museum["rules_truncated"] is True

    # Cap buildings: deterministic (city_id, building_type) order selects broadcast center.
    lua = _new_lua()
    lua.execute(_THEMING_FIXTURE)
    monkeypatch.setattr(plus_heritage, "MAX_THEME_BUILDINGS", 1)
    _, result = _theming_dispatch(lua)
    theming = result["theming"]
    assert theming["buildings_total"] == 2
    assert theming["buildings_returned"] == 1 and theming["buildings_truncated"] is True
    assert theming["buildings"][0]["building_type"] == "BUILDING_BROADCAST_CENTER"


def test_theming_helper_discards_slot_change_between_reads(monkeypatch):
    lua = _new_lua()
    lua.execute(_THEMING_FIXTURE)
    real_dispatch = plus_lenses.dispatch

    def drifted(name, args, api):
        base = real_dispatch(name, args, api)
        # The base snapshot says slot 0 holds work 999, the live follow-up reads 101.
        base["data"]["cities"]["2"]["BUILDING_MUSEUM_ART"]["slots"]["0"]["index"] = 999
        return base

    monkeypatch.setattr(plus_lenses, "dispatch", drifted)
    api = LupaAPI(lua)
    with pytest.raises(ValueError, match="巨作槽位在采集期间变化"):
        plus_heritage.dispatch("get_theming_helper", {}, api)
    # Base probe + enrichment probe; no retry of unknown/mutating operations.
    assert api.calls == 2


def test_theming_entries_validation_rejects_bad_base_data():
    with pytest.raises(ValueError):
        plus_heritage._theme_entries("not a dict")
    with pytest.raises(ValueError):
        plus_heritage._theme_entries({"cities": {"x": {}}})
    with pytest.raises(ValueError):
        plus_heritage._theme_entries({"cities": {"2": {"BAD TYPE": {}}}})
    with pytest.raises(ValueError):
        plus_heritage._theme_entries({"cities": {"2": {"BUILDING_X": {"capacity": -1}}}})
