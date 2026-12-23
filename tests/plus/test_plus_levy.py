"""MCP/tool layer -> /api/plus/levy -> resident LevyOrders -> in-memory Lua 5.3.

No live game, Tuner, real HTTP socket or filesystem writes. Exercise the actual
Expanded web_api.create_app route and the real MCP tools/call dispatcher.
"""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_plus_contract import World, LuaRuntime, BOOT, plus, Resident  # noqa: E402
from civ_mcp.plus import plus_levy

if LuaRuntime:
    from test_plus_contract import TestClient  # noqa: E402
    from civ_mcp.web_api import create_app
else:  # pragma: no cover - only when the local lua-test fixture is missing
    TestClient = None


ORDER = {'boot': BOOT, 'turn': 71, 'city_state_id': 3}

LEVY_FIXTURE = r'''
turn=71; balance=350.48; writes=0; hotseat=false; victory=-1; multi=false
ready=true; busy=false; cost=350; limit=15; counter=-1; met=true; alive=true
canLevy=true; noop=false; advance_on_levy=false
levy_calls=0; last_id=nil; last_op=nil; last_param=nil
Game={GetCurrentGameTurn=function()return turn end,GetWinningTeam=function()return victory end,
      GetLocalPlayer=function()return 0 end}
GameConfiguration={GetValue=function(k)
   if k=='CIV6_PLUS_BOOT' then return boot end
   if k=='GC_NATIVE_RUN' then return 'GC_PLUS_'..boot end
   return nil end,
 IsAnyMultiplayer=function()return multi end,IsHotseat=function()return hotseat end}
Locale={Lookup=function(s) return s end}
PlayerOperations={LEVY_MILITARY=77,PARAM_PLAYER_ONE=5}
GameInfo={Units={
 [1]={UnitType='UNIT_WARRIOR',FormationClass='FORMATION_CLASS_LAND_COMBAT'},
 [2]={UnitType='UNIT_BUILDER',FormationClass='FORMATION_CLASS_CIVILIAN'},
 [3]={UnitType='UNIT_ARCHER',FormationClass='FORMATION_CLASS_LAND_COMBAT'},
 [4]={UnitType='UNIT_MAN_AT_ARMS',FormationClass='FORMATION_CLASS_LAND_COMBAT'},
 [5]={UnitType='UNIT_BATTERING_RAM',FormationClass='FORMATION_CLASS_SUPPORT'}}}
local uid_counter=3000
local function mkunit(owner,x,y,typ,visible)
    uid_counter=uid_counter+1
    local u={owner=owner,orig=owner,x=x,y=y,typ=typ,hp=(typ==4 and 80 or 100),maxhp=100,moves=2,visible=visible,id=uid_counter}
    function u:GetID() return self.id end
    function u:GetOwner() return self.owner end
    function u:GetOriginalOwner() return self.orig end
    function u:GetX() return self.x end
    function u:GetY() return self.y end
    function u:GetType() return self.typ end
    function u:GetUnitType() return self.typ end
    function u:GetMovesRemaining() return self.moves end
    function u:GetMaxDamage() return self.maxhp end
    function u:GetDamage() return self.maxhp-self.hp end
    function u:GetName() return 'LOC_UNIT_'..self.id end
    function u:IsDelayedDeath() return self.dead==true end
    return u
end
own_units={mkunit(0,1,1,1,true),mkunit(0,2,1,2,true)}
cs3units={}
for i=1,4 do cs3units[#cs3units+1]=mkunit(3,10+i,10,4,true) end
cs3units[#cs3units+1]=mkunit(3,15,10,3,true)
cs3units[#cs3units+1]=mkunit(3,16,10,5,true)
cs3units[#cs3units+1]=mkunit(3,17,10,2,true)
cs3units[#cs3units+1]=mkunit(3,18,10,1,false)
cs5units={mkunit(5,20,20,1,true)}
local p={}
function p:GetID() return 0 end
function p:IsTurnActive() return ready end
function p:IsHuman() return true end
function p:IsAlive() return true end
function p:GetTreasury() return self end
function p:GetGoldBalance() return balance end
function p:ChangeGoldBalance(n) balance=balance+n;writes=writes+1 end
function p:GetInfluence() return self end
function p:CanLevyMilitary(id) return id==3 and canLevy and counter<0 end
function p:GetLevyMilitaryCost(id) return cost end
function p:GetDiplomacy() return self end
function p:HasMet(id) return met and id==3 end
function p:IsAtWarWith(id) return false end
function p:GetUnits() return {Members=function() return ipairs(own_units) end} end
function p:GetCities() return {Members=function() return ipairs({}) end} end
local cs3={}
function cs3:GetID() return 3 end
function cs3:IsAlive() return alive end
function cs3:GetInfluence() return self end
function cs3:CanReceiveInfluence() return true end
function cs3:GetLevyTurnLimit() return limit end
function cs3:GetLevyTurnCounter() return counter end
function cs3:GetSuzerain() return -1 end
function cs3:GetUnits() return {Members=function() return ipairs(cs3units) end} end
local cs5={}
function cs5:GetID() return 5 end
function cs5:IsAlive() return true end
function cs5:GetInfluence() return self end
function cs5:CanReceiveInfluence() return true end
function cs5:GetLevyTurnLimit() return 15 end
function cs5:GetLevyTurnCounter() return -1 end
function cs5:GetSuzerain() return -1 end
function cs5:GetUnits() return {Members=function() return ipairs(cs5units) end} end
Players={[0]=p,[3]=cs3,[5]=cs5}
PlayerManager={GetAliveMinors=function() return {cs3,cs5} end}
PlayerConfigurations={[0]={GetCivilizationShortDescription=function() return 'Rome' end},
 [3]={GetCivilizationShortDescription=function() return 'Lahore' end},
 [5]={GetCivilizationShortDescription=function() return 'Unmet' end}}
PlayersVisibility={[0]={IsVisible=function() return true end,IsUnitVisible=function(self,u) return u.visible end}}
UI={CanEndTurn=function() return true end,IsInFrontEnd=function() return false end,
    IsGameCoreBusy=function() return busy end,
    RequestPlayerOperation=function(id,op,params)
       levy_calls=levy_calls+1;last_id=id;last_op=op
       last_param=params and params[PlayerOperations.PARAM_PLAYER_ONE]
       if noop then return end
       balance=balance-cost;counter=0
       for _,u in ipairs(cs3units) do
          if u.owner==3 and u.typ~=2 then u.owner=0;u.orig=3;u.moves=0;table.insert(own_units,u) end
       end
       if advance_on_levy then turn=turn+1 end
    end}
'''


def make_app(world):
    from types import SimpleNamespace
    return create_app(SimpleNamespace(conn=world))


class ToolContract(unittest.TestCase):
    """Pure tool-layer checks; no Lua runtime or HTTP needed."""

    def test_schema_and_strict_inputs(self):
        self.assertEqual({t['name'] for t in plus_levy.TOOLS}, {'get_levy_options', 'levy_military'})
        options = next(t for t in plus_levy.TOOLS if t['name'] == 'get_levy_options')
        self.assertEqual(options['inputSchema']['properties'], {})
        self.assertEqual(options['inputSchema']['required'], [])
        self.assertFalse(options['inputSchema']['additionalProperties'])
        levy = next(t for t in plus_levy.TOOLS if t['name'] == 'levy_military')
        self.assertFalse(levy['inputSchema']['additionalProperties'])
        self.assertEqual(set(levy['inputSchema']['properties']),
                         {'boot', 'turn', 'city_state_id', 'confirm', 'ticket'})
        api = Mock()
        bad = [
            ('get_levy_options', {'x': 1}),
            ('levy_military', {}),
            ('levy_military', {'boot': BOOT, 'turn': 71}),
            ('levy_military', {'boot': 'bad', 'turn': 71, 'city_state_id': 3}),
            ('levy_military', {'boot': BOOT, 'turn': True, 'city_state_id': 3}),
            ('levy_military', {'boot': BOOT, 'turn': 71, 'city_state_id': '3'}),
            ('levy_military', {'boot': BOOT, 'turn': 71, 'city_state_id': 3, 'confirm': 1}),
            ('levy_military', {'boot': BOOT, 'turn': 71, 'city_state_id': 3, 'extra': 1}),
            ('levy_military', {'ticket': 'zz'}),
            ('levy_military', {'ticket': '0' * 32, 'boot': BOOT}),
            ('levy_military', {'ticket': '0' * 32, 'confirm': 'yes'}),
            ('levy_military', {'ticket': '0' * 32, 'confirm': True, 'turn': 71}),
            ('execute_unit_order', {'ticket': '0' * 32, 'confirm': True}),
        ]
        for name, args in bad:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                plus_levy.dispatch(name, args, api)
        self.assertFalse(api.mock_calls)
        self.assertFalse(api.request.called)

    def test_preview_confirm_ticket_receipt_mapping(self):
        api = Mock()
        ticket = 'a' * 32
        plan = {'ok': True, 'status': 'PREVIEW', 'ticket': ticket, 'order': dict(ORDER), 'before': {'cost': 350}}
        done = {'ok': True, 'status': 'LEVIED', 'ticket': ticket, 'order': dict(ORDER)}
        api.request.return_value = {'ok': True, 'status': 'OPTIONS', 'city_states': []}
        self.assertEqual(plus_levy.dispatch('get_levy_options', {}, api)['status'], 'OPTIONS')
        api.request.assert_called_once_with('/api/plus/levy', {'mode': 'options'})

        # Default: explicit preview only.
        api.request.reset_mock()
        api.request.return_value = plan
        self.assertEqual(plus_levy.dispatch('levy_military', dict(ORDER), api), plan)
        api.request.assert_called_once_with('/api/plus/levy', {'mode': 'preview', 'order': ORDER})

        # confirm=true with order fields: preview first, then execute that exact ticket.
        api.request.reset_mock()
        api.request.side_effect = [plan, done]
        self.assertEqual(plus_levy.dispatch('levy_military', dict(ORDER, confirm=True), api), done)
        self.assertEqual([c.args for c in api.request.call_args_list], [
            ('/api/plus/levy', {'mode': 'preview', 'order': ORDER}),
            ('/api/plus/levy', {'mode': 'execute', 'ticket': ticket, 'confirm': True}),
        ])

        # ticket alone = receipt only; ticket + confirm=true = execute that ticket.
        api.request.reset_mock()
        api.request.side_effect = None
        api.request.return_value = done
        self.assertEqual(plus_levy.dispatch('levy_military', {'ticket': ticket}, api), done)
        api.request.assert_called_once_with('/api/plus/levy', {'mode': 'receipt', 'ticket': ticket})
        api.request.reset_mock()
        plus_levy.dispatch('levy_military', {'ticket': ticket, 'confirm': True}, api)
        api.request.assert_called_once_with('/api/plus/levy', {'mode': 'execute', 'ticket': ticket, 'confirm': True})

    def test_blocked_preview_is_not_executed_even_with_confirm(self):
        api = Mock()
        api.request.return_value = {'ok': False, 'status': 'BLOCKED', 'reason': 'NOT_LEVYABLE'}
        result = plus_levy.dispatch('levy_military', dict(ORDER, confirm=True), api)
        self.assertEqual(result['status'], 'BLOCKED')
        api.request.assert_called_once()

    def test_lost_execute_response_is_unknown_without_new_request(self):
        api = Mock()
        ticket = 'b' * 32
        api.request.side_effect = [TimeoutError('lost response after send')]
        result = plus_levy.dispatch('levy_military', {'ticket': ticket, 'confirm': True}, api)
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'OUTCOME_UNKNOWN')
        self.assertEqual(result['ticket'], ticket)
        self.assertIn('lost response after send', result['detail'])
        self.assertIn('不要重发', result['next'])
        api.request.assert_called_once_with('/api/plus/levy', {'mode': 'execute', 'ticket': ticket, 'confirm': True})

    def test_missing_route_hint_does_not_claim_sent(self):
        api = Mock()
        api.request.side_effect = RuntimeError('Expanded 404: {"detail":"Not Found"}')
        with self.assertRaises(RuntimeError) as ctx:
            plus_levy.dispatch('levy_military', dict(ORDER), api)
        self.assertIn('尚无征兵路由', str(ctx.exception))
        self.assertIn('未下令', str(ctx.exception))


@unittest.skipIf(LuaRuntime is None, 'requires Expanded venv and local Lua 5.3 fixture')
class LevyFlow(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.world.lua.execute(LEVY_FIXTURE)
        self.app = make_app(self.world)
        self.client = TestClient(self.app, client=('127.0.0.1', 111))
        self.addCleanup(self.client.close)
        self.api = Resident('.', lambda: True)

        def request(path, payload=None, timeout=25):
            response = self.client.get(path) if payload is None else self.client.post(path, json=payload)
            # Same receipt text shape as plus_api.Resident.request for non-200.
            if response.status_code != 200:
                raise RuntimeError(f'Expanded {response.status_code}: {response.text[:320]}')
            return response.json()

        self.api.request = request
        self.assertTrue({'levy_military', 'get_levy_options'} <= plus.DISPATCH.keys())
        ctx = patch.object(plus, 'API', self.api)
        ctx.start()
        self.addCleanup(ctx.stop)

    def call(self, name, **args):
        out = plus.handle({'method': 'tools/call', 'id': 1,
                           'params': {'name': name, 'arguments': args}})['result']
        raw = out['content'][0]['text']
        if raw.startswith('ERROR:'):
            self.assertTrue(out['isError'])
            raise RuntimeError(raw)
        return json.loads(raw)

    def test_options_are_read_only_and_only_met_city_states(self):
        result = self.call('get_levy_options')
        self.assertEqual(result['status'], 'OPTIONS')
        self.assertTrue(result['ok'])
        self.assertEqual(result['boot'], BOOT)
        self.assertEqual(result['turn'], 71)
        self.assertEqual(result['player'], 0)
        self.assertAlmostEqual(result['gold'], 350.48)
        self.assertEqual([cs['city_state_id'] for cs in result['city_states']], [3])
        cs = result['city_states'][0]
        self.assertEqual(cs['name'], 'Lahore')
        self.assertEqual(cs['cost'], 350)
        self.assertEqual(cs['turn_limit'], 15)
        self.assertTrue(cs['can_levy'])
        self.assertFalse(cs['levy_active'])
        self.assertEqual(cs['visible_military_count'], 6)
        self.assertEqual(sorted(u['unit_type'] for u in cs['visible_military']),
                         sorted(['UNIT_MAN_AT_ARMS'] * 4 + ['UNIT_ARCHER', 'UNIT_BATTERING_RAM']))
        self.assertNotIn(3009, {u['unit_id'] for u in cs['visible_military']})  # civilian builder hidden
        self.assertNotIn(3010, {u['unit_id'] for u in cs['visible_military']})  # fogged warrior hidden
        self.assertEqual(self.world.lua.eval('levy_calls'), 0)
        self.assertEqual(self.world.lua.eval('writes'), 0)
        self.assertAlmostEqual(self.world.lua.eval('balance'), 350.48)

    def test_explicit_preview_then_ticket_confirm_once_and_dedup(self):
        options = self.call('get_levy_options')
        boot, turn, csid = options['boot'], options['turn'], options['city_states'][0]['city_state_id']
        plan = self.call('levy_military', boot=boot, turn=turn, city_state_id=csid)
        self.assertEqual(plan['status'], 'PREVIEW', plan)
        self.assertTrue(plan['ok'])
        self.assertEqual(len(plan['ticket']), 32)
        self.assertEqual(plan['order'], {'boot': boot, 'turn': turn, 'city_state_id': csid})
        before = plan['before']
        self.assertEqual((before['cost'], before['turn_limit'], before['gold']), (350, 15, 350.48))
        self.assertEqual(before['visible_military_count'], 6)
        self.assertEqual(before['own_unit_count'], 2)
        self.assertEqual(self.world.lua.eval('levy_calls'), 0)
        self.assertAlmostEqual(self.world.lua.eval('balance'), 350.48)

        result = self.call('levy_military', ticket=plan['ticket'], confirm=True)
        self.assertEqual(result['status'], 'LEVIED', result)
        self.assertTrue(result['ok'])
        self.assertEqual(self.world.lua.eval('levy_calls'), 1)
        self.assertEqual(self.world.lua.eval('last_id'), 0)
        self.assertEqual(self.world.lua.eval('last_op'), 77)
        self.assertEqual(self.world.lua.eval('last_param'), 3)
        after = result['after']
        self.assertAlmostEqual(after['gold'], 0.48)
        self.assertAlmostEqual(result['before']['gold'], 350.48)
        self.assertTrue(after['levy_active'])
        self.assertFalse(after['can_levy'])
        self.assertEqual(after['own_unit_count'], 9)
        self.assertEqual(after['visible_military_count'], 0)
        gained = [u for u in after['own_units']
                  if u['unit_id'] not in {x['unit_id'] for x in result['before']['own_units']}]
        self.assertEqual(len(gained), 7)
        self.assertTrue(all(u['original_owner'] == 3 and u['moves'] == 0 for u in gained))

        again = self.call('levy_military', ticket=plan['ticket'], confirm=True)
        self.assertTrue(again['duplicate'])
        self.assertEqual(again['status'], 'LEVIED')
        self.assertEqual(self.world.lua.eval('levy_calls'), 1)
        receipt = self.call('levy_military', ticket=plan['ticket'])
        self.assertEqual(receipt, result)
        self.assertEqual(self.call('levy_military', ticket=plan['ticket']), result)
        self.assertEqual(self.world.lua.eval('levy_calls'), 1)

        after_options = self.call('get_levy_options')
        cs = after_options['city_states'][0]
        self.assertAlmostEqual(after_options['gold'], 0.48)
        self.assertFalse(cs['can_levy'])
        self.assertTrue(cs['levy_active'])
        self.assertEqual(cs['visible_military'], [])

    def test_confirm_true_with_order_fields_does_preview_and_one_execute(self):
        result = self.call('levy_military', boot=BOOT, turn=71, city_state_id=3, confirm=True)
        self.assertEqual(result['status'], 'LEVIED', result)
        self.assertTrue(result['ok'])
        self.assertEqual(result['order'], ORDER)
        self.assertEqual(result['before']['cost'], 350)
        self.assertEqual(result['before']['turn_limit'], 15)
        self.assertEqual(self.world.lua.eval('levy_calls'), 1)

    def test_confirm_false_defaults_to_preview_only(self):
        result = self.call('levy_military', boot=BOOT, turn=71, city_state_id=3, confirm=False)
        self.assertEqual(result['status'], 'PREVIEW')
        self.assertEqual(self.world.lua.eval('levy_calls'), 0)

    def test_stale_ticket_blocks_without_dispatch(self):
        plan = self.call('levy_military', **ORDER)
        self.world.lua.execute('turn=72')
        result = self.call('levy_military', ticket=plan['ticket'], confirm=True)
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(result['reason'], 'TURN_CHANGED')
        self.assertEqual(self.world.lua.eval('levy_calls'), 0)

    def test_price_change_between_preview_and_confirm_blocks(self):
        plan = self.call('levy_military', **ORDER)
        self.world.lua.execute('cost=400')
        result = self.call('levy_military', ticket=plan['ticket'], confirm=True)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(result['reason'], 'STALE_cost')
        self.assertEqual(self.world.lua.eval('levy_calls'), 0)

    def test_unmet_city_state_is_neither_listed_nor_previewed(self):
        options = self.call('get_levy_options')
        self.assertNotIn(5, [cs['city_state_id'] for cs in options['city_states']])
        result = self.call('levy_military', boot=BOOT, turn=71, city_state_id=5)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(result['reason'], 'CITY_STATE_NOT_MET')
        self.assertEqual(self.world.lua.eval('levy_calls'), 0)

    def test_route_contract_unknown_ticket_is_400(self):
        self.assertEqual(self.client.post('/api/plus/levy',json={'mode':'options'},headers={'Origin':'https://example.org'}).status_code,403)
        with self.assertRaises(RuntimeError) as ctx:
            self.call('levy_military', ticket='0' * 32)
        self.assertIn('Expanded 400:', str(ctx.exception))
        self.assertEqual(self.world.lua.eval('levy_calls'), 0)

    def test_lost_http_response_after_execute_returns_unknown_and_is_not_replayed(self):
        plan = self.call('levy_military', **ORDER)
        original = self.api.request

        def lossy(path, payload=None, timeout=25):
            response = original(path, payload, timeout)
            if isinstance(payload, dict) and payload.get('mode') == 'execute':
                raise TimeoutError('lost HTTP response after send')
            return response

        self.api.request = lossy
        result = self.call('levy_military', ticket=plan['ticket'], confirm=True)
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'OUTCOME_UNKNOWN')
        self.assertEqual(result['ticket'], plan['ticket'])
        self.assertIn('lost HTTP response after send', result['detail'])
        self.assertEqual(self.world.lua.eval('levy_calls'), 1)
        self.assertAlmostEqual(self.world.lua.eval('balance'), 0.48)

        self.api.request = original
        receipt = self.call('levy_military', ticket=plan['ticket'])
        self.assertEqual(receipt['status'], 'LEVIED')
        self.assertTrue(receipt['ok'])
        again = self.call('levy_military', ticket=plan['ticket'], confirm=True)
        self.assertTrue(again['duplicate'])
        self.assertEqual(self.world.lua.eval('levy_calls'), 1)

    def test_no_observable_change_reports_unconfirmed(self):
        plan = self.call('levy_military', **ORDER)
        self.world.lua.execute('noop=true')
        result = self.call('levy_military', ticket=plan['ticket'], confirm=True)
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'UNCONFIRMED')
        self.assertEqual(self.world.lua.eval('levy_calls'), 1)
        again = self.call('levy_military', ticket=plan['ticket'], confirm=True)
        self.assertTrue(again['duplicate'])
        self.assertEqual(self.world.lua.eval('levy_calls'), 1)


if __name__ == '__main__':
    unittest.main()
