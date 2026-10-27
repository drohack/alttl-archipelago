using System;
using HarmonyLib;
using UnityEngine;
using ALTTLModKit;

namespace ALTTLArchipelago;

/// <summary>
/// The game's hint notepad, gated on holding a Hint Page.
///
/// A puzzle's hint is normally free: open the notepad, scrub the scribble off
/// with the eraser, read it. In a randomizer that is the single largest thing
/// the player can help themselves to, so here a page costs an item.
///
/// The gate deliberately does NOT refuse to open the notepad. A player who
/// holds none can still see that a hint exists and how many pages it runs to -
/// they simply cannot erase it. Knowing that help exists is not the reward;
/// reading it is.
///
/// A LEVEL IS NOT A PAGE. The notepad is an array of HintPage objects, each
/// with its own erasable surface: most levels hold one page and some up to
/// five (levels.json hintImages). One item opens one page, and page two of
/// a level costs a second.
///
/// Nearly every level has at least one (DLC2 Ghost Cat has none), generator
/// puzzles included, although LevelInterface.HintImages reports zero for six
/// of them (Procedural Grid Puzzle and the five "(Randomized)" levels) - those
/// answer GetRandomizerHints() instead. See PagesHere.
/// </summary>
internal static class Hints
{
    /// <summary>How many are held and unspent.</summary>
    internal static int Available
        => Math.Max(0, Inventory.HintPagesHeld - RunState.HintPagesOpened);


    /// <summary>
    /// The key a page is remembered under, or null if there is no run or the
    /// page cannot be identified.
    ///
    /// Keyed on the SLOT rather than the level: a generator can be drawn
    /// several times into one run, and each of those instances has its own
    /// notepad that must be paid for separately.
    /// </summary>
    private static string? KeyFor(int pageIndex)
    {
        var slot = Checks.CurrentSlot;
        if (slot < 0 || pageIndex < 0) return null;
        return $"{slot}:{pageIndex}";
    }


    /// <summary>
    /// Refuse to wipe a page nobody has paid for.
    ///
    /// This prefixes the game's own CanBeWiped rather than a button or the
    /// eraser, because CanBeWiped is what the wipe path actually consults -
    /// every route to erasing a surface passes through it. Patching a menu
    /// control instead would leave the drag-eraser working.
    ///
    /// It runs on EVERY cleanable surface, not just hint pages: the same class
    /// backs the cleaning puzzles in the game proper. Anything that is not a
    /// hint page is passed straight through untouched - see the negative
    /// index from GetHintPageIndexFromSurface (PageIndexOf), which is the
    /// discriminator.
    /// </summary>
    [HarmonyPatch(typeof(CleanableSurface), nameof(CleanableSurface.CanBeWiped),
                  MethodType.Getter)]
    [HarmonyPrefix]
    private static bool BeforeCanBeWiped(CleanableSurface __instance, ref bool __result)
    {
        // RE-ENTRANCY GUARD. Anything this prefix asks a CleanableSurface may
        // consult CanBeWiped (IsBeingWiped does), so the gate can call itself.
        // That does not throw: it recurses until the stack is gone and the
        // process dies instantly, with no managed exception and nothing in any
        // log - the game simply vanishes. One bool is a cheap price for never
        // meeting it.
        if (_inGate) return true;
        _inGate = true;
        try
        {
            if (!Track.Active) return true;          // not a run; vanilla rules
            if (__instance == null) return true;

            // NOT guarded on IsCleaned, despite how much it looks like the
            // right question. Measured: IsCleaned reads true on the inactive
            // pool pages and on a page read before the hint manager exists,
            // but false on the page on screen once the notepad is open, so it
            // does not say whether a page was already wiped. The property
            // evidently answers something else - most likely it reads through
            // SurfaceDetails, which is not populated until the surface
            // registers with the manager.
            //
            // Not needing it costs nothing: a page already paid for is caught
            // by the RunState key below, which is durable across sessions
            // rather than merely across a notepad opening.

            var page = PageIndexOf(__instance);
            if (page < 0) return true;               // not a hint page at all

            // Only the page actually on screen. The menu keeps a FIXED POOL of
            // eight HintPage objects and reuses them, so a one-page level
            // still has seven more sitting inactive behind it - measured, not
            // assumed. Without this, anything that touches those surfaces
            // could charge for all eight, and a player holding eight Hint
            // Pages would lose the lot opening a notepad with one page in it.
            if (!IsShowing(page)) return true;

            var key = KeyFor(page);
            if (key == null) return true;            // cannot identify it; allow

            // Already paid for. Re-reading a hint you own is free, forever.
            if (RunState.IsHintPageOpen(key)) return true;

            // LOOKING IS FREE; ERASING COSTS - and the split between those two
            // is why nothing is charged here.
            //
            // This getter is the game's "may this be wiped", and it is asked
            // from the moment the notepad opens, not only while the eraser
            // moves. Charging here would bill the player for merely opening the
            // notepad to see whether a hint exists: they could not check and
            // back out. IsBeingWiped is no better a trigger - it is never true
            // at poll time, so gating on it would charge and refuse nothing.
            //
            // So this half only ever says NO, and only when the player has
            // nothing to spend. The charge itself lands in AfterHintTaken
            // below, on the game's own event for a hint actually being read.
            if (Available > 0) return true;

            Refuse();
            __result = false;
            return false;
        }
        catch (Exception e)
        {
            // Fail open, for the same reason Skips does: a player who cannot
            // read a hint they paid for is worse off than one who read a hint
            // they had not earned. This getter is also on the wipe path of
            // ordinary cleaning puzzles, so a throw here must never be able to
            // make a normal puzzle unsolvable.
            Plugin.Logger.LogWarning($"hint: gate failed, allowing: {e.Message}");
            return true;
        }
        finally
        {
            _inGate = false;
        }
    }

    [ThreadStatic]
    private static bool _inGate;


    /// <summary>
    /// Which hint page this surface belongs to, or -1 if it is not one.
    ///
    /// The game already has to answer this - a scrub arrives as a surface and
    /// the menu needs the page index - so GetHintPageIndexFromSurface is asked
    /// rather than the array being walked here.
    /// </summary>
    private static int PageIndexOf(CleanableSurface surface)
    {
        // The == null is Unity's overload, so it is also true for a destroyed
        // object whose managed wrapper still exists - which is what a torn
        // down menu leaves behind.
        if (surface == null || _menu == null) return -1;
        return _menu.GetHintPageIndexFromSurface(surface);
    }


    /// <summary>Remember the HintManager for LowerTakenThreshold.</summary>
    [HarmonyPatch(typeof(HintManager), nameof(HintManager.Start))]
    [HarmonyPostfix]
    private static void AfterHintManagerStart(HintManager __instance)
    {
        // Only remembered here, never changed here. Start runs once, when the
        // manager first goes active (it sits inactive until a notepad wants
        // it), and nothing ties that to a run being on. The value is applied
        // from LevelStarted instead, which runs per level with a run known to
        // be on.
        _manager = __instance;
    }

    private static HintManager? _manager;


    /// <summary>
    /// Make the game count a hint as taken sooner.
    ///
    /// The charge rides on the game's own HintTaken event, which fires once
    /// the scribble is cleaned past HintManager.hintUsedAtNormal. At the stock
    /// value that is a couple of seconds of scrubbing before anything
    /// acknowledges you, which is confusing because nothing on screen moves
    /// while the game makes up its mind.
    ///
    /// Lowered rather than removed. At zero the merest brush of the eraser
    /// would spend a page, which is the opposite trap: you could lose one by
    /// putting the cursor down in the wrong place.
    /// </summary>
    private static void LowerTakenThreshold()
    {
        try
        {
            // The Start postfix (AfterHintManagerStart) has not run by the
            // first level - the manager sits inactive until a notepad wants
            // it - so it is looked up here as well. Once per level at worst,
            // and only until one is found.
            if (_manager == null)
            {
                // FindObjectsOfTypeAll, not FindObjectOfType: the latter sees
                // only objects active in the hierarchy, and the hint manager
                // sits inactive until a notepad wants it.
                foreach (var obj in Resources.FindObjectsOfTypeAll(
                             Il2CppInterop.Runtime.Il2CppType.Of<HintManager>()))
                {
                    _manager = obj == null ? null : obj.TryCast<HintManager>();
                    if (_manager != null) break;
                }
                if (_manager == null) return;
                Plugin.Logger.LogInfo("hint: found the HintManager by search");
            }

            var was = _manager.hintUsedAtNormal;
            if (was <= TakenAt) return;             // already at least as eager

            _manager.hintUsedAtNormal = TakenAt;
            Plugin.Logger.LogInfo($"hint: taken-threshold {was} -> {TakenAt}");
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"hint: could not lower the threshold: {e.Message}");
        }
    }

    /// <summary>
    /// How much of the scribble must be gone before the hint counts as taken,
    /// as a fraction. The dial to turn if the delay still reads wrong.
    /// </summary>
    private const float TakenAt = 0.05f;


    /// <summary>
    /// Charge for the page the player actually read.
    ///
    /// The game raises this once a hint has genuinely been uncovered - past
    /// HintManager's own hintUsedAtNormal threshold - which makes it the only
    /// honest moment to take payment. Opening the notepad and closing it again
    /// never reaches here, so looking really is free.
    /// </summary>
    [HarmonyPatch(typeof(LevelInterface), nameof(LevelInterface.HintTaken))]
    [HarmonyPostfix]
    private static void AfterHintTaken()
    {
        try
        {
            if (!Track.Active || _menu == null) return;

            var key = KeyFor(_menu.m_currentHintIndex);
            if (key == null) return;
            if (!RunState.OpenHintPage(key)) return;   // already paid for

            Plugin.Logger.LogInfo($"hint: page {key} read, {Available} left");
            Toasts.Show($"Hint Page used - {Available} left", Toasts.Notice);

            // The page the player is looking at has just changed state, so the
            // note on it is now wrong.
            RefreshNote();
        }
        catch (Exception e)
        {
            // Never let bookkeeping break reading a hint the player earned.
            Plugin.Logger.LogWarning($"hint: could not record the page: {e.Message}");
        }
    }


    /// <summary>
    /// Is this the page the notepad is currently turned to?
    /// </summary>
    private static bool IsShowing(int page)
        => _menu != null && _menu.m_currentHintIndex == page;


    /// <summary>
    /// Take a reference to the notepad as the game builds it.
    ///
    /// Deliberately NOT a FindObjectOfType inside the gate. CanBeWiped is
    /// polled while the eraser is dragged, and polled for every cleanable
    /// surface in the scene - the ordinary cleaning puzzles use the same
    /// class - so a scene-wide type search in there would run several times a
    /// frame during the one interaction the player is actively performing.
    ///
    /// Caching the search result is not enough either: while a normal cleaning puzzle is being scrubbed there is
    /// often no hint menu to find, so the cache never fills and every poll
    /// pays for a failing search. Letting the menu hand itself over on
    /// creation costs one assignment and can never miss.
    /// </summary>
    [HarmonyPatch(typeof(HintMenu), nameof(HintMenu.Init))]
    [HarmonyPostfix]
    private static void AfterHintMenuInit(HintMenu __instance)
    {
        _menu = __instance;
        RefreshNote();
    }

    private static HintMenu? _menu;


    /// <summary>
    /// Turning the page changes what the note should say.
    ///
    /// Page two can be unpaid while page one is paid for, so a note written
    /// only when the notepad opens would be wrong the moment the player turns
    /// a page - and it would be wrong in the expensive direction, telling
    /// someone a page is free when scrubbing it will cost them.
    /// </summary>
    [HarmonyPatch(typeof(HintMenu), nameof(HintMenu.SwitchToHint))]
    [HarmonyPostfix]
    private static void AfterSwitchToHint() => RefreshNote();

    /// <summary>
    /// The Hint Page count moved (Inventory). Only a note already drawn is
    /// rewritten, so a page arriving while the notepad is open does not leave
    /// it saying "No Hint Pages" until the page is turned.
    /// </summary>
    internal static void PagesChanged()
    {
        if (_note != null) RefreshNote();
    }


    /// <summary>
    /// Say, on the page itself, what rubbing it out will cost.
    ///
    /// This is the notepad, not the pause menu, and it deliberately does not
    /// use Navigation.Annotate's trick of prefixing an existing label - there
    /// is no label here to prefix, and there is room under the page for one of
    /// our own. ConnectionPane.AddMenuIndicator's caveat about right-aligned
    /// entries in an over-wide rect does not apply.
    /// </summary>
    private static void RefreshNote()
    {
        try
        {
            var label = NoteLabel();
            if (label == null) return;

            label.text = NoteText();
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"hint: could not write the note: {e.Message}");
        }
    }


    /// <summary>
    /// How many hint pages the running puzzle actually has.
    ///
    /// LevelInterface.HintImages is NOT the whole answer. A level with a
    /// LevelRandomizer has a second, separate supply - RandomizerHints, with a
    /// virtual GetRandomizerHints() that Pencils and Books override - and
    /// HintImages reports zero for those. Measured on Pencils (Randomized):
    /// HintImages 0, GetRandomizerHints 2.
    ///
    /// Taking the larger of the two is what makes "no hint" mean it.
    /// </summary>
    internal static int PagesHere()
    {
        try
        {
            var li = GameManager.Instance?.levelManager?.ActiveLevelInterface;
            if (li == null) return 0;

            var pages = li.HintImages == null ? 0 : li.HintImages.Count;

            var level = li.Level;
            if (level != null)
            {
                foreach (var rnd in level.GetComponentsInChildren<LevelRandomizer>(true))
                {
                    if (rnd == null) continue;
                    var from = rnd.GetRandomizerHints();
                    if (from != null && from.Count > pages) pages = from.Count;
                }
            }
            return pages;
        }
        catch
        {
            // A wrong count reads better than a notepad that throws, and
            // erring high means we say a hint exists rather than denying one.
            return 1;
        }
    }


    /// <summary>What the note should say for the page now showing.</summary>
    private static string NoteText()
    {
        if (!Track.Active) return "";

        if (PagesHere() == 0) return "This puzzle has no hint";

        var key = _menu == null ? null : KeyFor(_menu.m_currentHintIndex);
        if (key == null) return "";

        // Coming back to a hint you have already bought: say it will not be
        // charged twice.
        if (RunState.IsHintPageOpen(key))
            return "Already uncovered - reading this again is free";

        var held = Available;
        if (held <= 0) return "No Hint Pages - find one to uncover this hint";

        return $"Rubbing this out uses a Hint Page - you have {held}";
    }


    /// <summary>
    /// The label, made once and parented to the notepad so it moves with it.
    /// </summary>
    private static TMPro.TextMeshProUGUI? NoteLabel()
    {
        if (_note != null) return _note;
        if (_menu == null || _menu.notepad == null) return null;

        // Look for one we already made before making another. The notepad
        // OUTLIVES the level, so clearing the cached reference on a level
        // change (LevelStarted) does not remove the label from the scene;
        // without this lookup each level would stack a new one on top.
        var existing = _menu.notepad.Find(NoteName);
        if (existing != null)
        {
            _note = existing.gameObject.GetComponent<TMPro.TextMeshProUGUI>();
            if (_note != null) return _note;

            // Named right but unusable - drop it rather than stack on it.
            UnityEngine.Object.Destroy(existing.gameObject);
        }

        var go = new GameObject(NoteName);
        go.transform.SetParent(_menu.notepad, false);

        var rect = go.AddComponent<RectTransform>();
        // Pinned under the page, spanning its width: anchored to the bottom
        // edge and pushed clear of it, so a page of any size keeps the note in
        // the same place relative to the paper.
        rect.anchorMin = new Vector2(0f, 0f);
        rect.anchorMax = new Vector2(1f, 0f);
        rect.pivot = new Vector2(0.5f, 1f);
        rect.anchoredPosition = new Vector2(0f, -12f);
        rect.sizeDelta = new Vector2(0f, 48f);

        var text = go.AddComponent<TMPro.TextMeshProUGUI>();
        text.alignment = TMPro.TextAlignmentOptions.Top;
        text.enableWordWrapping = true;
        text.fontSize = 22f;
        text.color = new Color(1f, 1f, 1f, 0.75f);
        text.raycastTarget = false;   // never steal a drag from the eraser

        _note = text;
        return _note;
    }

    private static TMPro.TextMeshProUGUI? _note;

    /// <summary>The label's object name, which is also how it is found again.</summary>
    private const string NoteName = "ArchipelagoHintNote";


    /// <summary>
    /// Say no, but only once per level.
    ///
    /// CanBeWiped is polled while the eraser is dragged, so a toast per call
    /// would be a wall of them. The latch clears whenever a level starts.
    /// </summary>
    private static void Refuse()
    {
        if (_refused) return;
        _refused = true;
        Plugin.Logger.LogInfo("hint: refused, none held");
        Toasts.Show("No Hint Page available - find one to uncover this hint",
                    Toasts.Notice);
    }

    private static bool _refused;

    /// <summary>
    /// Re-arm the refusal toast, lower the taken threshold, and drop the
    /// cached note label. Called when a level starts.
    /// </summary>
    internal static void LevelStarted()
    {
        _refused = false;
        LowerTakenThreshold();

        // Drop the cached label, which is now only a hint that it should be
        // looked up again rather than a claim that it is gone: the notepad
        // (Menus/Hint Menu/Notepad) outlives every level, and NoteLabel finds
        // the existing child by name.
        _note = null;
    }
}
