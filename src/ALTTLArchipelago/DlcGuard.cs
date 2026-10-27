using System;

namespace ALTTLArchipelago;

/// <summary>
/// Keep a run out of a DLC's own level select.
///
/// THE PROBLEM. The game routes a finished level by asking what it was, and a
/// DLC puzzle belongs to its DLC - so after one, the post-level Level Select
/// (ReplayMenu.LevelSelect) opens that DLC's own menu (Seeing Stars, say)
/// rather than the run's track, with the finished level still loaded behind
/// it. Left there, the mod tries to paint the run's cards onto a track it
/// does not own:
///
///     track: card at position 17 but the plan covers 0 (39 cards on the track)
///
/// NOT STOPPED AT THE SOURCE. What does not work, so it is not tried again:
///
///  1. Redirecting the post-level menu through Navigation.GoToTrack, even for
///     DLC levels only. That calls GoToLevelSelectForLevel, which produces a
///     level select with no Close button and then a NullReferenceException
///     inside MenuManager.TransitionMenuOut - the failure
///     Navigation.BeforeReplayLevelSelect documents.
///  2. Answering false from LevelInterface.IsDLCLevel during a run, or
///     blanking the finished level's DLC details for the length of
///     ReplayMenu.LevelSelect. That method does read IsDLCLevel (DevTools
///     xrefs), yet neither keeps the DLC menu from being built. A
///     GoToLevelSelectForLevel prefix and a Gameplay_GameState.ContextualState
///     postfix never run on the route. An xref scan before the method has
///     run this launch dies after the seventh entry; after it has run, the
///     calls are get_IsTransitioning, get_IsDLCLevel and the generic
///     SetGameState, which does not show where the DLC menu is chosen.
///
/// WHAT WORKS IS WATCHING THE STATE, as DailyGuard's TickRescue does for the
/// Daily Tidy page. Tick sees the game arrive in the DLC's level select and
/// then opens the run's track through the game's own navigation, handing
/// GoToLevelSelectForLevel a campaign level (see Open). Nothing refuses the
/// transition: there is no SetGameState patch here. A SetGameState prefix in
/// this class fails Harmony's IL compile and disables the whole class, and
/// SetGameState&lt;T&gt; cannot be patched at all (DailyGuard).
///
/// DEFERRED, NOT IMMEDIATE. Switching state while the game is still switching
/// is re-entrancy (see DailyGuard.RescueDelay). The switch is armed and
/// happens on a later frame.
///
/// Close on the track this opens goes to the title instead: see _enteredFrom.
/// </summary>
internal static class DlcGuard
{
    /// <summary>The state a DLC's own level select runs in.</summary>
    private const string DlcState = "DLCLevels_GameState";

    /// <summary>The campaign level select, which the run's track lives in.</summary>
    private const string LevelsState = "Levels_GameState";

    /// <summary>Seconds to wait before opening the track, or -1 when idle.</summary>
    private static float _openIn = -1f;

    /// <summary>The state the last frame ended in, by type name.</summary>
    private static string? _lastState;

    /// <summary>
    /// The state the game was in when it last entered the DLC state.
    ///
    /// LEVELS MEANS CLOSE WAS PRESSED ON THE RUN'S TRACK. The track's Close
    /// goes back to wherever the level select was opened from, and when this
    /// guard opened it, that is the DLC menu. Opening the track again there
    /// would make Close loop forever, one reopen per press, so that arrival
    /// goes to the title instead: the player asked to leave the level select.
    /// </summary>
    private static string? _enteredFrom;

    /// <summary>
    /// Notice the game in the DLC's level select, and open the run's track a
    /// moment later.
    /// </summary>
    internal static void Tick(float dt)
    {
        if (!Track.Active)
        {
            _openIn = -1f;
            _lastState = null;
            _enteredFrom = null;
            return;
        }

        TickTrackLeftOver(dt);

        var state = StateName();
        if (state != _lastState)
        {
            if (state == DlcState) _enteredFrom = _lastState;
            _lastState = state;
        }

        // Every route there, generic SetGameState<T> included, ends in this
        // state, so looking at where the game ended up covers all of them.
        if (_openIn < 0f && state == DlcState) Arm();

        if (_openIn < 0f) return;

        _openIn -= dt;
        if (_openIn > 0f) return;

        // Never switch mid-transition; the game overwrites work done there.
        var gm = GameManager.Instance;
        if (gm != null && gm.IsTransitioning)
        {
            _openIn = 0.05f;
            return;
        }

        _openIn = -1f;

        // Once only: if the title route fails and the game is still here next
        // time, the track opens as it always did, rather than retrying forever.
        var closed = _enteredFrom == LevelsState;
        _enteredFrom = null;
        if (closed)
        {
            Plugin.Logger.LogInfo(
                "dlc guard: the run's track was closed; going to the title");
            ToTitle(gm);
            return;
        }

        // Logged rather than silent: this line is the only evidence the guard
        // ran. An absent warning proves nothing.
        Plugin.Logger.LogInfo("dlc guard: opening the run's track");
        Open(gm);
    }

    private static void Arm()
    {
        if (_openIn > 0f) return;
        // A tenth of a second of the previous screen is a much smaller price
        // than the re-entrancy of switching state from inside the game's own
        // switch.
        _openIn = 0.1f;
    }

    private static void Open(GameManager? gm)
    {
        try
        {
            gm ??= GameManager.Instance;
            if (gm == null) return;

            // NAVIGATE, DO NOT JUST SWITCH STATE. A plain
            // SetGameState<Levels_GameState> leaves the DLC menu built, and
            // BOTH LEVEL SELECTS RENDER AT ONCE: the DLC's title and progress
            // header over the run's track, two progress strips, two sets of
            // cards. The state reads Levels_GameState, so only the screen
            // shows it; the giveaway in the log is "track: built N items"
            // twice.
            //
            // GoToLevelSelectForLevel is the game's own navigation and it does
            // the teardown, the transition and the menu setup. Navigation's
            // pause-menu route relies on exactly that, handing it a campaign
            // level to reach the campaign track; this asks for the same thing
            // from here.
            var home = Navigation.CampaignLevelForRouting();
            if (home != null && gm.levelManager != null)
            {
                gm.levelManager.GoToLevelSelectForLevel(home);
                return;
            }

            // No campaign level to route through - better a switched state
            // than none at all.
            gm.SetGameState<Levels_GameState>(null, false);
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning(
                $"dlc guard: could not open the run's track: {e.Message}");
        }
    }

    /// <summary>
    /// Leave for the title screen, the same call as DevTools' menu:title.
    ///
    /// release_e2e.to_title records that call throwing only while it tore
    /// down a HALF-BUILT menu. The DLC menu this leaves was opened by the
    /// game's own Close, the case that call has run cleanly on.
    /// </summary>
    private static void ToTitle(GameManager? gm)
    {
        try
        {
            gm ??= GameManager.Instance;
            gm?.SetGameState<Title_GameState>(null, false);
            _trackLeftCheck = TrackLeftPatience;
            _titleQuiet = 0f;
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning(
                $"dlc guard: could not go to the title: {e.Message}");
        }
    }

    /// <summary>Seconds left to look for the run's track left up over the title, or 0.</summary>
    private static float _trackLeftCheck;
    private static float _titleQuiet;
    private const float TrackLeftPatience = 6f;

    /// <summary>
    /// After ToTitle: if the run's track is still up over the title, take it
    /// down, the way Navigation.TickTitleLeftUnder takes the title down from
    /// under the track (MenuManager.DeactivateMenu, the menu system's own).
    ///
    /// The switch to the title does not take a menu down: a DLC level left
    /// unfinished by its Level Select, then the track's Close, then the
    /// forced title leaves LevelSelect active with TitleMenu - the cards, the
    /// strip and the Close X drawn over Play, Levels and Quit (the track is
    /// built again in the DLC state and again on the title).
    ///
    /// Only while the title is the menu system's active menu: a player who has
    /// pressed Levels by then has made the level select the active one, and
    /// keeps it.
    /// </summary>
    private static void TickTrackLeftOver(float dt)
    {
        if (_trackLeftCheck <= 0f) return;
        _trackLeftCheck -= dt;
        try
        {
            var gm = GameManager.Instance;
            var mm = gm?.menuManager;
            if (gm == null || mm == null || StateName() != "Title_GameState"
                || gm.IsTransitioning || mm.IsTransitioning
                || mm.ActiveMenu?.TryCast<TitleMenu>() == null)
            {
                _titleQuiet = 0f;
                return;
            }

            // A beat on a still title: the track is built again just after it.
            _titleQuiet += dt;
            if (_titleQuiet < 0.5f) return;

            var select = Navigation.FindEvenIfInactive<LevelSelect>();
            if (select == null || !select.gameObject.activeInHierarchy) return;

            Plugin.Logger.LogInfo("dlc guard: the run's track was left up over the title - taking it down");
            mm.DeactivateMenu(select);
        }
        catch (Exception e)
        {
            _trackLeftCheck = 0f;
            Plugin.Logger.LogWarning($"dlc guard: could not take the track down: {e.Message}");
        }
    }

    private static string? StateName()
    {
        try
        {
            var state = GameManager.Instance?.GameState;
            return state == null ? null : state.GetIl2CppType().Name;
        }
        catch { return null; }
    }
}
