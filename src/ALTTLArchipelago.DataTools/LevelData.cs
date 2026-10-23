using System.Text.Json;
using System.Text.Json.Serialization;

namespace ALTTLArchipelago.DataTools;

/// <summary>
/// One ObjectController as the game registers it at runtime.
///
/// Note "as the game registers it at runtime" - the set of controllers on a
/// loaded prefab is not the same as the set in Level.objectControllers once
/// the level is running (MedicineCabinet: 14 vs 13), and only the registered
/// ones raise GameEvent_ObjectControllerSolved. The data table is generated
/// from the runtime set for exactly that reason.
/// </summary>
public sealed class ControllerInfo
{
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("type")] public string Type { get; set; } = "";

    /// <summary>Names of controllers that must be solved before this one.</summary>
    [JsonPropertyName("dependsOn")] public List<string> DependsOn { get; set; } = new();

    /// <summary>
    /// True for a controller the game registers that is no location: solved
    /// the moment the level opens (tools/probe-solved-at-load.py) or never
    /// reported solved (from play; DLC1 Kitchen Utensils Drawers in
    /// proven-requirements.json). It still gates: its ability counts for every
    /// group that depends on it.
    /// </summary>
    [JsonPropertyName("notALocation")] public bool NotALocation { get; set; }
}

public sealed class LevelInfo
{
    [JsonPropertyName("levelIndex")] public int LevelIndex { get; set; }
    [JsonPropertyName("levelId")] public string LevelId { get; set; } = "";

    /// <summary>
    /// Which pool the level is drawn from: "generator", "archive", "base",
    /// "dlc1" or "dlc2".
    /// </summary>
    [JsonPropertyName("source")] public string Source { get; set; } = "";

    /// <summary>
    /// The DLC this level needs ("DLC1", "DLC2"), or empty for base content.
    ///
    /// SEPARATE FROM Source ON PURPOSE, and the four levels where they
    /// disagree are the reason. DLC1 Trophy Cabinet, DLC2 Water Glasses,
    /// Figurines and Bread Crusts all carry the game's randomizer flag, so
    /// their source is "generator". Source alone would therefore say nothing
    /// about whether a player needs to own Cupboards and Drawers or Seeing
    /// Stars to play them, and a
    /// seed built on that would hand someone a level that cannot load. (They
    /// do NOT repeat: see <see cref="LevelTable.FixedLayout"/>.)
    ///
    /// Empty rather than null so a table without this field reads as base
    /// content.
    /// </summary>
    [JsonPropertyName("dlc")] public string Dlc { get; set; } = "";

    [JsonPropertyName("solutionCount")] public int SolutionCount { get; set; }

    /// <summary>In the game's everyday daily-tidy rotation. 16 levels.</summary>
    [JsonPropertyName("isDailyTidy")] public bool IsDailyTidy { get; set; }

    /// <summary>
    /// A seasonal daily, pinned to calendar dates. 20 levels.
    ///
    /// Separate from <see cref="IsDailyTidy"/> because the game keeps them
    /// apart, and anything asking "will finishing this drop the player on the
    /// Daily page" has to ask BOTH - see <see cref="InDailyPool"/>.
    /// </summary>
    [JsonPropertyName("isHolidayDaily")] public bool IsHolidayDaily { get; set; }

    /// <summary>
    /// The question that actually matters: is this level in the daily pool at
    /// all (DailyPoolTests pins how many are).
    ///
    /// Exists so no caller has to remember that there are two flags.
    /// </summary>
    [JsonIgnore] public bool InDailyPool => IsDailyTidy || IsHolidayDaily;

    /// <summary>
    /// Drawn more than once into a run: a generator whose layout the seed
    /// really changes. The apworld's LevelDef.repeatable says the same.
    /// </summary>
    [JsonIgnore]
    public bool Repeatable => Source == "generator" && !LevelTable.FixedLayout.Contains(LevelId);

    /// <summary>
    /// The controllers this level reveals in order, as the game declares them.
    ///
    /// Empty for all but four levels in the game. Read from
    /// PhasedLevel.phases, TupperwareNesting.GetPhaseControllers() and
    /// RadialDanceParty.dances - authored data, not inference. A level with a
    /// non-empty list hands out its groups one at a time, so a group late in
    /// the list cannot be reached until the earlier ones are solved.
    /// </summary>
    [JsonPropertyName("phases")] public List<string> Phases { get; set; } = new();

    [JsonPropertyName("controllers")] public List<ControllerInfo> Controllers { get; set; } = new();

    /// <summary>
    /// Abilities the level needs that its REGISTERED controllers do not reveal.
    ///
    /// The sweep that builds this table boots a level and reads the controllers
    /// that have registered. A level which reveals its controllers PHASE BY
    /// PHASE can therefore record only its first phase, and the ability union
    /// taken from that list is short by whatever the later phases need.
    ///
    /// That is not a cosmetic gap. A level's Beaten location, and any ending
    /// not narrowed to one group, require the level's whole union (rules.py),
    /// so an under-recorded level looks finishable without an ability it
    /// genuinely needs, and the generator may place progression behind it.
    ///
    /// Listed here rather than by adding the controllers themselves, because
    /// the two questions are different. Adding a controller also mints a PART
    /// location, and a part location for a group that never registers can
    /// never be earned - the prefab survey cannot tell a phased controller
    /// from one that exists only in the prefab. Recording the ability alone
    /// fixes the lockout, changes no location name, and so does not move a
    /// single location id.
    ///
    /// The direction of the risk decides the doubt: an ability listed here in
    /// error makes a seed slightly tighter, while one missing can make it
    /// unwinnable.
    /// </summary>
    [JsonPropertyName("extraAbilities")] public List<string> ExtraAbilities { get; set; } = new();

    /// <summary>
    /// The level's endings as LevelComplete reports them, one per solution;
    /// null for one nobody has seen yet. Generated puzzles have them too: their
    /// ids are the same on every seed, by position. See EndingTable.
    /// </summary>
    [JsonPropertyName("endings")] public List<string?>? Endings { get; set; }

    /// <summary>
    /// Controllers checked together as one part, keyed by the part's name:
    /// Medicine Cabinet's "Red Items", Mirror's "Still Life" and "Little
    /// Things".
    /// </summary>
    [JsonPropertyName("mergedParts")]
    public Dictionary<string, List<string>> MergedParts { get; set; } = new();

    /// <summary>
    /// Groups, by part name, done only as part of the Solution: still a group
    /// (so the level keeps its other part checks, and the group's abilities
    /// stay in the Solution), but no check of its own. Mirror's "Little
    /// Things".
    /// </summary>
    [JsonPropertyName("solutionOnlyParts")]
    public List<string> SolutionOnlyParts { get; set; } = new();
}

public sealed class LevelTable
{
    /// <summary>
    /// Generators whose layout ignores the seed, so they are drawn once.
    ///
    /// Copies of these four with different seeds have identical layouts, and
    /// a solve on one copy would also be filed on the other from the shared
    /// save row. Mirrors apworld data.FIXED_LAYOUT; names.json
    /// carries this list and an apworld test pins the two together.
    /// </summary>
    public static readonly IReadOnlySet<string> FixedLayout =
        new HashSet<string>(StringComparer.Ordinal)
        {
            "DLC1 Trophy Cabinet",
            "DLC2 Water Glasses",
            "DLC2 Figurines",
            "DLC2 Bread Crusts",
        };

    [JsonPropertyName("levels")] public List<LevelInfo> Levels { get; set; } = new();

    public static LevelTable FromJson(string json)
        => JsonSerializer.Deserialize<LevelTable>(json) ?? new LevelTable();

    public LevelInfo? ByIndex(int levelIndex)
        => Levels.FirstOrDefault(l => l.LevelIndex == levelIndex);

    public LevelInfo? ById(string levelId)
        => Levels.FirstOrDefault(l => l.LevelId == levelId);
}
