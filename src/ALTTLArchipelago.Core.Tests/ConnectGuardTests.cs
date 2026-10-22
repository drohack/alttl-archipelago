using ALTTLArchipelago.Core;
using Xunit;

namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// The decision a login still has to pass (ConnectGuard).
/// </summary>
public class ConnectGuardTests
{
    // ---- DLC ------------------------------------------------------------

    [Fact]
    public void ASeedNeedingNoDlcConnectsOnAMachineWithNone()
    {
        var verdict = ConnectGuard.Evaluate(Playable(), "0.3.3",
                                            Array.Empty<string>());
        Assert.Null(verdict.Refusal);
    }

    [Fact]
    public void ASeedNeedingADlcThePlayerLacksIsRefusedByName()
    {
        var slot = Playable();
        slot.SeeingStars = true;

        var verdict = ConnectGuard.Evaluate(slot, "0.3.3", new[] { "DLC1" });

        Assert.NotNull(verdict.Refusal);
        // The name a player would recognise from their store page, not DLC2.
        Assert.Contains("Seeing Stars", verdict.Refusal);
    }

    [Fact]
    public void BothMissingDlcsAreNamed()
    {
        var slot = Playable();
        slot.CupboardsAndDrawers = true;
        slot.SeeingStars = true;

        var verdict = ConnectGuard.Evaluate(slot, "0.3.3", Array.Empty<string>());

        Assert.NotNull(verdict.Refusal);
        Assert.Contains("Cupboards and Drawers", verdict.Refusal);
        Assert.Contains("Seeing Stars", verdict.Refusal);
    }

    [Fact]
    public void OwningTheDlcTheSeedNeedsConnects()
    {
        var slot = Playable();
        slot.CupboardsAndDrawers = true;

        var verdict = ConnectGuard.Evaluate(slot, "0.3.3",
                                            new[] { "DLC1", "DLC2" });

        Assert.Null(verdict.Refusal);
    }

    /// <summary>
    /// A null DLC list skips the check (ConnectGuard.Evaluate's installedDlc).
    /// </summary>
    [Fact]
    public void AnUnknownDlcListSkipsTheCheckRatherThanRefusing()
    {
        var slot = Playable();
        slot.CupboardsAndDrawers = true;
        slot.SeeingStars = true;

        Assert.Null(ConnectGuard.Evaluate(slot, "0.3.3", null).Refusal);
        Assert.Null(ConnectGuard.Evaluate(slot, "0.3.3", null).Refusal);
    }

    /// <summary>
    /// The flags decide, not the draw (SlotData.RequiredDlc).
    /// </summary>
    [Fact]
    public void TheFlagsDecideEvenWhenNoSlotDrewADlcLevel()
    {
        var slot = Playable();
        slot.SeeingStars = true;
        Assert.DoesNotContain(slot.Slots, s => s.LevelId.StartsWith("DLC2 ", StringComparison.Ordinal));

        Assert.NotNull(ConnectGuard.Evaluate(slot, "0.3.3",
                                             Array.Empty<string>()).Refusal);
    }

    /// <summary>
    /// A payload with nothing wrong with it - the REAL one the generator
    /// produces, not a hand-built stand-in.
    ///
    /// A synthetic "playable" payload is the wrong fixture here: it proves
    /// only that the fixture satisfies Problems(), and getting it wrong reads
    /// as the guard misbehaving. This loads the golden seed the apworld's own
    /// tests write, so "accepted" means a seed a player could actually be
    /// handed. Each call reparses, so a test may mutate its copy freely.
    /// </summary>
    private static SlotData Playable(string worldVersion = "0.3.3")
    {
        var slot = ExampleSeed.Load();
        slot.WorldVersion = worldVersion;
        return slot;
    }

    /// <summary>The same payload, made incoherent in one specific way.</summary>
    private static SlotData WithNoPacks(string worldVersion = "0.3.3")
    {
        var slot = Playable(worldVersion);
        slot.PackSize = 0;
        slot.PackBoundaries = new List<int>();
        return slot;
    }

    [Fact]
    public void AMatchingPairIsPlayedWithNothingToSay()
    {
        var verdict = ConnectGuard.Evaluate(Playable("0.3.3"), "0.3.3", null);

        Assert.True(verdict.Accepted);
        Assert.Null(verdict.Refusal);
        Assert.Null(verdict.Warning);
    }

    [Fact]
    public void AMismatchedApworldIsRefused()
    {
        // Why an exact match: SlotData.VersionMismatch.
        var verdict = ConnectGuard.Evaluate(Playable("0.3.2"), "0.3.1", null);

        Assert.False(verdict.Accepted);
        Assert.Contains("0.3.2", verdict.Refusal);
        Assert.Contains("0.3.1", verdict.Refusal);
    }

    [Fact]
    public void TheVersionIsCheckedBeforeTheRestOfThePayload()
    {
        // ORDER IS THE CONTRACT; why: ConnectGuard.
        var verdict = ConnectGuard.Evaluate(WithNoPacks("0.9.9"), "0.3.3", null);

        Assert.False(verdict.Accepted);
        Assert.Contains("0.9.9", verdict.Refusal);
        Assert.DoesNotContain("cannot be played", verdict.Refusal);
    }

    [Fact]
    public void AnIncoherentPayloadIsRefusedRatherThanLogged()
    {
        // pack_size 0 with no boundaries leaves OpenSlots at 0 forever - a
        // track that never opens a single card.
        var verdict = ConnectGuard.Evaluate(WithNoPacks(), "0.3.3", null);

        Assert.False(verdict.Accepted);
        Assert.Contains("this seed cannot be played", verdict.Refusal);
    }

    [Fact]
    public void ARunWithNoSlotsIsRefused()
    {
        var slot = Playable();
        slot.Slots = new List<SlotEntry>();

        var verdict = ConnectGuard.Evaluate(slot, "0.3.3", null);

        Assert.False(verdict.Accepted);
        Assert.Contains("this seed cannot be played", verdict.Refusal);
    }

    [Fact]
    public void EverySeparateProblemIsNamed()
    {
        // The player gets the whole list, not the first one, so a badly
        // generated seed is diagnosed in one attempt rather than N.
        var slot = WithNoPacks();
        slot.Slots = new List<SlotEntry>();

        var verdict = ConnectGuard.Evaluate(slot, "0.3.3", null);

        Assert.False(verdict.Accepted);
        Assert.Contains("; ", verdict.Refusal);
    }

    [Fact]
    public void ASeedTooOldToNameItsVersionIsAllowedWithAWarning()
    {
        // A seed with no version field is an UNKNOWN, not a mismatch.
        var verdict = ConnectGuard.Evaluate(Playable(""), "0.3.3", null);

        Assert.True(verdict.Accepted);
        Assert.Equal(ConnectGuard.UnknownVersionWarning, verdict.Warning);
    }

    [Fact]
    public void AnUnreadableModVersionDisablesTheCheckRatherThanTheConnection()
    {
        // Empty means the assembly version could not be read
        // (ConnectGuard.Evaluate's modVersion).
        var verdict = ConnectGuard.Evaluate(Playable("0.3.1"), "", null);

        Assert.True(verdict.Accepted);
        Assert.Null(verdict.Warning);
    }

    [Fact]
    public void AnOldSeedWithABrokenPayloadIsStillRefused()
    {
        // The version being unknown must not wave the rest of the payload
        // through - the two guards are independent.
        var verdict = ConnectGuard.Evaluate(WithNoPacks(""), "0.3.3", null);

        Assert.False(verdict.Accepted);
        Assert.Contains("this seed cannot be played", verdict.Refusal);
    }

    [Fact]
    public void TheRefusalIsWrittenForAPlayerNotALog()
    {
        // It goes straight into the connection pane, so it has to name the fix.
        var verdict = ConnectGuard.Evaluate(Playable("0.3.2"), "0.3.1", null);

        Assert.Contains("install the matching pair",
                        verdict.Refusal!.ToLowerInvariant());
    }
}
