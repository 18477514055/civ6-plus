"""Typed local-player orders for Plus. No client-supplied Lua or debug grants.

Reference: Base/Assets/UI/Civ6Common.lua 104-168, WorldInput.lua 961-1041,
WorldView/SelectedUnit.lua 47-79 and Panels/UnitPanel.lua 407-548.
"""
import asyncio
import json
import re
import secrets
import time

from civ_mcp import plus_civilian, plus_special, plus_city_orders
from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua.great_people import WORKS_LUA, new_works

POSTURES = {'skip':'SKIP_TURN', 'fortify':'FORTIFY', 'heal':'HEAL', 'sleep':'SLEEP',
            'alert':'ALERT', 'explore':'AUTOMATE_EXPLORE'}
COMMANDS = {'wake':'WAKE', 'stop_automation':'STOP_AUTOMATION', 'cancel':'CANCEL', 'upgrade':'UPGRADE'}
ATTACKS = {'melee':'MOVE_TO', 'ranged':'RANGE_ATTACK', 'air_attack':'AIR_ATTACK'}
TRAVEL = {'move', 'march', 'swap'}
SPECS = {**{k:() for k in (*POSTURES,*COMMANDS)},
         **{k:('target_x','target_y') for k in sorted(TRAVEL | ATTACKS.keys())},
         'promote':('key',), **plus_civilian.SPECS, **plus_special.SPECS}


def validate(order):
    if isinstance(order,dict) and isinstance(order.get('action'),str) and order['action'] in plus_city_orders.SPECS:
        return plus_city_orders.validate(order)
    if not isinstance(order,dict) or not isinstance(order.get('action'),str) or order['action'] not in SPECS:
        raise ValueError('UNKNOWN_UNIT_ACTION')
    expected={'boot','turn','unit_id','from_x','from_y','action',*SPECS[order['action']]}
    if set(order)!=expected:
        raise ValueError('Required fields: '+', '.join(sorted(expected)))
    if not isinstance(order['boot'],str) or not re.fullmatch('[0-9a-f]{24}',order['boot']):
        raise ValueError('Plus single-player boot required')
    for k in expected-{'boot','action','key'}:
        if type(order[k]) is not int or not 0<=order[k]<=2147483647:
            raise ValueError('Invalid integer: '+k)
    if 'key' in order and (not isinstance(order['key'],str) or not re.fullmatch('[A-Za-z0-9_]{1,128}',order['key'])):
        raise ValueError('Invalid Type')
    if order['action']=='promote' and not order['key'].startswith('PROMOTION_'):
        raise ValueError('Expected PROMOTION_*')
    if order['action']=='improve' and not re.fullmatch('IMPROVEMENT_[A-Z0-9_]+',order['key']):
        raise ValueError('Expected IMPROVEMENT_*')


# State is read from the player-facing context. Never use a short FindID index.
BASE = r'''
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
    emit('local_player',me)
    local p=Players[me]
    check(GameConfiguration.GetValue('CIV6_PLUS_BOOT')==boot,'WORLD_CHANGED')
    check(GameConfiguration.IsAnyMultiplayer()==false and GameConfiguration.IsHotseat()==false,'NOT_SINGLE_PLAYER')
    check(p and me==0 and p:IsHuman() and p:IsAlive(),'NOT_LOCAL_HUMAN')
    -- Some restored UI states omit the turn method. The core preflight
    -- immediately before this message is mandatory even in that case.
    if Game.GetCurrentGameTurn then check(Game.GetCurrentGameTurn()==turn,'TURN_CHANGED') end
    if not reading then
        check(p:IsTurnActive(),'NOT_PLAYER_TURN')
        check((optional(function()return Game.GetWinningTeam()end) or -1)<0,'GAME_OVER')
        check(not optional(function() return UI.IsGameCoreBusy() end),'GAME_BUSY')
    end
    local vis=PlayersVisibility[me]
'''
UNIT_STATE = r'''
    local function find(id)
        if id then for _,v in p:GetUnits():Members() do
            if v:GetID()==id and v:GetOwner()==me and v:GetX()>=0 and v:GetY()>=0
                and not optional(function() return v:IsDelayedDeath() end) then return v end
        end end
    end
    local u=find(uid)
    local function unitState(v,k)
        emit(k..'present',v~=nil)
        if not v then return end
        emit(k..'id',v:GetID());emit(k..'x',v:GetX());emit(k..'y',v:GetY())
        emit(k..'moves',v:GetMovesRemaining())
        emit(k..'ready',optional(function()return v:IsReadyToMove()end))
        emit(k..'hp',optional(function()return v:GetMaxDamage()-v:GetDamage()end))
        emit(k..'type',optional(function()return GameInfo.Units[v.GetUnitType and v:GetUnitType() or v:GetType()].UnitType end))
        emit(k..'damage',optional(function()return v:GetDamage()end))
        emit(k..'attacks',optional(function()return v:GetAttacksRemaining()end))
        emit(k..'activity',optional(function()return UnitManager.GetActivityType(v)end))
        emit(k..'queued',optional(function()return UnitManager.GetQueuedDestination(v)end))
        emit(k..'formation',optional(function()return v:GetFormationUnitCount()end))
        emit(k..'military',optional(function()return v:GetMilitaryFormation()end))
        emit(k..'builds',optional(function()return v:GetBuildCharges()end))
        emit(k..'spreads',optional(function()return v:GetSpreadCharges()end))
        emit(k..'great_actions',optional(function()return v:GetGreatPerson():GetActionCharges()end))
    end
    unitState(u,'')
    if u and action=='promote' then
        emit('promoted',optional(function()return u:GetExperience():HasPromotion(GameInfo.UnitPromotions[key].Index)end))
    end
    if partner then unitState(find(partner),'partner_') end
    local function tileState(x,y,k)
        local w,h=Map.GetGridSize()
        check(x<w and y<h,'INVALID_COORDINATES')
        local plot=Map.GetPlot(x,y)
        check(plot and plot:GetX()==x and plot:GetY()==y,'INVALID_COORDINATES')
        if vis:IsVisible(x,y)~=true then return end
        emit(k..'visible',true)
        emit(k..'improvement',optional(function()return plot:GetImprovementType()end))
        emit(k..'feature',optional(function()return plot:GetFeatureType()end))
        emit(k..'pillaged',optional(function()return plot:IsImprovementPillaged()end))
        emit(k..'route',optional(function()return plot:GetRouteType()end))
        emit(k..'route_pillaged',optional(function()return plot:IsRoutePillaged()end))
        emit(k..'park',optional(function()return plot:IsNationalPark()end))
        emit(k..'resource',optional(function()
            local i=plot:GetResourceType()
            if i<0 or p:GetResources():IsResourceVisible(GameInfo.Resources[i].Hash)==true then return i end
            return -1
        end))
        local city=optional(function()return Cities.GetCityInPlot(x,y)end)
        emit(k..'city',city and city:GetOwner() or -1)
        if attack then
            for _,v in pairs(Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY) or {}) do
                if vis:IsUnitVisible(v)==true and (v:GetOwner()==me or v:GetOwner()==63 or p:GetDiplomacy():IsAtWarWith(v:GetOwner())==true) then
                    emit(k..'hp_'..v:GetOwner()..'_'..v:GetID(),optional(function()return v:GetMaxDamage()-v:GetDamage()end))
                end
            end
            if city and k=='target_' then optional(function()
                local d=city:GetDistricts():GetDistrict(GameInfo.Districts.DISTRICT_CITY_CENTER.Index)
                for _,part in ipairs({'DISTRICT_OUTER','DISTRICT_GARRISON'})do
                    local kind=DefenseTypes[part];emit(k..part:lower(),d:GetMaxDamage(kind)-d:GetDamage(kind))
                end
            end) end
        end
        if city then
            emit(k..'city_id',city:GetID())
            if city:GetOwner()==me then
                optional(function()
                    for _,r in ipairs(city:GetTrade():GetOutgoingRoutes()) do
                        if r.TraderUnitID==uid then
                            emit(k..'trading_to',r.DestinationCityID); emit(k..'trading_player',r.DestinationCityPlayer)
                        end
                    end
                end)
            end
        end
    end
    tileState(ox,oy,'origin_')
    if tx then tileState(tx,ty,'target_') end
    if reading then print('ORDER|READ');return end
    check(u,'UNIT_MISSING_OR_STALE')
    check(u:GetX()==ox and u:GetY()==oy,'ORIGIN_CHANGED')
    if execute then
        check(u:GetMovesRemaining()==moves,'MOVES_CHANGED')
        for k,v in pairs(guard) do check(observed[k]==v,'STALE_'..k) end
    end
    local function operation(hash,params)
        check(hash~=nil and UnitManager.CanStartOperation(u,hash,nil,params),'OPERATION_UNAVAILABLE')
        if execute then UnitManager.RequestOperation(u,hash,params) end
    end
'''

TRAVEL_LUA = r'''
    check(u:GetMovesRemaining()>0,'NO_MOVES')
    check(ox~=tx or oy~=ty,'ALREADY_THERE')
    if not attack or action=='melee' then check(not (u.HasMovedIntoZOC and u:HasMovedIntoZOC()),'ZONE_OF_CONTROL') end
    check(vis:IsVisible(tx,ty)==true,'TARGET_NOT_VISIBLE')
    local target=Map.GetPlot(tx,ty):GetIndex()
    local wars=CombatManager.IsAttackChangeWarState(u:GetComponentID(),tx,ty)
    check(wars==nil or (type(wars)=='table' and not next(wars)),'WOULD_DECLARE_WAR')
    local hostile=false
    local function inspect(owner)
        if owner~=me then
            check(owner==63 or p:GetDiplomacy():IsAtWarWith(owner)==true,'NOT_AT_WAR')
            hostile=true
        end
    end
    local city=Cities.GetCityInPlot(tx,ty)
    if city then inspect(city:GetOwner()) end
    local occupants={}
    for _,v in pairs(Units.GetUnitsInPlotLayerID(tx,ty,MapLayers.ANY) or {}) do
        if vis:IsUnitVisible(v)==true then
            inspect(v:GetOwner())
            table.insert(occupants,tostring(v:GetOwner())..':'..v:GetID())
        end
    end
    table.sort(occupants)
    local signature=table.concat(occupants,',')..'/'..(city and (city:GetOwner()..':'..city:GetID()) or '-')
    emit('target_signature',signature)
    check(not execute or signature==expected_signature,'TARGET_CHANGED')
    local params={[UnitOperationTypes.PARAM_X]=tx,[UnitOperationTypes.PARAM_Y]=ty,
                  [UnitOperationTypes.PARAM_MODIFIERS]=UnitOperationMoveModifiers.NONE}
    if attack then
        check(hostile,'NO_VISIBLE_ENEMY')
        check(u:GetAttacksRemaining()>0,'NO_ATTACKS')
        if action=='melee' then check(Map.GetPlotDistance(ox,oy,tx,ty)==1,'MELEE_NOT_ADJACENT') end
        if action~='ranged' then params[UnitOperationTypes.PARAM_MODIFIERS]=UnitOperationMoveModifiers.ATTACK end
    else
        check(not hostile,'MOVE_IS_NOT_ATTACK')
        if action~='swap' then
            local reach=false
            for _,index in ipairs(UnitManager.GetReachableMovement(u) or {}) do
                if index==target then reach=true; break end
            end
            emit('reachable_this_turn',reach)
            check(reach or action=='march','NOT_REACHABLE_THIS_TURN')
            local path=UnitManager.GetMoveToPathEx(u,target)
            check(path and path.plots and path.plots[1]==Map.GetPlot(ox,oy):GetIndex() and path.plots[#path.plots]==target,'NO_PATH')
            check(path.turns and #path.turns==#path.plots and path.turns[#path.turns]>=1,'NO_PATH_TIMING')
            check(action=='march' or path.turns[#path.turns]==1,'NOT_REACHABLE_THIS_TURN')
            for _,i in ipairs(path.plots) do
                local plot=Map.GetPlotByIndex(i)
                check(plot and vis:IsVisible(plot:GetX(),plot:GetY())==true,'PATH_NOT_VISIBLE')
            end
            local route=table.concat(path.plots,',')..'/'..table.concat(path.turns,',')
            check(#route<750,'PATH_TOO_LONG')
            check(not execute or route==expected_route,'PATH_CHANGED')
            emit('path_and_turns',route)
        end
    end
    operation(UnitOperationTypes.__OP__,params)
'''


def fragment(order):
    action=order['action']
    if action in TRAVEL or action in ATTACKS:
        op=ATTACKS.get(action,'SWAP_UNITS' if action=='swap' else 'MOVE_TO')
        return TRAVEL_LUA.replace('__OP__',op)
    if action in POSTURES:
        return f'''local h=GameInfo.UnitOperations['UNITOPERATION_{POSTURES[action]}'].Hash
        check(UnitManager.CanStartOperation(u,h,nil,false,false),'OPERATION_UNAVAILABLE')
        if execute then UnitManager.RequestOperation(u,h) end'''
    if action in COMMANDS:
        return f'''local h=UnitCommandTypes.{COMMANDS[action]}
        check(h~=nil and UnitManager.CanStartCommand(u,h,false,true),'COMMAND_UNAVAILABLE')
        if execute then UnitManager.RequestCommand(u,h,{{}}) end'''
    if action=='promote':
        return '''local row=GameInfo.UnitPromotions[key]
        check(row,'UNKNOWN_PROMOTION')
        local h=UnitCommandTypes.PROMOTE
        local ok,result=UnitManager.CanStartCommand(u,h,true,true)
        local offered=false
        for _,i in pairs(ok and result and result[UnitCommandResults.PROMOTIONS] or {}) do
            if i==row.Index then offered=true end
        end
        check(offered and UnitManager.CanStartCommand(u,h,false,true),'PROMOTION_NOT_OFFERED')
        if execute then UnitManager.RequestCommand(u,h,{[UnitCommandTypes.PARAM_PROMOTION_TYPE]=row.Index}) end'''
    mod=plus_civilian if action in plus_civilian.SPECS else plus_special
    return mod.build(action,{k:order[k] for k in SPECS[action]})


def lua(order,mode,before=None):
    validate(order)
    before=before or {}
    values=dict(boot=order['boot'],turn=order['turn'],uid=order.get('unit_id'),action=order['action'],
                ox=order.get('from_x'),oy=order.get('from_y'),tx=order.get('target_x'),ty=order.get('target_y'),
                partner=order.get('other_unit_id'),key=order.get('key'),moves=before.get('moves'),
                expected_signature=before.get('target_signature'),
                expected_route=before.get('path_and_turns'),attack=order['action'] in ATTACKS,
                execute=mode=='execute',reading=mode=='read')
    prefix=''.join(f'local {k}={json.dumps(v) if v is not None else "nil"}\n' for k,v in values.items())
    # Compare before requesting, in the same InGame invocation as CanStart*. No
    # user-supplied field names or snippets: only server-held typed observations.
    guard=[f'[{json.dumps(k)}]={json.dumps(v)}' for k,v in before.items()
           if k not in ('path_and_turns','target_signature','reachable_this_turn') and re.fullmatch('[a-z0-9_]+',k)]
    prefix+='local guard={'+','.join(guard)+'}\n'
    extra=''
    if order['action']=='activate':
        extra=WORKS_LUA+"local worksKnown=pcall(collectWorks,emit);emit('works_known',worksKnown)\n"
    body=plus_city_orders.build(order) if order['action'] in plus_city_orders.SPECS else extra+UNIT_STATE+fragment(order)
    return prefix+BASE+body+'''
    print(execute and 'ORDER|SENT' or 'ORDER|PREVIEW')
end
local ok,why=pcall(run)
if not ok then print('ORDER|ERROR|'..tostring(why)) end
print("'''+SENTINEL+'")'


def parse(lines,mode):
    states=[s[6:] for s in lines if s.startswith('ORDER|')]
    if len(states)==1 and states[0].startswith('ERROR|BLOCKED:'):
        return {'ok':False,'status':'BLOCKED','reason':states[0][14:]}
    if states!=[{'execute':'SENT','preview':'PREVIEW','read':'READ'}[mode]]:
        raise RuntimeError('missing or invalid order receipt: '+str(states)[:260])
    data={}
    for line in lines:
        if line.startswith('U|'):
            _,key,value=line.split('|',2)
            if key not in ('path_and_turns','target_signature'):
                if re.fullmatch(r'-?\d+',value): value=int(value)
                elif re.fullmatch(r'-?\d+\.\d+',value):value=float(value)
                elif value in ('true','false'): value=value=='true'
            data[key]=value
    if 'city' not in data and ('present' not in data or (data['present'] and not {'moves','x','y','id'}<=data.keys())):
        raise RuntimeError('incomplete unit snapshot')
    return {'ok':True,'status':states[0],'data':data}


def combat_evidence(order,before,after):
    """Only compare the same visible owner/full-ID, never replacement stacks."""
    me=before.get('local_player')
    targets={key[10:]:[hp,after[key]] for key,hp in before.items()
             if key.startswith('target_hp_') and not key.startswith(f'target_hp_{me}_')
             and key in after and hp>after[key]}
    city=before.get('target_city')
    is_enemy_city=city not in (-1,None,me) and me is not None
    captured=is_enemy_city and order['action']=='melee' and after.get('target_city')==me
    defenses={}
    if (is_enemy_city and city==after.get('target_city') and before.get('target_city_id') is not None
            and before['target_city_id']==after.get('target_city_id')):
        for key in ('target_district_outer','target_district_garrison'):
            if key in before and key in after and before[key]>after[key]: defenses[key]=[before[key],after[key]]
    return dict(mode=order['action'],target_hp_decreased=targets,defense_hp_decreased=defenses,
                city_owner_changed_to_self=captured,damage_observed=bool(targets or defenses),
                attack_spent=before.get('attacks',0)>after.get('attacks',before.get('attacks',0)))


def outcome(order,before,after):
    a=order['action']
    if a in plus_city_orders.SPECS: return plus_city_orders.outcome(order,before,after)
    def changed(*keys):
        return any(k in before and k in after and before[k]!=after[k] for k in keys)
    if a=='found_city' and before.get('origin_city')==-1 and after.get('origin_city')==0:
        return 'CITY_FOUNDED'
    if a=='national_park' and changed('origin_park') and after['origin_park'] is True: return 'PARK_CREATED'
    if a=='coastal_raid' and changed('target_pillaged','target_improvement'):return 'TILE_CHANGED'
    if a=='promote' and changed('promoted') and after['promoted'] is True:return 'PROMOTED'
    if a=='trade_route' and after.get('origin_trading_to') is not None and (after['origin_trading_to'],after.get('origin_trading_player'))==(before.get('target_city_id'),before.get('target_city')):
        return 'ROUTE_OBSERVED'
    if a in ('form_corps','form_army') and changed('military','partner_military'):
        return 'FORMATION_CHANGED'
    if a in ('improve','repair','repair_route','remove_feature','remove_improvement','harvest_resource','build_route','pillage') and changed(
            'origin_improvement','origin_pillaged','origin_feature','origin_resource','origin_route','origin_route_pillaged'):
        return 'TILE_CHANGED'
    if a=='activate':
        if new_works(before,after):return 'NEW_WORK_OBSERVED'
        if changed('great_actions') and 0<=after['great_actions']<before['great_actions']:return 'CHARGE_SPENT'
        return 'UNCONFIRMED'
    if a in ATTACKS:
        evidence=combat_evidence(order,before,after)
        if evidence['city_owner_changed_to_self']: return 'CITY_CAPTURE_OBSERVED'
        if evidence['attack_spent']:return 'ATTACK_SPENT'
        if evidence['damage_observed']:return 'DAMAGE_OBSERVED'
        # A city assault may immediately switch to the game-over context.
        # Activity alone confirms neither damage nor conquest; check core now.
        if a=='melee' and before.get('target_city') not in (None,-1) and changed('activity'):return 'STATE_CHANGED'
        return 'UNCONFIRMED'
    if not after['present']: return 'UNIT_GONE'
    if a in TRAVEL | {'rebase','airlift','deploy'}:
        if (after['x'],after['y'])==(order['target_x'],order['target_y']): return 'ARRIVED'
        if changed('x','y'): return 'PARTIAL'
        if changed('queued') and after['queued'] not in (-1,None):return 'QUEUED'
        return 'UNCONFIRMED'
    if a in ('escort','unescort') and changed('formation'):return 'FORMATION_CHANGED'
    if a=='upgrade' and changed('type'): return 'UPGRADED'
    if changed('activity','queued','spreads','great_actions','moves','builds','damage','x','y'):
        return 'STATE_CHANGED'
    return 'UNCONFIRMED'


def core_check(order):
    return f'''local winner=-1
pcall(function()winner=Game.GetWinningTeam() or -1 end)
if GameConfiguration.GetValue('CIV6_PLUS_BOOT')~="{order['boot']}" then print('CHECK|WORLD_CHANGED')
elseif Game.GetCurrentGameTurn()~={order['turn']} then print('CHECK|TURN_CHANGED')
elseif winner>=0 then print('CHECK|GAME_OVER')
else print('CHECK|OK') end
print("{SENTINEL}")'''


# Read-only: Game.GetWinningTeam returns TWO values (winning team, victory type
# index). GameInfo.Victories() maps that index to the game's VictoryType. This
# never guesses a type from capitals, tourism, turn limits or an eliminated UI.
TERMINAL_LUA = r'''
local function show(v)
    local s=tostring(v):gsub('[|\r\n]','?')
    return s
end
local ok_boot,boot=pcall(function() return GameConfiguration.GetValue('CIV6_PLUS_BOOT') end)
if ok_boot and type(boot)~='string' then ok_boot=false end
print('TERMINAL|boot_ok|'..tostring(ok_boot))
if ok_boot then print('TERMINAL|boot|'..show(boot)) end
local ok_player,me=pcall(function() return Game.GetLocalPlayer() end)
if ok_player and type(me)~='number' then ok_player=false end
print('TERMINAL|player_ok|'..tostring(ok_player))
if ok_player then print('TERMINAL|player|'..show(me)) end
local ok_win,winning_team,victory_index=pcall(function() return Game.GetWinningTeam() end)
print('TERMINAL|winning_ok|'..tostring(ok_win))
if ok_win then
    print('TERMINAL|winning_team|'..show(winning_team))
    print('TERMINAL|victory_index|'..show(victory_index))
end
local ok_local=false
local local_team=nil
if ok_player then
    ok_local,local_team=pcall(function() return Players[me]:GetTeam() end)
    if ok_local and (type(local_team)~='number' or local_team<0) then ok_local=false end
end
print('TERMINAL|local_team_ok|'..tostring(ok_local))
if ok_local then print('TERMINAL|local_team|'..show(local_team)) end
local ok_map=false
local victory_type=nil
if ok_win then
    ok_map,victory_type=pcall(function()
        if type(winning_team)~='number' or winning_team<0 or type(victory_index)~='number' then return nil end
        for row in GameInfo.Victories() do
            if row.Index==victory_index then return row.VictoryType end
        end
    end)
end
print('TERMINAL|mapping_ok|'..tostring(ok_map))
if ok_map then print('TERMINAL|victory_type|'..show(victory_type)) end
print("''' + SENTINEL + '''")
'''


_TERMINAL_INT = re.compile(r'-?\d{1,20}(?:\.0+)?\Z')


def _terminal_int(value):
    if not isinstance(value,str) or not _TERMINAL_INT.fullmatch(value):
        return None
    return int(value.split('.',1)[0])


def _terminal_observation(lines,boot,player):
    """Classify a probe reply as terminal, a complete non-terminal observation,
    or an unusable reply (the only case where the other Lua state may be read).
    """
    if not isinstance(boot,str) or type(player) is not int:
        return 'unusable',None
    fields={}
    for line in lines:
        if not isinstance(line,str) or not line.startswith('TERMINAL|'):
            continue
        parts=line.split('|',2)
        if len(parts)!=3 or not parts[1] or parts[1] in fields:
            return 'unusable',None
        fields[parts[1]]=parts[2]
    flags=('boot_ok','player_ok','winning_ok','local_team_ok','mapping_ok')
    if any(fields.get(flag)!='true' for flag in flags):
        return 'unusable',None
    expected=set(flags)|{'boot','player','winning_team','victory_index','local_team','victory_type'}
    if set(fields)!=expected:
        return 'unusable',None
    if fields['boot']!=boot:
        return 'observed',None
    observed_player=_terminal_int(fields['player'])
    if observed_player is None:
        return 'unusable',None
    if observed_player!=player:
        return 'observed',None
    winning_team=_terminal_int(fields['winning_team'])
    victory_index=_terminal_int(fields['victory_index'])
    local_team=_terminal_int(fields['local_team'])
    if winning_team is None or victory_index is None or local_team is None or local_team<0:
        return 'unusable',None
    if winning_team<0 or victory_index<0:
        return 'observed',None
    victory_type=fields['victory_type']
    if not re.fullmatch(r'VICTORY_[A-Z0-9_]+',victory_type):
        return 'observed',None
    return 'terminal',{'status':'GAME_WON' if winning_team==local_team else 'GAME_LOST','victoryType':victory_type}


def terminal_outcome(lines,boot,player):
    """Return a definitive same-game/same-player terminal receipt, else None."""
    return _terminal_observation(lines,boot,player)[1]


class UnitOrders:
    """One-shot tickets live only as long as the resident process. No save writes."""
    def __init__(self):
        self.records={}

    async def handle(self,conn,body):
        if not isinstance(body,dict): raise ValueError('object required')
        now=time.monotonic()
        self.records={k:v for k,v in self.records.items() if now-v['created']<1800 or v['result']['status']=='DISPATCHING'}
        mode=body.get('mode')
        if mode=='preview' and set(body)=={'mode','order'}:
            if len(self.records)>=4096: raise ValueError('Too many active receipts')
            order=body['order'];validate(order)
            ticket=secrets.token_hex(16)
        elif mode in ('execute','receipt') and set(body)==({'mode','ticket','confirm'} if mode=='execute' else {'mode','ticket'}):
            ticket=body['ticket']
            if not isinstance(ticket,str): raise ValueError('Unknown or expired ticket')
            if ticket not in self.records:
                if mode=='receipt':
                    from . import runtime_state
                    persisted = runtime_state.load_receipt('unit_order', ticket)
                    if persisted is not None:
                        return persisted
                raise ValueError('Unknown or expired ticket')
            rec=self.records[ticket];order=rec['order']
            if mode=='receipt':return rec['result']
            if body.get('confirm') is not True:raise ValueError('confirm=true required')
            if rec['result']['status']!='PREVIEW':return dict(rec['result'],duplicate=True)
            if now-rec['created']>180:raise ValueError('Preview expired')
            # Claim before first await. Never replay even after cancellation or loss of HTTP response.
            rec['result']=dict(rec['result'],ok=False,status='DISPATCHING')
        else:raise ValueError('Invalid order request')
        result=dict(ticket=ticket,order=order,ok=False,status='PREVIEW_FAILED' if mode=='preview' else 'OUTCOME_UNKNOWN')
        try:
            async with conn.exclusive():
                try:
                    await conn.refresh_lua_states(max_age=2.5)
                except TypeError:
                    await conn.refresh_lua_states()
                indexes=[i for i,n in conn.lua_states.items() if n=='InGame']
                cores=[i for i,n in conn.lua_states.items() if n=='GameCore_Tuner']
                if len(indexes)!=1 or len(cores)!=1:
                    raise RuntimeError('InGame/GameCore_Tuner unavailable or ambiguous')
                async def preflight():
                    lines=await conn.execute_in_state_once(cores[0],core_check(order),timeout=3.0)
                    checks=[s[6:] for s in lines if s.startswith('CHECK|')]
                    if len(checks)!=1: raise RuntimeError('incomplete world preflight')
                    return checks[0]
                verified=await preflight()
                if verified!='OK':
                    result.update(status='BLOCKED',reason=verified)
                    return result
                async def probe(which,start=None):
                    lines=await conn.execute_in_state_once(indexes[0],lua(order,which,start),timeout=5.0)
                    return parse(lines,which)
                if mode=='preview':
                    snap=await probe('preview')
                    if not snap['ok']:
                        out=dict(order=order,**snap)
                        reason=snap.get('reason')
                        if order['action']=='sleep' and reason=='OPERATION_UNAVAILABLE':
                            out['hint']='Combat units cannot sleep in Civ6; use fortify, alert, or skip instead.'
                        elif order['action']=='activate' and reason=='cannot_activate':
                            out['hint']='Check get_heroes() or get_gp_advisor(unit_id=...) for required district/tile.'
                        elif order['action'] in ('move','march') and reason=='NOT_AT_WAR':
                            out['hint']='Blocked by a non-hostile foreign/neutral unit or city on the target tile (not an attack). Pick another open plot via get_unit_reach().'
                        return out
                    result.update(ok=True,status='PREVIEW',before=snap['data'],expires_in=180)
                    if order['action'] in ATTACKS and (
                        snap['data'].get('ready') is False or snap['data'].get('queued') not in (None,-1)
                    ):
                        result['warning']='Unit is not ready or has a queued posture; check get_unit_targets() or wake before attacking.'
                    self.records[ticket]={'created':now,'order':order,'result':result}
                    return result
                before=rec['result']['before'];result['before']=before
                if time.monotonic()-rec['created']>180:
                    result.update(status='BLOCKED',reason='PREVIEW_EXPIRED');return result
                async def terminal_after_request():
                    expected_player=before.get('local_player')
                    if type(expected_player) is not int:
                        return None
                    # InGame first. If it is unresponsive or its reply is unusable,
                    # re-read the SAME read-only evidence in GameCore_Tuner (the
                    # state that already reported CHECK|GAME_OVER). A complete
                    # InGame observation, including an explicit non-terminal one,
                    # is never overridden by the fallback.
                    for state_index in (indexes[0],cores[0]):
                        try:
                            lines=await conn.execute_in_state_once(state_index,TERMINAL_LUA,timeout=3.0)
                        except Exception:
                            continue
                        state,terminal=_terminal_observation(lines,order['boot'],expected_player)
                        if state=='terminal':
                            return terminal
                        if state=='observed':
                            return None
                    return None
                def finish_terminal(terminal):
                    result.update(terminal)
                    result.pop('reason',None)
                    result.pop('error',None)
                    result['ok']=True
                try:
                    sent=await probe('execute',before)
                except Exception as exc:
                    terminal=await terminal_after_request()
                    if terminal: finish_terminal(terminal)
                    else: result.update(error=str(exc)[:350],status='OUTCOME_UNKNOWN')
                    return result
                if not sent['ok']:
                    result.update(sent)
                    terminal=await terminal_after_request()
                    if terminal: finish_terminal(terminal)
                    return result
                action=order['action']
                if action in ATTACKS:
                    delays=(0,.18,.3,.5,.7,.85)
                elif action=='activate':
                    delays=(0,.18,.3,.5)
                else:
                    delays=(0,.18,.18)
                for delay in delays:
                    if delay: await asyncio.sleep(delay)
                    try:
                        observed=await probe('read')
                    except Exception as exc:
                        result.update(error=str(exc)[:350],status='OUTCOME_UNKNOWN');break
                    if not observed['ok']:
                        result.update(reason=observed['reason'],status='OUTCOME_UNKNOWN');break
                    after=observed['data'];status=outcome(order,before,after)
                    result.update(after=after,status=status)
                    if action in ATTACKS:
                        evidence=combat_evidence(order,before,after)
                        result['combat']=evidence
                        if not evidence['damage_observed'] and not evidence['city_owner_changed_to_self']:
                            result['effect']='UNCONFIRMED'
                            if status=='STATE_CHANGED': break
                            continue
                        result['effect']='OBSERVED'
                    if action=='activate':result['new_works']=new_works(before,after)
                    if action in TRAVEL:
                        result['arrival']=dict(at_target=status=='ARRIVED',moves_remaining=after.get('moves'),
                            ready=after.get('ready'),recheck_before_end_turn=bool(after.get('moves')) or status!='ARRIVED',
                            next='Recheck get_unit_reach with the destination and get_movable_units; arrival does not consume all moves.')
                    if status not in ('UNCONFIRMED','PARTIAL','QUEUED','UNIT_GONE'):break
                final_error=None
                try:
                    final=await preflight()
                except Exception as exc:
                    final=None;final_error=exc
                if final!='OK':
                    terminal=await terminal_after_request()
                    if terminal: finish_terminal(terminal)
                    elif final_error is not None:
                        result.update(error=str(final_error)[:350],status='OUTCOME_UNKNOWN')
                    elif 'error' not in result:
                        result.update(status='OUTCOME_UNKNOWN',reason='WORLD_OR_TURN_CHANGED_AFTER_REQUEST')
                result['ok']=result['status'] not in ('UNIT_GONE','OUTCOME_UNKNOWN','UNCONFIRMED')
                if action in ATTACKS and result['status']=='UNCONFIRMED' and (
                    before.get('ready') is False or before.get('queued') not in (None,-1)
                ):
                    result['diagnostic']=(
                        'UNIT_NOT_READY_OR_FORTIFIED: unit was fortified/sentry or had a queued posture before attack; '
                        'check get_movable_units() and explicitly clear posture before retrying (zero auto-agency).'
                    )
                if result.get('effect')=='UNCONFIRMED' or not result['ok']:
                    result['next']='Verify the receipt and current visible state. Do not resend.'
        except Exception as exc:
            result.update(error=str(exc)[:350],status='OUTCOME_UNKNOWN' if mode=='execute' else 'PREVIEW_FAILED')
        finally:
            if mode=='execute':
                rec['result']=result
                try:
                    from . import runtime_state
                    runtime_state.save_receipt('unit_order', ticket, result)
                except Exception:
                    pass
        return result
