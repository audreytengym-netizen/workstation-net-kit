#!/usr/bin/env python3
"""ward_widget.py — Zero-pip-dependency native Linux GTK3 + Cairo desktop pet & status widget
for workstation-net-kit.

Features & safeguards:
  1. Strict single-instance lock via fcntl.flock (~/.cache/workstation-net-kit/linux-widget.lock).
  2. Two seamless modes in one borderless floating window:
       Interactive Floating Chibi Cyber-Cat Pet <-> 2-Tab Status & Setup Card.
  3. Status tab polls bin/wnk-fleet-probe.py asynchronously (1 host standalone or N hosts via fleet.json).
  4. Environment & Setup tab runs bin/wnk-env.py doctor with official one-click install / command copy
     and launches the local 0600 VPS setup wizard (bin/wnk-ui.py --app --open-setup).
  5. Adaptive polling (30s visible / 120s minimized) and pauses animation when minimized.
"""
from __future__ import annotations

import argparse
import fcntl
import io
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

try:
    import cairo
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # type: ignore
except Exception as exc:  # pragma: no cover - depends on Linux desktop GTK3
    sys.stderr.write(
        "ward_widget.py requires GTK3 + Cairo (PyGObject), preinstalled on Ubuntu GNOME.\n"
        "On minimal Linux desktops, install: sudo apt install python3-gi gir1.2-gtk-3.0 python3-cairo\n"
        f"Import error: {exc}\n"
    )
    raise SystemExit(1)


HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
DEFAULT_CONFIG = Path.home() / ".config" / "workstation-net-kit" / "machine.json"
DEFAULT_PREFS = Path.home() / ".config" / "workstation-net-kit" / "linux-widget-prefs.json"
DEFAULT_LOCK = Path.home() / ".cache" / "workstation-net-kit" / "linux-widget.lock"

HAPPY_LINES = [
    "结界稳稳哒～放心开工！",
    "摸摸头♡ 出口锁死零泄漏～",
    "本喵巡逻完毕，全线绿灯✨",
    "节点健康在线，继续加油喵～",
]

CSS = b"""
window.wnk-transparent {
    background-color: rgba(0, 0, 0, 0);
}
.wnk-bubble {
    background-color: rgba(20, 28, 42, 0.92);
    color: #f8fafc;
    border-radius: 10px;
    border: 1px solid rgba(244, 114, 182, 0.55);
    padding: 4px 10px;
    font-size: 11px;
}
.wnk-pill-btn {
    background-color: rgba(17, 24, 39, 0.92);
    color: #f8fafc;
    border-radius: 14px;
    border: 1px solid rgba(52, 211, 153, 0.65);
    padding: 4px 11px;
    font-family: monospace;
    font-size: 11px;
    font-weight: 600;
    min-height: 0;
    min-width: 0;
}
.wnk-pill-btn:hover {
    background-color: rgba(30, 41, 59, 0.96);
}
.wnk-pill-warn {
    border-color: rgba(245, 158, 11, 0.8);
}
.wnk-pill-alert {
    border-color: rgba(244, 63, 94, 0.85);
}
.wnk-round-btn {
    background-color: rgba(30, 41, 59, 0.88);
    color: #f1f5f9;
    border-radius: 12px;
    border: 1px solid rgba(148, 163, 184, 0.4);
    padding: 2px 7px;
    font-size: 11px;
    min-height: 24px;
    min-width: 24px;
}
.wnk-round-btn:hover {
    background-color: rgba(51, 65, 85, 0.95);
}
.wnk-card-shell {
    background-color: rgba(18, 25, 38, 0.95);
    border-radius: 14px;
    border: 1px solid rgba(148, 163, 184, 0.35);
    padding: 10px 12px;
    color: #f8fafc;
}
.wnk-title {
    color: #f8fafc;
    font-size: 13px;
    font-weight: 700;
}
.wnk-sub {
    color: #94a3b8;
    font-family: monospace;
    font-size: 10px;
}
.wnk-tab {
    background-color: rgba(30, 41, 59, 0.72);
    color: #cbd5e1;
    border-radius: 8px;
    border: 1px solid rgba(148, 163, 184, 0.25);
    padding: 5px 8px;
    font-size: 11px;
    font-weight: 600;
    min-height: 0;
}
.wnk-tab-active {
    background-color: rgba(14, 165, 233, 0.28);
    color: #ffffff;
    border-color: rgba(56, 189, 248, 0.7);
}
.wnk-notice-ok {
    background-color: rgba(16, 185, 129, 0.18);
    border: 1px solid rgba(52, 211, 153, 0.45);
    border-radius: 8px;
    padding: 5px 9px;
    color: #e2e8f0;
    font-size: 10.5px;
}
.wnk-notice-err {
    background-color: rgba(245, 158, 11, 0.18);
    border: 1px solid rgba(251, 191, 36, 0.55);
    border-radius: 8px;
    padding: 5px 9px;
    color: #fef3c7;
    font-size: 10.5px;
}
.wnk-host-card {
    background-color: rgba(30, 41, 59, 0.76);
    border-radius: 10px;
    border: 1px solid rgba(148, 163, 184, 0.22);
    padding: 8px 10px;
}
.wnk-host-card-err {
    border-color: rgba(244, 63, 94, 0.65);
}
.wnk-host-name {
    color: #f8fafc;
    font-size: 12px;
    font-weight: 700;
}
.wnk-host-meta {
    color: #94a3b8;
    font-family: monospace;
    font-size: 10px;
}
.wnk-chip-ok {
    background-color: rgba(16, 185, 129, 0.2);
    color: #34d399;
    border-radius: 8px;
    padding: 2px 6px;
    font-size: 10px;
    font-weight: 600;
}
.wnk-chip-warn {
    background-color: rgba(245, 158, 11, 0.2);
    color: #fbbf24;
    border-radius: 8px;
    padding: 2px 6px;
    font-size: 10px;
    font-weight: 600;
}
.wnk-chip-err {
    background-color: rgba(244, 63, 94, 0.22);
    color: #fb7185;
    border-radius: 8px;
    padding: 2px 6px;
    font-size: 10px;
    font-weight: 600;
}
.wnk-chip-muted {
    background-color: rgba(148, 163, 184, 0.16);
    color: #cbd5e1;
    border-radius: 8px;
    padding: 2px 6px;
    font-size: 10px;
    font-weight: 600;
}
.wnk-issue {
    color: #fbbf24;
    font-size: 10px;
}
.wnk-action-primary {
    background-color: #0ea5e9;
    color: #ffffff;
    border-radius: 7px;
    border: 1px solid #38bdf8;
    padding: 3px 9px;
    font-size: 10.5px;
    font-weight: 600;
    min-height: 0;
}
.wnk-action-primary:hover {
    background-color: #0284c7;
}
.wnk-action-secondary {
    background-color: rgba(51, 65, 85, 0.85);
    color: #f1f5f9;
    border-radius: 7px;
    border: 1px solid rgba(148, 163, 184, 0.4);
    padding: 3px 9px;
    font-size: 10.5px;
    font-weight: 600;
    min-height: 0;
}
.wnk-link-btn {
    background-color: transparent;
    color: #94a3b8;
    border: none;
    padding: 2px 6px;
    font-size: 11px;
    min-height: 0;
}
.wnk-link-btn:hover {
    color: #f8fafc;
}
"""


def acquire_single_instance(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fp = lock_path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fp.close()
        return None
    fp.seek(0)
    fp.truncate()
    fp.write(f"{os.getpid()}\n")
    fp.flush()
    return fp


def _mood_rgb(mood: str) -> tuple[float, float, float]:
    if mood == "happy":
        return (40 / 255.0, 205 / 255.0, 142 / 255.0)
    if mood == "warn":
        return (245 / 255.0, 158 / 255.0, 11 / 255.0)
    if mood == "alert":
        return (244 / 255.0, 63 / 255.0, 94 / 255.0)
    return (56 / 255.0, 189 / 255.0, 248 / 255.0)


def _rounded_rect(ctx: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2.0, h / 2.0)
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    ctx.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    ctx.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    ctx.close_path()


def _ellipse(ctx: cairo.Context, cx: float, cy: float, rx: float, ry: float) -> None:
    ctx.save()
    ctx.translate(cx, cy)
    ctx.scale(rx, ry)
    ctx.arc(0.0, 0.0, 1.0, 0.0, 2.0 * math.pi)
    ctx.restore()


def _quad_curve(
    ctx: cairo.Context, x0: float, y0: float, cx: float, cy: float, x1: float, y1: float
) -> None:
    c1x = x0 + (2.0 / 3.0) * (cx - x0)
    c1y = y0 + (2.0 / 3.0) * (cy - y0)
    c2x = x1 + (2.0 / 3.0) * (cx - x1)
    c2y = y1 + (2.0 / 3.0) * (cy - y1)
    ctx.move_to(x0, y0)
    ctx.curve_to(c1x, c1y, c2x, c2y, x1, y1)


def draw_mascot(
    ctx: cairo.Context,
    width: float,
    height: float,
    mood: str,
    phase: float,
    is_petted: bool,
    is_blinking: bool,
) -> None:
    """Draw the chibi cyber-cat guardian spirit ('Kekkai-Neko') in Cairo."""
    ctx.set_operator(cairo.OPERATOR_CLEAR)
    ctx.paint()
    ctx.set_operator(cairo.OPERATOR_OVER)

    sz = min(width, height)
    s = sz / 100.0
    ox = (width - 100.0 * s) / 2.0
    oy = (height - 100.0 * s) / 2.0
    bob = math.sin(phase) * 2.8 * s
    tail_swing = math.sin(phase * 1.15) * 4.5

    hr, hg, hb = _mood_rgb(mood)
    sakura = (244 / 255.0, 114 / 255.0, 182 / 255.0)
    cyan = (56 / 255.0, 189 / 255.0, 248 / 255.0)
    fur = (252 / 255.0, 248 / 255.0, 244 / 255.0)
    ink = (30 / 255.0, 41 / 255.0, 59 / 255.0)

    def px(x: float) -> float:
        return ox + x * s

    def py(y: float, with_bob: bool = True) -> float:
        return oy + y * s + (bob if with_bob else 0.0)

    # 1. Soft guardian aura & dashed ring
    ctx.set_source_rgba(hr, hg, hb, 0.25 if mood == "alert" else 0.16)
    ctx.arc(px(50), py(50, False), 46 * s, 0, 2 * math.pi)
    ctx.fill()

    ctx.save()
    ctx.set_source_rgba(hr, hg, hb, 0.78)
    ctx.set_line_width(max(1.2, 2.0 * s))
    ctx.set_dash([7 * s, 5 * s], phase * 3.0)
    ctx.arc(px(50), py(50, False), 43 * s, 0, 2 * math.pi)
    ctx.stroke()
    ctx.restore()

    # 2. Swaying cat tail
    ctx.save()
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _quad_curve(
        ctx,
        px(66),
        py(77),
        px(85),
        py(76),
        px(84 + tail_swing),
        py(57 - tail_swing * 0.4),
    )
    ctx.set_source_rgb(*fur)
    ctx.set_line_width(6.8 * s)
    ctx.stroke_preserve()
    ctx.set_source_rgba(*ink, 0.65)
    ctx.set_line_width(max(0.9, 1.5 * s))
    ctx.stroke()
    ctx.restore()

    # 3. Plump sitting body
    _rounded_rect(ctx, px(31), py(61), 38 * s, 28 * s, 13 * s)
    ctx.set_source_rgb(*fur)
    ctx.fill_preserve()
    ctx.set_source_rgba(*ink, 0.8)
    ctx.set_line_width(max(1.0, 1.8 * s))
    ctx.stroke()

    # 4. Left & right ears
    for outer, inner in (
        ([(26, 40), (22, 16), (43, 27)], [(27.5, 36), (25.5, 22), (38, 29)]),
        ([(74, 40), (78, 16), (57, 27)], [(72.5, 36), (74.5, 22), (62, 29)]),
    ):
        ctx.move_to(px(outer[0][0]), py(outer[0][1]))
        for x, y in outer[1:]:
            ctx.line_to(px(x), py(y))
        ctx.close_path()
        ctx.set_source_rgb(*fur)
        ctx.fill_preserve()
        ctx.set_source_rgba(*ink, 0.82)
        ctx.set_line_width(max(1.0, 1.8 * s))
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.stroke()

        ctx.move_to(px(inner[0][0]), py(inner[0][1]))
        for x, y in inner[1:]:
            ctx.line_to(px(x), py(y))
        ctx.close_path()
        ctx.set_source_rgba(*sakura, 0.65)
        ctx.fill()

    # 5. Rounded head
    _ellipse(ctx, px(50), py(47), 29 * s, 23 * s)
    ctx.set_source_rgb(*fur)
    ctx.fill_preserve()
    ctx.set_source_rgba(*ink, 0.84)
    ctx.set_line_width(max(1.0, 1.9 * s))
    ctx.stroke()

    # Cyber hairpin charm
    ctx.move_to(px(63), py(28))
    ctx.line_to(px(72), py(26))
    ctx.line_to(px(68), py(33))
    ctx.close_path()
    ctx.set_source_rgb(*cyan)
    ctx.fill()

    # 6. Tactical cyan ribbon & sakura bell
    _rounded_rect(ctx, px(34), py(64), 32 * s, 7 * s, 3.5 * s)
    ctx.set_source_rgb(*cyan)
    ctx.fill()

    ctx.arc(px(50), py(71), 4 * s, 0, 2 * math.pi)
    ctx.set_source_rgb(*sakura)
    ctx.fill_preserve()
    ctx.set_source_rgba(1, 1, 1, 0.88)
    ctx.set_line_width(max(0.8, 1.0 * s))
    ctx.stroke()

    # 7. Cheek blush
    blush_a = 0.66 if is_petted else 0.36
    ctx.set_source_rgba(*sakura, blush_a)
    _ellipse(ctx, px(31.5), py(53.4), 4.5 * s, 2.4 * s)
    ctx.fill()
    _ellipse(ctx, px(68.5), py(53.4), 4.5 * s, 2.4 * s)
    ctx.fill()

    # 8. Expressive anime eyes
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    if is_petted or is_blinking:
        ctx.set_source_rgb(*ink)
        ctx.set_line_width(max(1.2, 2.3 * s))
        _quad_curve(ctx, px(33), py(47), px(38), py(40.5), px(43), py(47))
        ctx.stroke()
        _quad_curve(ctx, px(57), py(47), px(62), py(40.5), px(67), py(47))
        ctx.stroke()
    elif mood == "alert":
        ctx.set_source_rgb(*ink)
        ctx.set_line_width(max(1.2, 2.3 * s))
        ctx.move_to(px(33), py(42))
        ctx.line_to(px(42), py(46))
        ctx.line_to(px(33), py(50))
        ctx.stroke()
        ctx.move_to(px(67), py(42))
        ctx.line_to(px(58), py(46))
        ctx.line_to(px(67), py(50))
        ctx.stroke()
    else:
        for cx in (38.0, 62.0):
            _ellipse(ctx, px(cx), py(46.3), 4.4 * s, 5.1 * s)
            ctx.set_source_rgb(*ink)
            ctx.fill()
            _ellipse(ctx, px(cx), py(48.3), 2.9 * s, 2.1 * s)
            ctx.set_source_rgba(hr, hg, hb, 0.88)
            ctx.fill()
            ctx.arc(px(cx - 0.9), py(43.7), 1.4 * s, 0, 2 * math.pi)
            ctx.set_source_rgb(1, 1, 1)
            ctx.fill()
            ctx.arc(px(cx + 1.6), py(48.0), 0.75 * s, 0, 2 * math.pi)
            ctx.set_source_rgba(1, 1, 1, 0.9)
            ctx.fill()

    # 9. Cat mouth (ω)
    ctx.set_source_rgb(*ink)
    ctx.set_line_width(max(1.0, 1.7 * s))
    if mood == "alert" and not is_petted:
        _ellipse(ctx, px(50), py(56.3), 2.8 * s, 2.3 * s)
        ctx.stroke()
    else:
        _quad_curve(ctx, px(44.5), py(54.5), px(47.2), py(58.2), px(50), py(54.5))
        ctx.stroke()
        _quad_curve(ctx, px(50), py(54.5), px(52.8), py(58.2), px(55.5), py(54.5))
        ctx.stroke()

    # 10. Tiny paws
    for cx in (40.5, 59.5):
        _ellipse(ctx, px(cx), py(81.2), 4.5 * s, 3.2 * s)
        ctx.set_source_rgb(*fur)
        ctx.fill_preserve()
        ctx.set_source_rgba(*ink, 0.72)
        ctx.set_line_width(max(0.9, 1.4 * s))
        ctx.stroke()

    # 11. Floating heart when petted
    if is_petted:
        ctx.set_source_rgb(*sakura)
        ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(max(11.0, 18.0 * s))
        ctx.move_to(px(74), py(21))
        ctx.show_text("♡")

    # 12. Alert badge
    if mood == "alert":
        ctx.arc(px(84), py(15, False), 10.5 * s, 0, 2 * math.pi)
        ctx.set_source_rgb(225 / 255.0, 29 / 255.0, 72 / 255.0)
        ctx.fill_preserve()
        ctx.set_source_rgb(1, 1, 1)
        ctx.set_line_width(max(1.0, 1.5 * s))
        ctx.stroke()
        ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(max(10.0, 14.0 * s))
        ctx.move_to(px(81.2), py(20.0, False))
        ctx.show_text("!")


def render_mascot_pixbuf(
    size: int, mood: str, phase: float, is_petted: bool, is_blinking: bool
) -> GdkPixbuf.Pixbuf:
    """Render mascot to a Cairo ImageSurface and load via PixbufLoader (zero gi-cairo dependency)."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    ctx = cairo.Context(surface)
    draw_mascot(ctx, float(size), float(size), mood, phase, is_petted, is_blinking)
    buf = io.BytesIO()
    surface.write_to_png(buf)
    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    loader.write(buf.getvalue())
    loader.close()
    return loader.get_pixbuf()


class LinuxWardWindow(Gtk.Window):
    def __init__(self, repo_dir: Path, config_path: Path, prefs_path: Path):
        super().__init__(title="workstation-net-kit")
        self.repo_dir = repo_dir
        self.config_path = config_path
        self.prefs_path = prefs_path

        self.is_pet_mode = True
        self.is_pinned = True
        self.active_tab = 0
        self.is_refreshing = False
        self.is_doctor_refreshing = False
        self.installing_comp: str | None = None
        self.report: dict | None = None
        self.doctor: dict | None = None
        self.last_updated_text = "巡检结界中…"
        self.action_notice: str | None = None
        self.action_is_error = False

        self.is_petted = False
        self.is_blinking = False
        self.pet_bubble: str | None = None
        self.happy_idx = 0
        self.anim_phase = 0.0
        self.blink_ticks = 0
        self._pet_reset_id: int | None = None
        self._poll_id: int | None = None
        self._drag_pressed = False
        self._drag_started = False
        self._drag_origin = (0.0, 0.0)

        self._load_prefs()

        # Enable RGBA transparency for floating pet mode
        self.set_app_paintable(True)
        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None and screen.is_composited():
            self.set_visual(visual)
        self.get_style_context().add_class("wnk-transparent")

        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_keep_above(self.is_pinned)
        self.connect("destroy", Gtk.main_quit)

        self.root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(self.root_box)

        self._pet_img: Gtk.Image | None = None
        self._header_img: Gtk.Image | None = None
        self._bubble_lbl: Gtk.Label | None = None
        self._pill_btn: Gtk.Button | None = None
        self._card_title: Gtk.Label | None = None
        self._card_sub: Gtk.Label | None = None
        self._tab_mon_btn: Gtk.Button | None = None
        self._tab_setup_btn: Gtk.Button | None = None
        self._notice_box: Gtk.Box | None = None
        self._notice_lbl: Gtk.Label | None = None
        self._card_bubble_lbl: Gtk.Label | None = None
        self._body_box: Gtk.Box | None = None

        self._rebuild_view()
        self._position_window(initial=True)

        GLib.timeout_add(120, self._on_anim_tick)
        self._reschedule_poll()
        self.trigger_refresh()
        self.trigger_doctor_refresh()

    def _load_prefs(self) -> None:
        try:
            if self.prefs_path.is_file():
                data = json.loads(self.prefs_path.read_text(encoding="utf-8"))
                if isinstance(data.get("pet_mode"), bool):
                    self.is_pet_mode = data["pet_mode"]
                if isinstance(data.get("pinned"), bool):
                    self.is_pinned = data["pinned"]
        except Exception:
            pass

    def _save_prefs(self) -> None:
        try:
            self.prefs_path.parent.mkdir(parents=True, exist_ok=True)
            self.prefs_path.write_text(
                json.dumps({"pet_mode": self.is_pet_mode, "pinned": self.is_pinned}, indent=2) + "\n",
                encoding="utf-8",
            )
        except Exception:
            pass

    def _position_window(self, initial: bool = False) -> None:
        w, h = (206, 220) if self.is_pet_mode else (386, 510)
        self.set_size_request(w, h)
        self.resize(w, h)
        display = Gdk.Display.get_default()
        if display is None:
            return
        mon = display.get_primary_monitor() or display.get_monitor(0)
        if mon is None:
            return
        work = mon.get_workarea()
        if initial:
            self.move(work.x + work.width - w - 20, work.y + work.height - h - 24)
        else:
            cx, cy = self.get_position()
            nx = max(work.x + 8, min(work.x + work.width - w - 12, cx))
            ny = max(work.y + 8, min(work.y + work.height - h - 12, cy))
            self.move(nx, ny)

    def current_mood(self) -> str:
        if not self.report:
            return "loading"
        s = self.report.get("summary") or {}
        if s.get("errors", 0) > 0 or s.get("ok", 0) < s.get("total", 0):
            return "alert"
        if s.get("warnings", 0) > 0:
            return "warn"
        return "happy"

    def compact_badge_text(self) -> str:
        if not self.report:
            return "巡检中…"
        s = self.report.get("summary") or {}
        ok, total = s.get("ok", 0), s.get("total", 0)
        if s.get("errors", 0) > 0:
            return f"{ok}/{total} 告警!"
        if s.get("warnings", 0) > 0:
            return f"{ok}/{total} 提醒"
        hosts = self.report.get("hosts") or []
        cc = hosts[0].get("expected_country", "") if hosts else ""
        return f"{ok}/{total} {cc}".strip() if cc else f"{ok}/{total} 全绿"

    def _attach_pet_interactions(self, evbox: Gtk.EventBox) -> None:
        evbox.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        evbox.connect("button-press-event", self._on_pet_press)
        evbox.connect("motion-notify-event", self._on_pet_motion)
        evbox.connect("button-release-event", self._on_pet_release)

    def _on_pet_press(self, _widget, ev) -> bool:
        if ev.button == 3:
            self._show_context_menu(ev)
            return True
        if ev.button == 1:
            self._drag_pressed = True
            self._drag_started = False
            self._drag_origin = (ev.x_root, ev.y_root)
            return True
        return False

    def _on_pet_motion(self, _widget, ev) -> bool:
        if self._drag_pressed and not self._drag_started:
            dx = abs(ev.x_root - self._drag_origin[0])
            dy = abs(ev.y_root - self._drag_origin[1])
            if dx >= 5.0 or dy >= 5.0:
                self._drag_started = True
                self._drag_pressed = False
                self.begin_move_drag(1, int(ev.x_root), int(ev.y_root), ev.time)
        return False

    def _on_pet_release(self, _widget, ev) -> bool:
        if ev.button == 1:
            was_click = self._drag_pressed and not self._drag_started
            self._drag_pressed = False
            self._drag_started = False
            if was_click:
                self.pet_mascot()
                return True
        return False

    def _on_header_drag_press(self, _widget, ev) -> bool:
        if ev.button == 1:
            self.begin_move_drag(1, int(ev.x_root), int(ev.y_root), ev.time)
            return True
        if ev.button == 3:
            self._show_context_menu(ev)
            return True
        return False

    def _show_context_menu(self, ev) -> None:
        menu = Gtk.Menu()
        items = [
            ("展开 / 切回萌宠模式", lambda *_: self.toggle_mode()),
            ("环境与一键安装", lambda *_: self.open_setup_tab()),
            ("立即刷新状态", lambda *_: (self.trigger_refresh(), self.trigger_doctor_refresh())),
            ("切换置顶" + (" ✓" if self.is_pinned else ""), lambda *_: self.toggle_pin()),
            ("退出 WardWidget", lambda *_: Gtk.main_quit()),
        ]
        for label, cb in items:
            mi = Gtk.MenuItem(label=label)
            mi.connect("activate", cb)
            menu.append(mi)
        menu.show_all()
        menu.popup_at_pointer(ev)

    def _rebuild_view(self) -> None:
        for child in list(self.root_box.get_children()):
            self.root_box.remove(child)
        self._pet_img = None
        self._header_img = None

        if self.is_pet_mode:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            box.set_margin_top(4)
            box.set_margin_bottom(4)
            box.set_margin_start(6)
            box.set_margin_end(6)

            self._bubble_lbl = Gtk.Label(label="")
            self._bubble_lbl.set_line_wrap(True)
            self._bubble_lbl.set_max_width_chars(22)
            self._bubble_lbl.set_justify(Gtk.Justification.CENTER)
            self._bubble_lbl.get_style_context().add_class("wnk-bubble")
            self._bubble_lbl.set_no_show_all(True)
            box.pack_start(self._bubble_lbl, False, False, 0)

            pet_ev = Gtk.EventBox()
            pet_ev.set_visible_window(False)
            pet_ev.set_tooltip_text("点我摸头互动♡ · 拖拽移动位置 · 右键菜单")
            self._pet_img = Gtk.Image()
            self._pet_img.set_size_request(118, 118)
            pet_ev.add(self._pet_img)
            self._attach_pet_interactions(pet_ev)
            box.pack_start(pet_ev, False, False, 0)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
            bar.set_halign(Gtk.Align.CENTER)
            self._pill_btn = Gtk.Button(label="● 巡检中… ▾")
            self._pill_btn.get_style_context().add_class("wnk-pill-btn")
            self._pill_btn.set_tooltip_text("点击展开多机状态与环境安装面板")
            self._pill_btn.connect("clicked", lambda *_: self.toggle_mode())
            bar.pack_start(self._pill_btn, False, False, 0)

            ref_btn = Gtk.Button(label="↻")
            ref_btn.get_style_context().add_class("wnk-round-btn")
            ref_btn.set_tooltip_text("立即刷新")
            ref_btn.connect("clicked", lambda *_: (self.trigger_refresh(), self.trigger_doctor_refresh()))
            bar.pack_start(ref_btn, False, False, 0)

            box.pack_start(bar, False, False, 2)
            self.root_box.pack_start(box, True, True, 0)
        else:
            shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            shell.get_style_context().add_class("wnk-card-shell")

            # Header
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
            hdr_pet_ev = Gtk.EventBox()
            hdr_pet_ev.set_visible_window(False)
            hdr_pet_ev.set_tooltip_text("摸摸结界喵♡")
            self._header_img = Gtk.Image()
            self._header_img.set_size_request(46, 46)
            hdr_pet_ev.add(self._header_img)
            self._attach_pet_interactions(hdr_pet_ev)
            hdr.pack_start(hdr_pet_ev, False, False, 0)

            drag_ev = Gtk.EventBox()
            drag_ev.set_visible_window(False)
            drag_ev.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            drag_ev.connect("button-press-event", self._on_header_drag_press)
            drag_ev.set_tooltip_text("按住此处拖动窗口")
            tbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            tbox.set_valign(Gtk.Align.CENTER)
            self._card_title = Gtk.Label(xalign=0.0)
            self._card_title.get_style_context().add_class("wnk-title")
            self._card_sub = Gtk.Label(xalign=0.0)
            self._card_sub.get_style_context().add_class("wnk-sub")
            tbox.pack_start(self._card_title, False, False, 0)
            tbox.pack_start(self._card_sub, False, False, 0)
            drag_ev.add(tbox)
            hdr.pack_start(drag_ev, True, True, 0)

            for icon, tip, cb in (
                ("🐾", "切回迷你桌面萌宠", lambda *_: self.toggle_mode()),
                ("📌", "切换置顶", lambda *_: self.toggle_pin()),
                ("↻", "立即刷新", lambda *_: (self.trigger_refresh(), self.trigger_doctor_refresh())),
                ("×", "退出", lambda *_: Gtk.main_quit()),
            ):
                b = Gtk.Button(label=icon)
                b.get_style_context().add_class("wnk-round-btn")
                b.set_tooltip_text(tip)
                b.connect("clicked", cb)
                hdr.pack_start(b, False, False, 0)
            shell.pack_start(hdr, False, False, 0)

            # 2-Tab switcher
            tab_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            tab_row.set_homogeneous(True)
            self._tab_mon_btn = Gtk.Button(label="状态监控")
            self._tab_mon_btn.get_style_context().add_class("wnk-tab")
            self._tab_mon_btn.connect("clicked", lambda *_: self._set_tab(0))
            self._tab_setup_btn = Gtk.Button(label="环境与安装")
            self._tab_setup_btn.get_style_context().add_class("wnk-tab")
            self._tab_setup_btn.connect("clicked", lambda *_: self._set_tab(1))
            tab_row.pack_start(self._tab_mon_btn, True, True, 0)
            tab_row.pack_start(self._tab_setup_btn, True, True, 0)
            shell.pack_start(tab_row, False, False, 0)

            # Notice banner
            self._notice_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self._notice_box.set_no_show_all(True)
            self._notice_lbl = Gtk.Label(xalign=0.0)
            self._notice_lbl.set_line_wrap(True)
            self._notice_lbl.set_max_width_chars(38)
            close_n = Gtk.Button(label="×")
            close_n.get_style_context().add_class("wnk-link-btn")
            close_n.connect("clicked", lambda *_: self._clear_notice())
            self._notice_box.pack_start(self._notice_lbl, True, True, 0)
            self._notice_box.pack_end(close_n, False, False, 0)
            shell.pack_start(self._notice_box, False, False, 0)

            # Pet dialogue banner
            self._card_bubble_lbl = Gtk.Label(xalign=0.0)
            self._card_bubble_lbl.set_line_wrap(True)
            self._card_bubble_lbl.get_style_context().add_class("wnk-bubble")
            self._card_bubble_lbl.set_no_show_all(True)
            shell.pack_start(self._card_bubble_lbl, False, False, 0)

            # Scrollable body
            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sc.set_vexpand(True)
            self._body_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            sc.add(self._body_box)
            shell.pack_start(sc, True, True, 0)

            # Footer
            foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            hint = Gtk.Label(label="workstation-net-kit · Linux 原生单实例", xalign=0.0)
            hint.get_style_context().add_class("wnk-sub")
            quit_btn = Gtk.Button(label="退出")
            quit_btn.get_style_context().add_class("wnk-link-btn")
            quit_btn.connect("clicked", lambda *_: Gtk.main_quit())
            foot.pack_start(hint, True, True, 0)
            foot.pack_end(quit_btn, False, False, 0)
            shell.pack_start(foot, False, False, 0)

            self.root_box.pack_start(shell, True, True, 0)

        self.show_all()
        self._update_ui()

    def _refresh_mascot_image(self) -> None:
        mood = self.current_mood()
        if self._pet_img is not None:
            pb = render_mascot_pixbuf(118, mood, self.anim_phase, self.is_petted, self.is_blinking)
            self._pet_img.set_from_pixbuf(pb)
        if self._header_img is not None:
            pb = render_mascot_pixbuf(46, mood, self.anim_phase, self.is_petted, self.is_blinking)
            self._header_img.set_from_pixbuf(pb)

    def _on_anim_tick(self) -> bool:
        if not self.get_visible():
            return True
        self.anim_phase += 0.22
        self.blink_ticks += 1
        if self.blink_ticks == 34:
            self.is_blinking = True
        elif self.blink_ticks >= 36:
            self.is_blinking = False
            self.blink_ticks = 0
        self._refresh_mascot_image()
        return True

    def _reschedule_poll(self) -> None:
        if self._poll_id is not None:
            GLib.source_remove(self._poll_id)
        secs = 30 if self.get_visible() else 120
        self._poll_id = GLib.timeout_add_seconds(secs, self._on_poll_tick)

    def _on_poll_tick(self) -> bool:
        self.trigger_refresh()
        return True

    def toggle_mode(self) -> None:
        self.is_pet_mode = not self.is_pet_mode
        self._save_prefs()
        self._rebuild_view()
        self._position_window(initial=False)

    def open_setup_tab(self) -> None:
        self.active_tab = 1
        if self.is_pet_mode:
            self.toggle_mode()
        else:
            self._update_ui()
        self.trigger_doctor_refresh()

    def _set_tab(self, idx: int) -> None:
        self.active_tab = idx
        if idx == 1 and self.doctor is None:
            self.trigger_doctor_refresh()
        self._update_ui()

    def toggle_pin(self) -> None:
        self.is_pinned = not self.is_pinned
        self.set_keep_above(self.is_pinned)
        self._save_prefs()

    def _clear_notice(self) -> None:
        self.action_notice = None
        self._update_ui()

    def pet_mascot(self) -> None:
        if self._pet_reset_id is not None:
            GLib.source_remove(self._pet_reset_id)
        self.is_petted = True
        mood = self.current_mood()
        if mood == "happy":
            doc_sum = (self.doctor or {}).get("summary") or {}
            if doc_sum and not doc_sum.get("all_ready", True):
                rem = int(doc_sum.get("total", 0)) - int(doc_sum.get("ready", 0))
                self.pet_bubble = f"还有 {rem} 项环境待配置，点下方胶囊切到「环境与安装」喵～"
            else:
                self.pet_bubble = HAPPY_LINES[self.happy_idx % len(HAPPY_LINES)]
                self.happy_idx += 1
        elif mood == "warn":
            self.pet_bubble = "有一点小提醒喵，点下面看看～"
        elif mood == "alert":
            self.pet_bubble = "喵呜！检测到告警，快点展开修好！"
        else:
            self.pet_bubble = "正在竖起耳朵听结界信号…"
        self._update_ui()
        self._pet_reset_id = GLib.timeout_add(3200, self._reset_pet)

    def _reset_pet(self) -> bool:
        self._pet_reset_id = None
        self.is_petted = False
        self.pet_bubble = None
        self._update_ui()
        return False

    def trigger_refresh(self) -> None:
        if self.is_refreshing:
            return
        self.is_refreshing = True

        def worker():
            script = self.repo_dir / "bin" / "wnk-fleet-probe.py"
            parsed = None
            err = ""
            try:
                res = subprocess.run(
                    [sys.executable, "-B", str(script), "--config", str(self.config_path)],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    stdin=subprocess.DEVNULL,
                )
                raw = (res.stdout or "").strip()
                if raw:
                    parsed = json.loads(raw)
                else:
                    err = (res.stderr or f"rc={res.returncode}").strip()
            except Exception as exc:
                err = str(exc)

            def finish():
                self.is_refreshing = False
                if isinstance(parsed, dict):
                    self.report = parsed
                    now = time.strftime("%H:%M:%S")
                    self.last_updated_text = f"{now} · 30s · {parsed.get('elapsed_ms', 0)}ms"
                else:
                    self.last_updated_text = f"巡检异常: {err or '输出不可读'}"
                self._update_ui()
                return False

            GLib.idle_add(finish)

        threading.Thread(target=worker, daemon=True).start()

    def trigger_doctor_refresh(self) -> None:
        if self.is_doctor_refreshing:
            return
        self.is_doctor_refreshing = True

        def worker():
            script = self.repo_dir / "bin" / "wnk-env.py"
            parsed = None
            try:
                if script.is_file():
                    res = subprocess.run(
                        [sys.executable, "-B", str(script), "doctor", "--config", str(self.config_path)],
                        capture_output=True,
                        text=True,
                        timeout=15,
                        stdin=subprocess.DEVNULL,
                    )
                    raw = (res.stdout or "").strip()
                    if raw:
                        parsed = json.loads(raw)
            except Exception:
                pass

            def finish():
                self.is_doctor_refreshing = False
                if isinstance(parsed, dict):
                    self.doctor = parsed
                self._update_ui()
                return False

            GLib.idle_add(finish)

        threading.Thread(target=worker, daemon=True).start()

    def install_component(self, item: dict) -> None:
        if self.installing_comp is not None:
            return
        plan = item.get("install_plan") or {}
        cmd_disp = plan.get("cmd_display") or ""
        url = plan.get("url") or ""
        if not plan.get("auto_supported"):
            if cmd_disp:
                cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
                cb.set_text(cmd_disp, -1)
            if url:
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
                self.action_is_error = False
                self.action_notice = f"已打开 {item.get('name')} 官方页面，并复制安装命令到剪贴板"
            else:
                self.action_is_error = False
                self.action_notice = f"已复制安装命令：{cmd_disp}"
            self._update_ui()
            return

        comp = str(item.get("component") or "")
        label = str(item.get("name") or comp)
        self.installing_comp = comp
        self.action_is_error = False
        self.action_notice = f"正在通过官方源安装 {label}…"
        self._update_ui()

        def worker():
            script = self.repo_dir / "bin" / "wnk-env.py"
            ok = False
            msg = ""
            try:
                res = subprocess.run(
                    [sys.executable, "-B", str(script), "install", comp, "--config", str(self.config_path)],
                    capture_output=True,
                    text=True,
                    timeout=300,
                    stdin=subprocess.DEVNULL,
                )
                raw = (res.stdout or "").strip()
                if raw:
                    out = json.loads(raw)
                    ok = bool(out.get("ok"))
                    msg = str(out.get("message") or ("安装完成" if ok else "安装未完成"))
                else:
                    ok = res.returncode == 0
                    msg = (res.stderr or "").strip() or ("安装完成" if ok else "安装失败")
            except Exception as exc:
                ok = False
                msg = str(exc)

            def finish():
                self.installing_comp = None
                self.action_is_error = not ok
                self.action_notice = msg
                self._update_ui()
                self.trigger_doctor_refresh()
                self.trigger_refresh()
                return False

            GLib.idle_add(finish)

        threading.Thread(target=worker, daemon=True).start()

    def open_web_setup_wizard(self) -> None:
        ui_script = self.repo_dir / "bin" / "wnk-ui.py"
        if not ui_script.is_file():
            self.action_is_error = True
            self.action_notice = "未找到 bin/wnk-ui.py"
            self._update_ui()
            return
        try:
            subprocess.Popen(
                [sys.executable, "-B", str(ui_script), "--app", "--open-setup", "--config", str(self.config_path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.action_is_error = False
            self.action_notice = "已打开本地配置向导（VPS 节点仅存本机 0600，不进 Git）"
        except Exception as exc:
            self.action_is_error = True
            self.action_notice = f"打开向导失败: {exc}"
        self._update_ui()

    def _update_ui(self) -> None:
        mood = self.current_mood()
        badge = self.compact_badge_text()

        if self.is_pet_mode:
            if self._bubble_lbl is not None:
                if self.pet_bubble:
                    self._bubble_lbl.set_text(self.pet_bubble)
                    self._bubble_lbl.show()
                else:
                    self._bubble_lbl.hide()
            if self._pill_btn is not None:
                dot = "●"
                self._pill_btn.set_label(f"{dot} {badge} ▾")
                sc = self._pill_btn.get_style_context()
                sc.remove_class("wnk-pill-warn")
                sc.remove_class("wnk-pill-alert")
                if mood == "warn":
                    sc.add_class("wnk-pill-warn")
                elif mood == "alert":
                    sc.add_class("wnk-pill-alert")
            self._refresh_mascot_image()
            return

        self._refresh_mascot_image()

        if self._card_title is not None:
            prefix = "结界全绿 · " if mood == "happy" else ("结界警戒 · " if mood == "alert" else "结界巡检 · ")
            self._card_title.set_text(prefix + badge)
        if self._card_sub is not None:
            self._card_sub.set_text(self.last_updated_text)

        if self._tab_mon_btn is not None and self._tab_setup_btn is not None:
            self._tab_mon_btn.set_label(f"状态监控 · {badge}")
            doc_sum = (self.doctor or {}).get("summary")
            doc_tag = f"{doc_sum.get('ready', 0)}/{doc_sum.get('total', 0)}" if doc_sum else "检测中"
            self._tab_setup_btn.set_label(f"环境与安装 · {doc_tag}")
            for idx, btn in ((0, self._tab_mon_btn), (1, self._tab_setup_btn)):
                sc = btn.get_style_context()
                if self.active_tab == idx:
                    sc.add_class("wnk-tab-active")
                else:
                    sc.remove_class("wnk-tab-active")

        if self._notice_box is not None and self._notice_lbl is not None:
            if self.action_notice:
                self._notice_lbl.set_text(self.action_notice)
                sc = self._notice_box.get_style_context()
                sc.remove_class("wnk-notice-ok")
                sc.remove_class("wnk-notice-err")
                sc.add_class("wnk-notice-err" if self.action_is_error else "wnk-notice-ok")
                self._notice_box.show_all()
            else:
                self._notice_box.hide()

        if self._card_bubble_lbl is not None:
            if self.pet_bubble:
                self._card_bubble_lbl.set_text("🐾 " + self.pet_bubble)
                self._card_bubble_lbl.show()
            else:
                self._card_bubble_lbl.hide()

        if self._body_box is not None:
            for ch in list(self._body_box.get_children()):
                self._body_box.remove(ch)
            if self.active_tab == 0:
                self._populate_hosts_tab(self._body_box)
            else:
                self._populate_setup_tab(self._body_box)
            self._body_box.show_all()

    def _make_chip(self, text: str, kind: str) -> Gtk.Label:
        lbl = Gtk.Label(label=text)
        lbl.get_style_context().add_class(f"wnk-chip-{kind}")
        return lbl

    def _populate_hosts_tab(self, parent: Gtk.Box) -> None:
        hosts = (self.report or {}).get("hosts") or []
        if not hosts:
            lbl = Gtk.Label(label="正在并发巡检网络结界…")
            lbl.get_style_context().add_class("wnk-sub")
            lbl.set_margin_top(26)
            parent.pack_start(lbl, False, False, 0)
            return

        for h in hosts:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            card.get_style_context().add_class("wnk-host-card")
            if not h.get("ok"):
                card.get_style_context().add_class("wnk-host-card-err")

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            dot = "🟢" if h.get("ok") else ("🟠" if h.get("status") == "warn" else "🔴")
            nm = Gtk.Label(label=f"{dot} {h.get('name', h.get('id'))}", xalign=0.0)
            nm.get_style_context().add_class("wnk-host-name")
            plat = Gtk.Label(label=str(h.get("platform", "")), xalign=0.0)
            plat.get_style_context().add_class("wnk-host-meta")
            top.pack_start(nm, False, False, 0)
            top.pack_start(plat, False, False, 0)

            if h.get("reachable") and h.get("controller_ok"):
                rtxt = f"{h.get('pinned_now') or '?'} ({h.get('alive_nodes', 0)})"
                rkind = "ok" if h.get("pinned_ok") else "err"
            else:
                rtxt = "代理异常" if h.get("reachable") else "离线"
                rkind = "err"
            top.pack_end(self._make_chip(rtxt, rkind), False, False, 0)
            card.pack_start(top, False, False, 0)

            chips = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
            chips.pack_start(
                self._make_chip(
                    f":{h.get('port', 7897)} {'UP' if h.get('listening') else 'DOWN'}",
                    "ok" if h.get("listening") else "err",
                ),
                False,
                False,
                0,
            )
            chips.pack_start(
                self._make_chip(
                    "防漏锁死" if h.get("fail_closed_groups") else "回退风险",
                    "ok" if h.get("fail_closed_groups") else "err",
                ),
                False,
                False,
                0,
            )
            rk, rs = str(h.get("router_kind", "none")), str(h.get("router_state", "unchecked"))
            r_lbl = "系统代理" if (rk == "none" and rs == "not-configured") else f"{rk}: {rs}"
            r_cls = "ok" if rs == "active" else ("muted" if rs == "not-configured" else "warn")
            chips.pack_start(self._make_chip(r_lbl, r_cls), False, False, 0)
            card.pack_start(chips, False, False, 0)

            meta = Gtk.Label(
                label=(
                    f"TS {'EXIT!' if h.get('tailscale_exit') else h.get('tailscale_source', 'cli')}"
                    f" · 远控直连 {'✓' if h.get('remote_bypass_ok') else '✗'}"
                    f" · IPv6 {'关' if h.get('ipv6_off') else '开'}"
                    f" · {h.get('elapsed_ms', 0)}ms"
                ),
                xalign=0.0,
            )
            meta.get_style_context().add_class("wnk-host-meta")
            card.pack_start(meta, False, False, 0)

            for iss in (h.get("issues") or [])[:3]:
                il = Gtk.Label(label=f"• {iss}", xalign=0.0)
                il.set_line_wrap(True)
                il.get_style_context().add_class("wnk-issue")
                card.pack_start(il, False, False, 0)

            parent.pack_start(card, False, False, 0)

    def _populate_setup_tab(self, parent: Gtk.Box) -> None:
        doc_sum = (self.doctor or {}).get("summary")
        top_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        top_card.get_style_context().add_class("wnk-host-card")
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        t1 = Gtk.Label(
            label=(
                "正在检查本机组件…"
                if not doc_sum
                else (
                    f"本机环境已全部就绪 ({doc_sum.get('ready')}/{doc_sum.get('total')})"
                    if doc_sum.get("all_ready")
                    else f"本机环境就绪 {doc_sum.get('ready')}/{doc_sum.get('total')}"
                )
            ),
            xalign=0.0,
        )
        t1.get_style_context().add_class("wnk-host-name")
        t2 = Gtk.Label(label="官方源一键安装；VPS 仅存本机 0600，不进 Git", xalign=0.0)
        t2.get_style_context().add_class("wnk-host-meta")
        left.pack_start(t1, False, False, 0)
        left.pack_start(t2, False, False, 0)
        top_card.pack_start(left, True, True, 0)

        vps_btn = Gtk.Button(label="填写 VPS")
        vps_btn.get_style_context().add_class("wnk-action-primary")
        vps_btn.set_valign(Gtk.Align.CENTER)
        vps_btn.connect("clicked", lambda *_: self.open_web_setup_wizard())
        top_card.pack_end(vps_btn, False, False, 0)
        parent.pack_start(top_card, False, False, 0)

        items = (self.doctor or {}).get("items") or []
        if not items:
            lbl = Gtk.Label(label="正在扫描 Tailscale / mihomo / 路由器 / VPS 节点…")
            lbl.get_style_context().add_class("wnk-sub")
            lbl.set_margin_top(16)
            parent.pack_start(lbl, False, False, 0)
            return

        for item in items:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.get_style_context().add_class("wnk-host-card")
            st = str(item.get("status", "missing"))
            dot = "🟢" if st == "ready" else ("🟠" if st == "warn" else ("⚪" if st == "optional" else "🔴"))
            info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            nm = Gtk.Label(label=f"{dot} {item.get('name', item.get('id'))}", xalign=0.0)
            nm.get_style_context().add_class("wnk-host-name")
            det = Gtk.Label(label=str(item.get("detail", "")), xalign=0.0)
            det.set_line_wrap(True)
            det.set_max_width_chars(30)
            det.get_style_context().add_class("wnk-host-meta")
            info.pack_start(nm, False, False, 0)
            info.pack_start(det, False, False, 0)
            row.pack_start(info, True, True, 0)

            item_id = item.get("id")
            plan = item.get("install_plan") or {}
            if item_id == "vps_nodes":
                b = Gtk.Button(label="修改 VPS" if item.get("ready") else "填写 VPS")
                b.get_style_context().add_class("wnk-action-secondary" if item.get("ready") else "wnk-action-primary")
                b.set_valign(Gtk.Align.CENTER)
                b.connect("clicked", lambda *_: self.open_web_setup_wizard())
                row.pack_end(b, False, False, 0)
            elif item_id == "verify_gate":
                b = Gtk.Button(label="重新检测")
                b.get_style_context().add_class("wnk-action-secondary")
                b.set_valign(Gtk.Align.CENTER)
                b.connect("clicked", lambda *_: (self.trigger_refresh(), self.trigger_doctor_refresh()))
                row.pack_end(b, False, False, 0)
            elif item.get("ready"):
                chip = self._make_chip("已就绪", "ok")
                chip.set_valign(Gtk.Align.CENTER)
                row.pack_end(chip, False, False, 0)
            elif plan:
                busy = self.installing_comp == item.get("component")
                lbl = "安装中…" if busy else ("一键安装" if plan.get("auto_supported") else ("官方下载" if plan.get("url") else "复制命令"))
                b = Gtk.Button(label=lbl)
                b.get_style_context().add_class("wnk-action-primary")
                b.set_sensitive(self.installing_comp is None)
                b.set_valign(Gtk.Align.CENTER)
                b.connect("clicked", lambda *_args, it=item: self.install_component(it))
                row.pack_end(b, False, False, 0)
            else:
                chip = self._make_chip("可选" if st == "optional" else "待配置", "muted" if st == "optional" else "warn")
                chip.set_valign(Gtk.Align.CENTER)
                row.pack_end(chip, False, False, 0)

            parent.pack_start(row, False, False, 0)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Native Linux GTK3+Cairo desktop pet widget for workstation-net-kit.")
    ap.add_argument("--config", default=os.environ.get("WNK_CONFIG") or str(DEFAULT_CONFIG))
    ap.add_argument("--repo", default=os.environ.get("WNK_REPO_DIR") or str(REPO_ROOT))
    ap.add_argument("--lock", default=str(DEFAULT_LOCK))
    args = ap.parse_args(argv)

    lock_fp = acquire_single_instance(Path(args.lock).expanduser())
    if lock_fp is None:
        print("[ward_widget] Already running (single-instance lock held).")
        return 0

    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )

    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, Gtk.main_quit)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, Gtk.main_quit)

    win = LinuxWardWindow(
        repo_dir=Path(args.repo).expanduser().resolve(),
        config_path=Path(args.config).expanduser(),
        prefs_path=DEFAULT_PREFS,
    )
    win.show_all()
    try:
        Gtk.main()
    finally:
        try:
            lock_fp.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
