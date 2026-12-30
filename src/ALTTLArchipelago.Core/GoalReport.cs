namespace ALTTLArchipelago.Core;

/// <summary>
/// Where the mod keeps its goal count in the server's data storage, for
/// Universal Tracker.
///
/// A tracker works out what COULD be beaten, never what has been, so it cannot
/// tell by itself when the credits open. The apworld reads this key
/// (GOAL_REPORT_KEY in universal_tracker.py); the value is a whole number, the
/// same one the credits card counts.
/// </summary>
public static class GoalReport
{
    public static string Key(int team, int slot) => $"alttl_goal_{team}_{slot}";
}
