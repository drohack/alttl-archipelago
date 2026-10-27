"""Install the release the way a player does, and play a short run to the end.

Every other harness here tests the working tree. This one tests the RELEASE:
the mod from its zip, the world from its .apworld with no loose copy anywhere,
a seed generated from a yaml, a real MultiServer, and a run played to the
credits. It is the only test that would catch a release that is broken only
as a release.

    PYTHONUNBUFFERED=1 py -3.13 -u tools/release_e2e.py 2>/dev/null

    --clean-only   put the install back to vanilla and stop
    --assets DIR   where the three release files are (default release-test)

The manual equivalent, and what each log line proves, is in
docs/dev/release-testing.md.

THE RUN: 15 puzzles (the option's floor is 10), beat all 15. Small enough to finish
in minutes, and more than one pack means the progression actually has to work
- some puzzles open at the start, and the rest arrive only if packs are
received and applied.

IT CLEANS FIRST, NOT AFTER. Re-running is therefore always valid whatever
state the last run left behind, and the install is left working so a person
can look at it. `--clean-only` is how you get back to vanilla.

WHAT IT NEVER TOUCHES: save1.json, the campaign. Its progress fields are read
before the run and compared after (campaign_progress), and that comparison is
one of the assertions - a
randomized run writing into the player's own save is the worst thing this mod
could do, and it is invisible unless something checks.

DevTools stays installed, because the run is driven through its command file.
That is a separate plugin the randomizer knows nothing about; it is never
shipped, and it does not participate in anything being asserted here.
"""
import argparse
import atexit
import collections
import hashlib
import functools
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness_env import (BEPINEX_DIR, CONFIG_DIR, EXE, GAME, MOD_STATE_FILES,
                         SAVE_DIR, SCREEN_KEY, close_game,
                         ensure_no_steam_relaunch, mod_files,
                         restore_snapshot, take_snapshot)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(GAME, "BepInEx", "LogOutput.log")
#: Where keep_log copies the game log, next to the server logs.
KEPT_LOGS = os.path.join(REPO, "testserver", "logs")
CMD = os.path.join(GAME, "BepInEx", "alttl-devtools-commands.txt")
PLUGIN_DIR = os.path.join(GAME, "BepInEx", "plugins", "ALTTLArchipelago")
MOD_CONFIG = os.path.join(CONFIG_DIR, "droha.alttl.archipelago.cfg")
DEVTOOLS_CONFIG = os.path.join(CONFIG_DIR, "droha.alttl.devtools.cfg")
CAMPAIGN = os.path.join(SAVE_DIR, "save1.json")

AP = os.path.join(REPO, "Archipelago")
PORT = 38281
SLOT = "droha"

#: Run size. The full run is a RELEASE GATE - a real game, a real
#: MultiServer, every puzzle played to the credits. It is the wrong tool for
#: "did this edit break anything".
#:
#: --quick answers that question instead: no throwaway arrow session,
#: ability locks off, cat traps off, every correctness check kept - the
#: error census, the mod-versus-harness reconciliation, the campaign-save
#: isolation. What it gives up is the arrow and the pause-menu Exit, which
#: need a second session; the launch-count check expects one launch instead
#: of two.
#:
#: PUZZLES is never reassigned, by --quick or by anything else, so the
#: speedup quick buys is the second session and the stalls, not a shorter run.
PUZZLES = 15

#: Requested pack size: the option's floor, for as many packs as the run can
#: carry. How many that BUYS is items._pack_cap's call, not ours - it is
#: round(puzzle_count * 0.18), so the opening and the pack count both come
#: from the generator's boundaries. 15 puzzles at 5 is [5, 10, 15]: the free
#: opening and two packs. The checks read the generator's boundaries rather
#: than assert a pack count of their own.
PACK_SIZE = 5

#: solve_level writes this into the text it returns when a level has no
#: unsolved controllers left and the game still will not complete it. One
#: constant for the writer and the reader (play() greps for it), so the two
#: cannot drift apart; self_test asserts it is used on both sides.
EXHAUSTED_MARK = "harness: level exhausted, no completion"

#: Written into the transcript when the harness starts going back over levels
#: it has already beaten, so the phase is visible when reading a run. Nothing
#: is excluded on the strength of it, the error census included.
REVISIT_MARK = "harness: revisit pass begins"

#: Written when a Skip was about to land on a level other than the one it
#: was bought for; the run stops there and a check fails on it.
WRONG_SKIP_MARK = "harness: STOPPED - a Skip would have landed on the wrong level"

#: Written when a Skip did nothing: the game never skipped and the mod did not
#: release the slot. The run stops there and a check fails on it.
NOT_USED_MARK = "harness: STOPPED - a Skip did nothing"

#: The mod's line when it presses the retry panel's arrow itself: a level built
#: for the panel with nothing left to find (RetryPanel).
AUTO_ARROW_MARK = "has nothing left to find - pressing the arrow"
#: The mod's lines when it moves on by itself (RetryPanel): pressing a shown
#: panel's arrow, or moving on from one it never showed.
AUTO_MOVE_MARKS = (AUTO_ARROW_MARK, "has nothing left to find - moving on without the panel")

#: The mod's verdict on a Skip request, one of which it always writes. The
#: harness waits for these, not for any `skip:` line: DevTools' own
#: `skip: calling MainMenu.SkipLevel` matched that before the game had acted.
SKIP_VERDICTS = ("skip: spent one", "skip: not used", "skip: refused",
                 "skip: waiting for the game")

#: Written when a visit was not the paper plan's. The run stops there.
OFF_PLAN_MARK = "harness: STOPPED - the run left its paper plan"


def skip_outcome(text):
    """What a Skip request did, from the mod's lines: "spent", "not used",
    "refused", "waiting", or None if it said nothing. Pure.

    The mod charges once the Skip has done something: the game skipped (the
    payout lands inside SkipLevel, so `spent one` follows it), or, where the
    game will not skip, the mod released the slot itself.
    `waiting` means the game may still skip late; if nothing lands, the Skip
    did nothing. `not used` is matched too, though Skips.cs writes no such
    line.
    """
    if "skip: not used" in text:
        return "not used"
    if "skip: spent one" in text:
        return "spent"
    if "skip: refused" in text:
        return "refused"
    if "skip: waiting for the game" in text:
        return "waiting"
    return None


def active_level(text):
    """(levelId, index, loaded) from the last DevTools `state:` line, or None.

    `state: gameState=... activeLevel=Pencils (Randomized) index=999 ...
    loaded=True transitioning=False`. Pure.
    """
    found = None
    for line in text.splitlines():
        if "state: gameState=" not in line or "activeLevel=" not in line:
            continue
        rest = line.split("activeLevel=", 1)[1]
        if " index=" not in rest:
            continue
        level_id, tail = rest.split(" index=", 1)
        index = tail.split()[0]
        if not index.lstrip("-").isdigit():
            continue
        found = (level_id, int(index), "loaded=True" in tail)
    return found


def skip_target_ok(text, index):
    """Would a Skip land on level `index`? Pure.

    `text` is everything logged since the level was opened. The level must
    be the loaded one, AND nothing may have completed it this visit: after
    a completion the mod queues the next slot, and `state` keeps reporting
    the finished level until the completion screen ends (probe-skip-beaten
    --target pencils shows it), so a Skip sent then lands on the next level.
    """
    if "LevelComplete " in text or "navigation: next" in text:
        return False
    now = active_level(text)
    return now is not None and now[1] == index and now[2]


def await_skip_target(log, index, tries=10):
    """Ask the game what is running until level `index` has finished loading
    or something else is running. Returns the state text; judge it with
    skip_target_ok."""
    text = ""
    for _ in range(tries):
        log.new()
        dev("state", 0.5)
        got = log.wait(["state: gameState"], 4, 6, "the level state")
        text += got
        now = active_level(got)
        if now is not None and (now[1] != index or now[2]):
            break
    return text

#: The game's credits "level". The mod finds the credits by IsCredits at
#: runtime, not by this number, and nothing in this file reads it.
#: The seed's own finale once play() has its plan (slot_data "credits"): with a
#: DLC on, the generator may end the run on that DLC's credits.
CREDITS_LEVEL_INDEX = 84

#: The three finales by level id (DevTools level dump, isCredits).
FINALE_INDEX = {"Credits": 84, "DLC1 Credits": 1129, "DLC2 Credits": 1233}
MAX_ROUNDS = 60

QUICK = False

#: --steady: cat traps off, the run without trap resets. See the flag's help.
STEADY = False

#: --dlc plays the same run out of DLC content instead of the base game.
#:
#: The whole gate over DLC puzzles, which is what tools/probe-dlc.py does
#: not cover: that probe launches one level and stops, where this plays a
#: run to the credits and asserts the goal reaches the server. The parts
#: most likely to differ are the ones AFTER a solve - pack progression,
#: the beaten count, the credits card - and none of those care which
#: puzzle it was until they do.
DLC = False

#: --only-arrow: run steps 1-5 (install, seed, the arrow session) and stop
#: with the arrow's two verdicts - one gate part on its own.
ONLY_ARROW = False

TOTAL = 7


#: While play() runs: a callable giving (puzzles beaten, puzzles in the
#: run, this visit, visits in the seed's paper plan).
_progress = None

#: The phase play() runs in, the long one; its lines carry the counts.
PLAY_PHASE = 6

#: What each of the TOTAL steps is, so `[gate 2/3]` never reads as progress.
PHASE_NAMES = {1: "clean", 2: "assets", 3: "world", 4: "seed", 5: "arrow",
               6: "play", 7: "save"}

#: Steps 1 to SETUP_PHASES prepare the install and the seed; the rest are
#: the test itself.
SETUP_PHASES = 4


def set_progress(source):
    """Make play-phase lines carry visit and puzzle totals, or stop."""
    global _progress
    _progress = source


def say(phase, msg):
    """One progress line, every counter with its total.

    Setup: `[setup 2/4 assets]`. The test: `[gate 1/3 arrow]`, and during
    play `[gate visit 4/17 | 2/15 beaten]`, the visit counted against the
    seed's paper plan, so one line says how far along the run is.
    """
    name = PHASE_NAMES.get(phase, "")
    if phase == PLAY_PHASE and _progress is not None:
        beaten, total, visit, planned = _progress()
        head = f"[gate visit {visit or '-'}/{planned} | {beaten}/{total} beaten]"
    elif phase <= SETUP_PHASES:
        head = f"[setup {phase}/{SETUP_PHASES} {name}]".replace(" ]", "]")
    else:
        head = (f"[gate {phase - SETUP_PHASES}/{TOTAL - SETUP_PHASES} {name}]"
                .replace(" ]", "]"))
    print(f"{head} {msg}", flush=True)


def round_line(current, level_id, outcome, open_slots, total):
    """The end-of-visit line: the level first, the bookkeeping after it."""
    return f"{level_id} {outcome} (slot {current}, {open_slots} of {total} open)"


def check_lines(results):
    """The final verdicts, numbered: `[check 12/27] PASS  name`. Pure."""
    return [f"[check {n}/{len(results)}] {'PASS' if ok else 'FAIL'}  {name}"
            for n, (name, ok) in enumerate(results, 1)]


def off_plan(visit, level_id, planned):
    """Why visit `visit` (1-based) is not the paper plan's, or None. Pure."""
    if visit > len(planned):
        return (f"visit {visit} is past the plan's {len(planned)} "
                f"({level_id})")
    want = planned[visit - 1]["level"]
    if want != level_id:
        return f"visit {visit} should be {want}, but the harness chose {level_id}"
    return None


def first_clearable(numbers, judge, report):
    """The first seed number `judge` accepts, reporting every verdict, or
    None. `judge(n)` returns (clears, lines). Pure apart from `report`."""
    for number in numbers:
        clears, lines = judge(number)
        for line in lines:
            report(line)
        if clears:
            return number
    return None


#: Every line this gate prints also lands here, overwritten at the start of
#: each run, so a run in progress can be watched without a status bar. A
#: FIXED path is the point: open it once in an editor and it reloads as it
#: grows.
PROGRESS = os.path.join(REPO, "testserver", "logs", "e2e-progress.txt")


class Tee:
    """stdout that also writes the transcript to a file.

    Wraps the stream rather than replacing it, so the console still streams
    normally and a caller's own redirect keeps working. Every write is
    flushed: a watcher tailing the file should see a line when it is printed,
    not when a block buffer happens to fill.

    A failure to write the copy must never take the run down with it - the
    file is a convenience and the gate is the point - so the file side is
    wrapped and swallowed while the real stream is not.
    """

    def __init__(self, stream, path):
        self.stream = stream
        self.file = None
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self.file = open(path, "w", encoding="utf-8", errors="replace")
        except Exception as e:
            stream.write(f"could not open {path}: {e}\n")

    def write(self, text):
        n = self.stream.write(text)
        if self.file is not None:
            try:
                self.file.write(text)
                self.file.flush()
            except Exception:
                self.file = None
        return n

    def flush(self):
        self.stream.flush()
        if self.file is not None:
            try:
                self.file.flush()
            except Exception:
                self.file = None

    def isatty(self):
        return self.stream.isatty()


def sha(path):
    if not os.path.isfile(path):
        return None
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def read_save(path):
    """Decode one of the game's save files.

    They are UTF-8 with a BOM and every codepoint shifted up by 11, which is
    obfuscation rather than encryption - the first bytes decode to {"guid".
    """
    if not os.path.isfile(path):
        return None
    try:
        text = open(path, encoding="utf-8-sig").read()
        return json.loads("".join(chr(ord(c) - 11) for c in text))
    except Exception:
        return None


#: Fields in the campaign save that are not campaign PROGRESS, so a run
#: moving them is not the failure this check exists to catch. Everything that
#: carries progress is still compared: levelCompletionData,
#: archiveCompletionData, lastPlayedLevels, newGamePlus and the rest.
#:
#: - saveTimestamp changes on any write at all.
#: - dailyTidyProgress rolls its own calendar forward: the game appends one
#:   history entry per day it has not seen yet, at LAUNCH, before an
#:   Archipelago session exists and so before SaveRedirect is armed. Vanilla
#:   does this with or without the mod. The daily count is pinned separately.
#: - playerPrefs: SaveRedirect.MirrorSettingsToCampaign copies it from the run
#:   save into the campaign save ON PURPOSE, so volume and resolution changes
#:   made inside a run are kept (the harness itself sets a window size).
#:   SettingsSpliceTests in Core asserts the splice touches playerPrefs and
#:   nothing else, which is what makes ignoring it safe here.
#: - installedDlc: the game records which DLC it authenticated at startup, so
#:   the first launch after buying one rewrites it. The mod never writes it
#:   (Connection.InstalledDlcOrNull only READS DLCManager.DLCInfo), and the
#:   game saves with the mod parked too.
IGNORED_CAMPAIGN_FIELDS = ("saveTimestamp", "dailyTidyProgress",
                           "playerPrefs", "installedDlc")


def campaign_progress(path):
    """What a run must never touch, as a comparable value.

    NOT a hash of the file: the game rolls the daily calendar forward at
    launch (see IGNORED_CAMPAIGN_FIELDS), so a hash fails the first run
    after midnight with nothing written by the run. So compare the fields
    that carry actual campaign progress, and pin the daily completion count
    separately - that one IS ours to protect, since a run finishing a
    995-1000 puzzle must not credit a real daily.
    """
    data = read_save(path)
    if data is None:
        return None
    kept = {k: v for k, v in data.items() if k not in IGNORED_CAMPAIGN_FIELDS}
    return json.dumps(kept, sort_keys=True)


def campaign_diff(before, after):
    """Which top-level fields moved, for the failure line.

    A bare "the campaign progress is untouched: FAIL" says nothing about
    severity; naming the fields lets the reader judge it in one line.
    """
    if before is None or after is None:
        return "one of the saves could not be read"
    a = json.loads(before)
    b = json.loads(after)
    moved = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
    return ", ".join(moved) if moved else "nothing"


def dlc_completions(path):
    """DLC puzzles recorded in a save, by level id.

    There is no separate DLC save. The game keeps one file and
    levelCompletionData is a flat list - campaign chapters and DLC puzzles
    sit in the same array, distinguished only by a "DLC1 " or "DLC2 " prefix
    on the level id. So SaveRedirect, which rewrites GetSavePath wholesale,
    protects DLC progress too.

    campaign_progress already compares levelCompletionData, so a leak would
    fail the untouched check anyway; this makes the failure SAY "a DLC
    puzzle was written to the campaign save".
    """
    data = read_save(path)
    if data is None:
        return None
    rows = data.get("levelCompletionData") or []
    return sorted(r.get("levelId", "") for r in rows
                  if str(r.get("levelId", "")).startswith("DLC"))


def daily_completions(path):
    """The player's real daily-tidy completion count."""
    data = read_save(path)
    if data is None:
        return None
    progress = data.get("dailyTidyProgress") or {}
    return progress.get("CompleteCount")


def port_open(timeout=0.5):
    with socket.socket() as s:
        s.settimeout(timeout)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


class Log:
    """Reads the game log.

    BepInEx truncates LogOutput.log on every launch, so an offset taken
    before a launch points into the middle of a different file. Resetting
    when the file SHRINKS is not enough: between the launch and the first
    sample the new log can already have grown past the old size, and the
    reader then starts mid-file and misses the startup lines.

    So `before_launch()` DELETES the log. BepInEx recreates it, the offset is
    zero, and everything read afterwards provably belongs to this session.
    """

    def __init__(self):
        self.pos = 0

    def _size(self):
        try:
            return os.path.getsize(LOG)
        except OSError:
            return 0

    def before_launch(self):
        """Call with the game CLOSED, immediately before starting it.

        The delete is RETRIED and then insisted on. On Windows a process that
        has just exited can hold the handle a moment longer; if the remove
        fails, the file still holds the PREVIOUS session, and pos = 0 would
        make the reader consume all of it again as new, so every count taken
        from the transcript is off by one session. Setting pos to the current
        size instead is the mistake the class docstring warns about. So the
        only safe outcomes are "deleted" or "stop".
        """
        for attempt in range(30):
            try:
                os.remove(LOG)
                break
            except FileNotFoundError:
                break                # never existed; nothing to reset past
            except OSError:
                if attempt == 0:
                    print("      waiting for the game to release the log",
                          flush=True)
                time.sleep(0.5)
        else:
            raise RuntimeError(
                f"could not delete {LOG} after 15s - the game still holds it. "
                "Refusing to continue: the transcript would replay the "
                "previous session and every count taken from it would be wrong.")
        self.pos = 0

    def new(self):
        size = self._size()
        if size < self.pos:
            self.pos = 0
        if size == self.pos:
            return ""
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            f.seek(self.pos)
            text = f.read()
        self.pos = size
        return text

    def wait(self, needles, timeout, phase, what):
        got = ""
        end = time.time() + timeout
        last = 0
        while time.time() < end:
            got += self.new()
            if any(n in got for n in needles):
                return got
            if time.time() - last > 8:
                last = time.time()
                say(phase, f"waiting for {what} ({int(end - time.time())}s left)")
            # A tenth of a second, so a wait returns soon after its line lands.
            time.sleep(0.1)
        return got


def launch_game():
    """Start the game, muted from DevTools' first frame.

    The session `mute` (AudioListener.volume held at 0 until the game
    closes), never the MuteAudio config, which can outlive a test and silence
    the player's own play. Every tool should start the game through here
    (offline_test.py, offline-reconnect-test.py and repro-trap-freeze.py
    still start the exe themselves); DevTools `unmute` gives the sound back.
    The gate launches through here too, on top of its config mute that
    resets when it exits.

    THE ONLY PLACE THAT STARTS THE GAME (test_scheduler pins it), after
    ensure_no_steam_relaunch: a Steam relaunch reopens the game silently and
    a tool counting launches sees one it did not ask for.
    """
    ensure_no_steam_relaunch()
    proc = subprocess.Popen([EXE], cwd=GAME)
    dev("mute")
    return proc


def dev(cmd, settle=0.0):
    with open(CMD, "w", encoding="utf-8") as f:
        f.write(cmd)
    # DevTools reads the file every half second (its Update poll); a 0.05 s
    # poll here returns soon after it empties the file. 60 s ceiling.
    for _ in range(1200):
        try:
            if os.path.getsize(CMD) == 0:
                break
        except OSError:
            pass
        time.sleep(0.05)
    if settle:
        time.sleep(settle)


#: Errors the run is allowed to log, each one the game's own and explained
#: below. Before adding anything here, find the cause: an error tolerated as
#: "test-only" can hide a real mod bug.
KNOWN_ERRORS = (
    # Vanilla's own ReplayMenu.LevelSelect, about once per run. Letting the
    # game open its own level select is what gives the screen its Close
    # button and keeps MenuManager.TransitionMenuOut from throwing; the cost
    # is that the game itself raises a NullReferenceException on roughly one
    # call in eight against a run state it was never written for. Swallowing
    # it with a Harmony finalizer is WORSE - see
    # Navigation.BeforeReplayLevelSelect.
    "Il2CppInterop: During invoking native->managed trampoline",
    # The game's SkipTooltip.ControllerChanged reads
    # menuManager.ActiveMenu.transform out of play, and throws in the moment
    # between one menu and the next when an input device changes (input
    # reaching the game window during its menu changes). Matched on the frame
    # error_census names, so another handler throwing still fails.
    "(in SkipTooltip.ControllerChanged)",
    # DevTools boot: tears the old level down, then calls StartLevel, and the
    # game transitions out the interface it just lost (Player.log:
    # LevelInterface.<TransitionLevelOut> under LevelManager.StartLevel),
    # typically a boot over a level a Skip had finished; a player never
    # boots. The bare line carries no stack, so explain_from_player_log names
    # it, and only when every NullReferenceException stack in Player.log is
    # this one.
    "(TransitionLevelOut after a DevTools boot)",
)


def error_census(text, limit=15):
    """Every distinct error in the transcript, with counts, most frequent first.

    Grouped by signature rather than listed raw: one stale listener produces a
    hundred identical stack traces, and a hundred lines of the same thing is
    how a report gets skimmed instead of read. The signature is the message
    line, trimmed of the BepInEx prefix and of anything that varies per
    occurrence.
    """
    counts = {}
    context = {}
    lines = text.splitlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("[Error") and not stripped.startswith("[Fatal"):
            continue

        # "[Error  :     Unity] message" -> "Unity: message"
        source, _, message = stripped.partition("] ")
        source = source.split(":", 1)[-1].strip() if ":" in source else "?"
        message = message.strip()

        # Stack traces arrive as their own lines; the first line is the claim.
        signature = f"{source}: {message}"[:150]

        # Rewired words every handler's exception the same, so name the
        # frame that threw: the first `at` line after it that is not the
        # event plumbing.
        if "An exception occurred inside an event handler" in message:
            frame = next((l.strip()[3:].split(" (")[0] for l in lines[i + 1:i + 16]
                          if l.strip().startswith("at ")
                          and not l.strip().startswith(("at UnityEngine.", "at Rewired.",
                                                        "at GameEventManager."))), None)
            if frame:
                signature = f"{signature} (in {frame})"
        counts[signature] = counts.get(signature, 0) + 1

        # What led up to it, once per signature: the lines just before an
        # error usually say more about its cause than the count does.
        if signature not in context:
            before = [l.strip() for l in lines[max(0, i - 6):i] if l.strip()]
            context[signature] = before[-4:]

    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [(sig, n, context.get(sig, [])) for sig, n in ordered]


BARE_NRE = "Unity: NullReferenceException: Object reference not set to an instance of an object."


def player_exception_stacks(text):
    """(header, frames) for each exception Unity wrote to Player.log. Pure."""
    stacks, lines = [], text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith(" ") or "Exception: " not in line:
            continue
        frames = []
        for follow in lines[i + 1:]:
            if not follow.startswith("  at "):
                break
            frames.append(follow.strip()[3:])
        if frames:
            stacks.append((line.strip(), frames))
    return stacks


def is_boot_teardown_stack(frames):
    """The game transitioning out a level DevTools boot: just destroyed."""
    return (frames[0].startswith("LevelInterface+<TransitionLevelOut>")
            and any(f.startswith("LevelManager+<StartLevel>") for f in frames))


def explain_from_player_log(errors, player_text):
    """Name the bare NullReferenceException line by its Player.log stack.

    LogOutput carries Unity's exception line without its stack, so every
    NullReferenceException looks alike there. When every one in Player.log
    is the boot-teardown stack, the line is renamed to say so; any other
    stack leaves it as it was, unexplained. Pure.
    """
    nres = [frames for header, frames in player_exception_stacks(player_text)
            if header.startswith("NullReferenceException")]
    if not nres or not all(is_boot_teardown_stack(f) for f in nres):
        return errors
    return [((sig + " (TransitionLevelOut after a DevTools boot)") if sig == BARE_NRE else sig,
             n, ctx) for sig, n, ctx in errors]


def player_logs_text():
    """Unity's Player.log and Player-prev.log: the gate's two launches."""
    out = []
    for name in ("Player-prev.log", "Player.log"):
        try:
            with open(os.path.join(SAVE_DIR, name), encoding="utf-8", errors="replace") as fh:
                out.append(fh.read())
        except OSError:
            pass
    return "\n".join(out)


def unexplained(errors):
    """The errors that are NOT on the known list - the ones that fail a run."""
    return [e for e in errors
            if not any(known in e[0] for known in KNOWN_ERRORS)]


def daily_page_visits(text):
    """(times the game went to its Daily Tidy state, daily guard rescues). Pure."""
    states = text.count("SetGameState: DailyTidy_GameState")
    rescues = len(re.findall(r"daily guard: .*opening slot \d+", text))
    return states, rescues


def opened_under_the_panel(text):
    """The puzzles that loaded while the game was still in RetryUI_GameState,
    the post-level panel up over them, in order. Every route off the panel
    leaves that state first (Continue enters Gameplay), so a puzzle loading
    under it means a route skipped that step (e.g. a Skip on a level the game
    sends straight on). Pure."""
    found, under = [], False
    for line in text.splitlines():
        state = re.search(r"SetGameState: (\w+)", line)
        if state:
            under = state.group(1) == "RetryUI_GameState"
            continue
        loaded = re.search(r"Initialized Level: (.+)", line)
        if loaded and under:
            found.append(loaded.group(1).strip())
    return found


#: Levels whose runtime controllers are KNOWN to differ from the shipped
#: table, so the mod's audit is expected to complain about them.
#:
#: Not the same list as SurveyCrossCheckTests.KnownGaps: the C# test
#: compares two FILES (prefab against table) statically, while this one
#: watches what a level does when a player is in it, which can find
#: something the first cannot. The forceability fixture adds the rest below.
KNOWN_TABLE_GAPS = (
    "Books (Randomized)",
    "Desktop Computer",
    "MedicineCabinet",
    "Radial Dance Party",
    "Record Player",
    "TupperwareNesting",
    # TupperwareTower registers Foundation and Falling Blocks, both
    # StackableGrid, and the table lists only the Tower. DELIBERATE: they are
    # the tower's mechanism rather than objectives, they never raise a solved
    # event, and as locations they could never be earned
    # (tools/probe-dead-controllers.py). The level still requires Grids
    # through extraAbilities, because the falling blocks are dimmed without
    # it. Putting the two locations back would re-create two checks no player
    # can collect.
    "TupperwareTower",
    # Forcing KeysDraggables and DrawerController completes it before Dining
    # Room, Parking Lot and Landscape ever register; for a player they
    # register in that order (hand-tested).
    "DLC1 Boss",
)


#: Part locations forcing never collects, because forcing another controller
#: completes the level first; only a Skip releases one. Empty: a part like
#: that is made notALocation in levels.json once play confirms it never fires
#: for a player either. Kept for the next one, measured before it is added.
KNOWN_EARLY_COMPLETE = frozenset()

#: Levels that register NO controller until a player starts them, so forcing
#: has nothing to solve and collects nothing there. Radial Dance Party's
#: dances register one at a time as each is played (hand-tested). Every
#: location here is unforceable, so a seed holding one never clears on paper
#: and the seed walk moves on. Played by hand.
KNOWN_NOTHING_TO_FORCE = frozenset({"Radial Dance Party"})

#: Levels the harness cannot force to completion, so a Skip is the only way it
#: has to finish the slot. Asserted, not merely tolerated - see the two checks
#: on the skip record.
#:
#: `solve` sets a controller's solved flag and dispatches the event. That
#: finishes most levels and does NOT finish these: the level is EXHAUSTED -
#: every controller solved, no LevelComplete - and the harness spends a Skip,
#: which is what a player stuck on that puzzle would do anyway.
#:
#: THIS LIST IS A LEDGER OF WHAT IS UNPROVEN, not a list of things that are
#: fine. A level here is beaten in the transcript without ever having been
#: solved, so the gate says nothing about whether a human can finish it. That
#: is a manual item in docs/dev/release-testing.md, deliberately not automated.
#:
#: Adding a name here is a decision to stop testing that level's solve path.
#: Measure first - the far likelier cause of a new entry is a regression in
#: solve routing or ability gating, which is exactly what the check is for.
KNOWN_UNFORCEABLE = (
    # Registers Foundation, Tower and Falling Blocks; only the Tower is an
    # objective. Solving it leaves the tower standing but the level unfinished
    # - see KNOWN_TABLE_GAPS above for why the other two are not locations.
    # Finished by hand holding exactly the table's abilities, nothing dimmed,
    # so the table is sufficient: the manual check in
    # docs/dev/release-testing.md.
    "TupperwareTower",
    # Finished by hand holding the table's abilities (the manual check in
    # docs/dev/release-testing.md). The harness cannot finish
    # it because of `Computer Errors` - a sequence you start and finish rather
    # than an arrangement you tidy (zero objects, dependsOn Computer Desktop,
    # needs Gadgets). Forcing its solved flag sets a bit for a sequence that
    # never ran: controllers at solved=True with no LevelComplete. Not a phase
    # level - levelClass is `DesktopComputer`.
    "Desktop Computer",
)


def _scenery_only_levels():
    """Levels whose every controller is scenery (abilities.json notPuzzles)."""
    data = os.path.join(REPO, "apworld", "alttl", "data")
    with open(os.path.join(data, "abilities.json"), encoding="utf-8") as f:
        scenery = set(json.load(f)["notPuzzles"])
    with open(os.path.join(data, "levels.json"), encoding="utf-8") as f:
        levels = json.load(f)["levels"]
    out = set()
    for level in levels:
        live = [c for c in level["controllers"] if not c.get("notALocation")]
        if live and all(c["type"] in scenery for c in live):
            out.add(level["levelId"])
    return frozenset(out)


#: Levels with no puzzle controller at all: every one is scenery, which
#: solve cannot force (see unsolved_controllers), so only a Skip finishes
#: them. Derived from the table so a new one cannot be missed.
SCENERY_ONLY = _scenery_only_levels()

def _forceability():
    """fixtures/forceability.jsonl by levelId: every level forced alone."""
    path = os.path.join(REPO, "fixtures", "forceability.jsonl")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    return {row["levelId"]: row for row in rows}


#: EVERY LEVEL, MEASURED ALONE: tools/probe-forceable.py --all, then --recheck
#: and --groups-rest, written to fixtures/forceability.jsonl. The per-level
#: facts below come from it rather than from one gate run each.
FORCEABILITY = _forceability()

#: Levels where forcing every controller, pass after pass, never finishes
#: the level. Their parts are forced like any other; only a Skip ends them.
FORCING_NEVER_FINISHES = frozenset(
    lid for lid, row in FORCEABILITY.items()
    if row["all"] is None and row["forceable"] > 0)

#: Every level only a Skip finishes. The yaml's starting Skips still follow
#: KNOWN_UNFORCEABLE alone, so a measured level moves no seed.
UNFORCEABLE = (frozenset(KNOWN_UNFORCEABLE) | SCENERY_ONLY
               | FORCING_NEVER_FINISHES)

#: Levels the game finishes on ONE group, whatever the table's Beaten asks
#: for: forcing that group completes the level, the mod banks the Beaten
#: token and withholds any Solution the logic has not reached (DLC2 Cupcakes:
#: Colors forced, Solution: Colors filed, Beaten banked). The rest
#: come from the forceability fixture, some with two or three such groups.
#: {levelId: groups that finish it alone}
KNOWN_COMPLETES_ON = {"DLC2 Cupcakes": frozenset({"Colors"})}
KNOWN_COMPLETES_ON.update({
    lid: frozenset(g for g, took in row["groups"].items() if took is not None)
    for lid, row in FORCEABILITY.items()
    if any(took is not None for took in row["groups"].values())})

#: The order a level's controllers register at load, which is the order
#: solve_level forces them in - so which group finishes it first.
CONTROLLER_ORDER = {lid: row["order"] for lid, row in FORCEABILITY.items()
                    if row.get("order")}

#: Levels that register fewer controllers at load than the table lists.
KNOWN_TABLE_GAPS = tuple(KNOWN_TABLE_GAPS) + tuple(sorted(
    lid for lid, row in FORCEABILITY.items()
    if row["atLoad"] < row["table"] and lid not in KNOWN_TABLE_GAPS))


def never_registered_parts():
    """{(levelId, group display)} forcing can never solve: groups whose
    controllers are not registered at load, on a level that completes in
    one pass with fewer controllers than its table - DLC1 Boss finishes on
    Keys and Drawer before Dining Room, Parking Lot and Landscape register.
    A level whose phases register pass by pass (TupperwareNesting) is not
    one of them."""
    _load_names()
    out = set()
    for lid, row in FORCEABILITY.items():
        if row.get("all") is None or (row.get("passes") or 1) > 1:
            continue
        if row.get("atLoad", 0) >= row.get("table", 0):
            continue
        order = set(row.get("order") or [])
        if not order:
            continue
        parts = (_NAMES["levels"].get(lid) or {}).get("parts") or {}
        for part in parts.values():
            if not set(part.get("members") or []) & order:
                out.add((lid, part["display"]))
    return frozenset(out)


def strands_the_rest(level_id, group):
    """Does forcing this group finish its level before the next solve?"""
    took = ((FORCEABILITY.get(level_id) or {}).get("groups") or {}).get(group)
    return took is not None and took <= 1


def group_order(level_id, group):
    """Where a group comes in its level's forcing order."""
    _load_names()
    parts = (_NAMES["levels"].get(level_id) or {}).get("parts") or {}
    members = next((p.get("members") or [] for p in parts.values()
                    if p["display"] == group), [])
    order = CONTROLLER_ORDER.get(level_id) or []
    return min((order.index(m) for m in members if m in order), default=10 ** 6)


def group_rank(level_id, location):
    """Where a part location's group comes in its level's forcing order."""
    return group_order(level_id, location.rsplit(" - ", 1)[-1])


#: A solution location: "Spoons - Solution: Stacked", "Keys - Solution:
#: Ordered 2" or "Radial Dance Party - Solution". The bare "Solution N"
#: form is matched too, though no location in the table has it.
SOLUTION_MARK = re.compile(r" - (Solution(?:$| \d+$|: .*))")

#: An achievement check, under the yaml's `achievements`. Forcing never
#: awards one.
ACHIEVEMENT_MARK = " - Achievement: "


def is_solution_location(location):
    return SOLUTION_MARK.search(location) is not None


def solution_suffix(location):
    """"Solution: Stacked" from "Spoons - Solution: Stacked", or None."""
    m = SOLUTION_MARK.search(location)
    return m.group(1) if m else None


def _forced_endings():
    """levelId -> the solution id forcing it reported most often in the gate
    logs (fixtures/forced-endings.tsv, tools/harvest-forced-endings.py)."""
    out = {}
    path = os.path.join(REPO, "fixtures", "forced-endings.tsv")
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            cols = line.rstrip("\n").split("\t")
            if line.startswith("#") or cols[0] == "levelId" or len(cols) < 2:
                continue
            out[cols[0]] = cols[1]
    return out


#: The solution id each level's forced completion reported, where a gate has
#: forced it - which fixed ending the mod files for it (forced_ending).
FORCED_ENDINGS = _forced_endings()


def _id_names(solution_id, members):
    """Does this solution id name one of these controllers? The mod's rule
    (SolutionParts): the id less its "_N", alphanumerics, case-folded."""
    fold = lambda s: re.sub(r"[^0-9a-z]", "", s.lower())
    prefix = fold(solution_id.rsplit("_", 1)[0])
    return any(prefix == fold(m) for m in members)


def finishing_group(level_id, open_groups):
    """The group forcing finishes this level on, of the groups solve_level
    forces (`open_groups`), or None when none finishes it alone. Pure.

    The first in forcing order whose completion lands before the next solve
    (strands_the_rest), else the first that finishes it at all: DLC2
    Cupcakes' Candles takes four solves, and the Colors solve after them
    finishes the level (the gate logs report Draggables-Colors_0).
    """
    triggers = KNOWN_COMPLETES_ON.get(level_id) or frozenset()
    hits = sorted((g for g in open_groups if g in triggers),
                  key=lambda g: group_order(level_id, g))
    fast = [g for g in hits if strands_the_rest(level_id, g)]
    return (fast or hits or [None])[0]


def forced_ending(level_id, group=None):
    """The ending a forced completion files, as its location suffix. Pure.

    What CheckRouter.ForEnding does with the id the game reports: the ending
    that id names; an id the table does not know files the first unseen
    ending ("Solution: Other 1"), else the first ending. A level with no
    endings table files "Solution 1", its first distinct id.

    The id: when forcing finishes the level on one group (`group`,
    finishing_group), the one the gate logs recorded (FORCED_ENDINGS) if it
    names that group, else that group's first ending (Spoons forced without
    Stacking finishes on Size). Otherwise the recorded id, else the first
    ending's.
    """
    _load_names()
    entry = _NAMES["levels"].get(level_id) or {}
    endings = entry.get("endings") or []
    if not endings:
        return "Solution 1"
    parts = entry.get("parts") or {}
    recorded = FORCED_ENDINGS.get(level_id)
    if group is not None:
        members = next((p.get("members") or [] for p in parts.values()
                        if p["display"] == group), [])
        if recorded is None or not _id_names(recorded, members):
            mine = [e for e in endings if e.get("group")
                    and (parts.get(e["group"]) or {}).get("display") == group]
            if mine:
                return mine[0]["location"]
            recorded = ""       # an id the table does not know
    if recorded is None:
        return endings[0]["location"]
    named = next((e for e in endings if recorded in ending_ids(e["id"])), None)
    if named is not None:
        return named["location"]
    unseen = [e for e in endings if e["id"] is None]
    return (unseen or endings)[0]["location"]


def ending_ids(entry_id):
    """The ids one table entry answers to: "Shuffle_1|Draggables_0" is either
    (Core's Endings.Alternatives; Books (Randomized)'s second solution).
    Pure."""
    return entry_id.split("|") if entry_id else []


def forced_ending_all_open(level_id):
    """forced_ending when every group is open: what locations_for_slots
    lists first, and every other Solution only a Skip releases."""
    _load_names()
    parts = (_NAMES["levels"].get(level_id) or {}).get("parts") or {}
    return forced_ending(level_id, finishing_group(
        level_id, [p["display"] for p in parts.values()]))


def forcing_groups(level_id, locations):
    """A level's groups in forcing order: (group display, its part location
    or None, its ending locations), from one slot's `locations`. Pure.

    A group that is an ending of its own (Spoons' Stacked) has no part
    location; its ending carries its requirement (rules.narrowed_group).
    """
    _load_names()
    entry = _NAMES["levels"].get(level_id) or {}
    beaten = next((l for l in locations if l.endswith(" - Beaten")), None)
    if beaten is None:
        return []
    prefix = beaten[:-len("Beaten")]
    by_suffix = {l[len(prefix):]: l for l in locations if l.startswith(prefix)}
    out = []
    for key, part in (entry.get("parts") or {}).items():
        group = part["display"]
        part_loc = by_suffix.get(group)
        if part_loc is not None and not is_part_location(part_loc):
            part_loc = None
        ends = [by_suffix[e["location"]] for e in entry.get("endings") or []
                if e.get("group") == key and e["location"] in by_suffix]
        out.append((group, part_loc, ends))
    out.sort(key=lambda row: group_order(level_id, row[0]))
    return out


def need_met(plan, location, held):
    """Whether `held` meets a location's abilities in the seed: its own set,
    or one of its orAbilities (a shared-piece group, apworld rules.options). A location
    the seed does not have needs nothing. Pure."""
    held = set(held)
    if set((plan.get("requirements") or {}).get(location) or ()) <= held:
        return True
    return any(set(option) <= held
               for option in (plan.get("or_abilities") or {}).get(location, ()))


def finish_on_one_group(level_id, locations, plan, held, forced):
    """How forcing finishes a level the game ends on one group
    (KNOWN_COMPLETES_ON): (the group, the part locations solved on the way,
    the ending it files). (None, [], None) when no open group finishes it.
    Pure.

    Groups in forcing order, as solve_level meets them: a part group only if
    forcing would collect its location (`forced`), an ending group only if
    its ending's requirement is held - the harness refuses the rest
    (table_gated). The pass stops at a group whose completion lands before
    the next solve.
    """
    triggers = KNOWN_COMPLETES_ON.get(level_id) or frozenset()
    open_groups, walked = [], []
    for group, part_loc, ends in forcing_groups(level_id, locations):
        if part_loc is not None:
            if part_loc not in forced:
                continue
            walked.append(part_loc)
        elif not ends or not need_met(plan, ends[0], held):
            continue
        open_groups.append(group)
        if group in triggers and strands_the_rest(level_id, group):
            break
    finish = finishing_group(level_id, open_groups)
    if finish is None:
        return None, [], None
    suffix = forced_ending(level_id, finish)
    ending = next((l for l in locations if solution_suffix(l) == suffix), None)
    return finish, walked, ending


def table_audit(text):
    """Audit complaints about levels we have NOT already written down.

    The mod compares the shipped controller table against what the level in
    front of the player actually registered, and says so:

        CONTROLLER MISMATCH on TupperwareNesting: 7 registered, 2 in the table
        UNEARNABLE LOCATIONS on <level>: the table expects <names>

    Both are WARNINGS, and the census counts only errors, so without this a
    run could go green with the table wrong.

    They are not promoted to errors in the mod, because a phased level raises
    a mismatch legitimately while it is still revealing itself. Deciding here
    keeps that nuance: a complaint about a level on the known list is data, a
    complaint about any OTHER level is a new gap and fails the run.
    """
    out = []
    for line in text.splitlines():
        if "CONTROLLER MISMATCH on " not in line and \
           "UNEARNABLE LOCATIONS on " not in line:
            continue
        marker = "CONTROLLER MISMATCH on " if "CONTROLLER MISMATCH on " in line \
            else "UNEARNABLE LOCATIONS on "
        level = line.split(marker, 1)[1].split(":", 1)[0].strip()
        # The mod writes `TupperwareNesting (at 6 controller(s) so far)`;
        # without this every phased level on the known list read as new.
        level = level.split(" (at ", 1)[0].strip()
        if level in KNOWN_TABLE_GAPS:
            continue
        out.append(line.split("] ")[-1].strip())
    return out


def line_with(text, marker):
    for line in text.splitlines():
        if marker in line:
            return line.split("] ")[-1].strip()
    return ""


#: DevTools lines that report the game's pause state (PauseTrace.cs, the
#: timeScale watch, boot), each carrying `Paused=True|False`.
PAUSE_STATE_MARKERS = ("game: ", "time: ", "boot: ")


def pause_warnings(text):
    """Every solve sent while the game last said Paused=True, or its clock
    was at 0. A paused game holds every gameplay event; going to the title
    pauses it on its own and boot undoes that, so a pause alone is not a
    warning. Pure."""
    out, stopped, state = [], False, ""
    for line in text.splitlines():
        if "command: solve:" in line:
            if stopped:
                out.append(f"{line.split('command: ', 1)[1].strip()} sent "
                           f"while paused ({state})")
            continue
        marker = next((m for m in PAUSE_STATE_MARKERS if m in line), None)
        m = re.search(r"Paused=(True|False) timeScale=([0-9.]+)", line) if marker else None
        if m:
            stopped = m.group(1) == "True" or float(m.group(2)) == 0.0
            state = line[line.index(marker):].strip()
    return out


def report_pauses(text):
    """Print the pause warnings (a warning, never a failed check); return the
    count."""
    found = pause_warnings(text)
    if found:
        print(f"WARNING: {len(found)} solve(s) sent while the game was paused; "
              f"a paused game holds every event. Not a failed check.", flush=True)
        for line in found[:10]:
            print(f"      {line}", flush=True)
    return len(found)


# ---------------------------------------------------------------- phases ----

def clean():
    """Back to vanilla, minus DevTools. Never touches the campaign save."""
    close_game()
    removed = []
    if os.path.isdir(PLUGIN_DIR):
        shutil.rmtree(PLUGIN_DIR)
        removed.append("the mod")
    if os.path.isfile(MOD_CONFIG):
        os.remove(MOD_CONFIG)
        removed.append("its config")

    runs = 0
    for path in mod_files():
        os.remove(path)
        runs += 1
    if runs:
        removed.append(f"{runs} randomized-run file(s)")

    # A FRESH INSTALL HAS NO PROMPT MEMORY, so the run meets the game's
    # one-off prompts as a new player does and answers them (answer_prompts).
    # Kept, it would hide them: an install that has answered Colour Assist
    # once never shows it again. The snapshot gives the developer's file back.
    for name in MOD_STATE_FILES:
        path = os.path.join(BEPINEX_DIR, name)
        if os.path.isfile(path):
            os.remove(path)
            removed.append("the mod's prompt memory")

    # The SERVER's memory too, not just the local save.
    #
    # An .apsave beside the seed is MultiServer's record of what has been
    # checked and what has been sent. Leaving it means the moment the game
    # connects, every item ever collected is replayed - so a run that looks
    # fresh has every ability already unlocked and nothing is ever gated.
    # generate() also clears it by emptying the output folder; this covers
    # probes that call clean() on its own.
    for folder in (os.path.join(REPO, "testserver", "out-e2e"),):
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if name.endswith(".apsave"):
                os.remove(os.path.join(folder, name))
                removed.append("the server's saved progress")

    # A loose worlds/alttl would satisfy the import and the .apworld would
    # never be exercised - the exact bug the packaged-world CI job exists for.
    loose = os.path.join(AP, "worlds", "alttl")
    if os.path.isdir(loose):
        shutil.rmtree(loose)
        removed.append("the loose worlds/alttl copy")
    for f in ("alttl.apworld",):
        p = os.path.join(AP, "custom_worlds", f)
        if os.path.isfile(p):
            os.remove(p)
            removed.append("the installed .apworld")

    return removed or ["nothing - already clean"]


def install_mod(assets):
    """Unpack the mod zip, and refuse if it is ambiguous which one.

    No version is written in here: an assets folder holding last release's
    zip beside this one stops the run rather than testing the wrong one.
    """
    candidates = sorted(f for f in os.listdir(assets) if f.endswith(".zip"))
    if not candidates:
        sys.exit(f"no mod zip in {assets}")
    if len(candidates) > 1:
        sys.exit(f"{len(candidates)} mod zips in {assets} - "
                 f"which one is the release? {', '.join(candidates)}")
    zip_path = os.path.join(assets, candidates[0])

    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.endswith(".dll")]
        z.extractall(GAME, members=[n for n in z.namelist()
                                    if n.startswith("BepInEx/")])
    return os.path.basename(zip_path), names


def install_apworld(assets):
    src = os.path.join(assets, "alttl.apworld")
    dst_dir = os.path.join(AP, "custom_worlds")
    os.makedirs(dst_dir, exist_ok=True)
    shutil.copyfile(src, os.path.join(dst_dir, "alttl.apworld"))
    return sha(src)[:16]


def _cfg_flush(out, todo):
    """Append the keys set_cfg_keys has not placed yet, and forget them.

    Module-level rather than nested: the gate's self-test resolves names per
    function and read a nested helper as undefined.
    """
    for key, value in todo.items():
        out.append(f"{key} = {value}")
    todo.clear()


def set_cfg_keys(path, section, values):
    """Set these keys in one section of a BepInEx .cfg, touching nothing else.

    Every other section, key and comment is kept as it is. A missing file,
    section or key is created. Overwriting the whole file would wipe the
    mod's remembered [Display] WindowSize, and the next launch would fall
    back to the game's own choice (3840x2160 on a 4K screen).
    """
    lines = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    todo = dict(values)
    out, current, seen = [], None, False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if current == section:
                _cfg_flush(out, todo)
            current = stripped[1:-1]
            seen = seen or current == section
        elif (current == section and "=" in stripped
              and not stripped.startswith("#")):
            key = stripped.split("=", 1)[0].strip()
            if key in todo:
                line = f"{key} = {todo.pop(key)}"
        out.append(line)
    if current == section:
        _cfg_flush(out, todo)
    if not seen:
        if out and out[-1].strip():
            out.append("")
        out.append(f"[{section}]")
        _cfg_flush(out, todo)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")


def cfg_value(path, section, key):
    """One key's value from a BepInEx .cfg, or None."""
    if not os.path.isfile(path):
        return None
    current = None
    with open(path, encoding="utf-8") as f:
        for line in f.read().splitlines():
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                current = stripped[1:-1]
            elif (current == section and "=" in stripped
                  and not stripped.startswith("#")):
                k, v = stripped.split("=", 1)
                if k.strip() == key:
                    return v.strip()
    return None


def write_config():
    """Point the install at the test server before the next launch.

    A player types this into the pane. Setting the keys is the scriptable
    equivalent, and BepInEx fills in every key not named with its default.

    ONLY THE SERVER KEYS, plus a window size when none is remembered: 720p is
    the size for test sessions (never 4K), but a size the player chose is
    theirs and is left alone.
    """
    set_cfg_keys(MOD_CONFIG, "Server", {
        "Host": "localhost",
        "Port": PORT,
        "SlotName": SLOT,
        "Password": "",
        "AutoConnect": "true",
        "MaxRetries": 0,
    })
    if not cfg_value(MOD_CONFIG, "Display", "WindowSize"):
        set_cfg_keys(MOD_CONFIG, "Display", {"WindowSize": "1280x720"})


def write_devtools_config(mute=True):
    """Silence the run, and keep the game running when unfocused.

    MuteAudio holds AudioListener.volume at zero rather than touching the
    player's own volume settings, which live inside the encoded save next to
    actual progress. Nothing of the player's moves. Keys are set in place:
    every other devtools setting is kept.

    KeepRunningWhenUnfocused: the game pauses itself when its window loses
    focus, and a paused game holds every solve, so one click on another
    window would stall the run.

    mute=False for anything a person plays: MuteAudio persists in the config
    and would leave their game silent. A muted run sets it back to false when
    the process exits.
    """
    set_cfg_keys(DEVTOOLS_CONFIG, "Debug", {"MuteAudio": "true" if mute else "false"})
    set_cfg_keys(DEVTOOLS_CONFIG, "Window", {"KeepRunningWhenUnfocused": "true"})
    if mute:
        atexit.register(set_cfg_keys, DEVTOOLS_CONFIG, "Debug", {"MuteAudio": "false"})


def yaml_text(quick, steady, dlc_on):
    """The player yaml the gate generates from, as pure text.

    SEPARATE FROM generate() so the options can be read and asserted
    without wiping a directory or spending a minute inside Generate.py;
    tools/test_scheduler.py reads what this returns.

    Positional parameters only. self_test's undefined-name walk binds
    fn.args.args and nothing else, so a keyword-only parameter here is
    reported as a leftover from an edit and refuses to run the harness.
    """
    # Under --dlc every source but the two DLCs is switched off, so every
    # slot is a DLC puzzle and the run cannot pass on base-game content by
    # accident. Appended AFTER the block below rather than spliced into it:
    # a `+` in the middle of adjacent string literals ends the implicit
    # concatenation and every literal after it becomes a syntax error.
    dlc = ("  cupboards_and_drawers: true\n"
           "  seeing_stars: true\n"
           "  cupboards_weight: 50\n"
           "  stars_weight: 50\n"
           "  generator_weight: 0\n"
           "  archive_weight: 0\n"
           "  base_weight: 0\n"
           "  mechanic_coverage: 0\n"
           "  archive_packs: []\n"
           # FOUR SKIPS IN HAND, for the harness rather than the
           # content. The harness sets controllers' solved flags, so
           # it never earns an alternate solution or the completion
           # of an UNFORCEABLE level; only a Skip releases those
           # (harness_cannot_force).
           #
           # GRANTED UP FRONT rather than raising skip_count, because
           # a Skip placed behind a closed slot is no use to a run that
           # is stuck precisely because its slots will not open.
           "  start_inventory:\n"
           "    Skip: 4\n"
           # NO exclude_locations: the drawer and cupboard locations the
           # harness cannot earn are notALocation in levels.json, and
           # naming a non-location makes Generate.py reject the yaml. A
           # new entry must be a real location (test_scheduler checks).
           ) if dlc_on else ""

    # A SKIP IN HAND PER KNOWN_UNFORCEABLE LEVEL, as the --dlc block does.
    # Those levels only ever finish by a Skip, so without these the pool's
    # skip_count Skips go to them and none is left for an alternate
    # solution holding progression. See skip_shortfall.
    base_skips = ("  start_inventory:\n"
                  f"    Skip: {len(KNOWN_UNFORCEABLE)}\n")

    return (
            f"name: {SLOT}\n"
            "game: A Little to the Left\n"
            "requires:\n"
            "  version: 0.6.7\n"
            "A Little to the Left:\n"
            f"  puzzle_count: {PUZZLES}\n"
            f"  levels_to_beat: {PUZZLES}\n"
            # The smallest pack the option allows. See PACK_SIZE.
            f"  pack_size: {PACK_SIZE}\n"
            # QUICK trades the two things that make a run long and variable,
            # not its size: PUZZLES is 15 in every mode.
            #
            # ability_locks off - gating is what stalls a run: waiting on an
            # ability is correct behaviour and useless feedback when the
            # question is "did my edit break check routing".
            #
            # cat traps off - a reset puzzle is solved twice, which only
            # makes the run longer. NOT because traps vary: each one is an
            # item at a fixed location, and paper_run reads from the spoiler
            # which visit it resets, so a traps-on gate repeats on its seed
            # (a reset's pass is refunded). Deliberately ON in the full run,
            # because a run where the cat never interferes is not the run
            # players get.
            #
            # STEADY turns the traps off WITHOUT touching ability locks,
            # which is the whole difference between it and --quick: a
            # steady run still faces every gate, just without the cat.
            # Both a steady run and a full run repeat on their fixed seed.
            f"  ability_locks: {'false' if quick else 'true'}\n"
            f"  starting_abilities: {6 if quick else 1}\n"
            f"  cat_trap_chance: {0 if quick or steady else 25}\n"
            "  hint_coverage: 50\n"
            "  skip_count: 2\n"
            "  progression_balancing: 0\n"
            "  accessibility: full\n"
            + (dlc or base_skips))


def generate():
    """The gate's seed: the first from GATE_SEED its paper plan can clear.
    Returns (out dir, seed zip, plan with "order" and "visits")."""
    yaml_dir = os.path.join(REPO, "testserver", "yaml-e2e")
    out = os.path.join(REPO, "testserver", "out-e2e")
    _number, seed_zip, plan = generate_into(
        yaml_dir, out, yaml_text(QUICK, STEADY, DLC), arrow=not QUICK,
        report=lambda line: say(4, line))
    return out, seed_zip, plan


def read_plan(folder, seed_zip):
    """slot -> (levelIndex, levelId) and the pack boundaries, from the seed.

    The authoritative source, read with Archipelago's own loader rather than
    guessed at. The harness needs it because it opens levels by index, and it
    needs the BOUNDARIES so it can refuse to open a slot the packs have not
    reached - see play().

    It also carries the per-location ABILITY REQUIREMENTS, which is what the
    mod itself gates on - read from the seed, not modelled from names.json,
    which can disagree with it. Packs are dropped here deliberately - a slot the packs
    have not opened is already excluded by `boundaries`, and the mod's own
    guard does not gate on packs either.
    """
    # Run inside the Archipelago checkout, because restricted_loads and the
    # multidata format are its business, not this harness's.
    code = """
import zipfile, zlib, json, sys
from Utils import restricted_loads
f = zipfile.ZipFile(sys.argv[1])
n = [x for x in f.namelist() if x.endswith('.archipelago')][0]
d = restricted_loads(zlib.decompress(f.read(n)[1:]))['slot_data'][1]
print(json.dumps({'slots': [(s['levelIndex'], s['levelId'])
                            for s in d['slots']],
                  'seeds': [s.get('seed', -1) for s in d['slots']],
                  'boundaries': list(d['pack_boundaries']),
                  'ability_locks': bool(d.get('ability_locks', True)),
                  'starting_abilities': list(d.get('starting_abilities', [])),
                  'credits': d.get('credits') or 'Credits',
                  'requirements': {k: v['abilities']
                                   for k, v in d['requirements'].items()},
                  'or_abilities': {k: v['orAbilities']
                                   for k, v in d['requirements'].items()
                                   if v.get('orAbilities')}}))
"""
    r = subprocess.run([sys.executable, "-c", code,
                        os.path.join(folder, seed_zip)],
                       cwd=AP, capture_output=True, text=True,
                       env=dict(os.environ, SKIP_REQUIREMENTS_UPDATE="1"))
    if r.returncode != 0:
        print(r.stderr[-1500:], flush=True)
        sys.exit("could not read the seed's plan")
    return json.loads(r.stdout.strip().splitlines()[-1])


class Server:
    def __init__(self, folder, zipname):
        self.path = os.path.join(folder, zipname)
        self.proc = None
        self.err = None
        self.out = None
        self.outpath = None

    def __enter__(self):
        # NOBODY ELSE ON THE PORT. This is a pre-condition, not a nicety.
        #
        # Readiness below is "the port answers", which cannot tell OUR server
        # from someone else's. A leftover MultiServer on the port makes this
        # one fail to bind (after printing its "Hosting game at" line), and
        # the game then connects to the other seed's multiworld and logs
        # "login refused: The slot name did not match any slot", which reads
        # like a mod bug.
        if port_open():
            raise SystemExit(
                f"port {PORT} is already in use - something else is serving "
                "there, and this run would silently test against ITS "
                "multiworld. Stop it and try again (the previous run's "
                "MultiServer is the usual culprit).")

        os.makedirs(os.path.join(REPO, "testserver", "logs"), exist_ok=True)
        self.err = open(os.path.join(REPO, "testserver", "logs", "e2e-server.err"),
                        "w")
        # Capture stdout too, in its OWN file. The server's account of the run
        # is the other half of every claim the mod makes - "goal: reported to
        # the server" is the mod saying it sent one, and only this says the
        # server agreed.
        self.outpath = os.path.join(REPO, "testserver", "logs", "e2e-server.log")
        self.out = open(self.outpath, "w")
        self.proc = subprocess.Popen(
            [sys.executable, "MultiServer.py", "--port", str(PORT), self.path],
            cwd=AP, stdout=self.out, stderr=self.err,
            stdin=subprocess.DEVNULL,
            # Without this MultiServer PROMPTS to install a drifted
            # requirement and dies on EOF, which looks exactly like a refused
            # port.
            env=dict(os.environ, SKIP_REQUIREMENTS_UPDATE="1"))
        for _ in range(60):
            if port_open():
                return self
            if self.proc.poll() is not None:
                self.err.flush()
                raise SystemExit("MultiServer exited before binding; see "
                                 "testserver/logs/e2e-server.err")
            time.sleep(1)
        raise SystemExit("MultiServer never opened the port")

    def stderr_tail(self, lines=12):
        """The server's own complaint, for a failure that mentions the server."""
        try:
            self.err.flush()
        except Exception:
            pass
        try:
            with open(os.path.join(REPO, "testserver", "logs", "e2e-server.err"),
                      encoding="utf-8", errors="replace") as fh:
                return "".join(fh.readlines()[-lines:])
        except OSError:
            return ""

    def __exit__(self, *exc):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.err:
            self.err.close()
        if self.out:
            self.out.close()
        for _ in range(20):
            if not port_open(0.3):
                break
            time.sleep(1)
        return False


#: Controller types that cannot be force-solved and never carry a location:
#: Pannables is the only type no level makes a location of. See
#: src/ALTTLArchipelago.Core/ControllerTypes.cs, which holds the same list for
#: the mod's own audit. A plain substring, not a regex.
NEVER_SOLVABLE = "type=Pannables"


#: Ability name -> nothing; just the set of names, for reading the item log.
#: Controller class -> the ability that unlocks it.
_ABILITY_NAMES = None
_CLASS_ABILITY = None
_LEVEL_ABILITIES = None


def _load_ability_tables():
    """The same two files the generator reads, so a table change moves this."""
    global _ABILITY_NAMES, _CLASS_ABILITY, _LEVEL_ABILITIES
    if _ABILITY_NAMES is not None:
        return

    with open(os.path.join(REPO, "apworld", "alttl", "data", "abilities.json"),
              encoding="utf-8") as f:
        table = json.load(f)
    # dlcAbilities is nested one level deeper: {"abilities": {ability:
    # [classes]}} but {"dlcAbilities": {"DLC2": {ability: [classes]}}} - see
    # DLC_ABILITY_CLASSES in data.py. Read flat, the DLC keys pass for
    # abilities and Distributing never enters the table.
    owner = {}
    for ability, classes in (table.get("abilities") or {}).items():
        for cls in classes:
            owner[cls] = ability
    for per_dlc in (table.get("dlcAbilities") or {}).values():
        for ability, classes in (per_dlc or {}).items():
            for cls in classes:
                owner[cls] = ability

    with open(os.path.join(REPO, "apworld", "alttl", "data", "levels.json"),
              encoding="utf-8") as f:
        levels = json.load(f)

    per_level = {}
    for lv in levels["levels"]:
        need = set(lv.get("extraAbilities") or [])
        for c in lv["controllers"]:
            ability = owner.get(c["type"])
            if ability:
                need.add(ability)
        per_level[lv["levelId"]] = need

    _ABILITY_NAMES = set(owner.values())
    _CLASS_ABILITY = owner
    _LEVEL_ABILITIES = per_level


def run_holds(transcript, plan):
    """What the scheduler should treat as held: every ability when the seed
    has locks off (--quick), because the mod then files every check whatever
    is held (SlotProgress.IsReachable) - the same rule the paper plan uses."""
    if not plan.get("ability_locks", True):
        _load_ability_tables()
        return set(_ABILITY_NAMES)
    return abilities_held(transcript)


def abilities_held(transcript):
    """Which abilities the run has actually been given, from the item log."""
    _load_ability_tables()
    held = set()
    for line in transcript.splitlines():
        if "received item: " not in line:
            continue
        name = line.split("received item: ", 1)[1].strip()
        if name in _ABILITY_NAMES:
            held.add(name)
    return held



_NAMES = None


def _load_names():
    global _NAMES
    if _NAMES is None:
        with open(os.path.join(REPO, "apworld", "alttl", "data", "names.json"),
                  encoding="utf-8") as f:
            _NAMES = json.load(f)


def locations_for_slots(plan):
    """slot index -> its location names, from the seed's requirement table.

    Matched on the DISPLAY name the locations are built from, longest first
    so "Coins 1 (Shape)" cannot be captured by a shorter level whose name is
    a prefix of it.

    THE ENDING FORCING FILES COMES FIRST among a slot's Solutions
    (forced_ending_all_open); forced_solution and alternate_solutions read
    that order, so every other Solution is one only a Skip releases.
    """
    _load_names()
    display = {}
    for i, (_index, level_id) in enumerate(plan["slots"]):
        entry = _NAMES["levels"].get(level_id) or {}
        display[entry.get("display", level_id)] = i

    owner = {}
    for location in plan.get("requirements") or {}:
        for name in sorted(display, key=len, reverse=True):
            if location.startswith(name + " - "):
                owner.setdefault(display[name], []).append(location)
                break
    for i, locs in owner.items():
        first = forced_ending_all_open(plan["slots"][i][1])
        locs.sort(key=lambda loc: solution_suffix(loc) != first)
    return owner


def forced_solution(slot, where):
    """The Solution forcing this slot files: the first listed, or None."""
    return next((l for l in where.get(slot, ()) if is_solution_location(l)), None)


def alternate_solutions(slot, where):
    """This slot's other Solutions: forcing makes one arrangement, so only a
    Skip releases these (the endings nobody forces, or Solution 2+)."""
    first = forced_solution(slot, where)
    return {l for l in where.get(slot, ()) if is_solution_location(l) and l != first}


def slot_has_work(slot, plan, where, held, collected):
    """Is there anything on this slot I could legitimately earn right now?

    THE ONLY SCHEDULING RULE: "is the level playable", "has the ability set
    changed since the last visit" and "is this a revisit" are all partial
    shadows of this question, and kept separately they disagree.

    Asked against the SEED's own requirements, which is what the mod gates
    on, so the harness and the mod cannot disagree about what is earnable.
    """
    for location in where.get(slot, ()):
        if location in collected:
            continue
        if need_met(plan, location, held):
            return True
    return False





def slot_rank(slot, slots, attempts, order):
    """Least-tried first, planned order as the tiebreak, index to settle it.

    ATTEMPTS BEFORE PLAN: ranking by the plan first locks the run onto its
    lowest-ranked level and retries that one every round.

    Module level rather than nested inside choose_slot because this file's
    self-test reads names statically and cannot see closures; a nested
    helper is reported as a leftover from an edit.
    """
    return (attempts.get(slot, 0), order.get(slots[slot][1], 10 ** 6), slot)

#: Rounds finishing nothing before the Skip path is allowed to intervene.
#: Two is noise - a cat trap costs a round, a phased level costs another.
STUCK_AFTER = 3



def arrow_slot(slots, plan, where):
    """The slot the arrow check should start on: the first of
    arrow_candidates, or slot 0 when there is none."""
    candidates = arrow_candidates(slots, plan, where)
    return candidates[0] if candidates else 0


def arrow_candidates(slots, plan, where):
    """Open slots the arrow check can use: ones it can actually finish, that
    end on the panel's arrow.

    Not simply slots[0]: a first slot gated behind an ability the session
    lacks cannot be completed, so the arrow is never pressed and two
    navigation checks fail on an unrelated ability gate.

    The session holds the seed's starting abilities (precollected items
    arrive on connect) and nothing else. A seed with none is walked past by
    judge_seed when the arrow check runs; arrow_slot's fallback to slot 0 is
    for a caller that has not asked.
    """
    # FINISHABLE, not merely "has work": the check must complete its level
    # before it can press the arrow (Desktop Computer has a part that needs
    # nothing, and forcing never completes it). So: not unforceable, and its
    # Beaten token needs nothing beyond what is held.
    #
    # And only an OPEN slot, holding what the session really holds: the
    # seed's starting abilities arrive on connect there too.
    held = set(plan.get("starting_abilities") or ())
    opening = (plan.get("boundaries") or [len(slots)])[0]
    found = []
    for i in range(min(opening, len(slots))):
        # Nor a level that finishes on one group: the session is modelled as
        # collecting everything reachable there, which such a level does not.
        if slots[i][1] in UNFORCEABLE or slots[i][1] in KNOWN_COMPLETES_ON:
            continue
        # A generator is fine: every run level ends the same way (Core
        # AfterPuzzleRoute, DailyDecision) and is not relaunched (Core
        # LaunchRequest).
        token = next((l for l in where.get(i, ()) if l.endswith(" - Beaten")),
                     None)
        if token is not None and not need_met(plan, token, held):
            continue
        if slot_has_work(i, plan, where, held, set()):
            found.append(i)
    return found

def skipless_levels():
    """Levels where a Skip does nothing. None.

    The game's SkipLevel completes nothing on a generator level (Pencils
    (Randomized)), but the mod releases the slot itself where the game will
    not skip (Skips.cs, by the level's Skippable flag), so a Skip bought
    anywhere finishes its card. Kept as a function, and threaded through
    choose_slot, for a level that ever needs it.
    """
    return frozenset()


def choose_slot(slots, plan, where, open_slots, beaten, attempts, barren,
                held, collected, skipped, credits, idle,
                skips_out, skipless=frozenset()):
    """Which slot to play next, and why. Pure - no game, no log, no clock.

    EXTRACTED SO IT CAN BE TESTED IN MILLISECONDS: scheduling is arithmetic
    over sets and needs no game. tools/test_scheduler.py covers it.

    Returns (slot, reason, buy_skip). `buy_skip` means the caller must let
    solve_level spend one rather than short-circuiting the visit - the stuck
    path picks an already-beaten slot precisely so a Skip gets spent on it.
    """
    order = {level: n for n, level in enumerate(plan.get("order") or [])}
    rank = functools.partial(slot_rank, slots=slots, attempts=attempts,
                             order=order)

    # Unbeaten slots the packs have opened, with something earnable on them.
    # `worth_visiting` is the whole rule: is there a location here I could
    # legitimately collect right now. The `barren` half of it drops slots a
    # visit has already proved empty, which is what stops the harness and
    # the requirement table arguing forever when they disagree.
    live = [i for i in range(min(open_slots, len(slots)))
            if i not in beaten
            and worth_visiting(i, plan, where, held, collected, barren)]

    # Beaten slots are candidates on the SAME test, not a fallback. A level
    # that is partially playable never lets the candidate list empty, so a
    # fallback-only revisit can starve while the check that unblocks the run
    # sits one revisit away on another level.
    live += [i for i in sorted(beaten)
             if i not in live
             and worth_visiting(i, plan, where, held, collected, barren)]

    # NO PROGRESS IS THE TRIGGER, NOT AN EMPTY CANDIDATE LIST. One level
    # with work by the seed's table that the harness can never collect stays
    # a candidate every round, so "nothing left to play" never comes and the
    # Skip path never fires. Asking "has anything finished lately" leaves the
    # candidate list and the Skip order as they are, and only adds a
    # recovery once the run has genuinely stalled.
    #
    # AND ONLY IF A SKIP CAN ACTUALLY BE SPENT. The recovery picks a slot
    # so solve_level will buy one; with the supply exhausted the mod
    # refuses ("skip: refused, none held"), nothing happens, and the
    # slot is never marked skipped - so it would be chosen again forever.
    if idle >= STUCK_AFTER and len(beaten) < len(slots) and not skips_out:
        # A PREFERENCE, NOT A FILTER. The stall Skip exists FOR beaten slots
        # with uncollected locations, and those are uncollected mostly
        # BECAUSE they are ability-gated; filtering to "slots waiting on
        # nothing" usually leaves no candidate, and the stall path stops
        # firing.
        #
        # Ranking costs nothing. A slot whose remaining locations are
        # all unlocked is a strictly better place to spend - waiting
        # will never free it, so the Skip is the only way - and a
        # gated slot is still available when it is the only option.
        # That keeps the run moving AND stops it buying past a gate
        # whenever it has any choice (the "no Skip covered for a level
        # the mod was still gating" check).
        stalled = [i for i in sorted(beaten)
                   if i not in skipped
                   and slots[i][1] not in skipless
                   and has_uncollected(i, where, collected)]
        unlocked = [i for i in stalled
                    if not waiting_on_an_ability(i, plan, where, held,
                                                 collected)]
        stalled = unlocked or stalled
        if stalled:
            return (min(stalled, key=rank),
                    "buy a skip to release an item", True)

    if live:
        return min(live, key=rank), "playable", False

    # NOTHING EARNABLE ANYWHERE. Either the run is finished, or an item is
    # stranded on a location the harness cannot reach - an alternate
    # solution, an UNFORCEABLE level's completion (harness_cannot_force).
    # A Skip grants a puzzle's remaining
    # locations outright, which is the only way to shake one loose.
    #
    # Stuck is "not every puzzle beaten", not "slots still closed": all
    # slots can be open with an ITEM stranded.
    #
    # THE SAME SUPPLY GUARD as the stall path above. This one fires when
    # nothing is playable at all, without waiting out the idle rounds - but
    # asking for a Skip that cannot be bought loops just as hard here.
    if len(beaten) < len(slots) and not skips_out:
        stuck = [i for i in sorted(beaten)
                 if i not in skipped
                 and slots[i][1] not in skipless
                 and has_uncollected(i, where, collected)]
        # SAME PREFERENCE AS THE STALL PATH, and a distinct reason so
        # play() can tell the two apart. Nothing is playable here, so
        # waiting cannot free anything and the Skip is genuinely the
        # only way forward - but if there IS a candidate whose work is
        # already unlocked, spend there and leave the gated one alone.
        unlocked = [i for i in stuck
                    if not waiting_on_an_ability(i, plan, where, held,
                                                 collected)]
        if unlocked:
            return min(unlocked, key=rank), "buy a skip to release an item", True
        if stuck:
            return min(stuck, key=rank), LAST_RESORT, True

    # Everything beaten but the credits never opened: go back for checks
    # that were gated at the time, even where nothing looks earnable, since
    # this is the last chance to notice.
    if not credits and len(beaten) >= len(slots):
        again = [i for i in sorted(beaten) if i not in skipped]
        if again:
            return min(again, key=rank), "revisit for gated checks", False

    return None, "nothing left to try", False

def worth_visiting(slot, plan, where, held, collected, barren):
    """Is this slot worth opening right now?

    slot_has_work, minus anything a visit has already proved empty. The
    second half is not belt and braces - the transcript covers ONE game
    session and the run spans several, so a slot beaten during the arrow
    check has its locations filed where this code cannot see them and looks
    permanently unfinished. Without the barren guard the loop revisits it
    every round forever.
    """
    if barren.get(slot) == frozenset(held):
        return False
    return slot_has_work(slot, plan, where, held, collected)

def collected_locations(transcript):
    """Every location the mod has said it filed.

    TWO PREFIXES, NOT ONE. A Beaten token is a LOCAL EVENT location - the
    server has no address for it - so the mod logs it as `beaten: X` and
    never as `check: X`. Without it a slot's Beaten token is never collected
    and the slot looks like it has work forever.
    """
    done = set()
    for line in transcript.splitlines():
        for prefix in ("check: ", "beaten: "):
            if prefix in line:
                done.add(line.split(prefix, 1)[1].strip())
    return done


def carried_checks(text):
    """Only the `check:` and `beaten:` lines of an earlier session. Pure.

    Nothing else carries: items are resent on every connect, and lines like
    `credits: unlocked` belong to the session that logged them.
    """
    return "".join(line + "\n" for line in text.splitlines()
                   if "check: " in line or "beaten: " in line)


def read_spoiler(out_dir, seed_zip):
    """(starting items, [(location, item)]) from the seed's own spoiler.

    WE GENERATED THIS SEED, so there is no reason to discover its order by
    trial. The spoiler names every placement, which is enough to work out a
    real completion order before the game is even launched - and to say
    immediately, rather than mid-run, if no such order exists.
    """
    with zipfile.ZipFile(os.path.join(out_dir, seed_zip)) as z:
        name = next(n for n in z.namelist() if n.endswith("_Spoiler.txt"))
        text = z.read(name).decode("utf-8", "replace")

    starting, placements, section = [], [], ""
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if line in ("Starting Items:", "Locations:", "Playthrough:"):
            section = line
            continue
        if not line:
            continue
        if section == "Starting Items:":
            starting.append(line)
        elif section == "Locations:" and ": " in line:
            # THE LAST ": ", not the first: an ending's name has one of its
            # own ("Sharp Pencils - Solution: Pencil Order 1: Swapping").
            location, item = parse_placement(line)
            placements.append((location, item))
    return starting, placements


def parse_placement(line):
    """(location, item) from a spoiler's "Location: Item" line. Pure. No
    item name has ": "; ending names do."""
    location, item = line.rsplit(": ", 1)
    return location.strip(), item.strip()


def _location_requirement(location, names, levels_by_display, owner):
    """Which abilities a single location demands.

    A PART NEEDS ITS OWN GROUP'S ABILITIES; a Solution or Beaten needs the
    level's whole union. Getting that backwards would make the plan think a
    part was gated behind abilities it never needed.
    """
    for display, level_id in levels_by_display.items():
        if not location.startswith(display + " - "):
            continue
        suffix = location[len(display) + 3:]
        entry = names["levels"].get(level_id) or {}
        parts = entry.get("parts") or {}

        for part in parts.values():
            if part.get("display") == suffix:
                return level_id, set(part.get("abilities") or [])

        union = set()
        for part in parts.values():
            union |= set(part.get("abilities") or [])
        union |= _extra_abilities(level_id)
        return level_id, union
    return None, set()


def _extra_abilities(level_id):
    _load_ability_tables()
    with open(os.path.join(REPO, "apworld", "alttl", "data", "levels.json"),
              encoding="utf-8") as f:
        for lv in json.load(f)["levels"]:
            if lv["levelId"] == level_id:
                return set(lv.get("extraAbilities") or [])
    return set()


def completion_plan(out_dir, seed_zip, plan):
    """Play the seed on paper. Returns (level order, unreachable locations).

    A straight reachability sweep: hold the starting items, collect every
    location now within reach, add whatever they held, repeat until nothing
    new opens. Packs are modelled too, because a location behind a slot that
    never opens is just as unreachable as one behind a missing ability.

    THE POINT IS THE SECOND RETURN VALUE. If it is not empty the seed cannot
    be cleared in any order, and that is a generation bug worth failing on in
    seconds instead of discovering as a stalled run twenty rounds later.
    """
    _load_ability_tables()
    with open(os.path.join(REPO, "apworld", "alttl", "data", "names.json"),
              encoding="utf-8") as f:
        names = json.load(f)

    slots = {level_id: i for i, (_index, level_id) in enumerate(plan["slots"])}
    by_display = {}
    for level_id in slots:
        entry = names["levels"].get(level_id) or {}
        by_display[entry.get("display", level_id)] = level_id

    starting, placements = read_spoiler(out_dir, seed_zip)
    held = {i for i in starting if i in _ABILITY_NAMES}
    # Locks off (--quick): nothing is gated, so every ability counts as held.
    if not plan.get("ability_locks", True):
        held = set(_ABILITY_NAMES)
    packs = sum(1 for i in starting if i == "Progressive Puzzle Pack")

    boundaries = plan.get("boundaries") or []

    # THE SEED'S OWN REQUIREMENTS, as paper_run and the mod read them.
    # names.json does not subtract bypassedAbilities (modelled from it,
    # Workbench's Solution would ask for Drawer). It still names the level a
    # location belongs to.
    requirements = plan.get("requirements") or {}
    need = {}
    for location, item in placements:
        level_id, _model = _location_requirement(
            location, names, by_display, _CLASS_ABILITY)
        need[location] = (level_id, None, item)

    collected, order = set(), []
    while True:
        progress = False
        for location, (level_id, _abilities, item) in need.items():
            if location in collected or level_id is None:
                continue
            # How many slots the packs collected so far have opened.
            reachable_slots = (len(slots) if not boundaries
                               else boundaries[min(packs, len(boundaries) - 1)])
            if slots.get(level_id, 10 ** 6) >= reachable_slots:
                continue
            if not need_met(plan, location, held):
                continue

            collected.add(location)
            progress = True
            if item in _ABILITY_NAMES:
                held.add(item)
            elif item == "Progressive Puzzle Pack":
                packs += 1
            if level_id not in order:
                order.append(level_id)
        if not progress:
            break

    unreachable = [l for l in need if l not in collected and need[l][0]]
    return order, unreachable


def harness_cannot_force(plan, where):
    """Locations forcing a controller never collects; only a Skip does.

    An alternate solution (forcing makes one arrangement:
    alternate_solutions), every location of an UNFORCEABLE level, every
    location of a level that registers nothing (KNOWN_NOTHING_TO_FORCE),
    the yaml's container excludes, and achievements.
    """
    out = set()
    unregistered = never_registered_parts()
    for i, (_, level_id) in enumerate(plan["slots"]):
        alternates = alternate_solutions(i, where)
        for loc in where.get(i, ()):
            if (level_id, loc.rsplit(" - ", 1)[-1]) in unregistered:
                out.add(loc)
                continue
            # An unforceable level's PART checks are forced like any other
            # (the gate logs `check: Desktop Computer - Notes`); only its
            # completion never comes.
            if (level_id in KNOWN_NOTHING_TO_FORCE
                    or (level_id in UNFORCEABLE
                        and not is_part_location(loc))
                    or loc in alternates
                    or ACHIEVEMENT_MARK in loc
                    or loc in CONTAINER_EXCLUDES
                    or loc in KNOWN_EARLY_COMPLETE):
                out.add(loc)
    return out


def is_part_location(location):
    """A part check, sent mid-level: not a Solution, not the Beaten token,
    not an achievement."""
    return (not is_solution_location(location)
            and not location.endswith(" - Beaten")
            and ACHIEVEMENT_MARK not in location)


def take_item(item, held, stock):
    """One collected item into the paper run's state: an ability is held, a
    pack opens the next slots, a Skip adds to supply."""
    if item and item in _ABILITY_NAMES:
        held.add(item)
    elif item == "Progressive Puzzle Pack":
        stock["packs"] += 1
    elif item == "Skip":
        stock["supply"] += 1


def paper_run(slots, plan, where, placements, starting=(), unreachable=(),
              skips=0, park=True, rounds=MAX_ROUNDS, flaky=(), park_after=2,
              stop_when_all_beaten=True, production=False, opening=(),
              final=None):
    """Play the run on paper with choose_slot, the harness's own scheduler.

    `opening`: slots played before the run - the full gate's arrow check
    beats one in a session of its own - collected and beaten, not visits.
    `final`: a dict to fill with the end state (held, collected, beaten),
    which why_unclearable reads.

    Pure. The seed is fixed, so this is the plan the gate reports against
    (`visit 4/17`). Packs open slots at the seed's boundaries, starting
    abilities and Skips are in hand, and a collected Skip adds to supply.

    `unreachable`: locations forcing never collects (harness_cannot_force).
    `flaky`: slots whose first visit achieves nothing (a model knob for the
    tests). `stop_when_all_beaten`: production stops there, because the
    credits open with the last token.

    `production` copies play()'s visit rules exactly: a revisit forces
    nothing and parks after one empty
    visit; an attempt stops at a locked part with no Skip; only an
    UNFORCEABLE level with nothing locked left is exhausted into a
    Skip; a bought Skip grants everything left on the card. Off, it is the
    abstract model test_scheduler's whole-run tests were written against.

    Returns (beaten count, attempts per slot, Skips spent, visits), one
    visit per round: {slot, level, skip, got, beaten, reset}. `reset` marks
    a forced visit whose checks send a Cat Trap from a part location: the
    mod resets the level mid-solve and the harness refunds the pass.
    """
    _load_ability_tables()
    # Grows as the run goes: an ending found by forcing leaves the level's
    # other endings to a Skip (the production visit below).
    unreachable = set(unreachable)
    held = {i for i in starting if i in _ABILITY_NAMES}
    if not plan.get("ability_locks", True):
        held = set(_ABILITY_NAMES)
    stock = {"supply": skips + sum(1 for i in starting if i == "Skip"),
             "packs": sum(1 for i in starting if i == "Progressive Puzzle Pack")}
    boundaries = plan.get("boundaries") or []
    collected, beaten, skipped, barren = set(), set(), set(), {}
    stranded = set()
    fruitless = {}
    attempts = {i: 0 for i in range(len(slots))}
    idle = spent = 0
    visits = []

    # RESTORED, NOT BEATEN, as play() has it: `slot 0 Spice Jars was beaten
    # in an earlier session - not demanding a second token`. It counts as
    # beaten when a visit completes it or the end-of-attempt reconcile sees
    # its token, whichever comes first.
    restored = set()
    for slot in opening:
        for loc in where[slot]:
            if (loc not in collected and loc not in unreachable
                    and need_met(plan, loc, held)):
                collected.add(loc)
                take_item(placements.get(loc), held, stock)
        restored.add(slot)

    for _ in range(rounds):
        if stop_when_all_beaten and len(beaten) >= len(slots):
            break
        open_slots = len(slots) if not boundaries else min(
            len(slots), boundaries[min(stock["packs"], len(boundaries) - 1)])
        slot, _why, buy = choose_slot(
            slots, plan, where, open_slots=open_slots, beaten=set(beaten),
            attempts=attempts, barren=barren, held=held, collected=collected,
            skipped=skipped, credits=False, idle=idle,
            skips_out=(spent >= stock["supply"]),
            skipless=skipless_levels() if production else frozenset())
        if slot is None:
            break

        attempts[slot] += 1
        got = set()
        if slot in flaky and attempts[slot] == 1:
            fruitless[slot] = fruitless.get(slot, 0) + 1
            idle += 1
            if park and fruitless[slot] >= park_after:
                barren[slot] = frozenset(held)
            visits.append({"slot": slot, "level": slots[slot][1],
                           "skip": False, "got": 0,
                           "beaten": slot in beaten, "reset": False})
            continue

        if production:
            # PLAY()'S VISIT, STATEMENT FOR STATEMENT, because the gate stops
            # at the first visit that differs from this plan. A revisit
            # forces nothing and leaves idle alone; an attempt forces what is
            # reachable (nothing, for a Skip
            # bought on a beaten slot), counts fruitless BEFORE any Skip, then
            # takes play()'s Skip path, then resets idle only if the level's
            # Beaten token arrived this visit.
            level_id = slots[slot][1]
            token = next((l for l in where[slot] if l.endswith(" - Beaten")), None)
            if slot in beaten and not buy:
                got = {loc for loc in where[slot] if loc not in collected
                       and loc not in unreachable and loc not in stranded
                       and need_met(plan, loc, held)}
                for loc in sorted(got):
                    collected.add(loc)
                    take_item(placements.get(loc), held, stock)
                if not got and park:
                    barren[slot] = frozenset(held)
                visits.append({"slot": slot, "level": level_id, "skip": False,
                               "got": len(got), "beaten": True, "reset": False,
                               "kind": "revisit"})
                continue

            forced = set()
            if not (buy and slot in beaten):
                forced = {loc for loc in where[slot] if loc not in collected
                          and loc not in unreachable and loc not in stranded
                          and need_met(plan, loc, held)}
            # A LEVEL THE GAME FINISHES ON ONE GROUP (KNOWN_COMPLETES_ON), the
            # way solve_level meets it: groups in controller order, stopping
            # at the first that ends the level. That banks the Beaten token;
            # every part not solved by then is stranded, because a revisit
            # forces nothing and the game rebuilds the level unsolved - only a
            # Skip releases those.
            #
            # WHICH ENDING depends on what is held: Spoons forced without
            # Stacking finishes on Size
            # and files "Solution: Size (Elastic)". Every other ending is
            # then one only a Skip makes; the one filed, if the logic has
            # not reached it, is withheld until it has.
            triggers = KNOWN_COMPLETES_ON.get(level_id, frozenset())
            if triggers and token is not None and token not in collected:
                finish, walked, ending = finish_on_one_group(
                    level_id, where[slot], plan, held, forced)
                if finish is not None:
                    endings = {l for l in where[slot] if is_solution_location(l)}
                    forced = ({l for l in forced if not is_part_location(l)
                               and l not in endings} | set(walked) | {token})
                    unreachable |= endings - {ending}
                    if ending is not None:
                        unreachable.discard(ending)
                        if need_met(plan, ending, held):
                            forced.add(ending)
                    stranded.update(
                        l for l in where[slot] if is_part_location(l)
                        and l not in collected and l not in walked)
            for loc in sorted(forced):
                collected.add(loc)
                take_item(placements.get(loc), held, stock)
            locked_part = any(loc not in collected and is_part_location(loc)
                              and not need_met(plan, loc, held)
                              for loc in where[slot])
            done = (token in forced) if token else all(
                l in collected for l in where[slot])
            # play(): a restored slot that completes needs no second token.
            if (slot in restored and not done and not locked_part
                    and level_id not in UNFORCEABLE
                    and (token is None or token in collected)):
                done = True
            if not done and not forced:
                fruitless[slot] = fruitless.get(slot, 0) + 1
                if park and fruitless[slot] >= park_after:
                    barren[slot] = frozenset(held)
            else:
                fruitless[slot] = 0

            # play(): `(forced and not done) or (not done and exhausted and
            # current not in skipped)`. Exhausted - every controller solved,
            # no completion - is an UNFORCEABLE level with nothing left
            # locked; any other level completes when forced.
            exhausted = (not done and not locked_part
                         and level_id in UNFORCEABLE)
            skip = (((buy and not done) or (exhausted and slot not in skipped))
                    and spent < stock["supply"])
            granted = set()
            if skip:
                spent += 1
                skipped.add(slot)
                granted = {loc for loc in where[slot] if loc not in collected}
                for loc in sorted(granted):
                    collected.add(loc)
                    take_item(placements.get(loc), held, stock)
                done = done or (token in granted)

            if done:
                beaten.add(slot)
            idle = 0 if done else idle + 1
            # play()'s end-of-attempt reconcile: every slot whose Beaten token
            # has been seen is beaten, whichever slot was open.
            for i in range(len(slots)):
                tok = next((l for l in where[i] if l.endswith(" - Beaten")), None)
                if tok is not None and tok in collected:
                    beaten.add(i)
            visits.append({
                "slot": slot, "level": level_id, "skip": skip,
                "got": len(forced) + len(granted), "beaten": slot in beaten,
                "reset": any(is_part_location(loc)
                             and placements.get(loc) == "Cat Trap"
                             for loc in forced),
                "kind": "attempt"})
            # play(): "nothing finished in N attempts; stopping".
            if idle >= len(slots) * 2:
                break
            continue

        for loc in where[slot]:
            if loc in collected:
                continue
            if not need_met(plan, loc, held):
                continue
            # A Skip grants the whole puzzle; forcing is limited to what the
            # harness can perform.
            if buy or loc not in unreachable:
                got.add(loc)

        # Two Skip mechanisms, as in play(): `buy` re-opens a BEATEN slot to
        # release what is stranded on it; `unforced` is solve_level spending
        # one on an UNBEATEN level it could not force at all.
        unforced = (not buy and not got and slot not in beaten
                    and spent < stock["supply"])
        if buy or unforced:
            spent += 1
            skipped.add(slot)
        if unforced:
            got = {loc for loc in where[slot] if loc not in collected}

        for loc in got:
            collected.add(loc)
            take_item(placements.get(loc), held, stock)

        # A Skip completes the level at once, so its traps land inside the
        # completion grace and miss; only a forced visit gets knocked over.
        reset = (not (buy or unforced)
                 and any(is_part_location(loc) and placements.get(loc) == "Cat Trap"
                         for loc in got))

        # BEATEN MEANS THE TOKEN, as play() counts it.
        token = next((l for l in where[slot] if l.endswith(" - Beaten")), None)
        if token is None:
            if all(loc in collected for loc in where[slot]):
                beaten.add(slot)
        elif token in collected:
            beaten.add(slot)

        visits.append({"slot": slot, "level": slots[slot][1],
                       "skip": bool(buy or unforced), "got": len(got),
                       "beaten": slot in beaten, "reset": reset})

        if len(beaten) >= len(slots) and not got:
            break

        if got:
            idle = 0
            fruitless[slot] = 0
        else:
            idle += 1
            fruitless[slot] = fruitless.get(slot, 0) + 1
            if park and fruitless[slot] >= park_after:
                barren[slot] = frozenset(held)

    if final is not None:
        final.update(held=set(held), collected=set(collected),
                     beaten=set(beaten), idle=idle, barren=dict(barren))
    return len(beaten), attempts, spent, visits


def why_unclearable(plan, where, placements, final):
    """One line per level the paper run could not beat: what it still
    needs, and where that sits. Pure."""
    skipless = skipless_levels()
    where_is = {}
    for loc, item in placements.items():
        where_is.setdefault(item, loc)
    lines = []
    for i, (_, level_id) in enumerate(plan["slots"]):
        if i in final["beaten"]:
            continue
        if level_id in KNOWN_NOTHING_TO_FORCE:
            lines.append(f"{level_id} registers nothing until a player "
                         f"starts it - the harness cannot force it")
            continue
        token = next((l for l in where[i] if l.endswith(" - Beaten")), None)
        needs = sorted(set(plan["requirements"].get(token, ())) - final["held"])
        if not needs:
            lines.append(f"{level_id} was never finished (nothing it needs is "
                         f"missing - a pack or a Skip it never got)")
            continue
        for ability in needs:
            loc = where_is.get(ability)
            if loc is None:
                lines.append(f"{level_id} needs {ability}, which the seed "
                             f"never places")
                continue
            j = next((j for j, locs in where.items() if loc in locs), None)
            owner = plan["slots"][j][1] if j is not None else ""
            alternate = j is not None and loc in alternate_solutions(j, where)
            if alternate and owner in skipless:
                how = ("an alternate solution on a generator level - forcing "
                       "makes one arrangement and the game cannot skip it")
            elif alternate:
                how = "an alternate solution, which only a Skip releases"
            else:
                how = "on a level the run never finished"
            lines.append(f"{level_id} needs {ability}, on {loc}: {how}")
    return lines


def plan_the_run(out_dir, seed_zip, plan, arrow=True, final=None):
    """paper_run for a generated seed: (beaten, Skips spent, visits).

    `arrow`: the full gate's arrow check beats arrow_slot in its own session
    first, so the run starts with it done. --quick has no arrow session.
    """
    where = locations_for_slots(plan)
    starting, placements = read_spoiler(out_dir, seed_zip)
    opening = [arrow_slot(plan["slots"], plan, where)] if arrow else []
    beaten, _attempts, spent, visits = paper_run(
        plan["slots"], plan, where, dict(placements), starting=starting,
        unreachable=harness_cannot_force(plan, where), production=True,
        opening=opening, final=final)
    return beaten, spent, visits


#: The first seed number the gate tries. What a number generates moves
#: whenever levels.json or the ids change, so generate_into checks each on
#: paper and walks on until one clears.
GATE_SEED = 20260906
SEED_TRIES = 20


def credits_left_behind(placements, final):
    """The location holding the Credits item, if the paper run never
    collected it; None otherwise. Pure.

    The credits are an ITEM, placed like any other, and they open only
    once it is held and every slot is beaten, so a run can beat every slot
    with it still on an alternate solution forcing never makes.
    """
    where = next((loc for loc, item in placements if item == "Credits"), None)
    if where is None or where in final.get("collected", set()):
        return None
    return where


def judge_seed(out_dir, seed_zip, arrow):
    """The pre-flight for one generated seed: (clears, lines, plan).

    Clears only if every location is reachable in some order AND the
    harness's own scheduler, run on paper, beats every slot and collects
    the Credits item. On success plan carries "order" and "visits", which
    play() reports against.
    """
    plan = read_plan(out_dir, seed_zip)
    # THE ARROW CHECK NEEDS A SLOT IT CAN FINISH (arrow_candidates). In a
    # seed whose opening holds only levels forcing cannot finish, levels that
    # finish on one group, or levels whose Beaten token needs an ability the
    # session lacks, the arrow is never pressed and the check tests nothing.
    if arrow and not arrow_candidates(plan["slots"], plan,
                                      locations_for_slots(plan)):
        return (False, ["no slot in the opening ends on the arrow (every one "
                        "is a level the arrow session cannot finish), so "
                        "the arrow check would test nothing"], plan)
    plan["order"], unreachable = completion_plan(out_dir, seed_zip, plan)
    n = len(plan["slots"])
    if unreachable:
        return (False, [f"{len(unreachable)} location(s) unreachable in any "
                        f"order - a generation bug: {unreachable[:3]}"], plan)
    final = {}
    beaten, spent, visits = plan_the_run(out_dir, seed_zip, plan,
                                         arrow=arrow, final=final)
    if beaten < n:
        _starting, placements = read_spoiler(out_dir, seed_zip)
        why = why_unclearable(plan, locations_for_slots(plan),
                              dict(placements), final)
        return (False, [f"the paper plan clears only {beaten}/{n}"]
                + ["   " + line for line in why[:4]], plan)
    _starting, placements = read_spoiler(out_dir, seed_zip)
    stranded = credits_left_behind(placements, final)
    if stranded:
        return (False, [f"the paper plan beats {n}/{n} but never collects "
                        f"the Credits item, on {stranded}"], plan)
    plan["visits"] = visits
    resets = sum(1 for v in visits if v["reset"])
    return (True, [f"the paper plan clears {n}/{n} in {len(visits)} "
                   f"visit(s), {spent} Skip(s), {resets} cat-trap reset(s)"],
            plan)


def generate_and_judge(yaml_dir, out, arrow, chosen, number):
    """Generate seed `number` into `out` and judge it: (clears, lines).
    Records (seed zip, plan) in `chosen`."""
    for f in os.listdir(out):
        os.remove(os.path.join(out, f))
    r = subprocess.run(
        [sys.executable, "Generate.py", "--player_files_path", yaml_dir,
         "--outputpath", out, "--seed", str(number)],
        cwd=AP, capture_output=True, text=True,
        env=dict(os.environ, SKIP_REQUIREMENTS_UPDATE="1"))
    if r.returncode != 0:
        print(r.stdout[-2500:], flush=True)
        print(r.stderr[-2500:], flush=True)
        sys.exit(f"generation failed for seed {number}")
    zips = [f for f in os.listdir(out) if f.endswith(".zip")]
    if not zips:
        sys.exit(f"generation produced no seed for {number}")
    clears, lines, plan = judge_seed(out, zips[0], arrow)
    chosen[number] = (zips[0], plan)
    return clears, [f"seed {number}: {lines[0]}"] + lines[1:]


def generate_into(yaml_dir, out, yaml, arrow, report):
    """Write the yaml, then generate from GATE_SEED up until judge_seed
    accepts one. Returns (seed number, seed zip, plan); exits loudly if
    none of SEED_TRIES clears. `out` ends holding only the chosen seed."""
    for d in (yaml_dir, out):
        os.makedirs(d, exist_ok=True)
        for f in os.listdir(d):
            os.remove(os.path.join(d, f))
    with open(os.path.join(yaml_dir, "e2e.yaml"), "w", encoding="utf-8") as f:
        f.write(yaml)

    chosen = {}
    number = first_clearable(
        range(GATE_SEED, GATE_SEED + SEED_TRIES),
        functools.partial(generate_and_judge, yaml_dir, out, arrow, chosen),
        report)
    if number is None:
        sys.exit(f"REFUSING TO RUN: no seed from {GATE_SEED} to "
                 f"{GATE_SEED + SEED_TRIES - 1} can be cleared on paper")
    seed_zip, plan = chosen[number]
    return number, seed_zip, plan


def preflight_skips(out_dir, seed_zip, plan):
    """skip_shortfall for a generated seed: (demand, supply)."""
    _load_ability_tables()
    with open(os.path.join(REPO, "apworld", "alttl", "data", "names.json"),
              encoding="utf-8") as f:
        names = json.load(f)["levels"]
    run = {names.get(level_id, {}).get("display", level_id): level_id
           for _, level_id in plan["slots"]}
    starting, placements = read_spoiler(out_dir, seed_zip)
    return skip_shortfall(run, starting, placements, _ABILITY_NAMES)


#: Items worth spending a Skip to release: without them the run stalls.
#: Not a Skip: releasing one costs one.
SKIP_WORTHY = ("Progressive Puzzle Pack",)


def skip_shortfall(slot_displays, starting, placements, abilities):
    """(demand, supply) of Skips, from the seed alone. Pure.

    DEMAND is one Skip per level only a Skip can finish or empty: every
    UNFORCEABLE level in the run, plus every other level whose
    alternate solution (any Solution but the one forcing files,
    forced_ending_all_open) holds an ability or pack, since forcing makes
    one arrangement. SUPPLY is the Skips in hand at the start plus those
    placed anywhere forcing reaches - which includes the PART checks of an
    UNFORCEABLE level, forced like any other.

    completion_plan cannot see this: it treats every location as earnable,
    so a seed whose demand exceeds its supply clears there and stalls in
    play.

    `slot_displays` maps each run level's display name to its levelId.
    """
    unforceable = {d for d, level_id in slot_displays.items()
                   if level_id in UNFORCEABLE}
    needs = set(unforceable)
    supply = sum(1 for item in starting if item == "Skip")
    by_length = sorted(slot_displays, key=len, reverse=True)
    for location, item in placements:
        display = next((d for d in by_length if location.startswith(d + " - ")),
                       location.rsplit(" - ", 1)[0])
        suffix = solution_suffix(location)
        alternate = (suffix is not None and suffix != forced_ending_all_open(
            slot_displays.get(display, "")))
        waits = display in unforceable and not is_part_location(location)
        if item == "Skip" and not alternate and not waits:
            supply += 1
        if alternate and (item in abilities or item in SKIP_WORTHY):
            needs.add(display)
    return len(needs), supply

def unsolved_controllers(text):
    """Indexes of controllers reported solved=False.

    Pure, so the self-test can check it without a game. A BepInEx log line is

        [Info   :ALTTL Dev Tools]   [3] ChalkPurple Jigsaw ... solved=False

    and the FIRST bracketed thing on it is the log prefix, not the controller
    index, so the prefix is dropped before the index is read.
    """
    todo = []
    for line in text.splitlines():
        if "solved=" not in line:
            continue
        # Drop the log prefix first, then read the index.
        body = line.split("] ", 1)[1] if "] " in line else line
        body = body.strip()
        if not body.startswith("["):
            continue
        try:
            idx = int(body[1:body.index("]")])
        except (ValueError, IndexError):
            continue
        if not body.rstrip().endswith("solved=False"):
            continue

        # SCENERY IS NOT WORK. A Pannables controller carries no location,
        # and cannot be force-solved: SetSolved takes, but dispatching the
        # solved event through the game's own handler throws
        # ArgumentOutOfRange, so it reports unsolved again on the next pass
        # and would use up every retry.
        #
        # Matched on the type the listing prints, not the controller's name,
        # because the names are per-level and the type is the fact.
        if NEVER_SOLVABLE in body:
            continue

        todo.append(idx)
    return todo


#: A row of the DevTools `locks` report.
LOCK_ROW = re.compile(
    r"\[(\d+)\] (.*?) type=(\S+) objects=(\d+) blocked=(\d+) dimmed=(\d+) "
    r"shared=(\d+) norenderer=(\d+) solved=(\S+)")

#: Written into the transcript when a level was refused because the run does
#: not hold its abilities. Distinct from EXHAUSTED_MARK, which means tried and
#: failed - a gated level has NOT been tried, must never buy a Skip, and comes
#: back on its own once the item arrives.
GATED_MARK = "harness: level gated, not attempted"

#: choose_slot's reason when a Skip is the ONLY way out of a deadlock:
#: nothing anywhere is playable, and every slot that could take a Skip is
#: still ability-gated.
#:
#: This exists so the verdict can tell an avoidable gate-paper from an
#: unavoidable one: with every unbeaten slot ability-gated and the missing
#: ability on a beaten slot's own uncollected locations, only a Skip opens
#: the loop. Failing the run for that would ask the harness to deadlock
#: instead; failing it for a gated Skip it did NOT have to spend is the
#: check worth keeping.
LAST_RESORT = "buy a skip: deadlocked, every candidate still gated"

#: The container locations the DLC yaml keeps progression off, as a
#: set the scheduler can consult (empty while yaml_text lists none). Same
#: source as the yaml, so the two cannot drift.
CONTAINER_EXCLUDES = frozenset(
    line.strip()[2:] for line in yaml_text(False, False, True).splitlines()
    if line.strip().startswith("- "))

#: Which controller indexes had been forced when the completion fired.
SOLVED_MARK = "harness: completed after solving "

#: solve_level publishes the CURRENT level's locked controller indexes
#: here, so the verdict never has to guess from prose that another
#: level may have written. "none" when nothing is locked.
LOCKED_MARK = "harness: locked controllers: "


def only_a_skip_can_finish(slot, where, collected):
    """Does this card hold something ONLY a Skip can release?

    Two kinds of location the harness can never earn by force-solving:

      * an ALTERNATE SOLUTION (alternate_solutions). Forcing a controller
        produces one arrangement, one ending; every other ending is a
        different arrangement and the harness cannot make it. 121
        locations in the table are these, 70 of them DLC.
      * a location in CONTAINER_EXCLUDES or KNOWN_EARLY_COMPLETE. Both
        are empty: the yaml excludes no location (drawer and cupboard
        locations are notALocation in levels.json) and no early-completing
        part is listed, so this test only matters for a future entry.

    Derived from the seed rather than from a hand-kept list like
    KNOWN_UNFORCEABLE (two base-game levels), so it is right for DLC and
    other content nobody has written an entry for, and it is a pure
    function of (slot, where, collected).
    """
    alternates = alternate_solutions(slot, where)
    for location in where.get(slot, ()):
        if location in collected:
            continue
        if location in alternates:
            return True
        if location in CONTAINER_EXCLUDES or location in KNOWN_EARLY_COMPLETE:
            return True
    return False


def has_uncollected(slot, where, collected):
    """Is there anything left on this card for a Skip to release?

    A Skip grants a puzzle's remaining locations. On a card where every
    location is already collected it grants NOTHING, and the mod says so
    - "skip: refused, slot 7 has nothing left to find".

    So the Skip paths filter on it: otherwise a Skip can go to a card with
    nothing outstanding while the item the run needs sits on another.

    Safe to filter on, unlike gating: a card with nothing outstanding
    cannot yield anything to anybody, so removing it from the candidates
    loses nothing at all.
    """
    return any(location not in collected for location in where.get(slot, ()))


def waiting_on_an_ability(slot, plan, where, held, collected):
    """Would WAITING free anything still outstanding on this slot?

    RANKS the stall path's candidates; it never removes them.
    A slot whose outstanding locations all have their abilities held is
    the better place to spend a Skip: waiting cannot free it, so the
    Skip is the only route. A slot still behind an ability frees itself
    when the item lands, and Skipping it buys past a gate - which the
    gate asserts against.

    NOT A FILTER: nearly every beaten slot with work left is behind an
    ability - that is why the work is left - so filtering leaves no
    candidate and the run cannot finish.
    """
    for location in where.get(slot, []):
        if location in collected:
            continue
        if not need_met(plan, location, held):
            return True
    return False


def beaten_slots(text, where):
    """Every slot whose Beaten token appears in `text`.

    READ THE TOKENS, DO NOT INFER FROM WHICH SLOT WAS OPEN: a token can
    arrive while another slot is current, and the mod's beaten COUNT does
    not say which slots ("the first n" is wrong whenever the arrow check
    did not start on slot 0). The mod's word stays final - this only
    decides WHICH slot the mod was talking about.
    """
    out = {}
    for slot, locations in where.items():
        for location in locations:
            if not location.endswith(" - Beaten"):
                continue
            if f"beaten: {location}" in text:
                out[slot] = location
    return out


def locked_controllers(log):
    """Which controllers on the loaded level the player cannot touch.

    ASKED, NOT INFERRED. The obvious alternative is to map each controller's
    class through abilities.json and compare against the held set - and that
    re-derives the answer from the very table this is meant to audit, so it
    would agree with a wrong one every time.

    The mod's own "abilities: N locked" line is no better: it is emitted only
    when the summary CHANGES on a lock pass, and not at all when locks are off
    or nothing is connected, so its absence means four different things - and
    the load wait (settle_level) consumes it before this would ever see it.

    So the game is asked directly. `dimmed` counts objects wearing the exact
    grey AbilityLocks paints, which nothing else writes. AbilityLocks applies
    on a postfix over ObjectController.RegisterObjectController, so a level
    is locked by the time it is on screen.

    Deliberately optimistic about a miss: reading an empty list for a
    level that is in fact gated costs one round and the level comes straight
    back, which is cheaper than a slower gate.
    """
    log.new()
    # The header is not the list: "locks: <level> N controller(s), ..." is
    # written first and its N rows after it, in the same frame. Read until
    # every row has landed.
    dev("locks")
    out = ""
    end = time.time() + 15
    rows_by = None
    while time.time() < end:
        out += log.new()
        if "locks: no level running" in out:
            break
        m = re.search(r"locks: .*? (\d+) controller\(s\)", out)
        if m:
            if len(LOCK_ROW.findall(out[m.start():])) >= int(m.group(1)):
                out += log.new()
                break
            if rows_by is None:
                rows_by = time.time() + 2.0
            elif time.time() > rows_by:
                break
        time.sleep(0.05)

    locked = {}
    for line in out.splitlines():
        m = LOCK_ROW.search(line)
        if m and int(m.group(6)) > 0:
            locked[int(m.group(1))] = m.group(3)
    return locked, out


def table_gated(level_id, plan, held):
    """Controller names on this level whose group the seed's logic has not
    reached with `held`. Pure.

    The other half of what solve_level refuses. The grey says what the mod
    locks; this says what the logic requires, which is what the paper plan
    follows. A group can be locked without going grey - Paper Plane
    Supplies' Chalk DraggablesOrdered has seven objects with no renderer,
    shared with the open drawer - and forcing it anyway would beat the level
    ahead of the plan. A part is
    judged by its own location, a group that is an ending of its own by
    that ending (Spoons' Stacked), and a level with one group by its first
    Solution.
    """
    _load_names()
    entry = _NAMES["levels"].get(level_id) or {}
    display = entry.get("display", level_id)
    parts = entry.get("parts") or {}
    endings = entry.get("endings") or []
    first = endings[0]["location"] if endings else "Solution 1"
    requirements = plan.get("requirements") or {}
    refused = set()
    for key, part in parts.items():
        own = next((e["location"] for e in endings if e.get("group") == key), None)
        if part.get("ending") and own is not None:
            loc = f"{display} - {own}"
        elif part.get("solutionOnly"):
            # Done only as part of the Solution (Mirror's little things).
            loc = f"{display} - {first}"
        elif len(parts) > 1:
            loc = f"{display} - {part['display']}"
        else:
            loc = f"{display} - {first}"
        if loc in requirements and not need_met(plan, loc, held):
            refused.update(part.get("members") or [])
    return refused


def listing_counts(text):
    """(registered, solved) from the last DevTools `controllers:` listing in
    `text`, or (0, 0). Pure."""
    registered, solved = 0, 0
    lines = text.splitlines()
    start = max((i for i, l in enumerate(lines) if "controllers: " in l
                 and " registered on " in l), default=None)
    if start is None:
        return 0, 0
    head = lines[start].split("controllers: ", 1)[1].split()[0]
    registered = int(head) if head.isdigit() else 0
    for line in lines[start + 1:]:
        if "controllers: " in line:
            break
        if "solved=True" in line:
            solved += 1
    return registered, solved


def pass_progress(before, after):
    """Did a pass move the level on - another controller registered, or
    another solved? Pure. A progressive level reveals one phase per pass
    (TupperwareNesting: 2, 3, ... 8 registered), and such a pass is not the
    level refusing to finish."""
    (reg_before, solved_before) = listing_counts(before)
    (reg_after, solved_after) = listing_counts(after)
    return reg_after > reg_before or solved_after > solved_before


def phase_arrived(before, after):
    """Did another controller register between two listings - the next phase
    of a progressive level coming in? Pure."""
    return listing_counts(after)[0] > listing_counts(before)[0]


#: Seconds to let a phase that just registered finish coming in before any
#: of it is forced. TupperwareNesting forced the moment its next controller
#: registers throws "An item with the same key has already been added" (Stack
#: 1, Stack 2, Tray) from a LeanTween callback; with a 3 s quiet wait after
#: each it does not. A player cannot solve a phase before it has arrived, so
#: this is the gate catching up with one.
PHASE_SETTLE = 3.0


#: Seconds a fully solved level may take to report complete. DLC2 Broken
#: Vases raises LevelComplete 13 s after its Draggables are solved, because
#: its Pannables (Action Only) plays first. Most one-pass levels in
#: fixtures/forceability.jsonl complete within 20 s, so 30; completion_wait
#: lengthens it for a level the sweep measured slower (DLC2 Curtains).
COMPLETION_WAIT = 30


def completion_wait(level_id):
    """The completion wait for one level: COMPLETION_WAIT, or longer where
    the sweep measured this level slower (DLC2 Curtains completes 49 s after
    it is forced). A multi-pass figure counts every
    pass, so only a one- or two-pass measurement is read as a delay."""
    row = FORCEABILITY.get(level_id) or {}
    took = row.get("all")
    if took is None or (row.get("passes") or 1) > 2:
        return COMPLETION_WAIT
    return max(COMPLETION_WAIT, took + 15)


def controller_listing(log, timeout=8.0):
    """Ask DevTools for the loaded level's controllers and return the listing
    once every row its header announces has landed ("controllers: N
    registered on ..." then N rows, each with " solved="), or "no level
    running". Two seconds past the header at most, whatever arrived."""
    dev("controllers")
    got = ""
    end = time.time() + timeout
    rows_by = None
    while time.time() < end:
        got += log.new()
        if "no level running" in got:
            return got
        m = re.search(r"controllers: (\d+) registered on ", got)
        if m:
            if got[m.start():].count(" solved=") >= int(m.group(1)):
                return got + log.new()
            if rows_by is None:
                rows_by = time.time() + 2.0
            elif time.time() > rows_by:
                return got
        time.sleep(0.05)
    return got


def solve_outcome(chunk, visit):
    """What the log after one forced solve says. Pure.

    "complete" only when this visit's text holds a LevelComplete. "gone" when
    the solve answered "no level running" without one: the level went away
    mid-pass (e.g. the mod relaunched the slot), and reading that as a
    completion would wait for a Beaten token that cannot come. "trapped"
    when a Cat Trap reset the puzzle. None otherwise.
    """
    if "LevelComplete " in visit:
        return "complete"
    if "no level running" in chunk:
        return "gone"
    if "cat(s) reset the puzzle" in chunk:
        return "trapped"
    return None


def solve_level(log, refuse=frozenset(), wait=None):
    """Solve every controller until the level reports complete.

    `refuse`: controller names the seed's logic has not reached yet
    (table_gated). Refused like a greyed one, so the run never gets ahead
    of its paper plan on a lock the mod cannot paint. `wait`: how long a
    solved level may take to complete (completion_wait); COMPLETION_WAIT
    when not given.

    SEVERAL PASSES: a Cat Trap resets the puzzle mid-level, unsolving what
    was already forced, so a single pass can leave the level incomplete. Each
    pass asks which controllers are actually unsolved and solves those, up
    to five times (refunded passes aside, below).

    IT ALSO REFUSES A PUZZLE THE RUN HAS NOT UNLOCKED. `solve:` sets a
    controller's solved flag and dispatches its event; the dimmer only ever
    touches the LevelObjects. The two never meet, so a forced solve would
    walk straight through a gate the player sees greyed out.
    """
    text = ""

    # PER CONTROLLER, NOT PER LEVEL: a partially gated level still has checks
    # a player can earn. A part location needs only ITS OWN group's
    # abilities, while the Beaten token needs the level's whole set (the
    # entries apworld/alttl/rules.py `requirements` builds), so the right
    # behaviour is to solve what is reachable, bank those parts, and leave
    # the level unfinished - which is exactly what a player does. Refusing
    # the lot forfeits the very checks that would unlock the rest of the run.
    gated, seen = locked_controllers(log)
    text += seen
    # THE LOGIC'S REFUSALS JOIN THE MOD'S, by name from the same report.
    # The grey still catches a group the table would let through; this
    # stops a group the table calls locked from being forced because
    # nothing on it could be painted.
    unreached = {}
    for line in seen.splitlines():
        m = LOCK_ROW.search(line)
        if m and m.group(2) in refuse and int(m.group(1)) not in gated:
            unreached[int(m.group(1))] = m.group(3)
    if unreached:
        say(6, "not forcing " + ", ".join(sorted(set(unreached.values())))
               + " - the seed's logic has not reached "
               + ("them" if len(unreached) > 1 else "it"))
    painted = dict(gated)
    gated = {**gated, **unreached}
    # PUBLISH IT, for THIS level, in a form nothing else can imitate.
    # AbilityLocks' "waiting on " summary describes whatever level is
    # ACTIVE, and a level loading behind the one being solved writes its
    # own; locked_controllers asks the game about the loaded level and
    # returns indexes, so this marker is scoped to the right level.
    text += (f"\n{LOCKED_MARK}"
             + (",".join(str(i) for i in sorted(gated)) if gated else "none")
             + "\n")
    if painted:
        say(6, "not forcing " + ", ".join(sorted(set(painted.values())))
               + " - the run cannot touch "
               + ("them" if len(painted) > 1 else "it"))

    # A CAT TRAP MUST NOT COST A PASS.
    #
    # The trap is an item at a FIXED location in the seed, so the spoiler
    # says exactly which check sends it and which level it knocks over (see
    # paper_run). It knocks the puzzle over mid-solve, and a fixed budget of
    # five passes would run out on the levels a trap hit rather than the
    # ones that are actually stuck - and a stalled level starves the rest of
    # the run of the abilities behind it.
    #
    # So a pass that a trap interrupted is refunded. The budget still exists
    # for a level that genuinely will not finish; it is just no longer spent on
    # the game doing what the game is supposed to do.
    solved_so_far = []
    budget = 5
    refunds = 0
    MAX_REFUNDS = 6
    # A PHASE THAT APPEARS IS NOT A WASTED PASS. TupperwareNesting registers
    # one controller per phase, eight in all - more than five passes.
    # Bounded, so a level that keeps changing still ends.
    phase_refunds = 0
    MAX_PHASE_REFUNDS = 12
    last_listing = ""
    attempt = -1
    while True:
        attempt += 1
        if attempt >= budget:
            break
        log.new()
        # THE HEADER IS NOT THE LIST: "controllers: 11 registered on ..."
        # lands before its "[n] Name ... solved=False" rows, and parsing at
        # that instant finds nothing unsolved. controller_listing waits for
        # every row the header announces.
        out = controller_listing(log)
        text += out
        # "no level running" is NOT proof of completion. DevTools says it
        # whenever ActiveLevelInterface is null, which covers a finished level
        # torn down, a level that never loaded, and one we navigated away
        # from (a level can solve every group, file its part checks and never
        # trigger its win condition).
        #
        # Kept as an EXIT from the solve loop, because there is nothing left to
        # solve either way, but reported honestly: the caller decides, and it
        # decides by asking the mod.
        if "LevelComplete " in out:
            return True, text
        if "no level running" in out:
            return "LevelComplete " in text, text

        # A PHASE THAT JUST REGISTERED IS STILL ARRIVING. Forcing it then
        # makes the game's own phase callback re-add the earlier controllers
        # to a dictionary and throw (PHASE_SETTLE); so wait, and list again.
        if attempt and phase_arrived(last_listing, out):
            time.sleep(PHASE_SETTLE)
            again = controller_listing(log)
            text += again
            if "LevelComplete " in again:
                return True, text
            if "controllers: " in again:
                out = again

        todo = unsolved_controllers(out)
        if attempt and pass_progress(last_listing, out) \
                and phase_refunds < MAX_PHASE_REFUNDS:
            phase_refunds += 1
            budget += 1
            registered, solved = listing_counts(out)
            say(6, f"the level moved on ({registered} controller(s), {solved} "
                   f"solved) - that pass does not count "
                   f"({phase_refunds}/{MAX_PHASE_REFUNDS})")
        if "controllers: " in out:
            last_listing = out

        # DROP THE ONES THE RUN CANNOT REACH. Forcing them would walk through
        # every ability gate in the run; leaving them is what a player has to
        # do. The level then simply does not complete, which is the honest
        # outcome and not an error.
        if gated:
            blocked_now = [i for i in todo if i in gated]
            todo = [i for i in todo if i not in gated]
            if blocked_now and not todo:
                # Nothing reachable is left undone, so this visit has taken the
                # level as far as the run's abilities allow. NOT exhausted -
                # that would buy a Skip, and a Skip must never paper over a
                # gate (see the "no Skip covered for a level the mod was still
                # gating" assertion).
                say(6, "everything still unsolved here is locked; leaving it "
                       "for when the abilities arrive")
                return False, text + GATED_MARK

        if not todo and "solved=" not in out:
            # No listing arrived at all - do not read that as "all solved".
            say(6, "the controller listing did not arrive; retrying")
            continue

        if not todo:
            # Every controller is solved. Either the completion already fired
            # and was read above, or it is about to - OR, on a PHASED level,
            # the next phase is still coming (TupperwareNesting's next
            # controller can register a second after a listing shows every
            # one solved). So the level is asked again every few seconds, and
            # a phase that appears goes back to the solve loop.
            deadline = time.time() + (wait or COMPLETION_WAIT)
            registered = listing_counts(out)[0]
            more, grew, said = "", False, 0.0
            ask_at = time.time() + 3.0
            while time.time() < deadline:
                more += log.new()
                if "LevelComplete " in more or "no level running" in more:
                    break
                if time.time() >= ask_at:
                    again = controller_listing(log)
                    more += again
                    if "LevelComplete " in more or "no level running" in more:
                        break
                    if listing_counts(again)[0] > registered:
                        grew = True
                        break
                    ask_at = time.time() + 3.0
                if time.time() - said > 8:
                    said = time.time()
                    say(6, f"waiting for the completion ({int(deadline - time.time())}s left)")
                time.sleep(0.1)
            text += more
            finished = ("LevelComplete " in more
                        or "no level running" in more)
            if grew and not finished:
                continue
            if not finished:
                # EXHAUSTED: nothing left to solve and the game still will
                # not call it done. Marked in the returned text because
                # that text is the only channel back to the caller - the
                # say() above goes to stdout (see EXHAUSTED_MARK).
                #
                # The clock goes in the log too, so a frozen timeScale shows
                # up when an exhausted level is read afterwards.
                dev("time", 1.0)
                text += log.new()
                text += "\n" + EXHAUSTED_MARK + "\n"
            return finished, text

        if attempt:
            say(6, f"pass {attempt + 1}: {len(todo)} controller(s) still unsolved")

        trapped = gone = False
        for i in todo:
            dev(f"solve:{i}", 0.5)
            solved_so_far.append(i)
            chunk = log.new()
            text += chunk
            outcome = solve_outcome(chunk, text)
            if outcome == "trapped":
                trapped = True
            if outcome == "gone":
                # NOT A COMPLETION: the level went away mid-pass. Wait for it
                # to come back and give the pass back, as for a cat trap - the
                # next pass lists what the reload left unsolved.
                gone = True
                say(6, "the level went away mid-pass without completing; "
                       "waiting for it to load again")
                loaded_level(log, seconds=20)
                text += log.new()
                break
            if outcome == "complete":
                # WHAT THE LEVEL ACTUALLY NEEDED. The completion arrived after
                # these controllers and no others, so anything the level lists
                # beyond them was not required to finish it.
                # WHY a controller went unforced matters as much as that it
                # did. "Not forced" covers two different things: LOCKED, so we
                # would not touch it, and ALREADY SOLVED when the level
                # loaded, so there was nothing to do. Only the first says
                # anything about what the level requires, so the locked set
                # is recorded beside the forced one.
                forced = ",".join(str(x) for x in solved_so_far)
                was_locked = ",".join(str(x) for x in sorted(gated)) or "none"
                text += ("\n" + SOLVED_MARK + forced
                         + " | locked: " + was_locked + "\n")
                return True, text

        # The puzzle was knocked over while we were solving it. That is the
        # game working, not the level being unfinishable, so give the pass
        # back - bounded, so a trap arriving every pass still terminates.
        if (trapped or gone) and refunds < MAX_REFUNDS:
            refunds += 1
            budget += 1
            say(6, f"{'a cat trap reset' if trapped else 'a relaunch interrupted'} "
                   f"the puzzle mid-solve; refunding the pass ({refunds}/{MAX_REFUNDS})")

    if refunds:
        say(6, f"gave up after {budget} passes, {refunds} of them refunded "
               f"for cat traps")
    return False, text


#: Unity FullScreenMode. 0 exclusive, 1 borderless, 2 maximised, 3 windowed.
WINDOWED = 3

#: The hashed value names Unity generates. Stable for a given build.
MODE_VALUE = "Screenmanager Fullscreen mode_h3630240806"
WIDTH_VALUE = "Screenmanager Resolution Width_h182942802"
HEIGHT_VALUE = "Screenmanager Resolution Height_h2627697771"


def display_setting():
    """What the player has the game set to. NEVER writes.

    Writing these registry values would not work and would do harm: the game
    applies its own `playerPrefs` from save1.json after startup, so it
    ignores them; it rewrites them from its RUNTIME state on exit; and the
    setting belongs to the person at the keyboard. So it is read and
    reported, and a run that finds fullscreen can warn instead of changing
    it.
    """
    try:
        import winreg
    except ImportError:
        return None

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SCREEN_KEY, 0,
                            winreg.KEY_QUERY_VALUE) as key:
            mode = winreg.QueryValueEx(key, MODE_VALUE)[0]
            width = winreg.QueryValueEx(key, WIDTH_VALUE)[0]
            height = winreg.QueryValueEx(key, HEIGHT_VALUE)[0]
        return mode, width, height
    except OSError:
        return None


def _plugin_features():
    """The feature names in Plugin.cs's patch table, in order. Pure.

    READ FROM THE SOURCE, not listed here, so a new feature cannot be left
    out of the check.
    """
    path = os.path.join(REPO, "src", "ALTTLArchipelago", "Plugin.cs")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    return tuple(re.findall(r'\("([a-z ]+)", typeof\(\w+\)\)', text))


#: Every feature Plugin patches. If one is missing from "features live", it
#: was defined and never installed; if it appears after "FEATURES DISABLED",
#: the patch threw at runtime and the whole class is off.
EXPECTED_FEATURES = _plugin_features()


def why_no_connection(text):
    """Why the mod did not connect, in a sentence, or None if it did.

    The failure this names otherwise looks like nothing at all: a 150-second
    countdown and "never connected". With the Steam client closed, the
    game's DLCManager reports no DLC at all, so the mod refuses any seed
    built with one and never connects. The log says so in two lines:

        DLC installed: none
        refusing the seed: this seed was built with ... which is not installed

    Launching the exe directly is still correct; it avoids the "no license"
    failure that steam:// gives on a family-shared copy. But DLC are
    entitlements, and only a running Steam client can vouch for them.
    """
    if "connected. " in text:
        return None

    refusal = line_with(text, "refusing the seed")
    if refusal:
        if "DLC installed: none" in text:
            return ("the game reports no DLC installed, so the mod refused a "
                    "DLC seed - START STEAM, or generate without DLC. " +
                    refusal.split("refusing the seed: ", 1)[-1].strip())
        return refusal.split("] ", 1)[-1].strip()

    if "no server at launch" in text:
        return ("the game found no server when it launched - it was started "
                "before MultiServer was listening")
    return None


def whole_log():
    """The whole of the last session's log, for questions about startup.

    The Log class hands out new text since the last read, which is right for
    waiting on something and wrong for asking "what did this launch say about
    itself" - the startup lines were consumed long before step 7.
    """
    try:
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def patch_problem(text):
    """What a launch says about its own patching, or None if all is well.

    Every launch logs which features are live, so a class missing from
    Plugin's patch list shows up here; and a patch the runtime refuses
    ("PATCH FAILED, ... IS DISABLED: IL Compile Error") is invisible to a
    STATIC check, since the class is registered and carries attributes.
    tools/check-patches.py covers the static half; this is the other half.
    """
    if "PATCH FAILED" in text or "FEATURES DISABLED" in text:
        for line in text.splitlines():
            if "PATCH FAILED" in line or "FEATURES DISABLED" in line:
                return line.split("] ", 1)[-1].strip()
        return "a patch failed"

    live = line_with(text, "features live:")
    if not live:
        return "the launch never said which features are live"
    missing = [f for f in EXPECTED_FEATURES if f not in live]
    if missing:
        return f"features never installed: {', '.join(missing)}"
    return None


def describe_display():
    """One line for the log, and whether it is going to take the screen."""
    now = display_setting()
    if now is None:
        return "display setting unknown", False
    mode, width, height = now
    windowed = mode == WINDOWED
    names = {0: "exclusive fullscreen", 1: "borderless fullscreen",
             2: "maximised", 3: "windowed"}
    return (f"{names.get(mode, f'mode {mode}')} {width}x{height}"
            + ("" if windowed else " - the player's own setting, left alone"),
            windowed)


def launch_and_connect(log, phase, what):
    """Start the game and wait for the run to be up. Returns the log text."""
    if ensure_no_steam_relaunch():
        say(phase, "wrote steam_appid.txt so the game stops restarting itself")
    what_display, _windowed = describe_display()
    say(phase, what_display)
    log.before_launch()
    launch_game()
    return log.wait(["connected. ", "Archipelago refused"], 150, phase, what)


def open_count(text, default):
    """How many slots the mod says are open, from everything logged so far."""
    best = default
    for line in text.splitlines():
        if "track:" not in line:
            continue
        try:
            if " open," in line:            # track: 8 puzzles, 4 open, 2 packs
                best = max(best, int(line.split("puzzles, ")[1].split(" open")[0]))
            elif "puzzles open" in line:    # track: 1/2 packs, 6 puzzles open
                best = max(best, int(line.split("packs, ")[1].split(" puzzles open")[0]))
        except (IndexError, ValueError):
            continue
    return best


def loaded_level(log, seconds=30, not_this=""):
    """Which puzzle is loaded and interactive right now, or "".

    Asked with `controllers`, not `state`. "N registered on <level>" only
    happens when a real, playable level is up, whereas gameState reported
    Gameplay in one run and RetryUI in the next for the very same action - it
    is not a signal worth trusting here.
    """
    end = time.time() + seconds
    text = ""
    while time.time() < end:
        log.new()
        dev("controllers", 1.2)
        out = log.wait(["controllers: "], 8, 6, "the level")
        time.sleep(1.2)
        out += log.new()
        text += out
        for line in out.splitlines():
            if "registered on " in line:
                name = line.split("registered on ", 1)[1].split(" levelInstance")[0]
                # The level being left is still loaded for a moment after the
                # arrow is pressed, so the first answer is often the old one.
                if name and name != not_this:
                    return name, text
        time.sleep(1.5)
    return "", text


def game_is_running():
    """Is the game still there at all?

    A dead game and a slow one look identical through a log file, and every
    wait in here is really "wait for the game to say something", which a
    closed game never will.
    """
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "@(Get-Process | Where-Object {$_.ProcessName -like '*Little*'})"
             ".Count"],
            capture_output=True, text=True, check=False, timeout=20)
        return not out.stdout.strip().startswith("0")
    except Exception:
        return True          # on doubt, carry on; this must never stop a run


def boot_level(log, index):
    """Open a level by index and wait until it is actually running.

    The probes' route (see "the player's own routes"): play() never boots,
    it opens a slot by its card on the run's track (open_slot).

    POLLS rather than sleeping once: the first boot of a session is slower
    than the rest, and a single fixed wait can call a level that loaded "did
    not open".
    """
    text = ""
    deadline = time.time() + 40
    while time.time() < deadline:
        log.new()
        sent = time.time()
        dev(f"boot:{index}")
        # Asked every half second: the level is usually up in two or three,
        # and a boot gets eighteen seconds before a second try.
        while time.time() - sent < 18:
            dev("state")
            out = log.wait(["state: gameState"], 8, 6, "the level")
            text += out
            if "gameState=GameplayModal_GameState" in out:
                text += answer_prompts(log)[1]
                continue
            if any(level_is_up(line, index) for line in out.splitlines()
                   if "state: gameState" in line):
                return True, text + settle_and_answer(log, sent, out)
            time.sleep(0.5)
    return False, text


def level_is_up(state_line, index):
    """Whether a DevTools `state` line shows level `index` running and loaded.

    "In gameplay" is not enough: the first line after a boot can still name
    the level the boot tore down ("activeLevel=DLC2 Corn index=1203 ...
    loaded=False ... level=null" for boot:1126, after a Skip). So the index
    must be the one booted, and the level loaded and present.
    """
    fields = dict(tok.split("=", 1) for tok in state_line.split() if "=" in tok)
    return (fields.get("gameState") == "Gameplay_GameState"
            and fields.get("index") == str(index)
            and fields.get("loaded") == "True"
            and fields.get("level") == "present")


def settle_level(log, since, least=2.5, quiet=1.2, most=8.0):
    """After a boot, until the level's controllers have registered and the
    lock's passes have gone quiet: no "abilities:" line (the lock's summary)
    and no registration for `quiet` seconds, at least `least` after the boot
    and at most `most`. solve_level reads the lock report first, and a report
    taken before the lock has painted would let it force a locked group."""
    text = ""
    last = time.time()
    while time.time() - since < most:
        chunk = log.new()
        text += chunk
        if "abilities: " in chunk or "registered" in chunk:
            last = time.time()
        if time.time() - since >= least and time.time() - last >= quiet:
            break
        time.sleep(0.1)
    return text


def prompt_raised(text):
    """Whether the game raised a modal prompt in this stretch of log. Pure.

    The load loops look for a prompt with one `state` and move on once the
    level is up, and Colour Assist on Spice Jars can go up a frame after that
    look. A puzzle then solved under the prompt, with the prompt declined
    after the completion, puts the game back in Gameplay instead of on the
    retry panel the arrow check needs.
    """
    return "SetGameState: GameplayModal_GameState" in text


def settle_and_answer(log, since, last):
    """settle_level, then answer a prompt that went up after the last `state`
    look (`last`, that look's output) or during the settle. Costs nothing on
    a load with no prompt: it only reads log text already collected."""
    settled = settle_level(log, since)
    if prompt_raised(last + settled):
        settled += answer_prompts(log)[1]
    return settled


def post_level_phase(state_line, menus_text):
    """Where the game is after a finished level: "coming", "panel" or "moved".

    "coming": the completion screen is still on its way - the finished level
    is still up, the retry state has begun with the panel not yet shown, or
    a next level is still loading. "panel": the retry panel is on screen.
    "moved": anywhere else, so there is nothing to wait for.
    """
    fields = dict(tok.split("=", 1) for tok in state_line.split() if "=" in tok)
    state = fields.get("gameState", "")
    if state == "RetryUI_GameState":
        shown = re.search(r"RetryMenu object=.* active=True alpha=1(\.0+)?\b",
                          menus_text)
        return "panel" if shown else "coming"
    if state == "Gameplay_GameState":
        if fields.get("solved") == "True":
            return "coming"
        if (fields.get("loaded") != "True" or fields.get("level") != "present"
                or fields.get("transitioning") == "True"):
            return "coming"
    return "moved"


def settle_post_level(log, most=12.0, hold=1.0):
    """Until the completion screen has arrived, before to_title navigates.

    The retry panel takes about four seconds to come up after a completion.
    replayselect sent before that is swallowed or opens the track and then
    loses the state back to the panel, leaving a level select with no Close
    button that menu:title then throws over in
    MenuManager.TransitionMenuOut. `hold` lets the mod's own Continue press
    (0.4 s after the panel settles) land first when it is making one.
    """
    text = ""
    start = time.time()
    panel_since = None
    phase = "coming"
    while time.time() - start < most:
        dev("state")
        dev("menus")
        out = log.wait(["menus: "], 4, 6, "the menu list")
        time.sleep(0.2)
        out += log.new()
        text += out
        phase = post_level_phase(line_with(out, "state: gameState"), out)
        if phase == "moved":
            return text
        if phase == "panel":
            panel_since = panel_since or time.time()
            if time.time() - panel_since >= hold:
                return text
        else:
            panel_since = None
        time.sleep(0.25)
    print(f"      the completion screen did not settle in {most:.0f}s "
          f"({phase}); unwinding anyway", flush=True)
    return text


def to_title(log):
    """Unwind to the title. Only used when the arrow cannot be followed.

    replayselect gets off the completion screen, menu:levels settles on the
    level select and menu:title returns to where a launch would have left you.
    Shorter versions throw: with no unwind, or only the pause menu's Level
    Select (which does nothing after a BEATEN level - the state stays
    RetryUI), the next levels raise exceptions, and replayselect alone makes
    a passing level start failing.
    """
    # THE FIXED SECONDS BELOW DO WORK AFTER A SKIP: the game reloads the
    # skipped level, and a boot sent before that finishes has the stage taken
    # back, so the next Skip lands on the wrong level. Shorten them only with
    # a test that spends one.
    text = settle_post_level(log)
    dev("replayselect", 4.0)
    dev("press:Confirm Button", 1.0)

    # A click at the Close button first, then the forced transition. The
    # click rarely reaches the title on its own (most unwinds fall through to
    # menu:title below); it is kept because it is free. menu:title is clean
    # because the game opens its own level select (Navigation does not
    # redirect ReplayMenu.LevelSelect), so it tears down a properly opened
    # menu.
    #
    # press: rather than clickbutton:, because only press: sends real pointer
    # events - clickbutton: fires onClick.Invoke() and silently does nothing
    # to a control wired through IPointerClickHandler.
    # log.new() CONSUMES the buffer, so every read has to be kept - a retry
    # loop that drops what it read would quietly starve the error census of
    # the lines it exists to inspect.
    text += log.new()
    for attempt in range(3):
        dev("press:Close Button", 2.5)
        chunk = log.new()
        text += chunk
        if "no active control named Close Button" not in chunk:
            break
        time.sleep(1.5)

    # Only if every click missed. DevTools skips a transition to a state the
    # game is already in, so this is a no-op when Close worked - and the log
    # says which, because a fallback that is silent is a fallback nobody knows
    # they are relying on.
    dev("menu:title", 3.0)
    return text + log.new()


# ------------------------------------------------- the player's own routes
#
# THE GATE MOVES THROUGH THE GAME ONLY THE WAY A PLAYER CAN. A forced state
# switch never takes an open level select down, and a post-level button
# pressed after the mod has moved on is no player's route; either can build
# the track twice or leave a screen no player sees. So:
#   - a finished level: its retry panel's Menu, then the pause menu's Levels;
#   - a running level: the pause menu (the game's own MenuOpen), then Levels;
#   - the title: its Levels;
#   - the next puzzle: a click on its card on the run's track.
# boot_level and to_title stay for the probes, which measure one level.

def menu_state(log):
    """(gameState, names of the active menus, the text read) right now."""
    log.new()
    dev("state")
    dev("menus")
    out = log.wait(["menus: "], 4, 6, "the menu list")
    time.sleep(0.3)
    out += log.new()
    return (*parse_menu_state(out), out)


def parse_menu_state(out):
    """(gameState, names of the active menus) from DevTools `state` + `menus`."""
    line = line_with(out, "state: gameState")
    fields = dict(tok.split("=", 1) for tok in line.split() if "=" in tok)
    menus = re.findall(r"\] +\[\d+\] (\w+) object=.* active=True", out)
    return fields.get("gameState", ""), menus


def press(log, name, settle=1.5):
    """A pointer click on a control by name: (handled, text)."""
    log.new()
    dev(f"press:{name}", settle)
    out = log.new()
    return "pointer click handled" in out, out


#: The game's one-off prompts, by the label of the button a player presses,
#: in DevTools `buttons` ("button '<name>' parent='<parent>' text='<label>'").
#: By label, never by name: the mod's own connection pane borrows the same
#: modal and its Confirm Button reads Connect or Disconnect. On a fresh
#: install:
#:   - Colour Assist, on the first puzzle with colour the run opens (Spice
#:     Jars in the base gate): Decline Button "Colour Assist Off", Confirm
#:     Button "Colour Assist On". Off,
#:     which leaves the puzzles as they are;
#:   - the multiple-solutions tutorial, on the retry panel after the first
#:     completion: three pages, each a Confirm Button "Okay".
PROMPT_ANSWERS = ("Colour Assist Off", "Okay")


def prompt_button(buttons_text):
    """The control to press for a game prompt on screen, or None. Pure."""
    for label in PROMPT_ANSWERS:
        m = re.search(r"button '([^']+)' parent='[^']*' text='" + re.escape(label) + "'",
                      buttons_text)
        if m:
            return m.group(1)
    return None


def answer_prompts(log, most=6):
    """Answer the game's one-off prompts as a player does, until none is up.
    (pressed, text)."""
    text, pressed = "", 0
    for _ in range(most):
        log.new()
        dev("buttons", 1.0)
        out = log.wait(["buttons: "], 4, 6, "the buttons")
        time.sleep(0.2)
        out += log.new()
        text += out
        name = prompt_button(out)
        if name is None:
            break
        label = re.search(r"button '" + re.escape(name) + r"' parent='[^']*' text='([^']*)'", out)
        say(6, f"      answering the game's prompt: {label.group(1) if label else name}")
        log.new()
        dev(f"press:{name}", 1.5)
        text += log.new()
        pressed += 1
    return pressed, text


def track_items(log):
    """(the track is on screen, [(position, level id)], text) from `sections`."""
    log.new()
    dev("sections", 1.0)
    out = log.wait(["LevelsTrack (", "no LevelSelect"], 6, 6, "the track list")
    time.sleep(0.3)
    out += log.new()
    items = [(int(p), lid) for p, lid in re.findall(r"  track\[(\d+)\] (.+?) unlocked=", out)]
    return "LevelsTrack (live)" in out, items, out


def card_position(items, slots, slot):
    """The track position of `slot`'s card: the k-th card of its level, k being
    its instance among the run's slots of that level, or None."""
    level_id = slots[slot][1]
    k = sum(1 for i in range(slot) if slots[i][1] == level_id)
    hits = [p for p, lid in items if lid == level_id]
    return hits[k] if k < len(hits) else None


def route_step(state, menus):
    """The player's next move towards the run's track from what is on screen:
    "track" (it may be up already), a button to press, "pause", or "wait".

    The menu decides before the state. A player's Esc enters Menu_GameState
    with the Main Menu up, and DevTools `pause` does the same; only the
    event-only `pause:event` leaves the state at Gameplay_GameState with the
    menu up. Either way the open Main Menu means press Levels.
    """
    if state == "Levels_GameState":
        return "track"
    if "MainMenu" in menus or "TitleMenu" in menus:
        return "Levels Button"
    if state == "RetryUI_GameState":
        return "Menu Button" if "RetryMenu" in menus else "wait"
    if state == "Gameplay_GameState":
        return "pause"
    # The DLC's own level select and every transition: the mod or the game
    # is moving; wait for where it lands.
    return "wait"


def to_track(log, finished=False, most=40.0):
    """Onto the run's track by the player's buttons. (on the track, text).

    `finished`: the visit just completed its level, so wait for the
    completion screen first (settle_post_level) - navigating while it is
    still coming in leaves a level select with no Close button.
    """
    text = settle_post_level(log) if finished else ""
    end = time.time() + most
    while time.time() < end:
        state, menus, out = menu_state(log)
        text += out
        # A game prompt over the level or the retry panel is answered first,
        # as a player must before anything under it takes a click.
        if state in ("GameplayModal_GameState", "RetryUI_GameState"):
            pressed, out = answer_prompts(log)
            text += out
            if pressed:
                continue
        step = route_step(state, menus)
        if step == "track":
            live, _items, out = track_items(log)
            text += out
            if live:
                return True, text
        elif step == "pause":
            log.new()
            dev("pause", 2.0)
            text += log.new()
        elif step != "wait":
            text += press(log, step, 3.0 if step == "Levels Button" else 2.0)[1]
        time.sleep(1.0)
    say(6, "      could not reach the run's track by the player's buttons")
    return False, text


def open_slot(log, slots, slot, index, most=45.0):
    """Click `slot`'s card on the run's track and wait until its level runs.
    (opened, text), as boot_level returns."""
    text = ""
    end = time.time() + most
    while time.time() < end:
        ok, out = to_track(log)
        text += out
        if not ok:
            return False, text
        _live, items, out = track_items(log)
        text += out
        position = card_position(items, slots, slot)
        if position is None:
            say(6, f"      slot {slot} {slots[slot][1]} has no card on the track")
            return False, text
        log.new()
        sent = time.time()
        dev(f"clicktrack:{position}", 1.0)
        out = log.wait([f"now playing slot {slot}", "not up yet", "not on the track"],
                       8, 6, f"slot {slot}'s card")
        text += out
        if "not up yet" in out:
            time.sleep(2.0)
            continue
        while time.time() - sent < 25:
            dev("state")
            out = log.wait(["state: gameState"], 8, 6, "the level")
            text += out
            if "gameState=GameplayModal_GameState" in out:
                text += answer_prompts(log)[1]
                continue
            if any(level_is_up(line, index) for line in out.splitlines()
                   if "state: gameState" in line):
                return True, text + settle_and_answer(log, sent, out)
            time.sleep(0.5)
    return False, text


def running_index(log):
    """The index of the level running and unfinished right now, or None."""
    log.new()
    dev("state")
    out = log.wait(["state: gameState"], 6, 6, "the state")
    line = line_with(out, "state: gameState")
    fields = dict(tok.split("=", 1) for tok in line.split() if "=" in tok)
    if (fields.get("gameState") == "Gameplay_GameState" and fields.get("loaded") == "True"
            and fields.get("level") == "present" and fields.get("solved") == "False"):
        try:
            return int(fields.get("index", "")), out
        except ValueError:
            return None, out
    return None, out


def check_arrow(log, plan):
    """Verify the next-level arrow in a session of its own, then throw it away.

    A press is the game's own NextLevel transition: the mod's
    LetTheGameAdvance lets it through, and AfterGetNextLevelIndex answers
    which slot comes next.

    The arrow gets a game of its own, which also checks a fresh launch's
    pause-menu Exit (check_pause_exit). Playing the run on in the arrow's
    game passes the gate too, so the split only keeps a failure in one from
    being blamed on the other. Two launches
    instead of one, about ninety seconds, and worth it: the arrow is the route
    a player actually uses after finishing a puzzle, and the mod patches it to
    stop the game sending a daily-pool level to the Daily Tidy page. Asserting
    it matters more than the launch count does.

    Returns (slot the arrow opened, a slot that would count as correct, the
    session's log text) - or (None, None, text). The first two are equal when
    the arrow opened another puzzle of this run, which is the property being
    asserted; see the note below.
    """
    slots = plan["slots"]
    by_name = {name: i for i, (_, name) in enumerate(slots)}

    text = launch_and_connect(log, 5, "the connection for the arrow check")
    if "connected. " not in text:
        return None, None, text

    # A SLOT THE ARROW CHECK CAN ACTUALLY FINISH, not slot 0 (see
    # arrow_candidates). Falling back to slot 0 when no slot qualifies runs
    # the check rather than skipping it silently.
    where = locations_for_slots(plan)
    first = arrow_slot(slots, plan, where)
    if first != 0:
        say(5, f"arrow check using slot {first} {slots[first][1]} - "
               f"slot 0 {slots[0][1]} needs abilities this session lacks")

    index, level_id = slots[first]
    # The title's Levels, then the card: the player's way in.
    opened, out = open_slot(log, slots, first, index)
    text += out
    if not opened:
        close_game()
        return None, None, text

    done, chunk = solve_level(log, refuse=table_gated(
        level_id, plan, set(plan.get("starting_abilities") or ())),
        wait=completion_wait(level_id))
    text += chunk
    if not done:
        close_game()
        return None, None, text

    # THE MOD MAY MOVE ON ITSELF, on a level with nothing left to find.
    # Pressing again starts a second advance over the first, and the pause
    # menu's Exit then does nothing. Its "retry panel: ... ->" line at the
    # completion says which:
    # "-> panel" shows the panel, whose Continue is pressed; "without showing
    # the panel" or "straight on" moves on alone, and is waited for.
    text += log.new()
    if "retry panel: slot" not in text:
        text += log.wait(["retry panel: slot"], 6, 6, "the mod's panel decision")
    decision = line_with(text, "retry panel: slot")
    if "without showing the panel" in decision or "straight on" in decision:
        # The mod (or the game's straight-on route) moves on by itself, as a
        # player sees it do: there is no panel and no Continue to press.
        text += log.wait(list(AUTO_MOVE_MARKS), 12, 6, "the mod's own move on")
    elif AUTO_ARROW_MARK not in text:
        # The panel shows: its own Continue, the arrow a player presses,
        # once the panel has come in.
        for _ in range(5):
            # The multiple-solutions tutorial comes up on this panel after a
            # fresh install's first completion; a player closes it first.
            text += answer_prompts(log)[1]
            pressed, out = press(log, "Continue Button", 1.0)
            text += out
            if pressed or any(mark in text for mark in AUTO_MOVE_MARKS):
                break
            time.sleep(1.5)
    # Capture the mod's own line BEFORE loaded_level runs: its first log.new()
    # discards whatever has arrived, including "navigation: replay Next",
    # which the summary's arrow-press count reads.
    text += log.new()
    name, out = loaded_level(log, 30, not_this=level_id)
    text += out
    # ANY OTHER SLOT OF THIS RUN, and deliberately not a specific one: which
    # slot comes next is the mod's own ordering, and encoding a guess at it
    # makes this test fail on a working arrow. What the test is FOR: left to
    # route by level kind, the game sends a daily-pool puzzle to the Daily
    # Tidy page and drops the player out of their run. So the question is
    # "did it open another puzzle of this run" - a name that is not in the
    # run, or no level at all, still fails.
    got = by_name.get(name)
    expected = got if (got is not None and got != first) else first
    say(5, f"      the arrow opened "
           f"{('slot ' + str(got) + ' ' + name) if got is not None else (name or 'nothing')}"
           f", started on slot {first} {slots[first][1]}")

    text += check_pause_exit(log)

    close_game()
    time.sleep(2)
    return got, expected, text


def check_pause_exit(log):
    """Press the pause menu's Exit, with a real run up.

    Done HERE, inside the throwaway arrow session, because the two things this
    needs are a genuine connected run and a genuinely running level - and this
    session already has both. (Pressed too early, Exit takes the UNPATCHED
    path; forcing the pause menu open over a level select draws both screens
    at once, a state no player reaches.)

    What the mod fixes: vanilla ExitGame decides where to go from the level's
    KIND, and a run's levels leave it with no answer, so the click lands, the
    handler runs, and the pause menu stays on screen.

    The assertion is the mod's own line plus the pause menu being gone. Either
    alone is too weak: the line without the menu closing would mean the
    redirect ran and did not work, and the menu closing without the line would
    mean vanilla handled it and the fix never engaged.
    """
    log.new()
    dev("pause", 2.5)
    dev("buttons", 1.5)
    before = log.new()
    if "Resume Button" not in before:
        say(5, "      could not open the pause menu; Exit not checked")
        return before

    # press:, not clickbutton:. The question this check answers is "does Exit
    # work for a user", and a user generates pointerDown / pointerUp /
    # pointerClick - which is what press: sends. clickbutton: calls
    # onClick.Invoke() and reaches only serialised listeners, so it can pass
    # for a control a real click would never reach.
    dev("press:Exit Button", 3.0)
    dev("buttons", 1.5)
    after = log.new()

    redirected = "Exit -> the title screen" in after
    closed = "Resume Button" not in after
    say(5, f"      Exit: redirect ran={redirected}, pause menu closed={closed}")

    # A line the assertion can read, with both halves: the marker alone would
    # pass for a redirect that ran and left the player at the pause menu.
    verdict = (f"harness: exit check redirect={redirected} closed={closed}\n")
    return before + after + verdict


def play(log, plan, earlier=""):
    """Play the run the way a player does, by the player's own routes only.

    Each visit opens the puzzle the scheduler chose. When the game has already
    moved on to it, the visit plays it in place. Otherwise the visit leaves
    whatever is up by the player's buttons (the retry panel's Menu, the pause
    menu, the title's Levels) and clicks the puzzle's card on the run's track.
    See "the player's own routes" above: no boot:, no forced menu state.

    The next-level arrow, the other way a player goes on, is asserted in its
    own session (check_arrow).
    """
    global CREDITS_LEVEL_INDEX
    CREDITS_LEVEL_INDEX = FINALE_INDEX.get(plan.get("credits"), 84)
    slots = plan["slots"]
    by_name = {name: i for i, (_, name) in enumerate(slots)}
    beaten = {}
    planned = plan.get("visits") or []
    visit = [0]
    set_progress(lambda: (len(beaten), len(slots), visit[0], len(planned)))
    skipless = skipless_levels()
    attempts = collections.Counter()
    #: Slots a Skip has already been spent on - one each, at most.
    skipped = set()
    #: Beaten slots the run is stuck behind, to be cleared with a Skip.
    #: See the stall handler below for when this is populated.
    skip_anyway = set()
    #: [(level_id, was_still_ability_gated, reason)] for every Skip spent.
    #: reason is "last-resort" - every candidate was gated and the only
    #: alternative was a deadlock (LAST_RESORT) - "unforceable" - the level
    #: could not be beaten - or "unreachable-check" - it was beaten and an
    #: item sat on one of its locations the harness cannot work. Only
    #: "unforceable" is judged against UNFORCEABLE.
    #: The gate asserts against this rather than letting a skipped level read
    #: as an ordinary win.
    spent = []
    #: Levels that reached the skip path on a visit with no bought Skip
    #: (skip_anyway), while not in UNFORCEABLE and holding nothing only a
    #: Skip can release (only_a_skip_can_finish).
    #: The Skip is REFUSED rather than spent, so these are the run's real
    #: defects instead of an aggregate discovered after the supply is gone.
    surprises = []
    surprised = set()
    #: Slots whose Skip was the only alternative to a deadlock.
    last_resort = set()
    needed = []
    #: Slots gone back to after everything was beaten, to pick up checks that
    #: were gated by an ability at the time. One pass each; see the revisit
    #: block below for why it exists and why it cannot spin.
    revisited = set()
    #: True once the mod has refused a Skip for want of supply, until one
    #: arrives. Read from its own words rather than counted here: the run
    #: starts with some, earns more as items, and the harness has no other
    #: view of the balance.
    skips_out = False
    #: slot -> what the run held when a visit there collected nothing.
    barren = {}
    #: slot -> consecutive attempts that collected nothing. Reset by any
    #: progress; see the parking note below for why one miss is not enough.
    fruitless = {}
    credits = False
    idle = 0
    last_done = True   # nothing is running yet; read before each visit opens

    # STUCK IS NOT THE SAME AS SLOW. idle counts rounds that finished
    # nothing, and stops after 2 per slot: right for a run waiting on
    # abilities, where the next item may unblock a slot. A level that will
    # not LOAD never recovers, so it gets its own, shorter limit, and so does
    # a run that has beaten nothing for STALL_SECONDS.
    unopened = 0            # visits whose level did not open, in a row
    MAX_UNOPENED = 3
    last_progress = time.time()
    STALL_SECONDS = 420     # nothing beaten for seven minutes

    # Slots the mod already had a Beaten token for when this session connected -
    # the arrow session beats one, and it will never file a second token for it.
    restored = set()

    where = locations_for_slots(plan)

    first = launch_and_connect(log, 5, "the connection")
    if "connected. " not in first:
        # The same shape as the return at the end of this function, so
        # main() can unpack it and report "connected to the server: FAIL".
        return [], False, first, 0, first, [], []
    # What the arrow session filed, carried in: the mod logs nothing when an
    # already-filed location is solved again (Checks.Report), so without
    # these the run sees that slot as unfinished and revisits it for nothing.
    transcript = carried_checks(earlier) + first
    open_slots = open_count(first, plan["boundaries"][0])

    say(6, f"{len(slots)} slots, boundaries {plan['boundaries']}, "
           f"{open_slots} open")

    # WHICH slots an earlier session already beat - not how many. The mod
    # does not re-file a location the ledger already has, so a slot wrongly
    # thought unbeaten is asked for a token it can never send. The earlier
    # session's own transcript names the level it beat (beaten_slots).
    for i in beaten_slots(earlier, where):
        restored.add(i)
        say(6, f"slot {i} {slots[i][1]} was beaten in an earlier "
               f"session - not demanding a second token")

    # The mod's count is the cross-check. If it disagrees with what the
    # transcript named, SAY SO: the run is about to spend rounds on a slot
    # it cannot satisfy.
    for line in transcript.splitlines():
        if "run state:" in line and "puzzle(s) beaten" in line:
            try:
                n = int(line.split("hint page(s) opened, ")[1].split(" puzzle")[0])
            except (IndexError, ValueError):
                n = 0
            if n != len(restored):
                say(6, f"WARNING: the mod carried {n} beaten puzzle(s) but "
                       f"the earlier transcript names {len(restored)}. A "
                       f"slot that is beaten and unnamed will be asked for "
                       f"a token it can never send.")

    current = None          # slot index of the puzzle now open, or None
    for step in range(1, MAX_ROUNDS + 1):
        # ALL BEATEN IS NOT THE SAME AS DONE. Beating every puzzle leaves
        # behind any part that was gated by an ability at the time, and the
        # goal can sit behind exactly one of those - see the revisit block
        # below. Stop when the credits are open, or when a revisit pass has
        # been spent on every slot and there is nothing further to try.
        #
        # READ FIRST, THEN DECIDE. The last token's credits come back from
        # the server a moment after it, and a stale flag would start a visit
        # the paper plan does not have.
        transcript += log.new()
        if len(beaten) >= len(slots) and "credits: unlocked" not in transcript:
            transcript += log.wait(["credits: unlocked"], 15, 6, "the credits")
        if "credits: unlocked" in transcript:
            credits = True
        if len(beaten) >= len(slots) and (credits or revisited >= beaten.keys()):
            break

        was = open_slots
        open_slots = open_count(transcript, open_slots)
        if open_slots > was:
            say(6, f"a pack opened more: {open_slots} slot(s) now available")

        # What the run holds RIGHT NOW. Read once per round, because both
        # the playable filter and the revisit rule below depend on it.
        held = run_holds(transcript, plan)

        # Nothing open, or the arrow led somewhere unusable: pick a slot and
        # open it the long way.
        if current is None:
            # THE WHOLE DECISION LIVES IN choose_slot, which is pure and
            # tested in tools/test_scheduler.py (mutation-checked by
            # tools/mutate-scheduler.py).
            collected = collected_locations(transcript)
            current, why, buy_skip = choose_slot(
                slots, plan, where,
                open_slots=open_slots, beaten=set(beaten), attempts=attempts,
                barren=barren, held=held, collected=collected,
                skipped=skipped, credits=credits, idle=idle,
                skips_out=skips_out, skipless=skipless)

            if current is None:
                say(6, f"{len(beaten)}/{len(slots)} beaten and "
                       f"{open_slots} open - {why}")
                break

            if buy_skip:
                skip_anyway.add(current)
                if why == LAST_RESORT:
                    last_resort.add(current)
                say(6, f"{open_slots} of {len(slots)} slots "
                       f"open and nothing solvable - an item is on a "
                       f"location the harness cannot reach; spending a "
                       f"Skip to release it")
            elif why == "revisit for gated checks":
                if REVISIT_MARK not in transcript:
                    transcript += "\n" + REVISIT_MARK + "\n"
                say(6, f"all beaten but the credits are not "
                       f"open - revisiting for checks that were gated")

            if current in beaten:
                revisited.add(current)
            index, level_id = slots[current]

            # THE SEED IS FIXED, SO EVERY VISIT IS KNOWN IN ADVANCE: the paper
            # plan (plan_the_run) is this same scheduler run over the spoiler.
            # A visit that is not the planned one means the model or the mod
            # is wrong, and the rounds after it would only compound that.
            visit[0] += 1
            astray = off_plan(visit[0], level_id, planned)
            if planned and astray:
                say(6, f"UNEXPECTED: {astray}. Stopping the run - unit test "
                       f"this, then fix it.")
                transcript += "\n" + OFF_PLAN_MARK + "\n"
                break

            # IN BY THE PLAYER'S ROUTE (see "the player's own routes"): the
            # puzzle the game already moved on to, when it is this one - a
            # player plays what is in front of them - and otherwise its card
            # on the run's track. Never boot:, which is no player's route.
            if last_done:
                transcript += settle_post_level(log)
            running, out = running_index(log)
            transcript += out
            if running == index:
                opened, out = True, settle_level(log, time.time())
            else:
                opened, out = open_slot(log, slots, current, index)
            transcript += out
            if not opened:
                if not game_is_running():
                    say(6, "STOPPING: the game is no longer running. Everything "
                           "after this would be the harness talking to itself.")
                    break
                unopened += 1
                say(6, f"slot {current} {level_id} did not open "
                       f"({unopened} in a row)")
                current, idle = None, idle + 1
                if unopened >= MAX_UNOPENED:
                    say(6, f"STOPPING: {unopened} boots in a row produced no "
                           f"level. That is a broken harness or a broken build, "
                           f"not a run waiting on items - the remaining rounds "
                           f"would only repeat it.")
                    break
                if idle >= len(slots) * 2:
                    break
                continue
            unopened = 0

        index, level_id = slots[current]
        attempts[current] += 1

        # A REVISIT IS A VISIT, NOT A RE-SOLVE.
        #
        # Coming back to a beaten level exists to collect checks that were
        # gated last time, and the mod does that by itself: a part solved
        # before its ability arrived was withheld, and Checks.FileWithheld
        # files it once the item arrives. Forcing them again is
        # not just redundant, it actively breaks the run - the game raises
        # "already solved as far as the level is concerned" for every one
        # (DevTools logs it at info level), no completion comes, the harness
        # reads the level as exhausted, and the Skip path either refuses it
        # as a surprise (failing the gate) or, where the card still holds an
        # alternate solution, spends a Skip on a level that never needed one.
        # UNLESS IT WAS PICKED TO HAVE A SKIP SPENT ON IT. The stuck path
        # above deliberately chooses an already-beaten slot so a Skip
        # releases an item stranded on a location the harness cannot force -
        # an alternate solution, say (harness_cannot_force) - so skip_anyway
        # slots go on to the spend below.
        if current in beaten and current not in skip_anyway:
            say(6, f"revisiting {level_id} for checks that "
                   f"are reachable now - not re-solving it")
            before = len(collected_locations(transcript))
            transcript += log.wait(["check:", "checks:", "beaten:"], 12, 6,
                                   "the gated checks")
            last_done = False

            # A VISIT THAT COLLECTS NOTHING MUST NOT REPEAT. slot_has_work
            # believing there is something here, and the visit finding
            # nothing, means the two disagree - and without this the loop
            # simply asks again forever. Parking the slot until the run
            # holds something new turns an infinite spin into one wasted
            # round, and the count below makes the disagreement visible
            # rather than silent.
            if len(collected_locations(transcript)) == before:
                barren[current] = frozenset(held)
                say(6, f"{level_id} had nothing to collect "
                       f"after all - parking it until an item arrives")

            # RELEASE THE SLOT. The top of the loop only picks a new one
            # when `current is None`; leaving it set means the next round
            # skips selection (and the barren guard) entirely and comes
            # straight back here.
            current = None
            continue

        collected_before = len(collected_locations(transcript))
        # A spent Skip leaves a finished level behind (or, where the mod fell
        # back, the track) even when it banks no new token: see last_done.
        skip_spent = False
        if current in beaten and current in skip_anyway:
            # A SKIP BOUGHT FOR A BEATEN SLOT IS SPENT WITHOUT FORCING FIRST,
            # the way a player releases what is left: open it, press Skip.
            # Forcing would re-complete the level, the mod would move on to
            # the next slot, and the Skip would land there.
            done, chunk, tail = False, "", ""
        else:
            refuse = table_gated(slots[current][1], plan, held)
            done, chunk = solve_level(
                log, refuse=refuse,
                wait=completion_wait(slots[current][1]))
            transcript += chunk
            # WAIT ONLY FOR WHAT HAS NOT ALREADY BEEN READ. The mod files its
            # checks and the Beaten token as the level completes, so
            # solve_level has almost always read them already, and a wait
            # that sees only NEW lines would sit out its full ten seconds. A
            # finished level still waits for its token if it has not come; an
            # unfinished one filed its part checks while it was solved, so a
            # short look for a straggler is enough.
            if done:
                tail = ("" if "beaten:" in chunk or current in restored
                        else log.wait(["beaten:"], 10, 6, "the Beaten token"))
            else:
                tail = log.wait(["beaten:", "check:", "credits:"], 2, 6, "the check")
            transcript += tail

        # AN ATTEMPT THAT ACHIEVED NOTHING MUST NOT REPEAT - the unbeaten
        # half of the `barren` guard; the beaten half is in the revisit
        # branch above.
        #
        # slot_has_work reads the seed's table, which says what a PLAYER
        # could earn. The harness is weaker: it forces controller flags and
        # cannot pull a drawer. Where the two disagree a level looks
        # permanently worth visiting.
        #
        # The Skip path fires on elapsed idle rounds, not on an empty
        # candidate list, so parking cannot move Skip timing; with Skips
        # exhausted, parking is what stops the grind (see TestAWholeRun).
        if not done and len(collected_locations(transcript)) == collected_before:
            fruitless[current] = fruitless.get(current, 0) + 1
            # TWICE IN A ROW, NOT ONCE. Parking on a single empty attempt
            # assumes "collected nothing" means "nothing collectable until
            # an item arrives", and the harness breaks that assumption by
            # itself: a cat trap resets a puzzle mid-solve, and a phased
            # level reveals controllers only on a later visit. Both yield
            # nothing once and something next time with no item in between
            # (the gate's paper plan models neither; paper_run's `flaky` knob
            # stands in for both, and test_scheduler
            # TestTransientFailuresDoNotEndTheRun pins parking after two).
            if fruitless[current] >= 2:
                barren[current] = frozenset(held)
                say(6, f"{level_id} yielded nothing twice "
                       f"running - parking it until an item arrives")
        else:
            fruitless[current] = 0

        # WHAT THIS LEVEL ACTUALLY NEEDED. solve_level records which
        # controllers had been forced when the completion fired; only here is
        # the level's NAME known, so the two are joined up now. A level that
        # completes after fewer controllers than it declares abilities for is
        # declaring a requirement it does not have.
        if SOLVED_MARK in chunk:
            forced = chunk.split(SOLVED_MARK, 1)[1].split("\n")[0].strip()
            needed.append((level_id, forced))

        # A LEVEL THAT CANNOT BE FORCED GETS SKIPPED, ONCE.
        #
        # solve: sets a controller's solved flag and dispatches the event.
        # That is enough for most levels and not enough for a PHASED one:
        # PawPrints registers five controllers, all five solve, all five
        # checks fire, and PawPrintsPhaseLevel still never raises
        # LevelComplete because its phase machine wants the real drag path,
        # which synthetic pointer input cannot produce (DragObject has no
        # OnDrag and nothing starts the settle tween). The mod is right to
        # bank no Beaten token; the harness cannot finish that puzzle.
        #
        # A Skip is the player's own answer to a puzzle they cannot do, and
        # it finishes the slot and counts toward the credits. Spending one
        # here keeps the run honest AND exercises the Skip item.
        #
        # Once per slot, and only when the level is EXHAUSTED - every
        # controller solved with no completion. A level with controllers
        # still unsolved is one the harness gave up on, and skipping it
        # would hide a real routing or gating bug behind a green run.
        exhausted = EXHAUSTED_MARK in chunk
        forced = current in skip_anyway and current not in skipped
        if (forced and not done) or (not done and exhausted and current not in skipped):
            # READ THE GATING BEFORE SPENDING, because spending destroys the
            # evidence: a Skip grants every location on the slot, so once it
            # lands there is no way to tell whether the level was unfinishable
            # or merely still waiting on an ability the mod had not granted.
            # Both arrive here as EXHAUSTED. Only one of them is acceptable.
            gated = False
            for line in chunk.splitlines():
                if LOCKED_MARK in line:
                    gated = line.split(LOCKED_MARK, 1)[1].strip() != "none"

            # A SKIP NOBODY EXPECTED IS REFUSED, HERE. A surprise Skip -
            # not bought by the stall path, on a level that is not
            # UNFORCEABLE and holds nothing only a Skip can release - is
            # refused where it happens, and recorded in `surprises` for the
            # verdict, rather than spent: spending it drains the supply the
            # legitimate slots need, and one defect then shows up as many
            # unrelated-looking failures. The run continues, because the
            # remaining checks still have something true to say.
            #
            # The refusal keys on `surprise`, NOT on `gated`. `gated` is
            # also true for a level that is only PARTLY gated - some
            # controllers locked, others solvable, the level unable to
            # complete either way - and refusing there would leave it
            # unfinishable for the rest of the run. A gated Skip is
            # deferred instead (below), and the verdict still fails on one
            # that is spent; the place to avoid it is choose_slot's
            # preference for slots with nothing gated.
            surprise = (not forced
                        and level_id not in UNFORCEABLE
                        and not only_a_skip_can_finish(
                            current, where, collected_locations(transcript)))
            # DEFER A GATED SKIP WHILE THE RUN IS STILL MOVING.
            #
            # A level that is unforceable AND still ability-gated does
            # not need its Skip yet. Spending now grants every gated
            # location on the card outright, which is the papering the
            # verdict below exists to catch; waiting costs nothing
            # while other slots are still yielding, and by the time the
            # run is stuck the ability has usually arrived and only the
            # genuinely unforceable part needs buying.
            #
            # THE ESCAPE MATTERS. Refusing a gated Skip outright can
            # deadlock the run: the ability can be stranded behind the
            # very level being refused. Gating on `idle >= STUCK_AFTER`
            # keeps that exit open - once
            # nothing else is making progress, the Skip is spent
            # regardless and the verdict reports it.
            defer = gated and not forced and idle < STUCK_AFTER
            if defer:
                say(6, f"slot {current} {level_id} is unfinishable but "
                       f"STILL ABILITY-GATED - holding the Skip while "
                       f"other slots are still moving "
                       f"(idle {idle}/{STUCK_AFTER})")

            refuse = surprise
            if refuse:
                if current not in surprised:
                    surprised.add(current)
                    surprises.append((level_id, gated))
                    why = ("the mod is STILL ABILITY-GATING it, and a Skip "
                           "here would paper over exactly the bug this run "
                           "exists to catch"
                           if gated else
                           "it is not a level only a Skip finishes, and spending "
                           "here starves the slots that legitimately need "
                           "one - which turned one defect into six "
                           "unrelated-looking failures")
                    say(6, f"REFUSING a Skip on slot {current} "
                           f"{level_id}: {why}.")

            # NOT `continue`. The end of this round resets `current`;
            # skipping that would choose the same slot round after round.
            if not refuse and not defer:
                # THE SKIP LANDS ON WHATEVER IS RUNNING, so look first. A
                # wrong level here is not something to work around: stop,
                # say what was expected and what was found, and fail.
                here = await_skip_target(log, index)
                transcript += here
                if not skip_target_ok(chunk + tail + here, index):
                    say(6, f"UNEXPECTED: a Skip bought for slot {current} "
                           f"{level_id} (index {index}) would land on "
                           f"{active_level(here) or 'no level at all'}. "
                           f"Stopping the run - unit test this, then fix it.")
                    transcript += "\n" + WRONG_SKIP_MARK + "\n"
                    break
                # The pause menu's own Skip button, as a player spends one
                # (it reaches the same MainMenu.SkipLevel DevTools skip calls).
                log.new()
                dev("pause", 2.0)
                pressed, more = press(log, "Skip Button", 1.5)
                if not pressed:
                    dev("pause", 2.0)
                    pressed, again = press(log, "Skip Button", 1.5)
                    more += again
                more += log.wait(list(SKIP_VERDICTS), 12, 6, "the skip")
                if skip_outcome(more) == "waiting":
                    # The game may still skip late; the mod charges when it
                    # does (Skips.cs).
                    more += log.wait(["skip: spent one"], 12, 6, "a late skip")
                transcript += more
                chunk += more
                tail += more
            else:
                more = ""
            outcome = skip_outcome(more)
            skip_spent = outcome == "spent"
            if outcome in ("not used", "waiting"):
                # The Skip did nothing: the game never skipped and the mod did
                # not release the slot. Every level should get one or the
                # other, so this is a bug - stop.
                say(6, f"UNEXPECTED: a Skip on slot {current} {level_id} did "
                       f"nothing ({outcome}). Stopping the run - unit test "
                       f"this, then fix it.")
                transcript += "\n" + NOT_USED_MARK + "\n"
                break
            if outcome == "spent":
                # LATCHED ONLY ON A SPEND. Skips are items, so early in a
                # run there may be none; a level that reaches the skip path
                # before one arrives must be offered another chance later.
                skipped.add(current)
                spent.append((level_id, gated,
                              "last-resort" if current in last_resort
                              else "unreachable-check" if forced
                              else "unforceable"))
                say(6, f"slot {current} {level_id} cannot be force-solved; "
                       f"spent a Skip"
                       + (" WHILE STILL ABILITY-GATED" if gated else ""))
            elif outcome == "refused":
                # THE SUPPLY IS OUT until an item says otherwise. Without
                # this the stall recovery keeps choosing a slot for a Skip
                # that cannot be bought, the slot is never marked skipped,
                # and the round repeats forever.
                skips_out = True
                say(6, f"slot {current} {level_id} cannot be force-solved "
                       f"and there is no Skip to spend yet")
            done = "beaten:" in more

        # A Skip arriving refills the supply the refusal above emptied.
        if "received item: Skip" in (chunk + tail):
            skips_out = False

        blocked = ""
        for line in (chunk + tail).splitlines():
            if "waiting on " in line:
                blocked = " - waiting on " + line.split("waiting on ", 1)[1].strip()

        # The mod's word is final. A level is beaten when the mod banks its
        # Beaten token, not when the harness runs out of controllers to solve.
        # A level already beaten in the arrow session files no new token, so a
        # slot the mod restored at connect counts too.
        if done and "beaten:" not in (chunk + tail) and current not in restored:
            done = False
            blocked = blocked or " - solved, but the mod banked no Beaten token"

        # Settle the completion screen before the next visit after any
        # finished level, not only one that banked a token: a Skip on an
        # already-beaten level completes it with no new token.
        last_done = done or skip_spent
        if done:
            beaten[current] = level_id
            idle = 0
            last_progress = time.time()
        else:
            idle += 1

        # RECONCILE AGAINST EVERY TOKEN SEEN SO FAR, not just this
        # round's slot. A Beaten token can land while a DIFFERENT slot
        # is current - a Skip payout, or a revisit that completes a
        # level the harness was not asking about - and recording only
        # `beaten[current]` loses it, and the harness's count then
        # disagrees with the mod's.
        for slot_index, token in beaten_slots(transcript, where).items():
            if slot_index not in beaten:
                beaten[slot_index] = slots[slot_index][1]
                say(6, f"slot {slot_index} {slots[slot_index][1]} banked "
                       f"its token ({token}) while another slot was open")

        if "credits: unlocked" in transcript:
            credits = True

        say(6, round_line(current, level_id,
                          'beaten' if done else 'not finishable yet' + blocked,
                          open_slots, len(slots)))

        if credits or (len(beaten) >= len(slots)
                       and revisited >= beaten.keys()):
            break
        if idle >= len(slots) * 2:
            say(6, f"nothing finished in {idle} attempts; stopping")
            break

        # The wall clock, as a backstop to the round counters. Rounds can be
        # slow for legitimate reasons, so this is generous - but a run that has
        # beaten nothing for seven minutes is not going to.
        stalled = time.time() - last_progress
        if stalled > STALL_SECONDS:
            say(6, f"STOPPING: nothing has been beaten for {int(stalled)}s. "
                   f"{len(beaten)}/{len(slots)} done, {open_slots} open.")
            break

        current = None

    if beaten:
        # PLAY THE CREDITS. The run is not over until the player watches the
        # ending: the mod reports the goal when the credits play, not when
        # the Credits item arrives, and there is deliberately no timeout on
        # that - so a harness that never opens the card never sees a goal.
        #
        # The card is the last thing on the track and IsRefused lets it
        # through once the beaten count is met, so this is the same click a
        # player makes.
        if credits:
            say(6, "playing the credits, which is what reports the goal")
            # AFTER THE LAST PUZZLE'S COMPLETION SCREEN, as to_title does. Its
            # Beaten token unlocks the credits seconds before that screen
            # arrives, and opening the track at once lets the mod's own
            # move-on from the screen land on top of the credits click.
            transcript += settle_post_level(log)
            # By the player's buttons onto the track, then a click on the
            # finale's card. RETRIED on the click's own refusal ("not up yet"):
            # a fixed settle is a guess about how long the level select takes
            # to build.
            finale = plan.get("credits") or "Credits"
            for attempt in range(3):
                _ok, out = to_track(log)
                transcript += out
                _live, items, out = track_items(log)
                transcript += out
                position = next((p for p, lid in items if lid == finale), None)
                log.new()
                if position is not None:
                    dev(f"clicktrack:{position}", 2.0)
                clicked = log.new()
                transcript += clicked
                if position is not None and "not up yet" not in clicked:
                    break
                say(6, f"the level select was not ready for the credits card; "
                       f"retrying ({attempt + 1}/3)")
                time.sleep(2.0 + 2.0 * attempt)

        say(6, "staying connected for the goal report")
        # The mod reports the goal as the credits start, so the click above
        # has usually read the line already, and the wait sees only new
        # lines, so it is checked first. The last few seconds are for the
        # server to log the goal before the game closes.
        transcript += log.new()
        if "goal: reported to the server" not in transcript:
            transcript += log.wait(["goal: reported to the server"], 60, 6,
                                   "the goal report")
        time.sleep(4)
        transcript += log.new()
        if "credits: unlocked" in transcript:
            credits = True

    close_game()
    if needed:
        say(6, "what each level actually needed to complete:")
        for level_id, forced in needed:
            say(6, f"  {level_id}: forced {forced}")

    return (list(beaten.values()), credits, transcript, open_slots, first,
            spent, surprises)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", default="release-test")
    parser.add_argument("--clean-only", action="store_true")
    parser.add_argument("--steady", action="store_true",
                        help="Turn cat traps off: the same gate without "
                             "trap resets, shorter and with nothing in the log "
                             "that is the cat's doing. Not needed to repeat a "
                             "run - traps sit at fixed locations, so a full run "
                             "on the fixed seed repeats too. NOT for a release: "
                             "cat traps are real and the gate must face them.")
    parser.add_argument("--only-arrow", action="store_true",
                        help="steps 1-5 only: install, pick the seed, run the "
                             "arrow session, report its two checks, stop.")
    parser.add_argument("--quick", action="store_true",
                        help="no arrow session, ability locks off, cat traps "
                             "off - for iterating. Still fifteen puzzles, "
                             "like the full run. The full run is the gate.")
    parser.add_argument("--dlc", action="store_true",
                        help="draw every puzzle from the two DLCs. Needs "
                             "both installed. Run this AS WELL AS the "
                             "ordinary gate, never instead of it - the "
                             "ordinary one is the regression run.")
    args = parser.parse_args()
    assets = os.path.join(REPO, args.assets)

    global QUICK, STEADY, DLC, ONLY_ARROW
    if args.only_arrow:
        if args.quick:
            print("--only-arrow needs the arrow session, which --quick skips",
                  flush=True)
            return 2
        ONLY_ARROW = True
        print("ONLY ARROW: steps 1-5, then the arrow session's two verdicts.",
              flush=True)
    if args.dlc:
        DLC = True
        print("DLC MODE: every puzzle drawn from Cupboards and Drawers "
              "or Seeing Stars. Both must be installed.", flush=True)
        # WHAT THIS RUN DOES NOT COVER, said out loud in the report: any
        # container location the yaml excludes (CONTAINER_EXCLUDES). The
        # drawer and cupboard controllers the harness cannot work are
        # notALocation, so the list is empty; the report stays for one that
        # comes back, because a green DLC gate otherwise reads as
        # "Cupboards and Drawers works".
        excluded = sorted(CONTAINER_EXCLUDES)
        if excluded:
            print(f"DLC MODE: {len(excluded)} container location(s) excluded "
                  f"from progression - the harness cannot pull a drawer open, "
                  f"so these are covered by droha's hand tests and NOT by this "
                  f"run. See docs/history/manual-container-test.md", flush=True)
        for name in excluded:
            print(f"    excluded: {name}", flush=True)
    if args.steady:
        STEADY = True
        print("STEADY MODE: cat traps off. The seed walk is deterministic "
              f"(from {GATE_SEED}), with or without traps, so two runs can be "
              "compared; this one just has no trap resets in it. Run WITHOUT "
              "it before a release, because cat traps are real.", flush=True)
    if args.quick:
        QUICK = True
        print("QUICK MODE: no arrow session, ability locks off, no cat traps. "
              "Run without --quick before a release.", flush=True)

    if port_open():
        print(f"port {PORT} is already in use. A leftover MultiServer there "
              "would be silently tested against instead of this run's - stop "
              "it first.", flush=True)
        return 1

    campaign_before = campaign_progress(CAMPAIGN)
    dailies_before = daily_completions(CAMPAIGN)
    dlc_before = dlc_completions(CAMPAIGN)

    say(1, "cleaning the install back to vanilla")
    for item in clean():
        print(f"      removed {item}", flush=True)
    if args.clean_only:
        print("Done: install is vanilla (DevTools left in place)", flush=True)
        return 0

    # THE ASSETS ARE CHECKED BEFORE THEY ARE INSTALLED. The default
    # release-test/ holds the PREVIOUS release between releases, and
    # install_mod takes one stale zip without a word. Checked against this
    # checkout's version, so "they agree with each other" is not enough -
    # last release's files agree with each other perfectly.
    say(2, "checking the assets before installing them")
    expected = subprocess.run(
        [sys.executable, os.path.join(REPO, "tools", "check-version.py")],
        capture_output=True, text=True)
    version = ""
    m = re.search(r"version (\d+\.\d+\.\d+)", expected.stdout)
    if m:
        version = m.group(1)
    argv = [sys.executable,
            os.path.join(REPO, "tools", "check-release-assets.py"), assets]
    if version:
        argv += ["--expect", version]
    # --fresh: also refuse a zip older than the source it was built from.
    # --expect compares VERSIONS, which do not change between builds of
    # the same release, so a stale zip of the current version passes it.
    argv += ["--fresh"]
    if subprocess.run(argv).returncode != 0:
        sys.exit("REFUSING TO RUN: the assets in "
                 f"{os.path.relpath(assets, REPO)} did not check out. Build "
                 f"them with tools/package-release.py, or pass --assets dist.")

    say(2, "installing the mod from its zip")
    zip_name, dlls = install_mod(assets)
    print(f"      {zip_name} -> {len(dlls)} dll(s) in BepInEx/plugins", flush=True)
    write_config()
    write_devtools_config()

    say(3, "installing the world from its .apworld")
    digest = install_apworld(assets)
    print(f"      alttl.apworld sha256 {digest}, no loose copy", flush=True)

    say(4, f"generating {PUZZLES} puzzles in packs of {PACK_SIZE} "
           f"(the cap decides how many)")
    # PLAY IT ON PAPER FIRST, and only a seed that clears. generate() runs
    # the harness's own scheduler over each seed's spoiler and walks on from
    # a seed it cannot clear, saying why - in seconds, not mid-run.
    out_dir, seed_zip, plan = generate()
    say(4, "planned order: " + " -> ".join(plan["order"]))
    say(4, "planned visits: " + " -> ".join(
        v["level"] + (" (Skip)" if v["skip"] else "")
        + (" (cat trap resets it)" if v["reset"] else "")
        for v in plan["visits"]))
    need, have = preflight_skips(out_dir, seed_zip, plan)
    say(4, f"skips: {need} level(s) only a Skip can finish, {have} in the seed")
    print(f"      {seed_zip}, boundaries {plan['boundaries']}", flush=True)

    results = []
    log = Log()

    with Server(out_dir, seed_zip) as server:
        # check_arrow and play() each launch their own session (no separate
        # connection check here). The connection assertions read the session
        # play() opens.
        if QUICK:
            # Skipped, and the assertions that depend on it are skipped with
            # it rather than silently passing on an empty transcript - a check
            # that cannot fail is worse than one that is absent.
            say(5, "quick mode: skipping the arrow session")
            got, expected, arrow_text = None, None, ""
        else:
            say(5, "checking the next-level arrow in a session of its own")
            got, expected, arrow_text = check_arrow(log, plan)
            if ONLY_ARROW:
                arrow_results = [
                    ("the pause menu Exit leaves the level",
                     "harness: exit check redirect=True closed=True" in arrow_text),
                    ("the next-level arrow opens the run's next puzzle",
                     got is not None and got == expected)]
                print(flush=True)
                for line in check_lines(arrow_results):
                    print(line, flush=True)
                report_pauses(arrow_text)
                return 0 if all(ok for _, ok in arrow_results) else 1
            # play() deletes the log when it launches, so keep this one now.
            keep_log("arrow")

        say(5, "launching a clean game and playing the run")
        (beaten, credits, transcript, open_slots, text, spent,
         surprises) = play(log, plan, arrow_text)
        whole = arrow_text + transcript

        connected = line_with(text, "connected. ")
        print(f"      {connected or 'NEVER CONNECTED'}", flush=True)
        results.append(("connected to the server", bool(connected)))
        if not connected:
            close_game()
            for n, ok in results:
                print(f"  {'PASS' if ok else 'FAIL'}  {n}", flush=True)
            return 1

        results.append((f"the run is {PUZZLES} puzzles",
                        f"{PUZZLES} puzzles" in connected))
        # Against the boundaries the GENERATOR chose, not a number written
        # here. The two are allowed to differ - the pack cap widens packs
        # to fit - and when they do it is the generator that is right.
        # What must never differ is the generator's plan and the mod's
        # reading of it, which is the thing worth asserting.
        want_packs = max(0, len(plan["boundaries"]) - 1)
        results.append((f"the mod sees the generator's {want_packs} pack(s)",
                        f"{want_packs} packs of" in connected))
        results.append(("the run is more than its free opening",
                        want_packs >= 1))
        track = line_with(text, "track: ")
        print(f"      {track}", flush=True)
        # ASKED OF THE SEED, NOT HARD-CODED. The opening is the first pack
        # boundary, and that moves when level selection changes.
        opening = plan["boundaries"][0] if plan["boundaries"] else 0
        results.append((f"the track opens with {opening} puzzles, not all "
                        f"{PUZZLES}",
                        f"{opening} open" in track and opening < PUZZLES))

        # One launch for the whole run, and asserted: a relaunch per puzzle
        # is easy to reintroduce by accident, and should fail the test rather
        # than quietly make it many times slower.
        launches = whole.count("A Little To The Left Archipelago loaded")
        arrows = whole.count("navigation: replay Next") +                  whole.count("navigation: post-level Continue")
        # THE WHOLE RUN, revisit pass included: not looking at a phase is
        # indistinguishable from hiding a real error in it. (A solved event
        # on a level the game already finished is reported by DevTools at
        # info level, not as an error.)
        threw = whole.count("solve failed")
        errors = explain_from_player_log(error_census(whole), player_logs_text())
        print(f"      launches: {launches}; arrow presses: {arrows}; "
              f"solve exceptions: {threw}", flush=True)
        # Two: one throwaway for the arrow, one for the run. See check_arrow.
        # Quick mode runs only one session, so the expected count changes with
        # it rather than the check being dropped.
        results.append(("two game launches, no more" if not QUICK
                        else "one game launch, no more",
                        launches == (1 if QUICK else 2)))
        # The arrow is the route a player uses after a puzzle, so it is
        # asserted: the arrow opened another puzzle of this run. Pressed once,
        # in its own session (check_arrow says why).
        # Both live in the arrow session. In quick mode they are OMITTED, not
        # passed - a skipped check must not look like a green one.
        if not QUICK:
            results.append(("the pause menu Exit leaves the level",
                            "harness: exit check redirect=True closed=True" in whole))
            results.append(("the next-level arrow opens the run's next puzzle",
                            got is not None and got == expected))

        results.append(("no solve threw inside the game", threw == 0))

        # HOW OFTEN THE RUN ACTUALLY MET A LOCKED PUZZLE. Reported rather than
        # asserted, because a run can legitimately never meet one - it depends
        # what the draw put in the opening. Printed so a mod that stopped
        # locking anything at all does not read the same as one that locks
        # correctly.
        refusals = whole.count(GATED_MARK)
        say(6, f"ability gates met and refused: {refusals}"
               + ("" if refusals else
                  " (this run never opened a puzzle it could not play)"))

        # EVERY error, not just "solve failed": a harness that greps for one
        # string is not measuring the game's health, it is measuring its own
        # vocabulary.
        new_errors = unexplained(errors)
        if errors:
            print("      errors logged during the run:", flush=True)
            for signature, n, before in errors:
                tag = "" if (signature, n, before) in new_errors else "  [known]"
                print(f"         {n:4d}  {signature}{tag}", flush=True)
                if (signature, n, before) in new_errors:
                    for prior in before:
                        print(f"               after: {prior[:120]}", flush=True)
        results.append(("the game logged no unexplained errors", not new_errors))

        # A run never goes to the Daily Tidy page: a player cannot open it in
        # a run, and the daily guard's rescue out of it is a backstop, not a
        # route.
        states, rescues = daily_page_visits(whole)
        if states or rescues:
            print(f"      the game went to the Daily Tidy page {states} time(s), "
                  f"the daily guard rescued {rescues}", flush=True)
        results.append(("the run never went to the Daily Tidy page", not states and not rescues))

        # No puzzle opens under the post-level panel - asserted, because the
        # harness recovers from one and the run would otherwise pass.
        under = opened_under_the_panel(whole)
        if under:
            print(f"      opened under the post-level panel: {', '.join(under)}", flush=True)
        results.append(("no puzzle opened under the post-level panel", not under))

        # The location table against the running game, asserted rather than
        # logged. See table_audit.
        gaps = table_audit(whole)
        if gaps:
            print("      the shipped table disagrees with the running game:",
                  flush=True)
            for line in gaps[:10]:
                print(f"         {line[:160]}", flush=True)
        results.append(("the controller table matches every level played",
                        not gaps))

        results.append((f"all {PUZZLES} puzzles beaten", len(beaten) >= PUZZLES))

        # WHAT THE SKIPS COVERED FOR, made visible and then asserted.
        #
        # A Skip finishes a slot and banks its Beaten token, so a skipped
        # level is indistinguishable from a solved one in every count above.
        # These checks make the gate say so rather than leave it to a line in
        # the middle of the transcript.
        if spent:
            print(f"      {len(spent)} of {len(beaten)} beaten by spending a "
                  f"Skip, never solved:", flush=True)
            for level_id, gated, reason in spent:
                note = " STILL ABILITY-GATED" if gated else ""
                if reason == "unreachable-check":
                    # Not a surprise and not allowlisted: the level was beaten
                    # and an item sat on a location the harness cannot work.
                    why = " (beaten; an item was on a check out of reach)"
                else:
                    why = "" if level_id in UNFORCEABLE else " UNEXPECTED"
                print(f"         {level_id}{why}{note}", flush=True)

        # 1. Only levels already known to need one. A NEW name here is the
        #    signal worth having: the harness could force that level before
        #    and cannot now, which points at solve routing or at the
        #    controller table, not at the level.
        #    play() refuses a surprise Skip and records it in `surprises`;
        #    a Skip actually spent outside the allowlist would still show up
        #    in `spent`, so both are checked and neither can hide the other.
        bought = [l for l, _, reason in spent
                  if reason == "unforceable" and l not in UNFORCEABLE]
        for level_id, was_gated in surprises:
            say(2, f"  SURPRISE Skip refused: {level_id}"
                   + (" - STILL ABILITY-GATED" if was_gated else ""))
        results.append(("a Skip was spent only where one is known to be "
                        "needed", not surprises and not bought))
        results.append(("every Skip landed on the level it was bought for",
                        WRONG_SKIP_MARK not in transcript))
        results.append(("every Skip did something (the game skipped or the "
                        "mod released the slot)",
                        NOT_USED_MARK not in transcript))
        results.append(("the run followed its paper plan",
                        OFF_PLAN_MARK not in transcript))

        # 2. And none of them was still waiting on an ability. This is the
        #    check with teeth. An ability-gated level reaches the skip path
        #    looking exactly like an unfinishable one - every controller the
        #    player can reach is solved - so without this, a mod that wrongly
        #    withheld an ability would be PAPERED OVER by the Skip and the run
        #    would pass. The harness must never buy its way past a gating bug.
        #    REFUSED AND SPENT, both: a gated level refused as a surprise
        #    never reaches `spent`. A level that reached the skip path while
        #    gated is a defect either way: solve_level should have returned
        #    GATED_MARK and never offered it.
        #    Only a gated Skip the harness could have AVOIDED fails. One it
        #    could NOT - nothing playable anywhere and every candidate
        #    gated (LAST_RESORT) - is reported rather than failed, because
        #    the only alternative there is to deadlock.
        papered = [l for l, gated, reason in spent
                   if gated and reason != "last-resort"]
        for level_id, gated, reason in spent:
            if gated and reason == "last-resort":
                say(2, f"  a Skip went to {level_id} while it was still "
                       f"gated because NOTHING was playable and every "
                       f"candidate was gated - the only alternative was "
                       f"to deadlock")
        refused_gated = [l for l, gated in surprises if gated]
        for level_id in refused_gated:
            say(2, f"  a Skip was REFUSED on {level_id} because the mod "
                   f"was still gating it - solve_level should have "
                   f"recognised that and never offered the level")
        results.append(("no Skip covered for a level the mod was still "
                        "gating", not papered and not refused_gated))

        # The mod's tally, beside the harness's. These measure the same thing
        # from opposite sides, and when they disagree the harness is wrong -
        # it counts what it did, the mod counts what was banked.
        banked = len(set(l.split("beaten: ")[1].strip()
                         for l in whole.splitlines() if "beaten: " in l))
        print(f"      the mod banked {banked} Beaten token(s) this session",
              flush=True)
        # Restored is read from the transcript here rather than passed out of
        # play(): the mod states it at connect, and main() has the whole log.
        carried = 0
        for line in whole.splitlines():
            if "run state:" in line and "puzzle(s) beaten" in line:
                try:
                    carried = max(carried, int(
                        line.split("hint page(s) opened, ")[1].split(" puzzle")[0]))
                except (IndexError, ValueError):
                    pass
        print(f"      the mod carried {carried} in and banked {banked} here",
              flush=True)
        results.append(("the mod agrees every puzzle was beaten",
                        banked + carried >= PUZZLES))
        results.append((f"packs opened all {PUZZLES} slots, not just the "
                        f"first {opening}", open_slots >= PUZZLES))
        results.append(("checks reached the server", "checks: sent " in whole))
        results.append(("the credits unlocked", credits))
        results.append(("the mod reported the goal",
                        "goal: reported to the server" in whole))

        # And the SERVER agrees. Read while it is still up, before __exit__.
        server_says = ""
        try:
            with open(server.outpath, encoding="utf-8", errors="replace") as f:
                server_says = f.read()
        except OSError:
            pass
        finished = ("has completed their goal" in server_says
                    or "completed their goal" in server_says
                    or "has completed all of their games" in server_says)
        for line in server_says.splitlines():
            if "goal" in line.lower() or "completed" in line.lower():
                print(f"      server: {line.strip()}", flush=True)
        results.append(("the server agrees the goal is met", finished))

        say(7, "checking the campaign save was never written")
        close_game()
        time.sleep(2)

    campaign_after = campaign_progress(CAMPAIGN)
    if campaign_after != campaign_before:
        print(f"      campaign fields that moved: "
              f"{campaign_diff(campaign_before, campaign_after)}", flush=True)
    results.append(("the campaign progress is untouched",
                    campaign_after == campaign_before))
    results.append(("the run credited no real daily",
                    daily_completions(CAMPAIGN) == dailies_before))
    results.append(("no DLC puzzle was written to the campaign save",
                    dlc_completions(CAMPAIGN) == dlc_before))
    problem = patch_problem(whole_log())
    if problem:
        print(f"      patching: {problem}", flush=True)
    results.append(("every feature the mod ships was actually patched in",
                    problem is None))
    results.append(("the run wrote its own save instead",
                    any(os.path.basename(p).startswith("save_ap_")
                        for p in mod_files())))

    passed = sum(1 for _, ok in results if ok)
    print(flush=True)
    for line in check_lines(results):
        print(line, flush=True)
    pauses = report_pauses(whole)
    print(f"Done: {passed}/{len(results)} checks passed, "
          f"{len(beaten)} puzzle(s) beaten"
          + (f", {pauses} pause warning(s)" if pauses else ""), flush=True)
    return 0 if passed == len(results) else 1


SAMPLE_LISTING = """[Info   :ALTTL Dev Tools] controllers: 11 registered on NeatStreak_Paper Plane Supplies levelInstance=-27438 solvedNow=1
[Info   :ALTTL Dev Tools]   [0] Draggables type=Draggables solved=False
[Info   :ALTTL Dev Tools]   [1] Containables type=Containables solved=False
[Info   :ALTTL Dev Tools]   [2] Drawer Controller type=DrawerController solved=True
[Info   :ALTTL Dev Tools]   [10] Chalk DraggablesOrdered type=DraggablesOrdered solved=False
"""


def self_test():
    """Check the log parsers and the harness's own wiring before launching.

    Verbatim lines from a real run: a parsing slip here costs milliseconds,
    not a gate run.
    """
    got = unsolved_controllers(SAMPLE_LISTING)
    if got != [0, 1, 10]:
        sys.exit(f"self-test: unsolved_controllers gave {got}, expected [0, 1, 10]")
    if unsolved_controllers("") != []:
        sys.exit("self-test: an empty listing should give no work")

    # THE EXHAUSTION MARKER MUST BE PRODUCED AND CONSUMED. Both sides go
    # through EXHAUSTED_MARK, so this only has to prove the constant is
    # reached from both - a literal reintroduced on either side would drop
    # the count.
    src = open(__file__, encoding="utf-8").read()
    if src.count("EXHAUSTED_MARK") < 3:
        sys.exit("self-test: EXHAUSTED_MARK is no longer used on both sides")

    # THE SKIP LEDGER'S TWO VERDICTS, because they are pure list work and
    # getting them backwards would turn both checks into decoration that
    # passes on every run. The gating one matters most: a Skip spent on a
    # level the mod was still gating must FAIL even though the level is on
    # the known list, or a gating bug buys its way to a green run.
    sample = [("TupperwareTower", False), ("Desktop Computer", False)]
    if [l for l, _ in sample if l not in UNFORCEABLE]:
        sys.exit("self-test: the known-unforceable levels are not allowlisted")
    if [l for l, gated in sample if gated]:
        sys.exit("self-test: an ungated skip was read as gated")
    bad = [("TupperwareTower", True), ("Pasta", False)]
    if not [l for l, _ in bad if l not in UNFORCEABLE]:
        sys.exit("self-test: an unexpected skipped level was not caught")
    if not [l for l, gated in bad if gated]:
        sys.exit("self-test: a skip over an ability-gated level was not caught")

    # THE HARNESS MUST NOT WRITE THE PLAYER'S DISPLAY SETTINGS (see
    # display_setting). Any reintroduction fails here.
    src_text = open(__file__, encoding="utf-8").read()
    # Split so the needle does not appear verbatim in the needle's own line,
    # which would match itself.
    if ("winreg.SetValue" + "Ex") in src_text:
        sys.exit("self-test: this harness writes the registry again - the "
                 "display belongs to the player, read it and report it")

    # campaign_diff names the fields that moved.
    before = json.dumps({"levelCompletionData": [1], "playerPrefs": {"a": 1}},
                        sort_keys=True)
    after = json.dumps({"levelCompletionData": [1], "playerPrefs": {"a": 2}},
                       sort_keys=True)
    if campaign_diff(before, after) != "playerPrefs":
        sys.exit(f"self-test: campaign_diff named "
                 f"{campaign_diff(before, after)!r}, expected 'playerPrefs'")
    if campaign_diff(before, before) != "nothing":
        sys.exit("self-test: campaign_diff should say nothing moved")
    if "could not be read" not in campaign_diff(None, after):
        sys.exit("self-test: campaign_diff should cope with an unreadable save")

    # Every helper play() reaches for must exist. A name lookup costs nothing
    # and fails before the game is ever launched, rather than as a NameError
    # minutes into a run with stderr redirected away.
    for name in ("launch_and_connect", "open_count", "loaded_level", "to_title",
                 "check_pause_exit", "error_census", "unexplained", "table_audit",
                 "describe_display",
                 "game_is_running",
                 "boot_level", "solve_level", "play", "read_plan", "clean",
                 "install_mod", "install_apworld", "write_config", "generate"):
        if name not in globals():
            sys.exit(f"self-test: {name}() is missing - a splice removed it")

    # Names that no longer exist. The helper check above catches a missing
    # FUNCTION, not a stale local left behind by an edit. pyflakes is not
    # available here, so this walks the AST for names that are neither
    # builtins, globals, nor bound locally.
    try:
        import ast, builtins
        tree = ast.parse(open(__file__, encoding="utf-8").read())
        known = set(dir(builtins)) | set(globals())
        for fn in [n for n in ast.walk(tree)
                   if isinstance(n, ast.FunctionDef)]:
            bound = {a.arg for a in fn.args.args}
            for node in ast.walk(fn):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    bound.add(node.id)
                elif isinstance(node, (ast.For, ast.comprehension)):
                    tgt = getattr(node, "target", None)
                    if isinstance(tgt, ast.Name):
                        bound.add(tgt.id)
                elif isinstance(node, ast.ExceptHandler) and node.name:
                    bound.add(node.name)
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    for a in node.names:
                        bound.add((a.asname or a.name).split(".")[0])
                elif isinstance(node, ast.withitem):
                    v = node.optional_vars
                    if isinstance(v, ast.Name):
                        bound.add(v.id)
                elif isinstance(node, ast.Lambda):
                    # Lambda parameters are bindings too; missing them would
                    # report a sort key as undefined and block the harness.
                    for a_ in node.args.args:
                        bound.add(a_.arg)
                    for a_ in node.args.posonlyargs + node.args.kwonlyargs:
                        bound.add(a_.arg)
            for node in ast.walk(fn):
                if (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                        and node.id not in bound and node.id not in known):
                    sys.exit(f"self-test: {fn.name}() uses '{node.id}', which is "
                             f"not defined anywhere - a leftover from an edit")
    except SystemExit:
        raise
    except Exception:
        pass          # the check is a convenience, never a reason to not run

    pannable = ("[Info   :ALTTL Dev Tools]   [1] Pannables "
                "type=Pannables solved=False")
    draggable = ("[Info   :ALTTL Dev Tools]   [2] Computer Desktop "
                 "type=Draggables solved=False")
    if unsolved_controllers(pannable) != []:
        sys.exit("self-test: a Pannables controller must not be solved")
    if unsolved_controllers(draggable) != [2]:
        sys.exit("self-test: an ordinary unsolved controller must be solved")
    if unsolved_controllers(pannable + "\n" + draggable) != [2]:
        sys.exit("self-test: scenery must be skipped and the rest kept")

    if open_count("track: 8 puzzles, 4 open, 2 packs", 0) != 4:
        sys.exit("self-test: open_count misread the opening track line")
    if open_count("track: 1/2 packs, 6 puzzles open (+2)", 4) != 6:
        sys.exit("self-test: open_count misread the pack line")


def keep_log(tag=None):
    """Copy the game log to KEPT_LOGS as e2e-<stamp>[-<tag>].log.

    Returns the copy's path, or None when there was nothing to copy. Never
    raises: it runs in a finally and between sessions.
    """
    name = time.strftime("e2e-%Y%m%d-%H%M%S") + (f"-{tag}" if tag else "")
    try:
        os.makedirs(KEPT_LOGS, exist_ok=True)
        kept = os.path.join(KEPT_LOGS, name + ".log")
        shutil.copyfile(LOG, kept)
        print(f"game log kept at {os.path.relpath(kept, REPO)}", flush=True)
    except Exception as e:
        print(f"could not keep the game log: {e}", flush=True)
        return None
    return kept


def main_restoring():
    """Run the gate, and put the player's environment back afterwards.

    Step 1 deletes the mod's config and the run saves outright, then writes
    a config pointing at localhost, so the player's environment is
    snapshotted first and restored on every exit (harness_env; see
    docs/dev/testing.md, "Put the player's environment back when the harness
    exits").

    A snapshot, not a `with` block, because the body calls sys.exit on a
    failed check and a context manager would still have to survive that - this
    way the restore is in a finally and every exit path goes through it.
    """
    snap = take_snapshot("release-e2e")
    try:
        return main()
    finally:
        # KEEP THE GAME LOG, whatever happened: the next launch overwrites
        # it, and it is the only way to compare a failure with a success.
        # Named by the clock and kept next to the server logs.
        keep_log()

        # Quiet on the way out: the gate's own verdict is what matters, and a
        # restore that announces itself between the checks and the summary
        # reads like part of the result.
        restore_snapshot(snap, quiet=True)
        print(f"environment restored from {os.path.basename(snap)}", flush=True)


if __name__ == "__main__":
    sys.stdout = Tee(sys.stdout, PROGRESS)
    print(f"progress is being written to "
          f"{os.path.relpath(PROGRESS, REPO)}", flush=True)
    self_test()
    raise SystemExit(main_restoring())
