"""Universal Tracker (UT) support: a seed's world rebuilt from its slot data.

UT generates the world again on the player's machine, with this game's slot
data in multiworld.re_gen_passthrough. Everything the draw or the yaml decided
that regions or rules read is restored from there, never drawn again.
"""

import copy
from typing import Any, Dict, Optional, Tuple

from . import data, slots

#: Where the mod reports how many puzzles or stars count towards the goal. Must
#: match ALTTLArchipelago.Core.GoalReport.Key; UT fills in the server's own team
#: and slot numbers.
GOAL_REPORT_KEY = "alttl_goal_{team}_{player}"

REQUIRED_KEYS = ("world_version", "slots", "pack_size", "pack_total", "goal",
                 "levels_to_beat", "stars_to_collect", "abilities",
                 "starting_abilities", "requirements", "credits",
                 "exclude_locations")


def passthrough(world) -> Optional[Dict[str, Any]]:
    """The seed's slot data when UT is rebuilding it, None in a generation."""
    return getattr(world.multiworld, "re_gen_passthrough", {}).get(world.game)


def restore(world, seed: Dict[str, Any]) -> None:
    """What pool.decide would otherwise draw. Copied, because UT compares the
    slot data itself to recognise a seed it has already built."""
    missing = [key for key in REQUIRED_KEYS if key not in seed]
    if missing:
        raise _cannot_track(
            "This seed was made by an older A Little to the Left apworld and "
            f"cannot be tracked. Its slot data has no {', '.join(missing)}. "
            "Seeds generated with the installed apworld can be.")
    if seed["world_version"] != data.WORLD_VERSION:
        raise _cannot_track(
            f"This seed was made with A Little to the Left {seed['world_version']}, "
            f"but the installed apworld is {data.WORLD_VERSION}. Install the "
            f"alttl.apworld from release {seed['world_version']} to track it.")

    world.plan = [slots.Slot(data.BY_ID[s["levelId"]], s["instance"], s["seed"])
                  for s in seed["slots"]]
    world.requirements = copy.deepcopy(seed["requirements"])
    world.pack_size = seed["pack_size"]
    world.pack_total = seed["pack_total"]
    world.goal_is_stars = seed["goal"] == "collect_stars"
    world.levels_to_beat = seed["levels_to_beat"]
    world.stars_to_collect = seed["stars_to_collect"]
    world.live_abilities = list(seed["abilities"])
    world.starting_abilities = list(seed["starting_abilities"])
    world.credits_level = seed["credits"]
    world.options.exclude_locations.value = set(seed["exclude_locations"])
    world.ut_goal_done = 0


def _cannot_track(message: str) -> Exception:
    """UT's own exception, which it reports as a message and not a crash.

    Imported here so that this apworld never needs UT installed.
    """
    try:
        from worlds.tracker import TrackerException
    except ImportError:
        return RuntimeError(message)
    return TrackerException(message=message)


def label_checks(world, positions: Dict[int, str]) -> None:
    """Show each check's place on the track, and list checks in that order."""
    world.location_id_to_alias = positions
    # Keyed by the text UT hands to its sort: the name with the alias after it.
    world.ut_check_order = {
        f"{world.location_id_to_name[address]} ({where})": index
        for index, (address, where) in enumerate(positions.items())}


def sort_key(world, label: str) -> Tuple[int, str]:
    """UT also sorts lines that are no check; those go last."""
    return world.ut_check_order.get(label, len(world.ut_check_order)), label


def record_goal(world, value: Any) -> None:
    """Replace the reported count. None means the mod has reported nothing, and
    anyone in the room can write the key, so anything but a number is nothing."""
    world.ut_goal_done = value if type(value) is int else 0


def counts_reported(world) -> bool:
    """Whether the credits wait for the reported count. With UT's deferred
    entrances off UT never asks for it, so they count reachable events, as
    generation does."""
    return (passthrough(world) is not None
            and world.multiworld.enforce_deferred_connections != "off")
