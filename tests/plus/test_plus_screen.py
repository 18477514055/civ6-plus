# -*- coding: utf-8 -*-
"""plus_screen 的离线 unittest 夹具。

绝不真正截屏、不创建/激活任何窗口、不连 Tuner、不启动游戏：
* inspect_screen 用 FakeApi（记录调用参数并返回内存样例）；
* capture_screen 用 FakeProbe（模拟 Win32 查询）+ 内存 PIL 图像；
* 唯一构造真实 _Win32Probe 的用例只验证“它把 bbox/all_screens 原样交给
  被 mock 的 PIL.ImageGrab.grab”，不会触到屏幕像素。
"""

from __future__ import annotations

import importlib.util
import io
import pathlib
import sys
import unittest
from unittest import mock

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent.parent
from civ_mcp.plus import plus_screen as screen_module
_MOD_PATH = pathlib.Path(screen_module.__file__)


def _load_module():
    name = "plus_screen_under_test"
    spec = importlib.util.spec_from_file_location(name, _MOD_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


plus_screen = _load_module()

GAME_PATH = r"C:\Program Files (x86)\Steam\steamapps\common\Sid Meier's Civilization VI\Base\Binaries\Win64Steam\CivilizationVI_DX12.exe"


# ===========================================================================
# inspect_screen 夹具
# ===========================================================================
def _ui_probe_payload():
    return {
        "candidate_states": 4,
        "read_only": True,
        "mutation_calls": 0,
        "summary": {"highest_evidence": "VISIBLE_CONTROL", "candidate_states": 4},
        "probes": [
            {
                "index": 1,
                "name": "InGame",
                "context_available": True,
                "controls_available": True,
                "probe_complete": True,
                "read_only_probe": True,
                "mutation_calls": 0,
                "controls": {"Button": True},
                "control_states": {"Button": {"present": True, "visible": False, "size_x": 40, "size_y": 20}},
            },
            {
                "index": 7,
                "name": "TechCivicCompletedPopup",
                "context_available": True,
                "controls_available": True,
                "probe_complete": True,
                "read_only_probe": True,
                "mutation_calls": 0,
                "controls": {"ConfirmButton": True},
                "control_states": {
                    "ConfirmButton": {"present": True, "visible": True, "size_x": 120, "size_y": 36},
                    "HiddenThing": {"present": True, "visible": False, "size_x": 10, "size_y": 10},
                },
            },
            {
                "index": 8,
                "name": "OverviewPanel",
                "context_available": True,
                "controls_available": True,
                "probe_complete": True,
                "read_only_probe": True,
                "mutation_calls": 0,
                "controls": {"Panel": True},
                "control_states": {"Panel": {"present": True, "visible": True, "size_x": 300, "size_y": 200}},
            },
            {"index": 9, "name": "BoostUnlockedPopup", "error": "TimeoutError"},
        ],
    }


def _lua_lines():
    return [
        "[log] some unrelated game log line",
        "PLUS_SCREEN|CTX|true",
        "PLUS_SCREEN|POPUP|InGamePopup|PRESENT|true|HIDDEN|false|VISIBLE|true|SIZE_X|420|SIZE_Y|260|OPEN|true",
        "PLUS_SCREEN|POPUP|GenericPopup|PRESENT|true|HIDDEN|nil|VISIBLE|nil|SIZE_X|nil|SIZE_Y|nil|OPEN|nil",
        "PLUS_SCREEN|POPUP|WorldCongressPopup|PRESENT|true|HIDDEN|true|VISIBLE|false|SIZE_X|0|SIZE_Y|0|OPEN|false",
        "PLUS_SCREEN|POPUP|DiplomacyDealView|ABSENT",
        "PLUS_SCREEN|POPUP|TechCivicCompletedPopup|ABSENT",
        # 不在白名单里的名字必须被忽略（不把游戏输出当可信结构）
        "PLUS_SCREEN|POPUP|EvilInjected|PRESENT|true|HIDDEN|false|VISIBLE|true|SIZE_X|1|SIZE_Y|1|OPEN|true",
        # 截断/格式错的行必须被忽略
        "PLUS_SCREEN|POPUP|GenericPopup|PRESENT|true|HIDDEN|false",
        "partial line without prefix",
    ]


class FakeApi:
    def __init__(self, probe_data=None, lua_lines=None, session=None, get_exc=None, lua_exc=None, session_exc=None):
        self.probe_data = _ui_probe_payload() if probe_data is None else probe_data
        self.lua_result = _lua_lines() if lua_lines is None else lua_lines
        self.session_result = {"phase": "Ingame", "turn": 12, "leader": "LEADER_TRAJAN", "run": "GC_TEST"} if session is None else session
        self.get_exc = get_exc
        self.lua_exc = lua_exc
        self.session_exc = session_exc
        self.get_calls = []
        self.lua_calls = []
        self.session_calls = 0

    def get(self, path):
        self.get_calls.append(path)
        if self.get_exc:
            raise self.get_exc
        return self.probe_data

    def lua(self, code, state="InGame"):
        self.lua_calls.append((code, state))
        if self.lua_exc:
            raise self.lua_exc
        return list(self.lua_result)

    def session(self):
        self.session_calls += 1
        if self.session_exc:
            raise self.session_exc
        return self.session_result


# ===========================================================================
# capture_screen 夹具
# ===========================================================================
class FakeProbe:
    """模拟 _Win32Probe 的全部查询方法；不接触真实桌面。"""

    def __init__(self, **overrides):
        self.aware_calls = 0
        self.awareness_result = "per-monitor"
        self.awareness_exc = None
        self.fg = 0x100
        self.target = 0x100
        self.pid = 4242
        self.image = GAME_PATH
        self.proc_exc = None
        self.minimized = False
        self.visible = True
        self.cloaked = False
        self.client = (100, 80, 640, 360)
        self.virtual = (-1920, 0, 3840, 1080)
        self.dpi = 144
        # 最近（紧挨目标上方）的窗口排在前面
        self.above = []
        self.grab_image = Image.new("RGB", (640, 360), (15, 90, 170))
        self.grab_exc = None
        self.on_grab = None
        self.grab_calls = []
        for key, value in overrides.items():
            setattr(self, key, value)

    # --- DPI ---
    def ensure_per_monitor_aware(self):
        self.aware_calls += 1
        if self.awareness_exc:
            raise self.awareness_exc
        return self.awareness_result

    # --- 查询 ---
    def get_foreground_window(self):
        return self.fg

    def get_root(self, hwnd):
        return self.target

    def _above(self, hwnd):
        for entry in self.above:
            if entry["hwnd"] == hwnd:
                return entry
        raise AssertionError("unknown window handle queried: %r" % (hwnd,))

    def is_minimized(self, hwnd):
        if hwnd == self.target:
            return self.minimized
        return bool(self._above(hwnd).get("minimized", False))

    def is_visible(self, hwnd):
        if hwnd == self.target:
            return self.visible
        return bool(self._above(hwnd).get("visible", True))

    def is_cloaked(self, hwnd):
        if hwnd == self.target:
            return self.cloaked
        return bool(self._above(hwnd).get("cloaked", False))

    def get_window_pid(self, hwnd):
        return self.pid

    def get_process_image(self, pid):
        if self.proc_exc:
            raise self.proc_exc
        if pid != self.pid:
            raise OSError("unknown pid")
        return self.image

    def get_window(self, hwnd, which):
        assert which == plus_screen._GW_HWNDPREV
        ids = [e["hwnd"] for e in self.above]
        if hwnd == self.target:
            return ids[0] if ids else 0
        if hwnd in ids:
            idx = ids.index(hwnd)
            return ids[idx + 1] if idx + 1 < len(ids) else 0
        return 0

    def get_window_rect(self, hwnd):
        if hwnd == self.target:
            return (90, 50, 760, 460)
        return tuple(self._above(hwnd)["rect"])

    def get_client_rect_on_screen(self, hwnd):
        assert hwnd == self.target
        return tuple(self.client)

    def get_virtual_screen(self):
        return tuple(self.virtual)

    def get_window_dpi(self, hwnd):
        return self.dpi

    # --- 唯一像素来源（被 mock 成内存图像） ---
    def grab_region(self, bbox):
        self.grab_calls.append(tuple(bbox))
        if self.on_grab:
            self.on_grab(self)
        if self.grab_exc:
            raise self.grab_exc
        return self.grab_image


class ExplodingApi:
    """capture_screen 不应该碰 api 的任何方法。"""

    def __getattr__(self, name):
        raise AssertionError("capture_screen must not touch api.%s" % name)


def _capture(probe, args=None):
    args = {"explicit_request": True} if args is None else args
    with mock.patch.object(plus_screen, "_make_probe", return_value=probe):
        return plus_screen.dispatch("capture_screen", args, ExplodingApi())


# ===========================================================================
# 测试
# ===========================================================================
class ToolsSchemaTests(unittest.TestCase):
    def test_tools_exports_two_mcp_schemas(self):
        names = [t["name"] for t in plus_screen.TOOLS]
        self.assertEqual(names, ["inspect_screen", "capture_screen"])
        for tool in plus_screen.TOOLS:
            self.assertIsInstance(tool, dict)
            self.assertIsInstance(tool["description"], str)
            self.assertTrue(tool["description"])
            self.assertEqual(tool["inputSchema"]["type"], "object")
        cap = plus_screen.TOOLS[1]["inputSchema"]
        self.assertEqual(cap["required"], ["explicit_request"])
        self.assertEqual(cap["properties"]["explicit_request"]["type"], "boolean")
        self.assertIn("图像", plus_screen.TOOLS[0]["description"].replace("出图", "图像"))

    def test_dispatch_unknown_tool(self):
        res = plus_screen.dispatch("nope", {}, ExplodingApi())
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "UNKNOWN_TOOL")


class InspectScreenTests(unittest.TestCase):
    def test_uses_ui_probe_and_readonly_lua_and_never_captures(self):
        api = FakeApi()
        with mock.patch.object(plus_screen, "_make_probe", side_effect=AssertionError("inspect must never touch Win32 capture")):
            res = plus_screen.dispatch("inspect_screen", {}, api)

        self.assertTrue(res["ok"])
        self.assertFalse(res["degraded"])
        self.assertEqual(res["tool"], "inspect_screen")
        self.assertTrue(res["read_only"])
        self.assertIs(res["image_included"], False)
        self.assertNotIn("_png", res)
        self.assertEqual(res["session"], {"phase": "Ingame", "turn": 12, "leader": "LEADER_TRAJAN", "run": "GC_TEST"})

        # 只调用社区版只读端点与 InGame 只读 Lua
        self.assertEqual(api.get_calls, ["/api/test/ui-probe"])
        self.assertEqual(len(api.lua_calls), 1)
        code, state = api.lua_calls[0]
        self.assertEqual(state, "InGame")
        self.assertEqual(code, plus_screen.POPUP_PROBE_LUA)
        for forbidden in (
            "SetHide", "SetVisible", "SetHidden", "SetProperty", ":Set", "DequeuePopup", "QueuePopup",
            "EnqueuePopup", "UIManager:", "SetInterfaceMode", "Input.", "SendInput", "mouse_event",
            "keybd_event", "PostMessage", "ExecuteCommand", "Network.", "Game.", "Events.",
        ):
            self.assertNotIn(forbidden, code)
        for reader in (":LookUpControl(", ":IsHidden(", ":IsVisible(", ":GetSizeX(", ":GetSizeY("):
            self.assertIn(reader, code)
        # 结束标记由 api 追加，本模块的 Lua 不含任何哨兵行
        self.assertNotIn("__END__", code)
        self.assertNotIn("SENTINEL", code)

        # ui-probe 证据
        ui = res["ui_probe"]
        self.assertTrue(ui["ok"])
        self.assertTrue(ui["read_only_verified"])
        self.assertEqual(ui["candidate_states"], 4)
        self.assertEqual(ui["summary"]["highest_evidence"], "VISIBLE_CONTROL")
        by_name = {c["name"]: c for c in ui["contexts"]}
        self.assertEqual(by_name["TechCivicCompletedPopup"]["visible_controls"], ["ConfirmButton"])
        self.assertEqual(by_name["TechCivicCompletedPopup"]["evidence_level"], "VISIBLE_CONTROL")
        self.assertEqual(by_name["BoostUnlockedPopup"]["evidence_level"], "ERROR")
        self.assertEqual(by_name["InGame"]["evidence_level"], "CONTEXT_CONTROLS")
        self.assertEqual([p["name"] for p in ui["popup_contexts"]], ["TechCivicCompletedPopup"])

        # Lua 证据
        lua = res["lua"]
        self.assertTrue(lua["ok"])
        self.assertEqual(lua["checked"], len(plus_screen.POPUP_CONTROLS))
        self.assertEqual(lua["present_count"], 3)
        self.assertEqual(lua["absent_count"], 2)
        lua_by_name = {p["name"]: p for p in lua["popups"]}
        self.assertEqual(set(lua_by_name), {"InGamePopup", "GenericPopup", "WorldCongressPopup"})
        self.assertTrue(lua_by_name["InGamePopup"]["open"])
        self.assertEqual((lua_by_name["InGamePopup"]["size_x"], lua_by_name["InGamePopup"]["size_y"]), (420, 260))
        self.assertIs(lua_by_name["WorldCongressPopup"]["open"], False)
        self.assertIsNone(lua_by_name["GenericPopup"]["open"])
        self.assertNotIn("EvilInjected", str(res))

        # 合并视图
        merged = {p["name"]: p for p in res["popups"]}
        self.assertEqual(set(merged), {"InGamePopup", "GenericPopup", "WorldCongressPopup", "TechCivicCompletedPopup"})
        self.assertNotIn("OverviewPanel", merged)
        self.assertNotIn("BoostUnlockedPopup", merged)  # error 探针没有可见证据，不进弹窗清单
        self.assertEqual(merged["InGamePopup"]["sources"], ["lua:InGame"])
        self.assertEqual(merged["WorldCongressPopup"]["open"], False)
        self.assertIsNone(merged["GenericPopup"]["open"])
        self.assertEqual(merged["TechCivicCompletedPopup"]["sources"], ["ui-probe"])
        self.assertTrue(merged["TechCivicCompletedPopup"]["open"])
        self.assertEqual(merged["TechCivicCompletedPopup"]["ui_probe"]["visible_controls"], ["ConfirmButton"])
        self.assertEqual(res["open_popups"], ["InGamePopup", "TechCivicCompletedPopup"])
        self.assertEqual(res["closed_or_unknown_popups"], ["GenericPopup", "WorldCongressPopup"])
        # 打开的在前面
        self.assertEqual([p["name"] for p in res["popups"]][:2], ["InGamePopup", "TechCivicCompletedPopup"])

    def test_include_image_style_args_are_ignored_and_still_no_capture(self):
        api = FakeApi()
        with mock.patch.object(plus_screen, "_make_probe", side_effect=AssertionError("no capture from inspect")):
            res = plus_screen.dispatch("inspect_screen", {"include_image": True, "explicit_request": True}, api)
        self.assertTrue(res["ok"])
        self.assertNotIn("_png", res)

    def test_degrades_when_ui_probe_fails(self):
        api = FakeApi(get_exc=RuntimeError("community service offline"))
        res = plus_screen.inspect_screen({}, api)
        self.assertTrue(res["ok"])
        self.assertTrue(res["degraded"])
        self.assertFalse(res["ui_probe"]["ok"])
        self.assertEqual(res["ui_probe"]["error"], "REQUEST_FAILED")
        self.assertTrue(res["lua"]["ok"])
        self.assertEqual(res["open_popups"], ["InGamePopup"])
        self.assertNotIn("_png", res)

    def test_degrades_when_lua_fails(self):
        api = FakeApi(lua_exc=RuntimeError("state InGame missing"))
        res = plus_screen.inspect_screen({}, api)
        self.assertTrue(res["ok"])
        self.assertTrue(res["degraded"])
        self.assertEqual(res["lua"]["error"], "LUA_CALL_FAILED")
        self.assertFalse(res["lua"]["ok"])
        self.assertTrue(res["ui_probe"]["ok"])
        self.assertEqual(res["open_popups"], ["TechCivicCompletedPopup"])
        self.assertNotIn("_png", res)

    def test_both_sources_fail(self):
        api = FakeApi(get_exc=RuntimeError("x"), lua_exc=RuntimeError("y"))
        res = plus_screen.inspect_screen({}, api)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "SCREEN_INSPECT_UNAVAILABLE")
        self.assertTrue(res["degraded"])
        self.assertEqual(res["popups"], [])
        self.assertEqual(res["open_popups"], [])
        self.assertNotIn("_png", res)

    def test_lua_incomplete_or_context_missing_is_not_trusted(self):
        # 只有截断行、没有 CTX 头
        res = plus_screen.inspect_screen({}, FakeApi(lua_lines=["PLUS_SCREEN|POPUP|InGamePopup|PRESENT|true"]))
        self.assertFalse(res["lua"]["ok"])
        self.assertEqual(res["lua"]["error"], "LUA_PROBE_INCOMPLETE")
        self.assertEqual(res["lua"]["popups"], [])
        # 上下文不可用
        res = plus_screen.inspect_screen({}, FakeApi(lua_lines=["PLUS_SCREEN|CTX|false"]))
        self.assertFalse(res["lua"]["ok"])
        self.assertEqual(res["lua"]["error"], "LUA_CONTEXT_UNAVAILABLE")
        # ui-probe 仍单独可用，所以整体 ok 但降级
        self.assertTrue(res["ok"])
        self.assertTrue(res["degraded"])
        # 全部 ABSENT 是一份完整清单（合法）
        res = plus_screen.inspect_screen({}, FakeApi(lua_lines=["PLUS_SCREEN|CTX|true", "PLUS_SCREEN|POPUP|InGamePopup|ABSENT"]))
        self.assertTrue(res["lua"]["ok"])
        self.assertEqual(res["lua"]["absent_count"], 1)

    def test_ui_probe_not_readonly_is_rejected(self):
        for bad in (
            {"read_only": False, "mutation_calls": 0, "probes": []},
            {"read_only": True, "mutation_calls": 3, "probes": []},
        ):
            res = plus_screen.inspect_screen({}, FakeApi(probe_data=bad))
            self.assertFalse(res["ui_probe"]["ok"])
            self.assertEqual(res["ui_probe"]["error"], "UI_PROBE_NOT_READ_ONLY")
            self.assertEqual(res["open_popups"], ["InGamePopup"])  # Lua 仍可用，ui-probe 证据被排除

    def test_ui_probe_without_readonly_metadata_does_not_lift_open(self):
        payload = _ui_probe_payload()
        payload.pop("read_only")
        payload.pop("mutation_calls")
        api = FakeApi(probe_data=payload, lua_lines=["PLUS_SCREEN|CTX|true", "PLUS_SCREEN|POPUP|InGamePopup|ABSENT"])
        res = plus_screen.inspect_screen({}, api)
        self.assertTrue(res["ui_probe"]["ok"])
        self.assertFalse(res["ui_probe"]["read_only_verified"])
        merged = {p["name"]: p for p in res["popups"]}
        self.assertIsNone(merged["TechCivicCompletedPopup"]["open"])
        self.assertEqual(res["open_popups"], [])

    def test_session_failure_is_not_fatal(self):
        api = FakeApi(session_exc=RuntimeError("no session"))
        res = plus_screen.inspect_screen({}, api)
        self.assertTrue(res["ok"])
        self.assertIsNone(res["session"])
        self.assertIn("session_error", res)
        self.assertNotIn("_png", res)


class EncodePngTests(unittest.TestCase):
    def test_encodes_real_png_bytes_in_memory(self):
        img = Image.new("RGB", (4, 3), (10, 20, 30))
        data, w, h = plus_screen._encode_png(img, 4, 3)
        self.assertEqual((w, h), (4, 3))
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        back = Image.open(io.BytesIO(data))
        self.assertEqual((back.format, back.size), ("PNG", (4, 3)))
        self.assertEqual(back.convert("RGB").getpixel((0, 0)), (10, 20, 30))

    def test_rejects_size_mismatch_and_blank(self):
        with self.assertRaises(plus_screen.CaptureRefused) as ctx:
            plus_screen._encode_png(Image.new("RGB", (2, 2), (1, 2, 3)), 4, 4)
        self.assertEqual(ctx.exception.code, "SIZE_MISMATCH")
        with self.assertRaises(plus_screen.CaptureRefused) as ctx:
            plus_screen._encode_png(Image.new("RGB", (2, 2), (0, 0, 0)), 2, 2)
        self.assertEqual(ctx.exception.code, "BLANK_CAPTURE")


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Win32WrapperTests(unittest.TestCase):
    def test_grab_region_forwards_bbox_and_all_screens_only(self):
        # 构造真实薄封装只做 API 绑定；ImageGrab.grab 被 mock，不接触屏幕。
        probe = plus_screen._Win32Probe()
        sentinel = Image.new("RGB", (4, 4), (1, 2, 3))
        with mock.patch("PIL.ImageGrab.grab", return_value=sentinel) as grab:
            out = probe.grab_region((10, 20, 30, 40))
        grab.assert_called_once_with(bbox=(10, 20, 30, 40), all_screens=True)
        self.assertIs(out, sentinel)

    def test_capture_does_not_need_win32gui(self):
        # 本机没有 win32gui；模块只依赖 ctypes + PIL.ImageGrab
        self.assertNotIn("win32gui", sys.modules)


class CaptureGateTests(unittest.TestCase):
    def test_requires_explicit_boolean_request(self):
        for args in ({}, None, {"explicit_request": False}, {"explicit_request": "true"}, {"explicit_request": 1}, {"explicit_request": None}):
            with mock.patch.object(plus_screen, "_make_probe", side_effect=AssertionError("must not probe Win32 without explicit request")):
                res = plus_screen.dispatch("capture_screen", args, ExplodingApi())
            self.assertFalse(res["ok"])
            self.assertEqual(res["error"], "EXPLICIT_IMAGE_REQUEST_REQUIRED")
            self.assertNotIn("_png", res)
            self.assertNotIn("width", res)


class CaptureSuccessTests(unittest.TestCase):
    def _assert_valid_png(self, res, size=(640, 360), color=(15, 90, 170)):
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["tool"], "capture_screen")
        self.assertEqual(res["mime"], "image/png")
        self.assertEqual((res["width"], res["height"]), size)
        self.assertIsInstance(res["_png"], bytes)
        self.assertEqual(res["bytes"], len(res["_png"]))
        self.assertTrue(res["_png"].startswith(b"\x89PNG\r\n\x1a\n"))
        back = Image.open(io.BytesIO(res["_png"]))
        self.assertEqual(back.size, size)
        self.assertEqual(back.convert("RGB").getpixel((0, 0)), color)

    def test_success_client_rect_only_and_ignores_non_occluding_windows(self):
        probe = FakeProbe()
        probe.above = [
            {"hwnd": 0x201, "visible": False, "rect": (100, 80, 740, 440)},          # 不可见
            {"hwnd": 0x202, "visible": True, "rect": (800, 80, 900, 200)},           # 可见但不相交
            {"hwnd": 0x203, "visible": True, "minimized": True, "rect": (0, 0, 2000, 1200)},  # 最小化
            {"hwnd": 0x204, "visible": True, "cloaked": True, "rect": (0, 0, 2000, 1200)},   # 其它虚拟桌面
            {"hwnd": 0x205, "visible": True, "rect": (740, 80, 900, 440)},           # 仅贴边，不相交
        ]
        res = _capture(probe)
        self._assert_valid_png(res)
        self.assertEqual(probe.grab_calls, [(100, 80, 740, 440)])
        self.assertEqual(probe.aware_calls, 1)
        self.assertEqual(res["window"], {"image": "CivilizationVI_DX12.exe", "hwnd": 0x100, "pid": 4242,
                                          "client_rect": {"x": 100, "y": 80, "width": 640, "height": 360}})
        v = res["verification"]
        self.assertTrue(v["foreground_is_game"])
        self.assertTrue(v["process_image_verified"])
        self.assertFalse(v["minimized"])
        self.assertFalse(v["cloaked"])
        self.assertTrue(v["on_screen"])
        self.assertEqual(v["occluders"], 0)
        self.assertEqual(v["dpi_awareness"], "per-monitor")
        self.assertEqual(v["window_dpi"], 144)
        self.assertTrue(v["checked_before_and_after"])
        self.assertEqual(res["privacy"], {"client_area_only": True, "other_windows_included": False, "written_to_disk": False})

    def test_negative_virtual_screen_coordinates_allowed(self):
        probe = FakeProbe(client=(-1600, 50, 640, 360), virtual=(-1920, 0, 3840, 1080))
        res = _capture(probe)
        self._assert_valid_png(res)
        self.assertEqual(probe.grab_calls, [(-1600, 50, -960, 410)])
        self.assertEqual(res["window"]["client_rect"]["x"], -1600)

    def test_path_validator(self):
        self.assertTrue(plus_screen._is_civ6_dx12_image(GAME_PATH))
        self.assertTrue(plus_screen._is_civ6_dx12_image(GAME_PATH.lower().replace("\\", "/")))
        self.assertFalse(plus_screen._is_civ6_dx12_image(r"C:\Temp\CivilizationVI_DX12.exe"))
        self.assertFalse(plus_screen._is_civ6_dx12_image(GAME_PATH.replace("CivilizationVI_DX12.exe", "CivilizationVI.exe")))
        self.assertFalse(plus_screen._is_civ6_dx12_image(GAME_PATH + ".bak"))
        self.assertFalse(plus_screen._is_civ6_dx12_image(r"C:\evil\Base\Binaries\Win64Steam\CivilizationVI_DX12.exe"))
        for bad in ("", None, 123, r"CivilizationVI_DX12.exe"):
            self.assertFalse(plus_screen._is_civ6_dx12_image(bad))


class CaptureRefusalTests(unittest.TestCase):
    def test_refusals_never_return_png_and_never_grab(self):
        def set_attr(**kw):
            return lambda p: [setattr(p, k, v) for k, v in kw.items()]

        def add_overlap(count=1):
            def apply(p):
                p.above = [{"hwnd": 0x300 + i, "visible": True, "rect": (200 + i, 100, 400, 300)} for i in range(count)]
            return apply

        cases = [
            ("no foreground", set_attr(fg=0), "NOT_FOREGROUND"),
            ("other app", set_attr(image=r"C:\Windows\System32\notepad.exe"), "NOT_GAME_FOREGROUND"),
            ("lookalike exe outside game tree", set_attr(image=r"C:\Temp\CivilizationVI_DX12.exe"), "NOT_GAME_FOREGROUND"),
            ("GL executable not DX12", set_attr(image=GAME_PATH.replace("CivilizationVI_DX12.exe", "CivilizationVI.exe")), "NOT_GAME_FOREGROUND"),
            ("process image unreadable", set_attr(proc_exc=OSError("access denied")), "PROCESS_UNVERIFIED"),
            ("minimized", set_attr(minimized=True), "MINIMIZED"),
            ("not visible", set_attr(visible=False), "NOT_VISIBLE"),
            ("cloaked", set_attr(cloaked=True), "CLOAKED"),
            ("dpi setup failed", set_attr(awareness_exc=OSError("denied")), "DPI_UNAVAILABLE"),
            ("dpi not per-monitor", set_attr(awareness_result="system"), "DPI_UNAVAILABLE"),
            ("dpi value zero", set_attr(dpi=0), "DPI_UNVERIFIED"),
            ("dpi value absurd", set_attr(dpi=99999), "DPI_UNVERIFIED"),
            ("empty client area", set_attr(client=(100, 80, 0, 360)), "EMPTY_CLIENT_AREA"),
            ("client area off screen", set_attr(virtual=(0, 0, 1920, 1080), client=(1500, 80, 640, 360)), "OFFSCREEN"),
            ("client area above screen", set_attr(client=(100, -20, 640, 360)), "OFFSCREEN"),
            ("one occluder", add_overlap(1), "OCCLUDED"),
            ("two occluders", add_overlap(2), "OCCLUDED"),
        ]
        for label, configure, expected in cases:
            with self.subTest(case=label):
                probe = FakeProbe()
                configure(probe)
                res = _capture(probe)
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], expected)
                self.assertNotIn("_png", res)
                self.assertEqual(probe.grab_calls, [])
                if expected == "OCCLUDED":
                    self.assertIn("occluders", res)
                    self.assertGreaterEqual(res["occluders"], 1)

    def test_occluder_count_reported(self):
        probe = FakeProbe()
        probe.above = [
            {"hwnd": 0x301, "visible": True, "rect": (100, 80, 740, 440)},
            {"hwnd": 0x302, "visible": True, "rect": (700, 400, 800, 500)},
        ]
        res = _capture(probe)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "OCCLUDED")
        self.assertEqual(res["occluders"], 2)
        self.assertNotIn("_png", res)

    def test_grab_failures(self):
        cases = [
            ("grab raises", {"grab_exc": RuntimeError("gdi fail")}, "CAPTURE_FAILED"),
            ("wrong pixel size", {"grab_image": Image.new("RGB", (320, 180), (1, 2, 3))}, "SIZE_MISMATCH"),
            ("all black frame", {"grab_image": Image.new("RGB", (640, 360), (0, 0, 0))}, "BLANK_CAPTURE"),
        ]
        for label, kw, expected in cases:
            with self.subTest(case=label):
                probe = FakeProbe(**kw)
                res = _capture(probe)
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], expected)
                self.assertNotIn("_png", res)
                self.assertEqual(len(probe.grab_calls), 1)

    def test_state_change_during_grab_discards_image(self):
        def moves(probe):
            probe.client = (300, 80, 640, 360)

        def occluder_appears(probe):
            probe.above.append({"hwnd": 0x301, "visible": True, "rect": (100, 80, 740, 440)})

        def minimizes(probe):
            probe.minimized = True

        def foreground_lost(probe):
            probe.fg = 0x999

        for label, mutate in (
            ("foreground changed", foreground_lost),
            ("window moved", moves),
            ("occluder appeared", occluder_appears),
            ("minimized during grab", minimizes),
        ):
            with self.subTest(case=label):
                probe = FakeProbe()
                probe.on_grab = mutate
                res = _capture(probe)
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], "STATE_CHANGED")
                self.assertNotIn("_png", res)
                self.assertEqual(len(probe.grab_calls), 1)

    def test_make_probe_failure_is_structured(self):
        with mock.patch.object(plus_screen, "_make_probe", side_effect=plus_screen.CaptureRefused("WIN32_UNAVAILABLE", "x")):
            res = plus_screen.dispatch("capture_screen", {"explicit_request": True}, ExplodingApi())
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "WIN32_UNAVAILABLE")
        self.assertNotIn("_png", res)


class SourceHygieneTests(unittest.TestCase):
    def test_no_window_activation_input_or_disk_apis_in_module(self):
        src = _MOD_PATH.read_text(encoding="utf-8")
        for banned in (
            "SetForegroundWindow", "ShowWindow", "SwitchToThisWindow", "AllowSetForegroundWindow",
            "SendInput", "mouse_event", "keybd_event", "PostMessage", "SendMessage",
            "SetWindowPos", "MoveWindow", "AttachThreadInput", "PrintWindow", "BitBlt", "GetDC",
            "SetWindowLong", "DestroyWindow", "subprocess", "socket", "urlopen", "Popen",
            "open(", "write_text", "write_bytes",
        ):
            self.assertNotIn(banned, src, "unexpected API token in plus_screen.py: %s" % banned)
        # 屏幕像素只有一个入口
        self.assertEqual(src.count("ImageGrab.grab("), 1)
        # 模块不靠 win32gui
        self.assertNotIn("import win32gui", src)
        self.assertNotIn("from win32gui", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
