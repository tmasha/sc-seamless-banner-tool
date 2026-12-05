"""A full colour picker for Tkinter: a saturation/brightness square, a hue
strip, hex and RGB fields, preset and recent colours, and an optional
eyedropper. Changes can be previewed live through a callback."""

import colorsys
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageOps, ImageTk

SQUARE = 240          # size of the saturation/brightness square, in pixels
STRIP_W = 22          # width of the hue strip

PRESETS = [
    "#000000", "#404040", "#808080", "#c0c0c0", "#ffffff",
    "#ff5500", "#ff2d55", "#ff3b30", "#ff9500", "#ffcc00",
    "#34c759", "#00c7be", "#30b0ff", "#007aff", "#5856d6",
    "#af52de", "#ff7ac6", "#a2845e", "#1e3a5f", "#3d1e5f",
]
_recent = []           # most recent first, shared by every picker in the app


def rgb_to_hex(rgb):
    return "#%02x%02x%02x" % tuple(int(v) for v in rgb)


def hex_to_rgb(text):
    text = text.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if len(text) != 6:
        raise ValueError(text)
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def _gradients():
    if not hasattr(_gradients, "cache"):
        vertical = Image.linear_gradient("L")                  # 0 at top, 255 at bottom
        horizontal = vertical.transpose(Image.Transpose.ROTATE_90)  # 0 at left, 255 at right
        _gradients.cache = (vertical, horizontal)
    return _gradients.cache


class ColorPicker(tk.Toplevel):
    """Pick any colour. `on_change(rgb)` is called as the colour changes (for a
    live preview). If `eyedropper` is given, it is called with a callback to
    start sampling a colour from the app's canvas. After the window closes,
    `.result` is the chosen (r, g, b), or None if cancelled."""

    def __init__(self, master, initial=(255, 85, 0), title="Pick a colour",
                 on_change=None, eyedropper=None):
        super().__init__(master)
        self.title(title)
        self.transient(master)
        self.resizable(False, False)
        self.on_change = on_change
        self.eyedropper = eyedropper
        self.result = None
        self.initial = tuple(initial)
        self._updating = False
        self._hue_photo = None
        self._square_photo = None
        self._square_hue = None

        h, s, v = colorsys.rgb_to_hsv(*(c / 255.0 for c in self.initial))
        self.h, self.s, self.v = h, s, v
        self._build()
        self._refresh(notify=False)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda e: self._cancel())
        self.bind("<Return>", lambda e: self._ok())
        self.after(10, self.focus_force)

    # ----------------------------------------------------------------- UI --
    def _build(self):
        body = ttk.Frame(self, padding=10)
        body.pack(fill=tk.BOTH, expand=True)

        self.square = tk.Canvas(body, width=SQUARE, height=SQUARE, highlightthickness=1,
                                highlightbackground="#888888", cursor="crosshair")
        self.square.grid(row=0, column=0, rowspan=8, sticky="n")
        self.strip = tk.Canvas(body, width=STRIP_W, height=SQUARE, highlightthickness=1,
                               highlightbackground="#888888", cursor="sb_v_double_arrow")
        self.strip.grid(row=0, column=1, rowspan=8, sticky="n", padx=(8, 12))

        for widget, handler in ((self.square, self._on_square), (self.strip, self._on_strip)):
            widget.bind("<ButtonPress-1>", handler)
            widget.bind("<B1-Motion>", handler)

        hue_col = Image.merge("HSV", (_gradients()[0],
                                      Image.new("L", (256, 256), 255),
                                      Image.new("L", (256, 256), 255))).convert("RGB")
        self._hue_photo = ImageTk.PhotoImage(hue_col.resize((STRIP_W, SQUARE)))
        self.strip.create_image(0, 0, image=self._hue_photo, anchor="nw")
        self.strip_marker = self.strip.create_rectangle(0, 0, 0, 0, outline="#ffffff", width=2)
        self.square_image = self.square.create_image(0, 0, anchor="nw")
        self.square_marker = self.square.create_oval(0, 0, 0, 0, outline="#ffffff", width=2)
        self.square_marker2 = self.square.create_oval(0, 0, 0, 0, outline="#000000", width=1)

        side = ttk.Frame(body)
        side.grid(row=0, column=2, rowspan=8, sticky="n")

        swatches = ttk.Frame(side)
        swatches.pack(anchor="w")
        ttk.Label(swatches, text="New").grid(row=0, column=0)
        ttk.Label(swatches, text="Before").grid(row=0, column=1)
        self.new_swatch = tk.Label(swatches, width=7, height=2, relief="solid", borderwidth=1)
        self.new_swatch.grid(row=1, column=0, padx=(0, 2))
        self.old_swatch = tk.Label(swatches, width=7, height=2, relief="solid", borderwidth=1,
                                   background=rgb_to_hex(self.initial), cursor="hand2")
        self.old_swatch.grid(row=1, column=1)
        self.old_swatch.bind("<Button-1>", lambda e: self.set_rgb(self.initial))

        fields = ttk.Frame(side)
        fields.pack(anchor="w", pady=(10, 0))
        ttk.Label(fields, text="Hex").grid(row=0, column=0, sticky="w")
        self.hex_var = tk.StringVar()
        hex_entry = ttk.Entry(fields, textvariable=self.hex_var, width=9)
        hex_entry.grid(row=0, column=1, sticky="w", pady=2)
        hex_entry.bind("<Return>", lambda e: (self._on_hex(), "break")[1])
        hex_entry.bind("<FocusOut>", lambda e: self._on_hex())

        self.rgb_vars = []
        for i, name in enumerate("RGB"):
            ttk.Label(fields, text=name).grid(row=i + 1, column=0, sticky="w")
            var = tk.StringVar()
            spin = ttk.Spinbox(fields, from_=0, to=255, width=6, textvariable=var,
                               command=self._on_rgb)
            spin.grid(row=i + 1, column=1, sticky="w", pady=1)
            spin.bind("<Return>", lambda e: (self._on_rgb(), "break")[1])
            spin.bind("<FocusOut>", lambda e: self._on_rgb())
            self.rgb_vars.append(var)

        if self.eyedropper:
            self.drop_btn = ttk.Button(side, text="Eyedropper", command=self._start_eyedropper)
            self.drop_btn.pack(anchor="w", fill=tk.X, pady=(10, 0))
            self.drop_hint = ttk.Label(side, text="", foreground="#555555", wraplength=140)
            self.drop_hint.pack(anchor="w")

        palette = ttk.Frame(body)
        palette.grid(row=8, column=0, columnspan=3, sticky="w", pady=(10, 0))
        ttk.Label(palette, text="Presets").grid(row=0, column=0, columnspan=10, sticky="w")
        for i, color in enumerate(PRESETS):
            self._chip(palette, color, 1 + i // 10, i % 10)
        self.recent_frame = ttk.Frame(body)
        self.recent_frame.grid(row=9, column=0, columnspan=3, sticky="w", pady=(6, 0))
        if _recent:
            ttk.Label(self.recent_frame, text="Recent").grid(row=0, column=0, columnspan=10,
                                                             sticky="w")
            for i, color in enumerate(_recent[:10]):
                self._chip(self.recent_frame, color, 1, i)

        buttons = ttk.Frame(body)
        buttons.grid(row=10, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Cancel", command=self._cancel).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="OK", command=self._ok).pack(side=tk.RIGHT, padx=6)

    def _chip(self, parent, color, row, col):
        chip = tk.Label(parent, width=2, background=color, relief="solid", borderwidth=1,
                        cursor="hand2")
        chip.grid(row=row, column=col, padx=1, pady=1)
        chip.bind("<Button-1>", lambda e: self.set_rgb(hex_to_rgb(color)))

    # ------------------------------------------------------------ colour --
    @property
    def rgb(self):
        r, g, b = colorsys.hsv_to_rgb(self.h, self.s, self.v)
        return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))

    def set_rgb(self, rgb):
        h, s, v = colorsys.rgb_to_hsv(*(c / 255.0 for c in rgb))
        if s == 0 or v == 0:
            h = self.h          # keep the hue for greys
        if v == 0:
            s = self.s
        self.h, self.s, self.v = h, s, v
        self._refresh(rgb=tuple(rgb))

    def _refresh(self, notify=True, rgb=None):
        rgb = rgb or self.rgb
        if self._square_hue != self.h:
            vertical, horizontal = _gradients()
            square = Image.merge("HSV", (Image.new("L", (256, 256), int(self.h * 255) % 256),
                                         horizontal, ImageOps.invert(vertical))).convert("RGB")
            self._square_photo = ImageTk.PhotoImage(square.resize((SQUARE, SQUARE)))
            self.square.itemconfig(self.square_image, image=self._square_photo)
            self._square_hue = self.h
        x, y = self.s * (SQUARE - 1), (1 - self.v) * (SQUARE - 1)
        self.square.coords(self.square_marker, x - 6, y - 6, x + 6, y + 6)
        self.square.coords(self.square_marker2, x - 7, y - 7, x + 7, y + 7)
        hy = self.h * (SQUARE - 1)
        self.strip.coords(self.strip_marker, 1, hy - 3, STRIP_W - 1, hy + 3)
        self.new_swatch.config(background=rgb_to_hex(rgb))
        self._updating = True
        self.hex_var.set(rgb_to_hex(rgb))
        for var, value in zip(self.rgb_vars, rgb):
            var.set(str(value))
        self._updating = False
        if notify and self.on_change:
            self.on_change(rgb)

    def _on_square(self, event):
        self.s = min(1.0, max(0.0, event.x / (SQUARE - 1)))
        self.v = min(1.0, max(0.0, 1 - event.y / (SQUARE - 1)))
        self._refresh()

    def _on_strip(self, event):
        self.h = min(1.0, max(0.0, event.y / (SQUARE - 1)))
        self._refresh()

    def _on_hex(self):
        if self._updating:
            return
        try:
            rgb = hex_to_rgb(self.hex_var.get())
        except ValueError:
            self._refresh(notify=False)
            return
        if rgb != self.rgb:
            self.set_rgb(rgb)

    def _on_rgb(self):
        if self._updating:
            return
        try:
            rgb = tuple(min(255, max(0, int(float(v.get())))) for v in self.rgb_vars)
        except ValueError:
            self._refresh(notify=False)
            return
        if rgb != self.rgb:
            self.set_rgb(rgb)

    # -------------------------------------------------------- eyedropper --
    def _start_eyedropper(self):
        self.drop_hint.config(text="Click anywhere on the banner…")
        self.eyedropper(self._on_sampled)

    def _on_sampled(self, rgb):
        self.drop_hint.config(text="")
        if rgb is not None:
            self.set_rgb(rgb)
        self.lift()
        self.focus_force()

    # ----------------------------------------------------------- closing --
    def _ok(self):
        self._on_hex()
        self.result = self.rgb
        color = rgb_to_hex(self.result)
        if color in _recent:
            _recent.remove(color)
        _recent.insert(0, color)
        del _recent[10:]
        self.destroy()

    def _cancel(self):
        self.result = None
        if self.on_change:
            self.on_change(self.initial)
        self.destroy()

    def show(self):
        """Wait until the picker closes; returns the colour or None."""
        self.wait_window(self)
        return self.result
