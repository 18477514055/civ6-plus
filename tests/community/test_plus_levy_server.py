"""Offline checks for the resident levy side. No live game, Tuner or disk writes.

Run with the test extra: python -m pytest tests/community/test_plus_levy_server.py
"""

import asyncio
from contextlib import asynccontextmanager

import pytest

from civ_mcp.plus_levy import (
    GUARD_KEYS,
    LevyOrders,
    core_check,
    lua,
    options_lua,
    outcome,
    parse,
    validate,
)


BOOT = '012345678901234567890123'
ORDER = {'boot': BOOT, 'turn': 71, 'city_state_id': 3}

BASE_LUA = r'''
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


class World:
    lua_states = {12: 'GameCore_Tuner', 13: 'InGame'}

    def __init__(self):
        from lupa.lua53 import LuaRuntime
        self.lua = LuaRuntime()
        self.lua.globals().boot = BOOT
        self.lua.execute(BASE_LUA)

    @asynccontextmanager
    async def exclusive(self):
        yield

    async def refresh_lua_states(self):
        pass

    async def execute_in_state_once(self, index, code, timeout):
        lines = []
        self.lua.globals()['print'] = lines.append
        self.lua.execute(code)
        assert lines.pop() == '---END---'
        return lines


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def world():
    return World()


@pytest.fixture
def orders():
    return LevyOrders()


def preview(world, orders, order=None):
    result = run(orders.handle(world, {'mode': 'preview', 'order': dict(order or ORDER)}))
    assert result['ok'] is True and result['status'] == 'PREVIEW', result
    return result


def execute(world, orders, ticket):
    return run(orders.handle(world, {'mode': 'execute', 'ticket': ticket, 'confirm': True}))


# ---------------------------------------------------------------------------
# Pure validation and Lua text shape (no Lua runtime needed)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('bad', [
    None, {}, {'boot': BOOT, 'turn': 71},
    {'boot': BOOT, 'turn': 71, 'city_state_id': 3, 'extra': 1},
    {'boot': 'short', 'turn': 71, 'city_state_id': 3},
    {'boot': BOOT, 'turn': True, 'city_state_id': 3},
    {'boot': BOOT, 'turn': -1, 'city_state_id': 3},
    {'boot': BOOT, 'turn': 71, 'city_state_id': True},
    {'boot': BOOT, 'turn': 71, 'city_state_id': -3},
    {'boot': BOOT, 'turn': 71, 'city_state_id': 2 ** 31},
    {'boot': BOOT, 'turn': 71, 'city_state_id': '3'},
    {'boot': BOOT, 'turn': 71, 'city_state_id': '3; UI.RequestPlayerOperation(0,77,{[5]=3})'},
    {'boot': BOOT, 'turn': 71, 'city_state_id': 0},
    {'boot': BOOT + ';x', 'turn': 71, 'city_state_id': 3},
])
def test_validate_rejects_bad_orders(bad):
    with pytest.raises(ValueError):
        validate(bad)


def test_single_conditional_request_and_dynamic_ids():
    code = lua(ORDER, 'preview')
    assert code.count('UI.RequestPlayerOperation') == 1
    call = 'UI.RequestPlayerOperation(me,PlayerOperations.LEVY_MILITARY,{[PlayerOperations.PARAM_PLAYER_ONE]=csid})'
    assert call in code
    assert code.index("if execute then\n        check(PlayerOperations") < code.index(call)
    # Only the closed PlayerOperations.LEVY_MILITARY call; no Lua execution entry,
    # no other mutation APIs and no debug grants.
    for banned in ('execute_in_state', 'ChangeGoldBalance', 'RequestPlayerAction', 'LEVY_NAVAL',
                   'DeclareWar', 'loadstring', 'dofile', 'os.execute'):
        assert banned not in code
    assert 'local city_player=3' in code
    assert 'local execute=true' in lua(ORDER, 'execute', {'cost': 350, 'can_levy': True, 'turn_limit': 15, 'levy_active': False})
    assert 'local execute=false' in lua(ORDER, 'preview')
    assert 'local execute=false' in lua(ORDER, 'read')
    assert 'local reading=true' in lua(ORDER, 'read')
    assert 'local reading=false' in lua(ORDER, 'preview')
    # Guard table only carries server-held typed preview values.
    guarded = lua(ORDER, 'execute', {'cost': 350, 'can_levy': True, 'turn_limit': 15, 'levy_active': False,
                                     'gold': 350.48, 'own_units': [], 'visible_military': []})
    assert 'local guard={["cost"]=350,["can_levy"]=true,["turn_limit"]=15,["levy_active"]=false}' in guarded
    assert 'gold' not in guarded.split('local guard={', 1)[1].split('}', 1)[0]
    options = options_lua()
    assert 'local reading=true' in options and 'local execute=false' in options


def test_options_lua_is_read_only_by_construction():
    code = options_lua()
    # The listing script does not even contain the request branch.
    for banned in ('UI.RequestPlayerOperation', 'PlayerOperations', 'LEVY_MILITARY',
                   'ChangeGoldBalance', 'RequestPlayerAction', 'execute=true'):
        assert banned not in code


def test_core_check_shape():
    code = core_check(ORDER)
    assert f'"{BOOT}"' in code and '~=71' in code and 'CHECK|WORLD_CHANGED' in code
    assert 'CHECK|TURN_CHANGED' in code and 'CHECK|GAME_OVER' in code and 'CHECK|OK' in code


def test_parse_blocked_and_missing_receipt():
    assert parse(['ORDER|ERROR|BLOCKED:NOT_LEVYABLE', '---END---'], 'preview') == {
        'ok': False, 'status': 'BLOCKED', 'reason': 'NOT_LEVYABLE'}
    with pytest.raises(RuntimeError):
        parse(['---END---'], 'preview')
    with pytest.raises(RuntimeError):
        parse(['ORDER|SENT', '---END---'], 'preview')


def test_outcome_classification():
    before = {'cost': 350, 'gold': 350.48, 'levy_active': False,
              'own_units': [{'unit_id': 1, 'original_owner': 0}]}
    after_ok = {'cost': 350, 'gold': 0.48, 'levy_active': True,
                'own_units': [{'unit_id': 1, 'original_owner': 0}, {'unit_id': 3001, 'original_owner': 3}]}
    assert outcome(ORDER, before, after_ok) == 'LEVIED'
    assert outcome(ORDER, before, dict(after_ok, levy_active=False)) == 'LEVIED'
    # gold went down but no counter / no unit evidence yet: partial, never success
    partial = dict(after_ok, levy_active=False, own_units=before['own_units'])
    assert outcome(ORDER, before, partial) == 'PARTIAL'
    assert outcome(ORDER, before, dict(before)) == 'UNCONFIRMED'
    wrong_owner = dict(after_ok, levy_active=False,
                       own_units=before['own_units'] + [{'unit_id': 9, 'original_owner': 0}])
    assert outcome(ORDER, before, wrong_owner) == 'PARTIAL'
    # wrong price delta with active flag is not a confirmed paid levy
    assert outcome(ORDER, before, dict(after_ok, gold=300, own_units=before['own_units'])) != 'LEVIED'


# ---------------------------------------------------------------------------
# In-memory Lua 5.3 world: options / preview / execute / receipt
# ---------------------------------------------------------------------------

def test_options_lists_only_met_city_states_with_quote_and_visible_military(world, orders):
    result = run(orders.handle(world, {'mode': 'options'}))
    assert result['ok'] is True and result['status'] == 'OPTIONS', result
    assert result['boot'] == BOOT and result['turn'] == 71 and result['player'] == 0
    assert result['gold'] == pytest.approx(350.48)
    states = result['city_states']
    assert [s['city_state_id'] for s in states] == [3]  # #5 not met -> hidden entirely
    cs = states[0]
    assert cs['name'] == 'Lahore'
    assert cs['met'] is True and cs['alive'] is True and cs['is_at_war'] is False
    assert cs['can_levy'] is True and cs['cost'] == 350
    assert cs['turn_limit'] == 15
    assert cs['levy_active'] is False and cs['levy_turn_counter'] == -1
    assert cs['suzerain_id'] == -1 and cs['is_suzerain'] is False
    units = cs['visible_military']
    assert cs['visible_military_count'] == len(units) == 6
    assert sorted(u['unit_type'] for u in units) == sorted(
        ['UNIT_MAN_AT_ARMS'] * 4 + ['UNIT_ARCHER', 'UNIT_BATTERING_RAM'])
    assert all(u['unit_id'] > 3000 and u['x'] >= 10 and u['hp'] > 0 and 'moves' in u for u in units)
    # civilian builder (3009) and the fogged warrior (3010) never leave the observer view
    assert all(u['unit_type'] != 'UNIT_BUILDER' for u in units)
    ids = {u['unit_id'] for u in units}
    assert 3009 not in ids and 3010 not in ids
    assert ids == {3003, 3004, 3005, 3006, 3007, 3008}
    assert world.lua.eval('levy_calls') == 0
    assert world.lua.eval('balance') == pytest.approx(350.48)


def test_options_blocked_in_multiplayer_or_hotseat(world, orders):
    world.lua.execute('hotseat=true')
    assert run(orders.handle(world, {'mode': 'options'})) == {
        'ok': False, 'status': 'BLOCKED', 'reason': 'NOT_SINGLE_PLAYER'}
    world.lua.execute('hotseat=false;multi=true')
    assert run(orders.handle(world, {'mode': 'options'}))['reason'] == 'NOT_SINGLE_PLAYER'
    assert world.lua.eval('levy_calls') == 0


def test_preview_returns_ticket_quote_and_visible_army_without_dispatch(world, orders):
    result = preview(world, orders)
    assert len(result['ticket']) == 32 and result['order'] == ORDER
    assert result['expires_in'] == 180
    before = result['before']
    assert before['city_state_id'] == 3 and before['name'] == 'Lahore'
    assert before['cost'] == 350 and before['turn_limit'] == 15
    assert before['can_levy'] is True and before['levy_active'] is False
    assert before['gold'] == pytest.approx(350.48)
    assert before['visible_military_count'] == 6
    assert [u['unit_type'] for u in before['visible_military']].count('UNIT_MAN_AT_ARMS') == 4
    assert before['own_unit_count'] == 2
    assert world.lua.eval('levy_calls') == 0
    assert world.lua.eval('balance') == pytest.approx(350.48)
    assert world.lua.eval('counter') == -1


def test_execute_once_reads_back_treasury_units_and_dedups(world, orders):
    plan = preview(world, orders)
    ticket = plan['ticket']
    result = execute(world, orders, ticket)
    assert result['ok'] is True and result['status'] == 'LEVIED', result
    assert world.lua.eval('levy_calls') == 1
    assert world.lua.eval('last_id') == 0
    assert world.lua.eval('last_op') == 77
    assert world.lua.eval('last_param') == 3
    assert result['before']['gold'] == pytest.approx(350.48)
    after = result['after']
    assert after['gold'] == pytest.approx(0.48)
    assert after['levy_active'] is True and after['levy_turn_counter'] == 0
    assert after['can_levy'] is False
    assert after['visible_military_count'] == 0
    assert after['own_unit_count'] == 9
    gained = [u for u in after['own_units'] if u['unit_id'] not in {x['unit_id'] for x in result['before']['own_units']}]
    assert len(gained) == 7
    assert all(u['original_owner'] == 3 and u['moves'] == 0 for u in gained)
    # Same ticket repeated: duplicate result, never a second request.
    again = execute(world, orders, ticket)
    assert again['duplicate'] is True and again['status'] == 'LEVIED'
    assert world.lua.eval('levy_calls') == 1
    receipt = run(orders.handle(world, {'mode': 'receipt', 'ticket': ticket}))
    assert receipt == result
    assert run(orders.handle(world, {'mode': 'receipt', 'ticket': ticket})) == result


def test_confirm_must_be_literal_true_and_ticket_must_exist(world, orders):
    ticket = preview(world, orders)['ticket']
    for bad in ({'mode': 'execute', 'ticket': ticket},
                {'mode': 'execute', 'ticket': ticket, 'confirm': False},
                {'mode': 'execute', 'ticket': ticket, 'confirm': 'true'},
                {'mode': 'execute', 'ticket': ticket, 'confirm': 1}):
        with pytest.raises(ValueError):
            run(orders.handle(world, bad))
    assert world.lua.eval('levy_calls') == 0
    for bad in ({}, {'mode': 'receipt', 'ticket': '0' * 32}, {'mode': 'receipt', 'ticket': 1},
                {'mode': 'preview'}, {'mode': 'options', 'x': 1}, {'mode': 'execute', 'ticket': ticket, 'confirm': True, 'x': 1}):
        with pytest.raises(ValueError):
            run(orders.handle(world, bad))
    with pytest.raises(ValueError):
        run(orders.handle(world, ['not', 'object']))


def test_expired_preview_does_not_dispatch(world, orders):
    ticket = preview(world, orders)['ticket']
    orders.records[ticket]['created'] -= 181
    with pytest.raises(ValueError, match='expired'):
        execute(world, orders, ticket)
    assert world.lua.eval('levy_calls') == 0


@pytest.mark.parametrize('change,reason', [
    ('turn=72', 'TURN_CHANGED'),
    ("boot='ffffffffffffffffffffffff'", 'WORLD_CHANGED'),
    ('victory=0', 'GAME_OVER'),
    ('hotseat=true', 'NOT_SINGLE_PLAYER'),
    ('multi=true', 'NOT_SINGLE_PLAYER'),
    ('ready=false', 'NOT_PLAYER_TURN'),
    ('busy=true', 'GAME_BUSY'),
    ('cost=400', 'STALE_cost'),
    ('limit=10', 'STALE_turn_limit'),
    ('canLevy=false', 'NOT_LEVYABLE'),
    ('counter=0', 'LEVY_ALREADY_ACTIVE'),
    ('balance=100', 'INSUFFICIENT_GOLD'),
    ('met=false', 'CITY_STATE_NOT_MET'),
    ('alive=false', 'CITY_STATE_GONE'),
    ('Players[3].CanReceiveInfluence=function() return false end', 'NOT_CITY_STATE'),
    ('Game.GetLocalPlayer=function() return 1 end', 'NOT_LOCAL_HUMAN'),
])
def test_stale_or_illegal_preview_blocks_without_request(change, reason):
    world, orders = World(), LevyOrders()
    ticket = preview(world, orders)['ticket']
    world.lua.execute(change)
    result = execute(world, orders, ticket)
    assert result['ok'] is False and result['status'] == 'BLOCKED', result
    assert result['reason'] == reason, result
    assert world.lua.eval('levy_calls') == 0
    # A blocked execution is terminal for the ticket: no second attempt either.
    again = execute(world, orders, ticket)
    assert again['duplicate'] is True and again['status'] == 'BLOCKED'
    assert world.lua.eval('levy_calls') == 0


def test_preview_refuses_unmet_or_invalid_target(world, orders):
    for csid, reason in ((5, 'CITY_STATE_NOT_MET'), (9, 'INVALID_CITY_STATE')):
        result = run(orders.handle(world, {'mode': 'preview', 'order': dict(ORDER, city_state_id=csid)}))
        assert result['ok'] is False and result['status'] == 'BLOCKED'
        assert result['reason'] == reason
    assert world.lua.eval('levy_calls') == 0


def test_lost_response_is_unknown_and_never_replayed(world, orders):
    ticket = preview(world, orders)['ticket']
    original = world.execute_in_state_once

    async def lost(index, code, timeout):
        lines = await original(index, code, timeout)
        if 'UI.RequestPlayerOperation' in code and 'local execute=true' in code:
            raise ConnectionError('lost after send')
        return lines

    world.execute_in_state_once = lost
    result = execute(world, orders, ticket)
    assert result['ok'] is False and result['status'] == 'OUTCOME_UNKNOWN'
    assert 'lost after send' in result['error']
    assert world.lua.eval('levy_calls') == 1
    again = execute(world, orders, ticket)
    assert again['duplicate'] is True and again['status'] == 'OUTCOME_UNKNOWN'
    assert world.lua.eval('levy_calls') == 1
    assert run(orders.handle(world, {'mode': 'receipt', 'ticket': ticket}))['status'] == 'OUTCOME_UNKNOWN'


def test_no_observable_change_is_unconfirmed_not_success(world, orders):
    ticket = preview(world, orders)['ticket']
    world.lua.execute('noop=true')
    result = execute(world, orders, ticket)
    assert result['ok'] is False and result['status'] == 'UNCONFIRMED', result
    assert result['after']['gold'] == pytest.approx(350.48)
    assert world.lua.eval('levy_calls') == 1
    again = execute(world, orders, ticket)
    assert again['duplicate'] is True and again['status'] == 'UNCONFIRMED'
    assert world.lua.eval('levy_calls') == 1


def test_turn_change_after_request_is_outcome_unknown(world, orders):
    ticket = preview(world, orders)['ticket']
    world.lua.execute('advance_on_levy=true')
    result = execute(world, orders, ticket)
    assert result['ok'] is False and result['status'] == 'OUTCOME_UNKNOWN', result
    assert result['reason'] == 'WORLD_OR_TURN_CHANGED_AFTER_REQUEST'
    assert world.lua.eval('levy_calls') == 1
    assert world.lua.eval('balance') == pytest.approx(0.48)
    again = execute(world, orders, ticket)
    assert again['duplicate'] is True and again['status'] == 'OUTCOME_UNKNOWN'
    assert world.lua.eval('levy_calls') == 1


def test_options_falls_back_when_player_manager_missing(world, orders):
    world.lua.execute('PlayerManager=nil')
    result = run(orders.handle(world, {'mode': 'options'}))
    assert result['ok'] is True and [s['city_state_id'] for s in result['city_states']] == [3]


def test_missing_states_fail_closed_without_lua(world, orders):
    world.lua_states = {13: 'InGame'}
    result = run(orders.handle(world, {'mode': 'preview', 'order': dict(ORDER)}))
    assert result['ok'] is False and result['status'] == 'PREVIEW_FAILED' and 'ambiguous' in result['error']
    assert world.lua.eval('levy_calls') == 0
    # Read-only options still work with InGame alone; a preview/execute needs both states.
    assert run(orders.handle(world, {'mode': 'options'}))['status'] == 'OPTIONS'
    world.lua_states = {}
    options = run(orders.handle(world, {'mode': 'options'}))
    assert options['ok'] is False and options['status'] == 'OPTIONS_FAILED'
    result = run(orders.handle(world, {'mode': 'preview', 'order': dict(ORDER)}))
    assert result['ok'] is False and result['status'] == 'PREVIEW_FAILED'
    assert world.lua.eval('levy_calls') == 0
