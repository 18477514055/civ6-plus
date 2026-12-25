"""Tests for Lab 2.0 extended sandbox operations, scenarios, Lua 5.1 compat, and async start."""
from __future__ import annotations

import threading
import time
from unittest.mock import Mock, patch

import pytest

from civ_mcp import perspective
from civ_mcp.plus import civ6_mcp as m, plus_lab as lab, plus_lab_ext as ext


RUN = 'GC_PLUS_' + 'a' * 24

SAMPLE_EXT_STEPS = [
    {'action': 'tech_era', 'key': 'ERA_INDUSTRIAL'},
    {'action': 'civic_era', 'key': 'ERA_MEDIEVAL', 'player_id': 1},
    {'action': 'tech_with_prereqs', 'key': 'TECH_ECONOMICS'},
    {'action': 'civic_with_prereqs', 'key': 'CIVIC_FEUDALISM'},
    {'action': 'boost_tech', 'key': 'TECH_ASTROLOGY'},
    {'action': 'boost_civic', 'key': 'CIVIC_DRAMA_POETRY'},
    {'action': 'set_gold', 'amount': 0},
    {'action': 'all_resources', 'amount': 50},
    {'action': 'wmd', 'key': 'WMD_NUCLEAR_DEVICE', 'amount': 2},
    {'action': 'victory_points', 'key': 'SCIENCE', 'amount': 3},
    {'action': 'victory_points', 'key': 'DIPLOMATIC', 'amount': 2},
    {'action': 'found_city', 'x': 10, 'y': 12},
    {'action': 'place_district', 'city_id': 65536, 'key': 'DISTRICT_SPACEPORT', 'x': 11, 'y': 12, 'amount': 100},
    {'action': 'place_building', 'city_id': 65536, 'key': 'BUILDING_UNIVERSITY'},
    {'action': 'place_building', 'city_id': 65536, 'key': 'BUILDING_HANGING_GARDENS', 'x': 12, 'y': 12, 'amount': 100},
    {'action': 'set_city_damage', 'city_id': 65536, 'key': 'OUTER', 'amount': 50},
    {'action': 'set_loyalty', 'city_id': 65536, 'amount': 20},
    {'action': 'add_production', 'city_id': 65536, 'amount': 120},
    {'action': 'spawn_for_player', 'player_id': 63, 'key': 'UNIT_MAN_AT_ARMS', 'x': 14, 'y': 14},
    {'action': 'spawn_great_person', 'key': 'GREAT_PERSON_INDIVIDUAL_HYPATIA', 'x': 10, 'y': 12},
    {'action': 'gp_points', 'key': 'GREAT_PERSON_CLASS_SCIENTIST', 'amount': 500},
    {'action': 'kill_unit', 'unit_id': 131073, 'player_id': 1},
    {'action': 'set_unit_damage', 'unit_id': 131073, 'amount': 75},
    {'action': 'set_formation', 'unit_id': 131073, 'key': 'ARMY'},
    {'action': 'hero_tune', 'key': 'DISCOVER_NEXT'},
    {'action': 'hero_tune', 'key': 'LIFESPAN', 'unit_id': 1900551, 'amount': 30},
    {'action': 'hero_tune', 'key': 'CHARGES', 'unit_id': 1900551, 'amount': 3},
    {'action': 'reveal_map', 'key': 'REVEAL'},
    {'action': 'set_plot_resource', 'x': 10, 'y': 11, 'key': 'RESOURCE_SILK', 'amount': 1},
    {'action': 'set_plot_resource', 'x': 10, 'y': 11, 'key': 'NONE'},
    {'action': 'set_plot_improvement', 'x': 10, 'y': 11, 'key': 'IMPROVEMENT_MINE', 'pillaged': True},
    {'action': 'found_religion', 'player_id': 1, 'key': 'RELIGION_CATHOLICISM', 'beliefs': ['BELIEF_FEED_THE_WORLD']},
    {'action': 'convert_city', 'city_id': 65536, 'key': 'RELIGION_CATHOLICISM'},
    {'action': 'diplomacy_setup', 'key': 'MEET_ALL'},
    {'action': 'diplomacy_setup', 'key': 'WAR', 'player_id': 1},
    {'action': 'diplomacy_setup', 'key': 'FRIENDSHIP', 'player_id': 2},
    {'action': 'diplomacy_setup', 'key': 'SCORE', 'player_id': 1, 'amount': -50},
    {'action': 'diplomacy_setup', 'key': 'FORCE_TRADE', 'player_id': 2},
    {'action': 'grant_city_state_envoys', 'player_id': 12, 'amount': 6},
    {'action': 'trigger_event', 'key': 'RANDOM_EVENT_FLOOD_MAJOR', 'x': 10, 'y': 12},
]


@pytest.fixture
def lua51():
    return pytest.importorskip('lupa.lua51').LuaRuntime()


def test_every_extended_lab_op_compiles_under_lua51(lua51):
    covered = {s['action'] for s in SAMPLE_EXT_STEPS}
    assert covered == set(ext.EXT_SPECS), f'Missing samples: {set(ext.EXT_SPECS) - covered}'
    for step in SAMPLE_EXT_STEPS:
        code = lab.script(step, turn=5)
        lua51.compile(code)


def test_lab_catalog_and_scenarios_and_perspective_gate(lua51, tmp_path):
    cat = lab.dispatch('lab_catalog', {}, None)
    assert len(cat['actions']) == len(lab.OPS) + len(ext.EXT_SPECS)
    assert cat['max_steps'] == 60
    assert set(cat['scenarios']) == set(ext.SCENARIOS)

    # Player perspective must block lab_scenario just like other lab_* tools.
    assert perspective.restricted('lab_scenario', {'mode': 'list'}) is True

    listing = lab.dispatch('lab_scenario', {'mode': 'list'}, None)
    assert set(listing['scenarios']) == set(ext.SCENARIOS)

    api = Mock(data=tmp_path)
    api.require_lab.return_value = {'run': RUN, 'turn': 1, 'phase': 'PLAYER_TURN'}

    scenario_params = {
        'era_sandbox': {'era': 'ERA_INDUSTRIAL'},
        'combat_siege': {'x': 10, 'y': 10, 'enemy_x': 12, 'enemy_y': 10},
        'religion_multi': {'ai_player_id': 1, 'city_id': 65536},
        'space_race': {'city_id': 65536, 'x': 11, 'y': 10},
        'great_people_heroes': {'x': 10, 'y': 10},
        'economy_monopoly': {'x': 10, 'y': 10, 'resource': 'RESOURCE_SILK'},
    }
    for name, params in scenario_params.items():
        plan = lab.dispatch('lab_scenario', {'mode': 'prepare', 'run': RUN, 'scenario': name, 'params': params}, api)
        assert plan['status'] == 'PREVIEW' and plan['scenario'] == name and len(plan['steps']) >= 3
        for step in plan['steps']:
            lua51.compile(lab.script(step, turn=1))


def test_key_extended_ops_roundtrip_under_lua51(lua51):
    lua51.execute(
        '''
        local function iterList(t)
            local i = 0
            return function() i = i + 1; return t[i] end
        end
        ownedTechs = {[1] = true}
        ownedCivics = {}
        cityReligion = -1
        aiReligion = -1
        met = {}
        envoys = {[12] = 0}
        districts = {}
        buildings = {}
        goldVal = 100
        Game = {
            GetCurrentGameTurn = function() return 10 end,
            GetLocalPlayer = function() return 0 end,
            GetReligion = function()
                return {
                    FoundReligion = function(_, p, r) aiReligion = r end,
                    AddBeliefHash = function() end,
                }
            end,
        }
        GameInfo = {
            Eras = {ERA_ANCIENT = {Index = 0}, ERA_CLASSICAL = {Index = 1}, ERA_MEDIEVAL = {Index = 2}},
            Technologies = setmetatable({
                TECH_MINING = {Index = 1, EraType = "ERA_ANCIENT", Repeatable = false},
                TECH_BRONZE = {Index = 2, EraType = "ERA_ANCIENT", Repeatable = false},
                TECH_IRON = {Index = 3, EraType = "ERA_CLASSICAL", Repeatable = false},
                TECH_FUTURE = {Index = 4, EraType = "ERA_MEDIEVAL", Repeatable = true},
            }, {
                __call = function(t)
                    return iterList({t.TECH_MINING, t.TECH_BRONZE, t.TECH_IRON, t.TECH_FUTURE})
                end
            }),
            TechnologyPrereqs = function()
                return iterList({
                    {Technology = "TECH_IRON", PrereqTech = "TECH_BRONZE"},
                    {Technology = "TECH_BRONZE", PrereqTech = "TECH_MINING"},
                })
            end,
            Districts = {DISTRICT_SPACEPORT = {Index = 20}},
            Buildings = {BUILDING_UNIVERSITY = {Index = 30}},
            Religions = {RELIGION_CATHOLICISM = {Index = 5}},
            Beliefs = {BELIEF_FEED_THE_WORLD = {Index = 9, Hash = 999}},
        }
        Map = {
            GetPlot = function(x, y)
                return {GetX = function() return x end, GetY = function() return y end, GetIndex = function() return x * 100 + y end}
            end,
            GetPlotCount = function() return 4 end,
        }
        PlayersVisibility = {[0] = {ChangeVisibilityCount = function() end}}
        local cityObj = {
            GetID = function() return 65536 end,
            GetX = function() return 10 end,
            GetY = function() return 10 end,
            GetDistricts = function()
                return {Members = function() return ipairs(districts) end}
            end,
            GetBuildings = function()
                return {HasBuilding = function(_, idx) return buildings[idx] == true end}
            end,
            GetBuildQueue = function()
                return {
                    CreateIncompleteDistrict = function(_, idx) districts[#districts + 1] = {GetType = function() return idx end} end,
                    CreateIncompleteBuilding = function(_, idx) buildings[idx] = true end,
                }
            end,
            GetReligion = function()
                return {
                    GetMajorityReligion = function() return cityReligion end,
                    SetAllCityToReligion = function(_, idx) cityReligion = idx end,
                }
            end,
        }
        local p0 = {
            IsHuman = function() return true end,
            IsAlive = function() return true end,
            GetTechs = function()
                return {
                    HasTech = function(_, idx) return ownedTechs[idx] == true end,
                    SetTech = function(_, idx, v) ownedTechs[idx] = v end,
                }
            end,
            GetTreasury = function()
                return {
                    GetGoldBalance = function() return goldVal end,
                    SetGoldBalance = function(_, v) goldVal = v end,
                }
            end,
            GetCities = function() return {Members = function() return ipairs({cityObj}) end} end,
            GetDiplomacy = function()
                return {
                    HasMet = function(_, pid) return met[pid] == true end,
                    SetHasMet = function(_, pid) met[pid] = true end,
                }
            end,
            GetInfluence = function()
                return {
                    GetTokensReceived = function(_, pid) return envoys[pid] or 0 end,
                    GiveFreeTokenToPlayer = function(_, pid) envoys[pid] = (envoys[pid] or 0) + 1 end,
                }
            end,
        }
        local p1 = {
            IsHuman = function() return false end,
            IsAlive = function() return true end,
            GetReligion = function() return {GetReligionTypeCreated = function() return aiReligion end} end,
        }
        local p12 = {IsHuman = function() return false end, IsAlive = function() return true end}
        Players = {[0] = p0, [1] = p1, [12] = p12}
        '''
    )

    def run_step(step):
        out = []
        lua51.globals().print = lambda *a: out.append('\t'.join(str(x) for x in a))
        lua51.execute(lab.script(step, turn=10))
        return lab.classify(step, out)

    r1 = run_step({'action': 'tech_with_prereqs', 'key': 'TECH_IRON'})
    assert r1['status'] == 'OBSERVED' and r1['before'] == 'false' and r1['after'] == 'true'
    assert lua51.globals().ownedTechs[2] is True and lua51.globals().ownedTechs[3] is True

    r2 = run_step({'action': 'set_gold', 'amount': 0})
    assert r2['status'] == 'OBSERVED' and r2['after'] == '0'

    r3 = run_step({'action': 'place_district', 'city_id': 65536, 'key': 'DISTRICT_SPACEPORT', 'x': 11, 'y': 10, 'amount': 100})
    assert r3['status'] == 'OBSERVED' and r3['after'] == 'true'

    r4 = run_step({'action': 'place_building', 'city_id': 65536, 'key': 'BUILDING_UNIVERSITY'})
    assert r4['status'] == 'OBSERVED' and r4['after'] == 'true'

    r5 = run_step({'action': 'found_religion', 'player_id': 1, 'key': 'RELIGION_CATHOLICISM', 'beliefs': ['BELIEF_FEED_THE_WORLD']})
    assert r5['status'] == 'OBSERVED' and r5['after'] == '5'

    r6 = run_step({'action': 'convert_city', 'city_id': 65536, 'key': 'RELIGION_CATHOLICISM'})
    assert r6['status'] == 'OBSERVED' and r6['after'] == '5'

    r7 = run_step({'action': 'diplomacy_setup', 'key': 'MEET_ALL'})
    assert r7['status'] == 'OBSERVED' and r7['before'] == '0' and r7['after'] == '2'

    r8 = run_step({'action': 'grant_city_state_envoys', 'player_id': 12, 'amount': 6})
    assert r8['status'] == 'OBSERVED' and r8['before'] == '0' and r8['after'] == '6'


def test_civ6_start_game_async_ticket_flow(monkeypatch):
    gate = threading.Event()

    def fake_start(cfg=None, force=False, timeout=200, *, lab=False, preset=None):
        gate.wait(timeout=3)
        return {'phase': 'READY', 'boot': 'b' * 24, 'run': RUN if lab else '0', 'sealed': True}

    monkeypatch.setattr(m, 'start_game', fake_start)
    monkeypatch.setattr(m, 'resolve', lambda cfg, preset: {'dryRun': True, 'game': {}})
    monkeypatch.setattr(m.plus_mode, 'require_developer', lambda _: None)
    monkeypatch.setattr(m.modes, 'preflight', lambda *a, **kw: None)
    monkeypatch.setattr(m.boot, 'verify_xml', lambda *a, **kw: None)
    monkeypatch.setattr(m, '_game_running', lambda: False)
    with patch.object(m.EXE_DX12.__class__, 'is_file', return_value=True):
        started = m.start_game_dispatch({'lab': True, 'async_mode': True, 'timeout': 300})
        assert started['phase'] == 'STARTING' and started['lab'] is True
        assert m.reply('civ6_start_game', started)['isError'] is False
        ticket = started['ticket']
        # Polling ticket while running should return STARTING without blocking or erroring
        polled = m.start_game_dispatch({'ticket': ticket})
        assert polled['phase'] == 'STARTING'
        gate.set()
        for _ in range(50):
            polled = m.start_game_dispatch({'ticket': ticket})
            if polled['phase'] != 'STARTING':
                break
            time.sleep(0.02)
        assert polled['phase'] == 'READY' and polled['ok'] is True and polled['run'] == RUN

    with pytest.raises(ValueError):
        m.start_game_dispatch({'ticket': '0' * 32})
