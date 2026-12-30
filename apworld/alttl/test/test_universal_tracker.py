"""Universal Tracker support: the world rebuilt from slot data against its seed.

Universal Tracker (UT) is not installed here, so `track` follows the steps its
TrackerCore takes: one player with a default yaml, the seed's slot data in
multiworld.re_gen_passthrough, the generation steps up to generate_basic, and
the exclusions applied after set_rules. tools/ut_check.py drives the real UT.
"""

import json
import random
import unittest

from BaseClasses import CollectionState, LocationProgressType
from test.general import gen_steps, setup_multiworld
from worlds.AutoWorld import call_all
from worlds.generic.Rules import exclusion_rules

from .. import ALTTLWorld, data, items, locations, universal_tracker

STEPS = tuple(step for step in gen_steps if step != "pre_fill")

#: Yamls that between them turn every kind of check and gate on and off.
MIXES = {
    "default": {},
    "stars": {"goal": "collect_stars", "stars_to_collect": 20, "puzzle_count": 30},
    "stars clamped": {"goal": "collect_stars", "stars_to_collect": 300,
                      "puzzle_count": 10},
    "no locks": {"ability_locks": False, "puzzle_count": 20, "levels_to_beat": 15},
    "both dlcs": {"cupboards_and_drawers": True, "seeing_stars": True,
                  "cupboards_weight": 100, "stars_weight": 100, "achievements": True,
                  "puzzle_count": 60, "pack_size": 8, "levels_to_beat": 30},
    "repeats": {"generator_weight": 100, "archive_weight": 0, "base_weight": 0,
                "mechanic_coverage": 0, "goal": "collect_stars",
                "achievements": True, "starting_abilities": 4},
}

#: Read by the mod alone, so UT's world keeps its own yaml's value.
NOT_RESTORED = {"ability_locks", "cupboards_and_drawers", "seeing_stars"}


def generate(seed: int = 1, **yaml):
    return setup_multiworld(ALTTLWorld, STEPS, seed, yaml).worlds[1]


def slot_data_of(world) -> dict:
    """Slot data as a client receives it."""
    return json.loads(json.dumps(world.fill_slot_data()))


def start_tracking(slot_data: dict, mode: str = "default"):
    """The multiworld UT prepares, before its first generation step."""
    multiworld = setup_multiworld(ALTTLWorld, (), 999, {})
    multiworld.generation_is_fake = True
    multiworld.enforce_deferred_connections = mode
    multiworld.re_gen_passthrough = {
        ALTTLWorld.game: ALTTLWorld.interpret_slot_data(slot_data)}
    return multiworld


def track(slot_data: dict, mode: str = "default"):
    multiworld = start_tracking(slot_data, mode)
    for step in STEPS:
        call_all(multiworld, step)
        if step == "set_rules":
            exclusion_rules(multiworld, 1,
                            multiworld.worlds[1].options.exclude_locations.value)
    return multiworld.worlds[1]


def in_logic(world, held) -> set:
    """Every location and event in reach while holding these items."""
    state = CollectionState(world.multiworld)
    for name in held:
        state.collect(world.create_item(name), True)
    placed = world.multiworld.get_locations(1)
    state.sweep_for_advancements([l for l in placed if l.address is None])
    return {l.name for l in placed if l.can_reach(state)}


def everything(world) -> list:
    return [i.name for i in world.multiworld.itempool if i.advancement]


def inventories(world, count: int) -> list:
    """Empty, full, and `count` partial inventories from this seed's own pool."""
    pool = sorted(everything(world))
    rng = random.Random(7)
    return [[], pool, *(rng.sample(pool, rng.randint(1, len(pool) - 1))
                        for _ in range(count))]


def report(world, value) -> None:
    world.reconnect_found_entrances("alttl_goal_0_1", value)


class TestRoundTrip(unittest.TestCase):
    def test_the_seed_is_restored_and_opens_for_the_same_items(self):
        for label, yaml in MIXES.items():
            with self.subTest(label):
                seed = generate(**yaml)
                slot_data = slot_data_of(seed)
                tracked, counted = track(slot_data), track(slot_data, mode="off")

                again = slot_data_of(tracked)
                self.assertEqual({k: v for k, v in slot_data.items() if k not in NOT_RESTORED},
                                 {k: v for k, v in again.items() if k not in NOT_RESTORED})
                # Only the seed's puzzles, so a DLC or a repeat it lacks can
                # never be listed.
                self.assertEqual(
                    [(l.name, l.address) for l in seed.multiworld.get_locations(1)],
                    [(l.name, l.address) for l in tracked.multiworld.get_locations(1)])

                for held in inventories(seed, 12):
                    expected = in_logic(seed, held)
                    # "off" counts reachable events, as generation does.
                    self.assertEqual(expected, in_logic(counted, held))
                    self.assertEqual(expected - {data.CREDITS}, in_logic(tracked, held))

    def test_nothing_is_drawn(self):
        multiworld = start_tracking(slot_data_of(generate()))
        world = multiworld.worlds[1]
        before = world.random.getstate(), multiworld.random.getstate()
        call_all(multiworld, "generate_early")
        self.assertEqual(before, (world.random.getstate(), multiworld.random.getstate()))

    def test_the_slot_data_stays_as_it_was(self):
        """UT compares it to recognise a seed it has already built."""
        slot_data = slot_data_of(generate(exclude_locations=["Credits"]))
        before = json.dumps(slot_data)
        world = track(slot_data)
        world.options.exclude_locations.value.clear()
        world.live_abilities.clear()
        world.starting_abilities.clear()
        for req in world.requirements.values():
            req["abilities"].append("changed")
        self.assertEqual(before, json.dumps(slot_data))

    def test_a_generation_is_not_tracked(self):
        world = generate()
        self.assertIsNone(universal_tracker.passthrough(world))
        self.assertFalse(universal_tracker.counts_reported(world))
        for hook in ("ut_goal_done", "location_id_to_alias", "ut_check_order"):
            self.assertFalse(hasattr(world, hook), hook)
        world.multiworld.re_gen_passthrough = {"Another Game": {"a": 1}}
        self.assertIsNone(universal_tracker.passthrough(world))


class TestCredits(unittest.TestCase):
    """The credits wait for what the mod reports, not for what is in reach."""

    GOALS = {"levels_to_beat": {"puzzle_count": 10, "levels_to_beat": 6},
             "stars_to_collect": {"puzzle_count": 10, "goal": "collect_stars",
                                  "stars_to_collect": 6}}

    def test_the_reported_count_opens_them(self):
        for key, yaml in self.GOALS.items():
            slot_data = slot_data_of(generate(**yaml))
            needed = slot_data[key]
            self.assertEqual(6, needed)
            for mode in ("default", "on"):
                world = track(slot_data, mode)
                held = everything(world)
                without_item = [n for n in held if n != items.CREDITS_ITEM]
                with self.subTest(goal=key, mode=mode):
                    self.assertNotIn(data.CREDITS, in_logic(world, held))
                    for value, opens in ((needed - 1, False), (needed, True),
                                         (needed + 1, True), (0, False), (needed, True),
                                         (None, False), ("9", False), (True, False),
                                         ([9], False)):
                        report(world, value)
                        self.assertEqual(opens, data.CREDITS in in_logic(world, held), value)
                    report(world, needed)
                    self.assertNotIn(data.CREDITS, in_logic(world, without_item))
                    # A Skip can finish a puzzle whose items are not held.
                    self.assertIn(data.CREDITS, in_logic(world, [items.CREDITS_ITEM]))

    def test_with_deferred_entrances_off_the_report_is_ignored(self):
        for key, yaml in self.GOALS.items():
            with self.subTest(goal=key):
                world = track(slot_data_of(generate(**yaml)), mode="off")
                self.assertIn(data.CREDITS, in_logic(world, everything(world)))
                report(world, 99)
                # The free opening holds five puzzles, one short.
                if key == "levels_to_beat":
                    self.assertNotIn(data.CREDITS, in_logic(world, [items.CREDITS_ITEM]))

    def test_two_worlds_never_share_a_report(self):
        slot_data = slot_data_of(generate())
        first, second = track(slot_data), track(slot_data)
        report(first, 99)
        self.assertEqual((99, 0), (first.ut_goal_done, second.ut_goal_done))

    def test_the_key_takes_the_servers_team_and_slot(self):
        """The mod's half is GoalReport.Key, pinned to the same text in the Core
        tests."""
        self.assertEqual("alttl_goal_0_3",
                         ALTTLWorld.found_entrances_datastorage_key.format(player=3, team=0))


class TestExcluded(unittest.TestCase):
    def test_the_seeds_exclusions_are_restored(self):
        seed = generate()
        here = seed.location_names_in_use[0]
        absent = next(n for n in locations.ALL_NAMES
                      if n not in seed.location_names_in_use)
        seed = generate(exclude_locations=[here, absent])
        slot_data = slot_data_of(seed)
        self.assertEqual(sorted([here, absent]), slot_data["exclude_locations"])
        self.assertEqual({here}, {
            l.name for l in track(slot_data).multiworld.get_locations(1)
            if l.progress_type == LocationProgressType.EXCLUDED})


class TestListing(unittest.TestCase):
    """What UT shows beside a check, and the order it lists them in."""

    def setUp(self):
        self.seed = generate(**MIXES["both dlcs"])
        self.world = track(slot_data_of(self.seed))

    def test_every_check_shows_the_position_its_hint_has(self):
        hints: dict = {}
        self.seed.extend_hint_information(hints)
        self.assertEqual(hints[1], self.world.location_id_to_alias)
        self.assertEqual({l.address for l in self.seed.multiworld.get_locations(1)
                          if l.address is not None}, set(hints[1]))
        self.assertTrue([a for a in hints[1]
                         if " - Achievement: " in self.world.location_id_to_name[a]])

    def test_checks_sort_in_track_order_with_the_credits_last(self):
        events = set(self.world.event_names_in_use)
        want = [n for n in self.world.requirements if n not in events] + [data.CREDITS]
        aliases = self.world.location_id_to_alias
        # As UT builds the line it asks to sort.
        lines = {f"{name} ({aliases[self.world.location_name_to_id[name]]})": name
                 for name in sorted(want)}
        ordered = sorted([*lines, "no check"],
                         key=lambda line: self.world.custom_ut_sort("The Tidying", line))
        self.assertEqual([*want, None], [lines.get(line) for line in ordered])


class TestRefused(unittest.TestCase):
    def message(self, slot_data: dict) -> str:
        with self.assertRaises(Exception) as caught:
            track(slot_data)
        return getattr(caught.exception, "message", None) or str(caught.exception)

    def test_each_missing_key_is_named(self):
        slot_data = slot_data_of(generate())
        for key in universal_tracker.REQUIRED_KEYS:
            with self.subTest(key):
                text = self.message({k: v for k, v in slot_data.items() if k != key})
                self.assertIn(f"has no {key}.", text)
        self.assertIn(", ".join(universal_tracker.REQUIRED_KEYS), self.message({}))

    def test_another_version_is_refused_by_name(self):
        text = self.message(dict(slot_data_of(generate()), world_version="0.0.1"))
        self.assertIn("0.0.1", text)
        self.assertIn(data.WORLD_VERSION, text)


if __name__ == "__main__":
    unittest.main()
