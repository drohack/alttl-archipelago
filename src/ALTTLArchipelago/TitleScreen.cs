using System;
using HarmonyLib;
using UnityEngine;
using UnityEngine.UI;
using ALTTLModKit;

namespace ALTTLArchipelago;

/// <summary>
/// The title screen, while a run is on.
///
/// Two changes, both because a run is not the campaign:
///
/// - Play opens the puzzle a player is most likely to want next, which for a
///   randomized track is not "the next one along".
/// - Archive, Daily Tidy, Shuffle and the DLC block are hidden (HiddenButtons,
///   HiddenSections). Their puzzles are part of the run now,
///   reached through the track; entering them any other way earns no checks and
///   the screens look like a broken level select.
/// </summary>
internal static class TitleScreen
{
    /// <summary>
    /// Main-menu entries hidden while ShouldHide holds, by GameObject name prefix.
    ///
    /// Each one leads somewhere that earns no checks and looks like part of the
    /// run when it is not:
    ///
    /// - Archive and Daily Tidy: their puzzles ARE in the run, reached through
    ///   the track. The Archive is itself a level select, which is why landing
    ///   on it read as a broken track rather than a different screen.
    /// - Shuffle: random levels from the campaign, the Archive and owned DLC.
    ///   Shown only once the save has finished the main campaign (New Game
    ///   Plus), so many players never see it - which is exactly why it would
    ///   be missed.
    /// </summary>
    private static readonly string[] HiddenButtons = { "Archive", "Daily", "Shuffle" };

    /// <summary>
    /// Whole sections hidden while ShouldHide holds, by GameObject name.
    ///
    /// The DLC block is hidden entire - heading, both entries and its arrows -
    /// rather than button by button, which would leave a heading over nothing.
    ///
    /// HIDDEN THOUGH DLC LEVELS CAN BE IN A RUN, and for the same
    /// reason the Archive and Daily buttons are: these open the DLC's OWN
    /// level select, the vanilla DLC campaign, which runs beside the run
    /// rather than as part of it (its progress goes into the same single
    /// save). A run's DLC puzzles are launched from the
    /// run's own track, exactly like every other slot, so nothing here is a
    /// route the player needs.
    /// </summary>
    private static readonly string[] HiddenSections = { "DLC Menu" };


    /// <summary>
    /// Hide the menus a run does not use.
    ///
    /// A postfix on SetupTitleScreen for the same reason the Archipelago button
    /// is added there: that is where the game builds the menu, so anything done
    /// earlier is undone. It runs on every build, so connecting and
    /// disconnecting both settle correctly the next time the screen is shown.
    /// </summary>
    [HarmonyPatch(typeof(TitleMenu), nameof(TitleMenu.SetupTitleScreen))]
    [HarmonyPostfix]
    private static void AfterSetupTitleScreen(TitleMenu __instance) => Apply(__instance);

    /// <summary>
    /// Re-apply to the live title screen.
    ///
    /// Connecting happens AT the title screen, so SetupTitleScreen has already
    /// run by then - without this the menus stay visible until the screen is
    /// next rebuilt, which for someone connecting and pressing Play is never.
    /// </summary>
    internal static void Refresh()
    {
        try
        {
            var menu = UnityEngine.Object.FindObjectOfType<TitleMenu>();
            if (menu != null) Apply(menu);
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"title: could not refresh: {e.Message}");
        }
    }

    /// <summary>
    /// Whether the vanilla-only entries should be hidden.
    ///
    /// A SLOT NAME IS THE WHOLE TEST. If the mod is set up to play a
    /// multiworld, these entries never lead anywhere useful: the Archive,
    /// Daily Tidy and Shuffle puzzles are IN the run, reached through the
    /// track, and entering them any other way earns no checks. There is no
    /// moment during a session where you would want them back.
    ///
    /// NOT THE CONNECTION. Following the connection gives the menu several
    /// states and a race: hidden at startup, RESTORED when a first connection
    /// attempt fails, hidden again once the retry succeeds, so the old menu
    /// flashes past. The normal menu is wanted only when you are not playing a
    /// multiworld, which is exactly when there is no slot name. So that is the
    /// condition, and the menu does not change while the game is running.
    /// </summary>
    private static bool ShouldHide()
        => Track.Active || !string.IsNullOrWhiteSpace(Plugin.SlotNameSetting);

    /// <summary>What the title was last drawn for, so an unchanged one is left alone.</summary>
    private static bool? _shown;

    /// <summary>
    /// Keep the title in step with ShouldHide without waiting for a rebuild.
    ///
    /// Refresh() is called from the three places that begin or end a run, and
    /// that is not enough on its own: the slot name is stored when the
    /// connection pane's Connect is pressed (Plugin.ApplySettings), and an
    /// attempt that then fails begins no run and calls nothing. A bool compare
    /// per frame is cheaper than another event to forget.
    /// </summary>
    internal static void TickState()
    {
        try
        {
            var menu = UnityEngine.Object.FindObjectOfType<TitleMenu>();
            if (menu == null)
            {
                _shown = null;              // nothing to hold; re-check on return
                return;
            }

            var want = ShouldHide();

            // ASKS THE BUTTONS, not a remembered answer. Tracking only the
            // desired state is not enough: if the first Apply ran before the
            // container existed - or the game switched the entries back on
            // after our postfix - the wanted value never changes, so nothing
            // would retry and the old menu would stay up.
            if (_shown == want && Matches(menu, want)) return;

            _shown = want;
            Apply(menu);
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"title: could not hold the menu: {e.Message}");
        }
    }

    /// <summary>Is every entry we manage already in the state we want?</summary>
    private static bool Matches(TitleMenu menu, bool hidden)
    {
        var container = menu.MainMenuContainer;
        if (container == null) return false;     // cannot confirm; re-apply

        for (int i = 0; i < container.childCount; i++)
        {
            var child = container.GetChild(i);
            if (child == null || child.GetComponent<Button>() == null) continue;
            if (!Matches(child.name, HiddenButtons)) continue;
            if (child.gameObject.activeSelf == hidden) return false;
        }

        foreach (var section in HiddenSections)
        {
            var found = FindDeep(menu.transform, section);
            if (found != null && found.gameObject.activeSelf == hidden) return false;
        }
        return true;
    }

    private static void Apply(TitleMenu __instance)
    {
        try
        {
            var container = __instance.MainMenuContainer;
            if (container == null) return;

            var connected = ShouldHide();

            for (int i = 0; i < container.childCount; i++)
            {
                var child = container.GetChild(i);
                if (child == null || child.GetComponent<Button>() == null) continue;
                if (!Matches(child.name, HiddenButtons)) continue;
                Show(child, !connected);
            }

            // The DLC block lives in its own container, not the main menu, so
            // walking only MainMenuContainer would miss it.
            foreach (var section in HiddenSections)
            {
                var found = FindDeep(__instance.transform, section);
                if (found != null) Show(found, !connected);
            }
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"title: could not adjust the menu: {e.Message}");
        }
    }

    private static bool Matches(string name, string[] prefixes)
    {
        foreach (var prefix in prefixes)
        {
            if (name.StartsWith(prefix, StringComparison.Ordinal)) return true;
        }
        return false;
    }

    /// <summary>
    /// Set one object's visibility, quietly if it is already right.
    ///
    /// Restoring matters as much as hiding: the mod must not permanently remove
    /// parts of someone's game, so everything comes back when no run is on and
    /// no slot name is set.
    /// </summary>
    private static void Show(Transform target, bool visible)
    {
        if (target.gameObject.activeSelf == visible) return;

        target.gameObject.SetActive(visible);
        Plugin.Logger.LogInfo(
            $"title: {target.name} {(visible ? "restored" : "hidden for the run")}");
    }

    private static Transform? FindDeep(Transform root, string name)
    {
        for (int i = 0; i < root.childCount; i++)
        {
            var child = root.GetChild(i);
            if (child == null) continue;
            if (child.name == name) return child;

            var found = FindDeep(child, name);
            if (found != null) return found;
        }
        return null;
    }

    /// <summary>
    /// The slot Play asked for, consumed by the next GetLevelIndex.
    /// </summary>
    private static int _playSlot = -1;

    /// <summary>
    /// Ask the next gameplay transition to load this slot.
    ///
    /// Shared with DailyGuard, which needs the same trick for the opposite
    /// reason: Play has a state transition and needs to steer it, while the
    /// daily rescue has a slot and needs a transition to carry it. Both fail
    /// the same way without this - StartLevel loads a level UNDERNEATH the
    /// screen that is already up, so the puzzle is running and the menu never
    /// left.
    /// </summary>
    internal static void QueueSlotForGameplay(int slot) => _playSlot = slot;

    /// <summary>
    /// Tell the gameplay state which level to load.
    ///
    /// This is the question Play's state transition asks, and answering it is
    /// what makes the game start OUR puzzle through its own path - transition,
    /// menu teardown and all - rather than a level being loaded underneath a
    /// title screen that never went away.
    ///
    /// Only answers a request that was actually queued: every other route into
    /// gameplay already knows its own level.
    /// </summary>
    [HarmonyPatch(typeof(Gameplay_GameState), nameof(Gameplay_GameState.GetLevelIndex))]
    [HarmonyPostfix]
    private static void AfterGetLevelIndex(ref int __result)
    {
        try
        {
            var slot = _playSlot;
            _playSlot = -1;                       // one press, one answer
            if (!Track.Active || slot < 0) return;

            var index = Track.ArmSlot(slot);
            if (index < 0) return;

            __result = index;
            Plugin.Logger.LogInfo($"title: gameplay will load slot {slot} (level {index})");
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"title: could not steer Play: {e.Message}");
        }
    }

    /// <summary>
    /// Play opens the FIRST puzzle that still has something doable in it, or
    /// the run's level select when there is none.
    ///
    /// Vanilla Play resumes where the campaign left off, which in a run means
    /// nothing and can land on a puzzle already beaten.
    ///
    /// "Something doable" means at least one location that is neither collected
    /// nor blocked by an ability or pack you do not have (Core SlotPicker). A
    /// card whose only remaining checks are blocked is not somewhere to send
    /// anyone.
    /// </summary>
    [HarmonyPatch(typeof(TitleMenu), nameof(TitleMenu.PlayGame))]
    [HarmonyPrefix]
    private static bool BeforePlayGame(TitleMenu __instance)
    {
        try
        {
            if (!Track.Active) return true;         // vanilla behaviour

            _playSlot = -1;
            // The FIRST playable slot, not the farthest, which would skip
            // puzzles the player can do (Track.FirstPlayableSlot).
            var slot = Track.FirstPlayableSlot();
            if (slot < 0)
            {
                // Nothing doable anywhere: show them the track rather than
                // dropping them into a puzzle they cannot progress - through
                // the title's own Levels, as Navigation.TickTrackAfterTitle
                // does, rather than a forced Levels_GameState.
                Plugin.Logger.LogInfo("title: nothing playable, pressing Levels instead");
                Toasts.Show("Nothing to play yet - waiting on items", Toasts.Notice);
                if (__instance != null) __instance.LevelSelect();
                else GameManager.Instance.SetGameState<Levels_GameState>(null, false);
                return false;
            }

            // Let the game's own Play run, and answer the question it asks.
            //
            // Calling StartLevel directly loads a level and leaves the title
            // screen up - Play appears to do nothing while the log reports a
            // launch. PlayGame does the state transition; the level it loads
            // comes from Gameplay_GameState.GetLevelIndex, which
            // AfterGetLevelIndex above answers.
            _playSlot = slot;
            Plugin.Logger.LogInfo($"title: Play -> slot {slot}, letting the game start it");
            return true;
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"title: Play failed, using the game's own: {e.Message}");
            return true;
        }
    }
}
