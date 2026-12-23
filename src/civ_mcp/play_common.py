"""Explicit human UI choices; do not dismiss arbitrary notifications."""
SPECS = {
    'rename_city': {'city_id':'int','name':'text'},
    'district_strike': {'city_id':'int','district_id':'int','x':'int','y':'int'},
    'purchase_district': {'city_id':'int','district':'type','yield_type':'type','x':'int','y':'int'},
    'review_notification': {'notification_id':'int','blocking':'type'},
    'spy_escape': {'notification_id':'int','district':'type'},
}

LUA = r'''
if a.action=='rename_city' then
    local c=city(a.city_id)
    put('name',c and c:GetName())
    if reading then return end
    check(c and c:GetName()~=a.name,'INVALID_CITY_OR_UNCHANGED')
    local args={[CityCommandTypes.PARAM_NAME]=a.name}
    check(CityManager.CanStartCommand(c,CityCommandTypes.NAME_CITY,args),'CANNOT_NAME')
    if execute then CityManager.RequestCommand(c,CityCommandTypes.NAME_CITY,args) end
elseif a.action=='purchase_district' then
    -- ProductionPanel.ComposeDistrictForPurchase and StrategicView_MapPlacement.
    local c=city(a.city_id);check(c,'NO_CITY')
    local gold=a.yield_type=='YIELD_GOLD'
    check(gold or a.yield_type=='YIELD_FAITH','INVALID_YIELD')
    local fund=gold and player:GetTreasury() or player:GetReligion()
    local row=GameInfo.Districts[a.district];check(row and row.RequiresPlacement,'INVALID_DISTRICT')
    local y=GameInfo.Yields[a.yield_type].Index
    local plot=Map.GetPlot(a.x,a.y);check(plot,'INVALID_PLOT')
    local occupant=plot:GetDistrictType()
    local balance
    if gold then balance=fund:GetGoldBalance() else balance=fund:GetFaithBalance() end
    put('balance',balance);put('district_index',occupant);put('feature_index',plot:GetFeatureType())
    put('plot_owner',plot:GetOwner());put('district_hash',row.Hash)
    if reading then return end
    check(occupant==-1 and plot:GetOwner()==me,'REQUIRES_EMPTY_OWN_PLOT')
    check(not c:GetBuildQueue():HasBeenPlaced(row.Hash),'ALREADY_PLACED')
    check(plot:CanHaveDistrict(row.Index,me,a.city_id),'INVALID_PLACEMENT')
    local args={[CityOperationTypes.PARAM_X]=a.x,[CityOperationTypes.PARAM_Y]=a.y,
        [CityOperationTypes.PARAM_DISTRICT_TYPE]=row.Hash,[CityCommandTypes.PARAM_YIELD_TYPE]=y}
    local can,results=CityManager.CanStartCommand(c,CityCommandTypes.PURCHASE,args,true)
    check(can==true,'PURCHASE_NOT_AVAILABLE')
    local cost=c:GetGold():GetPurchaseCost(y,row.Hash)
    check(type(cost)=='number' and cost>=0 and cost<=balance and fund:CanAfford(a.city_id,row.Hash),'CANNOT_AFFORD')
    put('cost',cost)
    for i,v in ipairs((results or {})[CityOperationResults.SUCCESS_CONDITIONS] or {}) do
        put('condition.'..i,Locale.Lookup(v))
    end
    if execute then CityManager.RequestCommand(c,CityCommandTypes.PURCHASE,args) end
elseif a.action=='district_strike' then
    local c=city(a.city_id)
    local d=nil
    if c then for _,v in player:GetDistricts():Members() do
        if v:GetID()==a.district_id and v:GetCity() and v:GetCity():GetID()==a.city_id then d=v end
    end end
    check(d,'NO_LOCAL_DISTRICT')
    local vis=PlayersVisibility[me]
    check(vis:IsVisible(a.x,a.y),'NOT_VISIBLE')
    local targets={}
    for _,v in pairs(Units.GetUnitsInPlotLayerID(a.x,a.y,MapLayers.ANY) or {}) do
        if vis:IsUnitVisible(v) and (v:GetOwner()==63 or player:GetDiplomacy():IsAtWarWith(v:GetOwner())) then
            targets[#targets+1]=v:GetOwner()..':'..v:GetID()..':'..v:GetDamage()
        end
    end
    table.sort(targets);put('targets',table.concat(targets,','))
    if reading then return end
    check(#targets>0,'NO_VISIBLE_ENEMY')
    local args={[UnitOperationTypes.PARAM_X]=a.x,[UnitOperationTypes.PARAM_Y]=a.y}
    check(CityManager.CanStartCommand(d,CityCommandTypes.RANGE_ATTACK,args),'CANNOT_FIRE')
    if execute then CityManager.RequestCommand(d,CityCommandTypes.RANGE_ATTACK,args) end
else
    local bt=a.blocking or 'ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE'
    local e=NotificationManager.Find(me,a.notification_id)
    local active=e~=nil and not e:IsDismissed() and EndTurnBlockingTypes[bt]~=nil and e:GetEndTurnBlocking()==EndTurnBlockingTypes[bt]
    put('active',active)
    if reading then return end
    check(active,'NOT_PENDING')
    put('message',e:GetMessage())
    if a.action=='spy_escape' then
        -- Only safe while this exact escape notification is pending.
        check(NotificationManager.GetFirstEndTurnBlocking(me)==EndTurnBlockingTypes[bt],'ESCAPE_NOT_FIRST_BLOCKER')
        if not execute then escapingSpyId=player:GetDiplomacy():GetNextEscapingSpyID() end
        local id=escapingSpyId
        local spy=unit(id);check(spy,'NO_ESCAPING_SPY');put('spy',id)
        local c=Cities.GetPlotPurchaseCity(spy:GetX(),spy:GetY());check(c,'NO_CITY')
        local chosen=nil
        for _,name in ipairs({'DISTRICT_AERODROME','DISTRICT_HARBOR','DISTRICT_COMMERCIAL_HUB','DISTRICT_CITY_CENTER'}) do
            local row=GameInfo.Districts[name]
            if row and (name=='DISTRICT_CITY_CENTER' or c:GetDistricts():HasDistrict(row.Index,true,true)) then
                put(name,true);if a.district==name then chosen=row.Index end
            end
        end
        check(chosen~=nil,'ROUTE_NOT_AVAILABLE')
        if execute then UI.RequestPlayerOperation(me,PlayerOperations.SET_ESCAPE_ROUTE,{[PlayerOperations.PARAM_DISTRICT_TYPE]=chosen}) end
    elseif bt=='ENDTURN_BLOCKING_CONSIDER_GOVERNMENT_CHANGE' then
        if execute then player:GetCulture():SetGovernmentChangeConsidered(true) end
    elseif bt=='ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN' then
        if execute then player:GetInfluence():SetGivingTokensConsidered(true) end
    elseif bt=='ENDTURN_BLOCKING_GOVERNOR_IDLE' then
        if execute then NotificationManager.Dismiss(me,a.notification_id) end
    elseif bt=='ENDTURN_BLOCKING_WORLD_CONGRESS_LOOK' then
        if execute then UI.RequestPlayerOperation(me,PlayerOperations.WORLD_CONGRESS_LOOKED_AT_AVAILABLE,{}) end
    else check(false,'ACTIONABLE_DECISION_NOT_DISMISSIBLE') end
end
'''
