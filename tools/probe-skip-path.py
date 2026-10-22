"""Prove the release harness can get past a level it cannot force-solve.

A few minutes instead of a full gate run. Boots the seed's PawPrints, a phased
level forced solves cannot finish (see the skip block in release_e2e.play),
sends itself a Skip, force-solves every controller, then spends the Skip and
checks the mod banks a Beaten token.

It calls e2e.solve_level and reads e2e.EXHAUSTED_MARK rather than copying
them, so a drift between the harness and its skip path fails here.

    PYTHONUNBUFFERED=1 py -3.13 -u tools/probe-skip-path.py 2>/dev/null

Needs a seed with PawPrints in testserver/out-e2e (the gate leaves one) and
the release installed. Deletes that folder's .apsave, serves it on port 38281
and launches the game; closes both at the end. Exits 0 only if the skip both
spends and banks a token.
"""
import glob
import os
import subprocess
import sys
import tempfile
import time

TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS)
from harness_env import Environment

import release_e2e as e2e

CMDS = os.path.join(tempfile.gettempdir(), "alttl-skip-probe-cmds.txt")


def send(item):
    with open(CMDS, "a", encoding="utf-8") as f:
        f.write("/send droha %s\n" % item)


def main():
    folder = os.path.join(e2e.REPO, "testserver", "out-e2e")
    zips = glob.glob(os.path.join(folder, "*.zip"))
    if not zips:
        print("FAIL: no seed in testserver/out-e2e - run the gate once first",
              flush=True)
        return 1
    seed = os.path.basename(zips[0])
    plan = e2e.read_plan(folder, seed)

    target = None
    for i, (index, name) in enumerate(plan["slots"]):
        if "PawPrints" in name:
            target = (i, index, name)
    if target is None:
        print("FAIL: this seed has no PawPrints; nothing to probe", flush=True)
        return 1
    slot, index, name = target
    print(f"[1/7] target: slot {slot} {name} at level index {index}", flush=True)

    open(CMDS, "w", encoding="utf-8").close()
    # MultiServer's record of what it has already sent. Left in place, a rerun
    # replays every item and the probe measures a different starting state.
    for p in glob.glob(os.path.join(folder, "*.apsave")):
        os.remove(p)

    rc = 1
    server = None
    with Environment("skip-probe") as env:
        env.configure(Host="localhost", Port=e2e.PORT, SlotName=e2e.SLOT,
                      AutoConnect="true")
        try:
            print("[2/7] starting the server", flush=True)
            server = subprocess.Popen(
                f'tail -f "{CMDS}" | py -3.13 -u MultiServer.py '
                f'--port {e2e.PORT} "{os.path.join(folder, seed)}"',
                shell=True, cwd=e2e.AP,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(40):
                if e2e.port_open():
                    break
                time.sleep(1)
            if not e2e.port_open():
                print("FAIL: the server never bound 38281", flush=True)
                return 1

            print("[3/7] launching the game", flush=True)
            log = e2e.Log()
            what_display, windowed = e2e.describe_display()
            print(f"      {what_display}", flush=True)
            log.before_launch()
            e2e.launch_game()
            out = log.wait(["connected. "], 150, 3, "the connection")
            if "connected. " not in out:
                print("FAIL: never connected", flush=True)
                return 1

            # Deterministic on purpose: the probe is about the skip PATH, not
            # about which Skips the gate's seed hands out or when.
            print("[4/7] sending a Skip so one is definitely held", flush=True)
            log.new()
            send("Skip")
            got = log.wait(["received item: Skip"], 30, 4, "the skip item")
            if "received item: Skip" not in got:
                print("FAIL: the Skip never arrived", flush=True)
                return 1

            print(f"[5/7] booting {name}", flush=True)
            opened, out = e2e.boot_level(log, index)
            if not opened:
                print(f"FAIL: {name} did not open", flush=True)
                return 1

            print("[6/7] force-solving every controller", flush=True)
            done, text = e2e.solve_level(log)
            exhausted = e2e.EXHAUSTED_MARK in text
            print(f"      solve_level: done={done} exhausted={exhausted}",
                  flush=True)

            if done:
                print("NOTE: it completed after all. The phased level finished "
                      "from forced solves, so the skip path was never needed "
                      "and this run proves nothing about it.", flush=True)
                return 1
            if not exhausted:
                print("FAIL: not beaten and NOT marked exhausted. The skip path "
                      "will not fire, and the level is stuck for some other "
                      "reason - read the controller listing in the log.",
                      flush=True)
                return 1

            print("[7/7] spending the Skip", flush=True)
            log.new()
            e2e.dev("skip", 1.5)
            more = log.wait(["beaten:", "skip:", "check:"], 15, 7, "the skip")
            spent = "skip: spent one" in more
            beaten = "beaten:" in more
            print(f"      skip spent={spent}  mod banked a Beaten token={beaten}",
                  flush=True)

            if spent and beaten:
                print("PASS: an unfinishable level costs a Skip and counts. "
                      "The play() skip path is proven.", flush=True)
                rc = 0
            elif spent:
                print("FAIL: the Skip was spent but no Beaten token followed - "
                      "play() would still call the slot unbeaten and loop.",
                      flush=True)
            else:
                print("FAIL: the skip was refused. Relevant lines:", flush=True)
                for line in more.splitlines():
                    if "skip" in line.lower():
                        print("   " + line.strip(), flush=True)
        finally:
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Get-Process | Where-Object {$_.ProcessName -like "
                            "'*Little*'} | Stop-Process -Force"],
                           capture_output=True)
            if server:
                subprocess.run(["powershell", "-NoProfile", "-Command",
                                "Get-NetTCPConnection -LocalPort 38281 -State "
                                "Listen -ErrorAction SilentlyContinue | "
                                "ForEach-Object { Stop-Process -Id "
                                "$_.OwningProcess -Force }"],
                               capture_output=True)
            print("Done: game closed, server stopped", flush=True)
    return rc


# A guard, so importing this module does not launch the game and a server.
if __name__ == "__main__":
    sys.exit(main())
