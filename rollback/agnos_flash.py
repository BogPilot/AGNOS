#!/usr/bin/env python3
"""Pure standard-library AGNOS flasher for comma 3 (tici).

Same partition logic as comma's own agnos.py (download the .xz image, decompress, unsparse when the
manifest says sparse, check both hashes, write the inactive A/B slot, then switch the boot slot with
abctl), but it imports only the Python standard library, so it runs on every AGNOS release from 10.1
(Python 3.8) to 20.x and newer without requests, casync, cereal or any compiled openpilot module.

usage:
  agnos_flash.py --verify MANIFEST   exit 0 and switch the boot slot if the other slot already holds
                                     this manifest; exit 1 otherwise
  agnos_flash.py --swap MANIFEST     flash the other slot if needed, verify it, switch the boot slot
  agnos_flash.py --check MANIFEST    check the manifest format only, touch nothing
  add --dry-run to --swap/--verify to print the planned actions without writing anything

Output lines the progress screen reads:
  Downloading and writing <partition>
  Installing <partition>: <percent>
  Already flashed <partition>
  Failed to download <partition>, retrying (<n>)
  Verification succeeded. Swapping to slot <n>

Test hooks (never set on a device): AGNOS_PART_DIR replaces /dev/disk/by-partlabel with a directory of
files, AGNOS_ABCTL replaces the abctl command.
"""
import argparse
import hashlib
import json
import lzma
import os
import re
import shlex
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request

SPARSE_MAGIC = 0xED26FF3A
SPARSE_CHUNK_FMT = struct.Struct("<H2xI4x")
PART_DIR = os.environ.get("AGNOS_PART_DIR", "/dev/disk/by-partlabel")
ABCTL = os.environ.get("AGNOS_ABCTL", "abctl")
ALLOWED_HOSTS = ("commadist.azureedge.net", "agnos.comma.ai")
HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
RETRIES = 10
RETRY_PAUSE_S = 10


class DownloadError(Exception):
  pass


class StreamingDecompressor:
  """Streams a URL and yields the decompressed bytes (or the raw bytes when it is not .xz)."""

  def __init__(self, url):
    self.buf = b""
    self.eof = False
    self.sha256 = hashlib.sha256()
    self.compressed = url.endswith(".xz")
    self.decompressor = lzma.LZMADecompressor(format=lzma.FORMAT_AUTO) if self.compressed else None
    try:
      req = urllib.request.Request(url, headers={"Accept-Encoding": "identity"})
      self.resp = urllib.request.urlopen(req, timeout=60)
    except (urllib.error.URLError, OSError) as e:
      raise DownloadError(str(e))

  def _next_input(self):
    try:
      return self.resp.read(1024 * 1024)
    except (urllib.error.URLError, OSError) as e:
      raise DownloadError(str(e))

  def read(self, length):
    while len(self.buf) < length and not self.eof:
      if self.decompressor is None:
        chunk = self._next_input()
        if not chunk:
          self.eof = True
          break
        self.buf += chunk
        continue
      if self.decompressor.eof:
        self.eof = True
        break
      data = self._next_input() if self.decompressor.needs_input else b""
      if not data and self.decompressor.needs_input:
        # input ended
        try:
          self.buf += self.decompressor.decompress(b"", max_length=length)
        except lzma.LZMAError as e:
          raise Exception("corrupt xz stream: %s" % e)
        self.eof = True
        break
      try:
        self.buf += self.decompressor.decompress(data, max_length=length - len(self.buf))
      except lzma.LZMAError as e:
        raise Exception("corrupt xz stream: %s" % e)
    result = self.buf[:length]
    self.buf = self.buf[length:]
    self.sha256.update(result)
    return result

  def close(self):
    try:
      self.resp.close()
    except Exception:
      pass


def unsparsify(f):
  # https://source.android.com/docs/core/architecture/bootloader/images#sparse-format
  magic = struct.unpack("<I", f.read(4))[0]
  if magic != SPARSE_MAGIC:
    raise Exception("not an Android sparse image")
  major, minor = struct.unpack("<HH", f.read(4))
  if (major, minor) != (1, 0):
    raise Exception("unsupported sparse version")
  f.read(2)  # file header size
  f.read(2)  # chunk header size
  block_sz = struct.unpack("<I", f.read(4))[0]
  f.read(4)  # total blocks
  num_chunks = struct.unpack("<I", f.read(4))[0]
  f.read(4)  # crc
  for _ in range(num_chunks):
    chunk_type, out_blocks = SPARSE_CHUNK_FMT.unpack(f.read(12))
    if chunk_type == 0xCAC1:  # raw
      left = out_blocks * block_sz
      while left > 0:
        piece = f.read(min(left, 4 * 1024 * 1024))
        if not piece:
          raise Exception("truncated sparse image")
        left -= len(piece)
        yield piece
    elif chunk_type == 0xCAC2:  # fill
      filler = f.read(4) * (block_sz // 4)
      for _ in range(out_blocks):
        yield filler
    elif chunk_type == 0xCAC3:  # don't care: leave the blocks as they are
      yield b"\x00" * 0
      # advance the output position without writing
      yield ("skip", out_blocks * block_sz)
    else:
      raise Exception("unhandled sparse chunk type 0x%x" % chunk_type)


def plain_chunks(f):
  while True:
    chunk = f.read(1024 * 1024)
    if not chunk:
      return
    yield chunk


def abctl(*args):
  cmd = shlex.split(ABCTL) + list(args)
  try:
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
  except Exception as e:
    return 1, str(e)
  return p.returncode, p.stdout.decode("utf-8", "replace")


def get_target_slot_number():
  rc, out = abctl("--boot_slot")
  slot = out.strip()
  if slot not in ("_a", "_b"):
    raise Exception("cannot read the current boot slot from abctl: %r" % slot)
  return 1 if slot == "_a" else 0


def slot_suffix(n):
  return "_a" if n == 0 else "_b"


def partition_path(slot, part):
  path = os.path.join(PART_DIR, part["name"])
  if part.get("has_ab", True):
    path += slot_suffix(slot)
  return path


def get_raw_hash(path, size):
  h = hashlib.sha256()
  pos = 0
  with open(path, "rb") as f:
    while pos < size:
      b = f.read(min(1024 * 1024, size - pos))
      if not b:
        break
      h.update(b)
      pos += len(b)
  return h.hexdigest().lower()


def verify_partition(slot, part):
  path = partition_path(slot, part)
  size = part["size"]
  want = part["hash_raw"].lower()
  try:
    if part["full_check"]:
      return get_raw_hash(path, size) == want
    with open(path, "rb") as f:
      f.seek(size)
      return f.read(64) == want.encode()
  except OSError as e:
    print("cannot read %s: %s" % (path, e), flush=True)
    return False


def clear_partition_hash(slot, part):
  with open(partition_path(slot, part), "r+b") as f:
    f.seek(part["size"])
    f.write(b"\x00" * 64)
  os.sync()


def write_partition(slot, part):
  path = partition_path(slot, part)
  dl = StreamingDecompressor(part["url"])
  try:
    raw = hashlib.sha256()
    written = 0
    last_p = -1
    with open(path, "r+b") as out:
      chunks = unsparsify(dl) if part["sparse"] else plain_chunks(dl)
      for chunk in chunks:
        if isinstance(chunk, tuple):  # sparse "don't care"
          out.seek(chunk[1], 1)
          written += chunk[1]
          continue
        raw.update(chunk)
        out.write(chunk)
        written += len(chunk)
        p = int(written / part["size"] * 100)
        if p != last_p:
          last_p = p
          print("Installing %s: %d" % (part["name"], min(p, 100)), flush=True)
      if part["sparse"]:
        # unsparsify does not hash skipped blocks; hash what landed on the partition instead
        out.flush()
    if written != part["size"]:
      raise Exception("Uncompressed size mismatch for %s: %d != %d" % (part["name"], written, part["size"]))
    if part["sparse"]:
      got = get_raw_hash(path, part["size"])
    else:
      got = raw.hexdigest().lower()
    if got != part["hash_raw"].lower():
      raise Exception("Raw hash mismatch for %s: %s" % (part["name"], got))
    if dl.sha256.hexdigest().lower() != part["hash"].lower():
      raise Exception("Downloaded image hash mismatch for %s" % part["name"])
    os.sync()
  finally:
    dl.close()


def flash_partition(slot, part):
  if verify_partition(slot, part):
    print("Already flashed %s" % part["name"], flush=True)
    return
  print("Downloading and writing %s" % part["name"], flush=True)
  if not part["full_check"]:
    clear_partition_hash(slot, part)
  write_partition(slot, part)
  if not part["full_check"]:
    with open(partition_path(slot, part), "r+b") as out:
      out.seek(part["size"])
      out.write(part["hash_raw"].lower().encode())
    os.sync()


def flash_all(manifest, slot):
  abctl("--set_unbootable", str(slot))
  for part in manifest:
    for attempt in range(RETRIES):
      try:
        flash_partition(slot, part)
        break
      except DownloadError as e:
        print("Failed to download %s, retrying (%d): %s" % (part["name"], attempt, e), flush=True)
        time.sleep(RETRY_PAUSE_S)
    else:
      raise Exception("Maximum retries exceeded for %s" % part["name"])
  print("AGNOS ready on slot %d" % slot, flush=True)


def verify_all(manifest, slot):
  return all([verify_partition(slot, p) for p in manifest])


def swap(manifest, slot):
  for part in manifest:
    if not part.get("full_check", False):
      clear_partition_hash(slot, part)
  for _ in range(20):
    rc, out = abctl("--set_active", str(slot))
    if "No such file or directory" not in out and "lun as boot lun" in out:
      print("Swap successful", flush=True)
      return
    print("Swap failed: %s" % out.strip(), flush=True)
    time.sleep(1)
  raise Exception("could not switch the boot slot")


def check_manifest(manifest):
  """Return a list of problems with the manifest (empty when it is well formed)."""
  problems = []
  if not isinstance(manifest, list) or not manifest:
    return ["manifest is not a non-empty list"]
  names = set()
  for i, p in enumerate(manifest):
    where = "entry %d" % i
    if not isinstance(p, dict):
      problems.append(where + " is not an object")
      continue
    name = p.get("name")
    where = "partition %s" % name
    if not isinstance(name, str) or not re.match(r"^[a-z0-9_]+$", name):
      problems.append(where + ": bad name")
    if name in names:
      problems.append(where + ": duplicate")
    names.add(name)
    for key in ("hash", "hash_raw"):
      if not isinstance(p.get(key), str) or not HEX64.match(p.get(key, "")):
        problems.append(where + ": %s is not a sha256 hex digest" % key)
    if not isinstance(p.get("size"), int) or p.get("size", 0) <= 0:
      problems.append(where + ": size is not a positive integer")
    for key in ("sparse", "full_check", "has_ab"):
      if not isinstance(p.get(key), bool):
        problems.append(where + ": %s is not true/false" % key)
    url = p.get("url", "")
    m = re.match(r"^https://([^/]+)/", url) if isinstance(url, str) else None
    if not m or m.group(1) not in ALLOWED_HOSTS:
      problems.append(where + ": url is not on comma's official AGNOS download host")
    if "alt" in p:
      a = p["alt"].get("url", "") if isinstance(p["alt"], dict) else ""
      m = re.match(r"^https://([^/]+)/", a)
      if not m or m.group(1) not in ALLOWED_HOSTS:
        problems.append(where + ": alt url is not on comma's official AGNOS download host")
  if "boot" not in names or "system" not in names:
    problems.append("manifest has no boot or no system partition")
  return problems


def main(argv=None):
  ap = argparse.ArgumentParser(description="Flash and verify an AGNOS manifest (standard library only)")
  ap.add_argument("--verify", action="store_true")
  ap.add_argument("--swap", action="store_true")
  ap.add_argument("--check", action="store_true")
  ap.add_argument("--dry-run", action="store_true")
  ap.add_argument("manifest")
  args = ap.parse_args(argv)

  with open(args.manifest) as f:
    manifest = json.load(f)
  problems = check_manifest(manifest)
  if problems:
    for p in problems:
      print("manifest problem: " + p, flush=True)
    return 2
  if args.check:
    print("manifest ok: %d partitions: %s" % (len(manifest), ", ".join(p["name"] for p in manifest)), flush=True)
    return 0

  slot = get_target_slot_number()
  print("Target slot %d" % slot, flush=True)
  if args.dry_run:
    ok = verify_all(manifest, slot)
    print("dry run: other slot %s this manifest; nothing written" % ("already holds" if ok else "does not hold"), flush=True)
    return 0 if ok else 1

  if args.verify:
    if verify_all(manifest, slot):
      swap(manifest, slot)
      return 0
    return 1
  if args.swap:
    while not verify_all(manifest, slot):
      print("Verification failed. Flashing AGNOS", flush=True)
      flash_all(manifest, slot)
    print("Verification succeeded. Swapping to slot %d" % slot, flush=True)
    swap(manifest, slot)
    return 0
  flash_all(manifest, slot)
  return 0


if __name__ == "__main__":
  try:
    sys.exit(main())
  except Exception as e:
    print("AGNOS flash failed: %s" % e, flush=True)
    sys.exit(1)
