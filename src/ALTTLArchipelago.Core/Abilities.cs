namespace ALTTLArchipelago.Core;

/// <summary>
/// The ability items, in item-id order. Which ObjectController classes each
/// one unlocks is DataTools' AbilityClasses; the mod reads that mapping from
/// slot_data.
///
/// Draggables is deliberately absent. It is the baseline verb - pick up and
/// put down, taught in level 1 - and is never an item.
/// </summary>
public static class Abilities
{
    public const string Swapping = "Swapping";
    public const string Stacking = "Stacking";
    public const string Ordering = "Ordering";
    public const string Gadgets = "Gadgets";
    public const string Rotating = "Rotating";
    public const string Grids = "Grids";
    public const string Tidying = "Tidying";
    public const string Containers = "Containers";
    public const string Drawer = "Drawer";
    public const string Sticking = "Sticking";
    public const string Symmetry = "Symmetry";
    public const string Jigsaw = "Jigsaw";

    // ---- DLC abilities -----------------------------------------------------
    //
    // Kept separate from the twelve above, and listed per DLC: ABILITY_ITEMS
    // sits in the middle of the item name list, so a thirteenth name there
    // would move every item id after it. DLC abilities have their own span
    // later in the list instead (items.DLC_ABILITY_ITEMS).
    //
    // Only a mechanic with no base-game equivalent earns one. Of the five
    // controller classes the DLCs add, four already had a home:
    // DrawerExpandableController is a drawer, DLC2NanopetsShuffleables is a
    // Shuffleables subtype, GridPuzzleBase is what GridPuzzle derives from,
    // and CatEyesController is a one-level bespoke gadget - which is exactly
    // what Gadgets already collects for Candles, Hourglass, Matchboxes and
    // Record Player.

    /// <summary>DLC2's pizza: 48 objects spread across slices, no base analogue.</summary>
    public const string Distributing = "Distributing";

    /// <summary>
    /// The base game's twelve, in item-id order: the order of abilities.json,
    /// from which items.py allocates the ids.
    /// </summary>
    public static readonly IReadOnlyList<string> All = new[]
    {
        Swapping, Stacking, Ordering, Gadgets, Rotating, Grids,
        Tidying, Containers, Drawer, Sticking, Symmetry, Jigsaw,
    };

    /// <summary>
    /// Abilities each DLC introduces, appended after the twelve. A DLC with
    /// no new mechanic is listed with an empty set rather than left out, so
    /// the answer to "what does this DLC add" is always stated.
    /// </summary>
    public static readonly IReadOnlyDictionary<string, IReadOnlyList<string>> Dlc =
        new Dictionary<string, IReadOnlyList<string>>(StringComparer.Ordinal)
        {
            // Cupboards and Drawers adds DrawerExpandableController, which is
            // a drawer. Nothing new to unlock.
            ["DLC1"] = new string[0],
            ["DLC2"] = new[] { Distributing },
        };

    /// <summary>
    /// Every ability, base twelve first and DLC ones after, in the order item
    /// ids are allocated.
    /// </summary>
    public static readonly IReadOnlyList<string> AllWithDlc =
        All.Concat(Dlc.OrderBy(kv => kv.Key, StringComparer.Ordinal)
                      .SelectMany(kv => kv.Value)).ToList();

    /// <summary>
    /// The level select strip's order: the base twelve alphabetically, then
    /// each DLC's, so a mechanic is found by name. Display
    /// only; item ids follow All and AllWithDlc.
    /// </summary>
    public static readonly IReadOnlyList<string> StripOrder =
        All.OrderBy(a => a, StringComparer.Ordinal)
           .Concat(AllWithDlc.Skip(All.Count)).ToList();
}
