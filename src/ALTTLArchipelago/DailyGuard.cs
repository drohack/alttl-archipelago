using System;
using HarmonyLib;

namespace ALTTLArchipelago;

/// <summary>
/// Keep the run out of the game's Daily Tidy machinery.
///
/// The game's daily pool is large: every holiday set (MerryMess,
/// TrickOrTidy, GoodTidings, SomethingEggstra) plus SpiderWeb, Buttons,
/// Shells, Telescope, Clock, Calendar and more. They are recorded per level in
/// levels.json from each level's own LevelInterface (IsDailyTidy,
/// IsHolidayDaily), not from DailyTidyManager, which gives only today's
/// rotation, and pinned by DailyPoolTests. So this is the common case, not an
/// edge.
///
/// Vanilla treats finishing one as finishing today's daily, and that is two
/// separate problems:
///
/// 1. **It routes you out of the run**, onto the Daily page. For an
///    IsDailyTidy level (none is an archive level) the retry menu is never
///    shown at all, so there is no button to press: the completion tween ends
///    straight in DailyTidy state. The holiday sets are archive levels with
///    the retry panel authored, so they do not take this route. Navigation
///    lets the game run the post-level buttons and replaces only
///    GetNextLevelIndex's answer, so none of that can catch this route.
///    DailyDecision answers the game's decision where it is made.
///
/// 2. **It writes to the player's REAL daily save.** The completion count, the
///    streak and the badge round all advance, and the badge prompt fires. The
///    run's own save redirect does not cover this: SaveRedirect scopes the
///    LEVEL data to save_ap_&lt;slot&gt;_&lt;seed&gt;, while the daily counters live in the
///    profile. Left alone, a run would advance daily progress the player never
///    played, the same class of bug the redirect exists to prevent.
///
/// LevelInterface.ReactToDailyCompleting is not the switch: no native code
/// calls its getter, and the completion chain builds DailyTidy_GameStateData
/// without calling it, so patching the getter changes nothing. Nothing here
/// patches it.
///
/// Patching named buttons only covers the buttons somebody thought to name:
/// the arrow on a daily-pool level's completion screen belongs to the daily
/// flow, not to RetryMenu.NextLevel or ReplayMenu.NextLevel. So the guard is
/// on the DESTINATION, in layers.
///
/// The first is prevention: while a run owns the game, no level answers yes to
/// IsDailyTidy or IsHolidayDaily, for the callers that ask them (the next
/// level's kind, GameManager.LevelComplete); HintMenu.SetHints alone sees the
/// true IsDailyTidy (_hintsFromTheLevel). It does NOT reach the
/// completion itself: LevelManager.OnLevelCompleteTweenOutComplete runs
/// IsDailyTidy's body inline (DailyDecision).
///
/// The second is TickRescue, a watchdog on the game STATE.
/// GameManager.SetGameState has a non-generic overload this class does
/// prefix, but SetGameState&lt;T&gt; is a separate native function that the
/// prefix never sees, and it cannot be patched - see the DO NOT PATCH note
/// above InstallDailyGuards. Watching
/// where the game ENDED UP needs no list of routes and cannot be defeated by
/// a new one. The run then starts its own next puzzle.
///
/// The daily bookkeeping guards below (DailyTidyManager and DailyTidyMenu) are
/// belt and braces for the save half, and
/// are resolved BY NAME rather than declared as attribute patches. The interop
/// assembly carries no method bodies, so the routing above is read off the
/// signature surface; if one of these names is wrong, name resolution logs it
/// and the feature degrades, instead of a missing-method exception taking every
/// patch in this class down with it.
/// </summary>
[HarmonyPatch]
internal static class DailyGuard
{
    /// <summary>
    /// While the run owns the game, no level is a daily (see the class notes
    /// for which levels and why).
    ///
    /// This and AfterIsHolidayDaily answer the callers that ask (the next
    /// level's kind, GameManager.LevelComplete), except that HintMenu.SetHints
    /// gets the true IsDailyTidy (_hintsFromTheLevel); the completion's own
    /// check is inline and answered by DailyDecision. Both are read-only:
    /// nothing is written, and vanilla is untouched the moment the run ends.
    /// </summary>
    [HarmonyPatch(typeof(LevelInterface), nameof(LevelInterface.IsDailyTidy),
                  MethodType.Getter)]
    [HarmonyPostfix]
    private static void AfterIsDailyTidy(ref bool __result)
    {
        if (__result && Track.Active && !_hintsFromTheLevel) __result = false;
    }

    /// <summary>
    /// The one question the run lets the level answer truly: which hint pages.
    ///
    /// HintMenu.SetHints reads IsDailyTidy and then HintImages (DevTools
    /// xrefs) - a daily draws its randomizer's generic hints, a hand-made
    /// level its own solution. With IsDailyTidy forced false here too, every
    /// SEEDED generator slot would get the hand-made page: a randomized
    /// Calendar would show the hand-made Calendar's solution. Only for this
    /// call; the completion routing never sees the true value.
    ///
    /// No slot check, because there cannot be one: SetHints runs as the card
    /// is clicked, before the run knows which slot is starting (measured: slot
    /// -1 at that moment). None is needed either: every level whose real
    /// IsDailyTidy is true is a generator (levels.json), and a run launches
    /// every generator with its baked seed.
    /// </summary>
    private static bool _hintsFromTheLevel;

    [HarmonyPatch(typeof(HintMenu), nameof(HintMenu.SetHints))]
    [HarmonyPrefix]
    private static void BeforeSetHints() => _hintsFromTheLevel = Track.Active;

    [HarmonyPatch(typeof(HintMenu), nameof(HintMenu.SetHints))]
    [HarmonyPostfix]
    private static void AfterSetHints() => _hintsFromTheLevel = false;

    [HarmonyPatch(typeof(LevelInterface), nameof(LevelInterface.IsHolidayDaily),
                  MethodType.Getter)]
    [HarmonyPostfix]
    private static void AfterIsHolidayDaily(ref bool __result)
    {
        if (__result && Track.Active) __result = false;
    }

    /// <summary>
    /// Refuse a call outright. Used as a prefix on the daily bookkeeping.
    /// </summary>
    private static bool SkipWhileRunning() => !Track.Active;

    /// <summary>The state the run must never enter.</summary>
    private const string DailyState = "DailyTidy_GameState";

    /// <summary>
    /// Seconds to wait before taking the run somewhere else.
    ///
    /// Not zero. The trigger fires inside the game's own transition, and
    /// starting a level from in there is re-entrancy: work done during a
    /// transition is overwritten (see Track.TickScroll). A tenth of a second of
    /// the previous screen is a much smaller price than the page being avoided.
    /// </summary>
    private const float RescueDelay = 0.1f;

    /// <summary>How long to keep waiting for the game to stop transitioning.</summary>
    private const float RescuePatience = 3f;

    /// <summary>
    /// How many times to try before giving up and saying so.
    ///
    /// A watchdog that cannot verify its own success is a loop waiting to
    /// happen: a rescue that leaves the state on DailyTidy (see Rescue for the
    /// route that does) is seen again on the next frame and launched again.
    /// Failing loudly once beats trying forever.
    /// </summary>
    private const int RescueAttempts = 3;

    private static float _rescueIn = -1f;

    private static float _rescueWaited;
    private static int _attempts;
    private static bool _gaveUp;

    /// <summary>
    /// Refuse to enter the Daily Tidy state while a run owns the game.
    ///
    /// Matched on the type NAME rather than on Il2CppType.Of&lt;T&gt;(). The
    /// argument is an Il2CppSystem.Type whose managed wrapper is a different
    /// object on each crossing, so reference equality is not reliable, and the
    /// name is what the game's own state history is keyed on anyway.
    ///
    /// This catches the non-generic entry ONLY. SetGameState&lt;T&gt; is a
    /// separate native function and this prefix never sees it: driving the
    /// generic changes the state with this silent. It cannot be patched; see
    /// the DO NOT PATCH note above InstallDailyGuards. TickRescue is what
    /// covers that route.
    /// </summary>
    [HarmonyPatch(typeof(GameManager), nameof(GameManager.SetGameState),
                  new[] { typeof(Il2CppSystem.Type), typeof(GameStateData), typeof(bool) })]
    [HarmonyPrefix]
    private static bool BeforeSetGameState(Il2CppSystem.Type t)
    {
        try
        {
            if (!Track.Active) return true;                   // vanilla behaviour
            if (t == null || t.Name != DailyState) return true;
            RefuseDailyState();
            return false;
        }
        catch (Exception e)
        {
            // A guard that throws must not take the game's navigation with it.
            Plugin.Logger.LogWarning($"daily guard: could not check the state: {e.Message}");
            return true;
        }
    }

    /// <summary>
    /// Refuse, and arrange for the run to go somewhere useful instead. The
    /// caller has already checked that a run owns the game.
    /// </summary>
    private static void RefuseDailyState()
    {
        Plugin.Logger.LogInfo(
            "daily guard: refused a transition to the Daily Tidy page; "
            + "the run will open its own next puzzle");
        ArmRescue();
    }

    private static void ArmRescue()
    {
        if (_rescueIn > 0f || _gaveUp) return;                // already armed
        _rescueIn = RescueDelay;
        _rescueWaited = 0f;
    }

    /// <summary>
    /// Put the player back in the run, and catch the Daily page if it ever
    /// gets there anyway.
    ///
    /// The second half is what makes "never" true. Refusing SetGameState closes
    /// the routes through it, but a route that reaches the state some other way
    /// would slip past - so the tick also asks the plain question, "are we on
    /// the Daily page during a run", and leaves if the answer is yes. Being
    /// there is the trigger, which needs no list of routes.
    /// </summary>
    internal static void TickRescue(float dt)
    {
        if (!Track.Active)
        {
            _rescueIn = -1f;
            _attempts = 0;
            _gaveUp = false;
            return;
        }

        var here = InDailyState();

        // Out of it, by our doing or the player's: the counter is spent.
        if (!here && _rescueIn < 0f)
        {
            _attempts = 0;
            _gaveUp = false;
            return;
        }

        // The backstop. Cheap: a string compare on the active state.
        if (here && _rescueIn < 0f) ArmRescue();

        if (_rescueIn < 0f) return;

        _rescueIn -= dt;
        if (_rescueIn > 0f) return;

        // Never start a level mid-transition. Give the game a few seconds to
        // settle, then go anyway rather than leaving the player stranded.
        _rescueWaited += dt;
        var gm = GameManager.Instance;
        if (gm != null && gm.IsTransitioning && _rescueWaited < RescuePatience)
        {
            _rescueIn = 0.05f;
            return;
        }

        _rescueIn = -1f;

        if (++_attempts > RescueAttempts)
        {
            // Loudly, once. A silent give-up here is how the player ends up
            // stuck on the page this whole class exists to avoid.
            _gaveUp = true;
            Plugin.Logger.LogError(
                $"daily guard: still on the Daily Tidy page after {RescueAttempts} "
                + "attempts to leave - giving up rather than looping. Use the "
                + "pause menu to get back to the run.");
            return;
        }

        Rescue(gm);
    }

    private static bool InDailyState()
    {
        try
        {
            var state = GameManager.Instance?.GameState;
            return state != null && state.GetIl2CppType().Name == DailyState;
        }
        catch
        {
            return false;
        }
    }

    /// <summary>
    /// Open the run's next puzzle, or its track if there is no next puzzle.
    ///
    /// A BACKSTOP THAT SHOULD NEVER RUN, since DailyDecision answers the game's
    /// own decision. It logs a warning when it does, and the gate fails a run
    /// that reached the Daily page at all.
    ///
    /// THROUGH THE GAME'S OWN STATE TRANSITION, never by calling StartLevel.
    /// StartLevel loads a level under the screen that is already up, which
    /// leaves the menu in place and the state unchanged, so the watchdog sees
    /// the Daily page again and launches again, a level on top of a level,
    /// for as long as the game is open (RescueAttempts). Queueing the slot and
    /// letting Gameplay_GameState ask for its level index is the same route
    /// Play uses, and it is the transition that actually moves the player.
    ///
    /// The track is the fallback rather than the title screen: a run with
    /// nothing playable is waiting on an item, and the track is where that is
    /// legible. Landing on the title would look like the run had ended.
    /// </summary>
    private static void Rescue(GameManager? gm)
    {
        try
        {
            gm ??= GameManager.Instance;
            if (gm == null) return;

            var slot = Track.NextPlayableSlot();
            if (slot >= 0)
            {
                Plugin.Logger.LogWarning(
                    $"daily guard: the game reached the Daily page anyway - opening slot {slot}");
                TitleScreen.QueueSlotForGameplay(slot);
                gm.SetGameState<Gameplay_GameState>(null, false);
                return;
            }

            // BY WAY OF THE TITLE, NOT STRAIGHT TO THE TRACK. From the Daily
            // Tidy state, a track opened directly - forced Levels_GameState,
            // and GoToLevelSelectForLevel alike - draws with no Close button,
            // and its cards select but never launch. The title and then the
            // track, the order a player takes, launches the same card at
            // once.
            Navigation.ShowTrackByWayOfTitle("the daily page");
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"daily guard: could not leave the daily page: {e.Message}");
        }
    }

    // DO NOT PATCH SetGameState<T>. It cannot be made to discriminate, and
    // trying deadlocks the game.
    //
    // SetGameState<DailyTidy_GameState> is a different native function from
    // SetGameState(Type, ...): with only the non-generic patched, driving the
    // generic puts the game on the Daily page without the prefix running. But
    // patching the closed generic through MakeGenericMethod is the trap.
    // IL2CPP shares ONE native implementation between every reference-type
    // instantiation of a generic method, so patching
    // SetGameState<DailyTidy_GameState> patches SetGameState<T> for every T.
    // The prefix cannot recover T from shared code, so it refuses every state
    // transition in the game - including the rescue's own
    // SetGameState<Gameplay_GameState> - and the game freezes on the Daily
    // page with the guard fighting itself.
    //
    // So the generic route is covered by TickRescue instead. A watchdog on the
    // STATE needs no list of routes and cannot be defeated by a new one.

    /// <summary>
    /// Patch the daily bookkeeping by name, reporting what was and was not
    /// found. Called after PatchAll so a miss costs only these guards.
    /// </summary>
    internal static void InstallDailyGuards(Harmony harmony)
    {
        var skip = new HarmonyMethod(
            typeof(DailyGuard).GetMethod(nameof(SkipWhileRunning),
                System.Reflection.BindingFlags.NonPublic
                | System.Reflection.BindingFlags.Static));

        foreach (var (typeName, methodName) in new (string, string)[]
                 {
                     ("DailyTidyManager", "OnDailyTidyComplete"),
                     ("DailyTidyManager", "AdvanceDailyTidyCompletionCount"),
                     ("DailyTidyMenu",    "SetupForReturnFromCompletedLevel"),
                 })
        {
            try
            {
                // Looked up in the game's own assembly, not AccessTools.TypeByName:
                // that scans every loaded assembly, and BepInEx be.755's generated
                // UnityEngine.CoreModule holds three types that will not load, so
                // the scan logs a HarmonyX warning on every start.
                var type = typeof(GameManager).Assembly.GetType(typeName);
                var method = type == null ? null : AccessTools.Method(type, methodName);
                if (method == null)
                {
                    Plugin.Logger.LogWarning(
                        $"daily guard: {typeName}.{methodName} not found, "
                        + "the run may still touch daily progress");
                    continue;
                }

                harmony.Patch(method, prefix: skip);
                Plugin.Logger.LogInfo($"daily guard: {typeName}.{methodName} gated on the run");
            }
            catch (Exception e)
            {
                Plugin.Logger.LogWarning(
                    $"daily guard: could not gate {typeName}.{methodName}: {e.Message}");
            }
        }
    }
}
