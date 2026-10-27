"""The game's content, loaded from the shared data files.

Three files, all in data/, shared with the C# mod so the generator and the
game cannot disagree about what exists:

  levels.json     measured from the game by the DevTools levelsweep command
  abilities.json  the authored ability grouping
  names.json      exported by ALTTLArchipelago.DataTools from Core's naming

data/proven-requirements.json sits beside them but is not loaded here and not
packaged into the .apworld: it is hand-test evidence the tests and tools read.

Nothing here reimplements naming or grouping logic: the display-name rules are
fiddly (camel splitting, pack prefixes moving to suffixes, a per-level
collision fallback) and a second implementation would drift. These strings are
Archipelago location names, so drift would mean the generator and the mod
disagreeing about what a check is called.
"""

import json
import pkgutil
from typing import Dict, FrozenSet, Iterable, List, Optional, Tuple


def _load(name: str) -> dict:
    """Read one of the shared data files.

    Via pkgutil, not open(): a shipped world is a zip-imported .apworld, where
    these files have no path on disk and open() fails. A development checkout
    works either way, so only the packaged build shows the difference.
    """
    raw = pkgutil.get_data(__package__, f"data/{name}")
    if raw is None:      # pragma: no cover - a packaging error, not a run-time one
        raise FileNotFoundError(f"{name} is missing from the alttl world package")
    return json.loads(raw.decode("utf-8"))


def _world_version() -> str:
    """This world's version, from the manifest that ships with it.

    Read rather than hardcoded so it cannot drift: archipelago.json is one of
    the three files tools/check-version.py pins together, so this is the same
    number the mod's assembly carries. The mod compares them at connect -
    location ids move between releases, and a mismatched pair plays a subtly
    wrong game otherwise.

    pkgutil, not open(), for the same reason as _load: a shipped world is a
    zip and its files have no path on disk. An unreadable manifest yields ""
    rather than raising - the mod treats an unknown version as "cannot say"
    and allows the run, and failing to generate over a missing string would
    be far worse than the mismatch it guards against.
    """
    try:
        raw = pkgutil.get_data(__package__, "archipelago.json")
        if raw is None:
            return ""
        return str(json.loads(raw.decode("utf-8")).get("world_version", ""))
    except Exception:       # pragma: no cover - a packaging error only
        return ""


WORLD_VERSION: str = _world_version()

_LEVELS_RAW = _load("levels.json")
_ABILITIES_RAW = _load("abilities.json")
_NAMES_RAW = _load("names.json")

#: Highest number of times one generator may appear in a run. The static
#: location table names every instance up front, so this is a correctness
#: bound rather than a preference.
MAX_GENERATOR_INSTANCES: int = _NAMES_RAW["maxGeneratorInstances"]

#: Levels the game marks randomizable whose layout the seed does not change
#: (two seeds give the same layout; Figurines' figures settle slightly
#: differently on every load, same seed or not). They are still launched
#: seeded, but drawn at most once, since a second copy would be the same
#: puzzle.
FIXED_LAYOUT: FrozenSet[str] = frozenset({
    "DLC1 Trophy Cabinet",
    "DLC2 Water Glasses",
    "DLC2 Figurines",
    "DLC2 Bread Crusts",
})

CREDITS: str = _NAMES_RAW["credits"]

#: levelId -> [(achievement id, display name)], the game achievements that
#: are checks when the yaml turns `achievements` on. From Core's
#: AchievementChecks (whose summary says why each is in and what was left
#: out), by way of names.json.
ACHIEVEMENTS: Dict[str, List[Tuple[str, str]]] = {
    level_id: [(entry["id"], entry["display"]) for entry in entries]
    for level_id, entries in _NAMES_RAW.get("achievements", {}).items()
}

#: Ability name -> the ObjectController classes it unlocks. The BASE GAME's
#: twelve only; DLC mechanics are below.
ABILITY_CLASSES: Dict[str, List[str]] = _ABILITIES_RAW["abilities"]

#: Ability names in a stable order; items.py assigns item ids in this order.
ABILITIES: List[str] = list(ABILITY_CLASSES)

#: DLC key -> the abilities that DLC introduces -> their controller classes.
#: A DLC with no new mechanic is present with an empty mapping rather than
#: absent, so "this DLC adds nothing" is recorded rather than missing.
DLC_ABILITY_CLASSES: Dict[str, Dict[str, List[str]]] =     _ABILITIES_RAW.get("dlcAbilities", {})

#: Every DLC ability, ordered by DLC key. items.py assigns their item ids after
#: the base abilities'.
DLC_ABILITIES: List[str] = [
    a for key in sorted(DLC_ABILITY_CLASSES)
    for a in DLC_ABILITY_CLASSES[key]
]

#: Base twelve, then DLC. Anything asking "what abilities exist" wants this;
#: anything allocating an item id wants the two lists separately.
ALL_ABILITIES: List[str] = ABILITIES + DLC_ABILITIES

_ALL_ABILITY_CLASSES: Dict[str, List[str]] = dict(ABILITY_CLASSES)
for _key in sorted(DLC_ABILITY_CLASSES):
    _ALL_ABILITY_CLASSES.update(DLC_ABILITY_CLASSES[_key])

#: Controller class -> the ability that gates it. A class ABSENT from this map
#: needs no ability: abilities.json's "baseline" list (Draggables,
#: GenericLevelObjects) is the pick-up-and-put-down verb every player always
#: has, so it is never an item and has no entry here.
_CLASS_TO_ABILITY = {c: a for a, cs in _ALL_ABILITY_CLASSES.items() for c in cs}

#: Classes that are not puzzles at all, such as camera-pan helpers.
NOT_PUZZLES: FrozenSet[str] = frozenset(_ABILITIES_RAW["notPuzzles"])


class Level:
    """One level, with everything the generator needs to place it."""

    __slots__ = ("level_id", "level_index", "source", "dlc", "solution_count",
                 "display", "part_locations", "endings",
                 "finishes_alone", "part_abilities", "abilities",
                 "enforced_abilities", "enforced_part_abilities",
                 "controller_group", "freed_by", "not_locations", "hint_images")

    def __init__(self, raw: dict):
        self.level_id: str = raw["levelId"]
        self.level_index: int = raw["levelIndex"]
        # generator | archive | base | dlc1 | dlc2
        self.source: str = raw["source"]

        # Which DLC the player must own, or "" for base content. NOT derivable
        # from source: four DLC levels carry the game's randomizer flag, so
        # their source is "generator" while they still need Seeing Stars or
        # Cupboards and Drawers installed.
        self.dlc: str = raw.get("dlc", "")

        self.solution_count: int = raw["solutionCount"]

        names = _NAMES_RAW["levels"][self.level_id]
        self.display: str = names["display"]

        # Controller groups, in the order names.json lists them (written by
        # src/ALTTLArchipelago.DataTools), so "the Nth group" means the same
        # thing on both sides. dict preserves insertion order, and DataTools
        # emits them sorted.
        parts_raw = names["parts"]

        # The groups that are checks of their own: on a level with more than
        # one group, every group that is not itself an ending. A group that IS
        # an ending (Spoons' Stacked) is checked by that ending's location
        # alone, and one done only as part of the Solution (Mirror's "Little
        # Things") has no check of its own.
        self.part_locations: List[str] = [
            p["display"] for p in parts_raw.values()
            if not p.get("ending") and not p.get("solutionOnly")
        ] if len(parts_raw) > 1 else []

        # (solution id or None, location suffix, group display or None), one
        # per ending, from the ending table DataTools exports into names.json.
        # A level with none in the export keeps numbered solutions; generated
        # puzzles have one too (DataTools EndingTable).
        endings_raw = names.get("endings")
        if endings_raw:
            self.endings: List[Tuple[Optional[str], str, Optional[str]]] = [
                (e["id"], e["location"],
                 parts_raw[e["group"]]["display"] if e.get("group") else None)
                for e in endings_raw]
        else:
            self.endings = [(None, f"Solution {n}", None)
                            for n in range(1, self.solution_count + 1)]

        # The groups that finish the level ALONE, measured by forcing each one
        # on its own (levels.json "finishesAlone", from
        # fixtures/forceability.jsonl). Only an ending named for one of these
        # asks just its group's abilities; every other ending needs the whole
        # level (rules.requirements). Sharp Pencils' pencil order is an ending
        # yet finishes nothing until the shavings are gone.
        alone = set(raw.get("finishesAlone") or ())
        self.finishes_alone: FrozenSet[str] = frozenset(
            p["display"] for p in parts_raw.values()
            if alone & set(p.get("members") or ()))

        # What each group needs ON ITS OWN, which is usually far less than the
        # level as a whole (test_fill_stress.test_the_measured_split_holds pins
        # the split). DataTools computes these, including the closure over
        # one-way dependencies, so the requirement is not re-derived here.
        # Keyed by display name because that is what the location name is
        # built from; unique within a level.
        self.part_abilities: Dict[str, FrozenSet[str]] = {
            p["display"]: frozenset(p["abilities"]) for p in parts_raw.values()
        }

        # Which group each controller belongs to, keyed by the controller's
        # GameObject name. This is what the mod resolves a solved-controller
        # event with: the event carries a GameObject, not a group, and a
        # mutually-dependent pair is two controllers wearing one group.
        # Exported by DataTools alongside the names so the two cannot
        # disagree.
        self.controller_group: Dict[str, str] = {
            member: p["display"]
            for p in parts_raw.values()
            for member in p["members"]
        }

        # Groups whose every piece another group holds too (levels.json
        # "freedBy", from play): the lock frees a piece when ANY group using
        # it is unlocked, so Spoons' Size (Elastic) spoons move for Stacking
        # as well as Ordering (rules.or_abilities). By group display.
        self.freed_by: Dict[str, List[str]] = {
            self.controller_group.get(group, group):
                [self.controller_group.get(o, o) for o in others]
            for group, others in (raw.get("freedBy") or {}).items()
        }

        # Controllers the game registers that are deliberately no location
        # (notALocation in levels.json): solved the moment the level opens, or
        # never reported solved at all. Sent so the mod's audit does not call
        # them a mismatch.
        self.not_locations: FrozenSet[str] = frozenset(
            c["name"] for c in raw["controllers"] if c.get("notALocation"))

        # How many hint pages this level's notepad holds: most have one, some
        # up to five.
        #
        # The maximum of two sources. LevelInterface.HintImages reports zero
        # for six generator puzzles (Procedural Grid Puzzle and the five
        # "(Randomized)" levels), whose LevelRandomizer keeps its own pages
        # and answers GetRandomizerHints() instead (levels.json
        # randomizerHints). randomizerHints is what the generated layout
        # shows; randomizerHintPool is the larger authored list it draws from
        # (Books holds seven and shows two). The shown count is used: pages are
        # fungible across the run, so being a page light occasionally costs
        # less than inflating every seed.
        self.hint_images: int = max(raw.get("hintImages", 0),
                                    raw.get("randomizerHints", 0))

        # Abilities the level table lists that the game does not actually
        # enforce here: every piece of the gated group is also held by a group
        # the player can always move, and the lock frees a piece when any
        # group holding it is unlocked. Only hand-tested entries go in (the
        # evidence is in proven-requirements.json or, for the earliest ones,
        # docs/history/gate-sharing.md): understating a requirement lets the
        # fill put an item somewhere unreachable, and
        # tools/probe-object-sharing.py cannot see a shut drawer.
        bypassed = frozenset(raw.get("bypassedAbilities", []))

        # Every ability the level needs to be finished: the union over its
        # registered controllers, plus extraAbilities for what the sweep cannot
        # see (a phased level registers only its first phase; see
        # LevelInfo.ExtraAbilities in DataTools). This is the DRAW view that
        # slots.py uses for coverage and gap-filling; bypasses are not
        # subtracted here.
        self.abilities: FrozenSet[str] = frozenset(
            [
                _CLASS_TO_ABILITY[c["type"]]
                for c in raw["controllers"]
                if c["type"] in _CLASS_TO_ABILITY and c["type"] not in NOT_PUZZLES
            ]
            + list(raw.get("extraAbilities", []))
        )

        # The REQUIREMENT view that rules.py reads: the draw view minus
        # bypassed. Kept apart from `abilities` so a bypass changes the logic
        # without changing the draw. The mod withholds a check the logic calls
        # unreachable, so an overstated requirement here makes a player wait
        # for an ability the puzzle never needed.
        self.enforced_abilities: FrozenSet[str] = self.abilities - bypassed
        self.enforced_part_abilities: Dict[str, FrozenSet[str]] = {
            part: a - bypassed for part, a in self.part_abilities.items()
        }

    @property
    def seeded(self) -> bool:
        """Launched with a baked seed and a forced reload, as the game's
        randomizable levels need - including the four in FIXED_LAYOUT."""
        return self.source == "generator"

    @property
    def repeatable(self) -> bool:
        """Generators produce a fresh puzzle per seed, so they may repeat -
        except the ones whose layout the seed does not change."""
        return self.seeded and self.level_id not in FIXED_LAYOUT

    @property
    def draw_source(self) -> str:
        """Which source weight rolls this level in the draw's second pass.

        A DLC level is drawn under its DLC's weight whatever its `source`, so
        a DLC weight of 0 also keeps out the FIXED_LAYOUT levels, whose source
        is "generator".
        """
        return self.dlc.lower() if self.dlc else self.source

    @property
    def max_instances(self) -> int:
        return MAX_GENERATOR_INSTANCES if self.repeatable else 1

    @property
    def achievements(self) -> List[Tuple[str, str]]:
        """(achievement id, display name) for each achievement this puzzle
        awards that is a check under `achievements`; usually none."""
        return ACHIEVEMENTS.get(self.level_id, [])

    @property
    def has_parts(self) -> bool:
        """Whether this level contributes controller checks.

        Only levels with more than one group do, and only with groups that are
        not endings of their own. On a single-group level the group check and
        the solution check are the same event, and minting both would double
        count.
        """
        return bool(self.part_locations)

    @property
    def fixed_endings(self) -> bool:
        """Endings named for what they are, rather than numbered."""
        return any(ending_id is not None or not suffix.startswith("Solution ")
                   for ending_id, suffix, _group in self.endings)

    def __repr__(self) -> str:      # pragma: no cover - debugging aid
        return f"<Level {self.level_id!r} {self.source}>"


LEVELS: List[Level] = [Level(r) for r in _LEVELS_RAW["levels"]]
BY_ID: Dict[str, Level] = {l.level_id: l for l in LEVELS}


def gap_abilities(pool: Iterable[Level]) -> List[str]:
    """Abilities no generator IN THIS POOL can make.

    Stacking, Containers, Drawer and Jigsaw for the base game. The draw
    reserves slots for these, because a mechanic only hand-made levels have
    turns up by luck or not at all.

    A function of the pool, not a constant over the whole catalogue:
    Distributing exists only with Seeing Stars on, and a generator a DLC
    brings must take its mechanic off this list only for players who enabled
    that DLC.
    """
    present = frozenset(a for l in pool for a in l.abilities)
    made = frozenset(a for l in pool if l.repeatable for a in l.abilities)
    # PRESENT AND NOT MADE. An ability no level in the pool has at all is not
    # scarce, it is absent: there is nothing to reserve, so it stays off the
    # list. Distributing is exactly that case for any run without Seeing Stars.
    return [a for a in ALL_ABILITIES if a in present and a not in made]


def classes_for(ability: str) -> List[str]:
    """The ObjectController classes an ability unlocks, base or DLC.

    ABILITY_CLASSES alone would KeyError on a DLC ability, and slot_data asks
    this for every ability the run actually uses.
    """
    return _ALL_ABILITY_CLASSES[ability]


#: The seasonal event packs, and the level-id prefix identifying each. Used by
#: the archive_packs option; the display names already read as "(Good Tidings)".
ARCHIVE_PACKS: Dict[str, str] = {
    "good_tidings": "GoodTidings_",
    "trick_or_tidy": "TrickOrTidy_",
    "merry_mess": "MerryMess_",
    "drawer_chores": "NeatStreak_",
    "something_eggstra": "SomethingEggstra ",
    "snack_pack": "SnackPack ",
}


def pack_of(level: Level) -> Optional[str]:
    for key, prefix in ARCHIVE_PACKS.items():
        if level.level_id.startswith(prefix):
            return key
    return None
