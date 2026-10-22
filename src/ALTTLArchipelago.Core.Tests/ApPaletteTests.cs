using ALTTLArchipelago.Core;

namespace ALTTLArchipelago.Core.Tests;

/// <summary>
/// Colouring messages, and not letting other people's text become markup.
/// </summary>
public class ApPaletteTests
{
    [Fact]
    public void OrdinaryTextIsWrappedInAColourTag()
    {
        Assert.Equal(
            "<color=#FFFFFF>Spoons</color>",
            ApPalette.Paint("Spoons", "FFFFFF"));
    }

    [Fact]
    public void APlayerCannotOpenATagInsideYourToast()
    {
        // An alias of "<size=400%>" must not resize someone else's
        // notifications (ApPalette.Paint).
        var painted = ApPalette.Paint("<size=400%>", "FFFFFF");

        // The tag text survives - it is the player's name and they should see
        // it - but it sits inside noparse, so TMP renders it instead of obeying
        // it. "Does not contain <size" would be the wrong assertion: it would
        // also pass if the name had been silently mangled.
        Assert.Equal("<color=#FFFFFF><noparse><size=400%></noparse></color>", painted);
        Assert.StartsWith("<color=#FFFFFF><noparse>", painted);
    }

    [Fact]
    public void APlayerCannotCloseOurColourTagEarly()
    {
        // The other half: escaping out of the wrapper to recolour the rest of
        // the line, or leave a tag open that bleeds into later toasts.
        var painted = ApPalette.Paint("</color><color=#FF0000>bad", "FFFFFF");

        // The whole name sits inside noparse, so TMP renders its closing and
        // opening tags as text instead of obeying them.
        Assert.Equal(
            "<color=#FFFFFF><noparse></color><color=#FF0000>bad</noparse></color>",
            painted);
    }

    [Fact]
    public void ANameKeepsItsCharactersRatherThanLosingThem()
    {
        // Escaped, not stripped. "<3" is a plausible thing to have in a name
        // and must still READ as "<3" on screen, which is why noparse is used
        // rather than a numeric reference TMP does not decode.
        Assert.Equal("<noparse><3</noparse>", ApPalette.Escape("<3"));
    }

    [Fact]
    public void ContentCannotEscapeTheNoparseWrapper()
    {
        // The one way noparse can be broken: content carrying its own closing
        // tag. Removed before wrapping, so what is left cannot get out.
        Assert.Equal(
            "<noparse><b>bold</noparse>",
            ApPalette.Escape("<b>bold</noparse>"));
    }

    [Fact]
    public void TextWithNoTagIsUntouched()
    {
        // No wrapper at all in the common case.
        Assert.Equal("Spoons", ApPalette.Escape("Spoons"));
    }

    [Fact]
    public void AClosingBracketAloneIsLeftAlone()
    {
        // Only an opening bracket can start a tag, so text whose only bracket
        // is a closing one needs no noparse wrapper (ApPalette.Escape).
        Assert.Equal("a > b", ApPalette.Escape("a > b"));
    }

    [Fact]
    public void EmptyAndNullAreSafe()
    {
        Assert.Equal("", ApPalette.Escape(""));
        Assert.Equal("", ApPalette.Escape(null!));
    }
}
