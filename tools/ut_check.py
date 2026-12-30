"""Does Universal Tracker (UT) show the same logic as the seed it is tracking?

    PYTHONUNBUFFERED=1 py -3.13 -u tools/ut_check.py --ap <checkout> \\
        --tracker <tracker.apworld> [--seeds 24] [--jobs N] [--apworld <dir>]

Generates real seeds in an Archipelago checkout, hands each one's slot data to
the real TrackerCore from tracker.apworld, and compares what UT lists with two
independent answers:

  the seed    reachability in the generated multiworld itself
  the oracle  slot data read the way the mod reads it (Core SlotProgress and
              Checks.GoalProgress): packs, abilities or orAbilities, the
              starting abilities, the Credits item and the goal count. It
              shares no code with the apworld.

For every seed, in UT's three deferred-entrance modes ("default", "on", "off"):

  world       the plan, requirements, goal, packs, abilities, finale, exclusions,
              locations and events equal the seed's
  spheres     UT's list at each sphere, with the items each sphere really gives
  partial     UT's list for random inventories. Every location id of the game is
              offered to UT, so a check from outside the seed shows
  labels      each line's group (excluded or not), its position on the track, and
              the order of the list
  gate        the Credits check and Go mode against the reported count: never
              reported, none, junk, one short, enough, withdrawn, and enough without the Credits
              item. In "off", which counts reachable events, one item kind is
              held back at a time instead
  reuse       a cached world picked up by a new connection drops its old count
              once the server answers that it holds none, and another seed's
              report does not leak into it

Once per run: each slot data key is removed in turn, which must give one clear
message or change nothing; a wrong world_version must give one naming both; and a
live check, one seed per goal, puts a real server, UT's own client and a second
client writing the count as the mod does together.

The checkout must already hold the apworld under test in worlds/alttl (a copy of
--apworld, which defaults to this repo's); anything else fails. Nothing in the
checkout is changed: each worker process has its own temporary Archipelago user
folder, holding tracker.apworld, Players, host.yaml and every other file a run
writes.

Exit 0 when every comparison ran, every case was met and nothing differed, 1
otherwise. The first six seeds meet every case, so use six or more.
"""
import argparse
import asyncio
import contextlib
import io
import json
import logging
import multiprocessing
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
import zlib
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
GAME = "A Little to the Left"
NAME = "UtChecked"
PACK, CREDITS_ITEM, CREDITS = "Progressive Puzzle Pack", "Credits", "Credits"
GOALS = ("beat_levels", "collect_stars")
MODES = ("default", "on", "off")
PARTIALS = 12           # random inventories per seed and mode
SHOWN = 2               # differences printed per seed and kind; all are counted
LIVE_LIMIT = 240        # seconds before a live check is given up as a failure
HEARTBEAT = 20          # seconds between the parent's own progress lines

# Every case a run must have met. One that never came up proved nothing.
CASES = (
    [f"goal {g}" for g in GOALS] + [f"mode {m}" for m in MODES]
    + ["no DLC", "DLC1 only", "DLC2 only", "both DLCs", "ability locks off",
       "achievements", "20 puzzles or fewer", "70 puzzles or more",
       "repeated puzzle", "orAbilities decided a check",
       "excluded puzzle not in the seed", "Credits excluded", "excluded label",
       "solo", "slot 2 of 3", "local yaml none", "local yaml same",
       "local yaml decoy", "Credits held", "Credits open", "Go mode",
       "cached world reused", "missing key refused", "wrong version refused"]
    + [f"live {g}" for g in GOALS])


def say(text):
    """One whole line in one write, so lines from several processes stay whole."""
    sys.stdout.write(text.encode("ascii", "replace").decode() + "\n")
    sys.stdout.flush()


# --------------------------------------------------------------- results


class Results:
    """What one job compared; plain counters, so the parent can add them up."""

    def __init__(self, tag):
        self.tag, self.compared = tag, 0
        self.checks, self.seen, self.failed = Counter(), Counter(), Counter()

    @property
    def differences(self):
        return sum(self.failed.values())

    def fail(self, text):
        """Record a difference. The words before the first colon are its kind."""
        kind = text.split(":")[0]
        self.failed[kind] += 1
        if self.failed[kind] <= SHOWN:
            say(f"[{self.tag}] FAIL {text}")

    def same(self, what, got, want):
        """Compare two values, naming where two sets or lists part."""
        self.checks[what.split(":")[0]] += 1
        if got == want:
            return
        if isinstance(got, list) and isinstance(want, list) and Counter(got) == Counter(want):
            n = next(n for n, (g, w) in enumerate(zip(got, want)) if g != w)
            self.fail(f"{what}: order, line {n + 1} is {got[n]!r}, want {want[n]!r}")
        elif isinstance(got, (set, list)) and isinstance(want, (set, list)):
            got, want = set(got), set(want)
            self.fail(f"{what}: extra {brief(got - want)}, missing {brief(want - got)}")
        else:
            self.fail(f"{what}: got {str(got)[:160]}, want {str(want)[:160]}")

    def none(self, what, names):
        """Every name in `names` is wrong."""
        self.checks[what.split(":")[0]] += 1
        if names:
            self.fail(f"{what}: {brief(names)}")


def brief(names):
    names = sorted(map(str, names))
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    return f"{len(names)} {names[:3]}{more}"


def last(text):
    lines = str(text).strip().splitlines()
    return lines[-1] if lines else "no error recorded"


def why(core):
    """What UT recorded and what it shows when it built no world."""
    lines = [line.location_label for group in core.log_lines.values() for line in group]
    return f"{last(core.gen_error)}; UT shows: {lines[0] if lines else 'nothing'}"


# --------------------------------------------------------------- the seeds


def mix(seed, goal, dlc1, dlc2, puzzles, exclude=False, multi=False, local="none",
        need=None, **options):
    options = {"goal": goal, "cupboards_and_drawers": dlc1, "seeing_stars": dlc2,
               "puzzle_count": puzzles} | options
    if need is not None:
        options["levels_to_beat"] = min(need, 130)      # the two yaml maximums
        options["stars_to_collect"] = min(need, 300)
    return SimpleNamespace(seed=seed, exclude=exclude, multi=multi, local=local,
                           options=options)


def configs(count):
    """`count` option mixes: six chosen to meet every case, then drawn ones."""
    beat, stars = GOALS
    handmade = {"generator_weight": 20, "archive_weight": 20, "base_weight": 100}
    out = [
        mix(1, beat, False, False, 10, exclude=True, local="same", need=6),
        mix(2, stars, True, False, 70, exclude=True, multi=True, need=40,
            achievements=True, starting_abilities=0),
        mix(3, beat, False, True, 20, local="decoy", need=130, ability_locks=False),
        mix(4, stars, True, True, 100, exclude=True, multi=True, local="decoy",
            need=300, achievements=True, pack_size=8, **handmade),
        mix(5, beat, False, False, 75, multi=True, local="same", need=50,
            achievements=True, starting_abilities=3, **handmade),
        mix(6, stars, False, False, 12, exclude=True, need=1, ability_locks=False),
    ]
    for seed in range(7, count + 1):
        rng = random.Random(f"mix {seed}")
        out.append(mix(
            seed, GOALS[seed % 2], rng.random() < 0.5, rng.random() < 0.5,
            rng.choice((10, 15, 20, 35, 50, 70, 100, 130)),
            exclude=rng.random() < 0.5, multi=rng.random() < 0.5,
            local=rng.choice(("none", "same", "decoy")),
            need=rng.choice((1, 5, 10, 30, 50, 130)),
            achievements=rng.random() < 0.5, ability_locks=rng.random() < 0.8,
            pack_size=rng.choice((5, 7, 10, 20)),
            starting_abilities=rng.choice((0, 1, 3, 6)),
            mechanic_coverage=rng.choice((0, 2, 3)),
            **(handmade if rng.random() < 0.5 else {})))
    return out[:count]


def label(cfg):
    o = cfg.options
    dlc = "+".join(n for n, k in (("DLC1", "cupboards_and_drawers"),
                                  ("DLC2", "seeing_stars")) if o[k]) or "no DLC"
    return ", ".join([o["goal"], dlc, f"{o['puzzle_count']} puzzles"]
                     + ["locks off"] * (not o.get("ability_locks", True))
                     + ["achievements"] * bool(o.get("achievements"))
                     + ["excl"] * cfg.exclude
                     + ["slot 2 of 3" if cfg.multi else "solo", f"local yaml {cfg.local}"])


def write_yaml(folder, file, name, game, options):
    folder.mkdir(parents=True, exist_ok=True)
    # JSON is valid yaml.
    (folder / file).write_text(json.dumps(
        {"name": name, "game": game, game: options}), encoding="utf-8")


class Seed:
    """One generated multiworld and the ALTTL slot of it that UT will track."""

    def __init__(self, ap, cfg, work):
        self.ap, self.cfg = ap, cfg
        options = dict(cfg.options)
        if cfg.exclude:
            # Puzzle names, which stand for all their checks. The eighth copy of
            # a generated puzzle, and a DLC's puzzle without the DLC, are almost
            # never in the seed; the plain ones often are.
            rng = random.Random(f"exclude {cfg.seed}")
            again = sorted(n[:-3] for n in ap.cls.location_name_groups if n.endswith(" #8"))
            names = rng.sample(again, 4)
            options["exclude_locations"] = names[:3] + [names[3] + " #8", CREDITS]
            if not options["seeing_stars"]:
                options["exclude_locations"].append(ap.displays["DLC2 Pizza"])
        players, out = work / "players", work / "out"
        write_yaml(players, "b.yaml", NAME, GAME, options)
        if cfg.multi:
            write_yaml(players, "a.yaml", "OtherGame", "APQuest", {})
            write_yaml(players, "c.yaml", "OtherALTTL", GAME, {"puzzle_count": 20})
        args = ap.generate.mystery_argparse(
            ["--player_files_path", str(players), "--outputpath", str(out),
             "--seed", str(cfg.seed), "--spoiler", "0"])
        self.mw = ap.main(*ap.generate.main(args))
        self.zip = next(out.glob("AP_*.zip"))
        with zipfile.ZipFile(self.zip) as z:
            raw = z.read(next(n for n in z.namelist() if n.endswith(".archipelago")))
        data = ap.utils.restricted_loads(zlib.decompress(raw[1:]))
        self.slot = next(s for s, info in data["slot_info"].items() if info.name == NAME)
        assert self.slot == (2 if cfg.multi else 1), self.slot
        # As a client receives it.
        self.slot_data = json.loads(json.dumps(data["slot_data"][self.slot]))
        self.world = self.mw.worlds[self.slot]
        self.names = {ap.cls.location_id_to_name[i] for i in data["locations"][self.slot]}
        self.events = [l for l in self.mw.get_locations(self.slot) if l.address is None]
        self.pre = [i for i in self.mw.precollected_items[self.slot] if i.code is not None]
        self.items = [l.item for l in self.mw.get_filled_locations()
                      if l.item.player == self.slot and l.item.code is not None]
        self.excluded = set(self.world.options.exclude_locations.value)
        self.oracle = Oracle(self.slot_data, ap.displays)

        self.local = work / "local"     # what UT finds in its Players folder
        self.local.mkdir()
        if cfg.local == "same":
            shutil.copy(players / "b.yaml", self.local)
        elif cfg.local == "decoy":
            other = GOALS[cfg.options["goal"] == GOALS[0]]
            write_yaml(self.local, "d.yaml", NAME, GAME, {
                "goal": other, "puzzle_count": 33, "pack_size": 6,
                "levels_to_beat": 7, "stars_to_collect": 8,
                "ability_locks": not cfg.options.get("ability_locks", True),
                "achievements": not cfg.options.get("achievements", False),
                "seeing_stars": not cfg.options["seeing_stars"],
                "exclude_locations": [CREDITS]})

    def reach(self, items):
        """What the generated multiworld itself puts in reach for this inventory:
        the checks, the goal count, and whether the goal is met."""
        state = self.ap.state(self.mw)
        for item in items:
            state.collect(item, True)
        state.sweep_for_advancements(locations=self.events)
        names = {l.name for l in self.mw.get_reachable_locations(state, self.slot)
                 if l.address is not None}
        token = "Star" if self.oracle.stars else "Level Beaten"
        return names, state.count(token, self.slot), self.mw.has_beaten_game(state, self.slot)

    def meet_cases(self, res):
        """Note which cases this seed is, from the seed and not from its yaml."""
        o, sd, levels = self.cfg.options, self.slot_data, self.slot_data["slots"]
        dlcs = (sd["cupboards_and_drawers"], sd["seeing_stars"])
        groups = self.ap.cls.location_name_groups
        met = {
            f"goal {sd['goal']}": True,
            {(0, 0): "no DLC", (1, 0): "DLC1 only", (0, 1): "DLC2 only",
             (1, 1): "both DLCs"}[dlcs]: True,
            "ability locks off": not sd["ability_locks"],
            "achievements": any(" - Achievement: " in n for n in self.names),
            "20 puzzles or fewer": len(levels) <= 20,
            "70 puzzles or more": len(levels) >= 70,
            "repeated puzzle": any(s["instance"] > 1 for s in levels),
            "excluded puzzle not in the seed": bool(self.excluded - self.names),
            "Credits excluded": CREDITS in self.excluded,
            "slot 2 of 3" if self.cfg.multi else "solo": True,
            f"local yaml {self.cfg.local}": True}
        res.seen.update(case for case, is_met in met.items() if is_met)


class Oracle:
    """The mod's reading of slot data. `displays` is names.json's level names."""

    def __init__(self, sd, displays):
        self.req = sd["requirements"]
        self.locks = sd["ability_locks"]
        self.start = set(sd["starting_abilities"])
        self.stars = sd["goal"] == "collect_stars"
        self.need = sd["stars_to_collect" if self.stars else "levels_to_beat"]
        slot_of = {}
        for index, slot in enumerate(sd["slots"]):
            again = f" #{slot['instance']}" if slot["instance"] > 1 else ""
            slot_of[displays[slot["levelId"]] + again + " - "] = index
        self.slot = {n: next(i for tag, i in slot_of.items() if n.startswith(tag))
                     for n in self.req}
        listed = {n: number for number, n in enumerate(self.req)}
        checks = [n for n in self.req if not n.endswith(" - Beaten")]
        # The track, first to last; within a puzzle, as requirements lists them.
        self.order = sorted(checks, key=lambda n: (self.slot[n], listed[n])) + [CREDITS]
        self.where = {n: self.position(self.slot[n], sd["pack_boundaries"]) for n in checks}
        self.where[CREDITS] = "the end of the track"
        self.or_used = False

    @staticmethod
    def position(index, boundaries):
        pack = sum(index >= end for end in boundaries)
        first = boundaries[pack - 1] if pack else 0
        return f"{f'Pack {pack}' if pack else 'Opening'}, puzzle {index - first + 1}"

    def reachable(self, name, held):
        need = self.req[name]
        if held[PACK] < need["packs"]:
            return False
        if not self.locks:
            return True
        has = lambda abilities: all(a in self.start or held[a] for a in abilities)
        if has(need["abilities"]):
            return True
        if any(map(has, need.get("orAbilities", ()))):
            self.or_used = True
            return True
        return False

    def judge(self, items, done):
        """(checks in reach, goal met) holding `items` with `done` counted."""
        held = Counter(i.name for i in items)
        names = {n for n in self.where if n != CREDITS and self.reachable(n, held)}
        go = bool(held[CREDITS_ITEM]) and done >= self.need
        return names | ({CREDITS} if go else set()), go

    def countable(self, items):
        """The goal count when everything in reach is done, as generation counts."""
        held = Counter(i.name for i in items)
        return sum(self.reachable(n, held) for n in self.req
                   if (" - Solution" in n if self.stars else n.endswith(" - Beaten")))

    def counted(self, checked):
        """The count the mod reports with these checks sent: every solution found,
        or every puzzle with one."""
        solved = [n for n in checked if " - Solution" in n]
        return len(solved) if self.stars else len({self.slot[n] for n in solved})


# --------------------------------------------------------------- driving UT


class Tracker:
    """One TrackerCore, used the way TrackerClient uses it."""

    def __init__(self, ap, res, seed, mode):
        self.ap, self.res, self.mode = ap, res, mode
        self.core = ap.core.TrackerCore(ap.log, False, False)
        self.core.enforce_deferred_connections = ap.modes(mode)
        with contextlib.redirect_stdout(io.StringIO()):
            self.core.run_generator(None, None, str(seed.local))
        self.world = None

    def connect(self, seed, slot_data=None):
        self.core.disconnect()
        self.core.gen_error = ""
        self.core.set_slot_params(GAME, seed.slot, NAME, 0)
        with contextlib.redirect_stdout(io.StringIO()):     # UT prints on a cache hit
            self.core.initalize_tracker_core(
                self.ap.cls, seed.slot_data if slot_data is None else slot_data)
        # The player's own choice in UT's settings; it runs custom_ut_sort.
        self.core.sorting_method = "apworld"
        self.seed, self.world = seed, self.core.get_current_world()
        return self.world

    def report(self, value):
        """What TrackerClient does when the data storage key arrives."""
        callback = getattr(self.world, "reconnect_found_entrances", None)
        if callback is None:
            self.res.fail("callback: the world has no reconnect_found_entrances")
            return
        callback(f"alttl_goal_0_{self.seed.slot}", value)
        self.res.same(f"report: {self.mode} {value!r} stored",
                      getattr(self.world, "ut_goal_done", "no ut_goal_done"),
                      value if isinstance(value, int) else 0)

    def check(self, what, items, done, missing=None):
        """Compare UT with the oracle for one inventory and goal count.
        Without `missing`, UT is offered every location id the game has."""
        res, seed, ids = self.res, self.seed, self.ap.cls.location_name_to_id
        offered = set(ids) if missing is None else missing
        want, go = seed.oracle.judge(seed.pre + items, done)
        want &= offered
        self.core.set_missing_locations({ids[n] for n in offered})
        self.core.set_items_received(
            [self.ap.network_item(i.code, -2, seed.slot, i.flags) for i in seed.pre + items])
        got = self.core.updateTracker()
        what = f"{self.mode} {what}"
        if got.state is None:
            res.fail(f"no answer: {what}: {last(self.core.gen_error)}")
            return None

        shown = set(got.in_logic_locations)
        res.none(f"listed but not in this seed: {what}", shown - seed.names)
        res.none(f"listed but locked: {what}", (shown & seed.names) - want)
        res.none(f"in reach but not listed: {what}", want - shown)
        res.none(f"glitched: {what}", got.glitched_locations)
        res.same(f"Go mode: {what}", bool(self.core.multiworld.has_beaten_game(
            got.state, self.core.player_id)), go)

        listed = {}
        for _, lines in sorted(self.core.log_lines.items()):
            for line in lines:
                listed.setdefault(line.group.value, []).append(line.location_label)
        for group, members in (("default", want - seed.excluded),
                               ("excluded", want & seed.excluded)):
            res.same(f"lines: {what} {group}", listed.pop(group, []),
                     [f"{n} ({seed.oracle.where[n]})" for n in seed.oracle.order
                      if n in members])
            res.seen["excluded label"] += group == "excluded" and bool(members)
        res.same(f"lines: {what} other groups", listed, {})

        res.seen["Go mode"] += go
        if CREDITS in offered:
            res.seen["Credits open" if CREDITS in want else "Credits held"] += 1
        return shown


# --------------------------------------------------------------- the checks


def check_slot_data(res, seed):
    """The oracle's reading of slot data covers exactly the seed's checks."""
    res.same("slot data: checks", set(seed.oracle.order), seed.names)
    res.same("slot data: exclude_locations", seed.slot_data.get("exclude_locations"),
             sorted(seed.excluded))


def check_world(res, seed, tracker):
    ours, theirs, mode = seed.world, tracker.world, tracker.mode
    plan = lambda w: [(s.level.level_id, s.instance, s.seed) for s in w.plan]
    res.same(f"world: {mode} plan", plan(theirs), plan(ours))
    for name in ("requirements", "pack_total", "pack_size", "goal_is_stars",
                 "levels_to_beat", "stars_to_collect", "credits_level"):
        res.same(f"world: {mode} {name}", getattr(theirs, name, None), getattr(ours, name))
    for name in ("live_abilities", "starting_abilities"):
        res.same(f"world: {mode} {name}", set(getattr(theirs, name)), set(getattr(ours, name)))
    res.same(f"world: {mode} exclude_locations",
             set(theirs.options.exclude_locations.value), seed.excluded)
    res.same(f"world: {mode} regions", {r.name for r in theirs.get_regions()},
             {r.name for r in ours.get_regions()})
    res.same(f"world: {mode} locations and events",
             {(l.name, l.address) for l in theirs.get_locations()},
             {(l.name, l.address) for l in ours.get_locations()})


def against_seed(res, seed, tracker, what, items, missing=None):
    """UT, with the count generation would reach, against the seed itself, and the
    oracle against it too. Returns the seed's own reachable checks."""
    reach, count, go = seed.reach(items)
    res.same(f"oracle against seed: {what} count", seed.oracle.countable(seed.pre + items), count)
    names, oracle_go = seed.oracle.judge(seed.pre + items, count)
    res.same(f"oracle against seed: {what}", names, reach)
    res.same(f"oracle against seed: {what} goal", oracle_go, go)
    if tracker.mode != "off":
        tracker.report(count)
    shown = tracker.check(f"{what}, count {count}", items, count, missing)
    if shown is not None:
        res.same(f"seed against UT: {tracker.mode} {what}", shown,
                 reach if missing is None else reach & missing)
    return reach


def check_spheres(res, seed, tracker):
    """Walk the seed as it plays out, once with the count the mod would report for
    the checks sent, and once with the count generation assumes."""
    got, checked, steps = [], set(), 0
    for number, sphere in enumerate(seed.mw.get_sendable_spheres()):
        own = {l.name for l in sphere if l.player == seed.slot and l.address is not None}
        left = seed.names - checked
        if tracker.mode != "off":
            done = seed.oracle.counted(checked)
            tracker.report(done)
            tracker.check(f"sphere {number}, {done} done", got, done, left)
        reach = against_seed(res, seed, tracker, f"sphere {number}", got, left)
        res.same(f"sphere: {number}", reach - checked, own)
        steps += 1
        got += [l.item for l in sphere
                if l.item.player == seed.slot and l.item.code is not None]
        checked |= own
    return steps


def inventories(seed, rng):
    """Random part-way inventories: some by density, some holding all but a few
    kinds of item, which is where one missing ability shows."""
    kinds = sorted({i.name for i in seed.items if i.advancement})
    for n in range(PARTIALS):
        if n % 2:
            gone = set(rng.sample(kinds, min(len(kinds), 1 + n // 2)))
            yield [i for i in seed.items if i.name not in gone]
        else:
            share = rng.choice((0.1, 0.25, 0.4, 0.6, 0.8))
            yield [i for i in seed.items if rng.random() < share]


def check_partial(res, seed, tracker):
    rng = random.Random(f"{seed.cfg.seed} {tracker.mode}")
    for n, items in enumerate(inventories(seed, rng)):
        if tracker.mode != "off":
            done = rng.randint(0, 2 * seed.oracle.need)
            tracker.report(done)
            tracker.check(f"inventory {n}, {done} done", items, done)
        against_seed(res, seed, tracker, f"inventory {n}", items)


def check_gate(res, seed, tracker):
    """The credits with a fixed inventory, so only the report can move them."""
    need, everything = seed.oracle.need, seed.items
    no_credits = [i for i in everything if i.name != CREDITS_ITEM]
    only_credits = [i for i in everything if i.name == CREDITS_ITEM]
    for what, report, items in (
            ("no report", None, everything),
            ("one short", need - 1, everything),
            ("enough", need, everything),
            ("junk", ["junk"], everything),
            ("enough, only the Credits item", need, only_credits),
            ("enough, without the Credits item", need, no_credits),
            ("withdrawn to 0", 0, everything),
            ("more than enough", need + 5, everything),
            ("withdrawn to nothing", None, everything)):
        tracker.report(report)
        tracker.check(f"gate, {what}", items, report if isinstance(report, int) else 0)


def check_reachable_gate(res, seed, tracker):
    """Mode "off" counts what is in reach: hold back one kind of item at a time."""
    for kind in sorted({i.name for i in seed.items if i.advancement}):
        items = [i for i in seed.items if i.name != kind]
        tracker.check(f"all but {kind}", items, seed.oracle.countable(seed.pre + items))


def check_reuse(res, seed, other, tracker):
    """Leave with a full report, visit another seed, come back to the cached
    world: neither connection may start with the other's count."""
    tracker.report(999)
    left = tracker.core.multiworld
    for what, target in (("another seed", other), ("back again", seed)):
        if tracker.connect(target) is None:
            res.fail(f"reuse: {what}, no world: {why(tracker.core)}")
            return
        tracker.report(None)
        tracker.check(f"{what}, no report", target.items, 0)
    res.same("reuse: UT took its cached world", tracker.core.multiworld is left, True)
    res.seen["cached world reused"] += tracker.core.multiworld is left


def forget_cached(ap):
    ap.core.TrackerCore.cached_multiworlds.clear()
    ap.core.TrackerCore.cached_slot_data.clear()


def check_seed(ap, res, cfg, work):
    seed = Seed(ap, cfg, work / "seed")
    other = Seed(ap, mix(9000 + cfg.seed, GOALS[cfg.options["goal"] == GOALS[0]],
                         False, False, 10, need=4), work / "other")
    say(f"[{res.tag}] generated: {len(seed.names)} checks, goal needs {seed.oracle.need}")
    seed.meet_cases(res)
    check_slot_data(res, seed)
    built = False
    for mode in MODES:
        before = res.differences
        forget_cached(ap)
        tracker = Tracker(ap, res, seed, mode)
        if tracker.connect(seed) is None:
            res.fail(f"no world: {mode}: {why(tracker.core)}")
            continue
        built = True
        res.seen[f"mode {mode}"] += 1
        check_world(res, seed, tracker)
        if mode != "off":
            # UT draws its list once before the server answers.
            tracker.check("gate, never reported", seed.items, 0)
        steps = check_spheres(res, seed, tracker)
        check_partial(res, seed, tracker)
        if mode == "off":
            check_reachable_gate(res, seed, tracker)
        else:
            check_gate(res, seed, tracker)
            check_reuse(res, seed, other, tracker)
        say(f"[{res.tag}] mode {mode}: {steps} spheres, {PARTIALS} inventories, "
            f"{res.differences - before} differences")
    res.seen["orAbilities decided a check"] += seed.oracle.or_used
    res.compared = int(built)


def check_keys(ap, res, cfg, work):
    """Slot data UT cannot use must be refused in one clear message, and a key it
    does not ask for must not matter."""
    seed = Seed(ap, cfg, work)
    module = sys.modules.get(ap.cls.__module__ + ".universal_tracker")
    needed = set(getattr(module, "REQUIRED_KEYS", ()))
    if not needed:
        res.fail("missing key: the apworld has no universal_tracker.REQUIRED_KEYS")
    res.none("missing key: needed but not in slot data", needed - set(seed.slot_data))
    tracker = Tracker(ap, res, seed, "default")

    def refused(what, slot_data, words):
        forget_cached(ap)
        world, error = tracker.connect(seed, slot_data), tracker.core.gen_error
        lines = sum(map(len, tracker.core.log_lines.values()))
        good = (world is None and tracker.core.tracker_disabled and lines == 1
                and "Traceback" not in error and all(w in error for w in words))
        res.same(f"{what} gives one clear message", "clear message" if good else
                 f"world {world is not None}, {lines} lines, error {last(error)}",
                 "clear message")
        return good

    for key in seed.slot_data:
        without = {k: v for k, v in seed.slot_data.items() if k != key}
        if key in needed:
            res.seen["missing key refused"] += refused(f"missing key: {key}", without, [key])
            continue
        forget_cached(ap)
        if tracker.connect(seed, without) is None:
            res.fail(f"missing key: {key} is not in REQUIRED_KEYS, yet: {why(tracker.core)}")
            continue
        for done in (seed.oracle.need - 1, seed.oracle.need):
            tracker.report(done)
            tracker.check(f"without {key}, {done} done", seed.items, done)
    ours, wrong = seed.slot_data["world_version"], "0.0.1"
    res.seen["wrong version refused"] += refused(
        "version: a wrong one", seed.slot_data | {"world_version": wrong}, [ours, wrong])
    forget_cached(ap)
    if tracker.connect(seed) is None:
        res.fail(f"version: a good seed after a refused one: {why(tracker.core)}")
    else:
        tracker.report(None)
        tracker.check("a good seed after a refused one", seed.items, 0)
    say(f"[{res.tag}] {len(seed.slot_data)} keys removed in turn, {len(needed)} of them "
        f"needed, {res.differences} differences")


# --------------------------------------------------------------- live


def mod_key(res):
    """The key the mod writes, as a template read from its own source."""
    source = REPO / "src/ALTTLArchipelago.Core/GoalReport.cs"
    found = source.exists() and re.search(
        r'Key\(int team, int slot\)\s*=>\s*\$"([^"]+)"', source.read_text("utf-8-sig"))
    if found:
        return found.group(1)
    res.fail("live: no Key(int team, int slot) template in Core GoalReport.cs")
    return "alttl_goal_{team}_{slot}"


async def until(condition, seconds=15.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.05)
    return False


async def write_report(port, key, value):
    """Connect as the game does and replace the count."""
    import websockets
    async with websockets.connect(f"ws://localhost:{port}", max_size=None) as ws:
        await ws.recv()
        await ws.send(json.dumps([{
            "cmd": "Connect", "game": GAME, "name": NAME, "uuid": "ut-check",
            "version": {"major": 0, "minor": 6, "build": 7, "class": "Version"},
            "items_handling": 7, "tags": [], "slot_data": False, "password": None}]))
        await ws.send(json.dumps([{
            "cmd": "Set", "key": key, "default": 0, "want_reply": True,
            "operations": [{"operation": "replace", "value": value}]}]))
        while True:
            for packet in json.loads(await asyncio.wait_for(ws.recv(), 15)):
                if packet["cmd"] == "SetReply":
                    return
                if packet["cmd"] == "ConnectionRefused":
                    raise RuntimeError(f"the server refused: {packet}")


# MultiServer with the run's own user folder, so it writes nothing in the checkout.
SERVER = ("import sys, runpy, Utils; sys.modules['pyximport'] = None; Utils.user_path.cached_path = sys.argv.pop(1); "
          "runpy.run_path('MultiServer.py', run_name='__main__')")


async def live(ap, res, seed, work):
    from CommonClient import server_loop
    from worlds.tracker.TrackerClient import TrackerGameContext

    forget_cached(ap)
    template = mod_key(res)
    key = template.format(team=0, slot=seed.slot)
    theirs = getattr(ap.cls, "found_entrances_datastorage_key", None)
    # Two different numbers, so a swapped team and slot shows.
    res.same("live: mod and apworld name one key",
             theirs.format(team=3, player=5) if isinstance(theirs, str) else theirs,
             template.format(team=3, slot=5))
    need = seed.oracle.need
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    log = open(work / "server.log", "w", encoding="utf-8")
    server = subprocess.Popen(
        [sys.executable, "-c", SERVER, str(ap.user), str(seed.zip), "--host", "localhost",
         "--port", str(port), "--disable_save"],
        cwd=ap.root, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, text=True)
    ctx, before = None, res.differences
    try:
        def listening():
            with socket.socket() as probe:
                return probe.connect_ex(("127.0.0.1", port)) == 0
        if not await until(lambda: server.poll() is not None or listening(), 180) \
                or server.poll() is not None:
            res.fail("live: the server did not start")
            return
        say(f"[{res.tag}] step 1/6: server up on port {port}")

        ctx = TrackerGameContext(f"ws://localhost:{port}", None)
        ctx.auth = ctx.username = NAME
        ctx.server_task = asyncio.create_task(server_loop(ctx), name="server loop")
        ctx.run_generator()
        core = ctx.tracker_core
        if not await until(lambda: core.get_current_world() is not None, 30):
            res.fail(f"live: UT's client built no world: {why(core)}")
            return
        res.same("live: UT asked the server for the report",
                 await until(lambda: key in ctx.stored_data), True)
        say(f"[{res.tag}] step 2/6: UT connected, no report on the server")

        def send(items):
            for item in items:
                server.stdin.write(f"/send {NAME} {item.name}\n")
            server.stdin.flush()

        async def shows(what, items, done):
            total = len(seed.pre) + len(items)
            if not await until(lambda: len(ctx.items_received) >= total, 60):
                res.fail(f"live: {what}: {len(ctx.items_received)} of {total} items arrived")
                return
            want, _ = seed.oracle.judge(seed.pre + items, done)
            names = lambda: {ap.cls.location_id_to_name[i] for i in core.locations_available}
            await until(lambda: names() == want, 10)
            await asyncio.sleep(0.3)        # a late redraw must not undo it
            res.same(f"live: {what}", names(), want)

        async def report(what, items, done):
            await write_report(port, key, done)
            res.same(f"live: {what} reaches UT",
                     await until(lambda: ctx.stored_data.get(key) == done), True)
            await shows(what, items, done)
            say(f"[{res.tag}] step {step}/6: count {done} of {need}, {what}")

        step = 3
        rest = [i for i in seed.items if i.name != CREDITS_ITEM]
        everything = rest + [i for i in seed.items if i.name == CREDITS_ITEM]
        send(rest)
        await shows("no report", rest, 0)
        await report("enough, without the Credits item", rest, need)
        send(everything[len(rest):])
        await shows("the Credits item arrives", everything, need)
        step = 4
        await report("one short", everything, need - 1)
        await report("enough again", everything, need)
        step = 5
        await report("withdrawn to 0", everything, 0)

        await ctx.disconnect()
        await write_report(port, key, need)
        ctx.username = NAME
        await ctx.connect(f"ws://localhost:{port}")
        if not await until(lambda: core.get_current_world() is not None, 30):
            res.fail("live: UT did not reconnect")
            return
        await shows("written while UT was away", everything, need)
        say(f"[{res.tag}] step 6/6: reconnected and read the stored count")
        res.seen[f"live {seed.slot_data['goal']}"] += 1
    finally:
        if ctx is not None:
            ctx.exit_event.set()
            try:
                await asyncio.wait_for(ctx.shutdown(), 15)
            except asyncio.TimeoutError:
                say(f"[{res.tag}] UT's client did not stop by itself and was cancelled")
        server.terminate()
        server.wait(30)
        log.close()
        if res.differences > before:
            for line in (work / "server.log").read_text("utf-8", "replace").splitlines()[-3:]:
                say(f"[{res.tag}] server log: {line}")


def check_live(ap, res, cfg, work):
    seed = Seed(ap, cfg, work)
    try:
        asyncio.run(asyncio.wait_for(live(ap, res, seed, work), LIVE_LIMIT))
    except Exception:
        res.fail("live: stopped: " + traceback.format_exc())


# --------------------------------------------------------------- workers


def files_of(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts}


def load_archipelago(root, tracker, user):
    """Import the checkout with `user` as its user folder: Archipelago keeps custom
    worlds, Players, settings, storage, logs and caches there."""
    os.environ["SKIP_REQUIREMENTS_UPDATE"] = "1"
    sys.path[0] = str(root)         # the checkout, not this script's folder
    sys.argv = [sys.argv[0], "--nogui"]
    os.chdir(root)
    # UT opens a folder picker on screen when its default Players folder is missing.
    (user / "Players").mkdir(parents=True)
    (user / "worlds").mkdir()
    shutil.copy(tracker, user / "worlds" / "tracker.apworld")
    # Without a built _speedups, Archipelago compiles one into a folder every
    # process of this user shares; plain Python does the same work here.
    sys.modules["pyximport"] = None
    import Utils
    Utils.user_path.cached_path = str(user)
    Utils.cache_path.cached_path = str(user / "cache")
    import settings
    settings.skip_autosave = True
    import worlds                   # noqa: F401 - registers custom worlds first
    import Generate
    import Main
    from BaseClasses import CollectionState
    from NetUtils import NetworkItem
    from worlds.AutoWorld import AutoWorldRegister
    from worlds.tracker import UT_VERSION, DeferredEntranceMode, TrackerCore
    log = logging.getLogger("ut_check")
    log.setLevel(logging.CRITICAL + 1)      # UT's errors are read from gen_error
    names = json.loads((root / "worlds/alttl/data/names.json").read_text("utf-8"))
    return SimpleNamespace(
        root=root, user=user, cls=AutoWorldRegister.world_types[GAME], core=TrackerCore,
        modes=DeferredEntranceMode, log=log, generate=Generate, main=Main.main,
        utils=Utils, state=CollectionState, network_item=NetworkItem,
        displays={i: level["display"] for i, level in names["levels"].items()},
        versions=f"Archipelago {Utils.__version__}, Universal Tracker {UT_VERSION}")


AP = None       # this worker process's Archipelago, loaded by its first job


def work_on(check, tag, cfg, root, tracker, work):
    """One job in a worker process. Never raises: a crash is a difference."""
    global AP
    res = Results(tag)
    try:
        if AP is None:
            user = work / f"user-{os.getpid()}"
            AP = load_archipelago(root, tracker, user)
            say(f"[worker {os.getpid()}] loaded {AP.versions}")
        folder = work / re.sub(r"\W+", "-", tag)
        folder.mkdir()
        # Generation and the server's client log through the root logger.
        logging.disable(logging.CRITICAL)
        check(AP, res, cfg, folder)
    except Exception:
        res.fail("stopped: " + traceback.format_exc())
    hidden = sum(max(0, n - SHOWN) for n in res.failed.values())
    say(f"[{tag}] finished: {sum(res.checks.values())} checks, {res.differences} differences"
        + (f", {hidden} of them not shown" if hidden else ""))
    return res


def run(root, tracker, count, jobs, work):
    small = [mix(9999, goal, False, False, 10, exclude=True, multi=True, need=4)
             for goal in GOALS]
    todo = [(check_live, f"live {cfg.options['goal']}", cfg) for cfg in small]
    todo.append((check_keys, "keys", small[0]))
    seeds = [(check_seed, f"{n}/{count} {label(cfg)}", cfg)
             for n, cfg in enumerate(configs(count), 1)]
    # Longest first, so no long one starts last.
    todo += sorted(seeds, key=lambda job: -job[2].options["puzzle_count"])
    jobs = min(jobs, len(todo))
    say(f"[setup] {len(todo)} jobs in {jobs} processes, {root}")

    total, began = Results("summary"), time.monotonic()
    with ProcessPoolExecutor(jobs, multiprocessing.get_context("spawn")) as pool:
        waiting = {pool.submit(work_on, *job, root, tracker, work) for job in todo}
        while waiting:
            done, waiting = wait(waiting, HEARTBEAT, FIRST_COMPLETED)
            for future in done:
                try:
                    res = future.result()
                except Exception as error:      # the process itself died
                    total.failed["worker died"] += 1
                    say(f"[summary] FAIL worker died: {error!r}")
                    continue
                total.compared += res.compared
                for name in ("checks", "seen", "failed"):
                    getattr(total, name).update(getattr(res, name))
            if not done:
                say(f"[progress] {len(todo) - len(waiting)}/{len(todo)} jobs finished "
                    f"after {time.monotonic() - began:.0f}s")

    unmet = [case for case in CASES if not total.seen[case]]
    if unmet:
        total.failed["case never met"] += len(unmet)
        say(f"[summary] FAIL case never met: {', '.join(unmet)}")
    say("[summary] checks: " + ", ".join(f"{k} {v}" for k, v in sorted(total.checks.items())))
    say("[summary] cases met: " + ", ".join(f"{c} {total.seen[c]}" for c in CASES
                                            if total.seen[c]))
    if total.failed:
        say("[summary] DIFFERENCES by kind: "
            + ", ".join(f"{k} {v}" for k, v in sorted(total.failed.items())))
    good = not total.differences and total.compared == count
    say(f"Done: {'PASS' if good else 'FAIL'}, {total.compared} of {count} seeds compared, "
        f"{sum(total.checks.values())} checks, {total.differences} differences, "
        f"{time.monotonic() - began:.0f}s")
    return 0 if good else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--ap", required=True, type=Path, help="Archipelago checkout")
    parser.add_argument("--tracker", required=True, type=Path, help="tracker.apworld")
    parser.add_argument("--seeds", type=int, default=24, help="seeds to compare")
    parser.add_argument("--jobs", type=int, default=max(1, min(12, (os.cpu_count() or 1) - 4)),
                        help="worker processes")
    parser.add_argument("--apworld", type=Path, default=REPO / "apworld" / "alttl",
                        help="what the checkout's worlds/alttl must equal")
    a = parser.parse_args()
    root = a.ap.resolve()
    if files_of(a.apworld) != files_of(root / "worlds" / "alttl"):
        say(f"FAIL: {root / 'worlds' / 'alttl'} is not a copy of {a.apworld}; sync it first")
        return 1
    work = Path(tempfile.mkdtemp(prefix="ut-check-"))
    try:
        return run(root, a.tracker.resolve(), a.seeds, max(1, a.jobs), work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
