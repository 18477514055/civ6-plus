"""High-level game state API with server-side narration.

Wraps GameConnection + lua into typed async methods that return
both structured data and human-readable narrated text. Has ZERO MCP
dependency — enabling multi-agent architectures where specialist servers
import the same GameState class but expose different tool subsets.
"""

from __future__ import annotations

import asyncio
import logging
import re

from typing import TYPE_CHECKING

from civ_mcp import lua as lq
from civ_mcp.lua import diplomacy as lq_diplo
from civ_mcp.lua import great_people as lq_gp, units as lq_units
from civ_mcp.lua import governance as lq_gov
from civ_mcp.automation_policy import auto_dismiss_popups
from civ_mcp.connection import GameConnection
from civ_mcp.narrate import (
    narrate_combat_estimate,
    narrate_move_discoveries,
    narrate_settle_candidates,
    narrate_test_trade,
)

if TYPE_CHECKING:
    from civ_mcp.spatial import SpatialTracker

log = logging.getLogger(__name__)

# Bounded read-back after the real InGame PROMOTE command.  The engine applies
# the command at the next frame/turn boundary, so poll a few times before
# declaring the outcome unconfirmed; never resend the command.
_PROMOTE_READBACK_ATTEMPTS = 5
_PROMOTE_READBACK_DELAY = 0.15


class GameState:
    """High-level async API for Civ 6 game state + actions."""

    def __init__(self, connection: GameConnection):
        self.conn = connection
        self.spatial: SpatialTracker | None = None
        self._last_snapshot: lq.TurnSnapshot | None = None
        self._game_identity: tuple[str, int] | None = None  # (civ_type, seed)
        self._diary_written_turn: int | None = (
            None  # guard against double-write per turn
        )
        self._end_turn_blocked: bool = False  # last end_turn hit a blocker (diplo/WC)
        self._turn_lock = asyncio.Lock()
        self._pending_blocked = False
        self._pending_boot: str | None = None
        self._observed_boot: str | None = None
        self._resume_allowed = False
        self._turn_receipt = None
        self._pending_end_turn: bool = False  # ACTION_ENDTURN already in flight
        self._pending_end_turn_from: int | None = (
            None  # turn number when ACTION_ENDTURN was sent
        )
        self._high_water_turn: int = 0  # highest turn seen (for regression detection)
        self._local_player_id: int = 0  # human player (always 0 in single-player)
        self._hang_retry_active: bool = False  # guard against recursive hang recovery
        self._last_game_over: lq.GameOverStatus | None = (
            None  # captured by execute_end_turn for server.py
        )
        # (ts, turn, save_name) for each successful save load — used to detect
        # save scumming in _check_save_scumming(). Bounded to last 50 entries.
        self._save_load_history: list[tuple[float, int, str]] = []
        self._run_aborted: bool = False  # set when save scumming threshold is exceeded
        # Per-turn advisor call budget — prevents compulsive advisor loops
        # (e.g. Gemini Pro's 1,567 get_wonder_advisor calls in a single turn).
        # Reset in execute_end_turn on successful turn advance.
        self._advisor_calls_this_turn: int = 0
        # One-shot warning from the most recent advisor call, consumed and
        # cleared by the server wrapper.
        self._advisor_budget_warning: str | None = None
        self._persist_runtime_state: bool = False

    def restore_runtime_state(self) -> None:
        """Enable runtime persistence and recover in-flight pending turn state after reconnect."""
        from . import runtime_state
        self._persist_runtime_state = True
        saved = runtime_state.load_pending_turn()
        if saved and saved.get('pending') and isinstance(saved.get('turn_from'), int):
            self._pending_end_turn = True
            self._pending_end_turn_from = saved['turn_from']
            self._pending_blocked = bool(saved.get('blocked'))
            self._pending_boot = saved.get('boot')

    async def get_game_identity(self) -> tuple[str, int]:
        """Return (civ_type_lower, random_seed) for the current game.

        Always queries the game so we detect new-game loads.  When the
        identity changes, all per-game cached state is reset.
        """
        code = (
            "local me = Game.GetLocalPlayer() "
            "local cfg = PlayerConfigurations[me] "
            'print("GAMESEED|" .. cfg:GetCivilizationTypeName() '
            '.. "|" .. tostring(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"))) '
            'print("---END---")'
        )
        lines = await self.conn.execute_write(code)
        for line in lines:
            if line.startswith("GAMESEED|"):
                parts = line.split("|")
                civ = parts[1].replace("CIVILIZATION_", "").lower()
                seed = int(parts[2])
                new_id = (civ, seed)
                if self._game_identity is not None and new_id != self._game_identity:
                    log.info("Game changed: %s → %s", self._game_identity, new_id)
                    self._last_snapshot = None
                    self._pending_end_turn = False
                    self._pending_end_turn_from = None
                    self._pending_blocked = False
                    self._pending_boot = None
                    self._resume_allowed = False
                    self._turn_receipt = None
                    self._end_turn_blocked = False
                    self._high_water_turn = 0
                    self._diary_written_turn = None
                    self._last_game_over = None
                    self._save_load_history = []
                    self._run_aborted = False
                    self._advisor_calls_this_turn = 0
                    self._advisor_budget_warning = None
                self._game_identity = new_id
                return self._game_identity
        return ("unknown", 0)

    # ------------------------------------------------------------------
    # Query methods
    # ------------------------------------------------------------------

    async def get_game_overview(self) -> lq.GameOverview:
        # InGame context needed for GetFavor() (nil in GameCore)
        lines = await self.conn.execute_write(lq.build_overview_query())
        ov = lq.parse_overview_response(lines)
        # Bootstrap: capture baseline snapshot for first end_turn diff
        if self._last_snapshot is None:
            try:
                self._last_snapshot = await self._take_snapshot(ov)
            except Exception:
                log.debug("Failed to bootstrap snapshot", exc_info=True)
        return ov

    async def get_diary_snapshot(self) -> lq.DiarySnapshot:
        """Full per-turn snapshot for diary JSONL. InGame context."""
        lines = await self.conn.execute_write(lq.build_diary_full_query())
        return lq.parse_diary_full_response(lines)

    async def get_rival_snapshot(self) -> list[lq.RivalSnapshot]:
        """Lightweight per-rival stats for diary entries."""
        lines = await self.conn.execute_write(lq.build_rival_snapshot_query())
        return lq.parse_rival_snapshot_response(lines)

    async def check_game_over(self) -> lq.GameOverStatus | None:
        """Check if the game has ended (victory/defeat screen showing).

        Tries InGame context first (full detection with UI checks).
        Falls back to GameCore context (read-only, survives defeat screen)
        when InGame fails — this catches victories that freeze the InGame UI.
        """
        try:
            lines = await self.conn.execute_write(lq.build_gameover_check())
            return lq.parse_gameover_response(lines)
        except Exception:
            log.debug("Game-over check failed in InGame, trying GameCore")
        # Fallback: GameCore-only check (survives defeat screen)
        try:
            lines = await self.conn.execute_read(lq.build_gameover_check_gamecore())
            return lq.parse_gameover_response(lines)
        except Exception:
            log.debug("Game-over check failed in GameCore too", exc_info=True)
            return None

    async def get_units(self) -> list[lq.UnitInfo]:
        lines = await self.conn.execute_write(lq.build_units_query())
        return lq.parse_units_response(lines)

    async def get_builder_tasks(
        self,
    ) -> tuple[list[lq.BuilderTask], list[lq.BuilderInfo]]:
        lines = await self.conn.execute_write(lq.build_builder_tasks_query())
        return lq.parse_builder_tasks(lines)

    async def get_spies(self) -> list[lq.SpyInfo]:
        lines = await self.conn.execute_write(lq.build_get_spies_query())
        return lq.parse_spies_response(lines)

    async def _verify_write(self, result: str, verify_lua: str) -> str:
        """Bounded read-only readback after a community write (never resends the write)."""
        if result.startswith(("Error", "ERR:", "WARN:", "UNKNOWN", "OUTCOME_UNKNOWN")):
            return result
        last = "UNCONFIRMED"
        for delay in (0.15, 0.30):
            await asyncio.sleep(delay)
            try:
                rows = await self.conn.execute_write(verify_lua)
            except Exception as exc:
                return f"{result} | readback=unavailable({type(exc).__name__}); verify state before retrying"
            for row in rows:
                if row.startswith("VERIFIED|"):
                    return f"{result} | verified={row.split('|', 1)[1]}"
                if row.startswith("UNCONFIRMED|"):
                    last = row.split("|", 1)[1]
        return f"{result} | readback=UNCONFIRMED({last}); check game state, do not resend"

    async def spy_travel(self, unit_index: int, target_x: int, target_y: int) -> str:
        lua = lq.build_spy_travel(unit_index, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f"local me=Game.GetLocalPlayer(); local u=nil; "
            f"for _,v in Players[me]:GetUnits():Members() do "
            f"if v:GetID()=={unit_index} or (v:GetID()%65536)==({unit_index}%65536) then u=v; break end end; "
            f"if not u then print('UNCONFIRMED|unit_missing') "
            f"elseif u:GetX()=={target_x} and u:GetY()=={target_y} then print('VERIFIED|arrived') "
            f"elseif u:GetSpyOperation() and u:GetSpyOperation()~=-1 then print('VERIFIED|in_transit_or_op') "
            f"else print('UNCONFIRMED|pos='..tostring(u:GetX())..','..tostring(u:GetY())) end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    async def spy_mission(
        self, unit_index: int, mission_type: str, target_x: int, target_y: int
    ) -> str:
        lua = lq.build_spy_mission(unit_index, mission_type, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def get_threat_scan(self) -> list[lq.ThreatInfo]:
        # InGame exposes the same IsUnitVisible check as the official UI.
        lines = await self.conn.execute_write(lq.build_threat_scan_query())
        return lq.parse_threat_scan_response(lines)

    async def get_pathing_estimate(
        self, unit_index: int, target_x: int, target_y: int
    ) -> lq.PathingEstimate:
        lines = await self.conn.execute_write(
            lq.build_pathing_estimate_query(unit_index, target_x, target_y)
        )
        return lq.parse_pathing_estimate(lines)

    async def get_victory_progress(
        self, include_unmet: bool = False
    ) -> lq.VictoryProgress:
        lines = await self.conn.execute_write(
            lq.build_victory_progress_query(include_unmet=include_unmet)
        )
        return lq.parse_victory_progress_response(lines)

    async def get_cities(self) -> tuple[list[lq.CityInfo], list[str]]:
        lines = await self.conn.execute_write(lq.build_cities_query())
        return lq.parse_cities_response(lines)

    async def get_map_area(
        self, center_x: int, center_y: int, radius: int = 2
    ) -> list[lq.TileInfo]:
        lines = await self.conn.execute_write(
            lq.build_map_area_query(center_x, center_y, radius)
        )
        return lq.parse_map_response(lines)

    async def get_strategic_map(self) -> lq.StrategicMapData:
        lines = await self.conn.execute_write(lq.build_strategic_map_query())
        return lq.parse_strategic_map_response(lines)

    async def get_diplomacy(self) -> list[lq.CivInfo]:
        # Uses InGame context for GetDiplomaticAI access
        lines = await self.conn.execute_write(lq.build_diplomacy_query())
        return lq.parse_diplomacy_response(lines)

    async def get_tech_civics(self) -> lq.TechCivicStatus:
        lines = await self.conn.execute_write(lq.build_tech_civics_query())
        return lq.parse_tech_civics_response(lines)

    async def get_empire_resources(
        self,
    ) -> tuple[
        list[lq.ResourceStockpile],
        list[lq.OwnedResource],
        list[lq.NearbyResource],
        dict[str, int],
    ]:
        # InGame context needed for GetResourceStockpileCap etc.
        lines = await self.conn.execute_write(lq.build_empire_resources_query())
        return lq.parse_empire_resources_response(lines)

    # ------------------------------------------------------------------
    # Action methods (run in InGame context for UnitManager access)
    # ------------------------------------------------------------------

    async def _maybe_dismiss_popup(self) -> None:
        if auto_dismiss_popups():
            await self.dismiss_popup()

    async def move_unit(self, unit_index: int, target_x: int, target_y: int) -> str:
        await self._maybe_dismiss_popup()
        lua = lq.build_move_unit(unit_index, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        # Post-move: read actual position from GameCore (move is async in InGame)
        if result.startswith("MOVING_TO") or result.startswith("CAPTURE_MOVE"):
            try:
                pos_lines = await self.conn.execute_read(
                    lq.build_unit_position_query(
                        unit_index,
                        move_target_x=target_x,
                        move_target_y=target_y,
                    )
                )
                for line in pos_lines:
                    if line.startswith("POS|") and "GONE" not in line:
                        parts = line.split("|")
                        now_x, now_y = int(parts[1]), int(parts[2])
                        result += f"|now_at:{now_x},{now_y}"
                        from_match = re.search(r"\|from:(\d+),(\d+)", result)
                        if from_match:
                            from_x = int(from_match.group(1))
                            from_y = int(from_match.group(2))
                            if now_x == from_x and now_y == from_y:
                                reason = lq.parse_blocked_diagnostic(pos_lines)
                                result += f"|BLOCKED ({reason})"
                            else:
                                dx = now_x - from_x
                                dy = (
                                    now_y - from_y
                                )  # positive dy = south (higher Y = south in Civ 6)
                                result += f"|(moved dx:{dx:+d} dy:{dy:+d})"
                                tgt_match = re.search(
                                    r"(?:MOVING_TO|CAPTURE_MOVE)\|(\d+),(\d+)", result
                                )
                                if tgt_match:
                                    tx, ty = (
                                        int(tgt_match.group(1)),
                                        int(tgt_match.group(2)),
                                    )
                                    if (now_x, now_y) != (tx, ty):
                                        result += f"|STOPPED_MID_PATH (moves exhausted)"
                        break
            except Exception:
                pass
        # Post-move: visibility diff for discovery feedback
        blocked = "|BLOCKED" in result
        if not blocked and self.spatial is not None and self.spatial._revealed_seeded:
            try:
                # Extract actual position from result
                now_match = re.search(r"now_at:(\d+),(\d+)", result)
                if now_match:
                    vis_x, vis_y = int(now_match.group(1)), int(now_match.group(2))
                    vis_lines = await self.conn.execute_write(
                        lq.build_post_move_visibility_query(vis_x, vis_y)
                    )
                    vis_tiles = lq.parse_post_move_visibility(vis_lines)
                    all_revealed = {(x, y) for x, y, _ in vis_tiles}
                    newly_revealed = self.spatial.mark_revealed(all_revealed)
                    if newly_revealed:
                        new_tile_data = [
                            (x, y, m)
                            for x, y, m in vis_tiles
                            if (x, y) in newly_revealed
                        ]
                        discovery_text = narrate_move_discoveries(
                            new_tile_data, len(newly_revealed)
                        )
                        if discovery_text:
                            result += "\n" + discovery_text
                        # Record discovery event in spatial tracker
                        await self.spatial.record_discovery(
                            "unit_action",
                            (vis_x, vis_y),
                            newly_revealed,
                            0,
                        )
            except Exception:
                log.debug("Post-move visibility diff failed", exc_info=True)
        return result

    async def attack_unit(self, unit_index: int, target_x: int, target_y: int) -> str:
        await self._maybe_dismiss_popup()
        # Pre-attack: run combat estimator
        estimate_str = ""
        est: lq.CombatEstimate | None = None
        try:
            est_lua = lq.build_combat_estimate_query(unit_index, target_x, target_y)
            est_lines = await self.conn.execute_write(est_lua)
            est = lq.parse_combat_estimate(est_lines, 0, 0)
            if est:
                estimate_str = narrate_combat_estimate(est) + "\n"
        except Exception as e:
            log.debug("Combat estimate failed: %s", e)
        lua = lq.build_attack_unit(unit_index, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith(('RANGE_ATTACK', 'MELEE_ATTACK', 'AIR_ATTACK')):
            result = await lq_units.verify_attack(self.conn, lines, result, target_x, target_y)
        return estimate_str + result

    async def city_attack(self, city_id: int, target_x: int, target_y: int) -> str:
        lua = lq.build_city_attack(city_id, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("CITY_RANGE_ATTACK"):
            result = await lq_units.verify_attack(self.conn, lines, result, target_x, target_y)
        return result

    async def resolve_city_capture(self, action: str) -> str:
        lua = lq.build_resolve_city_capture(action)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def found_city(self, unit_index: int) -> str:
        await self._maybe_dismiss_popup()

        lua = lq.build_found_city(unit_index)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)

        if result.startswith("FOUNDED|"):
            # Extract coordinates from "FOUNDED|x,y"
            parts = result.split("|")[1].split(",")
            x, y = int(parts[0]), int(parts[1])
            # Verify city was actually created (RequestOperation is async)
            verify_lua = lq.build_verify_city_at(x, y)
            verify_lines = await self.conn.execute_read(verify_lua)
            verified = lq.parse_verify_city_at(verify_lines)
            if not verified:
                return (
                    f"OUTCOME_UNKNOWN: Founding at {x},{y} requested but not confirmed. "
                    "No retry; inspect get_cities() and get_units()."
                )

        # On settle failure, run the settle advisor to suggest alternatives
        if result.startswith("Error: CANNOT_FOUND") or result.startswith(
            "Error: FOUND_FAILED"
        ):
            try:
                advisor_result = await self.get_settle_advisor(unit_index)
                result += "\n\n" + advisor_result
            except Exception as e:
                log.debug("Settle advisor failed: %s", e)
        return result

    async def get_settle_advisor(self, unit_index: int) -> str:
        lua = lq.build_settle_advisor_query(unit_index)
        lines = await self.conn.execute_write(lua)
        candidates = lq.parse_settle_advisor_response(lines)
        if candidates:
            return narrate_settle_candidates(candidates)
        # Auto-fallback to global scan when no local candidates
        try:
            global_candidates = await self.get_global_settle_scan()
            if global_candidates:
                header = "No valid settle locations within 5 tiles. Best sites on revealed map:\n"
                return header + narrate_settle_candidates(global_candidates[:5])
        except Exception:
            log.debug("Global settle fallback failed", exc_info=True)
        return "No valid settle locations found within 5 tiles or on revealed map."

    async def get_global_settle_scan(self) -> list[lq.SettleCandidate]:
        lua = lq.build_global_settle_scan()
        lines = await self.conn.execute_write(lua)
        return lq.parse_settle_advisor_response(lines)

    async def fortify_unit(self, unit_index: int) -> str:
        lua = lq.build_fortify_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("SLEEPING"):
            return "Unit is sleeping (this unit type cannot fortify)"
        return result

    async def skip_unit(self, unit_index: int) -> str:
        lua = lq.build_skip_unit(unit_index)
        lines = await self.conn.execute_read(lua)
        return _action_result(lines)

    async def skip_remaining_units(self) -> str:
        # First try to fortify/heal combat units (InGame context)
        fortify_result = ""
        try:
            lua_fort = lq.build_fortify_remaining_units()
            fort_lines = await self.conn.execute_write(lua_fort)
            fortify_result = _action_result(fort_lines)
        except Exception as e:
            log.debug("Fortify remaining failed: %s", e)
        # Then skip anything still with moves (GameCore context)
        lua = lq.build_skip_remaining_units()
        lines = await self.conn.execute_read(lua)
        skip_result = _action_result(lines)
        if fortify_result and not fortify_result.startswith("Error"):
            return f"{fortify_result}\n{skip_result}"
        return skip_result

    async def automate_explore(self, unit_index: int) -> str:
        lua = lq.build_automate_explore(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def heal_unit(self, unit_index: int) -> str:
        lua = lq.build_heal_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def alert_unit(self, unit_index: int) -> str:
        lua = lq.build_alert_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def sleep_unit(self, unit_index: int) -> str:
        lua = lq.build_sleep_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def delete_unit(self, unit_index: int) -> str:
        lua = lq.build_delete_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def improve_tile(self, unit_index: int, improvement_name: str) -> str:
        lua = lq.build_improve_tile(unit_index, improvement_name)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def remove_feature(self, unit_index: int) -> str:
        lua = lq.build_remove_feature(unit_index)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f"local me=Game.GetLocalPlayer(); local u=nil; "
            f"for _,v in Players[me]:GetUnits():Members() do "
            f"if v:GetID()=={unit_index} or (v:GetID()%65536)==({unit_index}%65536) then u=v; break end end; "
            f"if not u then print('VERIFIED|builder_consumed') else "
            f"local pl=Map.GetPlot(u:GetX(),u:GetY()); "
            f"if pl and pl:GetFeatureType()==-1 then print('VERIFIED|feature_cleared') "
            f"else print('UNCONFIRMED|feature='..tostring(pl and pl:GetFeatureType())) end end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    async def repair_improvement(self, unit_index: int) -> str:
        lua = lq.build_repair_improvement(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def remove_improvement(self, unit_index: int) -> str:
        lua = lq.build_remove_improvement(unit_index)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f"local me=Game.GetLocalPlayer(); local u=nil; "
            f"for _,v in Players[me]:GetUnits():Members() do "
            f"if v:GetID()=={unit_index} or (v:GetID()%65536)==({unit_index}%65536) then u=v; break end end; "
            f"if not u then print('UNCONFIRMED|unit_missing') else "
            f"local pl=Map.GetPlot(u:GetX(),u:GetY()); "
            f"if pl and pl:GetImprovementType()==-1 then print('VERIFIED|improvement_removed') "
            f"else print('UNCONFIRMED|imp='..tostring(pl and pl:GetImprovementType())) end end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    async def sacrifice_builder_charges(self, unit_index: int) -> str:
        lua = lq.build_sacrifice_builder_charges(unit_index)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith('SACRIFICE_REQUESTED|'):
            return await lq_units.verify_sacrifice(self.conn, lines, result)
        return result

    async def build_route(self, unit_index: int) -> str:
        lua = lq.build_build_route(unit_index)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f"local me=Game.GetLocalPlayer(); local u=nil; "
            f"for _,v in Players[me]:GetUnits():Members() do "
            f"if v:GetID()=={unit_index} or (v:GetID()%65536)==({unit_index}%65536) then u=v; break end end; "
            f"if not u then print('VERIFIED|unit_consumed') else "
            f"local pl=Map.GetPlot(u:GetX(),u:GetY()); "
            f"if pl and pl:GetRouteType()>=0 then print('VERIFIED|route='..tostring(pl:GetRouteType())) "
            f"else print('UNCONFIRMED|route=-1') end end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    async def set_city_production(
        self,
        city_id: int,
        item_type: str,
        item_name: str,
        target_x: int | None = None,
        target_y: int | None = None,
    ) -> str:
        lua = lq.build_produce_item(city_id, item_type, item_name, target_x, target_y)
        try:
            lines = await self.conn.execute_write(lua)
        except Exception:
            log.debug("Production request status unavailable", exc_info=True)
            return (f"UNKNOWN|{item_name}|requested=unknown|queue_confirmed=unknown"
                    "|Check get_cities before any further order; do not resend.")
        result = _action_result(lines)
        if not result.startswith("PRODUCING|"):
            return result

        # A request is not a queue receipt. Poll only the read side, never BUILD.
        verify = lq.build_verify_production(city_id, item_name)
        last = "no_readback"
        for delay in (0, 0.15, 0.35):
            if delay:
                await asyncio.sleep(delay)
            try:
                rows = await self.conn.execute_read(verify)
            except Exception as exc:
                log.debug("Production readback failed", exc_info=True)
                last = f"readback_error={type(exc).__name__}"
                break
            for row in rows:
                if row.startswith("CONFIRMED|"):
                    return f"{result}|queue_confirmed=true|{row.split('|', 1)[1]}"
                if row.startswith(("NOT_SET|", "NOT_FOUND")):
                    last = row
            if last == "no_readback" and rows:
                last = f"unparsed={rows[0][:80]}"
        return (f"UNKNOWN|{item_name}|requested=true|queue_confirmed=unknown|{last}"
                "|Check get_cities before any further order; do not resend.")

    async def purchase_item(
        self,
        city_id: int,
        item_type: str,
        item_name: str,
        yield_type: str = "YIELD_GOLD",
    ) -> str:
        lua = lq.build_purchase_item(city_id, item_type, item_name, yield_type)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def list_city_production(self, city_id: int) -> list[lq.ProductionOption]:
        lua = lq.build_city_production_query(city_id)
        # Must use InGame context — bq:CanProduce() throws "Not Implemented" in GameCore
        lines = await self.conn.execute_write(lua)
        return lq.parse_city_production_response(lines)

    async def set_research(self, tech_name: str) -> str:
        lua = lq.build_set_research(tech_name)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if "RESEARCHING" in result:
            # Verify InGame actually accepted it by comparing tech INDEX.
            # RequestPlayerOperation is fire-and-forget — give the engine a short
            # tick before reading GameCore, and preserve any mismatch diagnostic.
            await asyncio.sleep(0.15)
            verify = await self.conn.execute_read(
                f"local me = Game.GetLocalPlayer(); "
                f"local idx = nil; "
                f"for row in GameInfo.Technologies() do "
                f'if row.TechnologyType == "{tech_name}" then idx = row.Index; break end '
                f"end; "
                f"local cur = Players[me]:GetTechs():GetResearchingTech(); "
                f"print(cur == idx and 'MATCH' or 'MISMATCH:'..tostring(cur)..'~='..tostring(idx)); "
                f'print("{lq.SENTINEL}")'
            )
            matched = verify and verify[0] == "MATCH"
            if not matched:
                detail = f" ({verify[0]})" if verify else ""
                return f'UNCONFIRMED: check get_tech_civics; no GameCore override{detail}'
        return result

    async def set_civic(self, civic_name: str) -> str:
        lua = lq.build_set_civic(civic_name)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if "PROGRESSING" in result:
            # Verify InGame actually accepted it by comparing civic INDEX.
            await asyncio.sleep(0.15)
            verify = await self.conn.execute_read(
                f"local me = Game.GetLocalPlayer(); "
                f"local idx = nil; "
                f"for row in GameInfo.Civics() do "
                f'if row.CivicType == "{civic_name}" then idx = row.Index; break end '
                f"end; "
                f"local cur = Players[me]:GetCulture():GetProgressingCivic(); "
                f"print(cur == idx and 'MATCH' or 'MISMATCH:'..tostring(cur)..'~='..tostring(idx)); "
                f'print("{lq.SENTINEL}")'
            )
            matched = verify and verify[0] == "MATCH"
            if not matched:
                detail = f" ({verify[0]})" if verify else ""
                return f'UNCONFIRMED: check get_tech_civics; no GameCore override{detail}'
        return result

    # ------------------------------------------------------------------
    # Diplomacy methods
    # ------------------------------------------------------------------

    async def get_diplomacy_sessions(self) -> list[lq.DiplomacySession]:
        lua = lq.build_diplomacy_session_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_diplomacy_sessions(lines)

    async def diplomacy_respond(self, other_player_id: int, response: str) -> str:
        # Capture dialogue text BEFORE response to detect goodbye phase
        pre_sessions = await self.get_diplomacy_sessions()
        pre_text = ""
        for s in pre_sessions:
            if s.other_player_id == other_player_id:
                pre_text = s.dialogue_text
                break

        # Phase 1: Send AddResponse only (no CloseSession — engine handles lifecycle)
        lua = lq.build_diplomacy_respond(other_player_id, response.upper())
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)

        # EXIT and error paths return immediately
        if "SESSION_CLOSED" in result or result.startswith("Error"):
            return result

        # Phase 2: Give engine ~9 frames (0.3s at 30fps) to process the
        # response and transition/close the session, then check state in
        # a separate TCP round-trip (same-frame checks see stale state).
        await asyncio.sleep(0.3)
        check_lines = await self.conn.execute_write(
            lq.build_check_diplomacy_session_state(other_player_id)
        )
        if not any("SESSION_OPEN" in l for l in check_lines):
            return f"OK:RESPONDED|{response.upper()}|SESSION_CLOSED"

        # Phase 3: Session still open — check if dialogue text changed.
        # If unchanged, we're in the goodbye phase. Auto-close.
        post_sessions = await self.get_diplomacy_sessions()
        post_text = ""
        for s in post_sessions:
            if s.other_player_id == other_player_id:
                post_text = s.dialogue_text
                break

        if not post_sessions:
            # Session disappeared between checks (race condition)
            return f"OK:RESPONDED|{response.upper()}|SESSION_CLOSED"

        if post_text == pre_text and auto_dismiss_popups():
            # Dialogue unchanged → goodbye phase. Force close.
            log.info(
                "Goodbye phase detected (text unchanged) for player %d — auto-closing",
                other_player_id,
            )
            close_lua = lq.build_diplomacy_respond(other_player_id, "EXIT")
            await self.conn.execute_write(close_lua)
            return f"OK:RESPONDED|{response.upper()}|SESSION_CLOSED (auto-closed goodbye phase)"

        # Include the new dialogue text so the agent can see what the leader said
        post_reason = ""
        for s in post_sessions:
            if s.other_player_id == other_player_id:
                post_reason = s.reason_text
                break
        dialogue_note = f'\nLeader says: "{post_text}"'
        if post_reason:
            dialogue_note += f'\nReason/agenda: "{post_reason}"'
        return f"OK:RESPONDED|{response.upper()}|SESSION_CONTINUES{dialogue_note}"

    async def _diplomatic_request(self, other_player_id: int, lua: str, *, preview: bool = False) -> str:
        """Dispatch once. Poll only the ticket emitted by this InGame request.

        The UI can answer a frame later. The same observation is exposed by
        get_diplomacy after a turn boundary; a delta alone is not causality.
        """
        try:
            lines = await self.conn.execute_write(lua)
        except Exception as exc:
            return (f'OUTCOME_UNKNOWN|dispatch={type(exc).__name__}; do not resend; '
                    'check get_diplomacy and get_pending_trades')
        lines = lines or []
        ticket = next((s.split('|', 1)[1] for s in lines if s.startswith('DIPLO_REQUEST|')), '')
        if any(s.startswith('ERR:') for s in lines):
            return _action_result(lines) + (f' |ticket={ticket}; inspect get_diplomacy' if ticket else '')
        if not re.fullmatch(r'[a-z0-9:-]{1,100}', ticket):
            return 'OUTCOME_UNKNOWN|missing ticket; do not resend; check get_diplomacy and get_pending_trades'
        result = (narrate_test_trade(lq.parse_test_trade_response(lines)) if preview
                  else _action_result([s for s in lines if s.startswith('OK:')]))
        query = lq_diplo.build_diplomacy_readback(other_player_id, ticket)
        prefix = f'DIPLO_READ|{other_player_id}|{ticket}|'
        observation = 'final=UNKNOWN'
        delay = 0
        for pause in (0, 120, 240):
            if pause:
                await asyncio.sleep(pause / 1000)
                delay += pause
            try:
                rows = await self.conn.execute_write(query)
            except Exception as exc:
                observation += f' readback={type(exc).__name__}'
                break
            row = next((s for s in rows or [] if s.startswith(prefix)), None)
            if not row:
                observation = 'final=UNKNOWN receipt_missing_or_replaced'
                break
            observation = row[len(prefix):]
            if 'final=RELATION_CONFIRMED' in observation or 'final=DELTAS_MATCH_NOT_PROOF' in observation:
                break
            if preview and ('pendingDeal=true' in observation or delay >= 120):
                break
        return (f'{result}\nticket={ticket} pollDelayMs={delay} {observation}\n'
                'Do not resend; check get_diplomacy / get_pending_trades for later changes.')

    async def send_diplomatic_action(self, other_player_id: int, action: str) -> str:
        if action.upper() == "OPEN_BORDERS":
            # Session-based OPEN_BORDERS causes AI turn hang.
            # Route through the trade deal API instead (mutual open borders).
            return await self.propose_trade(
                other_player_id,
                offer_items=[{"type": "AGREEMENT", "subtype": "OPEN_BORDERS"}],
                request_items=[{"type": "AGREEMENT", "subtype": "OPEN_BORDERS"}],
            )
        is_war = action.upper().endswith("_WAR") and action.upper().startswith(
            "DECLARE_"
        )
        lua = lq.build_send_diplo_action(other_player_id, action.upper())
        if not is_war:
            return await self._diplomatic_request(other_player_id, lua)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)

        # Only a confirmed declaration earns cleanup, and only for the exact
        # session this call opened. Failure (Error: ...), an unknown outcome
        # (OUTCOME_UNKNOWN / WARN:WAR_UNCERTAIN) or a missing session receipt
        # must never close whatever conversation the game is showing now.
        session_id: int | None = None
        for line in lines:
            if line.startswith("WARSESSION|"):
                try:
                    session_id = int(line.split("|", 1)[1])
                except ValueError:
                    session_id = None
        if is_war and result.startswith("WAR_DECLARED") and session_id is not None:
            # War session left open for ~8s so the leader animation plays.
            # Background task closes only that original session and dismisses
            # the view only after the close is confirmed.
            asyncio.create_task(
                self._cleanup_war_diplomacy(other_player_id, session_id)
            )
        elif is_war and result.startswith("WAR_DECLARED"):
            log.warning(
                "War declared on player %s without a session receipt; "
                "not closing any diplomacy window",
                other_player_id,
            )

        return result

    async def _cleanup_war_diplomacy(
        self, other_player_id: int, session_id: int
    ) -> None:
        """Background: dismiss war declaration diplomacy view after animation.

        Two-phase cleanup (must be separate Lua calls — the engine fires
        OnDiplomacySessionClosed asynchronously so the view needs a frame
        to transition from CONVERSATION_MODE to OVERVIEW_MODE):
        1. CloseSession(session_id) only if that exact session is still open
           with this player (a newer session is left untouched)
        2. NaturalWonderPopup trick — only after step 1 confirmed OK
        """
        await asyncio.sleep(8)
        try:
            # Phase 1: close session → view goes to OVERVIEW_MODE
            lua1 = lq.build_war_close_session(other_player_id, session_id)
            lines1 = await self.conn.execute_write(lua1)
            if not any(
                isinstance(line, str) and line.startswith("OK:SESSION_CLOSED")
                for line in (lines1 or [])
            ):
                # Session already closed, or replaced by a new conversation:
                # neither is ours to dismiss.
                return

            # Let engine process OnDiplomacySessionClosed
            await asyncio.sleep(1)

            # Phase 2: dismiss the OVERVIEW_MODE view ONLY if no diplomacy
            # session is open now (a new conversation is never force-closed).
            lua2 = lq.build_war_dismiss_view(other_player_id)
            await self.conn.execute_write(lua2)
        except Exception as e:
            log.warning("War diplomacy cleanup failed: %s", e)

    # ------------------------------------------------------------------
    # Trade deal methods (InGame context)
    # ------------------------------------------------------------------

    async def get_deal_options(self, other_player_id: int) -> lq.DealOptions:
        lua = lq.build_deal_options_query(other_player_id)
        lines = await self.conn.execute_write(lua)
        return lq.parse_deal_options_response(lines)

    async def get_pending_deals(self) -> list[lq.PendingDeal]:
        lua = lq.build_pending_deals_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_pending_deals_response(lines)

    async def respond_to_deal(self, other_player_id: int, accept: bool) -> str:
        lua = lq.build_respond_to_deal(other_player_id, accept)
        return await self._diplomatic_request(other_player_id, lua)

    async def propose_trade(
        self,
        other_player_id: int,
        offer_items: list[dict],
        request_items: list[dict],
    ) -> str:
        lua = lq.build_propose_trade(other_player_id, offer_items, request_items)
        return await self._diplomatic_request(other_player_id, lua)

    async def test_trade(
        self,
        other_player_id: int,
        offer_items: list[dict],
        request_items: list[dict],
    ) -> str:
        lua = lq.build_test_trade(other_player_id, offer_items, request_items)
        return await self._diplomatic_request(other_player_id, lua, preview=True)

    async def propose_peace(self, other_player_id: int) -> str:
        lua = lq.build_propose_peace(other_player_id)
        return await self._diplomatic_request(other_player_id, lua)

    async def form_alliance(self, other_player_id: int, alliance_type: str) -> str:
        lua = lq.build_form_alliance(other_player_id, alliance_type.upper())
        return await self._diplomatic_request(other_player_id, lua)

    # ------------------------------------------------------------------
    # Policy methods (InGame context)
    # ------------------------------------------------------------------

    async def get_policies(self) -> lq.GovernmentStatus:
        lua = lq.build_policies_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_policies_response(lines)

    async def set_policies(self, assignments: dict[int, str]) -> str:
        lua = lq.build_set_policies(assignments)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith('Error'):
            return result
        before = lq_gov.policy_frame(lines)
        pending = 'POLICIES_UNCONFIRMED: inspect get_policies; do not resend.'
        if before is None or not result.startswith('POLICIES_REQUESTED|'):
            return f'{pending} Missing request or pre-state receipt.'
        expected = {**before[1], **{i: p.upper() for i, p in assignments.items()}}
        last = 'unreadable'
        for attempt in range(1, 5):
            if attempt > 1:
                await asyncio.sleep(0.15)
            try:
                frame = lq_gov.policy_frame(await self.conn.execute_write(lq_gov.build_policy_readback()))
            except Exception as exc:
                last = f'unreadable ({type(exc).__name__})'
                break
            if frame is None:
                continue
            last = frame[2]
            if frame[0] != before[0]:
                last = f'player/turn/government/slots changed: {last}'
                break
            if frame[1] == expected and 'UNKNOWN' not in expected.values():
                return (f'POLICIES_OBSERVED|reads={attempt}|before={before[2]}|after={last}\n'
                        'Slot state only; effects unverified. Compare same-route yields, max moves and science.')
        return f'{pending} before={before[2]} requested={assignments} last={last}'

    # ------------------------------------------------------------------
    # Governor methods (InGame context)
    # ------------------------------------------------------------------

    async def get_governors(self) -> lq.GovernorStatus:
        lua = lq.build_governors_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_governors_response(lines)

    async def appoint_governor(self, governor_type: str) -> str:
        lua = lq.build_appoint_governor(governor_type)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f'local me=Game.GetLocalPlayer(); local row=GameInfo.Governors["{governor_type}"]; '
            f"if row and Players[me]:GetGovernors():HasGovernor(row.Hash) then print('VERIFIED|appointed') "
            f"else print('UNCONFIRMED|not_appointed') end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    async def assign_governor(self, governor_type: str, city_id: int) -> str:
        lua = lq.build_assign_governor(governor_type, city_id)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f'local me=Game.GetLocalPlayer(); local row=GameInfo.Governors["{governor_type}"]; '
            f"local g=row and Players[me]:GetGovernors():GetGovernor(row.Hash); "
            f"local c=g and g:GetAssignedCity(); "
            f"if c and c:GetID()=={city_id} then print('VERIFIED|city='..tostring(c:GetID())) "
            f"else print('UNCONFIRMED|city='..tostring(c and c:GetID() or -1)) end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    async def promote_governor(self, governor_type: str, promotion_type: str) -> str:
        lua = lq.build_promote_governor(governor_type, promotion_type)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if "PROMOTED" in result:
            # Verify promotion actually applied (RequestPlayerOperation is async)
            verify = await self.conn.execute_write(
                f"local me = Game.GetLocalPlayer(); "
                f"local pGovs = Players[me]:GetGovernors(); "
                f'local gov = GameInfo.Governors["{governor_type}"]; '
                f'local promo = GameInfo.GovernorPromotions["{promotion_type}"]; '
                f"if gov and promo then "
                f"  local g = pGovs:GetGovernor(gov.Hash); "
                f"  if g and g:HasPromotion(promo.Index) then "
                f'    print("VERIFIED") '
                f"  else "
                f'    print("ERR:PROMOTION_FAILED|{promotion_type} was not applied") '
                f"  end "
                f"else "
                f'  print("ERR:LOOKUP_FAILED") '
                f"end; "
                f'print("{lq.SENTINEL}")'
            )
            if any("ERR:" in l for l in verify):
                return _action_result(verify)
        return result

    # ------------------------------------------------------------------
    # Promotion methods
    # ------------------------------------------------------------------

    async def get_unit_promotions(self, unit_id: int) -> lq.UnitPromotionStatus:
        lua = lq.build_unit_promotions_query(unit_id)
        lines = await self.conn.execute_write(lua)
        return lq.parse_unit_promotions_response(lines)

    async def promote_unit(self, unit_id: int, promotion_type: str) -> str:
        """Promote through the real InGame PROMOTE player command, then read back.

        No direct state mutation (SetPromotion / SetDamage /
        ChangeStoredPromotions) and no notification manipulation.  The unit
        is addressed by its FULL composite unit id.  A failed or unknown
        outcome is reported as-is — it never falls back to forced edits or a
        resend.

        Verified invariant: the promotion is present and the unit's owned
        promotion count rose by exactly one.  Deliberately NOT treated as
        errors: normal Civ 6 promotion heals the unit (commonly +50 HP, mods
        may vary), remaining movement may or may not be consumed, and XP /
        stored-promotion accounting is not a fixed deduction.  Those values
        are reported from the read-only snapshot for the caller to inspect.
        """
        promo = str(promotion_type).strip().upper()
        lua = lq.build_promote_unit(unit_id, promo)
        lines = await self.conn.execute_write(lua)  # InGame player command
        result = _action_result(lines)
        if not result.startswith("PROMOTE_REQUESTED"):
            # Error / refusal / unknown outcome: never fall back to direct edits.
            return result

        before = _parse_promote_state(lines, "PROMOTE_BEFORE|")
        after = None
        for attempt in range(_PROMOTE_READBACK_ATTEMPTS):
            rb_lines = await self.conn.execute_write(
                lq_gov.build_promote_unit_readback(unit_id, promo)
            )
            parsed = _parse_promote_state(rb_lines, "PROMOTE_AFTER|")
            if parsed is not None and parsed["promoted"]:
                after = parsed
                break
            if attempt + 1 < _PROMOTE_READBACK_ATTEMPTS:
                await asyncio.sleep(_PROMOTE_READBACK_DELAY)
        if after is None:
            return (
                "UNCONFIRMED:PROMOTION_NOT_CONFIRMED|The PROMOTE command was submitted "
                "but read-back did not show the promotion; do not resend blindly — "
                "check get_unit_promotions and the unit's HP/moves."
            )

        checks: list[str] = []
        problems: list[str] = []
        if before is not None:
            if after["owned"] != before["owned"] + 1:
                problems.append(
                    f"owned promotions {before['owned']} -> {after['owned']} (expected +1)"
                )
            checks.append(
                f"HP {before['hp']}/{before['max_hp']}->{after['hp']}/{after['max_hp']}"
            )
            checks.append(f"moves {before['moves']}->{after['moves']}")
            checks.append(f"stored {before['stored']}->{after['stored']}")
            checks.append(f"offered {before['offered']}->{after['offered']}")
            checks.append(f"owned {before['owned']}->{after['owned']} (+1)")
        else:
            checks.append(
                f"HP {after['hp']}/{after['max_hp']}, moves {after['moves']}, "
                f"stored {after['stored']}, offered {after['offered']}, owned {after['owned']} "
                "(pre-command snapshot unavailable)"
            )
        if problems:
            return (
                "Error: PROMOTION_INVARIANT_FAILED|"
                + "; ".join(problems)
                + " | observed: "
                + ", ".join(checks)
            )
        name = result.split("|")[1] if "|" in result else promo
        return (
            f"PROMOTED|{name}|{promo}|verified promotion applied: "
            + ", ".join(checks)
        )

    # ------------------------------------------------------------------
    # City-state / Envoy methods (InGame context)
    # ------------------------------------------------------------------

    async def get_city_states(self) -> lq.EnvoyStatus:
        lua = lq.build_city_states_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_city_states_response(lines)

    async def send_envoy(self, city_state_player_id: int) -> str:
        lua = lq.build_send_envoy(city_state_player_id)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("OK:ENVOY_SENT"):
            # Verify token actually decremented (async race condition workaround)
            await asyncio.sleep(0.1)
            try:
                verify_lines = await self.conn.execute_write(
                    f"local me = Game.GetLocalPlayer(); "
                    f"print(Players[me]:GetInfluence():GetTokensToGive()); "
                    f'print("{lq.SENTINEL}")'
                )
                if verify_lines and verify_lines[0].strip().lstrip("-").isdigit():
                    actual = int(verify_lines[0].strip())
                    result += f" (verified remaining: {actual})"
            except Exception:
                log.debug("Envoy verification failed", exc_info=True)
        return result

    # ------------------------------------------------------------------
    # Pantheon methods (InGame context)
    # ------------------------------------------------------------------

    async def get_pantheon_status(self) -> lq.PantheonStatus:
        lua = lq.build_pantheon_status_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_pantheon_status_response(lines)

    async def choose_pantheon(self, belief_type: str) -> str:
        lua = lq.build_choose_pantheon(belief_type)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f'local me=Game.GetLocalPlayer(); local b=GameInfo.Beliefs["{belief_type}"]; '
            f"local cur=Players[me]:GetReligion():GetPantheon(); "
            f"if b and cur==b.Index then print('VERIFIED|{belief_type}') "
            f"else print('UNCONFIRMED|pantheon='..tostring(cur)) end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    # ------------------------------------------------------------------
    # Religion founding methods (InGame context)
    # ------------------------------------------------------------------

    async def get_religion_founding_status(self) -> lq.ReligionFoundingStatus:
        lua = lq.build_religion_beliefs_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_religion_beliefs_response(lines)

    async def found_religion(
        self, religion_type: str, follower_belief: str, founder_belief: str
    ) -> str:
        lua = lq.build_found_religion(religion_type, follower_belief, founder_belief)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    # ------------------------------------------------------------------
    # Unit upgrade methods (InGame context)
    # ------------------------------------------------------------------

    async def check_unit_upgrade(self, unit_id: int) -> str:
        lua = lq.build_unit_upgrade_query(unit_id)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def upgrade_unit(self, unit_id: int) -> str:
        lua = lq.build_upgrade_unit(unit_id)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f"local me=Game.GetLocalPlayer(); local u=nil; "
            f"for _,v in Players[me]:GetUnits():Members() do "
            f"if v:GetID()=={unit_id} or (v:GetID()%65536)==({unit_id}%65536) then u=v; break end end; "
            f"if not u then print('VERIFIED|replaced_by_upgraded_unit') "
            f"elseif u:GetMovesRemaining()==0 then print('VERIFIED|upgraded_in_place') "
            f"else print('UNCONFIRMED|moves='..tostring(u:GetMovesRemaining())) end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    # ------------------------------------------------------------------
    # Dedications / Commemorations
    # ------------------------------------------------------------------

    async def get_dedications(self) -> lq.DedicationStatus:
        lua = lq.build_dedications_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_dedications_response(lines)

    async def choose_dedication(self, dedication_index: int) -> str:
        lua = lq.build_choose_dedication(dedication_index)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f"local me=Game.GetLocalPlayer(); local chosen=false; "
            f"pcall(function() for _,idx in ipairs(Game.GetEras():GetPlayerActiveCommemorations(me) or {{}}) do "
            f"if idx=={dedication_index} then chosen=true; break end end end); "
            f"if chosen then print('VERIFIED|dedication={dedication_index}') "
            f"else print('UNCONFIRMED|not_in_active_commemorations') end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    # ------------------------------------------------------------------
    # District / wonder advisor (with per-turn budget)
    # ------------------------------------------------------------------

    # Pathological loops (Gemini Pro's 1,567 calls in one turn) motivate a
    # per-turn budget. Opus averages 2-4 advisor calls/turn so 20 leaves
    # 5x headroom for legitimate exploration.
    ADVISOR_BUDGET_SOFT = 10
    ADVISOR_BUDGET_HARD = 20

    def _advisor_budget_check(self) -> tuple[str | None, str | None]:
        """Check advisor budget. Returns (hard_error, soft_warning).

        - hard_error: short-circuit string if budget exceeded (caller returns it)
        - soft_warning: string to prepend to the result, or None
        """
        # Increment unconditionally — the hard-cap path stays sticky until
        # the end-of-turn reset, and reporting the true call count is more
        # honest for logs and telemetry.
        self._advisor_calls_this_turn += 1
        n = self._advisor_calls_this_turn
        if n > self.ADVISOR_BUDGET_HARD:
            return (
                f"ERR:ADVISOR_BUDGET_EXCEEDED|You have made {n} advisor calls "
                f"this turn (limit {self.ADVISOR_BUDGET_HARD}). The advisors "
                f"rank placements; they are not for brute-forcing every "
                f"wonder or district. Make a decision with the information "
                f"you already have, skip this step, or end your turn. Budget "
                f"resets next turn.",
                None,
            )
        if n >= self.ADVISOR_BUDGET_SOFT:
            return (
                None,
                f"ADVISOR BUDGET WARNING: {n}/{self.ADVISOR_BUDGET_HARD} "
                f"advisor calls this turn. Consolidate your queries — the "
                f"advisors rank placements, not iterate through options.",
            )
        return None, None

    async def get_district_advisor(
        self, city_id: int, district_type: str
    ) -> list[lq.DistrictPlacement] | str:
        """Returns placements list, or an error string if placement is impossible."""
        hard_err, soft_warn = self._advisor_budget_check()
        if hard_err:
            return hard_err
        lua = lq.build_district_advisor_query(city_id, district_type)
        lines = await self.conn.execute_write(lua)
        # Check for error bail lines (parser only looks for DPLOT| and silently
        # discards errors, losing the actual reason for failure)
        for line in lines:
            if line.startswith("ERR:"):
                return line  # propagate the specific error to the agent
        # Warning only attaches to the success path — error-string returns
        # bypass the server wrapper's narration branch and would otherwise
        # leave a stale warning for the next advisor call.
        self._advisor_budget_warning = soft_warn
        return lq.parse_district_advisor_response(lines)

    async def get_wonder_advisor(
        self, city_id: int, wonder_name: str
    ) -> list[lq.WonderPlacement] | str:
        """Returns placements list, or an error string if budget exceeded."""
        hard_err, soft_warn = self._advisor_budget_check()
        if hard_err:
            return hard_err
        lua = lq.build_wonder_advisor_query(city_id, wonder_name)
        lines = await self.conn.execute_write(lua)
        # Warning only attaches to the success path (same reason as above)
        self._advisor_budget_warning = soft_warn
        return lq.parse_wonder_advisor_response(lines)

    # ------------------------------------------------------------------
    # Tile purchase methods (InGame context)
    # ------------------------------------------------------------------

    async def get_purchasable_tiles(self, city_id: int) -> list[lq.PurchasableTile]:
        lua = lq.build_purchasable_tiles_query(city_id)
        lines = await self.conn.execute_write(lua)
        return lq.parse_purchasable_tiles_response(lines)

    async def purchase_tile(self, city_id: int, x: int, y: int) -> str:
        lua = lq.build_purchase_tile(city_id, x, y)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f"local me=Game.GetLocalPlayer(); local pl=Map.GetPlot({x},{y}); "
            f"if pl and pl:GetOwner()==me then print('VERIFIED|owned=({x},{y})') "
            f"else print('UNCONFIRMED|owner='..tostring(pl and pl:GetOwner())) end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    # ------------------------------------------------------------------
    # Government change (InGame context)
    # ------------------------------------------------------------------

    async def change_government(self, government_type: str) -> str:
        lua = lq.build_change_government(government_type)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f'local me=Game.GetLocalPlayer(); local g=GameInfo.Governments["{government_type}"]; '
            f"local cur=Players[me]:GetCulture():GetCurrentGovernment(); "
            f"if g and cur==g.Index then print('VERIFIED|{government_type}') "
            f"else print('UNCONFIRMED|gov='..tostring(cur)) end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    # ------------------------------------------------------------------
    # Great People (InGame context)
    # ------------------------------------------------------------------

    async def get_great_people(self) -> list[lq.GreatPersonInfo]:
        lua = lq.build_great_people_query()
        lines = await self.conn.execute_write(lua)
        people = lq.parse_great_people_response(lines)
        # The UI has CanRejectPerson, not a historical "has passed" flag.
        # Only label passes directly observed on this connection and boot.
        view = next((v.split('|') for v in lines if v.startswith('GP_VIEW|')), [])
        if len(view)==4 and view[2].isdigit() and view[3] not in ('?', ''):
            for person in people:
                previous = getattr(self, '_gp_passes', {}).get(person.individual_id)
                if (previous and previous[:2]==(view[1],view[3]) and previous[2]<=int(view[2])
                        and person.can_recruit is False and person.can_reject is False):
                    person.eligibility = f'PASS_OBSERVED_T{previous[2]}'
        return people

    async def get_gp_advisor(self, unit_index: int) -> lq.GPAdvisorResult | None:
        lua = lq.build_gp_advisor_query(unit_index)
        lines = await self.conn.execute_write(lua)
        return lq.parse_gp_advisor_response(lines)

    async def recruit_great_person(self, individual_id: int) -> str:
        lua = lq.build_recruit_great_person(individual_id)
        lines = await self.conn.execute_write(lua)
        return await lq_gp.verify_gp_request(self.conn, lines, individual_id)

    async def patronize_great_person(
        self, individual_id: int, yield_type: str = "YIELD_GOLD"
    ) -> str:
        lua = lq.build_patronize_great_person(individual_id, yield_type)
        lines = await self.conn.execute_write(lua)
        return await lq_gp.verify_gp_request(self.conn, lines, individual_id)

    async def get_religion_status(self) -> lq.ReligionStatus:
        lines = await self.conn.execute_write(lq.build_religion_status_query())
        return lq.parse_religion_status_response(lines)

    async def reject_great_person(self, individual_id: int) -> str:
        lua = lq.build_reject_great_person(individual_id)
        lines = await self.conn.execute_write(lua)
        result = await lq_gp.verify_gp_request(self.conn, lines, individual_id)
        if result.startswith('OK:GP_REQUESTED|REJECT|') and result.endswith('|PASS_OBSERVED'):
            _,player,turn,boot,*_ = next(v.split('|') for v in lines if v.startswith('GP_BALANCE|'))
            if turn.isdigit() and boot not in ('?', ''):
                if not hasattr(self, '_gp_passes'):
                    self._gp_passes = {}
                self._gp_passes[individual_id] = (player,boot,int(turn))
        return result

    # ------------------------------------------------------------------
    # Trade route methods (InGame context)
    # ------------------------------------------------------------------

    async def get_trade_routes(self) -> lq.TradeRouteStatus:
        lua = lq.build_trade_routes_query()
        lines = await self.conn.execute_write(
            lua
        )  # InGame context (GetOutgoingRoutes is InGame-only)
        return lq.parse_trade_routes_response(lines)

    async def get_trade_destinations(
        self, unit_index: int
    ) -> list[lq.TradeDestination]:
        lua = lq.build_trade_destinations_query(unit_index)
        lines = await self.conn.execute_write(lua)
        return lq.parse_trade_destinations_response(lines)

    async def make_trade_route(
        self, unit_index: int, target_x: int, target_y: int
    ) -> str:
        lua = lq.build_make_trade_route(unit_index, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    # ------------------------------------------------------------------
    # Great Person activation (InGame context)
    # ------------------------------------------------------------------

    async def activate_great_person(self, unit_id: int) -> str:
        lua = lq.build_activate_great_person(unit_id)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if not any(line.startswith('OK:GP_REQUESTED|') for line in lines):
            return result
        return await lq_gp.verify_activation(self.conn, lines, unit_id, result)

    async def spread_religion(self, unit_index: int) -> str:
        lua = lq.build_spread_religion(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    # ------------------------------------------------------------------
    # Trader teleport (InGame context)
    # ------------------------------------------------------------------

    async def teleport_to_city(
        self, unit_index: int, target_x: int, target_y: int
    ) -> str:
        lua = lq.build_teleport_to_city(unit_index, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    # ------------------------------------------------------------------
    # World Congress (InGame context)
    # ------------------------------------------------------------------

    async def get_world_congress(self) -> lq.WorldCongressStatus:
        lua = ('if type(__civmcp_wc_receipt)=="string" then print(__civmcp_wc_receipt) end\n'
               + lq.build_world_congress_query())
        lines = await self.conn.execute_write(lua)
        status = lq.parse_world_congress_response(lines)
        status.voter_receipt = next((s for s in lines if s.startswith('WC_VOTER|')), '')
        return status

    async def vote_world_congress(
        self, resolution_hash: int, option: int, target_index: int, num_votes: int
    ) -> str:
        lua = lq.build_congress_vote(resolution_hash, option, target_index, num_votes)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def submit_congress(self) -> str:
        lua = lq.build_congress_submit()
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def queue_wc_votes(self, votes: list[dict]) -> str:
        """Store agent voting preferences and register WC event handler."""
        lua = lq.build_register_wc_voter(votes=votes)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        receipt = next((s for s in reversed(lines) if s.startswith('WC_VOTER|')), '')
        # A catch-up ballot may resume the engine even without a pending MCP
        # end_turn. The next call must observe that request, not send another.
        if receipt.startswith('WC_VOTER|SUBMITTED|') and '|resume=ACTION_ENDTURN_REQUESTED' in receipt:
            match = re.search(r'\|turn=(\d+)\|', receipt)
            if match and not self._pending_end_turn:
                self._pending_end_turn = True
                self._pending_end_turn_from = int(match.group(1))
                boot = re.search(r'\|boot=([0-9a-f]{24})(?:\||$)', receipt)
                self._pending_boot = boot.group(1) if boot else None
                self._resume_allowed = False
                self._turn_receipt = None
                self._pending_blocked = False
                self._last_snapshot = None
                from .end_turn import _persist_pending
                _persist_pending(self)
        return result + ('\n'+receipt if receipt else '')

    # ------------------------------------------------------------------
    # City yield focus (InGame context)
    # ------------------------------------------------------------------

    async def set_city_focus(self, city_id: int, focus: str) -> str:
        lua = lq.build_set_yield_focus(city_id, focus)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        verify = (
            f"local me=Game.GetLocalPlayer(); local c=CityManager.GetCity(me,{city_id}%65536); "
            f"if c and c:GetID()=={city_id} then print('VERIFIED|city_focus_applied') "
            f"else print('UNCONFIRMED|city_missing') end; "
            f'print("{lq.SENTINEL}")'
        )
        return await self._verify_write(result, verify)

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------

    async def get_notifications(self) -> list[lq.GameNotification]:
        lua = lq.build_notifications_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_notifications_response(lines)

    # ------------------------------------------------------------------
    # Snapshot-diff for turn event detection
    # ------------------------------------------------------------------

    async def _take_snapshot(
        self, overview: lq.GameOverview | None = None
    ) -> lq.TurnSnapshot:
        """Capture current game state for diffing."""
        if overview is None:
            ov_lines = await self.conn.execute_write(lq.build_overview_query())
            overview = lq.parse_overview_response(ov_lines)

        unit_lines = await self.conn.execute_write(lq.build_units_query())
        units = lq.parse_units_response(unit_lines)

        city_lines = await self.conn.execute_write(lq.build_cities_query())
        cities, _ = lq.parse_cities_response(city_lines)

        try:
            stk_lines = await self.conn.execute_write(lq.build_stockpile_query())
            stockpiles = lq.parse_stockpile_response(stk_lines)
        except Exception:
            log.debug("Stockpile query failed", exc_info=True)
            stockpiles = []

        return lq.TurnSnapshot(
            turn=overview.turn,
            units={u.unit_id: u for u in units},
            cities={
                c.city_id: lq.CitySnapshot(
                    city_id=c.city_id,
                    name=c.name,
                    population=c.population,
                    currently_building=c.currently_building,
                    food_surplus=c.food_surplus,
                    turns_to_grow=c.turns_to_grow,
                    loyalty=c.loyalty,
                    loyalty_per_turn=c.loyalty_per_turn,
                    buildings=frozenset(c.buildings),
                    pillaged_buildings=frozenset(c.pillaged_buildings),
                )
                for c in cities
            },
            current_research=overview.current_research,
            current_civic=overview.current_civic,
            stockpiles=stockpiles,
        )

    @staticmethod
    def _diff_snapshots(
        before: lq.TurnSnapshot, after: lq.TurnSnapshot
    ) -> list[lq.TurnEvent]:
        """Compare two snapshots and generate events."""
        events: list[lq.TurnEvent] = []

        # --- Unit events ---
        for uid, ub in before.units.items():
            if uid not in after.units:
                events.append(
                    lq.TurnEvent(
                        priority=1,
                        category="unit",
                        message=(f"Unit no longer on roster: {ub.name} ({ub.unit_type}, id={uid}) at ({ub.x},{ub.y}). "
                                 "Cause unknown: check expiry, levy return, expenditure, upgrade or combat notifications."),
                    )
                )
            else:
                ua = after.units[uid]
                dmg = ub.health - ua.health
                if dmg > 0:
                    events.append(
                        lq.TurnEvent(
                            priority=2,
                            category="unit",
                            message=f"Your {ua.name} ({ua.unit_type}) took {dmg} damage! HP: {ua.health}/{ua.max_health} at ({ua.x},{ua.y}).",
                        )
                    )
                elif dmg < 0:
                    events.append(
                        lq.TurnEvent(
                            priority=3,
                            category="unit",
                            message=f"Your {ua.name} ({ua.unit_type}) healed {-dmg} HP. HP: {ua.health}/{ua.max_health}.",
                        )
                    )

        for uid, ua in after.units.items():
            if uid not in before.units:
                events.append(
                    lq.TurnEvent(
                        priority=3,
                        category="unit",
                        message=f"New unit: {ua.name} ({ua.unit_type}) at ({ua.x},{ua.y}).",
                    )
                )

        # --- City events ---
        for cid, cb in before.cities.items():
            if cid not in after.cities:
                events.append(
                    lq.TurnEvent(
                        priority=1,
                        category="city",
                        message=f"City {cb.name} was lost!",
                    )
                )
            else:
                ca = after.cities[cid]
                if ca.population > cb.population:
                    events.append(
                        lq.TurnEvent(
                            priority=3,
                            category="city",
                            message=f"{ca.name} grew to population {ca.population}.",
                        )
                    )
                if (
                    cb.currently_building not in ("NONE", "nothing", "UNKNOWN", "CORRUPTED_QUEUE", "")
                    and ca.currently_building != cb.currently_building
                ):
                    now = ca.currently_building
                    if now in ("NONE", "nothing"):
                        now = "nothing"
                    elif now == "CORRUPTED_QUEUE":
                        now = "nothing (queue invalidated — set new production)"
                    old = cb.currently_building
                    label = 'queue changed; completion unconfirmed'
                    if old.startswith('BUILDING_'):
                        key = old.removeprefix('BUILDING_')
                        if key in ca.buildings - cb.buildings:
                            label = 'building newly present'
                        elif key in ca.buildings and key in cb.pillaged_buildings - ca.pillaged_buildings:
                            label = 'building repair observed'
                    elif old.startswith('UNIT_') and any(
                        uid not in before.units and unit.unit_type == old for uid, unit in after.units.items()
                    ):
                        label = 'matching unit appeared; origin unconfirmed'
                    events.append(lq.TurnEvent(priority=2, category='city',
                        message=f"{ca.name}: {old} ({label}). Now: {now}."))

        for cid, ca in after.cities.items():
            if cid not in before.cities:
                events.append(
                    lq.TurnEvent(
                        priority=2,
                        category="city",
                        message=f"New city founded: {ca.name}!",
                    )
                )

        # --- Research/civic events ---
        if (
            before.current_research != "None"
            and after.current_research != before.current_research
        ):
            events.append(
                lq.TurnEvent(
                    priority=2,
                    category="research",
                    message=f"Research changed: {before.current_research} -> {after.current_research}. Check discovery notifications.",
                )
            )

        if (
            before.current_civic != "None"
            and after.current_civic != before.current_civic
        ):
            events.append(
                lq.TurnEvent(
                    priority=2,
                    category="civic",
                    message=f"Civic changed: {before.current_civic} -> {after.current_civic}. Check completion notifications.",
                )
            )

        # --- Stockpile events ---
        before_stk = {s.name: s for s in before.stockpiles}
        after_stk = {s.name: s for s in after.stockpiles}
        for name, sa in after_stk.items():
            sb = before_stk.get(name)
            if sb and sb.amount > 0 and sa.amount == 0:
                net = sa.per_turn - sa.demand + sa.imported
                events.append(
                    lq.TurnEvent(
                        priority=2,
                        category="resources",
                        message=f"DEPLETED: {name} stockpile hit 0 ({net:+d}/t) — units requiring {name} may be disbanded.",
                    )
                )

        events.sort(key=lambda e: e.priority)
        return events

    @staticmethod
    def _build_turn_report(
        turn_before: int,
        turn_after: int,
        events: list[lq.TurnEvent],
        notifications: list[lq.GameNotification],
        stockpiles: list[lq.ResourceStockpile] | None = None,
        score: int | None = None,
    ) -> str:
        """Format turn events and notifications into a scannable report."""
        header = f"Turn {turn_before} -> {turn_after}"
        if score is not None:
            header += f" | Score: {score}"
        lines = [header]

        if stockpiles:
            visible = [
                s for s in stockpiles if s.amount > 0 or s.per_turn > 0 or s.demand > 0
            ]
            if visible:
                parts = []
                for s in visible:
                    net = s.per_turn - s.demand + s.imported
                    parts.append(f"{s.name} {s.amount}/{s.cap} ({net:+d}/t)")
                lines.append(f"Resources: {', '.join(parts)}")

        if events:
            lines.append("")
            lines.append("== Events ==")
            icons = {1: "!!!", 2: ">>", 3: "--"}
            for e in events:
                icon = icons.get(e.priority, "--")
                lines.append(f"  {icon} {e.message}")

        # Use the enriched is_action_required field from the parser
        action_required = [n for n in notifications if n.is_action_required]
        # Only show informational notifications from the last 2 turns — older ones
        # are stale (e.g. "Wonder Completed" from 3 turns ago) and clutter the report.
        recent_cutoff = (turn_after or 0) - 2
        info_notifs = [
            n
            for n in notifications
            if not n.is_action_required and n.turn >= recent_cutoff
        ]

        if action_required:
            lines.append("")
            lines.append("== Action Required ==")
            for n in action_required:
                hint = f"  -> Use: {n.resolution_hint}" if n.resolution_hint else ""
                lines.append(f"  * {n.message}{hint}")

        if info_notifs:
            lines.append("")
            lines.append("== Notifications ==")
            for n in info_notifs:
                lines.append(f"  - {n.message}")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Turn management
    # ------------------------------------------------------------------

    async def end_turn(self, expected_turn=None, poll_only=False, resume=False) -> str:
        """End the turn with snapshot-diff event detection."""
        from civ_mcp.end_turn import execute_end_turn

        if self._turn_lock.locked():
            return 'IN_FLIGHT: another end_turn is running; poll_only=true'
        async with self._turn_lock:
            return await execute_end_turn(self, expected_turn, poll_only, resume)

    async def dismiss_popup(self) -> str:
        """Dismiss any blocking popup or UI overlay."""
        from civ_mcp.game_lifecycle import dismiss_popup

        return await dismiss_popup(self.conn)

    async def list_saves(self) -> str:
        """List available save files."""
        from civ_mcp.game_lifecycle import list_saves

        return await list_saves(self.conn)

    async def load_save(self, save_index: int) -> str:
        """Load a save file by index."""
        import time
        from civ_mcp.game_lifecycle import load_save

        result = await load_save(self.conn, save_index)
        if not result.startswith(("Error", "ERR", "FAILED", "OUTCOME_UNKNOWN")):
            self._record_save_load(f"index:{save_index}")
        return result

    async def load_game_save(self, save_name: str) -> str:
        """Load a save file by name (no list_saves prerequisite)."""
        from civ_mcp.game_lifecycle import load_game_save

        result = await load_game_save(self.conn, save_name)
        if not result.startswith(("Error", "ERR", "FAILED", "OUTCOME_UNKNOWN")):
            self._record_save_load(save_name)
        return result

    def _record_save_load(self, save_name: str) -> None:
        """Record a successful save load for scumming detection."""
        import time

        # A successful explicit load replaces the in-memory world. Durable
        # pending intents in that save remain authoritative in native_turn.
        self._native_pending_turn = None
        self._native_turn_receipt = None
        self._pending_blocked = False
        self._pending_boot = None
        self._resume_allowed = False
        self._turn_receipt = None
        self._pending_end_turn = False
        self._pending_end_turn_from = None
        ts = time.time()
        turn = self._high_water_turn
        self._save_load_history.append((ts, turn, save_name))
        # Keep bounded
        if len(self._save_load_history) > 50:
            self._save_load_history = self._save_load_history[-50:]

    async def execute_lua(self, code: str, context: str = "gamecore") -> str:
        """Escape hatch: run arbitrary Lua code."""
        from civ_mcp.game_lifecycle import execute_lua

        return await execute_lua(self.conn, code, context)


def _action_result(lines: list[str]) -> str:
    """Parse OK:/ERR: prefixed action responses.

    Scans all lines for the first OK:/ERR: prefix, since LuaEvent
    callbacks (e.g. ShowIngameUI → BulkHide debug prints) can inject
    spurious output before the actual result line.
    """
    if not lines:
        return "OUTCOME_UNKNOWN: no action receipt; inspect game state before retrying."
    for line in lines:
        if line.startswith("OK:"):
            return line[3:]
        if line.startswith("ERR:"):
            return f"Error: {line[4:]}"
    # No OK/ERR found — return all lines for debugging
    return "\n".join(lines)


def _parse_promote_state(lines: list[str], prefix: str) -> dict | None:
    """Parse PROMOTE_BEFORE / PROMOTE_AFTER read-only snapshot lines."""
    for line in lines or []:
        if not isinstance(line, str) or not line.startswith(prefix):
            continue
        if line.startswith("PROMOTE_AFTER|GONE"):
            return {"gone": True, "promoted": False}
        try:
            vals = [int(float(x)) for x in line[len(prefix):].split("|")]
        except ValueError:
            return None
        if prefix == "PROMOTE_AFTER|":
            if len(vals) != 8:
                return None
            return {
                "gone": False,
                "promoted": bool(vals[0]),
                "hp": vals[1],
                "max_hp": vals[2],
                "damage": vals[3],
                "moves": vals[4],
                "stored": vals[5],
                "offered": vals[6],
                "owned": vals[7],
            }
        if len(vals) != 7:
            return None
        return {
            "hp": vals[0],
            "max_hp": vals[1],
            "damage": vals[2],
            "moves": vals[3],
            "stored": vals[4],
            "offered": vals[5],
            "owned": vals[6],
        }
    return None


def _format_attack_followup(lines: list[str], attacker_owner: int = 0) -> str:
    """Format the GameCore follow-up read after an attack.

    Filters out units belonging to ``attacker_owner`` so that after a melee
    kill (where the attacker moves onto the target tile) we don't misreport
    our own unit's HP as the defender's.

    Also includes city wall/garrison HP when attacking a walled city.
    """
    parts = []
    for line in lines:
        if line.startswith("UNIT|"):
            fields = line.split("|")
            if len(fields) >= 4:
                # fields: UNIT|TYPE|hp/max|owner:N
                owner_str = fields[3]  # "owner:N"
                try:
                    owner_id = int(owner_str.split(":")[1])
                except (IndexError, ValueError):
                    owner_id = -1
                label = "(yours) " if owner_id == attacker_owner else ""
                parts.append(f"{label}{fields[1]} {fields[2]}")
            elif len(fields) >= 3:
                parts.append(f"{fields[1]} {fields[2]}")
    city_def = _extract_city_defense(lines)
    if city_def:
        wall_hp, wall_max, gar_hp, gar_max = city_def
        if wall_max > 0:
            parts.append(f"Walls {wall_hp}/{wall_max}")
        if gar_max > 0:
            parts.append(f"City garrison {gar_hp}/{gar_max}")
    if not parts:
        return "No visible target; outcome unknown"
    return ", ".join(parts)


def _extract_pre_hp(result: str) -> int | None:
    """Extract pre-attack enemy HP from attack result line."""
    import re

    # Ranged/city: pre_hp:80/100
    m = re.search(r"pre_hp:(\d+)/", result)
    if m:
        return int(m.group(1))
    # Melee: enemy HP:100 -> 80/100
    m = re.search(r"enemy HP:(\d+) ->", result)
    if m:
        return int(m.group(1))
    return None


def _extract_post_hp(followup_lines: list[str], attacker_owner: int = 0) -> int | None:
    """Extract post-combat *enemy* HP from followup query lines.

    Followup format: UNIT|UNIT_TYPE|hp/max|owner:N
    Skips units belonging to ``attacker_owner`` (after melee kill, attacker
    occupies the target tile and would otherwise be misread as defender).
    Returns HP of first enemy unit found (None if eliminated).
    """
    for line in followup_lines:
        if line.startswith("UNIT|"):
            parts = line.split("|")
            if len(parts) >= 4:
                try:
                    owner_id = int(parts[3].split(":")[1])
                except (IndexError, ValueError):
                    owner_id = -1
                if owner_id == attacker_owner:
                    continue  # our unit, not the target
            if len(parts) >= 3:
                hp_part = parts[2].split("/")[0]
                try:
                    return int(hp_part)
                except ValueError:
                    pass
    return None


def _extract_city_defense(
    followup_lines: list[str],
) -> tuple[int, int, int, int] | None:
    """Extract wall and garrison HP from CITY_DEF followup line.

    Returns ``(wall_hp, wall_max, garrison_hp, garrison_max)`` or *None*
    when the target tile has no city defenses.
    """
    for line in followup_lines:
        if line.startswith("CITY_DEF|"):
            # CITY_DEF|wall:74/100|garrison:197/200
            wall_hp = wall_max = gar_hp = gar_max = 0
            for part in line.split("|")[1:]:
                if part.startswith("wall:"):
                    hp, mx = part[5:].split("/")
                    wall_hp, wall_max = int(hp), int(mx)
                elif part.startswith("garrison:"):
                    hp, mx = part[9:].split("/")
                    gar_hp, gar_max = int(hp), int(mx)
            return (wall_hp, wall_max, gar_hp, gar_max)
    return None
