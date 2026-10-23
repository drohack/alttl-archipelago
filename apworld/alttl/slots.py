"""Deciding what puzzle goes in each slot of the run.

Two passes, in this order and for this reason:

  1. Cover the mechanics no generator can produce. Without DLC those are
     Stacking, Containers, Drawer and Jigsaw - abilities that exist only on
     hand-made levels, so if the draw does not go looking for them they arrive
     by luck or not at all. Ties are broken at random so the same levels do not
     turn up every seed.

     Which ones are scarce depends on the yaml, so it is computed from the
     eligible pool (data.gap_abilities): Seeing Stars adds Distributing. The
     DLCs' four randomizable levels are data.FIXED_LAYOUT and make no
     mechanic.

  2. Fill the rest by source, generator 80 / archive 10 / base 10 by default,
     plus a weight per enabled DLC, preferring the least-used generator so no
     one puzzle type dominates. Every DLC level rolls under its DLC's weight
     (Level.draw_source), the four FIXED_LAYOUT ones included.

Every source is rollable in pass 2, the campaign ("base") included. Without a
base weight a campaign level could appear only through pass 1, i.e. only if it
taught a gap ability, and most of the campaign could never be drawn. Base is
also the largest one-shot pool, so its weight is what keeps a long run from
leaning on the same generator over and over. It is drawn uniformly; many
campaign puzzles use only dragging and add no mechanic, which is fine at its
share.

The split is by source rather than an equal share per ability, because some
abilities have exactly one generator each (Grids: Procedural Grid Puzzle,
Ordering: Pencils, Rotating: Clock, Symmetry: Shells), and equal shares would
make those few puzzle types repeat all run.
"""

from typing import Dict, List, NamedTuple, Optional, Set

from . import data, items


#: Solvable puzzles the opening must contain, whatever guaranteed_open_slots
#: says. This is a floor rather than a preference, which is why a player cannot
#: set it lower: below it there is not enough reachable at the start for the
#: generator to place anything, and the seed fails to build rather than merely
#: opening awkwardly. 4 is the lowest floor that built every measured
#: configuration.
#:
#: guaranteed_open_slots still does its job above this line: it is what a player
#: raises to be handed a wider opening than generation strictly needs.
MIN_SOLVABLE_OPENING = 4


class Slot(NamedTuple):
    """One card in the run."""

    level: data.Level
    #: 1-based; only generators ever exceed 1.
    instance: int
    #: Procedural seed for a generator slot (FIXED_LAYOUT ones included), -1
    #: for a hand-made level.
    seed: int


#: yaml option name for each DLC key. A level whose `dlc` is set is only
#: eligible when its toggle is on, and the player has to actually own it: the
#: mod refuses to connect to a seed wanting a DLC that is not installed.
DLC_OPTIONS = {
    "DLC1": "cupboards_and_drawers",
    "DLC2": "seeing_stars",
}


def source_weights(generator: int, archive: int, base: int,
                   dlc1: Optional[int] = None,
                   dlc2: Optional[int] = None) -> Dict[str, int]:
    """The second pass's weight per source, from the five yaml weights.

    A DLC weight is passed only while its toggle is on (None means off). A
    weight left in for content _eligible has filtered out makes pass 2 roll
    a source with no candidates and fall through to the repeatable-generator
    backstop, which quietly skews the mix away from what the yaml asked for.
    """
    weights = {"generator": generator, "archive": archive, "base": base}
    if dlc1 is not None:
        weights["dlc1"] = dlc1
    if dlc2 is not None:
        weights["dlc2"] = dlc2
    if not any(weights.values()):
        # ALL of them zeroed. Generators are the only source that can always
        # supply a slot - they repeat, the others are one-shot - so fall back
        # to them rather than failing.
        return {"generator": 1}
    return weights


def _eligible(world_options) -> List[data.Level]:
    """Levels this yaml permits at all.

    The ONLY content gate in the world, and it has to run before any random
    call - pass 1 of the draw picks by ability out of this pool without
    looking at source, so a DLC weight of zero would not keep DLC levels out.
    """
    enabled = set(world_options.archive_packs.value)
    dlc_on = {
        key for key, option in DLC_OPTIONS.items()
        if getattr(world_options, option).value
    }
    out = []
    for level in data.LEVELS:
        if level.source == "archive" and data.pack_of(level) not in enabled:
            continue
        # Keyed on `dlc`, never on source: the four randomizable DLC levels
        # have source "generator", so a source test would let DLC2 Bread
        # Crusts into a run belonging to someone who does not own Seeing
        # Stars, and the level would not load.
        if level.dlc and level.dlc not in dlc_on:
            continue
        out.append(level)
    return out


def draw(random, slots: int, coverage: int, source_weights: Dict[str, int],
         instance_cap: int, options) -> List[Slot]:
    """Assign every slot. Deterministic for a given `random` state."""

    cap = min(instance_cap or data.MAX_GENERATOR_INSTANCES,
              data.MAX_GENERATOR_INSTANCES)
    pool = _eligible(options)

    # Which mechanics no generator in THIS pool can make, so the reserve below
    # knows what is scarce (per yaml; see data.gap_abilities).
    gap_abilities = data.gap_abilities(pool)

    used: Set[str] = set()              # one-shot levels already placed
    instances: Dict[str, int] = {}      # generator id -> times placed
    picked: List[data.Level] = []

    def take(level: data.Level) -> None:
        if level.repeatable:
            instances[level.level_id] = instances.get(level.level_id, 0) + 1
        else:
            used.add(level.level_id)
        picked.append(level)

    def available(level: data.Level) -> bool:
        if level.repeatable:
            return instances.get(level.level_id, 0) < cap
        return level.level_id not in used

    # --- pass 1: make sure every mechanic is in the run ---------------------
    #
    # One of every base ability, then `coverage` copies of each gap ability.
    # The one-of-each floor matters on a short run, where the weighted draw
    # alone can leave a mechanic out entirely. coverage 0 turns the whole
    # reserve off, this floor included, for a simpler run.
    need = {}
    if coverage > 0:
        need = {a: 1 for a in data.ABILITIES}
        for ability in gap_abilities:
            need[ability] = coverage
    # A ceiling of half the run, so the guarantee cannot eat a short run. On
    # a short run the demands cannot all be met, and `best` prefers whatever
    # covers the most abilities at once - the elaborate hand-made puzzles,
    # the worst choice for a short run. At realistic lengths covering every
    # ability takes well under half the run, so the cap only binds where it
    # has to.
    reserve_cap = max(1, slots // 2)
    while (any(v > 0 for v in need.values())
           and len(picked) < slots
           and len(picked) < reserve_cap):
        wanted = {a for a, v in need.items() if v > 0}
        candidates = [l for l in pool if available(l) and (l.abilities & wanted)]
        if not candidates:
            # The table cannot supply what was asked (Drawer is on only a few
            # levels without DLC, fewer than a high coverage demands). Take
            # what there is rather than failing generation.
            break
        best = max(len(l.abilities & wanted) for l in candidates)
        candidates = [l for l in candidates if len(l.abilities & wanted) == best]
        level = random.choice(candidates)
        for ability in level.abilities & wanted:
            need[ability] -= 1
        take(level)

    # --- pass 2: fill the rest by source ------------------------------------
    sources = [s for s, w in source_weights.items() if w > 0]
    weights = [source_weights[s] for s in sources]

    while len(picked) < slots:
        candidates: List[data.Level] = []
        if sources:
            source = random.choices(sources, weights=weights)[0]
            # draw_source, not source: a DLC level answers to its DLC's
            # weight even when its source says "generator" (FIXED_LAYOUT).
            candidates = [l for l in pool
                          if l.draw_source == source and available(l)]
        if not candidates:
            # That source is exhausted (or none were enabled). Generators can
            # always repeat, so they are the fallback that keeps the run full.
            candidates = [l for l in pool if l.repeatable and available(l)]
        if not candidates:
            break

        if candidates[0].repeatable:
            fewest = min(instances.get(l.level_id, 0) for l in candidates)
            candidates = [l for l in candidates
                          if instances.get(l.level_id, 0) == fewest]
        take(random.choice(candidates))

    # --- number the instances and pick generator seeds ----------------------
    #
    # The seeds are drawn WITHOUT REPLACEMENT per level: two instances of one
    # generator sharing a seed would be the same puzzle twice. A collision in
    # a range of 2e9 is unlikely; this makes it impossible.
    seen: Dict[str, int] = {}
    used: Dict[str, Set[int]] = {}
    result: List[Slot] = []
    for level in picked:
        seen[level.level_id] = seen.get(level.level_id, 0) + 1

        seed = -1
        if level.seeded:
            taken = used.setdefault(level.level_id, set())
            while True:
                seed = random.randrange(1, 2_000_000_000)
                if seed not in taken:
                    break
            taken.add(seed)

        result.append(Slot(level, seen[level.level_id], seed))
    return result


def open_the_start(random, plan: List[Slot], pack_size: int, wanted: int,
                   held: Set[str]) -> List[Slot]:
    """Make sure the run opens with something the player can actually do.

    The opening costs no items, but its puzzles can still be locked behind
    abilities. With ability locks on and few starting abilities, an unlucky
    draw gives a player a first screen where nothing is solvable - which
    Archipelago's own test_empty_state_can_reach_something rightly rejects.

    Reorders rather than redraws: a solvable slot from later in the run is
    swapped forward, so the run's contents are untouched and only the order
    changes.

    This touches the opening and nothing else: pacing comes from abilities
    arriving, not from a scripted run shape. If the fill stalls, look for an
    overstated requirement in the logic rather than adding ordering here.
    """
    if not plan:
        return plan

    def solvable(slot: Slot) -> bool:
        return slot.level.abilities <= held

    # Free slots anywhere later in the run, to swap forward.
    spare = [i for i in range(len(plan)) if solvable(plan[i])]
    random.shuffle(spare)

    def claim(window_start: int, window_end: int, need: int) -> None:
        """Ensure `need` slots in [start, end) are solvable with what is held."""
        have = [i for i in range(window_start, window_end) if solvable(plan[i])]
        for i in have:
            if i in spare:
                spare.remove(i)
        blocked = [i for i in range(window_start, window_end) if i not in have]
        for target in blocked:
            if len(have) >= need:
                return
            # Only swap in something from OUTSIDE this window.
            candidates = [i for i in spare if not (window_start <= i < window_end)]
            if not candidates:
                return
            source = candidates[0]
            spare.remove(source)
            plan[target], plan[source] = plan[source], plan[target]
            have.append(target)

    # The free opening (items.opening_size: the widened pack size).
    first = min(items.opening_size(len(plan), pack_size), len(plan))
    claim(0, first, min(max(wanted, MIN_SOLVABLE_OPENING), first))

    # If nothing anywhere is solvable we return what we have: every drawn
    # level needs an ability the player does not start with. With ability
    # locks on, pool._draw then grants abilities until the opening holds
    # OPENING_FLOOR free checks or a grant stops helping.
    return plan


def abilities_in(plan: List[Slot]) -> Set[str]:
    """Abilities some placed level actually needs.

    An ability is in the item pool if and only if this returns it. That is a
    correctness requirement rather than tidiness: a Jigsaw level with no Jigsaw
    item would be unsolvable, and a Jigsaw item with no Jigsaw level is a dead
    item taking a slot from something useful.
    """
    found: Set[str] = set()
    for slot in plan:
        found |= slot.level.abilities
    return found
