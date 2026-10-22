#!/usr/bin/env bash
#
# Build the plugins and put them in the game folder.
#
# Closes the game first (not with --no-kill). The deploy step is a file copy into
# BepInEx/plugins, and Windows will not overwrite a DLL that a running process
# has loaded - so building with the game open compiles cleanly, fails only in
# the copy, and leaves the OLD plugin in place.
#
# Exits non-zero on ANY error, including MSB3021/MSB3027 copy failures.
set -euo pipefail

# The game folder is GameDir in src/GameDir.props, the file the build deploys
# with - local and gitignored, so no machine's path is in the repo.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GAME_DIR="$( { sed -n 's:.*<GameDir>\(.*\)</GameDir>.*:\1:p' "$REPO/src/GameDir.props" 2>/dev/null || true; } | tr '\\' '/' | tr -d '\r')"
PLUGIN_DIR="$GAME_DIR/BepInEx/plugins/ALTTLArchipelago"

# --no-kill compiles without closing a running game, and NEVER deploys.
#
# Relying on the copy failing while the game holds the DLL is not enough: the
# copy succeeds the moment the game is closed (after a crash, say), and the
# next launch loads an untested build mid-seed. SkipDeploy turns the csproj
# copy off, so a compile check can only ever compile.
KILL=1
SKIP=()
[ "${1:-}" = "--no-kill" ] && KILL=0 && SKIP=(-p:SkipDeploy=true)

if [ "$KILL" = "1" ]; then
    powershell -NoProfile -Command \
      "Get-Process | Where-Object {\$_.ProcessName -like '*Little*'} | Stop-Process -Force" \
      >/dev/null 2>&1 || true

    # Give Windows time to release the file handles the process held.
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        powershell -NoProfile -Command \
          "@(Get-Process | Where-Object {\$_.ProcessName -like '*Little*'}).Count" \
          2>/dev/null | grep -q '^0' && break
        sleep 1
    done
else
    echo "-- compile check only; the game stays open --"
fi


for project in src/ALTTLArchipelago src/ALTTLDevTools; do
    echo "-- building $project --"
    if ! dotnet build "$project" -c Debug --nologo -v q "${SKIP[@]}"; then
        echo "BUILD FAILED: $project"
        exit 1
    fi
done

if [ "$KILL" = "0" ]; then
    echo "-- compiled only; nothing deployed --"
    exit 0
fi

echo "-- deployed --"
ls -la --time-style=+%H:%M:%S "$PLUGIN_DIR/ALTTLArchipelago.dll"
