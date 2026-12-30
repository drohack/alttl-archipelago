"""Per-seed decisions: the draw, the item pool, hint text and slot_data.

Everything here runs once per seed. A bad combination degrades into something
that still generates, and the degradation is what the tests pin.
"""

import random
from typing import Any, Dict, List, Mapping

from . import data, items, locations, rules, slots

#: The game's finales (DevTools level dump, `isCredits`): the campaign's and
#: one per DLC. A run ends on one of them, picked per seed among the base
#: game's and those of the DLCs it is built for.
FINALES = {"": "Credits", "DLC1": "DLC1 Credits", "DLC2": "DLC2 Credits"}


def pick_finale(world) -> str:
    """This seed's finale, from a generator of its own seeded by this world's
    seed, so the pick moves nothing world.random draws - the plan, the fill,
    the regression goldens. The same seed always ends the same way."""
    o = world.options
    choices = [FINALES[""]]
    if o.cupboards_and_drawers.value:
        choices.append(FINALES["DLC1"])
    if o.seeing_stars.value:
        choices.append(FINALES["DLC2"])
    return random.Random(f"{world.multiworld.seed}:{world.player}:finale").choice(choices)

#: Checks the free opening should offer before the run is handed to the fill.
#:
#: Not a difficulty knob - it is room for the fill to place its first
#: progression items: _draw grants abilities until the free opening holds this
#: many checks. It is a margin, not a measured minimum; no test pins the value.
OPENING_FLOOR = 6


def _pack_and_position(slot_index: int, boundaries: List[int]) -> str:
    """Where a slot sits on the track, named as the level select titles its
    sections: "Opening, puzzle 3", "Pack 2, puzzle 4". `boundaries` is
    items.pack_boundaries for the run - element k is where block k ends."""
    start = 0
    for block, end in enumerate(boundaries):
        if slot_index < end:
            section = "Opening" if block == 0 else f"Pack {block}"
            return f"{section}, puzzle {slot_index - start + 1}"
        start = end
    return f"puzzle {slot_index + 1}"


def _free_checks(plan_slice, held) -> int:
    """Addressed checks in these slots that need no further ability.

    A solution needs the whole level's abilities, a part only its own
    group's. Reads the DRAW view (level.abilities, level.part_abilities), not
    the enforced view rules.requirements uses, so on a level with
    bypassedAbilities it under-counts: the opening the player gets is at
    least what this measured. Switching to the enforced view would change
    which starting abilities are granted, and so change generated seeds.
    """
    total = 0
    for slot in plan_slice:
        level = slot.level
        if level.abilities <= held:
            total += level.solution_count
        if level.has_parts:
            for part in level.part_locations:
                if level.part_abilities.get(part, frozenset()) <= held:
                    total += 1
    return total


def _plateau_escape(world, window, held):
    """The ability worth granting when no single one pays on its own.

    Returns the first half of the best-scoring PAIR, or None when even a pair
    cannot beat what is already open. See the caller for why this exists.
    """
    rest = [a for a in world.live_abilities if a not in held]
    if len(rest) < 2:
        return None

    now = _free_checks(world.plan[:window], held)
    best, score = None, now
    for i, first in enumerate(rest):
        for second in rest[i + 1:]:
            opened = _free_checks(world.plan[:window], held | {first, second})
            if opened > score:
                best, score = first, opened
    return best


def decide(world) -> None:
    """Choose what is in the run. Must run before regions or items."""
    o = world.options

    puzzle_count = o.puzzle_count.value
    pack_size = min(o.pack_size.value, puzzle_count)

    # Both goal counts are set in _draw, clamped to what was actually drawn
    # rather than rejected: a yaml asking to beat more puzzles than exist
    # should still generate, just with the goal it can actually offer. Both
    # are clamped even though only one is in use, so slot_data never carries
    # a number the run cannot honour.
    world.goal_is_stars = o.goal.value == o.goal.option_collect_stars
    world.credits_level = pick_finale(world)

    source_weights = slots.source_weights(
        o.generator_weight.value, o.archive_weight.value, o.base_weight.value,
        dlc1=o.cupboards_weight.value if o.cupboards_and_drawers.value else None,
        dlc2=o.stars_weight.value if o.seeing_stars.value else None)

    _draw(world, puzzle_count, pack_size, source_weights)


def _draw(world, puzzle_count, pack_size, source_weights) -> None:
    """The run: which puzzles, in what order, and what the player starts with."""
    o = world.options

    world.plan = slots.draw(
        world.random,
        slots=puzzle_count,
        coverage=o.mechanic_coverage.value,
        source_weights=source_weights,
        instance_cap=o.generator_repeat_limit.value,
        options=o,
    )

    # The draw can come up short only if the enabled content cannot fill the
    # run; take what there is.
    actual = len(world.plan)
    world.pack_total = items.pack_count(actual, pack_size)
    world.levels_to_beat = min(o.levels_to_beat.value, puzzle_count, actual)

    ability_locks = bool(o.ability_locks.value)

    # Exactly the abilities some drawn level needs (see slots.abilities_in).
    live = slots.abilities_in(world.plan) if ability_locks else set()
    # ALL_ABILITIES, so a DLC mechanic can become an item. Filtering through
    # data.ABILITIES alone would drop Distributing from the pool while
    # rules.py still requires it, leaving DLC2 Pizza unreachable.
    world.live_abilities = [a for a in data.ALL_ABILITIES if a in live]

    count = min(o.starting_abilities.value, len(world.live_abilities))
    world.starting_abilities = world.random.sample(world.live_abilities, count) \
        if count else []

    # The opening is free, but its puzzles can still be ability-locked.
    # Reorder so at least guaranteed_open_slots of them are solvable now.
    held = set(world.starting_abilities)
    world.plan = slots.open_the_start(
        world.random, world.plan, pack_size,
        o.guaranteed_open_slots.value, held)

    # Make sure the opening offers enough to DO, not merely something: a
    # small run (a few puzzles from one event pack, no mechanic coverage) can
    # open with two or three free checks, too few for the fill to place its
    # first items. So abilities are granted until the free opening holds
    # OPENING_FLOOR checks, or until granting stops helping. Each grant is the
    # ability that opens the most, so the fewest are needed.
    if ability_locks and world.plan:
        window = min(items.opening_size(len(world.plan), pack_size),
                     len(world.plan))
        granted = False

        for _ in range(len(world.live_abilities)):
            if _free_checks(world.plan[:window], held) >= OPENING_FLOOR:
                break

            best, gain = None, 0
            for ability in world.live_abilities:
                if ability in world.starting_abilities:
                    continue
                opened = _free_checks(world.plan[:window], held | {ability})
                if opened > gain:
                    best, gain = ability, opened

            # Greedy single grants stall where an opening puzzle needs TWO
            # abilities: neither alone opens anything. So when no single grant
            # helps, look for a PAIR that does and grant its first half; the
            # next pass sees the second half pay and takes it normally.
            if best is None or gain <= _free_checks(world.plan[:window], held):
                best = _plateau_escape(world, window, held)
                if best is None:
                    break

            world.starting_abilities.append(best)
            held.add(best)
            granted = True

            # Reorder again with the wider ability set: the grant can make
            # levels elsewhere in the run solvable too, and without a second
            # pass they stay behind packs while the opening keeps the single
            # puzzle that forced the grant.
            if granted:
                world.plan = slots.open_the_start(
                    world.random, world.plan, pack_size,
                    o.guaranteed_open_slots.value, held)

    achievements = bool(o.achievements.value)
    world.requirements = rules.requirements(world.plan, pack_size, ability_locks,
                                            achievements)

    # No ability is forced into early locations: the opening holds only a
    # handful, and reserving them leaves nowhere for the pack items that open
    # the run ("Ran out of early locations for early items", then FillError).

    world.pack_size = pack_size
    name_checks(world)
    # Clamped to the stars this run holds, so slot_data never carries a number
    # the run cannot honour.
    world.stars_to_collect = min(o.stars_to_collect.value, world.stars_total)


def name_checks(world) -> None:
    """The locations and events this run holds, from its plan and requirements."""
    world.location_names_in_use = []
    world.event_names_in_use = []
    solutions = []
    for slot in world.plan:
        world.location_names_in_use += locations.names_for(slot.level, slot.instance)
        world.event_names_in_use.append(
            locations.beaten_name(slot.level, slot.instance))
        solutions += locations.ending_names_for(slot.level, slot.instance)
    world.location_names_in_use.append(data.CREDITS)

    # A star is a solution found, as the level select counts them; the events
    # that count them exist only under that goal.
    world.stars_total = len(solutions)
    world.star_event_names = ([locations.star_event_name(s) for s in solutions]
                              if world.goal_is_stars else [])

    # Achievement checks hold progression like any check: each needs its
    # puzzle's every mechanic (rules.requirements), and a Skip sends them, so a
    # hard one never has to block a run.
    world.location_names_in_use += [
        name for slot in world.plan
        for name in _achievement_checks(world, slot)]


def _achievement_checks(world, slot) -> List[str]:
    """A slot's achievement checks; requirements names them only when the seed
    has them on."""
    return [name for name in locations.achievement_names_for(slot.level, slot.instance)
            if name in world.requirements]


def create_items(world) -> None:
    pool: List = []

    for _ in range(world.pack_total):
        pool.append(world.create_item(items.PROGRESSIVE_PACK))
    pool.append(world.create_item(items.CREDITS_ITEM))

    # Starting abilities are granted outright rather than shuffled, so they
    # are removed from the pool instead of placed.
    for ability in world.live_abilities:
        if ability in world.starting_abilities:
            world.multiworld.push_precollected(world.create_item(ability))
        else:
            pool.append(world.create_item(ability))

    unfilled = len(world.multiworld.get_unfilled_locations(world.player))
    remaining = max(0, unfilled - len(pool))

    skips = min(world.options.skip_count.value, remaining)
    for _ in range(skips):
        pool.append(world.create_item(items.SKIP))
    remaining -= skips

    # Traps are taken BEFORE hint pages, so each trap chance is a share of all
    # the filler rather than of what the (large) Hint Page tier leaves. Both
    # traps are shares of the same filler, so each dial means what it says
    # whatever the other is set to, and together they cannot take more than
    # there is.
    filler = remaining
    cats = filler * world.options.cat_trap_chance.value // 100
    backdrops = min(filler * world.options.background_trap_chance.value // 100,
                    filler - cats)
    for _ in range(cats):
        pool.append(world.create_item(items.CAT_TRAP))
    for _ in range(backdrops):
        pool.append(world.create_item(items.BACKGROUND_TRAP))
    remaining -= cats + backdrops

    pages = available_hint_pages(world)
    hints = min(pages * world.options.hint_coverage.value // 100, remaining)
    remaining -= hints

    # The rest is split evenly between more Hint Pages and Background Reset
    # Tokens. Hint Pages stop at one per page the seed has - a page with no
    # notepad to open is nothing - and the overflow is tokens.
    more_hints = min((remaining + 1) // 2, pages - hints)
    hints += more_hints
    remaining -= more_hints
    for _ in range(hints):
        pool.append(world.create_item(items.HINT_PAGE))
    for _ in range(remaining):
        pool.append(world.create_item(items.BACKGROUND_RESET))

    world.multiworld.itempool += pool


def available_hint_pages(world) -> int:
    """How many hint pages this seed actually contains.

    Summed over the DRAWN plan, not over the level table, and per page rather
    than per puzzle - both of which matter. A level's notepad holds anywhere
    from zero to five pages, each with its own erasable scribble, so a puzzle
    count would be wrong in both directions. Summing per slot also handles a
    repeated generator correctly, since each instance is its own slot with its
    own notepad.

    The consequence worth stating: a slot whose level has no hint contributes
    nothing, so at any coverage the pool holds at most one Hint Page per page
    that exists and can never mint a page there is nowhere to spend.
    """
    return sum(slot.level.hint_images for slot in world.plan)


def filler_sequence(count: int) -> List[str]:
    """Filler for Archipelago to hand out beyond this world's own pool (item
    links, plando): Background Reset Tokens, which are never wasted."""
    if count <= 0:
        return []
    return [items.BACKGROUND_RESET for _ in range(count)]


def check_positions(world) -> Dict[int, str]:
    """Per-seed "where is it" text for every check, by location id, in track
    order. A hint renders it as the entrance; Universal Tracker shows it beside
    the name and lists checks in this order.

    Location names carry content and cannot carry position, because slot 7
    holds a different puzzle in every seed. This is Archipelago's own answer to
    that, and it means a hint reads:

        <player>'s Swapping is at Medicine Cabinet - Blue Bottles
        in <player>'s World at Pack 2, puzzle 4.
    """
    entries: Dict[int, str] = {}
    boundaries = items.pack_boundaries(len(world.plan), world.pack_size)
    for index, slot in enumerate(world.plan):
        where = _pack_and_position(index, boundaries)
        for name in (locations.names_for(slot.level, slot.instance)
                     + _achievement_checks(world, slot)):
            entries[locations.LOCATION_NAME_TO_ID[name]] = where

    entries[locations.LOCATION_NAME_TO_ID[data.CREDITS]] = "the end of the track"
    return entries


def slot_data(world) -> Mapping[str, Any]:
    """The whole handoff to the mod. It cannot recompute the draw.

    "requirements" is world.requirements, the same computation that built
    the access rules, so the in-game marker cannot disagree with the generator.
    """
    return {
        # The pair check. The mod refuses a seed whose apworld version does
        # not match its own, because location ids move between releases and a
        # mismatched pair sends the wrong checks without ever saying so.
        # tools/check-version.py (run by CI and package-release.py) fails when
        # this and the mod's assembly version disagree; this is what carries
        # it to the player's machine.
        "world_version": data.WORLD_VERSION,
        "slots": [
            {
                "levelId": slot.level.level_id,
                "levelIndex": slot.level.level_index,
                "instance": slot.instance,
                "seed": slot.seed,
            }
            for slot in world.plan
        ],
        "pack_size": world.pack_size,
        "pack_total": world.pack_total,
        # Cumulative puzzles open after each pack, sent rather than recomputed.
        #
        # The mod needs to know which slots a pack reveals, and the rule that
        # decides that is not trivial - one pack size for every pack, widened
        # until the packs fit under a cap proportional to run length
        # (items.pack_boundaries). Reimplementing it in C# would be two
        # implementations of one rule, and the moment they disagreed the game
        # would unlock a different set of puzzles than the logic assumed
        # reachable. Sending it keeps one source of truth.
        "pack_boundaries": items.pack_boundaries(len(world.plan), world.pack_size),
        # THE GOAL, as a string rather than the option's integer. The mod
        # dispatches on it, and a name that reads the same in the payload and
        # in the C# is one fewer thing to keep in step than 0 and 1.
        "goal": "collect_stars" if world.goal_is_stars else "beat_levels",
        "levels_to_beat": world.levels_to_beat,
        # Sent whichever goal is in use, so the mod can show the other number
        # if it ever wants to and so a payload is readable on its own.
        "stars_to_collect": world.stars_to_collect,
        "ability_locks": bool(world.options.ability_locks.value),
        "abilities": {a: data.classes_for(a) for a in world.live_abilities},
        "starting_abilities": sorted(world.starting_abilities),
        "requirements": world.requirements,
        # Which DLCs this seed was built for. The mod checks these against
        # what the player actually has installed and refuses to connect on a
        # mismatch, because a level from a DLC that is not installed cannot
        # open: loading it throws.
        "cupboards_and_drawers": bool(world.options.cupboards_and_drawers.value),
        "seeing_stars": bool(world.options.seeing_stars.value),
        # The finale the run ends on (FINALES), launched by the mod in place of
        # the base game's credits. The mod reads an empty value as the base
        # game's.
        "credits": world.credits_level,
        # Controller GameObject name -> group display name, for the levels this
        # run actually uses.
        #
        # Sent for the same reason as pack_boundaries: the grouping rule merges
        # mutually-dependent controllers into one checkable unit, and the mod
        # only ever sees a solved GameObject. Recomputing the merge in C# would
        # be a second implementation of a rule that decides what a location IS.
        # Keyed by level rather than by slot because it is a property of the
        # level, and a generator can be drawn more than once.
        "controller_groups": {
            level_id: dict(sorted(data.BY_ID[level_id].controller_group.items()))
            for level_id in sorted({slot.level.level_id for slot in world.plan})
        },
        # Each drawn level's endings, so the mod files a completion by its
        # solution id (Core CheckRouter.ForEnding). Absent for a level whose
        # endings are only numbered (not fixed_endings), which the mod numbers
        # in the order found.
        "endings": {
            level_id: [{"id": ending_id, "location": suffix}
                       for ending_id, suffix, _group in data.BY_ID[level_id].endings]
            for level_id in sorted({slot.level.level_id for slot in world.plan})
            if data.BY_ID[level_id].fixed_endings
        },
        # Controllers the level registers that are no location on purpose, so
        # the mod's registration audit does not report them as unknown.
        "not_locations": {
            level_id: sorted(data.BY_ID[level_id].not_locations)
            for level_id in sorted({slot.level.level_id for slot in world.plan})
            if data.BY_ID[level_id].not_locations
        },
        # For Universal Tracker (universal_tracker.py), which has no yaml to
        # read it from. The mod does not use it.
        "exclude_locations": sorted(world.options.exclude_locations.value),
    }
