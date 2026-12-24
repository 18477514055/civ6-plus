"""World Congress domain — Lua builders and parsers.

Safety contract (world-congress voting regressions):

* The query renders the local player (id 0) as its own civilization, never as an
  "Unmet Player" (``Diplomacy:HasMet(localPlayer)`` is false for yourself; the
  game's own World Congress UI compares against the local player id first).
* For non-``PlayerType`` resolutions, ``PossibleTargets`` holds raw game values
  (usually LOC keys such as ``LOC_DISTRICT_CAMPUS_NAME``), not UI dropdown
  numbers.  The query emits that RAW value as the canonical target token and the
  vote handler resolves it to the 0-based ``PARAM_RESOLUTION_SELECTION`` index
  only after a unique match and a bounds check.
* ``queue_wc_votes`` registers a one-shot ``Events.WorldCongressStage1`` handler.
  If the session is already open, the event has already fired and is not
  replayed for a late registration; the registration catches up once by calling
  the handler directly for the living local human player whenever the session is
  open with resolutions.  ``IsTurnActive()`` is NOT required to vote; it is only
  required for the optional same-turn ``ACTION_ENDTURN`` resume.
* An explicit ballot is all-or-nothing: it must cover every current resolution
  exactly once, each with its exact vote count.  Missing/extra/unknown/duplicate
  entries, an unresolved or ambiguous target, a vote count above ``MaxVotes``, a
  missing cost entry, or insufficient favor abort the WHOLE ballot before any
  vote operation is requested.  There is no silent downgrade to fewer votes,
  option A, or target 0.
* A successful submission is recorded under a session key ``me:turn:hashes``.
  Re-registering or re-triggering for the same key never votes or submits again.
* A single-send lock (``__civmcp_wc_send_lock``) is claimed for the session key
  BEFORE the first vote operation is dispatched.  If an exception interrupts the
  dispatch loop half-way, the lock stays set and the same session can never be
  replayed to resend the already-sent prefix.
* Each registered ballot is bound to the game turn in which it was queued
  (``__civmcp_wc_target_turn``).  A handler that survives into a later turn is
  stale and aborts instead of auto-voting in an unrelated later meeting.
* ``projectedFavorAfter`` in receipts is only ``favorBefore - totalCost`` (the
  planned cumulative cost), not a read-back of the real post-vote favor.
* Only when the local player is the active human player (``IsTurnActive()``) and
  it is still the same game turn, the same call requests ``ACTION_ENDTURN``
  exactly once per session key to resume turn processing after a successful
  submission.  Voting itself does NOT require ``IsTurnActive()``: a blocking
  World Congress popup may leave the local player non-active while the ballot
  still waits for them.  On failure, across turns, or when the local player is
  not active, no ``ACTION_ENDTURN`` is requested.
"""

from __future__ import annotations

from civ_mcp.automation_policy import auto_decisions
from civ_mcp.lua.models import CongressProposal, CongressResolution, WorldCongressStatus
from civ_mcp.lua._helpers import SENTINEL


def _lua_string(value: int | str) -> str:
    """Encode a Python int as a Lua number, or a str as a Lua short-string literal."""
    if isinstance(value, int):
        return str(value)
    out = ['"']
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif code < 32 or code == 127:
            out.append(f"\\{code:03d}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def build_world_congress_query() -> str:
    """Get World Congress status, resolutions, and proposals (InGame context)."""
    lua = r"""
local me = Game.GetLocalPlayer()
local wc = Game.GetWorldCongress()
if not wc then print("ERR:NO_WORLD_CONGRESS|World Congress not available yet"); print("@@SENTINEL@@"); return end
local pDiplo = Players[me] and Players[me]:GetDiplomacy() or nil

local function cleanup(s)
    if s == nil then return "" end
    local v = tostring(s)
    v = v:gsub("|", "/"):gsub("~", "-"):gsub("\r", " "):gsub("\n", " ")
    return v
end

-- Canonical target token.  Must normalise exactly like the handler's normToken().
local function token(v)
    if v == nil then return "" end
    local s = tostring(v)
    s = s:gsub("|", "/"):gsub("~", "-"):gsub(":", ";"):gsub("\r", " "):gsub("\n", " ")
    return s
end

-- Same visibility rule as the game's own World Congress UI: the local player is
-- always visible, even though Diplomacy:HasMet(localPlayer) is false for yourself.
-- Also treat pid 0 as your own slot (local player 0 is self on this machine).
local function playerName(pid)
    if type(pid) ~= "number" then return "Unknown" end
    local cfg = PlayerConfigurations[pid]
    if not cfg then return "Unknown" end
    local visible = (pid == me)
    if not visible and pDiplo then
        local ok, met = pcall(function() return pDiplo:HasMet(pid) end)
        visible = ok and met and true or false
    end
    if not visible then return "Unmet Player" end
    local ok, nm = pcall(function() return Locale.Lookup(cfg:GetCivilizationShortDescription()) end)
    if ok and nm ~= nil and tostring(nm) ~= "" then return cleanup(nm) end
    local ok2, raw = pcall(function() return cfg:GetCivilizationShortDescription() end)
    if ok2 and raw ~= nil and tostring(raw) ~= "" then return cleanup(raw) end
    return "Player " .. tostring(pid)
end

local inSession = wc:IsInSession()
local function read(fn)
    local ok, value = pcall(fn)
    if ok then return value end
    return nil
end
local function text(key)
    if key == nil then return '' end
    return cleanup(read(function() return Locale.Lookup(key) end) or key)
end
local stage = inSession and 'unknown' or 'between_sessions'
local segment = read(function() return Game.GetCurrentTurnSegment() end)
if segment ~= nil then
    if segment == read(function() return DB.MakeHash('TURNSEG_WORLDCONGRESS_2') end) then stage='special_session'
    elseif segment == read(function() return DB.MakeHash('TURNSEG_WORLDCONGRESS_1') end) then stage='normal_session'
    elseif segment == read(function() return DB.MakeHash('TURNSEG_WORLDCONGRESS_RESOLUTION') end) then stage='resolution' end
end
local meeting = wc:GetMeetingStatus()
local turnsLeft = -1
if meeting and meeting.TurnsLeft ~= nil then turnsLeft = meeting.TurnsLeft end
local favor = Players[me]:GetFavor()
local costs = wc:GetVotesandFavorCost(me)
local maxVotes = (costs and tonumber(costs.MaxVotes)) or 0
local costStr = ""
for i = 0, maxVotes - 1 do
    if type(costs[i]) ~= 'number' then break end
    if i > 0 then costStr = costStr .. "," end
    local c = costs and costs[i]
    costStr = costStr .. tostring(c or 0)
end
print("WC_STATUS|" .. tostring(inSession) .. "|" .. tostring(turnsLeft) .. "|" .. tostring(favor) .. "|" .. tostring(maxVotes) .. "|" .. costStr .. '|' .. stage)
local ress = wc:GetResolutions(me)
if ress and not (inSession and (stage=='special_session' or stage=='resolution')) then
    for _, res in ipairs(ress) do
        local rType = res.Type
        local gRes = nil
        for row in GameInfo.Resolutions() do
            if row.Hash == rType then gRes = row end
        end
        local typeName = gRes and gRes.ResolutionType or ("HASH_" .. tostring(rType))
        local name = gRes and Locale.Lookup(gRes.Name) or "Unknown"
        local targetKind = gRes and (gRes.TargetKind or "") or ""
        local effectA = gRes and gRes.Effect1Description and Locale.Lookup(gRes.Effect1Description) or ""
        local effectB = gRes and gRes.Effect2Description and Locale.Lookup(gRes.Effect2Description) or ""
        local isPassed = "0"
        local winner = -1
        local chosen = ""
        if not inSession then
            if res.ChosenOption ~= nil or res.ChosenLabel ~= nil then isPassed = "1" end
            winner = res.Winner or -1
            if res.ChosenThing ~= nil then
                if res.TargetType == "PlayerType" then
                    local pid = tonumber(res.ChosenThing)
                    if pid ~= nil then chosen = playerName(pid)
                    else chosen = cleanup(res.ChosenThing) end
                else
                    -- Non-player targets are raw values (LOC keys); display the localized
                    -- text when available, otherwise keep the raw value visible.
                    local rawChosen = tostring(res.ChosenThing)
                    local ok, resolved = pcall(Locale.Lookup, rawChosen)
                    if ok and resolved ~= nil and tostring(resolved) ~= "" then chosen = cleanup(resolved)
                    else chosen = cleanup(rawChosen) end
                end
            end
        end
        local targets = ""
        if res.PossibleTargets then
            local isPlayerType = (res.TargetType == "PlayerType")
            for ti, tgt in ipairs(res.PossibleTargets) do
                if ti > 1 then targets = targets .. "~" end
                local tToken = ""
                local tName = ""
                if isPlayerType then
                    local pid = tonumber(tgt)
                    if pid ~= nil then
                        tToken = token(pid)
                        tName = playerName(pid)
                    else
                        tToken = token(tgt)
                        tName = "Unknown"
                    end
                else
                    -- Non-PlayerType PossibleTargets hold raw unlocalized values (e.g.
                    -- "LOC_DISTRICT_CAMPUS_NAME"), NOT the UI dropdown's 1-based order.
                    -- Emit the RAW value as the canonical token the handler expects; its
                    -- 0-based game index is derived and validated inside the handler.
                    tToken = token(tgt)
                    local rawTgt = tostring(tgt)
                    local ok, resolved = pcall(Locale.Lookup, rawTgt)
                    if ok and resolved ~= nil and tostring(resolved) ~= "" then tName = cleanup(resolved)
                    else tName = cleanup(rawTgt) end
                end
                targets = targets .. tToken .. ":" .. tName
            end
        end
        effectA = cleanup(effectA)
        effectB = cleanup(effectB)
        name = cleanup(name)
        chosen = cleanup(chosen)
        targetKind = cleanup(targetKind)
        typeName = cleanup(typeName)
        print("WC_RES|" .. rType .. "|" .. typeName .. "|" .. name .. "|" .. targetKind .. "|" .. effectA .. "|" .. effectB .. "|" .. isPassed .. "|" .. winner .. "|" .. chosen .. "|" .. targets .. '|' .. cleanup(res.ChosenLabel) .. '|' .. text(res.ChosenOption))
    end
end
if inSession then
    -- GetProposals(me) returns { Proposals = {...}, ... }; accept a bare array too.
    local propsRaw = read(function() return wc:GetProposals(me) end)
    local props = propsRaw
    if type(propsRaw) == "table" and propsRaw.Proposals ~= nil then props = propsRaw.Proposals end
    if props then
        local rows = {}
        for _, group in pairs(props) do
            if type(group)=='table' and type(group.ProposalsOfType)=='table' then
                for _,prop in pairs(group.ProposalsOfType) do
                    if type(prop)=='table' then rows[#rows+1]=prop end
                end
            elseif type(group)=='table' and (group.Sender or group.SenderID) then rows[#rows+1]=group end
        end
        for _, prop in ipairs(rows) do
            local sid = prop.SenderID
            if sid == nil then sid = prop.Sender end
            if sid == nil then sid = -1 end
            local tid = prop.TargetID
            if tid == nil then tid = prop.Target end
            if tid == nil then tid = -1 end
            local pType = prop.Type
            if pType == nil then pType = '' end
            local sName = playerName(tonumber(sid) or -1)
            local tName = playerName(tonumber(tid) or -1)
            local desc = ""
            if prop.Description ~= nil then
                local ok, v = pcall(Locale.Lookup, prop.Description, playerName(tonumber(tid) or -1))
                if ok and v ~= nil then desc = tostring(v) else desc = tostring(prop.Description) end
            end
            desc = cleanup(desc)
            sName = cleanup(sName)
            tName = cleanup(tName)
            print("WC_PROP|" .. tostring(sid) .. "|" .. sName .. "|" .. tostring(tid) .. "|" .. tName .. "|" .. tostring(pType) .. "|" .. desc .. '|' .. cleanup(prop.TypeName))
        end
    end
end
-- WorldCongressPopup.lua:1821-1957 (last results) vs 2012-2028 (active
-- effects). Do not merge by hash: a later meeting can repeat a resolution.
local review = read(function() return wc:GetReview(me) end)
if type(review)=='table' and type(review.Resolutions)=='table' then
    for _, row in pairs(review.Resolutions) do
        if type(row)=='table' and row.Type~=nil then
            local a,b,valid,own=0,0,false,'unknown'
            if type(row.PlayerSelections)=='table' then
                valid=next(row.PlayerSelections)~=nil
                for _,v in pairs(row.PlayerSelections) do
                    if type(v)~='table' or type(v.Votes)~='number' or (v.OptionChosen~=1 and v.OptionChosen~=2) then
                        valid=false
                    else
                        if v.OptionChosen==1 then a=a+v.Votes else b=b+v.Votes end
                        if tonumber(v.PlayerID)==me then
                            own=(v.OptionChosen==1 and 'A' or 'B')..' x'..v.Votes..' target='..token(v.ResolutionTarget or '?')
                        end
                    end
                end
            end
            local total=valid and ('A='..a..', B='..b..(a==b and ' (tie)' or '')) or 'unknown'
            print('WC_REVIEW|'..cleanup(row.Type)..'|'..own..'|'..total..'|'..cleanup(row.ChosenLabel)..'|'..token(row.ChosenThing)..'|'..text(row.ChosenOption))
        end
    end
else print('WC_REVIEW_UNKNOWN') end
-- WorldRankings_Expansion2.lua:67,773. Never infer points from a vote match.
local points=read(function() return Players[me]:GetStats():GetDiplomaticVictoryPoints() end)
local sources=read(function() return Players[me]:GetStats():GetDiplomaticVictoryPointsTooltip() end)
print('WC_POINTS|'..cleanup(points)..'|'..cleanup(sources))
print("@@SENTINEL@@")
"""
    return lua.replace("@@SENTINEL@@", SENTINEL)


def _to_int(value: str, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_world_congress_response(lines: list[str]) -> WorldCongressStatus:
    """Parse WC_STATUS / WC_RES / WC_PROP lines into WorldCongressStatus."""
    status = WorldCongressStatus(
        is_in_session=False,
        turns_until_next=-1,
        favor=0,
        max_votes=5,
        favor_costs=[],
        resolutions=[],
        proposals=[],
    )
    for line in lines:
        if line.startswith("WC_STATUS|"):
            parts = line.split("|")
            if len(parts) < 5:
                continue
            status.is_in_session = parts[1] == "true"
            status.turns_until_next = _to_int(parts[2], -1)
            status.favor = _to_int(parts[3], 0)
            status.max_votes = _to_int(parts[4], 5)
            if len(parts) > 6:
                status.stage = parts[6]
            if len(parts) > 5 and parts[5]:
                status.favor_costs = [
                    _to_int(x, 0) for x in parts[5].split(",") if x.strip() != ""
                ]
        elif line.startswith("WC_RES|"):
            parts = line.split("|")
            if len(parts) < 10:
                continue
            targets = (
                [t for t in parts[10].split("~") if t != ""]
                if len(parts) > 10 and parts[10]
                else []
            )
            status.resolutions.append(
                CongressResolution(
                    resolution_type=parts[2],
                    resolution_hash=_to_int(parts[1], 0),
                    name=parts[3],
                    target_kind=parts[4],
                    effect_a=parts[5],
                    effect_b=parts[6],
                    possible_targets=targets,
                    is_passed=parts[7] == "1",
                    winner=_to_int(parts[8], -1),
                    chosen_thing=parts[9],
                    chosen_label=parts[11] if len(parts)>11 else '',
                    chosen_effect=parts[12] if len(parts)>12 else '',
                )
            )
        elif line == 'WC_REVIEW_UNKNOWN':
            status.review_lines.append('Last meeting review unavailable.')
        elif line.startswith('WC_REVIEW|'):
            parts = line.split('|')
            if len(parts) == 7:
                _, key, own, totals, outcome, target, effect = parts
                note = ""
                if own and target and "target=" in own:
                    own_target = own.split("target=", 1)[1].strip()
                    if own_target and own_target != target:
                        note = " (note: within the winning option, votes are tallied per target; another target won the plurality)"
                status.review_lines.append(
                    f"Last review {key}: our recorded vote={own}; totals {totals}; "
                    f"outcome={outcome or '?'} target={target or '?'}; {effect or 'effect unknown'}{note}"
                )
        elif line.startswith('WC_POINTS|'):
            parts = line.split('|')
            if len(parts) == 3:
                status.review_lines.append(
                    f"Diplomatic VP now={parts[1] or '?'}; sources (all): {parts[2] or 'unknown'}"
                )
        elif line.startswith("WC_PROP|"):
            parts = line.split("|")
            if len(parts) < 6:
                continue
            status.proposals.append(
                CongressProposal(
                    sender_id=_to_int(parts[1], -1),
                    sender_name=parts[2],
                    target_id=_to_int(parts[3], -1),
                    target_name=parts[4],
                    proposal_type=_to_int(parts[5]) if parts[5].lstrip('-').isdigit() else None,
                    description=parts[6] if len(parts) > 6 else "",
                    type_name=parts[7] if len(parts) > 7 else "",
                )
            )
    return status


def build_congress_vote(
    resolution_hash: int, option: int, target_index: int, num_votes: int
) -> str:
    """Vote on one World Congress resolution (InGame context).

    option: 1=A, 2=B
    target_index: 0-based index into PossibleTargets (validated against bounds)
    num_votes: exact total votes for this resolution; validated against MaxVotes
        and the cumulative favor cost before anything is requested.

    Refuses (ERR:...) when the World Congress is not in session, the resolution
    is not on the current ballot, the target index is out of range, the vote
    count exceeds MaxVotes, the cost table entry is missing, or favor is
    insufficient.  Never casts a partial or substituted vote.
    """
    if type(resolution_hash) is not int:
        raise ValueError("resolution_hash must be an int")
    if type(option) is not int or option not in (1, 2):
        raise ValueError("option must be 1 (A) or 2 (B)")
    if type(target_index) is not int:
        raise ValueError("target_index must be an int (0-based)")
    if type(num_votes) is not int or num_votes < 1:
        raise ValueError("num_votes must be a positive int")

    lua = r"""
local me = Game.GetLocalPlayer()
local wc = Game.GetWorldCongress()
if not wc then print("ERR:NO_WORLD_CONGRESS|World Congress not available"); print("@@SENTINEL@@"); return end
if not wc:IsInSession() then print("ERR:NOT_IN_SESSION|World Congress is not in session; no vote sent"); print("@@SENTINEL@@"); return end
if not Players[me] or not Players[me]:IsHuman() or not Players[me]:IsAlive() then print('ERR:NOT_LOCAL_HUMAN'); print('@@SENTINEL@@'); return end
if Game.GetCurrentTurnSegment and DB and DB.MakeHash and Game.GetCurrentTurnSegment()~=DB.MakeHash('TURNSEG_WORLDCONGRESS_1') then
    print('ERR:NOT_NORMAL_SESSION'); print('@@SENTINEL@@'); return
end

local resHash = @@HASH@@
local option = @@OPTION@@
local targetIndex = @@TARGET@@
local numVotes = @@VOTES@@

local function refuse(reason, detail)
    local msg = "ERR:WC_VOTE_REFUSED|reason=" .. tostring(reason)
    if detail ~= nil and tostring(detail) ~= "" then msg = msg .. "|detail=" .. tostring(detail) end
    print(msg)
end

local ress = wc:GetResolutions(me)
local found = nil
if ress then
    for _, res in ipairs(ress) do
        if tonumber(res.Type) == resHash then found = res end
    end
end
if not found then refuse("UNKNOWN_RESOLUTION", "hash=" .. tostring(resHash)); print("@@SENTINEL@@"); return end

local targets = found.PossibleTargets
local nTargets = 0
if type(targets) == "table" then
    for i, _ in ipairs(targets) do nTargets = i end
end
if nTargets == 0 then refuse("NO_POSSIBLE_TARGETS", "hash=" .. tostring(resHash)); print("@@SENTINEL@@"); return end
if type(targetIndex) ~= "number" or targetIndex < 0 or targetIndex >= nTargets or targetIndex ~= math.floor(targetIndex) then
    refuse("TARGET_OUT_OF_RANGE", "index=" .. tostring(targetIndex) .. "|count=" .. tostring(nTargets)); print("@@SENTINEL@@"); return
end

local costs = wc:GetVotesandFavorCost(me)
local maxV = (costs and tonumber(costs.MaxVotes)) or 5
if numVotes > maxV then
    refuse("VOTES_EXCEED_MAX", "votes=" .. tostring(numVotes) .. "|max=" .. tostring(maxV)); print("@@SENTINEL@@"); return
end
local cost = costs and costs[numVotes - 1]
if type(cost) ~= "number" or cost < 0 then
    refuse("COST_UNAVAILABLE", "votes=" .. tostring(numVotes)); print("@@SENTINEL@@"); return
end
local favor = Players[me]:GetFavor()
if cost > favor then
    refuse("INSUFFICIENT_FAVOR", "needed=" .. tostring(cost) .. "|available=" .. tostring(favor)); print("@@SENTINEL@@"); return
end

local kParams = {}
kParams[PlayerOperations.PARAM_RESOLUTION_TYPE] = resHash
kParams[PlayerOperations.PARAM_WORLD_CONGRESS_VOTES] = numVotes
kParams[PlayerOperations.PARAM_RESOLUTION_OPTION] = option
kParams[PlayerOperations.PARAM_RESOLUTION_SELECTION] = targetIndex
UI.RequestPlayerOperation(me, PlayerOperations.WORLD_CONGRESS_RESOLUTION_VOTE, kParams)
print("OK:VOTED|res:" .. tostring(resHash) .. "|option:" .. tostring(option) .. "|target:" .. tostring(targetIndex) .. "|votes:" .. tostring(numVotes) .. "|cost:" .. tostring(cost))
print("@@SENTINEL@@")
"""
    return (
        lua.replace("@@SENTINEL@@", SENTINEL)
        .replace("@@HASH@@", str(resolution_hash))
        .replace("@@OPTION@@", str(option))
        .replace("@@TARGET@@", str(target_index))
        .replace("@@VOTES@@", str(num_votes))
    )


def build_congress_submit() -> str:
    """Submit all World Congress votes and resume turn processing (InGame context).

    Mirrors WorldCongressPopup.lua OnAccept(): submit votes then ACTION_ENDTURN.
    Guarded so it never submits outside a session, never submits twice for the
    same session key, and never auto-ends the turn on another player's turn or
    when the local player is not the active human player.

    This is the explicit recovery path after votes were cast through
    ``build_congress_vote`` (or when an operator decides to submit the current
    in-game ballot as-is).  It removes any stale one-shot handler first so a
    later Stage1 callback cannot vote or submit a second time.
    """
    lua = r"""
local me = Game.GetLocalPlayer()
local wc = Game.GetWorldCongress()
if not wc then print("ERR:NO_WORLD_CONGRESS|World Congress not available"); print("@@SENTINEL@@"); return end
if not wc:IsInSession() then print("ERR:NOT_IN_SESSION|World Congress is not in session; nothing submitted"); print("@@SENTINEL@@"); return end
if Game.GetCurrentTurnSegment and DB and DB.MakeHash and Game.GetCurrentTurnSegment()~=DB.MakeHash('TURNSEG_WORLDCONGRESS_1') then
    print('ERR:NOT_NORMAL_SESSION'); print('@@SENTINEL@@'); return
end
if me == nil or me < 0 or not Players[me] or not Players[me]:IsHuman() or not Players[me]:IsAlive() then
    print("ERR:NOT_LOCAL_HUMAN|Only the local human player may submit World Congress votes"); print("@@SENTINEL@@"); return
end

local turn = Game.GetCurrentGameTurn()
local ress = wc:GetResolutions(me)
local parts = {}
local nRes = 0
if type(ress) == "table" then
    for i, r in ipairs(ress) do
        parts[#parts + 1] = string.format("%d", r.Type)
        nRes = i
    end
end
table.sort(parts)
local key = string.format("%d", me) .. ":" .. string.format("%d", turn) .. ":" .. table.concat(parts, ",")
if __civmcp_wc_submitted_key == key then
    __civmcp_wc_receipt = "WC_VOTER|ALREADY_SUBMITTED|direct=1|key=" .. key .. "|turn=" .. tostring(turn)
    print(__civmcp_wc_receipt)
    print("ERR:ALREADY_SUBMITTED|key=" .. key)
    print("@@SENTINEL@@")
    return
end

-- A handler registered for this session must not fire after we submit directly.
if __civmcp_wc_handler then
    pcall(function() Events.WorldCongressStage1.Remove(__civmcp_wc_handler) end)
    __civmcp_wc_handler = nil
end
__civmcp_wc_votes = nil
__civmcp_wc_target_turn = nil
if __civmcp_wc_send_lock == key then
    __civmcp_wc_receipt = "WC_VOTER|ALREADY_SUBMITTED|direct=1|key=" .. key .. "|turn=" .. tostring(turn) .. "|reason=SEND_LOCK_HELD_PRIOR_ATTEMPT_UNKNOWN"
    print(__civmcp_wc_receipt)
    print("ERR:ALREADY_SUBMITTED|key=" .. key .. "|reason=SEND_LOCK_HELD")
    print("@@SENTINEL@@")
    return
end

__civmcp_wc_send_lock = key
__civmcp_wc_submitted_key = key
-- Do not hide or otherwise force-close any popup here.  The World Congress UI keeps its own
-- state; the normal submit operation (and its read-back via get_world_congress/end_turn) is
-- what updates the game.  Hiding a popup is not a substitute for a real submission.
local dispatched=UI.RequestPlayerOperation(me, PlayerOperations.WORLD_CONGRESS_SUBMIT_TURN, {})
if dispatched==false then print('ERR:SUBMIT_REFUSED'); print('@@SENTINEL@@'); return end

-- Single same-turn resume.  If the local player is not the active player (e.g. the end
-- turn is already in flight) do not request another ACTION_ENDTURN.
local resume = "NOT_SENT"
local active = false
local okA, vA = pcall(function() return Players[me]:IsTurnActive() end)
if okA and vA then active = true end
if Game.GetCurrentGameTurn() ~= turn then
    resume = "NOT_SENT:TURN_CHANGED"
elseif not active then
    resume = "NOT_SENT:NOT_ACTIVE_PLAYER"
elseif Game.GetCurrentTurnSegment and DB and DB.MakeHash and Game.GetCurrentTurnSegment()~=DB.MakeHash('TURNSEG_WORLDCONGRESS_1') then
    resume = 'NOT_SENT:STAGE_CHANGED'
elseif __civmcp_wc_resume_key == key then
    resume = "NOT_SENT:ALREADY_RESUMED"
else
    __civmcp_wc_resume_key = key
    UI.RequestAction(ActionTypes.ACTION_ENDTURN)
    resume = "ACTION_ENDTURN_REQUESTED"
end

__civmcp_wc_receipt = "WC_VOTER|SUBMITTED|direct=1|key=" .. key .. "|turn=" .. tostring(turn) .. "|resolutions=" .. tostring(nRes) .. "|resume=" .. resume
print(__civmcp_wc_receipt)
print("OK:CONGRESS_SUBMITTED|key=" .. key .. "|resume=" .. resume)
print("@@SENTINEL@@")
"""
    return lua.replace("@@SENTINEL@@", SENTINEL)


def _pick_vote_field(vote: dict, canonical: str, aliases: tuple[str, ...]):
    """Read one ballot field, rejecting conflicting aliases as ambiguous."""
    present = [(k, vote[k]) for k in aliases if k in vote]
    if not present:
        return None, False
    first_key, first_val = present[0]
    for key, val in present[1:]:
        if type(val) is not type(first_val) or val != first_val:
            raise ValueError(
                f"Ambiguous World Congress vote field: both {first_key!r} and "
                f"{key!r} are set with different values"
            )
    return first_val, True


def build_register_wc_voter(votes: list[dict] | None = None) -> str:
    """Register a one-shot Events.WorldCongressStage1 handler (InGame context).

    The handler fires during WC turn-segment processing, casts votes using the
    player's diplomatic favor, and submits.

    Args:
        votes: Optional list of agent preferences, each dict with keys:
            hash (int) — resolution type hash (alias: resolution_hash)
            option (int) — 1 for A, 2 for B
            target (int | str) — PlayerType: player ID (e.g. 0 = local player);
                non-PlayerType: the RAW PossibleTargets value as shown in the
                query output (e.g. "LOC_DISTRICT_CAMPUS_NAME").  The handler
                resolves it to the unique 0-based index at runtime and aborts
                on any ambiguity.
            votes (int) — EXACT number of votes to cast on this resolution
                (alias: num_votes).  Insufficient favor aborts the whole ballot;
                the count is never silently reduced.
            Defaults for unlisted resolutions require CIV_MCP_AUTO_DECISIONS=1.
                In explicit mode every resolution must be listed exactly once.
    """
    allow_defaults = auto_decisions()
    if not isinstance(votes, list) and votes is not None:
        raise ValueError("Expected an array of World Congress votes")
    if not votes and not allow_defaults:
        raise ValueError("Explicit World Congress votes required; no automatic ballot")

    entries: list[str] = []
    seen_hashes: set[int] = set()
    if votes:
        for v in votes:
            if not isinstance(v, dict):
                raise ValueError("Expected a vote object")
            h, has_h = _pick_vote_field(v, "hash", ("hash", "resolution_hash"))
            o, has_o = _pick_vote_field(v, "option", ("option",))
            t, has_t = _pick_vote_field(v, "target", ("target", "target_index"))
            n, has_n = _pick_vote_field(v, "votes", ("votes", "num_votes"))

            if not allow_defaults and not (has_h and has_o and has_t and has_n):
                raise ValueError("Specify hash, option, target and votes for every resolution")
            if not has_h:
                h = 0
            if not has_o:
                o = 1
            if not has_t:
                t = 0
            if not has_n:
                n = 5

            if (
                type(h) is not int
                or type(o) is not int
                or o not in (1, 2)
                or type(n) is not int
                or n < 1
                or type(t) not in (int, str)
            ):
                raise ValueError("Invalid resolution hash, option, target or vote count")
            if isinstance(t, str) and (t == "" or any(c in t for c in "|\r\n~")):
                raise ValueError("Invalid resolution hash, option, target or vote count")
            if h in seen_hashes:
                raise ValueError("Duplicate resolution hash in World Congress ballot")
            seen_hashes.add(h)

            entries.append(f'["{h}"] = {{o={o}, t={_lua_string(t)}, v={n}}}')

    prefs_lua = "{" + ", ".join(entries) + "}" if entries else "nil"

    lua = r"""
-- One-shot World Congress voter.  All-or-nothing: the complete ballot is validated
-- (coverage, targets, vote counts, favor budget) BEFORE any vote operation is sent.
__civmcp_wc_seq = (__civmcp_wc_seq or 0) + 1
local ballotId = "b" .. tostring(__civmcp_wc_seq)
__civmcp_wc_ballot = ballotId

-- Clean up any stale handler from an earlier registration.  The submitted-key guard
-- inside the handler still prevents a second submission for the same session even if
-- this registration happens after a successful submit.
if __civmcp_wc_handler then
    pcall(function() Events.WorldCongressStage1.Remove(__civmcp_wc_handler) end)
    __civmcp_wc_handler = nil
end

__civmcp_wc_votes = @@PREFS@@

local function fmtN(n)
    if type(n) == "number" and n == math.floor(n) then return string.format("%d", n) end
    return tostring(n)
end

local function seqLen(t)
    local n = 0
    if type(t) == "table" then
        for i, _ in ipairs(t) do n = i end
    end
    return n
end

local function countKeys(t)
    local n = 0
    if type(t) == "table" then
        for _ in pairs(t) do n = n + 1 end
    end
    return n
end

local function normToken(v)
    if v == nil then return "" end
    return (tostring(v):gsub("|", "/"):gsub("~", "-"):gsub(":", ";"):gsub("\r", " "):gsub("\n", " "))
end

local function receiptSafe(s)
    if s == nil then return "" end
    return (tostring(s):gsub("|", "/"):gsub("~", "-"):gsub("\r", " "):gsub("\n", " "))
end

local function emit(status, fields)
    local line = "WC_VOTER|" .. status .. "|ballot=" .. ballotId
    if fields ~= nil and fields ~= "" then line = line .. "|" .. fields end
    __civmcp_wc_receipt = line
    print(line)
end

local handler
local function releaseHandler()
    if __civmcp_wc_handler == handler then
        pcall(function() Events.WorldCongressStage1.Remove(handler) end)
        __civmcp_wc_handler = nil
    end
    __civmcp_wc_votes = nil
    __civmcp_wc_target_turn = nil
end

handler = function(playerID, isCatchUp)
    if __civmcp_wc_handler ~= handler then return end
    local me = Game.GetLocalPlayer()
    local wc = Game.GetWorldCongress()
    local allowDefaults = @@ALLOW_DEFAULTS@@

    if me == nil or me < 0 or not Players[me] or not Players[me]:IsHuman() or not Players[me]:IsAlive() then
        releaseHandler()
        local t = Game.GetCurrentGameTurn()
        emit("ABORTED", "turn=" .. fmtN(t) .. "|reason=NOT_LOCAL_HUMAN")
        print("ERR:WC_VOTER_ABORTED|reason=NOT_LOCAL_HUMAN")
        return
    end

    -- Events.WorldCongressStage1 passes the player whose stage changed.  Only the local
    -- player's own event may vote; another player's event must not clear our handler.
    if playerID ~= nil and playerID ~= me then
        emit("IGNORED_OTHER_PLAYER", "turn=" .. fmtN(Game.GetCurrentGameTurn()) .. "|reason=EVENT_FOR_OTHER_PLAYER|eventPlayer=" .. fmtN(playerID) .. "|me=" .. fmtN(me))
        return
    end

    if not wc or not wc:IsInSession() then
        releaseHandler()
        emit("ABORTED", "turn=" .. fmtN(Game.GetCurrentGameTurn()) .. "|reason=NOT_IN_SESSION")
        print("ERR:WC_VOTER_ABORTED|reason=NOT_IN_SESSION")
        return
    end

    local turn = Game.GetCurrentGameTurn()
    if Game.GetCurrentTurnSegment and DB and DB.MakeHash and
       Game.GetCurrentTurnSegment()~=DB.MakeHash('TURNSEG_WORLDCONGRESS_1') then
        releaseHandler()
        local reason=Game.GetCurrentTurnSegment()==DB.MakeHash('TURNSEG_WORLDCONGRESS_2') and 'SPECIAL_SESSION' or 'NOT_NORMAL_SESSION'
        emit('ABORTED','turn='..fmtN(turn)..'|reason='..reason)
        print('ERR:'..reason..'|Use get_council_panel to check the stage')
        return
    end
    -- Turn binding: a ballot queued in an earlier turn is stale and must never fire in a
    -- later, unrelated meeting.  Refuse before touching anything.
    local targetTurn = __civmcp_wc_target_turn
    if targetTurn ~= nil and turn ~= targetTurn then
        releaseHandler()
        emit("ABORTED", "turn=" .. fmtN(turn) .. "|reason=STALE_BALLOT_TURN_MISMATCH|registeredTurn=" .. fmtN(targetTurn))
        print("ERR:WC_VOTER_ABORTED|reason=STALE_BALLOT_TURN_MISMATCH|registeredTurn=" .. fmtN(targetTurn) .. "|turn=" .. fmtN(turn))
        return
    end

    local ress = wc:GetResolutions(me)
    local nRes = seqLen(ress)
    local parts = {}
    for i = 1, nRes do parts[#parts + 1] = fmtN(ress[i].Type) end
    table.sort(parts) -- The engine can reorder the same ballot between reads.
    local key = fmtN(me) .. ":" .. fmtN(turn) .. ":" .. table.concat(parts, ",")

    local function pauseBallot(reason, detail)
        releaseHandler()
        reason = reason or "INCOMPLETE_BALLOT"
        local fields = "key=" .. key .. "|turn=" .. fmtN(turn) .. "|reason=" .. tostring(reason)
        if detail ~= nil and tostring(detail) ~= "" then fields = fields .. "|detail=" .. receiptSafe(detail) end
        emit("ABORTED", fields)
        print("ERR:WC_VOTER_ABORTED|reason=" .. tostring(reason) .. ((detail ~= nil and tostring(detail) ~= "") and ("|detail=" .. receiptSafe(detail)) or ""))
    end

    -- Submitted-key idempotency: a successful submit for this exact session (same player,
    -- turn and resolutions) is final.  Never vote, submit or end the turn again.
    if __civmcp_wc_submitted_key == key then
        releaseHandler()
        emit("ALREADY_SUBMITTED", "key=" .. key .. "|turn=" .. fmtN(turn) .. "|reason=SAME_SESSION_ALREADY_SUBMITTED")
        print("ERR:WC_VOTER_ALREADY_SUBMITTED|key=" .. key)
        return
    end
    -- Single-send lock: if a previous dispatch for this session was interrupted after
    -- claiming the lock, the outcome is unknown and we must NOT resend any prefix.
    if __civmcp_wc_send_lock == key then
        releaseHandler()
        emit("ALREADY_SUBMITTED", "key=" .. key .. "|turn=" .. fmtN(turn) .. "|reason=SEND_LOCK_HELD_PRIOR_ATTEMPT_UNKNOWN")
        print("ERR:WC_VOTER_ALREADY_SUBMITTED|key=" .. key .. "|reason=SEND_LOCK_HELD_PRIOR_ATTEMPT_UNKNOWN")
        return
    end
    if nRes == 0 then
        return pauseBallot("NO_RESOLUTIONS")
    end

    if not allowDefaults then
        -- Validate the entire ballot before spending any favor. A stale or
        -- partial ballot must not select option A or target zero by accident.
        if type(__civmcp_wc_votes) ~= "table" then return pauseBallot("MISSING_BALLOT") end
        if countKeys(__civmcp_wc_votes) ~= nRes then
            return pauseBallot("BALLOT_INCOMPLETE_OR_EXTRA", "prefs=" .. fmtN(countKeys(__civmcp_wc_votes)) .. " resolutions=" .. fmtN(nRes))
        end
        for _, res in ipairs(ress) do
            local pref = __civmcp_wc_votes and __civmcp_wc_votes[fmtN(res.Type)]
            if not pref then return pauseBallot() end
        end
    end

    local favorBefore = Players[me]:GetFavor()
    local costs = wc:GetVotesandFavorCost(me)
    if type(costs) ~= "table" then return pauseBallot("COST_TABLE_MISSING") end
    local maxV = tonumber(costs.MaxVotes) or 5

    local prefs = __civmcp_wc_votes
    local seen = {}
    local plan = {}
    local totalCost = 0
    local totalVotes = 0

    for ri = 1, nRes do
        local res = ress[ri]
        local rHash = res.Type
        local hKey = fmtN(rHash)
        if seen[hKey] then return pauseBallot("DUPLICATE_RESOLUTION", "hash=" .. hKey) end
        seen[hKey] = true

        local pref = nil
        if type(prefs) == "table" then pref = prefs[hKey] end
        if pref ~= nil and type(pref) ~= "table" then return pauseBallot("BAD_PREF", "hash=" .. hKey) end
        if pref == nil and not allowDefaults then return pauseBallot("MISSING_PREF", "hash=" .. hKey) end

        local option = nil
        local wanted = nil
        local targetToken = nil
        local hasTarget = false
        if pref ~= nil then
            option = pref.o
            wanted = pref.v
            targetToken = pref.t
            hasTarget = (pref.t ~= nil)
        end
        if option == nil then option = 1 end
        if option ~= 1 and option ~= 2 then return pauseBallot("BAD_OPTION", "hash=" .. hKey .. " option=" .. fmtN(option)) end
        if wanted ~= nil then
            if type(wanted) ~= "number" or wanted < 1 or wanted ~= math.floor(wanted) then return pauseBallot("BAD_VOTES", "hash=" .. hKey) end
            if wanted > maxV then return pauseBallot("VOTES_EXCEED_MAX", "hash=" .. hKey .. " votes=" .. fmtN(wanted) .. " max=" .. fmtN(maxV)) end
        end

        local targetsTbl = res.PossibleTargets
        local nTargets = seqLen(targetsTbl)
        if nTargets == 0 then return pauseBallot("NO_POSSIBLE_TARGETS", "hash=" .. hKey) end
        local isPlayerType = (res.TargetType == "PlayerType")
        local targetIdx = nil
        if pref == nil then
            -- Opt-in legacy auto mode only (CIV_MCP_AUTO_DECISIONS=1): first possible target.
            targetIdx = 0
        elseif not hasTarget then
            if not allowDefaults then return pauseBallot("BAD_TARGET", "hash=" .. hKey .. " reason=MISSING_TARGET") end
            targetIdx = 0
        else
            -- Resolve the caller's target token to a 0-based PARAM_RESOLUTION_SELECTION
            -- index.  It must match exactly one entry; 0 or >1 matches are ambiguity and
            -- abort the whole ballot instead of falling back to index 0.
            local matchCount = 0
            local matchIdx = nil
            local prefNum = tonumber(targetToken)
            for ti = 1, nTargets do
                local tgt = targetsTbl[ti]
                local hit = false
                if isPlayerType then
                    local pid = tonumber(tgt)
                    if pid ~= nil and prefNum ~= nil and pid == prefNum then hit = true end
                else
                    if (type(targetToken) == "string" or type(targetToken) == "number") and normToken(tgt) == normToken(targetToken) then hit = true end
                end
                if hit then
                    matchCount = matchCount + 1
                    matchIdx = ti - 1
                end
            end
            if matchCount == 0 then
                return pauseBallot("TARGET_NOT_FOUND", "hash=" .. hKey .. " target=" .. normToken(targetToken) .. " targetType=" .. tostring(res.TargetType))
            elseif matchCount > 1 then
                return pauseBallot("TARGET_AMBIGUOUS", "hash=" .. hKey .. " target=" .. normToken(targetToken) .. " matches=" .. fmtN(matchCount))
            end
            targetIdx = matchIdx
        end
        if type(targetIdx) ~= "number" or targetIdx < 0 or targetIdx >= nTargets or targetIdx ~= math.floor(targetIdx) then
            return pauseBallot("TARGET_INDEX_OUT_OF_RANGE", "hash=" .. hKey .. " index=" .. tostring(targetIdx) .. " count=" .. fmtN(nTargets))
        end

        if wanted == nil then
            -- Opt-in legacy auto mode only: largest vote count affordable from remaining favor.
            wanted = 1
            for v = maxV, 1, -1 do
                local c = costs[v - 1]
                if type(c) == "number" and c >= 0 and totalCost + c <= favorBefore then
                    wanted = v
                    break
                end
            end
        end
        local cumCost = costs[wanted - 1]
        if type(cumCost) ~= "number" or cumCost < 0 then
            return pauseBallot("COST_UNAVAILABLE", "hash=" .. hKey .. " votes=" .. fmtN(wanted))
        end
        totalCost = totalCost + cumCost
        totalVotes = totalVotes + wanted
        plan[#plan + 1] = { hash = rHash, option = option, idx = targetIdx, token = normToken(targetsTbl[targetIdx+1]), votes = wanted, cost = cumCost }
    end

    -- Reject preferences for resolutions that are not on this session's ballot
    -- (stale ballot / typo): the ballot must be exactly this session's resolutions.
    if type(prefs) == "table" then
        for k, _ in pairs(prefs) do
            if not seen[tostring(k)] then
                return pauseBallot("UNKNOWN_PREF", "hash=" .. tostring(k))
            end
        end
    end

    -- Budget check for the WHOLE ballot.  Insufficient favor aborts everything; it never
    -- silently buys fewer votes.
    if totalCost > favorBefore then
        return pauseBallot("INSUFFICIENT_FAVOR", "needed=" .. fmtN(totalCost) .. " available=" .. fmtN(favorBefore) .. " votes=" .. fmtN(totalVotes))
    end

    -- All validation passed: every vote is exact; nothing is cast partially.
    -- Single-send lock: claim this session key BEFORE the first operation is dispatched.
    -- If an exception interrupts the dispatch loop, the lock stays set, so a re-trigger or
    -- re-registration for the same session can never resend the already-sent prefix.
    __civmcp_wc_send_lock = key
    local receiptVotes = {}
    local targets = {}
    local boot = ''
    pcall(function()
        local id=GameConfiguration.GetValue('CIV6_PLUS_BOOT')
        if type(id)=='string' and #id==24 and id:match('^[a-f0-9]+$') then boot='|boot='..id end
    end)
    local okSend, errSend = pcall(function()
        for i = 1, #plan do
            local p = plan[i]
            local kParams = {}
            kParams[PlayerOperations.PARAM_RESOLUTION_TYPE] = p.hash
            kParams[PlayerOperations.PARAM_WORLD_CONGRESS_VOTES] = p.votes
            kParams[PlayerOperations.PARAM_RESOLUTION_OPTION] = p.option
            kParams[PlayerOperations.PARAM_RESOLUTION_SELECTION] = p.idx
            local sent=UI.RequestPlayerOperation(me, PlayerOperations.WORLD_CONGRESS_RESOLUTION_VOTE, kParams)
            if sent==false then error('VOTE_REFUSED') end
            targets[#targets+1]=fmtN(p.hash)..':'..receiptSafe(p.token)
            receiptVotes[#receiptVotes + 1] = fmtN(p.hash) .. ":" .. fmtN(p.option) .. ":" .. fmtN(p.idx) .. ":" .. fmtN(p.votes) .. ":" .. fmtN(p.cost)
        end
        local sent=UI.RequestPlayerOperation(me, PlayerOperations.WORLD_CONGRESS_SUBMIT_TURN, {})
        if sent==false then error('SUBMIT_REFUSED') end
    end)
    if not okSend then
        releaseHandler()
        emit("SEND_INTERRUPTED", "key=" .. key .. "|turn=" .. fmtN(turn) .. "|reason=SEND_INTERRUPTED|sent=" .. fmtN(#receiptVotes) .. "|planned=" .. fmtN(#plan) .. "|detail=" .. receiptSafe(errSend))
        print("ERR:WC_VOTER_SEND_INTERRUPTED|key=" .. key .. "|sent=" .. fmtN(#receiptVotes) .. "|planned=" .. fmtN(#plan))
        return
    end
    __civmcp_wc_submitted_key = key
    -- This is only the planned cumulative cost subtracted from the favor read at start,
    -- NOT a read-back of the real post-vote favor balance.
    local projectedFavorAfter = favorBefore - totalCost

    releaseHandler()

    -- Single, same-turn resume.  Only for the active local human player, only after a
    -- successful submission, and only once per session key.  If this handler ran inside
    -- an already in-flight end turn (IsTurnActive == false), do not request another end turn.
    local resume = "NOT_SENT"
    local nowTurn = Game.GetCurrentGameTurn()
    local active = false
    local okActive, activeVal = pcall(function() return Players[me]:IsTurnActive() end)
    if okActive and activeVal then active = true end
    if nowTurn ~= turn then
        resume = "NOT_SENT:TURN_CHANGED"
    elseif not active then
        resume = "NOT_SENT:NOT_ACTIVE_PLAYER"
    elseif Game.GetCurrentTurnSegment and DB and DB.MakeHash and Game.GetCurrentTurnSegment()~=DB.MakeHash('TURNSEG_WORLDCONGRESS_1') then
        resume = 'NOT_SENT:STAGE_CHANGED'
    elseif playerID ~= nil and playerID ~= me then
        resume = "NOT_SENT:OTHER_PLAYER_EVENT"
    elseif __civmcp_wc_resume_key == key then
        resume = "NOT_SENT:ALREADY_RESUMED"
    else
        __civmcp_wc_resume_key = key
        UI.RequestAction(ActionTypes.ACTION_ENDTURN)
        resume = "ACTION_ENDTURN_REQUESTED"
    end

    emit("SUBMITTED", "key=" .. key .. "|turn=" .. fmtN(turn) .. "|reason=OK|cost=" .. fmtN(totalCost) .. "|favorBefore=" .. fmtN(favorBefore) .. "|projectedFavorAfter=" .. fmtN(projectedFavorAfter) .. "|votes=" .. table.concat(receiptVotes, ";") .. "|rawTargets=" .. table.concat(targets, ';') .. "|resume=" .. resume .. boot)
    print("OK:WC_VOTER_SUBMITTED|key=" .. key .. "|votes=" .. fmtN(totalVotes) .. "|cost=" .. fmtN(totalCost) .. "|projectedFavorAfter=" .. fmtN(projectedFavorAfter) .. "|resume=" .. resume)
end

-- Bind the ballot to the turn it was queued in; the handler refuses if it ever fires
-- for a different (later, unrelated) turn.
__civmcp_wc_target_turn = Game.GetCurrentGameTurn()
__civmcp_wc_handler = handler
Events.WorldCongressStage1.Add(handler)

-- Late registration catch-up: if the session already started, WorldCongressStage1 has
-- already fired and will NOT be replayed for this handler.  Evidence that the meeting
-- explicitly needs this player's vote: wc:IsInSession() is true and the local player is the
-- living human player (GetResolutions(me) is checked non-empty inside the handler, which also
-- rejects a session that is not open).  IsTurnActive() is NOT required to vote: a blocking
-- World Congress popup can leave the local player non-active while the ballot still waits
-- for them.  Only the optional ACTION_ENDTURN resume strictly requires IsTurnActive().
-- If that evidence is missing, keep the handler registered for the next Stage1 event and do
-- NOT vote now.  No popup is hidden here or in the handler.
local lme = Game.GetLocalPlayer()
local lwc = Game.GetWorldCongress()
if lwc ~= nil and lwc:IsInSession() then
    local lHuman = false
    local lAlive = false
    if lme ~= nil and lme >= 0 and Players[lme] then
        local okH, vH = pcall(function() return Players[lme]:IsHuman() end)
        local okL, vL = pcall(function() return Players[lme]:IsAlive() end)
        lHuman = (okH and vH) and true or false
        lAlive = (okL and vL) and true or false
    end
    if lHuman and lAlive and __civmcp_wc_handler == handler then
        handler(nil, true)
    else
        local reason = "IN_SESSION_NOT_LOCAL_HUMAN"
        if lHuman and not lAlive then reason = "IN_SESSION_LOCAL_PLAYER_NOT_ALIVE" end
        emit("WAITING", "turn=" .. fmtN(Game.GetCurrentGameTurn()) .. "|reason=" .. reason)
        print("OK:WC_VOTER_REGISTERED|ballot=" .. ballotId .. "|deferred=" .. reason)
    end
else
    emit("WAITING", "turn=" .. fmtN(Game.GetCurrentGameTurn()) .. "|reason=SESSION_NOT_OPEN")
    print("OK:WC_VOTER_REGISTERED|ballot=" .. ballotId .. "|deferred=SESSION_NOT_OPEN")
end
print("@@SENTINEL@@")
"""
    return (
        lua.replace("@@SENTINEL@@", SENTINEL)
        .replace("@@PREFS@@", prefs_lua)
        .replace("@@ALLOW_DEFAULTS@@", str(allow_defaults).lower())
    )
