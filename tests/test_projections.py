"""Projection model tests on a synthetic season with known true parameters."""

import math

import numpy as np
import pytest
from synthetic import make_season

from fpl_hub.projections import (
    backtest,
    expected_points,
    inputs,
    league,
    player_model,
    scoring,
    simulate,
    team_model,
)
from fpl_hub.projections.simulate import SimResult
from fpl_hub.projections.squad import Squad, squad_points

NEXT_GW = 14


@pytest.fixture(scope="module")
def season():
    return make_season(played_gws=13, seed=1)


@pytest.fixture(scope="module")
def fitted(season):
    boot, fx = season["boot"], season["fixtures"]
    pgw = inputs.player_gw_frame(boot, season["lives"], fx)
    tfx = inputs.team_fixture_frame(pgw, fx)
    ratings = team_model.fit_team_ratings(tfx)
    rates, consts = player_model.fit_player_rates(pgw, boot, team_fx=tfx)
    proj = expected_points.project_gameweek(rates, consts, ratings, fx, NEXT_GW)
    return dict(pgw=pgw, tfx=tfx, ratings=ratings, rates=rates, consts=consts, proj=proj)


# --- building blocks ---------------------------------------------------------------

def test_poisson_clean_sheet_matches_palace_example():
    # Villa expected to score 1.96 -> Palace clean sheet ~14%.
    assert team_model.poisson_cs(1.96) == pytest.approx(0.1409, abs=1e-3)


def test_expected_floor_div_matches_brute_force():
    mu = 2.7
    brute = sum((x // 3) * math.exp(-mu) * mu**x / math.factorial(x) for x in range(60))
    assert expected_points.expected_floor_div(mu, 3) == pytest.approx(brute, rel=1e-9)
    assert expected_points.expected_floor_div(0.0, 2) == 0.0


def test_scoring_rules_override_only_well_formed_keys():
    boot = {"game_config": {"scoring": {
        "assists": 4,
        "goals_scored": {"GKP": 9, "DEF": 7, "MID": 6, "FWD": 5},
        "clean_sheets": {"DEF": 5},  # malformed: missing positions -> ignored
    }}}
    rules = scoring.scoring_rules(boot)
    assert rules["assists"] == 4
    assert rules["goals_scored"]["FWD"] == 5
    assert rules["clean_sheets"] == scoring.DEFAULT_SCORING["clean_sheets"]
    assert scoring.scoring_rules(None) == scoring.DEFAULT_SCORING


def test_availability_flags():
    assert player_model.availability({"status": "i"}) == 0.0
    assert player_model.availability({"status": "d", "chance_of_playing_next_round": 75}) == 0.75
    assert player_model.availability({"status": "d", "chance_of_playing_next_round": None}) == 0.5
    assert player_model.availability({"status": "a", "chance_of_playing_next_round": None}) == 1.0


def test_inputs_shapes(season, fitted):
    pgw, tfx = fitted["pgw"], fitted["tfx"]
    assert set(pgw["gw"]) == set(range(1, 14))
    assert len(tfx) == 2 * 10 * 13  # two rows per fixture, 10 fixtures per GW
    # Every fixture's xG for one side is the other side's xG against.
    merged = tfx.merge(tfx, left_on=["fixture", "team"], right_on=["fixture", "opp"])
    assert np.allclose(merged["xg_for_x"], merged["xg_against_y"])


# --- team model ----------------------------------------------------------------------

def test_team_ratings_recover_truth(season, fitted):
    r = fitted["ratings"]
    teams = sorted(season["attack"])
    att = np.corrcoef([season["attack"][t] for t in teams], [r.attack[t] for t in teams])[0, 1]
    dfn = np.corrcoef([season["defence"][t] for t in teams], [r.defence[t] for t in teams])[0, 1]
    assert att > 0.7 and dfn > 0.7
    assert r.home_rate > r.away_rate  # synthetic data has home advantage built in


def test_fixture_lambdas_clean_sheet_is_poisson_zero(season, fitted):
    lams = team_model.fixture_lambdas(fitted["ratings"], season["fixtures"], NEXT_GW)
    assert len(lams) == 20
    assert np.allclose(lams["p_cs"], np.exp(-lams["lam_against"]))


def test_empty_inputs_give_neutral_ratings():
    empty = inputs.team_fixture_frame(inputs.player_gw_frame(
        {"element_types": [], "elements": []}, {}, []), [])
    r = team_model.fit_team_ratings(empty)
    assert r.attack == {} and r.lam(1, 2, True) == r.home_rate


# --- player model --------------------------------------------------------------------

def test_player_rates_recover_roles(season, fitted):
    rates = fitted["rates"].copy()
    rates["role"] = [season["roles"][e][0] for e in rates.index]
    by_role = rates.groupby("role")["p_start"].mean()
    assert by_role["start"] > 0.9 and by_role["gk"] > 0.9
    assert by_role["bench"] == 0.0
    assert 0.3 < by_role["rotate"] < 0.7
    rates["true_share"] = [season["roles"][e][1] for e in rates.index]
    starters = rates[rates["role"] == "start"]
    assert np.corrcoef(starters["true_share"], starters["share_xg"])[0, 1] > 0.9


def test_league_constants(fitted):
    c = fitted["consts"]
    assert 0.6 < c.assists_per_goal < 0.9  # synthetic: 75% of goals assisted
    assert c.attributed_share == pytest.approx(1.0)  # synthetic has no own goals


# --- expected points -----------------------------------------------------------------

def test_projection_sane(fitted):
    proj = fitted["proj"]
    assert len(proj) == 20 * 15  # 15 players per team, one fixture each in GW14
    assert proj["xp"].between(0, 12).all()
    assert (proj["p_goal"] <= proj["p_play"] + 1e-9).all()
    # Expected goals across a team's players = team lambda * attributed share (conserved).
    goal_pts = {"GKP": 10, "DEF": 6, "MID": 5, "FWD": 4}
    team_goals = (proj["goals"] / proj["pos"].map(goal_pts)).groupby(proj["team"]).sum()
    lam = proj.groupby("team")["lam_for"].first()
    assert np.allclose(team_goals, lam * fitted["consts"].attributed_share, rtol=0.08)


def test_injured_player_projects_zero(season, fitted):
    boot = season["boot"]
    star = max(fitted["rates"].index, key=lambda e: fitted["rates"].at[e, "share_xg"])
    hurt = {**boot, "elements": [dict(el, status="i") if el["id"] == star else el for el in boot["elements"]]}
    rates, consts = player_model.fit_player_rates(fitted["pgw"], hurt, team_fx=fitted["tfx"])
    proj = expected_points.project_gameweek(rates, consts, fitted["ratings"], season["fixtures"], NEXT_GW)
    assert proj.at[star, "xp"] == 0.0
    # His teammates pick up the slack: team goals are conserved.
    team = rates.at[star, "team"]
    mates = [e for e in proj.index if proj.at[e, "team"] == team and e != star]
    assert proj.loc[mates, "goals"].sum() > fitted["proj"].loc[mates, "goals"].sum()


def test_double_gameweek_roughly_doubles(season, fitted):
    fx = [dict(f) for f in season["fixtures"]]
    extra = dict(fx[-1], id=9999, event=NEXT_GW, team_h=1, team_a=2, finished=False)
    proj2 = expected_points.project_gameweek(
        fitted["rates"], fitted["consts"], fitted["ratings"], fx + [extra], NEXT_GW)
    team1 = [e for e in proj2.index if proj2.at[e, "team"] == 1 and fitted["proj"].at[e, "xp"] > 2]
    ratio = proj2.loc[team1, "xp"].sum() / fitted["proj"].loc[team1, "xp"].sum()
    assert 1.6 < ratio < 2.4
    assert len(proj2.at[team1[0], "opp_ids"]) == 2


def test_best_xi_is_legal():
    pos = {1: "GKP", 2: "GKP", **{i: "DEF" for i in range(3, 8)}, **{i: "MID" for i in range(8, 13)},
           **{i: "FWD" for i in range(13, 16)}}
    xp = {e: float(e) for e in pos}  # forwards highest
    xi, bench = expected_points.best_xi(xp, pos, list(pos))
    kinds = [pos[e] for e in xi]
    assert len(xi) == 11 and kinds.count("GKP") == 1
    assert kinds.count("DEF") >= 3 and kinds.count("MID") >= 2 and kinds.count("FWD") >= 1
    assert pos[bench[0]] == "GKP" and len(bench) == 4


# --- simulation ----------------------------------------------------------------------

def test_simulation_mean_matches_analytic(season, fitted):
    sim = simulate.simulate_gameweek(fitted["rates"], fitted["consts"], fitted["ratings"],
                                     season["fixtures"], NEXT_GW, n_sims=20000, seed=11)
    analytic = fitted["proj"].loc[sim.elements, "xp"].to_numpy()
    diff = np.abs(sim.points.mean(axis=0) - analytic)
    assert diff.mean() < 0.03 and diff.max() < 0.12


def test_simulation_is_reproducible(season, fitted):
    args = (fitted["rates"], fitted["consts"], fitted["ratings"], season["fixtures"], NEXT_GW)
    a = simulate.simulate_gameweek(*args, n_sims=200, seed=5)
    b = simulate.simulate_gameweek(*args, n_sims=200, seed=5)
    assert np.array_equal(a.points, b.points)


# --- squads, autosubs, captaincy -----------------------------------------------------

POS15 = {1: "GKP", 2: "DEF", 3: "DEF", 4: "DEF", 5: "MID", 6: "MID", 7: "MID", 8: "MID", 9: "FWD",
         10: "FWD", 11: "FWD", 12: "GKP", 13: "DEF", 14: "MID", 15: "FWD"}


def _sim(points: dict[int, float], played: dict[int, bool]) -> SimResult:
    """One simulation: everyone plays and scores 2 unless told otherwise; non-players score 0."""
    els = np.array(sorted(POS15))
    ply = np.array([[played.get(e, True) for e in els]])
    pts = np.array([[points.get(e, 2.0) if played.get(e, True) else 0.0 for e in els]])
    return SimResult(els, pts, ply, ply * 90.0)


def test_autosub_respects_formation_and_bench_order():
    # XI is 3-4-3 (DEF 2-4, MID 5-8, FWD 9-11); bench: GK 12, DEF 13, MID 14, FWD 15.
    squad = Squad(list(range(1, 16)), captain=9, vice=5)
    # DEF 2 out, bench DEF 13 plays: like-for-like sub.
    assert squad_points(squad, _sim({13: 5.0}, {2: False}), POS15)[0] == 2.0 * 10 + 5.0 + 2.0
    # DEF 2 out and DEF 13 didn't play: MID 14 / FWD 15 would leave 2 DEF -> no sub.
    assert squad_points(squad, _sim({}, {2: False, 13: False}), POS15)[0] == 2.0 * 10 + 2.0
    # MID 6 out, DEF 13 didn't play: next in bench order is MID 14.
    assert squad_points(squad, _sim({14: 7.0}, {6: False, 13: False}), POS15)[0] == 2.0 * 10 + 7.0 + 2.0


def test_gk_autosub_and_vice_captain():
    squad = Squad(list(range(1, 16)), captain=9, vice=5)
    sim = _sim({12: 6.0, 5: 8.0}, {1: False, 9: False, 13: True})
    # GK 1 -> bench GK 12 (6 pts); captain 9 out -> bench DEF 13 is first outfield sub but
    # 9 is a FWD: removing him leaves 2 FWD, adding a DEF is legal -> 13 comes on (2 pts);
    # vice 5 doubles (8 extra).
    total = squad_points(squad, sim, POS15)[0]
    assert total == 6.0 + 2.0 * 8 + 8.0 + 2.0 + 8.0


def test_squad_from_picks_payload():
    payload = {"active_chip": "3xc", "picks": [
        {"element": e, "position": e, "is_captain": e == 9, "is_vice_captain": e == 5} for e in range(1, 16)]}
    sq = Squad.from_picks(payload)
    assert sq.picks == list(range(1, 16)) and sq.captain == 9 and sq.vice == 5
    assert sq.captain_multiplier == 3
    assert sq.with_captain(5).vice == 9  # old captain becomes vice


def test_captain_comparison_prefers_the_safer_lead():
    # Two sims. Candidate 9 scores 10 in both; candidate 10 scores 0 or 20.
    els = np.array(sorted(POS15))
    pts = np.full((2, 15), 2.0)
    pts[:, 8] = 10.0  # element 9
    pts[0, 9], pts[1, 9] = 0.0, 20.0  # element 10
    sim = SimResult(els, pts, np.ones_like(pts, dtype=bool), np.full_like(pts, 90.0))
    me = Squad(list(range(1, 16)), captain=9, vice=10)
    rival = league.Rival("Rival", total=100.0, squad=Squad(list(range(1, 16)), captain=9, vice=10))
    table = league.captain_comparison(me, 100.5, [rival], sim, POS15, [9, 10])
    by_cap = table.set_index("element")
    # Same expected points, but matching the rival's captain keeps the lead every time.
    assert by_cap.at[9, "Expected GW pts"] == pytest.approx(by_cap.at[10, "Expected GW pts"])
    assert by_cap.at[9, "P(top after GW)"] == 1.0
    assert by_cap.at[10, "P(top after GW)"] == 0.5
    assert table.iloc[0]["element"] == 9


# --- backtest ------------------------------------------------------------------------

def test_backtest_runs_and_scores(season):
    res = backtest.run_backtest(season["boot"], season["fixtures"], season["lives"], [10, 11, 12, 13])
    summary = res["summary"]
    assert list(summary["GW"]) == ["GW10", "GW11", "GW12", "GW13", "All"]
    overall = summary.iloc[-1]
    assert np.isfinite(overall["MAE model"]) and np.isfinite(overall["CS Brier"])
    assert 0 < overall["CS Brier"] < 0.25
    cal = backtest.calibration_table(res["teams"]["p_cs"], res["teams"]["cs"], bins=4)
    assert cal["n"].sum() == len(res["teams"])
