"""Divide a saved marker plan between the colours of a material, so the Excel can show one column per material and colour.

A plan covers several contracts together, but contracts whose material colour differs (for example fabric 4209 for one
contract and 8600 for another) are cut from different rolls. The saved plan only says how many plies each marker has.
This module finds how many of those plies belong to each colour so that every colour gets exactly its own ordered
sizes, without changing the saved markers or their total plies. It never changes the plan: when no exact division
exists, the caller keeps one combined column for the material.
"""
from ortools.sat.python import cp_model
from .marker_plan import material_colour, one_piece, order_demand

SPLIT_SECONDS = 10.0


def normalize(value):
    """
    Purpose: Compare size labels the way the planner does.
    Input: value - a size label, or None.
    Output: the label with single spaces and lower case.
    """
    return ' '.join(str(value or '').split()).casefold()


def demand_vector(sizes, orders):
    """
    Purpose: Add up the chosen contracts' size rows on the plan's size list.
    Input: sizes - the plan's size labels; orders - a list of PlanOrder.
    Output: a list of quantities, one per plan size (0 for sizes these contracts do not order).
    """
    demand = order_demand(orders)
    place = {normalize(size): index for index, size in enumerate(sizes)}
    vector = [0] * len(sizes)
    for size, quantity in zip(demand.sizes, demand.quantities):
        vector[place[normalize(size)]] = quantity
    return vector


def colour_split(request, material, markers, sizes, orders=None, seconds=SPLIT_SECONDS):
    """
    Purpose: Divide one material's saved plies between the colours of its contracts.
    Input: request - the PlanRequest; material - one PlanMaterial; markers - the saved plan's grouped markers for it (each
    with 'counts' and total 'plies'); sizes - the plan's size labels; orders - the PlanOrders the material is used on (all of
    the plan's contracts when not given); seconds - the search budget.
    Output: None when the contracts share one colour or no exact division exists (keep one combined column); otherwise a
    list of (colour code, [positions in orders], {marker counts tuple: plies}) with the colours in the order they first
    appear. Every colour's sizes are met exactly and every marker keeps its total plies.
    """
    orders = request.orders if orders is None else orders
    groups = {}
    for position, order in enumerate(orders):
        groups.setdefault(material_colour(material, order), []).append(position)
    if len(groups) < 2 or not markers:
        return None
    demands = [one_piece(demand_vector(sizes, [orders[i] for i in members]), sizes, material) for members in groups.values()]
    model = cp_model.CpModel()
    plies = [[model.NewIntVar(0, marker['plies'], f'p{k}_{c}') for c in range(len(demands))] for k, marker in enumerate(markers)]
    used = [[model.NewBoolVar(f'u{k}_{c}') for c in range(len(demands))] for k in range(len(markers))]
    for k, marker in enumerate(markers):
        model.Add(sum(plies[k]) == marker['plies'])
        for c in range(len(demands)):
            model.Add(plies[k][c] >= 1).OnlyEnforceIf(used[k][c])
            model.Add(plies[k][c] == 0).OnlyEnforceIf(used[k][c].Not())
    for c, demand in enumerate(demands):
        for size, wanted in enumerate(demand):
            model.Add(sum(marker['counts'][size] * plies[k][c] for k, marker in enumerate(markers)) == wanted)
    model.Minimize(sum(used[k][c] for k in range(len(markers)) for c in range(len(demands))))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_workers = 1  # repeatable: the screen and the Excel must agree
    if solver.Solve(model) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    return [(colour, members, {tuple(marker['counts']): solver.Value(plies[k][c]) for k, marker in enumerate(markers)})
            for c, (colour, members) in enumerate(groups.items())]
