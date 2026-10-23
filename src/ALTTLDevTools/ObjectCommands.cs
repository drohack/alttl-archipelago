using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using Il2CppInterop.Runtime.InteropTypes;
using UnityEngine;
using static ALTTLDevTools.Helpers;

namespace ALTTLDevTools;

/// <summary>
/// The objects of the running level and what the ability locks did to them:
/// its controllers, what a pointer can reach, what is dimmed and frozen, the
/// drawers, colliders, bounds and layout, object sharing, the cat-event
/// objects, and the two hooks into the Archipelago mod (revoke:, traps:).
///
/// AllObjects is the rule every command here keeps: a controller's FULL
/// object set, not just ManagedObjects. The lock-probe commands (objects:
/// and scrub:, which the round trip drives, and flip:) are in
/// LockProbeCommands.cs.
/// </summary>
public partial class DevToolsBehaviour
{
    /// <summary>
    /// The controllers the RUNNING level has registered.
    ///
    /// Registered, not walked from the prefab: only the registered set raises
    /// GameEvent_ObjectControllerSolved, and the two differ (see DataTable).
    /// </summary>
    private static void ListControllers()
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || level.objectControllers == null)
        {
            DevToolsPlugin.Log.LogWarning("controllers: no level running");
            return;
        }

        var list = level.objectControllers;
        // The Level's instance id answers whether re-entering a puzzle reuses
        // the loaded level (progress kept) or rebuilds it (progress lost).
        DevToolsPlugin.Log.LogInfo(
            $"controllers: {list.Count} registered on {Str(() => li!.LevelId)}"
            + $" levelInstance={Str(() => level.GetInstanceID().ToString())}"
            + $" solvedNow={Str(() => level.numSolutions.ToString())}");
        for (int i = 0; i < list.Count; i++)
        {
            var oc = list[i];
            if (oc == null) continue;
            DevToolsPlugin.Log.LogInfo(
                $"  [{i}] {Str(() => oc.gameObject.name)}"
                + $" type={Str(() => oc.GetIl2CppType().Name)}"
                + $" solved={Str(() => oc.IsSolved.ToString())}");
        }
    }

    /// <summary>
    /// Every Indexables controller of the running level: each solution's
    /// target index per object (or its index order, under matchOrder), and
    /// each object's current index and LockIndex - what the group is solved
    /// by, for telling a player what to set (Nanopets' pets).
    /// </summary>
    private static void ListIndexables()
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || level.objectControllers == null)
        {
            DevToolsPlugin.Log.LogWarning("indexables: no level running");
            return;
        }

        int found = 0;
        var list = level.objectControllers;
        for (int i = 0; i < list.Count; i++)
        {
            var ix = list[i] == null ? null : list[i].TryCast<Indexables>();
            if (ix == null) continue;
            found++;
            DevToolsPlugin.Log.LogInfo(
                $"indexables: [{i}] {Str(() => ix.gameObject.name)}"
                + $" solved={Str(() => ix.IsSolved.ToString())}"
                + $" solutions={Str(() => ix.solutions.Count.ToString())}");

            var solutions = ix.solutions;
            for (int s = 0; solutions != null && s < solutions.Count; s++)
            {
                var sol = solutions[s];
                if (sol == null) continue;
                var wants = new List<string>();
                var targets = sol.Solutions;
                for (int w = 0; targets != null && w < targets.Count; w++)
                {
                    var want = targets[w];
                    wants.Add($"{Str(() => IndexOwner(want.IndexedAttribute))}"
                        + $"={Str(() => want.Index.ToString())}");
                }
                var order = new List<string>();
                var indexes = sol.m_indexesOrder;
                for (int o = 0; indexes != null && o < indexes.Length; o++)
                    order.Add(indexes[o].ToString());
                DevToolsPlugin.Log.LogInfo(
                    $"  solution [{s}] {Str(() => sol.gameObject.name)}"
                    + $" matchOrder={Str(() => sol.matchOrder.ToString())}"
                    + $" acceptReverse={Str(() => sol.acceptReverse.ToString())}"
                    + $" order=[{string.Join(",", order)}]: {string.Join(", ", wants)}");
            }

            var all = ix.AllIndexes;
            for (int a = 0; all != null && a < all.Count; a++)
            {
                var attr = all[a];
                DevToolsPlugin.Log.LogInfo(
                    $"  object {Str(() => IndexOwner(attr))}"
                    + $" index={Str(() => attr.CurrentIndex.ToString())}"
                    + $" of {Str(() => attr.NumIndexes.ToString())}"
                    + $" lockIndex={Str(() => attr.LockIndex.ToString())}");
            }
        }
        if (found == 0) DevToolsPlugin.Log.LogInfo("indexables: none in this level");
    }

    private static string IndexOwner(IndexedAttribute attr)
        => attr.attachedObject != null ? attr.attachedObject.gameObject.name : attr.gameObject.name;

    /// <summary>
    /// What the ability locks have actually done to this level's objects.
    ///
    /// WHY THIS IS NOT `controllers`. That command reports each controller's
    /// class and solved flag, which is enough to GUESS at gating by mapping the
    /// class through the ability table - and a harness that guesses that way is
    /// re-deriving the answer from the same table it is supposed to be
    /// auditing. It would agree with a wrong table every time.
    ///
    /// This reports what is on the screen instead. The randomizer's dimmer
    /// gates a puzzle by calling SetInteractable(false) / SetPreventSelection
    /// (true) on the LevelObjects a controller manages; those are the game's
    /// own properties, so reading them back says what the PLAYER can touch,
    /// whatever any table claims.
    ///
    /// DevTools has no compile-time reference to the randomizer (see
    /// Helpers.ModMethod), and this method does not call it either: it reads
    /// game state that happens to be what the mod wrote.
    ///
    /// THE OTHER REASON THIS EXISTS: the mod's own "abilities: N locked" log
    /// line is emitted only when the summary CHANGES on a lock pass, and not at
    /// all when locks are off or no run is connected. Absence of that line
    /// means four different things, and an incremental log reader races it.
    /// This is asked for on demand and answers about right now.
    /// </summary>
    private static void ReportLocks()
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || level.objectControllers == null)
        {
            DevToolsPlugin.Log.LogWarning("locks: no level running");
            return;
        }

        var list = level.objectControllers;
        var totalObjects = 0;
        var totalBlocked = 0;
        var totalDimmed = 0;

        // WHICH OBJECTS TWO CONTROLLERS BOTH CLAIM. The randomizer's dimmer
        // merges per object and lets UNLOCKED WIN, so an object held by a
        // locked controller and an open one is left fully playable. A
        // controller can therefore declare an ability and gate nothing at all,
        // which is the difference between what a level's table says it needs
        // and what it actually needs. Counting the overlap is what makes that
        // difference visible instead of looking like a broken lock.
        var owners = new Dictionary<int, int>();
        for (int i = 0; i < list.Count; i++)
        {
            var oc = list[i];
            if (oc == null) continue;
            var managed = AllObjects(oc);
            for (int j = 0; j < (managed == null ? 0 : managed.Count); j++)
            {
                var obj = managed![j];
                if (obj == null) continue;
                try
                {
                    var id = obj.GetInstanceID();
                    owners[id] = owners.TryGetValue(id, out var n) ? n + 1 : 1;
                }
                catch { }
            }
        }

        var lines = new List<string>();
        for (int i = 0; i < list.Count; i++)
        {
            var oc = list[i];
            if (oc == null) continue;

            var objects = 0;
            var blocked = 0;
            var dimmed = 0;
            var shared = 0;
            var norenderer = 0;
            var managed = AllObjects(oc);
            for (int j = 0; j < managed.Count; j++)
            {
                var obj = managed![j];
                if (obj == null) continue;
                objects++;
                try
                {
                    // TWO DIFFERENT QUESTIONS.
                    //
                    // `blocked` is "the player cannot touch this", which the
                    // GAME also causes on its own: plain Draggables objects
                    // inside a closed drawer read non-interactive with no
                    // ability lock anywhere near them.
                    //
                    // `dimmed` is the randomizer's own signature: it repaints a
                    // locked object's renderer to a specific grey. Nothing else
                    // writes that exact colour, so this is the count that
                    // answers "did the ability lock do this".
                    if (!obj.Interactable || obj.PreventSelection) blocked++;
                    if (IsDimmed(obj)) dimmed++;
                    // NOTHING TO TINT. An object with no SpriteRenderer on it
                    // or its subrenderers cannot be greyed however correctly it
                    // is locked - it would be non-interactive and look
                    // completely normal, which is a lock with no feedback.
                    // Counted so "not dimmed" can be told apart from "not
                    // dimmable".
                    if (!HasAnyRenderer(obj)) norenderer++;
                    if (owners.TryGetValue(obj.GetInstanceID(), out var n)
                        && n > 1) shared++;
                }
                catch
                {
                    // One awkward object must not abandon the rest of the level.
                }
            }

            totalObjects += objects;
            totalBlocked += blocked;
            totalDimmed += dimmed;
            lines.Add($"  [{i}] {Str(() => oc.gameObject.name)}"
                      + $" type={Str(() => oc.GetIl2CppType().Name)}"
                      + $" objects={objects} blocked={blocked} dimmed={dimmed}"
                      + $" shared={shared} norenderer={norenderer}"
                      + $" solved={Str(() => oc.IsSolved.ToString())}");
        }

        // The header first, so a harness can wait on one line and then read the
        // list - the same shape as `controllers`, whose header/list split is
        // already documented as a trap for anything that waits on the header
        // and reads immediately.
        DevToolsPlugin.Log.LogInfo(
            $"locks: {Str(() => li!.LevelId)} {list.Count} controller(s),"
            + $" {totalDimmed} of {totalObjects} object(s) dimmed,"
            + $" {totalBlocked} not interactive");
        foreach (var line in lines) DevToolsPlugin.Log.LogInfo(line);
    }

    /// <summary>
    /// Per controller, how many of its objects a POINTER could actually hit
    /// right now.
    ///
    /// WHY THIS EXISTS. "Can the player reach this group yet" is not answered
    /// by `dependsOn`, which is silent about edges the game does not express
    /// that way, nor by the sweep's drawer containment, which can be wrong in
    /// both directions, nor by a harness that force-solves by setting a flag
    /// and so bypasses the physics. The engine already knows.
    ///
    /// It knows because a pointer hit needs two things and both are readable:
    /// the GameObject has to be active in the hierarchy, and its collider has
    /// to exist and be enabled. An object shut inside a drawer fails one or
    /// the other. That is the whole measurement.
    ///
    /// HOW TO USE IT, which matters more than the numbers. Run it at boot,
    /// then solve whatever opens the container, then run it again. Anything
    /// that becomes touchable in between was gated by the thing you solved -
    /// which is exactly the dependsOn edge the table is missing. One run on
    /// its own says very little.
    ///
    /// AllObjects, not ManagedObjects: see AllObjects.
    /// </summary>
    private static void Reachable()
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || level.objectControllers == null)
        {
            DevToolsPlugin.Log.LogWarning("reachable: no level running");
            return;
        }

        var list = level.objectControllers;
        // `stuck` is the column that matters: untouchable AND not yet placed,
        // i.e. the player cannot get at it and it is not finished either.
        // `done` is untouchable because it is already where it belongs, which
        // is not a gate and must never be counted as one.
        DevToolsPlugin.Log.LogInfo(
            $"reachable: {Str(() => li!.LevelId)} -- controller\ttype\ttotal"
            + "\ttouchable\tinactive\tnoCollider\tcolliderOff\tstuck\tdone");

        for (int i = 0; i < list.Count; i++)
        {
            var oc = list[i];
            if (oc == null) continue;

            int total = 0, touchable = 0, inactive = 0, missing = 0, off = 0;
            int stuck = 0, done = 0;
            foreach (var obj in AllObjects(oc))
            {
                total++;

                // THE DISTINCTION THE `locks` COMMAND DOES NOT MAKE.
                //
                // `blocked` there is !Interactable || PreventSelection, which
                // is "the player cannot touch this". That is TWO different
                // situations wearing one number: an object gated behind
                // something the player has not done, and an object already
                // sitting in its correct place. Both are untouchable and only
                // the first is a missing requirement.
                //
                // It is why that count CLIMBS as a level settles - the game
                // places things during setup - and why a level can read 100
                // per cent blocked with nothing gated. The game's `placed`
                // flag separates them.
                bool untouchable;
                try { untouchable = !obj.Interactable || obj.PreventSelection; }
                catch { untouchable = false; }
                if (untouchable)
                {
                    bool settled;
                    try { settled = obj.placed; }
                    catch { settled = false; }
                    if (settled) done++; else stuck++;
                }

                bool live;
                try { live = obj.gameObject.activeInHierarchy; }
                catch { live = false; }
                if (!live) { inactive++; continue; }

                Collider2D? col;
                try { col = obj.collider; }
                catch { col = null; }
                if (col == null) { missing++; continue; }

                bool on;
                try { on = col.enabled; }
                catch { on = false; }
                if (on) touchable++; else off++;
            }

            DevToolsPlugin.Log.LogInfo(
                $"reachable:   {Str(() => oc.gameObject.name)}\t"
                + $"{Str(() => oc.GetIl2CppType().Name)}\t"
                + $"{total}\t{touchable}\t{inactive}\t{missing}\t{off}\t"
                + $"{stuck}\t{done}");
        }
        DevToolsPlugin.Log.LogInfo("reachable: done");
    }

    /// <summary>Each collider freeze: disabled, and whether it was enabled before.</summary>
    private static readonly Dictionary<int, bool> _frozen = new();

    /// <summary>
    /// Stop one controller's objects being picked up, independently of the
    /// mod: a stand-in for a lock on that group in a hand test.
    ///
    /// Disables the Collider2D of each of its objects. SetInteractable(false),
    /// SetPreventSelection(true) and the grey alone do not stop a drag - a
    /// "locked" Calendar sticker still drags, unsticks and re-sticks - but
    /// dragging starts from a pointer hit, so with no collider there is no
    /// pickup. AbilityLocks takes colliders away for the same reason
    /// (AbilityLocks.Freeze).
    ///
    ///   freeze:&lt;controller&gt;   disable the colliders of its objects
    ///   freeze:off             put every collider back
    /// </summary>
    private static void Freeze(string arg)
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || level.objectControllers == null)
        {
            DevToolsPlugin.Log.LogWarning("freeze: no level running");
            return;
        }

        var off = arg.Equals("off", StringComparison.OrdinalIgnoreCase);
        var list = level.objectControllers;
        var touched = 0;

        for (int i = 0; i < list.Count; i++)
        {
            var oc = list[i];
            if (oc == null) continue;
            var name = Str(() => oc.gameObject.name);
            if (!off && !name.Equals(arg, StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }

            // AllObjects, NOT ManagedObjects (see AllObjects): a Drawer
            // Controller manages ONE object, the handle, so freezing only
            // that leaves the drawer and everything in it operable, where the
            // mod's lock (Collect) takes the subclass's lists too.
            foreach (var obj in AllObjects(oc))
            {
                if (obj == null) continue;
                try
                {
                    var col = obj.collider;
                    if (col == null) continue;
                    var id = col.GetInstanceID();
                    if (off)
                    {
                        if (_frozen.TryGetValue(id, out var was))
                        {
                            col.enabled = was;
                        }
                    }
                    else
                    {
                        if (!_frozen.ContainsKey(id)) _frozen[id] = col.enabled;
                        col.enabled = false;
                    }
                    touched++;
                }
                catch
                {
                    // One awkward object must not abandon the rest.
                }
            }
        }

        if (off) _frozen.Clear();
        DevToolsPlugin.Log.LogInfo(
            $"freeze: {(off ? "restored" : "disabled")} {touched} collider(s)");
    }

    /// <summary>
    /// Every Collider2D under each of a controller's objects, and whether it
    /// is still in the physics world.
    ///
    /// WHY THIS EXISTS. The randomizer's lock turns off obj.collider and stops
    /// obj.rigidbody, and `reachable` reads the same single collider. A greyed
    /// object that still pushes things around, or still moves, has a collider
    /// the lock does not reach - one on a child, or a second one on the object.
    ///
    /// LIVE means enabled, active in the hierarchy, and on a body that is
    /// simulated or on no body at all. A collider on a body that is not
    /// simulated is out of the physics world and raycasts do not see it
    /// (Unity staff on discussions.unity.com), so it is not live.
    ///
    ///   colliders:&lt;controller&gt;   one line per object of that controller
    ///   colliders:all            the same for every controller
    /// </summary>
    private static void Colliders(string arg)
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || level.objectControllers == null)
        {
            DevToolsPlugin.Log.LogWarning("colliders: no level running");
            return;
        }

        var all = arg.Equals("all", StringComparison.OrdinalIgnoreCase);
        var list = level.objectControllers;
        int objects = 0, extraLive = 0;
        DevToolsPlugin.Log.LogInfo(
            $"colliders: {Str(() => li!.LevelId)} -- controller\tobject\tdimmed"
            + "\tmain\tbody\tall\tlive\textra live (not obj.collider)");

        for (int i = 0; i < list.Count; i++)
        {
            var oc = list[i];
            if (oc == null) continue;
            var cname = Str(() => oc.gameObject.name);
            if (!all && !cname.Equals(arg, StringComparison.OrdinalIgnoreCase)) continue;

            foreach (var obj in AllObjects(oc))
            {
                if (obj == null) continue;
                objects++;

                Collider2D? main = null;
                try { main = obj.collider; } catch { }
                Rigidbody2D? body = null;
                try { body = obj.rigidbody; } catch { }

                var mainText = main == null ? "none" : (main.enabled ? "on" : "off");
                var bodyText = body == null ? "none" : (body.simulated ? "simulated" : "stopped");

                int total = 0, live = 0;
                var extras = new List<string>();
                try
                {
                    foreach (var col in obj.GetComponentsInChildren<Collider2D>(true))
                    {
                        if (col == null) continue;
                        total++;
                        var rb = col.attachedRigidbody;
                        var isLive = col.enabled && col.gameObject.activeInHierarchy
                                     && (rb == null || rb.simulated);
                        if (!isLive) continue;
                        live++;
                        if (main != null && col.GetInstanceID() == main.GetInstanceID()) continue;
                        extras.Add($"{col.gameObject.name}/{col.GetIl2CppType().Name}"
                                   + (rb == null ? "/nobody" : ""));
                    }
                }
                catch (Exception e)
                {
                    extras.Add($"(could not walk: {e.Message})");
                }
                extraLive += extras.Count;

                DevToolsPlugin.Log.LogInfo(
                    $"colliders:   {cname}\t{Str(() => obj.gameObject.name)}\t"
                    + $"{(IsDimmed(obj) ? "dimmed" : "-")}\t{mainText}\t{bodyText}\t"
                    + $"{total}\t{live}\t{(extras.Count == 0 ? "-" : string.Join(", ", extras))}");
            }
        }

        DevToolsPlugin.Log.LogInfo(
            $"colliders: done, {objects} object(s), {extraLive} live collider(s) "
            + "that are not obj.collider");
    }

    /// <summary>
    /// Every Drawer in the level and what it holds: the interactable state the
    /// drawer RECORDED for each piece (m_contentsInitialInteractableStates)
    /// beside the piece's flags, body and collider now. Or run one drawer's own
    /// OpenDrawer or CloseDrawer, which needs hands otherwise.
    ///
    ///   drawers                 every drawer and its contents
    ///   drawers:open:&lt;name|key&gt;  that drawer's OpenDrawer(null), as the game calls it (key: as state: writes it)
    ///   drawers:close:&lt;name&gt;   that drawer's CloseDrawer(null)
    ///
    /// For a drawer's contents that stay unpickable after their ability is
    /// given back (Sewing Box's safety pins), a fault any drawer level can
    /// carry.
    /// </summary>
    private static void Drawers(string arg)
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null)
        {
            DevToolsPlugin.Log.LogWarning("drawers: no level running");
            return;
        }

        var parts = arg.Split(new[] { ':' }, 2);
        var verb = parts[0].Trim().ToLowerInvariant();
        var drawers = level.GetComponentsInChildren<Drawer>(true);

        if (verb == "open" || verb == "close")
        {
            var name = parts.Length > 1 ? parts[1].Trim() : "";
            // A name, or a state: key (names repeat: Nesting Boxes has thirteen drawers).
            var byKey = name.Contains("#");
            foreach (var d in drawers)
            {
                if (d == null) continue;
                var id = byKey ? KeyOf(d.transform, level.transform) : Str(() => d.gameObject.name);
                if (!id.Equals(name, StringComparison.OrdinalIgnoreCase)) continue;
                DevToolsPlugin.Log.LogInfo($"drawers: running {(verb == "open" ? "OpenDrawer" : "CloseDrawer")} on '{name}'");
                if (verb == "open") d.OpenDrawer(null);
                else d.CloseDrawer(null);
                return;
            }
            DevToolsPlugin.Log.LogWarning($"drawers: no drawer named '{name}'");
            return;
        }

        foreach (var d in drawers)
        {
            if (d == null) continue;
            var recorded = d.m_contentsInitialInteractableStates;
            var held = d.ContainedObjects;
            DevToolsPlugin.Log.LogInfo(
                $"drawers: '{Str(() => d.gameObject.name)}' class={Str(() => d.GetIl2CppType().Name)}"
                + $" state={Str(() => d.CurrentState.ToString())}"
                + $" open={Str(() => d.Open.ToString())} sliding={Str(() => d.IsSlidingDrawer.ToString())}"
                + $" tray={Str(() => d.IsTray.ToString())} interactable={Str(() => d.Interactable.ToString())}"
                + $" preventSelection={Str(() => d.PreventSelection.ToString())}"
                + $" holds={(held == null ? 0 : held.Count)} recorded={(recorded == null ? 0 : recorded.Count)}");

            var seen = new HashSet<int>();
            if (recorded != null)
            {
                foreach (var kv in recorded)
                {
                    var obj = kv.Key;
                    if (obj == null) continue;
                    seen.Add(obj.GetInstanceID());
                    DevToolsPlugin.Log.LogInfo($"drawers:   {Content(obj, kv.Value.ToString())}");
                }
            }
            if (held == null) continue;
            for (int i = 0; i < held.Count; i++)
            {
                var obj = held[i];
                if (obj == null || seen.Contains(obj.GetInstanceID())) continue;
                DevToolsPlugin.Log.LogInfo($"drawers:   {Content(obj, "-")}");
            }
        }
        DevToolsPlugin.Log.LogInfo($"drawers: done, {drawers.Length} drawer(s)");
    }

    private static string Content(LevelObject obj, string recorded)
    {
        Collider2D? col = null;
        try { col = obj.collider; } catch { }
        Rigidbody2D? body = null;
        try { body = obj.rigidbody; } catch { }
        return $"'{Str(() => obj.gameObject.name)}' recorded={recorded}"
               + $" interactable={Str(() => obj.Interactable.ToString())}"
               + $" preventSelection={Str(() => obj.PreventSelection.ToString())}"
               + $" body={(body == null ? "none" : body.simulated ? "simulated" : "stopped")}"
               + $" collider={(col == null ? "none" : col.enabled ? "on" : "off")}"
               + $" {(IsDimmed(obj) ? "dimmed" : "-")}";
    }

    /// <summary>
    /// Dump which controllers claim which objects, for the open level.
    ///
    /// WHY A DUMP RATHER THAN A COUNT. `locks` reports `shared` as a number,
    /// which says an object is claimed twice but not by WHOM - and the
    /// question that matters is whether a gated group's objects are all also
    /// held by a group the player can unlock some other way. Books 3 leaks
    /// because its Shuffleables books are all held by a baseline Draggables
    /// group; Spoons leaks only once you hold ONE of its two abilities.
    ///
    /// The second shape cannot be seen in a zero-ability run at all, and
    /// trying every partial holding (revoke:) is one test per subset per
    /// level.
    ///
    /// Membership makes it a static question. Given which controllers hold
    /// which objects, "is group X freed when the player holds Y" is
    /// arithmetic over the ability table, answerable for every subset at
    /// once, offline, from one sweep with nothing sent.
    ///
    ///   sharing:new     start a fresh file
    ///   sharing:append  add this level to it
    /// </summary>
    private static void DumpSharing(string tag)
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || level.objectControllers == null)
        {
            DevToolsPlugin.Log.LogWarning("sharing: no level running");
            return;
        }

        var levelId = Str(() => li!.LevelId);
        var path = Path.Combine(GameDir, "BepInEx", "alttl-sharing.tsv");
        var fresh = !File.Exists(path)
            || tag.Trim().Equals("new", StringComparison.OrdinalIgnoreCase);

        var rows = new List<string>();
        if (fresh) rows.Add("level\tcontroller\ttype\tobjectId\tobjectName");

        var list = level.objectControllers;
        var wrote = 0;
        for (int i = 0; i < list.Count; i++)
        {
            var oc = list[i];
            if (oc == null) continue;
            var cname = Str(() => oc.gameObject.name);
            var ctype = Str(() => oc.GetIl2CppType().Name);
            foreach (var obj in AllObjects(oc))
            {
                rows.Add(string.Join("\t", new[]
                {
                    levelId, cname, ctype,
                    Str(() => obj.GetInstanceID().ToString()),
                    Str(() => obj.gameObject.name),
                }));
                wrote++;
            }
        }

        if (fresh) File.WriteAllLines(path, rows);
        else File.AppendAllLines(path, rows);

        DevToolsPlugin.Log.LogInfo(
            $"sharing: {levelId} wrote {wrote} row(s) from {list.Count} controller(s) -> {path}");
    }

    /// <summary>
    /// Every managed object's world bounds, grouped by controller.
    ///
    /// For the blocking question the generator cannot answer: an
    /// ability-locked group is dimmed and immovable, so if
    /// one of its objects sits physically on top of a FREE group's objects, a
    /// part check we call reachable may not be. Logic looser than the game is
    /// the dangerous direction, because it makes a seed unwinnable.
    ///
    /// Bounds rather than positions, because overlap is about extent: two
    /// objects can have distant centres and still be stacked. Renderer bounds
    /// are already in world space, so no transform maths is needed here - and
    /// doing it here rather than offline is what keeps this honest, since the
    /// numbers come from the same renderer the player sees.
    ///
    /// This only finds CANDIDATES. Whether an overlap actually prevents solving
    /// the free group depends on where its pieces need to travel, which needs a
    /// person to try. Reported as a list to review, never as a verdict.
    /// </summary>
    private static void DumpBounds(string tag)
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || level.objectControllers == null)
        {
            DevToolsPlugin.Log.LogWarning($"bounds: no level running for '{tag}'");
            return;
        }

        var safe = tag.Trim();
        foreach (var bad in Path.GetInvalidFileNameChars()) safe = safe.Replace(bad, '_');
        if (safe.Length == 0) safe = "bounds";

        var path = Path.Combine(GameDir, "BepInEx", $"alttl-bounds-{safe}.tsv");
        var rows = new List<string> { "controller\ttype\tobject\tcx\tcy\tex\tey" };

        var list = level.objectControllers;
        for (int i = 0; i < list.Count; i++)
        {
            var oc = list[i];
            if (oc == null) continue;

            var cname = Str(() => oc.gameObject.name);
            var ctype = Str(() => oc.GetIl2CppType().Name);
            // AllObjects, NOT ManagedObjects (see AllObjects): a group
            // measured at a fraction of its real size is a group whose
            // overlap silently does not register.
            foreach (var obj in AllObjects(oc))
            {
                if (obj == null) continue;
                var r = obj.GetComponentInChildren<Renderer>();
                if (r == null) continue;
                var b = r.bounds;
                rows.Add(string.Join("\t", new[]
                {
                    cname, ctype, Str(() => obj.gameObject.name),
                    b.center.x.ToString("F3"), b.center.y.ToString("F3"),
                    b.extents.x.ToString("F3"), b.extents.y.ToString("F3"),
                }));
            }
        }

        File.WriteAllLines(path, rows);
        DevToolsPlugin.Log.LogInfo(
            $"bounds: wrote {rows.Count - 1} object(s) across {list.Count} controller(s)"
            + $" for {Str(() => li!.LevelId)} -> {path}");
    }

    /// <summary>
    /// "tree:&lt;name&gt;" dumps the child tree of every object in the active
    /// level whose name contains &lt;name&gt;: each node's components, and on a
    /// renderer its sprite, colour and whether it draws. On an AnimScrubObject
    /// the animated picture and the grabbed handle (animationToScrub,
    /// objectToReference) can sit anywhere in the scene, so their trees follow.
    ///
    /// For finding which object actually draws a piece, as with Wilting
    /// Flowers, whose three flowers have no renderer of their own.
    /// </summary>
    private static void Tree(string filter)
    {
        filter = (filter ?? "").Trim();
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || filter.Length == 0)
        {
            DevToolsPlugin.Log.LogWarning("tree: needs a running level and a name, e.g. tree:Flower");
            return;
        }

        var matches = new List<Transform>();
        foreach (var t in level.GetComponentsInChildren<Transform>(true))
        {
            if (t == null) continue;
            if (Str(() => t.gameObject.name).IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
            // A match inside another match is already in that match's tree.
            var inside = false;
            foreach (var m in matches)
            {
                if (t.IsChildOf(m)) { inside = true; break; }
            }
            if (!inside) matches.Add(t);
        }

        DevToolsPlugin.Log.LogInfo($"tree: {matches.Count} object(s) named like '{filter}' in {Str(() => li!.LevelId)}");
        var lines = 0;
        foreach (var t in matches)
        {
            if (lines > 400) { DevToolsPlugin.Log.LogInfo("tree: stopped at 400 lines"); break; }
            DevToolsPlugin.Log.LogInfo($"tree: {PathOf(t)}");
            lines += TreeNode(t, 1);

            var scrub = t.GetComponent<AnimScrubObject>();
            if (scrub == null) continue;
            var anim = scrub.animationToScrub;
            var handle = scrub.objectToReference;
            DevToolsPlugin.Log.LogInfo(
                $"tree:   animationToScrub={(anim == null ? "null" : PathOf(anim.transform))}"
                + $" enabled={Str(() => anim!.enabled.ToString())}");
            if (anim != null && !anim.transform.IsChildOf(t)) lines += TreeNode(anim.transform, 2);
            DevToolsPlugin.Log.LogInfo(
                $"tree:   objectToReference={(handle == null ? "null" : PathOf(handle.transform))}");
            if (handle != null && !handle.transform.IsChildOf(t)) lines += TreeNode(handle.transform, 2);
        }
        DevToolsPlugin.Log.LogInfo("tree: done");
    }

    private static int TreeNode(Transform t, int depth)
    {
        if (t == null || depth > 8) return 0;

        var parts = new List<string>();
        foreach (var c in t.GetComponents<Component>())
        {
            if (c == null) continue;
            var name = Str(() => c.GetIl2CppType().Name);
            if (name == "Transform") continue;
            var sprite = c.TryCast<SpriteRenderer>();
            var renderer = c.TryCast<Renderer>();
            if (sprite != null)
            {
                var col = sprite.color;
                name += $"(sprite={Str(() => sprite.sprite == null ? "none" : sprite.sprite.name)}"
                        + $" colour={col.r:0.00},{col.g:0.00},{col.b:0.00},{col.a:0.00}"
                        + $" enabled={sprite.enabled} order={sprite.sortingOrder})";
            }
            else if (renderer != null)
            {
                name += $"(enabled={renderer.enabled})";
            }
            parts.Add(name);
        }

        var pad = new string(' ', depth * 2);
        DevToolsPlugin.Log.LogInfo(
            $"tree: {pad}{Str(() => t.gameObject.name)} active={t.gameObject.activeSelf}"
            + (parts.Count > 0 ? $" [{string.Join(", ", parts)}]" : ""));

        var lines = 1;
        for (int i = 0; i < t.childCount; i++) lines += TreeNode(t.GetChild(i), depth + 1);
        return lines;
    }

    /// <summary>
    /// Write the whole level's layout to a file, for diffing.
    ///
    /// Records the PARENT and the placed flag beside the position, because
    /// position alone passes a broken restore: a piece posted into an envelope
    /// and then "restored" can sit at the correct coordinates while still
    /// parented to the envelope, so dragging the envelope still drags the
    /// piece.
    ///
    /// World position as well as local: a piece can be at the right LOCAL
    /// offset under the wrong parent and be in completely the wrong place on
    /// screen, which is precisely the failure a local-only dump hides.
    ///
    /// Usage is snapshot, disturb, trap, snapshot, diff the two files. If the
    /// trap put the level back, they are byte-identical.
    /// </summary>
    private static void DumpLayout(string tag)
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || level.allLevelObjects == null)
        {
            DevToolsPlugin.Log.LogWarning($"layout: no level running, nothing written for '{tag}'");
            return;
        }

        var safe = new string(tag.Trim().ToCharArray());
        foreach (var bad in Path.GetInvalidFileNameChars()) safe = safe.Replace(bad, '_');
        if (safe.Length == 0) safe = "layout";

        var path = Path.Combine(GameDir, "BepInEx", $"alttl-layout-{safe}.tsv");
        var objects = level.allLevelObjects;
        var rows = new List<string> { "idx	name	parent	world	local	rot	placed	active" };

        for (int i = 0; i < objects.Count; i++)
        {
            var obj = objects[i];
            if (obj == null) { rows.Add($"{i}	(null)"); continue; }
            var t = obj.transform;
            rows.Add(string.Join("	", new[]
            {
                i.ToString(),
                Str(() => obj.gameObject.name),
                Str(() => t.parent == null ? "(root)" : t.parent.name),
                // Rounded: physics settles to values that wobble in the last
                // decimal place between frames, and an exact dump would report
                // a difference on every run whether or not anything moved.
                Str(() => Round(t.position)),
                Str(() => Round(t.localPosition)),
                Str(() => t.localEulerAngles.z.ToString("F1")),
                Str(() => obj.placed.ToString()),
                Str(() => obj.gameObject.activeInHierarchy.ToString()),
            }));
        }

        File.WriteAllLines(path, rows);
        DevToolsPlugin.Log.LogInfo(
            $"layout: wrote {objects.Count} object(s) for '{safe}'"
            + $" level={Str(() => li!.LevelId)}"
            + $" instance={Str(() => level.GetInstanceID().ToString())} -> {path}");
    }

    private static string Round(Vector3 v)
        => $"({v.x.ToString("F2")}, {v.y.ToString("F2")}, {v.z.ToString("F2")})";

    /// <summary>
    /// `shove[:&lt;x&gt;,&lt;y&gt;]` - move every active piece of the running level by a
    /// world offset (default 1.5, -1): a stand-in for a player's work before a
    /// Cat Trap, so a reset has something to undo that a `layout:` diff and a
    /// screenshot can see (tools/probe-trap-window.py case F). Not a drag:
    /// nothing is snapped or placed, the pieces are simply elsewhere.
    /// </summary>
    private static void Shove(string arg)
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var level = li == null ? null : li.Level;
        if (level == null || level.allLevelObjects == null)
        {
            DevToolsPlugin.Log.LogWarning("shove: no level running");
            return;
        }

        float dx = 1.5f, dy = -1f;
        var parts = (arg ?? "").Split(',');
        if (parts.Length == 2
            && float.TryParse(parts[0], NumberStyles.Float, CultureInfo.InvariantCulture, out var x)
            && float.TryParse(parts[1], NumberStyles.Float, CultureInfo.InvariantCulture, out var y))
        {
            dx = x;
            dy = y;
        }

        var objects = level.allLevelObjects;
        var moved = 0;
        for (int i = 0; i < objects.Count; i++)
        {
            var obj = objects[i];
            if (obj == null || !obj.gameObject.activeInHierarchy) continue;
            obj.transform.position += new Vector3(dx, dy, 0f);
            moved++;
        }
        DevToolsPlugin.Log.LogInfo($"shove: moved {moved} of {objects.Count} piece(s) by ({dx}, {dy})");
    }

    /// <summary>
    /// Make the Archipelago mod treat these abilities as NOT held - its real
    /// lock, not a DevTools freeze - so one seed holding every ability can
    /// stand in for any held set in a hand test, with no new seed.
    /// `revoke:none` gives them all back.
    ///
    /// The withheld set lives on the session's AbilityState, which every
    /// connect rebuilds, so it never outlasts the session it was set in. The
    /// re-dim, repaint and re-check that follow are the mod's own, called by
    /// name.
    /// </summary>
    private static void Revoke(string csv)
    {
        try
        {
            var state = ModStatic("Inventory", "Abilities");
            if (state == null)
            {
                DevToolsPlugin.Log.LogInfo("revoke: no run is active");
                return;
            }

            var names = new List<string>();
            foreach (var n in (csv ?? "").Split(new[] { ',', ' ' }, StringSplitOptions.RemoveEmptyEntries))
            {
                if (!n.Equals("none", StringComparison.OrdinalIgnoreCase)) names.Add(n);
            }

            CallOn(state, "Withhold", names);
            CallMod("AbilityLocks", "AbilitiesChanged");
            CallMod("Badges", "RepaintSoon");
            CallMod("Checks", "NoteAbilitiesChanged");

            var withheld = new List<string>((IEnumerable<string>)GetOn(state, "Withheld")!);
            DevToolsPlugin.Log.LogInfo(
                $"revoke: now revoked {(withheld.Count == 0 ? "none" : string.Join(", ", withheld))}");
        }
        catch (Exception e)
        {
            DevToolsPlugin.Log.LogWarning($"revoke: failed: {(e.InnerException ?? e).Message}");
        }
    }

    /// <summary>
    /// "off": the mod counts no Background Change Traps for the rest of this
    /// game session, so every level loads in its own colour while testing;
    /// "on" counts them again. A level already on screen keeps the colour it was painted
    /// with until it is loaded again.
    /// </summary>
    private static void Traps(string arg)
    {
        try
        {
            var off = (arg ?? "").Trim().Equals("off", StringComparison.OrdinalIgnoreCase);
            SetModStatic("Inventory", "BackgroundTrapsOffForTesting", off);
            CallMod("Inventory", "Apply");
            DevToolsPlugin.Log.LogInfo(
                $"traps: background traps {(off ? "off" : "on")}, "
                + $"{ModStatic("Inventory", "BackgroundTraps")} counted - reload the level to repaint it");
        }
        catch (Exception e)
        {
            DevToolsPlugin.Log.LogWarning($"traps: failed: {(e.InnerException ?? e).Message}");
        }
    }

    /// <summary>Has this object any SpriteRenderer the dimmer could paint?</summary>
    private static bool HasAnyRenderer(LevelObject obj)
    {
        if (obj.renderer != null) return true;
        var subs = obj.subrenderers;
        for (int i = 0; i < (subs == null ? 0 : subs.Count); i++)
        {
            if (subs![i] != null) return true;
        }
        return ScrubPicture(obj) != null;
    }

    /// <summary>
    /// The sprite a scrub object is drawn with when it has none of its own:
    /// Wilting Flowers' flowers are logic only, and the flower on screen is on
    /// their animationToScrub (tree:Flower). The randomizer greys this one.
    /// </summary>
    private static SpriteRenderer? ScrubPicture(LevelObject obj)
    {
        var scrub = obj.TryCast<AnimScrubObject>();
        var anim = scrub == null ? null : scrub.animationToScrub;
        return anim == null ? null : anim.GetComponent<SpriteRenderer>();
    }

    /// <summary>
    /// Is this object wearing the randomizer's "locked" grey?
    ///
    /// The shade is AbilityLocks.Locked - (0.55, 0.55, 0.55, 0.6). Compared
    /// with a tolerance because a colour that has been through a float round
    /// trip is not reliably equal to the constant that set it.
    /// </summary>
    private static bool IsDimmed(LevelObject obj)
    {
        // THE SUBRENDERERS COUNT TOO. The randomizer paints obj.renderer AND
        // every entry in obj.subrenderers; an object whose visual lives only
        // on the subrenderers has a null renderer, so the main one alone
        // reads "0 dimmed" on a locked AnimScrubbables,
        // ScrollFieldGroupsController or CandlesObjectController.
        if (IsDimColour(obj.renderer)) return true;
        var subs = obj.subrenderers;
        for (int i = 0; i < (subs == null ? 0 : subs.Count); i++)
        {
            if (IsDimColour(subs![i])) return true;
        }
        if (IsDimColour(ScrubPicture(obj))) return true;
        if (IsDimColour(obj.GetComponent<SpriteRenderer>())) return true;
        // An object drawn by the sprites under it (Bathroom Drawer's Floor,
        // Craft Supplies' Knob2, Candles' Body), not counting other objects.
        return DimArtUnder(obj.transform);
    }

    private static bool DimArtUnder(Transform t)
    {
        for (int i = 0; i < t.childCount; i++)
        {
            var child = t.GetChild(i);
            if (child == null || child.GetComponent<LevelObject>() != null) continue;
            if (IsDimColour(child.GetComponent<SpriteRenderer>())) return true;
            if (DimArtUnder(child)) return true;
        }
        return false;
    }

    private static bool IsDimColour(SpriteRenderer? r)
    {
        // ONLY A SPRITE THAT DRAWS. Bathroom Drawer's own renderer is switched
        // off while it is shut, so its grey would count as "dimmed" with
        // nothing grey on screen.
        if (r == null || !r.enabled || !r.gameObject.activeInHierarchy) return false;
        var c = r.color;
        return Near(c.r, 0.55f) && Near(c.g, 0.55f)
            && Near(c.b, 0.55f) && Near(c.a, 0.6f);
    }

    private static bool Near(float a, float b) => Math.Abs(a - b) < 0.01f;

    /// <summary>
    /// Every LevelObject a controller manages, including the ones it keeps to
    /// itself.
    ///
    /// MANAGEDOBJECTS IS NOT THE FULL SET. Dirtyables registers ONE object
    /// and keeps its coins in dirtyObjects/cleanerObjects; Containables hides
    /// three more lists, Stickables and StackablesY one each. Counting only
    /// ManagedObjects reports "objects=1" for a level full of freely
    /// clickable coins, so a broken lock looks healthy. Every command in this
    /// file that walks a controller's objects goes through here.
    ///
    /// GetType() IS NOT THE CONTROLLER'S CLASS. Everything in
    /// Level.objectControllers is an ObjectController wrapper whatever it
    /// really is, so reflection over the managed type can never see a
    /// subclass's members. The real class comes from GetIl2CppType().Name,
    /// and the wrapper for it has to be found by name and cast to.
    ///
    /// DUPLICATED FROM AbilityLocks ON PURPOSE. DevTools has no compile-time
    /// reference to the randomizer (see Helpers.ModMethod), and an instrument
    /// that imported the thing it measures would agree with it by
    /// construction. This is the one kind of duplication worth having.
    /// </summary>
    private static List<LevelObject> AllObjects(ObjectController oc)
    {
        var found = new List<LevelObject>();
        var seen = new HashSet<int>();

        void Take(object? list)
        {
            if (list == null) return;
            var type = list.GetType();
            var countProp = type.GetProperty("Count");
            var itemProp = type.GetProperty("Item");
            if (countProp == null || itemProp == null) return;

            int count;
            try { count = (int)(countProp.GetValue(list) ?? 0); }
            catch { return; }

            for (int i = 0; i < count; i++)
            {
                try
                {
                    if (itemProp.GetValue(list, new object[] { i }) is not LevelObject obj
                        || obj == null) continue;
                    if (seen.Add(obj.GetInstanceID())) found.Add(obj);
                }
                catch { }
            }
        }

        Take(oc.ManagedObjects);

        var (concrete, extras) = ExtraLists(oc);
        if (extras.Length == 0 || concrete == null) return found;

        object? self;
        try
        {
            var cast = typeof(Il2CppObjectBase)
                .GetMethod(nameof(Il2CppObjectBase.TryCast))
                ?.MakeGenericMethod(concrete);
            self = cast?.Invoke(oc, null);
        }
        catch { return found; }
        if (self == null) return found;

        foreach (var prop in extras)
        {
            try { Take(prop.GetValue(self)); }
            catch { }
        }
        return found;
    }

    /// <summary>The LevelObject collections a controller class declares itself.</summary>
    private static (Type?, PropertyInfo[]) ExtraLists(ObjectController oc)
    {
        string cls;
        try { cls = oc.GetIl2CppType()?.Name ?? ""; }
        catch { return (null, NoExtras); }

        if (_extraLists.TryGetValue(cls, out var known)) return known;

        Type? concrete = null;
        var found = new List<PropertyInfo>();
        try
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type?[] types;
                try { types = asm.GetTypes(); }
                catch (ReflectionTypeLoadException e) { types = e.Types; }
                catch { continue; }
                foreach (var t in types)
                {
                    if (t != null && t.Name == cls
                        && typeof(ObjectController).IsAssignableFrom(t))
                    {
                        concrete = t;
                        break;
                    }
                }
                if (concrete != null) break;
            }

            if (concrete != null)
            {
                const BindingFlags Declared = BindingFlags.Public | BindingFlags.NonPublic
                                            | BindingFlags.Instance | BindingFlags.DeclaredOnly;
                foreach (var prop in concrete.GetProperties(Declared))
                {
                    if (prop.GetIndexParameters().Length > 0 || !prop.CanRead) continue;
                    var pt = prop.PropertyType;
                    if (!pt.IsGenericType) continue;
                    var args = pt.GetGenericArguments();
                    if (args.Length == 1 && typeof(LevelObject).IsAssignableFrom(args[0]))
                    {
                        found.Add(prop);
                    }
                }
            }
        }
        catch { }

        var answer = (concrete, found.ToArray());
        _extraLists[cls] = answer;
        return answer;
    }

    private static readonly PropertyInfo[] NoExtras = new PropertyInfo[0];

    private static readonly Dictionary<string, (Type?, PropertyInfo[])> _extraLists = new();

    /// <summary>
    /// Run the game's drop settle (DragObject.Snap()) on pieces, all in one frame.
    ///
    /// FOR A RACE WITH QUARTER-SECOND TIMING. Dropping a piece starts a
    /// LeanTween settle animation, and a cat trap that lands while one is
    /// running can leave a dead callback throwing every frame - too narrow a
    /// window to hit by hand.
    /// Dropping pieces keeps SOMETHING settling, so a trap sent then lands
    /// mid-animation without anyone having to aim.
    ///
    /// THE GAME'S OWN SETTLE, not a flag flip: `complete` starts no tween, so
    /// a reproducer built on it comes back clean. The settle tween only exists
    /// once a piece is dropped, so this calls each piece's DragObject.Snap()
    /// by reflection - the method a drop runs - in one frame. It is not a
    /// pointer drag: see the note in the body.
    ///
    ///     jiggle          every piece in the level, once
    ///     jiggle:5        the first five
    /// </summary>
    private static void JigglePieces(string arg)
    {
        var want = int.MaxValue;
        if (!string.IsNullOrEmpty(arg)
            && int.TryParse(arg, NumberStyles.Integer, CultureInfo.InvariantCulture,
                            out var parsed))
        {
            want = parsed;
        }

        var pieces = UnityEngine.Object.FindObjectsOfType<DragObject>();
        if (pieces == null || pieces.Length == 0)
        {
            DevToolsPlugin.Log.LogWarning("jiggle: no DragObject in the scene");
            return;
        }

        // Reached by REFLECTION rather than a synthetic drag: DragObject and
        // its bases implement no EventSystem pointer or drag handler - a
        // pickup goes through DragObjectBase.ObjectClicked, a game event - so a
        // pointerDown/beginDrag/drag/endDrag sequence through the EventSystem
        // never amounts to a placement and starts no tween.
        //
        // Snap(), not ObjectPlaced(GameEventData). The crash lives in a
        // closure inside ObjectPlaced, but that overload wants a game event
        // we have no honest way to synthesise - and Snap is what actually
        // runs the settle: the type carries snapMoveTween, snapEase and
        // m_snapTweenID right beside it.
        System.Reflection.MethodInfo? placed = null;
        foreach (var m in typeof(DragObject).GetMethods(
                     System.Reflection.BindingFlags.Public
                     | System.Reflection.BindingFlags.NonPublic
                     | System.Reflection.BindingFlags.Instance))
        {
            if (m.Name != "Snap") continue;
            if (m.GetParameters().Length != 0) continue;
            placed = m;
            break;
        }

        if (placed == null)
        {
            // Say what IS there. "No zero-argument Snap" is true and
            // useless; the overload list is what picks the next move.
            DevToolsPlugin.Log.LogWarning(
                "jiggle: no zero-argument Snap on DragObject - "
                + "candidates follow");
            foreach (var m in typeof(DragObject).GetMethods(
                         System.Reflection.BindingFlags.Public
                         | System.Reflection.BindingFlags.NonPublic
                         | System.Reflection.BindingFlags.Instance))
            {
                var n = m.Name;
                if (n.IndexOf("Place", StringComparison.OrdinalIgnoreCase) < 0
                    && n.IndexOf("Drop", StringComparison.OrdinalIgnoreCase) < 0
                    && n.IndexOf("Snap", StringComparison.OrdinalIgnoreCase) < 0
                    && n.IndexOf("Drag", StringComparison.OrdinalIgnoreCase) < 0)
                {
                    continue;
                }
                var ps = m.GetParameters();
                var sig = new System.Text.StringBuilder(n).Append('(');
                for (int j = 0; j < ps.Length; j++)
                {
                    if (j > 0) sig.Append(", ");
                    sig.Append(ps[j].ParameterType.Name);
                }
                DevToolsPlugin.Log.LogInfo($"jiggle:   {sig.Append(')')}");
            }
            return;
        }

        var moved = 0;
        var failed = 0;
        for (int i = 0; i < pieces.Length && moved < want; i++)
        {
            var piece = pieces[i];
            if (piece == null || piece.gameObject == null) continue;
            if (!piece.gameObject.activeInHierarchy) continue;

            try
            {
                placed.Invoke(piece, null);
                moved++;
            }
            catch (Exception e)
            {
                if (failed++ == 0)
                {
                    DevToolsPlugin.Log.LogWarning(
                        $"jiggle: Snap threw: {e.Message}");
                }
            }
        }

        DevToolsPlugin.Log.LogInfo(
            $"jiggle: placed {moved} of {pieces.Length} piece(s), {failed} "
            + "threw; anything settling now is what a trap has to survive");
    }

    /// <summary>
    /// Every cat-ish component in the running scene.
    ///
    /// The question this answers is "does THIS level have a built-in cat, and
    /// what class is it". A cat event is an Interlude subclass placed in the
    /// scene (CatSwipe, CatGrab, CatClimb), so which one a level carries is
    /// named from a real scene rather than guessed.
    ///
    /// Deliberately a scene-wide scan rather than a walk of the level's own
    /// object list: a cat that lives outside allLevelObjects is exactly the
    /// case a narrower scan would miss and then report as "no cat here".
    /// </summary>
    private static void ListCats()
    {
        var li = GameManager.Instance.levelManager.ActiveLevelInterface;
        var levelId = li == null ? "(none)" : Str(() => li.LevelId);

        var all = UnityEngine.Object.FindObjectsOfType<Component>();
        int hits = 0;
        var seen = new System.Collections.Generic.Dictionary<string, int>();

        for (int i = 0; i < all.Length; i++)
        {
            var c = all[i];
            if (c == null) continue;

            string type;
            try { type = c.GetIl2CppType().Name; }
            catch { continue; }

            if (type.IndexOf("Cat", StringComparison.Ordinal) < 0
                && type.IndexOf("Paw", StringComparison.Ordinal) < 0
                && type.IndexOf("Swipe", StringComparison.Ordinal) < 0) continue;

            hits++;
            seen[type] = seen.TryGetValue(type, out var n) ? n + 1 : 1;
            DevToolsPlugin.Log.LogInfo(
                $"  {type} on '{Str(() => c.gameObject.name)}'"
                + $" active={Str(() => c.gameObject.activeInHierarchy.ToString())}");
        }

        DevToolsPlugin.Log.LogInfo(
            $"cats: level={levelId} components={hits} distinctTypes={seen.Count}");
        foreach (var kv in seen)
        {
            DevToolsPlugin.Log.LogInfo($"cats: type {kv.Key} x{kv.Value}");
        }
    }
}
