import os
from typing import Dict, List

from test.bases import WorldTestBase

from .. import data, locations, rules


class ALTTLTestBase(WorldTestBase):
    game = "A Little to the Left"


def fixture_path(name: str) -> str:
    """A file in the repo's fixtures/ directory.

    fixtures/, deliberately NOT apworld/alttl/data/. Everything under the world
    package is packaged into the shipped .apworld, and a test fixture has no
    business in a player's install.

    Found by walking up to the repo root, because the world is imported from a
    checkout here but from a zip in production, where __file__ has no usable
    parent on disk.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    while here != os.path.dirname(here):
        candidate = os.path.join(here, "fixtures")
        if os.path.isdir(candidate):
            return os.path.join(candidate, name)
        here = os.path.dirname(here)
    raise RuntimeError("could not locate fixtures/ from " + __file__)

# Helpers only the tests use. They lived in the world modules until
# 2026-10-20, where they shipped in every player's .apworld for nothing.


def parts_of(level: data.Level) -> List[str]:
    """A level's controller groups by display name, in names.json's order
    (DataTools writes it)."""
    return [p["display"] for p in data._NAMES_RAW["levels"][level.level_id]["parts"].values()]


def levels_with(ability: str) -> List[data.Level]:
    return [l for l in data.LEVELS if ability in l.abilities]


def archive() -> List[data.Level]:
    return [l for l in data.LEVELS if l.source == "archive"]


def event_names() -> List[str]:
    """Every Beaten event name, one per level instance. Events carry no
    address, so they are deliberately absent from the id table."""
    return [
        locations.beaten_name(level, instance)
        for level in sorted(data.LEVELS, key=lambda l: l.level_index)
        for instance in range(1, level.max_instances + 1)
    ]


def met(req: dict, held) -> bool:
    """Whether a set of held ability names meets a requirement's abilities."""
    return any(set(option) <= set(held) for option in rules.options(req))


def roll_shares(weights: Dict[str, int]) -> Dict[str, float]:
    """Percent chance each source is rolled for one pass-2 slot: what
    player.yaml quotes, so test_player_yaml can hold the template to the draw."""
    total = sum(w for w in weights.values() if w > 0)
    return {s: 100.0 * w / total for s, w in weights.items() if w > 0}
