# Project log (newest first)

## 2026-12-05 — Projections: own xP model + mini-league captaincy
- New `src/fpl_hub/projections/` (pure modules) and a 🔮 Projections page: team
  attack/defence from xG+goals, player minutes/xG-xA shares/DefCon/saves, analytic xP,
  Monte Carlo GW with autosubs and vice, captain table scored by P(top of the league),
  rolling backtest vs a 4-GW form baseline.
- Built in a cloud workspace with NO access to the FPL API: verified on a synthetic
  season (`tests/synthetic.py`, known true parameters) - ratings recover the truth,
  simulation mean matches analytic xP within 0.06 at 20k sims, 26 tests green,
  headless AppTest of the page and the app entrypoint with the API mocked.
- Not yet run on live data. First step: `scripts/check_projection_fields.py`
  (live-stat field names are assumed - see docs/fpl-api.md), then the backtest tab.

## 2026-10-07 — Docs audit: pre-season bullet
- CLAUDE.md: the pre-season bullet carried a dated "until GW1, 2026-08-21"; now season-neutral.
- Found by the cross-project docs audit; doc-only change.

## 2026-08-19 — Scout price slider clipped Haaland (£15.5M)
- Root cause: hardcoded slider range 3.5–15.0 in `scout/page.py`. Fix: derive
  min/max from `df["Price"]`. Verified via headless AppTest: slider 4.0–15.5.

## 2026-08-19 — API probe + v1 scaffold
- Probed the public FPL API live (all endpoints 200, no auth): map + gotchas → `docs/fpl-api.md`.
  Season context: 2026/27 GW1 deadline 2026-08-21T17:30Z — all per-GW data empty until then.
- Scaffolded v1 Streamlit app (src/fpl_hub hierarchy, editable install): League Hub,
  Weekly Awards (pure `awards/compute.py` + tests), Scout (filters, value scatter,
  FDR heatmap). Verified: pytest green + headless `streamlit run` smoke test.
