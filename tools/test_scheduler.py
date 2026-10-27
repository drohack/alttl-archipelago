"""The release harness (release_e2e.py), tested without a game.

Covers the scheduler (choose_slot, arrow_slot), the log and transcript
readers, and the parts of play() that can only be checked by reading its
source. Each test is a scheduling failure reduced to the smallest world that
shows it; scheduling bugs are arithmetic over sets, so they belong here
rather than in a full release gate. The suite is deterministic and
runs in milliseconds.

    py -3.13 tools/test_scheduler.py

Prints one line per test (unittest, verbosity 2) and a summary; exits
non-zero on any failure.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import release_e2e as e2e


def world(levels, requirements, order=None):
    """A fake run: slot list, per-location requirements, planned order."""
    slots = [(100 + i, name) for i, name in enumerate(levels)]
    plan = {
        "slots": slots,
        "boundaries": [len(levels)],
        "requirements": {loc: list(abilities)
                         for loc, abilities in requirements.items()},
        "order": order or list(levels),
    }
    # locations_for_slots maps by DISPLAY name; these fakes use the level id
    # as its own display, which names.json will not know about. Build the
    # mapping directly so the test does not depend on the real tables.
    where = {}
    for i, name in enumerate(levels):
        where[i] = [loc for loc in requirements if loc.startswith(name + " - ")]
    return slots, plan, where


def code_only(text):
    """The source with comment lines removed.

    Use this for every "the source must not contain X" assertion, so a
    comment that names the banned text does not trip the test.
    """
    return "\n".join(line for line in text.splitlines()
                     if not line.strip().startswith("#"))


def part_locations():
    """Every part location name the current tables mint.

    A single-part level mints none (data.Level.has_parts): its part check
    would be the same event as its Solution check.
    """
    with open(os.path.join(e2e.REPO, "apworld", "alttl", "data",
                           "names.json"), encoding="utf-8") as fh:
        levels = json.load(fh)["levels"]
    return {f"{lv['display']} - {part['display']}"
            for lv in levels.values() if len(lv["parts"]) > 1
            for part in lv["parts"].values()}


def pick(slots, plan, where, **kwargs):
    kwargs.setdefault("open_slots", len(slots))
    kwargs.setdefault("beaten", set())
    kwargs.setdefault("attempts", {i: 0 for i in range(len(slots))})
    kwargs.setdefault("barren", {})
    kwargs.setdefault("held", set())
    kwargs.setdefault("collected", set())
    kwargs.setdefault("skipped", set())
    kwargs.setdefault("credits", False)
    kwargs.setdefault("idle", 0)
    kwargs.setdefault("skips_out", False)
    return e2e.choose_slot(slots, plan, where, **kwargs)


class TestItPlaysWhatItCan(unittest.TestCase):

    def test_a_level_needing_nothing_is_playable(self):
        slots, plan, where = world(
            ["A"], {"A - Solution 1": [], "A - Beaten": []})
        slot, why, _ = pick(slots, plan, where)
        self.assertEqual((0, "playable"), (slot, why))

    def test_a_level_whose_every_location_is_gated_is_held_back(self):
        slots, plan, where = world(
            ["A"], {"A - Solution 1": ["Swapping"], "A - Beaten": ["Swapping"]})
        slot, why, _ = pick(slots, plan, where)
        self.assertIsNone(slot, why)

    def test_partial_play_counts(self):
        """Holding one ability is enough to visit, even short of the union.

        A player walks in, tidies the group they can reach, and comes back;
        demanding the whole union first stalls the run.
        """
        slots, plan, where = world(
            ["A"], {"A - Part": [], "A - Beaten": ["Swapping"]})
        slot, why, _ = pick(slots, plan, where)
        self.assertEqual((0, "playable"), (slot, why))


class TestItDoesNotSpin(unittest.TestCase):

    def test_attempts_rotate_before_the_planned_order(self):
        """The plan is a tiebreak, never an override.

        Sorting by planned rank first locks the run onto one level and
        retries it every round.
        """
        slots, plan, where = world(
            ["A", "B"],
            {"A - S": [], "A - Beaten": [], "B - S": [], "B - Beaten": []},
            order=["A", "B"])
        # A has been tried once, B not at all - B must go next despite the
        # plan naming A first.
        slot, _, _ = pick(slots, plan, where, attempts={0: 1, 1: 0})
        self.assertEqual(1, slot)

    def test_a_slot_proved_empty_is_not_offered_again(self):
        """The barren guard, both halves.

        slot_has_work reads what a PLAYER could earn; the harness is weaker
        and cannot perform interactions. Where they disagree the slot looks
        permanently worth visiting, so the run revisits it forever.
        """
        slots, plan, where = world(["A"], {"A - S": [], "A - Beaten": []})
        slot, _, _ = pick(slots, plan, where, barren={0: frozenset()})
        self.assertIsNone(slot)

    def test_parking_lifts_when_an_ability_arrives(self):
        """Parked on what was held AT THE TIME, so new items un-park it."""
        slots, plan, where = world(["A"], {"A - S": [], "A - Beaten": []})
        slot, why, _ = pick(slots, plan, where,
                            barren={0: frozenset()}, held={"Drawer"})
        self.assertEqual((0, "playable"), (slot, why))


class TestItRecovers(unittest.TestCase):

    def test_a_stranded_item_buys_a_skip_even_with_every_slot_open(self):
        """Stuck is "not every puzzle beaten", not "slots still closed".

        With every slot open a "slots still closed" trigger never fires, and
        an item on a location the harness cannot force stays stranded.
        """
        slots, plan, where = world(
            ["A", "B"],
            {"A - S": [], "A - Beaten": [], "A - Stranded": [],
             "B - S": ["Containers"], "B - Beaten": ["Containers"]})
        slot, why, buy = pick(slots, plan, where,
                              beaten={0}, collected={"A - S", "A - Beaten"},
                              barren={0: frozenset()})
        self.assertEqual((0, True), (slot, buy), why)
        self.assertIn("skip", why)

    def test_the_skip_path_is_not_swallowed_by_the_revisit_shortcut(self):
        """buy_skip must be reported, or the caller short-circuits the visit.

        The revisit branch returns early for any beaten slot; without the
        flag the Skip is announced, solve_level never runs, and nothing is
        spent.
        """
        slots, plan, where = world(
            ["A", "B"],
            {"A - S": [], "A - Beaten": [], "A - Stranded": [],
             "B - S": ["Containers"], "B - Beaten": ["Containers"]})
        _, _, buy = pick(slots, plan, where,
                         beaten={0}, collected={"A - S", "A - Beaten"},
                              barren={0: frozenset()})
        self.assertTrue(buy)

    def test_a_skip_is_not_spent_twice_on_the_same_slot(self):
        slots, plan, where = world(
            ["A", "B"],
            {"A - S": [], "A - Beaten": [], "A - Stranded": [],
             "B - S": ["Containers"], "B - Beaten": ["Containers"]})
        slot, why, _ = pick(slots, plan, where, beaten={0}, skipped={0},
                            collected={"A - S", "A - Beaten"},
                              barren={0: frozenset()})
        self.assertIsNone(slot, why)

    def test_everything_beaten_but_no_credits_goes_back(self):
        slots, plan, where = world(["A"], {"A - S": [], "A - Beaten": []})
        slot, why, _ = pick(slots, plan, where, beaten={0},
                            collected={"A - S", "A - Beaten"},
                              barren={0: frozenset()}, credits=False)
        self.assertEqual(0, slot)
        self.assertIn("revisit", why)

    def test_a_finished_run_stops(self):
        slots, plan, where = world(["A"], {"A - S": [], "A - Beaten": []})
        slot, why, _ = pick(slots, plan, where, beaten={0},
                            collected={"A - S", "A - Beaten"},
                              barren={0: frozenset()}, credits=True)
        self.assertIsNone(slot)
        self.assertEqual("nothing left to try", why)


class TestTheAbilityTable(unittest.TestCase):

    def test_dlc_abilities_are_known(self):
        """dlcAbilities is keyed by DLC first, then by ability.

        Reading it flat walks the DLC keys as if they were abilities, so
        Distributing never enters the table and every DLC-gated level is held
        back forever.
        """
        e2e._load_ability_tables()
        self.assertIn("Distributing", e2e._ABILITY_NAMES)
        self.assertIn("Swapping", e2e._ABILITY_NAMES)

    def test_held_reads_the_item_log(self):
        held = e2e.abilities_held(
            "[Info] received item: Distributing\n"
            "[Info] received item: Hint Page\n")
        self.assertEqual({"Distributing"}, held)

    def test_beaten_tokens_count_as_collected(self):
        """A Beaten token is logged as `beaten: X`, never `check: X`.

        Reading only `check:` left every Beaten location permanently
        uncollected, so its slot always looked like it had work.
        """
        done = e2e.collected_locations(
            "[Info] check: A - Part\n[Info] beaten: A - Beaten\n")
        self.assertEqual({"A - Part", "A - Beaten"}, done)


class TestAStubbornLevelDoesNotStarveTheRun(unittest.TestCase):
    """The Skip trigger is lack of progress, not "no candidates left".

    A level can have work the seed's table says is earnable and the harness
    can never collect, because it only forces controller flags. That level
    stays a candidate every round, so a
    Skip path gated on "no candidates left" never fires.
    """

    def stubborn(self):
        # A is beaten and skippable; B looks earnable forever.
        return world(["A", "B"],
                     {"A - S": [], "A - Beaten": [], "A - Stranded": [],
                      "B - S": [], "B - Beaten": []})

    def test_while_the_run_moves_the_skip_path_stays_out_of_the_way(self):
        slots, plan, where = self.stubborn()
        slot, why, buy = pick(slots, plan, where, beaten={0},
                              collected={"A - S", "A - Beaten"},
                              barren={0: frozenset()}, idle=0)
        self.assertEqual((1, False), (slot, buy), why)

    def test_once_nothing_finishes_a_skip_is_bought(self):
        slots, plan, where = self.stubborn()
        slot, why, buy = pick(slots, plan, where, beaten={0},
                              collected={"A - S", "A - Beaten"},
                              barren={0: frozenset()},
                              idle=e2e.STUCK_AFTER)
        self.assertEqual((0, True), (slot, buy), why)

    def test_a_stall_with_no_skip_left_still_offers_the_level(self):
        """Out of Skips is not a reason to stop trying."""
        slots, plan, where = self.stubborn()
        slot, why, buy = pick(slots, plan, where, beaten={0}, skipped={0},
                              collected={"A - S", "A - Beaten"},
                              barren={0: frozenset()},
                              idle=e2e.STUCK_AFTER)
        self.assertEqual((1, False), (slot, buy), why)


class TestTheSchedulerIsActuallyWiredIn(unittest.TestCase):
    """A tested function nobody calls is worth nothing.

    choose_slot is pure and covered, but play() has to PASS it the run's
    state or the coverage is theatre: an inline copy that drifts, a
    parameter left at its default or a helper the self-test cannot see all
    break it silently.

    Reading the source is crude. It is also the only way to check a call
    that needs a game, a server and a seed to execute.
    """

    def source(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            return fh.read()

    def test_play_calls_choose_slot(self):
        self.assertIn("current, why, buy_skip = choose_slot(", self.source())

    def test_play_parks_a_slot_that_achieved_nothing(self):
        """The simulation models parking; only this checks play() does it.

        TestAWholeRun shows what the guard is worth - a few attempts against
        one a round when Skips run out - but it does that with its own
        `park` flag, not by running the harness. If play() stops parking,
        every one of those tests still passes and the real run grinds.
        """
        text = self.source()
        # THE CONDITION, not just the assignment. Disabling the guard
        # leaves `barren[current] = ...` sitting there unreachable, so an
        # assertion on the assignment alone passes while parking is dead.
        self.assertIn("if not done and len(collected_locations(transcript))",
                      text,
                      "play() no longer parks a slot that achieved nothing")
        self.assertIn("barren[current] = frozenset(held)", text)

    def test_play_parks_only_after_two_consecutive_misses(self):
        """The threshold and the reset, both of which live in play().

        TestTransientFailuresDoNotEndTheRun proves what the threshold is
        worth, but it does so with the simulation's own park_after. If
        play() drops to one miss, a cat-trapped level gets abandoned and
        every one of those tests still passes.
        """
        text = self.source()
        self.assertIn("if fruitless[current] >= 2:", text,
                      "play() parks on the first miss again")
        self.assertIn("fruitless[current] = 0", text,
                      "nothing resets the miss counter, so two misses a "
                      "whole run apart will park a working level")

    def test_play_records_a_refused_skip(self):
        """The supply flag has to be SET somewhere, not just read.

        choose_slot honours skips_out, and the tests above prove that. None
        of them can prove play() ever sets it - and if it does not, the
        recovery believes the supply is endless and loops on a Skip it
        cannot buy.
        """
        text = self.source()
        self.assertIn("skips_out = True", text,
                      "nothing records the mod refusing a Skip")
        self.assertIn('"received item: Skip" in', text,
                      "nothing refills the supply when a Skip arrives")

    def test_play_passes_every_piece_of_state(self):
        text = self.source()
        call = text.split("current, why, buy_skip = choose_slot(", 1)[1]
        # To the blank line after the call, NOT to the first ")" - the
        # arguments contain set(beaten), so splitting on a paren truncates
        # the call and the assertions below pass or fail at random.
        call = call.split(os.linesep * 2, 1)[0].split("\n\n", 1)[0]
        # NAME=NAME, not just "name=". Checking only for the keyword lets
        # `idle=0` through, which passes the argument and disables the
        # feature - the exact shape of the bug this guards. `beaten` is the
        # one exception: play() holds it as a dict and passes set(beaten).
        for name in ("open_slots", "attempts", "barren", "held",
                     "collected", "skipped", "credits", "idle", "skips_out"):
            self.assertIn(f"{name}={name}", call,
                          f"play() no longer passes {name} through - the "
                          f"scheduler is being driven with stale or "
                          f"default state")
        self.assertIn("beaten=set(beaten)", call)


class TestTheArrowCheckPicksASolvableSlot(unittest.TestCase):
    """The arrow session must start on a slot it can finish.

    The arrow session holds nothing and must finish a puzzle before it can
    press Next, so a gated level in slot 0 (e.g. DLC2 Pizza, behind
    Distributing) breaks the check.
    """

    def test_it_skips_a_gated_first_slot(self):
        slots, plan, where = world(
            ["Gated", "Open"],
            {"Gated - S": ["Distributing"], "Gated - Beaten": ["Distributing"],
             "Open - S": [], "Open - Beaten": []})
        self.assertEqual(1, e2e.arrow_slot(slots, plan, where))

    def test_it_uses_the_first_slot_when_that_one_is_fine(self):
        slots, plan, where = world(
            ["Open", "Other"],
            {"Open - S": [], "Open - Beaten": [],
             "Other - S": [], "Other - Beaten": []})
        self.assertEqual(0, e2e.arrow_slot(slots, plan, where))

    def test_it_never_starts_on_a_level_forcing_cannot_finish(self):
        """Desktop Computer in slot 0 is skipped: one part needs nothing, so
        it has work, but forcing never completes it and the arrow check must
        complete its level before it can press the arrow."""
        slots, plan, where = world(
            ["Desktop Computer", "TupperwareTower", "Open"],
            {"Desktop Computer - Computer Desktop": [],
             "Desktop Computer - Beaten": ["Gadgets"],
             "TupperwareTower - Solution 1": [], "TupperwareTower - Beaten": [],
             "Open - S": [], "Open - Beaten": []})
        self.assertEqual(2, e2e.arrow_slot(slots, plan, where))

    def test_the_arrow_session_can_be_run_on_its_own(self):
        """--only-arrow runs steps 1-5 - the real install, seed and arrow
        session - and stops with the arrow's two verdicts, so each part of
        the gate can be tested by itself."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn('parser.add_argument("--only-arrow"', text)
        block = text[text.index("got, expected, arrow_text = check_arrow(log, plan)"):]
        block = block[:block.index('say(5, "launching a clean game and playing the run")')]
        self.assertIn("if ONLY_ARROW:", block)
        self.assertIn("return 0 if all(ok for _, ok in arrow_results) else 1", block)

    def test_it_counts_the_seeds_starting_abilities(self):
        """Precollected abilities arrive on connect in the arrow session too."""
        slots, plan, where = world(
            ["Stack", "Open"],
            {"Stack - S": ["Stacking"], "Stack - Beaten": ["Stacking"],
             "Open - S": [], "Open - Beaten": []})
        plan["starting_abilities"] = ["Stacking"]
        self.assertEqual(0, e2e.arrow_slot(slots, plan, where))

    def test_it_only_starts_on_a_slot_the_packs_have_opened(self):
        """A player cannot open a locked slot, and what the arrow does from
        one has never been measured."""
        slots, plan, where = world(
            ["Gated", "Open"],
            {"Gated - S": ["Drawer"], "Gated - Beaten": ["Drawer"],
             "Open - S": [], "Open - Beaten": []})
        plan["boundaries"] = [1, 2]
        self.assertEqual(0, e2e.arrow_slot(slots, plan, where),
                         "only slot 0 is open: fall back to it, not to slot 1")

    def test_the_plan_carries_the_starting_abilities(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("'starting_abilities': list(d.get('starting_abilities', []))",
                      text)

    def test_it_skips_a_level_whose_token_needs_an_ability(self):
        """A free part is work, but the level only completes with Drawer."""
        slots, plan, where = world(
            ["Gated", "Open"],
            {"Gated - P": [], "Gated - Beaten": ["Drawer"],
             "Open - S": [], "Open - Beaten": []})
        self.assertEqual(1, e2e.arrow_slot(slots, plan, where))

    def test_a_generator_can_be_the_arrow_slot(self):
        """Every run level ends the same way (Core AfterPuzzleRoute, the
        mod's DailyDecision) and a forced finish does not relaunch (Core
        LaunchRequest), so a generator is as good an arrow slot as any."""
        slots, plan, where = world(
            ["Stamps (Randomized)", "Open"],
            {"Stamps (Randomized) - S": [], "Stamps (Randomized) - Beaten": [],
             "Open - S": [], "Open - Beaten": []})
        plan["seeds"] = [495132956, -1]
        self.assertEqual(0, e2e.arrow_slot(slots, plan, where))

    def test_a_seed_with_no_arrow_slot_has_no_candidates(self):
        """judge_seed walks past such a seed when the arrow check runs."""
        slots, plan, where = world(
            ["Desktop Computer", "TupperwareTower"],
            {"Desktop Computer - S": [], "Desktop Computer - Beaten": [],
             "TupperwareTower - Solution 1": [], "TupperwareTower - Beaten": []})
        plan["seeds"] = [-1, -1]
        self.assertEqual([], e2e.arrow_candidates(slots, plan, where))
        self.assertEqual(0, e2e.arrow_slot(slots, plan, where))

    def test_the_judge_refuses_a_seed_without_an_arrow_slot(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        body = text[text.index("def judge_seed("):]
        body = body[:body.index("\ndef ")]
        self.assertIn("if arrow and not arrow_candidates(", body)

    def test_the_plan_carries_each_slots_seed(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("'seeds': [s.get('seed', -1) for s in d['slots']]", text)

    def test_it_falls_back_rather_than_skipping_the_check(self):
        """Nothing solvable: run it on slot 0 and let it fail honestly."""
        slots, plan, where = world(
            ["A", "B"],
            {"A - S": ["Drawer"], "A - Beaten": ["Drawer"],
             "B - S": ["Drawer"], "B - Beaten": ["Drawer"]})
        self.assertEqual(0, e2e.arrow_slot(slots, plan, where))


class TestAProgressLineSaysHowFarAlong(unittest.TestCase):
    """Every counter on a progress line carries its total.

    Visits against the seed's paper plan, puzzles, steps by name, checks:
    the seed is fixed, so each total is known, and one line says how far
    along the run is.
    """

    def said(self, phase, msg):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            e2e.say(phase, msg)
        return out.getvalue().strip()

    def tearDown(self):
        e2e.set_progress(None)

    def test_a_setup_step_says_setup_and_names_itself(self):
        """The line says whether it is setting up or actually testing."""
        self.assertEqual("[setup 2/4 assets] installing",
                         self.said(2, "installing"))

    def test_the_arrow_session_is_the_gate(self):
        self.assertEqual("[gate 1/3 arrow] launching",
                         self.said(5, "launching"))

    def test_during_play_the_line_carries_visit_and_puzzle_totals(self):
        beaten = {0: "A", 3: "B"}
        visit = [4]
        e2e.set_progress(lambda: (len(beaten), 15, visit[0], 17))
        self.assertEqual(
            "[gate visit 4/17 | 2/15 beaten] waiting for the check (9s left)",
            self.said(6, "waiting for the check (9s left)"))
        beaten[5] = "C"                      # the counts follow the run
        visit[0] = 5
        self.assertTrue(self.said(6, "x").startswith("[gate visit 5/17 | 3/15 beaten]"))

    def test_before_the_first_visit_it_says_so(self):
        e2e.set_progress(lambda: (0, 15, 0, 17))
        self.assertTrue(self.said(6, "x").startswith("[gate visit -/17 | 0/15 beaten]"))

    def test_other_phases_ignore_the_play_count(self):
        e2e.set_progress(lambda: (4, 15, 4, 17))
        self.assertEqual("[gate 3/3 save] checking", self.said(7, "checking"))

    def test_the_round_line_names_the_level_first(self):
        self.assertEqual("TupperwareTower beaten (slot 3, 5 of 15 open)",
                         e2e.round_line(3, "TupperwareTower", "beaten", 5, 15))

    def test_the_checks_are_numbered(self):
        self.assertEqual(["[check 1/2] PASS  a", "[check 2/2] FAIL  b"],
                         e2e.check_lines([("a", True), ("b", False)]))

    def test_play_publishes_its_counts(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("set_progress(lambda: (len(beaten), len(slots), "
                      "visit[0], len(planned)))", text)


class TestTheRunStopsWhenTheCreditsOpen(unittest.TestCase):
    """The paper plan ends where the credits open; so must the run.

    `credits: unlocked` lands a few log lines after the last token, so the
    round loop must read the log before deciding to stop, or it starts a
    pointless revisit."""

    def loop_top(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        top = text[text.index("    for step in range(1, MAX_ROUNDS + 1):"):]
        return top[:top.index("            break")]

    def test_the_log_is_read_before_the_stop_is_decided(self):
        top = self.loop_top()
        self.assertIn("transcript += log.new()", top)
        self.assertIn('if "credits: unlocked" in transcript:', top)

    def test_all_beaten_waits_for_the_credits(self):
        self.assertIn('log.wait(["credits: unlocked"]', self.loop_top())


class TestALevelThatCompletesFirstLeavesAPartBehind(unittest.TestCase):
    """KNOWN_EARLY_COMPLETE: a part whose check never fires because forcing
    another group completes the level first.

    Workbench's ToolsController and DraggablesForTargets share the same
    objects, so forcing the first completes the level. That part is now
    notALocation and the list is empty, so these tests patch the entry back
    in to keep the mechanism tested for the next part like it."""

    PART = "Workbench - Draggables For Targets"

    def setUp(self):
        self.real = e2e.KNOWN_EARLY_COMPLETE
        e2e.KNOWN_EARLY_COMPLETE = frozenset({self.PART})

    def tearDown(self):
        e2e.KNOWN_EARLY_COMPLETE = self.real

    def test_every_entry_is_still_a_location(self):
        """A stale entry reads as a known gap for a check that is gone."""
        stale = sorted(self.real - part_locations())
        self.assertFalse(stale, f"not locations any more: {stale}")

    def test_forcing_never_collects_it(self):
        reqs = {"Workbench - Tools": [], "Workbench - Draggables For Targets": [],
                "Workbench - Solution 1": [], "Workbench - Beaten": []}
        slots, plan, where = world(["Workbench"], reqs)
        self.assertIn("Workbench - Draggables For Targets",
                      e2e.harness_cannot_force(plan, where))

    def test_only_a_skip_can_finish_it(self):
        where = {0: ["Workbench - Tools", "Workbench - Draggables For Targets"]}
        self.assertTrue(e2e.only_a_skip_can_finish(
            0, where, {"Workbench - Tools"}))

    def test_the_plan_does_not_count_it_collected_by_forcing(self):
        reqs = {"Workbench - Tools": [], "Workbench - Draggables For Targets": [],
                "Workbench - Solution 1": [], "Workbench - Beaten": []}
        slots, plan, where = world(["Workbench"], reqs)
        final = {}
        _b, _a, _s, visits = e2e.paper_run(
            slots, plan, where, {}, production=True, rounds=1, final=final,
            unreachable=e2e.harness_cannot_force(plan, where))
        self.assertEqual(3, visits[0]["got"])
        self.assertNotIn("Workbench - Draggables For Targets", final["collected"])


class TestTheTableAuditReadsTheModsCurrentWording(unittest.TestCase):
    """The mod writes `(at N controller(s) so far)` after the level's name;
    table_audit must still recognise a level on KNOWN_TABLE_GAPS."""

    PHASED = ("[Warning:A Little To The Left Archipelago] UNEARNABLE LOCATIONS on "
              "TupperwareNesting (at 6 controller(s) so far): the table expects "
              "Food, Layout (Grid), which this level has not registered - if the "
              "level is phased they should appear as you play")
    NEW = ("[Warning:A Little To The Left Archipelago] UNEARNABLE LOCATIONS on "
           "Workbench (at 2 controller(s) so far): the table expects Nothing Real")

    def test_a_known_phased_level_is_data(self):
        self.assertEqual([], e2e.table_audit(self.PHASED))

    def test_any_other_level_is_still_a_gap(self):
        self.assertEqual(1, len(e2e.table_audit(self.NEW)))


class TestAPhaseThatAppearsIsNotAWastedPass(unittest.TestCase):
    """TupperwareNesting registers one controller per phase (2, 3, 4, 5, 6
    ... 8), so every pass reveals the next one; a pass that does so is
    progress and does not spend the pass budget."""

    FIVE = ("[Info   :ALTTL Dev Tools] controllers: 5 registered on "
            "TupperwareNesting levelInstance=-125134 solvedNow=1\n"
            "[Info   :ALTTL Dev Tools]   [0] Lids type=TupperwareLids solved=True\n"
            "[Info   :ALTTL Dev Tools]   [1] Stack 1 type=StackablesZ solved=True\n"
            "[Info   :ALTTL Dev Tools]   [2] Stack 2 type=StackablesZ solved=True\n"
            "[Info   :ALTTL Dev Tools]   [3] Tray type=Draggables solved=True\n"
            "[Info   :ALTTL Dev Tools]   [4] Stack 3 type=StackablesZ solved=False\n")
    SIX = FIVE.replace("5 registered", "6 registered").replace(
        "Stack 3 type=StackablesZ solved=False", "Stack 3 type=StackablesZ solved=True") + (
            "[Info   :ALTTL Dev Tools]   [5] Draggables (Large Square) "
            "type=Draggables solved=False\n")

    def test_a_new_controller_is_progress(self):
        self.assertTrue(e2e.pass_progress(self.FIVE, self.SIX))

    def test_a_new_controller_alone_is_progress(self):
        """Registered grows, solved does not: the next phase appeared."""
        grown = self.FIVE.replace("5 registered", "6 registered") + (
            "[Info   :ALTTL Dev Tools]   [5] Draggables (Large Square) "
            "type=Draggables solved=False\n")
        self.assertEqual((6, 4), e2e.listing_counts(grown))
        self.assertTrue(e2e.pass_progress(self.FIVE, grown))

    def test_one_more_solved_is_progress(self):
        more = self.FIVE.replace("Stack 3 type=StackablesZ solved=False",
                                 "Stack 3 type=StackablesZ solved=True")
        self.assertTrue(e2e.pass_progress(self.FIVE, more))

    def test_the_same_listing_is_not(self):
        self.assertFalse(e2e.pass_progress(self.FIVE, self.FIVE))

    def test_solve_level_gives_such_a_pass_back(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("if attempt and pass_progress(last_listing, out)", text)


class TestAPhaseIsLeftToArrive(unittest.TestCase):
    """Forcing TupperwareNesting's next controller the moment it registers
    makes the game throw a duplicate key from its phase callback; waiting
    for the phase first does not. So a listing with a new controller holds
    the solve back."""

    FIVE = TestAPhaseThatAppearsIsNotAWastedPass.FIVE
    SIX = TestAPhaseThatAppearsIsNotAWastedPass.SIX

    def test_a_new_controller_is_a_phase_arriving(self):
        self.assertTrue(e2e.phase_arrived(self.FIVE, self.SIX))

    def test_one_more_solved_is_not(self):
        more = self.FIVE.replace("Stack 3 type=StackablesZ solved=False",
                                 "Stack 3 type=StackablesZ solved=True")
        self.assertFalse(e2e.phase_arrived(self.FIVE, more))

    def test_the_same_listing_is_not(self):
        self.assertFalse(e2e.phase_arrived(self.FIVE, self.FIVE))

    def test_the_wait_is_real(self):
        self.assertGreaterEqual(e2e.PHASE_SETTLE, 3.0)

    def test_solve_level_waits_for_it(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("if attempt and phase_arrived(last_listing, out):", text)
        self.assertIn("time.sleep(PHASE_SETTLE)", text)


class TestWithLocksOffEveryAbilityCounts(unittest.TestCase):
    """--quick seeds turn ability locks off, and the mod then files every
    check whatever is held (SlotProgress.IsReachable). The paper plan treats
    every ability as held; play() must choose the same way, or the first
    visit it waits for an ability the paper did not is a false stop."""

    RECEIVED = "[Info   :A Little To The Left Archipelago] received item: Stacking\n"

    def test_locks_off_holds_everything(self):
        e2e._load_ability_tables()
        self.assertEqual(set(e2e._ABILITY_NAMES),
                         e2e.run_holds(self.RECEIVED, {"ability_locks": False}))

    def test_locks_on_holds_what_arrived(self):
        self.assertEqual({"Stacking"},
                         e2e.run_holds(self.RECEIVED, {"ability_locks": True}))

    def test_play_uses_it(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("held = run_holds(transcript, plan)", text)
        self.assertNotIn("held = abilities_held(transcript)", text)


class TestTheRunFollowsItsPaperPlan(unittest.TestCase):
    """A visit that is not the planned one stops the run, loudly."""

    PLAN = [{"level": "Stamps"}, {"level": "Batteries"}]

    def test_the_planned_visit_is_fine(self):
        self.assertIsNone(e2e.off_plan(1, "Stamps", self.PLAN))

    def test_a_different_level_is_named(self):
        why = e2e.off_plan(2, "Pencils", self.PLAN)
        self.assertIn("Batteries", why)
        self.assertIn("Pencils", why)

    def test_a_visit_past_the_plan_is_named(self):
        self.assertIn("past the plan", e2e.off_plan(3, "Stamps", self.PLAN))

    def test_play_stops_on_it(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("astray = off_plan(visit[0], level_id, planned)", text)
        stop = text[text.index("            if planned and astray:"):]
        stop = stop[:stop.index("break") + len("break")]
        self.assertIn("OFF_PLAN_MARK", stop)
        self.assertIn('("the run followed its paper plan",', text)


class TestTheGateOnlyPlaysASeedItCanClear(unittest.TestCase):
    """The seed number is fixed; what it generates is not, since ids and
    levels may change. So the gate checks a seed clears before playing it."""

    def test_it_takes_the_first_seed_that_clears(self):
        seen = []
        verdicts = {10: (False, ["seed 10: 13/15"]), 11: (False, ["seed 11: 14/15"]),
                    12: (True, ["seed 12: 15/15"])}
        number = e2e.first_clearable(range(10, 20), verdicts.get, seen.append)
        self.assertEqual(12, number)
        self.assertEqual(["seed 10: 13/15", "seed 11: 14/15", "seed 12: 15/15"], seen)

    def test_none_clearing_is_none(self):
        self.assertIsNone(e2e.first_clearable(
            range(3), lambda n: (False, [f"seed {n}"]), lambda line: None))

    def pencils_seed(self, starting):
        """A seed with Symmetry on Pencils Solution 2."""
        reqs = {"Pencils (Randomized) - Solution 1": [],
                "Pencils (Randomized) - Solution 2": [],
                "Pencils (Randomized) - Beaten": [],
                "Shells - S": ["Symmetry"], "Shells - Beaten": ["Symmetry"]}
        slots, plan, where = world(["Pencils (Randomized)", "Shells"], reqs)
        placed = {"Pencils (Randomized) - Solution 2": "Symmetry"}
        final = {}
        e2e.paper_run(slots, plan, where, placed, starting=starting,
                      production=True, final=final,
                      unreachable=e2e.harness_cannot_force(plan, where))
        return e2e.why_unclearable(plan, where, placed, final)

    def test_it_says_why_a_seed_cannot_be_cleared(self):
        """Without a Skip, Pencils Solution 2 cannot be released."""
        why = self.pencils_seed([])
        self.assertEqual(1, len(why), why)
        self.assertIn("Shells needs Symmetry", why[0])
        self.assertIn("Pencils (Randomized) - Solution 2", why[0])
        self.assertIn("only a Skip releases", why[0])

    def test_a_skip_clears_that_seed_now(self):
        """With a Skip held it clears: the mod releases Pencils itself,
        where the game's own skip does nothing."""
        self.assertEqual([], self.pencils_seed(["Skip"]))


class TestTheHarnessForcesOnlyWhatTheLogicHasReached(unittest.TestCase):
    """solve_level refuses a group the seed's logic has not reached yet,
    as well as one the mod greys.

    Paper Plane Supplies' Chalk DraggablesOrdered (Drawer + Jigsaw +
    Ordering) is not greyed without Ordering: its objects have no renderer
    of their own and are shared with the open drawer (dimmed=0). Forcing it
    anyway beats the level ahead of the paper plan, which follows the table.
    An understated group (greyed although the table says free) still stops
    the gate; an overstated one does not run ahead of the plan.
    """

    PLAN = {"requirements": {
        "Paper Plane Supplies (Drawer Chores) - Chalk":
            ["Drawer", "Jigsaw", "Ordering"],
        "Paper Plane Supplies (Drawer Chores) - Chalk Blue":
            ["Drawer", "Jigsaw"],
        "Fruit Stickers - Solution: Match Stickers": ["Sticking", "Tidying"],
        "Spoons - Solution: Size (Elastic)": ["Ordering"],
        "Spoons - Solution: Stacked": ["Stacking"]}}

    def test_a_group_whose_ability_is_missing_is_refused(self):
        refused = e2e.table_gated("NeatStreak_Paper Plane Supplies",
                                  self.PLAN, {"Drawer", "Jigsaw"})
        self.assertIn("Chalk DraggablesOrdered", refused)
        self.assertNotIn("ChalkBlue Jigsaw", refused)

    def test_nothing_is_refused_once_it_is_held(self):
        self.assertEqual(set(), e2e.table_gated(
            "NeatStreak_Paper Plane Supplies", self.PLAN,
            {"Drawer", "Jigsaw", "Ordering"}))

    def test_a_single_group_level_goes_by_its_solution(self):
        refused = e2e.table_gated("Fruit Stickers", self.PLAN, {"Tidying"})
        self.assertEqual({"Match Stickers", "Remove Stickers"}, refused)

    def test_a_solution_only_group_goes_by_the_solution(self):
        """Mirror's little things are part of its Solution, no check of their
        own: held back until the Solution is reachable,
        while the Still Life needs only Stacking."""
        plan = {"requirements": {
            "Mirror - Solution": ["Containers", "Gadgets", "Stacking"],
            "Mirror - Still Life": ["Stacking"]}}
        self.assertEqual({"LemonWedgePositionController", "ContainablesController",
                          "CandleStateController"},
                         e2e.table_gated("Mirror", plan, {"Stacking"}))
        self.assertEqual(set(), e2e.table_gated(
            "Mirror", plan, {"Containers", "Gadgets", "Stacking"}))

    def test_a_group_that_is_an_ending_goes_by_that_ending(self):
        """Spoons' groups have no part checks (fixed endings):
        each is judged by its ending, which asks only for its own ability."""
        self.assertEqual({"Size (Elastic)"},
                         e2e.table_gated("Spoons", self.PLAN, {"Stacking"}))

    def test_a_shared_piece_ending_goes_by_any_of_its_options(self):
        """Spoons' Size is met by Stacking too in a seed that says so
        (orAbilities, levels.json freedBy): every spoon is in both groups."""
        plan = dict(self.PLAN, or_abilities={
            "Spoons - Solution: Size (Elastic)": [["Stacking"]]})
        self.assertEqual(set(), e2e.table_gated("Spoons", plan, {"Stacking"}))
        self.assertTrue(e2e.need_met(plan, "Spoons - Solution: Size (Elastic)",
                                     {"Stacking"}))
        self.assertEqual({"Size (Elastic)", "Stacked"},
                         e2e.table_gated("Spoons", plan, set()))

    def test_play_passes_it_to_solve_level(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("refuse = table_gated(slots[current][1], plan, held)\n"
                      "            done, chunk = solve_level(\n"
                      "                log, refuse=refuse,",
                      text)


class TestThePlanAgreesWithEveryMeasuredLevel(unittest.TestCase):
    """The harness's per-level lists against fixtures/forceability.jsonl.

    Every level is probed alone (tools/probe-forceable.py --all) and the
    results are a fixture. A list that disagrees with a measurement fails
    here, in milliseconds, instead of stopping a gate.
    """

    FIXTURE = os.path.join(e2e.REPO, "fixtures", "forceability.jsonl")

    def rows(self):
        if not os.path.isfile(self.FIXTURE):
            self.skipTest("no fixtures/forceability.jsonl - run "
                          "tools/probe-forceable.py --all")
        with open(self.FIXTURE, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def test_every_level_forcing_cannot_finish_is_known(self):
        for row in self.rows():
            if row["all"] is None:
                self.assertTrue(row["levelId"] in e2e.UNFORCEABLE
                                or row["levelId"] in e2e.KNOWN_NOTHING_TO_FORCE,
                                f"{row['levelId']}: forcing never completes it")
            else:
                self.assertNotIn(row["levelId"], e2e.KNOWN_NOTHING_TO_FORCE)

    def test_no_measured_completion_outlasts_the_wait(self):
        """A multi-pass figure counts every pass, so it is not a delay."""
        for row in self.rows():
            if row["all"] is not None and (row.get("passes") or 1) <= 2:
                self.assertLessEqual(row["all"],
                                     e2e.completion_wait(row["levelId"]),
                                     f"{row['levelId']} took {row['all']}s")

    def test_every_early_finish_is_known(self):
        for row in self.rows():
            early = {g for g, s in row["groups"].items() if s is not None}
            known = set(e2e.KNOWN_COMPLETES_ON.get(row["levelId"], ()))
            self.assertEqual(early, known, row["levelId"])

    def test_every_level_short_at_load_is_a_known_gap(self):
        for row in self.rows():
            if row["atLoad"] < row["table"]:
                self.assertIn(row["levelId"], e2e.KNOWN_TABLE_GAPS,
                              f"{row['levelId']}: {row['atLoad']} controller(s)"
                              f" at load, the table lists {row['table']}")


class TestALevelThatFinishesOnOneGroup(unittest.TestCase):
    """DLC2 Cupcakes completes on its Colors group alone.

    Forcing Colors raises LevelComplete (solutionId Draggables-Colors_0);
    the mod withholds Solution 1 (it needs Swapping) and banks the Beaten
    token, so the paper plan must count it beaten too. Hand play agrees.
    """

    REQS = {"DLC2 Cupcakes - Colors": [],
            "DLC2 Cupcakes - Candles": ["Swapping"],
            "DLC2 Cupcakes - Solution 1": ["Swapping"],
            "DLC2 Cupcakes - Beaten": ["Swapping"],
            "Spice Jars - Solution 1": [], "Spice Jars - Beaten": []}

    def test_forcing_colors_beats_it_and_the_solution_waits(self):
        slots, plan, where = world(["DLC2 Cupcakes", "Spice Jars"], self.REQS)
        final = {}
        _beaten, _att, _spent, visits = e2e.paper_run(
            slots, plan, where, {}, production=True, final=final,
            unreachable=e2e.harness_cannot_force(plan, where))
        self.assertEqual(("DLC2 Cupcakes", True),
                         (visits[0]["level"], visits[0]["beaten"]))
        self.assertIn("DLC2 Cupcakes - Beaten", final["collected"])
        self.assertNotIn("DLC2 Cupcakes - Solution 1", final["collected"])

    def test_the_groups_after_the_first_finisher_are_stranded(self):
        """Spoons finishes on either group. Forcing goes in controller order,
        so the first ends the level and the second is never solved: no
        revisit files it, and only a Skip releases it."""
        reqs = {"Spoons - Stacked": [], "Spoons - Size (Elastic)": [],
                "Spoons - Solution 1": [], "Spoons - Beaten": [],
                "Pasta - Solution 1": [], "Pasta - Beaten": []}
        slots, plan, where = world(["Spoons", "Pasta"], reqs)
        saved = (dict(e2e.KNOWN_COMPLETES_ON), dict(e2e.CONTROLLER_ORDER),
                 dict(e2e.FORCEABILITY))
        try:
            e2e.KNOWN_COMPLETES_ON["Spoons"] = frozenset(
                {"Stacked", "Size (Elastic)"})
            e2e.CONTROLLER_ORDER["Spoons"] = ["Stacked", "Size (Elastic)"]
            e2e.FORCEABILITY["Spoons"] = {
                "groups": {"Stacked": 1, "Size (Elastic)": 1}}
            final = {}
            e2e.paper_run(slots, plan, where, {}, production=True,
                          final=final, rounds=6,
                          unreachable=e2e.harness_cannot_force(plan, where))
        finally:
            e2e.KNOWN_COMPLETES_ON.clear()
            e2e.KNOWN_COMPLETES_ON.update(saved[0])
            e2e.CONTROLLER_ORDER.clear()
            e2e.CONTROLLER_ORDER.update(saved[1])
            e2e.FORCEABILITY.clear()
            e2e.FORCEABILITY.update(saved[2])
        self.assertIn("Spoons - Beaten", final["collected"])
        self.assertIn("Spoons - Stacked", final["collected"])
        self.assertNotIn("Spoons - Size (Elastic)", final["collected"])

    def test_a_stage_that_never_registers_is_not_forced(self):
        """DLC1 Boss completes on its two load-time controllers before
        Dining Room, Parking Lot and Landscape register. Forcing can never
        collect them; only a Skip can."""
        reqs = {"DLC1 Boss - Keys": ["Drawer"], "DLC1 Boss - Drawer": [],
                "DLC1 Boss - Dining Room": ["Drawer"],
                "DLC1 Boss - Solution 1": ["Drawer"],
                "DLC1 Boss - Beaten": ["Drawer"]}
        _slots, plan, where = world(["DLC1 Boss"], reqs)
        cannot = e2e.harness_cannot_force(plan, where)
        if "DLC1 Boss" not in e2e.FORCEABILITY:
            self.skipTest("no fixtures/forceability.jsonl")
        self.assertIn("DLC1 Boss - Dining Room", cannot)
        self.assertNotIn("DLC1 Boss - Keys", cannot)
        self.assertNotIn("DLC1 Boss - Drawer", cannot)

    def test_a_staged_level_forced_pass_by_pass_is_not_affected(self):
        """TupperwareNesting's phases register as each is solved (six
        passes in the recheck), so forcing reaches them all."""
        self.assertNotIn("TupperwareNesting",
                         {lid for lid, _g in e2e.never_registered_parts()})

    def test_the_arrow_check_never_starts_on_an_early_finisher(self):
        """Its session is modelled as collecting everything reachable, which
        a level that finishes on one group does not do."""
        reqs = {"Spoons - Stacked": [], "Spoons - Size (Elastic)": [],
                "Spoons - Solution 1": [], "Spoons - Beaten": [],
                "Pasta - Solution 1": [], "Pasta - Beaten": []}
        slots, plan, where = world(["Spoons", "Pasta"], reqs)
        saved = dict(e2e.KNOWN_COMPLETES_ON)
        try:
            e2e.KNOWN_COMPLETES_ON["Spoons"] = frozenset({"Stacked"})
            self.assertEqual(1, e2e.arrow_slot(slots, plan, where))
        finally:
            e2e.KNOWN_COMPLETES_ON.clear()
            e2e.KNOWN_COMPLETES_ON.update(saved)

    def test_dlc1_boss_is_a_known_table_gap(self):
        """Forcing completes it before its later stages register."""
        self.assertIn("DLC1 Boss", e2e.KNOWN_TABLE_GAPS)


class TestASlowCompletionIsWaitedFor(unittest.TestCase):
    """A solved level may take a while to say so.

    DLC2 Broken Vases raises LevelComplete 13 s after its Draggables are
    solved - its Pannables (Action Only) plays first. A shorter wait calls
    the level exhausted and the run leaves its plan.
    """

    def test_the_wait_covers_the_slowest_measured_completion(self):
        self.assertGreaterEqual(e2e.COMPLETION_WAIT, 13 + 5)

    def test_a_slow_level_gets_its_own_wait(self):
        """DLC2 Curtains completes 49 s after it is forced (forceability
        fixture), past the 30 s every other level fits in."""
        saved = dict(e2e.FORCEABILITY)
        try:
            e2e.FORCEABILITY["DLC2 Curtains"] = {"all": 49, "passes": 2}
            self.assertGreaterEqual(e2e.completion_wait("DLC2 Curtains"), 49 + 10)
            self.assertEqual(e2e.COMPLETION_WAIT, e2e.completion_wait("Pasta"))
        finally:
            e2e.FORCEABILITY.clear()
            e2e.FORCEABILITY.update(saved)

    def test_play_asks_for_the_levels_own_wait(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("wait=completion_wait(slots[current][1])", text)

    def test_solve_level_uses_it(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        body = text.split("def solve_level(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("COMPLETION_WAIT", body)


class TestTheSeedMustHandOverTheCredits(unittest.TestCase):
    """Beating every slot is not the goal: the Credits item must be held.

    A seed can leave the Credits item on an alternate solution forcing never
    makes (e.g. Books Stacked (Seeing Stars) - Solution 2): every slot is
    beaten and the credits never open.
    """

    PLACED = [("Books Stacked (Seeing Stars) - Solution 2", "Credits"),
              ("Credits", "Hint Page")]

    def test_credits_left_on_an_uncollected_location_is_named(self):
        self.assertEqual("Books Stacked (Seeing Stars) - Solution 2",
                         e2e.credits_left_behind(self.PLACED,
                                                 {"collected": set()}))

    def test_credits_collected_is_fine(self):
        self.assertIsNone(e2e.credits_left_behind(
            self.PLACED,
            {"collected": {"Books Stacked (Seeing Stars) - Solution 2"}}))

    def test_judge_seed_asks(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        body = text.split("def judge_seed(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("credits_left_behind(", body)


class TestAScenicLevelIsFinishedByASkip(unittest.TestCase):
    """A level whose every controller is scenery can only be skipped.

    DLC2 Corn registers one Pannables Controller and nothing else, and solve
    cannot force Pannables, so the live run spends a Skip on it at the first
    visit; the paper plan must do the same.
    """

    REQS = {"DLC2 Corn - Solution 1": [], "DLC2 Corn - Solution 2": [],
            "DLC2 Corn - Beaten": [],
            "Spice Jars - Solution 1": [], "Spice Jars - Beaten": []}

    def test_the_scenery_levels_are_derived_from_the_table(self):
        self.assertEqual({"DLC2 Corn", "Drink Glasses", "MerryMess_Presents"},
                         set(e2e.SCENERY_ONLY))
        self.assertTrue(e2e.SCENERY_ONLY <= e2e.UNFORCEABLE)

    def test_the_paper_run_skips_it_on_the_first_visit(self):
        slots, plan, where = world(["DLC2 Corn", "Spice Jars"], self.REQS)
        beaten, _att, spent, visits = e2e.paper_run(
            slots, plan, where, {}, starting=["Skip"], production=True,
            unreachable=e2e.harness_cannot_force(plan, where))
        self.assertEqual(2, beaten)
        self.assertEqual(1, spent)
        self.assertEqual(("DLC2 Corn", True),
                         (visits[0]["level"], visits[0]["skip"]))

    def test_it_is_a_skip_the_seed_must_hold(self):
        need, _have = e2e.skip_shortfall({"Corn (Seeing Stars)": "DLC2 Corn"},
                                         [], [], {"Symmetry"})
        self.assertEqual(1, need)


class TestALevelThatRegistersNothingIsNotForced(unittest.TestCase):
    """Radial Dance Party registers no controller until a dance is started.

    A visit reads "controllers: 0 registered on Radial Dance Party" and
    collects nothing. The paper must collect nothing there too, and so a
    seed holding it is not one the gate can clear.
    """

    REQS = {"Radial Dance Party - Radial Pencils 0": ["Rotating"],
            "Radial Dance Party - Solution 1": ["Rotating"],
            "Radial Dance Party - Beaten": ["Rotating"],
            "Spice Jars - Solution 1": [], "Spice Jars - Beaten": []}

    def test_forcing_never_collects_any_of_it(self):
        _slots, plan, where = world(["Radial Dance Party", "Spice Jars"],
                                    self.REQS)
        cannot = e2e.harness_cannot_force(plan, where)
        for loc in where[0]:
            self.assertIn(loc, cannot)
        self.assertNotIn("Spice Jars - Solution 1", cannot)

    def test_the_paper_run_does_not_beat_it_and_says_why(self):
        slots, plan, where = world(["Radial Dance Party", "Spice Jars"],
                                   self.REQS)
        final = {}
        beaten, _att, _spent, _visits = e2e.paper_run(
            slots, plan, where, {}, starting=["Rotating"], production=True,
            final=final, unreachable=e2e.harness_cannot_force(plan, where))
        self.assertEqual(1, beaten)
        why = e2e.why_unclearable(plan, where, {}, final)
        self.assertEqual(1, len(why), why)
        self.assertIn("Radial Dance Party registers nothing", why[0])


class TestTheCompletionPlanReadsTheSeed(unittest.TestCase):
    """completion_plan judges reachability on the SEED's requirements.

    names.json does not subtract bypassedAbilities, so modelled from it
    Workbench's Solution asks for Drawer while the seed asks for nothing;
    with Drawer placed there, a clearable seed reads as a generation bug.
    """

    def test_a_bypassed_ability_does_not_make_a_seed_unreachable(self):
        import tempfile
        import zipfile
        with tempfile.TemporaryDirectory() as out:
            with zipfile.ZipFile(os.path.join(out, "AP_1.zip"), "w") as z:
                z.writestr("AP_1_Spoiler.txt",
                           "Starting Items:\n\nLocations:\n"
                           "Workbench - Solution 1: Drawer\n"
                           "Workbench - Beaten: Nothing\n")
            plan = {"slots": [(50, "Workbench")], "boundaries": [1],
                    "requirements": {"Workbench - Solution 1": [],
                                     "Workbench - Beaten": []}}
            order, unreachable = e2e.completion_plan(out, "AP_1.zip", plan)
        self.assertEqual([], unreachable)
        self.assertEqual(["Workbench"], order)

    def test_an_ending_name_with_a_colon_keeps_its_item(self):
        """Split at the first ": ", Swapping on an ending reads as an item
        named "Pencil Order 1: Swapping" and the locations behind it look
        unreachable."""
        self.assertEqual(("Sharp Pencils - Solution: Pencil Order 1", "Swapping"),
                         e2e.parse_placement(
                             "Sharp Pencils - Solution: Pencil Order 1: Swapping"))
        self.assertEqual(("Workbench - Solution", "Drawer"),
                         e2e.parse_placement("Workbench - Solution: Drawer"))


class TestTheSeedHasTheSkipsItNeeds(unittest.TestCase):
    """Skip demand against supply, from the seed alone.

    TupperwareTower and Desktop Computer need a Skip each and Symmetry on
    Pencils Solution 2 needs a third; a pool of two falls short, and the
    pre-flight must say so before a gate is played.
    """

    RUN = {"Tupperware Tower": "TupperwareTower",
           "Desktop Computer": "Desktop Computer",
           "Pencils (Randomized)": "Pencils (Randomized)",
           "Seed Pods": "Seed Pods"}
    PLACED = [("Pencils (Randomized) - Solution 2", "Symmetry"),
              ("Seed Pods - Solution", "Skip"),
              ("Tupperware Tower - Solution", "Background Change Trap"),
              ("Paper Plane Supplies - Chalk Red", "Skip")]

    def test_the_gate_seed_of_2026_09_23_was_short(self):
        need, have = e2e.skip_shortfall(self.RUN, ["Stacking"], self.PLACED,
                                        {"Symmetry"})
        self.assertEqual((3, 2), (need, have))

    def test_skips_in_hand_count(self):
        need, have = e2e.skip_shortfall(self.RUN, ["Skip", "Skip"],
                                        self.PLACED, {"Symmetry"})
        self.assertGreaterEqual(have, need)

    def test_junk_on_an_alternate_solution_needs_no_skip(self):
        need, _ = e2e.skip_shortfall(
            {"Pencils (Randomized)": "Pencils (Randomized)"}, [],
            [("Pencils (Randomized) - Solution 2", "Hint Page")], {"Symmetry"})
        self.assertEqual(0, need)

    def test_a_skip_on_an_alternate_solution_is_no_need(self):
        """Releasing a Skip with a Skip gains nothing, so it is neither a
        need nor supply."""
        need, have = e2e.skip_shortfall(
            {"Spice Jars": "Spice Jars"}, [],
            [("Spice Jars - Solution 2", "Skip")], {"Symmetry"})
        self.assertEqual((0, 0), (need, have))

    def test_a_skip_on_an_unforceable_levels_part_is_supply(self):
        """Its parts are forced like any other (the gate logs `check:
        Desktop Computer - Notes`); only its completion needs a Skip."""
        need, have = e2e.skip_shortfall(
            {"Desktop Computer": "Desktop Computer"}, [],
            [("Desktop Computer - Clock hands", "Skip")], {"Symmetry"})
        self.assertEqual((1, 1), (need, have))

    def test_the_full_gate_yaml_covers_its_unforceable_levels(self):
        """Skips in hand for every KNOWN_UNFORCEABLE level, as --dlc has."""
        text = e2e.yaml_text(False, False, False)
        self.assertIn(f"    Skip: {len(e2e.KNOWN_UNFORCEABLE)}\n", text)


class TestItDoesNotChaseASkipItCannotBuy(unittest.TestCase):
    """The recovery must know whether a Skip can actually be spent.

    It picks a beaten slot so solve_level will buy one. With the supply
    exhausted the mod refuses ("skip: refused, none held"), nothing
    happens, and the slot is never marked skipped - so it is chosen again
    every round.
    """

    def stalled(self):
        return world(["A", "B"],
                     {"A - S": [], "A - Beaten": [], "A - Stranded": [],
                      "B - S": ["Containers"], "B - Beaten": ["Containers"]})

    def test_with_skips_available_it_buys_one(self):
        slots, plan, where = self.stalled()
        slot, why, buy = pick(slots, plan, where, beaten={0},
                              collected={"A - S", "A - Beaten"},
                              barren={0: frozenset()},
                              idle=e2e.STUCK_AFTER, skips_out=False)
        self.assertEqual((0, True), (slot, buy), why)

    def test_with_none_left_it_stops_asking(self):
        slots, plan, where = self.stalled()
        slot, why, buy = pick(slots, plan, where, beaten={0},
                              collected={"A - S", "A - Beaten"},
                              barren={0: frozenset()},
                              idle=e2e.STUCK_AFTER, skips_out=True)
        self.assertFalse(buy, why)
        self.assertIsNone(slot, why)


def simulate(levels, requirements, placements, unreachable=(), skips=2,
             park=True, rounds=200, flaky=(), park_after=2):
    """Play a whole run on paper and report what it cost.

    `park` mirrors production, where an attempt that achieves nothing
    parks the slot until an item arrives. Pass False to measure what that
    guard is worth - see TestAWholeRun.

    `flaky` names slots that fail their FIRST attempt and work afterwards,
    which the real harness does to itself: a cat trap resets a puzzle
    mid-solve, and a phased level reveals its controllers only on a later
    visit. Without this the model has no transient failures at all and
    approves parking on the first miss, which abandons such levels.

    Models the harness's ONE weakness: `unreachable` names locations it can
    never collect by forcing a controller, however reachable the seed's
    table says they are - a drawer it cannot pull, a switch it cannot flip.
    Everything else follows from choose_slot.

    Returns (beaten count, attempts per slot, skips spent).
    """
    slots, plan, where = world(levels, requirements)
    # THE TOOL'S OWN paper_run, so every whole-run test below guards what
    # the gate plans with. No stop at all beaten: the run goes on until a
    # visit comes back empty.
    beaten, attempts, spent, _visits = e2e.paper_run(
        slots, plan, where, placements, unreachable=unreachable,
        skips=skips, park=park, rounds=rounds, flaky=flaky,
        park_after=park_after, stop_when_all_beaten=False)
    return beaten, attempts, spent


class TestASkipLandsOnTheLevelItWasBoughtFor(unittest.TestCase):
    """A Skip bought for a beaten level must be spent on that level.

    Booting beaten Pencils and forcing it first completes it again, the mod
    moves on to Fruit Stickers, and the Skip lands there while it is
    reported as spent on Pencils. The log lines below are the real ones.
    """

    BOOTED = ("[Info   :ALTTL Dev Tools] state: gameState=Gameplay_GameState "
              "activeLevel=Pencils (Randomized) index=999 seed=145519409 "
              "solutionCount=2 found=0 solved=False unlocked=True loaded=True "
              "transitioning=False")
    MOVED_ON = ("[Info   :ALTTL Dev Tools] state: gameState=Gameplay_GameState "
                "activeLevel=Fruit Stickers index=29 seed=-1 solutionCount=2 "
                "found=1 solved=False unlocked=True loaded=False "
                "transitioning=False")

    def test_it_reads_the_running_level(self):
        self.assertEqual(("Pencils (Randomized)", 999, True),
                         e2e.active_level(self.BOOTED))

    def test_the_latest_state_line_wins(self):
        self.assertEqual(("Fruit Stickers", 29, False),
                         e2e.active_level(self.BOOTED + "\n" + self.MOVED_ON))

    def test_no_state_line_is_no_answer(self):
        self.assertIsNone(e2e.active_level("[Info   :x] boot: tore down 0"))

    def test_the_skip_goes_ahead_only_on_the_level_it_was_bought_for(self):
        self.assertTrue(e2e.skip_target_ok(self.BOOTED, 999))
        self.assertFalse(e2e.skip_target_ok(self.BOOTED + "\n" + self.MOVED_ON, 999))
        self.assertFalse(e2e.skip_target_ok(self.MOVED_ON, 29),
                         "a level still loading is not a target either")

    #: The gate's own lines: Pencils completed and the mod queued the next
    #: slot, while `state` - asked a moment later - still said Pencils.
    COMPLETED = (
        "[Info   :ALTTL Dev Tools] 00:18:19  LevelCompleteEarly  id=Pencils "
        "(Randomized)  index=999  solutionCount=2  found=0  seed=145519409  "
        "solutionId=Ordered_0\n"
        "[Info   :A Little To The Left Archipelago] navigation: next -> slot 4 "
        "(level 29)\n"
        "[Info   :ALTTL Dev Tools] 00:18:19  LevelComplete  id=Pencils "
        "(Randomized)  index=999  solutionCount=2  found=0  seed=145519409  "
        "solutionId=Ordered_0\n")

    def test_a_completion_this_visit_means_the_skip_would_land_elsewhere(self):
        """`state` still reads Pencils, loaded, after it has completed - the
        mod opens the next slot only after the completion screen
        (probe-skip-beaten --target pencils)."""
        self.assertFalse(e2e.skip_target_ok(self.COMPLETED + self.BOOTED, 999))

    def test_a_level_that_completed_is_not_skipped_as_well(self):
        """A Skip after a completion lands on the next level, so a slot the
        forcing finished gets none this visit."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("if (forced and not done) or (not done and exhausted", text)

    def test_a_bought_skip_is_spent_without_forcing_first(self):
        """Forcing re-completes a beaten generator level and the mod moves
        on; a player releasing what is left just opens it and skips."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("if current in beaten and current in skip_anyway:", text)


class TestTheHarnessReadsWhatASkipDid(unittest.TestCase):
    """The mod charges a Skip once the game has skipped (the completion and
    payout happen inside SkipLevel, so its verdict comes after them) or,
    where the game will not skip, once it has released the slot itself
    (Skips.cs). A Skip that did neither is never spent."""

    SPENT = ("[Info   :A Little To The Left Archipelago] checks: skipped slot 13, "
             "sent 1 remaining location(s)\n"
             "[Info   :A Little To The Left Archipelago] skip: spent one, 1 left\n")
    NOT_USED = ("[Info   :A Little To The Left Archipelago] skip: not used, the "
                "game skipped nothing here - 2 left\n")

    def test_a_skip_the_game_performed_is_spent(self):
        self.assertEqual("spent", e2e.skip_outcome(self.SPENT))

    def test_a_skip_the_game_did_not_perform_is_not_used(self):
        self.assertEqual("not used", e2e.skip_outcome(self.NOT_USED))

    def test_play_waits_for_the_mods_verdict(self):
        """Not for any `skip:` line: DevTools' own `skip: calling
        MainMenu.SkipLevel` matched that before the game had done anything."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn('more += log.wait(list(SKIP_VERDICTS), 12, 6, "the skip")', text)
        for verdict in e2e.SKIP_VERDICTS:
            self.assertNotIn(verdict, "[Info   :ALTTL Dev Tools] skip: calling "
                                      "MainMenu.SkipLevel")

    def test_a_refusal_is_a_refusal(self):
        for line in ("skip: refused, none held",
                     "skip: refused, slot 13 has nothing left to find"):
            self.assertEqual("refused", e2e.skip_outcome("[Info   :x] " + line))

    def test_silence_is_none(self):
        self.assertIsNone(e2e.skip_outcome("[Info   :x] boot: tore down 0"))

    def test_play_reads_it_through_skip_outcome(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn('outcome = skip_outcome(more)', text)
        self.assertNotIn('if "skip: spent one" in more:', text)

    # The mod never answers "not used": where the game will not skip it
    # releases the slot itself, and where the game may skip late it says it
    # is waiting (Skips.cs). A skip that then never lands is the failure
    # left to catch.

    WAITING = ("[Info   :A Little To The Left Archipelago] skip: waiting for the "
               "game to finish the skip\n")

    def test_a_skip_the_game_has_not_made_yet_is_waiting(self):
        self.assertEqual("waiting", e2e.skip_outcome(self.WAITING))

    def test_a_late_skip_that_lands_is_spent(self):
        self.assertEqual("spent", e2e.skip_outcome(self.WAITING + self.SPENT))

    def test_a_spent_skip_unwinds_before_the_next_boot(self):
        """A Skip on an already-beaten level (e.g. DLC1 Boss) completes it
        but banks no new token, so `done` alone stays False and the next
        boot lands on the finished level, where StartLevel does not take. A
        spent Skip always leaves a finished level (or the track)."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn('skip_spent = outcome == "spent"', text)
        self.assertIn("last_done = done or skip_spent", text)
        self.assertNotIn("        last_done = done\n", text)

    def test_play_waits_again_for_a_late_skip_and_stops_if_none_lands(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        body = text[text.index("outcome = skip_outcome(more)") - 900:
                    text.index("outcome = skip_outcome(more)") + 1600]
        self.assertIn('if skip_outcome(more) == "waiting":', body)
        self.assertIn('if outcome in ("not used", "waiting"):', body)


class TestTheArrowSessionsChecksCarryOver(unittest.TestCase):
    """Checks collected in the arrow session carry into the play session.

    The mod logs `no location for it` when a location is already filed, so
    without them a level the arrow session finished looks unfinished and is
    revisited for nothing."""

    ARROW = (
        "[Info   :A Little To The Left Archipelago] received item: Stacking\n"
        "[Info   :ALTTL Dev Tools] 00:03:01  LevelComplete  id=Stamps (Randomized)"
        "  index=997\n"
        "[Info   :A Little To The Left Archipelago] check: Stamps (Randomized) - "
        "Solution 1\n"
        "[Info   :A Little To The Left Archipelago] beaten: Stamps (Randomized) - "
        "Beaten\n"
        "[Info   :A Little To The Left Archipelago] credits: unlocked\n")

    def test_the_checks_are_carried(self):
        self.assertEqual({"Stamps (Randomized) - Solution 1",
                          "Stamps (Randomized) - Beaten"},
                         e2e.collected_locations(e2e.carried_checks(self.ARROW)))

    def test_nothing_else_is(self):
        """Items are resent on connect and the rest belongs to that session;
        carrying them would double-count or end the play session early."""
        carried = e2e.carried_checks(self.ARROW)
        for other in ("received item", "LevelComplete", "credits:"):
            self.assertNotIn(other, carried)

    def test_play_starts_from_them(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("transcript = carried_checks(earlier) + first", text)


class TestNoSkipIsBoughtWhereTheGameCannotSkip(unittest.TestCase):
    """On a generator level in a run the game's own SkipLevel does nothing,
    beaten or not (probe-skip-beaten --target pencils [--unbeaten]). The mod
    releases such a slot itself, so the set is empty; the mechanism stays
    pinned for a level that ever comes back."""

    def world(self):
        return world(["Gen", "B"],
                     {"Gen - Solution 1": [], "Gen - Solution 2": [],
                      "Gen - Beaten": [], "B - S": ["Symmetry"],
                      "B - Beaten": ["Symmetry"]})

    def test_the_stall_path_skips_past_a_skipless_level(self):
        slots, plan, where = self.world()
        slot, why, buy = pick(
            slots, plan, where, beaten={0},
            collected={"Gen - Solution 1", "Gen - Beaten"},
            barren={0: frozenset()}, idle=e2e.STUCK_AFTER,
            skipless=frozenset({"Gen"}))
        self.assertFalse(buy, why)

    def test_without_the_set_it_would_buy_one_there(self):
        """The test above is only worth something if this one buys."""
        slots, plan, where = self.world()
        slot, why, buy = pick(
            slots, plan, where, beaten={0},
            collected={"Gen - Solution 1", "Gen - Beaten"},
            barren={0: frozenset()}, idle=e2e.STUCK_AFTER)
        self.assertEqual((0, True), (slot, buy), why)

    def test_no_level_is_skipless_now_the_mod_falls_back(self):
        """A Skip works on every level: where the game will not skip
        (Pencils, every generator level), the mod releases the slot itself
        (Skips.cs)."""
        self.assertEqual(frozenset(), e2e.skipless_levels())


class TestThePaperRunIsTheGatesPlan(unittest.TestCase):
    """paper_run is what the gate reports visits against, so each seed fact
    it models is pinned here and mutation-checked."""

    def run_it(self, levels, reqs, placed, starting=(), unreachable=(),
               boundaries=None):
        slots, plan, where = world(levels, reqs)
        if boundaries:
            plan["boundaries"] = boundaries
        return e2e.paper_run(slots, plan, where, placed, starting=starting,
                             unreachable=set(unreachable))

    def test_an_unforceable_level_gives_up_its_item_to_a_skip(self):
        """TupperwareTower and Desktop Computer: forcing never brings their
        completion, so the Stacking on the tower's Solution only ever comes
        out by a Skip."""
        reqs = {"U - S": [], "U - Beaten": [],
                "B - S": ["Stacking"], "B - Beaten": ["Stacking"]}
        beaten, _a, spent, visits = self.run_it(
            ["U", "B"], reqs, {"U - S": "Stacking"}, starting=["Skip"],
            unreachable={"U - S", "U - Beaten"})
        self.assertEqual((2, 1), (beaten, spent))
        self.assertTrue(visits[0]["skip"])

    def test_production_skips_an_exhausted_unforceable_level(self):
        """play()'s rule: TupperwareTower's parts force, its completion
        never comes, so with nothing locked a Skip is spent the same visit."""
        reqs = {"TupperwareTower - Tower": [], "TupperwareTower - Solution 1": [],
                "TupperwareTower - Beaten": [], "B - S": ["Swapping"],
                "B - Beaten": ["Swapping"]}
        slots, plan, where = world(["TupperwareTower", "B"], reqs)
        beaten, _a, spent, visits = e2e.paper_run(
            slots, plan, where, {"TupperwareTower - Solution 1": "Swapping"},
            starting=["Skip"], production=True,
            unreachable=e2e.harness_cannot_force(plan, where))
        self.assertEqual((2, 1), (beaten, spent))
        self.assertTrue(visits[0]["skip"])

    def test_production_holds_the_skip_while_a_part_is_locked(self):
        """Desktop Computer with Keys locked: `everything still unsolved here
        is locked`, and no Skip that visit."""
        reqs = {"Desktop Computer - Computer Desktop": [],
                "Desktop Computer - Keys": ["Containers"],
                "Desktop Computer - Solution 1": ["Containers"],
                "Desktop Computer - Beaten": ["Containers"]}
        slots, plan, where = world(["Desktop Computer"], reqs)
        _b, _a, spent, visits = e2e.paper_run(
            slots, plan, where, {}, starting=["Skip"], production=True,
            unreachable=e2e.harness_cannot_force(plan, where), rounds=1)
        self.assertEqual(0, spent)
        self.assertFalse(visits[0]["skip"])

    def test_an_attempt_that_does_not_finish_the_level_is_idle(self):
        """play(): `if done: idle = 0 else: idle += 1` - collecting parts is
        not finishing. The stall Skip waits on this count."""
        reqs = {"TupperwareTower - Tower": [], "TupperwareTower - Solution 1": [],
                "TupperwareTower - Beaten": []}
        slots, plan, where = world(["TupperwareTower"], reqs)
        final = {}
        e2e.paper_run(slots, plan, where, {}, production=True, rounds=1,
                      final=final,
                      unreachable=e2e.harness_cannot_force(plan, where))
        self.assertEqual(1, final["idle"])

    def test_a_revisit_leaves_idle_alone(self):
        """play()'s revisit branch ends in `continue`, before the idle rule."""
        reqs = {"A - S": [], "A - Late": ["Rotating"], "A - Beaten": [],
                "TupperwareTower - Tower": [], "TupperwareTower - Solution 1": [],
                "TupperwareTower - Beaten": []}
        slots, plan, where = world(["A", "TupperwareTower"], reqs)
        final = {}
        _b, _a, _s, visits = e2e.paper_run(
            slots, plan, where, {"TupperwareTower - Tower": "Rotating"},
            production=True, opening=[0], rounds=2, final=final,
            unreachable=e2e.harness_cannot_force(plan, where))
        self.assertEqual(["TupperwareTower", "A"], [v["level"] for v in visits])
        self.assertEqual(1, final["idle"])

    def test_the_arrow_sessions_slot_with_work_left_is_replayed_first(self):
        """A slot the arrow session beat with work left is forced again at
        visit 1 and counted beaten there. Restored is not beaten until a
        visit or the end-of-round reconcile says so."""
        reqs = {"A - Solution 1": [], "A - Solution 2": [], "A - Beaten": [],
                "B - S": [], "B - Beaten": []}
        slots, plan, where = world(["A", "B"], reqs)
        final = {}
        beaten, _a, _s, visits = e2e.paper_run(
            slots, plan, where, {}, production=True, opening=[0],
            unreachable=e2e.harness_cannot_force(plan, where), final=final)
        self.assertEqual(2, beaten)
        self.assertEqual(("A", "attempt"), (visits[0]["level"], visits[0]["kind"]))
        self.assertFalse(visits[0]["skip"])
        self.assertTrue(visits[0]["beaten"])

    def test_a_replayed_arrow_slot_is_not_parked(self):
        """A completed attempt resets fruitless; only an empty REVISIT parks."""
        reqs = {"A - Solution 1": [], "A - Solution 2": [], "A - Beaten": [],
                "B - S": [], "B - Beaten": []}
        slots, plan, where = world(["A", "B"], reqs)
        final = {}
        e2e.paper_run(slots, plan, where, {}, production=True, opening=[0],
                      rounds=1, final=final,
                      unreachable=e2e.harness_cannot_force(plan, where))
        self.assertNotIn(0, final["barren"])
        # play(): the replay completes it and `done` resets idle, even with
        # no second token (`current not in restored`).
        self.assertEqual(0, final["idle"])

    def test_the_arrow_sessions_slot_is_beaten_before_visit_one(self):
        """The full gate's arrow check beats one slot in its own session;
        the run then starts from it rather than playing it again."""
        reqs = {"A - S": [], "A - Beaten": [], "B - S": [], "B - Beaten": []}
        slots, plan, where = world(["A", "B"], reqs)
        beaten, _a, _s, visits = e2e.paper_run(
            slots, plan, where, {}, production=True, opening=[0])
        self.assertEqual(2, beaten)
        self.assertEqual(["B"], [v["level"] for v in visits])

    def test_a_pack_opens_the_next_slots_only_when_collected(self):
        reqs = {"A - S": [], "A - Beaten": [], "B - S": [], "B - Beaten": []}
        _b, _a, _s, visits = self.run_it(
            ["A", "B"], reqs, {"A - S": "Progressive Puzzle Pack"},
            boundaries=[1, 2])
        self.assertEqual(["A", "B"], [v["level"] for v in visits])

    def test_without_the_pack_the_second_slot_never_opens(self):
        reqs = {"A - S": [], "A - Beaten": [], "B - S": [], "B - Beaten": []}
        beaten, _a, _s, visits = self.run_it(
            ["A", "B"], reqs, {"A - S": "Hint Page"}, boundaries=[1, 2])
        self.assertEqual(1, beaten)
        self.assertNotIn("B", [v["level"] for v in visits])

    def test_a_collected_skip_adds_to_supply(self):
        reqs = {"A - S": [], "A - Beaten": [],
                "U - S": [], "U - Beaten": []}
        beaten, _a, spent, _v = self.run_it(
            ["A", "U"], reqs, {"A - S": "Skip"},
            unreachable={"U - S", "U - Beaten"})
        self.assertEqual((2, 1), (beaten, spent))

    def test_a_trap_on_a_part_resets_the_visit_that_sends_it(self):
        reqs = {"A - Part": [], "A - Solution 1": [], "A - Beaten": []}
        _b, _a, _s, visits = self.run_it(["A"], reqs,
                                         {"A - Part": "Cat Trap"})
        self.assertTrue(visits[0]["reset"])

    def test_production_marks_the_visit_a_part_trap_resets(self):
        """The gate reports passes from this: a part trap resets its level
        mid-solve (Core TrapTiming)."""
        reqs = {"A - Part": [], "A - Solution 1": [], "A - Beaten": []}
        slots, plan, where = world(["A"], reqs)
        _b, _a, _s, visits = e2e.paper_run(
            slots, plan, where, {"A - Part": "Cat Trap"}, production=True)
        self.assertTrue(visits[0]["reset"])

    def test_production_lets_a_solution_trap_miss(self):
        reqs = {"A - Part": [], "A - Solution 1": [], "A - Beaten": []}
        slots, plan, where = world(["A"], reqs)
        _b, _a, _s, visits = e2e.paper_run(
            slots, plan, where, {"A - Solution 1": "Cat Trap"}, production=True)
        self.assertFalse(visits[0]["reset"])

    def test_a_trap_on_a_solution_misses(self):
        """Sent at completion, inside the mod's completion grace."""
        reqs = {"A - Part": [], "A - Solution 1": [], "A - Beaten": []}
        _b, _a, _s, visits = self.run_it(["A"], reqs,
                                         {"A - Solution 1": "Cat Trap"})
        self.assertFalse(visits[0]["reset"])

    def test_it_stops_when_the_last_token_opens_the_credits(self):
        reqs = {"A - S": [], "A - Beaten": [], "B - S": ["Drawer"],
                "B - Beaten": []}
        _b, _a, _s, visits = self.run_it(["A", "B"], reqs, {},
                                         starting=["Drawer"])
        self.assertEqual(2, len(visits))


class TestAWholeRun(unittest.TestCase):
    """What the rules do to a RUN, not to one decision.

    The scenario: a level whose remaining location the harness can never
    collect, holding an ability a later level needs. Only a Skip frees it.
    """

    LEVELS = ["Start", "Stubborn", "Locked"]
    REQS = {
        "Start - S": [], "Start - Beaten": [],
        # The harness can never collect this one, and Drawer sits on it.
        "Stubborn - Stuck": [], "Stubborn - Beaten": [],
        "Locked - S": ["Drawer"], "Locked - Beaten": ["Drawer"],
    }
    PLACED = {"Stubborn - Stuck": "Drawer"}
    BLOCKED = {"Stubborn - Stuck"}

    def test_the_run_finishes_by_spending_a_skip(self):
        beaten, _attempts, spent = simulate(
            self.LEVELS, self.REQS, self.PLACED, unreachable=self.BLOCKED)
        self.assertEqual(3, beaten, "the run did not clear the seed")
        self.assertGreaterEqual(spent, 1, "it never spent a Skip")

    def test_it_does_not_grind(self):
        """A bounded number of attempts per level, not dozens, so no level
        absorbs most of the run."""
        _beaten, attempts, _spent = simulate(
            self.LEVELS, self.REQS, self.PLACED, unreachable=self.BLOCKED)
        worst = max(attempts.values())
        self.assertLessEqual(worst, 4,
                             f"a level was attempted {worst} times: "
                             f"{attempts}")

    def test_without_skips_it_stops_rather_than_spinning(self):
        beaten, attempts, spent = simulate(
            self.LEVELS, self.REQS, self.PLACED, unreachable=self.BLOCKED,
            skips=0)
        self.assertEqual(0, spent)
        self.assertLess(beaten, 3, "it should not have cleared the seed")
        worst = max(attempts.values())
        self.assertLessEqual(worst, 4,
                             f"it span {worst} times with no way forward: "
                             f"{attempts}")

    def test_parking_is_what_stops_the_grind(self):
        """The measurement that justifies the guard.

        With Skips available it changes nothing, and with them exhausted it
        is the difference between a few attempts and one every round.
        """
        with_park = simulate(self.LEVELS, self.REQS, self.PLACED,
                             unreachable=self.BLOCKED, skips=0, park=True)
        without = simulate(self.LEVELS, self.REQS, self.PLACED,
                           unreachable=self.BLOCKED, skips=0, park=False)
        self.assertLessEqual(max(with_park[1].values()), 4)
        self.assertGreater(max(without[1].values()), 50,
                           "without parking this used to grind; if it no "
                           "longer does, the guard may be redundant")

    def test_parking_costs_nothing_when_skips_are_available(self):
        a = simulate(self.LEVELS, self.REQS, self.PLACED,
                     unreachable=self.BLOCKED, skips=2, park=True)
        b = simulate(self.LEVELS, self.REQS, self.PLACED,
                     unreachable=self.BLOCKED, skips=2, park=False)
        self.assertEqual((a[0], a[2]), (b[0], b[2]),
                         "parking changed the outcome or the Skip count - "
                         "that is what made it a regression last time")


class TestTransientFailuresDoNotEndTheRun(unittest.TestCase):
    """Cat traps and phased reveals, which the harness inflicts on itself.

    A level can achieve nothing on one visit and everything on the next
    with no item in between. Parking on a single empty attempt treats that
    as permanent and abandons the level.
    """

    LEVELS = ["Start", "Flaky", "Later"]
    REQS = {
        "Start - S": [], "Start - Beaten": [],
        "Flaky - S": [], "Flaky - Beaten": [],
        "Later - S": ["Drawer"], "Later - Beaten": ["Drawer"],
    }
    PLACED = {"Flaky - S": "Drawer"}

    def test_parking_on_the_first_miss_abandons_a_flaky_level(self):
        beaten, _a, _s = simulate(self.LEVELS, self.REQS, self.PLACED,
                                  flaky={1}, park_after=1, skips=0)
        self.assertLess(beaten, 3,
                        "if this now clears, the flaky model is not biting")

    def test_two_misses_lets_it_recover(self):
        beaten, attempts, _s = simulate(self.LEVELS, self.REQS, self.PLACED,
                                        flaky={1}, park_after=2, skips=0)
        self.assertEqual(3, beaten,
                         f"a level that works on its second visit was "
                         f"abandoned: {attempts}")

    def test_and_it_still_does_not_grind(self):
        _b, attempts, _s = simulate(
            self.LEVELS, self.REQS, self.PLACED, unreachable={"Flaky - S"},
            flaky={1}, park_after=2, skips=0)
        worst = max(attempts.values())
        self.assertLessEqual(worst, 5, f"it span {worst} times: {attempts}")


class TestTheFlagsDoWhatTheyPrint(unittest.TestCase):
    """The yaml the gate generates from, read as text.

    A flag that prints its effect without reaching the yaml (--steady
    printing "cat traps off" while traps still fire at 25%) makes every
    comparison of two "repeatable" runs meaningless.
    """

    def test_steady_turns_cat_traps_off(self):
        self.assertIn("cat_trap_chance: 0",
                      e2e.yaml_text(False, True, False),
                      "--steady printed 'cat traps off' and changed nothing")

    def test_the_release_gate_still_faces_cat_traps(self):
        """A trap-free gate is not the run players get."""
        self.assertIn("cat_trap_chance: 25", e2e.yaml_text(False, False, False))

    def test_steady_keeps_the_ability_gates(self):
        """This is the whole difference between --steady and --quick.

        A steady run faces every gate, it just faces them identically
        twice. If steady also switched locks off it would be --quick with
        a different name, and gating bugs would stop being reachable in
        the one mode for comparing harness changes.
        """
        text = e2e.yaml_text(False, True, False)
        self.assertIn("ability_locks: true", text)
        self.assertIn("starting_abilities: 1", text)

    def test_quick_turns_the_gates_off(self):
        text = e2e.yaml_text(True, False, False)
        self.assertIn("ability_locks: false", text)
        self.assertIn("cat_trap_chance: 0", text)

    def test_the_dlc_block_is_only_written_under_dlc(self):
        self.assertIn("seeing_stars: true", e2e.yaml_text(False, False, True))
        self.assertNotIn("seeing_stars", e2e.yaml_text(False, False, False))

    def test_no_yaml_excludes_locations(self):
        """No yaml excludes a location: the drawer and cupboard locations
        the harness cannot earn are notALocation in levels.json.

        A stale name makes Generate.py reject the whole yaml; see
        test_every_excluded_container_is_still_a_location.
        """
        for dlc_on in (False, True):
            self.assertNotIn("exclude_locations",
                             e2e.yaml_text(False, False, dlc_on))


class TestPlayCanReportItsOwnFailures(unittest.TestCase):
    """Every return from play() must carry the same number of values.

    A failure path that returns fewer values than the caller unpacks
    raises ValueError instead of printing its FAIL line (e.g. "connected
    to the server: FAIL"), and nothing else compares the widths.

    Checked structurally rather than by calling play(), which needs a
    game, a server and a seed.
    """

    def arities(self, name):
        import ast
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "release_e2e.py")
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        fn = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == name)
        return [len(n.value.elts) for n in ast.walk(fn)
                if isinstance(n, ast.Return)
                and isinstance(n.value, ast.Tuple)]

    def test_every_return_from_play_is_the_same_width(self):
        widths = set(self.arities("play"))
        self.assertEqual(1, len(widths),
                         f"play() returns tuples of differing width {widths} - "
                         f"the narrow one crashes its caller")

    def test_play_returns_what_main_unpacks(self):
        """Read the caller's unpack width rather than hard-coding it.

        A pinned number fails whenever play() legitimately grows a value,
        and an expectation edited on every change stops guarding anything.
        What matters is that the two AGREE.
        """
        import ast
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "release_e2e.py")
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())

        unpacks = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            call = node.value
            if (isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "play"):
                for target in node.targets:
                    if isinstance(target, (ast.Tuple, ast.List)):
                        unpacks.append(len(target.elts))

        self.assertTrue(unpacks, "nothing calls play() - the gate cannot run")
        self.assertEqual(set(self.arities("play")), set(unpacks),
                         f"play() returns {set(self.arities('play'))} values "
                         f"and its caller unpacks {set(unpacks)}")


class TestASurpriseSkipIsRefused(unittest.TestCase):
    """An unexpected Skip is a failure, and must not pay for itself.

    Skips spent where none was expected drain the supply and starve the
    run, and every later check (puzzles beaten, credits, goal) then fails
    as a consequence. Refusing the surprise keeps the one informative
    failure from being buried under the rest.

    Checked against play()'s source, because the alternative needs a
    game, a server and a seed.
    """

    def source(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            return fh.read()

    def test_the_skip_is_refused_before_it_is_bought(self):
        """The refusal must come BEFORE the pause menu's Skip Button is
        pressed, or it is not a refusal - it is a complaint about money
        already spent."""
        text = self.source()
        refuse = text.index("surprise = (not forced")
        buy = text.index('press(log, "Skip Button"')
        self.assertLess(refuse, buy,
                        "the Skip is spent before the surprise is noticed")

    def test_the_refusal_does_not_key_on_gated(self):
        """Refusing on `gated` stalls the run.

        `gated` reads the solved level's LOCKED_MARK line, so it is true for
        a level that is only PARTLY gated - some controllers locked,
        others solvable, the level unable to complete either way.
        Refusing there makes the level unfinishable for the rest of the
        run rather than merely reporting a problem at the end. The
        verdict still fails on a gated spend; the place to prevent it
        is choose_slot, not the spend site.
        """
        text = code_only(self.source())
        self.assertIn("refuse = surprise", text)
        self.assertNotIn("refuse = gated or surprise", text)
        # The gated case is DEFERRED with an escape, not refused:
        # `idle >= STUCK_AFTER` spends it once nothing else moves,
        # which is what keeps a stranded ability from deadlocking.
        self.assertIn("defer = gated and not forced and idle < STUCK_AFTER",
                      text)
        self.assertIn("if not refuse and not defer:", text)

    def test_the_verdict_counts_gated_refusals(self):
        """Refusing must not make the check vacuous: a refused Skip
        never reaches `spent`, so reading only `spent` would go green
        the moment the refusal landed."""
        text = code_only(self.source())
        self.assertIn("refused_gated = [l for l, gated in surprises if gated]",
                      text)
        self.assertIn("not papered and not refused_gated", text)

    def test_a_forced_skip_is_never_a_surprise(self):
        """The stall path deliberately Skips a BEATEN slot to release an
        item stranded on it. That is the mechanism working, not a
        defect, and refusing it would strand the run for real."""
        self.assertIn("surprise = (not forced", self.source())

    def test_the_refusal_does_not_continue_the_round(self):
        """`continue` here skips the end-of-round `current = None` and
        spins the same slot forever."""
        text = self.source()
        block = text[text.index("surprise = (not forced"):]
        block = block[:block.index('outcome = skip_outcome(more)')]
        # COMMENTS STRIPPED FIRST: the comment there explains why there is
        # no `continue`, and a raw substring search would match it.
        code = "\n".join(line for line in block.splitlines()
                         if not line.strip().startswith("#"))
        self.assertNotIn("continue", code)

    def test_the_verdict_counts_refusals_as_well_as_spends(self):
        """A refused Skip never reaches `spent`, so an assertion reading
        only `spent` would go GREEN the moment the refusal landed - the
        fix silently deleting the check that motivated it."""
        text = self.source()
        self.assertIn("not surprises and not bought", text)

    def test_play_hands_the_surprises_to_the_verdict(self):
        """A recorded surprise nobody returns is worth nothing."""
        text = self.source()
        self.assertIn("spent, surprises)", text)
        self.assertIn("surprises) = play(log, plan, arrow_text)", text)

    def test_each_surprise_is_announced_only_once(self):
        """A level that reaches this path every round for twenty rounds
        must not print twenty identical lines - that is how a report
        stops being read."""
        self.assertIn("if current not in surprised:", self.source())


class TestGatedIsScopedToTheLevelBeingSolved(unittest.TestCase):
    """`gated` reads the solved level's own locked indexes.

    "waiting on " comes from AbilityLocks' lock-pass summary of
    whatever level is ACTIVE, so a level loading behind the one being
    solved writes its own into the same chunk; scanning for it reports an
    ungated level (e.g. Stamps, 0 of 9 dimmed) as "spent a Skip WHILE
    STILL ABILITY-GATED". solve_level publishes the loaded level's own
    locked indexes (LOCKED_MARK) instead.
    """

    def source(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            return fh.read()

    def test_gated_no_longer_scans_for_waiting_on(self):
        text = code_only(self.source())
        # Match the SHAPE, not one spelling of the loop variable, so a
        # renamed variable (`l` for `line`) cannot slip past.
        self.assertNotIn('any("waiting on "', text)

    def test_gated_reads_the_per_level_marker(self):
        text = code_only(self.source())
        self.assertIn("if LOCKED_MARK in line:", text)
        self.assertIn('gated = line.split(LOCKED_MARK, 1)[1].strip() != "none"',
                      text)

    def test_solve_level_publishes_the_marker_on_every_path(self):
        """Including the exhausted path - that is the one that spends."""
        text = code_only(self.source())
        self.assertIn('text += (f"\\n{LOCKED_MARK}"', text)

    def test_another_levels_summary_cannot_set_gated(self):
        """The solved level's marker says none; a loading level's summary
        in the same chunk says waiting."""
        chunk = (
            "locks: Stamps (Randomized) 1 controller(s), 0 of 9 dimmed\n"
            + e2e.LOCKED_MARK + "none\n"
            "abilities: 2 locked, 5 open, 24 objects, waiting on Containers\n")
        gated = False
        for line in chunk.splitlines():
            if e2e.LOCKED_MARK in line:
                gated = line.split(e2e.LOCKED_MARK, 1)[1].strip() != "none"
        self.assertFalse(gated, "another level's summary set gated")

    def test_the_marker_still_reports_a_genuinely_locked_level(self):
        chunk = e2e.LOCKED_MARK + "0,2\n"
        gated = False
        for line in chunk.splitlines():
            if e2e.LOCKED_MARK in line:
                gated = line.split(e2e.LOCKED_MARK, 1)[1].strip() != "none"
        self.assertTrue(gated)


class TestASkipGoesWhereSomethingIsOutstanding(unittest.TestCase):
    """A Skip candidate must still hold an uncollected location.

    An item on an alternate solution (e.g. `Filing Cabinet - Solution 2`)
    is one the harness can never earn - it force-solves a controller,
    which makes ONE arrangement, and a second solution is a different
    arrangement. Only a Skip grants it. A candidate list of "beaten and
    not yet skipped" offers slots with nothing left to find, the mod
    answers "skip: refused, slot N has nothing left to find", and the run
    ends with Skips unspent.
    """

    def test_a_card_with_nothing_left_is_not_a_candidate(self):
        where = {0: ["A - S", "A - Beaten"]}
        self.assertFalse(e2e.has_uncollected(
            0, where, {"A - S", "A - Beaten"}))
        self.assertTrue(e2e.has_uncollected(0, where, {"A - S"}))

    def test_the_skip_goes_to_the_card_holding_the_stranded_item(self):
        """Two beaten slots, one exhausted and one still holding a
        location. The exhausted one must not absorb the Skip."""
        slots, plan, where = world(
            ["Done", "Holding", "Locked"],
            {"Done - S": [], "Done - Beaten": [],
             "Holding - S": [], "Holding - Beaten": [],
             "Holding - Solution 2": [],
             "Locked - S": ["Containers"], "Locked - Beaten": ["Containers"]})
        collected = {"Done - S", "Done - Beaten",
                     "Holding - S", "Holding - Beaten"}
        slot, why, buy = pick(slots, plan, where, beaten={0, 1},
                              collected=collected,
                              barren={1: frozenset()})
        self.assertTrue(buy, why)
        self.assertEqual(1, slot,
                         "the Skip went to a card with nothing left to find")

    def test_it_stops_asking_when_no_card_has_anything_left(self):
        """Otherwise the run spins asking for Skips the mod refuses."""
        slots, plan, where = world(
            ["Done", "Locked"],
            {"Done - S": [], "Done - Beaten": [],
             "Locked - S": ["Containers"], "Locked - Beaten": ["Containers"]})
        slot, why, buy = pick(slots, plan, where, beaten={0},
                              collected={"Done - S", "Done - Beaten"},
                              idle=e2e.STUCK_AFTER)
        self.assertFalse(buy, why)

    def test_both_skip_paths_require_outstanding_work(self):
        text = code_only(self.source())
        self.assertEqual(
            2, text.count("and has_uncollected(i, where, collected)]"),
            "the stall path and the no-candidates path must both check")

    def source(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            return fh.read()


class TestASkipIsExpectedWhereOnlyASkipWorks(unittest.TestCase):
    """The refusal's expectation, derived from the seed not a list.

    KNOWN_UNFORCEABLE holds only BASE-GAME levels, so judged by that list
    alone every legitimate Skip in a DLC run looks like a surprise and is
    refused (e.g. on DLC1 Filing Cabinet holding the item the run needs).

    Two kinds of location the harness can never force, both readable
    from the seed: an alternate solution (forcing makes ONE arrangement)
    and a container the yaml already excludes.
    """

    FILING = "Filing Cabinet (Cupboards and Drawers) - Solution "
    COMBS = "Combs (Seeing Stars) - Drawer"

    def test_an_outstanding_alternate_solution_expects_a_skip(self):
        where = {0: [self.FILING + "1", self.FILING + "2"]}
        self.assertTrue(e2e.only_a_skip_can_finish(
            0, where, {self.FILING + "1"}))

    def test_a_card_with_only_a_first_solution_does_not(self):
        where = {0: ["Daggers (Cupboards and Drawers) - Solution 1"]}
        self.assertFalse(e2e.only_a_skip_can_finish(0, where, set()))

    def test_an_excluded_container_expects_a_skip(self):
        saved = e2e.CONTAINER_EXCLUDES
        e2e.CONTAINER_EXCLUDES = frozenset({self.COMBS})
        try:
            self.assertTrue(e2e.only_a_skip_can_finish(
                0, {0: [self.COMBS]}, set()))
        finally:
            e2e.CONTAINER_EXCLUDES = saved

    def test_a_finished_card_expects_nothing(self):
        where = {0: [self.FILING + "1", self.FILING + "2"]}
        self.assertFalse(e2e.only_a_skip_can_finish(0, where, set(where[0])))

    def test_a_solution_location_is_known_by_its_ending(self):
        self.assertEqual("Solution 2", e2e.solution_suffix("X - Solution 2"))
        self.assertEqual("Solution: Stacked",
                         e2e.solution_suffix("Spoons - Solution: Stacked"))
        self.assertEqual("Solution", e2e.solution_suffix("Seed Pods - Solution"))
        self.assertEqual("Solution: Shuffle - Top Left", e2e.solution_suffix(
            "Bookshelf (Seeing Stars) - Solution: Shuffle - Top Left"))
        self.assertIsNone(e2e.solution_suffix("X - Beaten"))
        self.assertIsNone(e2e.solution_suffix("X - Solution zero"))
        self.assertIsNone(e2e.solution_suffix("X - Achievement: Show Off"))
        self.assertFalse(e2e.is_part_location("X - Achievement: Show Off"))

    def test_every_excluded_container_is_still_a_location(self):
        """Generate.py rejects the whole yaml over one unknown name, so a
        container that became notALocation must leave the list."""
        stale = sorted(e2e.CONTAINER_EXCLUDES - part_locations())
        self.assertFalse(stale, f"not locations any more: {stale}")

    def test_the_container_list_comes_from_the_yaml(self):
        """Same source as the gate generates from, so they cannot drift."""
        self.assertEqual(0, len(e2e.CONTAINER_EXCLUDES))

    def test_the_refusal_consults_it(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        self.assertIn("and not only_a_skip_can_finish(", text)


class TestTheLastResortSkip(unittest.TestCase):
    """The one gated Skip the harness is allowed to spend.

    One slot beaten, every other slot ability-gated, and the missing
    ability sitting on the beaten slot's own uncollected locations: a
    closed loop that only a Skip opens. Failing the run for that asks the
    harness to deadlock instead.

    So choose_slot names that case distinctly and the verdict reports
    it rather than failing - while a gated Skip the harness COULD have
    avoided still fails, which is the check worth keeping.
    """

    def test_it_says_last_resort_when_every_candidate_is_gated(self):
        slots, plan, where = world(
            ["A", "B"],
            {"A - S": ["Jigsaw"], "A - Beaten": [],
             "B - S": ["Grids"], "B - Beaten": ["Grids"]})
        slot, why, buy = pick(slots, plan, where,
                              beaten={0}, collected={"A - Beaten"})
        self.assertEqual((0, True), (slot, buy), why)
        self.assertEqual(e2e.LAST_RESORT, why)

    def test_it_prefers_an_unlocked_candidate_and_does_not_say_last_resort(self):
        """With a choice, the gated slot is left alone."""
        slots, plan, where = world(
            ["A", "B", "C"],
            {"A - S": ["Jigsaw"], "A - Beaten": [],
             "B - S": ["Grids"], "B - Beaten": ["Grids"],
             "C - S": [], "C - Beaten": []})
        # C is PARKED - the harness proved it cannot collect what is
        # left there, which is the real shape of a stranded item: the
        # logic says reachable, the harness cannot perform it. Without
        # the park C is simply playable and the skip paths never run.
        slot, why, buy = pick(slots, plan, where, beaten={0, 2},
                              collected={"A - Beaten", "C - Beaten"},
                              barren={2: frozenset()})
        self.assertEqual((2, True), (slot, buy), why)
        self.assertNotEqual(e2e.LAST_RESORT, why)

    def test_the_verdict_excuses_only_the_last_resort(self):
        text = code_only(self.source())
        self.assertIn('if gated and reason != "last-resort"', text)
        self.assertIn('"last-resort" if current in last_resort', text)

    def test_the_last_resort_is_still_reported(self):
        """Excused is not silent. It is the one case where the harness
        buys past a gate, and the report has to say so."""
        self.assertIn("the only alternative was", code_only(self.source()))

    def source(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            return fh.read()


class TestTwoSkipRefusalsThatWereTriedAndReverted(unittest.TestCase):
    """Two refusals that look right and make the run worse.

    Refusing a Skip on `gated` at the spend site, or filtering the stall
    path on gating, both leave the run unable to finish; the reasoning
    behind them is persuasive, so they are guarded here. A Skip spent on a
    gated level is still reported and still fails the verdict: a REPORTED
    problem beats a run that cannot finish.
    """

    def source(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            return fh.read()

    def test_the_spend_site_does_not_refuse_on_gated(self):
        """See TestASurpriseSkipIsRefused.test_the_refusal_does_not_key_on_gated."""
        text = code_only(self.source())
        self.assertIn("refuse = surprise", text)
        self.assertNotIn("refuse = gated or surprise", text)

    def test_the_stall_path_is_not_filtered_on_gating(self):
        """The stall Skip exists FOR beaten slots with uncollected
        locations, and those are uncollected precisely because they are
        ability-gated. Filter them out and there is almost never a
        candidate, so the run never finishes."""
        text = code_only(self.source())
        self.assertIn("stalled = [i for i in sorted(beaten)", text)
        # The GATING filter must stay gone. Filtering on outstanding
        # work is a different thing and is required - a Skip on a card
        # with nothing left grants nothing.
        self.assertNotIn("and not waiting_on_an_ability(i, plan", text)
        self.assertIn("and has_uncollected(i, where, collected)]", text)
        # A PREFERENCE IS FINE, A FILTER IS NOT. The fallback is the
        # whole difference: `unlocked or stalled` can never empty the
        # candidate list, where a filter can.
        self.assertIn("stalled = unlocked or stalled", text)

    def test_the_stall_path_still_offers_a_beaten_unskipped_slot(self):
        """The behaviour both refusals break, asserted on the FUNCTION
        rather than on its source - a source check cannot tell you the
        run stalls."""
        slots, plan, where = world(
            ["A", "B", "C"],
            {"A - S": ["Jigsaw"], "B - S": [], "C - S": ["Grids"]})
        slot, why, buy = pick(slots, plan, where,
                              beaten={0, 1}, idle=3, held=set())
        self.assertTrue(buy, f"the stall path offered nothing: {why}")
        self.assertIn(slot, (0, 1))


class TestASlotBeatenEarlierIsNotAskedAgain(unittest.TestCase):
    """Slots the arrow session beat are read from its transcript.

    The gate runs two launches, and the first - the arrow check - calls
    solve_level and really beats a level. The mod then does NOT re-file
    that level's Beaten location on the next connect, because its ledger
    already has it. That is correct.

    play() marks a slot beaten on a FRESH `beaten:` line, or as restored
    from the earlier session. Guessing the restored slots from the mod's
    "N puzzle(s) beaten" COUNT picks the wrong slots, and the run demands
    a token the real slot can never send.
    """

    def source(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            return fh.read()

    def test_restored_is_not_guessed_from_a_count(self):
        """`set(range(n))` is "the first n slots", which is a different
        claim from "n slots" and is wrong unless slot 0 is one of them."""
        self.assertNotIn("restored = set(range(n))",
                         code_only(self.source()))

    def test_restored_is_read_from_the_earlier_transcript(self):
        text = self.source()
        self.assertIn("for i in beaten_slots(earlier, where):", text)
        self.assertIn("restored.add(i)", text)

    def test_beaten_slots_reads_tokens_rather_than_guessing(self):
        """The helper both cases go through."""
        where = {0: ["Stamps (Randomized) - Beaten", "Stamps (Randomized) - A"],
                 2: ["Clock Cupboard (Cupboards and Drawers) - Beaten"]}
        text = "beaten: Clock Cupboard (Cupboards and Drawers) - Beaten\n"
        self.assertEqual({2}, set(e2e.beaten_slots(text, where)))
        self.assertEqual(set(), set(e2e.beaten_slots("", where)))
        # ONLY the Beaten location counts. Any other location of the
        # slot appearing after "beaten: " must not mark the slot done -
        # the Beaten token is the mod's statement that the PUZZLE is
        # finished, and a part check is not that.
        self.assertEqual(set(), set(e2e.beaten_slots(
            "beaten: Stamps (Randomized) - A\n", where)))

    def test_a_token_for_another_slot_is_not_misattributed(self):
        """Longest-first display matching means one level's name can be a
        prefix of another's; the token must land on its own slot."""
        where = {0: ["Books (Seeing Stars) - Beaten"],
                 1: ["Books Stacked (Seeing Stars) - Beaten"]}
        got = set(e2e.beaten_slots(
            "beaten: Books Stacked (Seeing Stars) - Beaten\n", where))
        self.assertEqual({1}, got)

    def test_every_round_reconciles_against_the_tokens(self):
        """A token can land while a DIFFERENT slot is current - a Skip
        payout, or a revisit that finishes a level nobody asked about.
        Without the reconcile the harness counts one fewer than the mod
        banks.
        """
        text = code_only(self.source())
        self.assertIn("for slot_index, token in beaten_slots(transcript, "
                      "where).items():", text)
        self.assertIn("if slot_index not in beaten:", text)

    def test_play_is_given_the_earlier_transcript(self):
        """A parameter nothing passes is worth nothing."""
        text = self.source()
        self.assertIn('def play(log, plan, earlier=""):', text)
        self.assertIn("play(log, plan, arrow_text)", text)

    def test_the_count_disagreeing_is_reported(self):
        """The mod's count is the only independent check on this. If it
        says 1 and the transcript names 0, the run is about to waste
        rounds on a slot it cannot satisfy and must say so."""
        text = code_only(self.source())
        # THE CONDITION, not the message. Disabling the check leaves the
        # warning string sitting there unreachable, and an assertion on
        # the text alone passes while nothing can ever print it.
        self.assertIn("if n != len(restored):", text)
        self.assertIn("WARNING: the mod carried", text)

    def test_the_downgrade_still_consults_restored(self):
        """The mod's word stays final for every slot NOT carried in."""
        self.assertIn('if done and "beaten:" not in (chunk + tail) '
                      'and current not in restored:', self.source())


class TestTheGateLaunchesTheGameTwice(unittest.TestCase):
    """The one gate assertion that is about the HARNESS, not the game.

    "two game launches, no more" counts
    "A Little To The Left Archipelago loaded" in the whole transcript and
    expects exactly two: the arrow session and the main run. An extra
    launch means the game restarted itself - Steam relaunching it, or a
    crash - and that reads as a mod fault when it is a rig fault.

    It needs no game: there is exactly ONE place that starts the exe, so
    the claim reduces to how many times that place is called.
    """

    def source(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            return fh.read()

    def test_there_is_exactly_one_place_that_starts_the_game(self):
        """Another Popen would make the count unverifiable from here,
        and would also be a second thing to keep in step with
        ensure_no_steam_relaunch."""
        text = code_only(self.source())
        self.assertEqual(1, text.count("subprocess.Popen([EXE]"))

    def test_the_launcher_is_called_exactly_twice(self):
        """Once by check_arrow, once by play. --quick skips the arrow
        session and its assertion expects one, which is why the count
        lives in the assertion rather than being hard-coded here."""
        import ast
        tree = ast.parse(self.source())
        calls = [n for n in ast.walk(tree)
                 if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name)
                 and n.func.id == "launch_and_connect"]
        self.assertEqual(2, len(calls),
                         f"{len(calls)} call(s) to launch_and_connect - the "
                         f"gate expects the game to start exactly twice")

    def test_every_launch_guards_against_steam_restarting_it(self):
        """A Steam relaunch is the thing that makes the count wrong, and
        it is silent: the game reopens and the harness sees a third
        'loaded' line it did not ask for. The one Popen of the game in
        release_e2e is launch_game's."""
        text = code_only(self.source())
        launcher = text[text.index("def launch_game"):]
        launcher = launcher[:launcher.index("subprocess.Popen([EXE]")]
        self.assertIn("ensure_no_steam_relaunch()", launcher)
        gate = text[text.index("def launch_and_connect"):]
        self.assertIn("launch_game()", gate[:gate.index("return log.wait")])

    def test_every_launch_is_muted(self):
        """Every launch_game launch is muted (the session mute, straight
        after the launch), and no tool spells `subprocess.Popen([e2e.EXE]`.
        A tool that imports EXE from harness_env and starts it itself is
        not seen by this scan."""
        text = code_only(self.source())
        launcher = text[text.index("def launch_game"):]
        launcher = launcher[:launcher.index("return proc")]
        self.assertIn('dev("mute")', launcher)
        tools = os.path.dirname(os.path.abspath(__file__))
        for name in os.listdir(tools):
            if not name.endswith(".py") or name in ("release_e2e.py", "test_scheduler.py"):
                continue
            with open(os.path.join(tools, name), encoding="utf-8") as fh:
                self.assertNotIn("subprocess.Popen([e2e.EXE]", fh.read(), name)


class TestTheArrowSessionsLogIsKept(unittest.TestCase):
    """Every launch deletes LogOutput.log first (Log.before_launch), and the
    full gate launches twice, so the arrow session's log is kept before the
    main run launches or it is lost."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.saved = (e2e.LOG, e2e.KEPT_LOGS)
        e2e.LOG = os.path.join(self.dir, "LogOutput.log")
        e2e.KEPT_LOGS = os.path.join(self.dir, "kept")

    def tearDown(self):
        import shutil
        e2e.LOG, e2e.KEPT_LOGS = self.saved
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write_log(self, text):
        with open(e2e.LOG, "w", encoding="utf-8") as f:
            f.write(text)

    def test_the_copy_is_named_by_the_clock_and_the_tag(self):
        self._write_log("[Info] navigation: replay Next\n")
        kept = e2e.keep_log("arrow")
        self.assertRegex(os.path.basename(kept), r"^e2e-\d{8}-\d{6}-arrow\.log$")
        with open(kept, encoding="utf-8") as f:
            self.assertEqual("[Info] navigation: replay Next\n", f.read())

    def test_no_tag_keeps_the_old_name(self):
        """The end-of-run copy keeps the name older kept logs already use."""
        self._write_log("x\n")
        self.assertRegex(os.path.basename(e2e.keep_log()),
                         r"^e2e-\d{8}-\d{6}\.log$")

    def test_a_missing_log_is_reported_not_raised(self):
        """It runs in a finally and between sessions; it must never be the
        thing that ends a gate."""
        self.assertIsNone(e2e.keep_log("arrow"))

    def test_main_keeps_the_arrow_log_before_play_launches(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        body = text[text.index("def main():"):text.index("def main_restoring")]
        arrow = body.index("check_arrow(log, plan)")
        only_arrow_return = body.index("return 0 if all(ok for _, ok in "
                                       "arrow_results)")
        kept = body.index('keep_log("arrow")')
        launch = body.index("play(log, plan, arrow_text)")
        self.assertLess(arrow, only_arrow_return)
        self.assertLess(only_arrow_return, kept,
                        "--only-arrow already keeps it in main_restoring")
        self.assertLess(kept, launch,
                        "play() deletes the log when it launches the game")


class TestTheGateWarnsWhenTheGameWasPaused(unittest.TestCase):
    """A paused game holds every gameplay event, so the gate warns when it
    finds the game paused while solving; it does not fail.

    A pause alone is not the warning: going to the title pauses the game on
    its own and boot undoes it. What holds events is solving while paused,
    so that is what is reported."""

    DEV = "[Info   :ALTTL Dev Tools] "

    def lines(self, *bodies):
        return "".join(self.DEV + b + "\n" for b in bodies)

    def test_a_solve_sent_while_paused_is_reported(self):
        text = self.lines("game: Pause(True) -> Paused=True timeScale=0",
                          "command: solve:1")
        found = e2e.pause_warnings(text)
        self.assertEqual(1, len(found))
        self.assertIn("solve:1", found[0])
        self.assertIn("Paused=True", found[0])

    def test_a_title_pause_that_boot_undid_is_not(self):
        """Real lines from a kept replay log."""
        text = self.lines(
            "command: menu:title",
            "game: Pause(True) -> Paused=True timeScale=0",
            "time: timeScale changed 1 -> 0 | Paused=True timeScale=0",
            "command: boot:1226",
            "boot: the game was paused (Paused=True timeScale=0)",
            "game: Pause(False) -> Paused=False timeScale=1",
            "boot: unpaused it -> Paused=False timeScale=1",
            "command: solve:1")
        self.assertEqual([], e2e.pause_warnings(text))

    def test_a_clock_stopped_mid_level_is_reported(self):
        text = self.lines(
            "game: Pause(False) -> Paused=False timeScale=1",
            "command: solve:0",
            "time: timeScale changed 1 -> 0 | Paused=True timeScale=0",
            "command: solve:1", "command: solve:2")
        self.assertEqual(2, len(e2e.pause_warnings(text)))

    def test_a_clock_set_to_zero_without_a_pause_is_reported(self):
        """Whether the clock alone holds events is not measured; warn."""
        text = self.lines(
            "time: timeScale changed 1 -> 0 | Paused=False timeScale=0",
            "command: solve:3")
        self.assertEqual(1, len(e2e.pause_warnings(text)))

    def test_it_is_a_warning_not_a_failed_check(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        body = text[text.index("def main():"):text.index("def keep_log")]
        self.assertEqual(2, body.count("report_pauses("),
                         "--only-arrow and the full run both report")
        for line in body.splitlines():
            if "results.append(" in line or "arrow_results" in line:
                self.assertNotIn("pause", line.replace("pause menu Exit", ""))


class TestTheDocsDoNotLie(unittest.TestCase):
    """check-docs.py cannot catch a comment that is merely wrong."""

    def source(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            return fh.read()

    def test_nothing_shortens_the_run(self):
        """PUZZLES is assigned once, at module level, and never again.

        No mode (--quick included) shortens the run; the gate stays at 15
        puzzles. This asserts the fact rather than banning wrong wording
        in the prose.
        """
        import ast
        tree = ast.parse(self.source())
        at_module = [n for n in tree.body if isinstance(n, ast.Assign)
                     for t in n.targets
                     if isinstance(t, ast.Name) and t.id == "PUZZLES"]
        self.assertEqual(1, len(at_module), "PUZZLES is set more than once")

        inside = [fn.name for fn in ast.walk(tree)
                  if isinstance(fn, ast.FunctionDef)
                  for n in ast.walk(fn) if isinstance(n, ast.Assign)
                  for t in n.targets
                  if isinstance(t, ast.Name) and t.id == "PUZZLES"]
        self.assertEqual([], inside,
                         f"{inside} reassigns PUZZLES - a mode that really "
                         f"did shorten the run would change what the "
                         f"end-of-run assertions mean")
        self.assertEqual(15, e2e.PUZZLES)

    def test_predict_gate_counts_every_check_the_full_gate_reports(self):
        """predict_gate says "the other N need the game" out of GATE_CHECKS,
        which must be the full gate's count: one results.append per check
        in main()."""
        import ast
        import importlib.util
        main = next(n for n in ast.parse(self.source()).body
                    if isinstance(n, ast.FunctionDef) and n.name == "main")
        appends = [n for n in ast.walk(main)
                   if isinstance(n, ast.Call)
                   and isinstance(n.func, ast.Attribute)
                   and n.func.attr == "append"
                   and isinstance(n.func.value, ast.Name)
                   and n.func.value.id == "results"]
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "predict_gate.py")
        spec = importlib.util.spec_from_file_location("predict_gate", path)
        predict = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(predict)
        self.assertEqual(len(appends), predict.GATE_CHECKS)

    def test_predict_gate_lists_every_check_it_cannot_predict(self):
        """predict()'s gate rows plus UNPREDICTED are every gate check, so
        "the other N need the game" is the real N."""
        import ast
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "predict_gate.py")
        spec = importlib.util.spec_from_file_location("predict_gate", path)
        predict = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(predict)
        with open(path, encoding="utf-8") as f:
            fn = next(n for n in ast.parse(f.read()).body
                      if isinstance(n, ast.FunctionDef) and n.name == "predict")
        rows = next(n for n in ast.walk(fn) if isinstance(n, ast.Return)).value.elts[1].elts
        gate_rows = [r for r in rows
                     if not (isinstance(r.elts[0], ast.Name)
                             and r.elts[0].id == "NOT_A_GATE_CHECK")]
        self.assertEqual(len(rows) - 1, len(gate_rows))
        self.assertEqual(predict.GATE_CHECKS,
                         len(gate_rows) + len(predict.UNPREDICTED))

    def test_the_quick_flag_admits_it_is_still_a_full_length_run(self):
        """The help is what someone reads before starting a full-length run."""
        self.assertIn("Still fifteen puzzles", self.source())


class TestTheHistoryCheckReadsWholeComments(unittest.TestCase):
    """check-docs.py matches a phrase that wraps across comment lines."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "check-docs.py")
        spec = importlib.util.spec_from_file_location("check_docs", path)
        cls.docs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.docs)

    def hits(self, text, reader):
        return [(n, what) for n, what, _ in self.docs.history_hits(text, reader)]

    def test_a_wrapped_cs_phrase_is_caught_on_its_first_line(self):
        text = ("int a;\n"
                "/// The bound used\n"
                "/// to be 6.5.\n"
                "int b;\n")
        self.assertEqual([(2, "past-tense history")],
                         self.hits(text, self.docs._cs_comments))

    def test_a_wrapped_python_comment_and_docstring_are_caught(self):
        text = ('"""Keeps every seed\n'
                'in flight working."""\n'
                "x = 1  # it used\n"
                "# to be pinned\n")
        self.assertEqual([(1, "the retired frozen-id rule"),
                          (3, "past-tense history")],
                         self.hits(text, self.docs._py_comments))

    def test_a_cs_block_comment_is_read_to_its_end(self):
        text = "/* first line\n   seeds in\n   flight */\nint a;\n"
        self.assertEqual([(2, "the retired frozen-id rule")],
                         self.hits(text, self.docs._cs_comments))

    def test_comments_split_by_code_are_not_joined(self):
        text = "// counts what is used\nint a;\n// to draw the strip\n"
        self.assertEqual([], self.hits(text, self.docs._cs_comments))

    def test_be_used_to_is_allowed_across_a_wrap(self):
        text = "# the list can be\n# used to pick a slot\n"
        self.assertEqual([], self.hits(text, self.docs._shell_comments))


class TestProbeSlotsReadsTheSeedMakeSeedWrites(unittest.TestCase):
    """probe-slots' default seed folders are make-seed's, base and --dlc.

    The gate writes out-e2e in both modes, so out-e2e holds whichever seed
    the last gate ran; a base probe reading it can be handed a DLC seed.
    """

    def test_the_defaults_are_make_seeds_folders(self):
        import ast
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "probe-slots.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        seed_dirs = next(ast.literal_eval(n.value) for n in tree.body
                         if isinstance(n, ast.Assign)
                         and any(getattr(t, "id", "") == "SEED_DIRS"
                                 for t in n.targets))
        with open(os.path.join(here, "make-seed.py"), encoding="utf-8") as fh:
            make_seed = fh.read()
        self.assertIn('tag = tag or ("dlc" if dlc else "base")', make_seed)
        self.assertIn('f"out-{tag}"', make_seed)
        self.assertEqual({True: "out-dlc", False: "out-base"}, seed_dirs)


class TestTheConfigWritersKeepThePlayersSettings(unittest.TestCase):
    """write_config sets its keys and keeps every other line of the config.

    Overwriting the whole file wipes [Display] WindowSize, and the next
    launch comes up at 4K. Run against a copy of the real installed config,
    not a made-up one, since that file's shape is the point.
    """

    def setUp(self):
        import shutil
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "droha.alttl.archipelago.cfg")
        if os.path.isfile(e2e.MOD_CONFIG):
            shutil.copyfile(e2e.MOD_CONFIG, self.path)
        else:
            with open(self.path, "w", encoding="utf-8") as f:
                f.write("[Display]\nWindowSize = 1920x1080\n")
        self.saved = e2e.MOD_CONFIG
        e2e.MOD_CONFIG = self.path

    def tearDown(self):
        import shutil
        e2e.MOD_CONFIG = self.saved
        shutil.rmtree(self.dir, ignore_errors=True)

    def _lines(self):
        with open(self.path, encoding="utf-8") as f:
            return f.read().splitlines()

    def test_a_chosen_size_survives(self):
        e2e.set_cfg_keys(self.path, "Display", {"WindowSize": "1920x1080"})
        e2e.write_config()
        self.assertEqual("1920x1080",
                         e2e.cfg_value(self.path, "Display", "WindowSize"))
        self.assertEqual("localhost", e2e.cfg_value(self.path, "Server", "Host"))
        self.assertEqual(str(e2e.PORT),
                         e2e.cfg_value(self.path, "Server", "Port"))

    def test_no_size_means_720p_never_4k(self):
        e2e.set_cfg_keys(self.path, "Display", {"WindowSize": ""})
        e2e.write_config()
        self.assertEqual("1280x720",
                         e2e.cfg_value(self.path, "Display", "WindowSize"))

    def test_every_other_line_is_kept(self):
        before = [l for l in self._lines()
                  if l.strip() and "=" not in l or l.lstrip().startswith("#")]
        e2e.write_config()
        after = self._lines()
        for line in before:
            self.assertIn(line, after)

    def test_a_missing_file_is_created(self):
        os.remove(self.path)
        e2e.write_config()
        self.assertEqual("true",
                         e2e.cfg_value(self.path, "Server", "AutoConnect"))
        self.assertEqual("1280x720",
                         e2e.cfg_value(self.path, "Display", "WindowSize"))


class TestABootWaitsForTheLevelItBooted(unittest.TestCase):
    """After a Skip, the torn-down level is still the active one for a
    moment; taking it for the booted level judges it before its
    controllers register. The lines are a real gate log's."""

    STALE = ("[Info   :ALTTL Dev Tools] state: gameState=Gameplay_GameState "
             "activeLevel=DLC2 Corn index=1203 seed=-1 solutionCount=4 found=0 "
             "solved=False unlocked=True loaded=False transitioning=False "
             "level=null")
    UP = ("[Info   :ALTTL Dev Tools] state: gameState=Gameplay_GameState "
          "activeLevel=DLC1 Game Pieces index=1117 seed=-1 solutionCount=1 "
          "found=0 solved=False unlocked=True loaded=True transitioning=False "
          "level=present")

    def test_the_level_torn_down_is_not_the_one_booted(self):
        self.assertFalse(e2e.level_is_up(self.STALE, 1126))

    def test_the_booted_level_loaded_is_up(self):
        self.assertTrue(e2e.level_is_up(self.UP, 1117))

    def test_the_same_index_is_not_up_until_it_has_loaded(self):
        self.assertFalse(e2e.level_is_up(self.STALE, 1203))

    def test_another_level_loaded_is_not_the_one_booted(self):
        self.assertFalse(e2e.level_is_up(self.UP, 1126))


class TestARunNeverGoesToTheDailyPage(unittest.TestCase):
    """A player cannot open the game's Daily Tidy page in a run, so a visit
    there (and the daily guard's rescue) is counted. Lines from a real
    gate log."""

    VISIT = ("[Message:     Unity] SetGameState: DailyTidy_GameState\n"
             "[Info   :ALTTL Dev Tools] game: Pause(False) -> Paused=False timeScale=1\n"
             "[Info   :A Little To The Left Archipelago] daily guard: opening slot 1 instead\n"
             "[Message:     Unity] SetGameState: Gameplay_GameState\n")
    CLEAN = ("[Info   :A Little To The Left Archipelago] navigation: next -> slot 4 (level 29)\n"
             "[Message:     Unity] SetGameState: Gameplay_GameState\n")

    def test_a_visit_and_its_rescue_are_counted(self):
        self.assertEqual((1, 1), e2e.daily_page_visits(self.VISIT))

    def test_a_run_that_moves_on_by_itself_counts_none(self):
        self.assertEqual((0, 0), e2e.daily_page_visits(self.CLEAN))

    def test_a_warned_rescue_is_counted_too(self):
        loud = self.VISIT.replace("daily guard: opening slot 1 instead",
                                  "daily guard: the game reached the Daily page anyway - opening slot 1")
        self.assertEqual((1, 1), e2e.daily_page_visits(loud))


class TestNoPuzzleOpensUnderThePostLevelScreen(unittest.TestCase):
    """A puzzle that loads while the game is still in RetryUI_GameState has
    the panel up over it; that is named even when the harness happens to
    recover. Lines from real gate logs."""

    UNDER = ("[Info   :ALTTL Dev Tools] 14:19:29  LevelSkipped  id=DLC2 Cupcakes  index=1236  "
             "solutionCount=3  found=1  seed=-1\n"
             "[Message:     Unity] SetGameState: RetryUI_GameState\n"
             "[Info   :A Little To The Left Archipelago] daily decision: DLC2 Cupcakes leaves as "
             "a run puzzle, not a daily\n"
             "[Info   :A Little To The Left Archipelago] checks: now playing slot 7\n"
             "[Message:     Unity] Initialized Level: DLC2 Water Glasses\n")
    MOVED_ON = ("[Message:     Unity] SetGameState: RetryUI_GameState\n"
                "[Info   :A Little To The Left Archipelago] retry panel: slot 4 has nothing left "
                "to find - moving on without the panel\n"
                "[Info   :A Little To The Left Archipelago] navigation: post-level Continue, "
                "letting the game advance\n"
                "[Message:     Unity] SetGameState: Gameplay_GameState\n"
                "[Message:     Unity] Initialized Level: Seed Pods\n")

    def test_a_puzzle_loaded_under_the_panel_is_named(self):
        self.assertEqual(["DLC2 Water Glasses"], e2e.opened_under_the_panel(self.UNDER))

    def test_a_panel_left_first_is_fine(self):
        self.assertEqual([], e2e.opened_under_the_panel(self.MOVED_ON))

    def test_the_straight_on_route_never_enters_the_panel(self):
        straight = ("[Info   :ALTTL Dev Tools] 14:38:52  LevelSkipped  id=DLC2 Cupcakes\n"
                    "[Info   :A Little To The Left Archipelago] daily decision: DLC2 Cupcakes "
                    "leaves as a run puzzle, not a daily\n"
                    "[Message:     Unity] Initialized Level: DLC2 Canapes\n")
        self.assertEqual([], e2e.opened_under_the_panel(straight))


class TestTheGateTakesOnlyThePlayersRoutes(unittest.TestCase):
    """The gate's own visits move only the way a player can (release_e2e
    "the player's own routes"). A post-level button pressed after the mod
    has moved on (replayselect) can build the track twice or leave it
    drawn over the title."""

    SHORTCUTS = ("boot_level(", "to_title(", 'dev("menu:', 'dev("replayselect',
                 'dev("skip"', 'dev("next"', "clickcard:", 'dev(f"boot:')

    def body(self, name):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        start = text.index(f"def {name}(")
        return text[start:text.index("\ndef ", start + 1)]

    def test_the_visits_take_no_shortcut(self):
        for name in ("play", "check_arrow", "to_track", "open_slot"):
            body = self.body(name)
            for shortcut in self.SHORTCUTS:
                self.assertNotIn(shortcut, body, f"{name} uses {shortcut}")

    def test_a_finished_level_waits_for_its_screen_before_leaving(self):
        body = self.body("to_track")
        self.assertLess(body.index("settle_post_level(log)"), body.index("press(log, step"))

    # The pause menu can be up while the state still reads Gameplay (a
    # player's Esc enters Menu_GameState); the route must press Levels, not
    # send `pause` again. Lines from a real gate log.
    DEV = "[Info   :ALTTL Dev Tools] "
    PAUSED = "\n".join([
        DEV + "state: gameState=Gameplay_GameState activeLevel=Spice Jars index=26 "
              "seed=1631970993 solutionCount=2 found=0 solved=False unlocked=True "
              "loaded=True transitioning=False level=present menu=Main Menu",
        DEV + "menus: in Spice Jars archived=False type=Puzzle state=Gameplay_GameState",
        DEV + "  [0] TitleMenu object=Title Menu active=False alpha=0.0",
        DEV + "  [1] MainMenu object=Main Menu active=True alpha=1.0",
        DEV + "  [2] LevelSelect object=Level Select active=False alpha=0.0",
    ])

    def test_the_pause_menu_is_left_by_its_levels_button(self):
        state, menus = e2e.parse_menu_state(self.PAUSED)
        self.assertEqual("Levels Button", e2e.route_step(state, menus))

    def test_a_running_level_is_paused_first(self):
        playing = self.PAUSED.replace(" menu=Main Menu", "").replace(
            "MainMenu object=Main Menu active=True alpha=1.0",
            "MainMenu object=Main Menu active=False alpha=0.0")
        state, menus = e2e.parse_menu_state(playing)
        self.assertEqual("pause", e2e.route_step(state, menus))

    def test_the_retry_panel_is_left_by_its_menu_button(self):
        self.assertEqual("Menu Button", e2e.route_step("RetryUI_GameState", ["RetryMenu"]))
        self.assertEqual("wait", e2e.route_step("RetryUI_GameState", []))
        self.assertEqual("Levels Button", e2e.route_step("Title_GameState", ["TitleMenu"]))
        self.assertEqual("track", e2e.route_step("Levels_GameState", ["LevelSelect"]))

    def test_a_card_is_found_by_its_level_and_instance(self):
        slots = [(1209, "DLC2 Water Glasses"), (1216, "DLC2 Math Set"),
                 (1209, "DLC2 Water Glasses")]
        # Track items carry the chapter headers too, so a slot is not its position.
        items = [(0, "DLC2 Water Glasses"), (1, "01__Chapter_HomeSweetHome"),
                 (2, "DLC2 Math Set"), (3, "DLC2 Water Glasses"), (4, "DLC2 Credits")]
        self.assertEqual(0, e2e.card_position(items, slots, 0))
        self.assertEqual(2, e2e.card_position(items, slots, 1))
        self.assertEqual(3, e2e.card_position(items, slots, 2))
        self.assertIsNone(e2e.card_position(items[:2], slots, 1))


class TestTheUnwindWaitsForTheCompletionScreen(unittest.TestCase):
    """The retry panel takes about four seconds to come in after a
    completion; navigating before it lands opens the track, then the panel
    takes the state back and leaves no Close button. The lines are the
    game's own, read after a completion on DLC2 Bells."""

    DEV = "[Info   :ALTTL Dev Tools] "
    SOLVED = DEV + ("state: gameState=Gameplay_GameState activeLevel=DLC2 Bells "
                    "index=1222 seed=-1 solutionCount=3 found=1 solved=True "
                    "unlocked=True loaded=True transitioning=False level=present")
    RETRY = SOLVED.replace("Gameplay_GameState", "RetryUI_GameState")
    PANEL_UP = DEV + "  [9] RetryMenu object=Retry Menu active=True alpha=1.0"
    PANEL_DOWN = DEV + "  [9] RetryMenu object=Retry Menu active=False alpha=0.0"
    NEXT_UP = TestABootWaitsForTheLevelItBooted.UP
    TORN_DOWN = TestABootWaitsForTheLevelItBooted.STALE
    TITLE = DEV + ("state: gameState=Title_GameState activeLevel=none index=- "
                   "seed=- solutionCount=- found=- solved=- unlocked=- loaded=- "
                   "transitioning=- level=null")

    def test_the_finished_level_still_up_is_coming(self):
        # A panel left from the level before counts for nothing yet.
        self.assertEqual("coming", e2e.post_level_phase(self.SOLVED, self.PANEL_UP))

    def test_the_retry_state_without_its_panel_is_coming(self):
        self.assertEqual("coming", e2e.post_level_phase(self.RETRY, self.PANEL_DOWN))

    def test_the_retry_panel_shown_is_the_panel(self):
        self.assertEqual("panel", e2e.post_level_phase(self.RETRY, self.PANEL_UP))

    def test_a_next_level_still_loading_is_coming(self):
        self.assertEqual("coming", e2e.post_level_phase(self.TORN_DOWN, ""))

    def test_a_next_level_loaded_or_the_title_has_moved(self):
        self.assertEqual("moved", e2e.post_level_phase(self.NEXT_UP, ""))
        self.assertEqual("moved", e2e.post_level_phase(self.TITLE, ""))

    def test_to_title_waits_before_it_navigates(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        body = text[text.index("def to_title(log):"):]
        body = body[:body.index("\ndef ")]
        self.assertIn("settle_post_level(log)", body)
        self.assertLess(body.index("settle_post_level(log)"),
                        body.index('dev("replayselect"'))

    def test_the_credits_wait_before_they_navigate(self):
        """The last puzzle's Beaten token unlocks the credits while its
        completion screen is still coming; navigating at once lets the
        mod's own move-on ("next -> slot N") land on top of the credits
        click, and the credits and goal never come."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        start = text.index('say(6, "playing the credits')
        body = text[start:text.index('dev(f"clicktrack:{position}"', start)]
        self.assertIn("settle_post_level(log)", body)
        self.assertLess(body.index("settle_post_level(log)"),
                        body.index("to_track(log)"))



class TestARelaunchMidSolveIsNotACompletion(unittest.TestCase):
    """A level can relaunch mid-solve (DLC1 Trophy Cabinet after its first
    forced controller); the next force answers "no level running", which
    is not a completion."""

    # Real lines from a gate log.
    FIRST = ("[Info   :ALTTL Dev Tools] solve: forcing Items Placements Draggables solved\n"
             "[Info   :A Little To The Left Archipelago] check: Trophy Cabinet (Cupboards and Drawers) - Items Placements\n"
             "[Info   :A Little To The Left Archipelago] received item: Hint Page\n"
             "[Info   :A Little To The Left Archipelago] checks: now playing slot 10\n"
             "[Info   :A Little To The Left Archipelago] track: slot 10 DLC1 Trophy Cabinet launching with seed 670428589, forceReload\n")
    SECOND = "[Warning:ALTTL Dev Tools] solve: no level running\n"

    def test_no_level_running_without_a_completion_is_gone(self):
        self.assertEqual("gone", e2e.solve_outcome(self.SECOND, self.FIRST + self.SECOND))

    def test_a_completion_in_the_visit_still_counts(self):
        done = ("[Info   :ALTTL Dev Tools] 02:03:19  LevelComplete  id=DLC1 Trophy "
                "Cabinet  index=1125  solutionCount=1  found=0  seed=-1\n")
        self.assertEqual("complete", e2e.solve_outcome(self.SECOND, self.FIRST + done + self.SECOND))
        self.assertIsNone(e2e.solve_outcome(
            "[Info   :ALTTL Dev Tools] 02:03:19  LevelCompleteEarly  id=X\n", self.FIRST))

    def test_a_cat_trap_is_still_a_trap(self):
        chunk = "[Info   :A Little To The Left Archipelago] trap: 1 cat(s) reset the puzzle\n"
        self.assertEqual("trapped", e2e.solve_outcome(chunk, chunk))

    def test_solve_level_refunds_the_pass_and_waits(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        body = text.split("def solve_level(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("solve_outcome(chunk, text)", body)
        self.assertIn("if (trapped or gone) and refunds < MAX_REFUNDS:", body)
        self.assertIn("loaded_level(log, seconds=20)", body)


class TestTheGateExpectsEveryFeatureTheModPatches(unittest.TestCase):
    """EXPECTED_FEATURES is read from Plugin.cs's patch table, so it cannot
    go stale the way a hand-kept list does."""

    def test_it_reads_the_whole_table(self):
        features = e2e.EXPECTED_FEATURES
        # An empty read would make patch_problem pass without checking
        # anything, so the read itself is pinned to the table's shape.
        self.assertGreaterEqual(len(features), 14, features)
        for name in ("save redirect", "track", "retry panel", "cursor guard"):
            self.assertIn(name, features)

    def test_a_missing_feature_is_reported(self):
        live = ", ".join(f for f in e2e.EXPECTED_FEATURES if f != "cursor guard")
        text = ("[Info   :A Little To The Left Archipelago] features live: "
                + live + "\n")
        self.assertEqual("features never installed: cursor guard",
                         e2e.patch_problem(text))


class TestThePlanFilesTheEndingForcingMakes(unittest.TestCase):
    """Fixed endings: forcing makes one arrangement and the mod
    files the ending the reported id names (CheckRouter.ForEnding). The
    paper plan collects that ending and leaves every other to a Skip."""

    SPOONS = {"Spoons - Solution: Size (Elastic)": ["Ordering"],
              "Spoons - Solution: Stacked": ["Stacking"],
              "Spoons - Beaten": ["Ordering", "Stacking"]}

    def spoons(self):
        plan = {"slots": [(24, "Spoons")], "boundaries": [1],
                "requirements": dict(self.SPOONS)}
        return plan["slots"], plan, e2e.locations_for_slots(plan)

    def run_spoons(self, starting, placements=None, rounds=1):
        slots, plan, where = self.spoons()
        final = {}
        e2e.paper_run(slots, plan, where, placements or {}, starting=starting,
                      production=True, rounds=rounds, final=final,
                      stop_when_all_beaten=False,
                      unreachable=e2e.harness_cannot_force(plan, where))
        return final["collected"]

    def test_the_ending_forcing_files_is_listed_first(self):
        # Stacked registers first, and the gate logs report Stacked_0.
        _slots, plan, where = self.spoons()
        self.assertEqual("Spoons - Solution: Stacked", e2e.forced_solution(0, where))
        self.assertEqual({"Spoons - Solution: Size (Elastic)"},
                         e2e.alternate_solutions(0, where))
        cannot = e2e.harness_cannot_force(plan, where)
        self.assertIn("Spoons - Solution: Size (Elastic)", cannot)
        self.assertNotIn("Spoons - Solution: Stacked", cannot)
        self.assertTrue(e2e.only_a_skip_can_finish(
            0, where, {"Spoons - Solution: Stacked"}))

    def test_forcing_with_everything_files_the_logged_ending(self):
        self.assertEqual({"Spoons - Solution: Stacked", "Spoons - Beaten"},
                         self.run_spoons(["Ordering", "Stacking"]))

    def test_forcing_without_stacking_finishes_on_size(self):
        """Stacked is refused, Size is forced and finishes the level; the
        game banks the Beaten token."""
        self.assertEqual({"Spoons - Solution: Size (Elastic)", "Spoons - Beaten"},
                         self.run_spoons(["Ordering"]))

    def test_a_revisit_never_files_the_ending_nobody_found(self):
        collected = self.run_spoons(
            ["Ordering"], {"Spoons - Solution: Size (Elastic)": "Stacking"}, rounds=3)
        self.assertNotIn("Spoons - Solution: Stacked", collected)

    def test_a_recorded_id_names_its_ending(self):
        self.assertEqual("Solution: Sorting (Type & Size) 1",
                         e2e.forced_ending_all_open("DLC2 Water Glasses"))

    def test_an_id_the_table_does_not_know_files_the_first_ending(self):
        # The gate logs recorded Distributables_-1, which no ending names.
        self.assertEqual("Solution: Distributables 1",
                         e2e.forced_ending_all_open("DLC2 Pizza"))

    def test_a_generated_puzzle_files_its_first_ending(self):
        # Fixed by position like any other (Pencils: Ordered_0, Ordered_1).
        self.assertEqual("Solution: Ordered 1", e2e.forced_ending_all_open("Pencils (Randomized)"))
        self.assertEqual("Solution: Shuffle 1", e2e.forced_ending_all_open("Books (Randomized)"))

    def test_an_ending_can_answer_to_either_of_two_ids(self):
        """Books (Randomized)'s second solution is Draggables_0 on a
        symmetric seed and Shuffle_1 on the rest (gensweep:40:995)."""
        self.assertEqual(["Shuffle_1", "Draggables_0"], e2e.ending_ids("Shuffle_1|Draggables_0"))
        self.assertEqual(["Stacked_0"], e2e.ending_ids("Stacked_0"))
        self.assertEqual([], e2e.ending_ids(None))

    def test_cupcakes_finishes_on_colors_after_the_slow_candles(self):
        self.assertEqual("Colors", e2e.finishing_group("DLC2 Cupcakes", ["Candles", "Colors"]))
        self.assertEqual("Solution: Colors", e2e.forced_ending_all_open("DLC2 Cupcakes"))

    def test_every_logged_forced_ending_is_the_predicted_one(self):
        """fixtures/forced-endings.tsv against the prediction with every
        group open, which is how those gates forced them."""
        e2e._load_names()
        for level_id, solution_id in e2e.FORCED_ENDINGS.items():
            endings = (e2e._NAMES["levels"].get(level_id) or {}).get("endings") or []
            named = next((e["location"] for e in endings if solution_id in e2e.ending_ids(e["id"])), None)
            if named is not None:
                with self.subTest(level=level_id):
                    self.assertEqual(named, e2e.forced_ending_all_open(level_id))
        self.assertGreater(len(e2e.FORCED_ENDINGS), 50)

    def test_the_ending_forcing_misses_needs_a_skip(self):
        need, have = e2e.skip_shortfall(
            {"Spoons": "Spoons"}, [],
            [("Spoons - Solution: Size (Elastic)", "Symmetry"),
             ("Spoons - Solution: Stacked", "Skip")], {"Symmetry"})
        self.assertEqual((1, 1), (need, have))


class TestTheTupperwareDuplicateKeysFailARun(unittest.TestCase):
    """TupperwareNesting's "has already been added. Key: Stack 1 / Stack 2 /
    Tray" comes from forcing a phase's controller before the phase has
    finished arriving. solve_level waits for the phase (PHASE_SETTLE), so
    the error is a failure, not an allowlisted known error."""

    LINES = (
        "[Info   :ALTTL Dev Tools] solve: forcing Tray solved\n"
        "[Error  :     Unity] ArgumentException: An item with the same key has "
        "already been added. Key: Stack 1 (StackablesZ)\n"
        "[Error  :     Unity] ArgumentException: An item with the same key has "
        "already been added. Key: Stack 2 (StackablesZ)\n"
        "[Error  :     Unity] ArgumentException: An item with the same key has "
        "already been added. Key: Tray (Draggables)\n")

    def test_they_are_not_explained(self):
        errors = e2e.error_census(self.LINES)
        self.assertEqual(3, len(errors))
        self.assertEqual(3, len(e2e.unexplained(errors)))

    def test_another_duplicate_key_is_not(self):
        # A DraggablesOrdered duplicate key is a real bug: a failure.
        line = ("[Error  :     Unity] ArgumentException: An item with the same key "
                "has already been added. Key: Targets (UnityEngine.GameObject)\n")
        self.assertEqual(1, len(e2e.unexplained(e2e.error_census(line))))



class TestTheSkipTooltipHandlerErrorIsKnown(unittest.TestCase):
    """The game's SkipTooltip.ControllerChanged throws when an input device
    changes during the gate's menu changes, as input reaching the game
    window can do, right after the game leaves play for the title. The
    likely cause is a moment with no active menu, between one menu and the
    next; every route to the title leaves a menu active once it lands
    (DevTools state menu=).
    Rewired's message is the same for every handler, so the census names the
    frame that threw and only that frame is known."""

    BLOCK = (
        "[Info   :ALTTL Dev Tools] menu: title\n"
        "[Error  :     Unity] [ERROR] An exception occurred inside an event handler or callback.\n"
        "Source: Last active controller changed event callback\n"
        "\n"
        "This happens if your event handler/callback code throws an exception.\n"
        "\n"
        "Exception:\n"
        "System.NullReferenceException: Object reference not set to an instance of an object.\n"
        "  at SkipTooltip.ControllerChanged (GameEventManager+GameEventData details) [0x00000] in <0>:0 \n"
        "  at UnityEngine.Events.UnityAction`1[T0].Invoke (T0 arg0) [0x00000] in <0>:0 \n")

    def test_the_census_names_the_frame_that_threw(self):
        errors = e2e.error_census(self.BLOCK)
        self.assertEqual(1, len(errors))
        self.assertIn("SkipTooltip.ControllerChanged", errors[0][0])

    def test_it_is_explained(self):
        self.assertEqual([], e2e.unexplained(e2e.error_census(self.BLOCK)))

    def test_another_handler_throwing_is_not(self):
        other = self.BLOCK.replace("SkipTooltip.ControllerChanged", "Badges.OnSomething")
        self.assertEqual(1, len(e2e.unexplained(e2e.error_census(other))))



class TestTheBootTeardownNullReferenceIsKnown(unittest.TestCase):
    """DevTools boot: tears the old level down and then calls StartLevel, and
    the game transitions out the interface it just lost: a bare
    NullReferenceException in LogOutput, its stack only in Player.log. It
    follows a boot over a level finished by a Skip, and a player never
    boots. Known only when EVERY NullReferenceException stack in Player.log
    is that one."""

    BARE = ("[Info   :ALTTL Dev Tools] boot: destroying orphan level DLC2 Cupcakes(Clone)#-1\n"
            "[Error  :     Unity] NullReferenceException: Object reference not set to an instance of an object.\n")

    BOOT_STACK = (
        "NullReferenceException: Object reference not set to an instance of an object.\n"
        "  at LevelInterface+<TransitionLevelOut>d__195.MoveNext () [0x00000] in <0>:0 \n"
        "  at UnityEngine.SetupCoroutine.InvokeMoveNext (System.Collections.IEnumerator enumerator, System.IntPtr returnValueAddress) [0x00000] in <0>:0 \n"
        "  at LevelManager.TransitionLevelOut (LevelInterface levelInterface, System.Single overrideSpeed) [0x00000] in <0>:0 \n"
        "  at LevelManager+<SetActiveLevel>d__48.MoveNext () [0x00000] in <0>:0 \n"
        "  at LevelManager+<StartLevel>d__47.MoveNext () [0x00000] in <0>:0 \n"
        "\n")

    OTHER_STACK = (
        "NullReferenceException: Object reference not set to an instance of an object.\n"
        "  at Badges.OnSomething () [0x00000] in <0>:0 \n"
        "\n")

    def errors(self, player):
        return e2e.explain_from_player_log(e2e.error_census(self.BARE * 2), player)

    def test_two_boot_stacks_explain_two_bare_lines(self):
        self.assertEqual([], e2e.unexplained(self.errors(self.BOOT_STACK * 2)))

    def test_any_other_stack_keeps_them_unexplained(self):
        self.assertEqual(1, len(e2e.unexplained(
            self.errors(self.BOOT_STACK + self.OTHER_STACK))))

    def test_no_player_log_keeps_them_unexplained(self):
        self.assertEqual(1, len(e2e.unexplained(self.errors(""))))


class TestTheGateAnswersPromptsLikeAPlayer(unittest.TestCase):
    """A fresh install meets the game's one-off prompts (Colour Assist on the
    first puzzle, the tutorial), and the gate answers them as a player would
    or stalls under them. The fixtures are DevTools `buttons` as read on a
    fresh install."""

    COLOUR = ("[Info   :ALTTL Dev Tools]   button 'Decline Button' parent='Footer' "
              "text='Colour Assist Off'\n"
              "[Info   :ALTTL Dev Tools]   button 'Confirm Button' parent='Footer' "
              "text='Colour Assist On'\n"
              "[Info   :ALTTL Dev Tools] buttons: 2 active\n")
    TUTORIAL = ("[Info   :ALTTL Dev Tools]   button 'Confirm Button' parent='Footer' "
                "text='Okay'\n"
                "[Info   :ALTTL Dev Tools]   button 'Continue Button' parent='Buttons' text=''\n"
                "[Info   :ALTTL Dev Tools]   button 'Menu Button' parent='Buttons' text=''\n"
                "[Info   :ALTTL Dev Tools] buttons: 3 active\n")
    PANE = ("[Info   :ALTTL Dev Tools]   button 'Decline Button' parent='Footer' "
            "text='Close'\n"
            "[Info   :ALTTL Dev Tools]   button 'Confirm Button' parent='Footer' "
            "text='Connect'\n")

    def test_colour_assist_is_turned_off(self):
        self.assertEqual("Decline Button", e2e.prompt_button(self.COLOUR))

    def test_the_tutorial_is_closed(self):
        self.assertEqual("Confirm Button", e2e.prompt_button(self.TUTORIAL))

    def test_the_mods_own_pane_is_left_alone(self):
        self.assertIsNone(e2e.prompt_button(self.PANE))

    def test_no_prompt_is_nothing_to_press(self):
        self.assertIsNone(e2e.prompt_button("[Info   :ALTTL Dev Tools] buttons: 0 active\n"))

    # `state` can read Gameplay a frame before Colour Assist goes up, so a
    # load loop that looks only once sees no prompt and moves on.
    LATE = ("[Info   :ALTTL Dev Tools] command: state\n"
            "[Message:     Unity] SetGameState: GameplayModal_GameState\n"
            "[Info   :ALTTL Dev Tools] command: locks\n")
    NO_PROMPT = ("[Info   :ALTTL Dev Tools] command: state\n"
                 "[Message:     Unity] SetGameState: Gameplay_GameState\n")

    def test_a_prompt_raised_after_the_look_is_seen(self):
        self.assertTrue(e2e.prompt_raised(self.LATE))

    def test_a_load_with_no_prompt_is_left_alone(self):
        self.assertFalse(e2e.prompt_raised(self.NO_PROMPT))

    def test_both_load_loops_answer_a_late_prompt(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        for where in ("def boot_level", "def open_slot"):
            body = text.split(where, 1)[1].split("\ndef ", 1)[0]
            self.assertIn("settle_and_answer(", body, where)
            self.assertNotIn("settle_level(log, sent)", body, where)

    def test_the_gate_answers_where_a_player_meets_them(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            text = code_only(fh.read())
        for where in ("def open_slot", "def boot_level", "def to_track", "def check_arrow"):
            body = text.split(where, 1)[1].split("\ndef ", 1)[0]
            self.assertIn("answer_prompts(log)", body, where)

    def test_clean_plays_a_fresh_install(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "release_e2e.py"), encoding="utf-8") as fh:
            body = code_only(fh.read()).split("def clean():", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("MOD_STATE_FILES", body)
        self.assertIn("os.remove(path)", body)


class TestTheSnapshotKeepsThePromptMemory(unittest.TestCase):
    """The gate removes BepInEx/alttl-prompts.json to play a fresh install;
    the snapshot must give the developer theirs back, remove one the run
    wrote, and leave it alone when restoring a snapshot that never looked."""

    def setUp(self):
        import tempfile
        import harness_env as h
        self.h = h
        self.tmp = tempfile.mkdtemp()
        self.saved = {k: getattr(h, k) for k in
                      ("SNAPSHOT_ROOT", "CONFIG_DIR", "BEPINEX_DIR", "SAVE_DIR",
                       "MOD_SAVE_DIR", "_screen_values")}
        for k in ("snaps", "config", "bepinex", "save"):
            os.makedirs(os.path.join(self.tmp, k))
        h.SNAPSHOT_ROOT = os.path.join(self.tmp, "snaps")
        h.CONFIG_DIR = os.path.join(self.tmp, "config")
        h.BEPINEX_DIR = os.path.join(self.tmp, "bepinex")
        h.SAVE_DIR = os.path.join(self.tmp, "save")
        h.MOD_SAVE_DIR = ""
        h._screen_values = lambda: {}
        self.prompts = os.path.join(h.BEPINEX_DIR, "alttl-prompts.json")

    def tearDown(self):
        import shutil
        for k, v in self.saved.items():
            setattr(self.h, k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, text):
        with open(self.prompts, "w", encoding="utf-8") as f:
            f.write(text)

    def test_the_developers_file_comes_back(self):
        self.write('{"colourAssist": true}')
        root = self.h.take_snapshot("t")
        os.remove(self.prompts)
        self.h.restore_snapshot(root, quiet=True)
        with open(self.prompts, encoding="utf-8") as f:
            self.assertEqual('{"colourAssist": true}', f.read())

    def test_a_file_the_run_wrote_goes(self):
        root = self.h.take_snapshot("t")
        self.write('{"colourAssist": true}')
        self.h.restore_snapshot(root, quiet=True)
        self.assertFalse(os.path.exists(self.prompts))

    def test_an_older_snapshot_leaves_it_alone(self):
        root = self.h.take_snapshot("t")
        os.remove(os.path.join(root, "STATE_FILES"))
        self.write('{"colourAssist": true}')
        self.h.restore_snapshot(root, quiet=True)
        self.assertTrue(os.path.exists(self.prompts))


if __name__ == "__main__":
    unittest.main(verbosity=2)
