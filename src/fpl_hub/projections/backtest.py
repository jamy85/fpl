"""Rolling out-of-sample check: fit on GWs before k, project GW k, score against GW k.

Reported per GW and overall:
- MAE of projected vs actual FPL points, next to a naive "form" baseline (mean points
  per GW over the previous 4 GWs) - if the model can't beat that, don't trust it;
- Brier score of team clean-sheet probabilities and of player P(score), each with a
  Brier skill score against always forecasting the base rate (BSS > 0 = useful).

Availability flags are switched off: bootstrap only holds TODAY's injury news, which
would leak into past GWs.
"""

import numpy as np
import pandas as pd

from fpl_hub.projections import expected_points, inputs, player_model, team_model


def _brier(p: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    if len(p) == 0:
        return float("nan"), float("nan")
    brier = float(np.mean((p - y) ** 2))
    ref = float(np.mean((y.mean() - y) ** 2))
    return brier, (1 - brier / ref) if ref > 0 else float("nan")


def run_backtest(boot: dict, fixture_list: list[dict], lives: dict[int, dict], gws: list[int],
                 baseline_window: int = 4) -> dict[str, pd.DataFrame]:
    player_rows, team_rows = [], []
    for gw in gws:
        train = {g: p for g, p in lives.items() if g < gw}
        if not train or gw not in lives:
            continue
        pgw = inputs.player_gw_frame(boot, train, fixture_list)
        tfx = inputs.team_fixture_frame(pgw, fixture_list)
        ratings = team_model.fit_team_ratings(tfx)
        rates, consts = player_model.fit_player_rates(pgw, boot, use_availability=False, team_fx=tfx)
        proj = expected_points.project_gameweek(rates, consts, ratings, fixture_list, gw)

        actual = {el["id"]: el["stats"] for el in lives[gw]["elements"]}
        recent = pgw[pgw["gw"] > gw - 1 - baseline_window]
        form = recent.groupby("element")["total_points"].sum() / max(1, min(baseline_window, len(train)))
        for e, r in proj.iterrows():
            st = actual.get(e, {})
            player_rows.append(dict(
                gw=gw, element=e, pos=r["pos"], xp=r["xp"], p_goal=r["p_goal"], p_play=r["p_play"],
                form=float(form.get(e, 0.0)), actual=float(st.get("total_points", 0) or 0),
                scored=float(float(st.get("goals_scored", 0) or 0) > 0),
                played=float(float(st.get("minutes", 0) or 0) > 0),
            ))

        lams = team_model.fixture_lambdas(ratings, fixture_list, gw)
        results = {f["id"]: f for f in inputs.finished_fixtures(fixture_list) if f["event"] == gw}
        for r in lams.itertuples():
            f = results.get(r.fixture)
            if f is None:
                continue
            conceded = f["team_a_score"] if r.home else f["team_h_score"]
            team_rows.append(dict(gw=gw, team=r.team, p_cs=r.p_cs, lam_against=r.lam_against,
                                  cs=float(conceded == 0)))

    players = pd.DataFrame(player_rows)
    teams = pd.DataFrame(team_rows)
    return {"players": players, "teams": teams, "summary": summarise(players, teams)}


def summarise(players: pd.DataFrame, teams: pd.DataFrame) -> pd.DataFrame:
    """One row per GW plus an 'All' row. Player metrics use likely or actual starters."""
    if players.empty:
        return pd.DataFrame()
    rows = []
    for label, p_sub, t_sub in [(g, players[players.gw == g], teams[teams.gw == g]) for g in sorted(players.gw.unique())] + [
        ("All", players, teams)
    ]:
        relevant = p_sub[(p_sub.p_play > 0.5) | (p_sub.played > 0)]
        cs_brier, cs_bss = _brier(t_sub["p_cs"].to_numpy(), t_sub["cs"].to_numpy()) if not t_sub.empty else (np.nan, np.nan)
        g_brier, g_bss = _brier(relevant["p_goal"].to_numpy(), relevant["scored"].to_numpy())
        rows.append({
            "GW": label if label == "All" else f"GW{label}",
            "Players": len(relevant),
            "MAE model": float(np.mean(np.abs(relevant.xp - relevant.actual))),
            "MAE form baseline": float(np.mean(np.abs(relevant.form - relevant.actual))),
            "Corr model": float(np.corrcoef(relevant.xp, relevant.actual)[0, 1]) if len(relevant) > 2 else np.nan,
            "CS Brier": cs_brier,
            "CS skill": cs_bss,
            "Goal Brier": g_brier,
            "Goal skill": g_bss,
        })
    return pd.DataFrame(rows)


def calibration_table(p: pd.Series, y: pd.Series, bins: int = 8) -> pd.DataFrame:
    """Mean forecast vs observed frequency by forecast bin (for a reliability chart)."""
    df = pd.DataFrame({"p": p, "y": y})
    df["bin"] = pd.qcut(df["p"], q=bins, duplicates="drop")
    out = df.groupby("bin", observed=True).agg(forecast=("p", "mean"), observed=("y", "mean"), n=("y", "size"))
    return out.reset_index(drop=True)
