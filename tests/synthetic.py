"""A synthetic season shaped like the FPL API payloads, with KNOWN true parameters.

Used by the projection tests: if the model can't recover truths it was fed,
it has no business projecting the real thing.
"""

import numpy as np

POS_IDS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
# Per team: (element_type, count, starter slots, true xG share per 90, xA share per 90)
ROSTER = [
    (1, 1, "gk", 0.0, 0.0),
    (1, 1, "bench", 0.0, 0.0),
    (2, 4, "start", 0.04, 0.06),
    (2, 2, "rotate", 0.03, 0.04),
    (3, 3, "start", 0.11, 0.17),
    (3, 2, "rotate", 0.08, 0.10),
    (4, 1, "start", 0.30, 0.10),
    (4, 1, "rotate", 0.18, 0.06),
]
HOME_ADV = 1.15


def round_robin(n_teams: int) -> list[list[tuple[int, int]]]:
    """Double round robin (circle method): list of GWs, each a list of (home, away)."""
    teams = list(range(1, n_teams + 1))
    rounds = []
    for r in range(n_teams - 1):
        pairs = [(teams[i], teams[-1 - i]) for i in range(n_teams // 2)]
        rounds.append([(a, b) if r % 2 == 0 else (b, a) for a, b in pairs])
        teams = [teams[0], teams[-1], *teams[1:-1]]
    return rounds + [[(b, a) for a, b in rnd] for rnd in rounds]


def make_season(n_teams: int = 20, played_gws: int = 13, seed: int = 1) -> dict:
    rng = np.random.default_rng(seed)
    attack = {t: float(np.exp(rng.normal(0, 0.25))) for t in range(1, n_teams + 1)}
    defence = {t: float(np.exp(rng.normal(0, 0.25))) for t in range(1, n_teams + 1)}
    base = 1.3

    elements, roles, eid = [], {}, 1
    for t in range(1, n_teams + 1):
        for et, count, role, sxg, sxa in ROSTER:
            for _ in range(count):
                elements.append({
                    "id": eid, "web_name": f"P{eid}", "team": t, "element_type": et,
                    "now_cost": 50 + int(sxg * 300), "selected_by_percent": "1.0",
                    "status": "a", "chance_of_playing_next_round": None, "news": "",
                })
                roles[eid] = (role, sxg, sxa, et)
                eid += 1

    schedule = round_robin(n_teams)
    fixtures, lives, fid = [], {}, 1
    for gw, pairs in enumerate(schedule, start=1):
        stats: dict[int, dict] = {}
        for h, a in pairs:
            fx = {"id": fid, "event": gw, "team_h": h, "team_a": a, "finished": gw <= played_gws,
                  "team_h_score": None, "team_a_score": None,
                  "team_h_difficulty": 3, "team_a_difficulty": 3}
            fid += 1
            if gw <= played_gws:
                lam_h = base * HOME_ADV * attack[h] * defence[a]
                lam_a = base / HOME_ADV * attack[a] * defence[h]
                g_h, g_a = rng.poisson(lam_h), rng.poisson(lam_a)
                fx["team_h_score"], fx["team_a_score"] = int(g_h), int(g_a)
                _play_side(rng, elements, roles, h, lam_h, g_h, g_a, stats)
                _play_side(rng, elements, roles, a, lam_a, g_a, g_h, stats)
            fixtures.append(fx)
        if gw <= played_gws:
            lives[gw] = {"elements": [{"id": e, "stats": s} for e, s in stats.items()]}

    boot = {
        "element_types": [{"id": k, "singular_name_short": v} for k, v in POS_IDS.items()],
        "teams": [{"id": t, "short_name": f"T{t:02d}", "name": f"Team {t}"} for t in range(1, n_teams + 1)],
        "elements": elements,
        "events": [{"id": g, "finished": g <= played_gws, "is_current": g == played_gws,
                    "is_next": g == played_gws + 1} for g in range(1, len(schedule) + 1)],
        "game_config": {"scoring": {}},
    }
    return dict(boot=boot, fixtures=fixtures, lives=lives, attack=attack, defence=defence,
                roles=roles, base=base)


def _play_side(rng, elements, roles, team, lam, goals_for, goals_against, stats):
    squad = [e["id"] for e in elements if e["team"] == team]
    starters = []
    for e in squad:
        role = roles[e][0]
        if role in ("gk", "start"):
            starters.append(e if rng.random() > 0.05 else None)
    starters = [s for s in starters if s]
    rotators = [e for e in squad if roles[e][0] == "rotate"]
    rng.shuffle(rotators)
    starters += rotators[: max(0, 11 - len(starters))]
    mins = {}
    for e in squad:
        if e in starters:
            mins[e] = 90 if rng.random() < 0.8 else int(rng.integers(55, 85))
        elif roles[e][0] in ("rotate", "start") and rng.random() < 0.3:
            mins[e] = int(rng.integers(10, 35))
        else:
            mins[e] = 0
    on = [e for e in squad if mins[e] > 0]
    wg = np.array([roles[e][1] * mins[e] / 90 for e in on])
    wa = np.array([roles[e][2] * mins[e] / 90 for e in on])
    team_xg = lam * rng.gamma(8, 1 / 8)
    xg = {e: team_xg * w / max(wg.sum(), 1e-9) for e, w in zip(on, wg)}
    xa = {e: team_xg * 0.75 * w / max(wa.sum(), 1e-9) for e, w in zip(on, wa)}
    goals = {e: 0 for e in squad}
    assists = {e: 0 for e in squad}
    for _ in range(goals_for):
        s = on[rng.choice(len(on), p=wg / wg.sum())]
        goals[s] += 1
        if rng.random() < 0.75:
            p = wa.copy()
            p[on.index(s)] = 0
            assists[on[rng.choice(len(on), p=p / p.sum())]] += 1
    for e in squad:
        et = roles[e][3]
        conc = goals_against if mins[e] >= 60 else 0
        stats[e] = {
            "minutes": mins[e], "starts": int(e in starters), "goals_scored": goals[e],
            "assists": assists[e], "expected_goals": f"{xg.get(e, 0.0):.2f}",
            "expected_assists": f"{xa.get(e, 0.0):.2f}",
            "bonus": int(goals[e] > 0) * 2, "saves": int(rng.poisson(3)) if et == 1 and mins[e] else 0,
            "yellow_cards": int(rng.random() < 0.1 * mins[e] / 90),
            "defensive_contribution": int(rng.poisson(9 if et == 2 else 7)) if mins[e] else 0,
            "total_points": (2 if mins[e] >= 60 else int(mins[e] > 0)) + 5 * goals[e] + 3 * assists[e]
            + (4 if et <= 2 and mins[e] >= 60 and conc == 0 else 0),
        }
