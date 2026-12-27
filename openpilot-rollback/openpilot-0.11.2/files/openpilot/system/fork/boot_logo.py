#!/usr/bin/env python3
"""Install a custom AGNOS boot background (boot splash shown by AGNOS before the openpilot UI starts).

On AGNOS 19.x, magic.py shows /usr/comma/bg.png before the openpilot UI starts. /usr/comma/bg.jpg is
the older Weston splash path and is kept in sync for older AGNOS. This is a userspace file write on
the AGNOS root filesystem (system partition remounted read-write only for the copy), not a
splash-partition flash. The bootloader splash partition is never touched.

Device types: AGNOS ships one 2160x1080 /usr/comma/bg.png for every device and magic.py scales it to
the panel width, so the comma 4 (mici, 536x240 panel) shows the same image scaled down. bg.png is
written for tici, tizi and mici; the old bg.jpg Weston splash only for tici and tizi.
Unknown device types are skipped.

Images next to this repo's assets (place them in openpilot/selfdrive/assets/images/):
  boot_bg_2160x1080.png           landscape 2160x1080, written to /usr/comma/bg.png
  boot_bg_portrait_1080x2160.png  portrait 1080x2160, written to /usr/comma/bg.jpg

The installer runs `python3 openpilot/system/fork/boot_logo.py install` right after install so the
image shows on the first boot. Off-device runs, including unit tests, are a no-op. Failures are
logged and never block the install. The root filesystem is remounted read-write only for the copy,
then restored to its previous options.

Unlike a pinned-hash build, the expected hash is the hash of the packaged image itself, so you can
swap in your own artwork without updating a hash constant.
"""
from __future__ import annotations

import hashlib
import logging
import subprocess
import sys
from pathlib import Path

log = logging.getLogger("boot_logo")

BG_PNG_TARGET = Path("/usr/comma/bg.png")
BG_JPG_TARGET = Path("/usr/comma/bg.jpg")
ROOT_MOUNT = Path("/")
DEVICE_MODEL_PATH = Path("/sys/firmware/devicetree/base/model")
OLD_SPLASH_DEVICES = ("tici", "tizi")
BG_PNG_DEVICES = ("tici", "tizi", "mici")
ASSETS = Path(__file__).resolve().parents[2] / "selfdrive" / "assets" / "images"
BG_PNG_NAME = "boot_bg_2160x1080.png"
BG_JPG_NAME = "boot_bg_portrait_1080x2160.png"


def device_type(model_path: Path = DEVICE_MODEL_PATH) -> str | None:
  """Device codename from the devicetree model ("comma tizi" -> "tizi")."""
  try:
    model = model_path.read_bytes().decode(errors="ignore").strip("\x00").strip()
  except OSError:
    return None
  return model.split("comma ")[-1] if model else None


def sha256_file(path: Path) -> str:
  digest = hashlib.sha256()
  with path.open("rb") as handle:
    for chunk in iter(lambda: handle.read(1 << 16), b""):
      digest.update(chunk)
  return digest.hexdigest()


def on_device() -> bool:
  if "pytest" in sys.modules:
    return False
  if not (BG_PNG_TARGET.is_file() or BG_JPG_TARGET.is_file()):
    return False
  return Path("/AGNOS").is_file()


def _sudo(args: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
  return subprocess.run(["sudo", *args], check=False, capture_output=True, text=True, timeout=timeout)


def mount_options() -> str | None:
  try:
    result = subprocess.run(["findmnt", "-n", "-o", "OPTIONS", str(ROOT_MOUNT)],
                            check=False, capture_output=True, text=True, timeout=5)
    if result.returncode != 0:
      return None
    return result.stdout.strip() or None
  except Exception:
    log.exception("failed to read root mount options")
    return None


def remount(options: str) -> bool:
  result = _sudo(["mount", "-o", f"remount,{options}", str(ROOT_MOUNT)])
  if result.returncode != 0:
    log.error("remount %s failed: %s", options, (result.stderr or result.stdout).strip())
    return False
  return True


def _fsync_path(path: Path) -> None:
  result = _sudo(["python3", "-c",
                  "import os, sys; fd = os.open(sys.argv[1], os.O_RDONLY); os.fsync(fd); os.close(fd)",
                  str(path)])
  if result.returncode != 0:
    _sudo(["sync"])


def copy_atomic(source: Path, target: Path) -> None:
  tmp = target.with_name(target.name + ".tmp")
  try:
    result = _sudo(["cp", "--", str(source), str(tmp)])
    if result.returncode != 0:
      raise RuntimeError((result.stderr or result.stdout or "copy failed").strip())
    _sudo(["chmod", "644", str(tmp)])
    _fsync_path(tmp)
    result = _sudo(["mv", "-f", "--", str(tmp), str(target)])
    if result.returncode != 0:
      raise RuntimeError((result.stderr or result.stdout or "replace failed").strip())
    _fsync_path(target)
    _fsync_path(target.parent)
  finally:
    _sudo(["rm", "-f", "--", str(tmp)])


def replace(source: Path, target: Path) -> str:
  if not target.exists():
    return "skipped-absent-target"
  if not source.is_file():
    return "skipped-missing-source"
  expected = sha256_file(source)
  try:
    if sha256_file(target) == expected:
      return "already-current"
  except OSError:
    log.exception("failed to hash current boot background; will try to replace")

  previous = mount_options()
  if not previous:
    log.error("refusing to replace %s without current root mount options", target)
    return "failed"
  was_readonly = "ro" in {p.strip() for p in previous.split(",")}
  if was_readonly and not remount("rw"):
    return "failed"

  written = False
  restore_failed = False
  try:
    copy_atomic(source, target)
    if sha256_file(target) != expected:
      raise RuntimeError("boot background hash mismatch after copy")
    written = True
  except Exception:
    log.exception("failed to write %s", target)
  finally:
    if was_readonly and not remount(previous):
      restore_failed = True
      log.error("failed to restore root mount options %s; root may still be read-write", previous)
  if restore_failed:
    return "installed-remount-restore-failed" if written else "failed"
  return "installed" if written else "failed"


def install(target: Path, source: Path, devices: tuple[str, ...]) -> str:
  try:
    if not on_device():
      return "skipped-off-device"
    dev = device_type()
    if dev not in devices:
      return f"skipped-device-{dev or 'unknown'}"
    return replace(source, target)
  except Exception:
    log.exception("boot background install failed")
    return "failed"


def main(argv: list[str] | None = None) -> int:
  """`boot_logo.py install`. Prints the result per file and never fails the caller."""
  args = sys.argv[1:] if argv is None else argv
  if args and args[0] != "install":
    print("usage: boot_logo.py install")
    return 2
  results = {
    "bg.png": install(BG_PNG_TARGET, ASSETS / BG_PNG_NAME, BG_PNG_DEVICES),
    "bg.jpg": install(BG_JPG_TARGET, ASSETS / BG_JPG_NAME, OLD_SPLASH_DEVICES),
  }
  print(f"device={device_type() or 'unknown'} " + " ".join(f"{k}={v}" for k, v in results.items()))
  return 0


if __name__ == "__main__":
  logging.basicConfig(level=logging.INFO)
  sys.exit(main())
