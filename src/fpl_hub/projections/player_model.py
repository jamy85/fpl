"""Player layer: how much a player plays and how much of his team's output he takes.

Every rate is a recency-weighted ratio shrunk towards its position average by a few
pseudo-observations, so a player with two good games doesn't look like Haaland:

    rate = (sum w*numerator + k*prior*unit) / (sum w*denominator + k*unit)

Rates (per player):
    p_start        starts per team fixture (window starts at his first appearance)
    p60_start      share of starts lasting 60+ minutes
    p_sub          sub appearances per fixture he didn't start
    min60, min_short  average minutes in 60+ and 1-59 minute appearances
    share_xg       his xG / team xG while he was on the pitch
    share_xa       his xA / team xA while he was on the pitch
    p_defcon       share of 60+ appearances reaching the DefCon threshold
    saves_per_xga  GK saves per unit of opponent xG while on the pitch
    bonus_per_app, yellow_per90
    availability   from bootstrap status / chance_of_playing_next_round
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from fpl_hub.projections.scoring import DEFAULT_SCORING


@dataclass
class LeagueConstants:
    assists_per_goal: float  # FPL assists awarded per goal scored, league-wide
    attributed_share: float = 0.97  # share of team goals credited to a player (rest: own goals)


_UNAVAILABLE = {"i", "s", "u", "n"}


def availability(el: dict) -> float:
    """Probability the player is available, from bootstrap status + news chance."""
    if el.get("status") in _UNAVAILABLE:
        return 0.0
    chance = el.get("chance_of_playing_next_round")
    if chance is not None:
        return max(0.0, min(1.0, float(chance) / 100))
    return 0.5 if el.get("status") == "d" else 1.0


def _shrunk(num: pd.Series, den: pd.Series, prior: pd.Series | float, k: float, unit: float = 1.0) -> pd.Series:
    return (num + k * prior * unit) / (den + k * unit)


def fit_player_rates(
    player_gw: pd.DataFrame,
    boot: dict,
    *,
    half_life_gws: float = 4.0,
    use_availability: bool = True,
    scoring: dict | None = None,
    team_fx: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, LeagueConstants]:
    """One row per player (indexed by element id) with the rates above.

    team_fx (inputs.team_fixture_frame) is only used for the league constant
    `attributed_share` = player goals / team goals.
    """
    scoring = scoring or DEFAULT_SCORING
    positions = {et["id"]: et["singular_name_short"] for et in boot["element_types"]}
    elements = {el["id"]: el for el in boot["elements"]}
    out_cols = ["pos", "team", "p_start", "p60_start", "p_sub", "min60", "min_short",
                "share_xg", "share_xa", "p_defcon", "saves_per_xga", "bonus_per_app",
                "yellow_per90", "availability"]

    if player_gw.empty:
        rows = []
        for el in boot["elements"]:
            rows.append(dict(element=el["id"], pos=positions[el["element_type"]], team=el["team"],
                             p_start=0.0, p60_start=0.85, p_sub=0.0, min60=88.0, min_short=25.0,
                             share_xg=0.0, share_xa=0.0, p_defcon=0.0, saves_per_xga=0.0,
                             bonus_per_app=0.0, yellow_per90=0.0,
                             availability=availability(el) if use_availability else 1.0))
        return pd.DataFrame(rows).set_index("element")[out_cols], LeagueConstants(0.7)

    df = player_gw.copy()
    latest = int(df["gw"].max())
    df["w"] = np.power(0.5, (latest - df["gw"].astype(float)) / half_life_gws)

    # Window: from each player's first appearance onwards (new signings, returners).
    first = df[df["minutes"] > 0].groupby("element")["gw"].min()
    df["first_gw"] = df["element"].map(first)
    df = df[df["first_gw"].notna() & (df["gw"] >= df["first_gw"])].copy()

    single = df["n_fix"] == 1
    df["on_frac"] = df["minutes"] / (90.0 * df["n_fix"])
    df["xg_base"] = df["team_xg"] * df["on_frac"]
    df["xga_base"] = df["team_xga"] * df["on_frac"]
    df["n60"] = np.minimum(df["starts"], np.floor(df["minutes"] / 60))
    df["sub_app"] = ((df["minutes"] > 0) & (df["starts"] == 0)).astype(float)
    df["not_started"] = (df["n_fix"] - df["starts"]).clip(lower=0)
    df["apps"] = np.where(df["minutes"] > 0, np.maximum(df["starts"], 1), 0)
    df["app60_single"] = (single & (df["minutes"] >= 60)).astype(float)
    df["app_short_single"] = (single & (df["minutes"] > 0) & (df["minutes"] < 60)).astype(float)
    thr = df["pos"].map(lambda p: scoring["defcon_threshold"].get(p) or np.inf)
    df["defcon_hit"] = (df["app60_single"] > 0) & (df["defensive_contribution"] >= thr)

    # Team xA per GW from the unfiltered frame (every teammate counts, not just this window).
    team_xa = player_gw.groupby(["team", "gw"])["expected_assists"].sum()
    df["team_xa"] = [team_xa.get((t, g), 0.0) for t, g in zip(df["team"], df["gw"])]
    df["xa_base"] = df["team_xa"] * df["on_frac"]

    w = df["w"]
    cols = {
        "starts": "starts", "n_fix": "n_fix", "n60": "n60", "sub_app": "sub_app",
        "not_started": "not_started", "expected_goals": "expected_goals", "xg_base": "xg_base",
        "expected_assists": "expected_assists", "xa_base": "xa_base", "saves": "saves",
        "xga_base": "xga_base", "bonus": "bonus", "apps": "apps", "yellow_cards": "yellow_cards",
        "minutes": "minutes", "app60_single": "app60_single", "defcon_hit": "defcon_hit",
    }
    weighted = pd.DataFrame({k: w * df[v].astype(float) for k, v in cols.items()})
    weighted["element"] = df["element"].to_numpy()
    agg = weighted.groupby("element").sum()

    # Minutes-per-appearance averages from single-fixture GWs (unweighted is fine).
    m60 = df[df["app60_single"] > 0].groupby("element")["minutes"].mean()
    msh = df[df["app_short_single"] > 0].groupby("element")["minutes"].mean()

    pos = pd.Series({e: positions[elements[e]["element_type"]] for e in agg.index if e in elements})
    agg = agg.loc[pos.index]
    agg["pos"] = pos

    def pos_prior(num: str, den: str) -> pd.Series:
        sums = agg.groupby("pos")[[num, den]].sum()
        ratio = (sums[num] / sums[den].replace(0, np.nan)).fillna(0.0)
        return agg["pos"].map(ratio)

    mean_team_xg = float(df.groupby(["team", "gw"])["team_xg"].first().mean() or 1.3)
    rates = pd.DataFrame(index=agg.index)
    rates["pos"] = agg["pos"]
    rates["team"] = [elements[e]["team"] for e in agg.index]
    rates["p_start"] = (agg["starts"] / agg["n_fix"].replace(0, np.nan)).fillna(0.0).clip(0, 1)
    rates["p60_start"] = _shrunk(agg["n60"], agg["starts"], 0.85, k=1.0).clip(0, 1)
    rates["p_sub"] = _shrunk(agg["sub_app"], agg["not_started"], 0.25, k=1.0).clip(0, 1)
    rates["min60"] = m60.reindex(agg.index).fillna(88.0)
    rates["min_short"] = msh.reindex(agg.index).fillna(25.0)
    rates["share_xg"] = _shrunk(agg["expected_goals"], agg["xg_base"], pos_prior("expected_goals", "xg_base"),
                                k=3.0, unit=mean_team_xg).clip(lower=0)
    rates["share_xa"] = _shrunk(agg["expected_assists"], agg["xa_base"], pos_prior("expected_assists", "xa_base"),
                                k=3.0, unit=mean_team_xg).clip(lower=0)
    rates["p_defcon"] = _shrunk(agg["defcon_hit"], agg["app60_single"], pos_prior("defcon_hit", "app60_single"),
                                k=3.0).clip(0, 1)
    rates["saves_per_xga"] = _shrunk(agg["saves"], agg["xga_base"], pos_prior("saves", "xga_base"),
                                     k=3.0, unit=mean_team_xg).clip(lower=0)
    rates["bonus_per_app"] = _shrunk(agg["bonus"], agg["apps"], pos_prior("bonus", "apps"), k=3.0).clip(lower=0)
    rates["yellow_per90"] = _shrunk(agg["yellow_cards"], agg["minutes"] / 90, pos_prior("yellow_cards", "minutes") * 90,
                                    k=3.0).clip(lower=0)

    # Players who have never appeared still need a row (zero minutes expected).
    missing = [e for e in elements if e not in rates.index]
    if missing:
        blank = pd.DataFrame(index=pd.Index(missing, name="element"))
        blank["pos"] = [positions[elements[e]["element_type"]] for e in missing]
        blank["team"] = [elements[e]["team"] for e in missing]
        for c, v in dict(p_start=0.0, p60_start=0.85, p_sub=0.0, min60=88.0, min_short=25.0,
                         share_xg=0.0, share_xa=0.0, p_defcon=0.0, saves_per_xga=0.0,
                         bonus_per_app=0.0, yellow_per90=0.0).items():
            blank[c] = v
        rates = pd.concat([rates, blank])

    rates["availability"] = [availability(elements[e]) if use_availability else 1.0 for e in rates.index]
    rates.index.name = "element"

    goals = float(player_gw["goals_scored"].sum())
    assists = float(player_gw["assists"].sum())
    team_goals = float(team_fx["goals_for"].sum()) if team_fx is not None and not team_fx.empty else 0.0
    consts = LeagueConstants(
        assists_per_goal=min(0.95, assists / goals) if goals else 0.7,
        attributed_share=min(1.0, goals / team_goals) if team_goals else 0.97,
    )
    return rates[out_cols], consts
