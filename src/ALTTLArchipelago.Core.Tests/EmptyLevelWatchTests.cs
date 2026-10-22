using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// "LEVEL LOADED EMPTY" is for a puzzle that came up with nothing in it; why a
/// chapter card and the credits never count: EmptyLevelWatch.
/// </summary>
public class EmptyLevelWatchTests
{
    [Fact]
    public void APuzzleWithNothingInItLoadedEmpty()
    {
        Assert.True(EmptyLevelWatch.LoadedEmpty(isChapter: false, isCredits: false,
                                                controllers: 0, objects: 0));
    }

    [Fact]
    public void AChapterCardIsNeverAnEmptyPuzzle()
    {
        Assert.False(EmptyLevelWatch.LoadedEmpty(isChapter: true, isCredits: false,
                                                 controllers: 0, objects: 0));
    }

    [Fact]
    public void TheCreditsAreNeverAnEmptyPuzzle()
    {
        Assert.False(EmptyLevelWatch.LoadedEmpty(isChapter: false, isCredits: true,
                                                 controllers: 0, objects: 0));
    }

    [Theory]
    [InlineData(1, 0)]
    [InlineData(0, 1)]
    [InlineData(5, 30)]
    public void APuzzleWithSomethingInItDidNot(int controllers, int objects)
    {
        Assert.False(EmptyLevelWatch.LoadedEmpty(false, false, controllers, objects));
    }
}
