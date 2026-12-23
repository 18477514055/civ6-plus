"""Espionage domain — Lua builders and parsers for spy operations."""

from __future__ import annotations

from civ_mcp.lua._helpers import SENTINEL, _bail, _bail_lua, _int, _lua_owned_unit
from civ_mcp.lua.models import SpyInfo

# Spy mission name -> GameInfo.UnitOperations row type.
# Hashes are NOT hardcoded: each builder resolves `GameInfo.UnitOperations[type].Hash`
# at runtime in Lua, so the operation table of the active ruleset/DLC decides what
# exists (Expansion2 adds FOMENT_UNREST / BREACH_DAM; a missing row is reported as
# unavailable instead of sending a stale hash).
# Official row types: Base/Assets/Gameplay/Data/UnitOperations.xml:46-55,105-114
# (SPY_* and UnitOperations additions in Expansion1/Expansion2).
_SPY_OP_TYPES: dict[str, str] = {
    "TRAVEL": "UNITOPERATION_SPY_TRAVEL_NEW_CITY",
    "COUNTERSPY": "UNITOPERATION_SPY_COUNTERSPY",
    "GAIN_SOURCES": "UNITOPERATION_SPY_GAIN_SOURCES",
    "SIPHON_FUNDS": "UNITOPERATION_SPY_SIPHON_FUNDS",
    "STEAL_TECH_BOOST": "UNITOPERATION_SPY_STEAL_TECH_BOOST",
    "SABOTAGE_PRODUCTION": "UNITOPERATION_SPY_SABOTAGE_PRODUCTION",
    "GREAT_WORK_HEIST": "UNITOPERATION_SPY_GREAT_WORK_HEIST",
    "RECRUIT_PARTISANS": "UNITOPERATION_SPY_RECRUIT_PARTISANS",
    "NEUTRALIZE_GOVERNOR": "UNITOPERATION_SPY_NEUTRALIZE_GOVERNOR",
    "FABRICATE_SCANDAL": "UNITOPERATION_SPY_FABRICATE_SCANDAL",
    "LISTENING_POST": "UNITOPERATION_SPY_LISTENING_POST",
    "DISRUPT_ROCKETRY": "UNITOPERATION_SPY_DISRUPT_ROCKETRY",
    "FOMENT_UNREST": "UNITOPERATION_SPY_FOMENT_UNREST",
    "BREACH_DAM": "UNITOPERATION_SPY_BREACH_DAM",
}

# Mission names accepted by spy_action (TRAVEL is routed separately).
SPY_MISSIONS = tuple(name for name in _SPY_OP_TYPES if name != "TRAVEL")

_RANK_NAMES = {1: "Recruit", 2: "Agent", 3: "Special Agent", 4: "Senior Agent"}


def build_get_spies_query() -> str:
    """InGame context: list all spy units with rank, position, city, and available ops."""
    # Lua resolves each op hash dynamically from GameInfo.UnitOperations.
    op_entries = ", ".join(
        f'{{name="{name}", row="{row}"}}' for name, row in _SPY_OP_TYPES.items()
    )
    sentinel = SENTINEL
    return f"""
local me = Game.GetLocalPlayer()
local SPY_OPS = {{{op_entries}}}
local function spyOpHash(rowName)
    local row = GameInfo.UnitOperations[rowName]
    return row and row.Hash or nil
end
for i, u in Players[me]:GetUnits():Members() do
    local entry = GameInfo.Units[u:GetType()]
    if entry and entry.UnitType == "UNIT_SPY" then
        local ok_spy, err_spy = pcall(function()
            local x, y = u:GetX(), u:GetY()
            local name = Locale.Lookup(u:GetName())
            local uid = u:GetID()
            local rank = 1
            local xp = 0
            local exp = u:GetExperience()
            if exp then
                local ok_r, lv = pcall(function() return exp:GetLevel() end)
                if ok_r and lv then rank = lv end
                local ok_x, ep = pcall(function() return exp:GetExperiencePoints() end)
                if ok_x and ep then xp = ep end
            end
            local moves = u:GetMovesRemaining()
            local cityName = "none"
            local cityOwner = -1
            local opStr = ""
            local currentOp = "none"
            local status = "idle"
            if x == -9999 then
                status = "in_transit"
            else
                local pCity = CityManager.GetCityAt(x, y)
                if pCity then
                    cityName = Locale.Lookup(pCity:GetName())
                    cityOwner = pCity:GetOwner()
                end
                local params = {{[UnitOperationTypes.PARAM_X0]=x, [UnitOperationTypes.PARAM_Y0]=y}}
                local availOps = {{}}
                for _, op in ipairs(SPY_OPS) do
                    local opHash = spyOpHash(op.row)
                    if opHash ~= nil then
                        local ok, can = pcall(function() return UnitManager.CanStartOperation(u, opHash, nil, params) end)
                        if ok and can then
                            table.insert(availOps, op.name)
                        end
                    end
                end
                opStr = table.concat(availOps, ",")
                local ok_op, opIdx = pcall(function() return u:GetSpyOperation() end)
                if ok_op and opIdx and opIdx >= 0 then
                    for _, op in ipairs(SPY_OPS) do
                        local opRow = GameInfo.UnitOperations[op.row]
                        if opRow and opRow.Index == opIdx then
                            currentOp = op.name
                            break
                        end
                    end
                    if currentOp == "none" then currentOp = "unknown" end
                    status = "on_mission"
                end
            end
            print(uid.."|"..name.."|"..x.."|"..y.."|"..rank.."|"..xp.."|"..moves.."|"..cityName.."|"..cityOwner.."|"..opStr.."|"..currentOp.."|"..status)
        end)
        if not ok_spy then
            print("0|ERROR_SPY|0|0|1|0|0|none|-1||none|idle")
        end
    end
end
print("{sentinel}")
"""


def parse_spies_response(lines: list[str]) -> list[SpyInfo]:
    """Parse pipe-delimited spy rows into SpyInfo list."""
    spies = []
    for line in lines:
        if not line or line == SENTINEL:
            continue
        parts = line.split("|")
        if len(parts) < 10:
            continue
        try:
            uid = int(parts[0])
            name = parts[1]
            x = int(parts[2])
            y = int(parts[3])
            rank = int(parts[4])
            xp = int(parts[5])
            moves = _int(parts[6])
            city_name = parts[7]
            city_owner = int(parts[8])
            ops_str = parts[9].strip()
            available_ops = [op for op in ops_str.split(",") if op]
            current_mission = parts[10].strip() if len(parts) > 10 else "none"
            status_str = parts[11].strip() if len(parts) > 11 else "idle"
            is_escaping = status_str == "escaping"
            spies.append(
                SpyInfo(
                    unit_id=uid,
                    unit_index=uid % 65536,
                    name=name,
                    x=x,
                    y=y,
                    rank=rank,
                    xp=xp,
                    moves=moves,
                    city_name=city_name,
                    city_owner=city_owner,
                    available_ops=available_ops,
                    current_mission=current_mission,
                    is_escaping=is_escaping,
                    status=status_str,
                )
            )
        except (ValueError, IndexError):
            continue
    return spies


def build_spy_travel(unit_index: int, target_x: int, target_y: int) -> str:
    """InGame context: send spy to a target city tile.

    Valid targets: own cities and city-states. Allied civ cities return ERR:CANNOT_TRAVEL.
    Travel is queued end-of-turn — spy does not immediately appear at destination.
    Operation hash is resolved from GameInfo.UnitOperations at runtime.
    """
    row_type = _SPY_OP_TYPES["TRAVEL"]
    sentinel = SENTINEL
    # Build the Lua error message expression without backslash escapes in f-strings
    err_lua = (
        '"ERR:CANNOT_TRAVEL|Cannot send spy to (" .. '
        f"{target_x} .. ',' .. {target_y} .. "
        '"). Allied civ cities are not valid; only own cities and city-states."'
    )
    return " ".join(
        [
            _lua_owned_unit(unit_index),
            "local entry = GameInfo.Units[unit:GetType()]",
            f'if not entry or entry.UnitType ~= "UNIT_SPY" then {_bail("ERR:NOT_A_SPY")} end',
            f'local opRow = GameInfo.UnitOperations["{row_type}"]',
            f'if opRow == nil or opRow.Hash == nil then {_bail("ERR:OP_UNAVAILABLE|TRAVEL is not present in this ruleset")} end',
            "local travelHash = opRow.Hash",
            f"local params = {{[UnitOperationTypes.PARAM_X0]={target_x}, [UnitOperationTypes.PARAM_Y0]={target_y}}}",
            f"local ok, can = pcall(function() return UnitManager.CanStartOperation(unit, travelHash, nil, params) end)",
            f"if not ok or not can then",
            f"  {_bail_lua(err_lua)}",
            "end",
            f"UnitManager.RequestOperation(unit, travelHash, params)",
            f'print("OK:SPY_TRAVEL|Spy en route to ({target_x},{target_y}). Travel completes at end of turn.")',
            f'print("{sentinel}")',
        ]
    )


def build_spy_mission(
    unit_index: int, mission_type: str, target_x: int, target_y: int
) -> str:
    """InGame context: launch a spy mission at a target city tile.

    Offensive missions (anything except COUNTERSPY) require the spy to be physically
    IN the target city. CanStartOperation will return false until arrival.
    The operation hash is resolved at runtime from GameInfo.UnitOperations; a
    mission whose row is absent from the active ruleset is reported unavailable.
    """
    mt = mission_type.strip().upper()
    row_type = _SPY_OP_TYPES.get(mt)
    sentinel = SENTINEL
    if row_type is None or mt == "TRAVEL":
        valid = ", ".join(SPY_MISSIONS)
        # Escape the mission_type for Lua string embedding
        safe_mission = (
            mission_type.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
        )
        return " ".join(
            [
                f'print("ERR:UNKNOWN_MISSION|Unknown mission type {safe_mission}. Valid missions: {valid}")',
                f'print("{sentinel}")',
            ]
        )
    err_lua = (
        f'"ERR:CANNOT_MISSION|{mt} not available at (" .. '
        f"{target_x} .. ',' .. {target_y} .. "
        '"). Spy must be in the target city first (use spy_action travel)."'
    )
    return " ".join(
        [
            _lua_owned_unit(unit_index),
            "local entry = GameInfo.Units[unit:GetType()]",
            f'if not entry or entry.UnitType ~= "UNIT_SPY" then {_bail("ERR:NOT_A_SPY")} end',
            f'local opRow = GameInfo.UnitOperations["{row_type}"]',
            f'if opRow == nil or opRow.Hash == nil then print("ERR:MISSION_UNAVAILABLE|{mt} is not present in the current ruleset/DLC"); print("{sentinel}"); return end',
            "local opHash = opRow.Hash",
            f"local params = {{[UnitOperationTypes.PARAM_X0]={target_x}, [UnitOperationTypes.PARAM_Y0]={target_y}}}",
            f"local ok, can = pcall(function() return UnitManager.CanStartOperation(unit, opHash, nil, params) end)",
            f"if not ok or not can then",
            f"  {_bail_lua(err_lua)}",
            "end",
            f"UnitManager.RequestOperation(unit, opHash, params)",
            f'print("OK:SPY_MISSION|{mt} mission launched at ({target_x},{target_y}).")',
            f'print("{sentinel}")',
        ]
    )


# ---------------------------------------------------------------------------
# Escape route resolution
# ---------------------------------------------------------------------------

# District priority for escape: fastest travel time first.
# City Center is always available (every city has one) so it's the fallback.
_ESCAPE_DISTRICTS = [
    "DISTRICT_AERODROME",
    "DISTRICT_HARBOR",
    "DISTRICT_COMMERCIAL_HUB",
    "DISTRICT_CITY_CENTER",
]


def build_spy_escape_route() -> str:
    """InGame context: auto-resolve spy escape by choosing the fastest available district.

    Uses the same API as the game's EspionageEscape.lua popup:
    - GetNextEscapingSpyID() to find the caught spy
    - HasDistrict() to check which escape routes are available
    - SET_ESCAPE_ROUTE PlayerOperation to choose the district
    """
    sentinel = SENTINEL
    # Build Lua table of districts to try in priority order
    district_checks = []
    for dist in _ESCAPE_DISTRICTS:
        if dist == "DISTRICT_CITY_CENTER":
            # City Center is always available — no HasDistrict check needed
            district_checks.append(
                f"if not chosen then "
                f'  chosen = GameInfo.Districts["{dist}"]; '
                f'  chosenName = "{dist}" '
                f"end"
            )
        else:
            district_checks.append(
                f"if not chosen and city:GetDistricts():HasDistrict("
                f'GameInfo.Districts["{dist}"].Index, true, true) then '
                f'  chosen = GameInfo.Districts["{dist}"]; '
                f'  chosenName = "{dist}" '
                f"end"
            )
    checks_lua = " ".join(district_checks)

    # WARNING: GetNextEscapingSpyID() causes native ACCESS_VIOLATION crashes
    # in some game states. Only call it here where it's essential (escape blocker
    # is active, so the game expects this call). Never call it speculatively.
    return (
        f"local me = Game.GetLocalPlayer() "
        f"local pDiplo = Players[me]:GetDiplomacy() "
        f"local ok_esc, spyID = pcall(function() return pDiplo:GetNextEscapingSpyID() end) "
        f"if not ok_esc or spyID == nil or spyID < 0 then "
        f'  print("NO_ESCAPING_SPY") print("{sentinel}") do return end '
        f"end "
        f"local spy = Players[me]:GetUnits():FindID(spyID) "
        f"if not spy then "
        f'  print("ERR:SPY_NOT_FOUND") print("{sentinel}") do return end '
        f"end "
        f"local city = Cities.GetPlotPurchaseCity(spy:GetX(), spy:GetY()) "
        f"if not city then "
        f'  print("ERR:NO_CITY") print("{sentinel}") do return end '
        f"end "
        f"local chosen = nil "
        f"local chosenName = nil "
        f"{checks_lua} "
        f"if not chosen then "
        f'  print("ERR:NO_DISTRICT") print("{sentinel}") do return end '
        f"end "
        f"local params = {{}} "
        f"params[PlayerOperations.PARAM_DISTRICT_TYPE] = chosen.Index "
        f"UI.RequestPlayerOperation(me, PlayerOperations.SET_ESCAPE_ROUTE, params) "
        f'local popup = ContextPtr:LookUpControl("/InGame/EspionageEscape") '
        f"if popup then popup:SetHide(true) end "
        f'print("OK:ESCAPE_ROUTE|" .. Locale.Lookup(spy:GetName()) .. " escaping via " .. chosenName) '
        f'print("{sentinel}")'
    )
