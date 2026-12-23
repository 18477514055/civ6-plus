"""Exercise both live probes in an in-memory Lua world, without a game or archive."""
import io
import json
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw

from civ_mcp import preferences
from civ_mcp.plus import plus_map as maps


SESSION = dict(boot='ab' * 12, player=0, turn=7, phase='PLAYER_TURN',
               human=True, multiplayer=False, hotseat=False)


@pytest.fixture
def omni():
    token = preferences.VIEW.set('omniscient')
    try:
        yield
    finally:
        preferences.VIEW.reset(token)


def test_independent_schema_and_default_denial():
    assert [t['name'] for t in maps.TOOLS] == ['get_map_view']
    old = maps.TOOLS[0]['inputSchema']['properties']
    assert old['perspective']['enum'] == ['player', 'replay']
    assert maps.OMNI_TOOL['name'] == 'get_omniscient_map'
    schema = maps.OMNI_TOOL['inputSchema']
    assert schema['additionalProperties'] is False
    assert set(schema['properties']) == set(old) - {'perspective', 'turn', 'run_id', 'compare_yields'}
    assert '己方' in old['layers']['description']
    api = Mock()
    with pytest.raises(ValueError, match='玩家视角'):
        maps.omniscient({}, api)
    with pytest.raises(ValueError):
        maps.dispatch('get_omniscient_map', {}, api)
    with pytest.raises(ValueError):
        maps.dispatch('get_map_view', {'perspective': 'omniscient'}, api)
    assert not api.mock_calls


@pytest.mark.parametrize('args', [dict(perspective='player'), dict(turn=7), dict(run_id='x'),
                                  dict(compare_yields=False), dict(radius=1), dict(layers=['core']),
                                  dict(include_tiles=1), dict(boot='x')])
def test_no_legacy_or_unvalidated_options(omni, args):
    api = Mock()
    with pytest.raises(ValueError):
        maps.omniscient(args, api)
    assert not api.mock_calls


@pytest.mark.parametrize('change', [dict(boot=None), dict(boot="x'"), dict(turn=True), dict(player=None),
                                    dict(phase='LOADING'), dict(human=1), dict(human=False),
                                    dict(multiplayer=True), dict(hotseat=True), dict(hotseat=0),
                                    dict(multiplayer=None)])
def test_requires_known_single_player_before_probe(omni, change):
    api = Mock()
    api.session.return_value = SESSION | change
    with pytest.raises(ValueError, match='单人'):
        maps.omniscient({}, api)
    api.lua.assert_not_called()


@pytest.mark.parametrize('change', [dict(boot='c'*24), dict(turn=8), dict(phase='AI_TURN'),
                                    dict(player=1), dict(human=False), dict(multiplayer=0),
                                    dict(hotseat=None)])
def test_postcheck_discards_changed_or_ambiguous_world(omni, change):
    api = Mock()
    api.session.side_effect = [SESSION, SESSION | change]
    api.lua.return_value = ['MH|7|0|1|1', 'MV|V|0|1|0|-1|-|-1|-1|-1|0|-', 'MF|7|0|1']
    with pytest.raises(ValueError):
        maps.omniscient({}, api)
    api.lua.assert_called_once()
    assert api.session.call_count == 2


@pytest.mark.parametrize('rows', [['MH|7|0|1|1', 'MF|7|0|0'],
                                  ['MH|7|0|1|1', 'MV|R|0', 'MF|7|0|1'],
                                  ['MH|7|0|1|1', 'MF|8|0|0']])
def test_no_partial_or_fogged_omniscient_result(omni, rows):
    api = Mock()
    api.session.return_value = SESSION
    api.lua.return_value = rows
    with pytest.raises(ValueError):
        maps.omniscient({}, api)
    api.lua.assert_called_once()


WORLD = r'''
local function constant(v) return function() return v end end
Game={GetLocalPlayer=constant(0),GetCurrentGameTurn=constant(7)}
GameConfiguration={GetValue=constant(string.rep('ab',12)),
                   IsAnyMultiplayer=constant(false),IsHotseat=constant(false)}
Players={[0]={IsHuman=constant(true),IsTurnActive=constant(true),
    GetDiplomacy=constant({IsAtWarWith=function(self,pid) return pid==9 end,HasMet=constant(true)}),
    GetResources=constant({IsResourceVisible=constant(false)})}}
PlayersVisibility={[0]={IsRevealed=function(self,x,y) return x>=1 end,
                        IsVisible=function(self,x,y) return x>=2 end,
                        IsUnitVisible=function(self,u) return u:GetOwner()==0 end}}
GameInfo={Resources={[0]={ResourceType='RESOURCE_URANIUM',Hash=33,PrereqTech='TECH_UNSEEN'}},
          Units={[0]={UnitType='UNIT_SCOUT'},[1]={UnitType='UNIT_SUBMARINE'}}}
reads={}
Map={GetGridSize=function() return 4,1 end, GetPlot=function(x,y)
    reads[#reads+1]=x
    return {GetTerrainType=constant(x),GetOwner=constant(x==2 and 0 or 9),
            GetRouteType=constant(-1),GetResourceType=constant(0),GetFeatureType=constant(1),
            GetDistrictType=constant(-1),GetImprovementType=constant(1),IsRiver=constant(true),
            GetYield=function(self,j) return x+j end}
end}
local function unit(pid,dead)
    return {GetOwner=constant(pid),GetType=constant(pid==0 and 0 or 1),IsDelayedDeath=constant(dead)}
end
MapLayers={ANY=0}
Units={GetUnitsInPlotLayerID=function(x,y,layer)
    if x==2 then return {unit(0,false),unit(9,false),unit(9,true)} end
    return {unit(9,false)}
end}
Cities={GetCityInPlot=function(x,y)
    local owner=x==2 and 0 or 9
    local routes={}
    if x==2 then routes={{DestinationCityPlayer=9,DestinationCityID=1},
                         {DestinationCityPlayer=9,DestinationCityID=3}} end
    if x==1 then routes={{DestinationCityPlayer=0,DestinationCityID=2}} end
    return {GetID=constant(x),GetOwner=constant(owner),GetPopulation=constant(x+1),
            GetName=constant('Town '..x),GetTrade=constant({GetOutgoingRoutes=constant(routes)})}
end}
'''


@pytest.fixture
def resident():
    vm = pytest.importorskip('lupa.lua53').LuaRuntime()
    vm.execute(WORLD)
    api = Mock(spec=['lua', 'session'])
    api.session.return_value = SESSION

    def lua(code, state):
        lines = []
        vm.globals().print = lines.append
        vm.execute(code)
        return lines

    api.lua.side_effect = lua
    return api, vm


def test_omniscient_live_without_lab_or_visibility(omni, resident, monkeypatch):
    api, vm = resident
    vm.execute('PlayersVisibility=nil')
    titles = []
    draw_text = ImageDraw.ImageDraw.text

    def collect(self, xy, text, *args, **kwargs):
        titles.append(text)
        return draw_text(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, 'text', collect)
    result = maps.omniscient(dict(include_tiles=True, layers=list(maps.BASE + maps.LIVE)), api)
    assert any(title.startswith('OMNISCIENT LIVE') for title in titles)
    assert result['perspective'] == 'omniscient' and result['omniscient'] is True
    assert result['boot'] == SESSION['boot'] and result['turn'] == 7
    assert result['visibility'] == {'omniscient': 4}
    assert [c['name'] for c in result['cities']] == [f'Town {i}' for i in range(4)]
    assert [u['pid'] for u in result['units']] == [9, 9, 0, 9, 9]
    assert result['units'][0]['hostile'] is True
    assert all(t['resource'] == 'RESOURCE_URANIUM' for t in result['tiles'])
    assert result['tiles'][1]['yields']['gold'] == 3 and result['yields']['compared'] == 0
    assert len(result['trade']) == 3 and result['trade'][0] == dict(x=1, y=0, to=[2, 0])
    assert api.session.call_count == 2 and api.lua.call_count == 1
    assert api.lua.call_args.kwargs == {'state': 'InGame'}
    with Image.open(io.BytesIO(result.pop('_png'))) as image:
        assert image.format == 'PNG'
        image.verify()
    json.dumps(result, allow_nan=False)


def test_omni_local_radius_and_session_only_turn(omni, resident):
    api, vm = resident
    vm.execute('Game.GetCurrentGameTurn=nil; Players[0].IsTurnActive=function() return false end')
    api.session.return_value = SESSION | dict(phase='AI_TURN')
    m = maps.omniscient(dict(center_x=1, center_y=0, radius=0, markers=[dict(x=1, y=0)]), api)
    assert m['turn'] == 7 and m['warnings']
    assert len(m['tiles']) == 1 and m['tiles'][0]['x'] == 1
    assert m['units'][0]['type'] == 'UNIT_SUBMARINE' and m['cities'][0]['pid'] == 9
    assert list(vm.globals().reads.values()) == [1]


def test_lua_rechecks_single_player_before_reading_plots(omni, resident):
    api, vm = resident
    vm.execute('GameConfiguration.IsHotseat=function() return true end')
    with pytest.raises(pytest.importorskip('lupa.lua53').LuaError, match='session changed'):
        maps.omniscient({}, api)
    assert not list(vm.globals().reads.values())


def test_legacy_player_never_reads_fogged_plots_even_in_omni_context(omni, resident):
    api, vm = resident
    args = dict(layers=list(maps.BASE + maps.LIVE), include_tiles=True)
    maps.omniscient(args, api)
    vm.execute('reads={}')
    m = maps.dispatch('get_map_view', args, api)
    assert list(vm.globals().reads.values()) == [2, 3, 2, 3]  # InGame and GameCore_Tuner
    assert m['tiles'][:2] == [dict(x=0, y=0, visibility='unknown'), dict(x=1, y=0, visibility='revealed')]
    assert not any('resource' in t for t in m['tiles'])
    assert [u['pid'] for u in m['units']] == [0]
    assert [c['name'] for c in m['cities']] == ['Town 2', 'Town 3']
    assert m['trade'] == [dict(x=2, y=0, to=[3, 0])]
    assert m['yields']['compared'] == 2 and m['omniscient'] is False


def test_visible_plot_does_not_identify_unmet_owner_or_units(omni, resident):
    api, vm = resident
    vm.execute('PlayersVisibility[0].IsUnitVisible=function() return true end; '
               'Players[0]:GetDiplomacy().HasMet=function() return false end')
    args = dict(include_tiles=True)
    m = maps.dispatch('get_map_view', args, api)
    assert 'owner' not in m['tiles'][3]
    assert [u['pid'] for u in m['units']] == [0]
    assert [c['pid'] for c in m['cities']] == [0]
    full = maps.omniscient(args, api)
    assert full['tiles'][3]['owner'] == full['tiles'][3]['city']['pid'] == 9
    assert full['tiles'][3]['units'][0]['pid'] == 9
