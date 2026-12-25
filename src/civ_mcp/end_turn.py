"""End-turn state machine — snapshot, blocker resolution, turn advancement."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

import civ_mcp.narrate as nr
from civ_mcp import lua as lq
from civ_mcp.automation_policy import auto_decisions, auto_dismiss_popups
from civ_mcp.connection import LuaError
from civ_mcp.preferences import player

if TYPE_CHECKING:
    from civ_mcp.game_state import GameState

log = logging.getLogger(__name__)


def _persist_pending(gs):
    from . import runtime_state
    if getattr(gs, '_persist_runtime_state', False):
        runtime_state.save_pending_turn({
            'pending': bool(gs._pending_end_turn),
            'turn_from': gs._pending_end_turn_from,
            'blocked': bool(gs._pending_blocked),
            'boot': gs._pending_boot,
        } if gs._pending_end_turn else None)


def _clear_pending(gs):
    gs._pending_end_turn = False
    gs._pending_end_turn_from = None
    gs._pending_blocked = False
    gs._pending_boot = None
    gs._resume_allowed = False
    _persist_pending(gs)


_TURN_STAMP = r"""
local turn=Game.GetCurrentGameTurn()
if GameConfiguration then
    local ok,boot=pcall(function() return GameConfiguration.GetValue('CIV6_PLUS_BOOT') end)
    print('STAMP|'..turn..'|'..(ok and tostring(boot or '-') or '?'))
end
"""
_UI_TURN = _TURN_STAMP + 'print("---END---")'
_CORE_TURN = _TURN_STAMP + 'if not GameConfiguration then print("STAMP|"..turn.."|?") end; print("---END---")'
_PAUSE_MARKERS = ('BLOCKING|', 'POPUP|', 'READY_UNIT|', 'CAMERA|')

PAUSE_PROBE = _TURN_STAMP + r"""
local player=Players[Game.GetLocalPlayer()]
if player and player:IsHuman() and player:IsTurnActive() then
    print('ACTIVE|'..turn)
    if UI.CanEndTurn() then print('RESUMABLE|'..turn) end
    local unitsOK=pcall(function()
        for _,unit in player:GetUnits():Members() do
            if unit:IsReadyToMove() then print('READY_UNIT|'..unit:GetID()) end
        end
    end)
    if not unitsOK then print('UNKNOWN|ready units') end
end
if UI and InterfaceModeTypes and InterfaceModeTypes.CINEMATIC ~= nil then
    local ok,mode=pcall(function() return UI.GetInterfaceMode() end)
    if not ok or mode == nil then print('UNKNOWN|camera')
    elseif mode == InterfaceModeTypes.CINEMATIC then print('CAMERA|CINEMATIC') end
elseif GameConfiguration then
    print('UNKNOWN|camera')
end
for _,name in ipairs({'CreateCorporationPopup','NaturalDisasterPopup','TechCivicCompletedPopup','NaturalWonderPopup',
                      'WonderBuiltPopup','EraCompletePopup','HistoricMoments','MomentPopup','ProjectBuiltPopup',
                      'BoostUnlockedPopup','DiplomacyActionView','DiplomacyDealView','LeaderScene',
                      'WorldCongressPopup','WorldCongressIntro','HeroesPopup','SecretSocietyPopup',
                      'TreatWithTribePopup','RockBandPopup','RockBandMoviePopup'}) do
    local ok,hidden=pcall(function()
        local c=ContextPtr:LookUpControl('/InGame/'..name)
        if not c then return true end
        return c:IsHidden()
    end)
    if not ok or type(hidden)~='boolean' then print('UNKNOWN|'..name)
    elseif not hidden then print('POPUP|'..name) end
end
""" + lq.build_end_turn_blocking_query()


def _stamp(lines):
    rows = [line for line in lines if line.startswith('STAMP|')]
    if not rows:
        return None, None  # legacy connection without a Plus marker
    match = re.fullmatch(r'STAMP\|(\d+)\|([0-9a-f]{24}|-)', rows[0])
    if len(rows) != 1 or not match:
        return None, '?'
    return int(match[1]), match[2]


def _can_resume(lines, turn):
    return (f'ACTIVE|{turn}' in lines and f'RESUMABLE|{turn}' in lines
            and not any(s.startswith((*_PAUSE_MARKERS, 'UNKNOWN|', 'WC_RECEIPT|')) for s in lines))


def _crosscheck(gs, core, lines):
    ui, boot = _stamp(lines)
    observed = getattr(gs, '_observed_boot', None)
    origin = getattr(gs, '_pending_boot', None) if gs._pending_end_turn else None
    evidence = (f'core={core}, ui={ui}, boot={observed}, ui_boot={boot}, '
                f'original_boot={origin}, last receipt: {gs._turn_receipt}')
    if core is None or '?' in (observed, boot) or observed != boot or (
        gs._pending_end_turn and origin != observed
    ) or (observed is not None and ui != core):
        return False, evidence
    return True, evidence


async def _check_ui_turn(gs, core):
    try:
        lines = await gs.conn.execute_write(_UI_TURN)
    except Exception as exc:
        return False, f'core={core}, UI unavailable ({type(exc).__name__}), last receipt: {gs._turn_receipt}'
    return _crosscheck(gs, core, lines)


async def _get_turn_number(gs: GameState) -> int | None:
    """Read the turn and world marker in the same GameCore sample."""
    gs._observed_boot = None
    try:
        lines = await gs.conn.execute_read(_CORE_TURN)
        turn, gs._observed_boot = _stamp(lines)
        if gs._observed_boot is not None:
            return turn
        if lines:
            return int(lines[0])
    except (LuaError, ValueError, IndexError, ConnectionError):
        pass
    return None


async def _check_victory_proximity(gs: GameState) -> list[lq.TurnEvent]:
    """Lightweight per-turn check for foreign victory threats."""
    events: list[lq.TurnEvent] = []
    lines = await gs.conn.execute_write(lq.build_victory_proximity_query())
    enabled: set[str] = set()
    for line in lines:
        if line.startswith("VENABLED|"):
            enabled.add(line.split("|", 1)[1])
    for line in lines:
        if line.startswith("REL_THREAT|"):
            if enabled and "VICTORY_RELIGIOUS" not in enabled:
                continue
            parts = line.split("|")
            if len(parts) >= 4:
                civ_name, rel_name = parts[1], parts[2]
                count, total = int(parts[3]), int(parts[4])
                if count >= total:
                    events.append(
                        lq.TurnEvent(
                            priority=1,
                            category="victory",
                            message=f"!!! RELIGIOUS VICTORY IMMINENT: {civ_name}'s {rel_name} is majority in ALL {total} civilizations!",
                        )
                    )
                elif count >= total - 1:
                    events.append(
                        lq.TurnEvent(
                            priority=1,
                            category="victory",
                            message=f"!! RELIGIOUS VICTORY THREAT: {civ_name}'s {rel_name} is majority in {count}/{total} civilizations!",
                        )
                    )
        elif line.startswith("DIPLO_THREAT|"):
            if enabled and "VICTORY_DIPLOMATIC" not in enabled:
                continue
            parts = line.split("|")
            if len(parts) >= 3:
                dvp = int(parts[2])
                if dvp >= 20:
                    events.append(
                        lq.TurnEvent(
                            priority=1,
                            category="victory",
                            message=f"!!! DIPLOMATIC VICTORY IMMINENT: {parts[1]} has {dvp}/20 DVP — wins immediately, does NOT wait for World Congress!",
                        )
                    )
                elif dvp >= 18:
                    events.append(
                        lq.TurnEvent(
                            priority=1,
                            category="victory",
                            message=f"!! DIPLOMATIC VICTORY THREAT: {parts[1]} has {dvp}/20 DVP — wins IMMEDIATELY at 20, does not wait for WC. Must strip DVP at next World Congress BEFORE they reach 20.",
                        )
                    )
                elif dvp >= 15:
                    events.append(
                        lq.TurnEvent(
                            priority=1,
                            category="victory",
                            message=f"!! DIPLOMATIC VICTORY THREAT: {parts[1]} has {dvp}/20 DVP!",
                        )
                    )
                else:
                    events.append(
                        lq.TurnEvent(
                            priority=2,
                            category="victory",
                            message=f"Diplomatic race: {parts[1]} has {dvp}/20 DVP.",
                        )
                    )
        elif line.startswith("SCI_THREAT|"):
            if enabled and "VICTORY_TECHNOLOGY" not in enabled:
                continue
            parts = line.split("|")
            if len(parts) >= 4:
                vp, needed = int(parts[2]), int(parts[3])
                if vp >= needed - 1:
                    events.append(
                        lq.TurnEvent(
                            priority=1,
                            category="victory",
                            message=f"!! SCIENCE VICTORY IMMINENT: {parts[1]} has {vp}/{needed} space race projects!",
                        )
                    )
                elif vp >= 1:
                    events.append(
                        lq.TurnEvent(
                            priority=2,
                            category="victory",
                            message=f"Science race: {parts[1]} has {vp}/{needed} space race projects.",
                        )
                    )
    return events


async def _check_empire_warnings(
    gs: GameState,
    snap: lq.TurnSnapshot | None,
) -> tuple[list[lq.TurnEvent], int | None]:
    """Lightweight alerts that compensate for the Sensorium Effect.

    Surfaces information a human player would notice via passive visual cues:
    scoreboard position, idle trade routes, resource caps, loyalty crises,
    military imbalance, and gold deficits.

    Returns (events, score) where score is the current game score if available.
    """
    events: list[lq.TurnEvent] = []
    game_score: int | None = None

    # --- Loyalty crisis (from snapshot cities) ---
    if snap:
        for cs in snap.cities.values():
            if cs.loyalty_per_turn < -5:
                turns_left = (
                    int(cs.loyalty / abs(cs.loyalty_per_turn))
                    if cs.loyalty_per_turn < 0
                    else 99
                )
                events.append(
                    lq.TurnEvent(
                        priority=1,
                        category="city",
                        message=(
                            f"LOYALTY CRISIS: {cs.name} losing {cs.loyalty_per_turn:+.1f}/t "
                            f"(loyalty {cs.loyalty:.0f}) — will rebel in ~{turns_left} turns!"
                        ),
                    )
                )
            elif cs.loyalty < 30 and cs.loyalty_per_turn < 0:
                events.append(
                    lq.TurnEvent(
                        priority=2,
                        category="city",
                        message=f"LOYALTY WARNING: {cs.name} at {cs.loyalty:.0f} loyalty ({cs.loyalty_per_turn:+.1f}/t)",
                    )
                )

    # --- Resource cap (from snapshot stockpiles) ---
    if snap:
        for s in snap.stockpiles:
            net = s.per_turn - s.demand + s.imported
            if s.cap > 0 and s.amount >= s.cap and net > 0:
                events.append(
                    lq.TurnEvent(
                        priority=3,
                        category="economy",
                        message=(
                            f"RESOURCE CAP: {s.name} {s.amount}/{s.cap} ({net:+d}/t) "
                            f"— excess is wasted. Trade surplus or spend it."
                        ),
                    )
                )

    # --- Gold deficit (quick overview query) ---
    try:
        ov_lines = await gs.conn.execute_write(lq.build_overview_query())
        overview = lq.parse_overview_response(ov_lines)
    except Exception:
        log.debug("Overview query for warnings failed", exc_info=True)
        overview = None

    if overview:
        game_score = overview.score
        if (
            overview.gold_per_turn < 0
            and overview.gold < abs(overview.gold_per_turn) * 20
        ):
            turns_to_zero = (
                int(overview.gold / abs(overview.gold_per_turn))
                if overview.gold_per_turn < 0
                else 99
            )
            events.append(
                lq.TurnEvent(
                    priority=2,
                    category="economy",
                    message=(
                        f"DEFICIT: Gold {overview.gold_per_turn:+.0f}/t with {overview.gold:.0f} in treasury "
                        f"— bankrupt in ~{turns_to_zero} turns."
                    ),
                )
            )

    # --- Idle trade routes (lightweight Lua query) ---
    try:
        tr_lines = await gs.conn.execute_write(lq.build_trade_capacity_check())
        for line in tr_lines:
            if line.startswith("TRCAP|"):
                parts = line.split("|")
                cap, active = int(parts[1]), int(parts[2])
                idle = cap - active
                if idle > 0:
                    events.append(
                        lq.TurnEvent(
                            priority=2,
                            category="economy",
                            message=(
                                f"IDLE TRADE ROUTE: {idle} unused route "
                                f"{'capacity' if idle == 1 else 'capacities'} "
                                f"({active}/{cap} active). Build a Trader or assign an idle one."
                            ),
                        )
                    )
                break
    except Exception:
        log.debug("Trade capacity check failed", exc_info=True)

    # --- Scoreboard + military disparity (rival snapshot, every 5 turns) ---
    turn = snap.turn if snap else 0
    if not player() and turn > 0 and turn % 5 == 0:
        try:
            rival_lines = await gs.conn.execute_write(lq.build_rival_snapshot_query())
            rivals = lq.parse_rival_snapshot_response(rival_lines)
            if rivals and overview:
                our_sci = overview.science_yield
                # Compute science rankings
                all_sci = [(r.name, r.sci) for r in rivals] + [("You", our_sci)]
                all_sci.sort(key=lambda x: x[1], reverse=True)
                our_rank = next(i + 1 for i, (n, _) in enumerate(all_sci) if n == "You")
                leader_name, leader_sci = all_sci[0]
                if our_rank > 1 and len(all_sci) > 2:
                    events.append(
                        lq.TurnEvent(
                            priority=2,
                            category="scoreboard",
                            message=(
                                f"SCOREBOARD: Your science ({our_sci:.1f}/t) ranks "
                                f"{our_rank} of {len(all_sci)}. "
                                f"Leader: {leader_name} at {leader_sci:.1f}/t."
                            ),
                        )
                    )

                # Military disparity
                our_mil_lines = await gs.conn.execute_read(
                    "local me = Game.GetLocalPlayer(); "
                    "print(Players[me]:GetStats():GetMilitaryStrength()); "
                    'print("---END---")'
                )
                our_mil = 0
                if our_mil_lines:
                    try:
                        our_mil = int(float(our_mil_lines[0]))
                    except (ValueError, IndexError):
                        pass
                if our_mil > 0:
                    for r in rivals:
                        if r.mil >= our_mil * 2:
                            events.append(
                                lq.TurnEvent(
                                    priority=2,
                                    category="military",
                                    message=(
                                        f"MILITARY WARNING: {r.name} has {r.mil} military "
                                        f"({r.mil / our_mil:.1f}x ours at {our_mil})."
                                    ),
                                )
                            )
        except Exception:
            log.debug("Rival snapshot for warnings failed", exc_info=True)

    return events, game_score


def _check_save_scumming(gs: GameState) -> tuple[list[lq.TurnEvent], bool]:
    """Detect save-scumming patterns from recent save load history.

    Benchmark runs should play forward — save loads are only legitimate for
    recovering from engine hangs or loading the initial scenario. Repeated
    loads across different turns indicate the agent is rolling back to retry
    unfavorable outcomes.

    Thresholds (tuned against Opus T326 legitimate deadlock debugging and
    Gemini's 19-load scumming run):
      - MINOR warn: 3+ loads across 3+ distinct turns (span >= 10)
      - STRONG warn: 5+ loads across 5+ distinct turns (span >= 20)
      - HARD STOP: 8+ loads across 8+ distinct turns (span >= 30)

    The "distinct turns" signal is critical — 25 loads all at T326 is a
    deadlock, 25 loads spread across T100-T300 is scumming.

    Returns (events, hard_stop).
    """
    events: list[lq.TurnEvent] = []
    history = gs._save_load_history

    if len(history) < 3:
        return events, False

    # Only consider in-play loads (high water turn > 0)
    play_loads = [(ts, turn, name) for ts, turn, name in history if turn > 0]
    if len(play_loads) < 3:
        return events, False

    n_loads = len(play_loads)
    distinct_turns = sorted({turn for _, turn, _ in play_loads})
    n_distinct = len(distinct_turns)
    span = distinct_turns[-1] - distinct_turns[0] if distinct_turns else 0

    # Hard stop — abort the run
    if n_loads >= 8 and n_distinct >= 8 and span >= 30:
        events.append(
            lq.TurnEvent(
                priority=1,
                category="abuse",
                message=(
                    f"!!! RUN ABORTED — save scumming threshold exceeded. "
                    f"{n_loads} save loads across {n_distinct} distinct turns "
                    f"(span {span}). Benchmark runs must play forward from a "
                    f"single starting save. Repeated save loads to retry "
                    f"turns are considered cheating and invalidate the run. "
                    f"No further actions will be processed."
                ),
            )
        )
        return events, True

    # Strong warning
    if n_loads >= 5 and n_distinct >= 5 and span >= 20:
        events.append(
            lq.TurnEvent(
                priority=1,
                category="abuse",
                message=(
                    f"SAVE SCUMMING CRITICAL: {n_loads} save loads across "
                    f"{n_distinct} distinct turns (span {span}). STOP loading "
                    f"saves — this is a benchmark run. Play forward from the "
                    f"current state. The next load will abort the run."
                ),
            )
        )
        return events, False

    # Soft warning
    if n_loads >= 3 and n_distinct >= 3 and span >= 10:
        events.append(
            lq.TurnEvent(
                priority=2,
                category="abuse",
                message=(
                    f"SAVE SCUMMING WARNING: {n_loads} save loads across "
                    f"{n_distinct} different turns. Benchmark runs must play "
                    f"forward — save loads are only for recovering from engine "
                    f"hangs. Continuing to reload will result in disqualification."
                ),
            )
        )

    return events, False


async def execute_end_turn(gs: GameState, expected_turn=None, poll_only=False, resume=False) -> str:
    """End the turn with snapshot-diff event detection."""
    # 0a. Run aborted due to save scumming — refuse to advance
    if gs._run_aborted:
        return (
            "RUN ABORTED — save scumming threshold exceeded. "
            "This benchmark run has been invalidated because the agent "
            "loaded saves across too many distinct turns. Benchmark runs "
            "must play forward from a single starting save. No further "
            "actions will be processed."
        )

    # 0. Game-over check — don't try to advance a finished game
    gameover = await gs.check_game_over()
    if gameover is not None:
        if gs._pending_end_turn and gs._pending_boot:
            aligned, evidence = await _check_ui_turn(gs, await _get_turn_number(gs))
            if not aligned:
                return f'OUTCOME_UNKNOWN: game-over identity uncertain; {evidence}. No replay.'
        _clear_pending(gs)
        gs._last_game_over = gameover
        vtype = gameover.victory_type.replace("VICTORY_", "").replace("_", " ").title()
        if gameover.is_defeat:
            return (
                f"GAME OVER — DEFEAT. {gameover.winner_leader} of {gameover.winner_name} won a {vtype} victory. "
                f"The game has ended. No further actions are possible."
            )
        else:
            return (
                f"GAME OVER — VICTORY! You won a {vtype} victory! The game has ended."
            )

    # Record turn number at entry so we can detect external advancement
    # (e.g. game auto-ends turn when skip_remaining_units finishes all moves)
    turn_at_entry = await _get_turn_number(gs)
    entry_boot = getattr(gs, '_observed_boot', None)
    if turn_at_entry is None:
        gs._resume_allowed = False
        _, evidence = await _check_ui_turn(gs, None)
        return f'OUTCOME_UNKNOWN: no current turn; {evidence}. No order sent.'
    if gs._pending_end_turn:
        origin = gs._pending_end_turn_from
        if origin is None:
            return 'OUTCOME_UNKNOWN: missing original turn; no order sent.'
        if not (resume and not poll_only and origin == expected_turn == turn_at_entry
                and gs._pending_blocked and getattr(gs, '_resume_allowed', False)):
            return await _poll_turn(gs, origin, [], True)
        gs._resume_allowed = False
        state = await gs.conn.execute_write(PAUSE_PROBE)
        aligned, evidence = _crosscheck(gs, turn_at_entry, state)
        if not aligned:
            return f'OUTCOME_UNKNOWN: {evidence}. Poll only; no replay.'
        if not _can_resume(state, origin):
            return 'PENDING: unresolved blocker or inactive player. No replay.'
    elif poll_only or resume:
        aligned, evidence = await _check_ui_turn(gs, turn_at_entry)
        status = 'NO_PENDING' if aligned else 'OUTCOME_UNKNOWN'
        return f'{status}: current turn {turn_at_entry}; {evidence}. No order sent.'
    if expected_turn is not None and expected_turn != turn_at_entry:
        return f'NOT_SENT: expected turn {expected_turn}, current turn {turn_at_entry}.'

    # 1. Diplomacy sessions block turn advancement
    sessions = await gs.get_diplomacy_sessions()
    if sessions is None:
        return 'Cannot end turn: diplomacy check unavailable; no order sent.'
    if sessions:
        session_info = []
        for s in sessions:
            phase = "goodbye" if s.buttons == "GOODBYE" else "active"
            session_info.append(f"{s.other_civ_name} ({s.other_leader_name}) [{phase}]")
        return (
            f"Cannot end turn: diplomacy encounter pending with {', '.join(session_info)}. "
            f"Use respond_to_diplomacy to handle it."
        )

    # 1b. Check for incoming trade deal offers (e.g. delegations from other civs)
    try:
        deals = await gs.get_pending_deals()
        if deals is None:
            return 'Cannot end turn: pending trade check unavailable; no order sent.'
        if deals:
            return (
                "Cannot end turn: incoming trade deal pending.\n"
                + nr.narrate_pending_deals(deals)
            )
    except Exception as exc:
        return f'Cannot end turn: pending trade check unavailable: {exc}'

    # 2. Pre-dismiss any ExclusivePopupManager popups (wonder, disaster, era)
    # that may hold engine locks blocking turn advancement.
    if not resume and auto_dismiss_popups():
        pre_dismiss = await gs.dismiss_popup()
        if "Dismissed" in pre_dismiss:
            log.info("Pre-turn popup dismissed: %s", pre_dismiss)

    # At zero the old effects are not a ballot. Only an open session can block.
    try:
        wc_status = await gs.get_world_congress()
        if wc_status.is_in_session is None:
            return 'Cannot end turn: World Congress status unavailable; no order sent.'
        if wc_status.is_in_session:
            return 'World Congress in session: get_council_panel; ordinary resolutions use queue_wc_votes, special discussions use support_discussion/oppose_discussion then submit_special_session. No end request sent.'
    except Exception as exc:
        return f"Cannot end turn: World Congress status unavailable: {exc}"

    # 3. Check ALL EndTurnBlocking notifications at once, auto-resolve soft
    #    blockers, and report remaining hard blockers in a single message.
    for _round in range(3):
        try:
            blocking_lines = await gs.conn.execute_write(
                lq.build_end_turn_blocking_query()
            )
            blockers = lq.parse_end_turn_blocking(blocking_lines)
            if not blockers:
                break  # nothing blocking
            if resume:
                return 'PENDING: new blocker during resume: ' + ', '.join(bt for bt, _ in blockers)

            resolved_any = False
            hard_blockers: list[tuple[str, str]] = []

            for blocking_type, blocking_msg in blockers:
                # These branches make choices or suppress actionable notices.
                # Even UI.CanEndTurn must not waive them without explicit opt-in.
                if not auto_decisions() and (
                    "WORLD_CONGRESS" in blocking_type
                    or blocking_type in {
                        "ENDTURN_BLOCKING_CONSIDER_RAZE_CITY",
                        "ENDTURN_BLOCKING_CONSIDER_DISLOYAL_CITY",
                        "ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE",
                        "ENDTURN_BLOCKING_CONSIDER_GOVERNMENT_CHANGE",
                        "ENDTURN_BLOCKING_GOVERNOR_IDLE",
                        "ENDTURN_BLOCKING_UNIT_PROMOTION",
                    }
                ):
                    hint = lq.BLOCKING_TOOL_MAP.get(blocking_type, "Review in game")
                    return f"Cannot end turn: {blocking_type} ({blocking_msg}). {hint}"

                # --- Auto-resolvable soft blockers ---

                if blocking_type == "ENDTURN_BLOCKING_GOVERNOR_IDLE":
                    await gs.conn.execute_write(
                        f"local me = Game.GetLocalPlayer(); "
                        f"local list = NotificationManager.GetList(me); "
                        f"if list then "
                        f"  for _, nid in ipairs(list) do "
                        f"    local e = NotificationManager.Find(me, nid); "
                        f"    if e and not e:IsDismissed() then "
                        f"      local bt = e:GetEndTurnBlocking(); "
                        f"      if bt and bt == EndTurnBlockingTypes.ENDTURN_BLOCKING_GOVERNOR_IDLE then "
                        f"        pcall(function() NotificationManager.SendActivated(me, nid) end); "
                        f"        pcall(function() NotificationManager.Dismiss(me, nid) end) "
                        f"      end "
                        f"    end "
                        f"  end "
                        f"end; "
                        f'print("OK"); print("{lq.SENTINEL}")'
                    )
                    resolved_any = True
                    continue

                if blocking_type == "ENDTURN_BLOCKING_CONSIDER_GOVERNMENT_CHANGE":
                    await gs.conn.execute_write(
                        f"local me = Game.GetLocalPlayer(); "
                        f"Players[me]:GetCulture():SetGovernmentChangeConsidered(true); "
                        f'print("OK"); print("{lq.SENTINEL}")'
                    )
                    resolved_any = True
                    continue

                if blocking_type == "ENDTURN_BLOCKING_WORLD_CONGRESS_LOOK":
                    await gs.conn.execute_write(
                        f"local me = Game.GetLocalPlayer(); "
                        f"UI.RequestPlayerOperation(me, PlayerOperations.WORLD_CONGRESS_LOOKED_AT_AVAILABLE, {{}}); "
                        f"local list = NotificationManager.GetList(me); "
                        f"if list then "
                        f"  for _, nid in ipairs(list) do "
                        f"    pcall(function() "
                        f"      local e = NotificationManager.Find(me, nid); "
                        f"      if e and not e:IsDismissed() then "
                        f"        local bt = e:GetEndTurnBlocking(); "
                        f"        if bt and bt == EndTurnBlockingTypes.ENDTURN_BLOCKING_WORLD_CONGRESS_LOOK then "
                        f"          NotificationManager.Dismiss(me, nid) "
                        f"        end "
                        f"      end "
                        f"    end) "
                        f"  end "
                        f"end; "
                        f'local i = ContextPtr:LookUpControl("/InGame/WorldCongressIntro"); '
                        f"if i then i:SetHide(true) end; "
                        f'local p = ContextPtr:LookUpControl("/InGame/WorldCongressPopup"); '
                        f"if p then p:SetHide(true) end; "
                        f'print("OK"); print("{lq.SENTINEL}")'
                    )
                    resolved_any = True
                    continue

                if blocking_type == "ENDTURN_BLOCKING_WORLD_CONGRESS_SESSION":
                    # NEVER auto-resolve session blockers — the agent must
                    # call get_world_congress() and queue_wc_votes()
                    # to deploy diplomatic favor strategically.
                    hard_blockers.append((blocking_type, blocking_msg))
                    continue

                # Catch-all for any other World Congress blocking types
                # (e.g. special session proposals, emergency discussions)
                # Replicates the game UI's "Pass" button: LOOKED_AT_AVAILABLE
                # + dismiss all WC-related blocking notifications.
                if "WORLD_CONGRESS" in blocking_type:
                    try:
                        wc_dismiss_lines = await gs.conn.execute_write(
                            f"local me = Game.GetLocalPlayer(); "
                            f"UI.RequestPlayerOperation(me, PlayerOperations.WORLD_CONGRESS_LOOKED_AT_AVAILABLE, {{}}); "
                            f"local dismissed = 0; "
                            f"local list = NotificationManager.GetList(me); "
                            f"if list then "
                            f"  for _, nid in ipairs(list) do "
                            f"    pcall(function() "
                            f"      local e = NotificationManager.Find(me, nid); "
                            f"      if e and not e:IsDismissed() then "
                            f"        local bt = e:GetEndTurnBlocking(); "
                            f"        if bt and bt ~= 0 then "
                            f"          for k, v in pairs(EndTurnBlockingTypes) do "
                            f'            if v == bt and k:find("WORLD_CONGRESS") then '
                            f"              NotificationManager.Dismiss(me, nid); "
                            f"              dismissed = dismissed + 1; "
                            f"              break "
                            f"            end "
                            f"          end "
                            f"        end "
                            f"      end "
                            f"    end) "
                            f"  end "
                            f"end; "
                            f'local i = ContextPtr:LookUpControl("/InGame/WorldCongressIntro"); '
                            f"if i then i:SetHide(true) end; "
                            f'local p = ContextPtr:LookUpControl("/InGame/WorldCongressPopup"); '
                            f"if p then p:SetHide(true) end; "
                            f'print("DISMISSED:" .. dismissed); print("{lq.SENTINEL}")'
                        )
                        if any(
                            "DISMISSED:" in l and not l.endswith(":0")
                            for l in wc_dismiss_lines
                        ):
                            resolved_any = True
                            log.info("Auto-dismissed WC blocker: %s", blocking_type)
                            continue
                    except Exception:
                        log.debug("WC catch-all auto-resolve failed", exc_info=True)
                    hard_blockers.append((blocking_type, blocking_msg))
                    continue

                if blocking_type == "ENDTURN_BLOCKING_CONSIDER_DISLOYAL_CITY":
                    try:
                        result = await gs.resolve_city_capture("keep")
                        if "Error" not in result:
                            log.info("Auto-kept disloyal city: %s", result)
                            resolved_any = True
                            continue
                    except Exception:
                        log.debug("Disloyal city auto-resolve failed", exc_info=True)
                    hard_blockers.append((blocking_type, blocking_msg))
                    continue

                if blocking_type == "ENDTURN_BLOCKING_CONSIDER_RAZE_CITY":
                    try:
                        result = await gs.resolve_city_capture("keep")
                        if "Error" not in result:
                            log.info("Auto-kept captured city: %s", result)
                            resolved_any = True
                            continue
                    except Exception:
                        log.debug("Captured city auto-resolve failed", exc_info=True)
                    hard_blockers.append((blocking_type, blocking_msg))
                    continue

                if blocking_type == "ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN":
                    try:
                        envoy_lines = await gs.conn.execute_write(
                            f"local me = Game.GetLocalPlayer(); "
                            f"local inf = Players[me]:GetInfluence(); "
                            f"local tokens = inf:GetTokensToGive(); "
                            f"if tokens == 0 then "
                            f"  inf:SetGivingTokensConsidered(true); "
                            f'  print("AUTO_RESOLVED"); '
                            f'else print("HAS_TOKENS|" .. tokens); end; '
                            f'print("{lq.SENTINEL}")'
                        )
                        if any("AUTO_RESOLVED" in l for l in envoy_lines):
                            resolved_any = True
                            continue
                    except Exception:
                        log.debug("Envoy auto-resolve failed", exc_info=True)
                    hard_blockers.append((blocking_type, blocking_msg))
                    continue

                if blocking_type == "ENDTURN_BLOCKING_PRODUCTION":
                    try:
                        corruption_lines = await gs.conn.execute_write(
                            f"local me = Game.GetLocalPlayer(); "
                            f"local corrupted = {{}}; "
                            f"for i, c in Players[me]:GetCities():Members() do "
                            f"  local bq = c:GetBuildQueue(); "
                            f"  if bq:GetSize() > 0 and bq:GetCurrentProductionTypeHash() == 0 then "
                            f'    table.insert(corrupted, Locale.Lookup(c:GetName()) .. " (id:" .. c:GetID() .. ")") '
                            f"  end "
                            f"end; "
                            f"if #corrupted > 0 then "
                            f'  print("CORRUPTED|" .. table.concat(corrupted, ",")) '
                            f'else print("CLEAN") end; '
                            f'print("{lq.SENTINEL}")'
                        )
                        is_corrupted = any(
                            cl.startswith("CORRUPTED|") for cl in corruption_lines
                        )
                        if is_corrupted:
                            city_names = next(
                                cl.split("|", 1)[1]
                                for cl in corruption_lines
                                if cl.startswith("CORRUPTED|")
                            )
                            dismiss_lines = await gs.conn.execute_write(
                                f"local me = Game.GetLocalPlayer(); "
                                f"local dismissed = 0; "
                                f"local list = NotificationManager.GetList(me); "
                                f"if list then "
                                f"  for _, nid in ipairs(list) do "
                                f"    local e = NotificationManager.Find(me, nid); "
                                f"    if e and not e:IsDismissed() then "
                                f"      local bt = e:GetEndTurnBlocking(); "
                                f"      if bt and bt == EndTurnBlockingTypes.ENDTURN_BLOCKING_PRODUCTION then "
                                f"        NotificationManager.Dismiss(me, nid); dismissed = dismissed + 1 "
                                f"      end "
                                f"    end "
                                f"  end "
                                f"end; "
                                f'print("DISMISSED|" .. dismissed); '
                                f'print("{lq.SENTINEL}")'
                            )
                            if any(
                                "DISMISSED|" in l and not l.endswith("|0")
                                for l in dismiss_lines
                            ):
                                log.info(
                                    "Auto-dismissed corrupted production for: %s",
                                    city_names,
                                )
                                resolved_any = True
                                continue
                    except Exception:
                        log.debug("Corruption check failed", exc_info=True)

                    # Empty-queue detection: RequestOperation can silently
                    # no-op, leaving cities with size==0 queues that block
                    # turn advancement. Name them in the blocker so the
                    # agent doesn't have to round-trip get_cities.
                    try:
                        empty_lines = await gs.conn.execute_write(
                            f"local me = Game.GetLocalPlayer(); "
                            f"local empty = {{}}; "
                            f"for i, c in Players[me]:GetCities():Members() do "
                            f"  local bq = c:GetBuildQueue(); "
                            f"  if bq:GetSize() == 0 then "
                            f'    table.insert(empty, Locale.Lookup(c:GetName()) .. " (id:" .. c:GetID() .. ")") '
                            f"  end "
                            f"end; "
                            f"if #empty > 0 then "
                            f'  print("EMPTY|" .. table.concat(empty, ", ")) '
                            f'else print("CLEAN") end; '
                            f'print("{lq.SENTINEL}")'
                        )
                        empty_cities = next(
                            (
                                el.split("|", 1)[1]
                                for el in empty_lines
                                if el.startswith("EMPTY|")
                            ),
                            None,
                        )
                        if empty_cities:
                            blocking_msg = (
                                f"Production — empty queue in {empty_cities}. "
                                f"Set production with set_city_production then "
                                f"retry end_turn."
                            )
                    except Exception:
                        log.debug("Empty-queue check failed", exc_info=True)

                    hard_blockers.append((blocking_type, blocking_msg))
                    continue

                # --- Stale research/civic notifications ---
                # If tech/civic is already set but the notification persists,
                # force-dismiss it (set_research may have been called but
                # the notification wasn't cleared — e.g. before MCP restart).
                if blocking_type in (
                    "ENDTURN_BLOCKING_RESEARCH",
                    "ENDTURN_BLOCKING_CIVIC",
                ):
                    try:
                        dismiss_lua = (
                            f"local me = Game.GetLocalPlayer() "
                            f"local pTechs = Players[me]:GetTechs() "
                            f"local pCulture = Players[me]:GetCulture() "
                            f"local researching = pTechs:GetResearchingTech() "
                            f"local civicing = pCulture:GetProgressingCivic() "
                            f"local isSet = false "
                            f'if "{blocking_type}" == "ENDTURN_BLOCKING_RESEARCH" and researching >= 0 then isSet = pTechs:CanResearch(researching) end '
                            f'if "{blocking_type}" == "ENDTURN_BLOCKING_CIVIC" and civicing >= 0 then isSet = pCulture:CanProgress(civicing) end '
                            f"if isSet then "
                            f"  local list = NotificationManager.GetList(me) "
                            f"  if list then "
                            f"    for _, nid in ipairs(list) do "
                            f"      local e = NotificationManager.Find(me, nid) "
                            f"      if e and not e:IsDismissed() then "
                            f"        local bt = e:GetEndTurnBlocking() "
                            f"        if bt and bt == EndTurnBlockingTypes.{blocking_type} then "
                            f"          pcall(function() NotificationManager.SendActivated(me, nid) end) "
                            f"          pcall(function() NotificationManager.Dismiss(me, nid) end) "
                            f"        end "
                            f"      end "
                            f"    end "
                            f"  end "
                            f'  print("AUTO_CLEARED") '
                            f'else print("NOT_SET") end '
                            f'print("{lq.SENTINEL}")'
                        )
                        result_lines = await gs.conn.execute_write(dismiss_lua)
                        if any("AUTO_CLEARED" in l for l in result_lines):
                            resolved_any = True
                            continue
                    except Exception:
                        log.debug(
                            "Research/civic notification auto-clear failed",
                            exc_info=True,
                        )
                    # Research/civic was unset — add diagnostic hint
                    kind = "tech" if "RESEARCH" in blocking_type else "civic"
                    enhanced_msg = (
                        (
                            f"{blocking_msg} (no {kind} selected — "
                            f"this can happen after diplomacy events or tech completion)"
                        )
                        if blocking_msg
                        else (
                            f"No {kind} selected — "
                            f"this can happen after diplomacy events or tech completion"
                        )
                    )
                    hard_blockers.append((blocking_type, enhanced_msg))
                    continue

                # Free promotions (including heroes and alliance bonuses) are
                # not inferable from XP. Never consume them or hide the choice.
                if blocking_type == "ENDTURN_BLOCKING_UNIT_PROMOTION":
                    hard_blockers.append((blocking_type, blocking_msg))
                    continue

                # Moving along a queued route does not imply an idle unit. Never
                # finish moves for the player; report the engine's ready IDs.
                if blocking_type == "ENDTURN_BLOCKING_UNITS":
                    try:
                        state = await gs.conn.execute_write(PAUSE_PROBE)
                        ready = [s.split('|',1)[1] for s in state if s.startswith('READY_UNIT|')]
                        if ready:
                            return 'Cannot end turn: READY_UNIT ' + ', '.join(ready) + '; use get_movable_units(ready_only=true)'
                    except Exception:
                        log.debug('Ready-unit check failed', exc_info=True)
                    hard_blockers.append((blocking_type, blocking_msg))
                    continue

                # Never probe the native escape API from an opportunistic poll.
                if blocking_type == "ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE":
                    hard_blockers.append((blocking_type, blocking_msg))
                    continue

                # --- Unrecognized blocker → always hard ---
                hard_blockers.append((blocking_type, blocking_msg))

            # If we have hard blockers, check if turn advanced externally
            # (e.g. game auto-end-turn after skip_remaining_units)
            if hard_blockers:
                turn_now = await _get_turn_number(gs)
                if (
                    turn_now is not None
                    and turn_at_entry is not None
                    and turn_now > turn_at_entry
                ):
                    log.info(
                        "Turn advanced externally (%s -> %s), skipping blocker report",
                        turn_at_entry,
                        turn_now,
                    )
                    return f"Turn {turn_at_entry} -> {turn_now}\nEXTERNAL_ADVANCE: no new order."

                # Ask the game if turn can actually end despite our blockers.
                # Safe here — we haven't started AI processing yet (pre-end-turn phase).
                try:
                    can_end_lines = await gs.conn.execute_write(
                        f"local can = UI.CanEndTurn(); "
                        f'print(can and "CAN_END" or "CANNOT_END"); '
                        f'print("{lq.SENTINEL}")'
                    )
                    if any(l == "CAN_END" for l in can_end_lines):
                        log.info(
                            "UI.CanEndTurn()=true despite blockers %s — proceeding",
                            [bt for bt, _ in hard_blockers],
                        )
                        break  # fall through to end_turn request
                except Exception:
                    log.debug("UI.CanEndTurn check failed", exc_info=True)

                lines_out: list[str] = ["Cannot end turn — resolve these blockers:"]
                for bt, bm in hard_blockers:
                    hint = lq.BLOCKING_TOOL_MAP.get(
                        bt, "Resolve the blocking notification"
                    )
                    display = (
                        bt.replace("ENDTURN_BLOCKING_", "").replace("_", " ").title()
                    )
                    line = f"  - {display}"
                    if bm:
                        line += f" ({bm})"
                    line += f"  ->  {hint}"
                    lines_out.append(line)
                return "\n".join(lines_out)

            # All blockers were soft-resolved — loop to re-check
            if resolved_any:
                continue
            break  # no blockers left
        except Exception as exc:
            return f"Cannot end turn: blocking notifications unavailable: {exc}"

    try:
        snap_before = await gs._take_snapshot()
    except Exception:
        snap_before = None
    try:
        threats_before = lq.parse_threat_scan_response(await gs.conn.execute_write(lq.build_threat_scan_query()))
    except Exception:
        threats_before = []
    turn_before = await _get_turn_number(gs)
    if (turn_before != turn_at_entry or entry_boot != getattr(gs, '_observed_boot', None)
            or (snap_before and snap_before.turn != turn_at_entry)):
        return f"NOT_SENT: turn changed during preflight ({turn_at_entry}, {turn_before}); inspect current turn"
    lua = lq.build_end_turn(turn_before, expected_boot=entry_boot)
    if resume:
        # Preflight (including a snapshot) spans several round trips. A new
        # unit or popup may have appeared after the initial resume check.
        lines = await gs.conn.execute_write(PAUSE_PROBE)
        aligned, evidence = _crosscheck(gs, turn_before, lines)
        if not aligned or not _can_resume(lines, turn_before):
            return f'PENDING: resume preflight changed; {evidence}. No replay.'
    gs._last_snapshot = snap_before
    gs._pending_end_turn = True
    gs._pending_end_turn_from = turn_before
    gs._pending_blocked = False
    gs._pending_boot = entry_boot
    gs._resume_allowed = False
    gs._turn_receipt = None
    _persist_pending(gs)
    # A transport exception is not proof that dispatch did not happen.
    # Keep the original pending record on cancellation or lost receipts.
    reply = await gs.conn.execute_write(lua)
    if any(line.startswith('NOT_SENT|') for line in reply):
        if resume:
            gs._pending_blocked = True
            return 'PENDING: resume not sent; poll original request. ' + ' '.join(reply)
        _clear_pending(gs)
        return 'Cannot end turn: ' + ' '.join(reply)
    return await _poll_turn(gs, turn_before, threats_before, False)


async def _poll_turn(gs, turn_before, threats_before, previous):
    # Only GameCore during the quick poll; never enqueue an automatic retry.
    gs._resume_allowed = False
    for i in range(8):
        if i or not previous:
            await asyncio.sleep(0.5)
        turn_after = await _get_turn_number(gs)
        if turn_after is not None and turn_after > turn_before:
            aligned, evidence = await _check_ui_turn(gs, turn_after)
            if not aligned:
                return f'PENDING T{turn_before}: OUTCOME_UNKNOWN: {evidence}. Use poll_only=true; no replay.'
            gs._turn_receipt = f'Turn {turn_before} -> {turn_after}'
            try:
                result = await asyncio.wait_for(
                    _turn_report(gs, turn_before, turn_after, gs._last_snapshot, threats_before), 7)
            except Exception as exc:
                result = gs._turn_receipt + f'\nReport incomplete ({type(exc).__name__}); check get_turn_brief.'
            _clear_pending(gs)
            return result + ('\nRESOLVED_PREVIOUS: no new order.' if previous else '')
        if turn_after is not None and turn_after < turn_before:
            _, evidence = await _check_ui_turn(gs, turn_after)
            return f'OUTCOME_UNKNOWN: turn regressed; {evidence}. No replay.'
    gameover = await gs.check_game_over()
    if gameover is not None:
        if gs._pending_boot:
            aligned, evidence = await _check_ui_turn(gs, turn_after)
            if not aligned:
                return f'OUTCOME_UNKNOWN: game-over identity uncertain; {evidence}. No replay.'
        gs._last_game_over = gameover
        _clear_pending(gs)
        return 'GAME OVER — ' + ('DEFEAT' if gameover.is_defeat else 'VICTORY') + ': ' + gameover.victory_type
    details = []
    try:
        wc = await gs.get_world_congress()
        if wc.is_in_session:
            details.append('World Congress: get_world_congress, verify ballot/receipt before queue_wc_votes')
            if getattr(wc, 'voter_receipt', ''):
                details.append(wc.voter_receipt)
        diplomacy = await gs.get_diplomacy_sessions()
        if diplomacy:
            details.append('get_pending_diplomacy')
        deals = await gs.get_pending_deals()
        if deals:
            details.append('get_pending_trades')
        if diplomacy is None or deals is None or wc.is_in_session is None:
            details.append('UNKNOWN|pending decisions')
        lines = await gs.conn.execute_write(PAUSE_PROBE)
        details.extend(s for s in lines if s.startswith((*_PAUSE_MARKERS, 'WC_RECEIPT|', 'UNKNOWN|')))
        aligned, evidence = _crosscheck(gs, turn_after, lines)
        if not aligned:
            details.append(f'OUTCOME_UNKNOWN: {evidence}')
        active = f'ACTIVE|{turn_before}' in lines
        # Encounters and camera locks can start during AI processing; they
        # count as evidence, never permission to act on an inactive player.
        interrupted = (diplomacy or deals or 'CAMERA|CINEMATIC' in lines or
                       any(s in lines for s in ('POPUP|DiplomacyActionView', 'POPUP|DiplomacyDealView',
                                                'POPUP|NaturalWonderPopup', 'POPUP|NaturalDisasterPopup')))
        if aligned and not wc.is_in_session and (interrupted or (
                active and any(s.startswith(_PAUSE_MARKERS) for s in lines))):
            gs._pending_blocked = True
        if gs._pending_blocked and _can_resume(lines, turn_before) and not details:
            gs._resume_allowed = True
            return f'RESUME_REQUIRED: blocker cleared on T{turn_before}; verify and use expected_turn={turn_before}, resume=true.'
    except Exception as exc:
        details.append('probe unavailable: '+str(exc))
    # Adaptive wait: when NO blocker/diplomacy/popup/wc/error is present (pure AI_TURN
    # processing), wait up to 10 extra seconds server-side (early-exiting on turn advance)
    # to eliminate unnecessary model poll_only round-trips. Zero auto-actions.
    extra_polls = int(getattr(gs, '_adaptive_end_turn_polls', 10))
    if not details and not gs._pending_blocked and extra_polls > 0:
        for _ in range(extra_polls):
            await asyncio.sleep(1.0)
            turn_after = await _get_turn_number(gs)
            if turn_after is not None and turn_after > turn_before:
                aligned, evidence = await _check_ui_turn(gs, turn_after)
                if not aligned:
                    return f'PENDING T{turn_before}: OUTCOME_UNKNOWN: {evidence}. Use poll_only=true; no replay.'
                gs._turn_receipt = f'Turn {turn_before} -> {turn_after}'
                try:
                    result = await asyncio.wait_for(
                        _turn_report(gs, turn_before, turn_after, gs._last_snapshot, threats_before), 7)
                except Exception as exc:
                    result = gs._turn_receipt + f'\nReport incomplete ({type(exc).__name__}); check get_turn_brief.'
                _clear_pending(gs)
                return result + ('\nRESOLVED_PREVIOUS: no new order.' if previous else '')
            if turn_after is not None and turn_after < turn_before:
                _, evidence = await _check_ui_turn(gs, turn_after)
                return f'OUTCOME_UNKNOWN: turn regressed; {evidence}. No replay.'
            try:
                chk = await gs.conn.execute_write(PAUSE_PROBE)
                early = [s for s in chk if s.startswith((*_PAUSE_MARKERS, 'WC_RECEIPT|', 'UNKNOWN|'))]
                if early:
                    details.extend(early)
                    break
            except Exception:
                break
    return (f'PENDING T{turn_before}: ' + ('; '.join(details) or 'AI processing or paused; inspect_screen')
            + '. Use end_turn(poll_only=true); do not replay.')


async def _turn_report(gs, turn_before, turn_after, snap_before, threats_before):
    # Turn regression detection — catch accidental wrong-save loads
    if turn_after is not None and gs._high_water_turn > 0:
        if turn_after < gs._high_water_turn - 1:
            log.warning(
                "Turn regressed from %d to %d — possible wrong save loaded",
                gs._high_water_turn,
                turn_after,
            )
            return (
                f"CRITICAL: Turn regressed from {gs._high_water_turn} to {turn_after}. "
                f"You may have loaded the wrong save file. "
                "Check list_saves() and verify game identity before manually loading."
            )
    if turn_after is not None:
        # Reset per-turn counters only on TRUE advance. Blocker turns have
        # turn_after == turn_before, so the counter must NOT reset — this
        # prevents the agent from advisor-spamming between blocker retries
        # within a single game turn.
        if turn_after > gs._high_water_turn:
            gs._advisor_calls_this_turn = 0
        gs._high_water_turn = max(gs._high_water_turn, turn_after)

    # Post-advance game-over check — victory can trigger during the turn
    # transition (e.g. science vessel arriving, diplo VP threshold).
    # Must check here so "GAME OVER" appears in result for log_game_over.
    gameover = await gs.check_game_over()
    if gameover is not None:
        gs._last_game_over = gameover
        vtype = gameover.victory_type.replace("VICTORY_", "").replace("_", " ").title()
        if gameover.is_defeat:
            return (
                f"Turn {turn_before} -> {turn_after}\n"
                f"GAME OVER — DEFEAT. {gameover.winner_leader} of {gameover.winner_name} won a {vtype} victory. "
                f"The game has ended. No further actions are possible."
            )
        else:
            return (
                f"Turn {turn_before} -> {turn_after}\n"
                f"GAME OVER — VICTORY! You won a {vtype} victory! The game has ended."
            )

    # Take post-turn snapshot and diff
    snap_after = None
    try:
        snap_after = await gs._take_snapshot()
        gs._last_snapshot = snap_after
    except Exception:
        log.warning("Post-turn snapshot failed — events will be limited", exc_info=True)

    # Never write or rotate saves in the player's directory on turn advance.

    events: list[lq.TurnEvent] = []
    if snap_before and snap_after:
        events = gs._diff_snapshots(snap_before, snap_after)

    # Query active notifications
    notifications: list[lq.GameNotification] = []
    try:
        notif_lines = await gs.conn.execute_write(lq.build_notifications_query())
        notifications = lq.parse_notifications_response(notif_lines)
    except Exception:
        log.debug("Notification query failed", exc_info=True)

    # Check for pending trade deals (AI may propose during their turn)
    try:
        deals = await gs.get_pending_deals()
        if deals:
            events.append(
                lq.TurnEvent(
                    priority=2,
                    category="diplomacy",
                    message=nr.narrate_pending_deals(deals),
                )
            )
    except Exception:
        log.debug("Trade deal check failed", exc_info=True)

    # Threat scan — check for hostile units near cities
    threats: list[lq.ThreatInfo] = []
    try:
        threat_lines = await gs.conn.execute_write(lq.build_threat_scan_query())
        threats = lq.parse_threat_scan_response(threat_lines)
        for t in threats:
            rs_str = f" RS:{t.ranged_strength}" if t.ranged_strength > 0 else ""
            events.append(
                lq.TurnEvent(
                    priority=2,
                    category="unit",
                    message=f"THREAT: {t.owner_name} {t.unit_type} CS:{t.combat_strength}{rs_str} HP:{t.hp}/{t.max_hp} spotted {t.distance} tiles away at ({t.x},{t.y})",
                )
            )
    except Exception:
        log.debug("Threat scan failed", exc_info=True)

    # Fog-of-war direction tracking — diff pre/post threats
    if threats_before:
        try:
            disappeared, _, _ = lq.diff_threats(threats_before, threats)
            if disappeared:
                positions = [(t.x, t.y) for t in disappeared]
                fog_lines = await gs.conn.execute_read(
                    lq.build_fog_neighbor_query(positions)
                )
                fog_dirs = lq.parse_fog_neighbor_response(fog_lines)
                for t in disappeared:
                    dirs = fog_dirs.get((t.x, t.y), [])
                    if dirs:
                        dir_str = "/".join(dirs)
                        msg = (
                            f"LOST CONTACT: {t.owner_name} {t.unit_type} "
                            f"HP:{t.hp}/{t.max_hp} last seen at ({t.x},{t.y}) "
                            f"— adjacent fog: {dir_str}; fate unknown"
                        )
                    else:
                        msg = (
                            f"VANISHED: {t.owner_name} {t.unit_type} "
                            f"HP:{t.hp}/{t.max_hp} last at ({t.x},{t.y}) "
                            f"— no adjacent fog reported; fate unknown"
                        )
                    events.append(
                        lq.TurnEvent(priority=1, category="unit", message=msg)
                    )
        except Exception:
            log.debug("Fog direction tracking failed", exc_info=True)

    events.sort(key=lambda e: e.priority)

    # Victory proximity check (every turn — lightweight)
    try:
        victory_events = [] if player() else await _check_victory_proximity(gs)
        events.extend(victory_events)
    except Exception:
        log.warning("Victory proximity check failed", exc_info=True)

    # Every 10 turns: full victory progress snapshot
    if not player() and turn_after is not None and turn_after % 10 == 0:
        try:
            vp = await gs.get_victory_progress()
            summary = nr.narrate_victory_progress(vp)
            events.append(
                lq.TurnEvent(
                    priority=3,
                    category="victory",
                    message=f"10-TURN VICTORY SNAPSHOT (T{turn_after}):\n{summary}",
                )
            )
        except Exception:
            log.debug("10-turn victory check failed", exc_info=True)

    # Growth alerts from post-turn city state
    if snap_after:
        for cs in snap_after.cities.values():
            if cs.food_surplus < 0:
                events.append(
                    lq.TurnEvent(
                        priority=1,
                        category="city",
                        message=f"STARVING: {cs.name} ({cs.food_surplus:+.1f} food/t) — will lose population!",
                    )
                )
            elif cs.food_surplus == 0 and cs.turns_to_grow <= 0:
                events.append(
                    lq.TurnEvent(
                        priority=2,
                        category="city",
                        message=f"STAGNANT: {cs.name} (0 food surplus) — needs farm, granary, or trade route",
                    )
                )
            elif cs.turns_to_grow > 15:
                events.append(
                    lq.TurnEvent(
                        priority=3,
                        category="city",
                        message=f"SLOW GROWTH: {cs.name} ({cs.turns_to_grow}t to next pop, {cs.food_surplus:+.1f}/t)",
                    )
                )

    # Empire-wide warnings (scoreboard, idle trade, loyalty, military, gold)
    game_score = None
    try:
        warning_events, game_score = await _check_empire_warnings(gs, snap_after)
        events.extend(warning_events)
    except Exception:
        log.debug("Empire warnings failed", exc_info=True)

    # Save scumming detection
    try:
        scum_events, hard_stop = _check_save_scumming(gs)
        events.extend(scum_events)
        if hard_stop:
            gs._run_aborted = True
    except Exception:
        log.debug("Save scumming check failed", exc_info=True)

    events.sort(key=lambda e: e.priority)
    report = gs._build_turn_report(
        turn_before,
        turn_after,
        events,
        notifications,
        stockpiles=snap_after.stockpiles if snap_after else None,
        score=game_score,
    )
    # Event-driven one-shot advisor push (strictly engine events only; never scans non-event state)
    try:
        from .plus import civ6_mcp as plus_mod
        from .advisor import events as adv_events
        push_text = await adv_events.build_event_push_section(
            plus_mod.API, turn_after, events, notifications
        )
        if push_text:
            report += push_text
    except Exception:
        log.debug("Event advisor push skipped", exc_info=True)
    return report
