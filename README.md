# FPL Mini-League Hub

A Streamlit app for a friends' Fantasy Premier League mini-league:

- **🏆 League Hub** — live standings, rank race chart, everyone's captain & chips.
- **🎭 Weekly Awards** — auto-generated banter board after each gameweek
  (Gameweek Champion, Wooden Spoon, Captain Calamity, Bench Blunder…).
- **🔭 Scout** — player finder with filters, value-vs-price map, fixture-difficulty grid.
- **🔮 Projections** — our own model: expected points for next gameweek, clean-sheet and
  goal probabilities, a captaincy table scored against your actual mini-league rivals
  (chance of being top after the GW, not just expected points), and a backtest.

Data comes live from the public FPL API (no login required). Enter your
mini-league ID (from `fantasy.premierleague.com/leagues/<ID>/standings/c`) in the
sidebar — it's kept in the URL so a shared link opens straight onto your league.

## Run locally

```
.venv\Scripts\python.exe -m pip install -e .[dev]
.venv\Scripts\python.exe -m streamlit run streamlit_app.py
```

First time on a new season, check the API still carries every field the
projection model reads (prints PRESENT/MISSING per field):

```
.venv\Scripts\python.exe scripts\check_projection_fields.py
```

## How the projections work

1. **Team strength** — attack/defence ratings fitted to each fixture's xG (70%) and
   goals (30%), recency-weighted, with home advantage. Expected goals for a fixture =
   base rate × attack × opponent defence; clean-sheet chance = e^(−expected goals against).
2. **Players** — chance of starting and of 60+ minutes, share of team xG/xA while on the
   pitch, DefCon hit rate, saves, bonus and cards, each shrunk towards the position average.
3. **Expected points** — FPL scoring applied to those probabilities.
4. **Simulation** — 5,000 runs of the gameweek with shared team goals (so teammates are
   correlated), autosubs and vice-captain, scored against your rivals' squads.

The backtest tab refits the model one gameweek at a time and reports error against a
simple 4-GW form baseline, plus Brier skill for clean sheets and goals.

## Deploy for friends

Push to GitHub and point [Streamlit Community Cloud](https://share.streamlit.io)
at `streamlit_app.py` — it installs `requirements.txt` (`-e .`) automatically.

## Tests

```
.venv\Scripts\python.exe -m pytest
```
