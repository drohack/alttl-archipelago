"""The item table.

Ids are positional in _ALL_NAMES. They may move between releases: the mod
refuses a seed from another world_version. New names are appended so existing
ids stay put when nothing forces a move.

Item names carry no numbers. "Skip", never "Skip x3"; the amounts that matter
travel in slot_data, so ids stay identical whatever a player's yaml says.
"""

from typing import Dict, List, Set

from BaseClasses import ItemClassification

from . import data

BASE_ID = 4_050_000

#: Opens the next block of puzzles - every block the same size, including the
#: free opening; see pack_boundaries. One repeated item rather than distinct
#: named packs, so the track always fills left to right.
PROGRESSIVE_PACK = "Progressive Puzzle Pack"

#: Unlocks the credits card. Its own item rather than riding the last pack, so
#: it can arrive from any world at any point; the card still stays locked until
#: the goal's count is met (puzzles beaten, or stars under Collect Stars),
#: which is what actually gates the goal.
CREDITS_ITEM = "Credits"

#: Clears a puzzle. Logic-neutral - packs arrive from the multiworld rather
#: than from beating anything. A skipped puzzle DOES count towards the credits
#: requirement - see SkipCount in options.py for why, and for the trade that
#: makes.
SKIP = "Skip"

#: The cat walks in and knocks your arrangement over. The game's own idea of an
#: interruption. Costs time, never progress.
CAT_TRAP = "Cat Trap"

#: Uncovers one page of one puzzle's hint notepad. The game's own unit: a
#: level's notepad is an array of HintPage objects, each with its own erasable
#: scribble, so "a page" is a thing the game already counts rather than a
#: currency invented here. Without one the notepad still opens - the player can
#: see a hint exists and how many pages - but the scribble will not wipe.
HINT_PAGE = "Hint Page"

ABILITY_ITEMS: List[str] = list(data.ABILITIES)

#: Abilities the DLCs introduce. Appended after the base item names in
#: _ALL_NAMES rather than merged into ABILITY_ITEMS, which sits mid-sequence:
#: a name added there would move every id after it.
DLC_ABILITY_ITEMS: List[str] = list(data.DLC_ABILITIES)

#: Recolours every backdrop in the game - the puzzle, the pause screen and the
#: level select - using the game's own palette so the result never looks
#: foreign. A trap because the puzzle backdrop can land on a colour close to
#: the pieces and hide them.
BACKGROUND_TRAP = "Background Change Trap"

#: Spent from the pause menu to put every backdrop back to the game's own
#: colour: the deliberate undo for Background Change Traps. The filler that
#: pool.filler_sequence and get_filler_item_name hand out.
BACKGROUND_RESET = "Background Reset Token"

#: The Background Change Trap's span of the id sequence: a list, though it
#: holds one name, because it sits at a fixed place in _ALL_NAMES. Despite the
#: name, classification() makes it a trap; the filler Archipelago asks for
#: beyond the pool is BACKGROUND_RESET (pool.filler_sequence).
FILLER_ITEMS: List[str] = [
    BACKGROUND_TRAP,
]

TRAP_ITEMS: List[str] = [CAT_TRAP]

#: One copy per level instance, granted by an event location. The credits gate
#: counts these, which spends no pool slots and forces the fill to spread
#: progression across the run rather than bunching it.
BEATEN_TOKEN = "Level Beaten"

#: One copy per solution, granted by an event beside it, only under the
#: Collect Stars goal: the credits gate counts these the way it counts Level
#: Beaten under the other goal.
STAR_TOKEN = "Star"

#: Names a player can use anywhere a single item name works - !hint,
#: start_inventory, item_links, plando. Without them Archipelago supplies only
#: "Everything", and "any ability" is the group someone actually reaches
#: for.
#:
#: Built from the same lists the pool is, so a new trap or ability joins its
#: group without anyone remembering to add it here.
ITEM_NAME_GROUPS: Dict[str, Set[str]] = {
    "Abilities": set(ABILITY_ITEMS) | set(DLC_ABILITY_ITEMS),
    "Traps": set(TRAP_ITEMS) | {BACKGROUND_TRAP},
    "Progression": {PROGRESSIVE_PACK, CREDITS_ITEM},
    "Useful": {SKIP, HINT_PAGE},
}

_ALL_NAMES: List[str] = (
    [PROGRESSIVE_PACK, CREDITS_ITEM, SKIP]
    + ABILITY_ITEMS
    + TRAP_ITEMS
    + FILLER_ITEMS
    # From here on, names in the order they were added. A change to any list
    # above moves every id after it, which a new release may do
    # (world_version changes with it).
    + [HINT_PAGE]
    + DLC_ABILITY_ITEMS
    + [BACKGROUND_RESET]
)

ITEM_NAME_TO_ID: Dict[str, int] = {
    name: BASE_ID + i for i, name in enumerate(_ALL_NAMES)
}


def classification(name: str) -> ItemClassification:
    """What the fill algorithm may assume about an item.

    Abilities are progression whenever ability locks are on, and the world
    prunes any ability no drawn level needs before the pool is built - so an
    ability that reaches here always gates something real.
    """
    if name in (PROGRESSIVE_PACK, CREDITS_ITEM):
        return ItemClassification.progression
    if name in ABILITY_ITEMS or name in DLC_ABILITY_ITEMS:
        return ItemClassification.progression
    if name in TRAP_ITEMS or name == BACKGROUND_TRAP:
        return ItemClassification.trap
    if name in (SKIP, HINT_PAGE):
        # Useful, not progression: nothing in the access rules asks whether a
        # hint has been read, so the fill is free to place these anywhere.
        return ItemClassification.useful
    return ItemClassification.filler


#: The smallest a pack may be, so a run never begins on one puzzle an unlucky
#: ability draw can lock. A floor on the pack SIZE; the free opening is one
#: pack, so it inherits the floor.
MIN_OPENING = 5

#: The pack-count cap: round(puzzles x PACKS_PER_PUZZLE), at most MAX_PACKS.
PACKS_PER_PUZZLE = 0.18
MAX_PACKS = 14


def _pack_cap(puzzle_count: int) -> int:
    return max(1, min(MAX_PACKS, round(puzzle_count * PACKS_PER_PUZZLE)))


def _schedule(puzzle_count: int, pack_size: int, opening: int) -> List[int]:
    """Cumulative boundaries for uniform packs of `pack_size` after `opening`.

    Callers pass `opening == pack_size`, so every block is the same width. The
    parameter stays separate because the two mean different things: the
    opening is free and the packs are earned.
    """
    out = [min(opening, puzzle_count)]
    while out[-1] < puzzle_count:
        out.append(min(out[-1] + pack_size, puzzle_count))
    return out


def pack_boundaries(puzzle_count: int, pack_size: int) -> List[int]:
    """Cumulative puzzles unlocked after each pack.

    Element 0 is the free opening; element k is how many puzzles are open once
    k packs are held. packs_needed and pack_count both read this, so "which
    slot does this pack open" and "how many packs exist" cannot drift apart.

    Every pack is the same size, and the free opening is one of those blocks:
    a pack is a guarantee about how much the run opens up. Only the last block
    is short, as the remainder.

    The size is at least MIN_OPENING, and when the requested size would need
    more packs than the cap allows (_pack_cap), the size grows uniformly until
    it fits: a 130-puzzle run with packs of 5 gets packs of 9.
    """
    cap = _pack_cap(puzzle_count)

    # The floor applies to the SIZE, so the opening inherits it for free.
    size = min(max(pack_size, MIN_OPENING), puzzle_count)
    schedule = _schedule(puzzle_count, size, size)

    # Widen uniformly until the pack count fits. Solved directly rather than
    # by search: with the opening equal to the size, `cap` packs after it must
    # cover the rest, so the size that just fits is ceil(remaining / cap) - and
    # because the opening moves with it, one pass can leave one pack too many.
    # Loop rather than reason about the rounding.
    while len(schedule) - 1 > cap and size < puzzle_count:
        remaining = puzzle_count - size
        wanted = -(-remaining // cap) if cap > 0 else puzzle_count
        size = max(size + 1, wanted)
        schedule = _schedule(puzzle_count, size, size)

    return schedule


def opening_size(puzzle_count: int, pack_size: int) -> int:
    """How many puzzles are open before any pack arrives.

    Read off pack_boundaries rather than recomputed: the opening is the
    widened size, so `max(pack_size, MIN_OPENING)` is wrong whenever the cap
    forces packs to grow. pool.py's ability-granting window and slots.py's
    solvable opening both read this.
    """
    return pack_boundaries(puzzle_count, pack_size)[0]


def pack_count(puzzle_count: int, pack_size: int) -> int:
    """How many pack items exist. The opening is free, so it is not one."""
    return len(pack_boundaries(puzzle_count, pack_size)) - 1
