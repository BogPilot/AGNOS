#!/usr/bin/bash

if [ -z "$BASEDIR" ]; then
  BASEDIR="/data/openpilot"
fi

source "$BASEDIR/launch_env.sh"

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null && pwd )"

# the fork AGNOS change screen (system/ui/fork_status.py): a pure-pyray screen (the fork logo, stage, progress
# bar, elapsed time) shown while a newer AGNOS (for example 18.4, 19.9 from the 0.11.2 branches, or 20.x from openpilot 1.0)
# is moved to the AGNOS this branch pins (10.1). It uses only plain pyray drawing calls, never raygui, so the same
# screen works on AGNOS 19.9 (pyray with raygui) and AGNOS 20.x (pyray without raygui, and no Weston shim for the
# stock 0.9.7 Qt updater). The screen only reads $FORK_STATUS_FILE; turn it off with
# /data/params_fork/DisableStatusScreen.
# The flash itself is always the stock "agnos.py --swap" with the stock manifest (run through
# system/hardware/tici/fork_agnos_progress.py, which only reads its output).
FORK_STATUS_FILE="/tmp/fork_status.json"
FORK_STATUS_PID=""
FORK_STATUS_STARTED=""
FORK_FAST_CRASH_S=10
FORK_MAX_STRIKES=3

function fork_status {
  local now
  now="$(date +%s)"
  [ -z "$FORK_STATUS_STARTED" ] && FORK_STATUS_STARTED="$now"
  printf '{"stage": "%s", "detail": "%s", "percent": %s, "started": %s, "updated": %s}\n' \
    "$1" "$2" "${3:-null}" "$FORK_STATUS_STARTED" "$now" > "${FORK_STATUS_FILE}.tmp" 2> /dev/null && \
    mv -f "${FORK_STATUS_FILE}.tmp" "$FORK_STATUS_FILE" 2> /dev/null
  return 0
}

function fork_status_start {
  FORK_STATUS_PID=""
  [ -f /AGNOS ] || return 0
  [ -f /data/params_fork/DisableStatusScreen ] && return 0
  [ -f "$DIR/system/ui/fork_status.py" ] || return 0
  python3 -c "import pyray" > /dev/null 2>&1 || return 0  # AGNOS 10.x has no pyray: no screen
  rm -f "${FORK_STATUS_FILE}.ready" 2> /dev/null
  fork_status "$1" "$2"
  ( cd "$DIR/system/ui" && FORK_STATUS_MAX_S=14400 exec nice -n 5 timeout 14460 python3 ./fork_status.py ) < /dev/null > /dev/null 2>&1 &
  FORK_STATUS_PID=$!
  return 0
}

function fork_status_ready {
  # true only if the screen is alive and has drawn a frame; waits at most 3 s in total
  [ -n "$FORK_STATUS_PID" ] || return 1
  local i
  for i in $(seq 1 30); do
    kill -0 "$FORK_STATUS_PID" 2> /dev/null || return 1
    [ -f "${FORK_STATUS_FILE}.ready" ] && return 0
    sleep 0.1
  done
  return 1
}

function fork_status_stop {
  [ -n "$FORK_STATUS_PID" ] || return 0
  fork_status "done" ""
  local i
  for i in $(seq 1 10); do
    kill -0 "$FORK_STATUS_PID" 2> /dev/null || break
    sleep 0.1
  done
  pkill -TERM -P "$FORK_STATUS_PID" 2> /dev/null
  kill -TERM "$FORK_STATUS_PID" 2> /dev/null
  for i in $(seq 1 10); do
    kill -0 "$FORK_STATUS_PID" 2> /dev/null || break
    sleep 0.1
  done
  pkill -KILL -P "$FORK_STATUS_PID" 2> /dev/null
  kill -KILL "$FORK_STATUS_PID" 2> /dev/null
  wait "$FORK_STATUS_PID" 2> /dev/null
  FORK_STATUS_PID=""
  rm -f "$FORK_STATUS_FILE" "${FORK_STATUS_FILE}.tmp" "${FORK_STATUS_FILE}.ready" 2> /dev/null
  return 0
}

# Reboot into the freshly written AGNOS slot and never return: if reboot does not happen, keep asking for it
# instead of falling through into manager (or a second flash) on the wrong AGNOS.
function fork_reboot {
  while true; do
    sudo reboot
    sleep 10
  done
}

function fork_agnos_major {
  local v
  v="$(cat /VERSION 2> /dev/null)"
  v="${v%%.*}"
  case "$v" in
    ''|*[!0-9]*) echo 0 ;;
    *) echo "$v" ;;
  esac
}

# Headless fallback: the stock "agnos.py --swap" with no screen, then reboot. Used on AGNOS 20.x when the fork
# screen cannot draw (the stock 0.9.7 Qt updater cannot open a window there: no Weston shim), and whenever the
# the fork screen path keeps failing fast. Pauses between tries, so a failed flash never spins and never falls
# through into manager on the wrong AGNOS. Never returns.
function fork_headless_agnos {
  echo "the fork: running the AGNOS update without a screen (agnos.py --swap)"
  while true; do
    if "$AGNOS_PY" --swap "$MANIFEST"; then
      fork_reboot
    fi
    sleep 5
  done
}

# Show the fork screen when it can draw, run the stock swap, reboot on success.
# 3-strikes fast-crash breaker: if an attempt fails within FORK_FAST_CRASH_S seconds, FORK_MAX_STRIKES times in a row
# (screen crash, helper crash, agnos.py failing to start), go headless.
# Returns only when the stock 0.9.7 Qt updater should run instead (AGNOS older than 20 where the screen is not
# available, or where the update ran for a while and then failed, e.g. no network: the Qt updater has Wi-Fi setup).
function fork_agnos_change {
  local strikes=0 t0 dt rc major screen_possible=1
  major="$(fork_agnos_major)"
  while [ "$strikes" -lt "$FORK_MAX_STRIKES" ]; do
    t0="$(date +%s)"
    if [ "$screen_possible" -eq 1 ]; then
      fork_status_start "Installing AGNOS $AGNOS_VERSION..." "the fork 0.9.7 needs AGNOS $AGNOS_VERSION - this device has AGNOS $(cat /VERSION 2> /dev/null)"
      if fork_status_ready; then
        FORK_AGNOS_VERSION="$AGNOS_VERSION" FORK_AGNOS_PY="$AGNOS_PY" \
          python3 "$DIR/system/hardware/tici/fork_agnos_progress.py" --swap "$MANIFEST"
        rc=$?
        if [ "$rc" -eq 0 ]; then
          fork_status "Restarting into AGNOS $AGNOS_VERSION..." "the fork 0.9.7 starts after the restart" 100
          sleep 2
          fork_status_stop
          fork_reboot
        fi
        fork_status_stop
        dt=$(( $(date +%s) - t0 ))
        if [ "$dt" -lt "$FORK_FAST_CRASH_S" ]; then
          strikes=$((strikes + 1))
          echo "the fork: AGNOS update screen path failed quickly (exit $rc, ${dt}s), strike $strikes/$FORK_MAX_STRIKES"
          sleep 2
          continue
        fi
        # ran for a while, then failed (network or flash problem)
        if [ "$major" -ge 20 ]; then
          fork_headless_agnos
        fi
        return 0
      fi
      fork_status_stop
      screen_possible=0
    fi
    # the fork screen is not available on this boot
    if [ "$major" -ge 20 ]; then
      fork_headless_agnos
    fi
    return 0
  done
  fork_headless_agnos
}

function agnos_init {
  # TODO: move this to agnos
  sudo rm -f /data/etc/NetworkManager/system-connections/*.nmmeta

  # set success flag for current boot slot
  sudo abctl --set_success

  # TODO: do this without udev in AGNOS
  # udev does this, but sometimes we startup faster
  sudo chgrp gpu /dev/adsprpc-smd /dev/ion /dev/kgsl-3d0
  sudo chmod 660 /dev/adsprpc-smd /dev/ion /dev/kgsl-3d0
  sudo chmod 0777 /cache

  # Check if AGNOS update is required
  if [ $(< /VERSION) != "$AGNOS_VERSION" ]; then
    AGNOS_PY="$DIR/system/hardware/tici/agnos.py"
    MANIFEST="$DIR/system/hardware/tici/agnos.json"
    fork_status_start "Checking system software..." "the fork 0.9.7 needs AGNOS $AGNOS_VERSION - this device has AGNOS $(cat /VERSION 2> /dev/null)"
    if $AGNOS_PY --verify $MANIFEST; then
      fork_status "Restarting into AGNOS $AGNOS_VERSION..." "AGNOS $AGNOS_VERSION is already on the other system slot" 100
      sleep 2
      fork_status_stop
      fork_reboot
    fi
    fork_status_stop
    fork_agnos_change
    # stock 0.9.7 Qt updater (only reached on AGNOS older than 20 when the fork screen
    # could not draw or failed after running for a while). If the stock 0.9.7 Ubuntu 20.04 Qt
    # binary cannot run on a newer AGNOS (e.g. AGNOS 18.4: missing 20.04 libs or no Weston)
    # or exits without rebooting, never fall through into manager on the wrong AGNOS.
    $DIR/system/hardware/tici/updater $AGNOS_PY $MANIFEST
    updater_rc=$?
    echo "the fork: stock updater exited ($updater_rc) on AGNOS $(cat /VERSION 2> /dev/null)"
    if [ "$updater_rc" -eq 0 ]; then
      sleep 5
      fork_reboot
    fi
    fork_headless_agnos
  fi
}

function launch {
  # Remove orphaned git lock if it exists on boot
  [ -f "$DIR/.git/index.lock" ] && rm -f $DIR/.git/index.lock

  # Check to see if there's a valid overlay-based update available. Conditions
  # are as follows:
  #
  # 1. The BASEDIR init file has to exist, with a newer modtime than anything in
  #    the BASEDIR Git repo. This checks for local development work or the user
  #    switching branches/forks, which should not be overwritten.
  # 2. The FINALIZED consistent file has to exist, indicating there's an update
  #    that completed successfully and synced to disk.

  if [ -f "${BASEDIR}/.overlay_init" ]; then
    find ${BASEDIR}/.git -newer ${BASEDIR}/.overlay_init | grep -q '.' 2> /dev/null
    if [ $? -eq 0 ]; then
      echo "${BASEDIR} has been modified, skipping overlay update installation"
    else
      if [ -f "${STAGING_ROOT}/finalized/.overlay_consistent" ]; then
        if [ ! -d /data/safe_staging/old_openpilot ]; then
          echo "Valid overlay update found, installing"
          LAUNCHER_LOCATION="${BASH_SOURCE[0]}"

          mv $BASEDIR /data/safe_staging/old_openpilot
          mv "${STAGING_ROOT}/finalized" $BASEDIR
          cd $BASEDIR

          echo "Restarting launch script ${LAUNCHER_LOCATION}"
          unset AGNOS_VERSION
          exec "${LAUNCHER_LOCATION}"
        else
          echo "openpilot backup found, not updating"
          # TODO: restore backup? This means the updater didn't start after swapping
        fi
      fi
    fi
  fi

  # handle pythonpath
  ln -sfn $(pwd) /data/pythonpath
  export PYTHONPATH="$PWD"

  # hardware specific init
  if [ -f /AGNOS ]; then
    agnos_init
  fi

  # write tmux scrollback to a file
  tmux capture-pane -pq -S-1000 > /tmp/launch_log

  # start manager
  cd system/manager
  if [ ! -f $DIR/prebuilt ]; then
    ./build.py
  fi
  ./manager.py

  # if broken, keep on screen error
  while true; do sleep 1; done
}

launch
