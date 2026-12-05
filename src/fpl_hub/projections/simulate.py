"""Monte Carlo of one gameweek: the full points distribution, not just the mean.

Per fixture and simulation:
  1. each side's goals ~ Poisson(lambda) from the team model;
  2. each player draws an appearance state (60+, 1-59, none) from the same
     probabilities as expected_points.py;
  3. every goal is credited to an on-pitch player in proportion to share_xg * minutes/90
     among those on the pitch (goals are conserved; a fixed residual of
     1 - attributed_share covers own goals), and gets an FPL assist with probability
     assists_per_goal, credited the same way by share_xa (never to the scorer);
  4. goals conceded while on the pitch are a binomial thinning of the opponent's goals,
     which also decides clean sheets; saves, DefCon and yellows are independent draws.

Because teammates share one goal count, the simulation keeps the correlations the
mini-league maths needs (owning three Bournemouth players is one bet, not three).
Bonus is added as its expected value - a known simplification.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from fpl_hub.projections.player_model import LeagueConstants
from fpl_hub.projections.scoring import DEFAULT_SCORING
from fpl_hub.projections.team_model import TeamRatings, fixture_lambdas


@dataclass
class SimResult:
    elements: np.ndarray  # (P,) element ids
    points: np.ndarray  # (N, P) FPL points (bonus as expected value)
    played: np.ndarray  # (N, P) bool: any minutes in the GW
    minutes: np.ndarray  # (N, P)

    @property
    def index(self) -> dict[int, int]:
        return {int(e): i for i, e in enumerate(self.elements)}


def _draw(rng: np.random.Generator, weights: np.ndarray) -> np.ndarray:
    """Categorical draw per row of an (N, K) non-negative weight matrix -> (N,) indices."""
    cum = np.cumsum(weights, axis=1)
    r = rng.random(weights.shape[0])[:, None] * cum[:, -1:]
    return np.minimum((cum < r).sum(axis=1), weights.shape[1] - 1)


def _normalised(w: np.ndarray, residual: float) -> np.ndarray:
    """Rows scaled to sum to (1 - residual), plus a residual column (all residual if empty)."""
    total = w.sum(axis=1, keepdims=True)
    w = np.where(total > 0, w / np.maximum(total, 1e-12) * (1 - residual), 0.0)
    return np.hstack([w, 1 - w.sum(axis=1, keepdims=True)])


def _simulate_side(rng, players: pd.DataFrame, goals_for: np.ndarray, goals_against: np.ndarray,
                   lam_against: float, consts: LeagueConstants, scoring: dict) -> tuple[np.ndarray, np.ndarray]:
    n, p = goals_for.shape[0], len(players)
    avail = players["availability"].to_numpy()
    ps = players["p_start"].to_numpy() * avail
    psub = players["p_sub"].to_numpy() * avail
    p60 = ps * players["p60_start"].to_numpy()
    pshort = ps * (1 - players["p60_start"].to_numpy()) + (1 - ps) * psub

    u = rng.random((n, p))
    s60 = u < p60
    sshort = (u >= p60) & (u < p60 + pshort)
    minutes = s60 * players["min60"].to_numpy() + sshort * players["min_short"].to_numpy()
    frac = minutes / 90

    goals = np.zeros((n, p))
    assists = np.zeros((n, p))
    wg = _normalised(players["share_xg"].to_numpy() * frac, 1 - consts.attributed_share)
    wa_base = players["share_xa"].to_numpy() * frac
    rows = np.arange(n)
    for g in range(int(goals_for.max(initial=0))):
        active = goals_for > g
        scorer = _draw(rng, wg)
        hit = active & (scorer < p)
        goals[rows[hit], scorer[hit]] += 1
        wa = wa_base.copy()
        wa[rows[hit], scorer[hit]] = 0.0
        assister = _draw(rng, _normalised(wa, 0.0))
        has_assist = active & (rng.random(n) < consts.assists_per_goal) & (assister < p)
        assists[rows[has_assist], assister[has_assist]] += 1

    conceded = rng.binomial(np.broadcast_to(goals_against[:, None], (n, p)), np.clip(frac, 0, 1))
    pos = players["pos"].to_numpy()
    gp = np.array([scoring["goals_scored"][x] for x in pos])
    csp = np.array([scoring["clean_sheets"][x] for x in pos])
    gcp = np.array([scoring["goals_conceded"][x] for x in pos])
    has_defcon = np.array([bool(scoring["defcon_threshold"].get(x)) for x in pos])
    is_gk = pos == "GKP"

    saves = rng.poisson(players["saves_per_xga"].to_numpy() * lam_against * frac) * is_gk
    defcon = s60 & has_defcon & (rng.random((n, p)) < players["p_defcon"].to_numpy())
    yellow = rng.random((n, p)) < players["yellow_per90"].to_numpy() * frac
    played = minutes > 0

    points = (
        scoring["long_play"] * s60 + scoring["short_play"] * sshort
        + gp * goals + scoring["assists"] * assists
        + csp * (s60 & (conceded == 0))
        + gcp * (conceded // 2)
        + scoring["saves"] * (saves // 3)
        + scoring["defcon_points"] * defcon
        + scoring["yellow_cards"] * yellow
        + played * players["bonus_per_app"].to_numpy()
    )
    return points, minutes


def simulate_gameweek(
    rates: pd.DataFrame,
    consts: LeagueConstants,
    ratings: TeamRatings,
    fixture_list: list[dict],
    gw: int,
    *,
    scoring: dict | None = None,
    n_sims: int = 5000,
    seed: int = 0,
) -> SimResult:
    scoring = scoring or DEFAULT_SCORING
    rng = np.random.default_rng(seed)
    lams = fixture_lambdas(ratings, fixture_list, gw)
    elements = rates.index.to_numpy()
    col = {int(e): i for i, e in enumerate(elements)}
    points = np.zeros((n_sims, len(elements)))
    minutes = np.zeros((n_sims, len(elements)))

    for fixture_id, pair in lams.groupby("fixture"):
        home = pair[pair["home"]].iloc[0]
        away = pair[~pair["home"]].iloc[0]
        g_home = rng.poisson(home["lam_for"], n_sims)
        g_away = rng.poisson(away["lam_for"], n_sims)
        for side, gf, ga in ((home, g_home, g_away), (away, g_away, g_home)):
            players = rates[rates["team"] == side["team"]]
            if players.empty:
                continue
            pts, mins = _simulate_side(rng, players, gf, ga, side["lam_against"], consts, scoring)
            idx = [col[int(e)] for e in players.index]
            points[:, idx] += pts
            minutes[:, idx] += mins
    return SimResult(elements, points, minutes > 0, minutes)
