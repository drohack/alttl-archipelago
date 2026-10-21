namespace ALTTLArchipelago.Core;

/// <summary>
/// Fixed endings, as the mod meets them: a completion's solution id matched
/// against the seed's ending table (slot_data "endings"). The table itself
/// is built at export time by DataTools' EndingTable.
/// </summary>
public static class Endings
{
    /// <summary>
    /// The ids one table entry answers to: "Shuffle_1|Draggables_0" is either.
    /// Books (Randomized)'s Draggables_0 lands on its second entry only when
    /// the seed's rules cannot be read; see Canonical for what it really is.
    /// </summary>
    public static IReadOnlyList<string> Alternatives(string? id)
        => id == null ? Array.Empty<string>() : id.Split('|');

    /// <summary>
    /// The id a completion files under, once the seed's own rules are known.
    ///
    /// Books (Randomized) picks two sorting rules per seed; a *_SYMMETRIC rule
    /// adds a second controller, Draggables, and Draggables_0 is that rule
    /// done, WHEREVER THE SEED PUTS IT. Measured 2026-09-28 (DevTools
    /// `boot:995:<seed>` then `rules`): both seeds on which two players
    /// finished both rules and got one check chose the symmetric rule first
    /// (HEIGHT_SYMMETRIC+IMAGE, WIDTH_SYMMETRIC+HEIGHT) and reported
    /// Draggables_0 and Shuffle_1, where Shuffle_1 is the other rule. 16 of 40
    /// swept seeds put it first, 5 second. The game gives Draggables
    /// SolutionId 1 on both orders, so that field is no guide.
    ///
    /// So Draggables_0 becomes the Shuffle entry of the symmetric rule's
    /// position; anything else, or rules that cannot be read, is left alone
    /// and the table's alternatives answer as before.
    /// </summary>
    public static string Canonical(string levelId, string solutionId,
                                   string? firstRule, string? secondRule)
    {
        if (levelId != "Books (Randomized)" || solutionId != "Draggables_0") return solutionId;
        if (IsSymmetric(firstRule)) return "Shuffle_0";
        if (IsSymmetric(secondRule)) return "Shuffle_1";
        return solutionId;
    }

    private static bool IsSymmetric(string? rule)
        => rule != null && rule.IndexOf("SYMMETRIC", StringComparison.Ordinal) >= 0;
}
