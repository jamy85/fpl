"""Projections page: model xP, fixture outlook, captaincy vs your mini-league, backtest."""

import pandas as pd
import streamlit as st

from fpl_hub import config
from fpl_hub.core import transforms
from fpl_hub.data_access import fpl_api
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
from fpl_hub.projections.squad import Squad


def _finished_gws(boot: dict) -> tuple[int, ...]:
    return tuple(e["id"] for e in transforms.finished_events(boot))


@st.cache_data(ttl=config.BOOTSTRAP_TTL_S, show_spinner="Fitting the projection model…")
def _fit(target_gw: int, finished: tuple[int, ...]) -> dict:
    boot, fx = fpl_api.bootstrap(), fpl_api.fixtures()
    lives = {g: fpl_api.event_live(g) for g in finished}
    rules = scoring.scoring_rules(boot)
    pgw = inputs.player_gw_frame(boot, lives, fx)
    tfx = inputs.team_fixture_frame(pgw, fx)
    ratings = team_model.fit_team_ratings(tfx)
    rates, consts = player_model.fit_player_rates(pgw, boot, scoring=rules, team_fx=tfx)
    proj = expected_points.project_gameweek(rates, consts, ratings, fx, target_gw, rules)
    return dict(ratings=ratings, rates=rates, consts=consts, proj=proj, rules=rules)


@st.cache_data(ttl=config.BOOTSTRAP_TTL_S, show_spinner="Simulating the gameweek…")
def _simulate(target_gw: int, finished: tuple[int, ...]):
    m = _fit(target_gw, finished)
    return simulate.simulate_gameweek(
        m["rates"], m["consts"], m["ratings"], fpl_api.fixtures(), target_gw,
        scoring=m["rules"], n_sims=config.PROJECTION_SIMS, seed=config.PROJECTION_SEED,
    )


def _opp_label(opp_ids: list, teams: dict) -> str:
    return " + ".join(f"{teams[o]['short_name']} ({'H' if home else 'A'})" for o, home in opp_ids)


def _fixture_outlook(m: dict, boot: dict, target_gw: int) -> None:
    teams = transforms.team_lookup(boot)
    lams = team_model.fixture_lambdas(m["ratings"], fpl_api.fixtures(), target_gw)
    rows = []
    for _, pair in lams.groupby("fixture"):
        h, a = pair[pair["home"]].iloc[0], pair[~pair["home"]].iloc[0]
        rows.append({
            "Home": teams[h["team"]]["short_name"], "Away": teams[a["team"]]["short_name"],
            "Home xG": h["lam_for"], "Away xG": a["lam_for"],
            "Home CS": h["p_cs"], "Away CS": a["p_cs"],
        })
    st.dataframe(
        pd.DataFrame(rows), hide_index=True, width="stretch",
        column_config={
            "Home xG": st.column_config.NumberColumn(format="%.2f"),
            "Away xG": st.column_config.NumberColumn(format="%.2f"),
            "Home CS": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1),
            "Away CS": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1),
        },
    )


def _player_table(m: dict, boot: dict) -> pd.DataFrame:
    teams = transforms.team_lookup(boot)
    players = transforms.players_frame(boot).set_index("id")
    proj = m["proj"]
    df = pd.DataFrame({
        "Player": players.loc[proj.index, "Player"],
        "Team": players.loc[proj.index, "Team"],
        "Pos": proj["pos"],
        "Price": players.loc[proj.index, "Price"],
        "Opp": [_opp_label(o, teams) for o in proj["opp_ids"]],
        "xP": proj["xp"],
        "Start": proj["p_start"],
        "Goal": proj["p_goal"],
        "Assist": proj["p_assist"],
        "Clean sheet": proj["p_cs"],
        "Exp. mins": proj["e_min"],
        "Selected %": players.loc[proj.index, "Selected %"],
        "News": players.loc[proj.index, "News"],
    })
    return df.sort_values("xP", ascending=False)


def _show_players(table: pd.DataFrame) -> None:
    c1, c2, c3 = st.columns([2, 3, 2])
    with c1:
        pos = st.multiselect("Position", ["GKP", "DEF", "MID", "FWD"], key="proj_pos")
    with c2:
        team_pick = st.multiselect("Team", sorted(table["Team"].unique()), key="proj_team")
    with c3:
        lo, hi = float(table["Price"].min()), float(table["Price"].max())
        max_price = st.slider("Max price (£M)", lo, hi, hi, 0.5, key="proj_price")
    view = table[table["Price"] <= max_price]
    if pos:
        view = view[view["Pos"].isin(pos)]
    if team_pick:
        view = view[view["Team"].isin(team_pick)]
    pct = {c: st.column_config.NumberColumn(format="percent") for c in ("Start", "Goal", "Assist", "Clean sheet")}
    st.dataframe(
        view.reset_index(drop=True), width="stretch", height=420,
        column_config={"xP": st.column_config.NumberColumn(format="%.2f"),
                       "Exp. mins": st.column_config.NumberColumn(format="%.0f"),
                       "Price": st.column_config.NumberColumn(format="£%.1f"), **pct},
    )


def _captaincy(m: dict, boot: dict, target_gw: int, finished: tuple[int, ...]) -> None:
    league_id = st.session_state.get("league_id")
    if not league_id:
        st.info("Enter your mini-league ID in the sidebar to compare captains against your rivals.")
        return
    picks_gw = transforms.current_event_id(boot)
    if picks_gw is None:
        st.info("Squads become visible after the first deadline.")
        return
    members = fpl_api.league_standings(league_id)["standings"]["results"]
    names = {m_["entry"]: m_["player_name"] for m_ in members}
    me = st.selectbox("Which manager are you?", list(names), format_func=names.get, key="proj_me")

    squads = {}
    for e in names:
        payload = fpl_api.entry_picks(e, picks_gw)
        if payload is not None:
            squads[e] = Squad.from_picks(payload)
    if me not in squads:
        st.info(f"Your GW{picks_gw} squad isn't visible yet.")
        return

    pos_names = transforms.position_lookup(boot)
    pos = {el["id"]: pos_names[el["element_type"]] for el in boot["elements"]}
    web = {el["id"]: el["web_name"] for el in boot["elements"]}
    xp = m["proj"]["xp"].to_dict()
    mine = squads[me]
    candidates = sorted(mine.picks[:11], key=lambda e: -xp.get(e, 0.0))[: config.PROJECTION_CAPTAIN_CANDIDATES]
    totals = {r["entry"]: r["total"] for r in members}
    rivals = sorted(
        (league.Rival(names[e], totals[e], s) for e, s in squads.items() if e != me),
        key=lambda r: -r.total,
    )
    sim = _simulate(target_gw, finished)
    table = league.captain_comparison(mine, totals[me], rivals, sim, pos, candidates, web)

    # Keep the three rivals closest on total points; the rest clutter a phone screen.
    nearest = sorted(rivals, key=lambda r: abs(r.total - totals[me]))[:3]
    keep = ["Captain", "Expected GW pts", "Bad week (10th pct)", "Good week (90th pct)"]
    if rivals:
        keep += ["P(top after GW)", "Expected lead"] + [f"P(beat {r.name})" for r in nearest]
    fmt = {c: st.column_config.NumberColumn(format="%.1f") for c in keep[1:4] + ["Expected lead"]}
    fmt.update({c: st.column_config.NumberColumn(format="percent") for c in keep if c.startswith("P(")})
    st.dataframe(table[[c for c in keep if c in table.columns]], hide_index=True, width="stretch",
                 column_config=fmt)

    xi, bench = expected_points.best_xi(xp, pos, mine.picks)
    st.caption(
        f"Model's highest-xP XI from your GW{picks_gw} squad: {', '.join(web[e] for e in xi)}. "
        f"Bench: {', '.join(web[e] for e in bench)}."
    )
    in_progress = picks_gw not in finished
    st.caption(
        "Assumes everyone keeps their GW{0} squad and captain (rivals' new picks are hidden until the "
        "deadline), no chips, and bonus at its expected value. Ties count as half a win.{1}".format(
            picks_gw, f" GW{picks_gw} is still in progress, so league totals are provisional." if in_progress else ""
        )
    )


def _backtest(boot: dict, finished: tuple[int, ...]) -> None:
    if len(finished) < 4:
        st.info("The backtest needs at least four finished gameweeks.")
        return
    n = st.slider("Gameweeks to test", 2, min(10, len(finished) - 2), min(6, len(finished) - 2), key="bt_n")
    if not st.button("Run backtest", key="bt_run"):
        return
    gws = list(finished[-n:])
    lives = {g: fpl_api.event_live(g) for g in finished}
    with st.spinner("Refitting the model once per gameweek…"):
        res = backtest.run_backtest(boot, fpl_api.fixtures(), lives, gws)
    st.dataframe(res["summary"], hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(format="%.3f")
                                for c in res["summary"].columns if c not in ("GW", "Players")})
    st.caption(
        "MAE: lower is better - the model should beat the 4-GW form baseline. "
        "Skill: Brier skill score vs always forecasting the base rate; above 0 means the "
        "probabilities carry information. Today's injury flags are ignored here to avoid hindsight."
    )
    if not res["teams"].empty:
        st.markdown("**Clean-sheet calibration** (forecast vs how often it happened)")
        st.dataframe(backtest.calibration_table(res["teams"]["p_cs"], res["teams"]["cs"], bins=5),
                     hide_index=True, width="stretch")


def render() -> None:
    st.title("🔮 Projections")
    boot = fpl_api.bootstrap()
    nxt = transforms.next_event(boot)
    finished = _finished_gws(boot)
    if nxt is None:
        st.info("No upcoming gameweek - the season is over.")
        return
    if not finished:
        st.info("Projections start once the first gameweek has been played.")
        return
    target_gw = nxt["id"]
    st.caption(
        f"Model projections for GW{target_gw}, fitted on GW1-{finished[-1]}: team attack/defence from xG "
        "and goals, player minutes and shares of team xG/xA, FPL scoring rules. A model, not a promise - "
        "check the backtest below before leaning on it."
    )
    m = _fit(target_gw, finished)

    tab_cap, tab_players, tab_fixtures, tab_bt = st.tabs(
        ["Captain vs your league", "Player projections", "Fixture outlook", "Backtest"]
    )
    with tab_cap:
        _captaincy(m, boot, target_gw, finished)
    with tab_players:
        _show_players(_player_table(m, boot))
    with tab_fixtures:
        _fixture_outlook(m, boot, target_gw)
    with tab_bt:
        _backtest(boot, finished)
