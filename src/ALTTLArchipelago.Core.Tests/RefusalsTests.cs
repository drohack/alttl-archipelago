using ALTTLArchipelago.Core;
using Archipelago.MultiClient.Net.Enums;

namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// Which login refusals are worth retrying. Getting this wrong either strands
/// the player offline or keeps retrying a typo that can never succeed.
/// </summary>
public class RefusalsTests
{
    [Theory]
    [InlineData(ConnectionRefusedError.InvalidSlot)]
    [InlineData(ConnectionRefusedError.InvalidGame)]
    [InlineData(ConnectionRefusedError.InvalidPassword)]
    [InlineData(ConnectionRefusedError.IncompatibleVersion)]
    [InlineData(ConnectionRefusedError.InvalidItemsHandling)]
    public void SomethingOnlyThePlayerCanFixIsNotRetried(ConnectionRefusedError code)
    {
        Assert.True(Refusals.IsTerminal(new[] { code }));
    }

    [Fact]
    public void SlotAlreadyTakenIsRetried()
    {
        // The usual cause is an earlier socket of ours that has not timed out.
        // Waiting is exactly what helps.
        Assert.False(Refusals.IsTerminal(
            new[] { ConnectionRefusedError.SlotAlreadyTaken }));
    }

    [Fact]
    public void ARefusalTheLibraryDoesNotRecogniseIsRetried()
    {
        // UnknownError: a code this library has no name for (Refusals.IsTerminal).
        Assert.False(Refusals.IsTerminal(
            new[] { ConnectionRefusedError.UnknownError }));
    }

    [Fact]
    public void OneTerminalCodeAmongTransientOnesIsStillTerminal()
    {
        Assert.True(Refusals.IsTerminal(new[]
        {
            ConnectionRefusedError.SlotAlreadyTaken,
            ConnectionRefusedError.InvalidPassword,
        }));
    }

    [Fact]
    public void NoCodesAtAllIsRetried()
    {
        // A refusal with no codes carries no claim about why. It can arrive as
        // null in practice.
        Assert.False(Refusals.IsTerminal(null));
        Assert.False(Refusals.IsTerminal(Array.Empty<ConnectionRefusedError>()));
    }
}
