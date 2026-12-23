"""Read-only player-perspective pending decisions (Plus, InGame UI-facing APIs).

get_pending_decisions aggregates, without mutating anything:
  * end-turn blockers (NotificationManager.GetFirstEndTurnBlocking / GetAllEndTurnBlocking)
  * active, non-dismissed notifications (NotificationManager.GetList / Find)
  * open/known popup, chooser and screen controls under /InGame
    (ContextPtr:LookUpControl, same read-only inventory as inspect_screen):
    Base popups + ReligionScreen / PantheonChooser / GovernmentScreen / CityStates /
    GreatWorksOverview and DLC mode popups HeroesPopup / CreateCorporationPopup /
    SecretSocietyPopup / TreatWithTribePopup
  * archaeology artifact-ownership choice: player:GetUnits():GetNextExtractingArchaeologist()
    -> unit:GetArchaeology():GetArtifactIndex() -> Game.GetArtifactByIndex(index),
    options per Base/Assets/UI/Popups/ChooseArtifact.lua:11-45 (types 1/2/5 = acting only)
  * additional religion belief: player:GetReligion():GetNumBeliefsEarned() vs the
    founder's belief count from Game.GetReligion():GetReligions(), plus the shipped
    offer filter (ReligionScreen.lua:446-469: not in some pantheon/religion,
    not IsTooManyForReligion, never BELIEF_CLASS_PANTHEON)
  * every local city's build queue (GetBuildQueue():GetSize()/GetAt(0..size-1);
    index 0 is the current production)

Deliberately NOT called: Diplomacy:GetNextEscapingSpyID() (native crash risk
without the SPY_CHOOSE_ESCAPE_ROUTE blocker; the runner owns spy_escape).
Missing APIs and unknown values stay null; `unknown` lists what could not be read.
"""
from __future__ import annotations

from .plus_api import tool
from .plus_observe import _capture, _probe

TOOLS = [
    tool(
        "get_pending_decisions",
        "只读玩家视角待决事项：回合阻塞（blockers）、未关闭通知（notifications）、/InGame 已知弹窗/界面开关（popups，含"
        "HeroesPopup/CreateCorporationPopup/SecretSocietyPopup/TreatWithTribePopup 与 ReligionScreen/PantheonChooser 等）；"
        "考古归属选择 artifact（pending/type/acting_player/target_player/choice/options，Type 1/2/5 仅 acting 可选）；"
        "宗教追加信条 religion（beliefs_earned/beliefs_equipped/additional_belief_due/offered 候选）；"
        "各本地城市建造队列 cities[].queue（索引 0 为当前生产）。"
        "不调用 GetNextEscapingSpyID（无对应阻塞时会原生崩溃；间谍脱逃由 spy_escape 负责）。"
        "未知不补默认值，未知项列入 unknown。不修改任何状态。",
        {},
    ),
]

# Shipped reference points (read only):
#   Base/Assets/UI/Panels/NotificationPanel.lua:121-122,200-201,1311-1333
#   Base/Assets/UI/ActionPanel.lua:98-115 (EndTurnBlockingTypes -> message table)
#   Base/Assets/UI/Popups/ChooseArtifact.lua:11-45
#   Base/Assets/UI/ReligionScreen.lua:116-137,446-500,838-926
#   Base/Assets/UI/ProductionHelper.lua:176-193,255-262
_QUERY = r'''
do
    local function localized(value)
        if value == nil then return nil end
        return safe(function() return Locale.Lookup(value) end)
    end

    -- 1) End-turn blockers (ActionPanel g_kMessageInfo keys).
    local function blocker(bt)
        if bt == nil then return nil end
        if bt == EndTurnBlockingTypes.NO_ENDTURN_BLOCKING then return 'NONE' end
        for name, id in pairs(EndTurnBlockingTypes) do if id == bt then return name end end
        return 'UNKNOWN_' .. tostring(bt)
    end
    put('blockers.first', safe(function() return blocker(NotificationManager.GetFirstEndTurnBlocking(me)) end))
    local all = safe(function() return NotificationManager.GetAllEndTurnBlocking(me) end)
    put('blockers.available', type(all) == 'table')
    if type(all) == 'table' then
        local names, seen, n = {}, {}, 0
        for _, bt in pairs(all) do
            local name = blocker(bt)
            if name ~= nil and name ~= 'NONE' and not seen[name] then
                seen[name] = true
                names[#names + 1] = name
            end
        end
        table.sort(names)
        for _, name in ipairs(names) do n = n + 1; put('blockers.list.' .. n, name) end
        put('blockers.count', n)
    end

    -- 2) Active notifications (same accessors as get_turn_brief).
    local notices = safe(function() return NotificationManager.GetList(me) end)
    put('notifications.available', type(notices) == 'table')
    if type(notices) == 'table' then
        local n, complete = 0, true
        for _, id in ipairs(notices) do
            local e = safe(function() return NotificationManager.Find(me, id) end)
            local dismissed = safe(function() return e:IsDismissed() end)
            if dismissed == false then
                n = n + 1
                local k = 'notifications.items.' .. n .. '.'
                put(k .. 'id', id)
                put(k .. 'type', safe(function() return e:GetTypeName() end))
                put(k .. 'message', safe(function() return e:GetMessage() end))
                put(k .. 'turn', safe(function() return e:GetAddedTurn() end))
                put(k .. 'blocker', safe(function() return blocker(e:GetEndTurnBlocking()) end))
            elseif dismissed == nil then
                complete = false
            end
        end
        put('notifications.count', n)
        put('notifications.complete', complete)
    end

    -- 3) Known popup / chooser / screen controls under /InGame (pure control-tree query).
    -- Names are the shipped context file basenames: Base Popups + ReligionScreen,
    -- PantheonChooser, GovernmentScreen, CityStates, GreatWorksOverview; DLC mode
    -- popups HeroesPopup (Babylon), CreateCorporationPopup (KublaiKhan_Vietnam),
    -- SecretSocietyPopup (Ethiopia), TreatWithTribePopup (BarbarianClansMode).
    local popup_names = {
        'ChooseArtifact', 'EspionageEscape', 'RazeCity', 'UnitPromotionPopup', 'GreatPeoplePopup',
        'WorldCongressPopup', 'WorldCongressIntro', 'DeclareWarPopup', 'EventPopup', 'PopupDialog',
        'GenericPopup', 'InGamePopup', 'GreatWorkShowcase', 'DiplomacyActionView', 'DiplomacyDealView',
        'LeaderScene', 'BoostUnlockedPopup', 'TechCivicCompletedPopup', 'NaturalWonderPopup',
        'NaturalDisasterPopup', 'WonderBuiltPopup', 'EraCompletePopup', 'HistoricMoments',
        'MomentPopup', 'ProjectBuiltPopup', 'RockBandPopup', 'RockBandMoviePopup',
        'HeroesPopup', 'CreateCorporationPopup', 'SecretSocietyPopup', 'TreatWithTribePopup',
        'ReligionScreen', 'PantheonChooser', 'GovernmentScreen', 'CityStates', 'GreatWorksOverview',
    }
    local ctx = safe(function() return ContextPtr end)
    put('popups.available', ctx ~= nil)
    if ctx ~= nil then
        local present, opened = 0, 0
        for _, name in ipairs(popup_names) do
            local control = safe(function() return ContextPtr:LookUpControl('/InGame/' .. name) end)
            if control ~= nil then
                present = present + 1
                local hidden = safe(function() return control:IsHidden() end)
                local visible = safe(function() return control:IsVisible() end)
                local is_open = nil
                if hidden ~= nil then is_open = not hidden end
                if visible == true then is_open = true
                elseif visible == false and is_open == nil then is_open = false end
                local k = 'popups.items.' .. name .. '.'
                put(k .. 'present', true)
                put(k .. 'hidden', hidden)
                put(k .. 'visible', visible)
                put(k .. 'open', is_open)
                if is_open == true then opened = opened + 1 end
            end
        end
        put('popups.present_count', present)
        put('popups.open_count', opened)
    end

    -- 4) Archaeology: pending artifact ownership choice (ChooseArtifact.lua).
    local ok_u, arch = pcall(function() return player:GetUnits():GetNextExtractingArchaeologist() end)
    put('artifact.api_ok', ok_u == true)
    local pending = nil
    if ok_u == true then pending = arch ~= nil end
    put('artifact.pending', pending)
    if pending == true then
        put('artifact.unit_id', safe(function() return arch:GetID() end))
        put('artifact.x', safe(function() return arch:GetX() end))
        put('artifact.y', safe(function() return arch:GetY() end))
        local ok_i, idx = pcall(function() return arch:GetArchaeology():GetArtifactIndex() end)
        put('artifact.index_ok', ok_i == true)
        local obj = nil
        if ok_i == true then
            put('artifact.index', idx)
            local ok_o, found = pcall(function() return Game.GetArtifactByIndex(idx) end)
            put('artifact.object_ok', ok_o == true and found ~= nil)
            if ok_o == true and found ~= nil then obj = found end
        end
        if obj ~= nil then
            local t = safe(function() return obj.Type end)
            local acting = safe(function() return obj.ActingPlayerID end)
            local target = safe(function() return obj.TargetPlayerID end)
            put('artifact.type', t)
            put('artifact.acting_player', acting)
            put('artifact.target_player', target)
            put('artifact.acting_era', safe(function() return obj.ActingPlayerEra end))
            put('artifact.target_era', safe(function() return obj.TargetPlayerEra end))
            if type(acting) == 'number' then
                put('artifact.acting_name', safe(function()
                    return localized(PlayerConfigurations[acting]:GetPlayerName())
                end))
            end
            if type(target) == 'number' then
                put('artifact.target_name', safe(function()
                    return localized(PlayerConfigurations[target]:GetPlayerName())
                end))
            end
            if type(t) == 'number' then
                local choice = not (t == 1 or t == 2 or t == 5)
                put('artifact.choice', choice)
                local m = 0
                local function option(role, pid)
                    if type(pid) ~= 'number' then return end
                    m = m + 1
                    put('artifact.options.' .. m .. '.role', role)
                    put('artifact.options.' .. m .. '.player_id', pid)
                end
                option('acting', acting)
                if choice and target ~= acting then option('target', target) end
                put('artifact.option_count', m)
            end
        end
    end

    -- 5) Religion: additional belief due and the shipped offer filter.
    local grel = safe(function() return Game.GetReligion() end)
    local prel = safe(function() return player:GetReligion() end)
    put('religion.available', grel ~= nil and prel ~= nil)
    if grel ~= nil and prel ~= nil then
        local earned = safe(function() return prel:GetNumBeliefsEarned() end)
        local created = safe(function() return prel:GetReligionTypeCreated() end)
        put('religion.beliefs_earned', earned)
        put('religion.religion_created', created)
        if type(created) == 'number' and created >= 0 then
            put('religion.religion_type', safe(function() return GameInfo.Religions[created].ReligionType end))
        end
        local pantheon = safe(function() return prel:GetPantheon() end)
        put('religion.pantheon', pantheon)
        if type(pantheon) == 'number' and pantheon >= 0 then
            put('religion.pantheon_type', safe(function() return GameInfo.Beliefs[pantheon].BeliefType end))
        end
        local equipped = nil
        local list = safe(function() return grel:GetReligions() end)
        put('religion.list_available', type(list) == 'table')
        if type(list) == 'table' then
            for _, r in ipairs(list) do
                if type(r) == 'table' and r.Founder == me then
                    if type(r.Beliefs) == 'table' then
                        equipped = #r.Beliefs
                        for i, b in ipairs(r.Beliefs) do
                            local row = safe(function() return GameInfo.Beliefs[b] end)
                            if row ~= nil then put('religion.existing.' .. i, row.BeliefType) end
                        end
                    end
                    break
                end
            end
        end
        put('religion.beliefs_equipped', equipped)
        local due = nil
        if type(created) == 'number' and created < 0 then due = false
        elseif type(created) == 'number' and type(earned) == 'number' and type(equipped) == 'number' then
            due = earned > equipped
        end
        put('religion.additional_belief_due', due)
        if due == true then
            local m, unknown = 0, 0
            for row in GameInfo.Beliefs() do
                local in_pantheon = safe(function() return grel:IsInSomePantheon(row.Index) end)
                local in_religion = safe(function() return grel:IsInSomeReligion(row.Index) end)
                local too_many = safe(function() return grel:IsTooManyForReligion(row.Index, created) end)
                if in_pantheon == nil or in_religion == nil or too_many == nil then
                    unknown = unknown + 1
                elseif in_pantheon == false and in_religion == false and too_many == false
                    and row.BeliefClassType ~= 'BELIEF_CLASS_PANTHEON' then
                    m = m + 1
                    local k = 'religion.offered.' .. m .. '.'
                    put(k .. 'belief', row.BeliefType)
                    put(k .. 'class', row.BeliefClassType)
                    put(k .. 'name', localized(row.Name))
                    put(k .. 'description', localized(row.Description))
                end
            end
            put('religion.offered_count', m)
            put('religion.offered_available', unknown == 0)
            put('religion.offered_unknown', unknown)
        end
    end

    -- 6) Local city build queues (0 = current production).
    local cities = safe(function() return player:GetCities() end)
    put('cities.available', cities ~= nil)
    if cities ~= nil then
        local rows = {}
        for _, c in cities:Members() do rows[#rows + 1] = { id = c:GetID(), city = c } end
        table.sort(rows, function(x, y) return x.id < y.id end)
        put('cities.count', #rows)
        for n, item in ipairs(rows) do
            local c = item.city
            local k = 'cities.items.' .. n .. '.'
            put(k .. 'city_id', item.id)
            put(k .. 'name', localized(c:GetName()))
            local q = safe(function() return c:GetBuildQueue() end)
            put(k .. 'queue_available', q ~= nil)
            local size = nil
            if q ~= nil then size = safe(function() return q:GetSize() end) end
            put(k .. 'queue_size', size)
            if q ~= nil and type(size) == 'number' and size > 0 then
                for i = 0, size - 1 do
                    local e = safe(function() return q:GetAt(i) end)
                    local ek = k .. 'queue.' .. i .. '.'
                    put(ek .. 'index', i)
                    if e ~= nil then
                        local kind, name = nil, nil
                        if e.UnitType ~= nil then
                            kind = 'unit'
                            name = safe(function() return GameInfo.Units[e.UnitType].UnitType end)
                        elseif e.BuildingType ~= nil then
                            kind = 'building'
                            name = safe(function() return GameInfo.Buildings[e.BuildingType].BuildingType end)
                        elseif e.DistrictType ~= nil then
                            kind = 'district'
                            name = safe(function() return GameInfo.Districts[e.DistrictType].DistrictType end)
                        elseif e.ProjectType ~= nil then
                            kind = 'project'
                            name = safe(function() return GameInfo.Projects[e.ProjectType].ProjectType end)
                        end
                        put(ek .. 'kind', kind)
                        put(ek .. 'item', name)
                    end
                end
            end
        end
    end
end
'''


def _values(node):
    if not isinstance(node, dict) or any(not (isinstance(k, str) and k.isdigit()) for k in node):
        return []
    return [node[k] for k in sorted(node, key=int)]


def _indexed(node):
    return [v for v in _values(node) if isinstance(v, dict)]


def _shape(row):
    unknown = []
    b = row.get("blockers") if isinstance(row.get("blockers"), dict) else {}
    blockers = {
        "available": b.get("available") is True,
        "first": b.get("first"),
        "all": _values(b.get("list")),
        "count": b.get("count"),
    }
    if not blockers["available"]:
        unknown.append("blockers")

    n = row.get("notifications") if isinstance(row.get("notifications"), dict) else {}
    active = _indexed(n.get("items"))
    notifications = {
        "available": n.get("available") is True,
        "complete": n.get("complete") is True,
        "active": active,
        "count": len(active),
    }
    if not notifications["available"] or not notifications["complete"]:
        unknown.append("notifications")

    p = row.get("popups") if isinstance(row.get("popups"), dict) else {}
    items = p.get("items") if isinstance(p.get("items"), dict) else {}
    popups = {
        "available": p.get("available") is True,
        "open": sorted(k for k, v in items.items() if isinstance(v, dict) and v.get("open") is True),
        "present": sorted(items),
        "checked": len(items),
    }
    if not popups["available"]:
        unknown.append("popups")

    a = row.get("artifact") if isinstance(row.get("artifact"), dict) else {}
    artifact = {k: a.get(k) for k in (
        "api_ok", "pending", "unit_id", "x", "y", "index_ok", "index", "object_ok", "type",
        "acting_player", "target_player", "acting_name", "target_name", "acting_era", "target_era",
        "choice", "option_count")}
    artifact["options"] = _indexed(a.get("options"))
    if a.get("api_ok") is not True:
        unknown.append("artifact")
    elif a.get("pending") is True and (a.get("index_ok") is not True or a.get("object_ok") is not True):
        unknown.append("artifact_object")

    r = row.get("religion") if isinstance(row.get("religion"), dict) else {}
    religion = {k: r.get(k) for k in (
        "available", "beliefs_earned", "beliefs_equipped", "religion_created", "religion_type",
        "pantheon", "pantheon_type", "list_available", "additional_belief_due",
        "offered_available", "offered_count", "offered_unknown")}
    religion["existing"] = _values(r.get("existing"))
    religion["offered"] = _indexed(r.get("offered"))
    if r.get("available") is not True:
        unknown.append("religion")
    elif r.get("additional_belief_due") is None:
        unknown.append("religion_belief_state")
    elif r.get("additional_belief_due") is True and r.get("offered_available") is not True:
        unknown.append("religion_offered")

    cities = []
    c = row.get("cities") if isinstance(row.get("cities"), dict) else {}
    for item in _indexed(c.get("items")):
        queue = []
        qnode = item.get("queue") if isinstance(item.get("queue"), dict) else {}
        if qnode and all(isinstance(k, str) and k.isdigit() for k in qnode):
            for key in sorted(qnode, key=int):
                entry = qnode[key]
                if isinstance(entry, dict):
                    queue.append({"index": entry.get("index", int(key)), "kind": entry.get("kind"),
                                  "item": entry.get("item")})
        cities.append({"city_id": item.get("city_id"), "name": item.get("name"),
                       "queue_available": item.get("queue_available") is True,
                       "queue_size": item.get("queue_size"), "queue": queue})
        if item.get("queue_available") is not True or item.get("queue_size") is None:
            unknown.append("city_queue:%s" % item.get("city_id"))
    if c.get("available") is not True:
        unknown.append("cities")

    return {
        "source": "InGame",
        "blockers": blockers,
        "notifications": notifications,
        "popups": popups,
        "artifact": artifact,
        "religion": religion,
        "cities": cities,
        "writes": {
            "artifact": "choose_artifact" if artifact.get("pending") is True else None,
            "belief": "add_belief" if religion.get("additional_belief_due") is True else None,
            "queue": ["queue_append", "queue_place", "queue_remove", "queue_move", "queue_swap"],
            "spy_escape": "runner-owned spy_escape (not in play_decisions)",
        },
        "unknown": unknown,
    }


def dispatch(name, args, api):
    if name != "get_pending_decisions" or not isinstance(args, dict) or args:
        raise ValueError("get_pending_decisions 不接受参数")
    return _capture(api, lambda session: _shape(_probe(api, session, _QUERY)))
