using System;
using UnityEngine;

namespace ALTTLArchipelago;

/// <summary>
/// Keep the window at the SIZE the player chose, not the index they chose.
///
/// WHY. The game stores the display choice as Prefs.resolution, an index into
/// SettingsMenu.resolutions - a list it rebuilds from the monitor the game
/// happened to open on. Sorted largest first, so index 0 is that monitor's
/// native resolution, whatever monitor that is. The window first opens at
/// Unity's own stored width and height, but the game applies the index later
/// in the boot and it OVERRIDES them: with the registry holding 1280x720,
/// "use native" off and index 0, the game still ends up at the monitor's
/// native size.
///
/// So an index that stops meaning what it meant (out of range, or from a
/// different display) silently becomes "native", and in windowed mode a
/// window the size of the monitor looks exactly like fullscreen.
///
/// THE FIX IS TO REMEMBER THE SIZE. A width and a height mean the same thing
/// on every display; an index does not.
///
/// WHAT IT WILL NOT DO is pick a size. It only ever re-applies the last size
/// the player was actually running at, and if that size is not offered by
/// the current display it does nothing at all and leaves the game to it.
///
/// AND IT ONLY LEARNS AFTER THE SETTLE. The game applies its own saved
/// resolution a few seconds into the boot, which is indistinguishable from a
/// player changing it - so anything observed before the settle is ignored,
/// or the native size would replace the remembered one.
/// </summary>
internal static class DisplayGuard
{
    /// <summary>The size to hold, as width and height. Zero means "not known yet".</summary>
    private static int _rememberedWidth;
    private static int _rememberedHeight;

    /// <summary>Set from the mod config at startup, and written back when it changes.</summary>
    internal static Action<string>? OnRemember { get; set; }

    private static bool _fixed;
    private static float _since;
    private static float _sinceBoot;

    /// <summary>
    /// Whether the settle-time correction has run yet. Track() records nothing
    /// before it, because the game's own late apply of its saved resolution
    /// would read as a player choice (see the class summary). A player cannot
    /// realistically reach the settings and pick a size in the first few
    /// seconds, so nothing is lost by waiting.
    /// </summary>
    private static bool _settled;

    /// <summary>
    /// How long to let the game finish opening before touching anything.
    ///
    /// The startup apply happens somewhere in the game's own boot, and
    /// correcting the size before that would just be overwritten by it. This
    /// is a settle, not a race: after it, whatever is on screen is what the
    /// game meant to do, and only then is it worth disagreeing.
    /// </summary>
    private const float SettleSeconds = 6f;

    /// <summary>
    /// Take the remembered size from the config, once, at startup.
    /// An unparseable or empty value means nothing is remembered yet, which
    /// is the correct state for a first run.
    /// </summary>
    internal static void Remember(string setting)
    {
        _rememberedWidth = 0;
        _rememberedHeight = 0;
        if (string.IsNullOrWhiteSpace(setting)) return;

        var parts = setting.Split('x');
        if (parts.Length != 2) return;
        if (!int.TryParse(parts[0].Trim(), out var w)) return;
        if (!int.TryParse(parts[1].Trim(), out var h)) return;
        if (w <= 0 || h <= 0) return;

        _rememberedWidth = w;
        _rememberedHeight = h;
    }

    internal static void Tick(float dt)
    {
        _sinceBoot += dt;
        if (_sinceBoot < SettleSeconds) return;

        // Once a second is plenty. Nothing here is urgent, and the only
        // thing being watched is a player using a menu.
        _since += dt;
        if (_since < 1f) return;
        _since = 0f;

        try
        {
            if (!_fixed)
            {
                _fixed = true;
                _settled = true;
                Restore();
                return;
            }

            // Only after the settle. Anything before it is the game applying
            // its own stored choice, not the player making one.
            if (_settled) Track();
        }
        catch (Exception e)
        {
            // A wrong window size is a nuisance, not worth a throw into the
            // ticker. A failed Restore is not retried; Track still runs each
            // second after this, and logs again if it throws again.
            _fixed = true;
            Plugin.Logger.LogWarning($"display: giving up on the size guard: {e.Message}");
        }
    }

    /// <summary>
    /// Put the window back to the remembered size, if the game did not.
    /// </summary>
    private static void Restore()
    {
        if (_rememberedWidth == 0) return;                  // nothing to hold
        if (Screen.width == _rememberedWidth
            && Screen.height == _rememberedHeight)
        {
            return;                                         // already right
        }

        var menu = GameDisplay.FindSettingsMenu();
        if (menu == null) return;

        var index = GameDisplay.IndexOf(menu, _rememberedWidth, _rememberedHeight);

        // THE GAME MAY BE ABOUT TO DO THIS ITSELF. It applies its own saved
        // choice somewhere in the boot, and not reliably before this settle -
        // so a window still at native here is not necessarily a window that
        // will stay there. If the save already names the size we want, the
        // game gets there on its own and there is nothing to fix.
        //
        // Worth the check because the correction is not free: a resolution
        // change costs the game the foreground (see GameDisplay.KeepFocus),
        // and when the save already names the right size it would only be
        // the guard racing the game.
        if (index >= 0 && SavedIndex() == index)
        {
            Plugin.Logger.LogInfo(
                $"display: the save already asks for {_rememberedWidth}x"
                + $"{_rememberedHeight}, so the game is left to apply it");
            return;
        }
        if (index < 0)
        {
            // NOT AN ERROR. A display that cannot do the remembered size is a
            // display that cannot do it; forcing the nearest thing would be
            // picking for them.
            Plugin.Logger.LogInfo(
                $"display: {_rememberedWidth}x{_rememberedHeight} is not offered "
                + "by this display, so the game's own choice stands");
            return;
        }

        GameDisplay.Apply(menu, index, _rememberedWidth, _rememberedHeight);
        Plugin.Logger.LogInfo(
            $"display: put the window back to {_rememberedWidth}x"
            + $"{_rememberedHeight} (index {index} on this display), which the "
            + $"game had opened at {Screen.width}x{Screen.height}");
    }

    /// <summary>
    /// What the save currently asks for, or -1 if it cannot be read.
    /// </summary>
    private static int SavedIndex()
    {
        try
        {
            var data = SaveSystem.data;
            if (data == null || data.playerPrefs == null) return -1;
            return data.playerPrefs.resolution;
        }
        catch
        {
            return -1;
        }
    }

    /// <summary>
    /// Notice the player changing the size, so the next boot holds the new one.
    /// </summary>
    private static void Track()
    {
        var w = Screen.width;
        var h = Screen.height;
        if (w <= 0 || h <= 0) return;
        if (w == _rememberedWidth && h == _rememberedHeight) return;

        _rememberedWidth = w;
        _rememberedHeight = h;
        OnRemember?.Invoke($"{w}x{h}");
        Plugin.Logger.LogInfo($"display: remembering {w}x{h} for next time");
    }
}
