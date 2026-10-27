"""Can the harness handle each level of a seed, one at a time?

The release gate answers two questions at once - can the harness solve these
levels, and does it choose them in a sensible order - and it takes a full
gate run to answer either. They are separable:

  - CHOOSING is arithmetic over sets. tools/test_scheduler.py covers it
    offline in milliseconds, with tools/mutate-scheduler.py to keep the
    tests honest.
  - SOLVING needs the game, but it needs it ONE LEVEL AT A TIME. This
    walks the seed's slots, gives each a clean attempt, and reports what
    happened. No rounds, no revisits, no Skip economy.

Run this after a harness change; run the full gate only when every slot
behaves and you want to test the two halves TOGETHER.

Each slot gets a fresh session, because a level booted over another one
inherits its leftovers (two levels stacked). Each slot pays for a game launch
and a reconnect, and that buys results that mean something.

    py -3.13 tools/probe-slots.py [--dlc] [--slots 0,3,5]

Unless --no-wipe, it deletes the seed's .apsave and every save_ap_* file in
the save folder (harness_env.mod_files). Serves the seed on 38281, launches
the game per slot, and stops the server and closes the game at the end.
Prints one verdict line per slot and a `Done:` line; exits 1 if any slot
needs attention.
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import release_e2e as e2e
from harness_env import (Environment, close_game, ensure_no_steam_relaunch,
                         mod_files)

#: WHICH SEED: the gate's seed as tools/make-seed.py writes it, out-dlc with
#: --dlc and out-base without; ALTTL_SEED_DIR_NAME overrides either. Not
#: out-e2e: the gate writes that in both modes, so it holds whichever seed
#: the last gate ran. test_scheduler pins these to make-seed's folders.
SEED_DIRS = {True: "out-dlc", False: "out-base"}
DLC = "--dlc" in sys.argv
OUT = os.path.join(e2e.REPO, "testserver",
                   os.environ.get("ALTTL_SEED_DIR_NAME", SEED_DIRS[DLC]))
CMDS = os.path.join(e2e.REPO, "testserver", "e2e-cmds.txt")
SERVER_LOG = os.path.join(e2e.REPO, "testserver", "probe-slots-server.log")

WANT = None
for i, a in enumerate(sys.argv):
    if a == "--slots" and i + 1 < len(sys.argv):
        WANT = {int(x) for x in sys.argv[i + 1].split(",")}

#: --no-wipe keeps the randomizer save, so a second run meets levels it
#: already solved in the first.
#:
#: With the wipe, every level is met fresh - but the gate plays TWO
#: sessions, and the first one (the arrow check) calls solve_level and
#: really does solve a level, so the main run meets it already solved.
#: Run once to build the state, then again with this flag to meet it.
NO_WIPE = "--no-wipe" in sys.argv


def wipe():
    """Forget every check, on the server AND in the mod's own save.

    WITHOUT THIS THE PROBE MEASURES NOTHING. An .apsave beside the seed is
    MultiServer's record of what has been checked and sent; reuse it and
    the run comes up already complete, so a level solves, LevelComplete
    fires and the mod files nothing - which this then reports as "NOTHING"
    and blames on the harness.
    """
    gone = 0
    for name in os.listdir(OUT):
        if name.endswith(".apsave"):
            os.remove(os.path.join(OUT, name))
            gone += 1
    for path in mod_files():
        os.remove(path)
        gone += 1
    return gone


def serve(seed):
    if e2e.port_open():
        return
    open(CMDS, "w", encoding="utf-8").close()
    log_file = open(SERVER_LOG, "w", encoding="utf-8")
    subprocess.Popen(
        f'tail -f "{CMDS}" | py -3.13 -u MultiServer.py '
        f'--port {e2e.PORT} "{os.path.join(OUT, seed)}"',
        shell=True, cwd=e2e.AP, stdout=log_file, stderr=subprocess.STDOUT)
    for _ in range(40):
        if e2e.port_open():
            break
        time.sleep(1)
    if not e2e.port_open():
        sys.exit("FAIL: the server never bound the port")


def stop_server():
    """Stop the MultiServer this probe started.

    A leftover server holds port 38281, and the release gate refuses to
    start rather than test against a server holding a different seed.
    """
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name like "
                    "'%python%'\" | Where-Object { $_.CommandLine -like "
                    "'*MultiServer*' } | ForEach-Object { Stop-Process "
                    "-Id $_.ProcessId -Force }"],
                   capture_output=True, text=True)
    for _ in range(10):
        if not e2e.port_open():
            return True
        time.sleep(1)
    return not e2e.port_open()


def gated(plan, where, slot):
    """Does this level need an ability a run holding NOTHING cannot have?

    A probe session collects no items, so a level whose every location is
    ability-gated must come back empty - that is the mod working, not the
    harness failing. Without this the probe would report a level like DLC2
    Pizza (behind Distributing) as a problem on every run, and a report that
    always contains a false alarm gets skimmed.
    """
    return not e2e.slot_has_work(slot, plan, where, set(), set())


def attempt(log, index, plan, where, slot):
    """Boot one level, try to solve it, and say what the outcome MEANS.

    The vocabulary matters more than it looks: one bucket for "nothing
    happened" would conflate a level that is correctly gated with one that
    should have worked and did not.
    """
    opened, out = e2e.boot_level(log, index)
    if not opened:
        return "DID NOT OPEN", out

    done, chunk = e2e.solve_level(log)
    chunk += log.wait(["beaten:", "check:", "credits:"], 10, 6, "the check")

    if done and "beaten:" in chunk:
        return "beaten", chunk
    if "cannot be force-solved" in chunk or "skip:" in chunk:
        # Expected for a phased level; the harness cannot finish those and
        # the gate spends a Skip. Not a fault.
        return "unforceable (expected)", chunk
    if "check:" in chunk:
        return "partial", chunk
    if gated(plan, where, slot):
        # NOT A PASS. The mod correctly refused to let the harness touch
        # the level, so the gating works - and NOTHING WAS LEARNED about
        # whether the level can be solved, because it was never tried.
        #
        # Generate a locks-off seed to measure forceability:
        #   py -3.13 tools/make-seed.py --dlc --quick --tag dlc-open
        #   ALTTL_SEED_DIR_NAME=out-dlc-open py -3.13 tools/probe-slots.py --dlc
        return "gated, SOLVING UNTESTED", chunk
    return "NOTHING", chunk


def main():
    seeds = [f for f in os.listdir(OUT) if f.endswith(".zip")] \
        if os.path.isdir(OUT) else []
    if not seeds:
        sys.exit(f"no seed in {os.path.relpath(OUT, e2e.REPO)} - make one "
                 f"with tools/make-seed.py{' --dlc' if DLC else ''}")
    seed = seeds[0]
    plan = e2e.read_plan(OUT, seed)
    slots = plan["slots"]
    where = e2e.locations_for_slots(plan)

    todo = [(i, idx, name) for i, (idx, name) in enumerate(slots)
            if WANT is None or i in WANT]
    # SAY WHICH SEED, so a reading of the wrong seed shows on the first line.
    print(f"-- {len(todo)} slot(s) from {seed} "
          f"({os.path.relpath(OUT, e2e.REPO)}, "
          f"{'DLC' if DLC else 'base'}) --", flush=True)
    for i, idx, name in todo:
        print(f"   slot {i}: {name} (level {idx})", flush=True)

    # Every slot gets a run that has collected nothing, so each verdict is
    # about that level alone and not about what an earlier one banked.
    close_game()
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name like "
                    "'%python%'\" | Where-Object { $_.CommandLine -like "
                    "'*MultiServer*' } | ForEach-Object { Stop-Process "
                    "-Id $_.ProcessId -Force }"],
                   capture_output=True, text=True)
    time.sleep(2)
    if NO_WIPE:
        print("KEEPING the saved progress - levels solved by an earlier "
              "run will be met already solved, which is the gate's "
              "second-session condition", flush=True)
    else:
        print(f"cleared {wipe()} saved-progress file(s)", flush=True)

    serve(seed)

    verdicts = []
    for n, (slot, index, name) in enumerate(todo, 1):
        close_game()
        log = e2e.Log()
        log.before_launch()
        ensure_no_steam_relaunch()
        e2e.launch_game()
        if "connected. " not in log.wait(["connected. "], 150, 1, "the connection"):
            print(f"[{n}/{len(todo)} slot {slot} {name}] FAILED TO CONNECT",
                  flush=True)
            verdicts.append((slot, name, "NO CONNECTION"))
            continue
        time.sleep(3.0)

        try:
            verdict, _out = attempt(log, index, plan, where, slot)
        except Exception as e:
            verdict = f"THREW: {e}"
        print(f"[{n}/{len(todo)} slot {slot} {name}] {verdict}", flush=True)
        verdicts.append((slot, name, verdict))

    close_game()
    print(f"server stopped: {stop_server()}", flush=True)
    print("", flush=True)
    # Only the unexplained ones. "gated" and "unforceable" are the harness
    # and the mod behaving correctly, and burying them in a failure count
    # is how a report stops being read.
    bad = [v for v in verdicts if v[2] in ("NOTHING", "DID NOT OPEN",
                                           "NO CONNECTION")
           or v[2].startswith("THREW")]
    for slot, name, verdict in verdicts:
        print(f"   slot {slot:>2} {name:34s} {verdict}", flush=True)

    # SAY WHAT WAS NOT MEASURED. A gated slot proves the gate and
    # nothing else; it is not a pass.
    untested = [v for v in verdicts if v[2].startswith("gated")]
    if untested:
        print(f"\n{len(untested)} slot(s) were never attempted - gated, so "
              f"their SOLVING is unmeasured:", flush=True)
        for slot, name, _v in untested:
            print(f"   slot {slot:>2} {name}", flush=True)
        print("   measure them with a locks-off seed:\n"
              "     py -3.13 tools/make-seed.py --dlc --quick --tag dlc-open\n"
              "     ALTTL_SEED_DIR_NAME=out-dlc-open py -3.13 "
              "tools/probe-slots.py --dlc", flush=True)

    print(f"Done: {len(verdicts)} slot(s), {len(bad)} needing attention, "
          f"{len(untested)} never attempted", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    # THE PLAYER'S CONFIG GOES BACK: Environment restores the Host,
    # AutoConnect and SlotName written here (see harness_env).
    #
    # configure() must run BEFORE the game launches: the plugin reads its
    # config once at startup.
    with Environment("probe-slots") as _env:
        _env.configure(Host="localhost", Port=str(e2e.PORT),
                       SlotName=e2e.SLOT, AutoConnect="true")
        try:
            sys.exit(main())
        finally:
            # Also on the early exits and on a throw. main() stops the
            # server on its normal path; this is the backstop, because a
            # leftover is invisible until the NEXT thing wants the port.
            stop_server()
