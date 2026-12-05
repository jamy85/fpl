"""Analytic expected FPL points per player for one gameweek.

For each fixture a player's team has, there are two appearance states with their
own minutes: 60+ (min60) and 1-59 (min_short). Within a state, his goals are Poisson
with rate

    team_lambda * attributed_share * (share_xg * minutes/90) / S

where S is the team's expected total of (share * minutes/90) given that he is on the
pitch for those minutes: team goals are conserved, so if a regular is out his
teammates' shares scale up. Assists work the
same way with share_xa, times the league's FPL-assists-per-goal. Clean sheets and
goals conceded use the opponent's lambda over his minutes. A double gameweek sums
its fixtures.

The Monte Carlo in simulate.py uses the same probabilities, so its mean should match
these numbers (tested) - the simulation adds the spread and team correlations.
"""

import math

import pandas as pd

from fpl_hub.projections.player_model import LeagueConstants
from fpl_hub.projections.scoring import DEFAULT_SCORING
from fpl_hub.projections.team_model import TeamRatings, fixture_lambdas


def appearance_probs(row) -> tuple[float, float]:
    """(P(60+ minutes), P(1-59 minutes)) for one fixture, availability included."""
    ps = row["p_start"] * row["availability"]
    psub = row["p_sub"] * row["availability"]
    p60 = ps * row["p60_start"]
    pshort = ps * (1 - row["p60_start"]) + (1 - ps) * psub
    return p60, pshort


def expected_floor_div(mu: float, k: int, max_x: int = 40) -> float:
    """E[floor(X / k)] for X ~ Poisson(mu)."""
    if mu <= 0:
        return 0.0
    total, pmf = 0.0, math.exp(-mu)
    for x in range(max_x + 1):
        total += (x // k) * pmf
        pmf *= mu / (x + 1)
    return total


def team_weight_sums(rates: pd.DataFrame) -> pd.DataFrame:
    """Per team: expected sum of share * minutes/90 for xG and xA (the S_team normalisers)."""
    p60 = rates["p_start"] * rates["availability"] * rates["p60_start"]
    ps = rates["p_start"] * rates["availability"]
    pshort = ps * (1 - rates["p60_start"]) + (1 - ps) * rates["p_sub"] * rates["availability"]
    e_frac = (p60 * rates["min60"] + pshort * rates["min_short"]) / 90
    sums = pd.DataFrame({"team": rates["team"], "s_xg": rates["share_xg"] * e_frac,
                         "s_xa": rates["share_xa"] * e_frac}).groupby("team").sum()
    return sums.clip(lower=1e-6)


def fixture_components(row, lam_for: float, lam_against: float, consts: LeagueConstants, scoring: dict,
                       s_xg: float = 1.0, s_xa: float = 1.0) -> dict:
    pos = row["pos"]
    p60, pshort = appearance_probs(row)
    comp = dict(appearance=scoring["long_play"] * p60 + scoring["short_play"] * pshort,
                goals=0.0, assists=0.0, clean_sheet=0.0, conceded=0.0, saves=0.0, yellow=0.0)
    p_no_goal = p_no_assist = 1.0
    e_frac = (p60 * row["min60"] + pshort * row["min_short"]) / 90
    for prob, minutes in ((p60, row["min60"]), (pshort, row["min_short"])):
        if prob <= 0:
            continue
        frac = minutes / 90
        team_goals = lam_for * consts.attributed_share
        # Normaliser conditional on him being on the pitch: swap his expected weight
        # for his weight in this state.
        wg, wa = row["share_xg"] * frac, row["share_xa"] * frac
        sg = max(s_xg - row["share_xg"] * e_frac + wg, 1e-6)
        sa = max(s_xa - row["share_xa"] * e_frac + wa, 1e-6)
        lam_g = team_goals * wg / sg
        lam_a = team_goals * consts.assists_per_goal * wa / sa
        comp["goals"] += prob * lam_g * scoring["goals_scored"][pos]
        comp["assists"] += prob * lam_a * scoring["assists"]
        p_no_goal -= prob * (1 - math.exp(-lam_g))
        p_no_assist -= prob * (1 - math.exp(-lam_a))
        comp["conceded"] += prob * expected_floor_div(lam_against * frac, 2) * scoring["goals_conceded"][pos]
        if pos == "GKP":
            comp["saves"] += prob * expected_floor_div(row["saves_per_xga"] * lam_against * frac, 3) * scoring["saves"]
        comp["yellow"] += prob * row["yellow_per90"] * frac * scoring["yellow_cards"]
    p_cs = p60 * math.exp(-lam_against * row["min60"] / 90)
    comp["clean_sheet"] = p_cs * scoring["clean_sheets"][pos]
    thr = scoring["defcon_threshold"].get(pos)
    comp["defcon"] = p60 * row["p_defcon"] * scoring["defcon_points"] if thr else 0.0
    comp["bonus"] = (p60 + pshort) * row["bonus_per_app"]
    comp["xp"] = sum(comp.values())
    comp.update(p60=p60, pshort=pshort, p_goal=1 - p_no_goal, p_assist=1 - p_no_assist, p_cs=p_cs,
                e_min=p60 * row["min60"] + pshort * row["min_short"])
    return comp


def project_gameweek(
    rates: pd.DataFrame,
    consts: LeagueConstants,
    ratings: TeamRatings,
    fixture_list: list[dict],
    gw: int,
    scoring: dict | None = None,
) -> pd.DataFrame:
    """One row per player with a fixture in `gw`: xP, its components and key probabilities."""
    scoring = scoring or DEFAULT_SCORING
    lams = fixture_lambdas(ratings, fixture_list, gw)
    sums = team_weight_sums(rates)
    by_team: dict[int, list] = {}
    for r in lams.itertuples():
        by_team.setdefault(r.team, []).append(r)

    out = []
    for element, row in rates.iterrows():
        fxs = by_team.get(row["team"], [])
        if not fxs:
            continue
        acc: dict = {}
        p_no = dict(p_goal=1.0, p_assist=1.0, p_cs=1.0, p_play=1.0)
        for fx in fxs:
            comp = fixture_components(row, fx.lam_for, fx.lam_against, consts, scoring,
                                      sums.at[row["team"], "s_xg"], sums.at[row["team"], "s_xa"])
            for k in ("xp", "appearance", "goals", "assists", "clean_sheet", "conceded", "saves",
                      "yellow", "defcon", "bonus", "e_min"):
                acc[k] = acc.get(k, 0.0) + comp[k]
            p_no["p_goal"] *= 1 - comp["p_goal"]
            p_no["p_assist"] *= 1 - comp["p_assist"]
            p_no["p_cs"] *= 1 - comp["p_cs"]
            p_no["p_play"] *= 1 - (comp["p60"] + comp["pshort"])
        acc.update({k: 1 - v for k, v in p_no.items()})
        acc["p_start"] = row["p_start"] * row["availability"]
        acc["lam_for"] = sum(f.lam_for for f in fxs)
        acc["lam_against"] = sum(f.lam_against for f in fxs)
        acc["opp_ids"] = [(f.opp, f.home) for f in fxs]
        acc.update(element=element, pos=row["pos"], team=row["team"])
        out.append(acc)
    cols = ["element", "team", "pos", "xp", "p_start", "p_play", "p_goal", "p_assist", "p_cs", "e_min",
            "appearance", "goals", "assists", "clean_sheet", "conceded", "saves", "yellow", "defcon",
            "bonus", "lam_for", "lam_against", "opp_ids"]
    return pd.DataFrame(out, columns=cols).set_index("element")


def best_xi(xp: dict[int, float], pos: dict[int, str], squad: list[int]) -> tuple[list[int], list[int]]:
    """Highest-xP legal XI from a 15-man squad -> (xi, bench ordered by xP, bench GK first)."""
    by_pos = {p: sorted([e for e in squad if pos[e] == p], key=lambda e: -xp.get(e, 0.0))
              for p in ("GKP", "DEF", "MID", "FWD")}
    xi = by_pos["GKP"][:1] + by_pos["DEF"][:3] + by_pos["MID"][:2] + by_pos["FWD"][:1]
    caps = {"DEF": 5, "MID": 5, "FWD": 3}
    rest = sorted([e for p in ("DEF", "MID", "FWD") for e in by_pos[p] if e not in xi], key=lambda e: -xp.get(e, 0.0))
    for e in rest:
        if len(xi) == 11:
            break
        if sum(pos[x] == pos[e] for x in xi) < caps[pos[e]]:
            xi.append(e)
    bench_gk = [e for e in by_pos["GKP"] if e not in xi]
    bench_out = sorted([e for e in squad if e not in xi and pos[e] != "GKP"], key=lambda e: -xp.get(e, 0.0))
    order = {"GKP": 0, "DEF": 1, "MID": 2, "FWD": 3}
    xi.sort(key=lambda e: (order[pos[e]], -xp.get(e, 0.0)))
    return xi, bench_gk + bench_out

