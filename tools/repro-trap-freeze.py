"""Finish puzzles with a cat trap arriving mid-navigation and report whether
the game freezes or ends up with two levels loaded.

    py -3.13 tools/repro-trap-freeze.py [--attempts N] [seed.zip]

Serves the seed (newest zip in Archipelago/output by default) on port 38281,
launches the game, sends a Background Change Trap, then for each attempt
solves every controller group but the last with `solve:` (a forced
controller solve the game's own win check turns into a real LevelComplete;
DevTools `complete` does not leave the post-level state a real solve does, see
docs/dev/release-testing.md, "A short reproducer must do REAL solves"),
solves the last, sends a Cat Trap the moment the level reports beaten,
settles pieces with `jiggle` and clicks across the window. `--no-trap` runs
the same steps with no cat trap, as a control for what the harness breaks on
its own.

The trap is sent after the completion, not before: an item already owed when
the puzzle finishes resolves before the navigation starts, so it never lands
in the window.

A freeze is detected by DevTools not consuming its command file (it does so
inside Update), not by the log going quiet. Two levels alive at once
(`livelevels`) is counted with a puzzle up, where exactly one is correct.

Writes docs/reference/trap-freeze-repro.md and prints a `Done:` line. Run it
against a build with the guard and one without; the verdicts should differ.
Parks the seed's .apsave and restores it, and closes the game either way,
killing it if hung.
"""
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness_env import (EXE, Environment, GAME, close_game,
                         ensure_no_steam_relaunch)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(GAME, "BepInEx", "LogOutput.log")
CMD = os.path.join(GAME, "BepInEx", "alttl-devtools-commands.txt")
OUT = os.path.join(ROOT, "docs", "reference", "trap-freeze-repro.md")

SLOT = "droha"
PORT = 38281
TRAP = "Cat Trap"
BACKGROUND = "Background Change Trap"

#: How many times to re-settle the pieces around the trap's arrival. Each
#: `jiggle` starts a fresh set of tweens; the trap springs on the mod's own
#: timer, so the dangerous window is held open rather than aimed at.
JIGGLES = 6

#: Where to click after the reset, in screen pixels on a 1920x1080 window.
#: Spread out because the freeze follows a click anywhere - the middle of the
#: puzzle, a corner of it, and two points well off it.
CLICK_POINTS = [(960, 540), (700, 400), (1300, 700), (200, 900)]

#: Send no traps at all, to find out what the HARNESS breaks on its own.
#: Leaving a half-solved level through menu:title and play is something no
#: player does and this script does constantly; with no trap sent, any
#: doubling that remains is the harness's.
NO_TRAP = "--no-trap" in sys.argv


def say(what):
    print(f"-- {what}", flush=True)


class Log:
    def __init__(self):
        self.pos = os.path.getsize(LOG) if os.path.exists(LOG) else 0

    def new(self):
        try:
            size = os.path.getsize(LOG)
        except OSError:
            return ""
        if size < self.pos:
            self.pos = 0
        if size == self.pos:
            return ""
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            f.seek(self.pos)
            text = f.read()
        self.pos = os.path.getsize(LOG)
        return text

    def wait(self, needles, seconds, what=""):
        end = time.time() + seconds
        text = ""
        while time.time() < end:
            text += self.new()
            if any(n in text for n in needles):
                return text
            time.sleep(0.3)
        return text


def send(cmd):
    """Drop a command in the file without waiting for it to be taken."""
    with open(CMD, "w", encoding="utf-8") as f:
        f.write(cmd)


def taken(seconds):
    """True if DevTools consumed the command file - ie Update is alive."""
    end = time.time() + seconds
    while time.time() < end:
        try:
            if os.path.getsize(CMD) == 0:
                return True
        except OSError:
            pass
        time.sleep(0.25)
    return False


def dev(cmd, settle=0.0, seconds=60.0):
    send(cmd)
    alive = taken(seconds)
    if settle and alive:
        time.sleep(settle)
    return alive


def alive(seconds=20.0):
    """Is the game's Update loop still running?"""
    return dev("state", 0.0, seconds)


def newest_zip():
    out = os.path.join(ROOT, "Archipelago", "output")
    zips = [os.path.join(out, f) for f in os.listdir(out) if f.endswith(".zip")]
    if not zips:
        raise SystemExit(f"no seed zip in {out}")
    return max(zips, key=os.path.getmtime)


def in_a_puzzle(log, seconds=60):
    """Block until a playable level is up; returns (name, group count)."""
    end = time.time() + seconds
    while time.time() < end:
        log.new()
        if not dev("controllers", 1.0):
            return None, 0
        text = log.wait(["controllers: "], 10)
        for line in text.splitlines():
            if "registered on " in line:
                name = line.split("registered on ", 1)[1].split(" levelInstance")[0]
                try:
                    count = int(line.split("controllers: ")[1].split(" ")[0])
                except (IndexError, ValueError):
                    count = 1
                return name, max(count, 1)
        time.sleep(1.0)
    return None, 0


def trap_note(lines):
    return "; ".join(lines) if lines else "no trap line logged"


def count_levels(log):
    """How many levels are loaded right now. Exactly one is correct.

    The freeze itself is a race that needs a click; two levels alive at once
    is the state that leads to it (a reset landing inside a navigation), and
    it can be counted on every attempt and compared between builds.

    Returns -1 rather than raising, so a caller on an error path can still
    report a number.
    """
    log.new()
    if not dev("livelevels", 1.0, 25.0):
        return -1
    counted = log.wait(["livelevels: "], 15)
    for line in counted.splitlines():
        if "livelevels: " in line:
            try:
                return int(line.split("livelevels: ")[1].split(" ")[0])
            except (IndexError, ValueError):
                pass
    return -1


def attempt(log, server, n):
    """One go: finish a puzzle with a trap in flight. Returns a verdict line."""
    name, groups = in_a_puzzle(log)
    if name is None:
        return f"attempt {n}: no playable level, skipped"

    # Counted here, with a puzzle actually up, because this is the only moment
    # where exactly one loaded level is unambiguously correct (between levels
    # the count is 0). Anything but 1 is the stacked-levels state.
    standing = count_levels(log)
    say(f"attempt {n}: {name}, {groups} group(s), {standing} level(s) loaded")
    if standing != 1:
        return f"attempt {n}: {name} - opened with {standing} LEVELS ALIVE"

    # Everything but the last group, so the completion is one command away.
    for i in range(groups - 1):
        if not dev(f"solve:{i}", 0.4):
            return f"attempt {n}: {name} - HUNG while solving group {i}"
        if "LevelComplete " in log.new():
            say(f"attempt {n}: finished early at group {i}, no window to aim at")
            return f"attempt {n}: {name} - completed early, no trap window"

    # The trap is sent AFTER the completion, as the completion's own reward
    # would arrive ("beaten:", "checks: sent 1", "received item: Cat Trap",
    # then the navigation). The window is the one between the completion
    # landing and the next level finishing its load, and an item only enters
    # it by being delivered into it.
    log.new()
    send(f"solve:{groups - 1}")
    if not taken(60.0):
        return f"attempt {n}: {name} - HUNG on the final solve"

    # The instant the game says the level is beaten, put the trap in flight.
    beaten = log.wait(["beaten:", "LevelComplete "], 20)
    if "beaten:" not in beaten and "LevelComplete " not in beaten:
        # Count anyway. A puzzle that will not report its own completion is
        # exactly the shape of two levels stacked on one another.
        stuck = count_levels(log)
        if stuck != 1:
            return f"attempt {n}: {name} - no completion AND {stuck} LEVELS ALIVE"
        return f"attempt {n}: {name} - no completion, but only 1 level"
    if not NO_TRAP:
        server.stdin.write(f"/send {SLOT} {TRAP}\n")
        server.stdin.flush()

    # Live settle tweens. Dropping a piece starts a LeanTween settle whose
    # callback closes over the piece, and a closure over a DESTROYED piece is
    # the cat-trap failure mode. `solve:` starts no such tween, so without
    # this a reset lands on a puzzle with nothing dangerous in flight.
    #
    # `jiggle` calls DragObject.Snap() by reflection, which IS the settle. A
    # synthetic pointer drag starts no tween, because DragObject has no OnDrag
    # handler.
    #
    # Repeated, because the trap springs on the mod's own timer: the window has
    # to be held open rather than hit on the first try.
    for _ in range(JIGGLES):
        if not dev("jiggle", 0.0, 20.0):
            return f"attempt {n}: {name} - FROZE while the pieces were settling"
    say(f"attempt {n}: completion seen, trap sent, pieces settling")

    if not alive(25.0):
        return f"attempt {n}: {name} - FROZE after the completion"

    time.sleep(4.0)
    tail = log.new()
    trap_lines = [l.split("] ", 1)[-1] for l in tail.splitlines() if "trap:" in l]
    if not alive(25.0):
        return f"attempt {n}: {name} - FROZE shortly after the completion"

    # Then click: the freeze follows a click after the reset. By now the trap
    # has reset a level inside a navigation and the scene can be holding TWO
    # live levels, and the levels that should have been torn down still have
    # their listeners on the global event bus.
    #
    # Several clicks across the window rather than one in the middle, because
    # the freeze is on a click anywhere and one point can easily find nothing.
    for x, y in CLICK_POINTS:
        if not dev(f"clickat:{x},{y}", 0.3, 25.0):
            return (f"attempt {n}: {name} - FROZE on a click at ({x},{y}) "
                    f"after the reset")
    if not alive(25.0):
        return f"attempt {n}: {name} - FROZE shortly after the clicks"

    what = trap_note(trap_lines)
    return f"attempt {n}: {name} - survived ({what})"


def main():
    args = [a for a in sys.argv[1:]]
    attempts = 4
    if "--no-trap" in args:
        args.remove("--no-trap")
    if "--attempts" in args:
        i = args.index("--attempts")
        attempts = int(args[i + 1])
        del args[i:i + 2]
    zip_path = args[0] if args else newest_zip()

    save = zip_path[:-4] + ".apsave"
    parked = save + ".parked"
    os.makedirs(os.path.dirname(OUT), exist_ok=True)

    close_game()
    if os.path.exists(save):
        shutil.move(save, parked)

    server = subprocess.Popen(
        [sys.executable, "-u", "MultiServer.py", "--port", str(PORT), zip_path],
        cwd=os.path.join(ROOT, "Archipelago"),
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, text=True,
    )

    verdicts = []
    try:
        with Environment("repro-trap-freeze") as env:
            env.configure(Host="localhost", Port=str(PORT),
                          SlotName=SLOT, AutoConnect="true")
            env.configure_devtools(MuteAudio="true")
            say(f"server on {PORT}, launching")
            ensure_no_steam_relaunch()
            log = Log()
            subprocess.Popen([EXE], cwd=GAME)
            log.wait(["connected. ", "Archipelago refused"], 180)
            time.sleep(6.0)
            say("connected")

            # A background trap up front: it recolours the very transition
            # the cat trap lands in.
            server.stdin.write(f"/send {SLOT} {BACKGROUND}\n")
            server.stdin.flush()
            log.wait([f"received item: {BACKGROUND}"], 30)

            dev("menu:title", 3.0)
            dev("play", 9.0)

            for n in range(1, attempts + 1):
                verdict = attempt(log, server, n)
                say(verdict)
                verdicts.append(verdict)
                if "FROZE" in verdict or "HUNG" in verdict:
                    break
                # On to the next puzzle for a fresh window.
                if not dev("menu:title", 3.0) or not dev("play", 9.0):
                    verdicts.append(f"attempt {n}: could not open the next level")
                    break
    finally:
        try:
            server.stdin.write("/exit\n")
            server.stdin.flush()
            server.wait(timeout=10)
        except Exception:
            server.kill()
        if os.path.exists(parked):
            if os.path.exists(save):
                os.remove(save)
            shutil.move(parked, save)
        close_game()

    froze = any("FROZE" in v or "HUNG" in v or "LEVELS ALIVE" in v
                for v in verdicts)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("# Reproducing the trap-on-completion freeze\n\n")
        f.write(f"`tools/repro-trap-freeze.py`, {len(verdicts)} attempt(s).\n\n")
        f.write("BROKE\n" if froze else "CLEAN on every attempt\n")
        f.write("\n```\n")
        for v in verdicts:
            f.write(v + "\n")
        f.write("```\n")

    for v in verdicts:
        print("   " + v, flush=True)
    print(f"Done: {'BROKE' if froze else 'clean'} "
          f"over {len(verdicts)} attempt(s), written to "
          f"{os.path.relpath(OUT, ROOT)}", flush=True)


if __name__ == "__main__":
    main()
