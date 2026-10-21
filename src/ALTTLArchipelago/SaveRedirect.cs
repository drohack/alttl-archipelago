using System;
using System.IO;
using System.Text;
using ALTTLArchipelago.Core;
using ALTTLModKit;
using HarmonyLib;

namespace ALTTLArchipelago;

/// <summary>
/// Keeps an Archipelago run out of the player's campaign save.
///
/// The game has ONE save, "save1", and SaveData.levelCompletionData is a flat
/// list with no scoping. A randomized run recording progress the normal way
/// would write it straight into the campaign. So instead of being careful
/// about what we write, we change where the game writes: while a session is
/// active, SaveSystem.GetSavePath returns Archipelago/save_ap_<slot>_<seed>
/// inside the save folder and the campaign file is never opened at all. The
/// subfolder keeps every file of ours out of the Steam Cloud (SaveNames.Folder).
///
/// That distinction matters. Isolation by construction survives a crash, an
/// alt-F4 and a power cut, because the campaign file was never open to be
/// half-written. An archive-and-restore scheme does not.
///
/// The patch is a NO-OP whenever no session is active, so an installed-but-
/// unconnected mod leaves the game byte-identical to vanilla.
/// </summary>
internal static class SaveRedirect
{
    /// <summary>The save name to use, or null for the game's own.</summary>
    private static string? _active;

    /// <summary>Avoids re-checking the disk on every connect in one session.</summary>
    private static bool _backupChecked;

    internal static string? ActiveName => _active;

    /// <summary>
    /// Point the game at this session's save and load it.
    ///
    /// Loading is not optional. SaveSystem.data still holds the CAMPAIGN save
    /// read at startup; leaving it there would mean the first SaveGame() writes
    /// campaign progress into the Archipelago file, and every unlock the run
    /// grants would be applied on top of the player's real progress.
    /// </summary>
    internal static void Begin(string slotName, string seed)
    {
        var name = SaveNames.ForSession(slotName, seed);

        // Before the redirect points into it: the game writes the run's save
        // straight into this folder and would fail if it did not exist.
        ModDirectory();
        BackUpCampaignSaveOnce();

        // Read BEFORE the redirect, while SaveSystem.data is still the
        // player's own save. See CarryPromptsOver.
        var prompts = ReadPrompts();

        _active = name;
        Plugin.Logger.LogInfo($"save redirected to {name}");

        // A NEW run file starts fresh: the game creates it with no campaign
        // progress, which is right, and - measured 2026-09-25 - with the
        // player's settings except `resolution`, which came in as index 0
        // where the campaign had 19. LoadGame writes that file itself, and the
        // mirror used to copy its 0 straight into save1. So that save is not
        // mirrored, and the new file is given the campaign's settings.
        var fresh = !RunFileExists();

        // The other half of the settings sync - campaign into the run, done
        // BEFORE the load so the game reads the merged file. Without this the
        // sync is one-way: a resolution set outside a run would be overwritten
        // by whatever the run file happened to hold.
        SyncSettingsIntoRun();

        _creating = fresh;
        try
        {
            LoadRunSave();
        }
        finally
        {
            _creating = false;
        }
        if (fresh) GiveNewRunTheCampaignSettings();

        CarryPromptsOver(prompts);
        ReportLoadedSave();
    }

    /// <summary>Load the redirected save into SaveSystem.data.</summary>
    private static void LoadRunSave()
    {
        try
        {
            SaveSystem.LoadGame();
        }
        catch (Exception e) when (IsAlreadyCompletedTask(e))
        {
            // Benign and expected. LoadGame completes the same
            // TaskCompletionSource it completed during startup, so a SECOND
            // call always throws here - after the data has already been read.
            // ReportLoadedSave confirms the swap really happened, which is
            // what actually matters.
            Plugin.Logger.LogInfo("reloaded (the startup load task was already complete)");
        }
        catch (Exception e)
        {
            // Anything else is not understood, so it is loud.
            Plugin.Logger.LogWarning($"LoadGame threw: {e}");
        }
    }

    /// <summary>A new run file is being written with fresh values; do not mirror it.</summary>
    private static bool _creating;

    /// <summary>
    /// Copy the campaign's settings into a new run file and load it again, so
    /// the game holds the player's settings rather than the fresh file's.
    /// Without the reload the next save would write the fresh values straight
    /// back, and the mirror would copy them into save1. LoadGame normally
    /// writes the new file itself; if it did not, it is written here first.
    /// </summary>
    private static void GiveNewRunTheCampaignSettings()
    {
        if (!RunFileExists())
        {
            _creating = true;
            try
            {
                SaveSystem.SaveGame();
            }
            catch (Exception e)
            {
                Plugin.Logger.LogWarning($"save: could not create the run's save: {e.Message}");
                return;
            }
            finally
            {
                _creating = false;
            }
        }

        SyncSettingsIntoRun();
        LoadRunSave();
    }

    /// <summary>Whether the redirected run file is already on disk.</summary>
    private static bool RunFileExists()
    {
        try
        {
            var path = SaveSystem.GetSavePath(false);
            var directory = string.IsNullOrEmpty(path) ? null : Path.GetDirectoryName(path);
            if (string.IsNullOrEmpty(directory)) return true;
            return File.Exists(Path.Combine(directory, _active + Path.GetExtension(path)));
        }
        catch
        {
            return true;                 // not known: behave as before
        }
    }

    /// <summary>
    /// The one-off prompts the game shows until you answer them.
    ///
    /// Colour assist, the "puzzles have more than one solution" tutorial, and
    /// the daily-tidy ones. The game records each as a bool in the SAVE, which
    /// is fine in vanilla where there is one save - and wrong here, because a
    /// run gets its own file. Every new run therefore looked like a fresh
    /// install and asked again.
    /// </summary>
    private readonly struct Prompts
    {
        internal Prompts(bool colour, bool solutions, bool dtSelector,
                         bool dtStreak, bool dtBadges)
        {
            Colour = colour;
            Solutions = solutions;
            DtSelector = dtSelector;
            DtStreak = dtStreak;
            DtBadges = dtBadges;
        }

        internal bool Colour { get; }
        internal bool Solutions { get; }
        internal bool DtSelector { get; }
        internal bool DtStreak { get; }
        internal bool DtBadges { get; }
    }

    private static Prompts ReadPrompts()
    {
        try
        {
            var d = SaveSystem.data;
            if (d == null) return default;
            return new Prompts(
                d.seenColourAssistPrompt,
                d.seenMultipleSolutionTutorial,
                d.seenDTSelectorPrompt,
                d.seenDTStreakTutorial,
                d.seenDTAllBadgesEarnedPrompt);
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"could not read the prompt flags: {e.Message}");
            return default;
        }
    }

    /// <summary>
    /// Tell the run's save what the player has already been asked.
    ///
    /// Copied ONE WAY and only where the campaign says true. A player who has
    /// answered the colour-assist prompt should not be asked again just
    /// because a run has its own file; a player who has never seen it still
    /// gets it, once, which is the point of the prompt.
    ///
    /// Never written back the other way. These are trivial UI flags, but the
    /// campaign save is not opened by a run for anything, and carving out an
    /// exception for "harmless" writes is how that guarantee stops meaning
    /// something.
    ///
    /// That used to mean answering a prompt inside a run did not stick for the
    /// NEXT run, recorded here as "a smaller problem than the one being
    /// solved". It was not small enough: droha's campaign save has every flag
    /// false, so nothing was ever carried and every new seed asked again. The
    /// mod now keeps its own note in PromptMemory, which is unioned in below -
    /// still without writing a byte to the campaign save.
    /// </summary>
    private static void CarryPromptsOver(Prompts p)
    {
        try
        {
            var d = SaveSystem.data;
            if (d == null) return;

            // Anything answered in a PREVIOUS run counts too.
            var remembered = PromptMemory.Load();
            p = new Prompts(
                p.Colour || remembered.Colour,
                p.Solutions || remembered.Solutions,
                p.DtSelector || remembered.DtSelector,
                p.DtStreak || remembered.DtStreak,
                p.DtBadges || remembered.DtBadges);

            var carried = 0;
            if (p.Colour && !d.seenColourAssistPrompt)
            { d.seenColourAssistPrompt = true; carried++; }
            if (p.Solutions && !d.seenMultipleSolutionTutorial)
            { d.seenMultipleSolutionTutorial = true; carried++; }
            if (p.DtSelector && !d.seenDTSelectorPrompt)
            { d.seenDTSelectorPrompt = true; carried++; }
            if (p.DtStreak && !d.seenDTStreakTutorial)
            { d.seenDTStreakTutorial = true; carried++; }
            if (p.DtBadges && !d.seenDTAllBadgesEarnedPrompt)
            { d.seenDTAllBadgesEarnedPrompt = true; carried++; }

            Plugin.Logger.LogInfo(carried > 0
                ? $"carried {carried} already-answered prompt(s) into the run"
                : "no answered prompts to carry over - the run will ask as a "
                  + "fresh install would, and will remember the answers");
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"could not carry the prompt flags: {e.Message}");
        }
    }

    /// <summary>
    /// Say what is actually in memory after the swap.
    ///
    /// Worth logging every time: the failure this guards against - campaign
    /// data still resident and about to be written into the run's file - is
    /// invisible until it has already happened.
    /// </summary>
    private static void ReportLoadedSave()
    {
        try
        {
            var data = SaveSystem.data;
            if (data == null)
            {
                Plugin.Logger.LogWarning("no save data loaded");
                return;
            }
            var entries = data.levelCompletionData?.Count ?? 0;
            Plugin.Logger.LogInfo($"active save now holds {entries} completion entries");
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"could not inspect the loaded save: {e.Message}");
        }
    }

    /// <summary>
    /// Back to the campaign save. Called on disconnect so the title screen
    /// shows the player's real progress again rather than the run's.
    /// </summary>
    internal static void End()
    {
        if (_active == null) return;

        Plugin.Logger.LogInfo($"save redirect cleared, back to {SaveNames.Vanilla}");
        _active = null;

        try
        {
            SaveSystem.LoadGame();
        }
        catch (Exception e) when (IsAlreadyCompletedTask(e))
        {
            // Same benign case as in Begin: LoadGame re-completes a
            // TaskCompletionSource that startup already completed. The data
            // still loads.
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"could not reload the campaign save: {e.Message}");
        }

        ReportLoadedSave();
    }

    /// <summary>
    /// Copy the campaign save aside, once ever.
    ///
    /// Redundant if the redirect works, which is the point - it is the thing
    /// that helps if the redirect has a bug. Timestamped and never overwritten,
    /// so a later bad run cannot destroy an earlier good backup.
    /// </summary>
    private static void BackUpCampaignSaveOnce()
    {
        if (_backupChecked) return;
        _backupChecked = true;

        try
        {
            var path = CampaignSavePath();
            if (path == null || !File.Exists(path))
            {
                Plugin.Logger.LogInfo("no campaign save to back up");
                return;
            }

            // Once EVER, not once per launch. A per-process flag looked right
            // and produced a new backup on every start - three of them in one
            // testing session, all identical, quietly filling the save folder.
            var directory = Path.GetDirectoryName(path);
            var pattern = Path.GetFileName(path) + ".backup-*";
            if (directory != null && Directory.GetFiles(directory, pattern).Length > 0)
            {
                return;
            }

            var stamp = DateTime.Now.ToString("yyyyMMdd-HHmmss");
            var backup = $"{path}.backup-{stamp}";
            if (File.Exists(backup)) return;

            File.Copy(path, backup);
            Plugin.Logger.LogInfo($"campaign save backed up to {Path.GetFileName(backup)}");
        }
        catch (Exception e)
        {
            // A failed backup must not stop the player connecting - the
            // redirect is what actually protects the save.
            Plugin.Logger.LogWarning($"could not back up the campaign save: {e.Message}");
        }
    }

    /// <summary>
    /// The benign "already completed" case.
    ///
    /// Matched on the MESSAGE, not the type: the exception crosses the IL2CPP
    /// boundary wrapped in an Il2CppException, so catching InvalidOperationException
    /// never fired and the warning kept appearing for something harmless.
    /// </summary>
    private static bool IsAlreadyCompletedTask(Exception e)
        => e.Message.Contains("final state", StringComparison.Ordinal);

    /// <summary>
    /// The folder the game keeps saves in.
    ///
    /// Taken from the game's own answer rather than rebuilt from an
    /// AppData guess, so it stays right on whatever platform layout the game
    /// decides on. Note GetSavePath returns a FULL FILE PATH, not a directory -
    /// treating it as one produced ".../save1.json/save1.json" and a backup
    /// that silently wrote nothing.
    /// </summary>
    private static string? GameDirectory()
    {
        try
        {
            // The campaign path, with the redirect off: while a run is on,
            // GetSavePath answers with the run's file inside our subfolder.
            var path = CampaignSavePath();
            return string.IsNullOrEmpty(path) ? null : Path.GetDirectoryName(path);
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"could not resolve the save folder: {e.Message}");
            return null;
        }
    }

    private static bool _modDirectoryReady;

    /// <summary>
    /// Where every file of ours lives: the Archipelago subfolder of the save
    /// folder (SaveNames.Folder), created on first use. The first call in a
    /// launch also moves in any file an older build left in the top level,
    /// before anything reads one - which clears the Steam Cloud quota for an
    /// existing player and lets a run started on an older build resume.
    /// </summary>
    internal static string? ModDirectory()
    {
        var game = GameDirectory();
        if (game == null) return null;

        var mod = Path.Combine(game, SaveNames.Folder);
        if (_modDirectoryReady) return mod;

        try
        {
            Directory.CreateDirectory(mod);
            MoveLegacyFiles(game, mod);
            _modDirectoryReady = true;
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"could not prepare {SaveNames.Folder}/ in the save folder: {e.Message}");
        }
        return mod;
    }

    /// <summary>
    /// Move our top-level files into the subfolder. Never overwrites: a file
    /// already there wins, and the old one is left where it is and said so.
    /// </summary>
    private static void MoveLegacyFiles(string game, string mod)
    {
        foreach (var path in Directory.GetFiles(game))
        {
            var name = Path.GetFileName(path);
            if (!SaveNames.IsLegacyFile(name)) continue;

            var target = Path.Combine(mod, name);
            if (File.Exists(target))
            {
                Plugin.Logger.LogWarning(
                    $"save folder: {name} is in both places; {SaveNames.Folder}/ is used, the old one left alone");
                continue;
            }

            File.Move(path, target);
            Plugin.Logger.LogInfo($"save folder: moved {name} into {SaveNames.Folder}/, out of the Steam Cloud");
        }
    }

    /// <summary>
    /// The full path of the CAMPAIGN save.
    ///
    /// GetSavePath already returns a complete file path, filename and
    /// extension included - despite the name, it is not a directory. Combining
    /// it with GetSaveFilename produced ".../save1.json\save1.json", which
    /// does not exist, so the backup silently did nothing.
    ///
    /// It also honours the redirect, which is exactly why the redirect works
    /// at all: patching GetSaveFilename is enough to move every read and write.
    /// The redirect is therefore turned off around this call so the answer is
    /// the game's own.
    /// </summary>
    private static string? CampaignSavePath()
    {
        try
        {
            var was = _active;
            _active = null;
            var path = SaveSystem.GetSavePath(false);
            _active = was;

            return string.IsNullOrEmpty(path) ? null : path;
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"could not resolve the save path: {e.Message}");
            return null;
        }
    }

    /// <summary>
    /// The redirect, on GetSavePath.
    ///
    /// THIS is the method that matters. Patching GetSaveFilename alone looked
    /// right and was not enough: SaveGame() went on writing to save1.json, and
    /// a test that wrote progress while connected modified the campaign save.
    /// GetSavePath does not build its answer by calling GetSaveFilename, so
    /// the filename patch never reached the write path.
    ///
    /// Rewriting the last path component rather than rebuilding the path keeps
    /// the game's own directory, extension and platform handling intact - we
    /// only change WHICH file inside it.
    /// </summary>
    [HarmonyPatch(typeof(SaveSystem), nameof(SaveSystem.GetSavePath))]
    [HarmonyPostfix]
    private static void RedirectSavePath(ref string __result)
    {
        if (_active == null || string.IsNullOrEmpty(__result)) return;

        try
        {
            var directory = Path.GetDirectoryName(__result);
            var extension = Path.GetExtension(__result);
            if (string.IsNullOrEmpty(directory)) return;

            // Into our subfolder (SaveNames.Folder), created by Begin.
            __result = Path.Combine(directory, SaveNames.Folder, _active + extension);
        }
        catch (Exception e)
        {
            // Leaving __result alone means THIS save goes to the campaign save,
            // the one outcome this class exists to prevent - so it is loud, and
            // the run ends so no later save can follow it there.
            //
            // Queued, not called: DisconnectNow ends the redirect, which
            // reloads the save, and this is running inside the game's own
            // GetSavePath. _active is cleared now so the frames before the
            // disconnect lands do not redirect half the save calls.
            Plugin.Logger.LogError(
                $"COULD NOT REDIRECT THE SAVE PATH, ending the run to protect "
                + $"the campaign save: {e.Message}");
            _active = null;
            Hub.OnMainThread(() => Plugin.DisconnectNow("save redirect failed"));
        }
    }

    /// <summary>
    /// Kept alongside the path patch because other code asks for the name on
    /// its own, and the two must not disagree about which save is in use.
    /// </summary>
    [HarmonyPatch(typeof(SaveSystem), nameof(SaveSystem.GetSaveFilename))]
    [HarmonyPostfix]
    private static void RedirectSaveFilename(ref string __result)
    {
        if (_active != null) __result = _active;
    }

    /// <summary>The one object MirrorSettingsToCampaign copies across.</summary>
    private const string PrefsKey = "playerPrefs";

    /// <summary>
    /// A solution reached the run's save: Checks reads it on the next frame
    /// (Checks.NoteSaveWritten). Both the record and the write, as the Seeing
    /// Stars Boss's phases are recorded during play with no completion.
    /// </summary>
    [HarmonyPatch(typeof(SaveData), nameof(SaveData.SaveLevelData))]
    [HarmonyPostfix]
    private static void AfterSaveLevelData()
    {
        if (_active != null) Checks.NoteSaveWritten();
    }

    [HarmonyPatch(typeof(SaveSystem), nameof(SaveSystem.SaveGame))]
    [HarmonyPostfix]
    private static void AfterSaveGame()
    {
        if (_active != null) Checks.NoteSaveWritten();
    }

    /// <summary>
    /// Copy the player's SETTINGS back to the campaign save after every save.
    ///
    /// The redirect above moves every write into the run's file, and the
    /// game keeps display and accessibility settings in the same file as
    /// progress. So changing the resolution during a run wrote it to
    /// save_ap_&lt;slot&gt;_&lt;seed&gt;.json, and the next launch - which reads
    /// save1.json, because no run exists yet - came up on the old one.
    ///
    /// droha, after three goes at this: "it's not saving my settings. I turn
    /// full screen off, I set the resolution to 720p, and when I open it it's
    /// full screen off, 1080p." Fullscreen looked like it stuck only because
    /// it had been edited into save1.json by hand.
    ///
    /// SETTINGS ONLY, and that is the whole design. The rule everywhere else
    /// in this file is that a run never writes the campaign save, because
    /// nothing a run does should be able to touch the player's progress. This
    /// is the one deliberate exception, and it stays honest by copying a
    /// single named object: playerPrefs in, nothing else touched, progress
    /// read straight back out of the file and written again unchanged.
    /// </summary>
    [HarmonyPatch(typeof(SaveSystem), nameof(SaveSystem.SaveGame))]
    [HarmonyPostfix]
    private static void MirrorSettingsToCampaign()
    {
        if (_active == null || _creating) return;

        try
        {
            // The run's save sits in our subfolder and the campaign save in
            // the folder above it, so each is asked for on its own.
            var runPath = SaveSystem.GetSavePath(false);
            var campaign = CampaignSavePath();
            if (string.IsNullOrEmpty(runPath) || string.IsNullOrEmpty(campaign)) return;
            if (!File.Exists(campaign) || !File.Exists(runPath)) return;

            var run = Newtonsoft.Json.Linq.JObject.Parse(Decode(runPath));
            var prefs = run[PrefsKey];
            if (prefs == null) return;

            var campaignText = Decode(campaign);
            var mine = Newtonsoft.Json.Linq.JObject.Parse(campaignText);
            if (Newtonsoft.Json.Linq.JToken.DeepEquals(mine[PrefsKey], prefs))
            {
                return;                       // nothing changed; do not write
            }

            WriteSettings(campaign, campaignText, mine, prefs);
            Plugin.Logger.LogInfo(
                "save: copied the player's settings back to the campaign save");
        }
        catch (Exception e)
        {
            // Cosmetic in the worst case - the settings simply do not follow.
            // Never fatal, and never allowed to disturb the save that just
            // succeeded.
            Plugin.Logger.LogWarning($"save: could not mirror settings: {e.Message}");
        }
    }

    /// <summary>
    /// Copy the campaign save's settings INTO the run's file, before it loads.
    ///
    /// The mirror below sends settings the other way, after every save. Both
    /// directions are needed for them to be one setting rather than two that
    /// happen to agree: without this, changing the resolution outside a run
    /// would be undone the moment a run started, because the run file still
    /// held the old value.
    ///
    /// Does nothing when the run file does not exist yet. The game creates a
    /// new run's file fresh - no campaign progress, and not quite the
    /// campaign's settings (resolution came in as 0 where the campaign had
    /// 19, measured 2026-09-25) - so Begin writes it once and calls this
    /// again (GiveNewRunTheCampaignSettings).
    /// </summary>
    private static void SyncSettingsIntoRun()
    {
        if (_active == null) return;

        try
        {
            // GetSavePath is already redirected by the time Begin runs, so it
            // answers with the run's path; the campaign's is asked for apart.
            var runPath = SaveSystem.GetSavePath(false);
            var campaign = CampaignSavePath();
            if (string.IsNullOrEmpty(runPath) || string.IsNullOrEmpty(campaign)) return;
            if (!File.Exists(campaign) || !File.Exists(runPath)) return;

            var mine = Newtonsoft.Json.Linq.JObject.Parse(Decode(campaign));
            var prefs = mine[PrefsKey];
            if (prefs == null) return;

            var runText = Decode(runPath);
            var run = Newtonsoft.Json.Linq.JObject.Parse(runText);
            if (Newtonsoft.Json.Linq.JToken.DeepEquals(run[PrefsKey], prefs)) return;

            WriteSettings(runPath, runText, run, prefs);
            Plugin.Logger.LogInfo(
                "save: carried the player's settings into the run's save");
        }
        catch (Exception e)
        {
            Plugin.Logger.LogWarning($"save: could not carry settings in: {e.Message}");
        }
    }

    /// <summary>
    /// The game's save format: UTF-8 with a BOM, every codepoint shifted up
    /// by 11. Obfuscation rather than encryption - the first bytes decode to
    /// {"guid".
    /// </summary>
    private static string Decode(string path)
    {
        var raw = File.ReadAllText(path, new UTF8Encoding(true));
        var chars = raw.ToCharArray();
        for (int i = 0; i < chars.Length; i++) chars[i] = (char)(chars[i] - 11);
        return new string(chars);
    }

    /// <summary>
    /// Put one settings object into a save, touching nothing else.
    ///
    /// SPLICED, NOT RE-SERIALISED. Parsing the whole document and writing it
    /// back out to move a single key puts every other value through a parse
    /// and a re-serialise too, so a number the game wrote as "1.0" can come
    /// back as "1" and key order can shift. That is the mod rewriting bytes
    /// nobody asked it to touch, in a file holding someone's progress.
    ///
    /// The re-serialise is still there as a FALLBACK, because a save the
    /// splice cannot read confidently is not a reason to drop the settings
    /// on the floor - it just stops being the quiet option, and says so.
    /// </summary>
    private static void WriteSettings(string path, string original,
                                      Newtonsoft.Json.Linq.JObject parsed,
                                      Newtonsoft.Json.Linq.JToken prefs)
    {
        var replacement = prefs.ToString(Newtonsoft.Json.Formatting.None);
        var spliced = SettingsSplice.Replace(original, PrefsKey, replacement);

        if (spliced == null)
        {
            parsed[PrefsKey] = prefs;
            spliced = parsed.ToString(Newtonsoft.Json.Formatting.None);
            Plugin.Logger.LogWarning(
                $"save: could not find the settings object in "
                + $"{Path.GetFileName(path)}, so the whole file was rewritten");
        }

        Encode(path, spliced);
    }

    /// <summary>
    /// Write a save so that a crash cannot leave a half-written one.
    ///
    /// TEMP FILE, READ BACK, THEN MOVE. The old version wrote straight over
    /// the target with File.WriteAllText, and the target here can be the
    /// player's CAMPAIGN save - so a crash or a power cut partway through
    /// took their progress with it. The mod's own scratch files, RunState and
    /// SlotCache, were already careful in exactly this way; the one write
    /// that touched something irreplaceable was the one that was not.
    ///
    /// The read-back is cheap and catches what a move alone cannot: a partial
    /// write that still closed the file, an encoding that did not round-trip,
    /// a disk that quietly dropped the tail. If what comes back is not what
    /// went out, the temp file is discarded and the original is still there,
    /// untouched.
    /// </summary>
    private static void Encode(string path, string text)
    {
        var chars = text.ToCharArray();
        for (int i = 0; i < chars.Length; i++) chars[i] = (char)(chars[i] + 11);
        var encoded = new string(chars);

        // A suffix of our own, so this can never collide with the game's own
        // temp file for the same save.
        var temp = path + ".aptmp";

        try
        {
            File.WriteAllText(temp, encoded, new UTF8Encoding(true));

            if (Decode(temp) != text)
            {
                throw new IOException(
                    "the file did not read back as it was written");
            }

            File.Move(temp, path, overwrite: true);
        }
        catch
        {
            try
            {
                if (File.Exists(temp)) File.Delete(temp);
            }
            catch
            {
                // Leaving a stray .aptmp behind is untidy. Losing the save is
                // not, and the original is what matters here.
            }
            throw;
        }
    }
}
