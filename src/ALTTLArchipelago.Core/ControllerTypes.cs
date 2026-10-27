using System;
using System.Collections.Generic;

namespace ALTTLArchipelago.Core;

/// <summary>
/// Controller types that never carry a location.
///
/// The level table lists every ObjectController a level registers, and the
/// name table turns most of them into part locations. Most - not all. A
/// controller that is scenery or a camera aid registers like any other and can
/// even report itself solved, but there is nothing to check.
///
/// ONLY PANNABLES IS SKIPPED BY TYPE. The exporter leaves it out of every
/// level's controller groups (AbilityClasses.NotPuzzles), so no level makes a
/// location of it. Other controllers that never carry one (every
/// DrawerController, for one) are marked notALocation per controller in
/// levels.json, reach the mod as SlotData.NotLocations, and are skipped before
/// this check is asked. A type belongs here only when it joins
/// AbilityClasses.NotPuzzles too. To see which types no level scores:
///
///     for each level, for each controller, is controller.name in any of
///     names.json levels[level].parts[*].members?
///
/// WHAT GOES WRONG WITHOUT IT. The mod reports a CONTROLLER MISMATCH on every
/// level holding one, which reads as "the logic and the game disagree about
/// what is solvable" - for a type that was never meant to be solvable. And the
/// release harness tries to force-solve it: SetSolved takes, but dispatching
/// the solved event through the game's own handler throws (the interop
/// wrapper hides the inner type), the level never finishes, and it burns
/// every retry and is declared unfinishable (Desktop Computer, for one).
/// </summary>
public static class ControllerTypes
{
    /// <summary>
    /// Runtime type names, as GetIl2CppType().Name reports them.
    /// </summary>
    private static readonly IReadOnlyCollection<string> NeverScored =
        new HashSet<string>(StringComparer.Ordinal) { "Pannables" };

    /// <summary>
    /// Can a controller of this runtime type ever carry a location?
    ///
    /// Null and empty are SCORED, deliberately: an unknown type is worth a
    /// mismatch warning, and silence is the failure mode this exists to stop.
    /// </summary>
    public static bool Scores(string? runtimeType)
        => string.IsNullOrEmpty(runtimeType)
           || !NeverScored.Contains(runtimeType!);
}
