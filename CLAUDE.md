# FPL Mini-League Hub

Streamlit app on the public FPL API for a friends' mini-league. Four features:
League Hub (standings/rivalry), Weekly Awards (banter board), Scout (transfers),
Projections (own xP model + captaincy vs the league).

## Project layout
- `streamlit_app.py` — entrypoint (`streamlit run streamlit_app.py`); package installed editable.
- `src/fpl_hub/` — `config.py`; `data_access/fpl_api.py` (all API calls, st.cache_data);
  `core/transforms.py` (pure reshaping, no I/O); `league/`, `awards/`, `scout/` (feature
  pages, each with `page.py:render()`); `ui/` (theme = validated dataviz palette, sidebar).
- `projections/` — model modules are pure (inputs -> team_model -> player_model ->
  expected_points -> simulate -> squad/league; backtest); only `page.py` does I/O.
- `tests/` mirrors the package (pure functions only); `tests/synthetic.py` builds a fake
  season with known true parameters for the projection tests. `docs/fpl-api.md` = probed
  endpoint map. `scripts/check_projection_fields.py` verifies live field names.

## Constraints
- **FPL API**: no auth, no CORS (server-side fetch only). Take endpoint facts from
  `docs/fpl-api.md`, not general knowledge; prices are tenths of £M; many numerics arrive
  as strings; `entry/{id}/event/{gw}/picks/` 404s until the GW deadline — treated as None.
- Pre-season (before GW1): bootstrap element stats hold LAST season's values;
  standings/live/picks are empty. Every page must render a sensible empty state.
- Interpreter: `.venv\Scripts\python.exe` (isolated venv, Python 3.13). No `python` on PATH.
- All league members' detail = 1 request per manager per view — capped
  (`config.MAX_LEAGUE_ENTRIES`) and cached; keep `REQUEST_SPACING_S` (corporate IPS).
- Projection inputs read live-stat field names (`event/{gw}/live/` stats, fixture scores)
  that were NOT in the original probe - listed in `projections/inputs.py`, recorded in
  docs/fpl-api.md as unverified until `scripts/check_projection_fields.py` passes live.
- Charts follow the dataviz-skill palette in `ui/theme.py`; scatter/all-pairs forms cap at
  3 categorical hues (facet instead); rank lines cap at 8, rest grey.

## Project log
Dated progress → `project-log.md`.
