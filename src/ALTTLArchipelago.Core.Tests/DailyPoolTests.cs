using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// How many of the pool's levels are dailies, pinned as data, because the
/// count is easy to get wrong: the six daily-exclusive levels (the five
/// "(Randomized)" ones plus Procedural Grid Puzzle) are only part of it, and
/// the pool DailyGuard has to cover is far larger.
/// A number in prose cannot fail; a test can. The facts come from the game
/// via levels.json (docs/reference/content-report.md breaks out the sources).
/// </summary>
public class DailyPoolTests
{
    private static LevelTable Table()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "levels.json");
        return LevelTable.FromJson(File.ReadAllText(path));
    }

    /// <summary>
    /// The counts as levels.json records them, from two flags: isDailyTidy,
    /// the levelsweep's per-level flag (it boots each level), and
    /// isHolidayDaily, the same sweep's reading of the game's own flag (a level
    /// pinned to calendar dates). tools/check-game-facts.py re-checks the
    /// second's count against a game dump's dailyDateCount.
    ///
    /// DailyTidyManager.GetDailyTidyLevels(true) measures neither: it reports
    /// what is in rotation TODAY, which moves with the date and the save
    /// (docs/dev/level-data.md, "Take the dump with the mod OFF").
    /// </summary>
    [Fact]
    public void TheDailyPoolIsThirtySixLevelsInTwoKinds()
    {
        var levels = Table().Levels;

        var everyday = levels.Count(l => l.IsDailyTidy);
        var holiday = levels.Count(l => l.IsHolidayDaily);
        var both = levels.Count(l => l.IsDailyTidy && l.IsHolidayDaily);
        var pool = levels.Count(l => l.InDailyPool);

        Assert.Equal(16, everyday);
        Assert.Equal(20, holiday);
        Assert.Equal(0, both);      // the game keeps the two kinds disjoint
        Assert.Equal(36, pool);

        // Unchanged by the DLCs. A COLD dump reports isDailyTidy True for
        // four DLC levels (the randomizable ones), which reads as "the DLCs
        // add dailies"; the sweep, which boots each level
        // (tools/check-game-facts.py says why that matters), reports neither
        // daily flag on any DLC level.
        Assert.Equal(0, levels.Count(l => !string.IsNullOrEmpty(l.Dlc) && l.InDailyPool));

        Assert.Equal(173, levels.Count);
    }

    /// <summary>
    /// The four seasonal packs account for every holiday daily.
    ///
    /// Named rather than counted, because "20" alone would still pass if the
    /// twenty were the wrong twenty. This is the check that a regenerated table
    /// put the flag on the same levels and not merely on the same number.
    /// </summary>
    [Fact]
    public void EveryHolidayDailyBelongsToASeasonalPack()
    {
        string[] packs = { "MerryMess_", "TrickOrTidy_", "GoodTidings_", "SomethingEggstra" };

        foreach (var level in Table().Levels.Where(l => l.IsHolidayDaily))
        {
            Assert.True(packs.Any(p => level.LevelId.StartsWith(p, StringComparison.Ordinal)),
                $"{level.LevelId} is flagged a holiday daily but is not in a seasonal pack; "
                + "either the flag is wrong or there is a fifth pack to account for");
        }
    }

    /// <summary>
    /// SpiderWeb specifically: it reads as an ordinary campaign puzzle, is not
    /// a "(Randomized)" level, and is in the everyday daily rotation, so
    /// finishing it in a run would route the player to the Daily page.
    /// </summary>
    [Fact]
    public void SpiderWebIsADailyDespiteLookingLikeAnOrdinaryPuzzle()
    {
        var spider = Table().ById("SpiderWeb");
        Assert.NotNull(spider);
        Assert.True(spider!.IsDailyTidy);
        Assert.False(spider.IsHolidayDaily);
        Assert.True(spider.InDailyPool);
    }

    /// <summary>
    /// Ten of the everyday dailies are campaign puzzles that carry a
    /// randomizer, not daily-exclusive generators.
    ///
    /// content-report.md breaks the 16 down as 10 campaign puzzles carrying a
    /// randomizer plus 6 daily-exclusive generators. Six IS a real count, of
    /// the daily-exclusive ones; it is not the size of the daily pool.
    /// </summary>
    [Fact]
    public void SixteenEverydayDailiesSplitTenCampaignAndSixExclusive()
    {
        var everyday = Table().Levels.Where(l => l.IsDailyTidy).ToList();

        // The daily-exclusive generators are the ones that exist nowhere else,
        // which in the table means they carry a randomizer AND are the only
        // appearance of that puzzle: "(Randomized)" plus Procedural Grid Puzzle.
        var exclusive = everyday.Count(l =>
            l.LevelId.EndsWith("(Randomized)", StringComparison.Ordinal)
            || l.LevelId == "Procedural Grid Puzzle");

        Assert.Equal(6, exclusive);
        Assert.Equal(10, everyday.Count - exclusive);
    }
}
