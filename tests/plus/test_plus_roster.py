"""No game, HTTP, or Tuner; optional execution under the local Lua 5.3 fixture."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
from civ_mcp.plus.plus_roster import TOOLS, dispatch
from lupa.lua53 import LuaRuntime

GAME = dict(phase='PLAYER_TURN', player=0, turn=17, boot='ordinary-boot')
ROSTER, REACH = 'get_movable_units', 'get_unit_reach'
BASE = ['OBS|player|number|0', 'OBS|turn|number|17', 'OBS|probe_boot|string|ordinary-boot']


class Contract(unittest.TestCase):
    def test_schema_and_strict_inputs(self):
        self.assertEqual({t['name'] for t in TOOLS}, {ROSTER, REACH})
        api = Mock()
        for name, args in [(ROSTER, {'include_exhausted': 0}), (ROSTER, {'player': 1}),
                           ('get_legal_actions', {}), (REACH, {}), (REACH, {'unit_id': True}),
                           (REACH, {'unit_id': 1, 'target_x': 1}), (REACH, {'unit_id': '1;return'}),
                           (REACH, {'unit_id': 2**31}), (REACH, {'unit_id': 1, 'target_x': -1, 'target_y': 0})]:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                dispatch(name, args, api)
        self.assertFalse(api.mock_calls)

    def test_no_turn_or_world_mixing(self):
        api = Mock()
        api.lua.return_value = BASE + ['OBS|count|number|0']
        for sessions in ([GAME, dict(GAME, boot='different')], [GAME, dict(GAME, player=1)],
                         [GAME, dict(GAME, turn=18), dict(GAME, turn=19)]):
            api.session.side_effect = sessions
            with self.assertRaises(ValueError):
                dispatch(ROSTER, {}, api)
        api.session.side_effect = None
        api.session.return_value = GAME
        api.lua.return_value = BASE + ['OBS|count|number|1']
        with self.assertRaises(ValueError):
            dispatch(ROSTER, {}, api)
        api.lua.return_value = BASE + ['OBS|count|number|0']
        self.assertEqual(dispatch(ROSTER, {}, api)['units'], [])

    def test_read_only_and_optional_values(self):
        api = Mock()
        api.session.return_value = GAME
        api.lua.return_value = BASE + ['OBS|unit_id|number|65536', 'OBS|x|number|0', 'OBS|y|number|0',
                                      'OBS|moves|number|1.5', 'OBS|path_status|string|reach_unavailable']
        result = dispatch(REACH, {'unit_id': 65536}, api)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['moves'], 1.5)
        self.assertIsNone(result['landing'])
        self.assertEqual(api.session.call_count, 2)
        self.assertEqual(api.lua.call_args.kwargs, {'state': 'InGame'})
        self.assertNotRegex(api.lua.call_args.args[0], r'\b(Request|Set|Change|Finish|Restore)[A-Z]|---END---|% 65536')

    def test_discard_partial_unit_and_mismatched_probe(self):
        api = Mock()
        api.session.return_value = GAME
        for records in (['OBS|count|number|1', 'OBS|units.1.unit_id|number|65537'],
                        ['OBS|probe_boot|string|other-boot', 'OBS|count|number|0']):
            api.lua.return_value = BASE + records
            with self.assertRaises(ValueError):
                dispatch(ROSTER, {}, api)


_FIXTURE = '''
Game={GetLocalPlayer=function() return 0 end, GetCurrentGameTurn=function() return 17 end}
GameConfiguration={GetValue=function() return 'ordinary-boot' end}
GameInfo={Units={[1]={UnitType='UNIT_BUILDER'}}, UnitCommands={UNITCOMMAND_STOP_AUTOMATION={Hash=33}}}
ActivityTypes={ACTIVITY_AWAKE=0,ACTIVITY_SLEEP=1,ACTIVITY_HOLD=2}
UI={IsGameCoreBusy=function() return false end}
function make(id,moves,activity)
    local u={id=id,moves=moves,activity=activity}
    function u:GetID() return self.id end
    function u:GetUnitType() return 1 end
    function u:GetX() return 0 end
    function u:GetY() return 0 end
    function u:GetMovesRemaining() return self.moves end
    function u:GetMaxDamage() return 100 end
    function u:GetDamage() return 12 end
    function u:GetAttacksRemaining() return 0 end
    function u:GetBuildCharges() return 3 end
    function u:GetFormationUnitCount() return 2 end
    function u:IsReadyToMove() return self.activity==0 and self.moves>0 end
    function u:HasMovedIntoZOC() return self.zoc end
    return u
end
units={make(65536,2,0),make(65537,0,0),make(65538,2,1),make(65539,2,2),make(65540,2,0),make(65541,2,0)}
units[5].auto=true; units[6].queue=0
function units:Members() return ipairs(self) end
Players={[0]={GetUnits=function() return units end}}
hidden={[4]=true}
PlayersVisibility={[0]={IsVisible=function(self,x,y) return not hidden[x+y*5] end}}
function plot(i)
    return {GetIndex=function() return i end, GetX=function() return i%5 end, GetY=function() return i//5 end}
end
Map={GetGridSize=function() return 5,2 end,GetPlotByIndex=plot,GetPlot=function(x,y) return plot(x+y*5) end}
route={plots={0,1,2,3},turns={0,1,1,2}}
path_calls=0; reach_calls=0
UnitManager={
    GetActivityType=function(u) return u.activity end,
    CanStartCommand=function(u,h,loose) assert(h==33 and loose==false);return u.auto==true end,
    GetQueuedDestination=function(u) return u.queue end,
    GetReachableMovement=function(u) reach_calls=reach_calls+1;return {0,1,2,2,4} end,
    GetMoveToPathEx=function(u,i) path_calls=path_calls+1;return route end
}
'''


@unittest.skipIf(LuaRuntime is None, 'optional lupa.lua53 not installed')
class Dynamic(unittest.TestCase):
    def setUp(self):
        self.vm = LuaRuntime()
        self.vm.execute(_FIXTURE)
        self.api = Mock()
        self.api.session.return_value = GAME
        self.api.lua.side_effect = self.lua

    def lua(self, code, state):
        self.assertEqual(state, 'InGame')
        lines = []
        self.vm.globals().print = lines.append
        self.vm.execute(code)
        return lines

    def reach(self, x=3, uid=65536):
        args = {'unit_id': uid}
        if x is not None:
            args.update(target_x=x, target_y=0)
        result = dispatch(REACH, args, self.api)
        json.dumps(result, allow_nan=False)
        return result

    def test_local_roster(self):
        result = dispatch(ROSTER, {'include_exhausted': True}, self.api)
        self.assertEqual([u['status'] for u in result['units']],
                         ['ready', 'exhausted', 'sleeping', 'ordered', 'automated', 'ordered'])
        self.assertEqual(len(dispatch(ROSTER, {}, self.api)['units']), 5)
        unit, = dispatch(ROSTER, {'ready_only': True}, self.api)['units']
        self.assertEqual([unit[k] for k in ('unit_id', 'hp', 'build_charges', 'attacks_remaining', 'formation_count')],
                         [65536, 88, 3, 0, 2])
        self.assertIsNone(unit['formation_moves'])

    def test_turn_boundary_and_visibility(self):
        data = self.reach()
        self.assertEqual([data[k] for k in ('turn', 'player', 'boot', 'unit_id', 'x', 'y', 'moves')],
                         [17, 0, 'ordinary-boot', 65536, 0, 0, 2])
        self.assertEqual(data['reachable'], [{'x': 1, 'y': 0}, {'x': 2, 'y': 0}])
        self.assertFalse(data['target_reachable'])
        self.assertEqual(data['landing'], {'x': 2, 'y': 0})
        self.assertEqual([p['turn'] for p in data['path']], [0, 1, 1, 2])
        self.assertEqual(data['path_source'], 'UnitManager.GetMoveToPathEx')
        self.assertEqual(self.reach(0)['path_status'], 'at_target')
        self.assertEqual(self.reach(None)['path_status'], 'not_requested')
        self.assertIsNone(self.reach(4)['target_reachable'])
        self.assertEqual(self.vm.globals().path_calls, 1)
        self.vm.execute('hidden[2]=true')
        data = self.reach()
        self.assertEqual(data['path_status'], 'not_visible')
        self.assertEqual(data['path'], [])
        self.assertIsNone(data['landing'])

    def test_invalid_or_unconfirmed_paths(self):
        for change, status in [('route.plots[4]=2', 'invalid_path'), ('route.plots={}', 'no_path'),
                               ('route={plots={0,1,3},turns={1,1,1}}', 'unconfirmed_landing'),
                               ('route=nil', 'path_unavailable')]:
            self.vm.execute(change)
            data = self.reach()
            self.assertEqual(data['path_status'], status)
            self.assertIsNone(data['landing'])

    def test_direct_target_and_unavailable_visibility(self):
        self.vm.execute('route={plots={0,1,2},turns={1,1,1}}')
        data = self.reach(2)
        self.assertIs(data['target_reachable'], True)
        self.assertEqual(data['landing'], data['target'])
        self.vm.execute('PlayersVisibility=nil')
        data = self.reach(2)
        self.assertEqual(data['path_status'], 'visibility_unavailable')
        self.assertEqual(data['reachable'], [])
        self.assertIsNone(data['target_reachable'])
        self.assertEqual(self.vm.globals().path_calls, 1)

    def test_no_pathing_for_invalid_or_immobile_units(self):
        with self.assertRaises(ValueError):
            self.reach(uid=0)
        with self.assertRaises(ValueError):
            self.reach(5)
        self.assertEqual(self.reach(uid=65537)['path_status'], 'exhausted')
        self.vm.execute('units[1].zoc=true')
        self.assertEqual(self.reach()['path_status'], 'zoc')
        self.assertEqual(self.vm.globals().reach_calls, 0)


if __name__ == '__main__':
    unittest.main()
