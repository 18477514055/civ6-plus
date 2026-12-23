"""Offline contract tests for play_decisions' Lua snippet (lupa.lua53, memory only)."""
from __future__ import annotations

import pytest

from civ_mcp import play_decisions


_FIXTURE = r'''
records = {}
sent = 0
sent_api, sent_actor, sent_op, sent_params, sent_city = nil, nil, nil, nil, nil

state = { paused = false, busy = false, can_start = true }

PlayerOperations = {
    CHOOSE_ARTIFACT_PLAYER = 701, ADD_BELIEF = 702,
    PARAM_PLAYER_ONE = 'p1', PARAM_BELIEF_TYPE = 'belief',
    PARAM_INSERT_MODE = 'mode', VALUE_EXCLUSIVE = 'exclusive',
}
CityOperationTypes = {
    BUILD = 801, PARAM_INSERT_MODE = 'mode',
    VALUE_APPEND = 'append', VALUE_REMOVE_AT = 'remove', VALUE_SWAP = 'swap', VALUE_MOVE_TO = 'moveto',
    PARAM_QUEUE_LOCATION = 'loc', PARAM_QUEUE_SOURCE_LOCATION = 'src',
    PARAM_QUEUE_DESTINATION_LOCATION = 'dst',
    PARAM_UNIT_TYPE = 'unit', PARAM_BUILDING_TYPE = 'building',
    PARAM_DISTRICT_TYPE = 'district', PARAM_PROJECT_TYPE = 'project', PARAM_X = 'x', PARAM_Y = 'y',
}
UI = {
    IsGameCoreBusy = function() return state.busy end,
    RequestPlayerOperation = function(actor, op, params)
        sent = sent + 1; sent_api = 'player'; sent_actor = actor; sent_op = op; sent_params = params
    end,
}
CityManager = {
    CanStartOperation = function(c, op, params, strict) return state.can_start == true end,
    RequestOperation = function(c, op, params)
        sent = sent + 1; sent_api = 'city'; sent_city = c; sent_op = op; sent_params = params
    end,
}
GameConfiguration = { IsPaused = function() return state.paused end }
Locale = { Lookup = function(v) return v end }
Game = {
    GetReligion = function() return state.grel end,
    GetArtifactByIndex = function(i) return state.artifact end,
}
PlayerConfigurations = {
    [0] = { GetPlayerName = function() return 'Local' end },
    [2] = { GetPlayerName = function() return 'Acting' end },
    [3] = { GetPlayerName = function() return 'Target' end },
}
Map = {
    GetPlot = function(x, y)
        if state.plot_x == x and state.plot_y == y then
            return { GetX = function() return x end, GetY = function() return y end }
        end
    end,
}

GameInfo = {
    Units = {
        UNIT_WARRIOR = { UnitType = 'UNIT_WARRIOR', Hash = 1001, Index = 1 },
        UNIT_TRADER = { UnitType = 'UNIT_TRADER', Hash = 1002, Index = 2 },
    },
    Buildings = {
        BUILDING_MONUMENT = { BuildingType = 'BUILDING_MONUMENT', Hash = 2001, Index = 11, RequiresPlacement = false },
        BUILDING_PYRAMIDS = { BuildingType = 'BUILDING_PYRAMIDS', Hash = 2002, Index = 12, RequiresPlacement = true, IsWonder = true },
    },
    Districts = {
        DISTRICT_CAMPUS = { DistrictType = 'DISTRICT_CAMPUS', Hash = 3001, Index = 21, RequiresPlacement = true, TravelTime = 2 },
        DISTRICT_AERODROME = { DistrictType = 'DISTRICT_AERODROME', Hash = 3002, Index = 22, TravelTime = 2 },
        DISTRICT_HARBOR = { DistrictType = 'DISTRICT_HARBOR', Hash = 3003, Index = 23, TravelTime = 3 },
        DISTRICT_COMMERCIAL_HUB = { DistrictType = 'DISTRICT_COMMERCIAL_HUB', Hash = 3004, Index = 24, TravelTime = 2 },
        DISTRICT_CITY_CENTER = { DistrictType = 'DISTRICT_CITY_CENTER', Hash = 3005, Index = 25, TravelTime = 1 },
    },
    Projects = {
        PROJECT_LAUNCH_SATELLITE = { ProjectType = 'PROJECT_LAUNCH_SATELLITE', Hash = 4001, Index = 31 },
    },
    Beliefs = {
        BELIEF_WORK_ETHIC = { BeliefType = 'BELIEF_WORK_ETHIC', Index = 41, Hash = 5001,
                              BeliefClassType = 'BELIEF_CLASS_FOLLOWER', Name = 'LOC_BELIEF_WORK_ETHIC' },
        BELIEF_TITHE = { BeliefType = 'BELIEF_TITHE', Index = 42, Hash = 5002,
                         BeliefClassType = 'BELIEF_CLASS_FOUNDER', Name = 'LOC_BELIEF_TITHE' },
        BELIEF_DANCE_OF_THE_AURORA = { BeliefType = 'BELIEF_DANCE_OF_THE_AURORA', Index = 43, Hash = 5003,
                                       BeliefClassType = 'BELIEF_CLASS_PANTHEON', Name = 'LOC_DANCE' },
    },
    Religions = { [61] = { ReligionType = 'RELIGION_CUSTOM_1' } },
}
-- GameInfo rows are addressable by Type string and by numeric Index.
GameInfo.Beliefs[41] = GameInfo.Beliefs.BELIEF_WORK_ETHIC
GameInfo.Beliefs[42] = GameInfo.Beliefs.BELIEF_TITHE
GameInfo.Beliefs[43] = GameInfo.Beliefs.BELIEF_DANCE_OF_THE_AURORA
GameInfo.Units[1] = GameInfo.Units.UNIT_WARRIOR
GameInfo.Units[2] = GameInfo.Units.UNIT_TRADER
GameInfo.Buildings[11] = GameInfo.Buildings.BUILDING_MONUMENT
GameInfo.Buildings[12] = GameInfo.Buildings.BUILDING_PYRAMIDS
GameInfo.Districts[21] = GameInfo.Districts.DISTRICT_CAMPUS
GameInfo.Districts[22] = GameInfo.Districts.DISTRICT_AERODROME
GameInfo.Districts[23] = GameInfo.Districts.DISTRICT_HARBOR
GameInfo.Districts[24] = GameInfo.Districts.DISTRICT_COMMERCIAL_HUB
GameInfo.Districts[25] = GameInfo.Districts.DISTRICT_CITY_CENTER
GameInfo.Projects[31] = GameInfo.Projects.PROJECT_LAUNCH_SATELLITE

-- Artifact / religion / unit defaults.
state.archaeologist = nil
state.artifact = nil
state.earned = 2
state.created = 61
state.pantheon = 40
state.in_pantheon = {}
state.in_religion = {}
state.too_many = {}
state.unit_list = {}
state.trade_cap = 2

state.units = {
    Members = function(self) return ipairs(state.unit_list) end,
    FindID = function(self, id)
        for _, u in ipairs(state.unit_list) do if u:GetID() == id then return u end end
    end,
    GetNextExtractingArchaeologist = function(self) return state.archaeologist end,
}
state.grel = {
    GetReligions = function(self) return state.religions end,
    IsInSomePantheon = function(self, idx) return state.in_pantheon[idx] == true end,
    IsInSomeReligion = function(self, idx) return state.in_religion[idx] == true or idx == 41 end,
    IsTooManyForReligion = function(self, idx, rel) return state.too_many[idx] == true end,
}
state.religions = { { Founder = 0, Religion = 61, Beliefs = { 41 } } }
state.preligion = {
    GetNumBeliefsEarned = function(self) return state.earned end,
    GetReligionTypeCreated = function(self) return state.created end,
    GetPantheon = function(self) return state.pantheon end,
}
state.trade = { GetOutgoingRouteCapacity = function(self) return state.trade_cap end }

state.queue = {
    size = 2,
    entries = { [0] = { UnitType = 'UNIT_WARRIOR' }, [1] = { BuildingType = 'BUILDING_MONUMENT' } },
    placed = {}, can_produce = true,
}
function state.queue:GetSize() return self.size end
function state.queue:GetAt(i) return self.entries[i] end
function state.queue:HasBeenPlaced(hash) return self.placed[hash] == true end
function state.queue:CanProduce(hash, flag) return self.can_produce end

state.built = {}
state.buildings = { HasBuilding = function(self, idx) return state.built[idx] == true end }
state.districts_obj = { HasDistrict = function(self, idx, a, b) return state.districts[idx] == true end }
state.city = { id = 7, name = 'LOC_CITY', owner = 0 }
function state.city:GetID() return self.id end
function state.city:GetName() return self.name end
function state.city:GetOwner() return self.owner end
function state.city:GetBuildQueue() return state.queue end
function state.city:GetBuildings() return state.buildings end
function state.city:GetDistricts() return state.districts_obj end
state.plot_x, state.plot_y = 5, 6

local player0 = {}
function player0:GetUnits() return state.units end
function player0:GetReligion() return state.preligion end
function player0:GetTrade() return state.trade end
Players = { [0] = player0 }
'''


def _wrap(body: str) -> str:
    return (
        "function(a, execute, reading)\n"
        "  local me = 0\n"
        "  local player = Players[0]\n"
        "  local function safe(f) local ok, v = pcall(f); if ok then return v end end\n"
        "  local function put(k, v) records[#records + 1] = tostring(k) .. '=' .. tostring(v) end\n"
        "  local function check(ok, code) if not ok then error(code, 0) end end\n"
        "  local function city(id) local c = state.city; if c and c:GetID() == id then return c end end\n"
        "  local function unit(id)\n"
        "    for _, u in ipairs(state.unit_list) do if u:GetID() == id then return u end end\n"
        "  end\n"
        "  local function run()\n" + body + "\n  end\n"
        "  return run()\n"
        "end"
    )


def fresh():
    lua = pytest.importorskip("lupa.lua53").LuaRuntime()
    lua.execute(_FIXTURE)
    lua.globals()._order = lua.eval(_wrap(play_decisions.LUA))
    lua.execute(
        "function _call(a, execute, reading) local ok, err = pcall(_order, a, execute, reading); return ok, err end"
    )
    return lua


def call(lua, action, execute=False, reading=False, **fields):
    args = {"action": action, **fields}
    ok, err = lua.globals()._call(args, execute, reading)
    return bool(ok), err


def records(lua):
    return [str(v) for v in lua.globals().records.values()]


def size(lua, t):
    return lua.eval('function(t) local n = 0 for _ in pairs(t) do n = n + 1 end return n end')(t)


def with_artifact(lua, **overrides):
    fields = {"Type": 0, "ActingPlayerID": 2, "TargetPlayerID": 3,
              "ActingPlayerEra": 1, "TargetPlayerEra": 2, **overrides}
    body = ",".join(f"{k}={v}" for k, v in fields.items())
    lua.execute(
        "state.artifact = { " + body + " }; state.archaeologist = { GetID = function() return 555 end,"
        " GetX = function() return 3 end, GetY = function() return 4 end,"
        " GetArchaeology = function() return { GetArtifactIndex = function() return 9 end } end }"
    )


def test_specs_are_closed_and_typed():
    assert play_decisions.SPECS == {
        "choose_artifact": {"player_id": "int"},
        "add_belief": {"belief": "type"},
        "queue_append": {"city_id": "int", "item": "type"},
        "queue_place": {"city_id": "int", "item": "type", "x": "int", "y": "int"},
        "queue_remove": {"city_id": "int", "index": "int"},
        "queue_move": {"city_id": "int", "from_index": "int", "to_index": "int"},
        "queue_swap": {"city_id": "int", "from_index": "int", "to_index": "int"},
    }
    for spec in play_decisions.SPECS.values():
        assert set(spec.values()) <= {"int", "type", "text"}
        assert not ({"boot", "turn", "action"} & set(spec))


def test_static_contract_single_request_and_ordering():
    code = play_decisions.LUA
    assert isinstance(code, str) and code
    assert code.count("UI.RequestPlayerOperation") == 1
    assert code.count("CityManager.RequestOperation") == 1
    assert code.count("if execute then") == 1
    assert code.count("if reading then return end") == 1
    read = code.index("if reading then return end")
    execute = code.index("if execute then")
    assert read < execute
    assert code.index("put('artifact.api_ok'") < read
    assert code.index("put('religion.available'") < read
    assert code.index("put('queue.city_found'") < read
    for forbidden in ("SetGoldBalance", "ChangeGoldBalance", "SetCurrentProduction",
                      "FinishMoves", "RequestAction", "ACTION_ENDTURN", "debug", "load(",
                      "GetNextEscapingSpyID", "SET_ESCAPE_ROUTE", "EspionageEscape"):
        assert forbidden not in code


# ---------------------------------------------------------------- choose_artifact
def test_artifact_preview_then_single_choice():
    lua = fresh()
    with_artifact(lua)
    ok, err = call(lua, "choose_artifact", player_id=3)
    assert ok, err
    assert lua.globals().sent == 0
    rec = records(lua)
    assert "artifact.api_ok=true" in rec
    assert "artifact.pending=true" in rec
    assert "artifact.type=0" in rec
    assert "artifact.acting_player=2" in rec
    assert "artifact.target_player=3" in rec
    assert "artifact.choice=true" in rec
    assert "artifact.option_count=2" in rec
    assert "artifact.options.1.role=acting" in rec
    assert "artifact.options.2.role=target" in rec

    ok, err = call(lua, "choose_artifact", execute=True, player_id=3)
    assert ok, err
    g = lua.globals()
    assert g.sent == 1 and g.sent_api == "player" and g.sent_actor == 0 and g.sent_op == 701
    params = g.sent_params
    assert params["p1"] == 3 and size(lua, params) == 1


def test_artifact_acting_choice_is_allowed():
    lua = fresh()
    with_artifact(lua)
    ok, err = call(lua, "choose_artifact", execute=True, player_id=2)
    assert ok, err
    assert lua.globals().sent_params["p1"] == 2


@pytest.mark.parametrize("art_type", [1, 2, 5])
def test_artifact_no_choice_types_only_allow_acting_player(art_type):
    lua = fresh()
    with_artifact(lua, Type=art_type)
    ok, err = call(lua, "choose_artifact", player_id=2)
    assert ok, err
    assert "artifact.choice=false" in records(lua)
    assert "artifact.option_count=1" in records(lua)
    ok, err = call(lua, "choose_artifact", execute=True, player_id=3)
    assert not ok and err == "NOT_AN_ARTIFACT_OWNER_OPTION"
    assert lua.globals().sent == 0
    ok, err = call(lua, "choose_artifact", execute=True, player_id=2)
    assert ok, err
    assert lua.globals().sent == 1


@pytest.mark.parametrize("art_type", [0, 3, 4])
def test_artifact_choice_types_offer_both_players(art_type):
    lua = fresh()
    with_artifact(lua, Type=art_type, ActingPlayerID=2, TargetPlayerID=3)
    ok, err = call(lua, "choose_artifact", execute=True, player_id=3)
    assert ok, err
    assert lua.globals().sent_params["p1"] == 3


def test_artifact_rejects_outsider_and_missing_artifact():
    lua = fresh()
    with_artifact(lua)
    ok, err = call(lua, "choose_artifact", execute=True, player_id=1)
    assert not ok and err == "NOT_AN_ARTIFACT_OWNER_OPTION"
    assert lua.globals().sent == 0

    lua = fresh()
    ok, err = call(lua, "choose_artifact", execute=True, player_id=2)
    assert not ok and err == "NO_PENDING_ARTIFACT"
    assert "artifact.pending=false" in records(lua)

    lua = fresh()
    lua.execute("state.archaeologist = { GetID = function() return 555 end,"
                " GetArchaeology = function() return { GetArtifactIndex = function() return 9 end } end }")
    ok, err = call(lua, "choose_artifact", execute=True, player_id=2)
    assert not ok and err == "ARTIFACT_OBJECT_UNAVAILABLE"

    lua = fresh()
    lua.execute("state.units.GetNextExtractingArchaeologist = function() error('no api') end")
    ok, err = call(lua, "choose_artifact", execute=True, player_id=2)
    assert not ok and err == "ARTIFACT_API_UNAVAILABLE"
    assert lua.globals().sent == 0


# ---------------------------------------------------------------- add_belief
def test_add_belief_preview_then_single_operation():
    lua = fresh()
    ok, err = call(lua, "add_belief", belief="BELIEF_TITHE")
    assert ok, err
    assert lua.globals().sent == 0
    rec = records(lua)
    assert "religion.available=true" in rec
    assert "religion.beliefs_earned=2" in rec
    assert "religion.beliefs_equipped=1" in rec
    assert "religion.additional_belief_due=true" in rec
    assert "religion.existing.1=BELIEF_WORK_ETHIC" in rec
    assert "belief.found=true" in rec
    assert "belief.class=BELIEF_CLASS_FOUNDER" in rec

    ok, err = call(lua, "add_belief", execute=True, belief="BELIEF_TITHE")
    assert ok, err
    g = lua.globals()
    assert g.sent == 1 and g.sent_api == "player" and g.sent_op == 702 and g.sent_actor == 0
    assert g.sent_params["belief"] == 5002 and g.sent_params["mode"] == "exclusive"


@pytest.mark.parametrize("change,expected", [
    ("state.earned = 1", "NO_BELIEF_DUE"),
    ("state.created = -1", "NO_RELIGION_FOUNDED"),
    ("state.in_religion[42] = true", "BELIEF_NOT_OFFERED"),
    ("state.in_pantheon[42] = true", "BELIEF_NOT_OFFERED"),
    ("state.too_many[42] = true", "BELIEF_NOT_OFFERED"),
    ("state.preligion.GetNumBeliefsEarned = function() error('x') end", "BELIEF_STATE_UNAVAILABLE"),
])
def test_add_belief_rejections_never_dispatch(change, expected):
    lua = fresh()
    lua.execute(change)
    ok, err = call(lua, "add_belief", execute=True, belief="BELIEF_TITHE")
    assert not ok and err == expected
    assert lua.globals().sent == 0


def test_add_belief_refuses_pantheon_class_and_unknown_and_founding():
    lua = fresh()
    ok, err = call(lua, "add_belief", execute=True, belief="BELIEF_DANCE_OF_THE_AURORA")
    assert not ok and err == "BELIEF_NOT_OFFERED"
    ok, err = call(lua, "add_belief", execute=True, belief="BELIEF_NOPE")
    assert not ok and err == "UNKNOWN_BELIEF"
    assert lua.globals().sent == 0
    # A belief already in the player's religion is not offered again.
    ok, err = call(lua, "add_belief", execute=True, belief="BELIEF_WORK_ETHIC")
    assert not ok and err == "BELIEF_NOT_OFFERED"
    assert lua.globals().sent == 0


# ---------------------------------------------------------------- city queue
def test_queue_append_unit_preview_and_execute():
    lua = fresh()
    ok, err = call(lua, "queue_append", city_id=7, item="UNIT_WARRIOR")
    assert ok, err
    assert lua.globals().sent == 0
    rec = records(lua)
    assert "queue.city_found=true" in rec
    assert "queue.size=2" in rec
    assert "queue.entries.0.item=UNIT_WARRIOR" in rec
    assert "queue.entries.1.item=BUILDING_MONUMENT" in rec
    assert "queue.item_kind=unit" in rec or "queue.requested_kind=unit" in rec
    assert "queue.item_needs_placement=false" in rec

    ok, err = call(lua, "queue_append", execute=True, city_id=7, item="UNIT_WARRIOR")
    assert ok, err
    g = lua.globals()
    assert g.sent == 1 and g.sent_api == "city" and g.sent_op == 801
    assert lua.eval("function() return sent_city == state.city end")() is True
    p = g.sent_params
    assert p["mode"] == "append" and p["unit"] == 1001 and size(lua, p) == 2


@pytest.mark.parametrize("item,key,value", [
    ("BUILDING_MONUMENT", "building", 2001),
    ("PROJECT_LAUNCH_SATELLITE", "project", 4001),
])
def test_queue_append_non_placement_items(item, key, value):
    lua = fresh()
    ok, err = call(lua, "queue_append", execute=True, city_id=7, item=item)
    assert ok, err
    p = lua.globals().sent_params
    assert p[key] == value and p["mode"] == "append"


@pytest.mark.parametrize("item,expected", [
    ("BUILDING_PYRAMIDS", "NEEDS_PLACEMENT"),
    ("DISTRICT_CAMPUS", "NEEDS_PLACEMENT"),
])
def test_queue_append_rejects_placement_items(item, expected):
    lua = fresh()
    ok, err = call(lua, "queue_append", execute=True, city_id=7, item=item)
    assert not ok and err == expected
    assert lua.globals().sent == 0


def test_queue_append_guards():
    lua = fresh()
    ok, err = call(lua, "queue_append", execute=True, city_id=7, item="UNIT_NOPE")
    assert not ok and err == "UNKNOWN_ITEM"
    ok, err = call(lua, "queue_append", execute=True, city_id=99, item="UNIT_WARRIOR")
    assert not ok and err == "UNKNOWN_CITY"

    lua = fresh()
    lua.execute("state.queue.size = 8")
    ok, err = call(lua, "queue_append", execute=True, city_id=7, item="UNIT_WARRIOR")
    assert not ok and err == "QUEUE_FULL"

    lua = fresh()
    lua.execute("state.queue.can_produce = false")
    ok, err = call(lua, "queue_append", execute=True, city_id=7, item="UNIT_WARRIOR")
    assert not ok and err == "CANNOT_PRODUCE"

    lua = fresh()
    lua.execute("state.can_start = false")
    ok, err = call(lua, "queue_append", execute=True, city_id=7, item="UNIT_WARRIOR")
    assert not ok and err == "CANNOT_PRODUCE"
    assert lua.globals().sent == 0


def test_queue_append_trader_respects_route_capacity():
    lua = fresh()
    lua.execute("state.trade_cap = 0")
    ok, err = call(lua, "queue_append", execute=True, city_id=7, item="UNIT_TRADER")
    assert not ok and err == "TRADER_CAP_REACHED"
    lua = fresh()
    ok, err = call(lua, "queue_append", execute=True, city_id=7, item="UNIT_TRADER")
    assert ok, err
    assert lua.globals().sent_params["unit"] == 1002


def test_queue_place_district_and_wonder():
    lua = fresh()
    ok, err = call(lua, "queue_place", city_id=7, item="DISTRICT_CAMPUS", x=5, y=6)
    assert ok, err
    assert lua.globals().sent == 0
    assert "queue.item_needs_placement=true" in records(lua)
    assert "queue.plot_found=true" in records(lua)
    ok, err = call(lua, "queue_place", execute=True, city_id=7, item="DISTRICT_CAMPUS", x=5, y=6)
    assert ok, err
    g = lua.globals()
    assert g.sent == 1 and g.sent_api == "city" and g.sent_op == 801
    p = g.sent_params
    assert p["district"] == 3001 and p["x"] == 5 and p["y"] == 6 and p["mode"] == "append"

    lua = fresh()
    ok, err = call(lua, "queue_place", execute=True, city_id=7, item="BUILDING_PYRAMIDS", x=5, y=6)
    assert ok, err
    p = lua.globals().sent_params
    assert p["building"] == 2002 and p["x"] == 5 and p["y"] == 6 and p["mode"] == "append"


@pytest.mark.parametrize("item,x,y,expected", [
    ("UNIT_WARRIOR", 5, 6, "NOT_PLACEABLE"),
    ("BUILDING_MONUMENT", 5, 6, "PLACEMENT_NOT_REQUIRED"),
    ("DISTRICT_CAMPUS", 1, 1, "INVALID_PLOT"),
    ("DISTRICT_CAMPUS", 9, 9, "INVALID_PLOT"),
])
def test_queue_place_rejections(item, x, y, expected):
    lua = fresh()
    ok, err = call(lua, "queue_place", execute=True, city_id=7, item=item, x=x, y=y)
    assert not ok and err == expected
    assert lua.globals().sent == 0


def test_queue_place_rejects_when_cannot_place():
    lua = fresh()
    lua.execute("state.can_start = false")
    ok, err = call(lua, "queue_place", execute=True, city_id=7, item="DISTRICT_CAMPUS", x=5, y=6)
    assert not ok and err == "CANNOT_PLACE"
    assert lua.globals().sent == 0


def test_queue_remove_preview_and_execute():
    lua = fresh()
    ok, err = call(lua, "queue_remove", city_id=7, index=1)
    assert ok, err
    assert lua.globals().sent == 0
    ok, err = call(lua, "queue_remove", execute=True, city_id=7, index=1)
    assert ok, err
    g = lua.globals()
    assert g.sent == 1 and g.sent_api == "city" and g.sent_op == 801
    p = g.sent_params
    assert p["mode"] == "remove" and p["loc"] == 1 and size(lua, p) == 2
    # Index 0 is the current production; the shipped panel also removes it.
    ok, err = call(lua, "queue_remove", execute=True, city_id=7, index=0)
    assert ok, err
    assert lua.globals().sent_params["loc"] == 0


@pytest.mark.parametrize("index", [2, 3, 100])
def test_queue_remove_out_of_range(index):
    lua = fresh()
    ok, err = call(lua, "queue_remove", execute=True, city_id=7, index=index)
    assert not ok and err == "INDEX_OUT_OF_RANGE"
    assert lua.globals().sent == 0


def test_queue_swap_and_move_single_operations():
    lua = fresh()
    ok, err = call(lua, "queue_swap", execute=True, city_id=7, from_index=1, to_index=0)
    assert ok, err
    g = lua.globals()
    assert g.sent == 1 and g.sent_api == "city"
    assert g.sent_params["mode"] == "swap" and g.sent_params["src"] == 1 and g.sent_params["dst"] == 0

    lua = fresh()
    ok, err = call(lua, "queue_move", execute=True, city_id=7, from_index=0, to_index=1)
    assert ok, err
    g = lua.globals()
    assert g.sent == 1 and g.sent_api == "city"
    assert g.sent_params["mode"] == "moveto" and g.sent_params["src"] == 0 and g.sent_params["dst"] == 1

    for action in ("queue_swap", "queue_move"):
        lua = fresh()
        ok, err = call(lua, action, execute=True, city_id=7, from_index=1, to_index=1)
        assert not ok and err == "SAME_INDEX"
        ok, err = call(lua, action, execute=True, city_id=7, from_index=0, to_index=5)
        assert not ok and err == "INDEX_OUT_OF_RANGE"
        assert lua.globals().sent == 0


# ---------------------------------------------------------------- reading / guards
def test_reading_is_side_effect_free_even_without_state():
    lua = fresh()
    for action, fields in [
        ("choose_artifact", {"player_id": 2}),
        ("add_belief", {"belief": "BELIEF_TITHE"}),
        ("queue_append", {"city_id": 7, "item": "UNIT_WARRIOR"}),
        ("queue_remove", {"city_id": 7, "index": 0}),
    ]:
        ok, err = call(lua, action, reading=True, **fields)
        assert ok, (action, err)
    assert lua.globals().sent == 0
    # Unknown action only reports in reading mode; preview refuses it.
    ok, err = call(lua, "not_an_action", reading=True)
    assert ok, err
    assert "decisions.action_recognized=false" in records(lua)
    ok, err = call(lua, "not_an_action", execute=True)
    assert not ok and err == "UNKNOWN_ACTION"
    assert lua.globals().sent == 0


@pytest.mark.parametrize("change,expected", [
    ("state.paused = true", "GAME_PAUSED"),
    ("state.busy = true", "GAME_BUSY"),
])
def test_global_guards_block_dispatch(change, expected):
    lua = fresh()
    lua.execute(change)
    ok, err = call(lua, "queue_remove", execute=True, city_id=7, index=1)
    assert not ok and err == expected
    assert lua.globals().sent == 0
