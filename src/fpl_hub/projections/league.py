"""Mini-league decisions: compare captain choices against your actual rivals.

Expected points answers "which captain scores most on average". A league leader
cares about something else - the chance of still being top after the gameweek -
which depends on what rivals own. Every option is scored on the SAME simulations,
so differences between rows are not simulation noise.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from fpl_hub.projections.simulate import SimResult
from fpl_hub.projections.squad import Squad, squad_points


@dataclass
class Rival:
    name: str
    total: float  # league points before this GW
    squad: Squad


def captain_comparison(
    my_squad: Squad,
    my_total: float,
    rivals: list[Rival],
    sim: SimResult,
    pos: dict[int, str],
    candidates: list[int],
    names: dict[int, str] | None = None,
) -> pd.DataFrame:
    """One row per candidate captain: expected points, spread, P(top), P(beat each rival)."""
    names = names or {}
    rival_totals = {r.name: r.total + squad_points(r.squad, sim, pos) for r in rivals}
    best_rival = np.max(np.stack(list(rival_totals.values())), axis=0) if rivals else None

    rows = []
    for c in candidates:
        gw_pts = squad_points(my_squad.with_captain(c), sim, pos)
        mine = my_total + gw_pts
        row = {
            "Captain": names.get(c, str(c)),
            "element": c,
            "Expected GW pts": gw_pts.mean(),
            "Bad week (10th pct)": np.percentile(gw_pts, 10),
            "Good week (90th pct)": np.percentile(gw_pts, 90),
        }
        if best_rival is not None:
            row["P(top after GW)"] = np.mean(mine > best_rival) + 0.5 * np.mean(mine == best_rival)
            row["Expected lead"] = np.mean(mine - best_rival)
            for rname, rt in rival_totals.items():
                row[f"P(beat {rname})"] = np.mean(mine > rt) + 0.5 * np.mean(mine == rt)
        rows.append(row)
    sort_key = "P(top after GW)" if best_rival is not None else "Expected GW pts"
    return pd.DataFrame(rows).sort_values(sort_key, ascending=False).reset_index(drop=True)
