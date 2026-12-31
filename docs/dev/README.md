# Developing

How the repository is laid out, how to build and test it without disturbing a
player's install, and where each kind of documentation lives. The rules an
agent works by - the test ladder, background runs, the game and the test
server - are in the repo's `CLAUDE.md`.

## Layout

| Path | What it is |
|---|---|
| `src/ALTTLArchipelago/` | The BepInEx mod that plays a seed. Deliberately thin: the Unity and Archipelago-client glue, and nothing decidable without them |
| `src/ALTTLArchipelago.Core/` | The mod's rules and state as pure C#, unit-tested. Must never reference Unity, BepInEx or the game's interop assemblies; CI builds it on a runner with no game. Ordinary .NET packages only by exception, each with its reason in the csproj |
| `src/ALTTLArchipelago.Core.Tests/` | Those tests (xUnit), including tests against the shipped `levels.json` and the fixtures |
| `src/ALTTLArchipelago.DataTools/` | Developer build tool, never shipped: reads `levels.json` and writes `names.json` (`dotnet run --project src/ALTTLArchipelago.DataTools -- names`). Holds the level table, controller groups, part and ending naming that only the export and the tests use |
| `src/ALTTLModKit/` | Pieces that know nothing about Archipelago or this game: toasts, a typing guard, a main-thread dispatch queue. A separate project so a reference back into the mod cannot compile |
| `src/ALTTLDevTools/` | The research plugin: commands dropped into a file, answered in the log. Never shipped. Reference: `devtools.md` |
| `apworld/alttl/` | The Archipelago world (Python): options, items, locations, the draw, rules, slot_data |
| `apworld/alttl/data/` | The level table and its companions; how to maintain it: `level-data.md` |
| `apworld/alttl/docs/` | The game page and setup guide the Archipelago website serves. Names and folder fixed by the website |
| `tools/` | Build, release, harness, hand-test and probe scripts; index in `tools/README.md` |
| `fixtures/` | Data files tests read, in both languages; see `fixtures/README.md` |
| `docs/` | Player install guide at the top, then `dev/`, `reference/`, `history/` (below) |

## Building the mod

```
cp src/GameDir.props.example src/GameDir.props   # point it at your install
bash tools/deploy.sh --no-kill                   # compile only, never deploys
bash tools/deploy.sh                             # close the game, build, deploy
```

BepInEx must have been launched once so the interop assemblies exist. **A
plain `dotnet build src/ALTTLArchipelago` deploys into the game whenever it is
closed**, so while anyone is playing use `--no-kill` or
`-p:SkipDeploy=true`. `tools/package-release.py` builds with SkipDeploy.

The plugin is the one thing CI cannot build: it references interop assemblies
generated from a local install. That is why `ALTTLArchipelago.Core` exists
without game references - everything decidable without Unity lives there and
is tested in CI, including the slot_data contract against a payload the
generator really produced.

## The Archipelago world

`apworld/alttl/` needs an Archipelago checkout to run against; the repo
expects a clone at `Archipelago/`, which is gitignored.

```
powershell tools/ap-sync.ps1                              # copy the world in
cd Archipelago
py -3.13 -m unittest discover -s worlds/alttl/test -t .
ALTTL_STRESS_SEEDS=25 py -3.13 -m unittest worlds.alttl.test.test_fill_stress
```

The fill is seed-dependent, so a single seed proves very little; widen the
stress sweep (`ALTTL_STRESS_SEEDS=200`) before a release. `tools/mutate-apworld.py`
puts known DLC bugs back and fails if the tests miss one. To roll a real seed,
put a yaml in a folder and run `py -3.13 Generate.py --player_files_path <folder>`.

## Universal Tracker

Universal Tracker (UT) generates this world again on the player's PC, with the
seed's slot data and its own random numbers, and lists the checks that world
can reach with the items received. `apworld/alttl/universal_tracker.py` makes
that world equal to the seed. Players' side:
[installation.md](../installation.md#universal-tracker).

- **Restoring.** Under UT, `generate_early` calls `restore` instead of
  `pool.decide`, so nothing is drawn. The plan, the goal, the options logic uses and `requirements` come
  from slot data, never from a new computation, so UT, the badges and the
  generator read one table. `exclude_locations` is in slot data only for this;
  the mod ignores it. No yaml is needed.
- **What it refuses.** A seed without a key in `REQUIRED_KEYS`, or with another
  `world_version` than the installed apworld, raises UT's `TrackerException`.
  UT shows a general line; `/faris_asked` prints ours.
- **The goal report.** UT collects an event as soon as it is reachable, so it
  would count puzzles the player COULD have beaten. The mod writes
  `Checks.GoalProgress`'s done count, one integer, to the server's data storage
  under `alttl_goal_{team}_{slot}`, after each login and on each change. UT
  hands it to `reconnect_found_entrances`, and the credits rule reads it under
  UT instead of the events. No report counts as 0. The key is written twice,
  `GOAL_REPORT_KEY` in Python and `GoalReport.Key` in Core; `GoalReportTests`
  compares them. No offline test covers the calls that send the count: after
  changing them, look for `goal count: reported` in the game's log at login,
  after a solve, after a Skip and after a reconnect.
- **With UT's `enforce_deferred_entrances` set to `off`** UT never asks for the
  report, so the credits count reachable puzzles or stars, as generation does.
- **Position text and order.** `location_id_to_alias` and `custom_ut_sort` use
  the position text hints use.

**Adding a random draw or a yaml option that logic uses?** Put its result in
slot data, read it back in `restore`, and add the key to `REQUIRED_KEYS`.
Without that, UT uses its own draw or the default and lists wrong checks, with
no error.

`apworld/alttl/test/test_universal_tracker.py` rebuilds worlds the way UT does,
without UT installed. `tools/ut_check.py` compares the real UT with generated
seeds:

```
py -3.13 -u tools/ut_check.py --ap <Archipelago checkout> --tracker <tracker.apworld>
```

## No Visual Tracker pack

Visual Tracker (VT) puts coloured pins on a picture. This project has no pack
for it, on purpose:

- **It cannot say where a puzzle is.** A pack is fixed and ties a pin to a
  location's name, but every seed puts its puzzles in another order. A selected
  pin lists plain location names, without the pack and puzzle number.
- **Other places answer better.** UT's list is in run order with positions,
  the level select shows each puzzle's state in run order, and a hint names
  the position.
- **Most of the picture is noise.** Puzzles outside the seed stay in it,
  without a pin.
- **The art is not ours to hand out.** The
  [publisher's terms](https://www.wearesecretmode.com/legal/a-little-to-the-left-terms-of-use)
  forbid distributing parts of the game unless expressly permitted.

A pack made for each seed, laid out in run order, would answer the first point.
Nobody has looked into how to make one.

## Tests and gates

| Question | Where |
|---|---|
| Core logic | `dotnet test src/ALTTLArchipelago.Core.Tests` |
| The world | the unittest and stress commands above |
| The release gate's data and choices, on paper | `tools/make-seed.py`, `test_harness_data.py`, `test_scheduler.py`, `predict_gate.py` |
| One level, or one lock fix, in the game | `testing.md` |
| The release | `release-testing.md` |

The full ladder, with the cost of each rung, is in `CLAUDE.md`.

## CI

`.github/workflows/ci.yml` runs, with no game installed: Core built and
tested; the version check, SlotData defaults, `check-docs.py`,
`check-patches.py` and `check-devtools.py`; an ASCII-only scan of every
`.md`, `.cs`, `.py`, `.csproj`, `.yml`, `.yaml` and `.json` file; the world's unit tests and fill stress against the
minimum and latest Archipelago releases; Archipelago's own world compliance
suite; the packaged `.apworld` loading and generating a real seed; and a check
that packaging refuses a version mismatch.

## Documentation

| Folder | For |
|---|---|
| `README.md`, `docs/installation.md` | players |
| `apworld/alttl/docs/` | players and hosts, on the Archipelago website |
| `docs/dev/` | working on the mod: this guide, `devtools.md`, `testing.md`, `release-testing.md`, `level-data.md`, `backlog.md` |
| `docs/reference/` | facts about the game, some written by tools: content counts, icon provenance, level endings, controller classes |
| `docs/history/` | closed records kept because code comments cite them as evidence; not current guidance |
| `CHANGELOG.md` | what changed per release, and why |

Hand-test results go in `apworld/alttl/data/proven-requirements.json` and edges
in `levels.json` (`level-data.md`), not in a doc. New requests go in
`backlog.md`, each with what was asked and what is already known.
