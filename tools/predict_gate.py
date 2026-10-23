"""What will the release gate say? Answered in seconds, without the game.

    py -3.13 tools/make-seed.py [--dlc]
    ALTTL_SEED_DIR=testserver/out-base py -3.13 tools/predict_gate.py

The gate controls every variable: the seed walk is fixed, the starting
abilities and Skips come out of the seed, and the scheduler is a pure
function. So the assertions that follow from the run itself can be
computed before the game is ever launched.

The gate's own pre-flight, not a second model: this asks
release_e2e.judge_seed - the production paper run the gate refuses a seed
on and then follows visit for visit - and preflight_skips. A separate model
of the same run could only ever disagree with the gate.

WHAT IT CANNOT PREDICT is UNPREDICTED, printed with the result; the gate
checks those live.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import release_e2e as e2e

#: The full gate's checks (arrow session included), for "the other N need
#: the game". test_scheduler pins it to release_e2e.main.
GATE_CHECKS = 30

#: The gate checks that need the game, one entry per check. Together with
#: predict()'s gate rows they make GATE_CHECKS (test_scheduler pins that).
UNPREDICTED = (
    "the connection", "the launch count", "the pause-menu Exit",
    "the next-level arrow", "solve exceptions", "the error census",
    "the Daily Tidy page", "the post-level panel", "the controller table",
    "where each Skip was spent", "where each Skip landed",
    "that each Skip did something", "that no Skip covered a gated level",
    "following the paper plan", "checks reaching the server",
    "the campaign progress", "no real daily credited",
    "no DLC puzzle in the campaign save", "the patch census",
    "the run's own save",
)

#: predict()'s one row that is not a gate check: the gate needs enough
#: Skips, but asserts only what they did.
NOT_A_GATE_CHECK = "the Skip supply covers every level only a Skip finishes"


def seed_dir():
    """ALTTL_SEED_DIR, else the base seed make-seed writes. Absolute: the
    seed is read by a subprocess running inside Archipelago/."""
    folder = os.environ.get("ALTTL_SEED_DIR") or os.path.join(
        e2e.REPO, "testserver", "out-base")
    return os.path.abspath(folder)


def predict(out_dir, seed_zip):
    """The gate's pre-flight for this seed, as the assertions it implies.

    Returns (verdict lines, [(name, ok, detail)])."""
    clears, lines, plan = e2e.judge_seed(out_dir, seed_zip, True)
    demand, supply = e2e.preflight_skips(out_dir, seed_zip, plan)

    puzzles = len(plan["slots"])
    boundaries = plan["boundaries"]
    want_packs = len(boundaries) - 1
    opening = boundaries[0] if boundaries else puzzles
    return lines, [
        (f"the run is {puzzles} puzzles", puzzles == e2e.PUZZLES, ""),
        (f"the mod sees the generator's {want_packs} pack(s)",
         want_packs >= 1, ""),
        ("the run is more than its free opening", want_packs >= 1, ""),
        (f"the track opens with {opening} puzzles, not all {puzzles}",
         opening < puzzles, ""),
        (f"all {puzzles} puzzles beaten", clears, lines[0]),
        ("the mod agrees every puzzle was beaten", clears, ""),
        (f"packs opened all {puzzles} slots, not just the first {opening}",
         clears, ""),
        ("the credits unlocked", clears, ""),
        ("the mod reported the goal", clears, ""),
        ("the server agrees the goal is met", clears, ""),
        (NOT_A_GATE_CHECK,
         demand <= supply,
         f"{demand} level(s) need a Skip, {supply} Skip(s) reachable"),
    ]


def main():
    out_dir = seed_dir()
    zips = [f for f in os.listdir(out_dir) if f.endswith(".zip")] \
        if os.path.isdir(out_dir) else []
    if not zips:
        print(f"no seed in {out_dir} - make one with tools/make-seed.py",
              flush=True)
        return 2
    seed_zip = max(zips, key=lambda f: os.path.getmtime(os.path.join(out_dir, f)))

    print(f"-- predicting the gate for "
          f"{os.path.relpath(os.path.join(out_dir, seed_zip), e2e.REPO)} --",
          flush=True)
    lines, predictions = predict(out_dir, seed_zip)
    for line in lines:
        print(f"   {line}", flush=True)
    print("", flush=True)

    bad = 0
    for name, ok, detail in predictions:
        bad += not ok
        print(f"  {'pass' if ok else 'FAIL'}  {name}"
              + (f"  [{detail}]" if detail and not ok else ""), flush=True)

    predicted = len(predictions) - bad
    print(f"\nPredicted: {predicted}/{len(predictions)} of the assertions "
          f"that follow from the run", flush=True)
    print(f"  the other {len(UNPREDICTED)} need the game: "
          f"{', '.join(UNPREDICTED)}", flush=True)
    print(f"Done: {bad} predicted failure(s); "
          f"{'run the gate' if not bad else 'FIX THESE BEFORE RUNNING THE GATE'}",
          flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
