#!/usr/bin/env python3
"""SC Seamless Banner Tool.

A small GUI for making a SoundCloud banner and profile picture that
line up seamlessly.

Workflow
  1. Pick a background image. It is shown inside the 2480 x 520 SoundCloud
     banner crop; drag it to move it, and use the mouse wheel, the corner
     handles or the size slider to resize it.
  2. Pick a logo (a PNG with a transparent background). It is placed over the
     profile-picture spot, which is the 400 x 400 square 60 px from the top
     and 60 px from the left of the banner. Move and resize it as you like.
  3. Export. Two PNGs are written: the banner (2480 x 520) and the profile
     picture, which is exactly the part of the banner under the avatar, so
     the two images meet without a seam on your SoundCloud page.

Requires Python 3 with Tkinter and Pillow (pip install pillow).
"""

import os
from math import ceil, floor
import sys
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageTk
except ImportError:  # pragma: no cover - shown to the user at start-up
    sys.stderr.write("This program needs Pillow: pip install pillow\n")
    raise

# --- SoundCloud geometry (in banner pixels) ---------------------------------
BANNER_W, BANNER_H = 2480, 520
AVATAR_X, AVATAR_Y, AVATAR_SIZE = 60, 60, 400

# Logo glow: the same four stacked shadows as the hero text on tmasha.github.io
# (CSS text-shadow: 0 0 2px .9, 0 1px 4px .9, 0 0 14px .75, 0 2px 28px .85),
# doubled because SoundCloud shows the banner at half size on desktop.
# Each entry: (y offset, blur radius, opacity), in banner pixels.
GLOW_STACK = [
    (0, 4, 0.90),
    (2, 8, 0.90),
    (0, 28, 0.75),
    (4, 56, 0.85),
]

# Approximate area SoundCloud covers with the name / location labels on
# desktop, shown only as an optional guide.
LABEL_GUIDES = [
    (520, 60, 300, 56),   # display name
    (520, 128, 420, 40),  # second line (username / link)
    (520, 180, 360, 40),  # location
]

IMAGE_TYPES = [
    ("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff"),
    ("All files", "*.*"),
]

VIEW_MARGIN = 0.12      # workspace shown around the banner, as a fraction of its width
HANDLE = 7              # half size of resize handles, in screen pixels
MIN_SCALE, MAX_SCALE = 0.01, 40.0

try:
    LANCZOS = Image.Resampling.LANCZOS
    BILINEAR = Image.Resampling.BILINEAR
except AttributeError:  # Pillow < 9.1
    LANCZOS = Image.LANCZOS
    BILINEAR = Image.BILINEAR


def load_image(path):
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    return img.convert("RGBA")


class Layer:
    """An image placed on the banner. x, y: top-left corner in banner pixels;
    scale: banner pixels per source pixel."""

    def __init__(self, name, image, path):
        self.name = name
        self.image = image
        self.path = path
        self.x = 0.0
        self.y = 0.0
        self.scale = 1.0
        # Effects (used for the logo).
        self.blend = "normal"        # "normal" or "invert" (inverts what's behind)
        self.opacity = 1.0
        # Colour modes: "auto", "black", "white" or "custom" (then *_custom is used);
        # *_rgb is the resolved colour, set by the app before rendering.
        self.glow_on = False
        self.glow_mode = "auto"
        self.glow_custom = (255, 85, 0)
        self.glow_size = 1.0         # scales the blur of every shadow
        self.glow_strength = 1.0
        self.glow_drop = 1.0         # scales how far the shadows fall downwards
        self.glow_rgb = (0, 0, 0)
        self.outline_on = False
        self.outline_mode = "auto"
        self.outline_custom = (255, 85, 0)
        self.outline_width = 6.0     # banner pixels
        self.outline_softness = 0.0  # banner pixels of blur on the outline
        self.outline_opacity = 1.0
        self.outline_rgb = (0, 0, 0)

    @property
    def has_effects(self):
        return self.glow_on or (self.outline_on and self.outline_width > 0)

    def source_for(self, out_per_src):
        """A copy of the image shrunk by a power of two that still has at least
        as many pixels as needed when drawn at out_per_src output pixels per
        source pixel. Used for the on-screen preview."""
        if not hasattr(self, "_mips"):
            self._mips = [self.image]
        level = 0
        while out_per_src * (2 ** (level + 1)) <= 1.0:
            if level + 1 >= len(self._mips):
                prev = self._mips[-1]
                if min(prev.size) < 64:
                    break
                self._mips.append(prev.reduce(2))
            level += 1
        return self._mips[level]

    def effects_reach(self):
        """How far the outline and glow reach past the logo, in banner pixels."""
        reach = 0.0
        if self.outline_on:
            reach += self.outline_width + 1.5 * self.outline_softness
        if self.glow_on:
            reach += max(abs(dy) * self.glow_drop + 1.5 * blur
                         for dy, blur, _ in GLOW_STACK) * self.glow_size
        return reach

    def mean_luminance(self):
        """Average brightness (0-255) of the visible pixels of the image."""
        if not hasattr(self, "_mean_lum"):
            small = self.image.copy()
            small.thumbnail((128, 128))
            lum = small.convert("L").tobytes()
            alpha = small.getchannel("A").tobytes()
            total = sum(alpha)
            self._mean_lum = (sum(l * a for l, a in zip(lum, alpha)) / total) if total else 255
        return self._mean_lum

    @property
    def w(self):
        return self.image.width * self.scale

    @property
    def h(self):
        return self.image.height * self.scale

    def contains(self, bx, by):
        return self.x <= bx <= self.x + self.w and self.y <= by <= self.y + self.h

    def set_scale(self, scale, ax=None, ay=None):
        """Change scale keeping the banner point (ax, ay) fixed (default: centre)."""
        scale = max(MIN_SCALE, min(MAX_SCALE, scale))
        if ax is None:
            ax, ay = self.x + self.w / 2, self.y + self.h / 2
        fx = (ax - self.x) / self.w
        fy = (ay - self.y) / self.h
        self.scale = scale
        self.x = ax - fx * self.w
        self.y = ay - fy * self.h

    def fit(self, box, cover):
        """Fit the layer to box=(x, y, w, h): cover fills it, otherwise contain."""
        bx, by, bw, bh = box
        sx, sy = bw / self.image.width, bh / self.image.height
        self.scale = max(sx, sy) if cover else min(sx, sy)
        self.x = bx + (bw - self.w) / 2
        self.y = by + (bh - self.h) / 2

    def center_on(self, box):
        bx, by, bw, bh = box
        self.x = bx + (bw - self.w) / 2
        self.y = by + (bh - self.h) / 2


def _place(layer, region, out_w, out_h, resample, preview=False):
    """Resample the part of `layer` that falls in `region` = (x, y, w, h), in
    banner pixels, drawn at out_w x out_h. Returns (image, x, y): the piece and
    where it goes in the output, or None if the layer is not in the region.

    Every output pixel maps to the same source position whatever the region,
    so the banner and the profile picture are sampled identically. With
    preview=True a pre-shrunk copy of the source is used, which is much faster."""
    rx, ry, rw, rh = region
    fx, fy = out_w / rw, out_h / rh
    # The layer's exact edges in output pixels.
    lx0, ly0 = (layer.x - rx) * fx, (layer.y - ry) * fy
    lx1, ly1 = lx0 + layer.w * fx, ly0 + layer.h * fy
    # Whole output pixels covered by it.
    dx0, dy0 = max(0, ceil(lx0 - 1e-6)), max(0, ceil(ly0 - 1e-6))
    dx1, dy1 = min(out_w, floor(lx1 + 1e-6)), min(out_h, floor(ly1 + 1e-6))
    if dx1 <= dx0 or dy1 <= dy0:
        return None
    src = layer.source_for(layer.scale * fx) if preview else layer.image
    kx = layer.image.width / src.width    # full-size pixels per pixel of `src`
    ky = layer.image.height / src.height
    sx, sy = fx * layer.scale * kx, fy * layer.scale * ky  # output px per src px
    box = (max(0.0, (dx0 - lx0) / sx), max(0.0, (dy0 - ly0) / sy),
           min(float(src.width), (dx1 - lx0) / sx), min(float(src.height), (dy1 - ly0) / sy))
    if box[2] <= box[0] or box[3] <= box[1]:
        return None
    return src.resize((dx1 - dx0, dy1 - dy0), resample, box=box), dx0, dy0


def _scale_alpha(mask, factor):
    """Multiply an L image by factor (0..1+), clamped to 255."""
    if 0.999 <= factor <= 1.001:
        return mask
    lut = [min(255, int(v * factor + 0.5)) for v in range(256)]
    return mask.point(lut)


def _blur(mask, sigma, quick):
    """Gaussian blur. Large blurs run on a shrunk copy: a soft glow looks the
    same and it is many times faster. Quick (preview) shrinks further."""
    if sigma <= 0.3:
        return mask
    step = int(sigma / (2.5 if quick else 6.0))
    if step < 2:
        return mask.filter(ImageFilter.GaussianBlur(sigma))
    w, h = mask.size
    small = mask.resize((max(1, w // step), max(1, h // step)), BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(sigma / step))
    return small.resize((w, h), BILINEAR)


# Threshold for growing a shape with a blur: a straight edge blurred with
# sigma = r / 2 falls to about 2.3% (6/255) at distance r from the edge.
_GROW_LUT = [255 if v >= 6 else v * 42 for v in range(256)]


def _grow(mask, radius):
    """Grow (dilate) a shape by `radius` pixels with round corners. Done in a
    few blur-and-threshold steps so thin strokes grow as much as thick ones."""
    if radius < 0.5:
        return mask
    steps = max(1, min(4, int(ceil(radius / 4.0))))
    for _ in range(steps):
        grown = mask.filter(ImageFilter.GaussianBlur(radius / steps / 2.0)).point(_GROW_LUT)
        mask = ImageChops.lighter(mask, grown)
    return mask


def _solid(mask, rgb, factor):
    """An RGBA image of colour `rgb` with `mask` (scaled by factor) as alpha."""
    im = Image.new("RGBA", mask.size, rgb + (0,))
    im.putalpha(_scale_alpha(mask, factor))
    return im


def _make_glow(alpha, layer, f, quick):
    """Build the glow for a layer from its alpha mask (an L image in output
    pixels; f = output pixels per banner pixel)."""
    k = layer.glow_size * f
    total = None
    for dy, blur, strength in GLOW_STACK:
        m = alpha
        shift = int(round(dy * layer.glow_drop * k))
        if shift:
            m = Image.new("L", alpha.size, 0)
            m.paste(alpha, (0, shift))
        m = _scale_alpha(_blur(m, blur * k / 2.0, quick),  # CSS blur radius = 2 sigma
                         strength * layer.glow_strength * layer.opacity)
        # Stack the shadows: a over b = a + b * (1 - a).
        total = m if total is None else ImageChops.add(
            m, ImageChops.multiply(total, ImageChops.invert(m)))
    glow = Image.new("RGBA", alpha.size, layer.glow_rgb + (0,))
    glow.putalpha(total)
    return glow


def _composite_at(out, im, x, y):
    """alpha_composite `im` onto `out` with its top-left at (x, y), clipped."""
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(out.width, x + im.width), min(out.height, y + im.height)
    if x1 > x0 and y1 > y0:
        out.alpha_composite(im, (x0, y0), (x0 - x, y0 - y, x1 - x, y1 - y))


def render(layers, region, out_w, out_h, fill=(0, 0, 0, 0), resample=LANCZOS,
           preview=False, base=None):
    """Render the part `region` = (x, y, w, h) of the banner, in banner pixels,
    to an RGBA image of out_w x out_h (drawn over `base` if given), with each
    layer's glow, opacity and blend style applied."""
    rx, ry, rw, rh = region
    f = out_w / rw
    out = base if base is not None else Image.new("RGBA", (out_w, out_h), fill)
    for layer in layers:
        if layer is None:
            continue
        if layer.has_effects:
            # Include the parts of the logo just outside the region, so their
            # outline and glow still reach into it (keeps the avatar seamless).
            m = int(ceil(layer.effects_reach() * f)) + 2
            padded = (rx - m / f, ry - m / f, rw + 2 * m / f, rh + 2 * m / f)
            placed = _place(layer, padded, out_w + 2 * m, out_h + 2 * m, resample, preview)
            if placed is None:
                continue
            piece, px, py = placed
            px, py = px - m, py - m
            alpha = Image.new("L", (piece.width + 2 * m, piece.height + 2 * m), 0)
            alpha.paste(piece.getchannel("A"), (m, m))
            shape, outline = alpha, None
            if layer.outline_on and layer.outline_width > 0:
                outline = _grow(alpha, layer.outline_width * f)
                if layer.outline_softness > 0:
                    outline = _blur(outline, layer.outline_softness * f / 2.0, preview)
                shape = ImageChops.lighter(alpha, outline)
            if layer.glow_on:
                _composite_at(out, _make_glow(shape, layer, f, preview), px - m, py - m)
            if outline is not None:
                _composite_at(out, _solid(outline, layer.outline_rgb,
                                          layer.outline_opacity * layer.opacity), px - m, py - m)
        else:
            placed = _place(layer, region, out_w, out_h, resample, preview)
            if placed is None:
                continue
            piece, px, py = placed
        alpha = _scale_alpha(piece.getchannel("A"), layer.opacity)
        if layer.blend == "invert":
            # Show the inverse of whatever is behind, in the logo's shape.
            x0, y0 = max(0, px), max(0, py)
            x1, y1 = min(out_w, px + piece.width), min(out_h, py + piece.height)
            if x1 <= x0 or y1 <= y0:
                continue
            behind = out.crop((x0, y0, x1, y1))
            inverted = ImageOps.invert(behind.convert("RGB")).convert("RGBA")
            inverted.putalpha(behind.getchannel("A"))
            mask = alpha.crop((x0 - px, y0 - py, x1 - px, y1 - py))
            out.paste(Image.composite(inverted, behind, mask), (x0, y0))
        else:
            piece.putalpha(alpha)
            _composite_at(out, piece, px, py)
    return out


def checkerboard(w, h, size=12):
    img = Image.new("RGBA", (w, h), (58, 58, 64, 255))
    d = ImageDraw.Draw(img)
    for yy in range(0, h, size):
        for xx in range((yy // size % 2) * size, w, size * 2):
            d.rectangle([xx, yy, xx + size - 1, yy + size - 1], fill=(72, 72, 80, 255))
    return img


class App:
    def __init__(self, root):
        self.root = root
        root.title("SC Seamless Banner Tool")
        root.geometry("1500x760")
        root.minsize(900, 520)

        self.background = None
        self.logo = None
        self.active = None          # the layer being edited
        self.drag = None            # current mouse drag state
        self.view_scale = 1.0       # screen pixels per banner pixel
        self.view_ox = 0.0          # screen position of banner (0, 0)
        self.view_oy = 0.0
        self._checker = None
        self._photo = None
        self._bg_cache = None       # (key, rendered checkerboard + background)
        self._shade = None          # (key, overlay that dims outside the crop)
        self._circle = None         # avatar-shaped mask for the preview
        self._redraw_job = None
        self._fast = False          # cheaper resampling while dragging
        self._updating_ui = False

        self.show_guides = tk.BooleanVar(value=True)
        self.show_labels = tk.BooleanVar(value=False)
        self.preview_mode = tk.BooleanVar(value=False)
        self.logo_in_banner = tk.BooleanVar(value=True)
        self.avatar_px = tk.IntVar(value=1000)
        self.size_var = tk.DoubleVar(value=100.0)
        self.layer_choice = tk.StringVar(value="background")
        # Logo effects.
        self.fx_style = tk.StringVar(value="Normal")
        self.fx_opacity = tk.DoubleVar(value=100.0)
        self.fx_glow_on = tk.BooleanVar(value=False)
        self.fx_glow_color = tk.StringVar(value="Auto")
        self.fx_glow_size = tk.DoubleVar(value=100.0)
        self.fx_glow_strength = tk.DoubleVar(value=100.0)
        self.fx_glow_drop = tk.DoubleVar(value=100.0)
        self.fx_outline_on = tk.BooleanVar(value=False)
        self.fx_outline_color = tk.StringVar(value="Auto")
        self.fx_outline_width = tk.DoubleVar(value=6.0)
        self.fx_outline_softness = tk.DoubleVar(value=0.0)
        self.fx_outline_opacity = tk.DoubleVar(value=100.0)
        self.custom_colors = {"glow": (255, 85, 0), "outline": (255, 85, 0)}

        self._build_ui()
        self._update_controls()
        root.after(200, self.pick_background)

    # ----------------------------------------------------------------- UI --
    def _build_ui(self):
        top = ttk.Frame(self.root, padding=(8, 6))
        top.pack(side=tk.TOP, fill=tk.X)

        self.step_label = ttk.Label(top, font=("TkDefaultFont", 11, "bold"))
        self.step_label.pack(side=tk.LEFT)

        ttk.Button(top, text="Export PNGs…", command=self.export).pack(side=tk.RIGHT)
        self.next_btn = ttk.Button(top, text="Next: choose logo…", command=self.pick_logo)
        self.next_btn.pack(side=tk.RIGHT, padx=6)
        ttk.Button(top, text="Choose background…", command=self.pick_background).pack(side=tk.RIGHT)

        bar = ttk.Frame(self.root, padding=(8, 0, 8, 6))
        bar.pack(side=tk.TOP, fill=tk.X)

        ttk.Label(bar, text="Editing:").pack(side=tk.LEFT)
        self.rb_bg = ttk.Radiobutton(bar, text="Background", value="background",
                                     variable=self.layer_choice, command=self._on_layer_choice)
        self.rb_bg.pack(side=tk.LEFT, padx=(4, 0))
        self.rb_logo = ttk.Radiobutton(bar, text="Logo", value="logo",
                                       variable=self.layer_choice, command=self._on_layer_choice)
        self.rb_logo.pack(side=tk.LEFT, padx=(4, 12))

        ttk.Label(bar, text="Size %").pack(side=tk.LEFT)
        self.size_scale = ttk.Scale(bar, from_=1, to=400, variable=self.size_var,
                                    command=self._on_size_slider, length=220)
        self.size_scale.pack(side=tk.LEFT, padx=4)
        self.size_entry = ttk.Spinbox(bar, from_=1, to=4000, increment=1, width=7,
                                      command=self._on_size_entry)
        self.size_entry.pack(side=tk.LEFT)
        self.size_entry.bind("<Return>", lambda e: self._on_size_entry())
        self.size_entry.bind("<FocusOut>", lambda e: self._on_size_entry())

        self.fit_frame = ttk.Frame(bar)
        self.fit_frame.pack(side=tk.LEFT, padx=12)
        self.fit_buttons = {
            "background": [
                ("Fill banner", lambda: self._fit(self.background, (0, 0, BANNER_W, BANNER_H), True)),
                ("Fit width", self._fit_bg_width),
                ("Centre", lambda: self._center(self.background, (0, 0, BANNER_W, BANNER_H))),
                ("Actual size", self._actual_size),
            ],
            "logo": [
                ("Fit avatar", lambda: self._fit(self.logo, self._avatar_box(0.0), False)),
                ("Fit avatar 80%", lambda: self._fit(self.logo, self._avatar_box(0.1), False)),
                ("Centre on avatar", lambda: self._center(self.logo, self._avatar_box(0.0))),
                ("Remove logo", self._remove_logo),
            ],
        }

        opts = ttk.Frame(self.root, padding=(8, 0, 8, 6))
        opts.pack(side=tk.TOP, fill=tk.X)
        ttk.Checkbutton(opts, text="Show avatar guide", variable=self.show_guides,
                        command=self.request_redraw).pack(side=tk.LEFT)
        ttk.Checkbutton(opts, text="Show name/label area (approx.)", variable=self.show_labels,
                        command=self.request_redraw).pack(side=tk.LEFT, padx=8)
        ttk.Checkbutton(opts, text="Preview (hide outside the crop)", variable=self.preview_mode,
                        command=self.request_redraw).pack(side=tk.LEFT, padx=8)
        ttk.Checkbutton(opts, text="Include logo in banner", variable=self.logo_in_banner,
                        command=self.request_redraw).pack(side=tk.LEFT, padx=8)
        ttk.Label(opts, text="Profile picture size:").pack(side=tk.LEFT, padx=(12, 2))
        ttk.Combobox(opts, textvariable=self.avatar_px, values=(400, 1000, 2000),
                     width=6, state="readonly").pack(side=tk.LEFT)

        self._build_effects_panel()

        self.canvas = tk.Canvas(self.root, background="#1e1e22", highlightthickness=0,
                                cursor="fleur")
        self.canvas.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.status = ttk.Label(self.root, padding=(8, 0, 8, 4), anchor="w")
        self.status.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Label(self.root, padding=(8, 3, 8, 0), anchor="w", foreground="#555555",
                  text="Drag to move · mouse wheel or corner handles to resize (Shift = finer) · "
                       "Ctrl+drag snaps to the banner and avatar · arrow keys nudge (Shift ×10) · "
                       "Tab switches layer · Ctrl+S exports").pack(side=tk.BOTTOM, fill=tk.X)

        c = self.canvas
        c.bind("<Configure>", lambda e: self._on_resize())
        c.bind("<ButtonPress-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_motion)
        c.bind("<ButtonRelease-1>", self._on_release)
        c.bind("<Motion>", self._on_hover)
        c.bind("<MouseWheel>", self._on_wheel)                      # Windows / macOS
        c.bind("<Button-4>", lambda e: self._on_wheel(e, 1))        # X11
        c.bind("<Button-5>", lambda e: self._on_wheel(e, -1))
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            self.root.bind(f"<{key}>", lambda e, dx=dx, dy=dy: self._nudge(e, dx, dy))
        self.root.bind("<Tab>", self._toggle_layer)
        self.root.bind("<Control-s>", lambda e: self.export())
        self.root.bind("<Control-o>", lambda e: self.pick_background())

    def _build_effects_panel(self):
        panel = ttk.Frame(self.root, padding=(6, 0, 8, 6))
        panel.pack(side=tk.RIGHT, fill=tk.Y)
        self.fx_widgets = []
        self.swatches = {}

        def slider(parent, text, var, lo, hi, unit=""):
            row = ttk.Frame(parent)
            row.pack(fill=tk.X, pady=1)
            ttk.Label(row, text=text, width=9).pack(side=tk.LEFT)
            value = ttk.Label(row, width=6, anchor="e")
            value.pack(side=tk.RIGHT)

            def show(*_):
                value.config(text=f"{var.get():.0f}{unit}")

            scale = ttk.Scale(row, from_=lo, to=hi, variable=var, length=130,
                              command=lambda _v: self._on_fx(fast=True))
            scale.pack(side=tk.LEFT, fill=tk.X, expand=True)
            var.trace_add("write", show)
            show()
            self.fx_widgets.append(scale)

        def color_row(parent, key, var):
            row = ttk.Frame(parent)
            row.pack(fill=tk.X, pady=(2, 3))
            ttk.Label(row, text="Colour", width=9).pack(side=tk.LEFT)
            combo = ttk.Combobox(row, textvariable=var, width=9, state="readonly",
                                 values=("Auto", "Black", "White", "Custom"))
            combo.pack(side=tk.LEFT)
            combo.bind("<<ComboboxSelected>>", lambda e: self._on_fx())
            self.fx_widgets.append(combo)
            swatch = tk.Label(row, width=3, relief="solid", borderwidth=1, cursor="hand2",
                              background="#000000")
            swatch.pack(side=tk.LEFT, padx=6, ipady=1)
            swatch.bind("<Button-1>", lambda e: self._pick_color(key, var))
            self.swatches[key] = swatch
            ttk.Button(row, text="Pick…", width=5,
                       command=lambda: self._pick_color(key, var)).pack(side=tk.LEFT)

        def check(parent, text, var):
            cb = ttk.Checkbutton(parent, text=text, variable=var, command=self._on_fx)
            cb.pack(anchor="w", pady=(0, 2))
            self.fx_widgets.append(cb)

        box = ttk.LabelFrame(panel, text=" Logo ", padding=6)
        box.pack(fill=tk.X, pady=(0, 6))
        row = ttk.Frame(box)
        row.pack(fill=tk.X, pady=(0, 2))
        ttk.Label(row, text="Style", width=9).pack(side=tk.LEFT)
        combo = ttk.Combobox(row, textvariable=self.fx_style, width=20, state="readonly",
                             values=("Normal", "Invert what's behind"))
        combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        combo.bind("<<ComboboxSelected>>", lambda e: self._on_fx())
        self.fx_widgets.append(combo)
        slider(box, "Opacity", self.fx_opacity, 0, 100, "%")

        box = ttk.LabelFrame(panel, text=" Outline ", padding=6)
        box.pack(fill=tk.X, pady=(0, 6))
        check(box, "Outline", self.fx_outline_on)
        color_row(box, "outline", self.fx_outline_color)
        slider(box, "Thickness", self.fx_outline_width, 1, 60, " px")
        slider(box, "Softness", self.fx_outline_softness, 0, 40, " px")
        slider(box, "Opacity", self.fx_outline_opacity, 0, 100, "%")

        box = ttk.LabelFrame(panel, text=" Glow ", padding=6)
        box.pack(fill=tk.X, pady=(0, 6))
        check(box, "Glow", self.fx_glow_on)
        color_row(box, "glow", self.fx_glow_color)
        slider(box, "Size", self.fx_glow_size, 10, 400, "%")
        slider(box, "Strength", self.fx_glow_strength, 0, 200, "%")
        slider(box, "Drop", self.fx_glow_drop, 0, 400, "%")

        reset = ttk.Button(panel, text="Reset effects", command=self._reset_fx)
        reset.pack(fill=tk.X)
        self.fx_widgets.append(reset)
        ttk.Label(panel, wraplength=250, foreground="#555555", justify="left",
                  text="Thickness and sizes are in banner pixels. Auto colours pick "
                       "black or white, whichever stands out against the logo.").pack(
            fill=tk.X, pady=(8, 0))

    def _pick_color(self, key, var):
        if not self.logo:
            return
        start = "#%02x%02x%02x" % self.custom_colors[key]
        rgb, _hex = colorchooser.askcolor(color=start, title=f"{key.title()} colour",
                                          parent=self.root)
        if rgb:
            self.custom_colors[key] = tuple(int(round(v)) for v in rgb)
            var.set("Custom")
            self._on_fx()

    def _reset_fx(self):
        for var, value in ((self.fx_style, "Normal"), (self.fx_opacity, 100.0),
                           (self.fx_glow_on, False), (self.fx_glow_color, "Auto"),
                           (self.fx_glow_size, 100.0), (self.fx_glow_strength, 100.0),
                           (self.fx_glow_drop, 100.0), (self.fx_outline_on, False),
                           (self.fx_outline_color, "Auto"), (self.fx_outline_width, 6.0),
                           (self.fx_outline_softness, 0.0), (self.fx_outline_opacity, 100.0)):
            var.set(value)
        self._on_fx()

    def _update_controls(self):
        if self.background is None:
            step = "Step 1 — choose a background image"
        elif self.logo is None:
            step = ("Step 1 — position the background inside the 2480×520 banner, "
                    "then choose your logo")
        else:
            step = "Step 2 — position your logo, then export"
        self.step_label.config(text=step)

        self.next_btn.config(text="Change logo…" if self.logo else "Next: choose logo…",
                             state=tk.NORMAL if self.background else tk.DISABLED)
        self.rb_bg.config(state=tk.NORMAL if self.background else tk.DISABLED)
        self.rb_logo.config(state=tk.NORMAL if self.logo else tk.DISABLED)
        for w in self.fx_widgets:
            if isinstance(w, ttk.Combobox):
                w.config(state="readonly" if self.logo else tk.DISABLED)
            else:
                w.state(["!disabled"] if self.logo else ["disabled"])

        for w in self.fit_frame.winfo_children():
            w.destroy()
        kind = "logo" if self.active is self.logo and self.logo else "background"
        for text, cmd in self.fit_buttons[kind]:
            ttk.Button(self.fit_frame, text=text, command=cmd,
                       state=tk.NORMAL if self.active else tk.DISABLED).pack(side=tk.LEFT, padx=2)

        state = tk.NORMAL if self.active else tk.DISABLED
        self.size_scale.state(["!disabled"] if self.active else ["disabled"])
        self.size_entry.config(state=state)
        self._sync_size()
        self._update_status()

    def _sync_size(self):
        self._updating_ui = True
        try:
            pct = self.active.scale * 100 if self.active else 100.0
            hi = max(400.0, pct * 1.5)
            self.size_scale.config(to=hi)
            self.size_var.set(pct)
            self.size_entry.delete(0, tk.END)
            self.size_entry.insert(0, f"{pct:.1f}")
        finally:
            self._updating_ui = False

    def _update_status(self):
        parts = []
        for layer in (self.background, self.logo):
            if layer:
                parts.append(f"{layer.name}: {os.path.basename(layer.path)} "
                             f"{layer.image.width}×{layer.image.height} — at "
                             f"({layer.x:.0f}, {layer.y:.0f}), {layer.w:.0f}×{layer.h:.0f} px, "
                             f"{layer.scale * 100:.1f}%")
        if self.background and self.background.scale > 1.0:
            parts.append("background is enlarged above 100%: it may look soft")
        self.status.config(text="   |   ".join(parts))

    # ------------------------------------------------------------ actions --
    def pick_background(self):
        path = filedialog.askopenfilename(title="Choose a background image", filetypes=IMAGE_TYPES)
        if not path:
            return
        try:
            img = load_image(path)
        except Exception as exc:
            messagebox.showerror("Could not open image", f"{path}\n\n{exc}")
            return
        layer = Layer("Background", img, path)
        layer.fit((0, 0, BANNER_W, BANNER_H), cover=True)
        self.background = layer
        self.active = layer
        self.layer_choice.set("background")
        self._update_controls()
        self.request_redraw()

    def pick_logo(self):
        if self.background is None:
            return
        path = filedialog.askopenfilename(
            title="Choose your logo (PNG with a transparent background)", filetypes=IMAGE_TYPES)
        if not path:
            return
        try:
            img = load_image(path)
        except Exception as exc:
            messagebox.showerror("Could not open image", f"{path}\n\n{exc}")
            return
        if img.getextrema()[3][0] == 255:
            messagebox.showinfo(
                "No transparency",
                "This image has no transparent pixels, so it will cover the background "
                "completely where it sits. A PNG with a transparent background usually "
                "looks best.")
        layer = Layer("Logo", img, path)
        bbox = img.getbbox()  # fit the visible part of the logo, not its empty margins
        layer.fit(self._avatar_box(0.1), cover=False)
        if bbox and bbox != (0, 0, img.width, img.height):
            bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
            ax, ay, aw, ah = self._avatar_box(0.1)
            layer.scale = min(aw / bw, ah / bh)
            layer.x = ax + (aw - bw * layer.scale) / 2 - bbox[0] * layer.scale
            layer.y = ay + (ah - bh * layer.scale) / 2 - bbox[1] * layer.scale
        self.logo = layer
        self._apply_fx()
        self.active = layer
        self.layer_choice.set("logo")
        self._update_controls()
        self.request_redraw()

    def _apply_fx(self):
        """Copy the logo-effect controls onto the logo layer."""
        logo = self.logo
        if not logo:
            return
        logo.blend = "invert" if self.fx_style.get().startswith("Invert") else "normal"
        logo.opacity = self.fx_opacity.get() / 100.0
        logo.glow_on = self.fx_glow_on.get()
        logo.glow_mode = self.fx_glow_color.get().lower()
        logo.glow_custom = self.custom_colors["glow"]
        logo.glow_size = max(0.1, self.fx_glow_size.get() / 100.0)
        logo.glow_strength = self.fx_glow_strength.get() / 100.0
        logo.glow_drop = self.fx_glow_drop.get() / 100.0
        logo.outline_on = self.fx_outline_on.get()
        logo.outline_mode = self.fx_outline_color.get().lower()
        logo.outline_custom = self.custom_colors["outline"]
        logo.outline_width = self.fx_outline_width.get()
        logo.outline_softness = self.fx_outline_softness.get()
        logo.outline_opacity = self.fx_outline_opacity.get() / 100.0

    def _on_fx(self, fast=False):
        self._apply_fx()
        if fast:
            self._fast = True
            self._schedule_sharp()
        self.request_redraw()

    def _resolve_colors(self):
        """Work out the glow and outline colours. Auto uses black around a light
        logo and white around a dark one, so the logo stands out. It is worked
        out once for the whole image, so the banner and avatar always match."""
        logo = self.logo
        if not logo:
            return
        auto = None
        for key in ("glow", "outline"):
            mode = getattr(logo, key + "_mode")
            if mode == "black":
                rgb = (0, 0, 0)
            elif mode == "white":
                rgb = (255, 255, 255)
            elif mode == "custom":
                rgb = getattr(logo, key + "_custom")
            else:
                if auto is None:
                    if logo.blend == "invert" and self.background:
                        visible = 255 - self._luminance_behind(logo)
                    else:
                        visible = logo.mean_luminance()
                    auto = (0, 0, 0) if visible >= 128 else (255, 255, 255)
                rgb = auto
            setattr(logo, key + "_rgb", rgb)
            self.swatches[key].config(background="#%02x%02x%02x" % rgb)

    def _luminance_behind(self, logo):
        """Average brightness of the background under the logo's shape."""
        n = 48
        box = (logo.x, logo.y, logo.w, logo.h)
        behind = render([self.background], box, n, n, fill=(0, 0, 0, 255), resample=BILINEAR,
                        preview=True)
        mask = logo.image.getchannel("A").resize((n, n), BILINEAR).tobytes()
        lum = behind.convert("L").tobytes()
        total = sum(mask)
        return sum(l * a for l, a in zip(lum, mask)) / total if total else 128

    def _remove_logo(self):
        self.logo = None
        self.active = self.background
        self.layer_choice.set("background")
        self._update_controls()
        self.request_redraw()

    @staticmethod
    def _avatar_box(pad_frac):
        pad = AVATAR_SIZE * pad_frac
        return (AVATAR_X + pad, AVATAR_Y + pad, AVATAR_SIZE - 2 * pad, AVATAR_SIZE - 2 * pad)

    def _fit(self, layer, box, cover):
        if layer:
            layer.fit(box, cover)
            self._changed()

    def _center(self, layer, box):
        if layer:
            layer.center_on(box)
            self._changed()

    def _fit_bg_width(self):
        bg = self.background
        if bg:
            bg.scale = BANNER_W / bg.image.width
            bg.x = 0
            bg.y = (BANNER_H - bg.h) / 2
            self._changed()

    def _actual_size(self):
        if self.background:
            self.background.set_scale(1.0)
            self._changed()

    def _on_layer_choice(self):
        layer = self.logo if self.layer_choice.get() == "logo" else self.background
        if layer:
            self.active = layer
        self._update_controls()
        self.request_redraw()

    def _toggle_layer(self, event=None):
        if isinstance(event.widget, (ttk.Spinbox, ttk.Entry, tk.Entry)):
            return None
        if self.logo and self.background:
            self.layer_choice.set("background" if self.active is self.logo else "logo")
            self._on_layer_choice()
        return "break"

    def _on_size_slider(self, _value):
        if self._updating_ui or not self.active:
            return
        self.active.set_scale(self.size_var.get() / 100.0)
        self._fast = True
        self._changed(sync=False)
        self.size_entry.delete(0, tk.END)
        self.size_entry.insert(0, f"{self.size_var.get():.1f}")
        self._schedule_sharp()

    def _on_size_entry(self):
        if self._updating_ui or not self.active:
            return
        try:
            pct = float(self.size_entry.get())
        except ValueError:
            self._sync_size()
            return
        self.active.set_scale(pct / 100.0)
        self._changed()

    def _changed(self, sync=True):
        if sync:
            self._sync_size()
        self._update_status()
        self.request_redraw()

    def _nudge(self, event, dx, dy):
        if isinstance(event.widget, (ttk.Spinbox, ttk.Entry, tk.Entry, ttk.Combobox)):
            return
        if self.active:
            step = 10 if event.state & 0x0001 else 1
            self.active.x += dx * step
            self.active.y += dy * step
            self._changed(sync=False)

    # -------------------------------------------------------------- view --
    def _on_resize(self):
        self._checker = None
        self.request_redraw()

    def _layout(self):
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        total_w = BANNER_W * (1 + 2 * VIEW_MARGIN)
        total_h = BANNER_H + BANNER_W * 2 * VIEW_MARGIN
        self.view_scale = min(cw / total_w, ch / total_h)
        self.view_ox = (cw - BANNER_W * self.view_scale) / 2
        self.view_oy = (ch - BANNER_H * self.view_scale) / 2
        return cw, ch

    def to_screen(self, bx, by):
        return self.view_ox + bx * self.view_scale, self.view_oy + by * self.view_scale

    def to_banner(self, sx, sy):
        return (sx - self.view_ox) / self.view_scale, (sy - self.view_oy) / self.view_scale

    def request_redraw(self):
        if self._redraw_job is None:
            self._redraw_job = self.root.after_idle(self._redraw)

    def _schedule_sharp(self):
        if getattr(self, "_sharp_job", None):
            self.root.after_cancel(self._sharp_job)
        self._sharp_job = self.root.after(250, self._sharp)

    def _sharp(self):
        self._sharp_job = None
        self._fast = False
        self.request_redraw()

    def _banner_layers(self):
        layers = [self.background]
        if self.logo and self.logo_in_banner.get():
            layers.append(self.logo)
        return layers

    def _redraw(self):
        self._redraw_job = None
        self._resolve_colors()
        c = self.canvas
        cw, ch = self._layout()

        # The visible workspace, in banner pixels.
        region_x, region_y = self.to_banner(0, 0)
        region = (region_x, region_y, cw / self.view_scale, ch / self.view_scale)
        resample = BILINEAR if self._fast else LANCZOS
        preview = self.preview_mode.get()

        fx0, fy0 = self.to_screen(0, 0)
        fx1, fy1 = self.to_screen(BANNER_W, BANNER_H)
        frame_box = (int(round(fx0)), int(round(fy0)), int(round(fx1)), int(round(fy1)))

        # Checkerboard + background, cached: dragging the logo reuses it.
        bg = self.background
        bg_key = (cw, ch, region, resample, id(bg), bg and (bg.x, bg.y, bg.scale))
        if self._bg_cache is None or self._bg_cache[0] != bg_key:
            if self._checker is None or self._checker.size != (cw, ch):
                self._checker = checkerboard(cw, ch)
            base = self._checker.copy()
            if bg:
                render([bg], region, cw, ch, resample=resample, preview=True, base=base)
            self._bg_cache = (bg_key, base)
        img = self._bg_cache[1].copy()

        show_logo = self.logo and (self.logo_in_banner.get() or not preview)
        if show_logo:
            render([self.logo], region, cw, ch, resample=resample, preview=True, base=img)

        if preview and self.logo:
            # Show the profile picture as SoundCloud does: a circle over the banner.
            size = max(1, int(round(AVATAR_SIZE * self.view_scale)))
            ax, ay = (int(round(v)) for v in self.to_screen(AVATAR_X, AVATAR_Y))
            if show_logo:
                av = img.crop((ax, ay, ax + size, ay + size))
            else:
                av = render([bg, self.logo], self._avatar_box(0.0), size, size,
                            resample=resample, preview=True)
            if self._circle is None or self._circle.size != (size, size):
                self._circle = Image.new("L", (size, size), 0)
                ImageDraw.Draw(self._circle).ellipse([0, 0, size - 1, size - 1], fill=255)
            img.paste(av, (ax, ay), self._circle)

        # Dim (or hide) what falls outside the banner crop.
        shade_key = (cw, ch, frame_box, preview)
        if self._shade is None or self._shade[0] != shade_key:
            shade = Image.new("RGBA", (cw, ch), (16, 16, 20, 255 if preview else 170))
            ImageDraw.Draw(shade).rectangle([frame_box[0], frame_box[1],
                                             frame_box[2] - 1, frame_box[3] - 1],
                                            fill=(0, 0, 0, 0))
            self._shade = (shade_key, shade)
        img.alpha_composite(self._shade[1])

        # Reuse the canvas photo when the size is unchanged (much cheaper).
        if self._photo is not None and (self._photo.width(), self._photo.height()) == (cw, ch):
            self._photo.paste(img)
        else:
            self._photo = ImageTk.PhotoImage(img)
        c.delete("all")
        c.create_image(0, 0, image=self._photo, anchor="nw")

        # Banner frame.
        c.create_rectangle(*frame_box, outline="#ff5500", width=2)
        c.create_text(frame_box[0], frame_box[1] - 6, anchor="sw", fill="#ff9a5c",
                      text=f"SoundCloud banner crop  {BANNER_W} × {BANNER_H}")

        if self.show_guides.get():
            ax0, ay0 = self.to_screen(AVATAR_X, AVATAR_Y)
            ax1, ay1 = self.to_screen(AVATAR_X + AVATAR_SIZE, AVATAR_Y + AVATAR_SIZE)
            c.create_rectangle(ax0, ay0, ax1, ay1, outline="#ffffff", dash=(4, 4))
            c.create_oval(ax0, ay0, ax1, ay1, outline="#ffffff", width=2)
            c.create_text(ax0 + 4, ay1 + 4, anchor="nw", fill="#ffffff",
                          text="profile picture 400×400 @ (60, 60)")
        if self.show_labels.get():
            for gx, gy, gw, gh in LABEL_GUIDES:
                x0, y0 = self.to_screen(gx, gy)
                x1, y1 = self.to_screen(gx + gw, gy + gh)
                c.create_rectangle(x0, y0, x1, y1, outline="#9ad0ff", dash=(2, 3))

        # Outline and handles of the layer being edited.
        if self.active and not preview:
            x0, y0 = self.to_screen(self.active.x, self.active.y)
            x1, y1 = self.to_screen(self.active.x + self.active.w, self.active.y + self.active.h)
            c.create_rectangle(x0, y0, x1, y1, outline="#4fc3ff", width=1)
            for hx, hy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
                c.create_rectangle(hx - HANDLE, hy - HANDLE, hx + HANDLE, hy + HANDLE,
                                   fill="#4fc3ff", outline="#0b3d57")

        if self.background is None:
            c.create_text(cw / 2, ch / 2, fill="#dddddd", font=("TkDefaultFont", 14),
                          text="Choose a background image to start  (Ctrl+O)")

    # ------------------------------------------------------------- mouse --
    def _handle_at(self, sx, sy):
        a = self.active
        if not a or self.preview_mode.get():
            return None
        x0, y0 = self.to_screen(a.x, a.y)
        x1, y1 = self.to_screen(a.x + a.w, a.y + a.h)
        corners = {"nw": (x0, y0), "ne": (x1, y0), "sw": (x0, y1), "se": (x1, y1)}
        for name, (hx, hy) in corners.items():
            if abs(sx - hx) <= HANDLE + 2 and abs(sy - hy) <= HANDLE + 2:
                return name
        return None

    def _on_hover(self, event):
        handle = self._handle_at(event.x, event.y)
        cursors = {"nw": "top_left_corner", "se": "bottom_right_corner",
                   "ne": "top_right_corner", "sw": "bottom_left_corner"}
        self.canvas.config(cursor=cursors.get(handle, "fleur"))

    def _on_press(self, event):
        self.canvas.focus_set()
        if not self.active:
            return
        handle = self._handle_at(event.x, event.y)
        bx, by = self.to_banner(event.x, event.y)
        if handle is None:
            # Clicking on the other layer (and not on the active one) selects it.
            other = self.background if self.active is self.logo else self.logo
            if other and other.contains(bx, by) and not self.active.contains(bx, by):
                self.active = other
                self.layer_choice.set("logo" if other is self.logo else "background")
                self._update_controls()
        a = self.active
        if handle:
            # Anchor at the opposite corner.
            ax = a.x + a.w if "w" in handle else a.x
            ay = a.y + a.h if "n" in handle else a.y
            self.drag = ("resize", handle, ax, ay)
        else:
            self.drag = ("move", bx - a.x, by - a.y)
        self._fast = True

    def _on_motion(self, event):
        if not self.drag or not self.active:
            return
        a = self.active
        bx, by = self.to_banner(event.x, event.y)
        if self.drag[0] == "move":
            _, ox, oy = self.drag
            nx, ny = bx - ox, by - oy
            if event.state & 0x0004:  # Ctrl: snap edges to the banner and avatar
                nx, ny = self._snap(a, nx, ny)
            a.x, a.y = nx, ny
            self._changed(sync=False)
        else:
            _, handle, ax, ay = self.drag
            # Keep the aspect ratio: use the larger of the two proposed sizes.
            sw = abs(bx - ax) / a.image.width
            sh = abs(by - ay) / a.image.height
            scale = max(MIN_SCALE, min(MAX_SCALE, max(sw, sh)))
            a.scale = scale
            a.x = ax - a.w if "w" in handle else ax
            a.y = ay - a.h if "n" in handle else ay
            self._changed()

    def _snap(self, a, nx, ny):
        tol = 12 / self.view_scale
        xs = [0, BANNER_W, AVATAR_X, AVATAR_X + AVATAR_SIZE, AVATAR_X + AVATAR_SIZE / 2]
        ys = [0, BANNER_H, AVATAR_Y, AVATAR_Y + AVATAR_SIZE, AVATAR_Y + AVATAR_SIZE / 2]
        for t in xs:
            for edge in (0, a.w / 2, a.w):
                if abs(nx + edge - t) < tol:
                    return self._snap_y(a, t - edge, ny, ys, tol)
        return self._snap_y(a, nx, ny, ys, tol)

    @staticmethod
    def _snap_y(a, nx, ny, ys, tol):
        for t in ys:
            for edge in (0, a.h / 2, a.h):
                if abs(ny + edge - t) < tol:
                    return nx, t - edge
        return nx, ny

    def _on_release(self, _event):
        self.drag = None
        self._fast = False
        self._sync_size()
        self.request_redraw()

    def _on_wheel(self, event, direction=None):
        if not self.active:
            return
        if direction is None:
            direction = 1 if event.delta > 0 else -1
        factor = 1.05 if direction > 0 else 1 / 1.05
        if event.state & 0x0001:  # Shift: finer steps
            factor = 1.01 if direction > 0 else 1 / 1.01
        bx, by = self.to_banner(event.x, event.y)
        self.active.set_scale(self.active.scale * factor, bx, by)
        self._fast = True
        self._changed()
        self._schedule_sharp()

    # ------------------------------------------------------------ export --
    def export(self):
        if self.background is None:
            messagebox.showinfo("Nothing to export", "Choose a background image first.")
            return
        path = filedialog.asksaveasfilename(
            title="Save banner as…", defaultextension=".png",
            initialfile="soundcloud_banner.png", filetypes=[("PNG image", "*.png")])
        if not path:
            return
        root_, _ext = os.path.splitext(path)
        banner_path = root_ + ".png"
        avatar_path = root_ + "_profile.png"
        if os.path.exists(avatar_path) and not messagebox.askyesno(
                "Replace file?", f"{os.path.basename(avatar_path)} already exists. Replace it?"):
            return

        self.root.config(cursor="watch")
        self.root.update_idletasks()
        self._resolve_colors()
        try:
            banner = render(self._banner_layers(), (0, 0, BANNER_W, BANNER_H),
                            BANNER_W, BANNER_H, fill=(0, 0, 0, 255))
            size = int(self.avatar_px.get())
            layers = [self.background] + ([self.logo] if self.logo else [])
            avatar = render(layers, self._avatar_box(0.0), size, size, fill=(0, 0, 0, 255))
            banner.convert("RGB").save(banner_path)
            avatar.convert("RGB").save(avatar_path)
        except Exception as exc:
            messagebox.showerror("Export failed", str(exc))
            return
        finally:
            self.root.config(cursor="")

        uncovered = self._uncovered_note()
        messagebox.showinfo(
            "Exported",
            f"Banner ({BANNER_W}×{BANNER_H}):\n{banner_path}\n\n"
            f"Profile picture ({size}×{size}):\n{avatar_path}\n\n"
            "Upload the banner as your SoundCloud banner image and the profile "
            "picture as your profile image. Don't zoom or move the profile picture "
            "in SoundCloud's crop dialog, or the two won't line up." + uncovered)

    def _uncovered_note(self):
        bg = self.background
        if bg.x > 0.5 or bg.y > 0.5 or bg.x + bg.w < BANNER_W - 0.5 or bg.y + bg.h < BANNER_H - 0.5:
            return "\n\nNote: the background doesn't cover the whole banner; the gaps were filled with black."
        return ""


def main():
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("clam")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
