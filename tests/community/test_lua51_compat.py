"""Lua 5.1 (Civ6 Havok Script) compatibility gate and regression tests.

Civilization VI executes FireTuner Lua in a Lua 5.1-compatible runtime, which
rejects empty statements (e.g. ``; ;``) that Lua 5.3 accepts silently.
"""

from __future__ import annotations

import asyncio
import inspect
from unittest.mock import AsyncMock, Mock

import pytest

from civ_mcp import lua as lq
from civ_mcp.game_state import GameState
from civ_mcp.lua import cities, governance


@pytest.fixture
def lua51():
    return pytest.importorskip("lupa.lua51").LuaRuntime()


def _exec_lua51(vm, code: str) -> list[str]:
    out: list[str] = []
    vm.globals().print = lambda *args: out.append("\t".join(str(a) for a in args))
    vm.execute(code)
    assert out and out[-1] == lq.SENTINEL
    return out[:-1]


@pytest.mark.parametrize(
    "assignments",
    [
        {0: "POLICY_DISCIPLINE"},
        {0: "POLICY_DISCIPLINE", 1: "POLICY_URBAN_PLANNING"},
        {
            0: "POLICY_DISCIPLINE",
            1: "POLICY_URBAN_PLANNING",
            2: "NONE",
            3: "POLICY_GOD_KING",
        },
        {0: "NONE", 1: "NONE"},
    ],
)
def test_build_set_policies_compiles_under_lua51(lua51, assignments):
    code = governance.build_set_policies(assignments)
    assert "; ;" not in code
    lua51.compile(code)


def test_multi_slot_set_policies_roundtrip_under_lua51(lua51, monkeypatch):
    lua51.execute(
        """
        slots = {[0] = -1, [1] = -1}
        slotTypes = {[0] = 1, [1] = 0}
        writes = 0
        lastClear = {}
        lastAdd = {}
        Game = {GetLocalPlayer = function() return 0 end, GetCurrentGameTurn = function() return 17 end}
        GameInfo = {
            Policies = {
                [1] = {PolicyType = "POLICY_DISCIPLINE", Index = 1, Hash = 101, GovernmentSlotType = "SLOT_MILITARY"},
                [2] = {PolicyType = "POLICY_URBAN_PLANNING", Index = 2, Hash = 102, GovernmentSlotType = "SLOT_ECONOMIC"},
            },
            Units = {},
            Yields = {},
        }
        GameInfo.Policies.POLICY_DISCIPLINE = GameInfo.Policies[1]
        GameInfo.Policies.POLICY_URBAN_PLANNING = GameInfo.Policies[2]
        local culture = {
            GetCurrentGovernment = function() return 0 end,
            GetNumPolicySlots = function() return 2 end,
            GetSlotType = function(_, s) return slotTypes[s] end,
            GetSlotPolicy = function(_, s) return slots[s] end,
            CanSlotPolicy = function() return true end,
            RequestPolicyChanges = function(_, clearList, addList)
                writes = writes + 1
                lastClear = clearList
                lastAdd = addList
                for slot, h in pairs(addList) do
                    if h == 101 then slots[slot] = 1 end
                    if h == 102 then slots[slot] = 2 end
                end
            end,
        }
        local emptyMembers = {Members = function() return function() return nil end end}
        Players = {
            [0] = {
                GetCulture = function() return culture end,
                GetTechs = function() return {GetScienceYield = function() return 5.0 end} end,
                GetUnits = function() return emptyMembers end,
                GetCities = function() return emptyMembers end,
            }
        }
        UI = {RequestPlayerOperation = function() end}
        PlayerOperations = {UNLOCK_POLICIES = 1}
        """
    )
    conn = Mock()
    conn.execute_write = AsyncMock(side_effect=lambda code: _exec_lua51(lua51, code))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    receipt = asyncio.run(
        GameState(conn).set_policies(
            {0: "POLICY_DISCIPLINE", 1: "POLICY_URBAN_PLANNING"}
        )
    )
    assert receipt.startswith("POLICIES_OBSERVED|")
    assert "0:1:POLICY_DISCIPLINE|1:0:POLICY_URBAN_PLANNING" in receipt
    assert lua51.globals().writes == 1
    assert lua51.globals().lastAdd[0] == 101
    assert lua51.globals().lastAdd[1] == 102


def test_verify_production_handles_missing_gamecore_get_turns_left(lua51):
    lua51.execute(
        """
        Game = {GetLocalPlayer = function() return 0 end}
        bq_no_turns = {CurrentlyBuilding = function() return "UNIT_BUILDER" end}
        bq_with_turns = {
            CurrentlyBuilding = function() return "UNIT_BUILDER" end,
            GetTurnsLeft = function() return 10 end,
        }
        current_bq = bq_no_turns
        city = {GetID = function() return 65536 end, GetBuildQueue = function() return current_bq end}
        Players = {
            [0] = {
                GetCities = function()
                    return {Members = function() return ipairs({city}) end}
                end
            }
        }
        """
    )
    code = cities.build_verify_production(65536, "UNIT_BUILDER")
    lua51.compile(code)
    assert _exec_lua51(lua51, code) == ["CONFIRMED|queued"]

    lua51.execute("current_bq = bq_with_turns")
    assert _exec_lua51(lua51, code) == ["CONFIRMED|10 turns"]


def test_zero_arg_lua_builders_compile_under_lua51(lua51):
    compiled = 0
    for name in sorted(dir(lq)):
        if not name.startswith("build_"):
            continue
        fn = getattr(lq, name)
        if not callable(fn):
            continue
        sig = inspect.signature(fn)
        if not all(
            p.default is not inspect.Parameter.empty for p in sig.parameters.values()
        ):
            continue
        try:
            code = fn()
        except ValueError:
            # Some builders intentionally validate non-empty required inputs.
            continue
        if isinstance(code, str):
            lua51.compile(code)
            compiled += 1
    assert compiled >= 30
