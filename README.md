# SC Seamless Banner Tool

A small desktop GUI for making a SoundCloud **banner** and **profile picture** that line up
without a seam: your logo sits in the profile-picture circle, and the background behind it
carries on straight into the banner.

## How it works

SoundCloud's banner is 2480 × 520 px. On desktop, the profile picture covers the
400 × 400 px square that starts 60 px from the top and 60 px from the left of the banner.
The app shows that crop and that square, and exports:

| File | Size | Upload it as |
| --- | --- | --- |
| `<name>.png` | 2480 × 520 | Banner image |
| `<name>_profile.png` | 400, 1000 or 2000 px square | Profile image |

The profile picture is exactly the part of the banner under the avatar, so the two meet seamlessly.

## Usage

```bash
pip install -r requirements.txt
python3 sc_seamless_banner_tool.py
```

(Tkinter ships with Python on Windows and macOS. On Debian/Ubuntu install it with `sudo apt install python3-tk`.)

1. **Choose a background.** It starts out filling the banner. The area outside the
   orange 2480 × 520 frame is dimmed, so you can see what will be cut off.
   Drag to move it; use the mouse wheel, the corner handles or the size slider to resize it.
2. **Next: choose logo.** Pick a PNG with a transparent background. It is placed in the
   profile-picture circle. Move and resize it the same way. Switch between the layers with
   the *Editing* buttons, by clicking a layer, or with **Tab**.
3. Tick **Preview** to see the result as it will look on SoundCloud, then **Export PNGs…**.

When you upload the profile picture, don't zoom or move it in SoundCloud's crop dialog,
or it won't line up with the banner.

### Controls

- Drag: move · Ctrl+drag: snap to the banner and avatar edges and centres
- Mouse wheel or corner handles: resize (Shift + wheel for finer steps)
- Arrow keys: nudge 1 px (Shift: 10 px)
- Tab: switch between background and logo
- Ctrl+O: choose background · Ctrl+S: export

### Effects

The tabs on the right style the logo so it reads well over any background:

- **Logo**
  - **Blend**: how the logo mixes with the background: Normal, Multiply, Screen, Overlay,
    Soft light, Hard light, Darken, Lighten, Add, Difference, or *Invert what's behind*.
  - **Colour**: keep the logo's own colours, or recolour it black, white or any colour.
  - **Opacity**.
- **Outline**: a line around the logo's shape, with **Colour**, **Thickness**, **Softness**
  (blur) and **Opacity**.
- **Glow**: a soft shadow around the logo (the same layered glow as the name on
  [tmasha.github.io](https://tmasha.github.io)), with **Colour**, **Blend** (Screen or Add
  for a light glow), **Size**, **Strength** and **Drop** (how far it falls downwards).
- **Background**: **Brightness**, **Contrast**, **Saturation** and **Blur**, to make the
  logo stand out.

For colours, *Auto* picks black around a light logo and white around a dark one. **Pick…**
(or clicking the colour square) opens a colour picker: choose any colour from the
colour square and hue strip, type a hex or RGB value, use a preset or a recent colour,
or use the **Eyedropper** to take a colour from the banner. The banner updates live
while you pick; Cancel puts the old colour back.

Sizes are in banner pixels. Outline, glow and background blur carry across the edge of
the profile picture into the banner, so it stays seamless.

### Options

- **Include logo in banner**: also draws the logo into the banner image. Leave it on if your
  logo reaches outside the avatar circle so it carries on into the banner.
- **Show name/label area (approx.)**: a rough guide to where SoundCloud puts your name and location.
- **Profile picture size**: 400 px is 1:1 with the banner; 1000 or 2000 px is rendered from your
  original images for a sharper picture.
