"""Turn simulated player points into a manager's gameweek score.

Applies FPL's automatic substitutions (bench in priority order replaces a starter who
didn't play, keeping a legal formation: 1 GK, 3+ DEF, 2+ MID, 1+ FWD) and the
captaincy rule (vice-captain doubles if the captain doesn't play). Chips other than
triple captain are out of scope.
"""

from dataclasses import dataclass

import numpy as np

from fpl_hub.projections.simulate import SimResult

_MIN = {"DEF": 3, "MID": 2, "FWD": 1}
_OUTFIELD = ("DEF", "MID", "FWD")


@dataclass
class Squad:
    picks: list[int]  # 15 element ids in pick order: 1-11 XI (GK first), 12 bench GK, 13-15 bench
    captain: int
    vice: int
    captain_multiplier: int = 2

    @classmethod
    def from_picks(cls, payload: dict) -> "Squad":
        """From an entry/{id}/event/{gw}/picks/ payload."""
        rows = sorted(payload["picks"], key=lambda p: p["position"])
        cap = next(p["element"] for p in rows if p["is_captain"])
        vice = next((p["element"] for p in rows if p.get("is_vice_captain")), cap)
        mult = 3 if payload.get("active_chip") == "3xc" else 2
        return cls([p["element"] for p in rows], cap, vice, mult)

    def with_captain(self, captain: int, vice: int | None = None) -> "Squad":
        if vice is None:
            vice = self.vice if self.vice != captain else self.captain
        return Squad(self.picks, captain, vice, self.captain_multiplier)


def _gather(sim: SimResult, picks: list[int]) -> tuple[np.ndarray, np.ndarray]:
    idx = sim.index
    n = sim.points.shape[0]
    pts = np.zeros((n, len(picks)))
    played = np.zeros((n, len(picks)), dtype=bool)
    for j, e in enumerate(picks):
        if e in idx:  # players without a fixture (blank GW) score 0 and don't play
            pts[:, j] = sim.points[:, idx[e]]
            played[:, j] = sim.played[:, idx[e]]
    return pts, played


def squad_points(squad: Squad, sim: SimResult, pos: dict[int, str]) -> np.ndarray:
    """(N,) simulated GW points for the squad, after autosubs and captaincy."""
    pts, played = _gather(sim, squad.picks)
    n = pts.shape[0]
    in_xi = np.zeros_like(played)
    in_xi[:, :11] = True
    kinds = [pos[e] for e in squad.picks]

    # Goalkeeper: only the bench GK (pick 12) can replace the starting GK.
    gk_sub = ~played[:, 0] & played[:, 11]
    in_xi[gk_sub, 0], in_xi[gk_sub, 11] = False, True

    counts = {k: np.full(n, sum(kinds[j] == k for j in range(1, 11))) for k in _OUTFIELD}
    for b in range(12, 15):
        kb = kinds[b]
        done = ~played[:, b]  # a bench player who didn't play can't come on
        for j in range(1, 11):
            kj = kinds[j]
            after = {k: counts[k] - (k == kj) + (k == kb) for k in _OUTFIELD}
            legal = np.all([after[k] >= _MIN[k] for k in _OUTFIELD], axis=0)
            take = ~done & in_xi[:, j] & ~played[:, j] & legal
            in_xi[take, j], in_xi[take, b] = False, True
            for k in _OUTFIELD:
                counts[k] = np.where(take, after[k], counts[k])
            done |= take

    total = (pts * in_xi).sum(axis=1)
    c, v = squad.picks.index(squad.captain), squad.picks.index(squad.vice)
    armband = np.where(played[:, c], pts[:, c], np.where(played[:, v] & in_xi[:, v], pts[:, v], 0.0))
    return total + (squad.captain_multiplier - 1) * armband
