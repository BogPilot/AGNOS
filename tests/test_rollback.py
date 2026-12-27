#!/usr/bin/env python3
"""Unit tests for the comma 3 AGNOS rollback branch. Run from the branch root:

    python3 -m unittest discover -s tests -v
"""
import hashlib
import json
import lzma
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rollback"))
import agnos_flash  # noqa: E402
import flow  # noqa: E402
import screen  # noqa: E402

with open(os.path.join(ROOT, "launch_env.sh")) as _f:
  TARGET = re.search(r'AGNOS_VERSION="([^"]+)"', _f.read()).group(1)


def sparse_image(raw, block=4096, fill_blocks=0):
  """Build an Android sparse image: raw chunks, optionally one fill chunk of zeros."""
  assert len(raw) % block == 0
  blocks = len(raw) // block
  chunks = [(0xCAC1, blocks, raw)]
  if fill_blocks:
    chunks.append((0xCAC2, fill_blocks, b"\x00\x00\x00\x00"))
  total = blocks + fill_blocks
  out = struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, block, total, len(chunks), 0)
  for ctype, n, data in chunks:
    out += struct.pack("<HHII", ctype, 0, n, 12 + len(data)) + data
  return out, total * block


class TestHardwareGuard(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp()

  def tearDown(self):
    shutil.rmtree(self.tmp)

  def model(self, text):
    p = os.path.join(self.tmp, "model")
    with open(p, "wb") as f:
      f.write(text)
    return (p, os.path.join(self.tmp, "missing"))

  def test_device_types(self):
    self.assertEqual(flow.device_type(self.model(b"comma tici\x00")), "tici")
    self.assertEqual(flow.device_type(self.model(b"comma tizi\x00")), "tizi")
    self.assertEqual(flow.device_type(self.model(b"comma mici\x00")), "mici")
    self.assertEqual(flow.device_type((os.path.join(self.tmp, "nope"),)), "")

  def test_only_tici_may_flash(self):
    self.assertEqual(flow.action(TARGET, dev="tici", ver="19.9"), "flash")
    for dev in ("tizi", "mici", "", "tici2"):
      self.assertEqual(flow.action(TARGET, dev=dev, ver="19.9"), "blocked", dev)
      self.assertEqual(flow.action(TARGET, dev=dev, ver=TARGET), "blocked", dev)

  def test_versions(self):
    for v in ("9.6", "10.1", "12.8", "13.1", "14.0", "14.3", "16", "18.4", "19.9", "20.8", ""):
      want = "ready" if v == TARGET else "flash"
      self.assertEqual(flow.action(TARGET, dev="tici", ver=v), want, v)

  def test_version_file_parsing(self):
    p = os.path.join(self.tmp, "VERSION")
    with open(p, "w") as f:
      f.write(TARGET + "\n")
    self.assertEqual(flow.current_version(p), TARGET)
    self.assertEqual(flow.current_version(os.path.join(self.tmp, "none")), "")

  def test_handoff_removes_continue(self):
    p = os.path.join(self.tmp, "continue.sh")
    with open(p, "w") as f:
      f.write("x")
    self.assertTrue(flow.handoff(p))
    self.assertFalse(os.path.exists(p))
    self.assertTrue(flow.handoff(p))  # already gone: still fine


class TestManifest(unittest.TestCase):
  def setUp(self):
    with open(os.path.join(ROOT, "agnos.json")) as f:
      self.m = json.load(f)

  def test_schema(self):
    self.assertEqual(agnos_flash.check_manifest(self.m), [])
    names = [p["name"] for p in self.m]
    for n in ("boot", "system", "abl", "xbl", "xbl_config", "devcfg", "aop"):
      self.assertIn(n, names)
    for p in self.m:
      self.assertTrue(p["url"].startswith("https://commadist.azureedge.net/agnosupdate/"))
      self.assertTrue(p["has_ab"])
    system = [p for p in self.m if p["name"] == "system"][0]
    self.assertTrue(system["sparse"])
    self.assertFalse(system["full_check"])

  def test_bad_manifest_rejected(self):
    bad = json.loads(json.dumps(self.m))
    bad[0]["url"] = "https://example.com/boot.img.xz"
    self.assertTrue(agnos_flash.check_manifest(bad))
    bad = json.loads(json.dumps(self.m))
    bad[1]["hash_raw"] = "xyz"
    self.assertTrue(agnos_flash.check_manifest(bad))

  def test_check_cli(self):
    r = subprocess.run([sys.executable, os.path.join(ROOT, "rollback", "agnos_flash.py"), "--check",
                        os.path.join(ROOT, "agnos.json")], capture_output=True, text=True)
    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
    self.assertIn("manifest ok", r.stdout)

  @unittest.skipUnless(os.environ.get("ROLLBACK_LIVE_URLS") == "1", "set ROLLBACK_LIVE_URLS=1 to check the download URLs")
  def test_live_urls(self):
    import urllib.request
    for p in self.m:
      urls = [p["url"]] + ([p["alt"]["url"]] if "alt" in p else [])
      for u in urls:
        req = urllib.request.Request(u, method="HEAD")
        with urllib.request.urlopen(req, timeout=60) as r:
          self.assertEqual(r.status, 200, u)


class TestFlasherMock(unittest.TestCase):
  """Flash a synthetic manifest into plain files standing in for the A/B partitions."""

  def setUp(self):
    self.tmp = tempfile.mkdtemp()
    self.parts = os.path.join(self.tmp, "parts")
    os.makedirs(self.parts)
    self.srv = os.path.join(self.tmp, "srv")
    os.makedirs(self.srv)
    self.abctl = os.path.join(self.tmp, "abctl")
    with open(self.abctl, "w") as f:
      f.write("#!/bin/bash\ncase \"$1\" in\n --boot_slot) echo _a ;;\n"
              " --set_active) echo \"Setting lun as boot lun $2\" ;;\n *) echo ok ;;\nesac\n")
    os.chmod(self.abctl, 0o755)
    boot = bytes(range(256)) * 1024  # 256 KiB
    raw_system = (b"S" * 4096) * 300 + (b"\x00" * 4096) * 20
    sparse, _ = sparse_image(raw_system)
    self.manifest = []
    for name, payload, raw, sparse_flag, full in (
        ("boot", lzma.compress(boot), boot, False, True),
        ("system", lzma.compress(sparse), raw_system, True, False)):
      fn = name + ".img.xz"
      with open(os.path.join(self.srv, fn), "wb") as f:
        f.write(payload)
      size = len(raw)
      self.manifest.append({
        "name": name, "url": "file://" + os.path.join(self.srv, fn),
        "hash": hashlib.sha256(lzma.decompress(payload)).hexdigest(),
        "hash_raw": hashlib.sha256(raw).hexdigest(),
        "size": size, "sparse": sparse_flag, "full_check": full, "has_ab": True})
      for suf in ("_a", "_b"):
        with open(os.path.join(self.parts, name + suf), "wb") as f:
          f.truncate(size + 4096)
    self.mpath = os.path.join(self.tmp, "agnos.json")
    with open(self.mpath, "w") as f:
      json.dump(self.manifest, f)
    self.env = dict(os.environ, AGNOS_PART_DIR=self.parts, AGNOS_ABCTL=self.abctl)

  def tearDown(self):
    shutil.rmtree(self.tmp)

  def run_flash(self, *args):
    return subprocess.run([sys.executable, os.path.join(ROOT, "rollback", "agnos_flash.py")] + list(args) + [self.mpath],
                          capture_output=True, text=True, env=self.env)

  def test_swap_writes_inactive_slot_only(self):
    # the synthetic manifest uses file:// URLs, so bypass the host check by calling functions directly
    agnos_flash.PART_DIR = self.parts
    agnos_flash.ABCTL = self.abctl
    slot = agnos_flash.get_target_slot_number()
    self.assertEqual(slot, 1)
    agnos_flash.flash_all(self.manifest, slot)
    self.assertTrue(agnos_flash.verify_all(self.manifest, slot))
    with open(os.path.join(self.parts, "boot_a"), "rb") as f:
      self.assertEqual(f.read(16), b"\x00" * 16)
    system = self.manifest[1]
    with open(os.path.join(self.parts, "system_b"), "rb") as f:
      f.seek(system["size"])
      self.assertEqual(f.read(64), system["hash_raw"].encode())
    agnos_flash.swap(self.manifest, slot)

  def test_corrupt_download_is_rejected(self):
    agnos_flash.PART_DIR = self.parts
    bad = dict(self.manifest[0], hash_raw="0" * 64)
    with self.assertRaises(Exception):
      agnos_flash.write_partition(1, bad)

  def test_dry_run_writes_nothing(self):
    before = {}
    for n in os.listdir(self.parts):
      with open(os.path.join(self.parts, n), "rb") as f:
        before[n] = hashlib.sha256(f.read()).hexdigest()
    agnos_flash.PART_DIR = self.parts
    r = self.run_flash("--swap", "--dry-run")
    # file:// URLs are rejected by the manifest host check before anything is read
    self.assertEqual(r.returncode, 2)
    for n in os.listdir(self.parts):
      with open(os.path.join(self.parts, n), "rb") as f:
        self.assertEqual(hashlib.sha256(f.read()).hexdigest(), before[n])


class TestProgressParsing(unittest.TestCase):
  def test_progress(self):
    p = screen.Progress(os.path.join(ROOT, "agnos.json"), TARGET)
    self.assertEqual(p.percent, 0)
    p.feed("Downloading and writing boot")
    self.assertIn("boot", p.detail)
    p.feed("Installing system: 50")
    self.assertGreater(p.percent, 0)
    p.feed("Verification succeeded. Swapping to slot 1")
    self.assertEqual(p.percent, 100)
    self.assertIn(TARGET, p.title)

  def test_pages(self):
    ready = screen.page_for("ready", TARGET)
    self.assertIn("AGNOS %s installed" % TARGET, ready["title"])
    self.assertIn(10, [b[1] for b in ready["buttons"]])
    blocked = screen.page_for("blocked", TARGET, "tizi")
    self.assertIn("comma 3 (tici) hardware only", blocked["title"])


class TestLauncher(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp()
    self.bin = os.path.join(self.tmp, "bin")
    os.makedirs(self.bin)
    self.calls = os.path.join(self.tmp, "flash_calls")
    # fake sudo: record and run the command without root
    with open(os.path.join(self.bin, "sudo"), "w") as f:
      f.write("#!/bin/bash\nexec \"$@\"\n")
    with open(os.path.join(self.bin, "abctl"), "w") as f:
      f.write("#!/bin/bash\necho _a\n")
    os.chmod(os.path.join(self.bin, "sudo"), 0o755)
    os.chmod(os.path.join(self.bin, "abctl"), 0o755)
    self.marker = os.path.join(self.tmp, "AGNOS")
    open(self.marker, "w").close()

  def tearDown(self):
    shutil.rmtree(self.tmp)

  def run_launcher(self, model, version, screen_rc=12):
    mf = os.path.join(self.tmp, "model")
    with open(mf, "wb") as f:
      f.write(model)
    vf = os.path.join(self.tmp, "VERSION")
    with open(vf, "w") as f:
      f.write(version + "\n")
    cont = os.path.join(self.tmp, "continue.sh")
    with open(cont, "w") as f:
      f.write("#!/bin/sh\n")
    reboot = os.path.join(self.tmp, "reboot")
    if os.path.exists(reboot):
      os.remove(reboot)
    # stub the flasher and the screen through copies of the branch
    work = os.path.join(self.tmp, "tree")
    if os.path.exists(work):
      shutil.rmtree(work)
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns("__pycache__", ".git"))
    with open(os.path.join(work, "rollback", "agnos_flash.py"), "w") as f:
      f.write("#!/usr/bin/env python3\nimport sys\n"
              "open(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
              "sys.exit(1 if '--verify' in sys.argv else 0)\n" % self.calls)
    with open(os.path.join(work, "rollback", "screen.py"), "w") as f:
      f.write("#!/usr/bin/env python3\nimport sys\n"
              "sys.exit(%d if sys.argv[1] in ('ready', 'blocked') else 0)\n" % screen_rc)
    env = dict(os.environ, PATH=self.bin + ":" + os.environ["PATH"], ROLLBACK_MODEL_FILE=mf,
               ROLLBACK_VERSION_FILE=vf, ROLLBACK_CONTINUE_FILE=cont, ROLLBACK_AGNOS_MARKER=self.marker,
               ROLLBACK_TEST_REBOOT_FILE=reboot, ROLLBACK_SCREEN_BACKEND="none")
    r = subprocess.run(["bash", os.path.join(work, "launch_chffrplus.sh")], capture_output=True, text=True,
                       env=env, timeout=60)
    calls = open(self.calls).read() if os.path.exists(self.calls) else ""
    if os.path.exists(self.calls):
      os.remove(self.calls)
    state = open(reboot).read().split() if os.path.exists(reboot) else []
    return r, calls, state, os.path.exists(cont)

  def test_non_tici_never_flashes(self):
    for model in (b"comma tizi\x00", b"comma mici\x00"):
      r, calls, state, cont = self.run_launcher(model, "19.9")
      self.assertNotIn("--swap", calls, r.stdout + r.stderr)
      self.assertNotIn("--verify", calls)
      self.assertEqual(state, ["hold"])
      self.assertTrue(cont)
      self.assertIn("nothing was changed", r.stdout)

  def test_tici_other_version_flashes(self):
    for v in ("14.0", "16", "19.9", "20.8"):
      if v == TARGET:
        continue
      r, calls, state, cont = self.run_launcher(b"comma tici\x00", v)
      self.assertIn("--swap", calls, r.stdout + r.stderr)

  def test_tici_target_version_ready_confirm_returns_to_setup(self):
    r, calls, state, cont = self.run_launcher(b"comma tici\x00", TARGET, screen_rc=10)
    self.assertEqual(calls, "")
    self.assertFalse(cont, "continue.sh must be removed so the next boot starts comma setup")
    self.assertEqual(state, ["reboot"])

  def test_tici_target_version_no_screen_holds(self):
    r, calls, state, cont = self.run_launcher(b"comma tici\x00", TARGET, screen_rc=12)
    self.assertEqual(calls, "")
    self.assertTrue(cont)
    self.assertEqual(state, ["hold"])


class TestSyntax(unittest.TestCase):
  def test_shell_syntax(self):
    for dirpath, _, files in os.walk(ROOT):
      if ".git" in dirpath:
        continue
      for fn in files:
        if fn.endswith(".sh"):
          r = subprocess.run(["bash", "-n", os.path.join(dirpath, fn)], capture_output=True, text=True)
          self.assertEqual(r.returncode, 0, fn + r.stderr)

  def test_python_compile(self):
    for dirpath, _, files in os.walk(ROOT):
      if ".git" in dirpath:
        continue
      for fn in files:
        if fn.endswith(".py"):
          r = subprocess.run([sys.executable, "-m", "py_compile", os.path.join(dirpath, fn)], capture_output=True, text=True)
          self.assertEqual(r.returncode, 0, fn + r.stderr)

  def test_layout(self):
    for fn in ("prebuilt", "launch_openpilot.sh", "launch_chffrplus.sh", "launch_env.sh", "agnos.json", "README.md"):
      self.assertTrue(os.path.exists(os.path.join(ROOT, fn)), fn)
    with open(os.path.join(ROOT, "launch_chffrplus.sh")) as f:
      self.assertNotIn("scons", f.read())


if __name__ == "__main__":
  unittest.main()
