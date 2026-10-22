"""With both DLC toggles off, ids and the draw match the recorded pre-DLC world.

Ids are positional (locations.py, items.py), so any change that shifts one
shows up here. Ids may move in a new release (the mod refuses a seed from
another world_version), so an UNINTENDED shift is what these tests catch: an
intended one is re-pinned in the golden, with the reason in its _comment
(fixtures/id-table-0.3.4.json, fixtures/plan-0.3.4.json).

The goldens are edited by hand, never regenerated: a regenerated golden agrees
with whatever the current code does, which is the thing being tested. There
is deliberately no ALTTL_WRITE_GOLDEN path here, unlike test_slot_data.

WHAT EACH ONE CATCHES:

- the id tables catch a DLC name minted in the wrong place: an ability item
  inserted into ABILITY_ITEMS instead of after HINT_PAGE, or DLC levels sorted
  ahead of the Credits location rather than after it.
- the draw catches a change to the random stream. Filtering DLC out in
  slots._eligible happens before any random call, so the candidate lists - and
  therefore every random.choice - should be untouched. "Should be" is what this
  file exists to disbelieve.
"""

import json
import os
import unittest

from . import bases
from .. import items, locations

# Every configuration/seed pair in the golden is checked (TestTheDrawNeverMoved).
# The draw is cheap because nothing is filled - only the plan is built - so
# there is no reason to sample. ALTTL_REGRESSION_SEEDS trims a local run to
# the first N seeds; CI does not set it.


def _golden(name):
    path = bases.fixture_path(name)
    if not os.path.isfile(path):
        raise unittest.SkipTest(f"{name} is missing; it is a frozen record of "
                                "the pre-DLC world and cannot be regenerated")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class TestTheIdTablesNeverMoved(unittest.TestCase):
    """Every id the golden records still means the same thing."""

    @classmethod
    def setUpClass(cls):
        cls.golden = _golden("id-table-0.3.4.json")

    def test_every_pre_dlc_location_keeps_its_id(self):
        moved = []
        for name, was in self.golden["locations"].items():
            now = locations.LOCATION_NAME_TO_ID.get(name)
            if now != was:
                moved.append(f"  {name}: {was} -> {now}")
        self.assertFalse(moved, self._why("location", moved))

    def test_every_pre_dlc_item_keeps_its_id(self):
        moved = []
        for name, was in self.golden["items"].items():
            now = items.ITEM_NAME_TO_ID.get(name)
            if now != was:
                moved.append(f"  {name}: {was} -> {now}")
        self.assertFalse(moved, self._why("item", moved))

    def test_every_pre_dlc_event_name_still_exists(self):
        """Events carry no address, but the mod matches them by name."""
        now = set(bases.event_names())
        missing = [n for n in self.golden["eventNames"] if n not in now]
        self.assertFalse(missing, "event names that disappeared:\n"
                         + "\n".join(f"  {n}" for n in missing))

    def test_new_names_were_appended_after_the_old_ones(self):
        """Anything new sits past the last id the golden records.

        The stronger statement of the two tests above: not merely that the old
        ids held, but that nothing was interleaved among them, which is the
        shape a future append has to preserve too.
        """
        last = max(self.golden["locations"].values())
        old = set(self.golden["locations"])
        early = sorted(n for n, i in locations.LOCATION_NAME_TO_ID.items()
                       if n not in old and i <= last)
        self.assertFalse(early, "new location names landed among the old ids "
                         "instead of after them:\n"
                         + "\n".join(f"  {n}" for n in early))

    @staticmethod
    def _why(kind, moved):
        return (f"{len(moved)} {kind} id(s) moved from the golden "
                f"(fixtures/id-table-0.3.4.json):\n" + "\n".join(moved)
                + f"\n\nIds are positional. A new {kind} name must be APPENDED, "
                "never inserted. If the shift is deliberate (a location "
                "removed on purpose), re-pin the golden and say why in its "
                "_comment; otherwise it is a bug.")


#: Golden configurations that asked for fewer puzzles (8) than puzzle_count
#: now allows. No yaml can produce these, so there is nothing to compare.
RETIRED_BELOW_THE_FLOOR = {"tiny run", "tiny run, pack size 1"}

#: Golden configurations whose option values are below the option's current
#: floor (pack_size 5, guaranteed_open_slots 4), the floors the generator
#: already raised them to. Skipped out loud, the same as the set above.
RETIRED_OUT_OF_RANGE = {"no guaranteed open slots", "pack size 1", "pack size 2"}

#: Golden configurations under their current name: the star goal counts stars
#: (collect_stars, stars_to_collect), and the two "max" ones state their
#: value, which is below the option's maximum. Neither change reaches the
#: draw, so each still draws exactly what the golden recorded.
RENAMED = {"star levels": "collect stars", "star everything": "every star",
           "star one": "one star", "star levels, no skips": "collect stars, no skips",
           "max guaranteed open slots": "guaranteed open slots 10",
           "max mechanic coverage": "mechanic coverage 6"}

#: guaranteed_open_slots' default when the golden was recorded.
GOLDEN_GUARANTEED_OPEN = 4

#: Golden entries whose first draw changed ON PURPOSE, each with why. Checked
#: the other way round: the plan must still DIFFER from the golden, so an entry
#: here cannot quietly turn into a skip for something that moved back.
MOVED_BY_DESIGN = {
    # Fixed endings: a part that is an ending of its own is no check, so the
    # opening counts fewer free checks (pool._free_checks) and grants a
    # starting ability where it did not, which reorders the opening.
    "short run|20260902": "fixed endings: fewer free opening checks, another grant",
    "short run|20260903": "fixed endings: fewer free opening checks, another grant",
}


class TestTheDrawNeverMoved(unittest.TestCase):
    """The same yaml and the same seed still draw the same run."""

    def test_every_configuration_draws_what_it_drew(self):
        # Imported here rather than at module scope: it pulls in Fill and the
        # world test harness, which a pure id-table check has no need of.
        from .test_fill_stress import CONFIGURATIONS, _generate

        golden = _golden("plan-0.3.4.json")
        limit = int(os.environ.get("ALTTL_REGRESSION_SEEDS", 0))
        seeds = golden["seeds"][:limit] if limit else golden["seeds"]

        # Every pair the golden holds for the seeds in play, NOT
        # len(CONFIGURATIONS) * len(seeds): configurations added after the
        # golden was recorded are not in it. What must not happen is a golden
        # entry going unchecked, which is what this counts.
        expected = sum(1 for key in golden["configurations"]
                       if int(key.rsplit("|", 1)[1]) in seeds)

        differences = []
        compared = 0
        for key, want in sorted(golden["configurations"].items()):
            name, seed = key.rsplit("|", 1)
            name = RENAMED.get(name, name)
            if int(seed) not in seeds:
                continue
            if name in RETIRED_BELOW_THE_FLOOR or name in RETIRED_OUT_OF_RANGE:
                # Counted, so the total below still proves nothing was
                # skipped silently - these are skipped out loud, by name.
                compared += 1
                continue
            if name not in CONFIGURATIONS:
                differences.append(f"  {name}: the configuration is gone")
                continue
            compared += 1
            # Under the guaranteed_open_slots default the golden was recorded
            # with (GOLDEN_GUARANTEED_OPEN; today's default is higher): the
            # first plan includes open_the_start's reorder, which that option
            # drives.
            options = dict(CONFIGURATIONS[name])
            options.setdefault("guaranteed_open_slots", GOLDEN_GUARANTEED_OPEN)
            world = _generate(options, int(seed))
            world = world.multiworld.worlds[world.player]
            got = [[s.level.level_id, s.instance, s.seed]
                   for s in world.plan]
            if key in MOVED_BY_DESIGN:
                if got == want["plan"]:
                    differences.append(
                        f"  {key}: listed in MOVED_BY_DESIGN but draws what "
                        f"0.3.4 drew again - remove the entry")
                continue
            if got != want["plan"]:
                differences.append(
                    f"  {key}: drew {len(got)} slot(s), expected "
                    f"{len(want['plan'])}; first difference at "
                    f"{self._first_difference(got, want['plan'])}")

        # A comparison loop that quietly matched nothing would pass, and a
        # green test that tested nothing is the failure this whole file is
        # insurance against.
        self.assertEqual(expected, compared,
                         f"only {compared} of {expected} golden pair(s) were "
                         "compared; a configuration the golden records has "
                         "gone missing, so this test is guarding less than it "
                         "claims")

        self.assertFalse(
            differences,
            f"{len(differences)} configuration(s) draw a different run than "
            "0.3.4 did with the same seed:\n" + "\n".join(differences)
            + "\n\nWith both DLC toggles off the draw must be identical. A "
            "difference means DLC content reached the random stream - check "
            "that slots._eligible filters it out BEFORE any random call.")

    @staticmethod
    def _first_difference(got, want):
        for i, (a, b) in enumerate(zip(got, want)):
            if a != b:
                return f"slot {i}: {a} instead of {b}"
        return f"slot {min(len(got), len(want))}: one run is longer"
