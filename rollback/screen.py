#!/usr/bin/env python3
"""On-screen status, progress and confirmation screens for the comma 3 AGNOS rollback branch.

Standard library only, plus whatever drawing toolkit the running AGNOS already has:
  - pyray from the AGNOS system venv (AGNOS 12.8 and newer),
  - PyQt5 on Wayland/Weston (AGNOS 10.1 ships PyQt5 in its pyenv Python),
  - no screen at all: the text is printed to the console and the flow keeps working.

usage:
  screen.py progress --manifest agnos.json --log FILE --target 12.8 --pid PID
      Follows the flasher log until PID exits. Exit code 0.
  screen.py ready --target 12.8
      "AGNOS 12.8 installed" screen with one button. Exit 10 = the user confirmed the handoff to
      comma setup, exit 11 = reboot and keep this branch, exit 12 = no screen could be shown.
  screen.py blocked --target 12.8 --device tizi
      "for comma 3 (tici) only" screen. Exit 10 = return to comma setup, exit 12 = no screen.
  screen.py --snapshot OUT.png MODE ...   draw one frame off-screen (needs pyray), for review.
"""
import json
import os
import re
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LOGO = os.path.join(HERE, "road_logo.png")
FONT_CANDIDATES_BOLD = ["/usr/share/fonts/Inter-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
FONT_CANDIDATES_REG = ["/usr/share/fonts/Inter-Regular.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]

BG = (0, 0, 0)
FG = (240, 242, 245)
MUTED = (150, 156, 168)
TRACK = (38, 42, 52)
ACCENT = (46, 204, 113)
BUTTON = (26, 140, 255)
WARN = (255, 176, 32)

RE_PROGRESS = re.compile(r"Installing (\S+): (\d+)")
RE_WRITING = re.compile(r"Downloading and writing (\S+)")
RE_ALREADY = re.compile(r"Already flashed (\S+)")
RE_RETRY = re.compile(r"Failed to download (\S+), retrying")
RE_SWAPPED = re.compile(r"Verification succeeded\. Swapping")


def first_existing(paths):
  for p in paths:
    if os.path.exists(p):
      return p
  return None


class Progress:
  def __init__(self, manifest_path, target):
    try:
      with open(manifest_path) as f:
        self.sizes = dict((p["name"], int(p["size"])) for p in json.load(f))
    except Exception:
      self.sizes = {}
    self.total = max(sum(self.sizes.values()), 1)
    self.pct = dict.fromkeys(self.sizes, 0)
    self.target = target
    self.title = "Preparing AGNOS %s..." % target
    self.detail = "Keep the device powered and connected to Wi-Fi."
    self.failed = False

  @property
  def percent(self):
    if not self.sizes:
      return None
    return sum(self.sizes[n] * self.pct[n] for n in self.sizes) / float(self.total)

  def feed(self, line):
    m = RE_PROGRESS.search(line)
    if m:
      name, p = m.group(1), min(int(m.group(2)), 100)
      if name in self.pct:
        self.pct[name] = max(self.pct[name], p)
      self.title = "Installing AGNOS %s..." % self.target
      self.detail = "Writing %s: %d%%" % (name, p)
      return
    m = RE_WRITING.search(line)
    if m:
      self.title = "Installing AGNOS %s..." % self.target
      self.detail = "Downloading and writing %s" % m.group(1)
      return
    m = RE_ALREADY.search(line)
    if m:
      if m.group(1) in self.pct:
        self.pct[m.group(1)] = 100
      return
    m = RE_RETRY.search(line)
    if m:
      self.detail = "Waiting for the download of %s. Check Wi-Fi." % m.group(1)
      return
    if RE_SWAPPED.search(line):
      self.pct = dict.fromkeys(self.sizes, 100)
      self.title = "AGNOS %s installed" % self.target
      self.detail = "Restarting..."
      return
    if "AGNOS flash failed" in line or "Maximum retries exceeded" in line:
      self.failed = True
      self.detail = "The update did not finish. It will retry in a moment."


class LogTail:
  def __init__(self, path, progress):
    self.path = path
    self.progress = progress
    self.pos = 0
    self.buf = ""

  def poll(self):
    try:
      with open(self.path, "r", errors="replace") as f:
        f.seek(self.pos)
        data = f.read()
        self.pos = f.tell()
    except OSError:
      return
    self.buf += data
    lines = self.buf.split("\n")
    self.buf = lines.pop()
    for line in lines:
      self.progress.feed(line)


def pid_alive(pid):
  if pid <= 0:
    return False
  try:
    os.kill(pid, 0)
  except OSError:
    return False
  try:
    with open("/proc/%d/stat" % pid) as f:
      return f.read().rsplit(")", 1)[1].split()[0] != "Z"
  except Exception:
    return True


def page_for(mode, target, device=""):
  if mode == "ready":
    return {
      "title": "AGNOS %s installed" % target,
      "lines": [
        "Ready for your custom fork.",
        "Tap the button to return to comma setup, then choose",
        "Custom Software and enter your fork's installer URL.",
      ],
      "buttons": [("Install my fork (return to setup)", 10, BUTTON), ("Reboot and keep this screen", 11, TRACK)],
      "color": ACCENT,
    }
  if mode == "blocked":
    shown = device if device else "unknown"
    return {
      "title": "This rollback branch is for comma 3 (tici) hardware only",
      "lines": [
        "This device reports: %s." % shown,
        "Nothing was changed. No partition was written.",
      ],
      "buttons": [("Return to comma setup", 10, BUTTON)],
      "color": WARN,
    }
  return {"title": "", "lines": [], "buttons": [], "color": FG}


# ---------------------------------------------------------------- pyray backend
class RayBackend:
  name = "pyray"

  def __init__(self, offscreen=None):
    import pyray as rl
    self.rl = rl
    rl.set_trace_log_level(rl.TraceLogLevel.LOG_NONE)
    if offscreen:
      self.win = offscreen
    else:
      rl.init_window(2160, 1080, "AGNOS rollback")
      if not rl.is_window_ready():
        raise RuntimeError("window not ready")
      rl.set_target_fps(20)
      self.win = (rl.get_screen_width(), rl.get_screen_height())
    self.turned = self.win[1] > self.win[0]
    self.W, self.H = (self.win[1], self.win[0]) if self.turned else self.win
    self.target_tex = rl.load_render_texture(self.W, self.H) if self.turned else None
    self.logo = None
    if os.path.exists(LOGO):
      try:
        t = rl.load_texture(LOGO)
        if t.id:
          self.logo = t
      except Exception:
        self.logo = None
    fb = first_existing(FONT_CANDIDATES_BOLD)
    fr = first_existing(FONT_CANDIDATES_REG)
    self.bold = rl.load_font_ex(fb, 96, None, 0) if fb else rl.get_font_default()
    self.reg = rl.load_font_ex(fr, 64, None, 0) if fr else rl.get_font_default()
    self.pressed = False
    self.buttons = []

  def _text(self, font, s, cx, y, size, color, center=True, x=None):
    rl = self.rl
    m = rl.measure_text_ex(font, s, size, 0)
    if m.x > self.W * 0.9:
      size = max(12, int(size * self.W * 0.9 / m.x))
      m = rl.measure_text_ex(font, s, size, 0)
    px = (cx - m.x / 2) if center else x
    rl.draw_text_ex(font, s, rl.Vector2(px, y), size, 0, rl.Color(color[0], color[1], color[2], 255))
    return m.y

  def _logo(self, top, box):
    rl = self.rl
    if self.logo is None:
      return
    lw, lh = self.logo.width, self.logo.height
    s = min(box / lw, box / lh)
    dw, dh = lw * s, lh * s
    rl.draw_texture_pro(self.logo, rl.Rectangle(0, 0, lw, lh), rl.Rectangle((self.W - dw) / 2, top, dw, dh),
                        rl.Vector2(0, 0), 0, rl.WHITE)

  def _begin(self):
    rl = self.rl
    if self.turned:
      rl.begin_texture_mode(self.target_tex)
    else:
      rl.begin_drawing()
    rl.clear_background(rl.BLACK)

  def _end(self):
    rl = self.rl
    if self.turned:
      rl.end_texture_mode()
      rl.begin_drawing()
      rl.clear_background(rl.BLACK)
      # portrait window: draw the landscape frame turned 90 degrees clockwise (Weston panel is mounted sideways)
      src = rl.Rectangle(0, 0, self.W, -self.H)
      dst = rl.Rectangle(self.win[0], 0, self.win[1], self.win[0])
      rl.draw_texture_pro(self.target_tex.texture, src, dst, rl.Vector2(0, 0), 90, rl.WHITE)
    rl.end_drawing()

  def draw_progress(self, pr, started):
    rl = self.rl
    W, H = self.W, self.H
    self._begin()
    self._logo(H * 0.06, H * 0.30)
    y = H * 0.42
    y += self._text(self.bold, pr.title, W / 2, y, H * 0.085, FG) + H * 0.03
    y += self._text(self.reg, pr.detail, W / 2, y, H * 0.048, MUTED) + H * 0.06
    margin = W * 0.10
    bh = H * 0.025
    rl.draw_rectangle_rounded(rl.Rectangle(margin, y, W - 2 * margin, bh), 1.0, 12, rl.Color(*(TRACK + (255,))))
    pct = pr.percent
    if pct is not None and pct > 0:
      rl.draw_rectangle_rounded(rl.Rectangle(margin, y, max(bh, (W - 2 * margin) * pct / 100.0), bh), 1.0, 12,
                                rl.Color(*(ACCENT + (255,))))
    y += bh + H * 0.025
    self._text(self.reg, "%d%%" % (pct or 0), 0, y, H * 0.045, FG, center=False, x=margin)
    el = int(time.time() - started)
    s = "elapsed %d:%02d" % (el // 60, el % 60)
    m = rl.measure_text_ex(self.reg, s, H * 0.045, 0)
    self._text(self.reg, s, 0, y, H * 0.045, MUTED, center=False, x=W - margin - m.x)
    self._text(self.reg, "Do not unplug the device.", W / 2, H * 0.92, H * 0.038, MUTED)
    self._end()

  def draw_page(self, page):
    rl = self.rl
    W, H = self.W, self.H
    self._begin()
    self._logo(H * 0.05, H * 0.24)
    y = H * 0.34
    y += self._text(self.bold, page["title"], W / 2, y, H * 0.075, page["color"]) + H * 0.035
    for line in page["lines"]:
      y += self._text(self.reg, line, W / 2, y, H * 0.046, FG) + H * 0.018
    self.buttons = []
    n = len(page["buttons"])
    bw, bh = W * (0.62 if n == 1 else 0.40), H * 0.13
    gap = W * 0.04
    total = n * bw + (n - 1) * gap
    x = (W - total) / 2
    by = H * 0.80
    for label, code, color in page["buttons"]:
      rl.draw_rectangle_rounded(rl.Rectangle(x, by, bw, bh), 0.3, 12, rl.Color(*(color + (255,))))
      m = rl.measure_text_ex(self.bold, label, H * 0.045, 0)
      rl.draw_text_ex(self.bold, label, rl.Vector2(x + (bw - m.x) / 2, by + (bh - m.y) / 2), H * 0.045, 0,
                      rl.Color(*(FG + (255,))))
      self.buttons.append((x, by, bw, bh, code))
      x += bw + gap
    self._end()

  def _map(self, px, py):
    if not self.turned:
      return px, py
    # inverse of the 90 degree clockwise turn: window (px, py) -> landscape
    return self.W - py, px

  def poll_button(self):
    rl = self.rl
    if rl.window_should_close():
      return "closed"
    down = rl.is_mouse_button_down(0) or rl.get_touch_point_count() > 0
    if rl.get_touch_point_count() > 0:
      p = rl.get_touch_position(0)
    else:
      p = rl.get_mouse_position()
    if down:
      self.pressed = True
      self.last = (p.x, p.y)
      return None
    if self.pressed:
      self.pressed = False
      x, y = self._map(*getattr(self, "last", (p.x, p.y)))
      for bx, by, bw, bh, code in self.buttons:
        if bx <= x <= bx + bw and by <= y <= by + bh:
          return code
    return None

  def snapshot(self, path):
    rl = self.rl
    img = rl.load_image_from_texture(self.target_tex.texture) if self.turned else rl.load_image_from_screen()
    rl.export_image(img, path)

  def close(self):
    try:
      self.rl.close_window()
    except Exception:
      pass


# ---------------------------------------------------------------- Qt backend
def qt_backend_class():
  os.environ.setdefault("XDG_RUNTIME_DIR", "/var/tmp/weston")
  os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
  from PyQt5.QtCore import Qt, QRectF, QPointF
  from PyQt5.QtGui import QColor, QFont, QPainter, QPixmap, QTransform
  from PyQt5.QtWidgets import QApplication, QWidget

  class Canvas(QWidget):
    def __init__(self, owner):
      QWidget.__init__(self)
      self.owner = owner
      self.setWindowFlags(Qt.FramelessWindowHint)
      self.setStyleSheet("background: black;")

    def paintEvent(self, _ev):
      p = QPainter(self)
      p.fillRect(self.rect(), QColor(0, 0, 0))
      turned = self.height() > self.width()
      W, H = (self.height(), self.width()) if turned else (self.width(), self.height())
      if turned:
        p.translate(self.width(), 0)
        p.rotate(90)
      self.owner.paint(p, W, H)
      p.end()

    def mouseReleaseEvent(self, ev):
      x, y = ev.x(), ev.y()
      if self.height() > self.width():
        W = self.height()
        x, y = W - y, x
      for bx, by, bw, bh, code in self.owner.buttons:
        if bx <= x <= bx + bw and by <= y <= by + bh:
          self.owner.result = code

  class QtBackend:
    name = "qt"

    def __init__(self, offscreen=None):
      self.app = QApplication.instance() or QApplication(sys.argv[:1])
      self.buttons = []
      self.result = None
      self.logo = QPixmap(LOGO) if os.path.exists(LOGO) else None
      self.widget = Canvas(self)
      self.widget.showFullScreen()
      self.page = None
      self.progress = None
      for _ in range(20):
        self.app.processEvents()
        time.sleep(0.02)

    def _text(self, p, s, y, size, color, W, bold=False):
      f = QFont("Inter" if bold else "Inter")
      f.setBold(bold)
      f.setPixelSize(int(size))
      p.setFont(f)
      p.setPen(QColor(*color))
      fm = p.fontMetrics()
      if fm.horizontalAdvance(s) > W * 0.9:
        f.setPixelSize(max(12, int(size * W * 0.9 / fm.horizontalAdvance(s))))
        p.setFont(f)
        fm = p.fontMetrics()
      p.drawText(QRectF(0, y, W, size * 1.4), Qt.AlignHCenter | Qt.AlignTop, s)
      return size * 1.3

    def _logo(self, p, W, top, box):
      if self.logo is None or self.logo.isNull():
        return
      s = min(box / self.logo.width(), box / self.logo.height())
      dw, dh = self.logo.width() * s, self.logo.height() * s
      p.drawPixmap(QRectF((W - dw) / 2, top, dw, dh), self.logo, QRectF(self.logo.rect()))

    def paint(self, p, W, H):
      p.setRenderHint(QPainter.Antialiasing)
      p.setRenderHint(QPainter.SmoothPixmapTransform)
      if self.progress is not None:
        pr = self.progress
        self._logo(p, W, H * 0.06, H * 0.30)
        y = H * 0.42
        y += self._text(p, pr.title, y, H * 0.085, FG, W, True) + H * 0.03
        y += self._text(p, pr.detail, y, H * 0.048, MUTED, W) + H * 0.06
        margin = W * 0.10
        bh = H * 0.025
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(*TRACK))
        p.drawRoundedRect(QRectF(margin, y, W - 2 * margin, bh), bh / 2, bh / 2)
        pct = pr.percent or 0
        if pct > 0:
          p.setBrush(QColor(*ACCENT))
          p.drawRoundedRect(QRectF(margin, y, max(bh, (W - 2 * margin) * pct / 100.0), bh), bh / 2, bh / 2)
        y += bh + H * 0.025
        f = QFont("Inter")
        f.setPixelSize(int(H * 0.045))
        p.setFont(f)
        p.setPen(QColor(*FG))
        p.drawText(QRectF(margin, y, W - 2 * margin, H * 0.07), Qt.AlignLeft | Qt.AlignTop, "%d%%" % pct)
        self._text(p, "Do not unplug the device.", H * 0.92, H * 0.038, MUTED, W)
        return
      page = self.page
      if page is None:
        return
      self._logo(p, W, H * 0.05, H * 0.24)
      y = H * 0.34
      y += self._text(p, page["title"], y, H * 0.075, page["color"], W, True) + H * 0.035
      for line in page["lines"]:
        y += self._text(p, line, y, H * 0.046, FG, W) + H * 0.018
      self.buttons = []
      n = len(page["buttons"])
      bw, bh = W * (0.62 if n == 1 else 0.40), H * 0.13
      gap = W * 0.04
      x = (W - (n * bw + (n - 1) * gap)) / 2
      by = H * 0.80
      for label, code, color in page["buttons"]:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(*color))
        p.drawRoundedRect(QRectF(x, by, bw, bh), bh * 0.15, bh * 0.15)
        f = QFont("Inter")
        f.setBold(True)
        f.setPixelSize(int(H * 0.045))
        p.setFont(f)
        p.setPen(QColor(*FG))
        p.drawText(QRectF(x, by, bw, bh), Qt.AlignCenter, label)
        self.buttons.append((x, by, bw, bh, code))
        x += bw + gap

    def draw_progress(self, pr, started):
      self.progress = pr
      self.page = None
      self.widget.update()
      self.app.processEvents()

    def draw_page(self, page):
      self.page = page
      self.progress = None
      self.widget.update()
      self.app.processEvents()

    def poll_button(self):
      self.app.processEvents()
      if not self.widget.isVisible():
        return "closed"
      r = self.result
      self.result = None
      return r

    def close(self):
      try:
        self.widget.close()
        self.app.processEvents()
      except Exception:
        pass

  return QtBackend


def open_backend():
  forced = os.environ.get("ROLLBACK_SCREEN_BACKEND", "")
  if forced == "none":
    return None
  order = [forced] if forced else ["pyray", "qt"]
  for name in order:
    try:
      if name == "pyray":
        import pyray  # noqa: F401
        return RayBackend()
      if name == "qt":
        return qt_backend_class()()
    except BaseException as e:  # a toolkit that cannot open the display must not stop the flow
      print("screen: %s backend unavailable (%s: %s)" % (name, type(e).__name__, e), flush=True)
  return None


def parse(argv):
  opts = {"mode": None, "manifest": None, "log": None, "target": "", "pid": 0, "device": "", "snapshot": None}
  args = list(argv)
  if args and args[0] == "--snapshot":
    opts["snapshot"] = args[1]
    args = args[2:]
  if args:
    opts["mode"] = args.pop(0)
  while args:
    a = args.pop(0)
    if a.startswith("--") and args:
      opts[a[2:]] = args.pop(0)
  opts["pid"] = int(opts["pid"] or 0)
  return opts


def main(argv):
  o = parse(argv)
  mode = o["mode"]
  if mode not in ("progress", "ready", "blocked"):
    print(__doc__)
    return 2

  if o["snapshot"]:
    be = RayBackend(offscreen=(2160, 1080))
    rl = be.rl
    rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
    rl.init_window(2160, 1080, "snapshot")
    if mode == "progress":
      pr = Progress(o["manifest"], o["target"])
      if o["log"]:
        for line in open(o["log"], errors="replace"):
          pr.feed(line)
      be.draw_progress(pr, time.time() - 95)
    else:
      be.draw_page(page_for(mode, o["target"], o["device"]))
    be.draw_progress(pr, time.time()) if mode == "progress" else None
    img = rl.load_image_from_screen()
    rl.export_image(img, o["snapshot"])
    return 0

  be = open_backend()
  if mode == "progress":
    pr = Progress(o["manifest"], o["target"])
    tail = LogTail(o["log"], pr) if o["log"] else None
    started = time.time()
    parent = os.getppid()
    last_console = 0
    while pid_alive(o["pid"]) and os.getppid() == parent:
      if tail:
        tail.poll()
      if be is not None:
        try:
          be.draw_progress(pr, started)
        except Exception as e:
          print("screen: drawing failed (%s); continuing without the screen" % e, flush=True)
          be = None
      else:
        if time.time() - last_console > 10:
          last_console = time.time()
          print("%s %s %d%%" % (pr.title, pr.detail, pr.percent or 0), flush=True)
        time.sleep(0.2)
      if be is not None:
        time.sleep(0.03)
    if tail:
      tail.poll()
    if be is not None:
      be.close()
    return 0

  page = page_for(mode, o["target"], o["device"])
  print(page["title"], flush=True)
  for line in page["lines"]:
    print("  " + line, flush=True)
  if be is None:
    return 12
  try:
    while True:
      be.draw_page(page)
      r = be.poll_button()
      if r == "closed":
        be = None
        return 12
      if isinstance(r, int):
        time.sleep(0.3)
        be.close()
        return r
      time.sleep(0.03)
  except Exception as e:
    print("screen: failed (%s)" % e, flush=True)
    return 12


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
