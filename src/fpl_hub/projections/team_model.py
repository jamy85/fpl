"""Team strength: multiplicative attack/defence ratings fitted to xG and goals.

Model (per team-fixture):  E[target_for] = base(home/away) * attack[team] * defence[opp]

- target is a blend of xG and actual goals (xg_weight), so the ratings lean on the
  steadier xG signal while still crediting finishing that persists.
- defence > 1 means the team CONCEDES more than average (it multiplies opponents).
- Fixtures are recency-weighted (half-life in GWs) and each rating is shrunk towards
  1.0 by `prior_matches` pseudo-fixtures, which keeps early-season ratings sane.
- Fitted by alternating weighted ratio updates (a Poisson-likelihood fixed point),
  normalised so the weighted mean attack and defence are both 1.

Clean-sheet probability then follows from a Poisson assumption: P(concede 0) = e^-lambda.
"""

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass
class TeamRatings:
    attack: dict[int, float]
    defence: dict[int, float]
    home_rate: float  # league-average target per home team-fixture
    away_rate: float
    latest_gw: int
    params: dict = field(default_factory=dict)

    def lam(self, team: int, opp: int, home: bool) -> float:
        base = self.home_rate if home else self.away_rate
        return base * self.attack.get(team, 1.0) * self.defence.get(opp, 1.0)


def recency_weights(gws: pd.Series, latest_gw: int, half_life_gws: float) -> np.ndarray:
    return np.power(0.5, (latest_gw - gws.to_numpy(dtype=float)) / half_life_gws)


def fit_team_ratings(
    team_fx: pd.DataFrame,
    *,
    xg_weight: float = 0.7,
    half_life_gws: float = 8.0,
    prior_matches: float = 4.0,
    iterations: int = 60,
) -> TeamRatings:
    params = dict(xg_weight=xg_weight, half_life_gws=half_life_gws, prior_matches=prior_matches)
    if team_fx.empty:
        return TeamRatings({}, {}, 1.4, 1.2, 0, params)

    df = team_fx.copy()
    latest = int(df["gw"].max())
    df["target"] = xg_weight * df["xg_for"] + (1 - xg_weight) * df["goals_for"]
    df["w"] = recency_weights(df["gw"], latest, half_life_gws)

    home = df["home"].astype(bool)
    home_rate = float(np.average(df.loc[home, "target"], weights=df.loc[home, "w"]))
    away_rate = float(np.average(df.loc[~home, "target"], weights=df.loc[~home, "w"]))
    df["base"] = np.where(home, home_rate, away_rate)
    mean_base = float(df["base"].mean())
    prior = prior_matches * mean_base

    teams = sorted(set(df["team"]) | set(df["opp"]))
    att = {t: 1.0 for t in teams}
    dfn = {t: 1.0 for t in teams}
    w, tgt, base = df["w"].to_numpy(), df["target"].to_numpy(), df["base"].to_numpy()
    team_arr, opp_arr = df["team"].to_numpy(), df["opp"].to_numpy()

    for _ in range(iterations):
        opp_def = np.array([dfn[o] for o in opp_arr])
        num = pd.Series(w * tgt).groupby(team_arr).sum()
        den = pd.Series(w * base * opp_def).groupby(team_arr).sum()
        att = {t: (num.get(t, 0.0) + prior) / (den.get(t, 0.0) + prior) for t in teams}

        team_att = np.array([att[t] for t in team_arr])
        num = pd.Series(w * tgt).groupby(opp_arr).sum()
        den = pd.Series(w * base * team_att).groupby(opp_arr).sum()
        dfn = {t: (num.get(t, 0.0) + prior) / (den.get(t, 0.0) + prior) for t in teams}

        a_mean, d_mean = np.mean(list(att.values())), np.mean(list(dfn.values()))
        att = {t: v / a_mean for t, v in att.items()}
        dfn = {t: v / d_mean for t, v in dfn.items()}

    # Absorb the normalisation into the base rates so lambdas stay on scale.
    team_att = np.array([att[t] for t in team_arr])
    opp_def = np.array([dfn[o] for o in opp_arr])
    scale = float(np.sum(w * tgt) / np.sum(w * base * team_att * opp_def))
    return TeamRatings(att, dfn, home_rate * scale, away_rate * scale, latest, params)


def fixture_lambdas(ratings: TeamRatings, fixture_list: list[dict], gw: int) -> pd.DataFrame:
    """One row per (team, fixture) in a GW: expected goals for/against, P(clean sheet)."""
    rows = []
    for f in fixture_list:
        if f.get("event") != gw:
            continue
        h, a = f["team_h"], f["team_a"]
        lam_h, lam_a = ratings.lam(h, a, True), ratings.lam(a, h, False)
        rows.append(dict(fixture=f["id"], team=h, opp=a, home=True, lam_for=lam_h, lam_against=lam_a))
        rows.append(dict(fixture=f["id"], team=a, opp=h, home=False, lam_for=lam_a, lam_against=lam_h))
    df = pd.DataFrame(rows, columns=["fixture", "team", "opp", "home", "lam_for", "lam_against"])
    df["p_cs"] = np.exp(-df["lam_against"].astype(float))
    return df


def poisson_cs(lam: float) -> float:
    """P(a Poisson(lam) side scores zero)."""
    return math.exp(-lam)
