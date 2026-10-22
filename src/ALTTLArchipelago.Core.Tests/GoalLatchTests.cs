using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// Reporting the run as won. Failing to report strands a multiworld waiting on
/// this player; reporting early claims a seed that is not finished.
///
/// Winning opens the credits, and PLAYING them reports it, so every test
/// spells out which of the two triggers it is exercising.
/// </summary>
public class GoalLatchTests
{
    /// <summary>A latch that has been won and had its credits played.</summary>
    private static GoalLatch Finished()
    {
        var latch = new GoalLatch(false);
        latch.CreditsPlayed();
        return latch;
    }

    [Fact]
    public void NotWonUntilBothHalvesHold()
    {
        var latch = Finished();

        Assert.False(latch.ShouldReport(remaining: 3, hasCreditsItem: true));
        Assert.False(latch.ShouldReport(remaining: 0, hasCreditsItem: false));
        Assert.True(latch.ShouldReport(remaining: 0, hasCreditsItem: true));
    }

    [Fact]
    public void WinningIsNotEnough_TheCreditsHaveToBePlayed()
    {
        // Winning opens the card and says so; it does not finish the run by
        // itself.
        var latch = new GoalLatch(false);

        Assert.True(latch.ShouldAnnounce(0, true));
        Assert.False(latch.ShouldReport(0, true));

        latch.CreditsPlayed();
        Assert.True(latch.ShouldReport(0, true));
    }

    [Fact]
    public void NothingButPlayingTheCreditsEverReports()
    {
        // No timeout (GoalLatch): a won run asked a thousand times still does
        // not report, because the only thing that can finish it is the player.
        var latch = new GoalLatch(false);

        for (int i = 0; i < 1000; i++)
        {
            Assert.False(latch.ShouldReport(0, true));
        }

        latch.CreditsPlayed();
        Assert.True(latch.ShouldReport(0, true));
    }

    [Fact]
    public void TheGoalIsSentOnlyOnce()
    {
        var latch = Finished();

        Assert.True(latch.ShouldReport(0, true));
        latch.Sent();

        Assert.False(latch.ShouldReport(0, true));
    }

    [Fact]
    public void AGoalReachedOfflineKeepsAskingUntilASendLands()
    {
        // The condition holds but the send fails, repeatedly, because there is
        // no server. Sent() is never called, so the poll must keep offering it
        // - otherwise winning while disconnected loses the run's completion.
        var latch = Finished();

        Assert.True(latch.ShouldReport(0, true));
        Assert.True(latch.ShouldReport(0, true));
        Assert.True(latch.ShouldReport(0, true));

        latch.Sent();
        Assert.False(latch.ShouldReport(0, true));
    }

    [Fact]
    public void ThePlayerIsToldOnce()
    {
        var latch = new GoalLatch(false);

        Assert.True(latch.ShouldAnnounce(0, true));
        Assert.False(latch.ShouldAnnounce(0, true));
    }

    [Fact]
    public void TheAnnouncementDoesNotWaitForTheCredits()
    {
        // Told at once, reported later. The player learns they have won the
        // moment they have, and then goes and watches the ending.
        var latch = new GoalLatch(false);

        Assert.True(latch.ShouldAnnounce(0, true));
        Assert.False(latch.Played);
    }

    [Fact]
    public void PlayingTheCreditsTwiceChangesNothing()
    {
        var latch = new GoalLatch(false);
        latch.CreditsPlayed();
        latch.CreditsPlayed();

        Assert.True(latch.ShouldReport(0, true));
        latch.Sent();
        Assert.False(latch.ShouldReport(0, true));
    }

    [Fact]
    public void ARunThatPlayedTheCreditsInAnEarlierSessionStillOwesTheGoal()
    {
        // Credits.Reset() builds a new latch on every reconnect and every
        // offline start, so the played flag comes back through this
        // constructor from RunState (RunStateData.CreditsPlayed).
        var restored = new GoalLatch(creditsAlreadyPlayed: true);

        Assert.True(restored.Played);
        Assert.True(restored.ShouldReport(remaining: 0, hasCreditsItem: true));
    }

    [Fact]
    public void ARunWhoseCreditsWerePlayedIsNotToldToPlayThem()
    {
        // A session start on a finished run, offline or online: the goal is
        // still owed; the "play them to finish the run" toast is not.
        var restored = new GoalLatch(creditsAlreadyPlayed: true);

        Assert.False(restored.ShouldAnnounce(remaining: 0, hasCreditsItem: true));
        Assert.True(restored.ShouldReport(remaining: 0, hasCreditsItem: true));
    }

    [Fact]
    public void AFreshLatchDoesNotAssumeTheCreditsWerePlayed()
    {
        var fresh = new GoalLatch(false);

        Assert.False(fresh.Played);
        Assert.False(fresh.ShouldReport(remaining: 0, hasCreditsItem: true));
    }

    [Fact]
    public void ARestoredLatchStillWaitsForTheRestOfTheGoal()
    {
        // Carrying the flag back must not shortcut the other condition: the
        // credits being played says nothing about the count or the item.
        var restored = new GoalLatch(creditsAlreadyPlayed: true);

        Assert.False(restored.ShouldReport(remaining: 3, hasCreditsItem: true));
        Assert.False(restored.ShouldReport(remaining: 0, hasCreditsItem: false));
        Assert.True(restored.ShouldReport(remaining: 0, hasCreditsItem: true));
    }

    [Fact]
    public void AReconnectReSendsTheGoalBecauseNothingAcknowledgesIt()
    {
        // Deliberate: no acknowledgement exists (GoalLatch), so a new session
        // starts owing the goal again and sends until one lands. That
        // re-attempt is only reachable because the played flag survives,
        // which is the test above.
        var first = new GoalLatch(creditsAlreadyPlayed: true);
        Assert.True(first.ShouldReport(0, true));
        first.Sent();
        Assert.False(first.ShouldReport(0, true));

        var nextSession = new GoalLatch(creditsAlreadyPlayed: true);

        Assert.True(nextSession.ShouldReport(0, true));
    }

    [Fact]
    public void MoreBeatenThanNeededStillCounts()
    {
        // Remaining is a subtraction and can go negative if the goal shrinks or
        // extra Beaten tokens arrive. That is still won.
        var latch = Finished();

        Assert.True(latch.ShouldReport(remaining: -2, hasCreditsItem: true));
    }
}
