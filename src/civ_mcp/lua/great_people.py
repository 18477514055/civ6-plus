"""Great People domain — Lua builders and parsers."""

from __future__ import annotations

import asyncio

from civ_mcp.lua._helpers import SENTINEL, _bail, _bail_lua, _int, _lua_owned_unit
from civ_mcp.lua.models import GPAdvisorCity, GPAdvisorResult, GreatPersonInfo


# GreatPeoplePopup.lua:241–285, 323–325, 351, 726–739, 797–801. A false
# CanRecruitPerson is not a reason. Independent reads preserve unknowns.
_GP_STATUS = r'''
local function safe(fn)
    local ok,v=pcall(fn); if ok then return v end; return nil
end
local function text(v)
    if v==nil then return '?' end
    return (tostring(v):gsub('[|\r\n]','/'))
end
local function status(entry)
    local id,c=entry.Individual,entry.Class
    local s={cost=entry.Cost}
    local points=safe(function()return Players[me]:GetGreatPeoplePoints()end)
    s.points=safe(function()return points:GetPointsTotal(c)end)
    s.rate=safe(function()return points:GetPointsPerTurn(c)end)
    if id==nil then s.reason='NO_CURRENT_CANDIDATE';return s end
    s.recruit=safe(function()return gp:CanRecruitPerson(me,id)end)
    s.reject=safe(function()return gp:CanRejectPerson(me,id)end)
    if s.reject==true then s.pass=safe(function()return gp:GetRejectCost(me,id)end) end
    s.conditions=safe(function()return gp:GetEarnConditionsText(me,id)end)
    local limit=safe(function()return GameInfo.GreatPersonClasses[c].MaxPlayerInstances end)
    local count=safe(function()return gp:CountPeopleReceivedByPlayer(c,me)end)
    if entry.Claimant and entry.Claimant>=0 and entry.Claimant~=me then s.reason='CLAIMED'
    elseif s.recruit==true then s.reason='CAN_RECRUIT'
    elseif s.recruit~=false then s.reason='UNKNOWN'
    elseif limit and limit>0 and count and count>=limit then s.reason='PLAYER_CLASS_LIMIT'
    elseif s.conditions and s.conditions~='' then s.reason='EARN_CONDITIONS'
    elseif s.points and s.cost and s.points<s.cost then s.reason='BELOW_THRESHOLD'
    else s.reason='INELIGIBLE_OR_PASSED' end
    for _,key in ipairs({'GOLD','FAITH'}) do
        local y=safe(function()return YieldTypes[key]end) or safe(function()return GameInfo.Yields['YIELD_'..key].Index end)
        if y~=nil then
            local quote=safe(function()return gp:GetPatronizeCost(me,id,y)end)
            if type(quote)=='number' and quote>=0 and quote<1000000 and s.recruit==false and s.reject==false then
                s[key]=quote
                s['can_'..key]=safe(function()return gp:CanPatronizePerson(me,id,y)end)
                s['yield_'..key]=y
            end
        end
    end
    return s
end
'''


def _bool(v):
    return {"true": True, "false": False}.get(v)


def _number(v):
    if v in (None, '', '?', 'nil'):
        return None
    value = float(v)
    return int(value) if value.is_integer() else value


def build_great_people_query() -> str:
    """Get available Great People and recruitment progress (InGame context)."""
    return f"""
local me = Game.GetLocalPlayer()
local gp = Game.GetGreatPeople()
if gp == nil then {_bail("ERR:NO_GP_SYSTEM|Great People system not available")} end
local timeline = gp:GetTimeline()
if timeline == nil then {_bail("ERR:NO_TIMELINE|No great people timeline")} end
{_GP_STATUS}
print(table.concat({{'GP_VIEW',text(me),text(safe(function()return Game.GetCurrentGameTurn()end)),
    text(safe(function()return GameConfiguration.GetValue('CIV6_PLUS_BOOT')end))}},'|'))
local function getAbility(ind)
    if ind.ActionEffectTextOverride and ind.ActionEffectTextOverride ~= "" then
        local ok, t = pcall(Locale.Lookup, ind.ActionEffectTextOverride)
        if ok and t and t ~= "" and t ~= ind.ActionEffectTextOverride then return t end
    end
    local locKey = "LOC_GREATPERSON_" .. string.gsub(ind.GreatPersonIndividualType, "GREAT_PERSON_INDIVIDUAL_", "") .. "_ACTIVE"
    local ok2, t2 = pcall(Locale.Lookup, locKey)
    if ok2 and t2 and t2 ~= locKey and t2 ~= "" then return t2 end
    local parts = {{}}
    for mod in GameInfo.GreatPersonIndividualActionModifiers() do
        if mod.GreatPersonIndividualType == ind.GreatPersonIndividualType then
            local mrow = GameInfo.Modifiers[mod.ModifierId]
            if mrow then
                local args = {{}}
                for arg in GameInfo.ModifierArguments() do
                    if arg.ModifierId == mod.ModifierId then args[arg.Name] = arg.Value end
                end
                local amt = args["Amount"] or ""
                local yt = args["YieldType"] and string.gsub(args["YieldType"], "YIELD_", "") or ""
                local mt = mrow.ModifierType
                local matched = false
                if string.find(mt, "ADJACENT") and string.find(mt, "YIELD") and amt ~= "" then
                    local feat = args["FeatureType"] and string.gsub(args["FeatureType"], "FEATURE_", "") or "feature"
                    table.insert(parts, "+" .. amt .. " " .. yt .. " per adjacent " .. feat .. " tile")
                    matched = true
                elseif string.find(mt, "GRANT_YIELD") and amt ~= "" then
                    table.insert(parts, "+" .. amt .. " " .. yt)
                    matched = true
                elseif string.find(mt, "GRANT_PRODUCTION") and amt ~= "" then
                    table.insert(parts, "+" .. amt .. " production toward current build")
                    matched = true
                elseif string.find(mt, "GRANT_INFLUENCE") and amt ~= "" then
                    table.insert(parts, "+" .. amt .. " envoy tokens")
                    matched = true
                elseif string.find(mt, "GRANT_UNIT") then
                    local ut = args["UnitType"] or ""
                    if ut ~= "" then
                        local uRow = GameInfo.Units[ut]
                        table.insert(parts, "free " .. (uRow and Locale.Lookup(uRow.Name) or ut:gsub("UNIT_", "")))
                    else
                        table.insert(parts, "free military unit")
                    end
                    matched = true
                elseif string.find(mt, "RANDOM_TECHNOLOGY_BOOST") then
                    local era = args["StartEraType"] or args["EraType"] or ""
                    era = era:gsub("ERA_", "")
                    if era ~= "" then
                        table.insert(parts, (amt ~= "" and amt or "1") .. " random eurekas from " .. era .. " era onward")
                    else
                        table.insert(parts, (amt ~= "" and amt or "1") .. " random eurekas")
                    end
                    matched = true
                elseif string.find(mt, "GRANT_TECH") then
                    table.insert(parts, "free tech boost")
                    matched = true
                elseif string.find(mt, "GOVERNOR") then
                    table.insert(parts, "+" .. (amt ~= "" and amt or "1") .. " governor title(s)")
                    matched = true
                elseif string.find(mt, "GREAT_WORK") or string.find(mt, "CREATE_GREAT_WORK") then
                    local gwType = args["GreatWorkType"] or ""
                    if gwType ~= "" then
                        table.insert(parts, "creates " .. gwType:gsub("GREATWORK_", ""))
                    else
                        table.insert(parts, "creates great work")
                    end
                    matched = true
                elseif string.find(mt, "GRANT_RESOURCE") then
                    local resType = args["ResourceType"] or ""
                    table.insert(parts, "+" .. (amt ~= "" and amt or "1") .. " " .. resType:gsub("RESOURCE_", ""))
                    matched = true
                elseif string.find(mt, "ADJUST_SCIENCE") and amt ~= "" then
                    table.insert(parts, "+" .. amt .. " science to adjacent tiles")
                    matched = true
                elseif string.find(mt, "ADJUST_CULTURE") and amt ~= "" then
                    table.insert(parts, "+" .. amt .. " culture to adjacent tiles")
                    matched = true
                elseif string.find(mt, "TOURISM") and amt ~= "" then
                    table.insert(parts, "+" .. amt .. " tourism")
                    matched = true
                elseif string.find(mt, "ADJUST_POPULATION") and amt ~= "" then
                    table.insert(parts, "+" .. amt .. " population in city")
                    matched = true
                end
                if not matched then
                    local desc = mt:gsub("MODIFIER_PLAYER_", ""):gsub("MODIFIER_", "")
                    if amt ~= "" then desc = desc .. " (amount=" .. amt .. ")" end
                    table.insert(parts, desc)
                end
            end
        end
    end
    for mod in GameInfo.GreatPersonIndividualBirthModifiers() do
        if mod.GreatPersonIndividualType == ind.GreatPersonIndividualType then
            local mrow = GameInfo.Modifiers[mod.ModifierId]
            if mrow then
                local mt = mrow.ModifierType
                if string.find(mt, "COMBAT_STRENGTH") then table.insert(parts, "combat bonus to nearby units (passive)")
                elseif string.find(mt, "MOVEMENT") then table.insert(parts, "movement bonus to nearby units (passive)")
                else
                    table.insert(parts, mt:gsub("MODIFIER_", "") .. " (passive)")
                end
            end
        end
    end
    if ind.GreatWorkCollection and type(ind.GreatWorkCollection) == "table" then
        local n = 0
        for _ in pairs(ind.GreatWorkCollection) do n = n + 1 end
        if n > 0 then table.insert(parts, "creates " .. n .. " Great Works") end
    end
    if #parts > 0 then return table.concat(parts, ", ") end
    return ""
end
for _, entry in ipairs(timeline) do
    if entry.Class ~= nil then
    local classInfo = GameInfo.GreatPersonClasses[entry.Class]
    local indivInfo = entry.Individual and GameInfo.GreatPersonIndividuals[entry.Individual]
    if classInfo then
        local className = Locale.Lookup(classInfo.Name)
        local indivName = indivInfo and Locale.Lookup(indivInfo.Name) or "Unavailable"
        local eraInfo = GameInfo.Eras[entry.Era]
        local eraName = eraInfo and Locale.Lookup(eraInfo.Name) or "Unknown"
        local claimant = "Unclaimed"
        if entry.Claimant and entry.Claimant >= 0 then
            claimant = "Unknown"
            if entry.Claimant == me or Players[me]:GetDiplomacy():HasMet(entry.Claimant) == true then
                local cfg = PlayerConfigurations[entry.Claimant]
                if cfg then claimant = Locale.Lookup(cfg:GetCivilizationShortDescription()) end
            end
        end
        local s=status(entry)
        local ability=entry.ActionEffectText or safe(function()return getAbility(indivInfo)end) or ''
        local costs='gold:'..text(s.GOLD)..',faith:'..text(s.FAITH)..',recruit:'..text(s.recruit)
        print(table.concat({{'GP',text(className),text(indivName),text(eraName),text(s.cost),text(claimant),text(s.points),
            text(ability),costs,text(entry.Individual or -1),text(s.reject),text(s.pass),text(s.can_GOLD),text(s.can_FAITH),
            text(s.rate),s.reason,text(s.conditions or '')}},'|'))
    end
    end
end
print("{SENTINEL}")
"""


def _gp_operation(individual_id: int, action: str, currency: str = '', *, read=False) -> str:
    if type(individual_id) is not int or not 0 <= individual_id <= 2147483647:
        raise ValueError('Invalid great person index')
    if action not in ('RECRUIT', 'REJECT', 'PATRONIZE') or currency not in ('', 'GOLD', 'FAITH'):
        raise ValueError('Invalid great person operation')
    snapshot = f'''
local me=Game.GetLocalPlayer()
local gp=Game.GetGreatPeople()
{_GP_STATUS}
local id,action,currency={individual_id},'{action}','{currency}'
local entry=nil
for _,v in ipairs(gp:GetTimeline()) do if v.Individual==id then entry=v;break end end
local current=entry~=nil
local received=safe(function()
    for _,v in ipairs(gp:GetPastTimeline()) do
        if v.Individual==id then return v.Claimant==me end
    end
    return false
end)
local cls=entry and entry.Class or safe(function()
    return GameInfo.GreatPersonClasses[GameInfo.GreatPersonIndividuals[id].GreatPersonClassType].Index end)
local s=status(entry or {{Class=cls}})
if entry and entry.Claimant==me and s.recruit~=true and s.reject~=true then received=true end
local quote=s[currency]
if action=='REJECT' then quote=s.pass elseif action=='RECRUIT' then quote=s.cost end
local function snapshot()
    print(table.concat({{'GP_BALANCE',text(me),text(safe(function()return Game.GetCurrentGameTurn()end)),
        text(safe(function()return GameConfiguration.GetValue('CIV6_PLUS_BOOT')end)),text(id),text(cls),
        text(s.points),text(s.cost),text(safe(function()return Players[me]:GetReligion():GetFaithBalance()end)),
        text(safe(function()return Players[me]:GetTreasury():GetGoldBalance()end)),text(current),text(received),
        text(s.recruit),text(s.reject),text(quote)}},'|'))
end
'''
    if read:
        return snapshot + f'snapshot();print("{SENTINEL}")'
    return snapshot + f'''
local allowed=(action=='RECRUIT' and s.recruit==true) or (action=='REJECT' and s.reject==true)
    or (action=='PATRONIZE' and s['can_'..currency]==true)
if not current or not allowed or s.reason=='CLAIMED' or type(quote)~='number' or quote<0 then
    print('ERR:CANNOT_'..action..'|'..s.reason..'|points:'..text(s.points)..'/'..text(s.cost)..
        '|can_reject:'..text(s.reject)..'|quote:'..text(quote)..'|'..text(s.conditions or ''))
    print('{SENTINEL}');return
end
local params={{[PlayerOperations.PARAM_GREAT_PERSON_INDIVIDUAL_TYPE]=id}}
if action=='PATRONIZE' then params[PlayerOperations.PARAM_YIELD_TYPE]=s['yield_'..currency] end
snapshot()
UI.RequestPlayerOperation(me,PlayerOperations.{action}_GREAT_PERSON,params)
print('OK:GP_REQUESTED|'..action..'|id:'..id..'|quote_'..(currency~='' and currency or 'GP_POINTS')..':'..quote)
print('{SENTINEL}')
'''


def build_recruit_great_person(individual_id: int) -> str:
    return _gp_operation(individual_id, 'RECRUIT')


def build_patronize_great_person(
    individual_id: int, yield_type: str = "YIELD_GOLD"
) -> str:
    """Buy a Great Person with gold or faith (InGame context)."""
    if yield_type not in ('YIELD_GOLD', 'YIELD_FAITH'):
        raise ValueError('Expected YIELD_GOLD or YIELD_FAITH')
    return _gp_operation(individual_id, 'PATRONIZE', yield_type[6:])


def build_reject_great_person(individual_id: int) -> str:
    """Pass on the current candidate. The quote is in its class points."""
    return _gp_operation(individual_id, 'REJECT')


async def verify_gp_request(conn, lines: list[str], individual_id: int) -> str:
    """Bounded readback only. A pass need not advance the timeline."""
    def scan(rows):
        (row,) = [s.split('|')[1:] for s in rows if s.startswith('GP_BALANCE|')]
        if len(row) != 14 or row[3] != str(individual_id):
            raise ValueError('incomplete GP balance')
        return row

    request = next((s for s in lines if s.startswith(('ERR:', 'OK:GP_REQUESTED|'))), '')
    if request.startswith('ERR:'):
        return request
    summary = request
    try:
        before = scan(lines)
        action = request.split('|')[1]
        query = _gp_operation(individual_id, action, read=True)
        for delay in (.12, .22, .4):
            await asyncio.sleep(delay)
            after = scan(await conn.execute_write(query))
            if before[:5] != after[:5] or '?' in before[:2]:
                break
            summary = request + ''.join(f'|{key}:{before[i]}->{after[i]}' for i,key in enumerate(
                ('gp_points', 'threshold', 'faith', 'gold', 'candidate_current', 'received', 'can_recruit', 'can_reject'), 5))
            if action == 'REJECT':
                if (after[9] == 'true' and after[11:13] == ['false', 'false'] and
                        '?' not in (before[5], after[5], before[7], after[7]) and
                        abs(float(before[5]) - float(after[5]) - float(before[13])) < 1e-5):
                    return summary + '|PASS_OBSERVED'
            elif before[10] == 'false' and after[10] == 'true':
                return summary + '|RECEIVED_OBSERVED'
    except Exception:
        pass
    return 'OUTCOME_UNKNOWN: ' + summary + '; check get_great_people. Do not resend.'


# GreatWorksOverview.lua:195–209: slot indices start at zero; a negative
# work index is empty. Never count an API failure as free capacity.
WORKS_LUA = '''
local function workSlots(city,visit)
    local buildings=city:GetBuildings()
    for row in GameInfo.Buildings() do
        if buildings:HasBuilding(row.Index) then
            local total=buildings:GetNumGreatWorkSlots(row.Index)
            for i=0,total-1 do
                local work=buildings:GetGreatWorkInSlot(row.Index,i)
                assert(type(work)=='number')
                visit(row,i,work)
            end
        end
    end
end
local function collectWorks(out)
    for _,city in Players[me]:GetCities():Members() do
        workSlots(city,function(row,i,work)
            out('work_'..city:GetID()..'_'..row.Index..'_'..i,work)
        end)
    end
end
'''

_ACTIVATION_STATE = WORKS_LUA + '''
local function activationState()
    local charges=nil
    if unit then pcall(function()charges=unit:GetGreatPerson():GetActionCharges()end) end
    local function emit(k,v)print('GP_STATE|'..k..'|'..tostring(v))end
    emit('player',me);emit('present',unit~=nil);emit('great_actions',charges)
    pcall(function()emit('turn',Game.GetCurrentGameTurn())end)
    pcall(function()emit('boot',GameConfiguration.GetValue('CIV6_PLUS_BOOT'))end)
    local known=pcall(collectWorks,emit);emit('works_known',known)
end
'''


def new_works(before, after):
    if before.get('works_known') is not True or after.get('works_known') is not True:
        return {}
    previous = {v for k,v in before.items() if k.startswith('work_')}
    return {k:v for k,v in after.items() if k.startswith('work_') and type(v) is int and v >= 0 and v not in previous}


async def verify_activation(conn, lines, unit_id, result):
    def scan(rows):
        state = {}
        for row in rows:
            if row.startswith('GP_STATE|'):
                _,key,value = row.split('|', 2)
                state[key] = _bool(value) if value in ('true', 'false') else (value if key == 'boot' else _number(value))
        if not {'present','player','great_actions','works_known'} <= state.keys():
            raise ValueError('Incomplete activation receipt')
        return state

    query = f'''
local me=Game.GetLocalPlayer(); local unit=nil
for _,u in Players[me]:GetUnits():Members() do
    if u:GetID()=={unit_id} and u:GetOwner()==me then unit=u;break end
end
{_ACTIVATION_STATE}
activationState();print('{SENTINEL}')'''
    detail = ''
    try:
        before = scan(lines)
        for delay in (.12, .22, .4):
            await asyncio.sleep(delay)
            after = scan(await conn.execute_write(query))
            if any(before.get(k) != after.get(k) for k in ('player','turn','boot')):
                break
            works = new_works(before, after)
            if works:
                return result + f' | New works (city_buildingIndex_slot): {works}. Verify creator via get_great_works.'
            b,a = before['great_actions'],after['great_actions']
            if b is not None and a is not None and 0 <= a < b:
                return result + f' | Observed charges: {b} -> {a}. Verify the actual effect separately.'
            if after['present'] is False:
                detail = 'Unit no longer present. '
    except Exception:
        pass
    return result + ' | UNCONFIRMED: ' + detail + 'check get_heroes / get_great_works. Do not resend.'


def build_activate_great_person(unit_index: int) -> str:
    """Activate a Great Person on their matching district (InGame context).

    Great Prophets use UNITOPERATION_FOUND_RELIGION instead of the generic
    UNITCOMMAND_ACTIVATE_GREAT_PERSON used by all other Great People.
    """
    return f"""
{_lua_owned_unit(unit_index)}
local uInfo = GameInfo.Units[unit:GetType()]
local uName = uInfo and uInfo.UnitType or "UNKNOWN"
local ux, uy = unit:GetX(), unit:GetY()
{_ACTIVATION_STATE}
local actor=Locale.Lookup(unit:GetName())

-- Great Prophets use a different activation path
if uName == "UNIT_GREAT_PROPHET" then
    local opRow = GameInfo.UnitOperations["UNITOPERATION_FOUND_RELIGION"]
    if not opRow then {_bail("ERR:CANNOT_ACTIVATE|UNITOPERATION_FOUND_RELIGION not found in GameInfo")} end
    local params = {{}}
    params[UnitOperationTypes.PARAM_X] = ux
    params[UnitOperationTypes.PARAM_Y] = uy
    local canStart = UnitManager.CanStartOperation(unit, opRow.Hash, nil, params, true)
    if canStart ~= true then
        {_bail('ERR:CANNOT_ACTIVATE|Found religion is not available at current plot')}
    end
    activationState()
    UnitManager.RequestOperation(unit, opRow.Hash, params)
    print("OK:GP_REQUESTED|" .. actor .. " prophet activation requested; check get_religion_beliefs before founding")
    print("{SENTINEL}"); return
end

-- All other Great People: standard activation command
local cmdHash = GameInfo.UnitCommands["UNITCOMMAND_ACTIVATE_GREAT_PERSON"].Hash
local can, failTable = UnitManager.CanStartCommand(unit, cmdHash, false, true)
if can ~= true then
    -- Extract game's own requirement strings from the failure table.
    -- Structure: top-level strings are category names (skip); nested tables hold
    -- sequential string arrays — requirements ("Must be...") and effect descriptions.
    local requirements = {{}}
    if failTable then
        for _, v in pairs(failTable) do
            if type(v) == "table" then
                for _, s in pairs(v) do
                    if type(s) == "string" and s ~= "" then
                        -- Strip icon codes like [ICON_GreatWork_Artifact]
                        local clean = s:gsub("%[ICON_[^%]]*%]", ""):gsub("%s+", " "):match("^%s*(.-)%s*$")
                        if clean and clean ~= "" then
                            table.insert(requirements, clean)
                        end
                    end
                end
            end
        end
    end
    -- Also gather valid activation tiles as a fallback hint
    local gp = unit:GetGreatPerson()
    local charges = -1
    pcall(function()charges=gp:GetActionCharges() or -1 end)
    local validTiles = {{}}
    if gp and PlayersVisibility and PlayersVisibility[me] then
        local ok, plots = pcall(function() return gp:GetActivationHighlightPlots() end)
        if ok and plots then
            for i = 1, #plots do
                local vPlot = Map.GetPlotByIndex(plots[i])
                if vPlot and PlayersVisibility[me]:IsVisible(vPlot:GetX(),vPlot:GetY())==true then
                    local vdt = vPlot:GetDistrictType()
                    local vdtName = "none"
                    if vdt >= 0 then
                        local vdInfo = GameInfo.Districts[vdt]
                        if vdInfo then vdtName = vdInfo.DistrictType end
                    end
                    table.insert(validTiles, vPlot:GetX() .. "," .. vPlot:GetY() .. "=" .. vdtName)
                    if #validTiles >= 5 then break end
                end
            end
        end
    end
    local reqStr = #requirements > 0 and " Requirements: " .. table.concat(requirements, "; ") or ""
    local tilesStr = #validTiles > 0 and " Visible highlights: " .. table.concat(validTiles, "; ") or " No visible highlights confirmed."
    local classStr = ""
    local classHint = ""
    pcall(function()
        local gpClass = uInfo and uInfo.GreatPersonClass or nil
        if gpClass then
            classStr = " class=" .. gpClass
            if gpClass == "GREAT_PERSON_CLASS_WRITER" or gpClass == "GREAT_PERSON_CLASS_ARTIST" or gpClass == "GREAT_PERSON_CLASS_MUSICIAN" then
                classHint = " Check matching building slots via get_great_works; generic charges are not remaining works."
            end
        end
    end)
    {_bail_lua('"ERR:CANNOT_ACTIVATE|" .. Locale.Lookup(unit:GetName()) .. " (" .. uName .. ")" .. classStr .. " at (" .. ux .. "," .. uy .. ") charges=" .. charges .. "." .. reqStr .. tilesStr .. classHint')}
end
activationState()
UnitManager.RequestCommand(unit, cmdHash)
print("OK:GP_REQUESTED|" .. actor .. " (" .. uName .. ") at " .. ux .. "," .. uy)
print("{SENTINEL}")
"""


def parse_great_people_response(lines: list[str]) -> list[GreatPersonInfo]:
    """Parse GP| lines from build_great_people_query."""
    results: list[GreatPersonInfo] = []
    for line in lines:
        if line.startswith("GP|"):
            parts = line.split("|")
            if len(parts) >= 7:
                ability = parts[7] if len(parts) >= 8 else ""
                gold_cost = faith_cost = can_recruit = None
                individual_id = -1
                if len(parts) >= 10:
                    cost_str = parts[8]  # "gold:X,faith:Y,recruit:true/false"
                    for kv in cost_str.split(","):
                        k, _, v = kv.partition(":")
                        if k == "gold":
                            gold_cost = _number(v)
                        elif k == "faith":
                            faith_cost = _number(v)
                        elif k == "recruit":
                            can_recruit = _bool(v)
                    individual_id = _int(parts[9])
                parts += ['?'] * (17 - len(parts))
                results.append(
                    GreatPersonInfo(
                        class_name=parts[1],
                        individual_name=parts[2],
                        era_name=parts[3],
                        cost=_number(parts[4]),
                        claimant=parts[5],
                        player_points=_number(parts[6]),
                        ability=ability,
                        gold_cost=gold_cost if gold_cost is not None and 0 <= gold_cost < 1000000 else None,
                        faith_cost=faith_cost if faith_cost is not None and 0 <= faith_cost < 1000000 else None,
                        can_recruit=can_recruit,
                        individual_id=individual_id,
                        can_reject=_bool(parts[10]), reject_points=_number(parts[11]),
                        can_gold=_bool(parts[12]), can_faith=_bool(parts[13]),
                        points_per_turn=_number(parts[14]), eligibility=parts[15],
                        earn_conditions='' if parts[16] == '?' else parts[16],
                    )
                )
    return results


def build_gp_advisor_query(unit_index: int) -> str:
    """SelectedUnit.lua:129 and UnitPanel.lua:471. Highlights are not permission."""
    sentinel = SENTINEL
    if type(unit_index) is not int or not 0 <= unit_index <= 2147483647:
        raise ValueError('Invalid unit index')
    return f"""
local me=Game.GetLocalPlayer();local unit=nil
for _,u in Players[me]:GetUnits():Members() do
    if u:GetOwner()==me and (u:GetID()=={unit_index} or u:GetID()%65536=={unit_index}) then unit=u;break end
end
if not unit then {_bail('ERR:UNIT_NOT_FOUND')} end
{WORKS_LUA}
local uInfo = GameInfo.Units[unit:GetType()]
if not uInfo then {_bail("ERR:UNIT_INFO_NOT_FOUND")} end
local gp=unit:GetGreatPerson()
if not gp or (gp.IsGreatPerson and gp:IsGreatPerson()~=true) then {_bail('ERR:NOT_A_GREAT_PERSON')} end
local gpClass=uInfo.GreatPersonClass
pcall(function()gpClass=GameInfo.GreatPersonIndividuals[gp:GetIndividual()].GreatPersonClassType or gpClass end)
gpClass=gpClass or 'UNKNOWN'
local classToYield = {{
    GREAT_PERSON_CLASS_SCIENTIST = "YIELD_SCIENCE",
    GREAT_PERSON_CLASS_ENGINEER = "YIELD_PRODUCTION",
    GREAT_PERSON_CLASS_MERCHANT = "YIELD_GOLD",
    GREAT_PERSON_CLASS_WRITER = "YIELD_CULTURE",
    GREAT_PERSON_CLASS_ARTIST = "YIELD_CULTURE",
    GREAT_PERSON_CLASS_MUSICIAN = "YIELD_CULTURE",
    GREAT_PERSON_CLASS_PROPHET = "YIELD_FAITH",
    GREAT_PERSON_CLASS_GENERAL = "YIELD_PRODUCTION",
    GREAT_PERSON_CLASS_ADMIRAL = "YIELD_GOLD",
}}
local x,y=unit:GetX(),unit:GetY()
local charges,can=-1,nil
pcall(function()charges=gp:GetActionCharges() or -1 end)
pcall(function()
    if uInfo.UnitType=='UNIT_GREAT_PROPHET' then
        local params={{[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y}}
        can=UnitManager.CanStartOperation(unit,GameInfo.UnitOperations.UNITOPERATION_FOUND_RELIGION.Hash,nil,params,true)
    else
        can=UnitManager.CanStartCommand(unit,GameInfo.UnitCommands.UNITCOMMAND_ACTIVATE_GREAT_PERSON.Hash,false,true)
    end
end)
local ok,plots=pcall(function()return gp:GetActivationHighlightPlots()end)
local known=ok and type(plots)=='table'
print('GP_INFO|'..Locale.Lookup(unit:GetName()):gsub('|','/')..'|'..gpClass..'|Activation plots|'..x..'|'..y..'|'..charges..'|'..tostring(known))
local current=Map.GetPlot(x,y):GetIndex()
local targets={{[current]=false}}
if known then for _,idx in ipairs(plots)do targets[idx]=true end end
for idx,highlighted in pairs(targets)do
    local plot=Map.GetPlotByIndex(idx)
    local shown,visible=pcall(function()return PlayersVisibility[me]:IsVisible(plot:GetX(),plot:GetY())end)
    if plot and shown and visible==true then
        local dx,dy=plot:GetX(),plot:GetY()
        local name,cid,yield,free,total,details='Plot',-1,0,-1,-1,''
        local city=nil
        pcall(function()city=Cities.GetPlotPurchaseCity(plot)end)
        if city and city:GetOwner()==me then
            cid=city:GetID();name=Locale.Lookup(city:GetName()):gsub('|','/')
            pcall(function()yield=city:GetYield(GameInfo.Yields[classToYield[gpClass]].Index) or 0 end)
            if gpClass=='GREAT_PERSON_CLASS_WRITER' or gpClass=='GREAT_PERSON_CLASS_ARTIST' or gpClass=='GREAT_PERSON_CLASS_MUSICIAN' then
                pcall(function()
                    local n,f,slots=0,0,{{}}
                    workSlots(city,function(row,i,work)
                        n=n+1;if work<0 then f=f+1 end
                        slots[n]=row.BuildingType..'['..i..']='..(work<0 and 'empty' or work)
                    end)
                    total,free,details=n,f,table.concat(slots,',')
                end)
            end
        end
        local here=nil;if idx==current then here=can end
        print(table.concat({{'GP_CITY',name,cid,dx,dy,tostring(here),Map.GetPlotDistance(x,y,dx,dy),yield,free,total,tostring(highlighted),details}},'|'))
    end
end
print("{sentinel}")
"""


def parse_gp_advisor_response(lines: list[str]) -> GPAdvisorResult | None:
    """Parse GP_INFO and GP_CITY lines from build_gp_advisor_query."""
    gp_name = ""
    gp_class = ""
    target_district = ""
    gp_x = 0
    gp_y = 0
    charges = -1
    highlights_known = None
    cities: list[GPAdvisorCity] = []

    for line in lines:
        if line.startswith("GP_INFO|"):
            parts = line.split("|")
            if len(parts) >= 7:
                gp_name = parts[1]
                gp_class = parts[2]
                target_district = parts[3]
                gp_x = int(parts[4])
                gp_y = int(parts[5])
                charges = int(parts[6])
                highlights_known = _bool(parts[7]) if len(parts)>7 else None
        elif line.startswith("GP_CITY|"):
            parts = line.split("|")
            if len(parts) >= 10:
                try:
                    cities.append(
                        GPAdvisorCity(
                            city_name=parts[1],
                            city_id=int(parts[2]),
                            district_x=int(parts[3]),
                            district_y=int(parts[4]),
                            can_activate=_bool(parts[5]),
                            distance=int(parts[6]),
                            city_yield=_int(parts[7]),
                            slots_free=int(parts[8]),
                            slots_total=int(parts[9]),
                            highlighted=len(parts)>10 and parts[10]=='true',
                            works=parts[11] if len(parts)>11 else '',
                        )
                    )
                except (ValueError, IndexError):
                    continue

    if not gp_name:
        return None
    return GPAdvisorResult(
        gp_name=gp_name,
        gp_class=gp_class,
        target_district=target_district,
        gp_x=gp_x,
        gp_y=gp_y,
        charges=charges,
        cities=cities,
        highlights_known=highlights_known,
    )
