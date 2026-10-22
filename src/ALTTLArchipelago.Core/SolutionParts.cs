namespace ALTTLArchipelago.Core;

/// <summary>
/// Which of a level's controllers a completion's solution id names.
///
/// The game reports an ending as "&lt;controller&gt;_&lt;n&gt;" - Spoons ends as
/// "Size-(Elastic)_0" or "Stacked_0" - with the controller's name lightly
/// mangled (spaces become dashes, some punctuation goes). So the id's prefix
/// is compared with each controller name on letters and digits only,
/// case-folded. Most ids in fixtures/solution-ids-observed.tsv name a
/// controller this way (SolutionPartsTests.EveryObservedEndingIdIsCounted
/// pins how many). The rest - MedicineCabinet's "Draggables_0", the DLC1
/// cabinets' "Cupboard_0" - name none, and the caller judges the solution by
/// its own requirement.
///
/// WHY IT MATTERS: a solution location's requirement is the level's whole
/// ability set unless its ending is one group that finishes the level alone
/// (rules.py ending_abilities). Judging an ending by the controller it names
/// files it on the abilities it actually used, so Checks.Earned does not
/// withhold Spoons' "Size (Elastic)" ending for Stacking, which that ending
/// never touches.
/// </summary>
public static class SolutionParts
{
    /// <summary>The controllers the id names, in the order given; empty when none.</summary>
    public static IReadOnlyList<string> ControllersFor(string? solutionId, IEnumerable<string> controllerNames)
    {
        var found = new List<string>();
        var key = Normalise(Prefix(solutionId));
        if (key.Length == 0 || controllerNames == null) return found;

        foreach (var name in controllerNames)
        {
            if (name != null && Normalise(name) == key) found.Add(name);
        }
        return found;
    }

    /// <summary>The id without its trailing "_&lt;n&gt;", if it has one.</summary>
    private static string Prefix(string? solutionId)
    {
        var id = solutionId ?? "";
        var cut = id.LastIndexOf('_');
        if (cut <= 0 || cut == id.Length - 1) return id;
        for (int i = cut + 1; i < id.Length; i++)
        {
            if (!char.IsDigit(id[i])) return id;
        }
        return id.Substring(0, cut);
    }

    private static string Normalise(string text)
    {
        var chars = new List<char>(text.Length);
        foreach (var c in text)
        {
            if (char.IsLetterOrDigit(c)) chars.Add(char.ToLowerInvariant(c));
        }
        return new string(chars.ToArray());
    }
}
