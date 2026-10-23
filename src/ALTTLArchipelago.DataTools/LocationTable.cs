using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.DataTools;

/// <summary>
/// Every location name the game can have, built from the level table for the
/// tests. The single names (LocationNames) live in Core because the mod files
/// checks by them; the apworld builds its own full table (locations.py
/// ALL_NAMES), and names.json carries only MaxGeneratorInstances and Credits
/// from here.
/// </summary>
public static class LocationTable
{
    /// <summary>
    /// How many times one generator may appear in a run. The static name table
    /// has to cover every instance up front, so this is a hard cap the slot
    /// draw must respect, not a preference.
    /// </summary>
    public const int MaxGeneratorInstances = 8;

    /// <summary>The finale. Always drawn last, whenever its unlock arrives.</summary>
    public const string Credits = "Credits";

    /// <summary>
    /// The locations one instance of a level contributes.
    ///
    /// One per distinct solution, always. Plus one per controller group, but
    /// ONLY when the level has more than one - on a single-group level the
    /// group check and the first solution check are the same event, and
    /// minting both would double count.
    /// </summary>
    public static IReadOnlyList<string> ForInstance(LevelInfo level, int instance)
    {
        var names = new List<string>();

        // One per ending (EndingTable): "Spoons - Solution: Stacked"; numbered
        // ("Solution 2") only for a level with no endings table.
        foreach (var ending in EndingTable.For(level))
        {
            names.Add(LocationNames.Ending(level.LevelId, instance, ending.Suffix));
        }

        // A group that is an ending of its own is not a part as well: solving
        // it IS that ending, and one ending is one location. Nor is a group
        // done only as part of the Solution
        // (LevelInfo.SolutionOnlyParts) - it still counts as a group here, so
        // Mirror keeps its "Still Life" check.
        var groups = ControllerGroups.For(level);
        if (groups.Count > 1)
        {
            var endingGroups = EndingTable.EndingGroups(level);
            foreach (var g in groups)
            {
                if (endingGroups.Contains(g.Name) || level.SolutionOnlyParts.Contains(g.DisplayName)) continue;
                names.Add(LocationNames.Part(level.LevelId, instance, g.DisplayName));
            }
        }

        return names;
    }

    /// <summary>
    /// Every location name the game can ever have, for the tests; the apworld
    /// builds the datapackage itself (locations.py ALL_NAMES), in its own
    /// order. It must not depend on options or on the seed. A level
    /// that can only appear once contributes one instance; a repeatable
    /// generator (LevelInfo.Repeatable) contributes MaxGeneratorInstances. Names for instances a given seed
    /// never uses simply become no locations.
    /// </summary>
    public static IReadOnlyList<string> AllPossible(LevelTable table)
    {
        var names = new List<string>();
        foreach (var level in table.Levels.OrderBy(l => l.LevelIndex))
        {
            int instances = level.Repeatable ? MaxGeneratorInstances : 1;
            for (int i = 1; i <= instances; i++)
            {
                names.AddRange(ForInstance(level, i));
                names.Add(LocationNames.Beaten(level.LevelId, i));
            }
        }
        names.Add(Credits);

        // Achievements last, as the apworld appends them (locations.py).
        foreach (var level in table.Levels.OrderBy(l => l.LevelIndex))
        {
            var awarded = AchievementChecks.For(level.LevelId);
            if (awarded.Count == 0) continue;
            int instances = level.Repeatable ? MaxGeneratorInstances : 1;
            for (int i = 1; i <= instances; i++)
            {
                foreach (var entry in awarded) names.Add(LocationNames.Achievement(level.LevelId, i, entry.Display));
            }
        }
        return names;
    }
}
