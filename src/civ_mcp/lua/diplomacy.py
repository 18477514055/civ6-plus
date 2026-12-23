"""Diplomacy domain — Lua builders and parsers."""

from __future__ import annotations

import re

from civ_mcp.lua._helpers import SENTINEL, _bail, _bail_lua
from civ_mcp.lua.models import (
    AgendaInfo,
    CivInfo,
    DealItem,
    DealOptions,
    DiplomacyModifier,
    DiplomacySession,
    PendingDeal,
    TestTradeItem,
    TestTradeResult,
    TradeableCity,
    VisibleCity,
)


# Shared InGame view for diplomacy, religion and trade. Start from visible
# plots, never a foreign city collection (even its size/coordinates are intel).
_LUA_CITY_VIEW = """
local pDiplo = Players[me]:GetDiplomacy()
local pVis = PlayersVisibility and PlayersVisibility[me]
local function knownOwner(pid)
    return pid == me or (pid and pid >= 0 and pid <= 62 and pDiplo:HasMet(pid) == true)
end
local function visibleCityAt(x, y)
    if not pVis or not pVis.IsVisible or pVis:IsVisible(x, y) ~= true then return nil end
    local plot = Map.GetPlot(x, y)
    if not plot or not plot:IsCity() or not knownOwner(plot:GetOwner()) then return nil end
    local city = CityManager.GetCityAt(x, y)
    if city and city:GetOwner() == plot:GetOwner() then return city end
end
local foreignCities = nil
local function viewCities(pid)
    if pid == me then
        local own = {}
        for _, city in Players[me]:GetCities():Members() do own[#own+1] = city end
        return own
    end
    if not knownOwner(pid) or not pVis or not pVis.IsVisible then return {} end
    if not foreignCities then
        foreignCities = {}
        local width, height = Map.GetGridSize()
        for y = 0, height-1 do
            for x = 0, width-1 do
                local city = visibleCityAt(x, y)
                if city then
                    local owner = city:GetOwner()
                    if owner ~= me and knownOwner(owner) then
                        local cities = foreignCities[owner] or {}
                        cities[#cities+1] = city
                        foreignCities[owner] = cities
                    end
                end
            end
        end
    end
    return foreignCities[pid] or {}
end
local function viewCityByID(pid, cid)
    for _, city in ipairs(viewCities(pid)) do
        if city:GetID() == cid then return city end
    end
end
"""


_LUA_RESOURCE_VIEW = """
local function visibleResource(row)
    if not row or not row.Hash then return false end
    local ok, shown = pcall(function() return Players[me]:GetResources():IsResourceVisible(row.Hash) end)
    return ok and shown == true
end
local function visibleDealItem(item)
    local kind = item:GetType()
    if kind == DealItemTypes.RESOURCES then
        return visibleResource(GameInfo.Resources[item:GetValueType() or -1])
    end
    if kind == DealItemTypes.CITIES then
        return viewCityByID(item:GetFromPlayerID(), item:GetValueType()) ~= nil
    end
    if kind == DealItemTypes.AGREEMENTS then
        local sub = item:GetSubType()
        if sub and (sub == DealAgreementTypes.JOINT_WAR or sub == DealAgreementTypes.THIRD_PARTY_WAR) then
            return knownOwner(item:GetValueType())
        end
    end
    return true
end
"""


# InGame state survives individual requests and turn changes, not a reload. Never
# carry a player, deal, or session userdata into another frame. All observations
# use the local player's side of the transaction, not a foreign stockpile.
_OBSERVE = r'''
local function probe(fn)
    local ok,v=pcall(fn)
    if ok then return v end
    return nil
end
local function fmt(v)
    if v==nil then return '?' end
    return tostring(v)
end
local boot=probe(function() return GameConfiguration.GetValue('CIV6_PLUS_BOOT') end)
local now=probe(function() return Game.GetCurrentGameTurn() end)
local function relation(pid)
    local d=Players[me]:GetDiplomacy()
    local state=probe(function()
        local index=Players[pid]:GetDiplomaticAI():GetDiplomaticStateIndex(me)
        return GameInfo.DiplomaticStates[index].StateType
    end)
    local alliance=probe(function() return d:GetAllianceType(pid) end)
    local kind,expiry
    if alliance~=nil and alliance~=-1 then
        kind=probe(function() return GameInfo.Alliances[alliance].AllianceType end)
        expiry=probe(function() return d:GetAllianceTurnsUntilExpiration(pid) end)
        if type(expiry)~='number' or expiry<0 then expiry=nil end
    elseif alliance==-1 then kind='NONE' end
    return state,kind,expiry
end
local function balance(key)
    return probe(function()
        local p=Players[me]
        if key=='GOLD' then return p:GetTreasury():GetGoldBalance() end
        if key=='FAVOR' then return p:GetFavor() end
        local row=GameInfo.Resources[key]
        if row and p:GetResources():IsResourceVisible(row.Hash) then
            return p:GetResources():GetResourceAmount(row.ResourceType)
        end
    end)
end
-- ReportScreen.lua:363-449 exposes ongoing gold/resource terms to the
-- contracting player. Count matching terms, not all of the partner's deals.
local function enacted(pid,term,turn)
    return probe(function()
        if not turn then return nil end
        local deals=DealManager.GetPlayerDeals(me,pid)
        if type(deals)~='table' then return nil end
        local n=0
        for _,deal in ipairs(deals) do
            local items=deal:FindItemsByType(term.kind,DealItemSubTypes.NONE,term.from)
            for _,item in ipairs(items or {}) do
                if item:GetEnactedTurn()==turn and item:GetDuration()==term.duration
                    and item:GetAmount()==term.amount and (not term.resource or item:GetValueType()==term.resource) then
                    n=n+1
                end
            end
        end
        return n
    end)
end
local function observe(pid, wanted)
    local history=__civmcp_diplo and __civmcp_diplo[pid]
    if not history or history.me~=me or history.boot~=boot then return end
    local d=Players[me]:GetDiplomacy()
    local state,kind,expiry=relation(pid)
    local war=probe(function() return d:IsAtWarWith(pid) end)
    local pending=probe(function() return DealManager.HasPendingDeal(me,pid) end)
    local sid=probe(function() return DiplomacyManager.FindOpenSessionID(me,pid) end)
    for _,slot in ipairs({'relation','trade','preview'}) do
        local r=history[slot]
        if r and (not wanted or wanted==r.id) and (not now or not r.turn or now>=r.turn) then
            local a=r.action
            local confirmed=(a=='PEACE' and war==false) or
                (a=='DECLARE_FRIENDSHIP' and state=='DIPLO_STATE_DECLARED_FRIEND' and war==false) or
                (a=='DENOUNCE' and state=='DIPLO_STATE_DENOUNCED') or
                (a=='DIPLOMATIC_DELEGATION' and probe(function() return d:HasDelegationAt(pid) end)==true) or
                (a=='RESIDENT_EMBASSY' and probe(function() return d:HasEmbassyAt(pid) end)==true) or
                (a:sub(1,9)=='ALLIANCE_' and state=='DIPLO_STATE_ALLIED' and a==kind and expiry~=nil and expiry>0 and war==false)
            local checks,matched,complete={},true,true
            for k,expected in pairs(r.expected) do
                local before,after=r.before[k],balance(k)
                local delta=before and after and (after-before)
                if not delta then complete=false end
                if delta~=expected or expected==0 then matched=false end
                checks[#checks+1]=k..':'..fmt(before)..'->'..fmt(after)..' delta='..fmt(delta)..' expected='..fmt(expected)
            end
            for _,term in ipairs(r.ongoing) do
                local after=enacted(pid,term,r.turn)
                local change=term.before and after and (after-term.before)
                checks[#checks+1]=term.label..' enactedCountDelta='..fmt(change)
            end
            table.sort(checks)
            local result=confirmed and 'RELATION_CONFIRMED' or 'UNCONFIRMED'
            if slot=='trade' then
                if not complete or next(r.expected)==nil then result='SETTLEMENT_UNKNOWN'
                elseif matched and r.turn==now and now~=nil and not r.deferred then result='DELTAS_MATCH_NOT_PROOF'
                else result='SETTLEMENT_UNCONFIRMED' end
                if r.deferred then checks[#checks+1]='other/deferred settlement unverified' end
            elseif slot=='preview' then result='PREVIEW_ONLY' end
            print('DIPLO_READ|'..pid..'|'..r.id..'|request='..a..' phase='..r.phase..' turn='..fmt(r.turn)..
                ' observedTurn='..fmt(now)..' final='..result..' state='..fmt(state)..' war='..fmt(war)..
                ' alliance='..fmt(kind)..' turnsLeft='..fmt(expiry)..' pendingDeal='..fmt(pending)..
                ' openSession='..fmt(sid)..' '..table.concat(checks,'; '))
        end
    end
end
'''


_RECORD = _OBSERVE + r'''
local function beginReceipt(action,slot,signature,deal)
    __civmcp_diplo=__civmcp_diplo or {}
    local h=__civmcp_diplo[target]
    if not h or h.me~=me or h.boot~=boot then
        h={me=me,boot=boot}; __civmcp_diplo[target]=h
    end
    if h.turn~=now or not h.sent then h.turn=now; h.sent={} end
    if h.sent[signature] then
        print('ERR:ALREADY_REQUESTED|ticket='..h.sent[signature]..'; inspect get_diplomacy, do not resend')
        print('---END---'); return nil
    end
    __civmcp_diplo_seq=(__civmcp_diplo_seq or 0)+1
    local id=table.concat({boot or 'local',me,target,now or -1,__civmcp_diplo_seq},':')
    local r={id=id,turn=now,action=action,phase='DISPATCH_UNKNOWN',expected={},before={},ongoing={}}
    if deal then
        for it in deal:Items() do
            local k,t=nil,it:GetType()
            if t==DealItemTypes.GOLD and (it:GetDuration() or 0)==0 then k='GOLD'
            elseif t==DealItemTypes.FAVOR then k='FAVOR'
            elseif t==DealItemTypes.RESOURCES then
                k=probe(function() return GameInfo.Resources[it:GetValueType()].ResourceType end)
            end
            local amount=it:GetAmount()
            local duration=it:GetDuration() or 0
            if duration>0 and (t==DealItemTypes.GOLD or (t==DealItemTypes.RESOURCES and k)) then
                local term={kind=t,from=it:GetFromPlayerID(),duration=duration,amount=amount}
                term.label=(term.from==me and 'give ' or 'receive ')..(k or 'GPT')..' x'..fmt(amount)..'/'..duration..'T'
                if t==DealItemTypes.RESOURCES then term.resource=it:GetValueType() end
                term.before=enacted(target,term,now)
                r.ongoing[#r.ongoing+1]=term
            end
            if k and type(amount)=='number' then
                r.expected[k]=(r.expected[k] or 0)+(it:GetFromPlayerID()==me and -amount or amount)
                r.before[k]=balance(k)
            else r.deferred=true end
        end
    end
    h.sent[signature]=id; h[slot]=r
    print('DIPLO_REQUEST|'..id)
    return r
end
'''


def build_diplomacy_readback(other_player_id: int, ticket: str) -> str:
    """Observe this request only, never create a deal or open/close a session."""
    if not re.fullmatch(r'[a-z0-9:-]{1,100}', ticket):
        raise ValueError('invalid diplomacy receipt')
    return f'''
local me=Game.GetLocalPlayer()
local target={int(other_player_id)}
if Players[me] and Players[me]:GetDiplomacy():HasMet(target)==true then
    {_OBSERVE}
    observe(target,'{ticket}')
end
print('{SENTINEL}')
'''


def build_diplomacy_query() -> str:
    """Rich diplomacy query — runs in InGame context for GetDiplomaticAI access."""
    return """
local me = Game.GetLocalPlayer()
""" + _LUA_CITY_VIEW + _OBSERVE + """
local checkActions = {"DIPLOACTION_DIPLOMATIC_DELEGATION","DIPLOACTION_DECLARE_FRIENDSHIP","DIPLOACTION_DENOUNCE","DIPLOACTION_RESIDENT_EMBASSY","DIPLOACTION_OPEN_BORDERS","DIPLOACTION_MAKE_ALLIANCE"}
for i = 0, 62 do
    if i ~= me and pDiplo:HasMet(i) == true and Players[i] and Players[i]:IsAlive() and Players[i]:IsMajor() then
        local cfg = PlayerConfigurations[i]
        local civName = Locale.Lookup(cfg:GetCivilizationShortDescription())
        local leaderName = Locale.Lookup(cfg:GetLeaderName())
        local met = "1"
        local war = pDiplo:IsAtWarWith(i) and "1" or "0"
        do
            local ai = Players[i]:GetDiplomaticAI()
            local state,kind,expiry=relation(i)
            local stateName = state and state:gsub('^DIPLO_STATE_', '') or 'UNKNOWN'
            local grievances = pDiplo:GetGrievancesAgainst(i)
            local vis = pDiplo:GetVisibilityOn(i)
            local hasDel = pDiplo:HasDelegationAt(i) and "1" or "0"
            local hasEmb = pDiplo:HasEmbassyAt(i) and "1" or "0"
            local theyDel = Players[i]:GetDiplomacy():HasDelegationAt(me) and "1" or "0"
            local theyEmb = Players[i]:GetDiplomacy():HasEmbassyAt(me) and "1" or "0"
            print("CIV|" .. i .. "|" .. civName .. "|" .. leaderName .. "|" .. met .. "|" .. war .. "|" .. stateName .. "|" .. grievances .. "|" .. vis .. "|" .. hasDel .. "|" .. hasEmb .. "|" .. theyDel .. "|" .. theyEmb)
            local okMil, milStr = pcall(function() return Players[i]:GetStats():GetMilitaryStrength() end)
            local okMyMil, myMilStr = pcall(function() return Players[me]:GetStats():GetMilitaryStrength() end)
            if okMil and okMyMil then print("MILITARY|" .. i .. "|" .. (milStr or 0) .. "|" .. (myMilStr or 0)) end
            local visible = viewCities(i)
            for _, ec in ipairs(visible) do
                local ecx, ecy = ec:GetX(), ec:GetY()
                local ecName = Locale.Lookup(ec:GetName())
                local ecPop = ec:GetPopulation()
                local ecLoy, ecLoyPT = 100, 0
                local ecCult = ec:GetCulturalIdentity()
                if ecCult then ecLoy = ecCult:GetLoyalty(); ecLoyPT = ecCult:GetLoyaltyPerTurn() end
                local ecWalls, ecDef = 0, 0
                pcall(function()
                    ecDef = ec:GetStrengthValue() or 0
                    local center = ec:GetDistricts():GetDistrict(GameInfo.Districts.DISTRICT_CITY_CENTER.Index)
                    if center then ecWalls = center:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) or 0 end
                end)
                print("ECITY|" .. i .. "|" .. ecName:gsub("|","/") .. "|" .. ecx .. "," .. ecy .. "|" .. ecPop .. "|" .. string.format("%.0f|%.1f", ecLoy, ecLoyPT) .. "|" .. ecWalls .. "|" .. ecDef)
            end
            print("CIVCITIES|" .. i .. "|" .. #visible)
            local mods = ai:GetDiplomaticModifiers(me)
            if mods then
                for _, mod in ipairs(mods) do
                    if mod.Score ~= 0 then
                        local txt = Locale.Lookup(mod.Text):gsub("|", "/")
                        print("MOD|" .. i .. "|" .. mod.Score .. "|" .. txt)
                    end
                end
            end
            if kind and kind~='NONE' then
                local level=probe(function() return pDiplo:GetAllianceLevel(i) end)
                print('ALLIANCE|'..i..'|'..kind:gsub('^ALLIANCE_', '')..'|'..fmt(level)..'|'..fmt(expiry))
            end
            observe(i)
            local avail = {}
            for _, aName in ipairs(checkActions) do
                local ok2, valid = pcall(function() return pDiplo:IsDiplomaticActionValid(aName, i, false) end)
                if ok2 and valid then
                    local label = aName:gsub("DIPLOACTION_", "")
                    if label == "OPEN_BORDERS" then label = "Open Borders (via propose_trade)" end
                    table.insert(avail, label)
                end
            end
            if not pDiplo:IsAtWarWith(i) then
                local canWar = false
                pcall(function() canWar = pDiplo:CanDeclareWarOn(i) end)
                if canWar then table.insert(avail, "DECLARE_WAR") end
            end
            if #avail > 0 then print("ACTIONS|" .. i .. "|" .. table.concat(avail, ",")) end
            -- Expansion2 DiplomacyActionView: each agenda has its own access threshold.
            pcall(function()
                if cfg:IsHuman() then return end
                local histSet = {}
                local leaderType = cfg:GetLeaderTypeName()
                for ha in GameInfo.HistoricalAgendas() do
                    if ha.LeaderType == leaderType then
                        histSet[ha.AgendaType] = true
                    end
                end
                for _, entry in ipairs(Players[i]:GetAgendasAndVisibilities()) do
                    if entry.Visibility and entry.Visibility <= vis then
                        local aDef = GameInfo.Agendas[entry.Agenda]
                        if aDef then
                            local category = histSet[aDef.AgendaType] and "HISTORICAL" or "HIDDEN"
                            print("AGENDA|" .. i .. "|" .. category .. "|" .. Locale.Lookup(aDef.Name) .. "|" .. Locale.Lookup(aDef.Description))
                        end
                    else
                        print("AGENDA|" .. i .. "|HIDDEN|???|Insufficient diplomatic visibility")
                    end
                end
            end)
            local okPact, hasPact = pcall(function() return pDiplo:HasDefensivePact(i) end)
            if okPact and hasPact then print("PACT|" .. i .. "|DEFENSIVE") end
        end
    end
end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_diplomacy_session_query() -> str:
    """Check for open diplomacy sessions and return choices (InGame context).

    Also reads the DiplomacyActionView UI controls to capture the leader's
    actual dialogue text, reason/agenda subtext, and visible button labels.
    Button info helps detect goodbye phase (only "Goodbye" button visible).
    """
    return f"""
local me = Game.GetLocalPlayer()
{_LUA_CITY_VIEW}
{_LUA_RESOURCE_VIEW}
local found = false
local dialogueText = ""
local reasonText = ""
local ctrl1 = ContextPtr:LookUpControl("/InGame/DiplomacyActionView/LeaderResponseText")
local ctrl2 = ContextPtr:LookUpControl("/InGame/DiplomacyActionView/LeaderReasonText")
if ctrl1 and not ctrl1:IsHidden() then local ok, t = pcall(ctrl1.GetText, ctrl1); if ok and t and t ~= "" then dialogueText = t end end
if ctrl2 and not ctrl2:IsHidden() then local ok, t = pcall(ctrl2.GetText, ctrl2); if ok and t and t ~= "" then reasonText = t end end
local dealCtrl = ContextPtr:LookUpControl("/InGame/DiplomacyDealView/LeaderResponseText")
if dealCtrl and not dealCtrl:IsHidden() then local ok, t = pcall(dealCtrl.GetText, dealCtrl); if ok and t and t ~= "" then dialogueText = t end end
local btnTexts = {{}}
for _, path in ipairs({{
    "/InGame/DiplomacyActionView/SelectionStack/Selection1Button/SelectionText",
    "/InGame/DiplomacyActionView/SelectionStack/Selection2Button/SelectionText",
}}) do
    local btn = ContextPtr:LookUpControl(path)
    if btn then
        local par = btn:GetParent()
        if par and not par:IsHidden() then
            local ok, t = pcall(btn.GetText, btn)
            if ok and t and t ~= "" then btnTexts[#btnTexts + 1] = t end
        end
    end
end
local goodbyeBtn = ContextPtr:LookUpControl("/InGame/DiplomacyActionView/GoodbyeButton")
if goodbyeBtn and not goodbyeBtn:IsHidden() then btnTexts[#btnTexts + 1] = "GOODBYE" end
local buttonInfo = table.concat(btnTexts, ";")
for i = 0, 62 do
    if i ~= me and pDiplo:HasMet(i) == true and Players[i] and Players[i]:IsAlive() then
        local sid = DiplomacyManager.FindOpenSessionID(me, i)
        if sid and sid >= 0 then
            local cfg = PlayerConfigurations[i]
            local civName = Locale.Lookup(cfg:GetCivilizationShortDescription())
            local leaderName = Locale.Lookup(cfg:GetLeaderName())
            local atWar = Players[me]:GetDiplomacy():IsAtWarWith(i) and "1" or "0"
            print("SESSION|" .. sid .. "|" .. i .. "|" .. civName .. "|" .. leaderName .. "|" .. dialogueText .. "|" .. reasonText .. "|" .. buttonInfo .. "|" .. atWar)
            found = true
            local okD, deal = pcall(function() return DealManager.GetWorkingDeal(DealDirection.INCOMING, me, i) end)
            if okD and deal then
                local okN, cnt = pcall(function() return deal:GetItemCount() end)
                if okN and cnt and cnt > 0 then
                    local function emitSessionItem(item)
                        if not visibleDealItem(item) then return end
                        local fromTag = "THEM"
                        local okF, fromID = pcall(function() return item:GetFromPlayerID() end)
                        if okF and fromID == me then fromTag = "US" end
                        local itype = item:GetType()
                        local typeName = "UNKNOWN"
                        local itemName = "Unknown"
                        local ok3, vid = pcall(function() return item:GetValueTypeID() end); vid = (ok3 and vid) and tostring(vid) or ""
                        local ok4, sid2 = pcall(function() return item:GetSubTypeID() end); sid2 = (ok4 and sid2) and tostring(sid2) or ""
                        local amount = item:GetAmount() or 0
                        local duration = item:GetDuration() or 0
                        if itype == DealItemTypes.AGREEMENTS then
                            typeName = "AGREEMENT"
                            if vid == "OPEN_BORDERS" or sid2 == "DIPLOACTION_OPEN_BORDERS" then itemName = "Open Borders"
                            elseif vid == "JOINT_WAR" or sid2 == "DIPLOACTION_JOINT_WAR" then itemName = "Joint War"
                            elseif string.find(vid, "ALLIANCE") or sid2 == "DIPLOACTION_ALLIANCE" then
                                local aMap = {{RESEARCH="Research", CULTURAL="Cultural", ECONOMIC="Economic", MILITARY="Military", RELIGIOUS="Religious"}}
                                local aKey = string.match(vid, "ALLIANCE_(%w+)")
                                itemName = ((aKey and aMap[aKey]) or aKey or "Unknown") .. " Alliance"
                            else itemName = "" end
                        elseif itype == DealItemTypes.GOLD then
                            typeName = "GOLD"
                            itemName = duration > 0 and "Gold per turn" or "Gold (lump)"
                        elseif itype == DealItemTypes.RESOURCES then
                            typeName = "RESOURCE"
                            local res = GameInfo.Resources[item:GetValueType() or -1]
                            itemName = res.ResourceType
                        elseif itype == DealItemTypes.FAVOR then
                            typeName = "FAVOR"; itemName = "Diplomatic Favor"
                        elseif itype == DealItemTypes.CITIES then
                            typeName = "CITY"; itemName = "City"
                        elseif itype == DealItemTypes.GREATWORK then
                            typeName = "GREAT_WORK"; itemName = "Great Work"
                        end
                        if itemName ~= "" and itemName ~= "Unknown" then
                            print("DEAL_ITEM|" .. i .. "|" .. fromTag .. "|" .. typeName .. "|" .. itemName:gsub("|","/") .. "|" .. amount .. "|" .. duration)
                        end
                    end
                    for item in deal:Items() do emitSessionItem(item) end
                end
            end
        end
    end
end
if not found then print("NONE") end
print("{SENTINEL}")
"""


def build_diplomacy_choices_query(other_player_id: int) -> str:
    """Get available dialogue choices for an open session with a specific player."""
    return f"""
local me = Game.GetLocalPlayer()
if Players[me]:GetDiplomacy():HasMet({other_player_id}) ~= true then {_bail('ERR:NO_SESSION')} end
local sid = DiplomacyManager.FindOpenSessionID(me, {other_player_id})
if sid == nil or sid < 0 then {_bail("ERR:NO_SESSION")} end
print("SESSION|" .. sid)
local ctrl = ContextPtr:LookUpControl("/InGame/DiplomacyActionView")
local isVisible = ctrl and not ctrl:IsHidden() or false
print("VISIBLE|" .. tostring(isVisible))
for row in GameInfo.DiplomacySelections() do
    if string.find(row.Type, "FIRST_MEET") or string.find(row.Type, "GREETING") or string.find(row.Type, "DECLARE_FRIEND") or string.find(row.Type, "DENOUNCE") then
        local text = Locale.Lookup(row.Text)
        print("CHOICE|" .. row.Type .. "|" .. row.Key .. "|" .. text)
    end
end
print("{SENTINEL}")
"""


def build_diplomacy_respond(other_player_id: int, response: str) -> str:
    """Respond to a diplomacy session.

    response is 'POSITIVE', 'NEGATIVE', or 'EXIT'.
    EXIT closes the session directly (last-resort for orphaned sessions).
    POSITIVE/NEGATIVE sends AddResponse only — does NOT call CloseSession.
    The C++ engine handles session lifecycle through its own callbacks.
    Caller must check session state in a SEPARATE call to allow the engine
    time to process the response (same-frame checks see stale state).
    """
    return f"""
local me = Game.GetLocalPlayer()
if Players[me]:GetDiplomacy():HasMet({other_player_id}) ~= true then {_bail('ERR:NO_SESSION')} end
local sid = DiplomacyManager.FindOpenSessionID(me, {other_player_id})
if sid == nil or sid < 0 then {_bail("ERR:NO_SESSION")} end
if "{response}" == "EXIT" then
    DiplomacyManager.CloseSession(sid)
    LuaEvents.DiplomacyActionView_ShowIngameUI()
    pcall(function() Events.HideLeaderScreen() end)
    print("OK:SESSION_CLOSED")
    print("{SENTINEL}"); return
end
DiplomacyManager.AddResponse(sid, me, "{response}")
print("OK:RESPONSE_SENT|{response}")
print("{SENTINEL}")
"""


def build_check_diplomacy_session_state(other_player_id: int) -> str:
    """Check if a diplomacy session is still open after AddResponse.

    Must be called in a SEPARATE TCP round-trip from AddResponse to give
    the C++ engine time to process the response and transition/close
    the session naturally.  Returns SESSION_OPEN or SESSION_CLOSED.
    """
    return f"""
local me = Game.GetLocalPlayer()
if Players[me]:GetDiplomacy():HasMet({other_player_id}) ~= true then {_bail('ERR:NO_SESSION')} end
local sid = DiplomacyManager.FindOpenSessionID(me, {other_player_id})
if sid and sid >= 0 then
    print("SESSION_OPEN|" .. sid)
else
    pcall(function() LuaEvents.DiplomacyActionView_ShowIngameUI() end)
    pcall(function() Events.HideLeaderScreen() end)
    print("SESSION_CLOSED")
end
print("{SENTINEL}")
"""


def build_send_diplo_action(other_player_id: int, action_name: str) -> str:
    """Send a proactive diplomatic action and detect acceptance/rejection.

    action_name is e.g. DIPLOMATIC_DELEGATION, DECLARE_FRIENDSHIP, DENOUNCE,
    RESIDENT_EMBASSY, DECLARE_SURPRISE_WAR, DECLARE_FORMAL_WAR, etc.

    Open Borders is NOT supported here — it's a trade deal, not a diplomatic
    action. Use propose_trade with AGREEMENT/OPEN_BORDERS items instead.

    Key discovery: RequestSession uses DIFFERENT action strings from DIPLOACTION_ names:
    - DECLARE_FRIENDSHIP -> session string "DECLARE_FRIEND" (not "DECLARE_FRIENDSHIP")
    - Others use same name as action_name

    Flow: RequestSession -> 2x AddResponse(POSITIVE) -> CloseSession
    No AddStatement needed (that crashes on mismatched session types).
    """
    # Map action_name to the correct RequestSession string
    # Game source: DiplomacyActionView.lua line 472 uses "DECLARE_FRIEND"
    session_string_map = {
        "DECLARE_FRIENDSHIP": "DECLARE_FRIEND",
        "DIPLOMATIC_DELEGATION": "DIPLOMATIC_DELEGATION",
        "RESIDENT_EMBASSY": "RESIDENT_EMBASSY",
        "DENOUNCE": "DENOUNCE",
        # War declarations — session strings match action names
        "DECLARE_SURPRISE_WAR": "DECLARE_SURPRISE_WAR",
        "DECLARE_FORMAL_WAR": "DECLARE_FORMAL_WAR",
        "DECLARE_HOLY_WAR": "DECLARE_HOLY_WAR",
        "DECLARE_LIBERATION_WAR": "DECLARE_LIBERATION_WAR",
        "DECLARE_RECONQUEST_WAR": "DECLARE_RECONQUEST_WAR",
        "DECLARE_PROTECTORATE_WAR": "DECLARE_PROTECTORATE_WAR",
        "DECLARE_COLONIAL_WAR": "DECLARE_COLONIAL_WAR",
        "DECLARE_TERRITORIAL_WAR": "DECLARE_TERRITORIAL_WAR",
    }
    if action_name not in session_string_map:
        raise ValueError('Unknown diplomatic action')
    is_war = action_name.endswith("_WAR") and action_name.startswith("DECLARE_")
    session_str = session_string_map.get(action_name, action_name)

    # War declarations use CanDeclareWarOn; other actions use IsDiplomaticActionValid
    if is_war:
        validation_block = f"""
local me = Game.GetLocalPlayer()
local pDiplo = Players[me]:GetDiplomacy()
local target = {other_player_id}
local action = "{action_name}"
if pDiplo:HasMet(target) ~= true then {_bail('ERR:NOT_MET|Have not met this civilization')} end
if pDiplo:IsAtWarWith(target) then
    {_bail("ERR:ALREADY_AT_WAR|Already at war with this player")}
end
local canWar = false
pcall(function() canWar = pDiplo:CanDeclareWarOn(target) end)
if not canWar then
    {_bail("ERR:CANNOT_DECLARE_WAR|Cannot declare war. Possible reasons: friendship/alliance active, 10-turn peace cooldown, or target is invalid.")}
end"""
    else:
        validation_block = f"""
local me = Game.GetLocalPlayer()
local pDiplo = Players[me]:GetDiplomacy()
local target = {other_player_id}
local action = "{action_name}"
if pDiplo:HasMet(target) ~= true then {_bail('ERR:NOT_MET|Have not met this civilization')} end
local fullAction = "DIPLOACTION_" .. action
local valid, results = pDiplo:IsDiplomaticActionValid(fullAction, target, true)
if not valid then
    local reasons = "unknown"
    if results and results.FailureReasons then
        local parts = {{}}
        for _, r in ipairs(results.FailureReasons) do
            local s = tostring(r or "")
            if s:find("OBSOLETE_CIVIC") or s:find("ObsoleteCivic") then
                table.insert(parts, "obsolete (Diplomatic Service civic researched — use embassy instead)")
            else
                local loc = Locale.Lookup(s)
                if loc and loc ~= "" then table.insert(parts, loc) else table.insert(parts, s) end
            end
        end
        if #parts > 0 then reasons = table.concat(parts, "; ") end
    end
    if reasons == "unknown" and action == "DIPLOMATIC_DELEGATION" then
        local dipSvcCivic = GameInfo.Civics["CIVIC_DIPLOMATIC_SERVICE"]
        if dipSvcCivic then
            local hasCivic = false
            pcall(function() hasCivic = Players[me]:GetCulture():HasCivic(dipSvcCivic.Index) end)
            if hasCivic then
                reasons = "obsolete (Diplomatic Service civic researched — use embassy instead)"
            end
        end
    end
    {_bail_lua('"ERR:INVALID|" .. reasons')}
end"""

    # War declarations leave the session open so the leader animation plays.
    # The caller may schedule cleanup after ~8s, but only on a confirmed
    # WAR_DECLARED receipt and only for the exact session id reported below.
    close_session_lua = "" if is_war else "if DiplomacyManager.FindOpenSessionID(me,target)==sid then DiplomacyManager.CloseSession(sid) end"
    record_lua = '' if is_war else _RECORD + '''
if DealManager and DealManager.HasPendingDeal and DealManager.HasPendingDeal(me,target) then
    print('ERR:PENDING_DIPLOMACY'); print('---END---'); return
end
local receipt=beginReceipt(action,'relation',action)
if not receipt then return end
'''
    mark_lua = '' if is_war else "receipt.phase=sessionCompleted and 'SESSION_RESPONDED' or 'SESSION_REQUESTED'"
    war_session_lua = (
        'if sessionCompleted then print("WARSESSION|" .. tostring(sid)) end'
        if is_war
        else ""
    )

    return f"""
{validation_block}
-- A pre-existing session may belong to an incoming negotiation, not this request.
local staleSid = DiplomacyManager.FindOpenSessionID(me, target)
if staleSid and staleSid >= 0 then
    {_bail('ERR:SESSION_PENDING|Check get_pending_diplomacy before starting another session')}
end
-- Open session with the correct action string
{record_lua}
DiplomacyManager.RequestSession(me, target, "{session_str}")
local sid = DiplomacyManager.FindOpenSessionID(me, target)
local sessionCompleted = false
if sid and sid >= 0 then
    DiplomacyManager.AddResponse(sid, me, "POSITIVE")
    if DiplomacyManager.FindOpenSessionID(me,target)==sid then DiplomacyManager.AddResponse(sid, me, "POSITIVE") end
{close_session_lua}
    sessionCompleted = true
end
{mark_lua}
{war_session_lua}
-- Report result.
-- NOTE: All post-state queries (HasDelegationAt, HasEmbassyAt, IsDiplomaticActionValid,
-- GetGoldBalance, GetVisibilityOn) are STALE same-frame after CloseSession. The C++ engine
-- commits state changes on the next frame. So we cannot reliably detect acceptance by
-- comparing pre/post state. A completed session does not imply acceptance.
local name = Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription())
if action:find("_WAR") then
    local atWar = pDiplo:IsAtWarWith(target)
    if atWar then
        print("OK:WAR_DECLARED|" .. action .. " on " .. name .. " — now at war")
    else
        print("WARN:WAR_UNCERTAIN|" .. action .. " session completed but war state not yet confirmed for " .. name .. ". Check next turn.")
    end
else
    print("OK:REQUESTED|" .. action .. " with " .. name)
end
print("{SENTINEL}")
"""


def build_war_close_session(other_player_id: int, session_id: int | None = None) -> str:
    """Phase 1: close the war diplomacy session (InGame context).

    After this, DiplomacyActionView transitions to OVERVIEW_MODE (intel screen).
    Must wait ~1s for the engine event to process before phase 2.
    When session_id is given, close only if the session open with that player
    is still the exact one opened by the declaration; a newer session is left
    untouched and reported as SKIP:SESSION_CHANGED.
    """
    sentinel = SENTINEL
    if session_id is None:
        guard = """local sid = DiplomacyManager.FindOpenSessionID(me, target)
if sid and sid >= 0 then
    DiplomacyManager.CloseSession(sid)
    print("OK:SESSION_CLOSED|" .. tostring(sid))
else
    print("SKIP:NO_SESSION")
end"""
    else:
        guard = f"""local expectedSid = {int(session_id)}
local sid = DiplomacyManager.FindOpenSessionID(me, target)
if not sid or sid < 0 then
    print("SKIP:NO_SESSION")
elseif sid ~= expectedSid then
    print("SKIP:SESSION_CHANGED|expected:" .. tostring(expectedSid) .. "|open:" .. tostring(sid))
else
    DiplomacyManager.CloseSession(sid)
    print("OK:SESSION_CLOSED|" .. tostring(expectedSid))
end"""
    return f"""
local me = Game.GetLocalPlayer()
local target = {other_player_id}
{guard}
print("{sentinel}")
"""


def build_war_dismiss_view(other_player_id: int | None = None) -> str:
    """Phase 2: force-dismiss DiplomacyActionView from OVERVIEW_MODE (InGame context).

    NaturalWonderPopup_Shown triggers OnBlockingPopupShown → OnForceClose →
    CloseFocusedState(true) → Close() which calls UninitializeView + ShowIngameUI
    (balancing InitializeView's HideIngameUI).  NaturalWonderPopup_Closed then
    balances NW's own BulkHide(true) entry.

    Must be called in a SEPARATE Lua execution from CloseSession — the engine
    fires OnDiplomacySessionClosed asynchronously, so the view needs a frame to
    transition from CONVERSATION_MODE to OVERVIEW_MODE first.

    With other_player_id, the dismissal is conditional: if any diplomacy
    session is open again (same target or any other leader — e.g. a new
    conversation replaced the old one), nothing is closed or hidden and
    SKIP:VIEW_* is reported instead, so a fresh session is not disturbed.
    """
    guard = ""
    if other_player_id is not None:
        guard = f"""
local me = Game.GetLocalPlayer()
local target = {int(other_player_id)}
local stillOpen = DiplomacyManager.FindOpenSessionID(me, target)
if stillOpen and stillOpen >= 0 then
    print("SKIP:VIEW_TARGET_SESSION_OPEN|" .. tostring(stillOpen))
    print("{SENTINEL}")
    return
end
for i = 0, 62 do
    if i ~= me then
        local otherSid = DiplomacyManager.FindOpenSessionID(me, i)
        if otherSid and otherSid >= 0 then
            print("SKIP:VIEW_OTHER_SESSION_OPEN")
            print("{SENTINEL}")
            return
        end
    end
end
"""
    return guard + """
LuaEvents.NaturalWonderPopup_Shown()
LuaEvents.NaturalWonderPopup_Closed()
pcall(function() Events.HideLeaderScreen() end)
print("OK:VIEW_DISMISSED")
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_deal_options_query(other_player_id: int) -> str:
    """Show what both sides can trade — resources, gold, favor, agreements (InGame)."""
    return f"""
local me = Game.GetLocalPlayer()
local target = {other_player_id}
{_LUA_CITY_VIEW}
{_LUA_RESOURCE_VIEW}
if pDiplo:HasMet(target) ~= true then {_bail(f"ERR:NOT_MET|Have not met player {other_player_id}")} end
if not Players[target] or not Players[target]:IsAlive() then {_bail(f"ERR:INVALID_PLAYER|Player {other_player_id} not found")} end
local name = Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription())
print("CIV|" .. target .. "|" .. name:gsub("|","/"))
local ourGold = math.floor(Players[me]:GetTreasury():GetGoldBalance())
local ourGPT = math.floor(Players[me]:GetTreasury():GetGoldYield() - Players[me]:GetTreasury():GetTotalMaintenance())
local ourFavor = 0
pcall(function() ourFavor = math.floor(Players[me]:GetFavor() or 0) end)
-- DiplomacyDealView: ask for the panel's available items, never the other
-- player's private stockpile, gross income or maintenance. No deal mutation.
local function possible(from, to, kind)
    local ok, list = pcall(function()
        local deal = DealManager.GetWorkingDeal(DealDirection.OUTGOING, me, target)
        return DealManager.GetPossibleDealItems(from, to, DealItemTypes[kind], deal)
    end)
    return ok and list or {{}}
end
local theirGold, theirGPT, theirFavor = 0, 0, 0
for _, entry in ipairs(possible(target, me, "GOLD")) do
    if entry.Duration == 0 then
        -- Expansion2/UI/Replacements/DiplomacyDealView.lua:1233-1246:
        -- a one-time GOLD entry displays the balance on its amount badge.
        if entry.MaxAmount then
            theirGold = math.floor(entry.MaxAmount)
        else
            pcall(function() theirGold = math.floor(Players[target]:GetTreasury():GetGoldBalance()) end)
        end
    elseif entry.Duration and entry.Duration > 0 and entry.MaxAmount then
        theirGPT = math.floor(entry.MaxAmount)
    end
end
if #possible(target, me, "FAVOR") > 0 then
    pcall(function() theirFavor = math.floor(Players[target]:GetFavor() or 0) end)
end
print("ECON|" .. ourGold .. "|" .. ourGPT .. "|" .. ourFavor .. "|" .. theirGold .. "|" .. theirGPT .. "|" .. theirFavor)
local function resources(from, to)
    local result = {{}}
    for _, entry in ipairs(possible(from, to, "RESOURCES")) do
        local row = GameInfo.Resources[entry.ForType]
        if visibleResource(row) and entry.MaxAmount and entry.MaxAmount > 0 then
            result[row.Index] = entry.MaxAmount
        end
    end
    return result
end
local ours, theirs = resources(me, target), resources(target, me)
for row in GameInfo.Resources() do
    local ourAmt = ours[row.Index] or 0
    local theirAmt = theirs[row.Index] or 0
    if ourAmt > 0 or theirAmt > 0 then
        local rClass = row.ResourceClassType or ""
        local rName = Locale.Lookup(row.Name)
        print("RES|" .. rName:gsub("|","/") .. "|" .. row.ResourceType .. "|" .. rClass .. "|" .. ourAmt .. "|" .. theirAmt)
    end
end
local hasOB = false
pcall(function() hasOB = pDiplo:HasOpenBordersFrom(target) end)
print("OB|" .. (hasOB and "1" or "0"))
{_OBSERVE}
local state, kind = relation(target)
local hasDiploService = false
pcall(function()
    local civic = GameInfo.Civics["CIVIC_DIPLOMATIC_SERVICE"]
    if civic then hasDiploService = Players[me]:GetCulture():HasCivic(civic.Index) end
end)
local allianceEligible = (state=='DIPLO_STATE_DECLARED_FRIEND' and kind=='NONE' and hasDiploService)
local currentAlliance = kind and kind~='NONE' and kind:gsub('^ALLIANCE_', '') or ''
print("ALLIANCE|" .. (allianceEligible and "1" or "0") .. "|" .. currentAlliance)
for _, city in Players[me]:GetCities():Members() do
    local cName = Locale.Lookup(city:GetName()):gsub("|", "/")
    local cid = city:GetID()
    local pop = city:GetPopulation()
    local isCapital = city:IsCapital() and "1" or "0"
    print("CITY|OURS|" .. cid .. "|" .. cName .. "|" .. pop .. "|" .. isCapital)
end
for _, city in ipairs(viewCities(target)) do
    local cName = Locale.Lookup(city:GetName()):gsub("|", "/")
    local cid = city:GetID()
    local pop = city:GetPopulation()
    local isCapital = city:IsCapital() and "1" or "0"
    print("CITY|THEIRS|" .. cid .. "|" .. cName .. "|" .. pop .. "|" .. isCapital)
end
print("{SENTINEL}")
"""


def parse_deal_options_response(lines: list[str]) -> DealOptions:
    """Parse the deal options query response."""
    opts = DealOptions(other_player_id=0, other_civ_name="")
    for line in lines:
        if line.startswith("CIV|"):
            parts = line.split("|")
            if len(parts) >= 3:
                opts.other_player_id = int(parts[1])
                opts.other_civ_name = parts[2]
        elif line.startswith("ECON|"):
            parts = line.split("|")
            if len(parts) >= 7:
                opts.our_gold = int(parts[1])
                opts.our_gpt = int(parts[2])
                opts.our_favor = int(parts[3])
                opts.their_gold = int(parts[4])
                opts.their_gpt = int(parts[5])
                opts.their_favor = int(parts[6])
        elif line.startswith("RES|"):
            parts = line.split("|")
            if len(parts) >= 6:
                name = parts[1]
                res_type = parts[2]
                res_class = parts[3]
                our_amt = int(parts[4])
                their_amt = int(parts[5])
                is_luxury = "LUXURY" in res_class
                is_strategic = "STRATEGIC" in res_class
                if our_amt > 0:
                    label = f"{name} x{our_amt}" if our_amt > 1 else name
                    if is_luxury:
                        opts.our_luxuries.append(label)
                    elif is_strategic:
                        opts.our_strategics.append(label)
                if their_amt > 0:
                    label = f"{name} x{their_amt}" if their_amt > 1 else name
                    if is_luxury:
                        opts.their_luxuries.append(label)
                    elif is_strategic:
                        opts.their_strategics.append(label)
        elif line.startswith("OB|"):
            opts.has_open_borders = line.split("|")[1] == "1"
        elif line.startswith("ALLIANCE|"):
            parts = line.split("|")
            if len(parts) >= 3:
                opts.alliance_eligible = parts[1] == "1"
                if parts[2]:
                    opts.current_alliance = parts[2]
        elif line.startswith("CITY|"):
            parts = line.split("|")
            if len(parts) >= 6:
                city = TradeableCity(
                    city_id=int(parts[2]),
                    name=parts[3],
                    population=int(parts[4]),
                    is_capital=parts[5] == "1",
                )
                if parts[1] == "OURS":
                    opts.our_cities.append(city)
                else:
                    opts.their_cities.append(city)
    return opts


def build_pending_deals_query() -> str:
    """Scan all met players for incoming trade deal offers (InGame context)."""
    return """
local me = Game.GetLocalPlayer()
""" + _LUA_CITY_VIEW + _LUA_RESOURCE_VIEW + """
for i = 0, 62 do
    if i ~= me and pDiplo:HasMet(i) == true and Players[i] and Players[i]:IsAlive() and Players[i]:IsMajor() then
        local sid = DiplomacyManager.FindOpenSessionID(me, i)
        if sid and sid >= 0 then
        local ok, deal = pcall(function() return DealManager.GetWorkingDeal(DealDirection.INCOMING, me, i) end)
        if ok and deal then
            local count = deal:GetItemCount()
            if count and count > 0 then
                local cfg = PlayerConfigurations[i]
                local civName = Locale.Lookup(cfg:GetCivilizationShortDescription())
                local leaderName = Locale.Lookup(cfg:GetLeaderName())
                print("DEAL|" .. i .. "|" .. civName:gsub("|","/") .. "|" .. leaderName:gsub("|","/"))
                local function emitPendingItem(item)
                    if not visibleDealItem(item) then return end
                    local fromID = item:GetFromPlayerID()
                    local iType = item:GetType()
                    local subType = item:GetSubType()
                    local amount = item:GetAmount() or 0
                    local duration = item:GetDuration() or 0
                    local valueType = item:GetValueType() or -1
                    local typeName = "UNKNOWN"
                    local itemName = "Unknown"
                    if iType == DealItemTypes.GOLD then
                        typeName = "GOLD"
                        if duration > 0 then itemName = "Gold per turn" else itemName = "Gold (lump sum)" end
                    elseif iType == DealItemTypes.RESOURCES then
                        typeName = "RESOURCE"
                        local res = GameInfo.Resources[valueType]
                        itemName = Locale.Lookup(res.Name)
                    elseif iType == DealItemTypes.AGREEMENTS then
                        typeName = "AGREEMENT"
                        if subType == DealAgreementTypes.OPEN_BORDERS then itemName = "Open Borders"
                        elseif subType == DealAgreementTypes.JOINT_WAR then itemName = "Joint War"
                        elseif subType == DealAgreementTypes.ALLIANCE then
                            local row=GameInfo.Alliances and GameInfo.Alliances[valueType]
                            itemName = (row and row.AllianceType or 'Unknown') .. ' Alliance'
                        else itemName = "" end
                    elseif iType == DealItemTypes.FAVOR then
                        typeName = "FAVOR"
                        itemName = "Diplomatic Favor"
                    elseif iType == DealItemTypes.CITIES then
                        typeName = "CITY"
                        itemName = "City"
                    elseif iType == DealItemTypes.GREATWORK then
                        typeName = "GREAT_WORK"
                        itemName = "Great Work"
                    end
                    if itemName ~= "" and itemName ~= "Unknown" then
                        local fromTag = "THEM"
                        if fromID == me then fromTag = "US" end
                        print("ITEM|" .. i .. "|" .. fromTag .. "|" .. typeName .. "|" .. itemName:gsub("|","/") .. "|" .. amount .. "|" .. duration)
                    end
                end
                for item in deal:Items() do emitPendingItem(item) end
            end
        end
        end
    end
end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_respond_to_deal(other_player_id: int, accept: bool) -> str:
    """Accept or reject a pending trade deal (InGame context)."""
    action = "DealProposalAction.ACCEPTED" if accept else "DealProposalAction.REJECTED"
    verb = "ACCEPTANCE_REQUESTED" if accept else "REJECTION_REQUESTED"
    # A redacted offer must not be accepted as though the visible subset were complete.
    check_terms = ""
    if accept:
        check_terms = _LUA_CITY_VIEW + _LUA_RESOURCE_VIEW + f"""
local deal = DealManager.GetWorkingDeal(DealDirection.INCOMING, me, target)
if not deal or deal:GetItemCount()==0 then {_bail('ERR:NO_DEAL|No incoming terms')} end
for item in deal:Items() do
    if not visibleDealItem(item) then {_bail('ERR:INCOMPLETE_DEAL|Terms unavailable; not accepted')} end
end"""
    return f"""
local me = Game.GetLocalPlayer()
local target = {other_player_id}
if Players[me]:GetDiplomacy():HasMet(target) ~= true then {_bail('ERR:NOT_MET|Have not met this civilization')} end
local sid = DiplomacyManager.FindOpenSessionID(me, target)
if not sid or sid < 0 then {_bail(f"ERR:NO_DEAL|No active deal session with player {other_player_id}")} end
{check_terms}
{_RECORD}
local receipt=beginReceipt('RESPOND','trade','RESPOND:'..sid,{'deal' if accept else 'nil'})
if not receipt then return end
DealManager.SendWorkingDeal({action}, me, target)
receipt.phase='{verb}'
if DiplomacyManager.FindOpenSessionID(me,target)==sid then DiplomacyManager.CloseSession(sid) end
local name = Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription())
print("OK:DEAL_{verb}|" .. name)
print("{SENTINEL}")
"""


# Agreement clauses that need a concrete third-party player bound to the item.
# Official: Base/Assets/UI/DiplomacyDealView.lua:1412-1418 (SetValueType(playerID),
# SetParameterValue("WarType", ...)); Expansion2/UI/Replacements/DiplomacyDealView.lua
# :1412-1416.  WarTypes values come from the same file:550-566 and Expansion1 usages.
_WAR_AGREEMENT_SUBTYPES = ("JOINT_WAR", "THIRD_PARTY_WAR")
WAR_TYPES = (
    "SURPRISE_WAR",
    "FORMAL_WAR",
    "HOLY_WAR",
    "LIBERATION_WAR",
    "RECONQUEST_WAR",
    "PROTECTORATE_WAR",
    "COLONIAL_WAR",
    "TERRITORIAL_WAR",
    "GOLDEN_AGE_WAR",
    "WAR_OF_RETRIBUTION",
    "IDEOLOGICAL_WAR",
)
_AGREEMENT_SUBTYPES = (
    "OPEN_BORDERS",
    "JOINT_WAR",
    "THIRD_PARTY_WAR",
    "ALLIANCE",
    "RESEARCH_AGREEMENT",
    "MAKE_PEACE",
)


def war_clause_targets(items: list[dict], other_player_id: int) -> list[int]:
    """Validate war agreement items and return their distinct third-party targets.

    Raises ValueError when a war clause has no bound target (or an impossible
    one), so a builder can never submit a joint-war item without its third party.
    """
    targets: list[int] = []
    for item in items:
        if str(item.get("type", "")).upper() != "AGREEMENT":
            continue
        subtype = str(item.get("subtype", "")).upper()
        if subtype not in _WAR_AGREEMENT_SUBTYPES:
            continue
        target = item.get("target_player")
        if type(target) is not int or target <= 0 or target > 62:
            raise ValueError(
                f"AGREEMENT/{subtype} requires target_player = third-party player ID "
                f"(1-62); refusing to submit without a bound target"
            )
        if target == other_player_id:
            raise ValueError(
                f"AGREEMENT/{subtype} target_player must be a third party, "
                f"not the other party ({other_player_id})"
            )
        war_type = str(item.get("war_type") or "FORMAL_WAR").upper()
        if war_type not in WAR_TYPES:
            raise ValueError(f"AGREEMENT/{subtype} has unknown war_type '{war_type}'")
        if target not in targets:
            targets.append(target)
    return targets


def _lua_validate_war_targets(targets: list[int]) -> str:
    """Lua guard: war-clause target must be a met, living third party."""
    lines: list[str] = []
    for tgt in targets:
        lines.append(
            f'if {tgt} == me then {_bail(f"ERR:INVALID_JOINT_WAR_TARGET|target player {tgt} is the local player")} end'
        )
        lines.append(
            f'if {tgt} == target then {_bail(f"ERR:INVALID_JOINT_WAR_TARGET|target player {tgt} is the other party")} end'
        )
        lines.append(
            f'if pDiplo:HasMet({tgt}) ~= true then {_bail(f"ERR:INVALID_JOINT_WAR_TARGET|have not met player {tgt}")} end'
        )
        lines.append(
            f'if not Players[{tgt}] or not Players[{tgt}]:IsAlive() then {_bail(f"ERR:INVALID_JOINT_WAR_TARGET|player {tgt} is not a living civilization")} end'
        )
    return "\n".join(lines)


def _lua_deal_item(from_var: str, item: dict) -> str:
    """Generate Lua snippet to add one item to the working deal.

    from_var: Lua variable name for the player ID (e.g. "me" or "target").
    item: dict with keys type, amount, and optionally name, duration.
    """
    t = item["type"].upper()
    amount = item.get("amount", 0)
    duration = item.get("duration", 0)

    if t == "GOLD":
        return (
            f"do local gi = deal:AddItemOfType(DealItemTypes.GOLD, {from_var}) "
            f"if gi then gi:SetAmount({amount}) gi:SetDuration({duration}) end end"
        )
    elif t == "RESOURCE":
        res_name = str(item["name"]).upper()
        if not re.fullmatch(r"RESOURCE_[A-Z0-9_]+", res_name):
            raise ValueError(f"invalid resource type '{res_name}'")
        res_amount = int(item.get("amount", 1))
        res_duration = int(item.get("duration", 30))
        if res_amount < 1:
            raise ValueError(f"resource {res_name} amount must be >= 1")
        # Official: DiplomacyDealView.lua:1335-1344 — SetValueType(resourceType),
        # SetAmount(n), SetDuration(30), then IsValid() reflects what can be traded.
        return (
            f'do local res = GameInfo.Resources["{res_name}"] '
            f"if res then local ri = deal:AddItemOfType(DealItemTypes.RESOURCES, {from_var}) "
            f"if ri then ri:SetValueType(res.Index) ri:SetAmount({res_amount}) "
            f"ri:SetDuration({res_duration}) "
            f'local okV, valid = pcall(function() return ri:IsValid() end) '
            f'if okV and valid == false then pcall(function() deal:RemoveItemByID(ri:GetID()) end) '
            f'print("WARN:DEAL_ITEM_INVALID|{res_name}|amount={res_amount}") end end end end'
        )
    elif t == "FAVOR":
        return (
            f"do local fi = deal:AddItemOfType(DealItemTypes.FAVOR, {from_var}) "
            f"if fi then fi:SetAmount({amount}) end end"
        )
    elif t == "AGREEMENT":
        subtype = str(item["subtype"]).upper()
        if subtype not in _AGREEMENT_SUBTYPES:
            raise ValueError(f"unsupported agreement subtype '{subtype}'")
        if subtype in _WAR_AGREEMENT_SUBTYPES:
            # The third party and war type are protocol parameters of the item,
            # not free text: a JOINT_WAR item without them declares nothing.
            target = item.get("target_player")
            if type(target) is not int or target <= 0 or target > 62:
                raise ValueError(
                    f"AGREEMENT/{subtype} requires target_player = third-party player ID "
                    f"(1-62); refusing to submit without a bound target"
                )
            war_type = str(item.get("war_type") or "FORMAL_WAR").upper()
            if war_type not in WAR_TYPES:
                raise ValueError(
                    f"AGREEMENT/{subtype} has unknown war_type '{war_type}'"
                )
            return (
                f"do local ai = deal:AddItemOfType(DealItemTypes.AGREEMENTS, {from_var}) "
                f"if ai then ai:SetSubType(DealAgreementTypes.{subtype}) "
                f"ai:SetValueType({target}) "
                f'ai:SetParameterValue("WarType", WarTypes.{war_type}) end end'
            )
        return (
            f"do local ai = deal:AddItemOfType(DealItemTypes.AGREEMENTS, {from_var}) "
            f"if ai then ai:SetSubType(DealAgreementTypes.{subtype}) end end"
        )
    elif t == "CITY":
        city_id = int(item["city_id"])
        return (
            f"do local ci = deal:AddItemOfType(DealItemTypes.CITIES, {from_var}) "
            f"if ci then ci:SetValueType({city_id}) end end"
        )
    else:
        return f"-- unsupported deal item type: {t}"


def _lua_check_deal_visibility(offers: list[dict], requests: list[dict]) -> str:
    """Reject guesses before requesting a session, clearing a deal or testing validity."""
    checks = []
    for player, items in (("me", offers), ("target", requests)):
        for item in items:
            if item["type"].upper() == "RESOURCE":
                key = str(item["name"]).upper()
                if not re.fullmatch(r"RESOURCE_[A-Z0-9_]+", key):
                    raise ValueError("invalid resource type")
                checks.append(f'visibleResource(GameInfo.Resources["{key}"])')
            elif item["type"].upper() == "CITY":
                checks.append(f'viewCityByID({player}, {int(item["city_id"])})')
    if not checks:
        return ""
    return f"if not ({' and '.join(checks)}) then {_bail('ERR:INCOMPLETE_DEAL|Item unavailable')} end"


_DEAL_GUARD = '''
local prior = DiplomacyManager.FindOpenSessionID(me,target)
if (prior and prior>=0) or DealManager.HasPendingDeal(me,target) then
    print('ERR:PENDING_DIPLOMACY|Resolve the existing session or deal first');print('---END---');return
end
local function terms(d)
    local list={}
    for it in d:Items() do
        local kind=it:GetType()
        local sub=it:GetSubType() or -1
        local war=''
        if kind==DealItemTypes.AGREEMENTS and (sub==DealAgreementTypes.JOINT_WAR or sub==DealAgreementTypes.THIRD_PARTY_WAR) then
            war=it:GetParameterValue('WarType')
            if war==nil or it:GetValueType()==nil then return nil end
        end
        list[#list+1]=table.concat({it:GetFromPlayerID(),kind,sub,it:GetAmount() or 0,
            it:GetDuration() or 0,it:GetValueType() or -1,war},':')
    end
    table.sort(list);return table.concat(list,';')
end
'''


def build_propose_trade(
    other_player_id: int,
    offer_items: list[dict],
    request_items: list[dict],
) -> str:
    """Build a trade deal proposal and send it (InGame context).

    offer_items: items we give to them (from us).
    request_items: items we want from them.
    Each item dict: {type: GOLD|RESOURCE|FAVOR|AGREEMENT|CITY, amount: int, name: str, duration: int, subtype: str, city_id: int}
    A war agreement (JOINT_WAR / THIRD_PARTY_WAR) must carry target_player (a
    third-party player ID) and optionally war_type; otherwise ValueError is raised.
    """
    war_targets = war_clause_targets(offer_items, other_player_id)
    for tgt in war_clause_targets(request_items, other_player_id):
        if tgt not in war_targets:
            war_targets.append(tgt)
    war_guard = _lua_validate_war_targets(war_targets)
    offer_lua = " ".join(_lua_deal_item("me", item) for item in offer_items)
    request_lua = " ".join(_lua_deal_item("target", item) for item in request_items)

    return f"""
local me = Game.GetLocalPlayer()
local target = {other_player_id}
{_LUA_CITY_VIEW}
{_LUA_RESOURCE_VIEW}
if pDiplo:HasMet(target) ~= true then {_bail("ERR:NOT_MET|Have not met player " + str(other_player_id))} end
if pDiplo:IsAtWarWith(target) then {_bail("ERR:AT_WAR|Cannot trade while at war")} end
{war_guard}
{_DEAL_GUARD}
{_lua_check_deal_visibility(offer_items, request_items)}
local name = Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription())
DealManager.ClearWorkingDeal(DealDirection.OUTGOING, me, target)
local deal = DealManager.GetWorkingDeal(DealDirection.OUTGOING, me, target)
if not deal then {_bail("ERR:NO_DEAL_OBJECT|Failed to get working deal")} end
{offer_lua}
{request_lua}
if deal:GetItemCount()==0 or deal:GetItemCount()~={len(offer_items)+len(request_items)} then {_bail('ERR:INCOMPLETE_DEAL|Not sent')} end
local valid,original=pcall(terms,deal)
if not valid or not original or original=='' then {_bail('ERR:TERMS_UNAVAILABLE|Not sent')} end
{_RECORD}
local receipt=beginReceipt('TRADE','trade','TRADE:'..original,deal)
if not receipt then return end
DiplomacyManager.RequestSession(me, target, "MAKE_DEAL")
local sid = DiplomacyManager.FindOpenSessionID(me,target)
if not sid or sid<0 then {_bail('ERR:SESSION_UNAVAILABLE|Not sent')} end
DealManager.SendWorkingDeal(DealProposalAction.PROPOSED, me, target)
local result = "PROPOSED"
receipt.phase=result
local termsStr = ""
if DiplomacyManager.FindOpenSessionID(me,target)==sid then
    local ok, respDeal = pcall(function()
        return DealManager.GetWorkingDeal(DealDirection.INCOMING, me, target)
    end)
    if ok and respDeal and respDeal:GetItemCount() and respDeal:GetItemCount() > 0 then
        local known,counter=pcall(terms,respDeal)
        if not known or counter~=original or DealManager.HasPendingDeal(me,target) then
            receipt.phase='COUNTER_PENDING'
            print('OK:COUNTER_PENDING|Changed, pending or unreadable terms. No acceptance sent; check get_pending_trades and local balances.')
            print('{SENTINEL}');return
        end
        DealManager.SendWorkingDeal(DealProposalAction.ACCEPTED, me, target)
        result = "ACCEPTANCE_REQUESTED"
        receipt.phase=result
        -- Report the actual deal terms (AI may have counter-offered different terms)
        local weGive = {{}}
        local theyGive = {{}}
        for item in respDeal:Items() do
            local fromID = item:GetFromPlayerID()
            local iType = item:GetType()
            local subType = item:GetSubType() or -1
            local amount = item:GetAmount() or 0
            local duration = item:GetDuration() or 0
            local desc = "Unknown"
            if iType == DealItemTypes.GOLD then
                if duration > 0 then desc = amount .. " gold/turn (" .. duration .. " turns)"
                else desc = amount .. " gold" end
            elseif iType == DealItemTypes.AGREEMENTS then
                if subType == DealAgreementTypes.OPEN_BORDERS then desc = "Open Borders"
                elseif subType == DealAgreementTypes.JOINT_WAR or (DealAgreementTypes.THIRD_PARTY_WAR and subType == DealAgreementTypes.THIRD_PARTY_WAR) then
                    local okT, tgt = pcall(function() return item:GetValueType() end)
                    local okW, wt = pcall(function() return item:GetParameterValue("WarType") end)
                    local label = (subType == DealAgreementTypes.JOINT_WAR) and "Joint War" or "Third-Party War"
                    desc = label .. " vs player " .. tostring(okT and tgt or "?") .. " (war type " .. tostring(okW and wt or "?") .. ")"
                elseif DealAgreementTypes.ALLIANCE and subType == DealAgreementTypes.ALLIANCE then desc = "Alliance"
                else desc = "Agreement" end
            elseif iType == DealItemTypes.RESOURCES then
                local res = GameInfo.Resources[item:GetValueType() or -1]
                local rName = visibleResource(res) and Locale.Lookup(res.Name) or "Resource"
                if duration > 0 then desc = amount .. "x " .. rName .. " (" .. duration .. "t)"
                else desc = amount .. "x " .. rName end
            elseif iType == DealItemTypes.FAVOR then
                desc = amount .. " Diplomatic Favor"
            elseif iType == DealItemTypes.CITIES then
                desc = "City"
            end
            if fromID == me then table.insert(weGive, desc)
            else table.insert(theyGive, desc) end
        end
        if #weGive > 0 or #theyGive > 0 then
            termsStr = "\\nRequested terms (not proof of settlement):"
            if #weGive > 0 then termsStr = termsStr .. "\\n  We give: " .. table.concat(weGive, ", ") end
            if #theyGive > 0 then termsStr = termsStr .. "\\n  They give: " .. table.concat(theyGive, ", ") end
        end
        if DiplomacyManager.FindOpenSessionID(me,target)==sid then DiplomacyManager.CloseSession(sid) end
    end
end
print("OK:" .. result .. "|Trade " .. result:lower() .. " with " .. name .. termsStr)
print("{SENTINEL}")
"""


def build_test_trade(
    other_player_id: int,
    offer_items: list[dict],
    request_items: list[dict],
) -> str:
    """Test a trade deal via EQUALIZE — returns what the AI thinks is fair (InGame).

    Same item format as build_propose_trade. Does NOT commit the deal.
    Each printed ITEM line carries, for a war clause, value_id = the bound
    third-party player ID and subtype_id = "<CLAUSE>_TARGET_<id>_WARTYPE_<n>".
    """
    war_targets = war_clause_targets(offer_items, other_player_id)
    for tgt in war_clause_targets(request_items, other_player_id):
        if tgt not in war_targets:
            war_targets.append(tgt)
    war_guard = _lua_validate_war_targets(war_targets)
    offer_lua = " ".join(_lua_deal_item("me", item) for item in offer_items)
    request_lua = " ".join(_lua_deal_item("target", item) for item in request_items)

    return f"""
local me = Game.GetLocalPlayer()
local target = {other_player_id}
{_LUA_CITY_VIEW}
{_LUA_RESOURCE_VIEW}
if pDiplo:HasMet(target) ~= true then {_bail("ERR:NOT_MET|Have not met player " + str(other_player_id))} end
if pDiplo:IsAtWarWith(target) then {_bail("ERR:AT_WAR|Cannot trade while at war")} end
{war_guard}
{_DEAL_GUARD}
{_lua_check_deal_visibility(offer_items, request_items)}
local name = Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription())
print("CIV|" .. target .. "|" .. name:gsub("|","/"))
local function emitItem(item)
    if not visibleDealItem(item) then return end
    local fromTag = item:GetFromPlayerID() == me and "US" or "THEM"
    local itype = item:GetType()
    local typeName = "UNKNOWN"
    local ok3, rawVid = pcall(function() return item:GetValueTypeID() end)
    local vid = (ok3 and rawVid ~= nil) and tostring(rawVid) or ""
    local ok4, rawSid = pcall(function() return item:GetSubTypeID() end)
    local sid2 = (ok4 and rawSid ~= nil) and tostring(rawSid) or ""
    local amount = item:GetAmount() or 0
    local duration = item:GetDuration() or 0
    if itype == DealItemTypes.GOLD then typeName = "GOLD"
    elseif itype == DealItemTypes.RESOURCES then typeName = "RESOURCE"
    elseif itype == DealItemTypes.AGREEMENTS then
        typeName = "AGREEMENT"
        local okS, subType = pcall(function() return item:GetSubType() end)
        if not okS then subType = nil end
        local isWarClause = (subType == DealAgreementTypes.JOINT_WAR) or (DealAgreementTypes.THIRD_PARTY_WAR and subType == DealAgreementTypes.THIRD_PARTY_WAR)
        if isWarClause then
            local okV, tgt = pcall(function() return item:GetValueType() end)
            if not okV or not knownOwner(tgt) then return end
            local okW, wt = pcall(function() return item:GetParameterValue("WarType") end)
            local tstr = (okV and tgt ~= nil) and tostring(tgt) or ""
            local wstr = (okW and wt ~= nil) and tostring(wt) or ""
            vid = tstr
            if subType == DealAgreementTypes.JOINT_WAR then
                sid2 = "JOINT_WAR_TARGET_" .. tstr .. "_WARTYPE_" .. wstr
            else
                sid2 = "THIRD_PARTY_WAR_TARGET_" .. tstr .. "_WARTYPE_" .. wstr
            end
        elseif subType == DealAgreementTypes.OPEN_BORDERS then
            sid2 = "OPEN_BORDERS"
        elseif DealAgreementTypes.ALLIANCE and subType == DealAgreementTypes.ALLIANCE then
            sid2 = "ALLIANCE"
        elseif DealAgreementTypes.RESEARCH_AGREEMENT and subType == DealAgreementTypes.RESEARCH_AGREEMENT then
            sid2 = "RESEARCH_AGREEMENT"
        end
    elseif itype == DealItemTypes.FAVOR then typeName = "FAVOR"
    elseif itype == DealItemTypes.CITIES then typeName = "CITY"
    elseif itype == DealItemTypes.GREATWORK then typeName = "GREAT_WORK"
    end
    print("ITEM|" .. fromTag .. "|" .. typeName .. "|" .. amount .. "|" .. duration .. "|" .. vid .. "|" .. sid2)
end
DealManager.ClearWorkingDeal(DealDirection.OUTGOING, me, target)
local deal = DealManager.GetWorkingDeal(DealDirection.OUTGOING, me, target)
if not deal then {_bail("ERR:NO_DEAL_OBJECT|Failed to get working deal")} end
{offer_lua}
{request_lua}
if deal:GetItemCount()~={len(offer_items)+len(request_items)} then
    {_bail('ERR:INCOMPLETE_DEAL|Cannot preview a partial deal')}
end
print("PROPOSED_ITEMS")
for item in deal:Items() do
    emitItem(item)
end
{_RECORD}
local valid,original=pcall(terms,deal)
if not valid or not original or original=='' then {_bail('ERR:TERMS_UNAVAILABLE|Not sent')} end
local receipt=beginReceipt('EQUALIZE','preview','EQUALIZE:'..original)
if not receipt then return end
DiplomacyManager.RequestSession(me, target, "MAKE_DEAL")
local ownedSid=DiplomacyManager.FindOpenSessionID(me,target)
if not ownedSid or ownedSid<0 then receipt.phase='SESSION_ONLY'; {_bail('ERR:SESSION_UNAVAILABLE|No preview')} end
DealManager.SendWorkingDeal(DealProposalAction.EQUALIZE, me, target)
receipt.phase='PREVIEW_REQUESTED'
local inDeal = DealManager.GetWorkingDeal(DealDirection.INCOMING, me, target)
if inDeal and inDeal:GetItemCount() and inDeal:GetItemCount() > 0 then
    receipt.phase='PREVIEW_COUNTER'
    print("AI_COUNTER")
    for item in inDeal:Items() do
        emitItem(item)
    end
else
    print("AI_COUNTER")
    print("NO_COUNTER_YET")
end
pcall(function()
    local sid = DiplomacyManager.FindOpenSessionID(me, target)
    if sid==ownedSid and not DealManager.HasPendingDeal(me,target) then DiplomacyManager.CloseSession(sid) end
end)
print("{SENTINEL}")
"""


def parse_test_trade_response(lines: list[str]) -> TestTradeResult:
    """Parse the test trade response."""
    result = TestTradeResult(
        other_player_id=0,
        other_civ_name="",
        proposed=[],
        counter=[],
        rejected=False,
    )
    section = ""
    for line in lines:
        if line.startswith("CIV|"):
            parts = line.split("|")
            if len(parts) >= 3:
                result.other_player_id = int(parts[1])
                result.other_civ_name = parts[2]
        elif line == "PROPOSED_ITEMS":
            section = "proposed"
        elif line == "AI_COUNTER":
            section = "counter"
        elif line == "REJECTED":
            result.rejected = True
        elif line.startswith("ITEM|") and section:
            parts = line.split("|")
            if len(parts) >= 7:
                item = TestTradeItem(
                    side=parts[1],
                    item_type=parts[2],
                    amount=int(parts[3]),
                    duration=int(parts[4]),
                    value_id=parts[5],
                    subtype_id=parts[6],
                )
                if section == "proposed":
                    result.proposed.append(item)
                else:
                    result.counter.append(item)
    return result


_AGREEMENT_REQUEST = r'''
-- Base DiplomacyActionView.lua:435-451, Expansion2 DiplomacyActionView_Expansion1.lua:157-172.
-- Validation can add the other player's reciprocal clause. It must never
-- silently turn white peace / alliance into a concession of gold or cities.
if not subtype then print('ERR:AGREEMENT_UNAVAILABLE'); print('---END---'); return end
DealManager.ClearWorkingDeal(DealDirection.OUTGOING, me, target)
local deal=DealManager.GetWorkingDeal(DealDirection.OUTGOING, me, target)
if not deal then print('ERR:NO_DEAL_OBJECT'); print('---END---'); return end
local item=deal:AddItemOfType(DealItemTypes.AGREEMENTS,me)
if not item then print('ERR:INCOMPLETE_DEAL'); print('---END---'); return end
item:SetSubType(subtype)
if hash then item:SetValueType(hash) end
item:SetLocked(true)
deal:Validate()
local sides={}
for it in deal:Items() do
    local from=it:GetFromPlayerID()
    if (from~=me and from~=target) or sides[from] or it:GetType()~=DealItemTypes.AGREEMENTS
        or it:GetSubType()~=subtype or (hash and it:GetValueType()~=hash) then
        print('ERR:UNEXPECTED_AGREEMENT_TERMS'); print('---END---'); return
    end
    sides[from]=true
end
if not sides[me] or (action=='PEACE' and not sides[target]) or not deal:IsValid() then
    print('ERR:INVALID_AGREEMENT_DEAL'); print('---END---'); return
end
local valid,original=pcall(terms,deal)
if not valid or not original or original=='' then print('ERR:TERMS_UNAVAILABLE|Not sent'); print('---END---'); return end
local receipt=beginReceipt(action,'relation',hash and 'ALLIANCE' or 'PEACE')
if not receipt then return end
DiplomacyManager.RequestSession(me, target, 'MAKE_DEAL')
local sid=DiplomacyManager.FindOpenSessionID(me,target)
if not sid or sid<0 then
    receipt.phase='SESSION_ONLY'; print('ERR:SESSION_UNAVAILABLE|No agreement sent'); print('---END---'); return
end
DealManager.SendWorkingDeal(DealProposalAction.PROPOSED, me, target)
receipt.phase='PROPOSED'
if DiplomacyManager.FindOpenSessionID(me,target)==sid then
    local incoming=probe(function() return DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target) end)
    if incoming and incoming:GetItemCount()>0 then
        local known,counter=pcall(terms,incoming)
        if known and counter==original and not DealManager.HasPendingDeal(me,target) then
            DealManager.SendWorkingDeal(DealProposalAction.ACCEPTED, me, target)
            receipt.phase='ACCEPTANCE_REQUESTED'
            if DiplomacyManager.FindOpenSessionID(me,target)==sid then DiplomacyManager.CloseSession(sid) end
        else
            receipt.phase='COUNTER_PENDING'
        end
    end
end
print('OK:'..receipt.phase..'|'..action)
print('---END---')
'''


def build_form_alliance(other_player_id: int, alliance_type: str) -> str:
    """Form an alliance with another civilization (InGame context).

    alliance_type: MILITARY, RESEARCH, CULTURAL, ECONOMIC, RELIGIOUS
    """
    alliance_key = f"ALLIANCE_{alliance_type.upper()}"
    if alliance_type.upper() not in {'MILITARY', 'RESEARCH', 'CULTURAL', 'ECONOMIC', 'RELIGIOUS'}:
        raise ValueError('unknown alliance type')
    return f"""
local me = Game.GetLocalPlayer()
local target = {other_player_id}
local pDiplo = Players[me]:GetDiplomacy()
if pDiplo:HasMet(target) ~= true then {_bail("ERR:NOT_MET|Have not met this civilization")} end
if not Players[target] or not Players[target]:IsAlive() then {_bail("ERR:INVALID_PLAYER|Player not found")} end
if pDiplo:IsAtWarWith(target) then {_bail("ERR:AT_WAR|Cannot ally while at war")} end
{_RECORD}
local state,kind=relation(target)
if kind and kind~='NONE' then {_bail("ERR:ALREADY_ALLIED|Already in an alliance")} end
if not state or not kind then {_bail('ERR:UNKNOWN_RELATION|Check get_diplomacy')} end
if state~='DIPLO_STATE_DECLARED_FRIEND' then {_bail("ERR:NOT_FRIENDS|Must be declared friends first")} end
local row=GameInfo.Alliances['{alliance_key}']
local hash=probe(function() return DB.MakeHash('{alliance_key}') end)
if not row or not hash or (row.Hash~=nil and row.Hash~=hash) then {_bail('ERR:ALLIANCE_TYPE_UNAVAILABLE')} end
local hasDiploService = false
pcall(function()
    local civic = GameInfo.Civics["CIVIC_DIPLOMATIC_SERVICE"]
    if civic then hasDiploService = Players[me]:GetCulture():HasCivic(civic.Index) end
end)
if not hasDiploService then {_bail("ERR:NO_CIVIC|Diplomatic Service civic required for alliances")} end
{_DEAL_GUARD}
local action,subtype='{alliance_key}',DealAgreementTypes.ALLIANCE
{_AGREEMENT_REQUEST}
"""


def build_propose_peace(other_player_id: int) -> str:
    """Propose white peace to a civilization we're at war with (InGame context).

    Official MAKE_DEAL session with a locked, validated MAKE_PEACE agreement.
    Do not decline a counter or close another encounter as part of verification.
    """
    return f"""
local me = Game.GetLocalPlayer()
local target = {other_player_id}
local pDiplo = Players[me]:GetDiplomacy()
if pDiplo:HasMet(target) ~= true then {_bail("ERR:NOT_MET|Have not met this civilization")} end
if not pDiplo:IsAtWarWith(target) then {_bail("ERR:NOT_AT_WAR|Not at war with player " + str(other_player_id))} end
local canPeace = pDiplo:CanMakePeaceWith(target)
if not canPeace then {_bail("ERR:CANNOT_MAKE_PEACE|10-turn war cooldown or other restriction")} end
{_DEAL_GUARD}
{_RECORD}
local action,subtype,hash='PEACE',DealAgreementTypes.MAKE_PEACE,nil
{_AGREEMENT_REQUEST}
"""


def build_check_war_state(other_player_id: int) -> str:
    """Check if we're still at war with a player (InGame context)."""
    return f"""
local me = Game.GetLocalPlayer()
if Players[me]:GetDiplomacy():HasMet({other_player_id}) ~= true then {_bail('ERR:NOT_MET|Have not met this civilization')} end
local atWar = Players[me]:GetDiplomacy():IsAtWarWith({other_player_id})
print(atWar and "AT_WAR" or "AT_PEACE")
print("{SENTINEL}")
"""


def parse_diplomacy_response(lines: list[str]) -> list[CivInfo]:
    civs: dict[int, CivInfo] = {}
    for line in lines:
        if line.startswith("CIV|"):
            parts = line.split("|")
            if len(parts) < 13:
                continue
            pid = int(parts[1])
            total_score = 0  # will sum modifiers below
            civs[pid] = CivInfo(
                player_id=pid,
                civ_name=parts[2],
                leader_name=parts[3],
                has_met=parts[4] == "1",
                is_at_war=parts[5] == "1",
                diplomatic_state=parts[6],
                grievances=int(parts[7]),
                access_level=int(parts[8]),
                has_delegation=parts[9] == "1",
                has_embassy=parts[10] == "1",
                they_have_delegation=parts[11] == "1",
                they_have_embassy=parts[12] == "1",
                modifiers=[],
                available_actions=[],
            )
        elif line.startswith("MOD|"):
            parts = line.split("|")
            if len(parts) >= 4:
                pid = int(parts[1])
                if pid in civs:
                    civs[pid].modifiers.append(
                        DiplomacyModifier(
                            score=int(parts[2]),
                            text=parts[3],
                        )
                    )
                    civs[pid].relationship_score += int(parts[2])
        elif line.startswith("ALLIANCE|"):
            parts = line.split("|")
            if len(parts) >= 3:
                pid = int(parts[1])
                if pid in civs:
                    civs[pid].alliance_type = parts[2]
                    if len(parts) >= 5 and parts[4].isdigit():
                        civs[pid].alliance_turns_left = int(parts[4])
                    if len(parts) >= 4:
                        try:
                            civs[pid].alliance_level = int(parts[3])
                        except ValueError:
                            pass
        elif line.startswith('DIPLO_READ|'):
            parts = line.split('|', 3)
            if len(parts)==4 and parts[1].isdigit() and (civ:=civs.get(int(parts[1]))):
                if civ.relationship_receipt:
                    civ.relationship_receipt += '\n    '
                civ.relationship_receipt += f'ticket={parts[2]} {parts[3]}'
        elif line.startswith("MILITARY|"):
            parts = line.split("|")
            if len(parts) >= 4:
                pid = int(parts[1])
                if pid in civs:
                    try:
                        civs[pid].military_strength = int(parts[2])
                        civs[pid]._our_military = int(parts[3])  # type: ignore[attr-defined]
                    except ValueError:
                        pass
        elif line.startswith("ECITY|"):
            parts = line.split("|")
            if len(parts) >= 9:
                pid = int(parts[1])
                if pid in civs:
                    xy = parts[3].split(",")
                    try:
                        vc = VisibleCity(
                            name=parts[2],
                            x=int(xy[0]),
                            y=int(xy[1]),
                            population=int(parts[4]),
                            loyalty=float(parts[5]),
                            loyalty_per_turn=float(parts[6]),
                            has_walls=int(parts[7]) > 0,
                            defense_strength=int(parts[8]),
                        )
                        civs[pid].visible_cities.append(vc)
                    except (ValueError, IndexError):
                        pass
        elif line.startswith("CIVCITIES|"):
            parts = line.split("|")
            if len(parts) >= 3:
                pid = int(parts[1])
                if pid in civs:
                    civs[pid].num_cities = int(parts[2])
        elif line.startswith("ACTIONS|"):
            parts = line.split("|")
            if len(parts) >= 3:
                pid = int(parts[1])
                if pid in civs:
                    civs[pid].available_actions = parts[2].split(",")
        elif line.startswith("AGENDA|"):
            parts = line.split("|")
            if len(parts) >= 5:
                pid = int(parts[1])
                if pid in civs:
                    civs[pid].agendas.append(
                        AgendaInfo(
                            category=parts[2],
                            name=parts[3],
                            description=parts[4],
                        )
                    )
        elif line.startswith("PACT|"):
            parts = line.split("|")
            if len(parts) == 3:
                # PACT|pid|DEFENSIVE — pact between us and pid
                pid = int(parts[1])
                if pid in civs:
                    # Mark that this civ has a defensive pact (with us)
                    pass  # We don't track pacts with us specially
            elif len(parts) == 4:
                # PACT|pid1|pid2|DEFENSIVE — third-party pact
                pid1, pid2 = int(parts[1]), int(parts[2])
                if pid1 in civs:
                    civs[pid1].defensive_pacts.append(pid2)
                if pid2 in civs:
                    civs[pid2].defensive_pacts.append(pid1)
    return list(civs.values())


def parse_diplomacy_sessions(lines: list[str]) -> list[DiplomacySession]:
    """Parse open diplomacy session output."""
    sessions = []
    for line in lines:
        if line == "NONE":
            break
        if line.startswith("SESSION|"):
            parts = line.split("|")
            if len(parts) >= 5:
                sessions.append(
                    DiplomacySession(
                        session_id=int(parts[1]),
                        other_player_id=int(parts[2]),
                        other_civ_name=parts[3],
                        other_leader_name=parts[4],
                        choices=[],
                        dialogue_text=parts[5] if len(parts) > 5 else "",
                        reason_text=parts[6] if len(parts) > 6 else "",
                        buttons=parts[7] if len(parts) > 7 else "",
                        is_at_war=parts[8] == "1" if len(parts) > 8 else False,
                    )
                )
        elif line.startswith("DEAL_ITEM|") and sessions:
            # DEAL_ITEM|playerID|fromTag|typeName|itemName|amount|duration
            parts = line.split("|")
            if len(parts) >= 5:
                from_tag = parts[2]  # "THEM" or "US"
                item_name = parts[4]
                amount = int(parts[5]) if len(parts) > 5 else 0
                duration = int(parts[6]) if len(parts) > 6 else 0
                dur_str = f" ({duration} turns)" if duration > 0 else ""
                amt_str = f" x{amount}" if amount > 0 else ""
                entry = f"{'They offer' if from_tag == 'THEM' else 'You offer'}: {item_name}{amt_str}{dur_str}"
                s = sessions[-1]
                s.deal_summary = (
                    (s.deal_summary + "; " + entry) if s.deal_summary else entry
                )
    return sessions


def parse_pending_deals_response(lines: list[str]) -> list[PendingDeal]:
    """Parse DEAL| and ITEM| lines from build_pending_deals_query."""
    deals: dict[int, PendingDeal] = {}
    for line in lines:
        if line.startswith("DEAL|"):
            parts = line.split("|")
            if len(parts) >= 4:
                pid = int(parts[1])
                deals[pid] = PendingDeal(
                    other_player_id=pid,
                    other_player_name=parts[2],
                    other_leader_name=parts[3],
                )
        elif line.startswith("ITEM|"):
            parts = line.split("|")
            if len(parts) >= 7:
                pid = int(parts[1])
                if pid not in deals:
                    continue
                is_from_us = parts[2] == "US"
                item = DealItem(
                    from_player_id=-1 if is_from_us else pid,
                    from_player_name="Us"
                    if is_from_us
                    else deals[pid].other_player_name,
                    item_type=parts[3],
                    name=parts[4],
                    amount=int(parts[5]),
                    duration=int(parts[6]),
                    is_from_us=is_from_us,
                )
                if is_from_us:
                    deals[pid].items_from_us.append(item)
                else:
                    deals[pid].items_from_them.append(item)
    return list(deals.values())
