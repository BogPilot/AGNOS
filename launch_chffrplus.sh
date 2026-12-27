#!/usr/bin/env bash

# Standalone comma 3 (tici) AGNOS rollback branch.
# Installed like any custom fork: comma setup clones this branch to /data/openpilot and
# /data/continue.sh runs ./launch_openpilot.sh, which runs this script.
#
#   1. Refuse to do anything unless the device tree says "tici" (comma 3).
#   2. If /VERSION is not the target AGNOS, flash the official comma manifest to the other A/B slot
#      with rollback/agnos_flash.py (standard library only) and reboot into it.
#   3. If /VERSION already is the target AGNOS, show the "installed" screen. When the user taps
#      "Install my fork", remove /data/continue.sh and reboot: AGNOS then starts comma setup, where
#      Custom Software accepts the fork's installer URL. No SSH needed.
# This branch never builds anything (see the "prebuilt" file) and never starts openpilot.

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null && pwd )"
cd "$DIR" || exit 1

source "$DIR/launch_env.sh"
TARGET="$AGNOS_VERSION"
FLOW="$DIR/rollback/flow.py"
SCREEN="$DIR/rollback/screen.py"
FLASHER="$DIR/rollback/agnos_flash.py"
MANIFEST="$DIR/agnos.json"
LOG="/tmp/agnos_rollback.log"

# Pick a Python that can draw when possible: the AGNOS venv (pyray, AGNOS 12.8+), the pyenv Python
# (PyQt5 on AGNOS 10.1), otherwise plain python3. The flasher itself runs on any Python 3.8+.
pick_python() {
  local p
  for p in /usr/local/venv/bin/python3 /usr/local/pyenv/shims/python3 python3; do
    if command -v "$p" > /dev/null 2>&1; then
      if "$p" -c "import pyray" > /dev/null 2>&1 || "$p" -c "import PyQt5.QtWidgets" > /dev/null 2>&1; then
        echo "$p"
        return 0
      fi
    fi
  done
  echo python3
}
PY="$(pick_python)"

log() {
  echo "agnos-rollback: $*"
}

reboot_now() {
  if [ -n "$ROLLBACK_TEST_REBOOT_FILE" ]; then
    echo reboot >> "$ROLLBACK_TEST_REBOOT_FILE"
    exit 0
  fi
  sync
  while true; do
    sudo reboot
    sleep 10
  done
}

hold() {
  # stay here without spinning; never fall through into anything else
  if [ -n "$ROLLBACK_TEST_REBOOT_FILE" ]; then
    echo hold >> "$ROLLBACK_TEST_REBOOT_FILE"
    exit 0
  fi
  while true; do sleep 3600; done
}

handoff_to_setup() {
  log "returning to comma setup on the next boot"
  if python3 "$FLOW" handoff; then
    reboot_now
  fi
  log "could not remove /data/continue.sh"
}

AGNOS_MARKER="${ROLLBACK_AGNOS_MARKER:-/AGNOS}"
if [ -f "$AGNOS_MARKER" ]; then
  sudo abctl --set_success
fi

ACTION="$(python3 "$FLOW" action "$TARGET")"
DEVICE="$(python3 "$FLOW" device)"
CURRENT="$(python3 "$FLOW" version)"
log "device=$DEVICE AGNOS=$CURRENT target=$TARGET action=$ACTION python=$PY"

case "$ACTION" in
  blocked)
    "$PY" "$SCREEN" blocked --target "$TARGET" --device "$DEVICE"
    rc=$?
    if [ "$rc" -eq 10 ]; then
      handoff_to_setup
    fi
    log "not comma 3 (tici): nothing was changed"
    hold
    ;;

  ready)
    while true; do
      "$PY" "$SCREEN" ready --target "$TARGET"
      rc=$?
      case "$rc" in
        10) handoff_to_setup; hold ;;
        11) reboot_now ;;
        *)
          # No screen could be shown. Fall back to a plain tap: the next tap on the touchscreen
          # returns to comma setup. Without touch devices, keep this branch and wait.
          log "AGNOS $TARGET installed. Tap the screen to return to comma setup."
          if python3 "$FLOW" wait-tap; then
            handoff_to_setup
          fi
          hold
          ;;
      esac
    done
    ;;

  flash)
    if [ ! -f "$AGNOS_MARKER" ]; then
      log "not running on AGNOS, refusing to flash"
      hold
    fi
    if ! python3 "$FLASHER" --check "$MANIFEST"; then
      log "manifest check failed, refusing to flash"
      hold
    fi
    ATTEMPT=0
    while true; do
      ATTEMPT=$((ATTEMPT + 1))
      : > "$LOG"
      # If the other slot already holds the target AGNOS, just switch to it.
      if sudo python3 "$FLASHER" --verify "$MANIFEST" >> "$LOG" 2>&1; then
        log "target AGNOS already on the other slot, rebooting"
        reboot_now
      fi
      sudo python3 "$FLASHER" --swap "$MANIFEST" >> "$LOG" 2>&1 &
      FLASH_PID=$!
      "$PY" "$SCREEN" progress --manifest "$MANIFEST" --log "$LOG" --target "$TARGET" --pid "$FLASH_PID" &
      SCREEN_PID=$!
      wait "$FLASH_PID"
      rc=$?
      kill "$SCREEN_PID" > /dev/null 2>&1
      wait "$SCREEN_PID" 2> /dev/null
      cat "$LOG"
      if [ "$rc" -eq 0 ]; then
        log "AGNOS $TARGET written and boot slot switched, rebooting"
        sleep 2
        reboot_now
      fi
      log "flash attempt $ATTEMPT failed (exit $rc), retrying in 15 s"
      sleep 15
    done
    ;;

  *)
    log "unexpected state '$ACTION'"
    hold
    ;;
esac
