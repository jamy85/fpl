"""Check the live FPL API carries every field the projection model reads.

Run once per season (and whenever projections look odd):

    .venv\\Scripts\\python.exe scripts\\check_projection_fields.py

Prints PRESENT/MISSING per field and the game_config.scoring block, so the
assumed names in src/fpl_hub/projections/inputs.py can be confirmed and recorded
in docs/fpl-api.md. Exit code 1 if a required field is missing.
"""

import json
import sys
import time

import requests

from fpl_hub import config
from fpl_hub.projections import inputs

ELEMENT_FIELDS = ("id", "team", "element_type", "status", "chance_of_playing_next_round", "now_cost", "web_name")


def get(path: str):
    time.sleep(config.REQUEST_SPACING_S)
    resp = requests.get(f"{config.API_BASE}/{path}", timeout=config.REQUEST_TIMEOUT_S,
                        headers={"User-Agent": "fpl-hub (field check)"})
    resp.raise_for_status()
    return resp.json()


def report(label: str, required: tuple, optional: tuple, sample: dict) -> bool:
    ok = True
    print(f"\n{label}")
    for key in required:
        present = key in sample
        ok &= present
        print(f"  {'PRESENT' if present else 'MISSING'}  {key}")
    for key in optional:
        print(f"  {'PRESENT' if key in sample else 'absent '}  {key} (optional)")
    return ok


def main() -> int:
    boot = get("bootstrap-static/")
    fixtures = get("fixtures/")
    finished = [e["id"] for e in boot["events"] if e["finished"]]
    ok = report("bootstrap elements[0]", ELEMENT_FIELDS, (), boot["elements"][0])
    ok &= report("fixtures[0]", inputs.REQUIRED_FIXTURE_FIELDS, (), fixtures[0])
    if finished:
        live = get(f"event/{finished[-1]}/live/")
        played = next((el for el in live["elements"] if el["stats"].get("minutes")), live["elements"][0])
        ok &= report(f"event/{finished[-1]}/live/ elements[].stats", inputs.REQUIRED_LIVE_STATS,
                     inputs.OPTIONAL_LIVE_STATS, played["stats"])
    else:
        print("\nNo finished GW yet - live stats can't be checked.")
    print("\ngame_config.scoring:")
    print(json.dumps((boot.get("game_config") or {}).get("scoring", {}), indent=2)[:3000])
    print("\nAll required fields present." if ok else "\nSome required fields are MISSING - see above.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
