using System.Text.RegularExpressions;
using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// The data storage key is spelled once in each language, and a mismatch is
/// silent: the mod writes, the tracker reads nothing and never shows the
/// credits.
/// </summary>
public class GoalReportTests
{
    [Fact]
    public void KeyNamesTheTeamThenTheSlot()
        => Assert.Equal("alttl_goal_1_23", GoalReport.Key(1, 23));

    [Fact]
    public void KeyIsTheOneTheApworldReads()
    {
        var repo = Directory.GetParent(Path.GetDirectoryName(ExampleSeed.Path())!)!.FullName;
        var source = File.ReadAllText(
            Path.Combine(repo, "apworld", "alttl", "universal_tracker.py"));

        var match = Regex.Match(source,
            @"^GOAL_REPORT_KEY\b[^=\n]*=\s*[""']([^""']+)[""']", RegexOptions.Multiline);
        Assert.True(match.Success, "universal_tracker.py has no GOAL_REPORT_KEY string");

        var key = match.Groups[1].Value.Replace("{team}", "1").Replace("{player}", "23");
        Assert.Equal(GoalReport.Key(1, 23), key);
    }
}
