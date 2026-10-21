using System.Linq;

namespace ALTTLArchipelago;

/// <summary>
/// The `why:` diagnostic: what a card's badge is reading, and why.
///
/// Debugging surface, not player-facing. It exists because "that badge looks
/// wrong" was answerable only by reasoning about three tables at once.
/// </summary>
internal static partial class Badges
{
    /// <summary>
    /// Log what the badge at this track position is counting, location by
    /// location.
    ///
    /// Nothing in the mod calls it: DevTools `why:` does, by name, so it runs
    /// only when someone asks. A badge that reads wrong is otherwise
    /// unarguable: the state is derived from the seed's requirements, what has
    /// been collected, packs held and abilities held, and only listing all four
    /// per location says which one is responsible.
    /// </summary>
    internal static void Explain(int position)
    {
        var seed = Plugin.Seed;
        var progress = Checks.Progress;
        var abilities = Inventory.Abilities;
        var state = Track.State;
        if (seed == null || progress == null || abilities == null || state == null)
        {
            Plugin.Logger.LogInfo("why: no run is active");
            return;
        }

        var slot = Track.SlotAt(position);
        if (slot < 0)
        {
            Plugin.Logger.LogInfo($"why: position {position} is not a puzzle");
            return;
        }

        var entry = seed.Slots[slot];
        var status = progress.StatusOf(
            slot, Checks.Ledger.IsCollected, state.PacksHeld, abilities);

        Plugin.Logger.LogInfo(
            $"why: position {position} = slot {slot} {entry.LevelId} "
            + $"#{entry.Instance}, badge {status}, {state.PacksHeld} packs held");

        foreach (var name in Checks.Router!.ForSlot(slot))
        {
            var collected = Checks.Ledger.IsCollected(name);
            var reachable = progress.IsReachable(name, state.PacksHeld, abilities);
            seed.Requirements.TryGetValue(name, out var need);

            Plugin.Logger.LogInfo(
                $"why:   {(collected ? "done" : "TODO")} "
                + $"{(reachable ? "reachable" : "BLOCKED  ")} {name}"
                + (need == null ? "" : $"  [needs {need.Packs} packs"
                    + (need.Abilities.Count > 0
                        ? ", " + string.Join(", or ", need.Options.Select(o => string.Join(" + ", o)))
                        : "")
                    + "]"));
        }
    }
}
