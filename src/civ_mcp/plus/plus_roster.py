"""Local-player unit observations. Only the resident InGame bridge is used."""
from .plus_api import tool
from .plus_observe import _capture, _probe


_INT = {"type": "integer", "minimum": 0, "maximum": 2147483647}
TOOLS = [
    tool("get_movable_units", "只读本地单位，默认列出有移动力者（含已下令）。include_exhausted 包括零移动力，ready_only 只列待命者。automated 依据可停止自动化命令推断。使用完整 unit_id。",
         {"include_exhausted": {"type": "boolean", "default": False},
          "ready_only": {"type": "boolean", "default": False}}),
    tool("get_unit_reach", "完整本地 unit_id 的本回合可见移动范围（不含原地）。可成对传目标坐标，查看全程可见的引擎路线和预计落点；不含攻击或换位判定，不下令。",
         {"unit_id": _INT, "target_x": _INT, "target_y": _INT,
          "include_map":{"type":"boolean","default":False,"description":"加一张本回合可达范围和预计落点战术图（半径 6，局部不跨地图接缝）"}}, ["unit_id"]),
]

# UnitPanel.lua:467–471,2237–2259,4054–4069; UnitFlagManager.lua:856–870.
# STOP_AUTOMATION eligibility is evidence, not a direct automation-state getter.
_UNITS = '''
read('probe_boot',function() return GameConfiguration.GetValue('CIV6_PLUS_BOOT') end)
local function info(u)
    return GameInfo.Units[u.GetUnitType and u:GetUnitType() or u:GetType()]
end
local function describe(u,k)
    put(k..'unit_id',u:GetID())
    put(k..'x',u:GetX()); put(k..'y',u:GetY()); put(k..'moves',u:GetMovesRemaining())
    read(k..'unit_type',function() return info(u).UnitType end)
    read(k..'name',function() return Locale.Lookup(u:GetName()) end)
    read(k..'max_moves',function() return u:GetMaxMoves() end)
    read(k..'hp',function() return u:GetMaxDamage()-u:GetDamage() end)
    read(k..'max_hp',function() return u:GetMaxDamage() end)
    read(k..'attacks_remaining',function() return u:GetAttacksRemaining() end)
    read(k..'build_charges',function() return u:GetBuildCharges() end)
    read(k..'military_formation',function() return u:GetMilitaryFormation() end)
    read(k..'formation_count',function() return u:GetFormationUnitCount() end)
    read(k..'formation_moves',function() return u:GetFormationMovesRemaining() end)
    read(k..'formation_max_moves',function() return u:GetFormationMaxMoves() end)
    read(k..'fortify_turns',function() return u:GetFortifyTurns() end)
    read(k..'ready',function() return u:IsReadyToMove() end)
    read(k..'queued',function()
        local dest=UnitManager.GetQueuedDestination(u)
        if type(dest)=='number' and dest>=0 then
            local plot=Map.GetPlotByIndex(dest)
            if plot and PlayersVisibility[me]:IsVisible(plot:GetX(),plot:GetY())==true then
                local x,y=plot:GetX(),plot:GetY()
                put(k..'queue_target.x',x);put(k..'queue_target.y',y)
                put(k..'at_queue_target',x==u:GetX() and y==u:GetY())
            end
        end
        return type(dest)=='number' and dest>=0
    end)
    read(k..'can_stop_automation',function()
        local hash=UnitCommandTypes and UnitCommandTypes.STOP_AUTOMATION or GameInfo.UnitCommands['UNITCOMMAND_STOP_AUTOMATION'].Hash
        return UnitManager.CanStartCommand(u,hash,false,true)
    end)
    local a=safe(function() return UnitManager.GetActivityType(u) end)
    put(k..'activity_id',a)
    read(k..'activity',function()
        if a==nil then return nil end
        for _,t in ipairs({'AWAKE','HOLD','SLEEP','HEAL','SENTRY','INTERCEPT','OPERATION'}) do
            if a==ActivityTypes['ACTIVITY_'..t] then return t end
        end
    end)
end
local function live(u)
    return u:GetX()>=0 and u:GetY()>=0 and not (u.IsDelayedDeath and u:IsDelayedDeath())
end
'''

_ROSTER = '''
local n=0
for _,u in player:GetUnits():Members() do
    if live(u) then
        n=n+1
        describe(u,'units.'..n..'.')
    end
end
put('count',n)
'''

# SelectedUnit.lua:33–60 is the movement lens (not GetReachableTargets).
# WorldInput.lua:961,1001–1010,1057–1076: turns[i] belongs to plots[i],
# with turn 1 current. As in Expanded lua/units.py:1553–1576, reject stale
# endpoints and do not ask the pathfinder for a zero-move unit.
_REACH = '''
local uid,tx,ty=__ARGS__
local unit=nil
for _,u in player:GetUnits():Members() do
    if u:GetID()==uid and live(u) then unit=u;break end
end
if not unit then put('error','unknown local unit_id');return end
describe(unit,'')
local w,h=Map.GetGridSize()
if tx and (tx>=w or ty>=h) then put('error','target outside map');return end
local vis=PlayersVisibility and PlayersVisibility[me]
if not vis then put('path_status','visibility_unavailable');return end
local origin=Map.GetPlot(unit:GetX(),unit:GetY()):GetIndex()
local function visible(i)
    if type(i)~='number' or i<0 or i>=w*h then return nil end
    local p=Map.GetPlotByIndex(i)
    if p and vis:IsVisible(p:GetX(),p:GetY())==true then return p end
end
local function point(k,p)
    put(k..'.x',p:GetX());put(k..'.y',p:GetY())
end
local def=info(unit)
if tx and tx==unit:GetX() and ty==unit:GetY() then put('path_status','at_target');return end
if def.IgnoreMoves or def.Spy or def.MakeTradeRoute then put('path_status','special_movement');return end
if unit:GetMovesRemaining()<=0 then put('path_status','exhausted');return end
if unit.HasMovedIntoZOC and unit:HasMovedIntoZOC() then put('path_status','zoc');return end
if UI and UI.IsGameCoreBusy and UI.IsGameCoreBusy() then put('path_status','busy');return end
local reach=safe(function() return UnitManager.GetReachableMovement(unit) end)
if type(reach)~='table' then put('path_status','reach_unavailable');return end
put('reach_source','UnitManager.GetReachableMovement')
local seen={}
local n=0
for _,i in ipairs(reach) do
    local p=visible(i)
    if p and i~=origin and not seen[i] then
        seen[i]=true;n=n+1;point('reachable.'..n,p)
    end
end
put('reach_count',n)
if not tx then put('path_status','not_requested');return end
if vis:IsVisible(tx,ty)~=true then put('path_status','not_visible');return end
local dest=Map.GetPlot(tx,ty):GetIndex()
if dest==origin then put('path_status','at_target');return end
put('target_reachable',seen[dest]==true)
local route=safe(function() return UnitManager.GetMoveToPathEx(unit,dest) end)
if type(route)~='table' or type(route.plots)~='table' or type(route.turns)~='table' then
    put('path_status','path_unavailable');return
end
put('path_source','UnitManager.GetMoveToPathEx')
local ids,turns=route.plots,route.turns
if #ids==0 then put('path_status','no_path');return end
if ids[1]~=origin or ids[#ids]~=dest or #turns~=#ids then put('path_status','invalid_path');return end
local points={}
local last=1
for j,i in ipairs(ids) do
    points[j]=visible(i)
    if not points[j] then put('path_status','not_visible');return end
    local t=turns[j]
    if type(t)~='number' or t%1~=0 or t<0 or (j>1 and (t<1 or t<turns[j-1])) or (j==1 and t>1) then
        put('path_status','invalid_path');return
    end
    if t<=1 then last=j end
end
for j,p in ipairs(points) do
    local k='path.'..j
    point(k,p);put(k..'.turn',turns[j])
end
put('path_count',#ids)
if last>1 and not seen[ids[last]] then put('path_status','unconfirmed_landing');return end
point('landing',points[last]);put('path_status','ok')
'''


def _classify(unit):
    if (any(type(unit.get(k)) is not int or unit[k] < 0 for k in ('unit_id', 'x', 'y'))
            or type(unit.get('moves')) not in (int, float)):
        raise ValueError('缺少完整 unit_id、坐标或移动力')
    activity = unit.get('activity')
    if unit.get('can_stop_automation') is True:
        status = 'automated'
    elif activity in ('SLEEP', 'HEAL', 'SENTRY', 'INTERCEPT'):
        status = 'sleeping'
    elif unit.get('queued') or activity in ('HOLD', 'OPERATION'):
        status = 'ordered'
    elif unit['moves'] <= 0:
        status = 'exhausted'
    elif unit.get('ready') is True:
        status = 'ready'
    else:
        status = 'not_ready' if unit.get('ready') is False else 'unknown'
    unit.update(status=status, exhausted=unit['moves'] <= 0,
                recheck_before_end_turn=unit['moves']>0 and (status=='ready' or unit.get('at_queue_target') is True))
    return unit


def _rows(data, key, count):
    rows = data.pop(key, {})
    if type(count) is not int or len(rows) != count or any(str(i) not in rows for i in range(1, count + 1)):
        raise ValueError('不完整的单位观测: ' + key)
    result = [rows[str(i)] for i in range(1, count + 1)]
    required = ('x', 'y', 'turn') if key == 'path' else ('x', 'y')
    if any(type(row.get(k)) is not int for row in result for k in required):
        raise ValueError('缺少格子或路径数据: ' + key)
    return result


def dispatch(name, args, api) -> dict:
    schema = next((t['inputSchema'] for t in TOOLS if t['name'] == name), None)
    if not schema or not isinstance(args, dict) or not set(schema['required']) <= args.keys() <= schema['properties'].keys():
        raise ValueError('未知工具或参数不符')
    roster = name == 'get_movable_units'
    if roster:
        if any(type(v) is not bool for v in args.values()):
            raise ValueError('过滤条件必须为布尔值')
        query = _ROSTER
    else:
        if ('target_x' in args) != ('target_y' in args) or any(
                type(v) is not int or not 0 <= v <= _INT['maximum'] for k,v in args.items() if k!='include_map'):
            raise ValueError('请提供完整 unit_id 和可选的成对非负目标坐标')
        if type(args.get('include_map',False)) is not bool:raise ValueError('include_map 必须为布尔值')
        query = _REACH.replace('__ARGS__', ','.join(str(args.get(k, 'nil')) for k in ('unit_id', 'target_x', 'target_y')))

    def collect(session):
        data = _probe(api, session, _UNITS + query)
        boot = data.pop('probe_boot', None)
        if boot is not None and str(boot) != session.get('boot'):
            raise ValueError('InGame 与当前对局身份不符')
        result = dict(source='InGame', player=session['player'], boot=session.get('boot'))
        if roster:
            units = [_classify(u) for u in _rows(data, 'units', data.get('count'))]
            units.sort(key=lambda u: u['unit_id'])
            result['total'] = len(units)
            result['recheck_before_end_turn'] = [u['unit_id'] for u in units if u['recheck_before_end_turn']]
            result['units'] = [u for u in units if (args.get('include_exhausted') or not u['exhausted'])
                               and (not args.get('ready_only') or u['status'] == 'ready')]
        else:
            if data.get('error') or data.get('unit_id') != args['unit_id'] or not data.get('path_status'):
                raise ValueError(data.get('error', '缺少有效的单位路径观测'))
            result['reachable'] = _rows(data, 'reachable', data.pop('reach_count', 0))
            result['path'] = _rows(data, 'path', data.pop('path_count', 0))
            result.update(_classify(data), visibility='visible_only')
            result.setdefault('target_reachable', None)
            result.setdefault('landing', None)
            if data['path_status'] == 'ok' and (not result['path'] or not result['landing']
                    or not {'x', 'y'} <= result['landing'].keys()):
                raise ValueError('缺少预期路径或落点')
            if 'target_x' in args:
                result['target'] = {'x': args['target_x'], 'y': args['target_y']}
                if data['path_status'] == 'at_target':
                    result.update(target_reachable=True, landing=result['target'],recheck_before_end_turn=data['moves']>0)
                result['at_target'] = data['path_status']=='at_target'
                result['landing_is_estimate'] = data['path_status']=='ok'
                result['action_validated'] = False
        return result

    data=_capture(api, collect)
    if not roster and args.get('include_map'):
        from . import plus_map
        layers={'terrain','borders','features','roads','cities','coordinates','front','units'}
        tiles,meta=plus_map._player(api,(data['x'],data['y'],6),layers,False)
        verify=_capture(api,collect)
        if (meta['turn']!=data['turn'] or meta['player_id']!=data['player'] or
                any(data.get(k)!=verify.get(k) for k in ('game','phase','turn','x','y','moves','path','reachable'))):
            raise ValueError('采集期间单位或地图发生变化，放弃拼接')
        data['_png']=plus_map._render(tiles,meta,layers,[],'food',tactical=data)
        data['map']=dict(meta,radius=6,clipped_reach=len([q for q in data['reachable'] if q['x']+q['y']*meta['width'] not in tiles]))
    return data
