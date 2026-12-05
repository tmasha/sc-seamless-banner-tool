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
from tkinter import filedialog, messagebox, ttk

try:
    from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageTk
except ImportError:  # pragma: no cover - shown to the user at start-up
    sys.stderr.write("This program needs Pillow: pip install pillow\n")
    raise

from colorpicker import ColorPicker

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


# Blend modes: how the logo (or its glow) mixes with what is behind it.
# "invert" ignores the logo's colours and shows the inverse of what's behind.
BLEND_MODES = {
    "Normal": "normal",
    "Multiply": "multiply",
    "Screen": "screen",
    "Overlay": "overlay",
    "Soft light": "soft_light",
    "Hard light": "hard_light",
    "Darken": "darker",
    "Lighten": "lighter",
    "Add": "add",
    "Difference": "difference",
    "Invert what's behind": "invert",
}
GLOW_BLENDS = ("Normal", "Screen", "Add", "Multiply", "Overlay", "Soft light")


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
        # Logo effects. Colour modes are "auto", "black", "white" or "custom"
        # (then *_custom is used); *_rgb is the resolved colour, which the app
        # sets before rendering.
        self.blend = "normal"
        self.opacity = 1.0
        self.tint_mode = "original"   # "original" keeps the logo's own colours
        self.tint_custom = (255, 85, 0)
        self.tint_rgb = None
        self.glow_on = False
        self.glow_mode = "auto"
        self.glow_custom = (255, 85, 0)
        self.glow_blend = "normal"
        self.glow_size = 1.0          # scales the blur of every shadow
        self.glow_strength = 1.0
        self.glow_drop = 1.0          # scales how far the shadows fall downwards
        self.glow_rgb = (0, 0, 0)
        self.outline_on = False
        self.outline_mode = "auto"
        self.outline_custom = (255, 85, 0)
        self.outline_width = 6.0      # banner pixels
        self.outline_softness = 0.0   # banner pixels of blur on the outline
        self.outline_opacity = 1.0
        self.outline_rgb = (0, 0, 0)
        # Image adjustments (used for the background).
        self.brightness = 1.0
        self.contrast = 1.0
        self.saturation = 1.0
        self.blur = 0.0               # banner pixels

    @property
    def has_effects(self):
        return self.glow_on or (self.outline_on and self.outline_width > 0)

    @property
    def has_adjustments(self):
        return (self.brightness, self.contrast, self.saturation, self.blur) != (1.0, 1.0, 1.0, 0.0)

    @property
    def is_plain(self):
        """Drawn as a straight copy: no effects, adjustments, tint or blending."""
        return (not self.has_effects and not self.has_adjustments and self.tint_rgb is None
                and self.blend == "normal" and self.opacity >= 0.999)

    def look_key(self):
        """Everything that changes how the layer looks (not where it is)."""
        return (id(self.image), self.blend, self.opacity, self.tint_rgb,
                self.glow_on, self.glow_rgb, self.glow_blend, self.glow_size,
                self.glow_strength, self.glow_drop,
                self.outline_on, self.outline_rgb, self.outline_width,
                self.outline_softness, self.outline_opacity,
                self.brightness, self.contrast, self.saturation, self.blur)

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

    def reach(self):
        """How far effects and blur reach past the layer's edges, in banner pixels."""
        reach = 1.5 * self.blur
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


def _blur(img, sigma, quick):
    """Gaussian blur. Large blurs run on a shrunk copy: a soft glow looks the
    same and it is many times faster. Quick (preview) shrinks further."""
    if sigma <= 0.3:
        return img
    step = int(sigma / (2.5 if quick else 6.0))
    if step < 2:
        return img.filter(ImageFilter.GaussianBlur(sigma))
    w, h = img.size
    small = img.resize((max(1, w // step), max(1, h // step)), BILINEAR)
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


def _solid(mask, rgb, factor=1.0):
    """An RGBA image of colour `rgb` with `mask` (scaled by factor) as alpha."""
    im = Image.new("RGBA", mask.size, tuple(rgb) + (0,))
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
    return _solid(total, layer.glow_rgb)


def _adjust(img, layer, f, quick):
    """Apply brightness, contrast, saturation and blur to an RGBA image."""
    if layer.blur > 0:
        img = _blur(img, layer.blur * f / 2.0, quick)
    if (layer.brightness, layer.contrast, layer.saturation) != (1.0, 1.0, 1.0):
        alpha = img.getchannel("A")
        rgb = img.convert("RGB")
        if layer.brightness != 1.0:
            rgb = ImageEnhance.Brightness(rgb).enhance(layer.brightness)
        if layer.contrast != 1.0:
            rgb = ImageEnhance.Contrast(rgb).enhance(layer.contrast)
        if layer.saturation != 1.0:
            rgb = ImageEnhance.Color(rgb).enhance(layer.saturation)
        img = rgb.convert("RGBA")
        img.putalpha(alpha)
    return img


_BLEND_OPS = {
    "multiply": ImageChops.multiply,
    "screen": ImageChops.screen,
    "overlay": ImageChops.overlay,
    "soft_light": ImageChops.soft_light,
    "hard_light": ImageChops.hard_light,
    "darker": ImageChops.darker,
    "lighter": ImageChops.lighter,
    "add": ImageChops.add,
    "difference": ImageChops.difference,
}


def _blend_at(out, im, x, y, mode="normal"):
    """Draw RGBA `im` onto `out` with its top-left at (x, y), clipped to `out`,
    mixing colours with the blend `mode`. Modifies `out` in place."""
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(out.width, x + im.width), min(out.height, y + im.height)
    if x1 <= x0 or y1 <= y0:
        return
    src_box = (x0 - x, y0 - y, x1 - x, y1 - y)
    if mode == "normal":
        out.alpha_composite(im, (x0, y0), src_box)
        return
    if src_box != (0, 0, im.width, im.height):
        im = im.crop(src_box)
    behind = out.crop((x0, y0, x1, y1))
    base = behind.convert("RGB")
    if mode == "invert":
        mixed = ImageOps.invert(base)
    else:
        mixed = _BLEND_OPS[mode](base, im.convert("RGB"))
    result = Image.composite(mixed, base, im.getchannel("A")).convert("RGBA")
    result.putalpha(behind.getchannel("A"))
    out.paste(result, (x0, y0))


# Sprites are pre-rendered images of one layer: (image, x, y, blend mode),
# with x, y in pixels of a grid whose (0, 0) sits at the layer's top-left.
def layer_sprites(layer, f, gx, gy, resample, preview=False):
    """Render a whole layer, with its effects, at f output pixels per banner
    pixel. (gx, gy) is the banner position of grid pixel (0, 0); it must be
    at or before the layer's top-left corner."""
    m = int(ceil(layer.reach() * f)) + 2 if (layer.has_effects or layer.blur > 0) else 0
    w = max(1, int(ceil((layer.x + layer.w - gx) * f)))
    h = max(1, int(ceil((layer.y + layer.h - gy) * f)))
    W, H = w + 2 * m, h + 2 * m
    placed = _place(layer, (gx - m / f, gy - m / f, W / f, H / f), W, H, resample, preview)
    if placed is None:
        return []
    piece, px, py = placed
    if layer.has_adjustments:
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        canvas.paste(piece, (px, py))
        piece, px, py = _adjust(canvas, layer, f, preview), 0, 0
    if layer.tint_rgb is not None:
        piece = _solid(piece.getchannel("A"), layer.tint_rgb)
    sprites = []
    if layer.has_effects:
        alpha = Image.new("L", (W, H), 0)
        alpha.paste(piece.getchannel("A"), (px, py))
        shape, outline = alpha, None
        if layer.outline_on and layer.outline_width > 0:
            outline = _grow(alpha, layer.outline_width * f)
            if layer.outline_softness > 0:
                outline = _blur(outline, layer.outline_softness * f / 2.0, preview)
            shape = ImageChops.lighter(alpha, outline)
        if layer.glow_on:
            sprites.append((_make_glow(shape, layer, f, preview), -m, -m, layer.glow_blend))
        if outline is not None:
            sprites.append((_solid(outline, layer.outline_rgb,
                                   layer.outline_opacity * layer.opacity), -m, -m, "normal"))
    if layer.opacity < 0.999:
        piece = piece.copy()
        piece.putalpha(_scale_alpha(piece.getchannel("A"), layer.opacity))
    sprites.append((piece, px - m, py - m, layer.blend))
    return sprites


def draw_sprites(out, sprites, x, y):
    for im, sx, sy, mode in sprites:
        _blend_at(out, im, x + sx, y + sy, mode)


def render(layers, region, out_w, out_h, fill=(0, 0, 0, 0), resample=LANCZOS,
           preview=False, base=None):
    """Render the part `region` = (x, y, w, h) of the banner, in banner pixels,
    to an RGBA image of out_w x out_h (drawn over `base` if given), with each
    layer's effects, adjustments and blend mode applied."""
    rx, ry, rw, rh = region
    f = out_w / rw
    out = base if base is not None else Image.new("RGBA", (out_w, out_h), fill)
    for layer in layers:
        if layer is None:
            continue
        if layer.is_plain or (not layer.has_effects and layer.blur == 0
                              and layer.tint_rgb is None and layer.blend == "normal"):
            # Only the part inside the region is resampled (fast for big images).
            placed = _place(layer, region, out_w, out_h, resample, preview)
            if placed is None:
                continue
            piece, px, py = placed
            if layer.has_adjustments:
                piece = _adjust(piece, layer, f, preview)
            if layer.opacity < 0.999:
                piece.putalpha(_scale_alpha(piece.getchannel("A"), layer.opacity))
            _blend_at(out, piece, px, py)
            continue
        # Line the layer's grid up with the output's pixels, so the banner and
        # the profile picture match exactly.
        ix, iy = floor((layer.x - rx) * f + 1e-6), floor((layer.y - ry) * f + 1e-6)
        if layer.w * layer.h * f * f > 3 * out_w * out_h:
            # A very large layer (a zoomed-in background): render only what is
            # needed, plus a margin for its blur.
            m = int(ceil(layer.reach() * f)) + 2
            ix, iy = max(ix, -m), max(iy, -m)
            clipped = _clip_layer(layer, rx + ix / f, ry + iy / f,
                                  rx + (out_w + m) / f, ry + (out_h + m) / f)
            draw_sprites(out, layer_sprites(clipped, f, rx + ix / f, ry + iy / f,
                                            resample, preview), ix, iy)
            continue
        draw_sprites(out, layer_sprites(layer, f, rx + ix / f, ry + iy / f, resample, preview),
                     ix, iy)
    return out


class _Clipped:
    """A view of part of a layer, for rendering only that part. Behaves like
    the layer, but its position and size are those of the part."""

    def __init__(self, layer, x0, y0, x1, y1):
        self._layer = layer
        s = layer.scale
        # Source pixel box covering the banner box, snapped outwards.
        sx0 = max(0, int(floor((x0 - layer.x) / s)))
        sy0 = max(0, int(floor((y0 - layer.y) / s)))
        sx1 = min(layer.image.width, int(ceil((x1 - layer.x) / s)))
        sy1 = min(layer.image.height, int(ceil((y1 - layer.y) / s)))
        self.image = layer.image.crop((sx0, sy0, max(sx0 + 1, sx1), max(sy0 + 1, sy1)))
        self.x = layer.x + sx0 * s
        self.y = layer.y + sy0 * s

    def __getattr__(self, name):
        return getattr(self._layer, name)

    @property
    def w(self):
        return self.image.width * self._layer.scale

    @property
    def h(self):
        return self.image.height * self._layer.scale

    def source_for(self, out_per_src):
        return self.image


def _clip_layer(layer, x0, y0, x1, y1):
    return _Clipped(layer, x0, y0, x1, y1)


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
        self.fx_tint = tk.StringVar(value="Original")
        self.fx_glow_blend = tk.StringVar(value="Normal")
        self.bg_brightness = tk.DoubleVar(value=100.0)
        self.bg_contrast = tk.DoubleVar(value=100.0)
        self.bg_saturation = tk.DoubleVar(value=100.0)
        self.bg_blur = tk.DoubleVar(value=0.0)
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
        self.custom_colors = {"glow": (255, 85, 0), "outline": (255, 85, 0),
                              "tint": (255, 85, 0)}
        self._eyedrop = None        # callback while the eyedropper is active
        self._shown = None          # the image currently on the canvas
        self._bg_sprites = (None, None)    # (key, sprites) of the background at view scale
        self._logo_sprites = (None, None)  # (key, sprites) of the logo at view scale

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
        self.logo_widgets = []      # enabled once there is a logo
        self.bg_widgets = []        # enabled once there is a background
        self.swatches = {}

        def slider(parent, text, var, lo, hi, unit="", group=None, on_change=None):
            group = self.logo_widgets if group is None else group
            row = ttk.Frame(parent)
            row.pack(fill=tk.X, pady=1)
            ttk.Label(row, text=text, width=10).pack(side=tk.LEFT)
            value = ttk.Label(row, width=6, anchor="e")
            value.pack(side=tk.RIGHT)

            def show(*_):
                value.config(text=f"{var.get():.0f}{unit}")

            scale = ttk.Scale(row, from_=lo, to=hi, variable=var, length=130,
                              command=lambda _v: (on_change or self._on_fx)(fast=True))
            scale.pack(side=tk.LEFT, fill=tk.X, expand=True)
            var.trace_add("write", show)
            show()
            group.append(scale)

        def combo(parent, text, var, values, width=18):
            row = ttk.Frame(parent)
            row.pack(fill=tk.X, pady=(1, 3))
            ttk.Label(row, text=text, width=10).pack(side=tk.LEFT)
            box = ttk.Combobox(row, textvariable=var, width=width, state="readonly",
                               values=values)
            box.pack(side=tk.LEFT, fill=tk.X, expand=True)
            box.bind("<<ComboboxSelected>>", lambda e: self._on_fx())
            self.logo_widgets.append(box)
            return row

        def color_row(parent, key, var, values=("Auto", "Black", "White", "Custom")):
            row = ttk.Frame(parent)
            row.pack(fill=tk.X, pady=(1, 3))
            ttk.Label(row, text="Colour", width=10).pack(side=tk.LEFT)
            box = ttk.Combobox(row, textvariable=var, width=9, state="readonly", values=values)
            box.pack(side=tk.LEFT)
            box.bind("<<ComboboxSelected>>", lambda e: self._on_fx())
            self.logo_widgets.append(box)
            swatch = tk.Label(row, width=3, relief="solid", borderwidth=1, cursor="hand2",
                              background="#000000")
            swatch.pack(side=tk.LEFT, padx=6, ipady=1)
            swatch.bind("<Button-1>", lambda e: self._pick_color(key, var))
            self.swatches[key] = swatch
            btn = ttk.Button(row, text="Pick…", width=6,
                             command=lambda: self._pick_color(key, var))
            btn.pack(side=tk.LEFT)
            self.logo_widgets.append(btn)

        def check(parent, text, var):
            cb = ttk.Checkbutton(parent, text=text, variable=var, command=self._on_fx)
            cb.pack(anchor="w", pady=(0, 3))
            self.logo_widgets.append(cb)

        def note(parent, text):
            ttk.Label(parent, text=text, foreground="#555555", wraplength=260,
                      justify="left").pack(fill=tk.X, pady=(8, 0))

        tabs = ttk.Notebook(panel)
        tabs.pack(fill=tk.BOTH, expand=True)

        tab = ttk.Frame(tabs, padding=8)
        tabs.add(tab, text="Logo")
        combo(tab, "Blend", self.fx_style, list(BLEND_MODES))
        color_row(tab, "tint", self.fx_tint, ("Original", "Black", "White", "Custom"))
        slider(tab, "Opacity", self.fx_opacity, 0, 100, "%")
        note(tab, "Blend modes mix the logo with the background: Screen and Lighten "
                  "only brighten, Multiply and Darken only darken, Overlay and Soft "
                  "light add contrast, Difference and Invert show the background in "
                  "reverse. Colour recolours the whole logo.")

        tab = ttk.Frame(tabs, padding=8)
        tabs.add(tab, text="Outline")
        check(tab, "Outline", self.fx_outline_on)
        color_row(tab, "outline", self.fx_outline_color)
        slider(tab, "Thickness", self.fx_outline_width, 1, 60, " px")
        slider(tab, "Softness", self.fx_outline_softness, 0, 40, " px")
        slider(tab, "Opacity", self.fx_outline_opacity, 0, 100, "%")

        tab = ttk.Frame(tabs, padding=8)
        tabs.add(tab, text="Glow")
        check(tab, "Glow", self.fx_glow_on)
        color_row(tab, "glow", self.fx_glow_color)
        combo(tab, "Blend", self.fx_glow_blend, GLOW_BLENDS)
        slider(tab, "Size", self.fx_glow_size, 10, 400, "%")
        slider(tab, "Strength", self.fx_glow_strength, 0, 200, "%")
        slider(tab, "Drop", self.fx_glow_drop, 0, 400, "%")
        note(tab, "Auto colours pick black or white, whichever stands out against the "
                  "logo. For a light glow on a dark background try Screen or Add.")

        tab = ttk.Frame(tabs, padding=8)
        tabs.add(tab, text="Background")
        for text, var, hi in (("Brightness", self.bg_brightness, 200),
                              ("Contrast", self.bg_contrast, 200),
                              ("Saturation", self.bg_saturation, 200)):
            slider(tab, text, var, 0, hi, "%", group=self.bg_widgets, on_change=self._on_bg_fx)
        slider(tab, "Blur", self.bg_blur, 0, 40, " px", group=self.bg_widgets,
               on_change=self._on_bg_fx)
        note(tab, "Darken, desaturate or blur the background so the logo stands out.")

        reset = ttk.Button(panel, text="Reset all effects", command=self._reset_fx)
        reset.pack(fill=tk.X, pady=(6, 0))
        self.bg_widgets.append(reset)
        ttk.Label(panel, text="Sizes are in banner pixels.", foreground="#555555").pack(
            anchor="w", pady=(4, 0))

    def _pick_color(self, key, var):
        if not self.logo:
            return
        before_mode, before_rgb = var.get(), self.custom_colors[key]
        start = getattr(self.logo, key + "_rgb") or before_rgb

        def live(rgb):
            self.custom_colors[key] = tuple(rgb)
            var.set("Custom")
            self._on_fx(fast=True)

        picker = ColorPicker(self.root, initial=start, title=f"{key.title()} colour",
                             on_change=live, eyedropper=self._start_eyedropper)
        rgb = picker.show()
        self._eyedrop = None
        self.canvas.config(cursor="fleur")
        if rgb is None:     # cancelled: put back what was there
            self.custom_colors[key] = before_rgb
            var.set(before_mode)
        else:
            self.custom_colors[key] = tuple(rgb)
            var.set("Custom")
        self._on_fx()

    def _start_eyedropper(self, callback):
        """Sample the next click on the canvas and pass its colour to callback."""
        self._eyedrop = callback
        self.canvas.config(cursor="crosshair")

    def _reset_fx(self):
        for var, value in ((self.fx_style, "Normal"), (self.fx_opacity, 100.0),
                           (self.fx_tint, "Original"), (self.fx_glow_blend, "Normal"),
                           (self.fx_glow_on, False), (self.fx_glow_color, "Auto"),
                           (self.fx_glow_size, 100.0), (self.fx_glow_strength, 100.0),
                           (self.fx_glow_drop, 100.0), (self.fx_outline_on, False),
                           (self.fx_outline_color, "Auto"), (self.fx_outline_width, 6.0),
                           (self.fx_outline_softness, 0.0), (self.fx_outline_opacity, 100.0),
                           (self.bg_brightness, 100.0), (self.bg_contrast, 100.0),
                           (self.bg_saturation, 100.0), (self.bg_blur, 0.0)):
            var.set(value)
        self._on_fx()
        self._on_bg_fx()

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
        for group, enabled in ((self.logo_widgets, self.logo), (self.bg_widgets, self.background)):
            for w in group:
                if isinstance(w, ttk.Combobox):
                    w.config(state="readonly" if enabled else tk.DISABLED)
                else:
                    w.state(["!disabled"] if enabled else ["disabled"])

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
        self._apply_bg_fx()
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
        logo.blend = BLEND_MODES.get(self.fx_style.get(), "normal")
        logo.opacity = self.fx_opacity.get() / 100.0
        logo.tint_mode = self.fx_tint.get().lower()
        logo.tint_custom = self.custom_colors["tint"]
        logo.glow_blend = BLEND_MODES.get(self.fx_glow_blend.get(), "normal")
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

    def _apply_bg_fx(self):
        bg = self.background
        if bg:
            bg.brightness = self.bg_brightness.get() / 100.0
            bg.contrast = self.bg_contrast.get() / 100.0
            bg.saturation = self.bg_saturation.get() / 100.0
            bg.blur = self.bg_blur.get()

    def _on_bg_fx(self, fast=False):
        self._apply_bg_fx()
        if fast:
            self._fast = True
            self._schedule_sharp()
        self.request_redraw()

    def _on_fx(self, fast=False):
        self._apply_fx()
        if fast:
            self._fast = True
            self._schedule_sharp()
        self.request_redraw()

    def _resolve_colors(self):
        """Work out the logo, glow and outline colours. Auto uses black around a
        light logo and white around a dark one, so the logo stands out. It is
        worked out once for the whole image, so the banner and avatar match."""
        logo = self.logo
        if not logo:
            return
        fixed = {"black": (0, 0, 0), "white": (255, 255, 255)}
        logo.tint_rgb = (logo.tint_custom if logo.tint_mode == "custom"
                         else fixed.get(logo.tint_mode))
        self.swatches["tint"].config(
            background="#%02x%02x%02x" % (logo.tint_rgb or self.custom_colors["tint"]))
        auto = None
        for key in ("glow", "outline"):
            mode = getattr(logo, key + "_mode")
            if mode in fixed:
                rgb = fixed[mode]
            elif mode == "custom":
                rgb = getattr(logo, key + "_custom")
            else:
                if auto is None:
                    if logo.blend in ("invert", "difference") and self.background:
                        visible = 255 - self._luminance_behind(logo)
                    elif logo.tint_rgb is not None:
                        r, g, b = logo.tint_rgb
                        visible = 0.299 * r + 0.587 * g + 0.114 * b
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

        # The background and the logo are each rendered once, with their
        # effects, at the view scale ("sprites"); moving one only redraws them
        # at a new position. Checkerboard + background is cached as well, so
        # dragging the logo does not touch the background at all.
        f = self.view_scale
        bg = self.background
        bg_key = (cw, ch, resample, bg and (bg.look_key(), bg.x, bg.y, bg.scale, f))
        if self._bg_cache is None or self._bg_cache[0] != bg_key:
            if self._checker is None or self._checker.size != (cw, ch):
                self._checker = checkerboard(cw, ch)
            base = self._checker.copy()
            if bg:
                self._draw_layer(base, bg, "_bg_sprites", region, resample)
            self._bg_cache = (bg_key, base)
        img = self._bg_cache[1].copy()

        show_logo = self.logo and (self.logo_in_banner.get() or not preview)
        if show_logo:
            self._draw_layer(img, self.logo, "_logo_sprites", region, resample)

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

        self._shown = img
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

    def _draw_layer(self, img, layer, cache_attr, region, resample):
        """Draw a layer onto the view image, from cached sprites when it fits."""
        f = self.view_scale
        cw, ch = img.size
        if layer.w * layer.h * f * f > 6 * cw * ch:
            # Much bigger than the view (zoomed right in): draw only what shows.
            render([layer], region, cw, ch, resample=resample, preview=True, base=img)
            return
        key = (resample, layer.look_key(), layer.scale, f)
        cached_key, sprites = getattr(self, cache_attr)
        if cached_key != key:
            sprites = layer_sprites(layer, f, layer.x, layer.y, resample, preview=True)
            setattr(self, cache_attr, (key, sprites))
        sx, sy = self.to_screen(layer.x, layer.y)
        draw_sprites(img, sprites, int(round(sx)), int(round(sy)))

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
        if self._eyedrop:
            return
        handle = self._handle_at(event.x, event.y)
        cursors = {"nw": "top_left_corner", "se": "bottom_right_corner",
                   "ne": "top_right_corner", "sw": "bottom_left_corner"}
        self.canvas.config(cursor=cursors.get(handle, "fleur"))

    def _on_press(self, event):
        self.canvas.focus_set()
        if self._eyedrop:
            callback, self._eyedrop = self._eyedrop, None
            self.canvas.config(cursor="fleur")
            rgb = None
            if self._shown and 0 <= event.x < self._shown.width and 0 <= event.y < self._shown.height:
                rgb = self._shown.getpixel((event.x, event.y))[:3]
            callback(rgb)
            return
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
        if self._eyedrop or not self.drag or not self.active:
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
