using System.Text.Json;
using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.DataTools;

/// <summary>
/// Builds apworld/alttl/data/names.json - every player-facing name - so the
/// Python apworld can read them instead of reimplementing DisplayNames and
/// PartNames.
///
/// Those two are fiddly - camel-case splitting, pack prefixes moving to
/// suffixes, an override for "Jack O'Lanterns", per-level collision fallback -
/// and a second implementation in another language would drift. Drift here is
/// not cosmetic: these strings ARE Archipelago location names, so a mismatch
/// means the generator and the mod disagree about what a check is called.
///
/// Written by `dotnet run --project src/ALTTLArchipelago.DataTools -- names`;
/// NamesExportTests fails while the committed file differs from Build(), so an
/// unintended change shows up and an intended one is regenerated.
/// </summary>
public static class NamesExport
{
    /// <summary>
    /// One controller group as the apworld sees it. The abilities travel WITH
    /// the display name rather than in a parallel map, so the two cannot drift
    /// apart - a part whose name is exported without its requirement is exactly
    /// the bug this file exists to prevent.
    /// </summary>
    private sealed class PartEntry
    {
        public string display { get; set; } = "";
        public List<string> abilities { get; set; } = new();

        /// <summary>
        /// The controller GameObject names this group is made of.
        ///
        /// Usually just the key, but a mutually-dependent pair merges into one
        /// group with two members. The mod needs this to answer the only
        /// question it gets asked at runtime - "this controller just solved,
        /// which location is that?" - because the solved event carries a
        /// GameObject name, not a group.
        /// </summary>
        public List<string> members { get; set; } = new();

        /// <summary>
        /// This group solved is one of the level's endings (EndingTable), so
        /// it is that ending's check rather than a part check of its own.
        /// </summary>
        public bool ending { get; set; }

        /// <summary>
        /// Done only as part of the Solution (LevelInfo.SolutionOnlyParts): a
        /// group, but no part check of its own.
        /// </summary>
        public bool solutionOnly { get; set; }
    }

    /// <summary>One fixed ending: its solution id (null while unseen), the
    /// location's suffix, and the group it is made of when it is one.</summary>
    private sealed class EndingEntry
    {
        public string? id { get; set; }
        public string location { get; set; } = "";
        public string? group { get; set; }
    }

    private sealed class AchievementEntry
    {
        public string id { get; set; } = "";
        public string display { get; set; } = "";
    }

    private sealed class LevelNames
    {
        public string display { get; set; } = "";
        public Dictionary<string, PartEntry> parts { get; set; } = new();

        /// <summary>
        /// Absent only for a level with no endings table, which keeps numbered
        /// solutions.
        /// </summary>
        [System.Text.Json.Serialization.JsonIgnore(Condition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)]
        public List<EndingEntry>? endings { get; set; }
    }

    /// <summary>names.json's text for this levels.json text.</summary>
    public static string Build(string levelsJson)
    {
        var table = LevelTable.FromJson(levelsJson);

        var byLevel = new SortedDictionary<string, LevelNames>(StringComparer.Ordinal);
        foreach (var level in table.Levels)
        {
            var entry = new LevelNames { display = DisplayNames.For(level.LevelId) };
            var endingGroups = EndingTable.EndingGroups(level);
            if (level.Endings != null && level.Endings.Count > 0)
            {
                entry.endings = EndingTable.For(level)
                    .Select(e => new EndingEntry { id = e.Id, location = e.Suffix, group = e.Group })
                    .ToList();
            }
            foreach (var g in ControllerGroups.For(level))
            {
                entry.parts[g.Name] = new PartEntry
                {
                    display = g.DisplayName,
                    // Sorted so the export is stable across runs; already the
                    // transitive closure over one-way dependencies.
                    abilities = g.Abilities.OrderBy(a => a, StringComparer.Ordinal).ToList(),
                    members = g.Members.OrderBy(m => m, StringComparer.Ordinal).ToList(),
                    ending = endingGroups.Contains(g.Name),
                    solutionOnly = level.SolutionOnlyParts.Contains(g.DisplayName),
                };
            }
            byLevel[level.LevelId] = entry;
        }

        var payload = new Dictionary<string, object>
        {
            ["_comment"] = "Generated from the level table by ALTTLArchipelago.DataTools. "
                + "Do not hand edit. Regenerate with: dotnet run --project "
                + "src/ALTTLArchipelago.DataTools -- names. "
                + "These strings are Archipelago location names. The apworld reads them "
                + "from here, and NamesExportTests fails while this file differs from "
                + "what the generator writes.",
            ["maxGeneratorInstances"] = LocationTable.MaxGeneratorInstances,
            // Pinned against apworld data.FIXED_LAYOUT by test_tables.
            ["fixedLayout"] = LevelTable.FixedLayout.OrderBy(s => s, StringComparer.Ordinal).ToList(),
            ["credits"] = LocationTable.Credits,
            // Pinned across languages for the same reason the location names
            // are: the mod matches these as literal strings, so a mismatch is
            // silent rather than loud.
            ["items"] = new SortedDictionary<string, string>(StringComparer.Ordinal)
            {
                ["pack"] = ItemNames.Pack,
                ["credits"] = ItemNames.Credits,
                ["skip"] = ItemNames.Skip,
                ["catTrap"] = ItemNames.CatTrap,
                ["beatenToken"] = ItemNames.BeatenToken,
                ["hintPage"] = ItemNames.HintPage,
                ["backgroundTrap"] = ItemNames.BackgroundTrap,
                ["backgroundReset"] = ItemNames.BackgroundReset,
            },
            ["levels"] = byLevel,
            // levelId -> its achievement checks (AchievementChecks), in the
            // order the apworld appends their location ids.
            ["achievements"] = AchievementChecks.All
                .GroupBy(e => e.LevelId)
                .ToDictionary(g => g.Key, g => g.Select(e => new AchievementEntry
                {
                    id = e.AchievementId,
                    display = e.Display,
                }).ToList()),
        };

        return JsonSerializer.Serialize(payload, new JsonSerializerOptions { WriteIndented = true });
    }
}
