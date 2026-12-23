"""Read-only DLC economy views: Monopolies & Corporations, Barbarian Clans,
Secret Societies. Only the local player's InGame view via plus_observe.

No request, no state change, no developer omniscience: every value is read with
the API the shipped DLC UI itself calls; a missing manager / mode / table yields
null or false, never a guessed default.

Shipped references (read-only):
- DLC/KublaiKhan_Vietnam/UI/Replacements/GlobalResourcePopup_KublaiKhanVietnam_MODE.lua:46-92,110-175
  (GetMapResources, GetNumControlledResources, GetResourceMonopolyPlayer; Mercantilism gate)
- DLC/KublaiKhan_Vietnam/UI/Replacements/CityBannerManager_KublaiKhanVietnam_MODE.lua:78-114,195-233
  (Improvements_MODE.Industry/Corporation, GetCorporationName)
- DLC/KublaiKhan_Vietnam/UI/Replacements/GreatWorksOverview_KublaiKhanVietnam_Monopolies.lua:38-118
  (GREATWORKOBJECT_PRODUCT in building slots, GreatWorks_ImprovementType -> resource)
- DLC/BarbarianClansMode/UI/Additions/TreatWithTribePopup.lua:26-29,45-94,105-159,233-270
- DLC/BarbarianClansMode/UI/Replacements/CityBannerManager_BarbarianClansMode.lua:65-102,124-135
- DLC/BarbarianClansMode/UI/Replacements/UnitFlagManager_BarbarianClansMode.lua:32-62
- DLC/Expansion2/UI/Additions/GovernorPanel.lua:70-105,246-320
- DLC/Expansion2/UI/Additions/GovernorDetailsPanel.lua:270-324
- DLC/Ethiopia/UI/Additions/DiplomacyActionView_SecretSocietyRow.lua:4-31

Ordinary improvements / projects / governors stay with the existing tools.
"""
from .plus_api import tool
from .plus_observe import _capture, _probe

TOOLS = [
    tool("get_monopolies_and_corporations",
         "只读本地玩家 InGame 视角的垄断与公司模式面板："
         "可见的行业/公司改良（Improvements_MODE 标记；本国的按己方城市购地枚举，他国的仅当前可见格）、"
         "本国城市建筑槽里的产品（GREATWORKOBJECT_PRODUCT，含资源与名称）、"
         "已遇主要文明与自己的奢侈品控制量/占全图比例；垄断者只以已遇玩家的 monopoly 标记出现，"
         "重商主义未解锁或未知时只显示控制量，不返回全图总量、比例或垄断标签。"
         "mode_status 区分关闭与未知；share_status 标注重商主义门槛，计数不可读为 null。"),
    tool("get_barbarian_clans",
         "只读本地玩家 InGame 视角的蛮族氏族模式：当前视野内（IsVisible，不读迷雾中的实时氏族数据）氏族的前哨坐标、氏族名与类型、"
         "转城邦进度（点数/所需/百分比/禁用提示）、贿赂剩余回合、煽动来源与目标玩家、"
         "可煽动的目标及其金币报价（仅已遇玩家，未遇目标隐藏），以及原版氏族交涉界面的四项报价可用性"
         "（hire/incite/ransom/bribe：UI.CanStartPlayerOperation 的实际结果与原文说明/失败原因）。"
         "另有 ransom_shown（原版用 true 排除测试决定显示赎金还是贿赂）。"
         "接口缺失时对应字段为 false/null，不猜测。"),
    tool("get_secret_societies",
         "只读本地玩家 InGame 视角的秘密结社模式：四个结社中本地玩家已发现/已加入的（总督面板的"
         "CanEverAppointGovernor / HasGovernor 口径）、成员结社（GetSecretSociety 原始标识及解析来源）、"
         "结社总督的每个晋升是否已获得（HasPromotion）、现在能否学习（CanEarnPromotion）与"
         "是否可晋升（CanPromoteGovernor）。mode_status 区分关闭与未知，读取缺口见 gaps。"),
]


# ---------------------------------------------------------------------------
# Monopolies & Corporations
# ---------------------------------------------------------------------------
_MONOPOLY = r'''
local enabled = safe(function() return GameCapabilities.HasCapability('CAPABILITY_MONOPOLIES') end)
put('mode_enabled', enabled)
if enabled ~= false then
local econ = safe(function() return Game.GetEconomicManager() end)
put('economic_manager_available', econ ~= nil)
-- GameInfo can expose callable/indexable proxies, not just Lua tables.
local modeRows = {}
local modeReadable = pcall(function()
    for row in GameInfo.Improvements_MODE() do modeRows[row.ImprovementType] = row end
end)
local function lookupMode(row)
    return modeRows[row.ImprovementType] or safe(function() return GameInfo.Improvements_MODE[row.Hash] end)
        or safe(function() return GameInfo.Improvements_MODE[row.ImprovementType] end)
end
local function flag(v) return v == true or v == 1 end
local function kindFor(row)
    local mode = lookupMode(row)
    if mode ~= nil then
        modeReadable = true
        if flag(mode.Industry) then return 'industry' end
        if flag(mode.Corporation) then return 'corporation' end
    end
    if row.ImprovementType == 'IMPROVEMENT_INDUSTRY' then return 'industry' end
    if row.ImprovementType == 'IMPROVEMENT_CORPORATION' then return 'corporation' end
end
-- An index-only proxy can be readable even before the first industry exists.
if not modeReadable then
    for _, key in ipairs({'IMPROVEMENT_INDUSTRY', 'IMPROVEMENT_CORPORATION'}) do
        local row = safe(function() return GameInfo.Improvements[key] end)
        if row ~= nil and lookupMode(row) ~= nil then modeReadable = true; break end
    end
end
local mapResources = nil
if econ ~= nil then mapResources = safe(function() return econ:GetMapResources() end) end
put('map_resources_available', type(mapResources) == 'table')
local mercantilism = safe(function() return GameInfo.Civics['CIVIC_MERCANTILISM'] end)
local unlocked = safe(function()
    if mercantilism == nil then return nil end
    return player:GetCulture():HasCivic(mercantilism.Index)
end)
put('mercantilism_unlocked',unlocked)

-- Same player set as GlobalResourcePopup: alive major civs, self or already met.
local metPlayers = {}
for i = 0, 62 do
    local other = Players[i]
    if other ~= nil and (i == me or safe(function() return player:GetDiplomacy():HasMet(i) end) == true)
        and other:IsAlive() == true and other:IsMajor() == true then
        metPlayers[#metPlayers + 1] = i
    end
end
put('met_player_count', #metPlayers)

-- CityBannerManager: industry / corporation are improvement kinds from Improvements_MODE.
local complete = true
local function improvementKind(plot)
    local index = safe(function() return plot:GetImprovementType() end)
    if type(index) ~= 'number' then complete = false; return nil end
    if index < 0 then return nil end
    local row = safe(function() return GameInfo.Improvements[index] end)
    if row == nil then complete = false; return nil end
    return kindFor(row), row
end

local seen, ni, nc = {}, 0, 0
local function recordPlot(plot)
    local x, y = plot:GetX(), plot:GetY()
    local key = x .. ',' .. y
    if seen[key] then return end
    local kind, row = improvementKind(plot)
    if kind == nil then return end
    seen[key] = true
    local owner = plot:GetOwner()
    local resIndex = plot:GetResourceType()
    local resRow = nil
    if type(resIndex) == 'number' and resIndex >= 0 then
        resRow = safe(function() return GameInfo.Resources[resIndex] end)
    end
    local prefix
    if kind == 'industry' then ni = ni + 1; prefix = 'industries.' .. ni .. '.'
    else nc = nc + 1; prefix = 'corporations.' .. nc .. '.' end
    put(prefix .. 'x', x); put(prefix .. 'y', y)
    put(prefix .. 'owner', owner)
    put(prefix .. 'own', owner == me)
    put(prefix .. 'improvement', row.ImprovementType)
    put(prefix .. 'resource_index', resIndex)
    put(prefix .. 'resource_type', resRow ~= nil and resRow.ResourceType or nil)
    read(prefix .. 'pillaged', function() return plot:IsImprovementPillaged() end)
    -- Banner tooltip: GetCorporationName(player, plot:GetResourceType()); local player has the name say.
    if kind == 'corporation' and resRow ~= nil and econ ~= nil then
        read(prefix .. 'corporation_name', function() return econ:GetCorporationName(owner, resIndex) end)
    end
end
local ownOK = pcall(function()
    for _, city in player:GetCities():Members() do
        local plots = safe(function() return Map.GetCityPlots():GetPurchasedPlots(city) end)
        if type(plots) == 'table' then
            for _, idx in pairs(plots) do
                local plot = Map.GetPlotByIndex(idx)
                if plot == nil then complete = false
                elseif plot:GetOwner() == me then recordPlot(plot) end
            end
        else complete = false end
    end
end)
local vis = safe(function() return PlayersVisibility[me] end)
local visibleOK = vis ~= nil and pcall(function()
    local w, h = Map.GetGridSize()
    for y = 0, h - 1 do
        for x = 0, w - 1 do
            local visible = vis:IsVisible(x, y)
            if visible == nil then complete = false end
            if visible == true then
                local plot = Map.GetPlot(x, y)
                if plot == nil then complete = false else recordPlot(plot) end
            end
        end
    end
end)
put('improvements_mode_available', modeReadable)
if ownOK and visibleOK and complete and (enabled == true or modeReadable or ni + nc > 0) then
    put('industry_count', ni)
    put('corporation_count', nc)
end

-- Products are great works of GREATWORKOBJECT_PRODUCT in a city's building slots
-- (Stock Exchange / Seaport; GreatWorksOverview_KublaiKhanVietnam_Monopolies.lua).
local np = 0
local productComplete = true
local productOK = pcall(function()
for _, city in player:GetCities():Members() do
    local buildings = city:GetBuildings()
    for row in GameInfo.Buildings() do
        local bid = row.Index
        local built = buildings:HasBuilding(bid)
        if built == nil then productComplete = false end
        if built == true then
            local slots = safe(function() return buildings:GetNumGreatWorkSlots(bid) end)
            if type(slots) ~= 'number' then productComplete = false end
            if type(slots) == 'number' and slots > 0 then
                for slot = 0, slots - 1 do
                    local work = safe(function() return buildings:GetGreatWorkInSlot(bid, slot) end)
                    if type(work) ~= 'number' then productComplete = false end
                    if type(work) == 'number' and work >= 0 then
                        local wrow = safe(function()
                            return GameInfo.GreatWorks[buildings:GetGreatWorkTypeFromIndex(work)]
                        end)
                        if wrow == nil then productComplete = false end
                        if wrow ~= nil and wrow.GreatWorkObjectType == 'GREATWORKOBJECT_PRODUCT' then
                            np = np + 1
                            local k = 'products.' .. np .. '.'
                            put(k .. 'city_id', city:GetID())
                            put(k .. 'building', row.BuildingType)
                            put(k .. 'slot', slot)
                            put(k .. 'work_index', work)
                            put(k .. 'work_type', wrow.GreatWorkType)
                            read(k .. 'name', function() return Locale.Lookup(wrow.Name) end)
                            read(k .. 'resource_type', function()
                                for r in GameInfo.GreatWorks_ImprovementType() do
                                    if r.GreatWorkType == wrow.GreatWorkType then return r.ResourceType end
                                end
                            end)
                        end
                    end
                end
            end
        end
    end
end
end)
if productOK and productComplete and (enabled == true or modeReadable or np > 0) then put('product_count', np) end

-- Monopoly share as the resource report shows it once Mercantilism is unlocked.
local nl = 0
if econ ~= nil and type(mapResources) == 'table' then
    local luxuryComplete = true
    local luxuryOK = pcall(function()
    for row in GameInfo.Resources() do
        if row.ResourceClassType == 'RESOURCECLASS_LUXURY' then
            local index = row.Index
            local total = mapResources[index]
            if type(total) == 'number' and total > 0 then
                local owners = {}
                for _, pid in ipairs(metPlayers) do
                    local amount = safe(function() return econ:GetNumControlledResources(pid, index) end)
                    if type(amount) ~= 'number' then luxuryComplete = false end
                    if type(amount) == 'number' and amount > 0 then
                        owners[#owners + 1] = {pid = pid, amount = amount}
                    end
                end
                if #owners > 0 then
                    -- The holder is only ever exposed through a met owner's flag;
                    -- a monopoly held by an unmet player is hidden (all flags false).
                    local monopolyPlayer = nil
                    if unlocked then monopolyPlayer=safe(function() return econ:GetResourceMonopolyPlayer(index) end) end
                    nl = nl + 1
                    local k = 'luxuries.' .. row.ResourceType .. '.'
                    put(k .. 'index', index)
                    read(k .. 'name', function() return Locale.Lookup(row.Name) end)
                    if unlocked then put(k .. 'map_total', total) end
                    for i, item in ipairs(owners) do
                        local o = k .. 'owners.' .. i .. '.'
                        put(o .. 'player', item.pid)
                        put(o .. 'controlled', item.amount)
                        if unlocked then
                            put(o .. 'share', math.floor(item.amount / total * 10000 + 0.5) / 10000)
                            if type(monopolyPlayer)=='number' then put(o .. 'monopoly',monopolyPlayer == item.pid) end
                        end
                    end
                end
            end
        end
    end
    end)
    if luxuryOK and luxuryComplete then put('luxury_count', nl) end
end
end
'''


# ---------------------------------------------------------------------------
# Barbarian Clans
# ---------------------------------------------------------------------------
_CLANS = r'''
local manager = safe(function() return Game.GetBarbarianManager() end)
put('barbarian_manager_available', manager ~= nil)
local ops = safe(function() return PlayerOperations end)
local canCheck = safe(function()
    return type(UI) == 'table' and type(UI.CanStartPlayerOperation) == 'function'
end) == true
put('can_start_operation_available', canCheck and ops ~= nil)
local vis = safe(function() return PlayersVisibility[me] end)
put('visibility_available', vis ~= nil)
put('gold', safe(function() return player:GetTreasury():GetGoldBalance() end))
put('city_count', safe(function() return player:GetCities():GetCount() end))

local pr = safe(function() return PlayerOperationResults end)
local function texts(group, k, suffix)
    if type(group) ~= 'table' then return end
    for i, v in ipairs(group) do
        local text = safe(function() return Locale.Lookup(v) end)
        if type(text) == 'string' then put(k .. suffix .. i, text) end
    end
end
local function offer(k, op, params, exclusion)
    if not canCheck or op == nil then put(k .. 'can_start', nil); return end
    local ok, can, res = pcall(function() return UI.CanStartPlayerOperation(me, op, params, exclusion) end)
    if not ok then put(k .. 'can_start', nil); return end
    put(k .. 'can_start', can == true)
    if type(res) == 'table' and pr ~= nil then
        texts(res[pr.ADDITIONAL_DESCRIPTION], k, 'help.')
        texts(res[pr.FAILURE_REASONS], k, 'failures.')
    end
end

local n = 0
if manager ~= nil and vis ~= nil then
    local w, h = Map.GetGridSize()
    for y = 0, h - 1 do
        for x = 0, w - 1 do
            -- Real-time clan data only on tiles the local player currently sees;
            -- revealed-but-fogged plots are never read (IsVisible, not IsRevealed).
            if vis:IsVisible(x, y) == true then
                local tribe = safe(function() return manager:GetTribeIndexAtLocation(x, y) end)
                if type(tribe) == 'number' and tribe >= 0 then
                    local plot = safe(function() return Map.GetPlot(x, y) end)
                    if plot ~= nil then
                        n = n + 1
                        local k = 'clans.' .. n .. '.'
                        put(k .. 'x', x); put(k .. 'y', y); put(k .. 'tribe_index', tribe)
                        put(k .. 'plot_index', plot:GetIndex())
                        put(k .. 'visible', true)
                        put(k .. 'owner', plot:GetOwner())
                        read(k .. 'improvement', function()
                            local i = plot:GetImprovementType()
                            return i >= 0 and GameInfo.Improvements[i].ImprovementType or 'NONE'
                        end)
                        local nameType = safe(function() return manager:GetTribeNameType(tribe) end)
                        put(k .. 'name_type', safe(function()
                            return GameInfo.BarbarianTribeNames[nameType].TribeNameType
                        end))
                        read(k .. 'display_name', function()
                            return Locale.Lookup(GameInfo.BarbarianTribeNames[nameType].TribeDisplayName)
                        end)
                        local tribeType = safe(function() return manager:GetTribeType(tribe) end)
                        put(k .. 'tribe_type', safe(function()
                            return GameInfo.BarbarianTribes[tribeType].TribeType
                        end))
                        read(k .. 'tribe_name', function()
                            return Locale.Lookup(GameInfo.BarbarianTribes[tribeType].Name)
                        end)
                        -- TreatWithTribePopup ComposeTribeInfoString + conversion bar.
                        put(k .. 'conversion_points', safe(function() return manager:GetTribeConversionPoints(tribe) end))
                        put(k .. 'conversion_required', safe(function()
                            return manager:GetTribeConversionPointsRequired(tribe)
                        end))
                        put(k .. 'conversion_percent', safe(function()
                            return manager:GetTribeConversionPercent(tribe)
                        end))
                        read(k .. 'conversion_disabled_help', function()
                            return manager:GetTribeConversionDisabledHelp(tribe)
                        end)
                        put(k .. 'bribe_turns_remaining', safe(function()
                            return manager:GetTribeBribeTurnsRemaining(tribe, me)
                        end))
                        put(k .. 'incite_source_player', safe(function()
                            return manager:GetTribeInciteSourcePlayer(tribe)
                        end))
                        put(k .. 'incite_target_player', safe(function()
                            return manager:GetTribeInciteTargetPlayer(tribe)
                        end))
                        local targets = safe(function() return manager:GetTribeInciteTargets(tribe, me) end)
                        put(k .. 'incite_targets_available', type(targets) == 'table')
                        if type(targets) == 'table' then
                            for _, target in ipairs(targets) do
                                -- Hide incite targets the local player has not met.
                                local met = type(target) == 'number'
                                    and safe(function()
                                        return player:GetDiplomacy():HasMet(target) == true
                                    end) == true
                                if met then
                                    local tk = k .. 'incite_targets.' .. target .. '.'
                                    put(tk .. 'player', target)
                                    put(tk .. 'met', true)
                                    put(tk .. 'cost', safe(function()
                                        return manager:GetTribeInciteCost(tribe, me, target)
                                    end))
                                    read(tk .. 'name', function()
                                        return Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription())
                                    end)
                                    read(tk .. 'leader', function()
                                        return Locale.Lookup(PlayerConfigurations[target]:GetLeaderName())
                                    end)
                                end
                            end
                        end
                        if ops ~= nil then
                            local params = {[ops.PARAM_PLOT_ONE] = plot:GetIndex()}
                            offer(k .. 'offers.hire.', ops.HIRE_CLAN, params, false)
                            offer(k .. 'offers.incite.', ops.INCITE_CLAN, params, false)
                            offer(k .. 'offers.ransom.', ops.RANSOM_CLAN, params, false)
                            offer(k .. 'offers.bribe.', ops.BRIBE_CLAN, params, false)
                            -- popup line 76: true = exclusion test deciding Ransom vs Bribe.
                            local ransomShown = safe(function()
                                return UI.CanStartPlayerOperation(me, ops.RANSOM_CLAN, params, true)
                            end)
                            put(k .. 'ransom_shown', ransomShown == true)
                        end
                    end
                end
            end
        end
    end
end
put('clan_count', n)
'''


# ---------------------------------------------------------------------------
# Secret Societies
# ---------------------------------------------------------------------------
_SOCIETIES = r'''
local enabled = safe(function() return GameCapabilities.HasCapability('CAPABILITY_SECRETSOCIETIES') end)
put('mode_enabled', enabled)
if enabled ~= false then
local function rows(get)
    local result = {}
    local ok = pcall(function()
        for row in get() do result[#result+1] = row end
    end)
    if ok then return result end
end
local definitions = rows(function() return GameInfo.SecretSocieties() end)
local govRows = rows(function() return GameInfo.Governors() end)
local sets = rows(function() return GameInfo.GovernorPromotionSets() end)
local tableReadable = definitions ~= nil
put('secret_societies_table_available', tableReadable)
put('promotion_sets_available', sets ~= nil)
local governors = safe(function() return player:GetGovernors() end)
put('governors_api_available', governors ~= nil)
local memberIndex = nil
if governors ~= nil then memberIndex = safe(function() return governors:GetSecretSociety() end) end
if type(memberIndex) ~= 'number' then memberIndex = nil end
put('member_society_id', memberIndex)
local member = nil
if memberIndex ~= nil and memberIndex ~= -1 then
    member = safe(function() return GameInfo.SecretSocieties[memberIndex] end)
    if member ~= nil then
        put('member_type', member.SecretSocietyType)
        put('member_society_index', member.Index)
    end
end
if definitions == nil and enabled == true and govRows ~= nil then
    -- Same relation used by GovernorPanel.lua:255. Never synthesize society IDs.
    definitions = {}
    for _, g in ipairs(govRows) do
        local def = safe(function() return g.SecretSocietyCollection[1] end)
        if def ~= nil then definitions[#definitions+1] = def end
    end
    if #definitions == 0 then definitions = nil end
end
local n = 0
if definitions ~= nil then
    for _, row in ipairs(definitions) do
        n = n + 1
        local k = 'societies.' .. n .. '.'
        put(k .. 'index', row.Index)
        put(k .. 'society', row.SecretSocietyType)
        read(k .. 'name', function() return Locale.Lookup(row.Name) end)
        put(k .. 'governor_type', row.GovernorType)
        local govDef = safe(function() return GameInfo.Governors[row.GovernorType] end)
        for _, g in ipairs(govRows or {}) do
            if g.GovernorType == row.GovernorType then govDef = g; break end
        end
        put(k .. 'governor_definition_found', govDef ~= nil)
        local has, ever, canPromote, gov = nil, nil, nil, nil
        if governors ~= nil and govDef ~= nil then
            has = safe(function() return governors:HasGovernor(govDef.Hash) end)
            ever = safe(function() return governors:CanEverAppointGovernor(govDef.Hash) end)
            canPromote = safe(function() return governors:CanPromoteGovernor(govDef.Hash) end)
            gov = safe(function() return governors:GetGovernor(govDef.Hash) end)
        end
        put(k .. 'has_governor', has)
        put(k .. 'can_ever_appoint', ever)
        put(k .. 'can_promote_governor', canPromote)
        local joined = nil
        if member ~= nil then joined = member.SecretSocietyType == row.SecretSocietyType
        elseif memberIndex == -1 then joined = false
        elseif memberIndex ~= nil and (memberIndex == row.Index or memberIndex == row.Hash) then joined = true
        elseif memberIndex ~= nil and row.Index ~= nil and memberIndex >= 0 then joined = false
        end
        put(k .. 'joined', joined)
        if joined == true or has == true or ever == true then put(k .. 'discovered', true)
        elseif has == false and ever == false then put(k .. 'discovered', false) end
        local np, owned = 0, 0
        local ownedKnown = has == false or gov ~= nil
        if govDef ~= nil and sets ~= nil then
            for _, set in ipairs(sets) do
                if set.GovernorType == row.GovernorType then
                    np = np + 1
                    local pk = k .. 'promotions.' .. np .. '.'
                    put(pk .. 'promotion', set.GovernorPromotion)
                    local prom = safe(function() return GameInfo.GovernorPromotions[set.GovernorPromotion] end)
                    if prom ~= nil then
                        read(pk .. 'name', function() return Locale.Lookup(prom.Name) end)
                        put(pk .. 'base_ability', prom.BaseAbility == true)
                        local hasPromotion = nil
                        if gov ~= nil then
                            hasPromotion = safe(function() return gov:HasPromotion(prom.Hash) end)
                            if hasPromotion == nil then ownedKnown = false end
                        end
                        put(pk .. 'owned', hasPromotion)
                        if hasPromotion == true then owned = owned + 1 end
                        put(pk .. 'can_earn', safe(function()
                            if governors == nil then return nil end
                            return governors:CanEarnPromotion(govDef.Hash, prom.Hash)
                        end))
                    elseif has ~= false then ownedKnown = false end
                end
            end
            put(k .. 'promotion_count', np)
            if ownedKnown then put(k .. 'promotions_owned', owned) end
        end
    end
    if tableReadable then put('society_count', n) end
end
end
'''


def _indexed(value):
    """{'1': {...}, '2': {...}} -> [ {...}, ... ] ordered by numeric key, else []."""
    if not isinstance(value, dict):
        return []
    try:
        keys = sorted(value, key=int)
    except (TypeError, ValueError):
        return []
    return [value[k] for k in keys if isinstance(value[k], dict)]


def _texts(value):
    if not isinstance(value, dict):
        return []
    return [v for _, v in sorted(value.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else kv[0])
            if isinstance(v, str)]


def _mode_status(raw):
    enabled = raw.get('mode_enabled')
    return 'enabled' if enabled is True else 'disabled' if enabled is False else 'unknown'


def _shape_monopoly(raw):
    def improvement(row):
        item = {
            "x": row.get("x"), "y": row.get("y"), "owner": row.get("owner"),
            "own": row.get("own"), "improvement": row.get("improvement"),
            "resource_type": row.get("resource_type"), "resource_index": row.get("resource_index"),
            "pillaged": row.get("pillaged"),
        }
        if "corporation_name" in row:
            item["corporation_name"] = row.get("corporation_name")
        return item

    industries = [improvement(r) for r in _indexed(raw.get("industries"))]
    corporations = [improvement(r) for r in _indexed(raw.get("corporations"))]
    products = [_indexed_product(r) for r in _indexed(raw.get("products"))]
    luxuries = []
    unlocked = raw.get('mercantilism_unlocked') is True
    luxGroup = raw.get("luxuries")
    if isinstance(luxGroup, dict):
        for rtype, row in luxGroup.items():
            if not isinstance(row, dict):
                continue
            owners = []
            for owner in _indexed(row.get("owners")):
                owners.append({
                    "player": owner.get("player"), "controlled": owner.get("controlled"),
                    "share": owner.get("share") if unlocked else None,
                    "monopoly": owner.get("monopoly") if unlocked else None,
                })
            luxuries.append({
                "resource_type": rtype, "index": row.get("index"), "name": row.get("name"),
                "map_total": row.get("map_total") if unlocked else None, "owners": owners,
            })
        luxuries.sort(key=lambda r: r["resource_type"] or "")
    data = {
        "mode_status": _mode_status(raw),
        "economic_manager_available": raw.get("economic_manager_available"),
        "improvements_mode_available": raw.get("improvements_mode_available"),
        "map_resources_available": raw.get("map_resources_available"),
        "mercantilism_unlocked": raw.get("mercantilism_unlocked"),
        "met_player_count": raw.get("met_player_count"),
        "industry_count": raw.get("industry_count"),
        "corporation_count": raw.get("corporation_count"),
        "industries": industries,
        "corporations": corporations,
        "product_count": raw.get("product_count"),
        "products": products,
        "luxury_count": raw.get("luxury_count"),
        "luxuries": luxuries,
    }
    off = data['mode_status'] == 'disabled'
    data['gaps'] = [] if off else [k for k in (
        'economic_manager_available', 'improvements_mode_available', 'map_resources_available',
        'industry_count', 'corporation_count', 'product_count', 'luxury_count', 'mercantilism_unlocked'
    ) if data[k] is None or (k.endswith('_available') and data[k] is False)]
    data['share_status'] = ('disabled' if off else 'locked' if data['mercantilism_unlocked'] is False
                            else 'readable' if unlocked and data['luxury_count'] is not None else 'unknown')
    if not off and not unlocked:
        data["note"] = "未确认重商主义已解锁，仅显示控制量。"
    return {"source": "InGame", "monopolies_and_corporations": data}


def _indexed_product(row):
    return {
        "city_id": row.get("city_id"), "building": row.get("building"), "slot": row.get("slot"),
        "work_index": row.get("work_index"), "work_type": row.get("work_type"),
        "name": row.get("name"), "resource_type": row.get("resource_type"),
    }


def _shape_clans(raw):
    clans = []
    for row in _indexed(raw.get("clans")):
        targets = []
        for target in _indexed(row.get("incite_targets")):
            targets.append({
                "player": target.get("player"), "cost": target.get("cost"),
                "name": target.get("name"), "leader": target.get("leader"), "met": target.get("met"),
            })
        offers_raw = row.get("offers") if isinstance(row.get("offers"), dict) else {}
        offers = {}
        for name in ("hire", "incite", "ransom", "bribe"):
            offer = offers_raw.get(name) if isinstance(offers_raw.get(name), dict) else {}
            offers[name] = {
                "can_start": offer.get("can_start"),
                "help": _texts(offer.get("help")),
                "failures": _texts(offer.get("failures")),
            }
        clans.append({
            "x": row.get("x"), "y": row.get("y"), "tribe_index": row.get("tribe_index"),
            "plot_index": row.get("plot_index"), "visible": row.get("visible") is True,
            "owner": row.get("owner"), "improvement": row.get("improvement"),
            "name_type": row.get("name_type"), "display_name": row.get("display_name"),
            "tribe_type": row.get("tribe_type"), "tribe_name": row.get("tribe_name"),
            "conversion": {
                "points": row.get("conversion_points"), "required": row.get("conversion_required"),
                "percent": row.get("conversion_percent"),
                "disabled_help": row.get("conversion_disabled_help"),
            },
            "bribe_turns_remaining": row.get("bribe_turns_remaining"),
            "incite_source_player": row.get("incite_source_player"),
            "incite_target_player": row.get("incite_target_player"),
            "incite_targets_available": row.get("incite_targets_available") is True,
            "incite_targets": targets,
            "ransom_shown": row.get("ransom_shown") is True,
            "offers": offers,
        })
    data = {
        "barbarian_manager_available": raw.get("barbarian_manager_available") is True,
        "can_start_operation_available": raw.get("can_start_operation_available") is True,
        "visibility_available": raw.get("visibility_available") is True,
        "gold": raw.get("gold"), "city_count": raw.get("city_count"),
        "clan_count": raw.get("clan_count"), "clans": clans,
    }
    return {"source": "InGame", "barbarian_clans": data}


def _shape_societies(raw):
    societies = []
    for row in _indexed(raw.get("societies")):
        promotions = []
        for promo in _indexed(row.get("promotions")):
            promotions.append({
                "promotion": promo.get("promotion"), "name": promo.get("name"),
                "base_ability": promo.get("base_ability"),
                "owned": promo.get("owned"), "can_earn": promo.get("can_earn"),
            })
        societies.append({
            "index": row.get("index"), "society": row.get("society"), "name": row.get("name"),
            "governor_type": row.get("governor_type"),
            "governor_definition_found": row.get("governor_definition_found"),
            "discovered": row.get("discovered"), "joined": row.get("joined"),
            "has_governor": row.get("has_governor"), "can_ever_appoint": row.get("can_ever_appoint"),
            "can_promote_governor": row.get("can_promote_governor"),
            "promotion_count": row.get("promotion_count"), "promotions_owned": row.get("promotions_owned"),
            "promotions": promotions,
        })
    member_id = raw.get('member_society_id', raw.get('member_society_index'))
    matched = next((s for s in societies if s['joined'] is True), None)
    member = raw.get('member_type') or (matched['society'] if matched else None)
    member_index = matched['index'] if matched else raw.get('member_society_index')
    if member_id == -1 and member is None:
        member_index = -1
    data = {
        "mode_status": _mode_status(raw),
        "secret_societies_table_available": raw.get("secret_societies_table_available"),
        "governors_api_available": raw.get("governors_api_available"),
        "promotion_sets_available": raw.get('promotion_sets_available'),
        "member_society_id": member_id,
        "membership_source": 'GameInfo' if raw.get('member_type') else 'row_id' if matched else None,
        "member_society_index": member_index,
        "member_society": member,
        "society_count": raw.get("society_count"),
        "societies": societies,
    }
    data['gaps'] = [] if data['mode_status'] == 'disabled' else [
        k for k in ('secret_societies_table_available', 'governors_api_available', 'promotion_sets_available')
        if data[k] is not True]
    if data['mode_status'] != 'disabled' and member_id != -1 and member is None:
        data['gaps'].append('membership')
    return {"source": "InGame", "secret_societies": data}


_QUERIES = {
    "get_monopolies_and_corporations": _MONOPOLY,
    "get_barbarian_clans": _CLANS,
    "get_secret_societies": _SOCIETIES,
}
_SHAPERS = {
    "get_monopolies_and_corporations": _shape_monopoly,
    "get_barbarian_clans": _shape_clans,
    "get_secret_societies": _shape_societies,
}


def dispatch(name, args, api):
    schema = next((t["inputSchema"] for t in TOOLS if t["name"] == name), None)
    if schema is None or not isinstance(args, dict) or set(args) != set(schema["properties"]):
        raise ValueError("未知工具或参数不符")

    def collect(session):
        raw = _probe(api, session, _QUERIES[name])
        return {"perspective": "player", **_SHAPERS[name](raw)}

    return _capture(api, collect)
