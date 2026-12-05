#!/usr/bin/env python3
"""SoundCloud Image Helper.

A small GUI for making a SoundCloud header (banner) and profile picture that
line up seamlessly.

Workflow
  1. Pick a background image. It is shown inside the 2480 x 520 SoundCloud
     header crop; drag it to move it, and use the mouse wheel, the corner
     handles or the size slider to resize it.
  2. Pick a logo (a PNG with a transparent background). It is placed over the
     profile-picture spot, which is the 400 x 400 square 60 px from the top
     and 60 px from the left of the header. Move and resize it as you like.
  3. Export. Two PNGs are written: the header (2480 x 520) and the profile
     picture, which is exactly the part of the header under the avatar, so
     the two images meet without a seam on your SoundCloud page.

Requires Python 3 with Tkinter and Pillow (pip install pillow).
"""

import os
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    from PIL import Image, ImageDraw, ImageOps, ImageTk
except ImportError:  # pragma: no cover - shown to the user at start-up
    sys.stderr.write("This program needs Pillow: pip install pillow\n")
    raise

# --- SoundCloud geometry (in header pixels) ---------------------------------
BANNER_W, BANNER_H = 2480, 520
AVATAR_X, AVATAR_Y, AVATAR_SIZE = 60, 60, 400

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

VIEW_MARGIN = 0.12      # workspace shown around the header, as a fraction of its width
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
    """An image placed on the header. x, y: top-left corner in header pixels;
    scale: header pixels per source pixel."""

    def __init__(self, name, image, path):
        self.name = name
        self.image = image
        self.path = path
        self.x = 0.0
        self.y = 0.0
        self.scale = 1.0

    @property
    def w(self):
        return self.image.width * self.scale

    @property
    def h(self):
        return self.image.height * self.scale

    def contains(self, bx, by):
        return self.x <= bx <= self.x + self.w and self.y <= by <= self.y + self.h

    def set_scale(self, scale, ax=None, ay=None):
        """Change scale keeping the header point (ax, ay) fixed (default: centre)."""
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


def render(layers, region, out_w, out_h, fill=(0, 0, 0, 0), resample=LANCZOS):
    """Render the part `region` = (x, y, w, h) of the header, in header pixels,
    to an RGBA image of out_w x out_h, resampling each layer from its source
    image so nothing is resized twice."""
    rx, ry, rw, rh = region
    fx, fy = out_w / rw, out_h / rh
    out = Image.new("RGBA", (out_w, out_h), fill)
    for layer in layers:
        if layer is None:
            continue
        # Visible part of the layer, in header pixels.
        x0 = max(layer.x, rx)
        y0 = max(layer.y, ry)
        x1 = min(layer.x + layer.w, rx + rw)
        y1 = min(layer.y + layer.h, ry + rh)
        if x1 <= x0 or y1 <= y0:
            continue
        # Destination rectangle in output pixels.
        dx0 = int(round((x0 - rx) * fx))
        dy0 = int(round((y0 - ry) * fy))
        dx1 = int(round((x1 - rx) * fx))
        dy1 = int(round((y1 - ry) * fy))
        if dx1 <= dx0 or dy1 <= dy0:
            continue
        # Map the destination rectangle back to source pixels (exactly, so the
        # rounding above does not shift the image).
        s = layer.scale
        sx0 = ((rx + dx0 / fx) - layer.x) / s
        sy0 = ((ry + dy0 / fy) - layer.y) / s
        sx1 = ((rx + dx1 / fx) - layer.x) / s
        sy1 = ((ry + dy1 / fy) - layer.y) / s
        iw, ih = layer.image.size
        box = (max(0.0, sx0), max(0.0, sy0), min(float(iw), sx1), min(float(ih), sy1))
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        piece = layer.image.resize((dx1 - dx0, dy1 - dy0), resample, box=box)
        out.alpha_composite(piece, (dx0, dy0))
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
        root.title("SoundCloud Image Helper")
        root.geometry("1280x720")
        root.minsize(900, 520)

        self.background = None
        self.logo = None
        self.active = None          # the layer being edited
        self.drag = None            # current mouse drag state
        self.view_scale = 1.0       # screen pixels per header pixel
        self.view_ox = 0.0          # screen position of header (0, 0)
        self.view_oy = 0.0
        self._checker = None
        self._photo = None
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
                ("Fill header", lambda: self._fit(self.background, (0, 0, BANNER_W, BANNER_H), True)),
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
        ttk.Checkbutton(opts, text="Include logo in header", variable=self.logo_in_banner,
                        command=self.request_redraw).pack(side=tk.LEFT, padx=8)
        ttk.Label(opts, text="Profile picture size:").pack(side=tk.LEFT, padx=(12, 2))
        ttk.Combobox(opts, textvariable=self.avatar_px, values=(400, 1000, 2000),
                     width=6, state="readonly").pack(side=tk.LEFT)

        self.canvas = tk.Canvas(self.root, background="#1e1e22", highlightthickness=0,
                                cursor="fleur")
        self.canvas.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.status = ttk.Label(self.root, padding=(8, 0, 8, 4), anchor="w")
        self.status.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Label(self.root, padding=(8, 3, 8, 0), anchor="w", foreground="#555555",
                  text="Drag to move · mouse wheel or corner handles to resize (Shift = finer) · "
                       "Ctrl+drag snaps to the header and avatar · arrow keys nudge (Shift ×10) · "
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

    def _update_controls(self):
        if self.background is None:
            step = "Step 1 — choose a background image"
        elif self.logo is None:
            step = ("Step 1 — position the background inside the 2480×520 header, "
                    "then choose your logo")
        else:
            step = "Step 2 — position your logo, then export"
        self.step_label.config(text=step)

        self.next_btn.config(text="Change logo…" if self.logo else "Next: choose logo…",
                             state=tk.NORMAL if self.background else tk.DISABLED)
        self.rb_bg.config(state=tk.NORMAL if self.background else tk.DISABLED)
        self.rb_logo.config(state=tk.NORMAL if self.logo else tk.DISABLED)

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
        self.active = layer
        self.layer_choice.set("logo")
        self._update_controls()
        self.request_redraw()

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
        c = self.canvas
        cw, ch = self._layout()
        c.delete("all")

        # Whole visible workspace, rendered in one pass.
        region_x, region_y = self.to_banner(0, 0)
        region = (region_x, region_y, cw / self.view_scale, ch / self.view_scale)
        if self._checker is None or self._checker.size != (cw, ch):
            self._checker = checkerboard(cw, ch)
        img = self._checker.copy()
        resample = BILINEAR if self._fast else LANCZOS
        preview = self.preview_mode.get()

        fx0, fy0 = self.to_screen(0, 0)
        fx1, fy1 = self.to_screen(BANNER_W, BANNER_H)
        frame_box = (int(round(fx0)), int(round(fy0)), int(round(fx1)), int(round(fy1)))

        if preview:
            layers = self._banner_layers()
        else:
            layers = [self.background, self.logo]
        if any(layers):
            img.alpha_composite(render(layers, region, cw, ch, resample=resample))

        # Dim (or hide) what falls outside the header crop.
        shade = Image.new("RGBA", (cw, ch), (16, 16, 20, 255 if preview else 170))
        ImageDraw.Draw(shade).rectangle([frame_box[0], frame_box[1],
                                         frame_box[2] - 1, frame_box[3] - 1], fill=(0, 0, 0, 0))
        img.alpha_composite(shade)

        if preview and self.logo:
            # Show the profile picture as SoundCloud does: a circle over the header.
            size = max(1, int(round(AVATAR_SIZE * self.view_scale)))
            av = render([self.background, self.logo], self._avatar_box(0.0), size, size,
                        resample=resample)
            circle = Image.new("L", (size, size), 0)
            ImageDraw.Draw(circle).ellipse([0, 0, size - 1, size - 1], fill=255)
            ax, ay = self.to_screen(AVATAR_X, AVATAR_Y)
            img.paste(av, (int(round(ax)), int(round(ay))), circle)

        self._photo = ImageTk.PhotoImage(img)
        c.create_image(0, 0, image=self._photo, anchor="nw")

        # Header frame.
        c.create_rectangle(*frame_box, outline="#ff5500", width=2)
        c.create_text(frame_box[0], frame_box[1] - 6, anchor="sw", fill="#ff9a5c",
                      text=f"SoundCloud header crop  {BANNER_W} × {BANNER_H}")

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
            if event.state & 0x0004:  # Ctrl: snap edges to the header and avatar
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
            title="Save header as…", defaultextension=".png",
            initialfile="soundcloud_header.png", filetypes=[("PNG image", "*.png")])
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
        try:
            banner = render(self._banner_layers(), (0, 0, BANNER_W, BANNER_H),
                            BANNER_W, BANNER_H, fill=(0, 0, 0, 255))
            size = int(self.avatar_px.get())
            layers = [self.background] + ([self.logo] if self.logo else [])
            avatar = render(layers, self._avatar_box(0.0), size, size, fill=(0, 0, 0, 255))
            banner.convert("RGB").save(banner_path, optimize=True)
            avatar.convert("RGB").save(avatar_path, optimize=True)
        except Exception as exc:
            messagebox.showerror("Export failed", str(exc))
            return
        finally:
            self.root.config(cursor="")

        uncovered = self._uncovered_note()
        messagebox.showinfo(
            "Exported",
            f"Header ({BANNER_W}×{BANNER_H}):\n{banner_path}\n\n"
            f"Profile picture ({size}×{size}):\n{avatar_path}\n\n"
            "Upload the header as your SoundCloud header image and the profile "
            "picture as your profile image. Don't zoom or move the profile picture "
            "in SoundCloud's crop dialog, or the two won't line up." + uncovered)

    def _uncovered_note(self):
        bg = self.background
        if bg.x > 0.5 or bg.y > 0.5 or bg.x + bg.w < BANNER_W - 0.5 or bg.y + bg.h < BANNER_H - 0.5:
            return "\n\nNote: the background doesn't cover the whole header; the gaps were filled with black."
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
