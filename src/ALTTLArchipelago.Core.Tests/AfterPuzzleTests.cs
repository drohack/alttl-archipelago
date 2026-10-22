using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.Core.Tests;

public class AfterPuzzleTests
{
    [Fact]
    public void SolutionsLeftShowThePanel()
    {
        Assert.Equal(AfterPuzzle.Panel,
            AfterPuzzleRoute.For(solutionsLeft: true, skipping: false, gameShowsPanel: true));
    }

    [Fact]
    public void EveryFinishedSlotMovesOnTheSameWayGeneratorsToo()
    {
        // One ending for every level, generators included (AfterPuzzleRoute).
        Assert.Equal(AfterPuzzle.MoveOn,
            AfterPuzzleRoute.For(solutionsLeft: false, skipping: false, gameShowsPanel: true));
    }

    [Fact]
    public void ASkipOnAStraightOnLevelKeepsTheGamesRoute()
    {
        // A Skip on Cupcakes, which the game sends straight on: the game moves
        // the level out by itself, so a panel on top would come up over the
        // next puzzle.
        Assert.Equal(AfterPuzzle.TheGames,
            AfterPuzzleRoute.For(solutionsLeft: true, skipping: true, gameShowsPanel: false));
        Assert.Equal(AfterPuzzle.TheGames,
            AfterPuzzleRoute.For(solutionsLeft: false, skipping: true, gameShowsPanel: false));
        // A level built for the panel stops on it after a Skip, and the panel
        // route moves it on (Fruit Stickers).
        Assert.Equal(AfterPuzzle.MoveOn,
            AfterPuzzleRoute.For(solutionsLeft: false, skipping: true, gameShowsPanel: true));
        // Not a Skip: one ending for every level, whatever the game's own.
        Assert.Equal(AfterPuzzle.Panel,
            AfterPuzzleRoute.For(solutionsLeft: true, skipping: false, gameShowsPanel: false));
    }
}
