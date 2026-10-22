using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.DataTools;

/// <summary>
/// One checkable unit of a level: either a lone controller, or several
/// controllers that cannot be solved apart from one another.
/// </summary>
public sealed class ControllerGroup
{
    /// <summary>Member controller names, sorted, so the group is stable.</summary>
    public IReadOnlyList<string> Members { get; init; } = Array.Empty<string>();

    /// <summary>
    /// The group's stable identity - the alphabetically first member, so it
    /// does not change if the game ever reorders controllers. It keys the
    /// group in names.json "parts" and in EndingInfo.Group; the mod matches a
    /// solved event by member name (NamesExport's "members").
    /// </summary>
    public string Name => Members.Count > 0 ? Members[0] : "";

    /// <summary>
    /// What a player is shown, in location names and hints: the same group
    /// with its redundant component-type suffix stripped. See PartNames.
    /// </summary>
    public string DisplayName { get; init; } = "";

    /// <summary>
    /// Abilities needed to solve this group: its own members' abilities, plus
    /// those of everything it depends on, transitively. A one-way dependency
    /// does not merge two groups, but it does mean you cannot finish the
    /// dependent one without the ability for the thing it waits on.
    /// </summary>
    public IReadOnlySet<string> Abilities { get; init; } = new HashSet<string>();
}

/// <summary>
/// Turns a level's controllers into checkable groups.
///
/// The rule comes from measurement, not taste. Dependencies fall into two
/// shapes, and the difference decides whether they merge.
///
/// A MUTUAL pair (matchDependencySolutions: two controllers whose solutions
/// must agree, like the pieces and shadows in Chess Shadows) is one puzzle
/// wearing two hats, so minting two locations for it would create two checks
/// that can only ever be collected together.
///
/// The dependencies come from levels.json, a RUNTIME sweep plus hand-authored
/// containment and phase edges, not from fixtures/controller-survey.tsv (a
/// PREFAB walk): dependencies are wired up at registration rather than
/// serialised on the prefab, so the survey sees far fewer. The graph is not a
/// curiosity; it is the difference between a finishable seed and a dead card.
///
/// A one-way dependency is different. Desktop Computer's "Computer Errors"
/// waits on "Computer Desktop", but they are genuinely solved one after the
/// other, so they stay two locations - the dependent one simply carries the
/// other's abilities in its requirement.
/// </summary>
public static class ControllerGroups
{
    public static IReadOnlyList<ControllerGroup> For(LevelInfo level)
    {
        var gating = level.Controllers.Where(AbilityClasses.IsPuzzleController).ToList();

        // A notALocation controller is no group of its own, but its ability
        // still reaches whatever depends on it (see gatingByName below).
        var puzzles = gating.Where(c => !c.NotALocation).ToList();

        // Controllers sharing a GameObject name are one visual group wearing
        // two components (Radial Dance Party lists "Radial Cat Toys 1" as both
        // a RadialDance and a Draggables). Collapse by name, unioning types.
        var byName = new Dictionary<string, List<ControllerInfo>>(StringComparer.Ordinal);
        foreach (var c in puzzles)
        {
            if (!byName.TryGetValue(c.Name, out var list))
            {
                list = new List<ControllerInfo>();
                byName[c.Name] = list;
            }
            list.Add(c);
        }

        var names = byName.Keys.OrderBy(n => n, StringComparer.Ordinal).ToList();

        // Merge only MUTUAL dependencies. Union-find over the pairs where each
        // side names the other.
        var parent = names.ToDictionary(n => n, n => n, StringComparer.Ordinal);

        string Find(string x)
        {
            while (parent[x] != x) { parent[x] = parent[parent[x]]; x = parent[x]; }
            return x;
        }
        void Union(string a, string b)
        {
            var (ra, rb) = (Find(a), Find(b));
            if (ra != rb) parent[rb] = ra;
        }

        bool DependsOn(string from, string to)
            => byName.TryGetValue(from, out var cs)
               && cs.Any(c => c.DependsOn.Contains(to, StringComparer.Ordinal));

        foreach (var a in names)
        {
            foreach (var b in names)
            {
                if (a == b) continue;
                if (DependsOn(a, b) && DependsOn(b, a)) Union(a, b);
            }
        }

        var gatingByName = gating
            .GroupBy(c => c.Name, StringComparer.Ordinal)
            .ToDictionary(g => g.Key, g => g.ToList(), StringComparer.Ordinal);

        // Abilities a single named controller needs, ignoring dependencies.
        IEnumerable<string> Own(string name)
            => gatingByName[name]
                .Select(c => AbilityClasses.ForClass(c.Type))
                .Where(a => a != null)!
                .Cast<string>();

        // EVERY controller by name, puzzles and non-puzzles alike, so a chain
        // can be followed THROUGH something that carries no ability of its own.
        // Walking only the filtered map would lose B in A -> Pannables -> B,
        // silently: the group would require less than it should, which is the
        // one direction that makes a seed unfinishable.
        var allByName = new Dictionary<string, List<ControllerInfo>>(StringComparer.Ordinal);
        foreach (var c in level.Controllers)
        {
            if (!allByName.TryGetValue(c.Name, out var list))
            {
                list = new List<ControllerInfo>();
                allByName[c.Name] = list;
            }
            list.Add(c);
        }

        // Plus everything reachable through dependencies, transitively.
        IReadOnlySet<string> WithDependencies(IEnumerable<string> members)
        {
            var need = new HashSet<string>(StringComparer.Ordinal);
            var seen = new HashSet<string>(members, StringComparer.Ordinal);
            var queue = new Queue<string>(seen);
            while (queue.Count > 0)
            {
                var n = queue.Dequeue();

                // Abilities only from puzzle controllers...
                if (gatingByName.ContainsKey(n))
                {
                    foreach (var a in Own(n)) need.Add(a);
                }

                // ...but keep walking regardless of what this one was.
                if (!allByName.TryGetValue(n, out var cs)) continue;
                foreach (var c in cs)
                {
                    foreach (var d in c.DependsOn)
                    {
                        if (seen.Add(d)) queue.Enqueue(d);
                    }
                }
            }
            return need;
        }

        var display = PartNames.ForLevel(level);

        // HAND-MERGED PARTS (LevelInfo.MergedParts): several controllers the
        // player sees as one thing - Medicine Cabinet's red items - checked as
        // one part, named for what they are.
        var mergedName = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var merge in level.MergedParts)
        {
            var present = merge.Value.Where(parent.ContainsKey).ToList();
            for (int i = 1; i < present.Count; i++) Union(present[0], present[i]);
            foreach (var m in present) mergedName[m] = merge.Key;
        }

        return names
            .GroupBy(Find, StringComparer.Ordinal)
            .Select(g =>
            {
                var members = g.OrderBy(n => n, StringComparer.Ordinal).ToList();
                var lead = members[0];
                return new ControllerGroup
                {
                    Members = members,
                    Abilities = WithDependencies(members),
                    DisplayName = mergedName.TryGetValue(lead, out var merged) ? merged
                        : display.TryGetValue(lead, out var d) ? d : lead,
                };
            })
            .OrderBy(g => g.Name, StringComparer.Ordinal)
            .ToList();
    }

    /// <summary>
    /// Every ability the level needs to be finished outright - the union over
    /// all its groups. This is the Beaten location's requirement, and a
    /// solution's unless its ending is one group that finishes the level alone
    /// (rules.py ending_abilities).
    /// </summary>
    public static IReadOnlySet<string> AbilitiesForLevel(LevelInfo level)
    {
        var all = new HashSet<string>(AbilitiesTaughtBy(level), StringComparer.Ordinal);

        // Plus what the registered controllers cannot reveal - see
        // LevelInfo.ExtraAbilities. Deliberately NOT folded into the groups:
        // these abilities belong to the level as a whole, and giving them to a
        // group would put them on a part location that does not need them.
        foreach (var a in level.ExtraAbilities) all.Add(a);

        return all;
    }

    /// <summary>
    /// The abilities this level's registered controllers need (notALocation
    /// ones included), without ExtraAbilities, which AbilitiesForLevel adds.
    ///
    /// MedicineCabinet is the example: its Drawer comes only from a prefab
    /// Cupboard that does not register at load, so it is in AbilitiesForLevel
    /// and not here. The apworld's coverage draw (slots.py) uses the full set,
    /// extraAbilities included (data.Level.abilities).
    /// </summary>
    public static IReadOnlySet<string> AbilitiesTaughtBy(LevelInfo level)
    {
        var all = new HashSet<string>(StringComparer.Ordinal);
        foreach (var g in For(level))
        {
            foreach (var a in g.Abilities) all.Add(a);
        }

        // A notALocation controller is in no group, but the level still makes
        // the player use it (a drawer solved at load is still opened to reach
        // what is inside). Dropping it here would understate the level.
        foreach (var c in level.Controllers)
        {
            if (!c.NotALocation || !AbilityClasses.IsPuzzleController(c)) continue;
            var a = AbilityClasses.ForClass(c.Type);
            if (a != null) all.Add(a);
        }
        return all;
    }
}
