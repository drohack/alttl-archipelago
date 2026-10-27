"""Generate a seed for a human playtest, and say what is actually in it.

    py -3.13 tools/make-playtest-seed.py

Not the release gate's seed, which is small (release_e2e.PUZZLES puzzles in
packs of release_e2e.PACK_SIZE) to exercise the machinery quickly. This one
is for playing.

The settings ask for BREADTH: as many of the twelve base-game abilities as
the generator can be made to use. The lever for that is mechanic_coverage,
because stacking, containers, drawers and jigsaws exist only as hand-made
puzzles: mechanic_coverage is how many puzzles each of them is guaranteed
(default 3), and at 0 they turn up only by luck. Archive weight is raised for
the same reason: generator puzzles are the randomized dailies and lean on a
narrower set of mechanics.

It rolls CANDIDATES seeds and keeps the best, scored on how many untested
puzzle types, distinct mechanics and not-yet-played levels (tools/
tested-levels.txt) appear in the first EARLY cards, since a playtester sees
those first. The winner is left as the only zip in testserver/out-playtest,
and the run is printed in order with the ability spread.
"""
import io
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AP = os.path.join(REPO, "Archipelago")
OUT = os.path.join(REPO, "testserver", "out-playtest")
YAML_DIR = os.path.join(REPO, "testserver", "yaml-playtest")

SLOT = "droha"
PUZZLES = 40
BEAT = 20

YAML = f"""name: {SLOT}
game: A Little to the Left
requires:
  version: 0.6.7
A Little to the Left:
  puzzle_count: {PUZZLES}
  levels_to_beat: {BEAT}

  # BREADTH. Six puzzles guaranteed for each scarce mechanic (the option
  # runs 0 to 10), which is the only way stacking, containers, drawers and
  # jigsaws reliably appear at all.
  mechanic_coverage: 6

  # Generators are the randomized dailies and repeat a narrow set of
  # mechanics. Tilting away from them brings in hand-made puzzles, which is
  # where the variety lives - and a playtest wants variety more than a normal
  # run does.
  #
  # The campaign gets a real share here rather than the default 10: its 69
  # levels are the least-tested content in the game.
  generator_weight: 20
  archive_weight: 40
  base_weight: 40

  # Locks ON with a single starting ability - the abilities are then things to
  # find, which is the point of a playtest.
  ability_locks: true
  starting_abilities: 1

  # Five puzzles open immediately, all solvable, then packs of five.
  pack_size: 5
  guaranteed_open_slots: 5

  cat_trap_chance: 25
  hint_coverage: 50
  skip_count: 5
  progression_balancing: 0
  accessibility: full
"""


#: How many seeds to roll before picking. Generation is a few seconds each.
CANDIDATES = 12

#: How far into the run counts as "early" for scoring.
EARLY = 10

#: Levels a human has actually played, read from tools/tested-levels.txt
#: (a file, so the list can grow without editing this script).
def _tested():
    path = os.path.join(REPO, "tools", "tested-levels.txt")
    out = set()
    with io.open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#"):
                out.add(line)
    return out


ALREADY_SEEN = _tested()


def types_of(level_ids):
    """The distinct ObjectController classes those levels contain.

    A "puzzle type" is the controller class, not the ability. There are far
    more classes than abilities, so scoring on abilities would count
    DraggablesStacked and StackablesY and TupperwareTower (all Stacking) as
    one thing when to a player they are three different puzzles.
    """
    levels = json.load(open(os.path.join(REPO, "apworld", "alttl", "data",
                                         "levels.json"), encoding="utf-8"))
    out = set()
    for level in levels["levels"]:
        if level["levelId"] not in level_ids:
            continue
        for c in level["controllers"]:
            out.add(c["type"])
    return out


def types_by_level():
    levels = json.load(open(os.path.join(REPO, "apworld", "alttl", "data",
                                         "levels.json"), encoding="utf-8"))
    return {l["levelId"]: {c["type"] for c in l["controllers"]}
            for l in levels["levels"]}


def plan_of(seed_path):
    """The run's slots, in track order, straight out of the seed."""
    code = """
import zipfile, zlib, json, sys
from Utils import restricted_loads
f = zipfile.ZipFile(sys.argv[1])
n = [x for x in f.namelist() if x.endswith('.archipelago')][0]
d = restricted_loads(zlib.decompress(f.read(n)[1:]))['slot_data'][1]
print(json.dumps({'slots': [s['levelId'] for s in d['slots']],
                  'boundaries': list(d['pack_boundaries'])}))
"""
    r = subprocess.run([sys.executable, "-c", code, seed_path],
                       cwd=AP, capture_output=True, text=True,
                       env=dict(os.environ, SKIP_REQUIREMENTS_UPDATE="1"))
    if r.returncode != 0:
        return None
    return json.loads(r.stdout.strip().splitlines()[-1])


#: Levels a playtest most needs eyes on: two whose table entries were rebuilt
#: (declared dances, phases) and five whose objects are shared between
#: controller groups, which the mod's lock dimming has to handle. A seed
#: that contains none of these is a worse test than one that does, whatever
#: else it has going for it.
WANTED = {
    # Ten declared dances, 11 locations.
    "Radial Dance Party",
    # Six phases.
    "TupperwareNesting",
    # Objects shared between controller groups.
    "Coins 1 (Shape)", "Spoons", "Books 3", "TrickOrTidy_ChocolateBars",
    "Workbench",
}


def score(plan, abilities_of):
    """Reward variety, and reward it EARLY.

    Untested puzzle types in the opening cards dominate; then distinct
    mechanics in the opening cards, levels not seen before in the opening
    cards, distinct mechanics across the whole run, and a small nudge per
    WANTED level anywhere in the run.
    """
    early = plan["slots"][:EARLY]
    early_mechanics = set()
    for level_id in early:
        early_mechanics |= abilities_of.get(level_id, set())
    fresh = sum(1 for l in early if l not in ALREADY_SEEN)

    # The main term: puzzle types (controller classes, see types_of) not yet
    # tested, early.
    by_level = types_by_level()
    tested = types_of(ALREADY_SEEN)
    early_new_types = set()
    for level_id in early:
        early_new_types |= (by_level.get(level_id, set()) - tested)

    whole = set()
    for level_id in plan["slots"]:
        whole |= abilities_of.get(level_id, set())

    # Recently-changed levels get a nudge, not a veto: kept small so the
    # seven of them cannot swamp the untested-types term.
    changed = sum(2 for l in plan["slots"] if l in WANTED)

    # Untested types in the opening dominate, which is what was asked for.
    return ((len(early_new_types) * 10) + (len(early_mechanics) * 3)
            + (fresh * 2) + len(whole) + changed)



def abilities_by_level():
    """levelId -> the abilities its puzzle groups need, from the shipped table."""
    names = json.load(open(os.path.join(REPO, "apworld", "alttl", "data",
                                        "names.json"), encoding="utf-8"))
    out = {}
    for level_id, entry in names["levels"].items():
        needed = set()
        for part in entry.get("parts", {}).values():
            needed |= set(part.get("abilities", ()))
        out[level_id] = needed
    return out


def roll(index):
    """Generate one candidate into its own folder. Returns (path, plan)."""
    folder = os.path.join(OUT, "cand%d" % index)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        os.remove(os.path.join(folder, f))

    r = subprocess.run(
        [sys.executable, "Generate.py", "--player_files_path", YAML_DIR,
         "--outputpath", folder],
        cwd=AP, capture_output=True, text=True,
        env=dict(os.environ, SKIP_REQUIREMENTS_UPDATE="1"))
    if r.returncode != 0:
        print("      roll %d failed" % index, flush=True)
        print(r.stdout[-1500:], flush=True)
        return None, None

    seeds = [f for f in os.listdir(folder) if f.endswith(".zip")]
    if not seeds:
        return None, None
    path = os.path.join(folder, seeds[0])
    return path, plan_of(path)


def main():
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(YAML_DIR, exist_ok=True)
    for f in os.listdir(YAML_DIR):
        os.remove(os.path.join(YAML_DIR, f))
    # Old candidates and any previous seed, so nothing stale is left to host
    # by accident.
    for entry in os.listdir(OUT):
        full = os.path.join(OUT, entry)
        if os.path.isdir(full):
            for f in os.listdir(full):
                os.remove(os.path.join(full, f))
            os.rmdir(full)
        else:
            os.remove(full)

    with open(os.path.join(YAML_DIR, "playtest.yaml"), "w", encoding="utf-8") as fh:
        fh.write(YAML)

    abilities_of = abilities_by_level()

    print("generating %d puzzles, beat %d to finish" % (PUZZLES, BEAT), flush=True)
    print("rolling %d candidates and keeping the one with the most variety "
          "in the first %d cards" % (CANDIDATES, EARLY), flush=True)

    best = None
    for i in range(CANDIDATES):
        path, plan = roll(i)
        if plan is None:
            continue
        value = score(plan, abilities_of)
        early = plan["slots"][:EARLY]
        mechanics = set()
        for level_id in early:
            mechanics |= abilities_of.get(level_id, set())
        fresh = sum(1 for l in early if l not in ALREADY_SEEN)
        by_level = types_by_level()
        tested = types_of(ALREADY_SEEN)
        new_types = set()
        for level_id in early:
            new_types |= (by_level.get(level_id, set()) - tested)
        print("  [%d/%d] score %3d - %d untested puzzle types, %d mechanics, "
              "%d unseen levels in the first %d"
              % (i + 1, CANDIDATES, value, len(new_types), len(mechanics),
                 fresh, EARLY), flush=True)
        if best is None or value > best[0]:
            best = (value, path, plan)

    if best is None:
        print("no seed produced", flush=True)
        return 1

    _, path, plan = best

    # Move the winner up beside the candidates and drop the rest, so there is
    # exactly one zip to host.
    final = os.path.join(OUT, os.path.basename(path))
    os.replace(path, final)
    for entry in os.listdir(OUT):
        full = os.path.join(OUT, entry)
        if os.path.isdir(full):
            for f in os.listdir(full):
                os.remove(os.path.join(full, f))
            os.rmdir(full)

    print(flush=True)
    print("  the seed is at: %s" % final, flush=True)
    print(flush=True)

    boundaries = plan["boundaries"]
    print("  the run, in order (a dashed line marks where a pack opens more):", flush=True)
    seen_mechanics = set()
    for i, level_id in enumerate(plan["slots"]):
        if i in boundaries:
            print("     %s" % ("-" * 58), flush=True)
        need = sorted(abilities_of.get(level_id, ()))
        new = [a for a in need if a not in seen_mechanics]
        seen_mechanics.update(need)
        tag = "" if level_id in ALREADY_SEEN else "  NEW TO YOU"
        first = ("   first %s" % ", ".join(new)) if new else ""
        print("     %2d  %-34s %-26s%s%s"
              % (i, level_id, ",".join(need) or "-", tag, first), flush=True)

    print(flush=True)
    print("  %d of the 12 mechanics appear across the run: %s"
          % (len(seen_mechanics), ", ".join(sorted(seen_mechanics))), flush=True)
    early_new = sum(1 for l in plan["slots"][:EARLY] if l not in ALREADY_SEEN)
    print("  %d of the first %d cards are levels you have not played yet."
          % (early_new, EARLY), flush=True)
    print(flush=True)
    print("  To play it:", flush=True)
    print("    1. host the .zip (or upload to archipelago.gg)", flush=True)
    print("    2. in game, Archipelago -> slot name '%s'" % SLOT, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
