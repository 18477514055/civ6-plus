"""Player orders via Expanded's typed route (not the lab or arbitrary Lua)."""
import re
from .plus_api import tool
from .plus_observe import _capture, _probe

ROUTE='/api/plus/unit-order'
GROUPS={
    'position':'move march swap melee ranged air_attack airlift rebase deploy coastal_raid trade_route',
    'pair':'escort form_corps form_army',
    'key':'improve promote',
    'here':('skip fortify heal sleep alert explore wake stop_automation cancel upgrade unescort pillage '
            'found_city repair repair_route remove_feature remove_improvement harvest_resource build_route '
            'spread_religion activate remove_heresy launch_inquisition national_park rock_concert'),
}
PARAMS={'position':('target_x','target_y'),'pair':('other_unit_id',),'key':('key',),'here':()}
SPECS={name:PARAMS[k] for k,v in GROUPS.items() for name in v.split()}
INT={'type':'integer','minimum':0,'maximum':2147483647}
FLAG={'type':'boolean'}
TICKET={'type':'string','pattern':'^[0-9a-f]{32}$'}
BASE={'boot':{'type':'string','pattern':'^[0-9a-f]{24}$','description':'get_movable_units 返回的本局 boot（不是 lab run）'},
      'turn':INT,'unit_id':INT,'from_x':INT,'from_y':INT}
XY={'target_x':INT,'target_y':INT}
CITY={'city_id':INT,'boot':BASE['boot'],'turn':INT}
WORK={**CITY,'building':{'type':'string'},'slot':INT,'work_index':INT,'to_city_id':INT,'to_building':{'type':'string'},'to_slot':INT}
TOOLS=[tool('unit_order_catalog','离线查看正常单位命令与参数。无需 lab，不授予移动力、不结束回合。'),
       tool('manage_city_tile','citizen_click 模拟一次市民格点击；transfer_tile 把本国其他城市可让出的地块划给 city_id。默认预览，confirm=true 才请求。',
            {**CITY,**XY,'action':{'type':'string','enum':['citizen_click','transfer_tile']},'confirm':FLAG},[*CITY,*XY,'action']),
       tool('move_great_work','按本国两城、建筑 Type、槽位（0 起）和作品索引移放或交换巨作。默认预览，confirm=true 才请求。',
            {**WORK,'confirm':FLAG},list(WORK)),
       tool('get_unit_targets','只读：按完整 ID 查可见近战/远程/空袭候选格、同格护送或合军候选、当前位置可选改良和晋升。候选仍需逐项预检。',
            {'unit_id':INT},['unit_id']),
       tool('move_unit','Plus 单人局移动一支单位。默认预览；confirm=true 时预检后立即下令一次。默认限本回合，march=true 允许跨回合排队。不会改为攻击。',
            {**BASE,**XY,'march':FLAG,'confirm':FLAG},[*BASE,*XY]),
       tool('preview_unit_order','只预览：完整单位 ID、回合、原坐标、boot；目标格传 target_x/y，护送或合军传 other_unit_id，改良或晋升传 key。返回一次性 ticket。',
            {**BASE,'action':{'type':'string','enum':sorted(SPECS)},**XY,'other_unit_id':INT,'key':{'type':'string'}},[*BASE,'action']),
       tool('execute_unit_order','用同局同回合预览票据执行一次并回读状态（也接受市民、地块或巨作工具生成的票据）。结果未知时不要重发。',
            {'ticket':TICKET,'confirm':FLAG},['ticket','confirm']),
       tool('get_unit_order_receipt','查询常驻服务中的单位指令回执，不重复下令。重启后票据失效。',{'ticket':TICKET},['ticket'])]

# Base UI WorldView/SelectedUnit.lua:47–85 and Panels/UnitPanel.lua:416–438,558–574.
TARGETS='''
local u=nil
for _,unit in player:GetUnits():Members() do if unit:GetID()==__UID__ then u=unit;break end end
assert(u and u:GetX()>=0 and u:GetY()>=0,'unknown local unit')
put('unit_id',u:GetID());put('x',u:GetX());put('y',u:GetY());put('moves',u:GetMovesRemaining())
local vis=PlayersVisibility[me]
local function candidate(kind,idx)
    local plot=Map.GetPlotByIndex(idx)
    if not plot then return end
    local x,y=plot:GetX(),plot:GetY()
    if not vis:IsVisible(x,y) then return end
    local function enemy(i) return i~=me and (i==63 or player:GetDiplomacy():IsAtWarWith(i)) end
    local city=Cities.GetCityInPlot(x,y)
    local found=city and enemy(city:GetOwner())
    for _,v in pairs(Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY) or {}) do
        if vis:IsUnitVisible(v) and enemy(v:GetOwner()) then found=true end
    end
    if not found or (kind=='melee' and Map.GetPlotDistance(u:GetX(),u:GetY(),x,y)~=1) then return end
    local k='options.'..kind..'.'..idx..'.'
    put(k..'target_x',x);put(k..'target_y',y)
end
local function scan(kind,fn)
    local ok=pcall(fn);put('available.'..kind,ok)
end
scan('melee',function()
    if u:GetMovesRemaining()>0 and u:GetAttacksRemaining()>0 then
        for _,idx in ipairs(UnitManager.GetReachableTargets(u) or {}) do candidate('melee',idx) end
    end
end)
for kind,h in pairs({ranged=UnitOperationTypes.RANGE_ATTACK,air_attack=UnitOperationTypes.AIR_ATTACK}) do
    scan(kind,function()
        if u:GetMovesRemaining()<=0 or u:GetAttacksRemaining()<=0 then return end
        local r=UnitManager.GetOperationTargets(u,h)
        for i,idx in ipairs(r[UnitOperationResults.PLOTS] or {}) do
            if r[UnitOperationResults.MODIFIERS][i]==UnitOperationResults.MODIFIER_IS_TARGET then candidate(kind,idx) end
        end
    end)
end
for kind,h in pairs({escort=UnitCommandTypes.ENTER_FORMATION,form_corps=UnitCommandTypes.FORM_CORPS,form_army=UnitCommandTypes.FORM_ARMY}) do
    scan(kind,function()
        local r
        if kind=='escort' then local ok;ok,r=UnitManager.CanStartCommand(u,h,nil,true);if not ok then return end
        else r=UnitManager.GetCommandTargets(u,h) end
        for _,ref in ipairs(r[UnitCommandResults.UNITS] or {}) do
            local v=player:GetUnits():FindID(ref.id)
            if (ref.player==nil or ref.player==me) and v and v:GetOwner()==me and v:GetID()~=u:GetID() then
                put('options.'..kind..'.'..v:GetID()..'.other_unit_id',v:GetID())
            end
        end
    end)
end
scan('improve',function()
    local params={[UnitOperationTypes.PARAM_X]=u:GetX(),[UnitOperationTypes.PARAM_Y]=u:GetY()}
    local ok,r=UnitManager.CanStartOperation(u,UnitOperationTypes.BUILD_IMPROVEMENT,nil,params,true)
    if ok then for _,i in ipairs(r[UnitOperationResults.IMPROVEMENTS] or {}) do
        put('options.improve.'..i..'.key',GameInfo.Improvements[i].ImprovementType)
    end end
end)
scan('promote',function()
    local ok,r=UnitManager.CanStartCommand(u,UnitCommandTypes.PROMOTE,true,true)
    if ok then for _,i in pairs(r[UnitCommandResults.PROMOTIONS] or {}) do
        put('options.promote.'..i..'.key',GameInfo.UnitPromotions[i].UnitPromotionType)
    end end
end)
'''


def dispatch(name,args,api):
    schema=next(t['inputSchema'] for t in TOOLS if t['name']==name)
    if not isinstance(args,dict) or not set(schema['required'])<=args.keys()<=schema['properties'].keys():
        raise ValueError('参数不全或包含额外字段')
    for k,v in args.items():
        spec=schema['properties'][k]
        if spec['type']=='boolean' and type(v) is not bool: raise ValueError(k)
        if spec['type']=='integer' and (type(v) is not int or not 0<=v<=2147483647): raise ValueError(k)
        if spec['type']=='string' and (not isinstance(v,str) or not re.fullmatch(spec.get('pattern','[A-Za-z0-9_]{1,128}'),v)):
            raise ValueError(k)
    if name=='unit_order_catalog':
        return {'actions':SPECS,'required':list(BASE),'mode':'Plus single player; no lab grants',
                'notes':'move 本回合，march 可排队，swap 换位；melee/ranged/air_attack 仅已交战且可见。improve 用 IMPROVEMENT_*，promote 用 PROMOTION_*。'}
    if name=='get_unit_targets':
        def collect(session):
            row=_probe(api,session,TARGETS.replace('__UID__',str(args['unit_id'])))
            if row.get('unit_id')!=args['unit_id']:raise ValueError('单位不匹配')
            options=row.pop('options',{})
            row['candidates']=[dict(action=k,**item) for k,group in sorted(options.items())
                               if row.get('available',{}).get(k) for item in group.values()]
            row.update(boot=session.get('boot'),target_validated=False)
            return row
        return _capture(api,collect)
    if name=='get_unit_order_receipt':
        return api.request(ROUTE,{'mode':'receipt',**args})
    if name=='execute_unit_order':
        if args['confirm'] is not True: raise ValueError('confirm=true required')
        return commit(api,args['ticket'])
    order=args.copy()
    if name in ('manage_city_tile','move_great_work'):
        if name=='move_great_work':order['action']='move_work'
        elif order['action'] not in ('transfer_tile','citizen_click'):raise ValueError('unknown tile action')
        immediate=order.pop('confirm',False)
        return preview(api,order,immediate)
    immediate=False
    if name=='move_unit':
        order['action']='march' if order.pop('march',False) else 'move'
        immediate=order.pop('confirm',False)
    action=order['action']
    if action not in SPECS or order.keys()!={*BASE,'action',*SPECS[action]}:
        raise ValueError('请用 unit_order_catalog 核对本动作所需参数')
    return preview(api,order,immediate)


def preview(api,order,immediate):
    try:
        result=api.request(ROUTE,{'mode':'preview','order':order})
    except RuntimeError as exc:
        if 'Expanded 404:' in str(exc):
            raise RuntimeError('常驻端尚无单位指令路由。请检查 civ6 plus 安装；未下令。') from exc
        raise
    if immediate and result.get('status')=='PREVIEW' and result.get('ok') is True and result.get('order')==order:
        return commit(api,result['ticket'])
    return result


def commit(api,ticket):
    try:
        return api.request(ROUTE,{'mode':'execute','ticket':ticket,'confirm':True})
    except Exception as exc:
        return {'ok':False,'status':'OUTCOME_UNKNOWN','ticket':ticket,'detail':str(exc)[:260],
                'next':'先查 get_unit_order_receipt 和单位实际位置，不重新发送。'}
