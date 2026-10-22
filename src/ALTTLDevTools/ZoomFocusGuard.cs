using System;
using HarmonyLib;
using UnityEngine;

namespace ALTTLDevTools;

/// <summary>
/// Stop the scroll wheel zooming the game while the window is not focused.
///
/// THE OTHER HALF OF ApplyFocusRule. That sets Rewired's
/// ignoreInputWhenAppNotInFocus, which covers everything routed through
/// Rewired. The game's own ZoomManager is not: it processes zoom itself, so
/// without this the wheel still zooms with the window in the background.
///
/// WHY THE GAME IS EVEN LISTENING. Application.runInBackground is TRUE in the
/// stock game - measured at launch, before DevTools loads. So the game keeps
/// ticking and keeps polling while unfocused all on its own.
///
/// WHY IT MATTERS BEYOND ANNOYANCE. A wheel scrolled in another window during
/// a scripted run zooms the game, and every screenshot the run takes is then
/// a close-up instead of the level.
///
/// DECLINING THE CALL rather than clearing m_allowZooming: that field is the
/// game's own state, driven by SetZoomEnabled / PauseZooming / ResumeZooming
/// around cutscenes and level completion, and writing it from outside would
/// fight whatever the game was in the middle of. Skipping one frame's
/// processing leaves all of that alone.
/// </summary>
[HarmonyPatch]
internal static class ZoomFocusGuard
{
    /// <summary>
    /// Refuse to process zoom while the window is in the background.
    ///
    /// Patched by a string name, so a rename in the game is not a compile
    /// error. It is registered in Plugin's patch list, and the "patched
    /// ZoomManager.ProcessZoom" line it prints at startup is the evidence it
    /// bound. If that line stops appearing, this has quietly stopped working.
    /// </summary>
    [HarmonyPatch(typeof(ZoomManager), "ProcessZoom")]
    [HarmonyPrefix]
    private static bool BeforeProcessZoom()
    {
        try
        {
            if (!DevToolsPlugin.IgnoreInputUnfocused) return true;
            return Application.isFocused;      // false = skip the original
        }
        catch (Exception e)
        {
            // A guard that throws must not take the camera with it.
            DevToolsPlugin.Log.LogWarning($"zoom guard: {e.Message}");
            return true;
        }
    }
}
