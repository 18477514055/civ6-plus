"""City-state military levy orders for Plus: met city-states only, typed tickets.

Resident side only. The caller (tools/civ6_mcp.py) owns the MCP schemas and the
Plus process owns nothing but a one-shot ticket per explicit preview.

References (Base/Assets/UI):
  PartialScreens/CityStates.lua:830-844   OnLevyMilitary ->
      UI.RequestPlayerOperation(localPlayerID, PlayerOperations.LEVY_MILITARY,
                                {[PlayerOperations.PARAM_PLAYER_ONE] = iPlayer})
  PartialScreens/CityStates.lua:1152-1161 levy button: CanLevyMilitary/Cost/Limit
  PartialScreens/CityStates.lua:1493-1521 CanLevyMilitary, HasMet, LevyMilitaryCost,
                                          LevyMilitaryTurnLimit, HasLevyActive
  UnitFlagManager.lua:734-751,897-900     levy units keep GetOriginalOwner + LEVY_TURN

No arbitrary Lua entry, no debug grants, no omniscient state: options list only
city-states the local player has met, and military units are filtered through
PlayersVisibility[me]:IsUnitVisible(u).
"""
import asyncio
import json
import re
import secrets
import time

from civ_mcp.lua._helpers import SENTINEL

GUARD_KEYS = ('cost', 'can_levy', 'turn_limit', 'levy_active')


def validate(order):
    expected = {'boot', 'turn', 'city_state_id'}
    if not isinstance(order, dict) or set(order) != expected:
        raise ValueError('Required fields: boot, city_state_id, turn')
    if not isinstance(order['boot'], str) or not re.fullmatch('[0-9a-f]{24}', order['boot']):
        raise ValueError('Plus single-player boot required')
    for k in ('turn', 'city_state_id'):
        if type(order[k]) is not int or not 0 <= order[k] <= 2147483647:
            raise ValueError('Invalid integer: ' + k)
    if order['city_state_id'] == 0:
        raise ValueError('Invalid city_state_id: local player is always 0 in Plus')


# Player-facing prelude. State is read from the local player's context; the
# city-state id is a full player id, never a short list index.
COMMON = r'''
local function reject(s) error('BLOCKED:'..tostring(s),0) end
local function check(ok,s) if not ok then reject(s) end end
local function optional(f)
    local ok,v=pcall(f); if ok then return v end
end
local observed={}
local function emit(k,v)
    if type(v)=='boolean' or type(v)=='number' or type(v)=='string' then
        observed[k]=v
        print('U|'..k..'|'..tostring(v):gsub('[|\r\n]','/'))
    end
end
local function run()
    local me=Game.GetLocalPlayer()
    local p=Players[me]
    check(GameConfiguration.GetValue('CIV6_PLUS_BOOT')==boot,'WORLD_CHANGED')
    check(GameConfiguration.IsAnyMultiplayer()==false and GameConfiguration.IsHotseat()==false,'NOT_SINGLE_PLAYER')
    check(p and me==0 and p:IsHuman() and p:IsAlive(),'NOT_LOCAL_HUMAN')
    if turn~=nil and Game.GetCurrentGameTurn then check(Game.GetCurrentGameTurn()==turn,'TURN_CHANGED') end
    if not reading then
        check(p:IsTurnActive(),'NOT_PLAYER_TURN')
        check((optional(function()return Game.GetWinningTeam()end) or -1)<0,'GAME_OVER')
        check(not optional(function() return UI.IsGameCoreBusy() end),'GAME_BUSY')
    end
    local vis=PlayersVisibility[me]
    local function unit_row(u)
        local ok,row=pcall(function() return GameInfo.Units[u.GetUnitType and u:GetUnitType() or u:GetType()] end)
        if ok then return row end
    end
    local function emit_city_state(csid,prefix)
        local cs=Players[csid]
        local cinf=optional(function() return cs:GetInfluence() end)
        local inf=optional(function() return p:GetInfluence() end)
        local counter=optional(function() return cinf:GetLevyTurnCounter() end)
        local suz=optional(function() return cinf:GetSuzerain() end)
        emit(prefix..'city_state_id',csid)
        emit(prefix..'name',optional(function() return Locale.Lookup(PlayerConfigurations[csid]:GetCivilizationShortDescription()) end))
        emit(prefix..'met',optional(function() return p:GetDiplomacy():HasMet(csid) end))
        emit(prefix..'alive',optional(function() return cs:IsAlive() end))
        emit(prefix..'is_at_war',optional(function() return p:GetDiplomacy():IsAtWarWith(csid) end))
        emit(prefix..'can_levy',optional(function() return inf and inf:CanLevyMilitary(csid) end))
        emit(prefix..'cost',optional(function() return inf and inf:GetLevyMilitaryCost(csid) end))
        emit(prefix..'turn_limit',optional(function() return cinf and cinf:GetLevyTurnLimit() end))
        emit(prefix..'levy_turn_counter',counter)
        emit(prefix..'levy_active',counter~=nil and counter>=0)
        emit(prefix..'suzerain_id',suz)
        emit(prefix..'is_suzerain',suz~=nil and suz==me)
        local n=0
        for _,u in cs:GetUnits():Members() do
            local x,y=u:GetX(),u:GetY()
            if x>=0 and y>=0 and u:GetOwner()==csid and vis:IsUnitVisible(u)==true
                and not optional(function() return u:IsDelayedDeath() end) then
                local row=unit_row(u)
                if row and row.FormationClass~='FORMATION_CLASS_CIVILIAN' then
                    n=n+1
                    local k=prefix..'military.'..n..'.'
                    emit(k..'unit_id',u:GetID())
                    emit(k..'unit_type',row.UnitType)
                    emit(k..'name',optional(function() return Locale.Lookup(u:GetName()) end))
                    emit(k..'x',x);emit(k..'y',y)
                    emit(k..'hp',optional(function() return u:GetMaxDamage()-u:GetDamage() end))
                    emit(k..'max_hp',optional(function() return u:GetMaxDamage() end))
                    emit(k..'moves',optional(function() return u:GetMovesRemaining() end))
                end
            end
        end
        emit(prefix..'military_count',n)
    end
    local function emit_own_units()
        local n=0
        for _,u in p:GetUnits():Members() do
            local x,y=u:GetX(),u:GetY()
            if x>=0 and y>=0 and u:GetOwner()==me
                and not optional(function() return u:IsDelayedDeath() end) then
                local row=unit_row(u)
                n=n+1
                local k='own.'..n..'.'
                emit(k..'unit_id',u:GetID())
                emit(k..'unit_type',row and row.UnitType)
                emit(k..'original_owner',optional(function() return u:GetOriginalOwner() end))
                emit(k..'x',x);emit(k..'y',y)
                emit(k..'hp',optional(function() return u:GetMaxDamage()-u:GetDamage() end))
                emit(k..'max_hp',optional(function() return u:GetMaxDamage() end))
                emit(k..'moves',optional(function() return u:GetMovesRemaining() end))
            end
        end
        emit('own_count',n)
    end
'''

# Read-only listing: only alive city-states the local player has already met.
OPTIONS_BODY = r'''
    emit('boot',optional(function() return GameConfiguration.GetValue('CIV6_PLUS_BOOT') end))
    emit('turn',optional(function() return Game.GetCurrentGameTurn() end))
    emit('player',me)
    emit('gold',optional(function() return p:GetTreasury():GetGoldBalance() end))
    local list={}
    local minors=optional(function() return PlayerManager.GetAliveMinors() end)
    if type(minors)=='table' then
        for _,cs in ipairs(minors) do list[#list+1]=cs end
    else
        for id=1,62 do
            local q=Players[id]
            if q and optional(function() return q:IsAlive() end)==true then list[#list+1]=q end
        end
    end
    local n=0
    for _,cs in ipairs(list) do
        local id=cs:GetID()
        local cinf=optional(function() return cs:GetInfluence() end)
        local isMinor=cinf~=nil and optional(function() return cinf:CanReceiveInfluence() end)==true
        local hasMet=optional(function() return p:GetDiplomacy():HasMet(id) end)==true
        local alive=optional(function() return cs:IsAlive() end)==true
        if id~=me and isMinor and hasMet and alive then
            n=n+1
            emit_city_state(id,'cs.'..n..'.')
        end
    end
    emit('city_state_count',n)
'''

# One city-state snapshot for preview/execute/read. reading=true only observes.
LEVY_BODY = r'''
    local csid=city_player
    local cs=Players[csid]
    check(cs~=nil and csid~=me,'INVALID_CITY_STATE')
    check(optional(function() return p:GetDiplomacy():HasMet(csid) end)==true,'CITY_STATE_NOT_MET')
    check(optional(function() return cs:IsAlive() end)==true,'CITY_STATE_GONE')
    local cinf=optional(function() return cs:GetInfluence() end)
    check(cinf~=nil and optional(function() return cinf:CanReceiveInfluence() end)==true,'NOT_CITY_STATE')
    emit_city_state(csid,'')
    emit('gold',optional(function() return p:GetTreasury():GetGoldBalance() end))
    emit('turn',optional(function() return Game.GetCurrentGameTurn() end))
    emit_own_units()
    if reading then print('ORDER|READ');return end
    local active=observed['levy_active']
    local can=observed['can_levy']
    local cost=observed['cost']
    local limit=observed['turn_limit']
    local gold=observed['gold']
    check(type(cost)=='number' and cost>=0,'COST_UNAVAILABLE')
    check(type(limit)=='number','TURN_LIMIT_UNAVAILABLE')
    check(type(gold)=='number','TREASURY_UNAVAILABLE')
    check(active==false,'LEVY_ALREADY_ACTIVE')
    check(can==true,'NOT_LEVYABLE')
    if execute then
        for k,v in pairs(guard) do check(observed[k]==v,'STALE_'..k) end
    end
    check(gold>=cost,'INSUFFICIENT_GOLD')
    if execute then
        check(PlayerOperations and PlayerOperations.LEVY_MILITARY~=nil and PlayerOperations.PARAM_PLAYER_ONE~=nil,'OPERATION_UNAVAILABLE')
        -- CityStates.lua:836-838. Local player and target city-state are dynamic.
        UI.RequestPlayerOperation(me,PlayerOperations.LEVY_MILITARY,{[PlayerOperations.PARAM_PLAYER_ONE]=csid})
    end
'''


def _tail(tag_expr):
    return f'''
    print({tag_expr})
end
local ok,why=pcall(run)
if not ok then print('ORDER|ERROR|'..tostring(why)) end
print("{SENTINEL}")
'''


def options_lua():
    prefix = "local boot=GameConfiguration.GetValue('CIV6_PLUS_BOOT')\nlocal turn=nil\nlocal reading=true\nlocal execute=false\nlocal guard={}\n"
    return prefix + COMMON + OPTIONS_BODY + _tail("'ORDER|OPTIONS'")


def lua(order, mode, before=None):
    validate(order)
    before = before or {}
    values = dict(boot=order['boot'], turn=order['turn'], city_player=order['city_state_id'],
                  execute=mode == 'execute', reading=mode == 'read')
    prefix = ''.join(f'local {k}={json.dumps(v) if v is not None else "nil"}\n' for k, v in values.items())
    # Only server-held, typed preview values enter the guard table. Compare in
    # the same InGame invocation as the final eligibility checks, before sending.
    guard = [f'[{json.dumps(k)}]={json.dumps(before[k])}' for k in GUARD_KEYS if k in before]
    prefix += 'local guard={' + ','.join(guard) + '}\n'
    return prefix + COMMON + LEVY_BODY + _tail("execute and 'ORDER|SENT' or 'ORDER|PREVIEW'")


def core_check(order):
    return f'''local winner=-1
pcall(function()winner=Game.GetWinningTeam() or -1 end)
if GameConfiguration.GetValue('CIV6_PLUS_BOOT')~="{order['boot']}" then print('CHECK|WORLD_CHANGED')
elseif Game.GetCurrentGameTurn()~={order['turn']} then print('CHECK|TURN_CHANGED')
elseif winner>=0 then print('CHECK|GAME_OVER')
else print('CHECK|OK') end
print("{SENTINEL}")'''


_STRING_LEAVES = ('boot', 'name', 'unit_type')


def _coerce(key, value):
    # Boot tokens are 24 hex characters and can be all digits with leading
    # zeros; never let numeric-looking identifiers lose their exact text.
    if key.rsplit('.', 1)[-1] in _STRING_LEAVES:
        return value
    if re.fullmatch(r'-?\d+', value):
        return int(value)
    if re.fullmatch(r'-?\d+\.\d+', value) or re.fullmatch(r'-?\d+[eE][+-]?\d+', value):
        return float(value)
    if value in ('true', 'false'):
        return value == 'true'
    return value


def _data(lines):
    data = {}
    for line in lines:
        if line.startswith('U|'):
            _, key, value = line.split('|', 2)
            cur = data
            parts = key.split('.')
            for part in parts[:-1]:
                nxt = cur.get(part)
                if not isinstance(nxt, dict):
                    nxt = {}
                    cur[part] = nxt
                cur = nxt
            cur[parts[-1]] = _coerce(key, value)
    return data


def _indexed(node, expected, label):
    if node is None:
        node = {}
    if not isinstance(node, dict) or any(not (isinstance(k, str) and k.isdigit()) for k in node):
        raise RuntimeError('invalid indexed rows: ' + label)
    if type(expected) is not int or expected < 0 or len(node) != expected:
        raise RuntimeError('incomplete ' + label)
    rows = []
    for i in range(1, expected + 1):
        row = node.get(str(i))
        if not isinstance(row, dict):
            raise RuntimeError('incomplete ' + label)
        rows.append(row)
    return rows


def _clean_state(data):
    out = {k: v for k, v in data.items() if k not in ('military', 'own', 'military_count', 'own_count')}
    out['visible_military'] = _indexed(data.get('military'), data.get('military_count', 0), 'military units')
    out['own_units'] = _indexed(data.get('own'), data.get('own_count', 0), 'own units')
    out['visible_military_count'] = len(out['visible_military'])
    out['own_unit_count'] = len(out['own_units'])
    return out


def _clean_city_states(data):
    node = data.get('cs')
    rows = _indexed(node, data.get('city_state_count', 0), 'city-states')
    result = []
    for row in rows:
        item = {k: v for k, v in row.items() if k not in ('military', 'military_count')}
        item['visible_military'] = _indexed(row.get('military'), row.get('military_count', 0), 'military units')
        item['visible_military_count'] = len(item['visible_military'])
        result.append(item)
    return result


def parse(lines, mode):
    states = [s[6:] for s in lines if s.startswith('ORDER|')]
    if len(states) == 1 and states[0].startswith('ERROR|BLOCKED:'):
        return {'ok': False, 'status': 'BLOCKED', 'reason': states[0][14:]}
    expected = {'options': 'OPTIONS', 'preview': 'PREVIEW', 'execute': 'SENT', 'read': 'READ'}[mode]
    if states != [expected]:
        raise RuntimeError('missing or invalid levy receipt: ' + str(states)[:260])
    data = _data(lines)
    if mode == 'options':
        payload = {'boot': data.get('boot'), 'turn': data.get('turn'), 'player': data.get('player'),
                   'gold': data.get('gold'), 'city_states': _clean_city_states(data)}
        return {'ok': True, 'status': 'OPTIONS', 'data': payload}
    state = _clean_state(data)
    if mode in ('preview', 'read'):
        required = {'city_state_id', 'cost', 'turn_limit', 'can_levy', 'levy_active', 'gold',
                    'visible_military', 'own_units'}
        if not required <= state.keys():
            raise RuntimeError('incomplete levy snapshot')
    return {'ok': True, 'status': expected, 'data': state}


def outcome(order, before, after):
    """Classify only from read-back treasury, levy counter and own unit roster."""
    cost = before.get('cost')
    gold0 = before.get('gold')
    gold1 = after.get('gold')
    if any(type(v) not in (int, float) for v in (cost, gold0, gold1)):
        return 'UNCONFIRMED'
    spent = gold0 - gold1
    paid = abs(spent - cost) <= 0.011
    old_ids = {u.get('unit_id') for u in before.get('own_units', []) if isinstance(u, dict)}
    gained = [u for u in after.get('own_units', []) if isinstance(u, dict) and u.get('unit_id') not in old_ids]
    csid = order['city_state_id']
    levy_units = [u for u in gained if u.get('original_owner') == csid]
    became_active = after.get('levy_active') is True and before.get('levy_active') is not True
    if paid and (became_active or levy_units):
        return 'LEVIED'
    if paid or became_active or levy_units or gained:
        return 'PARTIAL'
    return 'UNCONFIRMED'


class LevyOrders:
    """One-shot levy tickets live only as long as the resident process. No save writes."""

    def __init__(self):
        self.records = {}

    async def _options(self, conn):
        result = {'ok': False, 'status': 'OPTIONS_FAILED'}
        try:
            async with conn.exclusive():
                await conn.refresh_lua_states()
                indexes = [i for i, n in conn.lua_states.items() if n == 'InGame']
                if len(indexes) != 1:
                    raise RuntimeError('InGame unavailable or ambiguous')
                lines = await conn.execute_in_state_once(indexes[0], options_lua(), timeout=5.0)
                snap = parse(lines, 'options')
                if not snap['ok']:
                    return {'ok': False, 'status': 'BLOCKED', 'reason': snap['reason']}
                return {'ok': True, 'status': 'OPTIONS', **snap['data']}
        except Exception as exc:
            result.update(error=str(exc)[:350])
        return result

    async def handle(self, conn, body):
        if not isinstance(body, dict):
            raise ValueError('object required')
        now = time.monotonic()
        self.records = {k: v for k, v in self.records.items()
                        if now - v['created'] < 1800 or v['result']['status'] == 'DISPATCHING'}
        mode = body.get('mode')
        if mode == 'options' and set(body) == {'mode'}:
            return await self._options(conn)
        if mode == 'preview' and set(body) == {'mode', 'order'}:
            if len(self.records) >= 4096:
                raise ValueError('Too many active receipts')
            order = body['order']
            validate(order)
            ticket = secrets.token_hex(16)
        elif mode in ('execute', 'receipt') and set(body) == ({'mode', 'ticket', 'confirm'} if mode == 'execute' else {'mode', 'ticket'}):
            ticket = body['ticket']
            if not isinstance(ticket, str) or ticket not in self.records:
                raise ValueError('Unknown or expired ticket')
            rec = self.records[ticket]
            order = rec['order']
            if mode == 'receipt':
                return rec['result']
            if body.get('confirm') is not True:
                raise ValueError('confirm=true required')
            if rec['result']['status'] != 'PREVIEW':
                return dict(rec['result'], duplicate=True)
            if now - rec['created'] > 180:
                raise ValueError('Preview expired')
            # Claim before the first await. Never replay after cancellation or a lost response.
            rec['result'] = dict(rec['result'], ok=False, status='DISPATCHING')
        else:
            raise ValueError('Invalid levy request')
        result = dict(ticket=ticket, order=order, ok=False,
                      status='PREVIEW_FAILED' if mode == 'preview' else 'OUTCOME_UNKNOWN')
        try:
            async with conn.exclusive():
                await conn.refresh_lua_states()
                indexes = [i for i, n in conn.lua_states.items() if n == 'InGame']
                cores = [i for i, n in conn.lua_states.items() if n == 'GameCore_Tuner']
                if len(indexes) != 1 or len(cores) != 1:
                    raise RuntimeError('InGame/GameCore_Tuner unavailable or ambiguous')

                async def preflight():
                    lines = await conn.execute_in_state_once(cores[0], core_check(order), timeout=3.0)
                    checks = [s[6:] for s in lines if s.startswith('CHECK|')]
                    if len(checks) != 1:
                        raise RuntimeError('incomplete world preflight')
                    return checks[0]

                verified = await preflight()
                if verified != 'OK':
                    result.update(status='BLOCKED', reason=verified)
                    return result

                async def probe(which, start=None):
                    lines = await conn.execute_in_state_once(indexes[0], lua(order, which, start), timeout=5.0)
                    return parse(lines, which)

                if mode == 'preview':
                    snap = await probe('preview')
                    if not snap['ok']:
                        result.update(snap)
                        return result
                    result.update(ok=True, status='PREVIEW', before=snap['data'], expires_in=180)
                    self.records[ticket] = {'created': now, 'order': order, 'result': result}
                    return result

                before = rec['result']['before']
                result['before'] = before
                if time.monotonic() - rec['created'] > 180:
                    result.update(status='BLOCKED', reason='PREVIEW_EXPIRED')
                    return result
                sent = await probe('execute', before)
                if not sent['ok']:
                    result.update(sent)
                    return result
                for i in range(3):
                    if i:
                        await asyncio.sleep(0.18)
                    observed = await probe('read')
                    if not observed['ok']:
                        result.update(reason=observed['reason'], status='OUTCOME_UNKNOWN')
                        break
                    after = observed['data']
                    status = outcome(order, before, after)
                    result.update(after=after, status=status)
                    if status not in ('UNCONFIRMED', 'PARTIAL'):
                        break
                if await preflight() != 'OK':
                    result.update(status='OUTCOME_UNKNOWN', reason='WORLD_OR_TURN_CHANGED_AFTER_REQUEST')
                result['ok'] = result['status'] == 'LEVIED'
        except Exception as exc:
            result.update(error=str(exc)[:350], status='OUTCOME_UNKNOWN' if mode == 'execute' else 'PREVIEW_FAILED')
        finally:
            if mode == 'execute':
                rec['result'] = result
        return result
