"""FPL scoring rules used by the projection model.

DEFAULT_SCORING holds the standard rules; scoring_rules() overrides them from the
live `bootstrap-static` `game_config.scoring` block when its keys have the expected
shape, so a rule change by FPL flows through without a code edit. The defensive
contribution (DefCon) thresholds - 10 for defenders, 12 for midfielders and forwards,
2 points, outfield players only - are kept here because their key name in
game_config is unverified (see scripts/check_projection_fields.py).
"""

import copy

POSITIONS = ("GKP", "DEF", "MID", "FWD")

DEFAULT_SCORING = {
    "short_play": 1,  # 1-59 minutes
    "long_play": 2,  # 60+ minutes
    "goals_scored": {"GKP": 10, "DEF": 6, "MID": 5, "FWD": 4},
    "assists": 3,
    "clean_sheets": {"GKP": 4, "DEF": 4, "MID": 1, "FWD": 0},
    "goals_conceded": {"GKP": -1, "DEF": -1, "MID": 0, "FWD": 0},  # per 2 conceded
    "saves": 1,  # per 3 saves
    "yellow_cards": -1,
    "defcon_points": 2,
    "defcon_threshold": {"GKP": None, "DEF": 10, "MID": 12, "FWD": 12},
}

_PER_POSITION = ("goals_scored", "clean_sheets", "goals_conceded")
_SCALAR = ("short_play", "long_play", "assists", "saves", "yellow_cards")


def scoring_rules(boot: dict | None = None) -> dict:
    """Default rules, overridden by game_config.scoring where the shape matches."""
    rules = copy.deepcopy(DEFAULT_SCORING)
    live = ((boot or {}).get("game_config") or {}).get("scoring") or {}
    for key in _SCALAR:
        if isinstance(live.get(key), (int, float)):
            rules[key] = live[key]
    for key in _PER_POSITION:
        val = live.get(key)
        if isinstance(val, dict) and all(isinstance(val.get(p), (int, float)) for p in POSITIONS):
            rules[key] = {p: val[p] for p in POSITIONS}
    return rules
