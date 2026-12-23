"""Offline receipts for a unit order followed by a definite game over.

No game, server, ledger or desktop input. Lua 5.3 cases use the test extra.
"""

import asyncio
from contextlib import asynccontextmanager

import pytest

from civ_mcp import plus_orders
from civ_mcp.plus_orders import TERMINAL_LUA, UnitOrders, terminal_outcome


BOOT = "a1" * 12
OTHER_BOOT = "000000000000000000000001"
TICKET = "b2" * 16
ORDER = {
    "boot": BOOT,
    "turn": 81,
    "unit_id": 2031628,
    "from_x": 26,
    "from_y": 17,
    "action": "melee",
    "target_x": 26,
    "target_y": 16,
}


def snapshot(mode, **overrides):
    data = {
        "local_player": 0,
        "present": True,
        "id": 2031628,
        "x": 26,
        "y": 17,
        "moves": 2,
        "type": "UNIT_MAN_AT_ARMS",
        "damage": 83,
        "attacks": 1,
        "activity": 1797587246,
        "formation": 1,
        "military": 0,
        "builds": 0,
        "spreads": 0,
        "great_actions": 0,
        "origin_improvement": -1,
        "origin_feature": -1,
        "origin_pillaged": False,
        "origin_route": 1,
        "origin_route_pillaged": False,
        "origin_park": False,
        "origin_resource": -1,
        "origin_city": -1,
        "target_improvement": -1,
        "target_feature": -1,
        "target_pillaged": False,
        "target_route": 1,
        "target_route_pillaged": False,
        "target_park": False,
        "target_resource": -1,
        "target_city": 1,
        "target_hp_1_2424836": 100,
        "target_hp_1_589830": 100,
        "target_city_id": 65536,
        "target_signature": "1:2424836,1:589830/1:65536",
    }
    data.update(overrides)
    lines = []
    for key, value in data.items():
        if isinstance(value, bool):
            text = "true" if value else "false"
        else:
            text = str(value)
        lines.append(f"U|{key}|{text}")
    lines.append("ORDER|" + mode)
    return lines


def terminal_lines(
    *,
    boot=BOOT,
    player=0,
    winning_team=0,
    victory_index=2,
    victory_type="VICTORY_CONQUEST",
    local_team=0,
    boot_ok=True,
    player_ok=True,
    winning_ok=True,
    local_team_ok=True,
    mapping_ok=True,
):
    fields = [
        ("boot_ok", str(boot_ok).lower()),
        *((("boot", boot),) if boot_ok else ()),
        ("player_ok", str(player_ok).lower()),
        *((("player", player),) if player_ok else ()),
        ("winning_ok", str(winning_ok).lower()),
        *(
            (("winning_team", winning_team), ("victory_index", victory_index))
            if winning_ok
            else ()
        ),
        ("local_team_ok", str(local_team_ok).lower()),
        *((("local_team", local_team),) if local_team_ok else ()),
        ("mapping_ok", str(mapping_ok).lower()),
        *((("victory_type", victory_type),) if mapping_ok else ()),
    ]
    return [f"TERMINAL|{key}|{value}" for key, value in fields]


class FakeConn:
    def __init__(self, responses=()):
        self.responses = list(responses)
        self.calls = []
        self.call_log = []
        self.refreshes = 0
        self.lua_states = {10: "GameCore_Tuner", 20: "InGame"}

    @asynccontextmanager
    async def exclusive(self):
        yield

    async def refresh_lua_states(self):
        self.refreshes += 1

    async def execute_in_state_once(self, state_index, code, timeout=10.0):
        if code == TERMINAL_LUA:
            kind = "terminal"
        elif state_index == 10:
            kind = "preflight"
        elif "local execute=true\n" in code:
            kind = "execute"
        elif "local reading=true\n" in code:
            kind = "read"
        else:
            kind = "preview"
        self.calls.append(kind)
        self.call_log.append((kind, state_index))
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def preview_order(orders, conn):
    result = asyncio.run(orders.handle(conn, {"mode": "preview", "order": ORDER}))
    assert result["ok"] is True and result["status"] == "PREVIEW"
    assert result["ticket"] == TICKET
    assert result["before"]["local_player"] == 0
    return result["ticket"]


def execute_order(orders, conn, ticket=TICKET):
    return asyncio.run(
        orders.handle(conn, {"mode": "execute", "ticket": ticket, "confirm": True})
    )


def completed_execute_responses(final_check, *terminal_replies):
    return [
        ["CHECK|OK"],
        snapshot("PREVIEW"),
        ["CHECK|OK"],
        snapshot("SENT"),
        snapshot("READ", activity=1225574625),
        [final_check],
        *terminal_replies,
    ]


def test_win_after_actual_order_is_terminal_and_single_use(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            snapshot("SENT"),
            snapshot("READ", activity=1225574625),
            ["CHECK|GAME_OVER"],
            terminal_lines(),
        ]
    )
    ticket = preview_order(orders, conn)
    result = execute_order(orders, conn, ticket)
    assert result["status"] == "GAME_WON"
    assert result["victoryType"] == "VICTORY_CONQUEST"
    assert result["ok"] is True
    assert result["ticket"] == TICKET
    assert result["after"]["activity"] == 1225574625
    assert "reason" not in result and "error" not in result
    assert conn.calls == [
        "preflight",
        "preview",
        "preflight",
        "execute",
        "read",
        "preflight",
        "terminal",
    ]
    assert conn.call_log[-1] == ("terminal", 20)
    assert [state for kind, state in conn.call_log if kind == "terminal"] == [20]
    # The receipt is stable, and a repeated execute is a duplicate, not a resend.
    receipt = asyncio.run(orders.handle(conn, {"mode": "receipt", "ticket": ticket}))
    assert receipt == result
    duplicate = execute_order(orders, conn, ticket)
    assert duplicate["status"] == "GAME_WON"
    assert duplicate["victoryType"] == "VICTORY_CONQUEST"
    assert duplicate["duplicate"] is True
    assert conn.calls == [
        "preflight",
        "preview",
        "preflight",
        "execute",
        "read",
        "preflight",
        "terminal",
    ]


def test_loss_uses_local_team_and_reports_mapped_type(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            snapshot("SENT"),
            snapshot("READ", activity=1225574625),
            ["CHECK|GAME_OVER"],
            terminal_lines(
                winning_team=2,
                victory_index=3,
                victory_type="VICTORY_CULTURE",
                local_team=0,
            ),
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "GAME_LOST"
    assert result["victoryType"] == "VICTORY_CULTURE"
    assert result["ok"] is True
    assert conn.calls.count("execute") == 1


def test_same_game_terminal_is_reported_after_turn_changed(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            snapshot("SENT"),
            snapshot("READ", activity=1225574625),
            ["CHECK|TURN_CHANGED"],
            terminal_lines(
                winning_team=0,
                victory_index=0,
                victory_type="VICTORY_TECHNOLOGY",
                local_team=0,
            ),
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "GAME_WON"
    assert result["victoryType"] == "VICTORY_TECHNOLOGY"
    assert result["ok"] is True


def test_lost_execute_response_still_checks_terminal_without_resending(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            RuntimeError("missing or invalid order receipt: []"),
            terminal_lines(),
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "GAME_WON"
    assert result["victoryType"] == "VICTORY_CONQUEST"
    assert result["ok"] is True
    assert conn.calls.count("execute") == 1
    assert conn.calls[-2:] == ["execute", "terminal"]
    assert "error" not in result


def test_execute_blocked_by_race_with_terminal_uses_terminal_receipt(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            ["ORDER|ERROR|BLOCKED:GAME_OVER"],
            terminal_lines(),
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "GAME_WON"
    assert result["victoryType"] == "VICTORY_CONQUEST"
    assert result["ok"] is True
    assert conn.calls.count("execute") == 1
    assert "read" not in conn.calls
    assert "reason" not in result


def test_read_error_then_terminal_reports_win(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            snapshot("SENT"),
            RuntimeError("OUTCOME_UNKNOWN: sentinel missing"),
            ["CHECK|GAME_OVER"],
            terminal_lines(),
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "GAME_WON"
    assert result["victoryType"] == "VICTORY_CONQUEST"
    assert result["ok"] is True
    assert "error" not in result and "reason" not in result
    assert conn.calls.count("execute") == 1


def test_final_preflight_error_then_terminal_reports_win(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            snapshot("SENT"),
            snapshot("READ", activity=1225574625),
            RuntimeError("incomplete world preflight"),
            terminal_lines(),
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "GAME_WON"
    assert result["victoryType"] == "VICTORY_CONQUEST"
    assert result["ok"] is True
    assert "error" not in result and "reason" not in result
    assert conn.calls.count("execute") == 1


def test_lost_execute_response_without_terminal_evidence_stays_unknown(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            RuntimeError("OUTCOME_UNKNOWN: sentinel missing"),
            terminal_lines(winning_team=-1, victory_index=-1, victory_type="nil"),
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "OUTCOME_UNKNOWN"
    assert result["ok"] is False
    assert result["error"] == "OUTCOME_UNKNOWN: sentinel missing"
    assert "victoryType" not in result
    assert conn.calls.count("execute") == 1
    # A complete well-formed undecided reply is not retried in the other state.
    assert [state for kind, state in conn.call_log if kind == "terminal"] == [20]


@pytest.mark.parametrize(
    "final_check,evidence",
    [
        ("CHECK|WORLD_CHANGED", {"boot": OTHER_BOOT}),
        ("CHECK|GAME_OVER", {"boot": OTHER_BOOT}),
        ("CHECK|GAME_OVER", {"player": 1}),
    ],
)
def test_other_world_or_player_is_never_terminal(monkeypatch, final_check, evidence):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            snapshot("SENT"),
            snapshot("READ", activity=1225574625),
            [final_check],
            terminal_lines(**evidence),
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "OUTCOME_UNKNOWN"
    assert result["ok"] is False
    assert result["reason"] == "WORLD_OR_TURN_CHANGED_AFTER_REQUEST"
    assert "victoryType" not in result
    assert conn.calls.count("execute") == 1
    assert [state for kind, state in conn.call_log if kind == "terminal"] == [20]


@pytest.mark.parametrize(
    "evidence,falls_back",
    [
        ({"winning_ok": False, "mapping_ok": False}, True),
        ({"winning_team": -1, "victory_index": -1, "victory_type": "nil"}, False),
        ({"victory_index": 99, "victory_type": "nil"}, False),
        ({"mapping_ok": False}, True),
        ({"local_team_ok": False}, True),
        ({"boot_ok": False}, True),
        ({"player_ok": False}, True),
        ({"victory_type": "NotAVictoryType"}, False),
        ({"winning_team": "0", "victory_index": "2", "victory_type": "nil"}, False),
        ({"local_team": -1}, True),
    ],
)
def test_unknown_or_undecided_evidence_stays_outcome_unknown(monkeypatch, evidence, falls_back):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    broken = terminal_lines(**evidence)
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            snapshot("SENT"),
            snapshot("READ", activity=1225574625),
            ["CHECK|GAME_OVER"],
            broken,
            broken,
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "OUTCOME_UNKNOWN"
    assert result["ok"] is False
    assert result["reason"] == "WORLD_OR_TURN_CHANGED_AFTER_REQUEST"
    assert "victoryType" not in result
    assert conn.calls.count("execute") == 1
    terminal_states = [state for kind, state in conn.call_log if kind == "terminal"]
    assert terminal_states == ([20, 10] if falls_back else [20])


def test_failed_terminal_read_is_unknown_not_win_or_loss(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            snapshot("SENT"),
            snapshot("READ", activity=1225574625),
            ["CHECK|GAME_OVER"],
            RuntimeError("OUTCOME_UNKNOWN: sentinel missing"),
            TimeoutError("GameCore_Tuner terminal read timed out"),
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "OUTCOME_UNKNOWN"
    assert result["ok"] is False
    assert result["reason"] == "WORLD_OR_TURN_CHANGED_AFTER_REQUEST"
    assert "victoryType" not in result
    assert conn.calls.count("execute") == 1
    assert [state for kind, state in conn.call_log if kind == "terminal"] == [20, 10]


@pytest.mark.parametrize(
    "ingame_reply",
    [
        TimeoutError("InGame terminal read timed out"),
        ConnectionError("OUTCOME_UNKNOWN: sentinel missing; command was not replayed"),
        [],
        ["TERMINAL|boot_ok|false"],
        ["TERMINAL|boot|" + BOOT, "TERMINAL|boot|" + BOOT],
    ],
)
def test_ingame_unresponsive_falls_back_to_readonly_gamecore_probe(monkeypatch, ingame_reply):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        completed_execute_responses("CHECK|GAME_OVER", ingame_reply, terminal_lines())
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "GAME_WON"
    assert result["victoryType"] == "VICTORY_CONQUEST"
    assert result["ok"] is True
    assert result["after"]["activity"] == 1225574625
    assert "error" not in result and "reason" not in result
    assert conn.calls.count("execute") == 1
    assert conn.call_log[-3:] == [
        ("preflight", 10),
        ("terminal", 20),
        ("terminal", 10),
    ]


def test_gamecore_fallback_can_report_loss_with_mapped_type(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        completed_execute_responses(
            "CHECK|GAME_OVER",
            ConnectionError("OUTCOME_UNKNOWN: InGame sentinel missing"),
            terminal_lines(
                winning_team=2,
                victory_index=3,
                victory_type="VICTORY_CULTURE",
                local_team=0,
            ),
        )
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "GAME_LOST"
    assert result["victoryType"] == "VICTORY_CULTURE"
    assert result["ok"] is True
    assert [state for kind, state in conn.call_log if kind == "terminal"] == [20, 10]
    assert conn.calls.count("execute") == 1


@pytest.mark.parametrize(
    "gamecore_reply",
    [
        TimeoutError("GameCore_Tuner terminal read timed out"),
        [],
        terminal_lines(winning_team=-1, victory_index=-1, victory_type="nil"),
        terminal_lines(victory_index=99, victory_type="nil"),
        terminal_lines(boot=OTHER_BOOT),
        terminal_lines(player=1),
        terminal_lines(local_team=-1),
        terminal_lines(mapping_ok=False),
    ],
)
def test_failed_gamecore_fallback_stays_unknown(monkeypatch, gamecore_reply):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        completed_execute_responses(
            "CHECK|GAME_OVER",
            TimeoutError("InGame terminal read timed out"),
            gamecore_reply,
        )
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "OUTCOME_UNKNOWN"
    assert result["ok"] is False
    assert result["reason"] == "WORLD_OR_TURN_CHANGED_AFTER_REQUEST"
    assert "victoryType" not in result
    assert conn.calls.count("execute") == 1
    assert [state for kind, state in conn.call_log if kind == "terminal"] == [20, 10]


def test_wellformed_ingame_undecided_is_not_overridden_by_gamecore(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        completed_execute_responses(
            "CHECK|GAME_OVER",
            terminal_lines(winning_team=-1, victory_index=-1, victory_type="nil"),
            terminal_lines(),
        )
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "OUTCOME_UNKNOWN"
    assert result["ok"] is False
    assert result["reason"] == "WORLD_OR_TURN_CHANGED_AFTER_REQUEST"
    assert "victoryType" not in result
    assert [state for kind, state in conn.call_log if kind == "terminal"] == [20]
    # The valid GameCore reply is intentionally left unconsumed: a complete
    # InGame observation, including undecided, is not a missing response.
    assert len(conn.responses) == 1


def test_ingame_unresponsive_fallback_also_works_after_lost_execute_reply(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            TimeoutError("missing or invalid order receipt"),
            TimeoutError("InGame terminal read timed out"),
            terminal_lines(winning_team=0, victory_index=2, local_team=0),
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "GAME_WON"
    assert result["victoryType"] == "VICTORY_CONQUEST"
    assert result["ok"] is True
    assert "error" not in result
    assert conn.calls.count("execute") == 1
    assert [state for kind, state in conn.call_log if kind == "terminal"] == [20, 10]


def test_ongoing_game_keeps_ordinary_order_outcome_without_terminal_probe(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn(
        [
            ["CHECK|OK"],
            snapshot("PREVIEW"),
            ["CHECK|OK"],
            snapshot("SENT"),
            snapshot("READ", activity=1225574625),
            ["CHECK|OK"],
        ]
    )
    preview_order(orders, conn)
    result = execute_order(orders, conn)
    assert result["status"] == "STATE_CHANGED"
    assert result["ok"] is True
    assert "victoryType" not in result
    assert conn.calls == ["preflight", "preview", "preflight", "execute", "read", "preflight"]


def test_game_over_preflight_still_blocks_dispatch(monkeypatch):
    monkeypatch.setattr(plus_orders.secrets, "token_hex", lambda n: TICKET)
    orders = UnitOrders()
    conn = FakeConn([["CHECK|OK"], snapshot("PREVIEW")])
    preview_order(orders, conn)
    conn.responses.append(["CHECK|GAME_OVER"])
    result = execute_order(orders, conn)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "GAME_OVER"
    assert result["ok"] is False
    assert conn.calls == ["preflight", "preview", "preflight"]
    duplicate = execute_order(orders, conn)
    assert duplicate["status"] == "BLOCKED"
    assert duplicate["duplicate"] is True
    assert conn.calls == ["preflight", "preview", "preflight"]


def test_preview_preflight_game_over_never_probes_ingame():
    orders = UnitOrders()
    conn = FakeConn([["CHECK|GAME_OVER"]])
    result = asyncio.run(orders.handle(conn, {"mode": "preview", "order": ORDER}))
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "GAME_OVER"
    assert result["ok"] is False
    assert conn.calls == ["preflight"]
    assert orders.records == {}


def test_parser_rejects_malformed_or_duplicated_terminal_evidence():
    good = terminal_lines()
    assert terminal_outcome(good, BOOT, 0) == {
        "status": "GAME_WON",
        "victoryType": "VICTORY_CONQUEST",
    }
    assert terminal_outcome(good, BOOT, True) is None
    assert terminal_outcome(good, OTHER_BOOT, 0) is None
    assert terminal_outcome([], BOOT, 0) is None
    assert terminal_outcome(good + ["TERMINAL|boot|" + BOOT], BOOT, 0) is None
    assert terminal_outcome(good + ["TERMINAL|extra|1"], BOOT, 0) is None
    assert terminal_outcome(good[:-1], BOOT, 0) is None
    bad_number = [line.replace("TERMINAL|winning_team|0", "TERMINAL|winning_team|0.5") for line in good]
    assert terminal_outcome(bad_number, BOOT, 0) is None
    assert terminal_outcome([line.replace("|0", "|nil") if line.startswith("TERMINAL|player|") else line for line in good], BOOT, 0) is None
    assert terminal_outcome(terminal_lines(local_team=-1), BOOT, 0) is None
    assert terminal_outcome(terminal_lines(local_team=-99, victory_index=-1, victory_type="nil"), BOOT, 0) is None


def test_generated_order_script_observes_local_player():
    code = plus_orders.lua(ORDER, "preview")
    assert "emit('local_player',me)" in code
    lua53 = pytest.importorskip("lupa.lua53")
    lua53.LuaRuntime().compile(code)


# --- Optional Lua 5.3 fixtures: execute the real terminal probe against stubs ---


_LUA_BASE = r"""
out={}
print=function(s) out[#out+1]=tostring(s) end
GameConfiguration={GetValue=function(k) assert(k=='CIV6_PLUS_BOOT'); return BOOT end}
Game={GetLocalPlayer=function() return 0 end,
      GetWinningTeam=function() return 0,2 end}
Players={[0]={GetTeam=function() return 0 end},[1]={GetTeam=function() return 1 end}}
local victories={{Index=0,VictoryType='VICTORY_TECHNOLOGY'},
                 {Index=2,VictoryType='VICTORY_CONQUEST'},
                 {Index=3,VictoryType='VICTORY_CULTURE'}}
GameInfo={Victories=function()
    local i=0
    return function() i=i+1; return victories[i] end
end}
"""


def run_terminal_probe(setup=""):
    lua53 = pytest.importorskip("lupa.lua53")
    lua = lua53.LuaRuntime()
    lua.globals().BOOT = BOOT
    lua.execute(_LUA_BASE + "\n" + setup)
    lua.execute(TERMINAL_LUA)
    return [str(value) for value in lua.globals().out.values()]


def test_lua_probe_reads_two_returns_and_maps_victory_index():
    lines = run_terminal_probe()
    assert "TERMINAL|winning_team|0" in lines
    assert "TERMINAL|victory_index|2" in lines
    assert "TERMINAL|victory_type|VICTORY_CONQUEST" in lines
    assert "TERMINAL|local_team|0" in lines
    assert terminal_outcome(lines, BOOT, 0) == {
        "status": "GAME_WON",
        "victoryType": "VICTORY_CONQUEST",
    }


def test_lua_probe_maps_other_type_and_detects_loss():
    lines = run_terminal_probe(
        "Game.GetWinningTeam=function() return 2,3 end\n"
        "Players[0]={GetTeam=function() return 0 end}"
    )
    assert terminal_outcome(lines, BOOT, 0) == {
        "status": "GAME_LOST",
        "victoryType": "VICTORY_CULTURE",
    }


@pytest.mark.parametrize(
    "setup",
    [
        "Game.GetWinningTeam=function() return -1,-1 end",
        "Game.GetWinningTeam=function() return -1,2 end",
        "Game.GetWinningTeam=function() return 0 end",
        "Game.GetWinningTeam=function() return 0,nil end",
        "Game.GetWinningTeam=function() return 0,-1 end",
        "Game.GetWinningTeam=function() return 0,99 end",
        "Game.GetWinningTeam=function() return '0','2' end",
        "Game.GetWinningTeam=function() error('boom') end",
        "GameInfo.Victories=function() error('no victories table') end",
        "Players[0]=nil",
        "Players[0]={GetTeam=function() error('no team') end}",
        "Players[0]={GetTeam=function() return '0' end}",
        "Players[0]={GetTeam=function() return -1 end}",
        "Game.GetLocalPlayer=function() return 1 end",
        "Game.GetLocalPlayer=function() return '0' end",
        "Game.GetLocalPlayer=function() error('no player') end",
        "GameConfiguration.GetValue=function() return 123 end",
        "GameConfiguration.GetValue=function() return OTHERBOOT end",
        "GameConfiguration.GetValue=function() error('no boot') end",
    ],
)
def test_lua_probe_rejects_changed_unknown_and_undecided(setup):
    lua53 = pytest.importorskip("lupa.lua53")
    lua = lua53.LuaRuntime()
    lua.globals().BOOT = BOOT
    lua.globals().OTHERBOOT = OTHER_BOOT
    # Assertions inside the stub would abort the whole script, so use the real
    # key check only in the default fixture.
    lua.execute(
        _LUA_BASE.replace(
            "assert(k=='CIV6_PLUS_BOOT'); ", ""
        )
        + "\n"
        + setup
    )
    lua.execute(TERMINAL_LUA)
    lines = [str(value) for value in lua.globals().out.values()]
    assert terminal_outcome(lines, BOOT, 0) is None
