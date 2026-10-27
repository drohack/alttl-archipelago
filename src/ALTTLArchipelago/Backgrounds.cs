using System;
using System.Collections.Generic;
using ALTTLArchipelago.Core;
using UnityEngine;

namespace ALTTLArchipelago;

/// <summary>
/// What a Background Change Trap does: recolour the backdrops.
///
/// The Background Change Trap recolours all three backdrops the player ever
/// looks at: the puzzle, the pause screen and the level select track. One
/// item for all three screens.
///
/// A TRAP because a backdrop drawn from the game's palette can land close to
/// the colour of the pieces in front of it - Legible below fights that where
/// it can, and where it cannot the puzzle gets harder to read, which is part
/// of the trap.
///
/// THE COLOUR IS A FUNCTION OF THE COUNT, not a reaction to an arrival, and
/// that is the whole design. Archipelago replays the entire item list on every
/// connect, so a handler that stepped the palette forward when an item landed
/// would step it forward again on every login, and the player would find a
/// different colour every time they started the game. Indexing by how many
/// have arrived makes a replay land exactly where it already was.
/// </summary>
internal static class Backgrounds
{
    /// <summary>
    /// The game's own background colours, read once.
    ///
    /// Using the shipped palette rather than inventing colours means a
    /// recoloured puzzle still looks like the game drew it - these are the
    /// exact values the levels themselves are authored against.
    /// </summary>
    private static Color[]? _palette;

    private static Color[] Palette()
    {
        if (_palette != null) return _palette;

        try
        {
            foreach (var obj in UnityEngine.Object.FindObjectsOfTypeAll(
                         Il2CppInterop.Runtime.Il2CppType.Of<ColorSchemesData>()))
            {
                var data = obj == null ? null : obj.TryCast<ColorSchemesData>();
                if (data == null) continue;

                // levelColorSchemes rather than the BackgroundColors property
                // that wraps it - one layer fewer, and BackgroundColors is
                // recomputed on every access. Both work.
                var schemes = data.levelColorSchemes;
                if (schemes == null || schemes.Length == 0) continue;

                var built = new Color[schemes.Length];
                for (int i = 0; i < schemes.Length; i++)
                {
                    var scheme = schemes[i];
                    if (scheme != null) built[i] = scheme.backgroundColor;
                }
                _palette = built;

                Plugin.Logger.LogInfo($"backgrounds: palette of {built.Length} colours");
                return _palette;
            }
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"backgrounds: could not read the palette: {e.Message}");
        }

        // Empty rather than null, so every caller below is a no-op instead of
        // a special case. A run with no palette simply keeps stock colours.
        _palette = Array.Empty<Color>();
        return _palette;
    }


    /// <summary>
    /// The colour for a given number of received items, or null for none held.
    ///
    /// Wraps with a modulo rather than clamping at the end of the palette: a
    /// long run can hold more of these than the game has colours, and stopping
    /// on the last one would make every item after it do nothing.
    /// </summary>
    private static Color? ColourFor(int count)
    {
        if (count <= 0) return null;

        var palette = Palette();
        if (palette.Length == 0) return null;

        // count - 1 so the FIRST item lands on palette[0]. Off by one here is
        // invisible in testing and means the first background item you are
        // ever sent skips a colour.
        return palette[(count - 1) % palette.Length];
    }


    /// <summary>
    /// The colour chosen for the level currently on screen, and which level it
    /// was chosen for. Recomputed when either changes, because reading every
    /// renderer in the puzzle is not something to do on the frame path.
    /// </summary>
    private static string? _chosenFor;
    private static int _chosenCount = -1;
    private static Color? _chosen;

    /// <summary>
    /// How far apart two colours have to be before a piece is legible against
    /// the backdrop. Weighted towards green because eyes are.
    ///
    /// This is a threshold on the same scale as Distance below, whose maximum
    /// is 3 for black against white. 0.34 rejects a near-match and a little
    /// more; it is deliberately not aggressive, since refusing too much just
    /// pushes every level onto the same few palette entries.
    /// </summary>
    private const float MinContrast = 0.34f;

    /// <summary>
    /// Perceptual-ish distance between two colours: plain Euclidean RGB reads
    /// green as no more important than blue, which it very much is.
    /// </summary>
    private static float Distance(Color a, Color b)
    {
        var dr = a.r - b.r;
        var dg = a.g - b.g;
        var db = a.b - b.b;
        return Mathf.Sqrt(2f * dr * dr + 4f * dg * dg + 3f * db * db);
    }

    /// <summary>
    /// The colours the puzzle's pieces are actually drawn in.
    ///
    /// Read off the renderers rather than any colour table, because what
    /// matters is what is on screen. Capped: a big level has hundreds of
    /// objects and the answer stops changing long before that.
    /// </summary>
    private static List<Color> PieceColours(LevelInterface li)
    {
        var found = new List<Color>();
        try
        {
            var level = li.Level;
            var controllers = level?.objectControllers;
            if (controllers == null) return found;

            // Reached through objectControllers rather than the whole Level,
            // so only the pieces' own renderers are read.
            for (int i = 0; i < controllers.Count && found.Count < 200; i++)
            {
                var oc = controllers[i];
                var go = oc == null ? null : oc.gameObject;
                if (go == null) continue;

                foreach (var sr in go.GetComponentsInChildren<SpriteRenderer>(false))
                {
                    if (sr == null) continue;
                    found.Add(sr.color);
                    if (found.Count >= 200) break;
                }
            }
        }
        catch
        {
            // Cosmetic. An unreadable level simply gets the unadjusted colour.
        }
        return found;
    }

    /// <summary>
    /// Step past a palette entry the pieces would vanish into.
    ///
    /// Why: ColourFor takes backgroundColor OUT of one of the
    /// game's LevelColorSchemes and applies it to a level the scheme was never
    /// paired with. The game's own schemes keep a background away from the
    /// colours of the pieces in front of it; indexing the palette by a received
    /// -item count throws that pairing away, and a piece whose art has no
    /// outline then disappears into the backdrop completely.
    ///
    /// Rather than invent a colour, this walks the palette from the entry the
    /// count picked and takes the first that clears every piece on screen. A
    /// full lap without a winner keeps the original: the count's own colour,
    /// though a piece may vanish into it, beats no background item working at
    /// all, and that case is worth a log
    /// line because it means the palette and the level really do clash.
    /// </summary>
    private static Color Legible(Color wanted, LevelInterface li, int count)
    {
        var palette = Palette();
        if (palette.Length == 0) return wanted;

        var pieces = PieceColours(li);
        if (pieces.Count == 0) return wanted;

        for (int step = 0; step < palette.Length; step++)
        {
            var candidate = palette[(count - 1 + step) % palette.Length];

            var worst = float.MaxValue;
            foreach (var piece in pieces)
            {
                // Something almost transparent is not what anyone is looking
                // at, and letting it veto a colour rejects nearly everything.
                if (piece.a < 0.2f) continue;
                var d = Distance(candidate, piece);
                if (d < worst) worst = d;
            }

            if (worst >= MinContrast)
            {
                if (step > 0)
                {
                    Plugin.Logger.LogInfo(
                        $"backgrounds: skipped {step} palette colour(s) the pieces "
                        + "would have vanished into");
                }
                return candidate;
            }
        }

        Plugin.Logger.LogWarning(
            "backgrounds: no palette colour clears this level's pieces, keeping the first");
        return wanted;
    }

    /// <summary>
    /// The trap count every backdrop is drawn from: the traps received since
    /// the last Background Reset Token (Core BackgroundResets). 0 means the
    /// game's own colours.
    /// </summary>
    internal static int EffectiveTraps
        => BackgroundResets.EffectiveTraps(Inventory.BackgroundTraps, RunState.BackgroundResetAt);

    /// <summary>Background Reset Tokens held and unspent.</summary>
    internal static int ResetsAvailable
        => BackgroundResets.Available(Inventory.BackgroundResetsHeld, RunState.BackgroundResetsUsed);

    /// <summary>What the puzzle backdrop should be, or null to leave it alone.</summary>
    private static Color? ForLevel()
    {
        var count = EffectiveTraps;
        var wanted = ColourFor(count);
        if (wanted == null) return null;

        var li = GameManager.Instance?.levelManager?.ActiveLevelInterface;
        if (li == null) return wanted;

        // Cached per (level, count): Tick asks every frame, and scanning the
        // renderers that often would be a real cost for a cosmetic.
        var id = li.LevelId;
        if (_chosen != null && _chosenCount == count && _chosenFor == id) return _chosen;

        _chosenFor = id;
        _chosenCount = count;
        _chosen = Legible(wanted.Value, li, count);
        return _chosen;
    }

    /// <summary>What the pause screen should be, or null to leave it alone.</summary>
    internal static Color? ForMenu() => ColourFor(EffectiveTraps);


    /// <summary>
    /// Each level's own colours and the colour last written over them, keyed
    /// by the LevelInterface. ApplyToLevel writes into the level's
    /// LevelInterface and Level and nothing else remembers what was there, so
    /// without this a Background Reset Token could stop the painting but not
    /// undo it.
    ///
    /// THE WRITTEN COLOUR IS KEPT TOO, so a colour the game writes over ours
    /// later (a level resetting its own backdrop) is taken as the level's own
    /// rather than overwritten with an older one at the reset.
    /// </summary>
    private sealed class LevelColours
    {
        internal LevelInterface Face = null!;
        internal Color Own, LevelOwn, Written;
    }

    private static readonly Dictionary<IntPtr, LevelColours> _levelOwn = new();

    /// <summary>Each pause-screen Background's own colour, taken before the first tint.</summary>
    private static readonly Dictionary<IntPtr, (UnityEngine.UI.Image Image, Color Own)>
        _menuOwn = new();

    /// <summary>Called by Navigation.TintMenuBackground just before it recolours an image.</summary>
    internal static void RememberMenuImage(UnityEngine.UI.Image image)
    {
        if (image == null) return;
        if (!_menuOwn.ContainsKey(image.Pointer)) _menuOwn[image.Pointer] = (image, image.color);
    }

    /// <summary>
    /// Put every backdrop back to the game's own colour: each level this
    /// painted, the camera, each pause-screen Background and the level
    /// select's sections. Called when a Background Reset Token is spent and
    /// when a run ends, so an ordinary game afterwards draws its own colours.
    /// </summary>
    internal static void RestoreOwnColours()
    {
        foreach (var colours in _levelOwn.Values)
        {
            try
            {
                var face = colours.Face;
                if (face == null) continue;
                // Only where our colour is still there: one the game has
                // written since is its own already.
                if (face.BackgroundColor == colours.Written) face.BackgroundColor = colours.Own;
                var level = face.Level;
                if (level != null && level.backgroundColor == colours.Written)
                    level.backgroundColor = colours.LevelOwn;
            }
            catch
            {
                // Gone with its level: nothing left to put back.
            }
        }
        _levelOwn.Clear();

        foreach (var (image, own) in _menuOwn.Values)
        {
            try
            {
                if (image != null) image.color = own;
            }
            catch
            {
                // Rebuilt by the menu since; it comes back in its own colour.
            }
        }
        _menuOwn.Clear();

        // Tick stops painting at a count of 0 but does not undo the last
        // write, so the camera is given the level's own colour once, here -
        // ActiveBackgroundColor, the one the game paints from. It is NOT the
        // BackgroundColor field: on Microscope (DevTools watch) the field
        // holds the prefab's 0.208,0.247,0.282 while Active and the camera
        // hold the randomized scheme's colour, which varies by seed (seed
        // 12345 gave 0.710,0.741,0.537).
        try
        {
            var li = GameManager.Instance?.levelManager?.ActiveLevelInterface;
            var cam = Camera.main;
            if (li != null && cam != null) cam.backgroundColor = li.ActiveBackgroundColor;
        }
        catch
        {
            // Cosmetic; the next level load paints the camera anyway.
        }

        _chosen = null;
        _chosenFor = null;
        _chosenCount = -1;
        Track.RepaintSections();
    }


    /// <summary>
    /// Paint the level.
    ///
    /// Called from Checks.EnterSlot and from Inventory.Apply, NOT from a
    /// postfix on LevelManager.StartLevel: the level's own setup runs after
    /// StartLevel returns and writes the camera from its own colour,
    /// overwriting ours.
    ///
    /// Written at level start and on every inventory recount, not polled per
    /// frame: the game sets these two fields when a level loads. The camera,
    /// which the game repaints later, is held by Tick.
    /// </summary>
    internal static void ApplyToLevel()
    {
        try
        {
            if (!Track.Active) return;

            var wanted = ForLevel();
            if (wanted == null) return;

            var li = GameManager.Instance?.levelManager?.ActiveLevelInterface;
            if (li == null) return;

            var level0 = li.Level;
            if (!_levelOwn.TryGetValue(li.Pointer, out var colours))
            {
                colours = new LevelColours
                {
                    Face = li,
                    Own = li.BackgroundColor,
                    LevelOwn = level0 != null ? level0.backgroundColor : li.BackgroundColor,
                };
                _levelOwn[li.Pointer] = colours;
            }
            else
            {
                // Changed since our last write: the game set it (a generator
                // randomizing), so that is the level's own now.
                if (li.BackgroundColor != colours.Written) colours.Own = li.BackgroundColor;
                if (level0 != null && level0.backgroundColor != colours.Written)
                    colours.LevelOwn = level0.backgroundColor;
            }
            colours.Written = wanted.Value;

            li.BackgroundColor = wanted.Value;

            var level = li.Level;
            if (level != null) level.backgroundColor = wanted.Value;
        }
        catch (Exception e)
        {
            // Cosmetic. Never let a colour stop a puzzle loading.
            Plugin.Logger.LogWarning($"backgrounds: level recolour failed: {e.Message}");
        }
    }


    /// <summary>
    /// Hold the backdrop at the colour the player has earned.
    ///
    /// A per-frame check rather than a one-shot write. After ApplyToLevel,
    /// LevelInterface.BackgroundColor reads back correctly while
    /// Camera.main.backgroundColor - the thing that actually renders - still
    /// holds the level's own colour: the game paints the camera later in
    /// level setup, and outlasting it is a better bet than chasing the exact
    /// moment.
    ///
    /// The cost is one Color comparison per frame, and only while a run is on
    /// and the player holds a Background Change Trap. The write happens on the
    /// handful of frames where the game has just overwritten us.
    ///
    /// EXCEPT WHILE THE GAME IS TRANSITIONING. A transition ANIMATES the
    /// backdrop, writing a new colour every frame, and a per-frame write of
    /// our own on top of that shows as a flicker. The colour the game is
    /// animating towards is about to be overwritten anyway, so one write after
    /// the transition ends is enough.
    ///
    /// NOT REPLACEABLE BY AN EVENT: on some levels (TupperwareTower once
    /// solved) the game writes the camera itself every frame for the rest of
    /// the level. Holding the colour there takes a write per frame, so
    /// LevelTransitionInComplete alone would lose it.
    /// </summary>
    internal static void Tick()
    {
        try
        {
            if (!Track.Active) return;

            var active = GameManager.Instance?.levelManager?.ActiveLevelInterface;
            if (active != null && (active.IsTransitioning || !active.LevelIsLoaded))
            {
                return;
            }

            // The credits paint their own camera as they roll, so holding a
            // trap's colour there would be a write a frame. They are the run's
            // ending, not a puzzle, so they keep the game's colours.
            if (active != null && active.IsCredits) return;

            var wanted = ForLevel();
            if (wanted == null) return;

            var cam = Camera.main;
            if (cam == null) return;
            if (cam.backgroundColor == wanted.Value) return;

            cam.backgroundColor = wanted.Value;
            CountWrite();
        }
        catch
        {
            // Cosmetic, and on the frame path. Silence is right here: a
            // warning per frame would bury the log.
        }
    }

    private static int _writes;
    private static float _writesReportedAt;

    /// <summary>
    /// Say how often this is actually writing, at most once a second.
    ///
    /// The per-frame poll is only defensible if it is quiet once a level has
    /// settled - one or two writes as the level finishes painting itself, and
    /// then nothing. This count shows whether it is.
    ///
    /// A count per second rather than a line per write: if this ever IS
    /// fighting something, a line per write is sixty a second and the log
    /// becomes useless exactly when it matters most.
    /// </summary>
    private static void CountWrite()
    {
        _writes++;
        var now = Time.unscaledTime;
        if (now - _writesReportedAt < 1f) return;
        _writesReportedAt = now;
        Plugin.Logger.LogInfo($"backgrounds: repainted the camera {_writes} time(s)");
        _writes = 0;
    }



}
