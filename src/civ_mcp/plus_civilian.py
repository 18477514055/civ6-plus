"""InGame unit actions. The caller supplies u, me, p, execute, check and reject.

UI references (Base/Assets/UI): Panels/UnitPanel.lua:467-471,554-604,
629-633,669-678,2497-2557,2636-2641; Choosers/TradeRouteChooser.lua:472-478,
826-835. No selection changes, fallback requests, or same-frame success claims.
"""

import re
from collections.abc import Mapping


# UnitOperations.xml: these act on the current plot without an interface mode.
# The engine picks the appropriate road/rail level and the city for a spread.
_HERE = {
    "found_city": 'check(not plot:IsCity() and not plot:IsWater() and not plot:IsMountain(), "invalid_found_site")',
    "repair": 'check(plot:GetImprovementType() >= 0 and plot:IsImprovementPillaged(), "no_damaged_improvement")',
    "repair_route": 'check(plot:GetRouteType() >= 0 and plot:IsRoutePillaged(), "no_damaged_route")',
    "remove_feature": 'check(plot:GetFeatureType() >= 0, "no_feature")',
    "remove_improvement": 'check(plot:GetImprovementType() >= 0, "no_improvement")',
    "harvest_resource": """
local index = plot:GetResourceType()
local resource = index >= 0 and GameInfo.Resources[index]
check(resource and resource.Hash and p:GetResources():IsResourceVisible(resource.Hash), "no_visible_resource")""",
    "build_route": 'check(not plot:IsWater() and not plot:IsCity(), "invalid_route_site")',
    "spread_religion": 'check(u:GetSpreadCharges() > 0, "no_spread_charges")',
}

SPECS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(_HERE, ()),
    "improve": ("key",),
    "trade_route": ("target_x", "target_y"),
    "activate": (),
}

_PLOT = """
local x, y = u:GetX(), u:GetY()
local plot = Map.GetPlot(x, y)
check(plot and plot:GetX() == x and plot:GetY() == y, "invalid_unit_plot")
"""

# Great Prophets have a different operation (found religion), not a fallback.
_ACTIVATE = """
local gp = u:GetGreatPerson()
local info = GameInfo.Units[u.GetUnitType and u:GetUnitType() or u:GetType()]
check(gp and info and info.UnitType ~= "UNIT_GREAT_PROPHET", "not_activatable_great_person")
-- Cultural creators may still have works even with zero generic action charges.
check(not gp.IsGreatPerson or gp:IsGreatPerson()==true, "not_activatable_great_person")
local cmd = GameInfo.UnitCommands["UNITCOMMAND_ACTIVATE_GREAT_PERSON"]
check(cmd and cmd.Hash and not cmd.InterfaceMode, "activation_unavailable")
check(UnitManager.CanStartCommand(u, cmd.Hash, false, true) == true, "cannot_activate")
if execute then UnitManager.RequestCommand(u, cmd.Hash) end
"""

# UnitPanel checks the returned candidate enum and sends the row hash. Never
# fall back to "best improvement", repair, or a different operation on failure.
_IMPROVE = """
local imp = GameInfo.Improvements[key]
check(imp and imp.ImprovementType == key and imp.Hash, "unknown_improvement")
local params = {[UnitOperationTypes.PARAM_X]=x, [UnitOperationTypes.PARAM_Y]=y}
local ok, result = UnitManager.CanStartOperation(u, op, nil, params, true)
local choices = ok == true and result and result[UnitOperationResults.IMPROVEMENTS]
check(choices, "no_buildable_improvements")
local choice
for _, value in ipairs(choices) do
    local row = GameInfo.Improvements[value]
    if row and row.ImprovementType == key then choice = value; break end
end
check(choice ~= nil, "improvement_not_offered")
params[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = choice
check(UnitManager.CanStartOperation(u, op, nil, params, true) == true, "cannot_improve")
params[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = imp.Hash
if execute then UnitManager.RequestOperation(u, op, params) end
"""

# CanStartOperation alone does not guarantee a nonempty path (TradeRouteChooser).
_TRADE = """
local width, height = Map.GetGridSize()
check(tx >= 0 and ty >= 0 and tx < width and ty < height, "target_out_of_bounds")
check(tx ~= x or ty ~= y, "same_trade_city")
local vis = PlayersVisibility[me]
check(vis and vis:IsVisible(tx, ty) == true, "destination_not_visible")
local origin = CityManager.GetCityAt(x, y)
check(origin and origin:GetOwner() == me, "invalid_trade_origin")
local dest = CityManager.GetCityAt(tx, ty)
check(dest and dest:GetX() == tx and dest:GetY() == ty, "invalid_trade_destination")
local params = {
    [UnitOperationTypes.PARAM_X0]=tx, [UnitOperationTypes.PARAM_Y0]=ty,
    [UnitOperationTypes.PARAM_X1]=x, [UnitOperationTypes.PARAM_Y1]=y
}
check(UnitManager.CanStartOperation(u, op, nil, params) == true, "cannot_trade_route")
for _, city in p:GetCities():Members() do
    for _, route in ipairs(city:GetTrade():GetOutgoingRoutes()) do
        check(route.TraderUnitID ~= u:GetID(), "trader_already_active")
    end
end
local path = Game.GetTradeManager():GetTradeRoutePath(me, origin:GetID(), dest:GetOwner(), dest:GetID())
check(path and next(path) ~= nil, "no_trade_path")
if execute then UnitManager.RequestOperation(u, op, params) end
"""


def build(action: str, args: Mapping[str, object]) -> str:
    """Validate the closed argument set before embedding any literals in Lua."""
    if type(action) is not str or action not in SPECS or not isinstance(args, Mapping):
        raise ValueError("invalid civilian action or arguments")
    if set(args) != set(SPECS[action]):
        raise ValueError(f"{action} requires exactly {SPECS[action]}")

    if action == "activate":
        return f"do\n{_PLOT}{_ACTIVATE}end\n"
    if action == "improve":
        key = args["key"]
        if type(key) is not str or len(key) > 128 or not re.fullmatch(r"IMPROVEMENT_[A-Z0-9_]+", key):
            raise ValueError("expected an IMPROVEMENT_* type")
        operation = "BUILD_IMPROVEMENT"
        body = f'local key = "{key}"\n' + _IMPROVE
    elif action == "trade_route":
        tx, ty = args["target_x"], args["target_y"]
        if any(type(v) is not int or not 0 <= v <= 2**31 - 1 for v in (tx, ty)):
            raise ValueError("expected nonnegative integer trade coordinates")
        operation = "MAKE_TRADE_ROUTE"
        body = f"local tx, ty = {tx}, {ty}\n" + _TRADE
    else:
        operation = action.upper()
        # false = actual availability, not the loose UI visibility test.
        body = f"""
check(not row.InterfaceMode, "requires_target_selection")
{_HERE[action]}
check(UnitManager.CanStartOperation(u, op, nil, false, OperationResultsTypes.NO_TARGETS) == true, "cannot_{action}")
if execute then UnitManager.RequestOperation(u, op) end
"""
    return f"""do
{_PLOT}
check(u:GetMovesRemaining() > 0, "no_moves")
local row = GameInfo.UnitOperations["UNITOPERATION_{operation}"]
check(row and row.Hash, "operation_unavailable")
local op = row.Hash
{body}
end
"""
