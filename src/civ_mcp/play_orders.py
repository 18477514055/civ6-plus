"""Normal single-player operations. No arbitrary Lua or client-supplied state."""
import asyncio
import importlib
import math
import re
import secrets
import time
from .lua._helpers import SENTINEL


def modules():
    from .extensions import get_registry
    result={}
    for group in ('common','heroes','economies','decisions','actions','council','ballot'):
        mod=importlib.import_module('.play_'+group,__package__)
        for name,spec in mod.SPECS.items():
            if name in result or set(spec) & {'action','boot','turn'}:
                raise ValueError('duplicate or invalid action: '+name)
            result[name]=(group,spec,mod.LUA)
    for name,(group,spec,lua_code) in get_registry().play_actions.items():
        if name in result or set(spec) & {'action','boot','turn'}:
            raise ValueError('duplicate or invalid extension action: '+name)
        result[name]=(group,spec,lua_code)
    return result


def validate(a,registry):
    if not isinstance(a,dict) or not isinstance(a.get('action'),str) or a['action'] not in registry:
        raise ValueError('Unknown action; use play_action_catalog')
    spec=registry[a['action']][1]
    if set(a)!=set(spec)|{'boot','turn','action'}:
        raise ValueError(f'Expected boot, turn, action and {spec}')
    if not isinstance(a['boot'],str) or not re.fullmatch('[a-f0-9]{24}',a['boot']):
        raise ValueError('Invalid boot')
    for k,kind in dict(spec,turn='int').items():
        v=a[k]
        if kind=='int': valid=type(v) is int and 0<=v<=2147483647
        elif kind=='type':valid=isinstance(v,str) and re.fullmatch('[A-Z][A-Z0-9_]{0,127}',v)
        elif kind=='text':valid=isinstance(v,str) and 1<=len(v)<=48 and v.strip()==v and v.isprintable() and '|' not in v
        else:raise ValueError('Unknown parameter type: '+kind)
        if not valid:raise ValueError('Invalid '+k)


def literal(v):
    if type(v) is int:return str(v)
    if type(v) is bool:return 'true' if v else 'false'
    return '"'+v.replace('\\','\\\\').replace('"','\\"').replace('\n','\\n').replace('\r','\\r')+'"'


def table(values):
    return '{'+','.join('['+literal(k)+']='+literal(v) for k,v in values.items())+'}'


HEADER=r'''
local me=Game.GetLocalPlayer()
local player=Players[me]
local function safe(f) local ok,v=pcall(f); if ok then return v end end
local function check(ok,why) if not ok then error('BLOCKED:'..tostring(why),0) end end
local function unit(id)
    if id==nil then return nil end
    for _,u in player:GetUnits():Members() do
        if u:GetID()==id and u:GetOwner()==me and not safe(function()return u:IsDelayedDeath()end) then return u end
    end
end
local function city(id)
    for _,c in player:GetCities():Members() do if c:GetID()==id and c:GetOwner()==me then return c end end
end
local measured={}
local escapingSpyId=nil
local function put(key,v)
    local t=type(v)
    if t=='number' or t=='boolean' or t=='string' then
        local text=t..'|'..tostring(v):gsub('[\r\n]',' ')
        measured[key]=text
    end
end
local function run()
    check(me==0 and player and player:IsHuman() and player:IsAlive(),'NOT_LOCAL_HUMAN')
    check(GameConfiguration.IsHotseat()==false and GameConfiguration.IsAnyMultiplayer()==false,'NOT_SINGLE_PLAYER')
    check(GameConfiguration.GetValue('CIV6_PLUS_BOOT')==a.boot,'WORLD_CHANGED')
    if Game.GetCurrentGameTurn then check(Game.GetCurrentGameTurn()==a.turn,'TURN_CHANGED') end
    if a.unit_id then
        local u=unit(a.unit_id); put('actor.present',u~=nil)
        if u then
            put('actor.x',u:GetX());put('actor.y',u:GetY());put('actor.moves',u:GetMovesRemaining())
            put('actor.charges',safe(function()return u:GetActionCharges()end))
        end
        if not reading then check(u,'UNIT_GONE') end
    end
    local x,y=a.target_x or a.x,a.target_y or a.y
    if x and y then
        local w,h=Map.GetGridSize();check(x<w and y<h,'OUT_OF_BOUNDS')
        local v=PlayersVisibility[me];check(v and v:IsVisible(x,y)==true,'NOT_VISIBLE')
        local occupied=safe(function()
            local ids={}
            for _,u in pairs(Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY) or {}) do
                if v:IsUnitVisible(u)==true then
                    ids[#ids+1]=u:GetOwner()..':'..u:GetID()..':'..u:GetDamage()
                end
            end
            table.sort(ids);return table.concat(ids,',')
        end)
        put('target.occupants',occupied)
        put('target.improvement',safe(function()return Map.GetPlot(x,y):GetImprovementType()end))
        if meeting==false and a.target_x and not reading then check(occupied~=nil,'UNKNOWN_TARGET') end
    end
    if not reading then
        check(player:IsTurnActive() or (meeting and Game.GetWorldCongress():IsInSession()),'NOT_ACTIVE')
        check(not safe(function() return UI.IsGameCoreBusy() end),'GAME_BUSY')
        check(not safe(function() return GameConfiguration.IsPaused() end),'GAME_PAUSED')
    end
'''

FOOTER=r'''
end
local sending=false
local ok,err=pcall(function()
    run()
    if expected then
        for k,v in pairs(expected) do check(measured[k]==v,'STALE_'..k) end
        for k,v in pairs(measured) do check(expected[k]==v,'STALE_'..k) end
        execute=true; sending=true;run()
    end
end)
if ok then
    for k,v in pairs(measured) do print('PLAY_FIELD|'..k..'|'..v) end
    print('PLAY_RESULT|OK')
else
    print('PLAY_RESULT|'..(sending and 'UNKNOWN:' or '')..tostring(err):gsub('[\r\n]',' '))
end
'''


def script(order,entry,reading=False,expected=None):
    group,_,body=entry
    return ('local a='+table(order)+'\nlocal execute=false\nlocal reading='+literal(reading)+
            '\nlocal meeting='+literal(group in ('council','ballot'))+'\nlocal expected='+(table(expected) if expected is not None else 'nil')+
            '\n'+HEADER+body+'\n'+FOOTER+f'print("{SENTINEL}")')


def parse(lines):
    result=[s.split('|',1)[1] for s in lines if s.startswith('PLAY_RESULT|')]
    if len(result)!=1:raise RuntimeError('missing/ambiguous receipt')
    if result[0]!='OK':
        if result[0].startswith('BLOCKED:'):raise Blocked(result[0])
        raise RuntimeError(result[0][:320])
    raw={};data={}
    for s in lines:
        if not s.startswith('PLAY_FIELD|'):continue
        _,k,t,v=s.split('|',3)
        if k in raw or not re.fullmatch(r'[\w.:_-]{1,140}',k):raise RuntimeError('invalid or duplicate observation')
        raw[k]=t+'|'+v
        if t=='number':
            n=int(v) if re.fullmatch(r'-?\d+',v) else float(v)
            if not math.isfinite(n):raise RuntimeError('invalid number')
            data[k]=n
        elif t=='boolean':data[k]=v=='true'
        elif t=='string':data[k]=v
        else:raise RuntimeError('invalid observation')
    return raw,data


class Blocked(Exception):pass


class PlayOrders:
    def __init__(self,registry=None,game_state=None):
        self.gs=game_state
        self.registry=modules() if registry is None else registry
        self.records={}

    async def handle(self,conn,body):
        if not isinstance(body,dict):raise ValueError('object required')
        mode=body.get('mode');now=time.monotonic()
        if mode=='catalog' and set(body)=={'mode'}:
            return {'ok':True,'protocol':1,'actions':{k:{'group':g,'params':s} for k,(g,s,_) in self.registry.items()}}
        self.records={k:r for k,r in self.records.items() if now-r['t']<1800 or r['result']['status']=='DISPATCHING'}
        if mode=='preview' and set(body)=={'mode','order'}:
            if len(self.records)>=2048:raise ValueError('receipt limit')
            order=body['order'];validate(order,self.registry);order=order.copy()
            ticket=secrets.token_hex(16)
        elif mode in ('execute','receipt') and set(body)==({'mode','ticket','confirm'} if mode=='execute' else {'mode','ticket'}):
            ticket=body['ticket']
            if type(ticket) is not str:raise ValueError('Unknown or expired ticket')
            if ticket not in self.records:
                if mode=='receipt':
                    from . import runtime_state
                    persisted = runtime_state.load_receipt('play_order', ticket)
                    if persisted is not None:
                        return persisted
                raise ValueError('Unknown or expired ticket')
            rec=self.records[ticket];order=rec['order']
            if mode=='receipt':return rec['result']
            if body['confirm'] is not True:raise ValueError('confirm=true required')
            if rec['result']['status']!='PREVIEW':return dict(rec['result'],duplicate=True)
            if now-rec['t']>180:
                rec['result']=dict(rec['result'],ok=False,status='BLOCKED',reason='PREVIEW_EXPIRED')
                return rec['result']
            rec['result']=dict(rec['result'],ok=False,status='DISPATCHING')
        else:raise ValueError('Invalid play request')
        entry=self.registry[order['action']]
        result=dict(order=order,ticket=ticket,ok=False,status='PREVIEW_FAILED' if mode=='preview' else 'OUTCOME_UNKNOWN')
        dispatched=False
        try:
            async with conn.exclusive():
                try:
                    await conn.refresh_lua_states(max_age=2.5)
                except TypeError:
                    await conn.refresh_lua_states()
                def index(name):
                    ids=[i for i,v in conn.lua_states.items() if v==name]
                    if len(ids)!=1:raise Blocked('missing/ambiguous '+name)
                    return ids[0]
                core=index('GameCore_Tuner');ui=index('InGame')
                async def verify():
                    code=(f"local ok=GameConfiguration.GetValue('CIV6_PLUS_BOOT')=='{order['boot']}' and Game.GetCurrentGameTurn()=={order['turn']} "
                          f"and (Game.GetWinningTeam() or -1)<0;print(ok and 'PLAY_CORE|OK' or 'PLAY_CORE|STALE');print('{SENTINEL}')")
                    lines=await conn.execute_in_state_once(core,code,timeout=3)
                    if [v for v in lines if v.startswith('PLAY_CORE|')]!=['PLAY_CORE|OK']:raise Blocked('WORLD_TURN_OR_END_CHANGED')
                async def probe(**kw):
                    code=script(order,entry,**kw)
                    if len(code.encode())>64000:raise Blocked('payload too large')
                    return parse(await conn.execute_in_state_once(ui,code,timeout=5))
                await verify()
                if mode=='preview':
                    raw,before=await probe()
                    await verify()
                    result.update(status='PREVIEW',ok=True,before=before,expires_in=180)
                    self.records[ticket]={'t':now,'result':result,'order':order,'raw':raw}
                else:
                    if time.monotonic()-rec['t']>180:raise Blocked('PREVIEW_EXPIRED')
                    result['before']=rec['result']['before']
                    _,sent=await probe(expected=rec['raw'])
                    dispatched=True
                    if sent.get('end_requested') is True and self.gs is not None and not getattr(self.gs,'_pending_end_turn',False):
                        self.gs._pending_end_turn=True
                        self.gs._pending_end_turn_from=order['turn']
                        self.gs._pending_boot=order['boot']
                        self.gs._resume_allowed=False
                        self.gs._turn_receipt=None
                        self.gs._pending_blocked=False
                        self.gs._last_snapshot=None
                        result['end_requested']=True
                    await asyncio.sleep(.18)
                    _,after=await probe(reading=True)
                    await verify()
                    before=result['before']
                    markers={'request_sent','submission_requested','end_requested','reserved_favor'}
                    changed=sorted(k for k in after.keys() & before.keys() if before[k]!=after[k] and k not in markers)
                    result['request_markers']={k:after[k] for k in markers if k in after}
                    result.update(after=after,changed=changed,ok=bool(changed),status='CHANGE_OBSERVED' if changed else 'UNCONFIRMED',
                                  note='Observed fields are evidence, not proof of causation. Never resend without checking the game.')
        except Blocked as e:
            result.update(status='OUTCOME_UNKNOWN' if dispatched else 'BLOCKED',reason=str(e)[:320])
        except Exception as e:
            result.update(error=str(e)[:320])
        finally:
            if mode=='execute':
                rec['result']=result
                try:
                    from . import runtime_state
                    runtime_state.save_receipt('play_order', ticket, result)
                except Exception:
                    pass
            elif not result['ok']:result.pop('ticket',None)
        return result
