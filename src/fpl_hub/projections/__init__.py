"""Projection model: team strength -> player rates -> expected points -> simulation.

Pipeline (all pure functions, no I/O - the page in page.py does the fetching):

    inputs.player_gw_frame / team_fixture_frame   raw API payloads -> tidy frames
    team_model.fit_team_ratings                    attack/defence ratings from xG + goals
    team_model.fixture_lambdas                     expected goals for/against per fixture
    player_model.fit_player_rates                  minutes, xG/xA shares, DefCon, saves...
    expected_points.project_gameweek               analytic xP per player
    simulate.simulate_gameweek                     Monte Carlo points per player
    squad / league                                 autosubs, captaincy, mini-league odds
    backtest.run_backtest                          rolling out-of-sample check
"""
