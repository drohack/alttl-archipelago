using System;
using System.Collections.Generic;
using ALTTLArchipelago.Core;
using HarmonyLib;
using ALTTLModKit;

namespace ALTTLArchipelago;

/// <summary>
/// The seed's puzzles, on the game's own level select.
///
/// This hooks the extension point the GAME already uses: ArchiveMenu derives
/// from LevelSelect and overrides SetLevels and SetupSections (among others)
/// to show a different set of levels in the same track UI. A mod patching
/// them is doing what the game does, not fighting it: the scrollbar and star
/// fractions come with it.
///
/// Two things about the level select that are not obvious:
///
/// - The menu object is BUILT ONCE AND CACHED. An override installed after
///   first construction changes nothing until something forces a rebuild.
/// - Unlock state is not a flag. A card is unlocked exactly when the save has
///   a LevelCompletionData entry for it, so revealing a slot means creating
///   one.
/// </summary>
internal static class Track
{
    /// <summary>The run, or null when not connected - then the game is vanilla.</summary>
    private static TrackState? _state;

    /// <summary>Level index for each slot, in track order.</summary>
    private static readonly List<int> _order = new();

    /// <summary>
    /// Which pack a divider card announces, 1-based, or 0 if that position is
    /// not a divider.
    ///
    /// Needed because the dividers REUSE the game's five chapter cards - there
    /// are only five and a run can have many more packs - so the card's own
    /// printed number is whatever chapter it came from. Pack 6 borrows chapter
    /// 1's card and prints "1", which reads as a bug because it is one.
    /// </summary>
    internal static int PackNumberAt(int trackPosition)
    {
        if (trackPosition < 0 || trackPosition >= _plan.Count) return 0;
        if (_plan[trackPosition] != Divider) return 0;

        var n = 0;
        for (int i = 0; i <= trackPosition; i++)
        {
            if (_plan[i] == Divider) n++;
        }
        return n;
    }

    /// <summary>
    /// The track position to open the level select on: the last card the
    /// player can actually do something with.
    ///
    /// The game opens the track at its far end, which on a 40-puzzle run means
    /// scrolling back past everything every single time. The last PLAYABLE
    /// slot is where a player is actually working - see FarthestPlayableSlot,
    /// which skips slots whose remaining checks are all blocked.
    /// </summary>
    private static int PositionToOpenOn()
    {
        var slot = FarthestPlayableSlot();
        if (slot < 0) return -1;

        for (int i = 0; i < _plan.Count; i++)
        {
            if (_plan[i] == slot) return i;
        }
        return -1;
    }

    /// <summary>
    /// What the card at this track position is: a slot index, or one of the
    /// two sentinels below. Anything reading the track must go through this
    /// rather than assume one card per slot.
    /// </summary>
    internal static int SlotAt(int trackPosition)
        => trackPosition >= 0 && trackPosition < _plan.Count
            ? _plan[trackPosition]
            : NotASlot;

    /// <summary>Sentinel for a card that is not one of the run's puzzles.</summary>
    private const int NotASlot = -1;

    /// <summary>Not a slot: a divider between packs.</summary>
    private const int Divider = -1;

    /// <summary>Not a slot: the finale.</summary>
    private const int CreditsCard = -2;

    /// <summary>
    /// What each position in the built track IS.
    ///
    /// The track is not one card per slot: pack dividers and the credits card
    /// are cards too, so a slot index read off a card's position would be
    /// wrong, and a wrong slot index launches the wrong puzzle and files a
    /// check against the wrong location. So the mapping is built at the same
    /// moment the track is, and read back rather than inferred.
    /// </summary>
    private static readonly List<int> _plan = new();


    /// <summary>
    /// The slot whose card was just clicked, read by the StartLevel patch.
    /// Cleared on use so a launch from anywhere else cannot inherit it.
    ///
    /// The click path calls StartLevel with its DEFAULT startLevelIndex of 0 -
    /// the level to start is decided elsewhere - so that argument alone cannot
    /// confirm the arm belongs to this launch. ResolveSlotFor takes either of
    /// two proofs - the level index matching, or the arm being fresh - and
    /// clears it only on use.
    /// </summary>
    private static int _pendingSlot = -1;

    /// <summary>
    /// The frame <see cref="_pendingSlot"/> was armed on.
    ///
    /// It can ACCEPT an arm, never reject one. As the only evidence, with a
    /// two-frame budget, it would let an unrelated launch in between - a Cat
    /// Trap restart a few frames later - eat the arm and rebuild the level
    /// unseeded.
    ///
    /// It is still needed alongside the index match: a click reaches
    /// StartLevel with index 0 and no active interface (see BeforeStartLevel),
    /// so its target can only come from the arm itself, read while the arm is
    /// this fresh (PendingLevelIndex). The arrow route passes its index
    /// outright and is matched on that.
    /// </summary>
    private static int _pendingFrame = -1;

    internal static bool Active => _state != null;
    internal static TrackState? State => _state;

    internal static void Begin(SlotData slot)
    {
        _state = new TrackState(slot);
        _run = slot;
        // FROM THE SLOT HANDED IN, not Plugin.Seed: Plugin sets its seed only
        // after Begin returns, and Rebuild below already asks for the finale
        // - so reading Plugin.Seed there would find no seed and cache the
        // base game's credits on a DLC seed.
        _finale = slot.Credits ?? "";
        _creditsSearched = false;
        _credits = null;
        _order.Clear();
        foreach (var entry in slot.Slots) _order.Add(entry.LevelIndex);

        Plugin.Logger.LogInfo(
            $"track: {_order.Count} puzzles, {_state.OpenSlots} open, "
            + $"{_state.PackTotal} packs");
        OpenStarGates();
        ApplyUnlocks();
        Rebuild();
    }

    /// <summary>
    /// Drop the star requirement on any slot the game gates behind one.
    ///
    /// Seeing Stars locks five of its puzzles behind a running total of
    /// solution stars - 50, 60, 70, 80 and 90 - which is the only place the
    /// base game's NumStarsReqToUnlock mechanism is used for real. That total
    /// is the DLC's own progression and has nothing to do with a run's packs,
    /// so a slot drawn from those five would sit unopenable behind a counter
    /// the run never touches.
    ///
    /// AND IT WOULD NOT LOOK LIKE A LOCK. Asking for a gated level does not
    /// throw or return false - LevelManager.SetActiveLevel
    /// redirects to the DLC level select and returns, so the puzzle simply
    /// never opens and nothing says why. That is the failure this prevents.
    ///
    /// Only the run's own slots, and only in memory. NumStarsReqToUnlock has a
    /// setter and IsUnlocked derives from it, so zeroing it is the whole
    /// unlock; nothing is written to disk and the player's real star count is
    /// neither read nor changed.
    /// </summary>
    private static void OpenStarGates()
    {
        if (_state == null) return;

        try
        {
            var manager = GameManager.Instance?.levelManager;
            if (manager == null) return;

            var opened = 0;
            foreach (var index in _order)
            {
                var li = manager.GetLevelInterface(index);
                if (li == null || li.NumStarsReqToUnlock <= 0) continue;
                li.NumStarsReqToUnlock = 0;
                opened++;
            }
            if (opened > 0)
                Plugin.Logger.LogInfo(
                    $"track: cleared the star gate on {opened} puzzle(s)");
        }
        catch (Exception e)
        {
            // Not fatal on its own: only the five Seeing Stars bonus levels
            // are gated, and a run that drew none is unaffected. Logged rather
            // than thrown so a run that drew none still starts.
            Plugin.Logger.LogWarning($"track: could not clear a star gate: {e}");
        }
    }

    internal static void End()
    {
        // The cached "home" campaign level belongs to the run that is ending -
        // it was chosen to avoid that run's slots, and the next run has
        // different ones.
        Navigation.Reset();

        _state = null;
        _run = null;
        _creditsSearched = false;
        _credits = null;
        _finale = "";
        _chapters = null;
        _paintedBackgrounds = -1;
        // Put back whatever the run painted, so an ordinary game after a
        // disconnect draws the levels and the pause screen in their own colours.
        Backgrounds.RestoreOwnColours();
        _plan.Clear();
        _order.Clear();
        Rebuild();
    }

    /// <summary>The seed the track was begun with, for CreditsPlayable.</summary>
    private static SlotData? _run;

    /// <summary>
    /// Can the credits card start: the Credits item held and the goal met?
    ///
    /// Asked only once this run's own checks are loaded. Begin runs ahead of
    /// Plugin, Inventory and Checks taking the new slot (Plugin.OnReady and
    /// StartOffline), and the goal read there would come from no seed at all -
    /// Remaining(null) is 0, so the finale's row would be written the moment
    /// the item is held, puzzles still owed - or, on a takeover, from the
    /// offline run's own count.
    /// </summary>
    private static bool CreditsPlayable()
        => _run != null && Checks.IsFor(_run)
           && Inventory.HasCredits && Credits.Remaining(_run) <= 0;

    /// <summary>
    /// The credits are playable: give their card its save row and redraw the
    /// track, unless the row is there already. Credits.Tick asks on every poll
    /// that finds the goal met and the item held.
    ///
    /// The row is what lets the card start, and only ApplyUnlocks writes it -
    /// on a pack, a menu opening and the run's start. A location the server
    /// sent, or a collect, meets the count with none of those, and the card
    /// would then select without starting until the menu was reopened. The
    /// same goes for the Credits item arriving with the count already met: a
    /// redraw alone does not write the row.
    /// </summary>
    internal static void OpenFinale()
    {
        if (_state == null || !CreditsPlayable() || FinaleRowWritten()) return;

        // Nothing written means the write failed; the next poll tries again,
        // and there is no redraw to reset the player's scroll meanwhile.
        if (ApplyUnlocks() == 0) return;
        Plugin.Logger.LogInfo("track: the credits are playable - their card is open");
        Rebuild();
    }

    /// <summary>Does the finale's card have its save row, unlocked? True when there is no finale to open.</summary>
    private static bool FinaleRowWritten()
    {
        try
        {
            var manager = GameManager.Instance?.levelManager;
            var finale = manager == null ? null : CreditsLevel(manager);
            if (finale == null) return true;

            var data = SaveSystem.data;
            if (data == null || !data.LevelHasCompletionData(finale)) return false;
            var row = data.GetLevelCompletionData(finale);
            return row != null && row.unlockedOnLevelSelect;
        }
        catch
        {
            // Asked every two seconds: a read that throws must neither spam
            // the log nor redraw the track each time. The next menu opening
            // runs ApplyUnlocks anyway.
            return true;
        }
    }

    /// <summary>
    /// The next PLAYABLE slot after the one the player is in, in track order,
    /// wrapping once. -1 when nothing is playable: the caller shows the level
    /// select instead (Navigation.ShowTrackFromThePostLevel after a puzzle,
    /// ShowTrackByWayOfTitle from the Daily page).
    ///
    /// Forward from where the player IS, so "next" after a puzzle near the end
    /// does not go back to the start of the run.
    ///
    /// NO FALLBACK to an open slot with work left that cannot be advanced:
    /// the level select is the better answer there, since it shows the
    /// player what they are waiting on.
    /// </summary>
    internal static int NextPlayableSlot()
    {
        if (_state == null) return -1;
        return Picker()?.Next(Checks.CurrentSlot) ?? -1;
    }

    /// <summary>
    /// Any uncollected location on this slot, reachable or not.
    ///
    /// Delegates to the router rather than keeping its own copy. The same
    /// predicate is what the Skip checks, and the yellow star on a card means
    /// exactly this; separate implementations of "nothing left to do" would
    /// eventually disagree about which puzzles are finished.
    /// </summary>
    private static bool HasWorkLeft(int slot)
    {
        var router = Checks.Router;
        if (router == null) return true;
        return router.HasWorkLeft(slot, Checks.Ledger.IsCollected);
    }

    /// <summary>
    /// The run's slot picker (Core), or null before the run has a track and a
    /// router. It fails open itself while the progress table or the abilities
    /// are still missing.
    /// </summary>
    private static SlotPicker? Picker()
    {
        var router = Checks.Router;
        if (_state == null || router == null) return null;
        return new SlotPicker(_state, router, Checks.Ledger.IsCollected,
                              Checks.Progress, Inventory.Abilities);
    }

    /// <summary>
    /// Mark a slot as the one about to launch, and return its level index.
    ///
    /// Used by routes that bypass the card click - the "next" arrow, and Play
    /// and the daily rescue through TitleScreen.AfterGetLevelIndex - so the
    /// launch still gets its baked seed and forced reload.
    /// </summary>
    internal static int ArmSlot(int slot)
    {
        if (_state == null || slot < 0 || slot >= _state.Slots.Count) return -1;

        // Arming is NOT the same as playing. AfterGetNextLevelIndex arms from
        // a postfix on GetNextLevelIndex, which the game also calls while
        // building the post-level UI, so entering the slot here would announce
        // one the player has not started - and on a repeated level, file a
        // check against the wrong card. EnterSlot happens where the launch
        // actually resolves, in BeforeStartLevel.
        _pendingSlot = slot;
        _pendingFrame = UnityEngine.Time.frameCount;
        return _state.Slots[slot].LevelIndex;
    }

    /// <summary>
    /// The FIRST open slot with something the player can do now.
    ///
    /// What Play should open. FarthestPlayableSlot is the right answer for
    /// where to SCROLL the level select - the far end of what is available is
    /// where a player is working - but the wrong one for Play, where it would
    /// skip playable puzzles before it. Play means "carry on", and carrying on
    /// starts at the earliest thing not yet done.
    /// </summary>
    internal static int FirstPlayableSlot() => Picker()?.First() ?? -1;

    /// <summary>
    /// The last open slot with something the player can actually do now.
    ///
    /// Scans from the END of the track backwards. "Can do now" is stricter than
    /// "unfinished": a slot whose remaining checks are all blocked by an
    /// ability or a pack is skipped, because sending someone to a puzzle they
    /// cannot progress is worse than sending them nowhere.
    /// </summary>
    private static int FarthestPlayableSlot() => Picker()?.Farthest() ?? -1;

    private static float _sinceTrackCheck;

    /// <summary>
    /// Rebuild the track if what is on screen does not match the plan.
    ///
    /// A BACKSTOP, NOT THE MECHANISM. The events cover different subsets of
    /// the routes into the level select: LevelsTrack.MenuActivated misses the
    /// route in from the TITLE, SetupSections only fires when the game
    /// rebuilds. Both call Badges.RepaintSoon, so between them the first paint
    /// is event driven.
    ///
    /// What this catches is a route neither covers: the SetLevels and
    /// SetupSections postfixes replace the data, so the menu holds our entries
    /// and pack sections, but nothing calls LevelsTrack.Init, so no icons are
    /// built. The level select then renders as an empty coloured screen -
    /// correct underneath, invisible on top. Comparing the card count against
    /// the plan catches that whatever route was taken.
    /// </summary>
    internal static void TickTrackIntegrity(float dt)
    {
        if (_state == null || _plan.Count == 0) return;

        _sinceTrackCheck += dt;
        if (_sinceTrackCheck < 1f) return;
        _sinceTrackCheck = 0f;

        try
        {
            var track = CampaignTrack();
            if (track == null || !track.gameObject.activeInHierarchy) return;

            var items = track.trackItems;
            var showing = items == null ? 0 : items.Count;
            if (showing == _plan.Count) return;

            Plugin.Logger.LogWarning(
                $"track: {showing} cards on screen for {_plan.Count} planned - rebuilding");
            Rebuild();
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"track: integrity check failed: {e.Message}");
        }
    }

    /// <summary>
    /// How many Background Change Traps the level select was last painted for.
    ///
    /// -1 so the first call after a run starts always paints, even at zero
    /// traps: the menu may have been built before the item list arrived.
    /// </summary>
    private static int _paintedBackgrounds = -1;

    /// <summary>
    /// True while RepaintSections is driving SetupSections, so the postfix
    /// knows this rebuild is about colour and must not arm the opening scroll.
    /// </summary>
    private static bool _recolouring;

    /// <summary>
    /// Re-tint the level select when a Background Change Trap lands.
    ///
    /// SetupSections rather than Rebuild. Rebuild re-lays-out the whole track
    /// and resets the scroll, which for a colour change would yank the player
    /// away from the card they were looking at; SetupSections re-runs only the
    /// postfix that chooses the colours, and SetSectionBackgroundColor pushes
    /// the focused section's new colour to the screen.
    ///
    /// A no-op when the menu is not built. The colour is a function of the
    /// count, so the next open picks it up from AfterSetupSections anyway -
    /// this exists purely so a trap that arrives while the player is STANDING
    /// in the level select is visible immediately rather than on the next
    /// visit.
    /// </summary>
    internal static void RepaintSections()
    {
        if (_state == null || _plan.Count == 0) return;
        var traps = Backgrounds.EffectiveTraps;
        if (traps == _paintedBackgrounds) return;
        _paintedBackgrounds = traps;

        try
        {
            var select = FindCampaignSelect();
            if (select == null) return;      // not built; the patch will catch it

            _recolouring = true;
            try
            {
                select.SetupSections();
                select.SetSectionBackgroundColor();
            }
            finally
            {
                _recolouring = false;
            }
        }
        catch (Exception e)
        {
            // Cosmetic. A failed recolour must never disturb the menu.
            Plugin.Logger.LogWarning($"track: section recolour failed: {e.Message}");
        }
    }

    /// <summary>How many packs the player holds. Absolute - see TrackState.</summary>
    internal static void SetPacksHeld(int packs)
    {
        if (_state == null) return;

        var before = _state.PacksHeld;
        _state.SetPacksHeld(packs);
        if (_state.PacksHeld == before) return;

        var revealed = _state.SlotsRevealedBy(before);
        Plugin.Logger.LogInfo(
            $"track: {_state.PacksHeld}/{_state.PackTotal} packs, "
            + $"{_state.OpenSlots} puzzles open (+{revealed.Count})");

        ApplyUnlocks();
        Rebuild();
    }

    /// <summary>
    /// Give every open slot a save entry, which IS what unlocked means. Returns
    /// how many entries it created or flagged.
    ///
    /// Only ever adds. Removing entries would be how a pack "un-reveals" a
    /// puzzle, and nothing should ever do that - progress only moves forward,
    /// and a player mid-puzzle when a resync arrives should not lose the card
    /// out from under them.
    /// </summary>
    private static int ApplyUnlocks()
    {
        if (_state == null) return 0;

        try
        {
            var manager = GameManager.Instance?.levelManager;
            if (manager == null) return 0;

            int created = 0, flagged = 0;

            // The dividers first. A chapter card with no completion entry draws
            // as locked, which would make every pack break look like a wall.
            foreach (var chapter in ChapterCards(manager))
            {
                if (chapter == null) continue;
                if (SaveSystem.data.LevelHasCompletionData(chapter)) continue;

                SaveSystem.data.CreateLevelCompletionData(chapter, null);
                created++;

                var entry = SaveSystem.data.GetLevelCompletionData(chapter);
                if (entry != null && !entry.unlockedOnLevelSelect)
                {
                    entry.unlockedOnLevelSelect = true;
                    flagged++;
                }
            }

            // THE CREDITS CARD, which is neither a divider nor a slot.
            //
            // It is appended to the track after the slot loop in SetLevels, so
            // the loop below - which walks _order - never reaches it. A card
            // without a completion row draws locked, so without this the
            // finale would sit greyed out at the exact moment it became
            // playable, though IsRefused lets the click through.
            //
            // GATED ON BEING PLAYABLE, not merely on holding the item. While
            // puzzles are still owed the card SHOULD look locked, because it
            // is - IsRefused turns the click away and says how many are left.
            // Unlocking it early would make the drawing lie in the other
            // direction. CreditsPlayable says why it reads this run's own
            // count; OpenFinale covers the count met with no menu opening.
            if (CreditsPlayable())
            {
                var finale = CreditsLevel(manager);
                if (finale != null)
                {
                    if (!SaveSystem.data.LevelHasCompletionData(finale))
                    {
                        SaveSystem.data.CreateLevelCompletionData(finale, null);
                        created++;
                    }

                    var row = SaveSystem.data.GetLevelCompletionData(finale);
                    if (row != null && !row.unlockedOnLevelSelect)
                    {
                        row.unlockedOnLevelSelect = true;
                        flagged++;
                    }
                }
            }

            for (int i = 0; i < _state.OpenSlots && i < _order.Count; i++)
            {
                var level = manager.GetLevelInterface(_order[i]);
                if (level == null) continue;

                // ONLY on creation. Re-asserting it on every menu activation
                // replays the unlock animation on every visit, dragging the
                // track around and starting a level nobody clicked.
                //
                // The track does not clear the flag after its animation: the
                // save reads the same either side of opening the level select.
                // So a completion row vanilla creates when a level is beaten -
                // "finish N, create N+1" - arrives with the flag false, is
                // skipped by the `continue` below, and never replays the
                // animation: a replay needs the flag re-SET, and nothing
                // re-sets it.
                //
                // A vanilla row also cannot make a locked card playable.
                // IsRefused gates on _state.IsOpen, the run's own pack state,
                // and never reads the save.
                if (SaveSystem.data.LevelHasCompletionData(level)) continue;

                SaveSystem.data.CreateLevelCompletionData(level, null);
                created++;

                // Still needed at creation: CreateLevelCompletionData writes it
                // true for archive levels but false for campaign and generator
                // ones, and a run mixes all three.
                var record = SaveSystem.data.GetLevelCompletionData(level);
                if (record != null && !record.unlockedOnLevelSelect)
                {
                    record.unlockedOnLevelSelect = true;
                    flagged++;
                }
            }

            if (created > 0 || flagged > 0)
            {
                SaveSystem.SaveGame();
                Plugin.Logger.LogInfo(
                    $"track: revealed {created} puzzle(s), unlocked {flagged}");
            }
            return created + flagged;
        }
        catch (Exception e)
        {
            Plugin.Logger.LogError($"track: could not apply unlocks: {e.Message}");
            return 0;
        }
    }

    /// <summary>
    /// Guards against a rebuild triggered from inside a rebuild.
    /// </summary>
    private static bool _rebuilding;

    /// <summary>
    /// True only for the campaign level select, not the Archive or DLC menus.
    ///
    /// Both of those DERIVE from LevelSelect, so a patch on the base class fires
    /// for all three and a plain FindObjectOfType returns whichever exists. Left
    /// unchecked, connecting replaces the Archive menu's contents with the run
    /// and the rebuild lands on an arbitrary track, several times per menu
    /// open.
    /// </summary>
    internal static bool IsCampaignSelect(LevelSelect? select)
        => select != null
           && select.TryCast<ArchiveMenu>() == null
           && select.TryCast<DLCLevelSelect>() == null;

    /// <summary>
    /// The campaign track, or null. Anything drawing on cards must use this
    /// rather than searching, or it will find the Archive's track instead.
    /// </summary>
    internal static LevelsTrack? CampaignTrack()
    {
        var select = FindCampaignSelect();
        return select == null ? null : select.levelsTrack;
    }

    /// <summary>
    /// The campaign level select, or null if it is not built yet. During a run
    /// this is also where the run is drawn - the mod replaces the campaign's
    /// contents rather than adding a menu - so "campaign" here names which of
    /// the three LevelSelects this is, not what it currently shows.
    /// </summary>
    internal static LevelSelect? CampaignSelect() => FindCampaignSelect();

    private static LevelSelect? FindCampaignSelect()
    {
        foreach (var candidate in UnityEngine.Object.FindObjectsOfType<LevelSelect>())
        {
            if (IsCampaignSelect(candidate)) return candidate;
        }
        return null;
    }

    /// <summary>
    /// Force the level select to rebuild if it already exists.
    ///
    /// Needed because the menu is constructed once and cached: reopening it
    /// does not re-run Setup, so a track installed after that first build is
    /// invisible until SetLevels, SetupSections, Init and
    /// SetInitialScrollPosition are called by hand.
    ///
    /// SetLevels and SetupSections alone are NOT enough - they change the data
    /// the menu holds while leaving the icons that were already laid out on
    /// screen. Init and SetInitialScrollPosition are what rebuild the track
    /// itself. Without them the vanilla campaign shows with the patches
    /// applied and no error anywhere.
    /// </summary>
    private static void Rebuild()
    {
        if (_rebuilding) return;
        _rebuilding = true;
        try
        {
            var select = FindCampaignSelect();
            if (select == null) return;      // not built yet; the patch will catch it

            select.SetLevels();
            select.SetupSections();

            // Re-derive which section is active and redraw the header. Without
            // this the menu keeps whatever ActiveSection it had before we
            // replaced the list, and the header that names the focused card
            // comes up blank - which reads in game as "hovering a level does
            // not show its name".
            select.SetActiveSection();
            select.SetMenuHeader();
            select.SetMenuTitle();
            select.SetMenuDetails();

            // The level select recolours its background per section. Without
            // this it keeps whatever colour the puzzle you just left was using,
            // which reads as "the level is still there behind the menu".
            select.SetSectionBackgroundColor();

            // The select's OWN track, never a search - the Archive and DLC
            // menus each have one too.
            var track = select.levelsTrack;
            if (track != null)
            {
                track.Init();
                track.SetInitialScrollPosition();
                DrawShutCardsLocked(track);
            }

            DescribeTrack(track);
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"track: could not rebuild the level select: {e.Message}");
        }
        finally
        {
            _rebuilding = false;
        }
    }

    /// <summary>
    /// Log how the built track lines up with our slots.
    ///
    /// The track is not one icon per slot: chapter headers are items too - the
    /// vanilla campaign builds 85 items for 80 levels. Something has to say out
    /// loud where our slots actually landed, because an unnoticed offset here
    /// launches the puzzle next to the one that was clicked.
    /// </summary>
    private static void DescribeTrack(LevelsTrack? track)
    {
        if (track == null || track.trackItems == null) return;

        var items = track.trackItems;
        Plugin.Logger.LogInfo(
            $"track: built {items.Count} items for {_order.Count} slots");

        for (int i = 0; i < items.Count && i < 3; i++)
        {
            var level = items[i]?.level;
            Plugin.Logger.LogInfo(
                $"track:   item[{i}] {(level == null ? "<none>" : level.LevelId)}");
        }
    }

    /// <summary>
    /// Re-apply every time the levels menu opens.
    ///
    /// The postfixes below only fire when the game itself rebuilds, which it
    /// does once. This is the hook that runs on each open.
    /// </summary>
    [HarmonyPatch(typeof(LevelsTrack), nameof(LevelsTrack.MenuActivated))]
    [HarmonyPostfix]
    private static void AfterMenuActivated(LevelsTrack __instance)
    {
        if (_state == null) return;
        if (!IsCampaignSelect(__instance?.levelSelect)) return;
        ApplyUnlocks();
        Rebuild();

        // The other half of the event coverage. MenuActivated fires on every
        // open EXCEPT from the title; SetupSections fires on the rebuild, which
        // is what the title route does raise. Between the two, the first paint
        // is driven by an event on every route we know of, and the timed
        // polls (Badges' own, and TickTrackIntegrity for a track whose cards
        // were never built) are left as a backstop for one we do not.
        Badges.RepaintSoon();
    }

    /// <summary>Replace the track's contents with the seed's puzzles.</summary>
    [HarmonyPatch(typeof(LevelSelect), nameof(LevelSelect.SetLevels))]
    [HarmonyPostfix]
    private static void AfterSetLevels(LevelSelect __instance)
    {
        if (_state == null || !IsCampaignSelect(__instance)) return;
        try
        {
            var manager = GameManager.Instance?.levelManager;
            if (manager == null) return;

            var levels = new Il2CppSystem.Collections.Generic.List<LevelInterface>();
            _plan.Clear();

            var bounds = _state.Boundaries;
            var dividers = ChapterCards(manager);
            var nextBound = 0;

            for (int slot = 0; slot < _order.Count; slot++)
            {
                // A divider goes in wherever a pack starts, so the breaks a
                // player scrolls past are the blocks they actually unlocked.
                while (nextBound < bounds.Count && bounds[nextBound] == slot)
                {
                    var divider = DividerFor(dividers, nextBound);
                    if (divider != null)
                    {
                        levels.Add(divider);
                        _plan.Add(Divider);
                    }
                    nextBound++;
                }

                var level = manager.GetLevelInterface(_order[slot]);
                if (level == null) continue;

                levels.Add(level);
                _plan.Add(slot);
            }

            // The finale, ALWAYS. Appended rather than being one of the
            // seed's slots, because it is not a puzzle and holds no checks -
            // it is what the run ends with.
            //
            // On the track from the start, drawn locked (the game's outline)
            // until it is playable, so the end of the run is always in view.
            // The drawing follows playability (the completion row
            // ApplyUnlocks writes, and OpenFinale when nothing else runs it);
            // the click follows IsRefused.
            var credits = CreditsLevel(manager);
            if (credits != null)
            {
                // A DIVIDER FIRST, so the finale reads as its own chapter.
                //
                // Every pack on the track gets a break card. Without one here
                // the credits sit directly against the last puzzle of the last
                // pack and look like one more card in it.
                //
                // Divider art from the same rotation the packs use, at index
                // bounds.Count (two steps past the last pack's), so the ending
                // gets a card the run has not just shown.
                var finaleBreak = DividerFor(dividers, bounds.Count);
                if (finaleBreak != null)
                {
                    levels.Add(finaleBreak);
                    _plan.Add(Divider);
                }

                levels.Add(credits);
                _plan.Add(CreditsCard);
            }

            __instance.Levels = levels;
        }
        catch (Exception e)
        {
            Plugin.Logger.LogError($"track: SetLevels override failed: {e.Message}");
        }
    }

    /// <summary>
    /// One section per pack, so the track has breaks in it.
    ///
    /// Vanilla splits the track into five chapters. Partitioning a randomized
    /// run by each puzzle's ORIGINAL chapter would scatter it back into the
    /// buckets its puzzles came from - five chapters in no order, which is not
    /// a run. But one unbroken section of every card is no better: there is
    /// nothing to navigate by and no sense of progress.
    ///
    /// Packs are the natural unit, because they are what the player actually
    /// earns. The first section is the free opening; after that, one per pack,
    /// bounded exactly where pack_boundaries says.
    /// </summary>
    [HarmonyPatch(typeof(LevelSelect), nameof(LevelSelect.SetupSections))]
    [HarmonyPostfix]
    private static void AfterSetupSections(LevelSelect __instance)
    {
        if (_state == null || !IsCampaignSelect(__instance)) return;
        try
        {
            var levels = __instance.Levels;
            if (levels == null || _plan.Count == 0) return;

            var sections = new Il2CppSystem.Collections.Generic.List<LevelSelect.Section>();

            // Boundaries are in SLOTS; TrackStartIndex is in CARDS, and the two
            // differ by every divider inserted before that point. Walking the
            // plan converts one to the other without having to count dividers
            // by hand.
            // THE DIVIDER MAKES THE BREAK, NOT THE CREDITS CARD.
            //
            // A section starting at the credits would make the overview
            // scrollbar draw the finale as a chapter boundary rather than a
            // card, and with the divider in front of it, two breaks in a row.
            // So the credits are an ordinary card inside the section the
            // divider opens, and the ending reads as a chapter with one thing
            // in it.
            var breaks = new List<int> { 0 };
            for (int i = 1; i < _plan.Count; i++)
            {
                if (_plan[i] == Divider) breaks.Add(i);
            }
            breaks.Add(_plan.Count);

            int step = 0;
            for (int b = 0; b + 1 < breaks.Count; b++)
            {
                var start = breaks[b];
                var end = Math.Min(breaks[b + 1], levels.Count);
                if (end <= start) continue;

                var slice = new Il2CppSystem.Collections.Generic.List<LevelInterface>();
                for (int i = start; i < end; i++) slice.Add(levels[i]);

                // Named for what the section CONTAINS. The finale does not
                // consume a pack number - it is not a pack.
                var finale = false;
                for (int i = start; i < end; i++)
                {
                    if (_plan[i] == CreditsCard) { finale = true; break; }
                }

                var title = finale ? "The End"
                    : step == 0 ? "Opening"
                    : $"Pack {step}";
                if (!finale) step++;

                sections.Add(new LevelSelect.Section
                {
                    SectionIndex = sections.Count + 1,
                    TrackStartIndex = start,
                    SectionTitle = title,
                    SectionLevels = slice,

                    // Without this the section's colour is a default-constructed
                    // Color - transparent - so the track kept whatever the
                    // puzzle you just left had painted, which looked exactly
                    // like the level was still open behind the menu.
                    BackgroundColor = SectionColour(
                        sections.Count + Backgrounds.EffectiveTraps),
                });
            }

            if (sections.Count > 0) __instance.Sections = sections;

            // ASKED FOR HERE, APPLIED LATER. See TickScroll.
            //
            // NOT when the rebuild was ours and only about colour. A recolour
            // that also scrolled would move the player off the card they were
            // looking at, which is the exact thing RepaintSections exists to
            // avoid.
            if (!_recolouring) _scrollPending = 0.35f;

            // The menu is being built right now, so every poll that decorates
            // it is due immediately. Without this the badges, dots and tag
            // arrive whenever their own timers next come round - up to a
            // second after the screen has settled, which reads as the mod
            // popping in late.
            _sinceTrackCheck = float.MaxValue;
            Badges.RepaintSoon();
        }
        catch (Exception e)
        {
            Plugin.Logger.LogError($"track: SetupSections override failed: {e.Message}");
        }
    }

    /// <summary>Seconds until TickScroll applies the opening scroll, or 0 when none is pending.</summary>
    private static float _scrollPending;

    /// <summary>
    /// Apply the opening scroll once the level select has settled.
    ///
    /// Not inside SetupSections: the game finishes opening AFTER the sections
    /// are built and scrolls where it likes, so a scroll set during setup is
    /// overwritten.
    ///
    /// A short delay rather than a frame count: the settle is a transition, not
    /// a fixed number of frames.
    /// </summary>
    internal static void TickScroll(float dt)
    {
        if (_scrollPending <= 0f) return;

        _scrollPending -= dt;
        if (_scrollPending > 0f) return;
        _scrollPending = 0f;

        OpenOnTheWorkingEnd();
    }

    /// <summary>
    /// Scroll the track to PositionToOpenOn.
    ///
    /// Failure here is cosmetic, so it is swallowed rather than allowed to
    /// take anything down with it - the track is already built and correct by
    /// this point, and a run that opens at the wrong scroll position is a
    /// nuisance, not a broken one.
    /// </summary>
    private static void OpenOnTheWorkingEnd()
    {
        try
        {
            var position = PositionToOpenOn();
            if (position < 0) return;

            // SetScrollToItem is on LevelsTrack, NOT on LevelsOverviewScrollbar,
            // though the metadata puts its name next to OverviewItemUnlock:
            // neighbouring names in the string heap are not evidence of a
            // declaring type.
            var track = CampaignTrack();
            if (track == null) return;

            track.SetScrollToItem(position);
            Plugin.Logger.LogInfo(
                $"track: opening the level select on card {position}, the last "
                + "one with something to do");
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"track: could not set the scroll: {e.Message}");
        }
    }

    /// <summary>
    /// A background colour per section.
    ///
    /// A fixed palette of six muted colours, cycled by index. Any opaque
    /// colour beats the transparent default.
    ///
    /// THE CALLER ADDS Backgrounds.EffectiveTraps TO THE INDEX, which is how a
    /// Background Change Trap reaches the level select (and how a Background
    /// Reset Token takes it back off). Rotating the palette
    /// rather than painting every section one colour keeps the sections
    /// telling apart from each other, which is the only job they had.
    ///
    /// Derived from the COUNT, never stepped on arrival - the same rule as
    /// Backgrounds.ColourFor, and for the same reason: Archipelago replays the
    /// whole item list on every connect, so anything that advanced per arrival
    /// would land somewhere new each login.
    ///
    /// Six colours means a player holding six traps sees the level select they
    /// started with. That wraparound is already true of the puzzle backdrop.
    /// </summary>
    private static UnityEngine.Color SectionColour(int index)
    {
        var palette = new[]
        {
            new UnityEngine.Color(0.28f, 0.35f, 0.39f),
            new UnityEngine.Color(0.35f, 0.33f, 0.42f),
            new UnityEngine.Color(0.24f, 0.36f, 0.34f),
            new UnityEngine.Color(0.40f, 0.32f, 0.30f),
            new UnityEngine.Color(0.30f, 0.31f, 0.40f),
            new UnityEngine.Color(0.26f, 0.34f, 0.30f),
        };
        return palette[index % palette.Length];
    }

    private static LevelInterface? _credits;
    private static bool _creditsSearched;

    /// <summary>The finale the running seed names (SlotData.Credits), set in Begin.</summary>
    private static string _finale = "";

    private static List<LevelInterface>? _chapters;

    /// <summary>
    /// The game's own chapter cards, used as pack dividers.
    ///
    /// Reused rather than built: a chapter card is a LevelInterface the track
    /// already knows how to draw, complete with its number and border. Making
    /// our own would mean reproducing that presentation and keeping it in step
    /// with the game's art.
    /// </summary>
    private static List<LevelInterface> ChapterCards(LevelManager manager)
    {
        if (_chapters != null) return _chapters;

        _chapters = new List<LevelInterface>();
        try
        {
            var all = manager.LevelInterfaces;
            for (int i = 0; i < (all == null ? 0 : all.Count); i++)
            {
                var level = all![i];
                if (level != null && level.LevelType == LevelType.Chapter)
                {
                    _chapters.Add(level);
                }
            }
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"track: could not find chapter cards: {e.Message}");
        }
        return _chapters;
    }

    /// <summary>
    /// The divider for pack N, cycling the game's chapter cards when the run
    /// has more packs than the game has chapters.
    ///
    /// The game has exactly FIVE chapter cards, and a run can have up to
    /// items.MAX_PACKS packs plus the finale's break. Stopping at five would
    /// run every later pack together as one unbroken block, the track losing
    /// its structure exactly where a long run needs it most.
    ///
    /// Cycling is safe: a LevelInterface already appears more than once on a
    /// track whenever the run repeats a level, so nothing here is new. And the
    /// repeated chapter NUMBER is not what the player reads - AfterSetupSections
    /// titles each section from the pack ("Pack 7"), so the heading stays
    /// correct and only the card art behind it comes round again.
    ///
    /// Not fresh cards: a cloned LevelInterface carries a level id and
    /// registers with the manager, and inventing levels to use as scenery is a
    /// much larger risk than a repeated picture.
    /// </summary>
    private static LevelInterface? DividerFor(List<LevelInterface> chapters, int pack)
    {
        if (pack < 0 || chapters.Count == 0) return null;
        return chapters[pack % chapters.Count];
    }

    /// <summary>
    /// The game's credits "level", found once and remembered.
    ///
    /// Located by its own IsCredits flag rather than a hardcoded index, so it
    /// survives the game adding content ahead of it.
    ///
    /// THERE ARE THREE OF THEM once the DLCs are installed - the base game's
    /// at index 84, DLC1's at 1129 and DLC2's at 1233. The run ends on the one
    /// its seed names (slot_data "credits"): the generator picks among the base
    /// game's and those of the DLCs the seed is built for. A seed without the
    /// key, or naming one that is not installed,
    /// ends on the base game's - found by skipping the DLC ones rather than by
    /// 84 happening to come first in the array.
    /// </summary>
    private static LevelInterface? CreditsLevel(LevelManager manager)
    {
        if (_creditsSearched) return _credits;
        _creditsSearched = true;

        var wanted = _finale;
        try
        {
            // BY ID, not by walking LevelInterfaces: that list is the base
            // game's, and a DLC's credits are not in it.
            if (wanted.Length > 0)
            {
                LevelInterface? named = null;
                try { named = manager.GetLevelInterface(wanted); } catch { }
                if (named != null && named.IsCredits) _credits = named;
            }

            LevelInterface? home = null;
            var all = manager.LevelInterfaces;
            for (int i = 0; _credits == null && i < (all == null ? 0 : all.Count); i++)
            {
                var level = all![i];
                if (level == null || !level.IsCredits) continue;
                if (home == null && !IsDlcLevel(level)) home = level;
            }

            if (_credits == null)
            {
                if (wanted.Length > 0 && home != null && home.LevelId != wanted)
                {
                    Plugin.Logger.LogWarning(
                        $"track: the seed ends on {wanted}, which is not here - the base game's credits instead");
                }
                _credits = home;
            }

            if (_credits == null) Plugin.Logger.LogWarning("track: no credits level found");
            else Plugin.Logger.LogInfo($"track: the run ends on {_credits.LevelId} (level {_credits.LevelIndex})");
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"track: could not find the credits: {e.Message}");
        }
        return _credits;
    }

    /// <summary>Whether a level belongs to a DLC rather than the base game.</summary>
    private static bool IsDlcLevel(LevelInterface level)
    {
        try
        {
            var details = level.DLCDetails;
            return details != null && !string.IsNullOrEmpty(details.key);
        }
        catch { return false; }
    }

    /// <summary>
    /// Which slot an icon IS, by its position in the track.
    ///
    /// Position, not level index, because a run can contain the SAME level
    /// more than once. Those repeats carry different generator seeds and are
    /// different puzzles, so looking a card up by its level would collapse
    /// them onto the first one and launch the wrong layout.
    /// </summary>
    private static int SlotIndexOf(LevelIcon icon)
    {
        try
        {
            var track = icon.levelsTrack;
            var items = track == null ? null : track.trackItems;
            if (items != null)
            {
                var position = items.IndexOf(icon);
                if (position >= 0 && position < _plan.Count) return _plan[position];

                if (position >= 0)
                {
                    Plugin.Logger.LogWarning(
                        $"track: card at position {position} but the plan covers "
                        + $"{_plan.Count} ({items.Count} cards on the track)");
                }
            }
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"track: could not place a card: {e.Message}");
        }

        // No fallback to "find this level in the run". With dividers and
        // repeated levels on the track, a lookup by level is a guess, and a
        // wrong slot files a check against another puzzle's location.
        return Divider;
    }

    /// <summary>Redraw a shut pack's card locked after the game draws it (DrawLockedIfShut).</summary>
    [HarmonyPatch(typeof(LevelIcon), nameof(LevelIcon.SetCurrentIcon))]
    [HarmonyPostfix]
    private static void AfterSetCurrentIcon(LevelIcon __instance) => DrawLockedIfShut(__instance);

    [HarmonyPatch(typeof(LevelIcon), nameof(LevelIcon.RefreshIconAppearance))]
    [HarmonyPostfix]
    private static void AfterRefreshIconAppearance(LevelIcon __instance) => DrawLockedIfShut(__instance);

    /// <summary>
    /// DrawLockedIfShut for every card, once the track is built.
    ///
    /// NEEDED BECAUSE THE PER-CARD POSTFIX CANNOT PLACE A CARD WHILE THE
    /// TRACK IS BEING BUILT. LevelsTrack.Init calls each card's Init,
    /// SetLevelIconAppearance, SetUnlockableLevelIcon and SetCurrentIcon
    /// BEFORE the card is in trackItems (a DevTools trace: of those methods), so
    /// PositionOf answers -1 and the postfix returns, leaving cards in an
    /// unopened pack in full colour. After Init every card is in the list.
    /// </summary>
    private static void DrawShutCardsLocked(LevelsTrack track)
    {
        var items = track.trackItems;
        if (items == null) return;
        for (int i = 0; i < items.Count; i++)
        {
            var icon = items[i];
            if (icon != null) DrawLockedIfShut(icon);
        }
    }

    /// <summary>
    /// A card in a pack not opened yet draws locked, whatever its save row says.
    ///
    /// The game picks a card's art from the LEVEL's save row, and every copy of
    /// a generator in the run shares one level, so a copy in a shut pack draws
    /// in full colour once an earlier copy is open. A click there is already
    /// refused (IsRefused reads the run's pack state); only the drawing would
    /// lie. The locked art is the icon's own defaultLevelIcon, the one the
    /// game draws on a card with no save row.
    /// </summary>
    private static void DrawLockedIfShut(LevelIcon icon)
    {
        try
        {
            if (_state == null || icon == null) return;
            var slot = SlotAt(CardStars.PositionOf(icon));
            if (slot < 0 || _state.IsOpen(slot)) return;

            var locked = icon.defaultLevelIcon;
            var open = icon.unlockedLevelIcon;
            if (locked == null || open == null || !open.activeSelf) return;

            open.SetActive(false);
            locked.SetActive(true);
            icon.currentIcon = locked;
        }
        catch (Exception e)
        {
            // Cosmetic. The click guard is what keeps the card shut.
            Plugin.Logger.LogWarning($"track: could not draw a shut card locked: {e.Message}");
        }
    }

    /// <summary>
    /// Swallow a click on a pack divider completely.
    ///
    /// Blocking DoStartLevel is not enough. A real click enters through
    /// OnPointerClick, which also selects the card and drives a transition -
    /// and a chapter card has no puzzle behind it, so that transition ends on a
    /// blank screen. Calling DoStartLevel directly, as a test might, never
    /// shows this.
    ///
    /// Refused at the click, so a divider behaves as the scenery it is.
    /// </summary>
    [HarmonyPatch(typeof(LevelIcon), nameof(LevelIcon.OnPointerClick))]
    [HarmonyPrefix]
    private static bool BeforeIconClicked(LevelIcon __instance)
    {
        try
        {
            if (_state == null) return true;
            return !IsRefused(__instance, announce: true);
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"track: click check failed, allowing: {e.Message}");
            return true;
        }
    }

    /// <summary>
    /// Whether this card must not be launched, and why.
    ///
    /// Shared by the click prefix and the DoStartLevel backstop so the two can
    /// never disagree. Every refusal has to happen at the click: DoStartLevel
    /// runs AFTER OnPointerClick has selected the card and started the menu
    /// transition, and returning false that late leaves the player in a
    /// transition to nothing - a flat single-colour screen with no way out
    /// (see BeforeIconClicked).
    ///
    /// <paramref name="announce"/> is set only on the click, so a refusal
    /// explains itself once rather than twice.
    /// </summary>
    private static bool IsRefused(LevelIcon icon, bool announce)
    {
        if (_state == null) return false;

        var planned = SlotIndexOf(icon);

        // A pack divider is scenery. Vanilla chapter cards are not playable and
        // ours must not be either. SlotIndexOf also returns Divider for a card
        // it could not place, which is the conservative answer.
        if (planned == Divider) return true;

        // The credits card is not a slot. It is playable only once the
        // Credits item is held AND enough puzzles have been beaten. It is on
        // the track from the start, so the item has to be asked here too.
        if (planned == CreditsCard)
        {
            var left = Credits.Remaining(Plugin.Seed);
            var held = Inventory.HasCredits;
            if (held && left <= 0) return false;

            if (announce)
            {
                // Stars on a collect_stars seed, puzzles otherwise.
                var owed = Plugin.Seed != null && Plugin.Seed.GoalIsStars
                    ? $"find {left} more star(s)"
                    : $"beat {left} more puzzle(s)";
                var why = !held && left > 0
                    ? $"Find the Credits item and {owed} to reach the credits"
                    : !held
                        ? "Find the Credits item to reach the credits"
                        : $"{char.ToUpperInvariant(owed[0])}{owed.Substring(1)} to reach the credits";
                Plugin.Logger.LogInfo(
                    $"track: credits locked ({(held ? "item held" : "no Credits item")}, {owed} to go)");
                Toasts.Show(why, Toasts.Notice);
            }
            return true;
        }

        if (planned < 0) return false;

        if (!_state.IsOpen(planned))
        {
            if (announce)
            {
                Plugin.Logger.LogInfo(
                    $"track: slot {planned} is not unlocked yet ({_state.OpenSlots} open)");
                Toasts.Show("That puzzle is still locked", Toasts.Notice);
            }
            return true;
        }

        return false;
    }

    /// <summary>
    /// Refuse to launch a puzzle the player has not been given yet, and
    /// remember which slot is being launched.
    ///
    /// DoStartLevel is where every CARD launch funnels in: a click, a
    /// controller, DevTools clickcard. The refusal is made at the click
    /// (BeforeIconClicked); this is the backstop for card routes that never
    /// click. Launches without a card (the arrow, retry) call
    /// LevelManager.StartLevel directly and never pass through here.
    /// </summary>
    [HarmonyPatch(typeof(LevelIcon), nameof(LevelIcon.DoStartLevel))]
    [HarmonyPrefix]
    private static bool BeforeDoStartLevel(LevelIcon __instance)
    {
        try
        {
            if (_state == null) return true;

            // The refusal itself lives in IsRefused, already applied at the
            // click. Repeated here as a backstop for launch routes that do not
            // go through OnPointerClick at all - a controller, or DevTools
            // clickcard: - without announcing a second time.
            if (IsRefused(__instance, announce: false))
            {
                _pendingSlot = -1;
                return false;
            }

            var planned = SlotIndexOf(__instance);
            if (planned == CreditsCard) return true;   // allowed, and not a slot

            var slot = planned;
            _pendingSlot = slot;
            _pendingFrame = UnityEngine.Time.frameCount;

            // Recorded on the CLICK, which is the only place the exact card is
            // known. Waiting for StartLevel would lose it: that call cannot say
            // which of two cards for the same level was clicked.
            Checks.EnterSlot(slot);
            return true;
        }
        catch (Exception e)
        {
            // Never let the guard break the game: on doubt, let them play.
            _pendingSlot = -1;
            Plugin.Logger.LogWarning($"track: lock check failed, allowing: {e.Message}");
            return true;
        }
    }

    /// <summary>
    /// Give the launch the seed the generator baked for that slot.
    ///
    /// Done by rewriting the argument rather than by calling StartLevel
    /// ourselves: DoStartLevel also drives the menu transition and the level
    /// -selected event, and reimplementing that to pass one extra int would be
    /// trading a one-line patch for a copy of the game's own flow.
    /// </summary>
    [HarmonyPatch(typeof(LevelManager), nameof(LevelManager.StartLevel))]
    [HarmonyPrefix]
    private static void BeforeStartLevel(
        ref int startLevelIndex, ref bool forceReload, ref int randomSeed)
    {
        var manager = GameManager.Instance?.levelManager;
        var asked = $"asked index={startLevelIndex} forceReload={forceReload} seed={randomSeed}";

        // THE LEVEL ALREADY RUNNING, asked for with no reload: the game does
        // nothing with it, and neither does this. Upgraded to the slot's
        // seeded reload, it relaunched every finished generator (Core
        // LaunchRequest). Not a launch for the traps either: the finished
        // puzzle stays finished.
        if (_state != null && AsksForTheRunningLevel(manager, startLevelIndex, forceReload))
        {
            Plugin.Logger.LogInfo(
                $"track: the game asked for the running level {manager?.ActiveLevelInterface?.LevelId} "
                + $"again ({asked}), left as asked");
            return;
        }

        // Whatever launches is a puzzle again, a restart of the one just
        // finished included (Core TrapTiming).
        Traps.LevelStarting();

        if (_state == null) return;

        // WHICH level is about to start. The arrow route passes the index
        // outright; the click route leaves it at its default 0, so the index
        // has to come from somewhere else.
        //
        // THE ARMED CARD FIRST, and the active interface only as a fallback.
        // Opening the level select tears the previous level down, so at the
        // moment a card click reaches StartLevel the active interface is NULL:
        // asked alone, target comes out -1, this returns before applying
        // anything, and the clicked card launches a generator with no baked
        // seed - a different layout from the one the run intends. Invisible on
        // a hand-made level, and the arrow route passes a real index and never
        // takes this branch.
        //
        // The click prefix knows exactly which card was clicked, which is more
        // authoritative than anything reconstructed afterwards.
        var target = startLevelIndex > 0
            ? startLevelIndex
            : (PendingLevelIndex() ?? manager?.ActiveLevelInterface?.LevelIndex ?? -1);
        if (target < 0) return;

        var slot = ResolveSlotFor(target);

        // A level the run does not contain, or one we could not place. No
        // seed and no reload would mean, as the comment below says, an EMPTY
        // level with no way out. That soft lock is never the better outcome,
        // so a generator level still gets a reload and a stable seed derived
        // from its index, above 0 (Core LaunchRequest.FallbackSeed: a
        // negative one leaves 6 of the 20 empty).
        if (slot < 0)
        {
            Checks.LeaveSlot($"level {target}");
            if (IsGenerator(manager, target))
            {
                randomSeed = LaunchRequest.FallbackSeed(target);
                forceReload = true;
                Plugin.Logger.LogWarning(
                    $"track: level {target} is not a slot in this run - "
                    + $"launching it seeded ({randomSeed}) rather than empty");
            }
            return;
        }

        // The slot the launch actually resolved to is the slot being played.
        // This is the one place that is true for every route - click, arrow,
        // retry, cat-trap restart - so it is where the run records it.
        Checks.EnterSlot(slot);

        var entry = _state.Slots[slot];
        if (entry.Seed < 0) return;                  // no baked layout for this one

        randomSeed = unchecked((int)entry.Seed);

        // Both of these, or a generator level comes up EMPTY - no objects, no
        // way out, nothing in the log. Those levels are normally reached only
        // through Daily Tidy, which builds them from a seed; reached from the
        // level select they are never populated unless we say so here.
        forceReload = true;

        Plugin.Logger.LogInfo(
            $"track: slot {slot} {entry.LevelId} launching with seed {randomSeed}, forceReload ({asked})");
    }

    /// <summary>
    /// Does the run hold this level index at all, and if so where?
    ///
    /// A plain membership question, unlike ResolveSlotFor, which picks the
    /// RIGHT slot for a launch. Navigation uses it to choose a level the run
    /// does NOT contain as its route back to the track.
    /// </summary>
    internal static int SlotForLevelIndex(int levelIndex)
    {
        for (int slot = 0; slot < _order.Count; slot++)
        {
            if (_order[slot] == levelIndex) return slot;
        }
        return -1;
    }

    /// <summary>A StartLevel for the level already loaded, with no reload and no click (Core LaunchRequest).</summary>
    private static bool AsksForTheRunningLevel(LevelManager? manager, int askedIndex, bool askedReload)
    {
        var running = manager?.ActiveLevelInterface;
        var loaded = running != null && running.LevelIsLoaded && running.Level != null;
        return LaunchRequest.AsksForTheRunningLevel(
            askedIndex, askedReload, PendingLevelIndex() != null, running?.LevelIndex ?? -1, loaded);
    }

    /// <summary>
    /// The level index of the card the player just clicked, if one is armed.
    ///
    /// Null rather than -1 so the caller can tell "no arm" from "arm says
    /// index 0" - index 0 is a chapter card and never a slot, but the
    /// distinction is worth keeping honest.
    ///
    /// Only trusted while the arm is FRESH. A click and its StartLevel happen
    /// within a frame or two of each other; anything older is a leftover from
    /// a launch that never happened, and must not pick the target.
    /// </summary>
    private static int? PendingLevelIndex()
    {
        if (_pendingSlot < 0 || _pendingSlot >= _order.Count) return null;
        if (UnityEngine.Time.frameCount - _pendingFrame > 2) return null;
        return _order[_pendingSlot];
    }

    /// <summary>
    /// Which slot a launch of <paramref name="target"/> belongs to.
    ///
    /// An arm's age alone is not enough. The game calls GetNextLevelIndex
    /// (postfixed by Navigation) while building the post-level UI - not only
    /// when launching - so finishing a puzzle arms a slot speculatively. If
    /// the next unrelated StartLevel could consume that arm, a Cat Trap
    /// restart would rebuild the running puzzle with randomSeed -1, silently
    /// swapping the player's seeded layout for the generator's stock one (two
    /// instances of one generator would come out identical).
    ///
    /// Matching on the level index proves what the frame count only guesses at.
    /// </summary>
    private static int ResolveSlotFor(int target)
    {
        if (_state == null) return -1;

        // 1. The armed slot, on either of two independent proofs that this
        //    launch is the one it was armed for: the level index matches, or it
        //    was armed within the last couple of frames, which only a launch
        //    following its own click can be. A stale arm for a different level
        //    satisfies neither and is inert, so a Cat Trap restart cannot
        //    consume it.
        var pending = _pendingSlot;
        if (pending >= 0 && pending < _order.Count)
        {
            var fresh = UnityEngine.Time.frameCount - _pendingFrame <= 2;
            if (_order[pending] == target || fresh)
            {
                _pendingSlot = -1;                   // one launch, one use
                return pending;
            }
        }

        // 2. A relaunch of the level already running - a Cat Trap reset, a
        //    retry, a restart from the pause menu. It must keep the seed it
        //    already had, and it must NOT consume an arm meant for the next
        //    puzzle.
        var current = Checks.CurrentSlot;
        if (current >= 0 && current < _order.Count && _order[current] == target)
            return current;

        // 3. Anything else launching a level the run does contain: the earliest
        //    open slot for it with work left, so a repeated level lands on the
        //    instance the player still has to play.
        for (int slot = 0; slot < _order.Count; slot++)
        {
            if (_order[slot] != target) continue;
            if (!_state.IsOpen(slot)) continue;
            if (!HasWorkLeft(slot)) continue;
            return slot;
        }

        // 4. In the run but already finished. Replaying it should replay the
        //    layout it was played on, not a fresh one.
        for (int slot = 0; slot < _order.Count; slot++)
        {
            if (_order[slot] == target) return slot;
        }

        return -1;
    }

    /// <summary>
    /// Whether a level builds itself from a seed, and so comes up empty without
    /// one. Read from the interface rather than the slot table, because this is
    /// asked about levels that are NOT in the run.
    /// </summary>
    private static bool IsGenerator(LevelManager? manager, int levelIndex)
    {
        try
        {
            var li = manager?.GetLevelInterface(levelIndex);
            return li != null && (li.IsRandomizable || li.IsDailyTidy);
        }
        catch
        {
            return false;
        }
    }

}
