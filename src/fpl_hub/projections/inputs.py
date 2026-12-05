"""Raw FPL payloads -> the two tidy frames every model step reads. Pure, no I/O.

Field names used here beyond docs/fpl-api.md are listed in REQUIRED_* below and are
checked against the live API by scripts/check_projection_fields.py.

Approximations (documented, deliberate):
- A player's team is his CURRENT team from bootstrap - mid-season moves between
  Premier League clubs are rare and only blur that player's history.
- In a double gameweek the API's live stats are per GW, not per fixture, so a team's
  GW xG is split equally across its fixtures (goals are exact, from fixtures/).
"""

import pandas as pd

# Live (event/{gw}/live/) per-player stats the model reads.
REQUIRED_LIVE_STATS = (
    "minutes",
    "goals_scored",
    "assists",
    "expected_goals",
    "expected_assists",
    "bonus",
    "saves",
    "yellow_cards",
    "total_points",
)
# Read if present. Without `starts`, 45+ minutes is used as a start proxy; without
# `defensive_contribution`, DefCon probabilities come out as 0.
OPTIONAL_LIVE_STATS = ("starts", "defensive_contribution")
REQUIRED_FIXTURE_FIELDS = ("id", "event", "team_h", "team_a", "team_h_score", "team_a_score", "finished")

_NUMERIC = REQUIRED_LIVE_STATS + OPTIONAL_LIVE_STATS


def _num(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def finished_fixtures(fixture_list: list[dict]) -> list[dict]:
    return [f for f in fixture_list if f.get("finished") and f.get("event")]


def fixtures_per_team_gw(fixture_list: list[dict]) -> dict[tuple[int, int], int]:
    """(team, gw) -> number of fixtures that team has in that GW (any status)."""
    counts: dict[tuple[int, int], int] = {}
    for f in fixture_list:
        if not f.get("event"):
            continue
        for team in (f["team_h"], f["team_a"]):
            counts[(team, f["event"])] = counts.get((team, f["event"]), 0) + 1
    return counts


def player_gw_frame(boot: dict, lives: dict[int, dict], fixture_list: list[dict]) -> pd.DataFrame:
    """One row per (player, finished GW) with his stats and his team's GW context.

    lives maps GW id -> event/{gw}/live/ payload. Rows are kept for players with 0
    minutes too: they are the denominators of the start-rate estimates.
    Adds: pos, team, n_fix (team fixtures that GW), team_xg, team_xga.
    """
    positions = {et["id"]: et["singular_name_short"] for et in boot["element_types"]}
    meta = {el["id"]: (positions[el["element_type"]], el["team"]) for el in boot["elements"]}
    n_fix = fixtures_per_team_gw(fixture_list)
    has_starts = False

    rows = []
    for gw, payload in lives.items():
        for el in payload.get("elements", []):
            if el["id"] not in meta:
                continue
            stats = el.get("stats", {})
            has_starts |= "starts" in stats
            pos, team = meta[el["id"]]
            row = {"element": el["id"], "gw": gw, "pos": pos, "team": team}
            row.update({k: _num(stats.get(k)) for k in _NUMERIC})
            row["n_fix"] = n_fix.get((team, gw), 0)
            rows.append(row)

    cols = ["element", "gw", "pos", "team", *_NUMERIC, "n_fix", "team_xg", "team_xga"]
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows)
    df = df[df["n_fix"] > 0].copy()
    if not has_starts:  # proxy: 45+ minutes counts as a start
        df["starts"] = (df["minutes"] >= 45).astype(float) * df["n_fix"].clip(upper=1)

    team_gw = df.groupby(["team", "gw"], as_index=False)["expected_goals"].sum()
    team_gw = team_gw.rename(columns={"expected_goals": "team_xg"})
    df = df.merge(team_gw, on=["team", "gw"], how="left")
    xga = _team_gw_xg_against(team_gw, fixture_list)
    df = df.merge(xga, on=["team", "gw"], how="left")
    df["team_xga"] = df["team_xga"].fillna(0.0)
    return df[cols]


def _team_gw_xg_against(team_gw: pd.DataFrame, fixture_list: list[dict]) -> pd.DataFrame:
    """Per (team, gw): sum over its fixtures of the opponent's GW xG / opponent n_fix."""
    xg = {(r.team, r.gw): r.team_xg for r in team_gw.itertuples()}
    n_fix = fixtures_per_team_gw(fixture_list)
    acc: dict[tuple[int, int], float] = {}
    for f in finished_fixtures(fixture_list):
        gw = f["event"]
        for me, opp in ((f["team_h"], f["team_a"]), (f["team_a"], f["team_h"])):
            share = xg.get((opp, gw), 0.0) / max(n_fix.get((opp, gw), 1), 1)
            acc[(me, gw)] = acc.get((me, gw), 0.0) + share
    return pd.DataFrame(
        [{"team": t, "gw": g, "team_xga": v} for (t, g), v in acc.items()],
        columns=["team", "gw", "team_xga"],
    )


def team_fixture_frame(player_gw: pd.DataFrame, fixture_list: list[dict]) -> pd.DataFrame:
    """One row per (team, finished fixture): the inputs to the team-strength fit.

    Columns: gw, fixture, team, opp, home, xg_for, xg_against, goals_for, goals_against.
    """
    cols = ["gw", "fixture", "team", "opp", "home", "xg_for", "xg_against", "goals_for", "goals_against"]
    if player_gw.empty:
        return pd.DataFrame(columns=cols)
    xg = player_gw.groupby(["team", "gw"])["expected_goals"].sum().to_dict()
    n_fix = fixtures_per_team_gw(fixture_list)
    rows = []
    for f in finished_fixtures(fixture_list):
        gw, h, a = f["event"], f["team_h"], f["team_a"]
        if (h, gw) not in xg and (a, gw) not in xg:
            continue  # no live payload loaded for this GW
        xg_h = xg.get((h, gw), 0.0) / max(n_fix.get((h, gw), 1), 1)
        xg_a = xg.get((a, gw), 0.0) / max(n_fix.get((a, gw), 1), 1)
        gh, ga = _num(f.get("team_h_score")), _num(f.get("team_a_score"))
        rows.append(dict(gw=gw, fixture=f["id"], team=h, opp=a, home=True,
                         xg_for=xg_h, xg_against=xg_a, goals_for=gh, goals_against=ga))
        rows.append(dict(gw=gw, fixture=f["id"], team=a, opp=h, home=False,
                         xg_for=xg_a, xg_against=xg_h, goals_for=ga, goals_against=gh))
    return pd.DataFrame(rows, columns=cols)


def upcoming_fixtures(fixture_list: list[dict], gw: int) -> list[dict]:
    """Fixtures scheduled in one GW (a team may appear twice: double gameweek)."""
    return [f for f in fixture_list if f.get("event") == gw]
