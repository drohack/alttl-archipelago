using System.Globalization;

namespace ALTTLArchipelago.Core;

/// <summary>
/// Location naming, shared by the apworld and the mod.
///
/// Names are CONTENT-based - the level and the part, not the slot:
///
///     Cookies Jigsaw (Good Tidings) - Match Reindeer
///     Medicine Cabinet - Blue Bottles
///     Books (Randomized) #2 - Solution: Shuffle 2
///
/// The hard constraint is that Archipelago's location_name_to_id is a ClassVar
/// folded into the datapackage checksum, so the whole name set must be
/// identical for every seed. That rules out anything positional
/// ("Slot 07 - ...") because slot 7 holds a different puzzle in every seed. It
/// does NOT rule out content, because the set of levels is fixed - only which
/// slot each lands in varies.
///
/// A generator can occupy several slots in one run with different seeds, and
/// those are genuinely different puzzles, so repeats are numbered: the first
/// instance is unsuffixed, later ones get " #2", " #3". That caps how often a
/// generator may repeat - see DataTools' LocationTable.MaxGeneratorInstances,
/// which names.json carries to the apworld as maxGeneratorInstances.
///
/// The game shows no level name anywhere, so the mod adds a label under each
/// card using the same DisplayNames strings. Without that these names would be
/// unmatchable to anything on screen.
/// </summary>
public static class LocationNames
{
    /// <summary>"Books (Randomized)" for the first, "Books (Randomized) #2" after.</summary>
    public static string Instance(string levelId, int instance)
    {
        var name = DisplayNames.For(levelId);
        return instance <= 1
            ? name
            : $"{name} #{instance.ToString(CultureInfo.InvariantCulture)}";
    }

    public static string Solution(string levelId, int instance, int solutionNumber)
        => $"{Instance(levelId, instance)} - Solution {solutionNumber.ToString(CultureInfo.InvariantCulture)}";

    /// <summary>
    /// One controller group, named by the group itself. Readable in a hint and
    /// self-evident once the level is open - "Match Reindeer" tells you what to
    /// do in a way that "Part 3" never could.
    /// </summary>
    public static string Part(string levelId, int instance, string groupName)
        => $"{Instance(levelId, instance)} - {groupName}";

    /// <summary>
    /// The event location granting one "Level Beaten" token. Zero-cost event
    /// locations rather than pool items, so the "beat N levels" gate costs no
    /// item slots and still forces the fill to spread progression.
    /// </summary>
    public static string Beaten(string levelId, int instance)
        => $"{Instance(levelId, instance)} - Beaten";

    /// <summary>
    /// One of the game's achievements, as a check on the puzzle that awards it
    /// (AchievementChecks). Only a seed generated with `achievements` on has
    /// these; the name says which kind of check it is, since an achievement's
    /// own name ("Show Off") could pass for a part.
    /// </summary>
    public static string Achievement(string levelId, int instance, string display)
        => $"{Instance(levelId, instance)} - Achievement: {display}";

    /// <summary>An ending's location: the level's instance name and the ending's suffix.</summary>
    public static string Ending(string levelId, int instance, string suffix)
        => $"{Instance(levelId, instance)} - {suffix}";
}
