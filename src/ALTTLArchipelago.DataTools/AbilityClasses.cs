using static ALTTLArchipelago.Core.Abilities;

namespace ALTTLArchipelago.DataTools;

/// <summary>
/// The ObjectController classes each ability unlocks, and the classes that need
/// none. Read at export time into the level table's controller groups; the
/// mod gets the same mapping from slot_data ("abilities"), built by the
/// apworld from abilities.json, and AbilityCatalogTests pins the two together.
///
/// The grouping is not cosmetic. A raw class-per-ability fails badly in two
/// directions at once: Draggables touches about half the levels, so gating it
/// would lock much of the game, while many classes touch exactly one level
/// each and would be dead items. Grouping them is what makes "all abilities
/// matter" true (LevelTableTests.EveryAbilityGatesAtLeastOneLevel).
/// </summary>
public static class AbilityClasses
{
    /// <summary>Controller classes that need no ability. Never items.</summary>
    public static readonly IReadOnlySet<string> Baseline = new HashSet<string>
    {
        // Pick up and put down; Cat Toys, the second campaign puzzle, is the
        // first to use it.
        "Draggables",
        // A catch-all bucket for objects with no mechanic of their own - it
        // appears once, on Record Player, alongside that level's real
        // controllers. Gating it would lock a level behind an item that
        // describes nothing.
        "GenericLevelObjects",
    };

    /// <summary>
    /// Controller classes that are not puzzles and never become locations:
    /// camera-pan helpers and the like. Filtering these stops the location
    /// table minting checks a player cannot perceive, let alone complete.
    /// </summary>
    public static readonly IReadOnlySet<string> NotPuzzles = new HashSet<string>
    {
        "Pannables",
    };

    private static readonly Dictionary<string, string> ClassToAbility = new()
    {
        ["Shuffleables"] = Swapping,
        ["DLC2NanopetsShuffleables"] = Swapping,
        ["ShuffleablesRelative"] = Swapping,
        ["ShuffleablesRepeatingPattern"] = Swapping,
        ["CrackersShuffleables"] = Swapping,

        ["StackablesY"] = Stacking,
        ["StackablesZ"] = Stacking,
        ["DraggablesStacked"] = Stacking,
        ["TupperwareTower"] = Stacking,

        ["DraggablesOrdered"] = Ordering,
        ["Indexables"] = Ordering,

        // DLC2 Pizza. The only controller on its level, and the only DLC class
        // that is not a variation on something the base game already does.
        ["Distributables"] = Distributing,

        ["RecordPlayer"] = Gadgets,
        ["ComputerErrorsController"] = Gadgets,
        ["HourglassController"] = Gadgets,
        ["MatchboxesObjectController"] = Gadgets,
        ["Toggleables"] = Gadgets,
        ["AnimScrubbables"] = Gadgets,
        ["Groupables"] = Gadgets,
        ["ScrollFieldGroupsController"] = Gadgets,
        ["TelescopeDraggables"] = Gadgets,
        ["CandlesObjectController"] = Gadgets,
        // DLC2 Cat Eyes. A bespoke one-level mechanic, which is what this
        // bucket is for.
        ["CatEyesController"] = Gadgets,

        ["Rotateables"] = Rotating,
        ["Frame_Rotateables"] = Rotating,
        ["RadialDance"] = Rotating,

        ["GridPuzzle"] = Grids,
        ["GridPuzzleBase"] = Grids,
        ["StackableGrid"] = Grids,

        ["Removables"] = Tidying,
        ["Pluckables"] = Tidying,
        ["Dirtyables"] = Tidying,
        ["Clearables"] = Tidying,
        ["CleanablesController"] = Tidying,

        ["Containables"] = Containers,
        ["TupperwareLids"] = Containers,
        ["TupperwareNesting"] = Containers,

        ["DrawerController"] = Drawer,
        ["DrawerExpandableController"] = Drawer,
        ["Cupboard"] = Drawer,
        ["HangingToolsController"] = Drawer,

        ["Stickables"] = Sticking,
        ["SortingItems_Draggables"] = Sticking,

        ["SymmetricalPlaceables"] = Symmetry,

        ["DraggablesJigsaw"] = Jigsaw,
    };

    /// <summary>
    /// The ability a controller class needs, or null when it needs none -
    /// either because it is the baseline verb or because it is not a puzzle.
    /// An unknown class also returns null: a game update that adds a class we
    /// have never seen should leave it playable rather than permanently
    /// locked behind an item that does not exist.
    /// </summary>
    public static string? ForClass(string controllerClass)
        => ClassToAbility.TryGetValue(controllerClass, out var a) ? a : null;

    /// <summary>
    /// Controller classes an ability unlocks; AbilityCatalogTests compares them
    /// with abilities.json.
    /// </summary>
    public static IReadOnlyList<string> ClassesFor(string ability)
        => ClassToAbility.Where(kv => kv.Value == ability)
                         .Select(kv => kv.Key)
                         .OrderBy(k => k, StringComparer.Ordinal)
                         .ToList();

    public static bool IsPuzzleController(ControllerInfo c) => !NotPuzzles.Contains(c.Type);
}
