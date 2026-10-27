using System;
using ALTTLArchipelago.Core;
using TMPro;
using UnityEngine;

namespace ALTTLArchipelago;

/// <summary>
/// Blanking the game's "Chapter N" line during a run.
///
/// A run has packs, not chapters, so the vanilla subtitle is actively wrong
/// while one is up. Ticked from LateUpdate rather than Update - see
/// Plugin.LateUpdate.
/// </summary>
internal static partial class Badges
{
    private static float _sinceSubtitle;

    /// <summary>
    /// Blank the level select's "Chapter N" line while a run is on.
    ///
    /// The game writes that subtitle from the section index, and it only
    /// has names for the five chapters it shipped with. A run has as many
    /// sections as it has blocks, plus the finale - fifteen at the default - so past the
    /// fifth the line has nothing to say and the heading reads differently
    /// from every one before it.
    ///
    /// Blanked rather than renumbered, because the run's own name for the
    /// section is already on screen directly underneath - "Opening",
    /// "Pack 3", "The End" - and a chapter number above a pack name is two
    /// different countings of the same thing. What is left is the dash, the
    /// star icon, the section's own star count and the info button: a line of
    /// the same shape under every section, with nothing chapter-specific.
    ///
    /// Run every frame, and only while a run is up: the game rewrites this
    /// label whenever the section changes, and the archive and daily menus
    /// use the same header with chapter names that are theirs to keep.
    /// </summary>
    internal static void TickChapterSubtitle()
    {
        if (!Track.Active) return;

        try
        {
            // EVERY FRAME, not on a poll. The game rewrites the subtitle as
            // each section scrolls under the header, so a poll would leave
            // the old chapter name on screen until its next tick. There is
            // nothing to poll FOR here; the label either has text or it does
            // not.
            //
            // The search is what costs, so only that is throttled: the label
            // is remembered, and looked for again only when the reference
            // has gone - which happens when the menu is rebuilt.
            if (_subtitle == null)
            {
                _sinceSubtitle += Time.unscaledDeltaTime;
                if (_sinceSubtitle < 0.5f) return;
                _sinceSubtitle = 0f;

                var select = Track.CampaignSelect();
                if (select == null || !select.gameObject.activeInHierarchy) return;

                var found = FindDeep(select.transform, "Subtitle");
                _subtitle = found == null
                    ? null
                    : found.GetComponent<TextMeshProUGUI>();
                if (_subtitle == null) return;
            }

            // Text AND the renderer. Clearing the text alone still leaves a
            // live label for the game to write into; turning the renderer off
            // means that even if something sets the text between this and the
            // draw, there is nothing on screen to see. Both, because the two
            // failures are different: the text is what the game keeps putting
            // back, the renderer is what would show it.
            if (!string.IsNullOrEmpty(Str(() => _subtitle.text))) _subtitle.text = "";
            if (_subtitle.enabled) _subtitle.enabled = false;
        }
        catch (Exception e)
        {
            _subtitle = null;
            Plugin.Logger.LogWarning($"badges: could not blank the subtitle: {e.Message}");
        }
    }

    private static TextMeshProUGUI? _subtitle;

    /// <summary>
    /// First descendant with this name: each node's direct children are
    /// checked before any of their subtrees.
    /// </summary>
    private static Transform? FindDeep(Transform root, string name)
    {
        for (int i = 0; i < root.childCount; i++)
        {
            var child = root.GetChild(i);
            if (child == null) continue;
            if (string.Equals(child.name, name, StringComparison.Ordinal)) return child;
        }
        for (int i = 0; i < root.childCount; i++)
        {
            var child = root.GetChild(i);
            if (child == null) continue;
            var found = FindDeep(child, name);
            if (found != null) return found;
        }
        return null;
    }
}
