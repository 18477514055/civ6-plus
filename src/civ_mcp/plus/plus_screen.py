# -*- coding: utf-8 -*-
"""plus_screen —— 「看得见」的两个工具：inspect_screen / capture_screen。

设计边界（按任务书逐条落实）：

* ``inspect_screen``：**纯文本、只读、不出图**。
  - 复用社区版 ``GET /api/test/ui-probe`` 的只读控件清单；
  - 另发一段只读 Lua（``api.lua(code, state="InGame")``）检查 /InGame 下的
    已知弹窗/遮罩控件是否未隐藏。Lua 只调用 LookUpControl / IsHidden /
    IsVisible / GetSizeX / GetSizeY，不点、不关、不发事件、不改属性。
  - 两个来源各自降级：一个挂掉仍返回另一个的证据，并标 ``degraded``；
    两个都挂才 ``ok=False``。

* ``capture_screen``：**仅在用户明确要求图片时**才可能出图。
  - 必须显式传 ``{"explicit_request": true}``（布尔 true），否则直接拒绝，
    连 Win32 都不碰。
  - 用 Windows ctypes 逐个核验：前台窗口 → 所属进程映像必须是
    ``...\\Base\\Binaries\\Win64Steam\\CivilizationVI_DX12.exe`` → 非最小化、
    未隐藏、未被 DWM cloak → 客户区矩形（物理像素）完全落在虚拟屏幕内 →
    本进程已达 per-monitor DPI 感知（否则 Win32 坐标与 ImageGrab 的物理像素
    不一致）→ 游戏窗口 Z 序上方没有任何可见、非最小化、未 cloaked 且与客户区
    相交的窗口。
  - 全部通过后才用 ``PIL.ImageGrab`` 按客户区 bbox 抓取（all_screens=True）；
    截图前后各核验一次，期间前台/矩形/遮挡有任何变化就丢弃图像。
  - 只返回内存里的 PNG bytes（``_png``）。不写盘、不读窗口标题/其它应用
    身份、不激活窗口、不发送任何输入、不启动游戏、不连 Tuner。
  - 宁可不可用：任何一项核验不了都返回 ``ok=False`` + 稳定的 ``error`` 码，
    且不带 ``_png`` 键。

对外契约::

    TOOLS       -> list[dict]   MCP tools/list 用的 schema
    dispatch(name, args, api) -> dict
        inspect_screen  使用 api.get / api.lua / api.session
        capture_screen  完全不使用 api（不碰 Tuner / HTTP），只看本机窗口

    api.get('/api/...') -> 已解码 JSON (dict)
    api.lua(code, state='InGame') -> list[str] （结束标记由 api 自己追加，本模块不写）
    api.session() -> dict {phase, turn, leader, run, ...}
"""

from __future__ import annotations

import ctypes
import io
import sys
from typing import Any

__all__ = ["TOOLS", "dispatch", "inspect_screen", "capture_screen"]

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
GAME_IMAGE_BASENAME = "CivilizationVI_DX12.exe"
# 进程全路径必须以此结尾（忽略大小写与斜杠方向）：
#   ...\steamapps\common\Sid Meier's Civilization VI\Base\Binaries\Win64Steam\CivilizationVI_DX12.exe
# 只比文件名不够——随便一个 C:\Temp\CivilizationVI_DX12.exe 就能冒充。
_GAME_IMAGE_TAIL = (
    "steamapps",
    "common",
    "sid meier's civilization vi",
    "base",
    "binaries",
    "win64steam",
    "civilizationvi_dx12.exe",
)

UI_PROBE_PATH = "/api/test/ui-probe"
IN_GAME_STATE = "InGame"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Z 序枚举（winuser.h）
_GW_HWNDPREV = 3
_GA_ROOT = 2
_MAX_ZORDER_WINDOWS = 4096

# ---------------------------------------------------------------------------
# 只读 Lua：检查 InGame 下的已知弹窗控件
# ---------------------------------------------------------------------------
# 名称来自社区版 game_lifecycle.py 的弹窗清单（InGame 可直查的那一批）。
POPUP_CONTROLS = (
    "InGamePopup",
    "GenericPopup",
    "PopupDialog",
    "BoostUnlockedPopup",
    "GreatWorkShowcase",
    "WorldCongressPopup",
    "WorldCongressIntro",
    "DiplomacyActionView",
    "DiplomacyDealView",
    "LeaderScene",
    "EspionageEscape",
    "TechCivicCompletedPopup",
    "NaturalWonderPopup",
    "NaturalDisasterPopup",
    "WonderBuiltPopup",
    "EraCompletePopup",
    "HistoricMoments",
    "MomentPopup",
    "ProjectBuiltPopup",
    "RockBandPopup",
    "RockBandMoviePopup",
    "HeroesPopup",
    "CreateCorporationPopup",
    "SecretSocietyPopup",
    "TreatWithTribePopup",
)

# 注意：这段代码只做查询。不要在这里加入任何会改变控件/界面/输入状态的调用。
POPUP_PROBE_LUA = r'''
-- PLUS_SCREEN: read-only popup inventory for inspect_screen.
-- Only queries the control tree and reads IsHidden/IsVisible/GetSizeX/GetSizeY.
local function b(v)
    if v == true then return "true" end
    if v == false then return "false" end
    if v == nil then return "nil" end
    return tostring(v)
end
local ctx = false
pcall(function() ctx = (ContextPtr ~= nil) end)
print("PLUS_SCREEN|CTX|" .. b(ctx))
local names = {__POPUP_CONTROLS__}
for _, n in ipairs(names) do
    local c = nil
    pcall(function()
        if ContextPtr ~= nil then c = ContextPtr:LookUpControl("/InGame/" .. n) end
    end)
    if c == nil then
        print("PLUS_SCREEN|POPUP|" .. n .. "|ABSENT")
    else
        local hidden, visible, sx, sy = nil, nil, nil, nil
        pcall(function() hidden = c:IsHidden() end)
        pcall(function() visible = c:IsVisible() end)
        pcall(function() sx = c:GetSizeX() end)
        pcall(function() sy = c:GetSizeY() end)
        local open = nil
        if hidden ~= nil then open = not hidden end
        if visible == true then open = true elseif visible == false and open == nil then open = false end
        print("PLUS_SCREEN|POPUP|" .. n .. "|PRESENT|true|HIDDEN|" .. b(hidden)
            .. "|VISIBLE|" .. b(visible) .. "|SIZE_X|" .. b(sx) .. "|SIZE_Y|" .. b(sy)
            .. "|OPEN|" .. b(open))
    end
end
'''.replace('__POPUP_CONTROLS__', ', '.join(f'"{name}"' for name in POPUP_CONTROLS))

# ---------------------------------------------------------------------------
# MCP schema
# ---------------------------------------------------------------------------
TOOLS = [
    {
        "name": "inspect_screen",
        "description": (
            "只读、纯文本的界面/弹窗探测（不出图、不点击、不激活窗口）。"
            "复用社区版 /api/test/ui-probe 的控件清单，并用只读 Lua 检查 /InGame 下已知弹窗/遮罩控件是否打开；"
            "返回合并后的 popups / open_popups、ui-probe 摘要、会话信息与降级状态。"
            "它不证明玩家实际看到的画面；只有用户明确要求图片时才可调用 capture_screen。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "capture_screen",
        "description": (
            "截取文明六 DX12 游戏客户区的一张 PNG。仅当用户在本轮明确要求图片/截图/看画面时才可调用，"
            "并且必须传 explicit_request=true；否则不截图。"
            "截前逐个核验：前台窗口属于 CivilizationVI_DX12.exe、未最小化/未隐藏/未 cloak、"
            "客户区完全在屏幕内、本进程 per-monitor DPI 感知、游戏窗口上方无其它可见窗口遮挡；"
            "截后复核状态未变。只截游戏客户区、只把 PNG 留在内存（_png bytes），不写盘；"
            "任何核验失败都拒绝，绝不截取其它应用，不激活或操作任何窗口。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "explicit_request": {
                    "type": "boolean",
                    "description": "必须为布尔 true：仅当用户本轮明确要求图片/截图时传入；缺省、false 或其它类型一律不截图。",
                },
            },
            "required": ["explicit_request"],
            "additionalProperties": False,
        },
    },
]


# ===========================================================================
# inspect_screen
# ===========================================================================
def _tri(value: Any) -> bool | None:
    if value == "true":
        return True
    if value == "false":
        return False
    return None


def _num(value: Any) -> int | float | None:
    if not isinstance(value, str) or value in ("nil", "unknown", ""):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return int(number) if number.is_integer() else number


def _positive_number(value: Any) -> bool:
    return type(value) in (int, float) and value > 0


def _parse_popup_lua(lines: Any) -> dict:
    """解析只读 Lua 的 PLUS_SCREEN| 行；截断/缺头一律标不可用，不猜。"""
    result: dict[str, Any] = {
        "ok": False,
        "error": None,
        "state": IN_GAME_STATE,
        "context_available": None,
        "checked": len(POPUP_CONTROLS),
        "present_count": 0,
        "absent_count": 0,
        "popups": [],
    }
    if not isinstance(lines, (list, tuple)):
        result["error"] = "LUA_BAD_RESPONSE"
        return result

    header_seen = False
    absent = 0
    present: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for raw in lines:
        if not isinstance(raw, str):
            continue
        line = raw.strip()
        if not line.startswith("PLUS_SCREEN|"):
            continue
        parts = line.split("|")
        if len(parts) >= 3 and parts[1] == "CTX":
            header_seen = True
            result["context_available"] = parts[2] == "true"
            continue
        if len(parts) < 4 or parts[1] != "POPUP":
            continue
        name = parts[2]
        if name not in POPUP_CONTROLS or name in seen_names:
            continue
        if parts[3] == "ABSENT":
            seen_names.add(name)
            absent += 1
            continue
        # PLUS_SCREEN|POPUP|name|PRESENT|true|HIDDEN|..|VISIBLE|..|SIZE_X|..|SIZE_Y|..|OPEN|..
        if parts[3] != "PRESENT" or len(parts) != 15 or parts[4] != "true":
            continue
        kv = dict(zip(parts[5::2], parts[6::2]))
        seen_names.add(name)
        present.append(
            {
                "name": name,
                "present": True,
                "hidden": _tri(kv.get("HIDDEN")),
                "visible": _tri(kv.get("VISIBLE")),
                "size_x": _num(kv.get("SIZE_X")),
                "size_y": _num(kv.get("SIZE_Y")),
                "open": _tri(kv.get("OPEN")),
            }
        )

    if not header_seen:
        result["error"] = "LUA_PROBE_INCOMPLETE"
        return result
    if result["context_available"] is not True:
        result["error"] = "LUA_CONTEXT_UNAVAILABLE"
        return result
    if not present and absent == 0:
        result["error"] = "LUA_PROBE_INCOMPLETE"
        return result
    result["ok"] = True
    result["present_count"] = len(present)
    result["absent_count"] = absent
    result["popups"] = present
    return result


def _popup_like_context(name: str) -> bool:
    low = name.lower()
    return any(tok in low for tok in ("popup", "chooser", "consent", "pantheon", "naturalwonder"))


def _ui_probe_evidence_level(probe: dict) -> str:
    """与社区版 _ui_probe_evidence_level 同口径的证据分级。"""
    if not isinstance(probe, dict):
        return "ERROR"
    if "error" in probe:
        return "ERROR"
    if probe.get("probe_complete") is not True:
        return "INCOMPLETE"
    if probe.get("context_available") is not True or probe.get("controls_available") is not True:
        return "CONTEXT_PARTIAL"
    states = probe.get("control_states")
    if isinstance(states, dict):
        for state in states.values():
            if (
                isinstance(state, dict)
                and state.get("present") is True
                and state.get("visible") is True
                and _positive_number(state.get("size_x"))
                and _positive_number(state.get("size_y"))
            ):
                return "VISIBLE_CONTROL"
    return "CONTEXT_CONTROLS"


def _analyze_ui_probe(data: Any) -> dict:
    """把 /api/test/ui-probe 的响应压成弹窗相关证据；不信任非只读响应。"""
    result: dict[str, Any] = {
        "ok": False,
        "error": None,
        "read_only_verified": False,
        "candidate_states": None,
        "summary": None,
        "contexts": [],
        "popup_contexts": [],
    }
    if not isinstance(data, dict):
        result["error"] = "UI_PROBE_BAD_RESPONSE"
        return result
    mutation_calls = data.get("mutation_calls")
    if data.get("read_only") is False or (
        isinstance(mutation_calls, int) and not isinstance(mutation_calls, bool) and mutation_calls != 0
    ):
        result["error"] = "UI_PROBE_NOT_READ_ONLY"
        return result
    probes = data.get("probes")
    if not isinstance(probes, list):
        result["error"] = "UI_PROBE_BAD_RESPONSE"
        return result

    result["ok"] = True
    result["read_only_verified"] = data.get("read_only") is True and mutation_calls == 0
    result["candidate_states"] = data.get("candidate_states")
    result["summary"] = data.get("summary") if isinstance(data.get("summary"), dict) else None

    for raw in probes:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "")
        entry: dict[str, Any] = {"name": name, "index": raw.get("index")}
        if "error" in raw:
            entry.update(
                {
                    "evidence_level": "ERROR",
                    "error": str(raw.get("error"))[:80],
                    "visible_controls": [],
                    "present_control_count": 0,
                }
            )
            # 出错的探针没有可见性证据：只记入 contexts，不进入弹窗清单、不参与合并。
            result["contexts"].append(entry)
            continue

        states = raw.get("control_states") if isinstance(raw.get("control_states"), dict) else {}
        visible: list[str] = []
        present_count = 0
        for cname, state in states.items():
            if not isinstance(cname, str) or not isinstance(state, dict):
                continue
            if state.get("present") is True:
                present_count += 1
                if (
                    state.get("visible") is True
                    and _positive_number(state.get("size_x"))
                    and _positive_number(state.get("size_y"))
                ):
                    visible.append(cname)
        visible.sort()
        entry.update(
            {
                "evidence_level": _ui_probe_evidence_level(raw),
                "visible_controls": visible[:24],
                "present_control_count": present_count,
            }
        )
        result["contexts"].append(entry)
        if _popup_like_context(name):
            # ui-probe 只说明控件存在且标为可见；没有直接读取上下文的隐藏态。
            result["popup_contexts"].append(
                dict(entry, source="ui-probe", open=True if visible else None)
            )
    return result


def _safe_session(api: Any) -> tuple[dict | None, str | None]:
    try:
        sess = api.session()
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {str(exc)[:160]}"
    if isinstance(sess, dict):
        return sess, None
    return None, "session() 未返回 dict"


def inspect_screen(args: Any, api: Any) -> dict:
    """只读文本探测：ui-probe + 只读 Lua，绝不出图。"""
    result: dict[str, Any] = {
        "ok": False,
        "tool": "inspect_screen",
        "read_only": True,
        "image_included": False,
    }

    # --- 会话（仅作上下文，失败不致命） ---
    session, session_error = _safe_session(api)
    result["session"] = session
    if session_error:
        result["session_error"] = session_error

    # --- 来源 1：社区版 /api/test/ui-probe ---
    try:
        raw_probe = api.get(UI_PROBE_PATH)
        ui = _analyze_ui_probe(raw_probe)
        if not ui["ok"]:
            ui["message"] = "ui-probe 响应不可用或不是只读"
    except Exception as exc:  # noqa: BLE001
        ui = {
            "ok": False,
            "error": "REQUEST_FAILED",
            "message": f"{type(exc).__name__}: {str(exc)[:160]}",
            "read_only_verified": False,
            "candidate_states": None,
            "summary": None,
            "contexts": [],
            "popup_contexts": [],
        }

    # --- 来源 2：只读 Lua 检查 InGame 弹窗控件 ---
    try:
        lines = api.lua(POPUP_PROBE_LUA, state=IN_GAME_STATE)
        lua = _parse_popup_lua(lines)
        if not lua["ok"]:
            lua["message"] = "只读弹窗 Lua 未返回完整清单"
    except Exception as exc:  # noqa: BLE001
        lua = {
            "ok": False,
            "error": "LUA_CALL_FAILED",
            "message": f"{type(exc).__name__}: {str(exc)[:160]}",
            "state": IN_GAME_STATE,
            "context_available": None,
            "checked": len(POPUP_CONTROLS),
            "present_count": 0,
            "absent_count": 0,
            "popups": [],
        }

    # --- 合并弹窗视图 ---
    popups: dict[str, dict[str, Any]] = {}
    for item in lua.get("popups") or []:
        popups[item["name"]] = {
            "name": item["name"],
            "open": item["open"],
            "sources": ["lua:InGame"],
            "hidden": item["hidden"],
            "visible": item["visible"],
            "size_x": item["size_x"],
            "size_y": item["size_y"],
        }
    ui_trusted = bool(ui.get("ok")) and ui.get("read_only_verified") is True
    for pc in ui.get("popup_contexts") or []:
        name = pc["name"]
        entry = popups.get(name)
        if entry is None:
            entry = {"name": name, "open": None, "sources": [], "hidden": None, "visible": None,
                     "size_x": None, "size_y": None}
            popups[name] = entry
        if "ui-probe" not in entry["sources"]:
            entry["sources"].append("ui-probe")
        entry["ui_probe"] = {
            "index": pc.get("index"),
            "evidence_level": pc.get("evidence_level"),
            "visible_controls": pc.get("visible_controls") or [],
            "present_control_count": pc.get("present_control_count", 0),
        }
        if pc.get("error"):
            entry["ui_probe"]["error"] = pc["error"]
        # 只有只读元数据核验通过的 ui-probe 才允许把 open 抬成 True。
        if ui_trusted and pc.get("open") is True and entry["open"] is not True:
            entry["open"] = True

    ordered = sorted(popups.values(), key=lambda e: (0 if e["open"] is True else 1, e["name"]))
    open_popups = sorted(e["name"] for e in ordered if e["open"] is True)
    closed_or_unknown = sorted(e["name"] for e in ordered if e["open"] is not True)

    any_source = bool(ui.get("ok")) or bool(lua.get("ok"))
    result["ok"] = any_source
    result["degraded"] = not (bool(ui.get("ok")) and bool(lua.get("ok")))
    result["popups"] = ordered
    result["open_popups"] = open_popups
    result["closed_or_unknown_popups"] = closed_or_unknown
    result["ui_probe"] = ui
    result["lua"] = lua
    if not any_source:
        result["error"] = "SCREEN_INSPECT_UNAVAILABLE"
        result["message"] = "ui-probe 与只读 Lua 均不可用，无法提供界面证据。"
    result["note"] = (
        "只读控件状态证据，不含截图，也不证明玩家实际看到的画面；"
        "只有用户明确要求图片时才可调用 capture_screen（explicit_request=true）。"
    )
    return result


# ===========================================================================
# capture_screen —— Windows 窗口核验 + PIL.ImageGrab
# ===========================================================================
class CaptureRefused(Exception):
    """核验失败：带稳定错误码，转为 ok=False 的结果（永不带 _png）。"""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def to_result(self, tool: str = "capture_screen") -> dict:
        out: dict[str, Any] = {"ok": False, "tool": tool, "error": self.code, "message": self.message}
        out.update(self.details)
        return out


def _is_civ6_dx12_image(path: Any) -> bool:
    """进程全路径是否为文明六 DX12 客户端可执行文件。"""
    if not isinstance(path, str) or not path:
        return False
    norm = path.replace("/", "\\").strip().lower()
    parts = tuple(p for p in norm.split("\\") if p)
    return len(parts) >= len(_GAME_IMAGE_TAIL) and parts[-len(_GAME_IMAGE_TAIL):] == _GAME_IMAGE_TAIL


if sys.platform == "win32":
    from ctypes import wintypes as _wt

    class _RECT(ctypes.Structure):
        _fields_ = [("left", _wt.LONG), ("top", _wt.LONG), ("right", _wt.LONG), ("bottom", _wt.LONG)]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", _wt.LONG), ("y", _wt.LONG)]
else:  # pragma: no cover - 非 Windows 只用于可导入
    _wt = None
    _RECT = None
    _POINT = None


class _Win32Probe:
    """只含查询型 Win32 API 的薄封装；唯一会改状态的是把**本进程**设为 DPI 感知。"""

    def __init__(self) -> None:
        if sys.platform != "win32":  # pragma: no cover
            raise OSError("Windows only")
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        try:
            d = ctypes.WinDLL("dwmapi", use_last_error=True)
        except OSError:
            d = None
        try:
            s = ctypes.WinDLL("shcore", use_last_error=True)
        except OSError:
            s = None
        self.u, self.k, self.dwm, self.shcore = u, k, d, s
        HWND, DWORD, BOOL, UINT = _wt.HWND, _wt.DWORD, _wt.BOOL, _wt.UINT

        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = HWND
        u.GetAncestor.argtypes = [HWND, UINT]
        u.GetAncestor.restype = HWND
        u.GetWindow.argtypes = [HWND, UINT]
        u.GetWindow.restype = HWND
        u.IsWindow.argtypes = [HWND]
        u.IsWindow.restype = BOOL
        u.IsWindowVisible.argtypes = [HWND]
        u.IsWindowVisible.restype = BOOL
        u.IsIconic.argtypes = [HWND]
        u.IsIconic.restype = BOOL
        u.GetWindowThreadProcessId.argtypes = [HWND, ctypes.POINTER(DWORD)]
        u.GetWindowThreadProcessId.restype = DWORD
        u.GetClientRect.argtypes = [HWND, ctypes.POINTER(_RECT)]
        u.GetClientRect.restype = BOOL
        u.ClientToScreen.argtypes = [HWND, ctypes.POINTER(_POINT)]
        u.ClientToScreen.restype = BOOL
        u.GetWindowRect.argtypes = [HWND, ctypes.POINTER(_RECT)]
        u.GetWindowRect.restype = BOOL
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        u.GetThreadDpiAwarenessContext.argtypes = []
        u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        u.GetAwarenessFromDpiAwarenessContext.restype = ctypes.c_int
        u.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        u.SetProcessDpiAwarenessContext.restype = BOOL
        u.GetDpiForWindow.argtypes = [HWND]
        u.GetDpiForWindow.restype = UINT

        k.OpenProcess.argtypes = [DWORD, BOOL, DWORD]
        k.OpenProcess.restype = _wt.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [_wt.HANDLE, DWORD, _wt.LPWSTR, ctypes.POINTER(DWORD)]
        k.QueryFullProcessImageNameW.restype = BOOL
        k.CloseHandle.argtypes = [_wt.HANDLE]
        k.CloseHandle.restype = BOOL

        if d is not None:
            d.DwmGetWindowAttribute.argtypes = [HWND, DWORD, ctypes.c_void_p, DWORD]
            d.DwmGetWindowAttribute.restype = ctypes.c_long
        if s is not None:
            s.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
            s.SetProcessDpiAwareness.restype = ctypes.c_long

    # ---- DPI ----
    def _awareness(self) -> int:
        ctx = self.u.GetThreadDpiAwarenessContext()
        return int(self.u.GetAwarenessFromDpiAwarenessContext(ctx))

    def ensure_per_monitor_aware(self) -> str:
        """确保本进程达到 per-monitor DPI 感知；做不到就抛 OSError（上层转 DPI_UNAVAILABLE）。"""
        try:
            if self._awareness() == 2:  # DPI_AWARENESS_PER_MONITOR_AWARE
                return "per-monitor"
        except Exception:  # noqa: BLE001
            pass
        try:
            self.u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._awareness() == 2:
                return "per-monitor"
        except Exception:  # noqa: BLE001
            pass
        if self.shcore is not None:
            try:
                self.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
            except Exception:  # noqa: BLE001
                pass
        try:
            if self._awareness() == 2:
                return "per-monitor"
        except Exception as exc:  # noqa: BLE001
            raise OSError("DPI awareness query failed") from exc
        raise OSError("per-monitor DPI awareness unavailable")

    # ---- 窗口/进程查询 ----
    def get_foreground_window(self) -> int:
        return int(self.u.GetForegroundWindow() or 0)

    def get_root(self, hwnd: int) -> int:
        return int(self.u.GetAncestor(_wt.HWND(hwnd), _GA_ROOT) or 0)

    def is_minimized(self, hwnd: int) -> bool:
        return bool(self.u.IsIconic(_wt.HWND(hwnd)))

    def is_visible(self, hwnd: int) -> bool:
        return bool(self.u.IsWindowVisible(_wt.HWND(hwnd)))

    def is_cloaked(self, hwnd: int) -> bool:
        if self.dwm is None:
            raise OSError("dwmapi unavailable")
        value = _wt.DWORD(0)
        hr = self.dwm.DwmGetWindowAttribute(
            _wt.HWND(hwnd), 14, ctypes.cast(ctypes.byref(value), ctypes.c_void_p), ctypes.sizeof(value)
        )
        if hr != 0:
            raise OSError("DwmGetWindowAttribute failed: 0x%08X" % (hr & 0xFFFFFFFF))
        return value.value != 0

    def get_window_pid(self, hwnd: int) -> int:
        pid = _wt.DWORD(0)
        if not self.u.GetWindowThreadProcessId(_wt.HWND(hwnd), ctypes.byref(pid)):
            raise OSError("GetWindowThreadProcessId failed")
        return int(pid.value)

    def get_process_image(self, pid: int) -> str:
        handle = self.k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            raise OSError("OpenProcess failed")
        try:
            buf = ctypes.create_unicode_buffer(32768)
            size = _wt.DWORD(len(buf))
            if not self.k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                raise OSError("QueryFullProcessImageNameW failed")
            return buf.value
        finally:
            self.k.CloseHandle(handle)

    def get_window(self, hwnd: int, which: int) -> int:
        return int(self.u.GetWindow(_wt.HWND(hwnd), int(which)) or 0)

    def get_window_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        rc = _RECT()
        if not self.u.GetWindowRect(_wt.HWND(hwnd), ctypes.byref(rc)):
            raise OSError("GetWindowRect failed")
        return int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)

    def get_client_rect_on_screen(self, hwnd: int) -> tuple[int, int, int, int]:
        rc = _RECT()
        if not self.u.GetClientRect(_wt.HWND(hwnd), ctypes.byref(rc)):
            raise OSError("GetClientRect failed")
        pt = _POINT(0, 0)
        if not self.u.ClientToScreen(_wt.HWND(hwnd), ctypes.byref(pt)):
            raise OSError("ClientToScreen failed")
        return int(pt.x), int(pt.y), int(rc.right - rc.left), int(rc.bottom - rc.top)

    def get_virtual_screen(self) -> tuple[int, int, int, int]:
        g = self.u.GetSystemMetrics
        return int(g(76)), int(g(77)), int(g(78)), int(g(79))

    def get_window_dpi(self, hwnd: int) -> int:
        return int(self.u.GetDpiForWindow(_wt.HWND(hwnd)))

    # ---- 唯一接触屏幕像素的调用：PIL.ImageGrab ----
    def grab_region(self, bbox: tuple[int, int, int, int]):
        from PIL import ImageGrab

        return ImageGrab.grab(bbox=bbox, all_screens=True)


def _make_probe():
    if sys.platform != "win32":
        raise CaptureRefused("UNSUPPORTED_PLATFORM", "capture_screen 仅在 Windows 上可用。")
    try:
        return _Win32Probe()
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("WIN32_UNAVAILABLE", "无法初始化 Windows 窗口核验接口（%s）。" % type(exc).__name__)


def _count_occluders(probe: Any, target: int, rect: tuple[int, int, int, int]) -> int:
    """统计目标窗口 Z 序上方、可见且与客户区相交的顶层窗口数（保守：不区分所属进程）。"""
    x, y, w, h = rect
    right, bottom = x + w, y + h
    count = 0
    steps = 0
    cur = int(probe.get_window(target, _GW_HWNDPREV) or 0)
    while cur:
        steps += 1
        if steps > _MAX_ZORDER_WINDOWS:
            raise CaptureRefused("ZORDER_UNVERIFIED", "窗口 Z 序链异常长，无法确认没有遮挡。")
        if cur != target:
            if probe.is_visible(cur) and not probe.is_minimized(cur):
                wr = probe.get_window_rect(cur)
                left, top, r, b = (int(v) for v in wr)
                if min(r, right) > max(left, x) and min(b, bottom) > max(top, y):
                    try:
                        cloaked = bool(probe.is_cloaked(cur))
                    except Exception:  # noqa: BLE001
                        cloaked = False  # 查不了就按“可能遮挡”处理
                    if not cloaked:
                        count += 1
        cur = int(probe.get_window(cur, _GW_HWNDPREV) or 0)
    return count


def _verify_capture_target(probe: Any) -> dict:
    """全部核验通过才返回截取计划；任何一步不确定都抛 CaptureRefused。"""
    # 1) DPI：必须在读取任何坐标之前达到 per-monitor 感知
    try:
        awareness = probe.ensure_per_monitor_aware()
    except CaptureRefused:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("DPI_UNAVAILABLE", "无法把本进程设为 per-monitor DPI 感知，坐标与像素无法对齐，拒绝截图。") from exc
    if awareness != "per-monitor":
        raise CaptureRefused("DPI_UNAVAILABLE", "DPI 感知级别不可靠，拒绝截图。")

    # 2) 前台窗口 + 所属进程映像
    try:
        foreground = int(probe.get_foreground_window() or 0)
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("WIN32_QUERY_FAILED", "读取前台窗口失败，拒绝截图。") from exc
    if foreground == 0:
        raise CaptureRefused("NOT_FOREGROUND", "当前没有前台窗口（可能锁屏或切换了桌面），拒绝截图。")
    try:
        target = int(probe.get_root(foreground) or foreground)
        pid = int(probe.get_window_pid(target) or 0)
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("WIN32_QUERY_FAILED", "读取前台窗口所属进程失败，拒绝截图。") from exc
    if pid <= 0:
        raise CaptureRefused("NOT_GAME_FOREGROUND", "无法确认前台窗口所属进程，拒绝截图。")
    try:
        image_path = probe.get_process_image(pid)
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("PROCESS_UNVERIFIED", "无法读取前台窗口的进程映像，拒绝截图。") from exc
    if not _is_civ6_dx12_image(image_path):
        raise CaptureRefused("NOT_GAME_FOREGROUND", "当前前台窗口不是文明六 DX12 客户端（进程映像不匹配），拒绝截图。")

    # 3) 窗口状态：最小化 / 不可见 / DWM cloak
    try:
        if probe.is_minimized(target):
            raise CaptureRefused("MINIMIZED", "文明六窗口已最小化，拒绝截图。")
        if not probe.is_visible(target):
            raise CaptureRefused("NOT_VISIBLE", "文明六窗口不可见，拒绝截图。")
        cloaked = bool(probe.is_cloaked(target))
    except CaptureRefused:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("WINDOW_STATE_UNVERIFIED", "无法确认游戏窗口状态，拒绝截图。") from exc
    if cloaked:
        raise CaptureRefused("CLOAKED", "文明六窗口被 DWM 隐藏（cloaked，可能在别的虚拟桌面），拒绝截图。")

    # 4) 客户区矩形（物理像素）必须完全落在虚拟屏幕内
    try:
        x, y, w, h = (int(v) for v in probe.get_client_rect_on_screen(target))
        vx, vy, vw, vh = (int(v) for v in probe.get_virtual_screen())
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("GEOMETRY_UNVERIFIED", "无法读取游戏客户区或屏幕范围，拒绝截图。") from exc
    if w <= 0 or h <= 0:
        raise CaptureRefused("EMPTY_CLIENT_AREA", "游戏客户区尺寸为 0，拒绝截图。")
    if w > 32768 or h > 32768:
        raise CaptureRefused("GEOMETRY_UNVERIFIED", "游戏客户区尺寸异常，拒绝截图。")
    if vw <= 0 or vh <= 0 or x < vx or y < vy or x + w > vx + vw or y + h > vy + vh:
        raise CaptureRefused("OFFSCREEN", "游戏客户区没有完整显示在屏幕内，拒绝截图。")

    # 5) 窗口 DPI 可读（与进程感知一起构成 DPI 证据）
    try:
        dpi = int(probe.get_window_dpi(target))
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("DPI_UNVERIFIED", "无法读取游戏窗口 DPI，拒绝截图。") from exc
    if dpi < 48 or dpi > 960:
        raise CaptureRefused("DPI_UNVERIFIED", "游戏窗口 DPI 值异常，拒绝截图。")

    # 6) 遮挡：目标上方任何可见窗口与客户区相交都不行
    rect = (x, y, w, h)
    try:
        occluders = _count_occluders(probe, target, rect)
    except CaptureRefused:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("ZORDER_UNVERIFIED", "无法枚举窗口 Z 序以确认无遮挡，拒绝截图。") from exc
    if occluders > 0:
        raise CaptureRefused(
            "OCCLUDED",
            "游戏客户区上方有 %d 个可见窗口重叠，拒绝截图。" % occluders,
            occluders=occluders,
        )

    return {
        "foreground": foreground,
        "target": target,
        "pid": pid,
        "image_basename": GAME_IMAGE_BASENAME,
        "rect": rect,
        "bbox": (x, y, x + w, y + h),
        "width": w,
        "height": h,
        "dpi": dpi,
        "dpi_awareness": awareness,
        "occluders": 0,
    }


def _recheck_target(probe: Any, plan: dict) -> None:
    """截图后复核：前台、窗口状态、客户区矩形、遮挡任一变化都丢弃图像。"""
    target = plan["target"]
    changed = CaptureRefused("STATE_CHANGED", "截图期间前台窗口/窗口位置/遮挡状态发生变化，已丢弃图像。")
    try:
        if int(probe.get_foreground_window() or 0) != plan["foreground"]:
            raise changed
        if probe.is_minimized(target) or not probe.is_visible(target) or bool(probe.is_cloaked(target)):
            raise changed
        if tuple(int(v) for v in probe.get_client_rect_on_screen(target)) != tuple(plan["rect"]):
            raise changed
        if _count_occluders(probe, target, tuple(plan["rect"])) != 0:
            raise changed
    except CaptureRefused:
        raise
    except Exception as exc:  # noqa: BLE001
        raise changed from exc


def _encode_png(img: Any, expected_w: int, expected_h: int) -> tuple[bytes, int, int]:
    """校验尺寸/非全黑后把 RGB 图像编码为 PNG bytes（不落盘）。"""
    try:
        size = tuple(int(v) for v in img.size)
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("CAPTURE_BAD_IMAGE", "截图后端没有返回有效图像。") from exc
    if size != (int(expected_w), int(expected_h)):
        raise CaptureRefused(
            "SIZE_MISMATCH",
            "截取图像尺寸与客户区不一致（可能被 DPI 虚拟化或屏幕缩放影响），已丢弃。",
            expected=[int(expected_w), int(expected_h)],
            actual=list(size),
        )
    try:
        rgb = img.convert("RGB") if getattr(img, "mode", "RGB") != "RGB" else img
        extrema = rgb.getextrema()
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("CAPTURE_BAD_IMAGE", "无法读取截图像素。") from exc
    if isinstance(extrema, tuple) and len(extrema) == 3 and all(
        isinstance(e, tuple) and len(e) == 2 and e[0] == 0 and e[1] == 0 for e in extrema
    ):
        raise CaptureRefused("BLANK_CAPTURE", "截取结果全黑（可能被独占全屏/合成方式拦截），不返回图片。")
    buf = io.BytesIO()
    try:
        rgb.save(buf, format="PNG")
    except Exception as exc:  # noqa: BLE001
        raise CaptureRefused("PNG_ENCODE_FAILED", "PNG 编码失败。") from exc
    data = buf.getvalue()
    if not data.startswith(PNG_SIGNATURE):
        raise CaptureRefused("PNG_ENCODE_FAILED", "PNG 编码结果无效。")
    return data, int(expected_w), int(expected_h)


def capture_screen(args: Any) -> dict:
    """仅显式请求时，截取已在前台且未遮挡的 Civ6 DX12 客户区；只返回内存 PNG。"""
    if not isinstance(args, dict) or args.get("explicit_request") is not True:
        return {
            "ok": False,
            "tool": "capture_screen",
            "error": "EXPLICIT_IMAGE_REQUEST_REQUIRED",
            "message": "未明确要求图片：只有用户本轮明确要求截图/看画面并传入 explicit_request=true 才会截图；本次未触碰屏幕。",
        }
    try:
        probe = _make_probe()
        plan = _verify_capture_target(probe)
        img = probe.grab_region(plan["bbox"])
        png, width, height = _encode_png(img, plan["width"], plan["height"])
        _recheck_target(probe, plan)
    except CaptureRefused as exc:
        return exc.to_result("capture_screen")
    except Exception as exc:  # noqa: BLE001
        # 不把可能含其它窗口信息的底层异常原文直接抛出，只给类型
        return {
            "ok": False,
            "tool": "capture_screen",
            "error": "CAPTURE_FAILED",
            "message": "截图失败（%s），未返回图像。" % type(exc).__name__,
        }

    x, y, w, h = plan["rect"]
    return {
        "ok": True,
        "tool": "capture_screen",
        "mime": "image/png",
        "width": width,
        "height": height,
        "bytes": len(png),
        "_png": png,
        "window": {
            "image": GAME_IMAGE_BASENAME,
            "hwnd": plan["target"],
            "pid": plan["pid"],
            "client_rect": {"x": x, "y": y, "width": w, "height": h},
        },
        "verification": {
            "foreground_is_game": True,
            "process_image_verified": True,
            "minimized": False,
            "cloaked": False,
            "on_screen": True,
            "occluders": 0,
            "dpi_awareness": plan["dpi_awareness"],
            "window_dpi": plan["dpi"],
            "checked_before_and_after": True,
        },
        "privacy": {
            "client_area_only": True,
            "other_windows_included": False,
            "written_to_disk": False,
        },
    }


# ===========================================================================
# dispatch
# ===========================================================================
def dispatch(name: str, args: Any, api: Any) -> dict:
    """按工具名分派。inspect_screen 用 api；capture_screen 完全不碰 api。"""
    if name == "inspect_screen":
        return inspect_screen(args if isinstance(args, dict) else {}, api)
    if name == "capture_screen":
        return capture_screen(args if isinstance(args, dict) else {})
    return {
        "ok": False,
        "error": "UNKNOWN_TOOL",
        "message": "plus_screen 不提供工具 %r（可用：inspect_screen, capture_screen）" % (name,),
    }
