"""Table invariants that need no generated multiworld.

Pinned rather than merely checked: a failure means the tables changed, so
make sure the change was intended before updating an expectation.
"""

import unittest

from . import bases
from .. import data, items, locations, rules, slots


class TestTables(unittest.TestCase):
    def test_location_names_are_unique(self):
        self.assertEqual(len(locations.ALL_NAMES), len(set(locations.ALL_NAMES)))

    def test_event_names_are_unique_and_unaddressed(self):
        events = bases.event_names()
        self.assertEqual(len(events), len(set(events)))
        self.assertFalse(set(events) & set(locations.LOCATION_NAME_TO_ID))

    def test_item_and_location_ids_do_not_overlap(self):
        self.assertFalse(set(items.ITEM_NAME_TO_ID.values())
                         & set(locations.LOCATION_NAME_TO_ID.values()))

    def test_ids_are_contiguous_from_the_base(self):
        """Positional ids, numbered by enumerating the name lists. A gap would
        mean a duplicate name overwrote an earlier entry; a removed name
        leaves no gap, it shifts every id after it."""
        for table in (locations.LOCATION_NAME_TO_ID, items.ITEM_NAME_TO_ID):
            ids = sorted(table.values())
            self.assertEqual(list(range(ids[0], ids[0] + len(ids))), ids)

    def test_no_display_name_collides(self):
        names = [level.display for level in data.LEVELS]
        self.assertEqual(len(names), len(set(names)))

    def test_no_part_shadows_a_solution_or_beaten_name(self):
        """A controller called "Solution 1" would collide with its own level's
        first solution location."""
        for level in data.LEVELS:
            for part in bases.parts_of(level):
                self.assertFalse(part.startswith("Solution "), part)
                self.assertNotEqual(locations.BEATEN, part)

    def test_gap_abilities_are_the_measured_four(self):
        """Without DLC, the scarce mechanics are exactly these four. The set
        is computed per pool, so DLC content cannot change it for a player
        who owns no DLC."""
        base = [l for l in data.LEVELS if not l.dlc]
        self.assertEqual({"Stacking", "Containers", "Drawer", "Jigsaw"},
                         set(data.gap_abilities(base)))

    def test_a_fixed_layout_dlc_level_does_not_make_its_mechanic(self):
        """A level drawn once cannot stand in for a mechanic's hand-made ones.

        The randomizable DLC levels are data.FIXED_LAYOUT (the seed does not
        change them), so each is drawn once and the reserve still needs the
        hand-made levels for Drawer and Jigsaw.
        """
        base = [l for l in data.LEVELS if not l.dlc]
        with_dlc1 = base + [l for l in data.LEVELS if l.dlc == "DLC1"]
        with_dlc2 = base + [l for l in data.LEVELS if l.dlc == "DLC2"]

        self.assertIn("Drawer", data.gap_abilities(with_dlc1))
        self.assertIn("Jigsaw", data.gap_abilities(with_dlc2))
        self.assertFalse(any(l.repeatable for l in data.LEVELS if l.dlc))

        # And an ability no level in the pool has is absent, not scarce:
        # reserving for it is a request the draw can never satisfy.
        self.assertNotIn("Distributing", data.gap_abilities(base))
        self.assertIn("Distributing", data.gap_abilities(with_dlc2))

    def test_fixed_layout_matches_the_mod(self):
        """DataTools keeps its own copy (LevelTable.FixedLayout) and exports
        it in names.json; the two lists must be the same."""
        self.assertEqual(sorted(data.FIXED_LAYOUT),
                         sorted(data._NAMES_RAW["fixedLayout"]))

    def test_every_ability_has_at_least_one_level(self):
        """ALL_ABILITIES, not the base twelve, so a DLC ability that lost its
        only level (Distributing has exactly one) is caught before it is
        minted as an item nothing can use."""
        for ability in data.ALL_ABILITIES:
            self.assertTrue(bases.levels_with(ability), ability)

    def test_every_archive_level_belongs_to_a_pack(self):
        """Otherwise the archive_packs option could not exclude it."""
        for level in bases.archive():
            self.assertIsNotNone(data.pack_of(level), level.level_id)

    def test_pack_count_always_covers_the_run(self):
        """Holding every pack must open every puzzle, exactly - one short
        strands the end of the track, one long mints an item that opens
        nothing."""
        for puzzle_count in (8, 20, 40, 79):
            for pack_size in (1, 3, 4, 7, 10):
                bounds = items.pack_boundaries(puzzle_count, pack_size)
                self.assertEqual(puzzle_count, bounds[-1],
                                 (puzzle_count, pack_size))
                self.assertEqual(len(bounds) - 1,
                                 items.pack_count(puzzle_count, pack_size))

    def test_every_pack_is_the_same_size(self):
        """The pacing contract, and the whole point of a pack: it is a
        guarantee about how much the run opens up, and a guarantee that varies
        is not one. The free opening is one of those blocks rather than an
        exception to them, and only the LAST may be short, because a run
        rarely divides evenly. Asserts equal blocks, not merely non-shrinking
        ones, since a growing ramp would pass the weaker check.
        """
        for puzzle_count in (20, 70, 79):
            for pack_size in (1, 3, 4, 5, 10):
                bounds = items.pack_boundaries(puzzle_count, pack_size)
                blocks = ([bounds[0]]
                          + [b - a for a, b in zip(bounds, bounds[1:])])
                where = (puzzle_count, pack_size, blocks)
                self.assertEqual(1, len(set(blocks[:-1])), where)
                # Never narrower than asked for. The size may GROW - uniformly,
                # for every block - when the pack cap demands it.
                self.assertGreaterEqual(blocks[0], pack_size, where)
                # The remainder: short is allowed, wider or empty is not.
                self.assertTrue(0 < blocks[-1] <= blocks[0], where)

    def test_the_default_run_opens_five_at_a_time(self):
        """The layout a player actually gets, spelled out, so a change to
        MIN_OPENING or to the pack cap has to come here and say so.

        Five free, then thirteen packs of five, as player.yaml and the setup
        guide say.
        """
        bounds = items.pack_boundaries(70, 5)
        blocks = [bounds[0]] + [b - a for a, b in zip(bounds, bounds[1:])]
        self.assertEqual([5] * 14, blocks)
        self.assertEqual(13, items.pack_count(70, 5))

    def test_the_opening_is_never_a_single_puzzle(self):
        """A run that starts on one puzzle can be locked out by one unlucky
        ability draw, whatever guaranteed_open_slots says."""
        for pack_size in (1, 2, 4, 10):
            bounds = items.pack_boundaries(79, pack_size)
            self.assertGreaterEqual(bounds[0], min(items.MIN_OPENING, 79))

    def test_the_levels_with_no_controller_groups_are_this_exact_set(self):
        """Pinned because our logic being LOOSER than the game is the one
        failure that generating seeds can never detect.

        Drink Glasses, MerryMess_Presents and DLC2 Corn register only a
        Pannables controller (a camera helper, NOT_PUZZLES), so every check on
        them is free in logic. That is correct only because the mod dims
        objects BY controller class: with no puzzle controller there is
        nothing to dim. DLC1 Daggers is here for a different reason (below).

        Not the same as "needs no ability": many levels need none because
        their controllers are Draggables, the free baseline verb.

        If this set changes, do not just update the expectation: find out
        what the game does with the new member, starting with whether it
        declares phases. A phased level reveals controllers as it is played,
        which a sweep that boots and looks once misses (Radial Dance Party
        declares its phases in RadialDanceParty.dances); the prefab survey,
        which walks inactive children too, is the cross-check.
        """
        ungrouped = {level.level_id for level in data.LEVELS if not bases.parts_of(level)}
        self.assertEqual(
            {"Drink Glasses", "MerryMess_Presents", "DLC2 Corn", "DLC1 Daggers"},
            ungrouped,
            "the set of levels with no controller groups moved; see the docstring")
        # DLC1 Daggers is the one member WITH puzzle controllers: every part
        # needs Drawer, like the Solution, so the level is all or nothing and
        # its part checks are notALocation. Its checks are NOT free: the level
        # union still asks for Drawer.
        self.assertEqual({"Drawer"},
                         set(data.BY_ID["DLC1 Daggers"].enforced_abilities))

    def test_every_level_offers_at_least_one_check(self):
        """A level with no checks is a card that can never be collected, and
        it would silently shrink the pool the fill has to work with."""
        for level in data.LEVELS:
            self.assertGreater(
                len(locations.names_for(level, 1)), 0, level.level_id)

    def test_no_part_needs_more_than_its_level(self):
        """The safety direction: narrowing a part must never invent a
        requirement the level as a whole does not have."""
        for level in data.LEVELS:
            for part, abilities in level.part_abilities.items():
                self.assertTrue(abilities <= level.abilities,
                                f"{level.level_id} / {part}")

    def test_an_ending_asks_less_than_its_level_only_where_its_group_finishes_it(self):
        """Understating softlocks a seed. An ending asks only its group's
        abilities where forcing that group alone finished the level
        (levels.json finishesAlone); every other ending asks the whole level.
        Sharp Pencils, DLC1 Fountain Pens, DLC2 Robots and DLC2 Bells have
        endings named for a group that does not finish the level, so they
        must ask the whole level."""
        narrowed = set()
        for level in data.LEVELS:
            out = rules.requirements([slots.Slot(level=level, instance=1, seed=-1)], 2, True)
            whole = sorted(level.enforced_abilities)
            for _id, suffix, group in level.endings:
                need = out[locations.ending_name(level, 1, suffix)]["abilities"]
                if need == whole:
                    continue
                narrowed.add(level.level_id)
                with self.subTest(level=level.level_id, ending=suffix):
                    self.assertIn(group, level.finishes_alone)
                    self.assertGreater(len(bases.parts_of(level)), 1)
                    self.assertTrue(set(need) < set(whole))
        for level_id in ("Sharp Pencils", "DLC1 Fountain Pens", "DLC2 Robots", "DLC2 Bells"):
            self.assertNotIn(level_id, narrowed)
        self.assertIn("Spoons", narrowed)

    def test_spoons_endings_ask_their_own_group(self):
        spoons = data.BY_ID["Spoons"]
        out = rules.requirements([slots.Slot(level=spoons, instance=1, seed=-1)], 2, True)
        self.assertEqual(["Ordering"], out["Spoons - Solution: Size (Elastic)"]["abilities"])
        self.assertEqual(["Stacking"], out["Spoons - Solution: Stacked"]["abilities"])
        self.assertEqual(["Ordering", "Stacking"], out["Spoons - Beaten"]["abilities"])

    def test_spoons_endings_are_met_by_either_mechanic(self):
        """Every spoon is in both groups, and the lock frees a piece when any
        group using it is unlocked (levels.json freedBy), so either mechanic
        makes either arrangement (seen in play both ways)."""
        spoons = data.BY_ID["Spoons"]
        out = rules.requirements([slots.Slot(level=spoons, instance=1, seed=-1)], 2, True)
        size = out["Spoons - Solution: Size (Elastic)"]
        stacked = out["Spoons - Solution: Stacked"]
        self.assertEqual([["Stacking"]], size["orAbilities"])
        self.assertEqual([["Ordering"]], stacked["orAbilities"])
        for req in (size, stacked):
            self.assertTrue(bases.met(req, {"Stacking"}))
            self.assertTrue(bases.met(req, {"Ordering"}))
            self.assertFalse(bases.met(req, set()))
        self.assertNotIn("orAbilities", out["Spoons - Beaten"])
        self.assertEqual([], rules.requirements(
            [slots.Slot(level=spoons, instance=1, seed=-1)], 2, False)
            ["Spoons - Solution: Size (Elastic)"].get("orAbilities", []))

    def test_freed_by_names_groups_of_its_own_level(self):
        """A misspelt group in freedBy would silently free nothing."""
        for raw in data._LEVELS_RAW["levels"]:
            controllers = {c["name"] for c in raw["controllers"]}
            for group, others in (raw.get("freedBy") or {}).items():
                with self.subTest(level=raw["levelId"], group=group):
                    self.assertIn(group, controllers)
                    self.assertTrue(others)
                    for other in others:
                        self.assertIn(other, controllers)
                        self.assertNotEqual(group, other)

    def test_single_group_levels_get_no_part_locations(self):
        """On a single-group level the group check and the first solution check
        are the same event; minting both would double count."""
        for level in data.LEVELS:
            names = locations.names_for(level, 1)
            if not level.has_parts:
                self.assertEqual(level.solution_count, len(names), level.level_id)

    def test_every_dependson_target_names_a_controller_on_its_own_level(self):
        """A dependency that resolves to nothing drops silently, and it drops
        in the UNDERSTATING direction.

        ControllerGroups.WithDependencies walks the edge list with an exact
        ordinal lookup. A target that matches no controller name is not an
        error there - it contributes nothing, so the closure stops early and
        the group's requirement comes out SMALLER than the level demands, and
        the fill can put progression on a location the player cannot reach.
        This makes the first dangling target fail here instead of in a seed.
        """
        for raw in data._LEVELS_RAW["levels"]:
            names = {c["name"] for c in raw["controllers"]}
            for c in raw["controllers"]:
                for target in c.get("dependsOn") or []:
                    self.assertIn(
                        target, names,
                        f"{raw['levelId']}: {c['name']} dependsOn "
                        f"{target!r}, which is not a controller on this level")

    def test_controller_names_with_surrounding_whitespace_are_these_exact_two(self):
        """A TRAP, PINNED. Do not "tidy" these names.

        Two controller names in levels.json carry a trailing space, harvested
        that way from the game's own GameObject names:

            Fridge Inside   "Stackables Tupperware Controller "
            Mirror          "Books + Box StackablesY "

        Both are also dependsOn targets (of Fridge Inside's Draggables and
        Mirror's ContainablesController), and each resolves only because the
        space is present identically on both sides of the comparison. The mod
        matches a solved controller by the same exact string against the live
        GameObject name, so trimming the table without trimming the game would
        break the match - and both failures are silent.

        So the rule is: this set may SHRINK only alongside a re-sweep that
        shows the game's own name changed. It must never grow by accident,
        which is what a whitespace-insensitive editor pass produces.
        """
        dirty = {
            (raw["levelId"], c["name"])
            for raw in data._LEVELS_RAW["levels"]
            for c in raw["controllers"]
            if c["name"] != c["name"].strip()
        }
        self.assertEqual(
            {
                ("Fridge Inside", "Stackables Tupperware Controller "),
                ("Mirror", "Books + Box StackablesY "),
            },
            dirty,
            "the set of controller names carrying surrounding whitespace "
            "moved; see the docstring before changing the expectation")

class TestItemNamesAgreeAcrossLanguages(unittest.TestCase):
    """The mod matches item names as literal strings.

    A mismatch does not raise anything - the item arrives, the log says so,
    and nothing happens: a pack name that does not match unlocks nothing.
    """

    def test_the_exported_item_names_are_the_ones_the_pool_uses(self):
        exported = data._NAMES_RAW["items"]
        self.assertEqual(
            {
                "pack": items.PROGRESSIVE_PACK,
                "credits": items.CREDITS_ITEM,
                "skip": items.SKIP,
                "catTrap": items.CAT_TRAP,
                "beatenToken": items.BEATEN_TOKEN,
                "hintPage": items.HINT_PAGE,
                "backgroundTrap": items.BACKGROUND_TRAP,
                "backgroundReset": items.BACKGROUND_RESET,
            },
            exported,
            "ALTTLArchipelago.Core.ItemNames and items.py disagree; regenerate "
            "names.json with dotnet run --project src/ALTTLArchipelago.DataTools -- names after checking "
            "which side is right",
        )
