using System.Globalization;

namespace ALTTLArchipelago.Core;

/// <summary>
/// The level select's section star count as the game writes it: "1/15 (7%)"
/// (LevelsCompletionInfo.CompletionPercentageString, read on the run's
/// track). Of rounds to the nearest whole number (StarGoalTests: 1 of 15
/// reads 7%); the game's own string rounds up, so they differ: the game
/// shows 1 of 12 as 9% where Of gives 8%.
/// </summary>
public static class CompletionText
{
    public static string Of(int lit, int total)
    {
        var percent = total <= 0 ? 0 : (int)Math.Round(100.0 * lit / total, MidpointRounding.AwayFromZero);
        return string.Create(CultureInfo.InvariantCulture, $"{lit}/{total} ({percent}%)");
    }
}
