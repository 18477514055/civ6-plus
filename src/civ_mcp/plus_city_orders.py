"""City micro: reuse the single-use resident order flow, never mutate GameCore."""
import json
import re

SPECS={
    'citizen_click': ('city_id','target_x','target_y'),
    'transfer_tile': ('city_id','target_x','target_y'),
    'move_work': ('city_id','building','slot','work_index','to_city_id','to_building','to_slot'),
}


def validate(order):
    if order.keys()!={'boot','turn','action',*SPECS[order['action']]}:
        raise ValueError('wrong city order parameters')
    if not isinstance(order['boot'],str) or not re.fullmatch('[0-9a-f]{24}',order['boot']):
        raise ValueError('missing Plus boot')
    for k,v in order.items():
        if k in ('boot','action'): continue
        if k in ('building','to_building'):
            if not isinstance(v,str) or not re.fullmatch('BUILDING_[A-Za-z0-9_]{1,110}',v):raise ValueError(k)
        elif type(v) is not int or not 0<=v<=2147483647:raise ValueError(k)


HEADER='''
local function own(id)
    for _,city in p:GetCities():Members() do
        if city:GetID()==id and city:GetOwner()==me then return city end
    end
    reject('UNKNOWN_CITY')
end
local city=own(city_id)
emit('city',city_id)
local function verify()
    if execute then for k,v in pairs(guard) do check(observed[k]==v,'STALE_'..k) end end
end
'''

# Base/Assets/UI/WorldView/PlotInfo.lua:55–78,363–375,433–449.
TILE='''
local plot=Map.GetPlot(target_x,target_y)
check(plot and plot:GetX()==target_x and plot:GetY()==target_y and plot:GetOwner()==me,'NOT_OWN_PLOT')
local owner=Cities.GetPlotPurchaseCity(plot)
check(owner and owner:GetOwner()==me,'UNKNOWN_TILE_CITY')
emit('assigned_city',owner:GetID())
local managing=action=='citizen_click'
local command=managing and CityCommandTypes.MANAGE or CityCommandTypes.SWAP_TILE_OWNER
local params={}
if managing then
    check(owner:GetID()==city_id,'WRONG_TILE_CITY')
    params[CityCommandTypes.PARAM_MANAGE_CITIZEN]=true
else
    params[CityCommandTypes.PARAM_SWAP_TILE_OWNER]=true
end
if not reading or managing then
    local choices=CityManager.GetCommandTargets(city,command,params)
    local idx=nil
    for j,t in pairs(choices and choices[CityCommandResults.PLOTS] or {}) do
        if t==plot:GetIndex() then idx=j;break end
    end
    check(idx,'PLOT_NOT_OFFERED')
    if managing then
        emit('workers',choices[CityCommandResults.CITIZENS][idx])
        emit('locked',choices[CityCommandResults.LOCKED_CITIZENS][idx])
        emit('capacity',choices[CityCommandResults.MAX_CITIZENS][idx])
        check(observed.locked~=nil and observed.workers~=nil,'UNKNOWN_CITIZENS')
    else check(owner:GetID()~=city_id,'ALREADY_ASSIGNED') end
end
verify()
if execute then
    params[CityCommandTypes.PARAM_X]=target_x;params[CityCommandTypes.PARAM_Y]=target_y
    CityManager.RequestCommand(city,command,params)
end
'''

# Base/Assets/UI/GreatWorksOverview.lua:764–805,814–869,907–914.
WORK='''
local function space(c,key,index)
    local b=c:GetBuildings();local info=GameInfo.Buildings[key]
    check(info and b:HasBuilding(info.Index),'NO_BUILDING')
    local id=info.Index;local n=b:GetNumGreatWorkSlots(id)
    check(n and index<n,'INVALID_SLOT')
    local work=b:GetGreatWorkInSlot(id,index)
    check(type(work)=='number','UNKNOWN_WORK')
    local slotKind=GameInfo.GreatWorkSlotTypes[b:GetGreatWorkSlotType(id,index)].GreatWorkSlotType
    return {b=b,id=id,count=n,idx=work,kind=slotKind}
end
local src=space(city,building,slot)
local dst=space(own(to_city_id),to_building,to_slot)
emit('source_work',src.idx);emit('destination_work',dst.idx)
if not reading then
    check(src.idx==work_index and src.idx~=dst.idx,'WRONG_WORK')
    local function fits(a,b)
        if a.idx==-1 then return end
        local t=GameInfo.GreatWorks[a.b:GetGreatWorkTypeFromIndex(a.idx)].GreatWorkObjectType
        if t=='GREATWORKOBJECT_ARTIFACT' then
            for _,box in ipairs({a,b}) do for i=0,box.count-1 do
                check(box.b:GetGreatWorkInSlot(box.id,i)>=0,'ARTIFACT_MUSEUM_NOT_FULL')
            end end
        elseif t=='GREATWORKOBJECT_SCULPTURE' or t=='GREATWORKOBJECT_LANDSCAPE' or
               t=='GREATWORKOBJECT_PORTRAIT' or t=='GREATWORKOBJECT_RELIGIOUS' then
            check(a.b:GetTurnFromIndex(a.idx)+(GlobalParameters.GREATWORK_ART_LOCK_TIME or 10)<=turn,'ART_LOCKED')
        end
        for row in GameInfo.GreatWork_ValidSubTypes() do
            if row.GreatWorkSlotType==b.kind and row.GreatWorkObjectType==t then return end
        end
        reject('SLOT_NOT_COMPATIBLE')
    end
    fits(src,dst);fits(dst,src);verify()
    if execute then
        local op=PlayerOperations
        UI.RequestPlayerOperation(me,op.MOVE_GREAT_WORK,{[op.PARAM_PLAYER_ONE]=me,[op.PARAM_CITY_SRC]=city_id,
            [op.PARAM_CITY_DEST]=to_city_id,[op.PARAM_BUILDING_SRC]=src.id,[op.PARAM_BUILDING_DEST]=dst.id,
            [op.PARAM_GREAT_WORK_INDEX]=work_index,[op.PARAM_SLOT]=to_slot})
    end
end
'''


def build(order):
    validate(order)
    fields=''.join(f'local {k}={json.dumps(order[k])}\n' for k in SPECS[order['action']])
    return fields+HEADER+(WORK if order['action']=='move_work' else TILE)+"\nif reading then print('ORDER|READ');return end\n"


def outcome(order,before,after):
    if order['action']=='move_work':
        if (before['source_work'],before['destination_work'])==(after['destination_work'],after['source_work']):return 'WORK_MOVED'
    elif order['action']=='transfer_tile':
        if after['assigned_city']==order['city_id']:return 'TILE_TRANSFERRED'
    elif any(before[k]!=after[k] for k in ('workers','locked')):return 'CITIZENS_CHANGED'
    return 'UNCONFIRMED'
