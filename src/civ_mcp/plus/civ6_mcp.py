# -*- coding: utf-8 -*-
"""
civ6 plus 内置开局、观测和单人测试工具。统一入口为 civ6-plus。

设计要点：
  * 开局设置的真身是 GameConfiguration / MapConfiguration / PlayerConfigurations
    三个 C++ 侧配置对象；Parameters 表给出 ParameterId -> (ConfigurationGroup,
    ConfigurationId, Hash) 映射。写值必须按 Hash 列决定要不要 DB.MakeHash。
  * 「开始游戏」的唯一入口是 Network.HostGame(ServerType.SERVER_TYPE_NONE)
    （AdvancedSetup.lua:1482、TutorialSetup.lua:150）。
  * 前端 Lua 没有 io 库，所以配置走「生成 Lua 文件」而不是「运行时读 JSON」。
  * 零点击安装方式是往游戏本体的 FrontEnd.xml 挂一个 LuaContext，
    不需要在模组列表里勾选任何东西。
"""

import json
import os
import re
import shutil
import base64
import secrets
import importlib
import subprocess
import sys
import time
import pathlib
import datetime

# --------------------------------------------------------------------------
# 路径
# --------------------------------------------------------------------------
from civ_mcp import paths
from civ_mcp.version import VERSION
GAME = paths.game_root()
EXE_DX12 = GAME / "Base/Binaries/Win64Steam/CivilizationVI_DX12.exe"
EXE_GL = GAME / "Base/Binaries/Win64Steam/CivilizationVI.exe"
FE_DIR = GAME / "Base/Assets/UI/FrontEnd"
FE_XML = FE_DIR / "FrontEnd.xml"
FE_LUA = FE_DIR / "AIStartup.lua"
FE_BAK = FE_DIR / "FrontEnd.xml.aistartup.bak"

MODS_DST = paths.USER / 'Mods'
LOGS = paths.LOCAL / 'Logs'
LUA_LOG = LOGS / "Lua.log"
UI_LOG = LOGS / "UserInterface.log"
CFG_DB = paths.LOCAL / 'Cache/DebugConfiguration.sqlite'

PROJ = paths.HOME
DATA = PROJ / "data"
MANIFEST = pathlib.Path(__file__).with_name('parameters.json')
LAST_CFG = DATA / "last_config.json"      # 最近一次完整配置，供 seal 还原用

MARK = "AIStartup"           # 幂等标记
SERVER = 'civ6 plus'
from .plus_api import Resident, save_json, tool
from . import plus_boot as boot, plus_mode, plus_modes as modes
import threading

# --------------------------------------------------------------------------
# Lua 模板
# --------------------------------------------------------------------------
LUA_TEMPLATE = r"""-- ============================================================
--  AIStartup.lua  --  Civ VI 无点击开局编排
--  由 civ6 plus 生成，请勿手改
--  生成时间: __STAMP__
-- ============================================================

local Config = __CONFIG__

-- 参数映射（编译期从 DebugConfiguration.sqlite 注入，运行时零 DB 依赖）
local PARAMS = __PARAMS__

-- 地图尺寸的玩家/城邦上下限（同上，编译期注入）
local MAPSIZES = __MAPSIZES__

local TAG = "[AIStartup] "
local function log(s) print(TAG .. tostring(s)) end

log('PLUS_BOOT='..tostring(Config and Config.boot))
log("AIStartup 已载入（v__VERSION__），enabled=" .. tostring(Config and Config.enabled)
    .. " dryRun=" .. tostring(Config and Config.dryRun))
-- A sealed hot reload must install NO handlers, not even a tick that returns.
if not Config or not Config.enabled then return end

local done = false
local diagDone = false
local bootTime = os.time()

-- Parameters 表给出参数到配置对象的映射（Group / Id / 是否需要 hash）
-- 优先用编译期注入的 PARAMS；DB 回退只在老路径可用时生效。
local function meta(pid)
    local m = PARAMS[pid]
    if m ~= nil then return m end
    local ok, r = pcall(function()
        return DB.Query("SELECT ConfigurationGroup, ConfigurationId, Hash FROM Parameters WHERE ParameterId = ? LIMIT 1", pid)
    end)
    if ok and r and r[1] then
        return { ConfigurationGroup = r[1].ConfigurationGroup,
                 ConfigurationId = r[1].ConfigurationId,
                 Hash = r[1].Hash }
    end
    return nil
end

local function writeParam(pid, value)
    if value == nil then return false end
    local m = meta(pid)
    if m == nil then
        error('未知参数 '..tostring(pid))
    end
    local v = value
    if m.Hash == 1 and type(v) == "string" then
        v = DB.MakeHash(v)
    end
    if m.ConfigurationGroup == "Game" then
        GameConfiguration.SetValue(m.ConfigurationId, v)
    elseif m.ConfigurationGroup == "Map" then
        MapConfiguration.SetValue(m.ConfigurationId, v)
    else
        error('配置组不支持 '..tostring(pid))
    end
    log(string.format("  %-22s = %-26s (%s.%s)", tostring(pid), tostring(value),
        tostring(m.ConfigurationGroup), tostring(m.ConfigurationId)))
    return true
end

-- 地图尺寸会牵动 玩家/城邦 上下限，这里复刻 MapSize_ValueChanged 的联动
local function mapSizeLimits(sizeType)
    if sizeType == nil then return nil end
    local x = MAPSIZES[sizeType]
    if x == nil then
        log("  !! 尺寸表里没有 " .. tostring(sizeType))
        return nil
    end
    MapConfiguration.SetMinMajorPlayers(x.minP)
    MapConfiguration.SetMaxMajorPlayers(x.maxP)
    MapConfiguration.SetMinMinorPlayers(x.minCS)
    MapConfiguration.SetMaxMinorPlayers(x.maxCS)
    log(string.format("  尺寸 %s -> 玩家 %d-%d(默认%d)，城邦 %d-%d(默认%d)",
        tostring(sizeType), x.minP, x.maxP, x.defP, x.minCS, x.maxCS, x.defCS))
    return x
end

local function applyPlayers(list)
    if list == nil then return 0 end
    -- 用配置里"实际参与"的 pid，
    -- 别假设人类玩家一定是 index 0。
    local partIds = nil
    local okIds, ids = pcall(function() return GameConfiguration.GetParticipatingPlayerIDs() end)
    if okIds and ids ~= nil and #ids > 0 then partIds = ids end

    local n = 0
    local touched = {}
    for _, p in ipairs(list) do
        local slot = p.slot
        if slot == nil then
            if p.human and partIds then slot = partIds[1] else slot = n end
        end
        local pc = PlayerConfigurations[slot]
        if pc == nil then
            error('槽位不存在 '..tostring(slot))
        end
        -- 人类槽不动（默认就是本地玩家）；AI 槽显式转成电脑
        if not p.human then
            pc:SetSlotStatus(SlotStatus.SS_COMPUTER)
            pc:SetMajorCiv()
        end
        local leader = p.leader
        if leader == nil or leader == "RANDOM" then
            pc:SetLeaderName(nil)
            pc:SetLeaderTypeName(nil)
            pc:SetLeaderRandomPoolID(LeaderRandomPoolTypes.LEADER_RANDOM_POOL_DEFAULT)
            log(string.format("  槽位%d 领袖=随机", slot))
        else
            pc:SetLeaderTypeName(leader)
            log(string.format("  槽位%d 领袖=%s", slot, tostring(leader)))
        end
        if p.difficulty then
            pc:SetValue("HANDICAP_TYPE_ID", DB.MakeHash(p.difficulty))
        end
        touched[slot] = true
        n = n + 1
    end
    -- 每个动过的槽都要广播一次，否则改动不生效
    for slot, _ in pairs(touched) do
        pcall(function() Network.BroadcastPlayerInfo(slot) end)
    end
    if n > 0 then
        GameConfiguration.SetParticipatingPlayerCount(n)
        log(string.format("  参与人数 = %d", n))
    end
    return n
end

local function apply()
    -- The local done flag cannot survive a frontend reload. Check before
    -- changing any parameters, even if the first HostGame hasn't returned.
    if not Config.boot or GameConfiguration.GetValue('CIV6_PLUS_BOOT') == Config.boot
        or Network.IsInSession() then
        log('  已在会话或相同 boot 已消费，不重复开局')
        return
    end
    log("==== 开始应用开局配置 ====")
    writeParam('Ruleset', Config.game.Ruleset)

    -- 1) 地图脚本优先：它决定后续哪些地图参数存在
    if Config.map and Config.map.Map then
        writeParam("Map", Config.map.Map)
    end

    -- 2) 地图尺寸 + 玩家/城邦上下限联动
    local limits = nil
    if Config.map and Config.map.MapSize then
        writeParam("MapSize", Config.map.MapSize)
        limits = mapSizeLimits(Config.map.MapSize)
    end

    -- 3) 其余地图参数
    if Config.map then
        for k, v in pairs(Config.map) do
            if k ~= "Map" and k ~= "MapSize" then
                writeParam(k, v)
            end
        end
    end

    -- 4) 游戏级参数
    if Config.game then
        local modeNames = {}
        local hasModes = false
        for k, v in pairs(Config.game) do
            if k:sub(1,9)=='GameMode_' then hasModes=true end
        end
        if hasModes then GameConfiguration.SetValue('GAMEMODE_RANDOM', false) end
        for k, v in pairs(Config.game) do
            if k~='Ruleset' then writeParam(k, v) end
        end
        if hasModes then
            for _,k in ipairs(__MODE_KEYS__) do
                local id=PARAMS[k].ConfigurationId
                local v=GameConfiguration.GetValue(id)
                local on=(v==true or v==1 or v=='1')
                if Config.game[k]~=nil then
                    assert(v~=nil and on==Config.game[k], 'mode readback mismatch '..k)
                end
                if on then
                    local raw='LOC_'..id..'_NAME'
                    modeNames[#modeNames+1]=(Locale and Locale.Bundle and Locale.Bundle(raw)) or raw
                end
            end
            GameConfiguration.SetValue('GAMEMODES_ENABLED_NAMES', #modeNames>0 and modeNames or nil)
        end
        if Config.game.CityStateCount == nil and limits then
            writeParam("CityStateCount", limits.defCS)
        end
    end

    -- 5) 种子
    if Config.gameSeed ~= nil then writeParam("GameRandomSeed", Config.gameSeed) end
    if Config.mapSeed ~= nil then writeParam("MapRandomSeed", Config.mapSeed) end
    if Config.gameSeed == nil and Config.mapSeed == nil then
        GameConfiguration.RegenerateSeeds()
        log("  种子：已随机重生成")
    end

    -- 6) 玩家槽位
    applyPlayers(Config.players)
    if Config.game.GameMode_Apocalypse then
        assert(tonumber(GameConfiguration.GetValue('GAME_REALISM'))==4,'GAME_REALISM mismatch')
    end
    if GameConfiguration.GetParticipatingPlayerCount then
        local count=GameConfiguration.GetParticipatingPlayerCount()
        if count then assert(count==#Config.players,'major player count mismatch') end
    end
    GameConfiguration.SetValue('CIV6_PLUS_BOOT',Config.boot)
    GameConfiguration.SetValue('GC_NATIVE_RUN',Config.run or '')
    assert(GameConfiguration.GetValue('CIV6_PLUS_BOOT')==Config.boot,'boot marker lost')
    if Config.run then assert(GameConfiguration.GetValue('GC_NATIVE_RUN')==Config.run,'run marker lost') end

    -- 7) 广播 + 开局
    Network.BroadcastGameConfig(true)
    if Config.enabled and not Config.dryRun then
        if Network.IsInSession() then
            log("  已在会话中，不重复开局")
        else
            -- 官方自动化后门：LoadScreen.lua:488 会判 Automation.IsAutoStartEnabled()，
            -- 为真就自己调 OnActivateButtonClicked()，等于点了"开始"。
            if Config.autoStart ~= false then
                local okA, errA = pcall(function() Automation.SetAutoStartEnabled(true) end)
                log("  Automation.SetAutoStartEnabled(true) -> " .. tostring(okA)
                    .. (okA and "" or ("  " .. tostring(errA))))
            end
            Events.SetGameEntryMethod("AI Startup")
            pcall(function() UI.PlaySound("Set_View_3D") end)
            assert(GameConfiguration.GetValue('CIV6_PLUS_BOOT') == Config.boot,'world changed before host')
            Config.hosted = true
            Network.HostGame(ServerType.SERVER_TYPE_NONE)
            log(">>> 已请求开局：Network.HostGame(SERVER_TYPE_NONE)")
        end
    else
        log("  dryRun / disabled：只写参数，不调用 HostGame")
    end
    log("==== 结束 ====")
end

local function tb(f)
    local ok, v = pcall(f)
    if not ok then return "ERR" end
    if v == nil then return "nil" end
    return tostring(v)
end

local function diag()
    log("DIAG GameCfg=" .. tb(function() return type(GameConfiguration) end)
        .. " MapCfg=" .. tb(function() return type(MapConfiguration) end)
        .. " PlayerCfgs=" .. tb(function() return type(PlayerConfigurations) end)
        .. " Network=" .. tb(function() return type(Network) end))
    log("DIAG PC0=" .. tb(function() return type(PlayerConfigurations[0]) end)
        .. " maxMajor=" .. tb(function() return MapConfiguration.GetMaxMajorPlayers() end)
        .. " maxMinor=" .. tb(function() return MapConfiguration.GetMaxMinorPlayers() end)
        .. " state=" .. tb(function() return GameConfiguration.GetGameState() end))
    log("DIAG partIds=" .. tb(function()
        local ids = GameConfiguration.GetParticipatingPlayerIDs()
        if ids == nil then return "nil" end
        local out = {}
        for i, v in ipairs(ids) do out[i] = tostring(v) end
        return tostring(#out) .. "[" .. table.concat(out, ",") .. "]"
    end))
end

-- 只要求核心配置对象存在；玩家槽位在 apply 内部各自做 nil 保护
local function ready()
    return GameConfiguration ~= nil and MapConfiguration ~= nil
end

local lastTry = -99
local lastWaitLog = -99

local function tick()
    if done then return end
    if Config == nil or Config.enabled == false then
        log("Config.enabled=false，本次不动作")
        done = true
        return
    end
    local now = os.time()
    local win = Config.windowSeconds or 120
    if (now - bootTime) > win or (Config.expires and now > Config.expires) then
        log(string.format("超出 %d 秒时间窗，放弃本次自动开局", win))
        done = true
        return
    end

    -- 首次进入时打一次全量诊断
    if not diagDone then
        diagDone = true
        local ok, err = pcall(diag)
        if not ok then log("!! diag 出错: " .. tostring(err)) end
    end

    if now - lastTry < 2 then return end
    lastTry = now

    if not ready() then
        if now - lastWaitLog >= 10 then
            lastWaitLog = now
            log("等待 GameConfiguration/MapConfiguration 就绪…")
        end
        return
    end

    done = true
    local ok, err = pcall(apply)
    if not ok then
        Config.hosted = false
        log("!! apply 出错: " .. tostring(err))
    end
end

local disposed = false
local onUpdate, onConfigured, onLoaded
local function detach(event, handler)
    if event and event.Remove then pcall(event.Remove, handler) end
end
local function shutdown()
    if disposed then return end
    disposed = true
    detach(Events.SystemUpdateUI, onUpdate)
    detach(Events.FinishedGameplayContentConfigure, onConfigured)
    detach(Events.LoadGameViewStateDone, onLoaded)
end
onUpdate = function()
    if disposed or done then return end
    tick()
    if done then
        detach(Events.SystemUpdateUI, onUpdate)
        if not Config.hosted then shutdown() end
    end
end
onConfigured = function(result)
    if disposed then return end
    if not done then onUpdate(); return end
    if not Config.hosted then return end
    local same = tb(function() return GameConfiguration.GetValue('CIV6_PLUS_BOOT') end)
    if same ~= Config.boot then return end
    local success = tb(function() return result and result.Success end)
    log('FinishedGameplayContentConfigure success=' .. success)
end
onLoaded = function()
    if disposed or not Config.hosted then return end
    local same = tb(function() return GameConfiguration.GetValue('CIV6_PLUS_BOOT') end)
    shutdown() -- consume even a stale, re-entrant or failed callback
    if same ~= Config.boot then return end
    log('LoadGameViewStateDone')
    if Config.dryRun or Config.autoStart == false then return end
    local ok, err = pcall(function() Events.LoadScreenClose() end)
    log('  Events.LoadScreenClose() -> ' .. tostring(ok) .. (ok and '' or ('  ' .. tostring(err))))
end
if ContextPtr and ContextPtr.SetShutdown then ContextPtr:SetShutdown(shutdown) end
Events.SystemUpdateUI.Add(onUpdate)
Events.FinishedGameplayContentConfigure.Add(onConfigured)
Events.LoadGameViewStateDone.Add(onLoaded)
"""

DEFAULT_CONFIG = {
    "enabled": True,
    "dryRun": False,
    "autoStart": True,
    "windowSeconds": 120,
    "gameSeed": None,
    "mapSeed": None,
    "map": {
        "Map": "Continents.lua",
        "MapSize": "MAPSIZE_SMALL",
        "WorldAge": 2,
        "Temperature": 2,
        "Rainfall": 2,
        "SeaLevel": 2,
        "Resources": 2,
        "StartPosition": 2,
    },
    "game": {
        # Explicit ruleset: mods may depend on expansion tables and types.
        "Ruleset": "RULESET_EXPANSION_2",
        "GameDifficulty": "DIFFICULTY_PRINCE",
        "GameSpeeds": "GAMESPEED_STANDARD",
        "GameStartEra": "ERA_ANCIENT",
        "NoBarbarians": 0,
        "NoGoodyHuts": 0,
    },
    "players": [
        {"slot": 0, "leader": "LEADER_TRAJAN", "human": True},
        {"slot": 1, "leader": "RANDOM", "human": False},
        {"slot": 2, "leader": "RANDOM", "human": False},
    ],
}

# --------------------------------------------------------------------------
# 枚举速查（来自 DebugConfiguration.sqlite，2026-11-26 实测）
# --------------------------------------------------------------------------
OPTIONS = {
    "mapScript": ["Continents.lua", "Fractal.lua", "InlandSea.lua", "Island_Plates.lua",
                  "Lakes.lua", "Pangaea.lua", "Seven_Seas.lua", "Shuffle.lua",
                  "Small_Continents.lua", "Terra.lua"],
    "mapSize": ["MAPSIZE_DUEL", "MAPSIZE_TINY", "MAPSIZE_SMALL", "MAPSIZE_STANDARD",
                "MAPSIZE_LARGE", "MAPSIZE_HUGE"],
    "difficulty": ["DIFFICULTY_SETTLER", "DIFFICULTY_CHIEFTAIN", "DIFFICULTY_WARLORD",
                   "DIFFICULTY_PRINCE", "DIFFICULTY_KING", "DIFFICULTY_EMPEROR",
                   "DIFFICULTY_IMMORTAL", "DIFFICULTY_DEITY"],
    "gameSpeed": ["GAMESPEED_ONLINE", "GAMESPEED_QUICK", "GAMESPEED_STANDARD",
                  "GAMESPEED_EPIC", "GAMESPEED_MARATHON"],
    "startEra": ["ERA_ANCIENT", "ERA_CLASSICAL", "ERA_MEDIEVAL", "ERA_RENAISSANCE",
                 "ERA_INDUSTRIAL", "ERA_MODERN", "ERA_ATOMIC", "ERA_INFORMATION"],
    "mapParamScale": {"1": "低/热/旱", "2": "标准", "3": "高/冷/湿", "4": "随机"},
    "parameterIds": {
        "game": ["Ruleset", "GameDifficulty", "GameSpeeds", "GameStartEra", "CityStateCount",
                 "NoBarbarians", "NoGoodyHuts", "NoDupeCivilizations", "NoDupeLeaders",
                 "TurnLimit", "MaxTurns", "GameCalendar", "NoTeams", "AlliesShareVisibility",
                 "GameRandomSeed", "Realism", *modes.MODES],
        "map": ["Map", "MapSize", "WorldAge", "Temperature", "Rainfall", "SeaLevel",
                "Resources", "StartPosition", "WorldWrap", "MapRandomSeed"],
    },
}

# --------------------------------------------------------------------------
# Lua 序列化
# --------------------------------------------------------------------------
def _lua(v, indent=0):
    pad = "    " * indent
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        if not v:
            return "{}"
        body = "".join(pad + "    " + _lua(i, indent + 1) + ",\n" for i in v)
        return "{\n" + body + pad + "}"
    if isinstance(v, dict):
        if not v:
            return "{}"
        out = []
        for k, val in v.items():
            key = k if re.fullmatch(r"[A-Za-z_]\w*", str(k)) else "[" + _lua(str(k)) + "]"
            out.append(pad + "    " + key + " = " + _lua(val, indent + 1) + ",")
        return "{\n" + "\n".join(out) + "\n" + pad + "}"
    raise TypeError(f"cannot serialize {type(v)} to lua")


def _dump_from_sqlite() -> dict:
    """manifest 缺失时的后备：直接从本机配置库取。"""
    import sqlite3
    con = sqlite3.connect("file:%s?mode=ro" % str(CFG_DB).replace("\\", "/"), uri=True)
    con.row_factory = sqlite3.Row
    params = {}
    for r in con.execute("SELECT * FROM Parameters"):
        pid = r["ParameterId"]
        if pid in params:
            continue
        params[pid] = {
            "ParameterId": pid,
            "ConfigurationGroup": r["ConfigurationGroup"],
            "ConfigurationId": r["ConfigurationId"],
            "Hash": r["Hash"],
        }
    sizes = [dict(r) for r in con.execute("SELECT * FROM MapSizes")]
    con.close()
    return {"parameters": params, "MapSizes": sizes}


def _param_tables() -> tuple[str, str]:
    """把 Parameters 映射与 MapSizes 上下限序列化成 Lua 常量。"""
    data = None
    if MANIFEST.exists():
        try:
            data = json.loads(MANIFEST.read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001
            data = None
    if not data or not data.get("parameters"):
        data = _dump_from_sqlite()

    params = {}
    for pid, p in data["parameters"].items():
        params[pid] = {
            "ConfigurationGroup": p["ConfigurationGroup"],
            "ConfigurationId": p["ConfigurationId"],
            "Hash": int(p.get("Hash") or 0),
        }

    sizes = {}
    for row in data.get("MapSizes") or []:
        if row.get("Domain") != "StandardMapSizes":
            continue
        sizes[row["MapSizeType"]] = {
            "minP": row["MinPlayers"],
            "maxP": row["MaxPlayers"],
            "defP": row["DefaultPlayers"],
            "minCS": row["MinCityStates"],
            "maxCS": row["MaxCityStates"],
            "defCS": row["DefaultCityStates"],
        }

    modes.extend(params)
    return _lua(params), _lua(sizes)


def render_lua(cfg: dict) -> str:
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    params_lua, sizes_lua = _param_tables()
    return (LUA_TEMPLATE
            .replace("__MODE_KEYS__", _lua(list(modes.MODES)))
            .replace("__PARAMS__", params_lua)
            .replace("__MAPSIZES__", sizes_lua)
            .replace("__STAMP__", stamp)
            .replace("__VERSION__", VERSION)
            .replace("__CONFIG__", _lua(cfg)))


# --------------------------------------------------------------------------
# 动作
# --------------------------------------------------------------------------
def _read(p: pathlib.Path) -> str:
    return p.read_text(encoding="utf-8-sig", errors="replace")


def status() -> str:
    lines = [f"{SERVER} v{VERSION}", ""]
    lines.append(f"游戏目录      : {GAME}  {'OK' if GAME.exists() else '缺失'}")
    lines.append(f"DX12 exe      : {'OK' if EXE_DX12.exists() else '缺失'}")
    lines.append(f"配置数据库    : {'OK' if CFG_DB.exists() else '缺失（先跑一次游戏）'}")

    running = _game_running()
    lines.append(f"游戏进程      : {'运行中' if running else '未运行'}")
    try:
        lines.append('下次启动模式  : '+plus_mode.parse(_options_path().read_bytes())[0]['label'])
    except (OSError, ValueError) as exc:
        lines.append('下次启动模式  : 未知 '+str(exc))

    # 前端注入状态
    if FE_XML.exists():
        installed = MARK + "_LuaContext" in _read(FE_XML) or 'ID="AIStartup"' in _read(FE_XML)
        lines.append(f"前端注入      : {'已安装' if installed else '未安装'}"
                     f"  (备份 {'存在' if FE_BAK.exists() else '无'})")
    lines.append(f"AIStartup.lua : {'OK' if FE_LUA.exists() else '缺失'}")

    arch = FE_LUA
    if arch.exists():
        txt = _read(arch)
        me = re.search(r"enabled\s*=\s*(true|false)", txt)
        md = re.search(r"dryRun\s*=\s*(true|false)", txt)
        ma = re.search(r"autoStart\s*=\s*(true|false)", txt)
        if me:
            state = f"enabled={me.group(1)}"
            if md:
                state += f" dryRun={md.group(1)}"
            if ma:
                state += f" autoStart={ma.group(1)}"
            state += ("  ← 休眠：你对游戏零干扰" if me.group(1) == "false"
                      else "  ← 激活：下次启动会自动开局")
            lines.append(f"注入开关      : {state}")

    # 模组形态
    mod_dir = MODS_DST / "AIStartup"
    lines.append(f"模组副本      : {'已部署' if (mod_dir / 'AIStartup.modinfo').exists() else '无'}")

    source = PROJ / 'UI' / 'AIStartup.lua'
    lines.append('本地与游戏副本: '+('尚无本地快照（首次使用或迁移）' if not source.exists() else '相同' if arch.exists() and source.read_bytes()==arch.read_bytes() else '不一致或未部署'))
    lines.append('Tuner 状态    : '+json.dumps(API.session(), ensure_ascii=False))
    try:
        orders_ready=API.preflight()
        lines.append('内置游戏接口  : in-process ASGI（无需外部服务）')
        lines.append('单位指令路由  : '+('已注册' if orders_ready else '未注册'))
        lines.append('城邦征兵路由  : '+('已注册' if getattr(API,'levy_ready',False) else '未注册'))
        lines.append('综合操作路由  : '+('已注册' if getattr(API,'play_ready',False) else '未注册'))
        from .. import tool_groups
        grp = tool_groups.summarize_groups(t['name'] for t in TOOLS)
        lines.append(f"工具分组标签  : [玩家]/{len(grp['player'])} · [全知]/{len(grp['omniscient'])} · [作弊]/{len(grp['cheat'])} (+社区与[顾问]组，交宿主工具门控按需加载)")
    except Exception as exc:
        lines.append(f'内置游戏接口  : 不可用 {exc}')

    if LUA_LOG.exists():
        lines.append(f"Lua.log       : {LUA_LOG.stat().st_size} bytes, "
                     f"mtime {datetime.datetime.fromtimestamp(LUA_LOG.stat().st_mtime):%Y-%m-%d %H:%M:%S}")
    return "\n".join(lines)


def options() -> str:
    out = ["# 可调参数速查（ParameterId -> 取值）", ""]
    out.append("## 参数 Id 清单")
    out.append("game: " + ", ".join(OPTIONS["parameterIds"]["game"]))
    out.append("map : " + ", ".join(OPTIONS["parameterIds"]["map"]))
    out.append("")
    out.append("## 枚举")
    for k in ("mapScript", "mapSize", "difficulty", "gameSpeed", "startEra"):
        out.append(f"- {k}: " + ", ".join(OPTIONS[k]))
    out.append("- 地图数值参数 (WorldAge/Temperature/Rainfall/SeaLevel/Resources): "
               "1=低/热/旱 2=标准 3=高/冷/湿 4=随机")
    out.append("")
    out.append("## 配置形状")
    out.append(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2))
    return "\n".join(out)


def install() -> str:
    """把 AIStartup 挂进游戏前端（零点击：启动即生效）。"""
    if not FE_XML.exists():
        return f"FAIL: 找不到 {FE_XML}"
    xml = FE_XML.read_bytes().decode('utf8')
    if 'ID="AIStartup"' in xml:
        boot.verify_xml(FE_XML, FE_BAK)
        return "已安装，备份与注入差异已核验"

    anchor = re.compile(r'([ \t]*<LuaContext\s+ID="MainMenu"[^>]*/>\r?\n)')
    m = anchor.search(xml)
    if not m:
        return "FAIL: FrontEnd.xml 里找不到 MainMenu 的 LuaContext 锚点，未修改"

    if FE_BAK.exists() and FE_BAK.read_bytes() != FE_XML.read_bytes():
        raise ValueError('已有不同版本备份，请先人工核对，未覆盖')
    if not FE_BAK.exists():
        shutil.copy2(FE_XML, FE_BAK)
    if FE_BAK.read_bytes()!=FE_XML.read_bytes():
        raise ValueError('备份校验失败')
    inject = m.group(1) + boot.NODE + ('\r\n' if m.group(1).endswith('\r\n') else '\n')
    new_xml = xml[:m.start()] + inject + xml[m.end():]
    boot.put(FE_XML, new_xml.encode('utf8'), DATA)
    boot.verify_xml(FE_XML, FE_BAK)
    return (f"已注入前端 LuaContext\n  备份: {FE_BAK}\n"
            f"  修改: {FE_XML}\n  下一步: inspect_standard_game")

def uninstall() -> str:
    if not FE_BAK.exists():
        return "没有备份，无法还原（可能从未安装）"
    if FE_XML.read_bytes() != FE_BAK.read_bytes():
        boot.verify_xml(FE_XML, FE_BAK)
        boot.put(FE_XML, FE_BAK.read_bytes(), DATA)
    if FE_LUA.exists():
        boot.backup(FE_LUA, DATA)
        FE_LUA.unlink()
    return f"已还原 {FE_XML}，并删除 {FE_LUA}"


def set_start(cfg: dict, *, token=None, lab=False) -> str:
    merged = resolve(cfg)
    if merged['enabled']:
        plus_mode.require_developer(_options_path())
        modes.preflight(merged,GAME,CFG_DB)
    stamp = token or secrets.token_hex(12)
    values = dict(merged, boot=stamp, expires=int(time.time())+merged['windowSeconds'])
    if lab:
        values['run'] = 'GC_PLUS_' + stamp
    lua = render_lua(values)

    # 工程留档（唯一真相源）
    arch = PROJ / "UI" / "AIStartup.lua"
    arch.parent.mkdir(parents=True, exist_ok=True)
    if FE_XML.exists() and 'ID="AIStartup"' in _read(FE_XML):
        boot.verify_xml(FE_XML, FE_BAK)
    boot.put(arch, lua.encode('utf8'), DATA)

    # 记住完整配置，seal 时用它还原（只把 enabled 拧回 false）
    DATA.mkdir(parents=True, exist_ok=True)
    save_json(LAST_CFG, merged)

    # 游戏生效位置：只有已挂上 LuaContext 时才同步过去（避免往游戏目录扔孤儿文件）
    target = "仅留档（请安装后重新设置）"
    if FE_XML.exists() and 'ID="AIStartup"' in _read(FE_XML) and FE_DIR.exists():
        boot.put(FE_LUA, lua.encode('utf8'), DATA)
        target = str(FE_LUA)

    return (f"配置已写入\n  留档: {arch}\n  生效: {target}\n"
            f"  enabled={merged['enabled']} dryRun={merged['dryRun']} "
            f"map={merged['map'].get('Map')}/{merged['map'].get('MapSize')} "
            f"players={len(merged['players'])}")


def launch(wait: int = 0) -> str:
    if not EXE_DX12.exists():
        return f"FAIL: 找不到 {EXE_DX12}"
    if _game_running():
        return ("游戏已在运行。前端 LuaContext 只在启动时加载 —— "
                "要让它生效必须先退出游戏再启动。")
    subprocess.Popen([str(EXE_DX12)], cwd=str(EXE_DX12.parent), close_fds=True)
    return "已请求启动 CivilizationVI_DX12.exe；不表示已经进图，请用 get_session_state 验证。"


def _game_running() -> bool:
    if sys.platform!='win32':
        from civ_mcp.game_launcher import is_game_running
        return is_game_running()
    return bool(_game_pids())


def _game_pids():
    import csv, time
    last_exc = None
    for attempt in range(3):
        try:
            proc = subprocess.run(['tasklist','/FO','CSV','/NH'],
                                  capture_output=True, text=True, errors='replace', check=True,timeout=10)
            break
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(0.15)
    else:
        raise last_exc
    rows = list(csv.reader(proc.stdout.splitlines()))
    if not any(len(r)>1 and r[1].isdigit() for r in rows):
        raise RuntimeError('无法核验游戏进程')
    return [int(row[1]) for row in rows if row and row[0].casefold() in
            ('civilizationvi.exe','civilizationvi_dx12.exe','civilizationvi_dx11.exe')]


def _options_path():
    return LOGS.parent / 'AppOptions.txt'


def _startup_asleep():
    if (MODS_DST / 'AIStartup' / 'AIStartup.modinfo').exists():
        return False
    if not FE_XML.is_file():
        return False
    if 'ID="AIStartup"' not in _read(FE_XML):
        return True
    return FE_LUA.is_file() and re.findall(rb'(?m)^\s*enabled\s*=\s*(\w+)',FE_LUA.read_bytes()) == [b'false']


def game_mode(args):
    if args.keys()-{'mode','confirm'}:
        raise ValueError('仅接受 mode 和 confirm')
    return plus_mode.switch(_options_path(), DATA, _game_running, _startup_asleep, **args)


def _lua_log_text() -> str:
    if not LUA_LOG.exists():
        return ""
    return LUA_LOG.read_text(encoding="utf-8", errors="replace")


def _wait_for(pred, timeout=180.0, interval=2.0):
    """轮询直到 pred() 为真或超时。返回 (是否命中, 已等秒数)。"""
    waited = 0.0
    while waited < timeout:
        try:
            if pred():
                return True, waited
        except Exception:  # noqa: BLE001
            pass
        time.sleep(interval)
        waited += interval
    return False, waited


def seal(*, expected_boot=None) -> str:
    """把前端注入切回休眠态：只把 Config 里的 enabled 翻成 false，**其它一个字节都不动**。

    注入仍挂在 FrontEnd.xml 上，但 Lua 侧不注册任何回调 —— 对游戏零干扰，
    你自己启动游戏时完全正常。
    """
    targets = [FE_LUA, PROJ / "UI" / "AIStartup.lua"]
    touched = []
    already = []
    for p in targets:
        if not p.exists():
            continue
        txt = p.read_bytes()
        if expected_boot and f'boot = "{expected_boot}"'.encode() not in txt:
            continue  # never rewrite another start's configuration on cleanup
        new = re.sub(rb"(\benabled\s*=\s*)true", rb"\1false", txt, count=1)
        if not re.search(rb'\benabled\s*=\s*false\b', new):
            raise ValueError('未识别开关，未写入 '+str(p))
        if new == txt:
            already.append(str(p))
            continue
        boot.put(p, new, DATA)
        touched.append(str(p))

    if touched:
        return "已切回休眠（enabled=false，其余配置原样保留，注入常驻但不动作）\n  " + "\n  ".join(touched)
    if already:
        return "本来就是休眠态（enabled 已是 false），未改动任何文件。"
    return "没找到 AIStartup.lua —— 先跑 civ6_install。"


def resolve(cfg=None, preset=None):
    return boot.config(DEFAULT_CONFIG, cfg, preset, DATA, LAST_CFG, MANIFEST)


API = Resident(DATA / 'plus', _game_running)


def start_game(cfg=None, force=False, timeout=200, *, lab=False, preset=None):
    """Return READY only after reading back the new world via Expanded."""
    if type(lab) is not bool or type(force) is not bool or type(timeout) is not int or not 1 <= timeout <= 900:
        raise ValueError('lab/force 须为布尔，timeout 范围 1–900 秒')
    merged = resolve(cfg, preset)
    merged['enabled'] = True
    plus_mode.require_developer(_options_path())
    modes.preflight(merged,GAME,CFG_DB)
    boot.verify_xml(FE_XML, FE_BAK)
    if not EXE_DX12.is_file():
        raise FileNotFoundError(EXE_DX12)
    if not merged['dryRun']:
        API.preflight()
        if any(merged['game'].get(k) for k in modes.MODES) and not getattr(API,'play_ready',False):
            raise RuntimeError('内置综合路由不可用，未开局。')
    if _game_running():
        if not force:
            raise ValueError('游戏正在运行；未操作。请先正常退出。')
        pids=_game_pids()
        API.require_lab(API.session().get('run'))
        if len(pids)!=1 or pids!=_game_pids():
            raise RuntimeError('游戏进程无法唯一确认，未结束任何进程')
        subprocess.run(['taskkill','/F','/PID',str(pids[0])], check=True, capture_output=True)
        if not _wait_for(lambda: not _game_running(), timeout=12)[0]:
            raise RuntimeError('原测试局仍运行')
    stamp = secrets.token_hex(12)
    sealed = False

    def seal_once():
        nonlocal sealed
        if not sealed:
            seal(expected_boot=stamp)
            sealed = True

    try:
        set_start(merged, token=stamp, lab=lab)
        if not FE_LUA.exists() or stamp.encode() not in FE_LUA.read_bytes():
            raise RuntimeError('配置未部署')
        previous_mod_log = boot.log_baseline(LOGS/'Modding.log') if any(merged['game'].get(k) for k in modes.MODES) else None
        t0 = time.time()
        subprocess.Popen([str(EXE_DX12)], cwd=str(EXE_DX12.parent), close_fds=True)
        result = boot.wait(API, merged, stamp, lab, timeout, t0, LOGS, seal_once, previous_mod_log)
    finally:
        seal_once()
        current = FE_LUA.read_bytes() if FE_LUA.is_file() else b''
        if f'boot = "{stamp}"'.encode() not in current or not re.search(rb'\benabled\s*=\s*false\b', current):
            raise RuntimeError('SEAL_FAILED: 未确认游戏端休眠')
        boot.verify_xml(FE_XML, FE_BAK)
    return dict(result, boot=stamp, sealed=True)


def log_tail(lines: int = 40) -> str:
    if not LUA_LOG.exists():
        return f"找不到 {LUA_LOG}"
    text = _read(LUA_LOG)
    keep = [l for l in text.splitlines() if "AIStartup" in l]
    tail = "\n".join(text.splitlines()[-lines:])
    return ("## AIStartup 相关行\n" + ("\n".join(keep) if keep else "（无 —— 说明前端脚本没跑或还没到那个阶段）")
            + f"\n\n## Lua.log 末 {lines} 行\n" + tail)


# --------------------------------------------------------------------------
# MCP 层
# --------------------------------------------------------------------------
TOOLS = [
    {
        "name": "civ6_status",
        "description": "Civ6 MCP Plus 只读诊断：游戏目录、前端注入、两份配置、常驻连接、日志。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "civ6_options",
        "description": "列出可调参数 Id、枚举取值与配置形状。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "civ6_install",
        "description": "把 AIStartup 挂进游戏前端 FrontEnd.xml（一次性，启动即生效，可 uninstall 还原）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "civ6_uninstall",
        "description": "还原 FrontEnd.xml 并删除 AIStartup.lua。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "civ6_set_start",
        "description": "写开局配置：生成 AIStartup.lua（地图/尺寸/难度/时代/速度/玩家槽位/开关）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "config": {
                    "type": "object",
                    "description": "局部覆盖配置。形如 {enabled,dryRun,map:{Map,MapSize,...},game:{...},players:[{slot,leader,human,difficulty}]}",
                    "properties": {
                        "enabled": {"type": "boolean"},
                        "dryRun": {"type": "boolean", "description": "true=只写参数不开局"},
                        "windowSeconds": {"type": "integer"},
                        "map": {"type": "object"},
                        "game": {"type": "object"},
                        "players": {"type": "array", "items": {"type": "object"}},
                        "leader": {"type":"string","description":"仅替换本地领袖，保留其他槽位，不能与 players 共用"},
                        "gameSeed": {"type": "integer"},
                        "mapSeed": {"type": "integer"},
                    },
                }
            },
            "required": ["config"],
        },
    },
    {
        "name": "civ6_start_game",
        "description": "启动并核验新局：仅 READY 表示已进图。省略 config 与 preset 沿用上次参数；lab 每次必须单独开启。推荐传 async_mode=true 获 ticket 异步轮询防超时。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "config": {"type": "object", "description": "同上，可省略则沿用上次配置"},
                "preset": {"type":"string", "description":"Standard-All 为 GS 标准八文明全模式，config.leader 指定本地领袖；也可用 default、last 或自定义名称"},
                "lab": {"type":"boolean", "default":False, "description":"创建独立 GC_PLUS_ 单人调试局，允许显式确认后的快速授予"},
                "force": {"type": "boolean", "description": "仅允许结束已验明的 Plus 单人测试局"},
                "timeout": {"type": "integer", "default": 200},
                "async_mode": {"type": "boolean", "default": False, "description": "true=后台启动并立即返回 ticket，随后只传 ticket 轮询，避免客户端同步超时"},
                "ticket": {"type": "string", "pattern": "^[a-f0-9]{32}$", "description": "查询 async_mode=true 返回的启动票据状态"},
            },
        },
    },
    {
        "name": "civ6_seal",
        "description": "把前端注入切回休眠（enabled=false）：注入仍在但完全不动作，你自己开游戏不受影响。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "civ6_launch",
        "description": "仅启动游戏（已运行则拒绝，因为前端脚本只在启动时加载）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "civ6_log_tail",
        "description": "读 Lua.log，先给出所有 [AIStartup] 行，再给末尾若干行。",
        "inputSchema": {
            "type": "object",
            "properties": {"lines": {"type": "integer", "default": 40}},
        },
    },
]

DISPATCH = {
    "civ6_status": lambda a: status(),
    "civ6_options": lambda a: options(),
    "civ6_install": lambda a: install(),
    "civ6_uninstall": lambda a: uninstall(),
    "civ6_set_start": lambda a: set_start(a['config']),
    "civ6_start_game": lambda a: start_game_dispatch(a),
    "civ6_seal": lambda a: seal(),
    "civ6_launch": lambda a: launch(),
    "civ6_log_tail": lambda a: log_tail(int(a.get("lines", 40))),
}


TOOLS.extend([tool('get_session_state','只读探测实际游戏阶段、回合、玩家、规则集、双种子、测试标识与终局。'),
              tool('civ6_preset','列出、查看或保存开局预设；不写游戏目录。save 未给配置时使用 last。',
                   {'action':{'type':'string','enum':['list','show','save']}, 'name':{'type':'string'},
                    'config':{'type':'object'},'overwrite':{'type':'boolean'}},['action'])])
DISPATCH['get_session_state']=lambda a: API.session()
DISPATCH['civ6_preset']=lambda a: boot.presets(a,resolve,DATA)
TOOLS.append(tool('civ6_game_mode','查看或切换正常游戏模式（关闭 FireTuner 与调试菜单）/ 开发者调试模式。退出游戏后 confirm=true 才备份并写入；下次启动生效。',
    {'mode':{'type':'string','enum':['status','normal','developer','正常游戏模式','开发者调试模式'],'default':'status'},
     'confirm':{'type':'boolean','default':False}}))
DISPATCH['civ6_game_mode']=game_mode


def inspect_standard(a):
    if a.keys()-{'leader','include_leaders'} or type(a.get('include_leaders',False)) is not bool:
        raise ValueError('仅接受 leader 和 include_leaders')
    cfg=resolve({'leader':a.get('leader','RANDOM')},modes.PRESET)
    info=modes.inventory(GAME,CFG_DB)
    choices=modes.roster(CFG_DB)
    info.update(config=cfg,leader_count=len(choices),civilization_count=len({r['civilization'] for r in choices}),
                preset=modes.PRESET,phase='PREVIEW',game_mode=game_mode({}))
    if a.get('include_leaders'):info['leaders']=choices
    try:
        modes.preflight(cfg,GAME,CFG_DB)
        info['configuration_valid']=True
    except (OSError,ValueError) as exc:
        info.update(configuration_valid=False,configuration_issue=str(exc))
    try:
        units=API.preflight()
        info['routes']={'unit':units,'levy':API.levy_ready,'play':API.play_ready}
    except Exception as exc:info['notes'].append(str(exc))
    return info


def enabled_modes(a):
    if a:raise ValueError('无需参数')
    s=API.session()
    caps={k:s.get(cap) for k,cap in modes.CAPABILITIES.items()}
    enabled=[k for k in modes.MODES if s.get(k) is True and caps[k] is True]
    receipt=next((r['session'] for r in list(_starts.values()) if r.get('phase')=='READY'
                  and s.get('boot') and r.get('session',{}).get('boot')==s['boot']),{})
    return {'phase':s['phase'],'boot':s.get('boot'),'turn':s.get('turn'),
            'settings':{k:s.get(k) for k in ('mapScript','mapSize','gameSpeed','majorCount','cityStateCount','minorCount','realism','leader','ruleset')},
            'modes':{k:s.get(k) for k in modes.MODES},'capabilities':caps,'verified_live':enabled,
            'modeDatabaseLoads':receipt.get('modeDatabaseLoads'),
            'source':'实时开关与引擎能力；null 为未知。加载日志仅取同 boot 的标准开局成功回执。minorCount 为当前存活城邦数。'}


_starts={}
_start_lock=threading.Lock()


def start_game_dispatch(a):
    if 'ticket' in a:
        if set(a) != {'ticket'} or not isinstance(a['ticket'], str):
            raise ValueError('无此启动票据；重连后先核对 get_session_state，勿重开')
        if a['ticket'] in _starts:
            return _starts[a['ticket']].copy()
        from .. import runtime_state
        persisted = runtime_state.load_receipt('start_ticket', a['ticket'])
        if persisted is not None:
            return persisted
        raise ValueError('无此启动票据；重连后先核对 get_session_state，勿重开')
    async_mode = a.get('async_mode', False)
    if type(async_mode) is not bool:
        raise ValueError('async_mode 须为布尔')
    cfg = a.get('config')
    force = a.get('force', False)
    timeout = a.get('timeout', 200)
    lab = a.get('lab', False)
    preset = a.get('preset')
    if not async_mode:
        return start_game(cfg, force, timeout, lab=lab, preset=preset)
    if type(lab) is not bool or type(force) is not bool or type(timeout) is not int or not 1 <= timeout <= 900:
        raise ValueError('lab/force 须为布尔，timeout 范围 1–900 秒')
    if not _start_lock.acquire(False):
        raise ValueError('开局仍在进行中，未重复启动')
    ticket = secrets.token_hex(16)
    try:
        merged = resolve(cfg, preset)
        plus_mode.require_developer(_options_path())
        modes.preflight(merged, GAME, CFG_DB)
        boot.verify_xml(FE_XML, FE_BAK)
        if not EXE_DX12.is_file():
            raise FileNotFoundError(EXE_DX12)
        if not merged.get('dryRun'):
            API.preflight()
            if any(merged['game'].get(k) for k in modes.MODES) and not getattr(API, 'play_ready', False):
                raise RuntimeError('内置综合路由不可用，未开局。')
        if _game_running() and not force:
            raise ValueError('游戏正在运行；未操作。请先正常退出。')
        _starts[ticket] = {
            'ticket': ticket,
            'phase': 'STARTING',
            'lab': lab,
            'next': '仅传 civ6_start_game(ticket=...) 查询，勿重复启动或重连服务',
        }
        def worker():
            try:
                r = start_game(cfg, force, timeout, lab=lab, preset=preset)
                _starts[ticket] = dict(r, ticket=ticket, ok=r.get('phase') in ('READY', 'DRY_RUN'))
            except Exception as exc:
                _starts[ticket] = dict(ticket=ticket, ok=False, phase='START_ERROR', error=str(exc))
            finally:
                try:
                    from .. import runtime_state
                    runtime_state.save_receipt('start_ticket', ticket, _starts[ticket])
                except Exception:
                    pass
                _start_lock.release()
        threading.Thread(target=worker, name='civ6-start-async', daemon=False).start()
        return _starts[ticket].copy()
    except BaseException:
        _start_lock.release()
        raise


def standard_start(a):
    if 'ticket' in a:
        if set(a)!={'ticket'} or not isinstance(a['ticket'],str) or a['ticket'] not in _starts:
            raise ValueError('无此启动票据；重连后先核对 get_session_state，勿重开')
        return _starts[a['ticket']].copy()
    if a.keys()-{'leader','confirm','gameSeed','mapSeed'} or type(a.get('confirm',False)) is not bool:
        raise ValueError('仅支持 leader、双种子、confirm 或只传 ticket')
    cfg=resolve({k:v for k,v in a.items() if k!='confirm'},modes.PRESET)
    if not a.get('confirm'):return {'phase':'PREVIEW','config':cfg}
    if not _start_lock.acquire(False):raise ValueError('开局仍在进行中，未重复启动')
    ticket=secrets.token_hex(16)
    try:
        plus_mode.require_developer(_options_path())
        if _game_running():raise ValueError('游戏已经启动，请核对原对局')
        modes.preflight(cfg,GAME,CFG_DB)
        if not API.preflight() or not API.play_ready or not API.levy_ready:
            raise ValueError('civ6 plus 内置路由不完整，未开局')
        _starts[ticket]={'ticket':ticket,'phase':'STARTING','next':'仅传 ticket 查询，勿重复启动或重连服务'}
        def worker():
            try:
                r=start_game(cfg,timeout=420)
                _starts[ticket]=dict(r,ticket=ticket,ok=r.get('phase')=='READY')
            except Exception as exc:
                _starts[ticket]=dict(ticket=ticket,ok=False,phase='START_ERROR',error=str(exc))
            finally:
                _start_lock.release()
        threading.Thread(target=worker,name='standard-all',daemon=False).start()
        return _starts[ticket].copy()
    except BaseException:
        _start_lock.release()
        raise


_leader={'type':'string','pattern':'^(RANDOM|LEADER_[A-Za-z0-9_]+)$','description':'玩家领袖 Type，默认 RANDOM'}
_seed={'type':'integer','minimum':-2147483648,'maximum':2147483647}
TOOLS.extend([
    tool('inspect_standard_game','离线预检标准全模式配置、组件、路由和可选领袖；不启动、不写配置。',{'leader':_leader,'include_leaders':{'type':'boolean'}}),
    tool('get_enabled_game_modes','只读当前世界的八项模式、地图和速度；未知为 null。'),
    tool('start_standard_game','标准大陆图、标准速度、八文明十二城邦、八模式 GS 单人局，非 lab。默认预览，confirm=true 异步开局，之后只传 ticket 查询；仅 READY 可玩。',
         {'leader':_leader,'confirm':{'type':'boolean'},'gameSeed':_seed,'mapSeed':_seed,'ticket':{'type':'string','pattern':'^[a-f0-9]{32}$'}})])
DISPATCH.update(inspect_standard_game=inspect_standard,get_enabled_game_modes=enabled_modes,start_standard_game=standard_start)


def register(module):
    for entry in module.TOOLS:
        name=entry['name']
        if name in DISPATCH: raise ValueError('duplicate tool '+name)
        TOOLS.append(entry)
        DISPATCH[name]=lambda a,k=name: module.dispatch(k,a,API)


for part in ('plus_lab','plus_mods','plus_map','plus_observe','plus_snapshot','plus_screen','plus_lenses','plus_roster',
             'plus_units','plus_levy','plus_siege','plus_play','plus_heroes','plus_council',
             'plus_decisions','plus_economies','plus_world','plus_heritage','plus_actions','plus_candidates'):
    register(importlib.import_module('.'+part,__package__))


def reply(name, value):
    image=value.pop('_png',None) if isinstance(value,dict) else None
    failed = (isinstance(value,str) and value.startswith('FAIL:'))
    if isinstance(value,dict):
        failed = value.get('ok') is False or (name=='civ6_start_game' and value.get('phase') not in ('READY','DRY_RUN','STARTING')) or (
            name in ('lab_apply','lab_advance') and value.get('status') not in ('OBSERVED','ADVANCED','GAME_OVER'))
        value=json.dumps(value,ensure_ascii=False,allow_nan=False)
    content=[{'type':'text','text':value}]
    if image:
        content.append({'type':'image','mimeType':'image/png','data':base64.b64encode(image).decode('ascii')})
    return {'content':content,'isError':failed}


def handle(req: dict):
    rid = req.get("id")
    method = req.get("method", "")

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": (req.get("params") or {}).get("protocolVersion", "2024-11-05"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER, "version": VERSION, "title":"Civ6 MCP Plus · 文明六增强版"},
        }}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = req.get("params") or {}
        name = p.get("name")
        args = p.get("arguments") or {}
        fn = DISPATCH.get(name)
        if fn is None:
            return {"jsonrpc": "2.0", "id": rid,
                    "result": {"content": [{"type": "text", "text": f"unknown tool {name}"}],
                               "isError": True}}
        try:
            if not isinstance(args, dict): raise ValueError('arguments must be an object')
            exclusive = ((name=='civ6_start_game' and 'ticket' not in args and not args.get('async_mode'))
                         or name in ('civ6_set_start','civ6_launch','civ6_install','civ6_uninstall','civ6_seal')
                         or (name=='civ6_game_mode' and args.get('confirm')))
            if exclusive and not _start_lock.acquire(False):
                raise ValueError('开局正在执行，勿改写启动配置或重复启动')
            try:
                return {"jsonrpc": "2.0", "id": rid, "result": reply(name,fn(args))}
            finally:
                if exclusive:
                    _start_lock.release()
        except Exception as e:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": rid,
                    "result": {"content": [{"type": "text", "text": f"ERROR: {e}"}],
                               "isError": True}}
    if isinstance(method,str) and method.startswith("notifications/"):
        return None
    if method in ("ping",):
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    return {"jsonrpc": "2.0", "id": rid,
            "error": {"code": -32601, "message": f"method not found: {method}"}}
