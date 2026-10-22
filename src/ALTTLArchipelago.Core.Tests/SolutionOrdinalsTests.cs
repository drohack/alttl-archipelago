using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// The distinct solution ids found on each slot, in the order found. Which
/// location an id files is CheckRouter.ForEnding's; a level with no ending
/// table files the Nth distinct id as Solution N, so getting the count wrong
/// either hands out checks nobody earned or withholds ones they did.
/// </summary>
public class SolutionOrdinalsTests
{
    [Fact]
    public void DistinctSolutionsAreNumberedInTheOrderTheyAreFound()
    {
        var ordinals = new SolutionOrdinals();

        Assert.Equal(1, ordinals.Record(3, "Stacked_0"));
        Assert.Equal(2, ordinals.Record(3, "ByColour_0"));
        Assert.Equal(3, ordinals.Record(3, "BySize_0"));
    }

    [Fact]
    public void SolvingTheSameArrangementAgainIsNotANewCheck()
    {
        // Why distinct ids, not completions: SolutionOrdinals.
        var ordinals = new SolutionOrdinals();

        Assert.Equal(1, ordinals.Record(3, "Stacked_0"));
        Assert.Equal(0, ordinals.Record(3, "Stacked_0"));
        Assert.Equal(0, ordinals.Record(3, "Stacked_0"));
        Assert.Equal(1, ordinals.CountFor(3));
    }

    [Fact]
    public void PeekAnswersWhatRecordWouldWithoutRecording()
    {
        var ordinals = new SolutionOrdinals();

        Assert.Equal(1, ordinals.Peek(3, "Stacked_0"));
        Assert.Equal(1, ordinals.Peek(3, "Stacked_0"));
        Assert.Equal(0, ordinals.CountFor(3));

        ordinals.Record(3, "Stacked_0");
        Assert.Equal(0, ordinals.Peek(3, "Stacked_0"));
        Assert.Equal(2, ordinals.Peek(3, "ByColour_0"));
    }

    [Fact]
    public void SlotsAreCountedSeparately()
    {
        // Two slots can be the same LEVEL - a repeated puzzle - and would then
        // report identical solution ids. They are different cards with
        // different locations.
        var ordinals = new SolutionOrdinals();

        Assert.Equal(1, ordinals.Record(1, "Stacked_0"));
        Assert.Equal(1, ordinals.Record(2, "Stacked_0"));
        Assert.Equal(1, ordinals.CountFor(1));
        Assert.Equal(1, ordinals.CountFor(2));
    }

    [Fact]
    public void ALevelThatReportsNoIdStillHasOneSolution()
    {
        // Some completions arrive with an empty SolutionId. Refusing those
        // would mean the level could never be checked at all.
        var ordinals = new SolutionOrdinals();

        Assert.Equal(1, ordinals.Record(0, ""));
        Assert.Equal(0, ordinals.Record(0, ""));
    }

    [Fact]
    public void AnUnknownSlotIsRefusedRatherThanRecordedAgainstNothing()
    {
        var ordinals = new SolutionOrdinals();

        Assert.Equal(0, ordinals.Record(-1, "Stacked_0"));
        Assert.Equal(0, ordinals.CountFor(-1));
    }

    /// <summary>
    /// A relaunch must not restart the ordinals at 1 (SolutionOrdinals.Seed).
    /// </summary>
    [Fact]
    public void SeedingRestoresOrdinalsSoARelaunchDoesNotRefileSolutionOne()
    {
        var before = new SolutionOrdinals();
        Assert.Equal(1, before.Record(0, "Pan_0"));
        Assert.Equal(2, before.Record(0, "Pan_1"));

        // The game closes. A fresh session, and the save says two arrangements
        // were already found.
        var after = new SolutionOrdinals();
        Assert.Equal(2, after.Seed(0, new[] { "Pan_0", "Pan_1" }));

        // The third arrangement must file Solution 3, not Solution 1.
        Assert.Equal(3, after.Record(0, "Pan_2"));

        // And a repeat of an old one is still not a new check.
        Assert.Equal(0, after.Record(0, "Pan_0"));
    }

    [Fact]
    public void SeedingTwiceIsHarmless()
    {
        // EnterSlot runs every time the card is opened, so this happens.
        var ordinals = new SolutionOrdinals();

        Assert.Equal(2, ordinals.Seed(0, new[] { "a", "b" }));
        Assert.Equal(0, ordinals.Seed(0, new[] { "a", "b" }));
        Assert.Equal(1, ordinals.Seed(0, new[] { "a", "b", "c" }));
        Assert.Equal(3, ordinals.CountFor(0));
    }

    [Fact]
    public void SeedingDoesNotLeakBetweenSlots()
    {
        var ordinals = new SolutionOrdinals();

        ordinals.Seed(0, new[] { "a", "b" });

        // A different slot of the same generator level shares solution ids, and
        // must still start from the beginning.
        Assert.Equal(1, ordinals.Record(1, "a"));
        Assert.Equal(2, ordinals.CountFor(0));
    }

    [Fact]
    public void SeedingIgnoresNonsenseRatherThanThrowing()
    {
        var ordinals = new SolutionOrdinals();

        Assert.Equal(0, ordinals.Seed(-1, new[] { "a" }));
        Assert.Equal(0, ordinals.Seed(0, null!));
        Assert.Equal(0, ordinals.CountFor(0));
    }
}
