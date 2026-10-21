using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// Cross-check the shipped table against the prefab survey.
///
/// THE TWO FILES ANSWER DIFFERENT QUESTIONS, so a difference between them is
/// not automatically a bug and this is deliberately not a "they must match"
/// test.
///
/// - levels.json comes from the DevTools levelsweep, which BOOTS a level and
///   reads level.objectControllers: the controllers that actually REGISTERED.
/// - controller-survey.tsv comes from the prefab walk, which reads
///   GetComponentsInChildren&lt;ObjectController&gt;(true) - note the true, so
///   it includes INACTIVE children. That is authored structure, not runtime
///   behaviour.
///
/// The survey is therefore a superset, for two quite different reasons:
///
/// 1. A PHASED controller, which is real but only registers once the player
///    has solved an earlier group. The sweep boots the level and looks once,
///    so it never sees these however long it waits.
/// 2. A PREFAB GHOST, which sits in the prefab and never registers at all.
///    MedicineCabinet/Cupboard is the documented example
///    (docs/dev/level-data.md).
///
/// Restoring a ghost would mint a location nobody can ever check; leaving a
/// phased one out loses a location and, worse, can hide an ABILITY the level
/// really needs. So the disagreements are pinned one by one: a new one fails
/// the build and has to be explained as one or the other before it goes in.
/// </summary>
public class SurveyCrossCheckTests
{
    /// <summary>
    /// Controllers the prefab has and the runtime table does not, as
    /// "name/type", by level. Measured 2026-09-08 against the shipped pair.
    ///
    /// If you are here because this test failed: do NOT just paste in the new
    /// value. Find out which of the two kinds it is. Play the level and watch
    /// the mod's CONTROLLER MISMATCH line - a phased controller shows up there
    /// when it registers, a ghost never does.
    /// </summary>
    private static readonly Dictionary<string, string[]> KnownGaps = new(StringComparer.Ordinal)
    {
        // GHOSTS. Each is in the prefab, appears in NO level's declared phase
        // list, and does not register at boot. The three levels that reveal
        // controllers progressively all declare what they reveal, and none of
        // these is named, so there is nothing left for them to be. A location
        // behind one could never be checked.
        ["Desktop Computer"] = new[] { "Hourglass/HourglassController" },
        ["MedicineCabinet"] = new[] { "Cupboard/Cupboard" },
        ["Record Player"] = new[] { "Record Player/RecordPlayer" },

        // SEED-VARYING, and the reason is in the game's code rather than in a
        // sample. Books_LevelRandomizer holds this controller in a field named
        // DraggablesForSymmetricSolutions, and the level draws its solutions
        // from a seven-value enum of which two - HEIGHT_SYMMETRIC and
        // WIDTH_SYMMETRIC - are symmetric. So it appears exactly when a
        // symmetric solution is rolled, and a location here would be
        // unearnable in any seed that rolls none.
        //
        // It was first noticed as "present in 6 of 8 sampled seeds", which was
        // the wrong way round: sampling is how you CHECK a rule, not how you
        // find one. Every other generator's controller fields are
        // unconditional and all of them are recorded.
        ["Books (Randomized)"] = new[] { "Draggables/Draggables" },

        // NON-PUZZLE. Radial Dance Party's pan handler. Its ten dances are in
        // the table now; this one is filtered before grouping either way.
        ["Radial Dance Party"] = new[] { "Manager/Pannables" },

        // THE PHASE DRIVER. `Nested Tupperware` is the component that owns
        // GetPhaseControllers() and advances the level from one phase to the
        // next. It is not a puzzle group and must never become a location.
        // Its six phases, `Food` included, are all in the table now.
        ["TupperwareNesting"] = new[] { "Nested Tupperware/TupperwareNesting" },

        // MECHANISM, not objectives. TupperwareTower is one puzzle - build the
        // tower - and these two StackableGrids are how it works: the base the
        // tower sits on, and the queue of blocks that fall for you to place.
        // Neither ever raises a solved event, so both were dead locations: the
        // card could never go gold and fill could have put progression on one.
        //
        // Evidence. droha completed the level and only `Tower` fired a check,
        // while holding Grids and actively dragging the falling blocks - so the
        // two that were unlocked and in use still did not solve. And in the
        // only other two levels that use StackableGrid it is the SOLE
        // controller, where it plainly is the puzzle.
        //
        // Grids is still REQUIRED here and is recorded as an extraAbility: the
        // falling blocks are dimmed without it, and a tower cannot be built
        // out of blocks you cannot pick up.
        ["TupperwareTower"] = new[]
        {
            "Falling Blocks/StackableGrid",
            "Foundation/StackableGrid",
        },

        // OPTIONAL DECORATION. These two register, and unlike the mechanism
        // controllers above they DO raise a solved event when forced - so
        // they are not ghosts and not mechanisms. They are simply not part of
        // the puzzle: the level asks you to find the eggs and fill the
        // carton, and it ends the moment you have.
        //
        // Evidence, measured rather than argued.
        // tools/probe-dead-controllers.py --only EggsContainable solves the
        // eggs and NOTHING else, leaving both of these untouched, and the
        // game raises LevelComplete anyway. droha's multiworld agrees from
        // the other direction: the room log shows `Solution 1` and
        // `Eggs Containable` firing together at 03:31 while holding both
        // Containers and Stacking, with neither of these ever checked.
        //
        // So as locations they were unearnable in practice - the card sat
        // half red forever, advertising work the puzzle never asks for.
        // droha, having played it: "it should only have 1 location, just the
        // solution."
        //
        // AND STACKING IS NOT AN extraAbility HERE, deliberately - contrast
        // TupperwareTower above, where Grids is. The tupperware is dimmed
        // without Stacking, but the level finishes without touching it, so
        // requiring Stacking would hold the only check on this level behind
        // an item the player never needs to use.
        ["SomethingEggstra Fridge"] = new[]
        {
            "StandardObjects/Draggables",
            "Stackables (Tupperware)/StackablesY",
        },

        // ---- DLC, measured 2026-09-17 -----------------------------------
        //
        // THE CUPBOARD GHOST, eight more of it. MedicineCabinet above is the
        // base game's one: a prefab Cupboard that never registers at load.
        // Every DLC cupboard level has the same component and it behaves the
        // same way, which is what makes this a pattern rather than eight
        // separate judgements.
        //
        // The ABILITY is still real and is recorded as an extraAbility on
        // each - exactly as MedicineCabinet records Drawer. The cupboard is
        // the door to everything inside it, so a player without Drawer cannot
        // reach the puzzle; the component simply never pays a check itself.
        ["DLC1 Clock Cupboard"] = new[] { "Cupboard/Cupboard" },
        ["DLC1 Bathroom Cupboard"] = new[] { "Cupboard/Cupboard" },
        ["DLC1 Tea Cabinet"] = new[] { "Cupboard/Cupboard" },
        ["DLC1 Pantry"] = new[] { "Cupboard/Cupboard" },
        ["DLC1 Media Cabinet"] = new[] { "Cupboard/Cupboard" },
        ["DLC1 Trophy Cabinet"] = new[] { "Cupboard/Cupboard" },
        ["DLC2 Bells"] = new[] { "Cupboard/Cupboard" },
        ["DLC2 Whistles"] = new[] { "CupboardController/Cupboard" },

        // A bare Draggables in the prefab of a level whose whole puzzle is one
        // Distributables controller. levelClass is plain `Level`, so it
        // declares no phases, and nothing reveals it.
        ["DLC2 Pizza"] = new[] { "Draggables/Draggables" },

        // PHASE-SUSPECTED, NOT GHOSTS, and deliberately not restored.
        //
        // These two are the DLC finales and their levelClass is bespoke -
        // DrawerBossDLC1 and DrawerBossDLC2, not `Level`. The sweep knows
        // exactly three phase mechanisms (PhasedLevel.phases,
        // TupperwareNesting.GetPhaseControllers, RadialDanceParty.dances) and
        // neither boss uses one, so "absent at boot and named in no phase
        // list" does NOT prove ghost here the way it does above - it only
        // proves the sweep cannot see them.
        //
        // So the conservative half is taken and the risky half is not:
        // DLC2 Boss records Ordering and Swapping as extraAbilities, because
        // a requirement superset only over-gates, while RESTORING these as
        // controllers would mint locations that may be unearnable. DLC1
        // Boss's three are plain Draggables and imply no ability at all.
        //
        // TO SETTLE IT: play either boss and watch the mod's CONTROLLER
        // MISMATCH line. A phased controller appears there when it registers;
        // a ghost never does. If they register, restore them here.
        // DLC1 Boss SETTLED 2026-09-23 the same way as DLC2 Boss: droha played
        // it holding only Drawer and Dining Room, Parking Lot and Landscape
        // all registered and solved, in that order, before the keys. They
        // are restored to the table, so DLC1 Boss no longer disagrees.
        // SETTLED for DLC2 Boss on 2026-09-23: droha played it twice under
        // tools/record-unlocks.py and Locks, Compass and Knives all
        // registered and solved, so they are restored to the table. What is
        // left is the reverse: the Drawer Controller the prefab has, which
        // never solved in either run - one of them a full completion - and
        // was removed as a location that could never be earned.
        ["DLC2 Boss"] = new[]
        {
            "Drawer Controller/DrawerController",
        },

        // IndexControlledPhaseLevel, whose nine phases the sweep reads as
        // unnamed. The missing controller names itself a helper - "for
        // Bottles Target Detection" - rather than a puzzle group, and it is
        // plain Draggables, so it implies no ability either way.
        ["DLC2 Ghost Cat"] = new[]
        {
            "Draggables (for Bottles Target Detection)/Draggables",
        },
    };

    /// <summary>
    /// Levels where the prefab implies an ability the SOLUTION does not need.
    ///
    /// The rule below is "anything in the prefab could be needed, so declare
    /// it", which is right whenever every controller is part of the puzzle.
    /// It is wrong for a level that finishes while some of its controllers
    /// are untouched: declaring their abilities would gate a check that is
    /// already reachable without them.
    ///
    /// A member here needs a MEASUREMENT, not an argument - solve only the
    /// controllers that matter and show the game still raises LevelComplete.
    /// </summary>
    private static readonly Dictionary<string, string[]> OptionalAbilities =
        new(StringComparer.Ordinal)
    {
        // Measured: solving only EggsContainable completes the level with the
        // tupperware untouched. See the KnownGaps entry above.
        ["SomethingEggstra Fridge"] = new[] { "Stacking" },
    };

    private sealed record SurveyRow(string LevelId, string Controller, string Type);

    private static List<SurveyRow> Survey()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "controller-survey.tsv");
        Assert.True(File.Exists(path), $"controller-survey.tsv missing at {path}");

        var lines = File.ReadAllLines(path);
        var head = lines[0].Split('\t');
        int level = Array.IndexOf(head, "levelId");
        int ctrl = Array.IndexOf(head, "controller");
        int type = Array.IndexOf(head, "controllerType");

        var rows = new List<SurveyRow>();
        foreach (var line in lines.Skip(1))
        {
            if (line.Length == 0) continue;
            var f = line.Split('\t');
            if (f.Length <= ctrl || f[ctrl].Length == 0) continue;
            rows.Add(new SurveyRow(f[level], f[ctrl], f[type]));
        }
        return rows;
    }

    private static Dictionary<string, List<SurveyRow>> SurveyByLevel() =>
        Survey().GroupBy(r => r.LevelId)
                .ToDictionary(g => g.Key, g => g.ToList(), StringComparer.Ordinal);

    private static LevelTable Table()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "levels.json");
        return LevelTable.FromJson(File.ReadAllText(path));
    }

    [Fact]
    public void TheTableIsNeverAheadOfTheSurvey()
    {
        // The survey walks the prefab including inactive children, so anything
        // that can ever register is in it. A controller the table has and the
        // survey does not would mean one of the two files is stale, and which
        // one is not answerable from here.
        var survey = SurveyByLevel();

        foreach (var level in Table().Levels)
        {
            if (!survey.TryGetValue(level.LevelId, out var rows)) continue;
            var seen = rows.Select(r => r.Controller).ToHashSet(StringComparer.Ordinal);
            foreach (var c in level.Controllers)
            {
                Assert.True(seen.Contains(c.Name),
                    $"{level.LevelId}/{c.Name} is in the table but not the prefab survey; "
                    + "one of the two files is stale");
            }
        }
    }

    [Fact]
    public void TheTwoTablesDisagreeOnlyWhereWeHaveWrittenItDown()
    {
        var survey = SurveyByLevel();

        var gaps = new Dictionary<string, string[]>(StringComparer.Ordinal);
        foreach (var level in Table().Levels)
        {
            if (!survey.TryGetValue(level.LevelId, out var rows)) continue;
            var have = level.Controllers.Select(c => c.Name).ToHashSet(StringComparer.Ordinal);
            var missing = rows
                .Where(r => !have.Contains(r.Controller))
                .Select(r => $"{r.Controller}/{r.Type}")
                .Distinct(StringComparer.Ordinal)
                .OrderBy(s => s, StringComparer.Ordinal)
                .ToArray();
            if (missing.Length > 0) gaps[level.LevelId] = missing;
        }

        Assert.Equal(
            KnownGaps.Keys.OrderBy(k => k, StringComparer.Ordinal).ToArray(),
            gaps.Keys.OrderBy(k => k, StringComparer.Ordinal).ToArray());

        foreach (var pair in KnownGaps)
        {
            Assert.Equal(
                pair.Value.OrderBy(s => s, StringComparer.Ordinal).ToArray(),
                gaps[pair.Key].OrderBy(s => s, StringComparer.Ordinal).ToArray());
        }
    }

    /// <summary>
    /// THE ONE THAT MATTERS. A lost location is a shame; a lost ABILITY is a
    /// seed that cannot be finished.
    ///
    /// If a level's later phase needs Grids and the table never saw the grid
    /// controller, the generator believes the level is finishable without
    /// Grids and is free to put progression behind it. That is exactly what
    /// happened on TupperwareNesting during the 0.3.1 playtest.
    ///
    /// The prefab sees every phase, so this is answerable statically and needs
    /// no play session: every ability the prefab implies must appear in the
    /// level's requirements, whether it got there from a registered controller
    /// or from an explicit extraAbilities entry.
    ///
    /// Note this asserts REQUIREMENTS (AbilitiesForLevel), not what the level
    /// teaches (AbilitiesTaughtBy). A phase-only controller makes the level
    /// need the ability; it does not make the level a place to learn it,
    /// because the mechanic-coverage guarantee has to be earnable from the
    /// opening state.
    /// </summary>
    [Fact]
    public void NoLevelNeedsAnAbilityItsRequirementsDoNotDeclare()
    {
        var survey = SurveyByLevel();

        foreach (var level in Table().Levels)
        {
            if (!survey.TryGetValue(level.LevelId, out var rows)) continue;

            var implied = rows
                .Where(r => AbilityClasses.IsPuzzleController(new ControllerInfo { Type = r.Type }))
                .Select(r => AbilityClasses.ForClass(r.Type))
                .Where(a => a != null && !AbilityClasses.Baseline.Contains(a!))
                .Select(a => a!)
                .ToHashSet(StringComparer.Ordinal);

            var declared = ControllerGroups.AbilitiesForLevel(level);
            OptionalAbilities.TryGetValue(level.LevelId, out var optional);

            var undeclared = implied
                .Where(a => !declared.Contains(a))
                .Where(a => optional == null || !optional.Contains(a, StringComparer.Ordinal))
                .OrderBy(a => a, StringComparer.Ordinal)
                .ToArray();

            Assert.True(undeclared.Length == 0,
                $"{level.LevelId} can need {string.Join(", ", undeclared)} but does not "
                + "require it; add it to extraAbilities in levels.json - or, if "
                + "the level demonstrably finishes without it, to OptionalAbilities "
                + "with the measurement that shows so");
        }
    }
}
