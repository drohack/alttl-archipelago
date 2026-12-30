"""A Little to the Left - Archipelago world.

This module holds the World and WebWorld classes and the Item and Location
subclasses they create. Generation hooks delegate in one line to a sibling
module, so behaviour is found where it belongs rather than accreting here;
only the small item, event, location and spoiler-header hooks work in place.
"""

from typing import Any, Dict, List, Mapping, Tuple

from BaseClasses import Item, ItemClassification, Location, Tutorial
from worlds.AutoWorld import WebWorld, World

from . import (items, locations, options, pool, regions, rules, slots,
               universal_tracker)


class ALTTLItem(Item):
    game = "A Little to the Left"


class ALTTLLocation(Location):
    game = "A Little to the Left"


class ALTTLWeb(WebWorld):
    theme = "stone"
    option_groups = options.option_groups
    options_presets = options.options_presets
    #: Rendered as "Report a Bug" on the game's page. Unset, that link simply
    #: does not appear - which is a poor look for a world whose other half is
    #: a BepInEx plugin people will have trouble installing.
    bug_report_page = "https://github.com/drohack/alttl-archipelago/issues"
    tutorials = [Tutorial(
        "Multiworld Setup Guide",
        "A guide to playing A Little to the Left in Archipelago.",
        "English", "setup_en.md", "setup/en",
        ["droha"],
    )]


class ALTTLWorld(World):
    """Tidy a house full of procedurally generated clutter, one pack at a time."""

    game = "A Little to the Left"
    options_dataclass = options.ALTTLOptions
    options: options.ALTTLOptions
    web = ALTTLWeb()

    item_name_to_id = items.ITEM_NAME_TO_ID
    location_name_to_id = locations.LOCATION_NAME_TO_ID

    #: See items.ITEM_NAME_GROUPS and locations._name_groups.
    item_name_groups = items.ITEM_NAME_GROUPS
    location_name_groups = locations.LOCATION_NAME_GROUPS

    # Per-seed state, decided in generate_early and read by everything after.
    plan: List[slots.Slot]
    location_names_in_use: List[str]
    event_names_in_use: List[str]
    requirements: Dict[str, dict]
    live_abilities: List[str]
    starting_abilities: List[str]
    levels_to_beat: int
    #: Solutions this run holds, and how many the Collect Stars goal asks for.
    stars_total: int
    stars_to_collect: int
    #: The events beside each solution that count stars; empty unless the
    #: goal is Collect Stars.
    star_event_names: List[str]
    goal_is_stars: bool
    pack_total: int
    #: The finale this run ends on, a level id from pool.FINALES.
    credits_level: str

    # Universal Tracker's hooks, under the names it looks for.
    ut_can_gen_without_yaml = True
    found_entrances_datastorage_key = universal_tracker.GOAL_REPORT_KEY

    # Set only while tracking.
    location_id_to_alias: Dict[int, str]
    ut_check_order: Dict[str, int]
    #: The count the mod last reported towards the goal.
    ut_goal_done: int

    @staticmethod
    def interpret_slot_data(slot_data: Dict[str, Any]) -> Dict[str, Any]:
        # Returning it is what makes the tracker generate from it.
        return slot_data

    def reconnect_found_entrances(self, key: str, value: Any) -> None:
        universal_tracker.record_goal(self, value)

    def custom_ut_sort(self, region: str, label: str) -> Tuple[int, str]:
        return universal_tracker.sort_key(self, label)

    def generate_early(self) -> None:
        seed = universal_tracker.passthrough(self)
        if seed is None:
            pool.decide(self)
            return
        universal_tracker.restore(self, seed)
        pool.name_checks(self)
        universal_tracker.label_checks(self, pool.check_positions(self))

    def write_spoiler_header(self, spoiler_handle) -> None:
        spoiler_handle.write(f"Finale:                          {self.credits_level}\n")

    def create_regions(self) -> None:
        regions.create_regions(self)

    def create_items(self) -> None:
        pool.create_items(self)

    def set_rules(self) -> None:
        rules.set_all_rules(self)

    def create_item(self, name: str) -> ALTTLItem:
        return ALTTLItem(name, items.classification(name),
                         items.ITEM_NAME_TO_ID[name], self.player)

    def create_event(self, name: str) -> ALTTLItem:
        return ALTTLItem(name, ItemClassification.progression, None, self.player)

    def create_location(self, name: str, address, region) -> ALTTLLocation:
        return ALTTLLocation(self.player, name, address, region)

    def get_filler_item_name(self) -> str:
        return pool.filler_sequence(1)[0]

    def extend_hint_information(self, hint_data: Dict[int, Dict[int, str]]) -> None:
        hint_data[self.player] = pool.check_positions(self)

    def fill_slot_data(self) -> Mapping[str, Any]:
        return pool.slot_data(self)
