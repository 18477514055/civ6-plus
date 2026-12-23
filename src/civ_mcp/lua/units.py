"""Units domain — Lua builders and parsers."""

from __future__ import annotations

import asyncio

from civ_mcp.lua._helpers import (
    _LUA_RES_VISIBLE,
    SENTINEL,
    _bail,
    _bail_lua,
    _lua_get_unit,
    _lua_get_unit_gamecore,
    _lua_owned_unit,
)
from civ_mcp.lua.models import (
    BuilderInfo,
    BuilderTask,
    CombatEstimate,
    PathingEstimate,
    ThreatInfo,
    UnitInfo,
)

# Shared with city actions. Visibility must be affirmative, not merely truthy:
# a missing API, an error, or a non-boolean response grants no read access.
_LUA_VIEW = """
local viewer = Game.GetLocalPlayer()
local vis = PlayersVisibility and PlayersVisibility[viewer]
local function seenPlot(x, y)
    if not vis or x < 0 or y < 0 then return false end
    local ok, shown = pcall(function() return vis:IsVisible(x, y) end)
    return ok and shown == true
end
local function seenUnit(u)
    local ok, shown = pcall(function() return vis:IsUnitVisible(u) end)
    return ok and shown == true
end
local function knownOwner(pid)
    if pid == viewer or pid == 63 then return true end
    local ok, met = pcall(function() return Players[viewer]:GetDiplomacy():HasMet(pid) end)
    return ok and met == true
end
"""

_LUA_VISIBLE_UNITS = _LUA_VIEW + """
local function readStack(x, y)
    local result = {}
    if Map.GetUnitsAt then
        local stack = Map.GetUnitsAt(x, y)
        if stack then
            for u in stack:Units() do
                if seenUnit(u) then result[#result+1] = u end
            end
        end
    elseif Units and Units.GetUnitsInPlotLayerID and MapLayers then
        for _, u in pairs(Units.GetUnitsInPlotLayerID(x, y, MapLayers.ANY) or {}) do
            if seenUnit(u) then result[#result+1] = u end
        end
    end
    return result
end
local function visibleUnitsAt(x, y)
    if not seenPlot(x, y) then return {} end
    -- If the stack accessor is unavailable, still allow a plain MOVE_TO.
    local ok, units = pcall(readStack, x, y)
    return ok and units or {}
end
"""

_LUA_RESOURCE_CHECK = """
local pTech
pcall(function() pTech = Players[viewer]:GetTechs() end)
""" + _LUA_RES_VISIBLE + """
local function visibleResource(plot)
    local ok, idx = pcall(function() return plot:GetResourceType() end)
    if ok and type(idx) == 'number' and idx >= 0 and resVisible(GameInfo.Resources[idx]) then return idx end
    return -1
end
"""


def build_units_query() -> str:
    """InGame context: lists all units with upgrade and builder improvement info."""
    return _LUA_VISIBLE_UNITS + """
local id = Game.GetLocalPlayer()
for i, u in Players[id]:GetUnits():Members() do
    local x, y = u:GetX(), u:GetY()
    if x ~= -9999 then
        local uid = u:GetID()
        local entry = GameInfo.Units[u:GetType()]
        local ut = entry and entry.UnitType or "UNKNOWN"
        local nm = Locale.Lookup(u:GetName())
        local cs = entry and entry.Combat or 0
        local rs = entry and entry.RangedCombat or 0
        local charges = u:GetBuildCharges() or 0
        local gp = u:GetGreatPerson()
        if gp then
            local ok_gp, gp_charges = pcall(function() return gp:GetActionCharges() end)
            if ok_gp and gp_charges and gp_charges > 0 then charges = gp_charges end
            -- A definition's initial charges are not the current remainder.
        end
        if charges == 0 then
            local ok_sp, sp = pcall(function() return u:GetSpreadCharges() end)
            if ok_sp and sp and sp > 0 then charges = sp end
        end
        local relName = ""
        local ok_r, rIdx = pcall(function() return u:GetReligionType() end)
        if ok_r and rIdx and rIdx >= 0 then
            for row in GameInfo.Religions() do
                if row.Index == rIdx then relName = row.ReligionType; break end
            end
        end
        -- Scan for attackable enemies if unit has moves
        local targets = ""
        if u:GetMovesRemaining() > 0 and (cs > 0 or rs > 0) then
            local rng = (rs > 0) and (entry and entry.Range or 1) or 1
            local tgtList = {}
            for dy = -rng, rng do
                for dx = -rng, rng do
                    local tx, ty = x + dx, y + dy
                    local d = Map.GetPlotDistance(x, y, tx, ty)
                    if d >= 1 and d <= rng then
                        for _, other in ipairs(visibleUnitsAt(tx, ty)) do
                            local otherOwner = other:GetOwner()
                            if otherOwner ~= id and (otherOwner == 63 or Players[id]:GetDiplomacy():IsAtWarWith(otherOwner)) then
                                -- Verify line of sight for ranged units beyond melee distance.
                                local losOK = true
                                if rs > 0 and d > 1 then
                                    local lp = {}
                                    lp[UnitOperationTypes.PARAM_X] = tx
                                    lp[UnitOperationTypes.PARAM_Y] = ty
                                    losOK = UnitManager.CanStartOperation(u, UnitOperationTypes.RANGE_ATTACK, nil, lp)
                                end
                                if losOK then
                                    local eInfo = GameInfo.Units[other:GetType()]
                                    local eName = eInfo and eInfo.UnitType or "UNKNOWN"
                                    local eHP = other:GetMaxDamage() - other:GetDamage()
                                    table.insert(tgtList, eName .. "@" .. tx .. "," .. ty .. "(" .. eHP .. "hp)")
                                end
                            end
                        end
                    end
                end
            end
            if #tgtList > 0 then targets = table.concat(tgtList, ";") end
        end
        local promo = "0"
        pcall(function()
            local can,r=UnitManager.CanStartCommand(u,UnitCommandTypes.PROMOTE,true,true)
            if can and r and next(r[UnitCommandResults.PROMOTIONS] or {}) then promo='1' end
        end)
        -- Upgrade info (InGame only: CanStartCommand)
        local canUp, upName, upCost = "0", "", "0"
        local ok1, _ = pcall(function()
            if UnitManager.CanStartCommand(u, UnitCommandTypes.UPGRADE, nil, true) then
                canUp = "1"
                local c2 = u:GetUpgradeCost()
                if c2 then upCost = tostring(c2) end
                if entry and entry.UpgradeUnitCollection then
                    for _, row in ipairs(entry.UpgradeUnitCollection) do
                        if row.UpgradeUnit then upName = row.UpgradeUnit end
                        break
                    end
                end
            end
        end)
        -- Let the engine list improvements, including unique ones and companies.
        local validImps = ""
        if u:GetMovesRemaining()>0 then
            pcall(function()
                local params={[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y}
                local ok,r=UnitManager.CanStartOperation(u,UnitOperationTypes.BUILD_IMPROVEMENT,nil,params,true)
                if not ok then return end
                local impList={}
                for _,idx in ipairs(r[UnitOperationResults.IMPROVEMENTS] or {}) do
                    local row=GameInfo.Improvements[idx]
                    if row then impList[#impList+1]=row.ImprovementType end
                end
                validImps=table.concat(impList,';')
            end)
        end
        -- Military Engineer advisor (BUILD_ROUTE + fort/airstrip)
        if ut == "UNIT_MILITARY_ENGINEER" and u:GetMovesRemaining() > 0 then
            local meList = {}
            pcall(function()
                local opRow = GameInfo.UnitOperations["UNITOPERATION_BUILD_ROUTE"]
                if opRow then
                    local rp = {}
                    rp[UnitOperationTypes.PARAM_X] = x
                    rp[UnitOperationTypes.PARAM_Y] = y
                    if UnitManager.CanStartOperation(u, opRow.Hash, nil, rp) then
                        table.insert(meList, "BUILD_ROUTE")
                    end
                end
            end)
            if validImps~='' then table.insert(meList,validImps) end
            if #meList > 0 then validImps = table.concat(meList, ";") end
        end
        print(uid .. "|" .. (uid % 65536) .. "|" .. nm .. "|" .. ut .. "|" .. x .. "," .. y .. "|" .. u:GetMovesRemaining() .. "/" .. u:GetMaxMoves() .. "|" .. (u:GetMaxDamage() - u:GetDamage()) .. "/" .. u:GetMaxDamage() .. "|" .. cs .. "|" .. rs .. "|" .. charges .. "|" .. targets .. "|" .. promo .. "|" .. canUp .. "|" .. upName .. "|" .. upCost .. "|" .. validImps .. "|" .. relName)
    end
end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_move_unit(unit_index: int, target_x: int, target_y: int) -> str:
    return f"""
{_lua_get_unit(unit_index)}
{_LUA_VISIBLE_UNITS}
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Unit has no movement points remaining this turn. Use skip or wait until next turn.")}
end
if not UnitManager.CanStartOperation(unit, UnitOperationTypes.MOVE_TO, nil, true) then
    {_bail("ERR:CANNOT_MOVE|Unit cannot move (invalid state)")}
end
-- Pre-check: stacking conflict at target tile
local unitInfo = GameInfo.Units[unit:GetType()]
local isCivilian = (unitInfo and unitInfo.FormationClass == "FORMATION_CLASS_CIVILIAN")
-- A move into fog is still a normal MOVE_TO, never an occupancy probe.
local hasHostile = false
for _, other in ipairs(visibleUnitsAt({target_x}, {target_y})) do
    local owner = other:GetOwner()
    if owner == me then
        local otherInfo = GameInfo.Units[other:GetType()]
        local otherCivilian = (otherInfo and otherInfo.FormationClass == "FORMATION_CLASS_CIVILIAN")
        if isCivilian == otherCivilian then
            local otherName = otherInfo and otherInfo.UnitType or "unit"
            {_bail_lua(f'"ERR:STACKING_CONFLICT|Friendly " .. otherName .. " already on ({target_x},{target_y}). Cannot stack same formation class."')}
        end
    elseif owner == 63 or Players[me]:GetDiplomacy():IsAtWarWith(owner) then
        hasHostile = true
    end
end
local fromX, fromY = unit:GetX(), unit:GetY()
local params = {{}}
params[UnitOperationTypes.PARAM_X] = {target_x}
params[UnitOperationTypes.PARAM_Y] = {target_y}
-- Add ATTACK modifier if hostile unit on target tile (needed for civilian capture)
if hasHostile then
    params[UnitOperationTypes.PARAM_MODIFIERS] = UnitOperationMoveModifiers.ATTACK
end
UnitManager.RequestOperation(unit, UnitOperationTypes.MOVE_TO, params)
local tag = hasHostile and "OK:CAPTURE_MOVE|" or "OK:MOVING_TO|"
print(tag .. {target_x} .. "," .. {target_y} .. "|from:" .. fromX .. "," .. fromY)
print("{SENTINEL}")
"""


def build_unit_position_query(
    unit_index: int,
    move_target_x: int | None = None,
    move_target_y: int | None = None,
) -> str:
    """GameCore: read a unit's current position.

    When *move_target_x/y* are provided, also diagnoses why a blocked move
    failed (water, mountain, foreign border) so the caller doesn't need a
    second round-trip.
    """
    diag_block = ""
    if move_target_x is not None and move_target_y is not None:
        diag_block = f"""
-- Diagnose blocked move target
{_LUA_VIEW}
pcall(function()
    if not seenPlot({move_target_x}, {move_target_y}) then
        print("DIAG|UNKNOWN|target not currently visible"); return
    end
    local plot = Map.GetPlot({move_target_x}, {move_target_y})
    if not plot then print("DIAG|UNKNOWN|tile does not exist"); return end
    if plot:IsWater() then
        local hasShip = false
        pcall(function()
            local tech = GameInfo.Technologies["TECH_SHIPBUILDING"]
            if tech then hasShip = Players[me]:GetTechs():HasTech(tech.Index) end
        end)
        if hasShip then print("DIAG|WATER_OK|water tile (can embark)")
        else print("DIAG|WATER|water tile - land units need Shipbuilding tech to embark") end
    elseif plot:IsMountain() then
        print("DIAG|MOUNTAIN|impassable mountain")
    elseif plot:IsImpassable() then
        print("DIAG|IMPASSABLE|impassable terrain (ice or natural wonder)")
    else
        local owner = plot:GetOwner()
        if owner >= 0 and owner ~= me then
            if not knownOwner(owner) then print("DIAG|UNKNOWN|foreign territory"); return end
            local atWar = false
            pcall(function() atWar = Players[me]:GetDiplomacy():IsAtWarWith(owner) end)
            if atWar then
                print("DIAG|UNKNOWN|tile is enemy territory but movement still blocked - check path")
            else
                local civName = "player " .. owner
                pcall(function()
                    local cfg = PlayerConfigurations[owner]
                    civName = cfg and Locale.Lookup(cfg:GetCivilizationShortDescription()) or civName
                end)
                local isMajor = true
                pcall(function() isMajor = Players[owner]:IsMajor() end)
                if isMajor then
                    print("DIAG|BORDER|foreign territory (" .. civName .. ") - need Open Borders via propose_trade")
                else
                    print("DIAG|BORDER_CS|city-state territory (" .. civName .. ") - need suzerainty or Open Borders")
                end
            end
        else
            print("DIAG|UNKNOWN|tile appears passable - path may be blocked by intermediate tiles")
        end
    end
end)
"""
    return f"""
local me = Game.GetLocalPlayer()
local u = Players[me]:GetUnits():FindID({unit_index})
if u then print("POS|" .. u:GetX() .. "|" .. u:GetY()) else print("POS|GONE") end
{diag_block}print("{SENTINEL}")
"""


def build_attack_unit(unit_index: int, target_x: int, target_y: int) -> str:
    return f"""
{_lua_owned_unit(unit_index)}
{_LUA_VISIBLE_UNITS}
if not seenPlot({target_x}, {target_y}) then {_bail('ERR:TARGET_NOT_VISIBLE')} end
local ux, uy = unit:GetX(), unit:GetY()
local dist = Map.GetPlotDistance(ux, uy, {target_x}, {target_y})
-- Find hostile unit on target tile (prefer military over civilian)
local enemy = nil
local enemyName = "unknown"
do
    local fallback = nil
    local fallbackName = "unknown"
    for _, other in ipairs(visibleUnitsAt({target_x}, {target_y})) do
        if other:GetOwner() ~= me then
            local eInfo = GameInfo.Units[other:GetType()]
            local eName = eInfo and eInfo.UnitType or "UNKNOWN"
            local eCombat = eInfo and eInfo.Combat or 0
            if eCombat > 0 then
                enemy = other
                enemyName = eName
                break
            elseif fallback == nil then
                fallback = other
                fallbackName = eName
            end
        end
    end
    if enemy == nil and fallback then enemy = fallback; enemyName = fallbackName end
end
if enemy == nil then
    {_bail(f"ERR:NO_ENEMY|No hostile unit at ({target_x},{target_y})")}
end
-- Check diplomatic status — can only attack units you're at war with (barbarians always attackable)
local enemyOwner = enemy:GetOwner()
if not knownOwner(enemyOwner) then {_bail('ERR:TARGET_OWNER_UNKNOWN')} end
if enemyOwner ~= 63 then
    local pDiplo = Players[me]:GetDiplomacy()
    if pDiplo:IsAtWarWith(enemyOwner)~=true then
        local ownerCfg = knownOwner(enemyOwner) and PlayerConfigurations[enemyOwner]
        local ownerName = ownerCfg and Locale.Lookup(ownerCfg:GetCivilizationDescription()) or "another player"
        {_bail_lua('"ERR:NOT_AT_WAR|Cannot attack " .. enemyName .. " — you are at peace with " .. ownerName .. ". Declare war first or target a different unit."')}
    end
end
local enemyHP = enemy:GetMaxDamage() - enemy:GetDamage()
local enemyMaxHP = enemy:GetMaxDamage()
local myHP = unit:GetMaxDamage() - unit:GetDamage()
local targetBefore='TARGET_BEFORE|'..enemyOwner..'|'..enemy:GetID()..'|'..enemyHP
local actorBefore='ACTOR_BEFORE|'..me..'|'..unit:GetID()..'|'..ux..'|'..uy..'|'..myHP
local function evidence()print(targetBefore);print(actorBefore)end
local params = {{}}
params[UnitOperationTypes.PARAM_X] = {target_x}
params[UnitOperationTypes.PARAM_Y] = {target_y}
-- Determine attack type
local unitInfo = GameInfo.Units[unit:GetType()]
local isRanged = UnitManager.CanStartOperation(unit, UnitOperationTypes.RANGE_ATTACK, nil, true)==true
local isAir = (not isRanged) and UnitManager.CanStartOperation(unit, UnitOperationTypes.AIR_ATTACK, nil, params)==true
if isRanged then
    if unit:GetMovesRemaining() <= 0 then
        {_bail("ERR:NO_MOVES|Unit has no movement points for ranged attack. Ranged attacks require movement. Move and attack on separate turns, or attack before moving.")}
    end
    local rng = unitInfo and unitInfo.Range or 1
    if dist > rng then
        {_bail_lua('"ERR:OUT_OF_RANGE|Target at distance " .. dist .. " but range is " .. rng .. ". Move closer first."')}
    end
    -- LOS check: CanStartOperation with target params is authoritative;
    -- GetOperationTargets returns empty for some valid targets (naval units, etc.)
    local losParams = {{}}
    losParams[UnitOperationTypes.PARAM_X] = {target_x}
    losParams[UnitOperationTypes.PARAM_Y] = {target_y}
    local canRanged = UnitManager.CanStartOperation(unit, UnitOperationTypes.RANGE_ATTACK, nil, losParams)
    if canRanged==true then
        UnitManager.RequestOperation(unit, UnitOperationTypes.RANGE_ATTACK, params)
        print("OK:RANGE_ATTACK|target:" .. enemyName .. " at ({target_x},{target_y})|pre_hp:" .. enemyHP .. "/" .. enemyMaxHP .. "|your HP:" .. myHP .. "|range:" .. rng .. " dist:" .. dist)
        evidence()
        print("{SENTINEL}"); return
    else
        {_bail_lua(f'"ERR:NO_LOS|Cannot ranged-attack target at ({target_x},{target_y}) from (" .. ux .. "," .. uy .. "). LOS blocked or unit already attacked this turn."')}
    end
end
if isAir then
    -- Air units (jet bombers, jet fighters, bombers, fighters): use AIR_ATTACK operation.
    -- Combat resolves asynchronously in the UI so post-combat HP reads may be stale.
    local rng = unitInfo and unitInfo.Range or 1
    if dist > rng then
        {_bail_lua('"ERR:OUT_OF_RANGE|Target at distance " .. dist .. " but air range is " .. rng .. ". Rebase closer first."')}
    end
    UnitManager.RequestOperation(unit, UnitOperationTypes.AIR_ATTACK, params)
    print("OK:AIR_ATTACK|target:" .. enemyName .. " at ({target_x},{target_y})|pre_hp:" .. enemyHP .. "/" .. enemyMaxHP .. "|bomber HP:" .. myHP .. "|range:" .. rng .. " dist:" .. dist)
    evidence()
else
    -- An attack is not a multi-turn MOVE_TO. Require adjacency and the engine check.
    local myCS = unitInfo and unitInfo.Combat or 0
    -- Movement check for the melee command.
    if unit:GetMovesRemaining() <= 0 then
        {_bail("ERR:NO_MOVES|Unit has no movement points for melee attack. Melee requires movement to close distance. Wait until next turn.")}
    end
    -- ZOC check: if unit entered enemy ZOC this turn, it cannot attack until next turn.
    -- CanStartOperation returns true but RequestOperation silently queues for next turn.
    if unit:HasMovedIntoZOC() then
        {_bail_lua('"ERR:ZOC|Unit entered Zone of Control this turn — cannot attack until next turn. End turn and attack from current position next turn."')}
    end
    params[UnitOperationTypes.PARAM_MODIFIERS] = UnitOperationMoveModifiers.ATTACK
    if dist~=1 or UnitManager.CanStartOperation(unit, UnitOperationTypes.MOVE_TO, nil, params)~=true then
        {_bail_lua('"ERR:ATTACK_BLOCKED|Cannot attack " .. enemyName .. " at ({target_x},{target_y}) (map dist=" .. dist .. "). Unit not adjacent or blocked by popup/diplomacy."')}
    end
    UnitManager.RequestOperation(unit, UnitOperationTypes.MOVE_TO, params)
    print("OK:MELEE_ATTACK|target:"..enemyName.." at ({target_x},{target_y})|enemy HP:"..enemyHP.." -> UNKNOWN|your HP:"..myHP.." CS:"..myCS)
    evidence()
end
print("{SENTINEL}")
"""


def build_attack_followup_query(target_x: int, target_y: int, *, identify=False, actor_id=None) -> str:
    """InGame context: get actual HP of units at target tile after combat.

    Also checks for city defenses (walls/garrison) at the target — when
    attacking a walled city, damage goes to walls first so the garrison
    unit's HP stays unchanged even though the attack succeeded.

    Runs in InGame context because enemy city district APIs
    (GetDistricts, GetMaxDamage) are not available in GameCore.
    """
    actor = '' if actor_id is None else f'''for _,v in Players[viewer]:GetUnits():Members() do
    if v:GetOwner()==viewer and v:GetID()=={int(actor_id)} then
        print('ACTOR_AFTER|'..viewer..'|'..v:GetID()..'|'..v:GetX()..'|'..v:GetY()..'|'..(v:GetMaxDamage()-v:GetDamage()))
    end
end'''
    return f"""
{_LUA_VISIBLE_UNITS}
{actor}
if not seenPlot({target_x}, {target_y}) then {_bail('ERR:TARGET_NOT_VISIBLE')} end
local found = false
for _, u in ipairs(visibleUnitsAt({target_x}, {target_y})) do
    local owner = u:GetOwner()
    if knownOwner(owner) then
        local hp = u:GetMaxDamage() - u:GetDamage()
        local entry = GameInfo.Units[u:GetType()]
        local name = entry and entry.UnitType or "UNKNOWN"
        print("UNIT|" .. name .. "|" .. hp .. "/" .. u:GetMaxDamage() .. "|owner:" .. owner)
        {'''print('TARGET_AFTER|'..owner..'|'..u:GetID()..'|'..hp)''' if identify else ''}
        found = true
    end
end
pcall(function()
    local c = Cities.GetCityInPlot({target_x}, {target_y})
    if not c then return end
    local ccIdx = GameInfo.Districts["DISTRICT_CITY_CENTER"].Index
    local d = c:GetDistricts():GetDistrict(ccIdx)
    if not d then return end
    local wMax = d:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) or 0
    local wHP = wMax - (d:GetDamage(DefenseTypes.DISTRICT_OUTER) or 0)
    local gMax = d:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON) or 0
    local gHP = gMax - (d:GetDamage(DefenseTypes.DISTRICT_GARRISON) or 0)
    if wMax > 0 or gMax > 0 then
        print("CITY_DEF|wall:" .. wHP .. "/" .. wMax .. "|garrison:" .. gHP .. "/" .. gMax)
    end
end)
if not found then print("EMPTY") end
print("{SENTINEL}")
"""


async def verify_attack(conn, lines, result, x, y):
    """Report same-owner/id deltas only. Sight loss and estimates are not kills."""
    def records(rows, tag):
        return [tuple(map(int,v.split('|')[1:])) for v in rows if v.startswith(tag+'|')]

    detail = ''
    try:
        (target,) = records(lines, 'TARGET_BEFORE')
        actors = records(lines, 'ACTOR_BEFORE')
        query = build_attack_followup_query(x,y,identify=True,actor_id=actors[0][1] if actors else None)
        for delay in (.18,.3,.5):
            await asyncio.sleep(delay)
            rows = await conn.execute_write(query)
            detail = ''
            if actors:
                (actor,) = actors
                found = next((v for v in records(rows,'ACTOR_AFTER') if v[:2]==actor[:2]),None)
                detail = f' | actor {actor[1]} (x,y,hp): {actor[2:]} -> {found[2:] if found else "unknown"}'
            hp = next((v[2] for v in records(rows,'TARGET_AFTER') if v[:2]==target[:2]),None)
            detail += f' | target {target[0]}:{target[1]} hp: {target[2]} -> {hp if hp is not None else "unknown"}'
            if hp is not None and hp < target[2]:
                return result + detail + ' | DAMAGE_OBSERVED'
    except Exception:
        pass
    return f'OUTCOME_UNKNOWN: {result}{detail}; verify visible state. Do not resend.'


def parse_blocked_diagnostic(lines: list[str]) -> str:
    """Extract human-readable block reason from diagnostic Lua output."""
    for line in lines:
        if line.startswith("DIAG|"):
            parts = line.split("|", 2)
            if len(parts) >= 3:
                return parts[2]
    return "unit did not move — impassable terrain, border, or no path"


def build_combat_estimate_query(unit_index: int, target_x: int, target_y: int) -> str:
    """InGame context: gather combat stats for damage estimation (no attack executed).

    Includes: base CS, promotions, fortification, terrain (hills, forest/jungle),
    river crossing, flanking bonus, and support bonus.
    """
    return f"""
{_lua_owned_unit(unit_index)}
{_LUA_VISIBLE_UNITS}
if not seenPlot({target_x}, {target_y}) then {_bail('ERR:TARGET_NOT_VISIBLE')} end
local ux, uy = unit:GetX(), unit:GetY()
local dist = Map.GetPlotDistance(ux, uy, {target_x}, {target_y})
local unitInfo = GameInfo.Units[unit:GetType()]
local attType = unitInfo and unitInfo.UnitType or "UNKNOWN"
local attCS = unitInfo and unitInfo.Combat or 0
local attRS = unitInfo and unitInfo.RangedCombat or 0
local isRanged = attRS > 0 and dist > 1
local effAttCS = isRanged and attRS or attCS
-- Find defender
local enemy = nil
for _, other in ipairs(visibleUnitsAt({target_x}, {target_y})) do
    if other:GetOwner() ~= me then
        local eInfo = GameInfo.Units[other:GetType()]
        local eCombat = eInfo and eInfo.Combat or 0
        if eCombat > 0 or enemy == nil then enemy = other end
        if eCombat > 0 then break end
    end
end
if enemy == nil then {_bail(f"ERR:NO_ENEMY|No hostile unit at ({target_x},{target_y})")} end
-- Check diplomatic status — estimates for units at peace are misleading
local enemyOwner = enemy:GetOwner()
if enemyOwner ~= 63 then
    local pDiplo = Players[me]:GetDiplomacy()
    if not pDiplo:IsAtWarWith(enemyOwner) then
        local ownerCfg = knownOwner(enemyOwner) and PlayerConfigurations[enemyOwner]
        local ownerName = ownerCfg and Locale.Lookup(ownerCfg:GetCivilizationDescription()) or "another player"
        local eInfo2 = GameInfo.Units[enemy:GetType()]
        local eName = eInfo2 and eInfo2.UnitType or "UNKNOWN"
        {_bail_lua('"ERR:NOT_AT_WAR|Cannot attack " .. eName .. " — you are at peace with " .. ownerName .. ". Declare war first."')}
    end
end
local eInfo = GameInfo.Units[enemy:GetType()]
local defType = eInfo and eInfo.UnitType or "UNKNOWN"
local defCS = eInfo and eInfo.Combat or 0
local enemyHP = enemy:GetMaxDamage() - enemy:GetDamage()
local myHP = unit:GetMaxDamage() - unit:GetDamage()
-- Build promotion -> CS bonus lookup table
local promoBonuses = {{}}
pcall(function()
    for pm in GameInfo.UnitPromotionModifiers() do
        local mod = GameInfo.Modifiers[pm.ModifierId]
        if mod and mod.ModifierType == "MODIFIER_UNIT_ADJUST_COMBAT_STRENGTH" then
            for arg in GameInfo.ModifierArguments() do
                if arg.ModifierId == pm.ModifierId and arg.Name == "Amount" then
                    local val = tonumber(arg.Value) or 0
                    if val ~= 0 then
                        if not promoBonuses[pm.UnitPromotionType] then
                            promoBonuses[pm.UnitPromotionType] = {{}}
                        end
                        table.insert(promoBonuses[pm.UnitPromotionType], {{
                            amount = val,
                            name = pm.ModifierId
                        }})
                    end
                end
            end
        end
    end
end)
-- Sum promotion bonuses for a unit
local function getPromoBonuses(u)
    local total = 0
    local parts = {{}}
    local exp = u:GetExperience()
    for promoType, infos in pairs(promoBonuses) do
        local promoRow = GameInfo.UnitPromotions[promoType]
        if promoRow then
            local ok, has = pcall(function() return exp:HasPromotion(promoRow.Index) end)
            if ok and has then
                for _, info in ipairs(infos) do
                    total = total + info.amount
                    local short = info.name:gsub("MODIFIER_", "")
                    table.insert(parts, short .. " " .. (info.amount > 0 and "+" or "") .. info.amount)
                end
            end
        end
    end
    return total, parts
end
-- Gather modifiers
local mods = {{}}
local defModTotal = 0
local attModTotal = 0
-- Attacker promotion bonuses
local attPromoBonus, attPromoMods = getPromoBonuses(unit)
if attPromoBonus ~= 0 then
    attModTotal = attModTotal + attPromoBonus
    for _, m in ipairs(attPromoMods) do table.insert(mods, "att " .. m) end
end
-- Defender promotion bonuses
local defPromoBonus, defPromoMods = getPromoBonuses(enemy)
if defPromoBonus ~= 0 then
    defModTotal = defModTotal + defPromoBonus
    for _, m in ipairs(defPromoMods) do table.insert(mods, "def " .. m) end
end
-- Defender fortified?
local ok1, ft = pcall(function() return enemy:GetFortifyTurns() end)
if ok1 and ft and ft > 0 then
    local bonus = math.min(ft * 3, 6)
    table.insert(mods, "fortified +" .. bonus)
    defModTotal = defModTotal + bonus
end
-- Defender on hills?
local tgtPlot = Map.GetPlot({target_x}, {target_y})
if tgtPlot and tgtPlot:IsHills() then
    table.insert(mods, "hills +3")
    defModTotal = defModTotal + 3
end
-- Forest/jungle defense bonus
if tgtPlot then
    local feat = tgtPlot:GetFeatureType()
    if feat >= 0 then
        local fInfo = GameInfo.Features[feat]
        if fInfo and (fInfo.FeatureType == "FEATURE_FOREST" or fInfo.FeatureType == "FEATURE_JUNGLE") then
            table.insert(mods, fInfo.FeatureType:gsub("FEATURE_",""):lower() .. " +3")
            defModTotal = defModTotal + 3
        end
    end
end
-- River crossing penalty (attacker crosses river for melee)
if not isRanged and tgtPlot then
    local attPlot = Map.GetPlot(ux, uy)
    if attPlot and tgtPlot:IsRiverCrossingToPlot(attPlot) then
        table.insert(mods, "river -2")
        attModTotal = attModTotal - 2
    end
end
-- Use only the six visible hex neighbors, never hidden supports or flankers.
local flankBonus, supportBonus = 0, 0
if not isRanged then
    for direction = 0, 5 do
        local adj = Map.GetAdjacentPlot({target_x}, {target_y}, direction)
        if adj then
            local ax, ay = adj:GetX(), adj:GetY()
            for _, adjU in ipairs(visibleUnitsAt(ax, ay)) do
                local adjInfo = GameInfo.Units[adjU:GetType()]
                if adjInfo and (adjInfo.Combat or 0) > 0 then
                    if adjU:GetOwner() == me and not (ax == ux and ay == uy) then
                        flankBonus = flankBonus + 2
                    elseif adjU:GetOwner() == enemyOwner then
                        supportBonus = supportBonus + 2
                    end
                end
            end
        end
    end
    if flankBonus > 0 then
        table.insert(mods, "flank +" .. flankBonus)
        attModTotal = attModTotal + flankBonus
    end
    if supportBonus > 0 then
        table.insert(mods, "support +" .. supportBonus)
        defModTotal = defModTotal + supportBonus
    end
end
local effDefCS = defCS + defModTotal
effAttCS = effAttCS + attModTotal
print("ESTIMATE|" .. attType .. "|" .. defType .. "|" .. effAttCS .. "|" .. effDefCS .. "|" .. (isRanged and "1" or "0") .. "|" .. table.concat(mods, ";") .. "|" .. myHP .. "|" .. enemyHP)
print("{SENTINEL}")
"""


def parse_combat_estimate(
    lines: list[str], att_cs: int, def_cs: int
) -> CombatEstimate | None:
    """Parse ESTIMATE line and compute damage using Civ 6 formula."""
    for line in lines:
        if line.startswith("ESTIMATE|"):
            p = line.split("|")
            if len(p) < 9:
                return None
            eff_att = int(p[3])
            eff_def = int(p[4])
            is_ranged = p[5] == "1"
            mods = [m for m in p[6].split(";") if m]
            my_hp = int(p[7])
            enemy_hp = int(p[8])
            # Civ 6 damage formula: BASE * 10^((att-def)/30)

            base_damage = 24
            if eff_att > 0 and eff_def > 0:
                dmg_to_def = base_damage * (10 ** ((eff_att - eff_def) / 30))
                dmg_to_att = (
                    base_damage * (10 ** ((eff_def - eff_att) / 30))
                    if not is_ranged
                    else 0
                )
            else:
                dmg_to_def = 0
                dmg_to_att = 0
            return CombatEstimate(
                attacker_type=p[1],
                defender_type=p[2],
                attacker_cs=eff_att,
                defender_cs=eff_def,
                is_ranged=is_ranged,
                modifiers=mods,
                est_damage_to_defender=int(round(dmg_to_def)),
                est_damage_to_attacker=int(round(dmg_to_att)),
                defender_hp=enemy_hp,
                attacker_hp=my_hp,
            )
    return None


def build_threat_scan_query() -> str:
    """InGame: scan for foreign military units visible to the player.

    Scan visible stacks, not foreign unit rosters. No arbitrary distance limit.

    Check both the plot and the individual unit for visibility.
    Reports owner, HP, combat strength, and distance from nearest friendly position.
    """
    return _LUA_VISIBLE_UNITS + """
local me = Game.GetLocalPlayer()
local pDiplo = Players[me]:GetDiplomacy()
local myPos = {}
for _, c in Players[me]:GetCities():Members() do
    table.insert(myPos, {c:GetX(), c:GetY()})
end
for _, u in Players[me]:GetUnits():Members() do
    local ux, uy = u:GetX(), u:GetY()
    if ux ~= -9999 then table.insert(myPos, {ux, uy}) end
end
local found = false
local width, height = Map.GetGridSize()
for by = 0, height - 1 do for bx = 0, width - 1 do
    for _, bu in ipairs(visibleUnitsAt(bx, by)) do
        local pid = bu:GetOwner()
        if pid ~= me and knownOwner(pid) and Players[pid] then
            local isMajor = Players[pid]:IsMajor()
            local entry = GameInfo.Units[bu:GetType()]
            local bcs = entry and entry.Combat or 0
            local brs = entry and entry.RangedCombat or 0
            if (bcs > 0 or brs > 0) and (isMajor or pid == 63 or pDiplo:IsAtWarWith(pid)) then
                local ownerName = "Barbarian"
                if pid ~= 63 then
                    local cfg = PlayerConfigurations[pid]
                    ownerName = cfg and Locale.Lookup(cfg:GetCivilizationShortDescription()) or "UNKNOWN"
                end
                local minDist = 999
                for _, pos in ipairs(myPos) do
                    local d = Map.GetPlotDistance(pos[1], pos[2], bx, by)
                    if d < minDist then minDist = d end
                end
                local name = entry.UnitType or "UNKNOWN"
                local hp = bu:GetMaxDamage() - bu:GetDamage()
                local isCS = isMajor and "0" or "1"
                print("THREAT|" .. pid .. "|" .. ownerName:gsub("|","/") .. "|" .. name .. "|" .. bx .. "," .. by .. "|" .. hp .. "/" .. bu:GetMaxDamage() .. "|CS:" .. bcs .. "|RS:" .. brs .. "|dist:" .. minDist .. "|cs:" .. isCS .. "|uid:" .. bu:GetID())
                found = true
            end
        end
    end
end end
if not found then print("NO_THREATS") end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_fortify_unit(unit_index: int) -> str:
    return f"""
{_lua_get_unit(unit_index)}
if unit:GetFortifyTurns() > 0 then
    print("OK:ALREADY_FORTIFIED|Fortify turns: " .. unit:GetFortifyTurns())
    print("{SENTINEL}"); return
end
if UnitManager.CanStartOperation(unit, UnitOperationTypes.FORTIFY, nil, true) then
    UnitManager.RequestOperation(unit, UnitOperationTypes.FORTIFY)
    print("OK:FORTIFIED")
else
    local sleepOp = GameInfo.UnitOperations["UNITOPERATION_SLEEP"]
    if sleepOp and UnitManager.CanStartOperation(unit, sleepOp.Hash, nil, true) then
        UnitManager.RequestOperation(unit, sleepOp.Hash)
        print("OK:SLEEPING")
    else
        {_bail("ERR:CANNOT_FORTIFY|Unit cannot fortify or sleep")}
    end
end
print("{SENTINEL}")
"""


def build_skip_unit(unit_index: int) -> str:
    """Skip a unit's turn (GameCore context — uses FinishMoves)."""
    return f"""
{_lua_get_unit_gamecore(unit_index)}
UnitManager.FinishMoves(unit)
print("OK:SKIPPED")
print("{SENTINEL}")
"""


def build_fortify_remaining_units() -> str:
    """Fortify/heal combat units with remaining moves (InGame context).

    Tries to fortify (or heal if damaged) combat units. Non-combat units
    and units that can't fortify are left for skip_remaining_units to handle.
    """
    return """
local me = Game.GetLocalPlayer()
local fortified = 0
local healed = 0
local healHash = GameInfo.UnitOperations["UNITOPERATION_HEAL"] and GameInfo.UnitOperations["UNITOPERATION_HEAL"].Hash
for _, unit in Players[me]:GetUnits():Members() do
    local x = unit:GetX()
    if x ~= -9999 and unit:GetMovesRemaining() > 0 then
        local info = GameInfo.Units[unit:GetType()]
        local isCombat = info and info.Combat > 0
        if isCombat then
            if unit:GetDamage() > 0 and healHash then
                local ok = pcall(function()
                    if UnitManager.CanStartOperation(unit, healHash, nil, true) then
                        UnitManager.RequestOperation(unit, healHash)
                        healed = healed + 1
                    end
                end)
            else
                local ok = pcall(function()
                    if UnitManager.CanStartOperation(unit, UnitOperationTypes.FORTIFY, nil, true) then
                        UnitManager.RequestOperation(unit, UnitOperationTypes.FORTIFY)
                        fortified = fortified + 1
                    end
                end)
            end
        end
    end
end
print("OK:FORTIFIED|" .. fortified .. " fortified, " .. healed .. " healing")
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_skip_remaining_units() -> str:
    """Skip all units with moves remaining (GameCore context — FinishMoves for each)."""
    return """
local me = Game.GetLocalPlayer()
local count = 0
for _, unit in Players[me]:GetUnits():Members() do
    local x = unit:GetX()
    if x ~= -9999 and unit:GetMovesRemaining() > 0 then
        UnitManager.FinishMoves(unit)
        count = count + 1
    end
end
print("OK:SKIPPED|" .. count .. " units")
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_automate_explore(unit_index: int) -> str:
    """Automate a unit's exploration (InGame context)."""
    return f"""
{_lua_get_unit(unit_index)}
local hash = GameInfo.UnitOperations["UNITOPERATION_AUTOMATE_EXPLORE"].Hash
if not UnitManager.CanStartOperation(unit, hash, nil, nil) then
    {_bail("ERR:CANNOT_AUTOMATE|Unit cannot auto-explore")}
end
UnitManager.RequestOperation(unit, hash, {{}})
print("OK:AUTOMATED|" .. unit:GetX() .. "," .. unit:GetY())
print("{SENTINEL}")
"""


def build_heal_unit(unit_index: int) -> str:
    """Fortify until healed (InGame context). Distinct from plain fortify."""
    return f"""
{_lua_get_unit(unit_index)}
local hp = unit:GetMaxDamage() - unit:GetDamage()
local maxHP = unit:GetMaxDamage()
if hp >= maxHP then {_bail_lua('"ERR:FULL_HP|Unit already at full health (" .. hp .. "/" .. maxHP .. ")"')} end
local healHash = GameInfo.UnitOperations["UNITOPERATION_HEAL"].Hash
if UnitManager.CanStartOperation(unit, healHash, nil, nil) then
    UnitManager.RequestOperation(unit, healHash, {{}})
    print("OK:HEALING|HP:" .. hp .. "/" .. maxHP)
else
    {_bail("ERR:CANNOT_HEAL|Unit cannot fortify-until-healed")}
end
print("{SENTINEL}")
"""


def build_alert_unit(unit_index: int) -> str:
    """Put unit on alert — sleeps but auto-wakes when enemy enters sight (InGame context)."""
    return f"""
{_lua_get_unit(unit_index)}
if UnitManager.CanStartOperation(unit, UnitOperationTypes.ALERT, nil, nil) then
    UnitManager.RequestOperation(unit, UnitOperationTypes.ALERT, {{}})
    print("OK:ALERT|" .. unit:GetX() .. "," .. unit:GetY())
else
    {_bail("ERR:CANNOT_ALERT|Unit cannot be put on alert")}
end
print("{SENTINEL}")
"""


def build_sleep_unit(unit_index: int) -> str:
    """Put unit to sleep — stays until manually woken (InGame context)."""
    return f"""
{_lua_get_unit(unit_index)}
local sleepHash = GameInfo.UnitOperations["UNITOPERATION_SLEEP"].Hash
if UnitManager.CanStartOperation(unit, sleepHash, nil, nil) then
    UnitManager.RequestOperation(unit, sleepHash, {{}})
    print("OK:SLEEPING|" .. unit:GetX() .. "," .. unit:GetY())
else
    {_bail("ERR:CANNOT_SLEEP|Unit cannot sleep")}
end
print("{SENTINEL}")
"""


def build_delete_unit(unit_index: int) -> str:
    """Delete (disband) a unit (InGame context)."""
    return f"""
{_lua_get_unit(unit_index)}
local unitInfo = GameInfo.Units[unit:GetType()]
local uName = unitInfo and unitInfo.UnitType or "UNKNOWN"
if UnitManager.CanStartCommand(unit, UnitCommandTypes.DELETE, true) then
    UnitManager.RequestCommand(unit, UnitCommandTypes.DELETE)
    print("OK:DELETED|" .. uName .. " at " .. unit:GetX() .. "," .. unit:GetY())
else
    {_bail("ERR:CANNOT_DELETE|Unit cannot be deleted")}
end
print("{SENTINEL}")
"""


def build_improve_tile(unit_index: int, improvement_name: str) -> str:
    """Build an improvement with a builder unit (InGame context).

    improvement_name is e.g. IMPROVEMENT_FARM, IMPROVEMENT_MINE, etc.
    """
    return f"""
{_lua_get_unit(unit_index)}
local imp = GameInfo.Improvements["{improvement_name}"]
if imp == nil then
    -- Feature removals (IMPROVEMENT_REMOVE_*) may not be in Improvements table.
    -- Try scanning by ImprovementType name in case indexed lookup fails.
    for row in GameInfo.Improvements() do
        if row.ImprovementType == "{improvement_name}" then imp = row; break end
    end
    if imp == nil then
        -- List all available improvements so the agent can find the correct name
        local available = {{}}
        local params0 = {{}}
        params0[UnitOperationTypes.PARAM_X] = unit:GetX()
        params0[UnitOperationTypes.PARAM_Y] = unit:GetY()
        for row in GameInfo.Improvements() do
            if row.Buildable then
                params0[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = row.Hash
                local ok2, canBuild2 = pcall(function()
                    return UnitManager.CanStartOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT, nil, params0)
                end)
                if ok2 and canBuild2 then table.insert(available, row.ImprovementType) end
            end
        end
        local hint = #available > 0 and ". Available here: " .. table.concat(available, ", ") or ""
        {_bail_lua(f'"ERR:IMPROVEMENT_NOT_FOUND|{improvement_name} not in game database" .. hint')}
    end
end
local plot = Map.GetPlot(unit:GetX(), unit:GetY())
if plot:GetOwner() ~= me then {_bail_lua('"ERR:NOT_YOUR_TERRITORY|Tile at " .. unit:GetX() .. "," .. unit:GetY() .. " is not in your territory"')} end
local params = {{}}
params[UnitOperationTypes.PARAM_X] = unit:GetX()
params[UnitOperationTypes.PARAM_Y] = unit:GetY()
params[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = imp.Hash
if plot:IsImprovementPillaged() then
    local repairHash = GameInfo.UnitOperations["UNITOPERATION_REPAIR"] and GameInfo.UnitOperations["UNITOPERATION_REPAIR"].Hash
    if repairHash then
        local rParams = {{}}
        rParams[UnitOperationTypes.PARAM_X] = unit:GetX()
        rParams[UnitOperationTypes.PARAM_Y] = unit:GetY()
        -- Include improvement type — REPAIR may need to know WHICH improvement to restore
        local impType = plot:GetImprovementType()
        if impType >= 0 then
            local impRow = GameInfo.Improvements[impType]
            if impRow then rParams[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = impRow.Hash end
        end
        local canRepair = UnitManager.CanStartOperation(unit, repairHash, nil, rParams)
        if canRepair then
            UnitManager.RequestOperation(unit, repairHash, rParams)
            print("OK:REPAIRING|{improvement_name}|" .. unit:GetX() .. "," .. unit:GetY())
            print("{SENTINEL}"); return
        else
            -- CanStartOperation is unreliable (stale InGame state) — attempt anyway
            pcall(function() UnitManager.RequestOperation(unit, repairHash, rParams) end)
            -- Check if it worked by re-reading pillage state next frame
            print("WARN:REPAIR_ATTEMPTED|CanStartOperation=false but RequestOperation sent. Verify next turn.")
            print("{SENTINEL}"); return
        end
    end
end
if unit:GetMovesRemaining() <= 0 then
    print("ERR:CANNOT_IMPROVE|Builder has no moves remaining this turn")
    print("{SENTINEL}"); return
end
local canBuild, opResult = UnitManager.CanStartOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT, nil, params, true)
if not canBuild then
    local reasons = {{}}
    if opResult and opResult.FailureReasons then
        for _, r in ipairs(opResult.FailureReasons) do
            table.insert(reasons, tostring(r))
        end
    end
    local reasonStr = #reasons > 0 and table.concat(reasons, "; ") or "unknown reason"
    -- Add diagnostic context
    local diag = {{}}
    local charges = unit:GetBuildCharges()
    if charges <= 0 then
        table.insert(diag, "builder has 0 charges (will be consumed)")
    end
    local existImp = plot:GetImprovementType()
    if existImp >= 0 then
        local eiRow = GameInfo.Improvements[existImp]
        table.insert(diag, "tile already has " .. (eiRow and eiRow.ImprovementType or "improvement"))
    end
    local fType = plot:GetFeatureType()
    if fType >= 0 then
        local fInfo = GameInfo.Features[fType]
        local fName = fInfo and fInfo.FeatureType or "UNKNOWN"
        table.insert(diag, "tile has " .. fName .. " (use remove_feature first)")
    end
    -- List what CAN be built here
    local alts = {{}}
    for altImp in GameInfo.Improvements() do
        if altImp.Buildable and not altImp.TraitType then
            local aParams = {{}}
            aParams[UnitOperationTypes.PARAM_X] = unit:GetX()
            aParams[UnitOperationTypes.PARAM_Y] = unit:GetY()
            aParams[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = altImp.Hash
            local ok3, canAlt = pcall(function()
                return UnitManager.CanStartOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT, nil, aParams)
            end)
            if ok3 and canAlt then table.insert(alts, altImp.ImprovementType) end
        end
    end
    if #alts > 0 then
        table.insert(diag, "can build here: " .. table.concat(alts, ", "))
    else
        table.insert(diag, "no improvements can be built on this tile")
    end
    local diagStr = #diag > 0 and ". " .. table.concat(diag, ". ") or ""
    print("ERR:CANNOT_IMPROVE|" .. reasonStr .. diagStr .. ". Builder at " .. unit:GetX() .. "," .. unit:GetY())
    print("{SENTINEL}"); return
end
UnitManager.RequestOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT, params)
print("OK:IMPROVING|{improvement_name}|" .. unit:GetX() .. "," .. unit:GetY())
print("{SENTINEL}")
"""


def build_remove_feature(unit_index: int) -> str:
    """Remove (chop/harvest) a feature from the tile the builder is standing on.

    Uses UNITOPERATION_REMOVE_FEATURE — works on forest, jungle, marsh.
    The game auto-detects which feature is present; no feature param needed.
    """
    return f"""
{_lua_get_unit(unit_index)}
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Builder has no moves remaining this turn")}
end
local plot = Map.GetPlot(unit:GetX(), unit:GetY())
local fType = plot:GetFeatureType()
if fType < 0 then
    {_bail_lua('"ERR:NO_FEATURE|No feature on tile (" .. unit:GetX() .. "," .. unit:GetY() .. ") to remove"')}
end
local fInfo = GameInfo.Features[fType]
local fName = fInfo and fInfo.FeatureType or "UNKNOWN"
local opRow = GameInfo.UnitOperations["UNITOPERATION_REMOVE_FEATURE"]
if not opRow then
    {_bail("ERR:OP_NOT_FOUND|UNITOPERATION_REMOVE_FEATURE not available")}
end
local params = {{}}
params[UnitOperationTypes.PARAM_X] = unit:GetX()
params[UnitOperationTypes.PARAM_Y] = unit:GetY()
local canStart = UnitManager.CanStartOperation(unit, opRow.Hash, nil, params, true)
if not canStart then
    {_bail_lua('"ERR:CANNOT_REMOVE|Cannot remove " .. fName .. " at (" .. unit:GetX() .. "," .. unit:GetY() .. ")"')}
end
UnitManager.RequestOperation(unit, opRow.Hash, params)
print("OK:REMOVING_FEATURE|" .. fName .. " at " .. unit:GetX() .. "," .. unit:GetY())
print("{SENTINEL}")
"""


def build_repair_improvement(unit_index: int) -> str:
    """Repair a pillaged improvement at the builder's current tile (InGame context).

    Auto-detects the pillaged improvement — no improvement name needed.
    """
    return f"""
{_lua_get_unit(unit_index)}
local ux, uy = unit:GetX(), unit:GetY()
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Builder has no moves remaining this turn")}
end
local plot = Map.GetPlot(ux, uy)
if not plot then {_bail("ERR:NO_PLOT|Invalid plot")} end
local impType = plot:GetImprovementType()
if impType < 0 then
    {_bail_lua('"ERR:NO_IMPROVEMENT|No improvement on tile (" .. ux .. "," .. uy .. ") to repair"')}
end
local okPil, isPillaged = pcall(function() return plot:IsImprovementPillaged() end)
if not okPil or type(isPillaged)~='boolean' then {_bail('ERR:PILLAGE_STATUS_UNKNOWN')} end
if not isPillaged then
    local impInfo = GameInfo.Improvements[impType]
    local impName = impInfo and impInfo.ImprovementType or "UNKNOWN"
    {_bail_lua('"ERR:NOT_PILLAGED|" .. impName .. " at (" .. ux .. "," .. uy .. ") is not pillaged"')}
end
local impInfo = GameInfo.Improvements[impType]
local impName = impInfo and impInfo.ImprovementType or "UNKNOWN"
local repairOp = GameInfo.UnitOperations["UNITOPERATION_REPAIR"]
if not repairOp then {_bail("ERR:OP_NOT_FOUND|UNITOPERATION_REPAIR not available")} end
local rParams = {{}}
rParams[UnitOperationTypes.PARAM_X] = ux
rParams[UnitOperationTypes.PARAM_Y] = uy
if impInfo then rParams[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = impInfo.Hash end
local canRepair = UnitManager.CanStartOperation(unit, repairOp.Hash, nil, rParams)
if canRepair==true then
    UnitManager.RequestOperation(unit, repairOp.Hash, rParams)
    print("OK:REPAIRING|" .. impName .. " at (" .. ux .. "," .. uy .. ")")
else
    print("ERR:CANNOT_REPAIR|No repair requested at " .. ux .. "," .. uy)
end
print("{SENTINEL}")
"""


def build_remove_improvement(unit_index: int) -> str:
    """Remove (demolish) an intact improvement from the builder's current tile.

    Uses UNITOPERATION_REMOVE_IMPROVEMENT. The game auto-detects which
    improvement is present; no improvement param needed. Costs one builder charge.
    """
    return f"""
{_lua_get_unit(unit_index)}
local ux, uy = unit:GetX(), unit:GetY()
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Builder has no moves remaining this turn")}
end
local plot = Map.GetPlot(ux, uy)
if not plot then {_bail("ERR:NO_PLOT|Invalid plot")} end
local impType = plot:GetImprovementType()
if impType < 0 then
    {_bail_lua('"ERR:NO_IMPROVEMENT|No improvement on tile (" .. ux .. "," .. uy .. ") to remove"')}
end
local impInfo = GameInfo.Improvements[impType]
local impName = impInfo and impInfo.ImprovementType or "UNKNOWN"
local opRow = GameInfo.UnitOperations["UNITOPERATION_REMOVE_IMPROVEMENT"]
if not opRow then
    {_bail("ERR:OP_NOT_FOUND|UNITOPERATION_REMOVE_IMPROVEMENT not available in this game version")}
end
local params = {{}}
params[UnitOperationTypes.PARAM_X] = ux
params[UnitOperationTypes.PARAM_Y] = uy
local canStart = UnitManager.CanStartOperation(unit, opRow.Hash, nil, params, true)
if not canStart then
    {_bail_lua('"ERR:CANNOT_REMOVE|Cannot remove " .. impName .. " at (" .. ux .. "," .. uy .. "). Builder must be on the tile with moves and charges."')}
end
UnitManager.RequestOperation(unit, opRow.Hash, params)
print("OK:REMOVING_IMPROVEMENT|" .. impName .. " at (" .. ux .. "," .. uy .. ")")
print("{SENTINEL}")
"""


def build_sacrifice_builder_charges(unit_index: int) -> str:
    """Sacrifice builder charges to boost a district project (Royal Society).

    Requires the Royal Society (BUILDING_GOV_SCIENCE) to be built.
    Builder must be on the district tile where a project is actively building.
    Consumes ALL remaining charges. Once per city per turn.
    Read progress separately; do not assume a fixed bonus or same-frame updates.
    """
    return f"""
{_lua_owned_unit(unit_index)}
local entry = GameInfo.Units[unit:GetType()]
if not entry or entry.UnitType ~= "UNIT_BUILDER" then {_bail("ERR:NOT_A_BUILDER|Unit is not a builder")} end
local ux, uy = unit:GetX(), unit:GetY()
local charges = unit:GetBuildCharges()
if charges <= 0 then {_bail("ERR:NO_CHARGES|Builder has no charges remaining")} end
if unit:GetMovesRemaining() <= 0 then {_bail("ERR:NO_MOVES|Builder has no moves remaining this turn")} end
-- Verify Royal Society exists
local hasRS = false
local rsIdx = GameInfo.Buildings["BUILDING_GOV_SCIENCE"] and GameInfo.Buildings["BUILDING_GOV_SCIENCE"].Index
if rsIdx then
    for _, city in Players[me]:GetCities():Members() do
        if city:GetBuildings():HasBuilding(rsIdx) then hasRS = true; break end
    end
end
if not hasRS then {_bail("ERR:NO_ROYAL_SOCIETY|Royal Society (Tier 3 government building) required")} end
-- Check builder is on a district tile
local plot = Map.GetPlot(ux, uy)
local distType = plot:GetDistrictType()
if distType < 0 then
    {_bail_lua('"ERR:NOT_ON_DISTRICT|Builder at (" .. ux .. "," .. uy .. ") is not on a district tile. Move to the district with an active project."')}
end
local dInfo = GameInfo.Districts[distType]
local dName = dInfo and dInfo.DistrictType or "UNKNOWN"
-- Find the city owning this plot and check for active project
local cityOwner = nil
for _, city in Players[me]:GetCities():Members() do
    for _, d in city:GetDistricts():Members() do
        if d:GetX() == ux and d:GetY() == uy then cityOwner = city; break end
    end
    if cityOwner then break end
end
if not cityOwner then {_bail("ERR:NO_CITY|Could not find city owning this district")} end
local bq = cityOwner:GetBuildQueue()
local producing = "nothing"
local okProd, currentHash = pcall(function() return bq:GetCurrentProductionTypeHash() end)
if okProd and currentHash then
    for proj in GameInfo.Projects() do
        if proj.Hash == currentHash then producing = proj.ProjectType; break end
    end
end
if producing == "nothing" then
    {_bail_lua('"ERR:NO_PROJECT|" .. Locale.Lookup(cityOwner:GetName()) .. " is not building a project. Queue a project first."')}
end
-- Execute the command
local cmdRow = GameInfo.UnitCommands["UNITCOMMAND_PROJECT_PRODUCTION"]
if not cmdRow then {_bail("ERR:CMD_NOT_FOUND|UNITCOMMAND_PROJECT_PRODUCTION not in game database")} end
local cmdHash = cmdRow.Hash
local can, failTable = UnitManager.CanStartCommand(unit, cmdHash, false, true)
if can~=true then
    local reasons = {{}}
    if failTable then
        for _, v in pairs(failTable) do
            if type(v) == "table" then
                for _, s in pairs(v) do
                    if type(s) == "string" and s ~= "" then table.insert(reasons, s) end
                end
            end
        end
    end
    local reasonStr = #reasons > 0 and table.concat(reasons, "; ") or "unknown"
    {_bail_lua('"ERR:CANNOT_SACRIFICE|" .. reasonStr .. ". Builder at (" .. ux .. "," .. uy .. ") on " .. dName .. " with " .. charges .. " charges, city building " .. producing')}
end
-- Expansion2/Data/Expansion1_UnitCommands.xml:11; UnitPanel.lua:2513.
local idx=GameInfo.Projects[producing].Index
local progress=bq:GetProjectProgress(idx)
print(table.concat({{'SAC_BEFORE',me,Game.GetCurrentGameTurn(),unit:GetID(),cityOwner:GetID(),currentHash,idx,charges,progress}},'|'))
UnitManager.RequestCommand(unit,cmdHash)
print('OK:SACRIFICE_REQUESTED|'..producing)
print("{SENTINEL}")
"""


async def verify_sacrifice(conn, lines, result):
    detail = ''
    try:
        (record,) = [v for v in lines if v.startswith('SAC_BEFORE|')]
        *ids,progress = record.split('|')[1:]
        player,turn,uid,cid,project,index,charges = map(int,ids)
        query = f'''
local me=Game.GetLocalPlayer()
if me~={player} or Game.GetCurrentGameTurn()~={turn} then {_bail('ERR:TURN_CHANGED')} end
local charges='absent'
for _,u in Players[me]:GetUnits():Members() do
    if u:GetID()=={uid} and u:GetOwner()==me then charges=u:GetBuildCharges() end
end
for _,city in Players[me]:GetCities():Members() do
    if city:GetID()=={cid} and city:GetOwner()==me then
        local q=city:GetBuildQueue()
        print('SAC_AFTER|'..charges..'|'..tostring(q:GetCurrentProductionTypeHash())..'|'..tostring(q:GetProjectProgress({index})))
    end
end
print('{SENTINEL}')'''
        for delay in (.12,.22,.4):
            await asyncio.sleep(delay)
            rows = await conn.execute_write(query)
            (row,) = [v for v in rows if v.startswith('SAC_AFTER|')]
            _,remaining,current,now = row.split('|')
            detail = f' | unit {uid} charges:{charges}->{remaining}; city {cid} project:{project}->{current}; progress:{progress}->{now}'
            if current==str(project) and float(now)>float(progress) and remaining in ('absent','0'):
                return result + detail + ' | PROJECT_PROGRESS_OBSERVED'
    except Exception:
        pass
    return 'OUTCOME_UNKNOWN: ' + result + detail + '; check the project and builder. Do not resend.'


def build_build_route(unit_index: int) -> str:
    """Build a route (road/railroad) on the Military Engineer's current tile.

    Uses UNITOPERATION_BUILD_ROUTE — after Steam Power tech this builds
    railroads (route type 4).  Does NOT consume charges.  Costs 1 Iron +
    1 Coal per railroad tile from the player's stockpile.
    """
    return f"""
{_lua_get_unit(unit_index)}
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Military Engineer has no moves remaining this turn")}
end
local x, y = unit:GetX(), unit:GetY()
local plot = Map.GetPlot(x, y)
if not plot or plot:GetOwner() ~= me then
    {_bail_lua('"ERR:NOT_YOUR_TERRITORY|Tile (" .. x .. "," .. y .. ") is not in your territory"')}
end
local opRow = GameInfo.UnitOperations["UNITOPERATION_BUILD_ROUTE"]
if not opRow then
    {_bail("ERR:OP_NOT_FOUND|UNITOPERATION_BUILD_ROUTE not in game database")}
end
local params = {{}}
params[UnitOperationTypes.PARAM_X] = x
params[UnitOperationTypes.PARAM_Y] = y
local canStart = UnitManager.CanStartOperation(unit, opRow.Hash, nil, params, true)
if not canStart then
    local rt = plot:GetRouteType()
    local reason = "unknown reason"
    if rt == 4 then reason = "tile already has a railroad"
    elseif plot:IsCity() then reason = "cannot build on city center"
    end
    {_bail_lua('"ERR:CANNOT_BUILD_ROUTE|" .. reason .. " at (" .. x .. "," .. y .. ")"')}
end
UnitManager.RequestOperation(unit, opRow.Hash, params)
-- Read back route type (may be stale same-frame, but try)
local newRoute = plot:GetRouteType()
local routeName = "ROUTE"
if newRoute == 4 then routeName = "RAILROAD"
elseif newRoute >= 0 then routeName = "ROAD"
end
print("OK:BUILT_" .. routeName .. "|" .. x .. "," .. y)
print("{SENTINEL}")
"""


def parse_units_response(lines: list[str]) -> list[UnitInfo]:
    units = []
    for line in lines:
        parts = line.split("|")
        if len(parts) < 7:
            continue
        x_str, y_str = parts[4].split(",")
        moves_cur, moves_max = parts[5].split("/")
        hp_cur, hp_max = parts[6].split("/")
        cs = int(parts[7]) if len(parts) > 7 else 0
        rs = int(parts[8]) if len(parts) > 8 else 0
        charges = int(parts[9]) if len(parts) > 9 else 0
        targets_raw = parts[10] if len(parts) > 10 else ""
        targets = [t for t in targets_raw.split(";") if t] if targets_raw else []
        needs_promo = parts[11] == "1" if len(parts) > 11 else False
        can_upgrade = parts[12] == "1" if len(parts) > 12 else False
        upgrade_target = parts[13] if len(parts) > 13 else ""
        upgrade_cost = int(parts[14]) if len(parts) > 14 and parts[14].isdigit() else 0
        valid_imps_raw = parts[15] if len(parts) > 15 else ""
        valid_imps = (
            [v for v in valid_imps_raw.split(";") if v] if valid_imps_raw else []
        )
        religion = parts[16] if len(parts) > 16 else ""
        units.append(
            UnitInfo(
                unit_id=int(parts[0]),
                unit_index=int(parts[1]),
                name=parts[2],
                unit_type=parts[3],
                x=int(x_str),
                y=int(y_str),
                moves_remaining=float(moves_cur),
                max_moves=float(moves_max),
                health=int(hp_cur),
                max_health=int(hp_max),
                combat_strength=cs,
                ranged_strength=rs,
                build_charges=charges,
                targets=targets,
                needs_promotion=needs_promo,
                can_upgrade=can_upgrade,
                upgrade_target=upgrade_target,
                upgrade_cost=upgrade_cost,
                valid_improvements=valid_imps,
                religion=religion,
            )
        )
    return units


def parse_threat_scan_response(lines: list[str]) -> list[ThreatInfo]:
    threats: list[ThreatInfo] = []
    for line in lines:
        if not line.startswith("THREAT|"):
            continue
        parts = line.split("|")
        # Format: THREAT|owner_id|owner_name|unit_type|x,y|hp/max|CS:n|RS:n|dist:n|cs:0/1|uid:N
        if len(parts) >= 9:
            x_str, y_str = parts[4].split(",")
            hp_str, max_str = parts[5].split("/")
            cs = int(parts[6].replace("CS:", "")) if parts[6].startswith("CS:") else 0
            rs = int(parts[7].replace("RS:", "")) if parts[7].startswith("RS:") else 0
            dist = (
                int(parts[8].replace("dist:", ""))
                if parts[8].startswith("dist:")
                else 0
            )
            uid = 0
            if len(parts) > 10 and parts[10].startswith("uid:"):
                uid = int(parts[10][4:])
            threats.append(
                ThreatInfo(
                    unit_type=parts[3],
                    x=int(x_str),
                    y=int(y_str),
                    hp=int(hp_str),
                    max_hp=int(max_str),
                    combat_strength=cs,
                    ranged_strength=rs,
                    distance=dist,
                    owner_id=int(parts[1]),
                    owner_name=parts[2],
                    is_city_state=len(parts) > 9
                    and parts[9].startswith("cs:")
                    and parts[9][3:] == "1",
                    unit_id=uid,
                )
            )
        elif len(parts) >= 7:
            # Legacy format fallback: THREAT|unit_type|x,y|hp/max|CS:n|RS:n|dist:n
            x_str, y_str = parts[2].split(",")
            hp_str, max_str = parts[3].split("/")
            cs = int(parts[4].replace("CS:", "")) if parts[4].startswith("CS:") else 0
            rs = int(parts[5].replace("RS:", "")) if parts[5].startswith("RS:") else 0
            dist = (
                int(parts[6].replace("dist:", ""))
                if parts[6].startswith("dist:")
                else 0
            )
            threats.append(
                ThreatInfo(
                    unit_type=parts[1],
                    x=int(x_str),
                    y=int(y_str),
                    hp=int(hp_str),
                    max_hp=int(max_str),
                    combat_strength=cs,
                    ranged_strength=rs,
                    distance=dist,
                )
            )
    return threats


def build_fog_neighbor_query(positions: list[tuple[int, int]]) -> str:
    """GameCore: for each position, report which adjacent tiles are in fog."""
    checks = "\n".join(f"check({x},{y})" for x, y in positions)
    return f"""
{_LUA_VIEW}
local dirNames = {{"NE","E","SE","SW","W","NW"}}
local function check(cx, cy)
    local plot = Map.GetPlot(cx, cy)
    if not plot then return end
    local fog = {{}}
    for i = 0, 5 do
        local adj = Map.GetAdjacentPlot(cx, cy, i)
        if adj and not seenPlot(adj:GetX(), adj:GetY()) then
            table.insert(fog, dirNames[i+1])
        end
    end
    if #fog > 0 then
        print("FOG|" .. cx .. "," .. cy .. "|" .. table.concat(fog, ","))
    end
end
{checks}
print("{SENTINEL}")
"""


def parse_fog_neighbor_response(
    lines: list[str],
) -> dict[tuple[int, int], list[str]]:
    """Parse FOG|x,y|dir1,dir2,... lines into {(x,y): [directions]}."""
    result: dict[tuple[int, int], list[str]] = {}
    for line in lines:
        if not line.startswith("FOG|"):
            continue
        parts = line.split("|")
        x_str, y_str = parts[1].split(",")
        result[(int(x_str), int(y_str))] = parts[2].split(",")
    return result


def diff_threats(
    before: list[ThreatInfo], after: list[ThreatInfo]
) -> tuple[list[ThreatInfo], list[ThreatInfo], list[ThreatInfo]]:
    """Compare threat snapshots: (disappeared, new, moved).

    Match by unit_id when available, otherwise by (owner_id, unit_type, x, y).
    """
    after_by_uid: dict[int, ThreatInfo] = {}
    after_by_key: dict[tuple, ThreatInfo] = {}
    after_matched: set[int] = set()

    for i, t in enumerate(after):
        if t.unit_id:
            after_by_uid[t.unit_id] = t
        after_by_key[(t.owner_id, t.unit_type, t.x, t.y)] = t

    disappeared: list[ThreatInfo] = []
    moved: list[ThreatInfo] = []

    for bt in before:
        at = None
        if bt.unit_id and bt.unit_id in after_by_uid:
            at = after_by_uid[bt.unit_id]
        elif (bt.owner_id, bt.unit_type, bt.x, bt.y) in after_by_key:
            at = after_by_key[(bt.owner_id, bt.unit_type, bt.x, bt.y)]

        if at is None:
            disappeared.append(bt)
        else:
            idx = after.index(at)
            after_matched.add(idx)
            if at.x != bt.x or at.y != bt.y:
                moved.append(at)

    new_threats = [t for i, t in enumerate(after) if i not in after_matched]
    return disappeared, new_threats, moved


def build_pathing_estimate_query(unit_index: int, target_x: int, target_y: int) -> str:
    """InGame context: estimate turns for a unit to reach a destination.

    Uses UnitManager.GetMoveToPath for the full path and
    UnitManager.GetReachableMovement for this-turn reachable tiles.
    """
    return f"""
{_lua_get_unit(unit_index)}
{_LUA_VIEW}
-- Guard: GetMoveToPath returns degenerate paths for units with 0 moves
if unit:GetMovesRemaining() <= 0 then
    print("PATH|-2|0|0")
    print("WAYPOINTS|")
    print("{SENTINEL}")
    return
end
local function noPath()
    print("PATH|-1|0|0")
    print("WAYPOINTS|")
    print("{SENTINEL}")
end
if not seenPlot({target_x}, {target_y}) then return noPath() end
local targetPlot = Map.GetPlot({target_x}, {target_y})
if not targetPlot then {_bail(f"ERR:INVALID_TARGET|Target ({target_x},{target_y}) is out of bounds")} end
local targetIdx = targetPlot:GetIndex()
local path = UnitManager.GetMoveToPath(unit, targetIdx)
-- Suppress the entire estimate (including counts) if any step is in fog.
if not path or #path == 0 or path[#path] ~= targetIdx then return noPath() end
local waypoints = {{}}
for _, pIdx in ipairs(path) do
    local plot = Map.GetPlotByIndex(pIdx)
    if not plot or not seenPlot(plot:GetX(), plot:GetY()) then return noPath() end
    waypoints[#waypoints + 1] = "(" .. plot:GetX() .. "," .. plot:GetY() .. ")"
end
local reach = UnitManager.GetReachableMovement(unit)
local reachSet = {{}}
if reach then
    for _, pIdx in ipairs(reach) do reachSet[pIdx] = true end
end
-- Count how many path tiles are reachable this turn
local reachCount = 0
for _, pIdx in ipairs(path) do
    if reachSet[pIdx] then reachCount = reachCount + 1 end
end
local totalTiles = #path
local tilesPerTurn = math.max(reachCount, 1)
local turnsNeeded
if reachCount >= totalTiles then
    turnsNeeded = 0
else
    turnsNeeded = math.ceil((totalTiles - reachCount) / tilesPerTurn)
end
print("PATH|" .. turnsNeeded .. "|" .. totalTiles .. "|" .. reachCount)
print("WAYPOINTS|" .. table.concat(waypoints, ";"))
print("{SENTINEL}")
"""


def parse_pathing_estimate(lines: list[str]) -> PathingEstimate:
    """Parse PATH| and WAYPOINTS| output."""
    est = PathingEstimate(turns=-1, total_tiles=0, reachable_this_turn=0, waypoints=[])
    for line in lines:
        if line.startswith("PATH|"):
            parts = line.split("|")
            if len(parts) >= 4:
                est.turns = int(parts[1])
                est.total_tiles = int(parts[2])
                est.reachable_this_turn = int(parts[3])
        elif line.startswith("WAYPOINTS|"):
            est.waypoints = [p for p in line.split("|", 1)[1].split(";") if p]
    return est


# ── Post-move visibility ────────────────────────────────────────────────


def build_post_move_visibility_query(now_x: int, now_y: int, radius: int = 4) -> str:
    """InGame: scan tiles around a position and return currently visible data.

    Used after a unit move to compute newly-revealed tiles via Python-side diff.
    Radius 4 covers all standard sight ranges (2 for most units, 3 for scouts).
    Output: ``TILE|x,y|terrain|feature|resource:class|hills|camp|units|city``
    """
    return f"""
local cx, cy, r = {now_x}, {now_y}, {radius}
local me = Game.GetLocalPlayer()
{_LUA_VISIBLE_UNITS}
{_LUA_RESOURCE_CHECK}
for dy = -r, r do
    for dx = -r, r do
        local x, y = cx + dx, cy + dy
        local plot = seenPlot(x, y) and Map.GetPlot(x, y)
        if plot then
            local terrain = GameInfo.Terrains[plot:GetTerrainType()].TerrainType
            local feature = "none"
            local fi = plot:GetFeatureType()
            if fi >= 0 then feature = GameInfo.Features[fi].FeatureType end
            local resource = "none"
            local ri = visibleResource(plot)
            if ri >= 0 then
                local re = GameInfo.Resources[ri]
                resource = re.ResourceType .. ":" .. (re.ResourceClassType or "")
            end
            local hills = plot:IsHills() and "1" or "0"
            local camp = "0"
            local ii = plot:GetImprovementType()
            if ii >= 0 then
                local iInfo = GameInfo.Improvements[ii]
                if iInfo and iInfo.ImprovementType == "IMPROVEMENT_BARBARIAN_CAMP" then
                    camp = "1"
                end
            end
            local units = "none"
            local uParts = {{}}
            for _,u in ipairs(visibleUnitsAt(x, y)) do
                if u:GetOwner()~=me and not u:IsDelayedDeath() then
                    local pid=u:GetOwner()
                    local entry=GameInfo.Units[u:GetType()]
                    local nm=entry and entry.UnitType or 'UNKNOWN'
                    local label=pid==63 and 'Barbarian' or 'UNKNOWN'
                    if pid~=63 and knownOwner(pid) then
                        label=Locale.Lookup(PlayerConfigurations[pid]:GetCivilizationShortDescription())
                    end
                    table.insert(uParts,label..' '..nm:gsub('UNIT_',''))
                end
            end
            if #uParts > 0 then units = table.concat(uParts, ";") end
            local cityName = "none"
            if plot:IsCity() then
                local cOwner = plot:GetOwner()
                if cOwner >= 0 and cOwner ~= me and knownOwner(cOwner) then
                    pcall(function()
                        local c = Cities.GetCityInPlot(x, y)
                        if c then cityName = Locale.Lookup(c:GetName()) end
                    end)
                end
            end
            print("TILE|" .. x .. "," .. y .. "|" .. terrain .. "|" .. feature .. "|" .. resource .. "|" .. hills .. "|" .. camp .. "|" .. units .. "|" .. cityName)
        end
    end
end
print("{SENTINEL}")
"""


def parse_post_move_visibility(
    lines: list[str],
) -> list[tuple[int, int, dict]]:
    """Parse TILE| lines from post-move visibility query.

    Returns (x, y, metadata) tuples where metadata contains terrain, feature,
    resource, resource_class, hills, camp, units, and city fields.
    """
    results: list[tuple[int, int, dict]] = []
    for line in lines:
        if not line.startswith("TILE|"):
            continue
        parts = line.split("|")
        if len(parts) < 9:
            continue
        xy = parts[1].split(",")
        x, y = int(xy[0]), int(xy[1])
        # Parse resource into name + class
        resource = None
        resource_class = None
        if parts[4] != "none":
            rp = parts[4].split(":", 1)
            resource = rp[0]
            if len(rp) > 1 and rp[1]:
                resource_class = rp[1].replace("RESOURCECLASS_", "").lower()
        meta = {
            "terrain": parts[2],
            "feature": None if parts[3] == "none" else parts[3],
            "resource": resource,
            "resource_class": resource_class,
            "hills": parts[5] == "1",
            "camp": parts[6] == "1",
            "units": None if parts[7] == "none" else parts[7].split(";"),
            "city": None if parts[8] == "none" else parts[8],
        }
        results.append((x, y, meta))
    return results


def build_builder_tasks_query() -> str:
    """InGame context: scans all owned tiles for improvement tasks and all idle builders.

    Outputs TASK| lines for tiles needing work and BUILDER| lines for builder units.
    Uses hardcoded resource mapping and terrain heuristics for improvement recommendations.
    Does NOT use CanStartOperation with remote tiles (corrupts engine state → crash).
    """
    return _LUA_VIEW + _LUA_RESOURCE_CHECK + """
local me = Game.GetLocalPlayer()
local pCities = Players[me]:GetCities()

-- Gather all builders with charges
local builders = {}
for _, u in Players[me]:GetUnits():Members() do
    local entry = GameInfo.Units[u:GetType()]
    if entry and entry.UnitType == "UNIT_BUILDER" and u:GetBuildCharges() > 0 then
        local bx, by = u:GetX(), u:GetY()
        if bx ~= -9999 then
            table.insert(builders, {id=u:GetID(), idx=u:GetID() % 65536, x=bx, y=by, charges=u:GetBuildCharges(), moves=u:GetMovesRemaining()})
        end
    end
end

-- Hardcoded resource -> improvement mapping (avoids GameInfo.Improvement_ValidResources()
-- iterator which can crash the game engine with EXCEPTION_ACCESS_VIOLATION)
local resImpMap = {
    -- Strategic
    RESOURCE_HORSES="IMPROVEMENT_PASTURE", RESOURCE_IRON="IMPROVEMENT_MINE",
    RESOURCE_NITER="IMPROVEMENT_MINE", RESOURCE_COAL="IMPROVEMENT_MINE",
    RESOURCE_ALUMINUM="IMPROVEMENT_MINE", RESOURCE_URANIUM="IMPROVEMENT_MINE",
    RESOURCE_OIL="IMPROVEMENT_OIL_WELL",
    -- Luxury (mined/quarried)
    RESOURCE_DIAMONDS="IMPROVEMENT_MINE", RESOURCE_JADE="IMPROVEMENT_MINE",
    RESOURCE_MERCURY="IMPROVEMENT_MINE", RESOURCE_SALT="IMPROVEMENT_MINE",
    RESOURCE_SILVER="IMPROVEMENT_MINE", RESOURCE_AMBER="IMPROVEMENT_MINE",
    RESOURCE_GYPSUM="IMPROVEMENT_QUARRY", RESOURCE_MARBLE="IMPROVEMENT_QUARRY",
    -- Luxury (plantation)
    RESOURCE_CITRUS="IMPROVEMENT_PLANTATION", RESOURCE_COCOA="IMPROVEMENT_PLANTATION",
    RESOURCE_COFFEE="IMPROVEMENT_PLANTATION", RESOURCE_COTTON="IMPROVEMENT_PLANTATION",
    RESOURCE_DYES="IMPROVEMENT_PLANTATION", RESOURCE_INCENSE="IMPROVEMENT_PLANTATION",
    RESOURCE_OLIVES="IMPROVEMENT_PLANTATION", RESOURCE_SILK="IMPROVEMENT_PLANTATION",
    RESOURCE_SPICES="IMPROVEMENT_PLANTATION", RESOURCE_SUGAR="IMPROVEMENT_PLANTATION",
    RESOURCE_TEA="IMPROVEMENT_PLANTATION", RESOURCE_TOBACCO="IMPROVEMENT_PLANTATION",
    RESOURCE_WINE="IMPROVEMENT_PLANTATION",
    -- Luxury (camp)
    RESOURCE_FURS="IMPROVEMENT_CAMP", RESOURCE_IVORY="IMPROVEMENT_CAMP",
    RESOURCE_TRUFFLES="IMPROVEMENT_CAMP", RESOURCE_HONEY="IMPROVEMENT_CAMP",
    -- Bonus
    RESOURCE_BANANAS="IMPROVEMENT_PLANTATION", RESOURCE_CATTLE="IMPROVEMENT_PASTURE",
    RESOURCE_SHEEP="IMPROVEMENT_PASTURE", RESOURCE_DEER="IMPROVEMENT_CAMP",
    RESOURCE_COPPER="IMPROVEMENT_MINE", RESOURCE_STONE="IMPROVEMENT_QUARRY",
    RESOURCE_MAIZE="IMPROVEMENT_FARM", RESOURCE_RICE="IMPROVEMENT_FARM",
    RESOURCE_WHEAT="IMPROVEMENT_FARM",
    -- Water: verify embarkation and the actual operation on arrival.
    RESOURCE_FISH="IMPROVEMENT_FISHING_BOATS", RESOURCE_CRABS="IMPROVEMENT_FISHING_BOATS",
    RESOURCE_PEARLS="IMPROVEMENT_FISHING_BOATS", RESOURCE_TURTLES="IMPROVEMENT_FISHING_BOATS",
    RESOURCE_WHALES="IMPROVEMENT_FISHING_BOATS",
}

-- Scan city territory for tasks
local seen = {}
local normalCount = 0
local maxNormal = 20
-- CitySupport.lua:601. Working radius is not the ownership boundary.
local function ownedPlots(city)
    local ok,indices=pcall(function()return Map.GetCityPlots():GetPurchasedPlots(city)end)
    if ok and type(indices)=='table' then return indices end
    local fallback={}
    for dy=-3,3 do for dx=-3,3 do
        local x,y=city:GetX()+dx,city:GetY()+dy
        local plot=seenPlot(x,y) and Map.GetPlot(x,y)
        if plot then fallback[#fallback+1]=plot:GetIndex() end
    end end
    return fallback
end
for _, city in pCities:Members() do
    local cityName = Locale.Lookup(city:GetName())
    for _,key in pairs(ownedPlots(city)) do
        if not seen[key] then
            seen[key] = true
            local plot = Map.GetPlotByIndex(key)
            if plot and seenPlot(plot:GetX(),plot:GetY()) and plot:GetOwner() == me and not plot:IsMountain() then
                local px,py=plot:GetX(),plot:GetY()
                local distIdx = plot:GetDistrictType()
                local impIdx = plot:GetImprovementType()
                local resIdx = visibleResource(plot)

                -- Skip tiles with districts
                if distIdx < 0 then
                    -- Check for pillaged improvements
                    if impIdx >= 0 then
                        local okP, pil = pcall(function() return plot:IsImprovementPillaged() end)
                        if not okP or type(pil)~='boolean' then
                            print('TASK|high|'..px..','..py..'|CHECK_PILLAGE||unknown|'..cityName..'|-1|999')
                        elseif pil then
                            local impInfo = GameInfo.Improvements[impIdx]
                            local impName = impInfo and impInfo.ImprovementType or "UNKNOWN"
                            -- Find nearest builder
                            local nearId, nearDist = -1, 999
                            for _, b in ipairs(builders) do
                                local d = Map.GetPlotDistance(b.x, b.y, px, py)
                                if d < nearDist then nearDist = d; nearId = b.id end
                            end
                            local can=nil
                            if nearDist==0 then pcall(function()
                                for _,u in Players[me]:GetUnits():Members() do
                                    if u:GetID()==nearId and u:GetX()==px and u:GetY()==py then
                                        local op=GameInfo.UnitOperations.UNITOPERATION_REPAIR.Hash
                                        can=UnitManager.CanStartOperation(u,op,nil,false,OperationResultsTypes.NO_TARGETS)
                                    end
                                end
                            end) end
                            print("TASK|urgent|" .. px .. "," .. py .. "|REPAIR|" .. impName:gsub("IMPROVEMENT_", "") .. "|pillaged|" .. cityName .. "|" .. nearId .. "|" .. nearDist..'|'..tostring(can))
                        end
                    -- Check for unimproved resource tiles
                    elseif resIdx >= 0 and impIdx < 0 then
                        local resInfo = GameInfo.Resources[resIdx]
                        if resInfo then
                            local resClass = resInfo.ResourceClassType or ""
                            local resName = resInfo.ResourceType:gsub("RESOURCE_", "")
                            local priority = "normal"
                            if resClass == "RESOURCECLASS_STRATEGIC" then priority = "urgent"
                            elseif resClass == "RESOURCECLASS_LUXURY" then priority = "high"
                            elseif resClass == "RESOURCECLASS_BONUS" then priority = "high"
                            end
                            -- Find valid improvement via resource lookup table
                            local validImp = resImpMap[resInfo.ResourceType] or "UNKNOWN"
                            if plot:IsWater() and resInfo.ResourceType=='RESOURCE_OIL' then validImp='IMPROVEMENT_OFFSHORE_OIL_RIG' end
                            -- Check tech prerequisite
                            if validImp ~= "UNKNOWN" then
                                local impInfo = GameInfo.Improvements[validImp]
                                if impInfo and impInfo.PrereqTech then
                                    local techInfo = GameInfo.Technologies[impInfo.PrereqTech]
                                    if techInfo and not Players[me]:GetTechs():HasTech(techInfo.Index) then
                                        validImp = validImp .. "_LOCKED"
                                    end
                                end
                            end
                            -- Find nearest builder
                            local nearId, nearDist = -1, 999
                            for _, b in ipairs(builders) do
                                local d = Map.GetPlotDistance(b.x, b.y, px, py)
                                if d < nearDist then nearDist = d; nearId = b.id end
                            end
                            local classShort = "bonus"
                            if resClass == "RESOURCECLASS_STRATEGIC" then classShort = "strategic"
                            elseif resClass == "RESOURCECLASS_LUXURY" then classShort = "luxury"
                            end
                            print("TASK|" .. priority .. "|" .. px .. "," .. py .. "|" .. validImp .. "|" .. resName .. "|" .. classShort .. "|" .. cityName .. "|" .. nearId .. "|" .. nearDist)
                        end
                    -- Check for empty tiles that could use standard improvements (capped)
                    -- Uses terrain heuristics instead of CanStartOperation (which corrupts
                    -- engine state when called with remote tile coordinates, causing
                    -- EXCEPTION_ACCESS_VIOLATION during end_turn)
                    elseif not plot:IsWater() and impIdx < 0 and resIdx < 0 and normalCount < maxNormal then
                        local featureIdx = plot:GetFeatureType()
                        local terrIdx = plot:GetTerrainType()
                        local terrInfo = terrIdx >= 0 and GameInfo.Terrains[terrIdx] or nil
                        local terrName = terrInfo and terrInfo.TerrainType or ""
                        local bestImp = nil
                        if plot:IsHills() then
                            bestImp = "IMPROVEMENT_MINE"
                        elseif featureIdx >= 0 then
                            local fInfo = GameInfo.Features[featureIdx]
                            local fName = fInfo and fInfo.FeatureType or ""
                            if fName == "FEATURE_FOREST" then
                                bestImp = "IMPROVEMENT_LUMBER_MILL"
                            end
                            -- Jungle/marsh need removal first, skip
                        elseif terrName == "TERRAIN_DESERT" or terrName == "TERRAIN_SNOW" or terrName == "TERRAIN_TUNDRA" then
                            -- Low-yield terrain, skip
                        else
                            bestImp = "IMPROVEMENT_FARM"
                        end
                        if bestImp then
                            local nearId, nearDist = -1, 999
                            for _, b in ipairs(builders) do
                                local d = Map.GetPlotDistance(b.x, b.y, px, py)
                                if d < nearDist then nearDist = d; nearId = b.id end
                            end
                            print("TASK|normal|" .. px .. "," .. py .. "|" .. bestImp .. "||none|" .. cityName .. "|" .. nearId .. "|" .. nearDist)
                            normalCount = normalCount + 1
                        end
                    end
                end
            end
        end
    end
end

-- Print builder info
for _, b in ipairs(builders) do
    print("BUILDER|" .. b.id .. "|" .. b.idx .. "|" .. b.x .. "," .. b.y .. "|" .. b.charges .. "|" .. string.format("%.1f", b.moves))
end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def parse_builder_tasks(
    lines: list[str],
) -> tuple[list[BuilderTask], list[BuilderInfo]]:
    """Parse TASK| and BUILDER| lines from build_builder_tasks_query."""
    tasks: list[BuilderTask] = []
    builders: list[BuilderInfo] = []

    for line in lines:
        try:
            if line.startswith("TASK|"):
                parts = line.split("|")
                if len(parts) < 9:
                    continue
                xy = parts[2].split(",")
                if len(xy) != 2:
                    continue
                imp = parts[3]
                # Skip tasks where tech prerequisite isn't met
                if imp.endswith("_LOCKED"):
                    continue
                tasks.append(
                    BuilderTask(
                        priority=parts[1],
                        x=int(xy[0]),
                        y=int(xy[1]),
                        improvement=imp,
                        resource=parts[4],
                        resource_class=parts[5],
                        city_name=parts[6],
                        nearest_builder_id=int(parts[7]),
                        distance=int(parts[8]),
                        can_repair_here={'true':True,'false':False}.get(parts[9]) if len(parts)>9 else None,
                    )
                )
            elif line.startswith("BUILDER|"):
                parts = line.split("|")
                if len(parts) < 6:
                    continue
                xy = parts[3].split(",")
                if len(xy) != 2:
                    continue
                builders.append(
                    BuilderInfo(
                        unit_id=int(parts[1]),
                        unit_index=int(parts[2]),
                        x=int(xy[0]),
                        y=int(xy[1]),
                        charges=int(parts[4]),
                        moves=float(parts[5]),
                    )
                )
        except (ValueError, IndexError):
            continue

    return tasks, builders
