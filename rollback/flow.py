#!/usr/bin/env python3
"""Decision helper for the comma 3 AGNOS rollback launcher (standard library only).

  flow.py device            print the device type from the device tree (tici, tizi, mici, ...)
  flow.py version           print /VERSION without whitespace
  flow.py action TARGET     print one of: blocked, flash, ready
  flow.py handoff           remove /data/continue.sh so the next boot starts comma setup

The device type is read the same way openpilot reads it: the device-tree model string
("/sys/firmware/devicetree/base/model", e.g. "comma tici"), with "/proc/device-tree/model" as a
fallback. Only the exact type "tici" (comma 3) is allowed to flash.
"""
import os
import sys
import time

# The environment overrides exist only for the off-device tests.
MODEL_FILES = (os.environ.get("ROLLBACK_MODEL_FILE", "/sys/firmware/devicetree/base/model"), "/proc/device-tree/model")
VERSION_FILE = os.environ.get("ROLLBACK_VERSION_FILE", "/VERSION")
CONTINUE_FILE = os.environ.get("ROLLBACK_CONTINUE_FILE", "/data/continue.sh")


def device_type(paths=MODEL_FILES):
  for p in paths:
    try:
      with open(p, "rb") as f:
        model = f.read().decode("utf-8", "replace").strip("\x00").strip()
    except OSError:
      continue
    if model:
      return model.split("comma ")[-1].strip().lower()
  return ""


def current_version(path=VERSION_FILE):
  try:
    with open(path) as f:
      return f.read().strip()
  except OSError:
    return ""


def action(target, dev=None, ver=None):
  dev = device_type() if dev is None else dev
  ver = current_version() if ver is None else ver
  if dev != "tici":
    return "blocked"
  if ver == target:
    return "ready"
  return "flash"


def handoff(path=CONTINUE_FILE):
  try:
    os.remove(path)
  except FileNotFoundError:
    pass
  try:
    fd = os.open(os.path.dirname(path) or ".", os.O_RDONLY)
    os.fsync(fd)
    os.close(fd)
  except OSError:
    pass
  return not os.path.exists(path)


def wait_for_tap(dev_dir="/dev/input", timeout=None):
  """Block until the touchscreen is tapped (fallback when no screen toolkit can draw)."""
  import glob
  import select
  import struct
  fds = []
  for p in sorted(glob.glob(os.path.join(dev_dir, "event*"))):
    try:
      fds.append(os.open(p, os.O_RDONLY | os.O_NONBLOCK))
    except OSError:
      pass
  if not fds:
    return False
  size = struct.calcsize("llHHi")
  deadline = None if timeout is None else time.time() + timeout
  try:
    while deadline is None or time.time() < deadline:
      ready, _, _ = select.select(fds, [], [], 1.0)
      for fd in ready:
        try:
          data = os.read(fd, size * 64)
        except OSError:
          continue
        for off in range(0, len(data) - size + 1, size):
          _, _, etype, code, value = struct.unpack("llHHi", data[off:off + size])
          if etype == 1 and code == 0x14A and value == 0:  # EV_KEY, BTN_TOUCH, release
            return True
          if etype == 3 and code == 0x39 and value < 0:  # ABS_MT_TRACKING_ID, lift
            return True
    return False
  finally:
    for fd in fds:
      os.close(fd)


def main(argv):
  if len(argv) >= 2 and argv[1] == "device":
    print(device_type())
    return 0
  if len(argv) >= 2 and argv[1] == "version":
    print(current_version())
    return 0
  if len(argv) >= 3 and argv[1] == "action":
    print(action(argv[2]))
    return 0
  if len(argv) >= 2 and argv[1] == "wait-tap":
    return 0 if wait_for_tap() else 1
  if len(argv) >= 2 and argv[1] == "handoff":
    return 0 if handoff() else 1
  print(__doc__)
  return 2


if __name__ == "__main__":
  sys.exit(main(sys.argv))
