"""Settings shared across the app. Endpoint map: docs/fpl-api.md."""

API_BASE = "https://fantasy.premierleague.com/api"

REQUEST_TIMEOUT_S = 20
# Corporate network resets bursty Python HTTPS - keep a gap between live calls.
REQUEST_SPACING_S = 0.3

BOOTSTRAP_TTL_S = 30 * 60
FIXTURES_TTL_S = 30 * 60
LEAGUE_TTL_S = 10 * 60
ENTRY_TTL_S = 10 * 60

# Safety cap: how many league entries we fetch per-manager detail for.
MAX_LEAGUE_ENTRIES = 50

# How many upcoming gameweeks the fixture-difficulty view shows.
FDR_HORIZON_GWS = 6

PLAYER_PHOTO_URL = (
    "https://resources.premierleague.com/premierleague/photos/players/110x140/p{code}.png"
)

# Projection model (src/fpl_hub/projections). Simulations per captaincy comparison:
# 5,000 keeps a 1-point difference in expected points well clear of noise.
PROJECTION_SIMS = 5000
PROJECTION_SEED = 2026
# How many of your highest-xP starters the captaincy table compares.
PROJECTION_CAPTAIN_CANDIDATES = 6
