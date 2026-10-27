using System;
using HarmonyLib;
using UnityEngine;

namespace ALTTLDevTools;

/// <summary>
/// Log every call to GameManager.Pause and every focus change the game is
/// told about. A paused game holds every gameplay event, with the clock at 0
/// and nothing else in the log to say why. It cannot name the caller: a
/// managed trace in a patch on a game method stops at the il2cpp -> managed
/// boundary, so the game's own Pause(false) at a level start goes unnamed.
/// </summary>
[HarmonyPatch]
internal static class PauseTrace
{
    [HarmonyPatch(typeof(GameManager), nameof(GameManager.Pause))]
    [HarmonyPostfix]
    private static void AfterPause(bool __0) => Report($"Pause({__0})");

    /// <summary>
    /// A lost focus does not pause a scripted run (KeepRunningWhenUnfocused):
    /// the game's own handler is what calls Pause(true).
    /// </summary>
    [HarmonyPatch(typeof(GameManager), "OnApplicationFocus")]
    [HarmonyPrefix]
    private static bool BeforeFocus(bool __0)
    {
        if (__0 || !DevToolsPlugin.KeepRunningUnfocused) return true;
        Report("OnApplicationFocus(False) skipped, KeepRunningWhenUnfocused");
        return false;
    }

    /// <summary>Patched by a string name, so a rename in the game is not a
    /// compile error; the startup `patched` line shows it bound.</summary>
    [HarmonyPatch(typeof(GameManager), "OnApplicationFocus")]
    [HarmonyPostfix]
    private static void AfterFocus(bool __0) => Report($"OnApplicationFocus({__0})");

    private static void Report(string call)
    {
        try
        {
            DevToolsPlugin.Log.LogInfo($"game: {call} -> {State()}");
        }
        catch (Exception e)
        {
            DevToolsPlugin.Log.LogWarning($"game: {call}, state unreadable: {e.Message}");
        }
    }

    /// <summary>The game's pause state, for `time`, `boot` and the trace.</summary>
    internal static string State()
    {
        var gm = GameManager.Instance;
        if (gm == null) return $"no GameManager, timeScale={Time.timeScale}";
        string Read(string name)
        {
            try { return Traverse.Create(gm).Property(name).GetValue()?.ToString() ?? "null"; }
            catch { return "?"; }
        }
        return $"Paused={Read("Paused")} timeScale={Time.timeScale}";
    }
}
