"""Every option configuration must fill, on every seed - not on one lucky one.

Each class in test_generation.py generates a single seed, and a one-seed test
cannot see a probabilistic failure; a fill failure is exactly that.

So the rule here is that a configuration is only supported if it fills across a
span of seeds. Seeds are fixed rather than random, so a failure is reproducible
and bisectable rather than a flake someone re-runs until it passes.

Set ALTTL_STRESS_SEEDS to widen the span before a release; the default is small
enough to keep the ordinary test run quick.
"""

import itertools
import os
import unittest

from Fill import distribute_items_restrictive
from test.bases import WorldTestBase
from test.general import setup_multiworld

from .. import data, items, rules, slots
from .. import options as apoptions

#: Enough to catch a per-seed failure without slowing the everyday run.
DEFAULT_SEEDS = 5

#: Fixed so a failure names a seed you can re-run directly.
FIRST_SEED = 20260902


def seed_span() -> range:
    count = int(os.environ.get("ALTTL_STRESS_SEEDS", DEFAULT_SEEDS))
    return range(FIRST_SEED, FIRST_SEED + count)


#: The whole supported option surface. Anything added to options.py belongs
#: here too - this sweep is the only thing standing between a new option and a
#: fill failure a player finds first.
CONFIGURATIONS = {
    "defaults": {},
    "no archive": {"archive_weight": 0, "archive_packs": []},
    "one pack only": {"archive_packs": ["good_tidings"]},
    "generators only": {"mechanic_coverage": 0, "archive_weight": 0,
                        "base_weight": 0, "archive_packs": []},
    # All three: with only two zeroed this would be an ordinary run of the
    # third source, not the all-zero fallback.
    "all weights zero": {"generator_weight": 0, "archive_weight": 0,
                         "base_weight": 0},
    "archive heavy": {"generator_weight": 10, "archive_weight": 90,
                      "base_weight": 0},
    # The campaign as the dominant source. 69 one-shot levels is the largest
    # pool in the game, so this is the configuration most likely to exhaust a
    # source and fall through to the repeatable-generator backstop.
    "campaign heavy": {"generator_weight": 10, "archive_weight": 0,
                       "base_weight": 90, "archive_packs": []},
    # No campaign except what mechanic coverage drags in.
    "no campaign": {"base_weight": 0},
    "no ability locks": {"ability_locks": False},
    "no starting abilities": {"starting_abilities": 0},
    "many starting abilities": {"starting_abilities": 6},
    "fewest guaranteed open slots": {"guaranteed_open_slots": 4},
    "guaranteed open slots 10": {"guaranteed_open_slots": 10},
    "pack size 7": {"pack_size": 7},
    "pack size 10": {"pack_size": 10},
    # The option's floor.
    "small run": {"puzzle_count": 10},
    # One block holding the whole run: no Puzzle Pack items at all.
    "small run, pack size 10": {"puzzle_count": 10, "pack_size": 10},
    "small run, 20 skips": {"puzzle_count": 10, "skip_count": 20},
    "short run": {"puzzle_count": 20},
    "no mechanic coverage": {"mechanic_coverage": 0},
    "mechanic coverage 6": {"mechanic_coverage": 6},
    "repeat limit 2": {"generator_repeat_limit": 2},
    # Achievement checks can hold progression; a campaign-heavy short run is
    # where they are the largest share of the locations, and with no Skips
    # nothing can release a hard one.
    "achievements": {"achievements": True},
    "achievements, no skips": {"achievements": True, "skip_count": 0},
    "achievements, campaign short run": {"achievements": True, "puzzle_count": 20,
                                         "base_weight": 100},
    "achievements, both dlc": {"achievements": True, "cupboards_and_drawers": True,
                               "seeing_stars": True},
    "all traps": {"cat_trap_chance": 100},
    "all background traps": {"background_trap_chance": 100},
    "both traps at 100": {"cat_trap_chance": 100, "background_trap_chance": 100},
    "no traps": {"cat_trap_chance": 0, "background_trap_chance": 0},
    "no skips": {"skip_count": 0},
    "max skips": {"skip_count": 20},
    "no hint pages": {"hint_coverage": 0},
    "half hint pages": {"hint_coverage": 50},
    "every hint page": {"hint_coverage": 100},
    # Hint Pages are minted from the drawn plan rather than from a flat count,
    # so the interesting case is a run with few pages to sum: generators hold
    # one or two pages each. Full coverage of a small total must still fill.
    "every hint page, generators only": {
        "hint_coverage": 100, "mechanic_coverage": 0,
        "archive_weight": 0, "base_weight": 0, "archive_packs": []},
    # And the other end: every dial that competes for the same residual turned
    # up at once. Traps are taken before hints, so this is the configuration
    # where Hint Pages could be squeezed to nothing.
    "every hint page and every trap": {
        "hint_coverage": 100, "cat_trap_chance": 100, "skip_count": 20},
    "beat everything": {"levels_to_beat": 79},
    "beat one": {"levels_to_beat": 1},
    # The star goal: a Star event beside every solution, each carrying its
    # solution's rule (rules.set_all_rules), at both ends of the range.
    "collect stars": {"goal": "collect_stars"},
    "every star": {"goal": "collect_stars", "stars_to_collect": 300},
    "one star": {"goal": "collect_stars", "stars_to_collect": 1},
    # A star goal with no skips, because a Skip fills in every check on a
    # puzzle and so lights its stars - which would hide a broken star goal
    # behind free stars.
    "collect stars, no skips": {"goal": "collect_stars", "skip_count": 0},
    # ---- DLC ------------------------------------------------------------
    #
    # Both alone and together, because they are not symmetric: Cupboards and
    # Drawers is the drawer-heavy one, while Seeing Stars brings the only
    # Distributing level in the game. A sweep that only ever ran them together
    # would not catch a rule that depends on which one is on.
    "cupboards only": {"cupboards_and_drawers": True},
    "seeing stars only": {"seeing_stars": True},
    "both dlc": {"cupboards_and_drawers": True, "seeing_stars": True},
    # The DLC as the dominant source, which is where a source with too few
    # one-shot levels would exhaust and fall through to the generator backstop.
    "cupboards heavy": {"cupboards_and_drawers": True, "cupboards_weight": 90,
                        "generator_weight": 10, "archive_weight": 0,
                        "base_weight": 0, "archive_packs": []},
    "stars heavy": {"seeing_stars": True, "stars_weight": 90,
                    "generator_weight": 10, "archive_weight": 0,
                    "base_weight": 0, "archive_packs": []},
    # DLC content with the toggle on but no weight of its own: it can still
    # arrive through the mechanic-coverage reserve, which is source-blind.
    "dlc on, no weight": {"cupboards_and_drawers": True, "seeing_stars": True,
                          "cupboards_weight": 0, "stars_weight": 0},
    # A small run whose weighted roll draws from Seeing Stars only. Mechanic
    # coverage keeps its default, so the source-blind reserve can still fill
    # up to half the run with base-game puzzles.
    "small run, dlc only": {"puzzle_count": 10, "seeing_stars": True,
                           "stars_weight": 100, "generator_weight": 0,
                           "archive_weight": 0, "base_weight": 0,
                           "archive_packs": []},
    "small run, both dlc": {"puzzle_count": 10, "cupboards_and_drawers": True,
                           "seeing_stars": True},
    # Seeing Stars exists for its alternate solutions, so the star goal is the
    # configuration it changes most - and the one where a missing solution
    # location would show up as an unwinnable seed.
    "stars dlc, star goal": {"seeing_stars": True, "goal": "collect_stars",
                             "stars_to_collect": 80, "skip_count": 0},
    # Everything on at once, at full length.
    "both dlc, long run": {"cupboards_and_drawers": True, "seeing_stars": True,
                           "puzzle_count": 79, "levels_to_beat": 79},
    # Every range at its top.
    "longest run": {"puzzle_count": 130, "levels_to_beat": 130},
    "longest run, both dlc, star goal": {"cupboards_and_drawers": True, "seeing_stars": True,
                                         "puzzle_count": 130, "goal": "collect_stars",
                                         "stars_to_collect": 300},
    "biggest packs": {"pack_size": 20, "guaranteed_open_slots": 20},
    "every starting ability": {"starting_abilities": 13, "seeing_stars": True},
    "widest coverage": {"mechanic_coverage": 10},
    "most skips": {"skip_count": 50},

    # Deliberately hostile: the thinnest content with the tightest gates.
    "worst case": {"pack_size": 5, "starting_abilities": 0,
                   "guaranteed_open_slots": 4, "mechanic_coverage": 0,
                   "archive_weight": 0, "base_weight": 0,
                   "archive_packs": [], "skip_count": 0},
}


def _generate(options: dict, seed: int) -> WorldTestBase:
    """A world set up but NOT filled, so a caller can inspect it first."""

    class _Test(WorldTestBase):
        game = "A Little to the Left"
        auto_construct = False

    test = _Test()
    test.options = options
    test.setUp()
    test.world_setup(seed=seed)
    return test


class TestEveryConfigurationFills(unittest.TestCase):
    def test_all(self):
        failures = []
        for name, options in CONFIGURATIONS.items():
            for seed in seed_span():
                try:
                    test = _generate(options, seed)
                    distribute_items_restrictive(test.multiworld)
                except Exception as error:      # noqa: BLE001 - report, do not stop
                    failures.append(f"  {name} (seed {seed}): "
                                    f"{type(error).__name__}: {error}")
        # Every failing pair in one message. A sweep that stops at the first
        # one wastes the run and hides whether the cause is broad or narrow.
        self.assertFalse(failures, "configurations that did not fill:\n"
                                   + "\n".join(failures))


class TestTheOpeningIsUsable(unittest.TestCase):
    """A thin opening (few addressed locations in sphere 1 against many
    progression items) is how a fill failure starts. Checking the opening
    directly reports that shape as itself rather than as an opaque FillError
    thousands of placements later.
    """

    def test_every_mechanic_the_content_can_supply_is_in_the_run(self):
        """All of them, unless the player asked for fewer.

        A run missing a mechanic is a run where an ability item never
        appears and the player never learns why; on a short run the weighted
        draw alone can leave one out, which the coverage reserve prevents.

        Three exemptions, and only three. `mechanic_coverage: 0` turns the
        reserve off deliberately, which is the simpler run the option exists
        to offer. A run shorter than 20 is not long enough to hold one of
        each when several mechanics only exist on single-mechanic puzzles.
        And with ability locks off there are no ability items at all, so
        there is nothing to miss.

        Asserted against what the ENABLED CONTENT can supply, not against
        all twelve, because dropping the event packs genuinely removes
        jigsaws from the game - there is nothing for a reserve to find.
        """
        thin = []
        for name, options in CONFIGURATIONS.items():
            if options.get("mechanic_coverage") == 0:
                continue
            if options.get("puzzle_count", apoptions.PuzzleCount.default) < 20:
                continue
            # With ability_locks off there are no ability items at all, so
            # live_abilities is empty by design and there is nothing to miss.
            if options.get("ability_locks") is False:
                continue

            for seed in seed_span():
                test = _generate(options, seed)
                world = test.multiworld.worlds[test.player]

                supply = set()
                for level in slots._eligible(world.options):
                    supply |= level.abilities
                missing = sorted(supply - set(world.live_abilities))
                if missing:
                    thin.append(f"  {name} (seed {seed}): {', '.join(missing)}")

        self.assertFalse(thin, "runs missing a mechanic their content could "
                               "have supplied:\n" + "\n".join(thin))

    def test_the_opening_holds_every_solvable_puzzle_it_can(self):
        """The guarantee itself, not a proxy for it.

        Not a flat count: a short run may simply not CONTAIN enough levels
        the player can solve with what they hold, and no reordering invents
        them. So assert what open_the_start promises - the opening holds as
        many solvable puzzles as exist to put there, up to the floor.
        """
        missed = []
        for name, options in CONFIGURATIONS.items():
            for seed in seed_span():
                test = _generate(options, seed)
                world = test.multiworld.worlds[test.player]
                held = set(world.starting_abilities)
                # items.opening_size, NOT max(pack_size, MIN_OPENING): the
                # opening is the WIDENED size when the pack cap forces packs
                # to grow, and open_the_start guarantees its solvable slots
                # across that wider window.
                opening = min(items.opening_size(len(world.plan),
                                                 world.pack_size),
                              len(world.plan))

                def solvable(slot):
                    return slot.level.abilities <= held

                available = sum(1 for s in world.plan if solvable(s))
                got = sum(1 for s in world.plan[:opening] if solvable(s))
                want = min(slots.MIN_SOLVABLE_OPENING, opening, available)
                if got < want:
                    missed.append(f"  {name} (seed {seed}): {got} solvable in "
                                  f"the opening, wanted {want} "
                                  f"({available} exist in the run)")
        self.assertFalse(missed, "openings thinner than the draw allows:\n"
                                 + "\n".join(missed))

    def test_something_is_always_reachable_from_nothing(self):
        """The collapse guard.

        Archipelago rejects a seed where an empty state reaches nothing, and a
        run the player cannot start is worthless even when the fill succeeds.
        One is the floor here because a thin run may honestly only offer one.
        """
        dead = []
        for name, options in CONFIGURATIONS.items():
            for seed in seed_span():
                test = _generate(options, seed)
                state = test.multiworld.state.copy()
                reachable = sum(
                    1 for location in test.multiworld.get_locations(test.player)
                    if location.address is not None and location.can_reach(state))
                if reachable < 1:
                    dead.append(f"  {name} (seed {seed}): nothing reachable")
        self.assertFalse(dead, "runs that cannot be started:\n" + "\n".join(dead))


class TestEverySeedIsWinnable(unittest.TestCase):
    """Filling is not the same as being completable.

    A seed can fill perfectly and still strand a location behind a requirement
    nothing satisfies, or place the goal out of reach. The fill only promises
    it found somewhere for each item; these assert the player can actually
    finish.
    """

    def test_every_location_is_reachable_with_everything(self):
        stranded = []
        for name, options in CONFIGURATIONS.items():
            for seed in seed_span():
                test = _generate(options, seed)
                distribute_items_restrictive(test.multiworld)

                state = test.multiworld.get_all_state()
                for location in test.multiworld.get_locations(test.player):
                    if location.address is None:
                        continue
                    if not location.can_reach(state):
                        stranded.append(f"  {name} (seed {seed}): {location.name}")
                        break
        self.assertFalse(stranded, "locations unreachable even holding every "
                                   "item in the multiworld:\n"
                                   + "\n".join(stranded))

    def test_a_location_is_unreachable_without_the_ability_it_names(self):
        """The negative direction.

        Every other reachability test here is "reaches something from
        nothing" or "reaches everything with everything". Both pass on logic
        that gates NOTHING - a rule set that ignored abilities entirely would
        satisfy them, and that is exactly the failure mode worth guarding.

        So: build a state holding every item EXCEPT one ability, and assert
        that the locations naming that ability are out of reach. If they are
        reachable, the requirement is decorative and the logic is lying about
        what the run needs.

        This asserts the RULES honour the requirements they are given. Whether
        the game enforces a requirement at all is the table's question
        (bypassedAbilities, docs/history/gate-sharing.md), not this test's.
        """
        leaked = []
        for name, options in CONFIGURATIONS.items():
            if not options.get("ability_locks", True):
                continue                      # nothing to enforce
            for seed in seed_span():
                test = _generate(options, seed)
                world = test.multiworld.worlds[test.player]

                reqs = world.requirements
                wanted = set()
                for req in reqs.values():
                    wanted.update(req["abilities"])
                needed = sorted(wanted)
                if not needed:
                    continue

                # TWO PER SEED, BUT A DIFFERENT TWO EACH SEED. A fixed two
                # (the list is sorted) would probe the same abilities every
                # seed and miss a leak on any other; rotating the window by
                # seed costs the same and covers the whole set across a span.
                start = (seed * 2) % len(needed)
                window = [needed[(start + n) % len(needed)] for n in range(2)]
                for ability in dict.fromkeys(window):
                    state = test.multiworld.get_all_state(False)
                    state.remove(world.create_item(ability))

                    for location_name, req in reqs.items():
                        # Removed, it must block every way to meet it -
                        # Spoons' Size is met by Ordering or Stacking.
                        if not all(ability in o for o in rules.options(req)):
                            continue
                        try:
                            location = world.get_location(location_name)
                        except KeyError:
                            continue          # a name this seed did not use
                        if location.can_reach(state):
                            leaked.append(
                                f"  {name} (seed {seed}): {location_name} "
                                f"reachable without {ability}")
                            break
        self.assertFalse(
            leaked,
            "locations reachable without the ability their requirement "
            "names - the gate is decorative:\n" + "\n".join(leaked))

    def test_the_goal_is_always_achievable(self):
        unwinnable = []
        for name, options in CONFIGURATIONS.items():
            for seed in seed_span():
                test = _generate(options, seed)
                distribute_items_restrictive(test.multiworld)

                state = test.multiworld.get_all_state()
                if not test.multiworld.has_beaten_game(state, test.player):
                    unwinnable.append(f"  {name} (seed {seed})")
        self.assertFalse(unwinnable, "seeds whose goal cannot be reached:\n"
                                     + "\n".join(unwinnable))


class TestTheOpeningCanAbsorbTheFirstItems(unittest.TestCase):
    """The floor that pool.decide grants abilities to reach.

    A small, starved run - few puzzles, one event pack, no mechanic coverage -
    could offer two or three ability-free checks and leave the fill nowhere to
    put its first progression items.
    """

    def test_openings_meet_the_floor_where_the_content_allows(self):
        from .. import items as apitems, pool as appool

        thin = []
        for name, options in CONFIGURATIONS.items():
            for seed in seed_span():
                test = _generate(options, seed)
                world = test.multiworld.worlds[test.player]
                if not world.options.ability_locks.value:
                    continue

                # apitems.opening_size, not a copy of the formula: the opening
                # is the WIDENED pack size, so max(pack_size, MIN_OPENING) is
                # wrong on any run long enough for the cap to grow the packs.
                window = min(apitems.opening_size(len(world.plan),
                                                  world.pack_size),
                             len(world.plan))
                held = set(world.starting_abilities)
                free = appool._free_checks(world.plan[:window], held)

                # Below the floor is only acceptable when no grant of ONE OR
                # TWO more abilities would reach it - the search pool.decide
                # actually runs (single grants, then _plateau_escape's pairs).
                #
                # Not whether granting EVERY remaining ability would: some
                # openings sit one below the floor and only a grant of three
                # or more abilities for one Solution would lift them. The loop
                # is right to refuse that, and such seeds still fill.
                if free < appool.OPENING_FLOOR:
                    rest = [a for a in world.live_abilities if a not in held]
                    best = max([free] + [
                        appool._free_checks(world.plan[:window],
                                            held | set(pick))
                        for n in (1, 2)
                        for pick in itertools.combinations(rest, n)])
                    if best >= appool.OPENING_FLOOR:
                        thin.append(f"  {name} (seed {seed}): {free} free checks, "
                                    f"{best} reachable by granting one or two")
        self.assertFalse(thin, "openings left thinner than the content allows:\n"
                               + "\n".join(thin))


class TestAlongsideOtherGames(unittest.TestCase):
    """Confirmation, not the gate.

    A multiworld with other games is generally EASIER to fill than a solo one,
    because other worlds supply locations for our progression to live in. So
    this cannot replace the solo sweep above - it exists to show we play well
    with others, and would catch us doing something that only works alone.
    """

    #: Small, dependency-free worlds that need no ROM or client install. Named
    #: rather than picked at random so a failure is reproducible, and asserted
    #: to exist rather than filtered away, so a world that is not registered
    #: fails instead of leaving a "multiworld" test with fewer games in it.
    NEIGHBOURS = ("VVVVVV", "ChecksFinder", "Wargroove")

    def test_generates_with_other_worlds(self):
        from worlds.AutoWorld import AutoWorldRegister

        registered = AutoWorldRegister.world_types
        for name in self.NEIGHBOURS:
            self.assertIn(name, registered,
                          f"{name} is not registered, so this test would not "
                          f"actually be testing a multiworld")

        worlds = [registered["A Little to the Left"]]
        worlds += [registered[name] for name in self.NEIGHBOURS]

        for seed in list(seed_span())[:3]:
            multiworld = setup_multiworld(worlds, seed=seed)
            ours = [player for player, world in multiworld.worlds.items()
                    if world.game == "A Little to the Left"]
            self.assertEqual(1, len(ours))
            self.assertTrue(multiworld.get_locations(ours[0]))

            # setup_multiworld stops at pre_fill, so the fill has to be asked
            # for. Without this the test proves only that four worlds can be
            # constructed side by side, which is not what it claims.
            distribute_items_restrictive(multiworld)
            unfilled = [location for location in multiworld.get_locations()
                        if location.item is None]
            self.assertFalse(unfilled, f"seed {seed} left {len(unfilled)} "
                                       f"locations empty")


class TestPartRequirementsStayNarrow(unittest.TestCase):
    """Part locations take their OWN controller group's abilities, not the
    whole level's.

    The set and splits pinned below are measured from the level data, so a
    change here means the level table or the dependency graph moved - not that
    the expectation needs updating.
    """

    #: The groups that legitimately need two or more abilities (the draw view,
    #: before bypasses). The main shapes:
    #:
    #: CONTAINED: something inside a container or behind a door or drawer. You
    #: cannot reach it until the opener works, so it needs the opener's ability
    #: too.
    #:
    #: ASSEMBLED: a group that ARRANGES what other groups BUILD. Its objects are
    #: their outputs, so it cannot begin until they are finished: Candy Canes'
    #: five canes to order do not exist until the five jigsaw pairs are matched.
    #: GoodTidings_Cookies (Jigsaw) has the same shape but needs Jigsaw on both
    #: sides, so it is not here.
    #:
    #: PHASED: a level that reveals later groups only as earlier ones are
    #: solved, so a late group needs everything earlier in its chain.
    MULTI_ABILITY_GROUPS = {
        # contained
        ("NeatStreak_Tool Drawer", "Containables"),
        ("NeatStreak_Bathroom Drawer", "Bottle"),
        ("NeatStreak_Bathroom Drawer", "Indexable"),
        ("NeatStreak_Paper Plane Supplies", "Containables"),
        # The chalk sits behind the drawer: Jigsaw plus Drawer (see
        # test_generation's test_a_drawer_cannot_be_emptied_before_it_opens).
        ("NeatStreak_Paper Plane Supplies", "Chalk Blue"),
        ("NeatStreak_Paper Plane Supplies", "Chalk Green"),
        ("NeatStreak_Paper Plane Supplies", "Chalk Mint"),
        ("NeatStreak_Paper Plane Supplies", "Chalk Pink"),
        ("NeatStreak_Paper Plane Supplies", "Chalk Purple"),
        ("NeatStreak_Paper Plane Supplies", "Chalk Red"),
        ("NeatStreak_Paper Plane Supplies", "Chalk Yellow"),
        # assembled
        ("MerryMess_CandyCanes", "Ordered"),
        # Three: Jigsaw to match each pair, Ordering to arrange them, and
        # Drawer because the pairs are behind the drawer.
        ("NeatStreak_Paper Plane Supplies", "Chalk"),
        # Seeing Stars: each pairs Ordering with the mechanic that holds the
        # things being ordered.
        #
        # Cat Eyes: the eyes come after the pieces. This set reads the draw
        # view, before the bypass, where the eyes are Indexables (Ordering)
        # plus the pieces' Gadgets; the enforced view is Gadgets alone.
        ("DLC2 Cat Eyes", "Indexables"),
        # Markers: order the markers, then cap them. Containables for the
        # lids, Ordering for the sequence they cap.
        ("DLC2 Markers", "Marker Lids"),
        # Whistles: a rack of hanging tools, so Drawer to work the rack and
        # Ordering to arrange what hangs on it.
        ("DLC2 Whistles", "DraggablesOrdered"),
        # phased: TupperwareNesting's chain, read from the game
        # (TupperwareNesting.GetPhaseControllers): Stack 1 -> Stack 2 -> Tray
        # -> Stack 3 -> Layout (Grid) -> Food.
        ("TupperwareNesting", "(Large Square)"),
        # The last link. Food is a plain Draggables and needs nothing of its
        # own; it carries Grids and Stacking because it cannot be reached until
        # Layout (Grid) is done.
        ("TupperwareNesting", "Food"),

        # Drawer contents that declared nothing about their drawer, each given
        # a dependsOn edge on its opener. tools/probe-blocked.py finds them:
        # with locks OFF the mod dims nothing, so an object still blocked is
        # the GAME refusing (a shut drawer, an unrevealed phase). The rule
        # itself is hand-tested on the base-game drawer levels.
        ("DLC1 Craft Supplies", "Brushes"),
        ("DLC1 Craft Supplies", "Highlighters"),
        ("DLC1 Craft Supplies", "Paints"),
        ("DLC1 Fossils", "Dragonfly Fossil"),
        ("DLC1 Fossils", "Fish Fossil"),
        ("DLC1 Fossils", "Leaf Fossil"),
        ("DLC1 Fossils", "Shell Fossil"),
        # Not here: Fern and Snake Fossil, Game Pieces' Heart and Jewelry
        # Box's Rings finish locks on with Drawer revoked, so each needs one
        # ability.
        ("DLC1 Jewelry Box", "Locket"),
        ("DLC1 Sewing Box", "Buttons Sortable"),
        ("DLC1 Sewing Box", "Safety Pin"),
        ("DLC1 Sewing Box", "Zipper"),
        ("DLC2 Combs", "Draggables"),
        ("DLC2 Junk Drawer Transforming", "Indexables"),
        ("DLC2 Sticky Drawer", "Stickables"),

        # Lids sits OUTSIDE the level's phase chain, so the sweep records no
        # edge for it. Both of its edges are hand-added: Stack 1, whose
        # footprint it lies inside (tools/probe-occlusion.py), and Food, since
        # the lids appear only after the food (test_requirements' Lids test).
        # The Food edge is what makes it need all three.
        ("TupperwareNesting", "Lids"),

        # Groups that stay stuck until another group is done
        # (tools/record-unlocks.py): Tea Cabinet's three wait on the cupboard
        # doors (Gadgets); Mirror's skull goes into the stacking group's box,
        # and with the candle its Little Things needs three; Wilting Flowers'
        # dirt cleans only once upright.
        ("DLC1 Tea Cabinet", "Cupcake"),
        ("DLC1 Tea Cabinet", "Spoon"),
        ("DLC1 Tea Cabinet", "Teacup Stack"),
        ("Mirror", "Little Things"),
        ("Wilting Flowers", "Cleanable"),
        # DLC2 Boss: Compass and Knives are Shuffleables after the ordered
        # Locks, and the Hub comes after the Compass.
        ("DLC2 Boss", "Compass"),
        ("DLC2 Boss", "Hub"),
        ("DLC2 Boss", "Knives"),
        # Fruit Stickers: matching is peel (Tidying) then stick (Sticking).
        ("Fruit Stickers", "Match Stickers"),
        # Water Glasses: the water levels cannot be touched until the ice
        # cubes (Sticking) are moved.
        ("DLC2 Water Glasses", "Water Level (Indexable)"),
        # Sewing Box's Curved Needles need Drawer as well as Containers.
        ("DLC1 Sewing Box", "Curved Needles"),
        # Material Drawers: every item goes into the five drawers (the game's
        # hint shows it), and the containable is held by the Drawer
        # Controller, so it needs Drawer on top of its Containers.
        ("DLC2 Material Drawers", "Containable"),
        # Jewelry Box: the rings (Ordering) must be done to open the first
        # drawer, so the five drawer groups need Ordering too. Sewing Box:
        # these three need Containers as well as Drawer.
        ("DLC1 Jewelry Box", "Brooches"),
        ("DLC1 Jewelry Box", "Cameos"),
        ("DLC1 Jewelry Box", "Gold Bars"),
        ("DLC1 Jewelry Box", "Radiolaria"),
        ("DLC1 Jewelry Box", "Watches"),
        ("DLC1 Sewing Box", "Small Spools"),
        ("DLC1 Sewing Box", "Supplies"),
        ("DLC1 Sewing Box", "Top Drawer"),
    }

    def test_only_the_known_groups_need_two_abilities(self):
        """Pinned as an exact set, not as a bound: the groups that need two or
        more are listed, and anything else fails - in either direction, since
        an entry disappearing from the set means an edge was lost.
        """
        found = set()
        for level in data.LEVELS:
            for part, abilities in level.part_abilities.items():
                # A cap of three is a tripwire for requirements creeping up
                # unnoticed, not a design limit: it moves when something real
                # crosses it, with the reason beside the entry.
                self.assertLessEqual(
                    len(abilities), 3,
                    f"{level.level_id} / {part} needs {sorted(abilities)}. "
                    f"If this is real, the fill assumptions in items.py and "
                    f"the narrow-requirement design need re-measuring.")
                if len(abilities) >= 2:
                    found.add((level.level_id, part))

        self.assertEqual(self.MULTI_ABILITY_GROUPS, found,
                         "the set of multi-ability groups moved; re-measure "
                         "before accepting")

    def test_the_measured_split_holds(self):
        """(free parts, parts needing at least one ability), measured over the
        BASE GAME, then with each DLC.

        Split so a change says which content moved: a DLC number moving is
        news about that DLC; the base number moving when only DLC data
        changed is news about a bug. Re-pin deliberately, with the reason in
        the commit.
        """
        def split(levels):
            free = need_one = 0
            for level in levels:
                if not level.has_parts:
                    continue
                for part in level.part_locations:
                    if level.part_abilities[part]:
                        need_one += 1
                    else:
                        free += 1
            return free, need_one

        free, need_one = split(l for l in data.LEVELS if not l.dlc)
        # need_one counts "at least one", so a group going from one ability to
        # two or three does not move between these buckets; those are pinned
        # by MULTI_ABILITY_GROUPS above.
        self.assertEqual((8, 73), (free, need_one),
                         "the BASE GAME part requirement split changed; "
                         "regenerate names.json and re-measure before "
                         "accepting. The DLCs must not move this number - if "
                         "they did, content was inserted rather than appended")

        base = [l for l in data.LEVELS if not l.dlc]
        dlc1 = [l for l in data.LEVELS if l.dlc == "DLC1"]
        dlc2 = [l for l in data.LEVELS if l.dlc == "DLC2"]

        # Cupboards and Drawers is the drawer DLC, so most of its groups are
        # gated.
        self.assertEqual((26, 128), split(base + dlc1))
        # Seeing Stars leans on multiple solutions rather than on parts, so it
        # adds few part checks, nearly all of them gated.
        self.assertEqual((10, 94), split(base + dlc2))
        self.assertEqual((28, 149), split(data.LEVELS))

    def test_a_part_never_asks_for_more_than_its_level(self):
        """The sanity direction: narrowing must not invent a requirement."""
        for level in data.LEVELS:
            for part, abilities in level.part_abilities.items():
                self.assertTrue(
                    abilities <= level.abilities,
                    f"{level.level_id} / {part}: {sorted(abilities)} is not a "
                    f"subset of {sorted(level.abilities)}")
