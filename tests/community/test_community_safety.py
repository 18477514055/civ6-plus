"""Exercise the normal MCP path offline. All process, GUI and socket I/O is fake."""

import asyncio
import sys
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from civ_mcp import end_turn, game_launcher, game_lifecycle, server, tuner_client
from civ_mcp import lua as lq
from civ_mcp.connection import GameConnection
from civ_mcp.game_state import GameState

_launch_sync = game_launcher._launch_game_sync


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    for key in ("AUTO_DECISIONS", "AUTO_DISMISS_POPUPS", "SAVE_FILE", "WEB_HOST",
                "AGENT_MODEL", "TELEMETRY_BUCKET", "ALERT_WEBHOOK"):
        monkeypatch.delenv("CIV_MCP_" + key, raising=False)
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    monkeypatch.setattr(game_launcher, "SAVE_DIR", str(tmp_path / "auto"))
    monkeypatch.setattr(tuner_client, "connect", AsyncMock(side_effect=AssertionError("offline")))
    monkeypatch.setattr(server.heartbeat, "write", Mock())
    monkeypatch.setattr(server.heartbeat, "init", Mock())
    monkeypatch.setattr(server.heartbeat, "bind_eval", Mock())
    for name in ("kill_game", "launch_game", "dismiss_crash_dialogs", "load_save_from_menu"):
        monkeypatch.setattr(game_launcher, name, AsyncMock(side_effect=AssertionError(name)))
    for name in ("_kill_game_sync", "_launch_game_sync", "_require_gui_deps"):
        monkeypatch.setattr(game_launcher, name, Mock(side_effect=AssertionError(name)))


def context(gs):
    logger = NS(_turn=4, log_error=AsyncMock(), log_tool_call=AsyncMock(),
                session_id="offline", set_turn=Mock())
    app = NS(game=gs, logger=logger, spatial=NS(record=AsyncMock(), set_turn=Mock()),
             watchdog=NS(arm=Mock()))
    return NS(request_context=NS(lifespan_context=app))


def test_queries_never_escalate_to_restart(monkeypatch):
    restart = AsyncMock()
    monkeypatch.setattr(game_launcher, "restart_and_load", restart)
    query = AsyncMock(side_effect=ConnectionError("no game"))
    ctx = context(NS())
    for _ in range(12):
        assert asyncio.run(server._logged(ctx, "get_cities", {}, query)) == "no game"
    restart.assert_not_called()


@pytest.mark.parametrize("method", ["execute_write", "execute_read", "execute_in_state"])
@pytest.mark.parametrize("legacy", [False, True])
def test_transport_loss_is_single_dispatch(method, legacy, monkeypatch):
    conn = GameConnection(replay_on_disconnect=legacy)
    conn.gamecore_index, conn.ingame_index = 7, 9
    conn.ensure_connected = AsyncMock()
    conn.reconnect = AsyncMock()
    writer = NS(close=Mock(), wait_closed=AsyncMock(), is_closing=lambda: False)
    conn._reader, conn._writer = object(), writer
    send = AsyncMock()
    monkeypatch.setattr(tuner_client, "drain_messages", AsyncMock())
    monkeypatch.setattr(tuner_client, "send_message", send)
    monkeypatch.setattr(tuner_client, "recv_message_timeout", AsyncMock(
        side_effect=asyncio.IncompleteReadError(b"partial", 8)))
    args = (9, "action()") if method == "execute_in_state" else ("action()",)
    with pytest.raises(ConnectionError, match="OUTCOME_UNKNOWN"):
        asyncio.run(getattr(conn, method)(*args))
    send.assert_awaited_once()
    conn.reconnect.assert_not_awaited()
    writer.close.assert_called_once()
    assert not conn.is_connected and not conn.lua_states


@pytest.mark.parametrize("name", [None, "", "../other", "bad/path", "absent", "empty", "twice"])
def test_bad_target_never_touches_game(name, tmp_path):
    (tmp_path / "empty.Civ6Save").touch()
    (tmp_path / "auto").mkdir()
    for folder in (tmp_path, tmp_path / "auto"):
        (folder / "twice.Civ6Save").write_bytes(b"x")
    result = asyncio.run(game_launcher.restart_and_load(name))
    assert result.startswith("FAILED: restart preflight")
    game_launcher._require_gui_deps.assert_not_called()
    game_launcher.kill_game.assert_not_awaited()
    game_launcher.dismiss_crash_dialogs.assert_not_awaited()


def test_missing_ocr_returns_before_kill_or_reconnect(tmp_path):
    (tmp_path / "named.Civ6Save").write_bytes(b"x")
    game_launcher._require_gui_deps.side_effect = RuntimeError("missing OCR")
    gs = GameState(NS(reconnect=AsyncMock()))
    result = asyncio.run(server.restart_and_load(context(gs), "named"))
    assert "missing OCR" in result and "untouched" in result
    game_launcher.kill_game.assert_not_awaited()
    game_launcher.dismiss_crash_dialogs.assert_not_awaited()
    gs.conn.reconnect.assert_not_awaited()


def test_wrong_identity_never_restarts_twice(monkeypatch):
    restart = AsyncMock(return_value="Load requested")
    monkeypatch.setattr(game_launcher, "restart_and_load", restart)
    gs = GameState(NS(reconnect=AsyncMock(), gamecore_index=7, ingame_index=9))
    gs._game_identity = ("a", 42)
    gs.get_game_identity = AsyncMock(return_value=("b", 31))
    result = asyncio.run(server.restart_and_load(context(gs), "named"))
    assert result.startswith("FAILED: Wrong game")
    restart.assert_awaited_once_with("named")


def test_launch_timeout_leaves_existing_process_untouched(monkeypatch):
    for name, value in (("_dismiss_crash_dialogs_sync", None), ("is_game_running", True),
                        ("_is_tuner_port_open", False), ("_wait_for_tuner_port", False)):
        monkeypatch.setattr(game_launcher, name, Mock(return_value=value))
    assert _launch_sync().startswith("FAILED:")
    game_launcher._kill_game_sync.assert_not_called()


def test_explicit_restart_preflights_before_process_control(monkeypatch, tmp_path):
    (tmp_path / "named.Civ6Save").write_bytes(b"x")
    events = []
    game_launcher._require_gui_deps.side_effect = lambda: events.append("ocr")
    monkeypatch.setattr(game_launcher, "_find_steam_exe_win32", lambda: "steam.exe")
    for name in ("dismiss_crash_dialogs", "kill_game", "launch_game", "load_save_from_menu"):
        getattr(game_launcher, name).side_effect = lambda *args, key=name: events.append(key) or "OK"
    result = asyncio.run(game_launcher.restart_and_load("named"))
    assert result == "Kill: OK | Launch: OK | Load: OK"
    assert events == ["ocr", "dismiss_crash_dialogs", "kill_game", "launch_game",
                      "dismiss_crash_dialogs", "load_save_from_menu"]
    game_launcher.load_save_from_menu.assert_awaited_once_with("named")


def test_manual_lua_load_works_without_ocr_and_never_retries_unknown(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(game_lifecycle, "_wait_for_loaded_game", AsyncMock(return_value=True))
    restart = AsyncMock()
    monkeypatch.setattr(game_launcher, "restart_and_load", restart)
    conn = NS(gamecore_index=7, execute_write=AsyncMock(side_effect=[["QUERY_SENT"], ["RESULT|FOUND"]]))
    assert "GameCore/InGame detected" in asyncio.run(game_lifecycle.load_game_save(conn, "named"))
    conn.execute_write = AsyncMock(side_effect=ConnectionError("lost"))
    assert asyncio.run(game_lifecycle.load_game_save(conn, "named")).startswith("OUTCOME_UNKNOWN")
    conn.execute_write.assert_awaited_once()
    restart.assert_not_called()
    game_launcher._require_gui_deps.assert_not_called()
    game_launcher.load_save_from_menu.assert_not_called()


@pytest.mark.parametrize("dashboard_on", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
def test_lifespan_loopback_and_popup_opt_in(monkeypatch, enabled, dashboard_on):
    if dashboard_on:
        monkeypatch.setenv('CIV6PLUS_DASHBOARD','1')
    else:
        monkeypatch.delenv('CIV6PLUS_DASHBOARD', raising=False)
    monkeypatch.delenv('CIV6PLUS_CAMERA', raising=False)
    if enabled:
        monkeypatch.setenv("CIV_MCP_AUTO_DISMISS_POPUPS", "1")
        monkeypatch.setenv("CIV_MCP_WEB_HOST", "::1")
    monkeypatch.setattr(server, "native_session_active", lambda: False)
    monkeypatch.setattr(server, "TelemetryEmitter", Mock(return_value=Mock(close=AsyncMock())))
    for name in ("LocalSink", "GameLogger", "MapCapture", "SpatialTracker", "create_app"):
        monkeypatch.setattr(server, name, Mock())
    for name in ("CameraController", "PopupWatcher", "GameOverWatchdog"):
        monkeypatch.setattr(server, name, Mock(return_value=Mock(stop=AsyncMock())))
    config = Mock()
    monkeypatch.setattr(server.uvicorn, "Config", config)
    monkeypatch.setattr(server.uvicorn, "Server", Mock(return_value=NS(serve=AsyncMock())))

    async def run():
        async with server.lifespan(None) as app:
            assert app.popup_watcher.start.called is enabled
            app.camera.start.assert_not_called()
            if not dashboard_on:
                config.assert_not_called()
                return
            assert config.call_args.kwargs["host"] == ("::1" if enabled else "127.0.0.1")
    asyncio.run(run())


def test_auto_boot_does_not_move_existing_saves(tmp_path):
    existing = tmp_path / "0_MCP_0004.Civ6Save"
    existing.write_bytes(b"existing")
    game_launcher._launch_game_sync.side_effect = None
    game_launcher._launch_game_sync.return_value = "FAILED: simulated"
    asyncio.run(server._auto_boot(NS(), "example"))
    assert existing.read_bytes() == b"existing"
    assert not (tmp_path / "_abandoned_mcp").exists()


def test_late_start_never_reloads_or_clicks_after_lua_load(monkeypatch):
    game_launcher._launch_game_sync.side_effect = None
    game_launcher._launch_game_sync.return_value = "already running"
    load = AsyncMock(return_value="Loading save: named. GameCore/InGame detected.")
    monkeypatch.setattr(game_lifecycle, "load_game_save", load)
    monkeypatch.setattr(game_launcher, "_click_text", Mock(side_effect=AssertionError("no OCR")))
    monkeypatch.setattr(game_launcher, "_click_continue_positional", Mock(side_effect=AssertionError("no click")))
    conn = NS(connect=AsyncMock(), gamecore_index=1, ingame_index=2,
              execute_read=AsyncMock(return_value=["VERIFY|123"]))
    asyncio.run(server._auto_boot(conn, "named"))
    load.assert_awaited_once_with(conn, "named")
    game_launcher.kill_game.assert_not_called()
    server.heartbeat.write.assert_called_with("playing", turn=123)


def fake_turn():
    conn = NS(execute_write=AsyncMock(return_value=["NONE"]), execute_read=AsyncMock(return_value=["4"]))
    gs = GameState(conn)
    gs.check_game_over = AsyncMock(return_value=None)
    gs.get_game_overview = AsyncMock(return_value=NS(turn=4, player_id=0))
    gs.get_game_identity = AsyncMock(return_value=(None, None))
    gs.get_diplomacy_sessions = AsyncMock(return_value=[])
    gs.get_pending_deals = AsyncMock(return_value=[])
    gs.get_world_congress = AsyncMock(return_value=NS(turns_until_next=25, is_in_session=False))
    gs.resolve_city_capture = AsyncMock(return_value="OK")
    gs.submit_congress = AsyncMock(return_value="OK")
    gs.dismiss_popup = AsyncMock(return_value="Dismissed")
    gs._take_snapshot = AsyncMock(return_value=None)
    return gs


@pytest.mark.parametrize("blocker", ["CONSIDER_RAZE_CITY", "CONSIDER_DISLOYAL_CITY",
                                      "WORLD_CONGRESS_LOOK", "WORLD_CONGRESS_SPECIAL_SESSION",
                                      "SPY_CHOOSE_ESCAPE_ROUTE"])
def test_decision_blockers_stop_before_mutation(blocker):
    gs = fake_turn()
    gs.conn.execute_write.return_value = [f"BLOCKING|ENDTURN_BLOCKING_{blocker}|review"]
    result = asyncio.run(gs.end_turn())
    assert blocker in result and result.startswith("Cannot end turn")
    gs.dismiss_popup.assert_not_called()
    gs.resolve_city_capture.assert_not_called()
    gs.conn.execute_write.assert_awaited_once_with(lq.build_end_turn_blocking_query())


def test_turn_advance_no_mcp_saves_or_cleanup(monkeypatch):
    gs = fake_turn()
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(end_turn, "_get_turn_number", AsyncMock(side_effect=[4, 4, 5]))
    monkeypatch.setattr(end_turn, "_check_victory_proximity", AsyncMock(return_value=[]))
    monkeypatch.setattr(end_turn, "_check_empire_warnings", AsyncMock(return_value=([], None)))
    save, cleanup = AsyncMock(), Mock()
    for mod in (game_lifecycle, end_turn):
        monkeypatch.setattr(mod, "save_game", save, raising=False)
        monkeypatch.setattr(mod, "cleanup_old_autosaves", cleanup, raising=False)
    result = asyncio.run(gs.end_turn())
    assert "Turn 4 -> 5" in result
    save.assert_not_called()
    cleanup.assert_not_called()
    gs.dismiss_popup.assert_not_called()


def test_unknown_end_turn_receipt_never_resends_when_rechecking(monkeypatch):
    gs = fake_turn()
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(end_turn, "_get_turn_number", AsyncMock(side_effect=[4, 4, 4, 4, 5]))
    monkeypatch.setattr(end_turn, "_check_victory_proximity", AsyncMock(return_value=[]))
    monkeypatch.setattr(end_turn, "_check_empire_warnings", AsyncMock(return_value=([], None)))
    def execute(lua):
        if "ACTION_ENDTURN" in lua:
            raise ConnectionError("OUTCOME_UNKNOWN: lost reply")
        return ["NONE"]
    gs.conn.execute_write.side_effect = execute
    with pytest.raises(ConnectionError, match="OUTCOME_UNKNOWN"):
        asyncio.run(gs.end_turn())
    assert gs._pending_end_turn
    assert "Turn 4 -> 5" in asyncio.run(gs.end_turn())
    assert sum("ACTION_ENDTURN" in call.args[0] for call in gs.conn.execute_write.await_args_list) == 1


def test_hang_never_uses_existing_save_or_replays(monkeypatch, tmp_path):
    (tmp_path / "0_MCP_0004.Civ6Save").write_bytes(b"x")
    restart = AsyncMock()
    monkeypatch.setattr(game_launcher, "restart_and_load", restart)
    gs = fake_turn()
    gs.end_turn = AsyncMock(return_value="HANG:4:0_MCP_0004|stalled")
    result = asyncio.run(server.end_turn(context(gs), "a", "b", "c", "d", "e"))
    assert result.startswith("HANG:4:")
    gs.end_turn.assert_awaited_once()
    restart.assert_not_called()


@pytest.mark.parametrize("opt_in", ["0", "true", "1"])
def test_repeated_congress_blocker_requires_explicit_policy(monkeypatch, opt_in):
    monkeypatch.setenv("CIV_MCP_AUTO_DECISIONS", opt_in)
    gs = fake_turn()
    gs.end_turn = AsyncMock(return_value="World Congress fires this turn")
    ctx = context(gs)
    for _ in range(5):
        asyncio.run(server.end_turn(ctx, "a", "b", "c", "d", "e"))
    assert gs.submit_congress.await_count == int(opt_in == "1")


def test_cities_query_never_repairs_the_queue():
    assert "RemoveAt" not in lq.build_cities_query()


def test_no_unrequested_congress_ballot(monkeypatch):
    with pytest.raises(ValueError, match="Explicit"):
        lq.build_register_wc_voter([])
    with pytest.raises(ValueError, match="Specify"):
        lq.build_register_wc_voter([{"hash": 7}])
    code = lq.build_register_wc_voter([{"hash": -7, "option": 2, "target": "TYPE_A", "votes": 3}])
    assert "local allowDefaults = false" in code
    assert 't="TYPE_A"' in code
    assert code.index("if not pref then return pauseBallot()") < code.index("WORLD_CONGRESS_RESOLUTION_VOTE")
    monkeypatch.setenv("CIV_MCP_AUTO_DECISIONS", "1")
    assert "local allowDefaults = true" in lq.build_register_wc_voter([])
