"""Notifications domain — Lua builders and parsers."""

from __future__ import annotations

import re

from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua.models import GameNotification


def build_end_turn_blocking_query() -> str:
    """Check for ALL EndTurnBlocking notifications (InGame context).

    Iterates every notification and emits a BLOCKING| line for each unique
    blocking type found.  This lets the caller see everything that needs
    resolving in a single round-trip instead of peeling one blocker at a time.
    """
    return """
local me = Game.GetLocalPlayer()
local list = NotificationManager.GetList(me)
local seen = {}
local found = 0
if list then
    for _, nid in ipairs(list) do
        local entry = NotificationManager.Find(me, nid)
        if entry and not entry:IsDismissed() then
            local bt = entry:GetEndTurnBlocking()
            if bt and bt ~= 0 then
                local typeName = "UNKNOWN"
                for k, v in pairs(EndTurnBlockingTypes) do
                    if v == bt then typeName = k; break end
                end
                if not seen[typeName] then
                    seen[typeName] = true
                    local msg = (entry:GetMessage() or ""):gsub("|", "/")
                    print("BLOCKING|" .. typeName .. "|" .. msg)
                    found = found + 1
                end
            end
        end
    end
end
if found == 0 then print("NONE") end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_end_turn(expected_turn: int | None = None, *, expected_boot: str | None = None) -> str:
    guard = ''
    if expected_turn is not None:
        if type(expected_turn) is not int or expected_turn < 0:
            raise ValueError('Invalid turn')
        guard = f"""
local id=Game.GetLocalPlayer()
local p=Players[id]
if Game.GetCurrentGameTurn() ~= {expected_turn} or not p or not p:IsTurnActive()
   or not p:IsHuman() or not UI.CanEndTurn() then
    print("NOT_SENT|turn changed, inactive player or UI blocked; check get_movable_units(ready_only=true), inspect_screen and get_notifications")
    print("{SENTINEL}")
    return
end
"""
    if expected_boot is not None:
        if not re.fullmatch(r'[a-f0-9]{24}|-', expected_boot):
            raise ValueError('Invalid boot')
        guard += f"""
local ok,boot=pcall(function() return GameConfiguration.GetValue('CIV6_PLUS_BOOT') end)
if not ok or tostring(boot or '-') ~= '{expected_boot}' then
    print('NOT_SENT|WORLD_CHANGED or boot unavailable')
    print('{SENTINEL}')
    return
end
local known,clearCamera=pcall(function()
    local mode=UI.GetInterfaceMode()
    return mode~=nil and InterfaceModeTypes.CINEMATIC~=nil and mode~=InterfaceModeTypes.CINEMATIC
end)
if not known or not clearCamera then
    print('NOT_SENT|cinematic camera or unknown interface mode; call dismiss_popup() then inspect get_pending_decisions() before retrying')
    print('{SENTINEL}')
    return
end
"""
    # UI.CanEndTurn can be true while a corporation naming dialog holds
    # the engine event lock. Check inside the same InGame call as dispatch,
    # even when automatic popup dismissal is off. Never name or close here.
    return guard + """
local checked, hidden = pcall(function()
    local c = ContextPtr:LookUpControl('/InGame/CreateCorporationPopup')
    if not c then return true end  -- DLC not loaded
    return c:IsHidden()
end)
if not checked or type(hidden) ~= 'boolean' then
    print('NOT_SENT|CreateCorporationPopup status unknown; check get_pending_decisions')
    print("{SENTINEL}")
    return
end
if not hidden then
    print('NOT_SENT|CreateCorporationPopup open; verify name, use dismiss_popup after naming, then check get_pending_decisions')
    print("{SENTINEL}")
    return
end
UI.RequestAction(ActionTypes.ACTION_ENDTURN)
print("OK:TURN_ENDED")
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_notifications_query() -> str:
    """Query NotificationManager for active notifications (InGame context)."""
    return """
local me = Game.GetLocalPlayer()
local nm = NotificationManager
local list = nm.GetList(me)
local total = 0
local emitted = 0
if list then
    total = #list
    for _, nID in ipairs(list) do
        pcall(function()
            local entry = nm.Find(me, nID)
            if entry and not entry:IsDismissed() then
                local typeName = entry:GetTypeName() or "UNKNOWN"
                local msg = (entry:GetMessage() or ""):gsub("|", "/")
                if typeName:find("WONDER") then
                    pcall(function()
                        local wx, wy = entry:GetLocation()
                        if wx and wx >= 0 then
                            local wPlot = Map.GetPlot(wx, wy)
                            if wPlot then
                                local wOwner = wPlot:GetOwner()
                                if wOwner and wOwner >= 0 and PlayerConfigurations[wOwner] then
                                    local civShort = Locale.Lookup(PlayerConfigurations[wOwner]:GetCivilizationShortDescription())
                                    if civShort then msg = msg .. " [" .. civShort .. "]" end
                                end
                                local dt = wPlot:GetDistrictType()
                                if dt and dt >= 0 and GameInfo.Districts[dt] then
                                    local dName = Locale.Lookup(GameInfo.Districts[dt].Name)
                                    if dName then msg = msg .. " (" .. dName .. ")" end
                                end
                            end
                        end
                    end)
                end
                local turn = entry:GetAddedTurn() or -1
                local x, y = -1, -1
                pcall(function() x, y = entry:GetLocation() end)
                if x == nil then x = -1 end
                if y == nil then y = -1 end
                print("NOTIF|" .. typeName .. "|" .. msg .. "|" .. turn .. "|" .. x .. "," .. y)
                emitted = emitted + 1
            end
        end)
    end
end
print("TOTAL|" .. total .. "|" .. emitted)
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def parse_notifications_response(lines: list[str]) -> list[GameNotification]:
    """Parse NOTIF| lines from build_notifications_query."""
    notifs = []
    for line in lines:
        if not line.startswith("NOTIF|"):
            continue
        parts = line.split("|")
        if len(parts) < 5:
            continue
        x_str, y_str = parts[4].split(",")
        type_name = parts[1]
        is_action = any(kw in type_name.upper() for kw in _ACTION_KEYWORDS)
        hint = NOTIFICATION_TOOL_MAP.get(type_name)
        notifs.append(
            GameNotification(
                type_name=type_name,
                message=parts[2],
                turn=int(parts[3]),
                x=int(x_str),
                y=int(y_str),
                is_action_required=is_action,
                resolution_hint=hint,
            )
        )
    return notifs


def parse_end_turn_blocking(lines: list[str]) -> list[tuple[str, str]]:
    """Parse blocking query response.

    Returns a list of (blocking_type, message) tuples — one per unique blocker.
    Empty list means no blockers.
    """
    blockers: list[tuple[str, str]] = []
    for line in lines:
        if line == "NONE":
            return []
        if line.startswith("BLOCKING|"):
            parts = line.split("|")
            blocking_type = parts[1] if len(parts) > 1 else "UNKNOWN"
            msg = parts[2] if len(parts) > 2 else ""
            blockers.append((blocking_type, msg))
    return blockers


NOTIFICATION_TOOL_MAP: dict[str, str] = {
    "NOTIFICATION_CHOOSE_TECH": "set_research(tech_or_civic=..., category='tech')",
    "NOTIFICATION_CHOOSE_CIVIC": "set_research(tech_or_civic=..., category='civic')",
    "NOTIFICATION_CHOOSE_CITY_PRODUCTION": "set_city_production(city_id=..., item_type=..., item_name=...)",
    "NOTIFICATION_FILL_CIVIC_SLOT": "get_policies() then set_policies(assignments='...')",
    "NOTIFICATION_CONSIDER_GOVERNMENT_CHANGE": "get_policies() then set_policies()",
    "NOTIFICATION_CHOOSE_PANTHEON": "get_pantheon_beliefs() then choose_pantheon(belief_type=...)",
    "NOTIFICATION_CHOOSE_RELIGION": "get_religion_beliefs() then found_religion(religion_type=..., follower_belief=..., founder_belief=...)",
    "NOTIFICATION_CHOOSE_BELIEF": "get_pending_decisions: add_belief for an existing religion; found_religion only for founding",
    "NOTIFICATION_DIPLOMACY_SESSION": "get_pending_diplomacy() then respond_to_diplomacy()",
    "NOTIFICATION_UNIT_PROMOTION_AVAILABLE": "get_unit_promotions(unit_id=...) then promote_unit()",
    "NOTIFICATION_CLAIM_GREAT_PERSON": "get_great_people() then recruit_great_person(individual_id=...) or patronize_great_person(individual_id=...) or reject_great_person(individual_id=...)",
    "NOTIFICATION_GIVE_INFLUENCE_TOKEN": "get_city_states() then send_envoy(player_id=...)",
    "NOTIFICATION_GOVERNOR_APPOINTMENT_AVAILABLE": "get_governors() then appoint_governor()",
    "NOTIFICATION_GOVERNOR_PROMOTION_AVAILABLE": "get_governors() / get_secret_societies() then promote_governor()",
    "NOTIFICATION_COMMEMORATION_AVAILABLE": "get_dedications() then choose_dedication(dedication_index=...)",
    "NOTIFICATION_WORLD_CONGRESS_BLOCKING": "get_world_congress() then queue_wc_votes()",
    "NOTIFICATION_WORLD_CONGRESS_RESULTS": "get_world_congress() (review results)",
    "NOTIFICATION_WORLD_CONGRESS_SPECIAL_SESSION_BLOCKING": "get_council_panel() then support_discussion/oppose_discussion; explicit submit_special_session",
    "NOTIFICATION_COMMAND_UNITS": "Units have moves remaining — move them or use skip_remaining_units()",
}


_ACTION_KEYWORDS = (
    "CHOOSE",
    "FILL",
    "CONSIDER",
    "GOVERNOR",
    "PANTHEON",
    "PROMOTION",
    "CLAIM",
    "INFLUENCE_TOKEN",
    "COMMEMORATION",
    "WORLD_CONGRESS",
    "ESCAPE",
)


BLOCKING_TOOL_MAP: dict[str, str] = {
    "ENDTURN_BLOCKING_GOVERNOR_APPOINTMENT": "Use get_governors() then appoint_governor()",
    "ENDTURN_BLOCKING_GOVERNOR_IDLE": "Assign idle governor via assign_governor(), or if no city assignment is needed (e.g. Secret Society) clear with preview_play_action(action='review_notification', notification_id=..., blocking='ENDTURN_BLOCKING_GOVERNOR_IDLE') after reading get_pending_decisions()",
    "ENDTURN_BLOCKING_UNIT_PROMOTION": "Use get_unit_promotions(unit_id=...) then promote_unit()",
    "ENDTURN_BLOCKING_FILL_CIVIC_SLOT": "Use get_policies() then set_policies()",
    "ENDTURN_BLOCKING_PRODUCTION": "Use set_city_production()",
    "ENDTURN_BLOCKING_RESEARCH": "Use set_research()",
    "ENDTURN_BLOCKING_CIVIC": "Use set_research(category='civic')",
    "ENDTURN_BLOCKING_UNITS": "Move or skip remaining units",
    "ENDTURN_BLOCKING_PANTHEON": "Use get_pantheon_beliefs() then choose_pantheon(belief_type=...)",
    "ENDTURN_BLOCKING_STACKED_UNITS": "Move units — cannot stack military units",
    "ENDTURN_BLOCKING_CONSIDER_GOVERNMENT_CHANGE": "Change government/policies or clear with preview_play_action(action='review_notification', notification_id=..., blocking='ENDTURN_BLOCKING_CONSIDER_GOVERNMENT_CHANGE') after reading get_pending_decisions()",
    "ENDTURN_BLOCKING_COMMEMORATION_AVAILABLE": "Use get_dedications() then choose_dedication(dedication_index=...)",
    "ENDTURN_BLOCKING_WORLD_CONGRESS_SESSION": "Check get_council_panel: stage 1 queue_wc_votes; stage 2 discussion orders. Check receipts before proceeding.",
    "ENDTURN_BLOCKING_WORLD_CONGRESS_LOOK": "Read get_world_congress, then review_notification with the matching notification_id",
    "ENDTURN_BLOCKING_WORLD_CONGRESS_SPECIAL_SESSION": "Inspect get_council_panel, support_discussion/oppose_discussion, then submit_special_session explicitly",
    "ENDTURN_BLOCKING_CONSIDER_RAZE_CITY": "Use city_action(city_id=..., action='keep') or 'raze'/'liberate'",
    "ENDTURN_BLOCKING_CONSIDER_DISLOYAL_CITY": "Use city_action(city_id=..., action='keep') or 'reject'",
    "ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN": "Use get_city_states() then send_envoy(player_id=...), or clear with preview_play_action(action='review_notification', notification_id=..., blocking='ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN') to bank envoys",
    "ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE": "Use preview_play_action with spy_escape and the blocking notification ID",
}
