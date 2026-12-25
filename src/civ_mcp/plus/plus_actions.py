"""只读：本地单位的官方特殊命令/操作候选目标与条件查询（InGame，玩家视角）。

只调用 UnitManager.CanStart* / Get*Targets 与 GameInfo 行定义；不请求任何动作，
不改值，不调用 GameCore_Tuner。未知/缺失 API 保持 null，不猜结果。
"""
from __future__ import annotations

import json
import re

from .plus_api import tool
from .plus_observe import _capture, _probe

INT = {"type": "integer", "minimum": 0, "maximum": 2147483647}
TYPE = {"type": "string", "pattern": "^[A-Z][A-Z0-9_]{0,127}$"}

TOOLS = [
    tool(
        "get_unit_special_actions",
        "只读查询一支本地单位的官方特殊动作（非英雄/氏族）：EXCAVATE、EVANGELIZE_BELIEF、"
        "宗教治疗、谴责异教、植树、清理污染、伞降、劫商路、文明特殊、天启预言者、僵尸、结社专属等。"
        "返回每项定义的 possible/available 与失败原因；可给出动作当前候选目标（战役单位、目标格、"
        "相邻改良的目标格、僵尸间谍目标）。build_improvement_adjacent 的可选 improvement 参数"
        "（IMPROVEMENT_*）用于查该改良的候选格；省略时只列引擎提供的可建改良，不猜目标。",
        {"unit_id": INT, "improvement": TYPE},
        ["unit_id"],
    )
]

ACTIONS = {
    "excavate": ("operation", "UNITOPERATION_EXCAVATE", "self"),
    "evangelize_belief": ("operation", "UNITOPERATION_EVANGELIZE_BELIEF", "self"),
    "religious_heal": ("operation", "UNITOPERATION_RELIGIOUS_HEAL", "self"),
    "convert_barbarians": ("operation", "UNITOPERATION_CONVERT_BARBARIANS", "self"),
    "plant_forest": ("operation", "UNITOPERATION_PLANT_FOREST", "self"),
    "clear_contamination": ("operation", "UNITOPERATION_CLEAR_CONTAMINATION", "self"),
    "retrain": ("operation", "UNITOPERATION_RETRAIN", "self"),
    "cause_disaster": ("operation", "UNITOPERATION_CAUSE_DISASTER", "self"),
    "condemn_heretic": ("command", "UNITCOMMAND_CONDEMN_HERETIC", "self"),
    "plunder_trade_route": ("command", "UNITCOMMAND_PLUNDER_TRADE_ROUTE", "self"),
    "district_production": ("command", "UNITCOMMAND_DISTRICT_PRODUCTION", "self"),
    "wonder_production": ("command", "UNITCOMMAND_WONDER_PRODUCTION", "self"),
    "harvest_wonder": ("command", "UNITCOMMAND_HARVEST_WONDER", "self"),
    "project_production": ("command", "UNITCOMMAND_PROJECT_PRODUCTION", "self"),
    "building_production": ("command", "UNITCOMMAND_BUILDING_PRODUCTION", "self"),
    "release_levy": ("command", "UNITCOMMAND_RELEASE_LEVY", "self"),
    "spread_dissent": ("command", "UNITCOMMAND_SPREAD_DISSENT", "self"),
    "paradrop": ("command", "UNITCOMMAND_PARADROP", "target"),
    "move_jump": ("command", "UNITCOMMAND_MOVE_JUMP", "target"),
    "priority_target": ("command", "UNITCOMMAND_PRIORITY_TARGET", "target"),
    "soothsayer_sacrifice": ("operation", "UNITOPERATION_SOOTHSAYER_SACRIFICE", "target"),
    "build_improvement_adjacent": ("operation", "UNITOPERATION_BUILD_IMPROVEMENT_ADJACENT", "improve"),
    "spy_zombify": ("operation", "UNITOPERATION_SPY_ZOMBIFY", "spy"),
}

_ACTIONS_LUA = "{\n" + "\n".join(
    f'  {name}={{kind="{kind}", type="{official}", mode="{mode}"}},'
    for name, (kind, official, mode) in sorted(ACTIONS.items())
) + "\n  }"

_QUERY = r'''
do
  local ACTIONS = __ACTIONS__
  local function emit(path, value) put(path, value) end
  local function emitReasons(prefix, result)
    local list = type(result) == "table" and result[UnitOperationResults.FAILURE_REASONS] or nil
    if type(list) ~= "table" then return end
    local n = 0
    for _, v in ipairs(list) do
      if n >= 12 then break end
      n = n + 1
      local text = safe(function() return Locale.Lookup(v) end)
      if type(text) ~= "string" or text == "" then text = tostring(v):gsub("[|\r\n]", " ") end
      emit(prefix .. n, text)
    end
    emit(prefix .. "count", n)
  end
  local function sortRows(rows)
    table.sort(rows, function(a, b)
      if a.index ~= b.index then return a.index < b.index end
      return a.x < b.x
    end)
  end
  local function emitTargets(prefix, rows)
    sortRows(rows)
    emit(prefix .. "count", #rows)
    for i, row in ipairs(rows) do
      local p = prefix .. i .. "."
      emit(p .. "index", row.index); emit(p .. "x", row.x); emit(p .. "y", row.y)
      if row.available ~= nil then emit(p .. "available", row.available) end
      if row.result ~= nil then emitReasons(p .. "reasons.", row.result) end
    end
  end

  local uid = __UID__
  local u = nil
  for _, v in player:GetUnits():Members() do
    if v:GetID() == uid and v:GetOwner() == me then u = v; break end
  end
  emit("found", u ~= nil)
  if u == nil then return end
  local info = safe(function() return GameInfo.Units[u:GetType()] end)
  emit("unit_id", u:GetID())
  emit("unit_type", info and info.UnitType or nil)
  emit("x", safe(function() return u:GetX() end))
  emit("y", safe(function() return u:GetY() end))
  emit("moves", safe(function() return u:GetMovesRemaining() end))
  emit("damage", safe(function() return u:GetDamage() end))
  emit("max_damage", safe(function() return u:GetMaxDamage() end))
  emit("combat", safe(function() return u:GetCombat() end))
  emit("religious_strength", safe(function() return u:GetReligiousStrength() end))
  emit("build_charges", safe(function() return u:GetBuildCharges() end))
  emit("spread_charges", safe(function() return u:GetSpreadCharges() end))
  emit("religious_heal_charges", safe(function() return u:GetReligiousHealCharges() end))
  emit("disaster_charges", safe(function() return u:GetDisasterCharges() end))
  emit("action_charges", safe(function() return u:GetActionCharges() end))
  emit("spy_operation", safe(function() return u:GetSpyOperation() end))

  local cmdPlotsKey = (UnitCommandResults and UnitCommandResults.PLOTS) or "PLOTS"
  local cmdModsKey = (UnitCommandResults and UnitCommandResults.MODIFIERS) or
    ((CityCommandResults ~= nil) and CityCommandResults.MODIFIERS) or "MODIFIERS"
  local targetMark = ((CityCommandResults ~= nil) and CityCommandResults.MODIFIER_IS_TARGET) or
    (UnitCommandResults and UnitCommandResults.MODIFIER_IS_TARGET) or
    (UnitOperationResults and UnitOperationResults.MODIFIER_IS_TARGET) or "MODIFIER_IS_TARGET"
  local opPlotsKey = UnitOperationResults.PLOTS
  local improvement = __IMPROVEMENT__
  local visibility = safe(function() return PlayersVisibility[me] end)
  local function visible(x, y)
    if visibility == nil or type(x) ~= "number" or type(y) ~= "number" then return false end
    return safe(function() return visibility:IsVisible(x, y) == true end) == true
  end
  local names = {}
  for name in pairs(ACTIONS) do names[#names + 1] = name end
  table.sort(names)

  for _, name in ipairs(names) do
    local spec = ACTIONS[name]
    local p = "act." .. name .. "."
    emit(p .. "kind", spec.kind)
    emit(p .. "type", spec.type)
    local row = safe(function()
      if spec.kind == "command" then return GameInfo.UnitCommands[spec.type] end
      return GameInfo.UnitOperations[spec.type]
    end)
    local defined = row ~= nil and row.Hash ~= nil
    emit(p .. "defined", defined)
    if defined then
      emit(p .. "interface_mode", row.InterfaceMode)
      local hash = row.Hash
      if spec.mode == "self" then
        if spec.kind == "command" then
          emit(p .. "possible", safe(function() return UnitManager.CanStartCommand(u, hash, true) end))
          local q = safe(function()
            local ok, result = UnitManager.CanStartCommand(u, hash, false, true)
            return {ok=ok, result=result}
          end)
          emit(p .. "available", q and q.ok)
          if q ~= nil then emitReasons(p .. "reasons.", q.result) end
        else
          emit(p .. "possible", safe(function() return UnitManager.CanStartOperation(u, hash, nil, true) end))
          local q = safe(function()
            local ok, result = UnitManager.CanStartOperation(u, hash, nil, false,
              OperationResultsTypes.NO_TARGETS)
            return {ok=ok, result=result}
          end)
          emit(p .. "available", q and q.ok)
          if q ~= nil then emitReasons(p .. "reasons.", q.result) end
        end
      elseif spec.mode == "target" and spec.kind == "command" then
        emit(p .. "possible", safe(function() return UnitManager.CanStartCommand(u, hash, true) end))
        local targets = safe(function() return UnitManager.GetCommandTargets(u, hash) end)
        local rows = {}
        local haveTable = type(targets) == "table" and type(targets[cmdPlotsKey]) == "table"
        if haveTable then
          local mods = targets[cmdModsKey]
          for i, index in ipairs(targets[cmdPlotsKey]) do
            local allowed = true
            if name == "priority_target" then
              allowed = type(mods) == "table" and mods[i] == targetMark
            end
            if allowed then
              local plot = safe(function() return Map.GetPlotByIndex(index) end)
              if plot ~= nil then
                local x, y = plot:GetX(), plot:GetY()
                if visible(x, y) then
                  local params = {}
                  params[UnitCommandTypes.PARAM_X] = x
                  params[UnitCommandTypes.PARAM_Y] = y
                  local q = safe(function()
                    local ok, result = UnitManager.CanStartCommand(u, hash, params)
                    return {ok=ok, result=result}
                  end)
                  rows[#rows + 1] = {index=index, x=x, y=y, available=q and q.ok, result=q and q.result}
                end
              end
            end
          end
          emitTargets(p .. "targets.", rows)
          local available = false
          for _, r in ipairs(rows) do if r.available == true then available = true end end
          emit(p .. "available", available)
        else
          emit(p .. "available", nil)
        end
      elseif spec.mode == "target" then
        emit(p .. "possible", safe(function() return UnitManager.CanStartOperation(u, hash, nil, true) end))
        local targets = safe(function() return UnitManager.GetOperationTargets(u, hash) end)
        local rows = {}
        if type(targets) == "table" and type(targets[opPlotsKey]) == "table" then
          for _, index in ipairs(targets[opPlotsKey]) do
            local plot = safe(function() return Map.GetPlotByIndex(index) end)
            if plot ~= nil then
              local x, y = plot:GetX(), plot:GetY()
              if visible(x, y) then
                local params = {}
                params[UnitOperationTypes.PARAM_X] = x
                params[UnitOperationTypes.PARAM_Y] = y
                local q = safe(function()
                  local ok, result = UnitManager.CanStartOperation(u, hash, nil, params)
                  return {ok=ok, result=result}
                end)
                rows[#rows + 1] = {index=index, x=x, y=y, available=q and q.ok, result=q and q.result}
              end
            end
          end
          emitTargets(p .. "targets.", rows)
          local available = false
          for _, r in ipairs(rows) do if r.available == true then available = true end end
          emit(p .. "available", available)
        else
          emit(p .. "available", nil)
        end
      elseif spec.mode == "improve" then
        local loose = safe(function()
          local ok, result = UnitManager.CanStartOperation(u, hash, nil, {}, true)
          return {ok=ok, result=result}
        end)
        if loose ~= nil and type(loose.result) == "table" and
            type(loose.result[UnitOperationResults.IMPROVEMENTS]) == "table" then
          local count = 0
          for _, value in ipairs(loose.result[UnitOperationResults.IMPROVEMENTS]) do
            local ir = safe(function() return GameInfo.Improvements[value] end)
            if ir ~= nil and ir.ImprovementType ~= nil then
              count = count + 1
              emit(p .. "offered_improvements." .. count, ir.ImprovementType)
            end
          end
          emit(p .. "offered_improvements.count", count)
        end
        local ir = nil
        if type(improvement) == "string" then
          ir = safe(function() return GameInfo.Improvements[improvement] end)
        end
        local valid = nil
        if type(improvement) == "string" then
          valid = ir ~= nil and ir.ImprovementType == improvement and ir.Hash ~= nil
        end
        emit(p .. "improvement_valid", valid)
        local rows = {}
        if valid == true then
          local tp = {}
          tp[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = ir.Hash
          local targets = safe(function() return UnitManager.GetOperationTargets(u, hash, tp) end)
          if type(targets) == "table" and type(targets[opPlotsKey]) == "table" then
            for _, index in ipairs(targets[opPlotsKey]) do
              local plot = safe(function() return Map.GetPlotByIndex(index) end)
              if plot ~= nil then
                local x, y = plot:GetX(), plot:GetY()
                if visible(x, y) then
                  local params = {}
                  params[UnitOperationTypes.PARAM_X] = x
                  params[UnitOperationTypes.PARAM_Y] = y
                  params[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = ir.Hash
                  local q = safe(function()
                    local ok, result = UnitManager.CanStartOperation(u, hash, nil, params)
                    return {ok=ok, result=result}
                  end)
                  rows[#rows + 1] = {index=index, x=x, y=y, available=q and q.ok, result=q and q.result}
                end
              end
            end
            emitTargets(p .. "targets.", rows)
            local available = false
            for _, r in ipairs(rows) do if r.available == true then available = true end end
            emit(p .. "available", available)
          else
            emit(p .. "available", nil)
          end
        else
          emit(p .. "available", nil)
        end
      elseif spec.mode == "spy" then
        local plot = safe(function() return Map.GetPlot(u:GetX(), u:GetY()) end)
        if plot ~= nil and visible(plot:GetX(), plot:GetY()) then
          local q = safe(function()
            local ok, result = UnitManager.CanStartOperation(u, hash, plot, false, true)
            return {ok=ok, result=result}
          end)
          emit(p .. "possible", q and q.ok)
          emit(p .. "available", q and q.ok)
          if q ~= nil then
            emitReasons(p .. "reasons.", q.result)
            local list = type(q.result) == "table" and q.result[opPlotsKey] or nil
            if type(list) == "table" then
              local rows = {}
              for _, index in ipairs(list) do
                local target = safe(function() return Map.GetPlotByIndex(index) end)
                if target ~= nil then
                  local tx, ty = target:GetX(), target:GetY()
                  if visible(tx, ty) then rows[#rows + 1] = {index=index, x=tx, y=ty} end
                end
              end
              emitTargets(p .. "targets.", rows)
            end
          end
        else
          emit(p .. "possible", nil)
          emit(p .. "available", nil)
        end
      end
    end
  end
end
'''


def _validate(args):
    if not isinstance(args, dict) or not {"unit_id"} <= args.keys() <= {"unit_id", "improvement"}:
        raise ValueError("传 unit_id，可选 improvement")
    uid = args["unit_id"]
    if type(uid) is not int or not 0 <= uid <= 2147483647:
        raise ValueError("unit_id 须为非负32位整数")
    if "improvement" in args:
        value = args["improvement"]
        if not isinstance(value, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", value):
            raise ValueError("improvement 须为大写 Type")


def query(api, args):
    _validate(args)
    from ..extensions import get_registry
    ext_lua = "\n".join(get_registry().unit_action_lua_hooks)
    code = (_QUERY.replace("__ACTIONS__", _ACTIONS_LUA)
                  .replace("__UID__", str(args["unit_id"]))
                  .replace("__IMPROVEMENT__", json.dumps(args.get("improvement"))))
    if ext_lua:
        anchor = 'emit("unit_type", info and info.UnitType or nil)'
        code = code.replace(anchor, anchor + "\n" + ext_lua, 1)

    def collect(session):
        row = _probe(api, session, code)
        if row.get("found") is not True:
            raise ValueError("未找到该本地单位，请使用完整 unit_id")
        row["source"] = "InGame"
        return row

    return _capture(api, collect)


def dispatch(name, args, api):
    if name != "get_unit_special_actions":
        raise ValueError("未知只读工具")
    return query(api, args)
