namespace ALTTLArchipelago.Core;

/// <summary>
/// What the "LEVEL LOADED EMPTY" watch treats as a puzzle that came up with
/// nothing in it. A chapter card and the credits never have objects or
/// controllers, so they never count: a chapter card can come up after a
/// Skip's fallback goes back to the track (01__Chapter_HomeSweetHome), and the
/// watch also shows the player a "failed to load" toast.
/// </summary>
public static class EmptyLevelWatch
{
    public static bool LoadedEmpty(bool isChapter, bool isCredits, int controllers, int objects)
        => !isChapter && !isCredits && controllers == 0 && objects == 0;
}
