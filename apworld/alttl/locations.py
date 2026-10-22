"""The location table.

Ids are positional: they follow the order _build produces names in. They may
move between releases (the mod refuses a seed from another world_version);
_build's order keeps them still where it can.

The table is static: it covers every location any yaml could ever produce, not
the ones a particular seed uses. Archipelago's location_name_to_id is a
ClassVar shared by all seeds of the game, so it cannot depend on options or on
the draw. A name that a given seed does not use simply never becomes a real
location.

Names are content-based rather than positional - "Medicine Cabinet - Blue
Bottles", not "Slot 07 - Part 3" - because slot 7 holds a different puzzle in
every seed. Position is carried per-seed by extend_hint_information instead,
so a hint reads "... at Medicine Cabinet - Blue Bottles in <player>'s World at
Pack 2, puzzle 4".
"""

from typing import Dict, List, Set

from . import data

BASE_ID = 4_050_000
LOCATION_BASE_ID = BASE_ID + 1000

BEATEN = "Beaten"
ACHIEVEMENT = "Achievement"


def instance_tag(level: data.Level, instance: int) -> str:
    """"Books (Randomized)" for the first, "Books (Randomized) #2" after."""
    return level.display if instance <= 1 else f"{level.display} #{instance}"


def part_name(level: data.Level, instance: int, part: str) -> str:
    return f"{instance_tag(level, instance)} - {part}"


def beaten_name(level: data.Level, instance: int) -> str:
    """An event location, address None, granting one Level Beaten token."""
    return f"{instance_tag(level, instance)} - {BEATEN}"


def star_event_name(solution: str) -> str:
    """An event location beside one solution, address None, granting one
    Star token; only made under the Collect Stars goal."""
    return f"{solution} (Star)"


def achievement_name(level: data.Level, instance: int, display: str) -> str:
    """One of the game's achievements as a check, when the yaml asks for them.
    The kind is in the name: an achievement's own ("Show Off") could pass for
    a part."""
    return f"{instance_tag(level, instance)} - {ACHIEVEMENT}: {display}"


def achievement_names_for(level: data.Level, instance: int) -> List[str]:
    """This instance's achievement checks; only used under `achievements`."""
    return [achievement_name(level, instance, display)
            for _id, display in level.achievements]


def ending_name(level: data.Level, instance: int, suffix: str) -> str:
    """One ending's location: "Spoons - Solution: Stacked", or numbered
    ("Solution 2") for a level with no ending table."""
    return f"{instance_tag(level, instance)} - {suffix}"


def ending_names_for(level: data.Level, instance: int) -> List[str]:
    return [ending_name(level, instance, suffix) for _id, suffix, _group in level.endings]


def names_for(level: data.Level, instance: int) -> List[str]:
    """The real, checkable locations one instance of a level contributes.

    One per ending, always, plus one per group in level.part_locations (only
    on a level with more than one group; see Level.part_locations).
    """
    out = ending_names_for(level, instance)
    if level.has_parts:
        out += [part_name(level, instance, p) for p in level.part_locations]
    return out


def _build() -> List[str]:
    """Every location name any yaml could produce, in id order.

    Base content, then Credits, then DLC, then achievements, so the base
    game's ids (Credits included) do not move when DLC levels or achievements
    are added.

    Within each block, ordered by the game's own level index, so the sequence
    does not depend on display names. DLC indices start at 1100, past the base
    game's highest (1022), so the blocks do not interleave anyway; the split
    is about where Credits sits.
    """
    base: List[str] = []
    dlc: List[str] = []
    awarded: List[str] = []
    for level in sorted(data.LEVELS, key=lambda l: l.level_index):
        target = dlc if level.dlc else base
        for instance in range(1, level.max_instances + 1):
            target.extend(names_for(level, instance))
            awarded.extend(achievement_names_for(level, instance))
    return base + [data.CREDITS] + dlc + awarded


ALL_NAMES: List[str] = _build()

LOCATION_NAME_TO_ID: Dict[str, int] = {
    name: LOCATION_BASE_ID + i for i, name in enumerate(ALL_NAMES)
}


def _name_groups() -> Dict[str, Set[str]]:
    """One group per puzzle, plus one per source.

    Without groups, a player excluding a puzzle they dislike has to list every
    solution and part of it by hand. Archipelago resolves these for
    `exclude_locations` and `priority_locations` itself (LocationSet sets
    `convert_name_groups`), so naming the puzzle is the whole implementation.

    Keyed by the puzzle's DISPLAY name, which is what a player sees on the
    card and in the spoiler. A generator drawn several times has an instance
    tag per copy ("Books (Randomized) #2"), and each instance is its own
    group: they are different puzzles to play even though they share art.
    """
    groups: Dict[str, Set[str]] = {}
    for level in sorted(data.LEVELS, key=lambda l: l.level_index):
        for instance in range(1, level.max_instances + 1):
            names = names_for(level, instance) + achievement_names_for(level, instance)
            if not names:
                continue
            groups.setdefault(instance_tag(level, instance), set()).update(names)
            for key in _source_group_names(level.source):
                groups.setdefault(key, set()).update(names)
            awarded = achievement_names_for(level, instance)
            if awarded:
                groups.setdefault("Achievements", set()).update(awarded)
    return groups


#: How a source is spelled to a player, where str.capitalize() would get it
#: wrong: the game's own installer calls them DLC1 and DLC2, not "Dlc1".
_SOURCE_DISPLAY: Dict[str, str] = {"dlc1": "DLC1", "dlc2": "DLC2"}


def _source_group_names(source: str) -> List[str]:
    """The group keys one source contributes, preferred spelling first.

    Both spellings are emitted for the two DLC sources ("DLC1" and "Dlc1"),
    so a yaml naming either resolves. Archipelago rejects a location option
    naming something that is neither a location nor a group
    (Options.VerifyKeys.verify), so without the alias a yaml written against
    "Dlc1" would fail to generate.
    """
    pretty = _SOURCE_DISPLAY.get(source, source.capitalize())
    legacy = source.capitalize()
    return [pretty] if pretty == legacy else [pretty, legacy]


LOCATION_NAME_GROUPS: Dict[str, Set[str]] = _name_groups()

