"""InGame unit orders. The caller owns the actor, turn, preview and receipt guards."""

from collections.abc import Mapping


_PAIR = {"escort": "ENTER_FORMATION", "form_corps": "FORM_CORPS", "form_army": "FORM_ARMY"}
_PLOT = {"rebase": "REBASE", "deploy": "DEPLOY", "airlift": "AIRLIFT", "coastal_raid": "COASTAL_RAID"}
# UnitOperations.xml:73,83,89,95 and Expansion2_UnitOperations.xml:11.
# These use the generic, no-interface-mode path in UnitPanel.lua:669-713,2516-2536.
_HERE = {
    "pillage": "PILLAGE",
    "remove_heresy": "REMOVE_HERESY",
    "launch_inquisition": "LAUNCH_INQUISITION",
    "national_park": "DESIGNATE_PARK",
    "rock_concert": "TOURISM_BOMB",
}
SPECS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(_PAIR, ("other_unit_id",)),
    **dict.fromkeys(_PLOT, ("target_x", "target_y")),
    **dict.fromkeys(_HERE, ()),
    "unescort": (),
}


# WorldInput.lua:2342-2353 uses the combat preview even for a non-combat raid.
# Also require existing hostilities with the tile owner; never open a war dialog.
_HOSTILE = """
local owner = plot:GetOwner()
check(owner and owner >= 0 and owner ~= me and p:GetDiplomacy():IsAtWarWith(owner), 'not_at_war')
check(CombatManager and CombatManager.IsAttackChangeWarState, 'war_check_unavailable')
local wars = CombatManager.IsAttackChangeWarState(u:GetComponentID(), plot:GetX(), plot:GetY())
check(wars == nil or (type(wars) == 'table' and next(wars) == nil), 'would_declare_war')
"""


def _pair(action: str, other_id: int) -> str:
    # UnitPanel.lua:416-430,2597-2605; WorldInput.lua:2870-2910,2940-2979.
    # Resolve engine-supplied component IDs just like the UI. Compare the actual
    # unit's full ID, not a slot or an unchecked user-supplied index.
    escort = action == "escort"
    targets = (
        "local can, targets = UnitManager.CanStartCommand(u, kind, nil, true)\n"
        "check(can, 'cannot_escort')"
        if escort else "local targets = UnitManager.GetCommandTargets(u, kind)"
    )
    location = (
        "check(other:GetX() == u:GetX() and other:GetY() == u:GetY(), 'escort_not_same_tile')"
        if escort else "check(other:GetUnitType() == u:GetUnitType(), 'different_unit_type')"
    )
    return f"""
local kind = UnitCommandTypes.{_PAIR[action]}
check(kind ~= nil, 'command_unavailable')
local wanted = {other_id}
check(wanted ~= u:GetID(), 'same_unit')
{targets}
local other
for _, ref in ipairs(targets and targets[UnitCommandResults.UNITS] or {{}}) do
    if (ref.player == me or (ref.player == nil and kind ~= UnitCommandTypes.ENTER_FORMATION)) and ref.id then
        local candidate = p:GetUnits():FindID(ref.id)
        if candidate and candidate:GetID() == wanted and candidate:GetOwner() == me then
            other = candidate
            break
        end
    end
end
check(other and not (other.IsDead and other:IsDead())
    and not (other.IsDelayedDeath and other:IsDelayedDeath()), 'invalid_other_unit')
{location}
local params = {{[UnitCommandTypes.PARAM_UNIT_PLAYER] = me, [UnitCommandTypes.PARAM_UNIT_ID] = wanted}}
check(UnitManager.CanStartCommand(u, kind, params), 'cannot_{action}')
if execute then UnitManager.RequestCommand(u, kind, params) end
"""


def _plot(action: str, x: int, y: int) -> str:
    # WorldInput.lua:2336-2371,2407-2439,2475-2505,3024-3052. AIRLIFT is a
    # command (including its PARAM_* keys); the other three are operations.
    api = "Command" if action == "airlift" else "Operation"
    return f"""
local x, y = {x}, {y}
local w, h = Map.GetGridSize()
check(x < w and y < h, 'outside_map')
local visibility = PlayersVisibility[me]
check(visibility and visibility:IsVisible(x, y), 'target_not_visible')
local plot = Map.GetPlot(x, y)
check(plot and plot:GetX() == x and plot:GetY() == y, 'invalid_plot')
local kind = Unit{api}Types.{_PLOT[action]}
check(kind ~= nil, 'action_unavailable')
local targets = UnitManager.Get{api}Targets(u, kind)
local valid = false
for _, index in ipairs(targets and targets[Unit{api}Results.PLOTS] or {{}}) do
    if index == plot:GetIndex() then valid = true; break end
end
check(valid, 'invalid_target')
{_HOSTILE if action == 'coastal_raid' else ''}
local params = {{[Unit{api}Types.PARAM_X] = x, [Unit{api}Types.PARAM_Y] = y}}
check(UnitManager.CanStart{api}(u, kind, nil, params), 'cannot_{action}')
if execute then UnitManager.Request{api}(u, kind, params) end
"""


def build(action: str, args: Mapping[str, object]) -> str:
    """Render a single scoped snippet. Only verified integer literals enter Lua."""
    if not isinstance(action, str) or action not in SPECS or not isinstance(args, Mapping):
        raise ValueError("invalid special action or arguments")
    values: dict[str, int] = {}
    for key, value in args.items():
        if value is None:
            continue
        if type(value) is not int or not 0 <= value <= 2_147_483_647:
            raise ValueError(f"invalid {key}")
        values[key] = value
    if values.keys() != set(SPECS[action]):
        raise ValueError(f"{action} requires exactly {SPECS[action]}")

    if action in _PAIR:
        body = _pair(action, values["other_unit_id"])
    elif action in _PLOT:
        body = _plot(action, values["target_x"], values["target_y"])
    elif action == "unescort":
        # UnitCommands.xml:41; UnitPanel.lua:471,2239,2513.
        body = """
local row = GameInfo.UnitCommands['UNITCOMMAND_EXIT_FORMATION']
check(row and row.Hash and u:GetFormationUnitCount() > 1, 'not_in_formation')
check(UnitManager.CanStartCommand(u, row.Hash, false, true), 'cannot_unescort')
if execute then UnitManager.RequestCommand(u, row.Hash) end
"""
    else:
        body = f"""
local row = GameInfo.UnitOperations['UNITOPERATION_{_HERE[action]}']
check(row and row.Hash and not row.InterfaceMode, 'operation_unavailable')
local x, y = u:GetX(), u:GetY()
local plot = Map.GetPlot(x, y)
check(plot and plot:GetX() == x and plot:GetY() == y, 'unit_not_on_map')
{_HOSTILE if action == 'pillage' else ''}
check(UnitManager.CanStartOperation(u, row.Hash, nil, false, false), 'cannot_{action}')
if execute then UnitManager.RequestOperation(u, row.Hash) end
"""
    return "do\n" + body + "\nend\n"
