r"""Hold the shipped level table up against the game's own dump.

Reports every field where apworld/alttl/data/levels.json and the running
game disagree, so a level fact (the Daily Tidy pool size, which levels have
hints) is checked rather than asserted in prose.

    py -3.13 tools/check-game-facts.py [path-to-alttl-dump.json]

Exits 0 on agreement, 1 on a disagreement, 2 when the dump is missing or was
taken with the mod loaded.

TAKE THE DUMP WITH THE MOD OFF
------------------------------

The mod answers IsDailyTidy and IsHolidayDaily with false during a run, so a
dump taken with it loaded reports zero daily levels. `py -3.13
tools/levelsweep.py --dump` parks the mod and proves it was absent (see
levelsweep.py for why and how). A dump stamped modLoaded=True is refused.

FIELDS THAT MOVE ON THEIR OWN
-----------------------------

Two of the dump's numbers are answers to "what is true right now", not "what is
true of this level", and comparing them is how you get an unstable constant:

- DailyTidyManager.GetDailyTidyLevels(true) lists the whole daily pool with
  the mod out; while a run is active the mod's DailyGuard answers
  IsHolidayDaily false and the count drops by the holiday levels.
- isUnlocked, numSolutionsFound and isDailyTidy read live state and depend on
  which save is loaded. A mod-off dump reads isDailyTidy true on more levels
  than the sweep records (some DLC levels the sweep reports as non-daily); a
  dump taken during a run with the mod loaded reads false for all of them.

So the daily pool is derived from dailyDateCount, which is a property of the
level and does not move. Anything else here should be equally stable, and if a
field starts flapping between runs it belongs on UNSTABLE rather than in a
constant somewhere.
"""

import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness_env import GAME

#: Read live rather than authored, so a mismatch means nothing.
UNSTABLE = {
    "isUnlocked",
    "numSolutionsFound",
    "isDailyTidy",       # differs from the sweep on DLC levels; false during a run
}

DEFAULT_DUMP = os.path.join(GAME, "BepInEx", "alttl-dump.json")

TABLE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "apworld", "alttl", "data", "levels.json")


def coerce(value):
    """The dump writes every value as a JSON string. Compare like with like.

    Without it every field disagrees: False against "False".
    """
    if not isinstance(value, str):
        return value
    if value == "True":
        return True
    if value == "False":
        return False
    try:
        return int(value)
    except ValueError:
        return value


def main(argv):
    dump_path = argv[1] if len(argv) > 1 else DEFAULT_DUMP
    if not os.path.isfile(dump_path):
        print(f"FAIL: no dump at {dump_path}", flush=True)
        print("      run the game with ALTTLDevTools and the mod moved aside",
              flush=True)
        return 2

    dump_raw = json.load(io.open(dump_path, encoding="utf-8"))
    # DevTools stamps the dump with modLoaded; an older dump has no stamp.
    if coerce(dump_raw.get("modLoaded")) is True:
        print(f"FAIL: {dump_path} was dumped with the Archipelago mod loaded, "
              "so its daily flags are the mod's, not the game's", flush=True)
        print("      move the mod out of BepInEx/plugins and send `dump` again",
              flush=True)
        return 2
    dump = {l["levelId"]: {k: coerce(v) for k, v in l.items()}
            for l in dump_raw["levels"]}
    table = json.load(io.open(TABLE, encoding="utf-8"))["levels"]

    print(f"dump taken {dump_raw.get('dumpedAt', '?')}, "
          f"{len(dump)} levels; table has {len(table)}", flush=True)

    problems = []

    absent = [l["levelId"] for l in table if l["levelId"] not in dump]
    if absent:
        problems.append(f"{len(absent)} table level(s) are not in the dump: "
                        f"{absent[:5]}")

    compared = {}
    for level in table:
        rec = dump.get(level["levelId"])
        if rec is None:
            continue
        for field, ours in level.items():
            if field in UNSTABLE or field not in rec:
                continue
            compared[field] = compared.get(field, 0) + 1
            if ours != rec[field]:
                problems.append(
                    f"{level['levelId']}.{field}: table={ours!r} game={rec[field]!r}")

    for field in sorted(compared):
        print(f"  checked {field}: {compared[field]} levels", flush=True)

    # The daily pool, asserted rather than assumed.
    everyday = sum(1 for l in table if l.get("isDailyTidy"))
    holiday = sum(1 for l in table if l.get("isHolidayDaily"))
    from_dump = sum(1 for l in table
                    if int(dump[l["levelId"]]["dailyDateCount"]) > 0)
    print(f"  daily pool: {everyday} everyday + {holiday} holiday "
          f"= {everyday + holiday}", flush=True)
    if holiday != from_dump:
        problems.append(f"isHolidayDaily: table says {holiday}, the game's "
                        f"dailyDateCount says {from_dump}")

    if problems:
        print(f"\nFAIL: {len(problems)} disagreement(s) between the table and "
              f"the game", flush=True)
        for line in problems[:40]:
            print(f"   {line}", flush=True)
        if len(problems) > 40:
            print(f"   ... and {len(problems) - 40} more", flush=True)
        print("\nRegenerate levels.json with the DevTools levelsweep, or work "
              "out which side is wrong. Do not edit the expectation.", flush=True)
        return 1

    print("\nPASS: the table agrees with the game on every stable field",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
