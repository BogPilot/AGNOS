#!/usr/bin/env python3
"""Point a built comma setup installer at your own GitHub repo and branch.

The installer binaries served by installer.<domain>.<tld> carry the clone URL and the branch as
fixed-size text fields. Each field is the value, a '?' marker, then spaces, then a NUL byte.
This tool rewrites those two fields in place without changing the file size, so one built DRM
installer (AGNOS 14 and newer) and one built Weston installer (AGNOS 13 and older) can be reused
for every branch you publish.

usage:
  patch_installer.py show   INSTALLER
  patch_installer.py patch  INSTALLER OUTPUT --url https://github.com/YOUR_GITHUB_ORG/YOUR_REPO.git --branch YOUR_BRANCH

The new URL and branch must fit in the existing fields (the tool prints the limits and refuses
otherwise). Only printable ASCII without spaces, quotes or '?' is accepted.
"""
import argparse
import hashlib
import re
import sys

URL_RE = re.compile(rb"https://[^\x00\s?]*\.git\?")
VALUE_OK = re.compile(r"^[\x21-\x7e]+$")


def field_end(data, start):
  end = data.find(b"\x00", start)
  if end < 0:
    raise SystemExit("field is not NUL terminated")
  return end


def find_fields(data):
  urls = [m.start() for m in URL_RE.finditer(data)]
  if len(urls) != 1:
    raise SystemExit(f"expected exactly one clone URL field, found {len(urls)}")
  u = urls[0]
  u_end = field_end(data, u)
  # the branch field is the next NUL-terminated string that contains the '?' marker
  b = u_end + 1
  for _ in range(8):
    b_end = field_end(data, b)
    cand = data[b:b_end]
    if b"?" in cand and re.fullmatch(rb"[\x21-\x7e]*\?[ ]*", cand):
      return (u, u_end), (b, b_end)
    b = b_end + 1
  raise SystemExit("branch field not found after the clone URL")


def value_of(data, field):
  s = data[field[0]:field[1]]
  return s[:s.index(b"?")].decode()


def pad(value, size):
  raw = value.encode() + b"?"
  if len(raw) > size:
    raise SystemExit(f"'{value}' is too long: {len(value)} chars, field holds {size - 1}")
  return raw + b" " * (size - len(raw))


def check_value(name, value):
  if not VALUE_OK.match(value) or "?" in value or "'" in value or '"' in value:
    raise SystemExit(f"{name} must be printable ASCII without spaces, quotes or '?'")


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="cmd", required=True)
  s = sub.add_parser("show")
  s.add_argument("installer")
  p = sub.add_parser("patch")
  p.add_argument("installer")
  p.add_argument("output")
  p.add_argument("--url", required=True)
  p.add_argument("--branch", required=True)
  a = ap.parse_args(argv)

  data = open(a.installer, "rb").read()
  uf, bf = find_fields(data)
  print(f"url:    {value_of(data, uf)}  (max {uf[1] - uf[0] - 1} chars)")
  print(f"branch: {value_of(data, bf)}  (max {bf[1] - bf[0] - 1} chars)")
  if a.cmd == "show":
    return 0

  check_value("url", a.url)
  check_value("branch", a.branch)
  out = bytearray(data)
  out[uf[0]:uf[1]] = pad(a.url, uf[1] - uf[0])
  out[bf[0]:bf[1]] = pad(a.branch, bf[1] - bf[0])
  assert len(out) == len(data)
  open(a.output, "wb").write(out)
  uf2, bf2 = find_fields(bytes(out))
  assert value_of(out, uf2) == a.url and value_of(out, bf2) == a.branch
  print(f"wrote {a.output}: url {a.url}, branch {a.branch}, sha256 {hashlib.sha256(out).hexdigest()}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
