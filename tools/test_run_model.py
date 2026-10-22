"""Play the real seed on paper, in milliseconds.

tools/test_scheduler.py covers choose_slot and paper_run on small
synthetic worlds. The real run opens some slots and waits for Progressive
Puzzle Packs placed in the seed, so a scheduler that clears a synthetic
world can still deadlock on the real economy. This composes the two layers
that can be tested without a game - DATA reads the seed, CHOICE decides
what to play - and
asks: given this seed's actual packs, abilities and Skips, is the run
clearable at all?

    ALTTL_SEED_DIR=testserver/out-dlc py -3.13 tools/test_run_model.py

Seeds come from tools/make-seed.py, which needs no game. The newest zip in
ALTTL_SEED_DIR (default testserver/out-dlc) is used; with none, every test
skips.

It is not the game. It models the harness's decisions, not its hands:
whether a controller can actually be forced is a DRIVE question and
tools/probe-slots.py answers it one level at a time. A pass here means
"the scheduling cannot deadlock on this seed", which is a necessary
condition for the gate and not a sufficient one.

A slot counts as beaten by its Beaten token, as play() counts it (see
play_on_paper). When a change to the harness cannot be measured here, fix
this model first: that is cheaper than a gate run.

tools/predict_gate.py does NOT use this model: it asks the gate's own
production pre-flight (release_e2e.judge_seed), so it cannot disagree
with the seed walk.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import release_e2e as e2e

OUT = os.path.join(e2e.REPO,
                   os.environ.get("ALTTL_SEED_DIR",
                                  os.path.join("testserver", "out-dlc")))

#: Generous. The real gate gives up at MAX_ROUNDS = 60; anything needing
#: more than this on paper is a deadlock, not a slow run.
ROUNDS = 400


def load():
    zips = [f for f in os.listdir(OUT) if f.endswith(".zip")] \
        if os.path.isdir(OUT) else []
    if not zips:
        raise unittest.SkipTest(
            f"no seed in {OUT} - make one with tools/make-seed.py")
    seed = max(zips, key=lambda f: os.path.getmtime(os.path.join(OUT, f)))
    plan = e2e.read_plan(OUT, seed)
    starting, placements = e2e.read_spoiler(OUT, seed)
    return plan, starting, dict(placements)


def container_excludes(where):
    """Locations in this seed the harness physically cannot earn.

    Whatever drawer, cupboard and spring locations the gate's yaml lists
    (none today: those controllers are notALocation) have progression
    kept off them, because the harness solves by
    setting a controller's solved flag and a drawer is an interaction,
    not an arrangement. A PLAYER earns these normally (hand-tested), so
    this is the harness declaring its own blind spot. A model that
    collects locations the harness cannot reach is a model of a different
    program. Read from the same yaml the gate generates from, so the two
    cannot drift.
    """
    excluded = {line.strip()[2:]
                for line in e2e.yaml_text(False, False, True).splitlines()
                if line.strip().startswith("- ")}
    present = {loc for locs in where.values() for loc in locs}

    # Alternate solutions are the same blind spot. The harness
    # force-solves a controller, which produces ONE arrangement; a
    # level's other solutions are different arrangements and it can
    # never make them. Like the drawers, a Skip grants them outright and
    # nothing else does. With fixed endings that is every ending but the
    # one forcing files, which locations_for_slots lists first.
    alternates = {loc for slot in where
                  for loc in e2e.alternate_solutions(slot, where)}
    return (excluded & present) | alternates


def open_for(packs, boundaries):
    """How many slots are open holding `packs` Progressive Puzzle Packs.

    boundaries is cumulative: [5, 8] means five open free and the first
    pack opens the rest. Holding more packs than the seed has does not
    open more than every slot.
    """
    return boundaries[min(packs, len(boundaries) - 1)]


def play_on_paper(plan, starting, placements, unforceable=(), park=True,
                  rounds=ROUNDS, unearnable=None, known_unforceable=None):
    """Run choose_slot against the seed's real economy.

    `unforceable` names slots the harness cannot complete by forcing
    controllers - it has to spend a Skip. That is the harness's one real
    limitation and the reason KNOWN_UNFORCEABLE exists.

    Returns a dict of what happened, so a failing test can print it.
    """
    slots = plan["slots"]
    where = e2e.locations_for_slots(plan)
    boundaries = plan["boundaries"]
    e2e._load_ability_tables()
    if unearnable is None:
        unearnable = container_excludes(where)

    held = {i for i in starting if i in e2e._ABILITY_NAMES}
    skips = sum(1 for i in starting if i == "Skip")
    packs = sum(1 for i in starting if i == "Progressive Puzzle Pack")

    collected, beaten, skipped = set(), set(), set()
    barren, fruitless = {}, {}
    attempts = {i: 0 for i in range(len(slots))}
    idle, spent, credits = 0, 0, False
    trace = []
    spent_on = []
    refused_on = []
    if known_unforceable is None:
        known_unforceable = set(e2e.KNOWN_UNFORCEABLE)

    for _round in range(rounds):
        open_slots = open_for(packs, boundaries)
        slot, why, buy = e2e.choose_slot(
            slots, plan, where, open_slots=open_slots, beaten=set(beaten),
            attempts=attempts, barren=barren, held=held, collected=collected,
            skipped=skipped, credits=credits, idle=idle,
            skips_out=(spent >= skips))
        if slot is None:
            trace.append(f"stop: {why}")
            break

        attempts[slot] += 1
        got = set()
        forced = slot not in unforceable
        if forced:
            for loc in where[slot]:
                if loc in collected or loc in unearnable:
                    continue
                if set(plan["requirements"].get(loc, ())) <= held:
                    got.add(loc)

        # A Skip grants the whole card, which is the only way anything on
        # an unforceable level ever comes out.
        # Mirror play()'s deferral or the prediction is fiction. An
        # unforceable level that is still ability-gated holds its Skip
        # while other slots are moving, and spends once the run is
        # stuck. STUCK_AFTER is read from the harness so the two cannot
        # drift.
        gated_now = any(
            not set(plan["requirements"].get(loc, ())) <= held
            for loc in where[slot] if loc not in collected)
        defer = gated_now and not buy and idle < e2e.STUCK_AFTER

        # Model the refusal too, or this cannot see a starved run.
        # play() refuses a Skip the stall path did not choose on a level
        # outside UNFORCEABLE that holds nothing only a Skip can release.
        # This model checks known_unforceable alone (KNOWN_UNFORCEABLE by
        # default), so it can refuse a Skip that play() would spend.
        surprise = not buy and slots[slot][1] not in known_unforceable
        wants_skip = (buy or (not got and slot not in beaten)) \
            and not defer and not surprise
        if surprise and not buy:
            refused_on.append(slots[slot][1])
        if wants_skip and spent < skips and slot not in skipped:
            # Record what the gate will judge, not just the count. Two
            # of the gate's checks are about WHICH level a Skip went to
            # and whether it was still ability-gated at the time, and
            # everything needed to decide them is already here.
            spent_on.append({
                "slot": slot,
                "level_id": slots[slot][1],
                "reason": ("last-resort" if why == e2e.LAST_RESORT
                           else "unreachable-check" if buy
                           else "unforceable"),
                "gated": gated_now,
            })
            spent += 1
            skipped.add(slot)
            got |= {loc for loc in where[slot] if loc not in collected}

        for loc in sorted(got):
            collected.add(loc)
            item = placements.get(loc)
            if item in e2e._ABILITY_NAMES:
                held.add(item)
            elif item == "Progressive Puzzle Pack":
                packs += 1
            elif item == "Skip":
                skips += 1

        # Beaten means the token, exactly as play() counts it (the mod
        # files it when the level completes, with no reachability
        # check). "Every location collected" is a different thing: a card
        # carrying a drawer location the harness cannot pull is BEATEN in
        # the game and never complete, and counting it so would never
        # produce a beaten-but-incomplete slot - the one state the stall
        # Skip exists for - so the stall path would go unexercised.
        token = None
        for loc in where[slot]:
            if loc.endswith(" - Beaten"):
                token = loc
                break
        if token is None:
            if all(loc in collected for loc in where[slot]):
                beaten.add(slot)
        elif token in collected:
            beaten.add(slot)
        if len(beaten) >= len(slots):
            credits = True

        trace.append(
            f"r{_round:03d} slot {slot} {slots[slot][1]:30s} "
            f"{'skip ' if wants_skip else '     '}+{len(got):2d} "
            f"open={open_slots} packs={packs} beaten={len(beaten)}"
            f" why={why}")

        if got:
            idle = 0
            fruitless[slot] = 0
        else:
            idle += 1
            fruitless[slot] = fruitless.get(slot, 0) + 1
            if park and fruitless[slot] >= 2:
                barren[slot] = frozenset(held)

        if credits:
            break

    return {
        "beaten": len(beaten), "slots": len(slots), "attempts": attempts,
        "spent": spent, "spent_on": spent_on, "refused_on": refused_on,
        "packs": packs,
        "held": sorted(held),
        "collected": len(collected),
        # What the gate actually asserts is BEATEN TOKENS, not "every
        # location collected". A card with an unearnable drawer location
        # on it is still beaten; it is just not cleared.
        "tokens": sum(1 for loc in collected if loc.endswith(" - Beaten")),
        "unearnable": sorted(unearnable),
        "outstanding": sorted(set(plan["requirements"]) - collected),
        "trace": trace,
    }


class TestTheSeedIsClearableOnPaper(unittest.TestCase):
    """The newest seed, played on paper: a gate's question in milliseconds."""

    @classmethod
    def setUpClass(cls):
        cls.plan, cls.starting, cls.placements = load()
        cls.outcome = play_on_paper(cls.plan, cls.starting, cls.placements)

    def report(self):
        r = self.outcome
        return ("\n" + "\n".join(r["trace"][-25:])
                + f"\n\nbeaten {r['beaten']}/{r['slots']}  "
                  f"skips spent {r['spent']}  packs {r['packs']}  "
                  f"abilities {r['held']}\n"
                  f"outstanding: {r['outstanding'][:8]}")

    def test_the_run_reaches_every_slot(self):
        """Every slot ends beaten: a slot the packs never open cannot be,
        however well the scheduler behaves."""
        self.assertEqual(self.outcome["slots"], self.outcome["beaten"],
                         self.report())

    def test_it_does_not_grind(self):
        """No slot is visited more than 6 times: the gate gives up at 60
        rounds, so spinning on paper is spinning there."""
        worst = max(self.outcome["attempts"].values())
        self.assertLessEqual(worst, 6,
                             f"slot visited {worst} times: {self.report()}")

    def test_it_stays_inside_the_skip_supply(self):
        available = sum(1 for i in self.starting if i == "Skip") + \
            sum(1 for v in self.placements.values() if v == "Skip")
        self.assertLessEqual(self.outcome["spent"], available, self.report())

    def test_every_slot_banks_its_beaten_token(self):
        """Every slot banks its Beaten token, which is what the gate asserts.

        A card carrying a location the harness cannot earn is BEATEN
        without being cleared, so "every location collected" would
        disagree with the gate about what success means.
        """
        self.assertEqual(self.outcome["slots"], self.outcome["tokens"],
                         self.report())

    def test_the_container_locations_are_actually_modelled(self):
        """Some locations are modelled as unearnable.

        With them collected for free the model plays a game the harness
        cannot play and predicts too few rounds and Skips. They are the
        alternate solutions forcing never makes, plus any location the
        --dlc yaml excludes (container_excludes). A base-game seed is
        skipped.
        """
        if not any(level_id.startswith("DLC")
                   for _i, level_id in self.plan["slots"]):
            self.skipTest("base seed - the container excludes are DLC-only")
        self.assertTrue(self.outcome["unearnable"],
                        "no container locations modelled as unearnable - "
                        "either the yaml stopped excluding them or the "
                        "matching broke")

    def test_the_only_things_left_are_the_ones_it_cannot_earn(self):
        """Nothing outstanding except the harness's own blind spot.

        A card with an alternate solution, which forcing never makes, is
        beaten in the game and that location simply stays uncollected.
        Anything still outstanding must be something the harness was never
        able to earn.
        """
        leftover = set(self.outcome["outstanding"])
        unearnable = set(self.outcome["unearnable"])
        self.assertTrue(leftover <= unearnable,
                        f"left behind something it could have earned: "
                        f"{sorted(leftover - unearnable)[:5]}{self.report()}")

    def test_the_seed_really_needs_its_packs(self):
        """Guard against a vacuous pass.

        If every slot were open from the start, this whole file would be
        testing the same thing test_scheduler already does.
        """
        self.assertLess(self.plan["boundaries"][0], len(self.plan["slots"]),
                        "this seed opens every slot for free - it cannot "
                        "exercise the pack economy")


class TestTheModelNoticesADeadlock(unittest.TestCase):
    """These make the model fail on purpose: a model that has never failed
    is a model nobody has checked."""

    @classmethod
    def setUpClass(cls):
        cls.plan, cls.starting, cls.placements = load()

    def test_a_run_with_no_skips_and_an_unforceable_slot_is_caught(self):
        starting = [i for i in self.starting if i != "Skip"]
        placements = {k: v for k, v in self.placements.items() if v != "Skip"}
        out = play_on_paper(self.plan, starting, placements,
                            unforceable={0, 1, 2, 3, 4})
        self.assertLess(out["beaten"], out["slots"],
                        "the model cleared a run it had no way to clear")

    def test_withholding_the_pack_strands_the_closed_slots(self):
        """With every pack replaced, the slots behind packs stay unbeaten:
        the deadlock this file exists for."""
        placements = {k: ("Hint Page" if v == "Progressive Puzzle Pack" else v)
                      for k, v in self.placements.items()}
        out = play_on_paper(self.plan, self.starting, placements)
        self.assertLess(out["beaten"], out["slots"],
                        "slots behind a pack were beaten without the pack")


if __name__ == "__main__":
    unittest.main(verbosity=2)
