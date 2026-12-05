# SC Seamless Banner Tool

A small desktop GUI for making a SoundCloud **header** and **profile picture** that line up
without a seam: your logo sits in the profile-picture circle, and the background behind it
carries on straight into the header.

## How it works

SoundCloud's header is 2480 × 520 px. On desktop, the profile picture covers the
400 × 400 px square that starts 60 px from the top and 60 px from the left of the header.
The app shows that crop and that square, and exports:

| File | Size | Upload it as |
| --- | --- | --- |
| `<name>.png` | 2480 × 520 | Header image |
| `<name>_profile.png` | 400, 1000 or 2000 px square | Profile image |

The profile picture is exactly the part of the header under the avatar, so the two meet seamlessly.

## Usage

```bash
pip install -r requirements.txt
python3 sc_seamless_banner_tool.py
```

(Tkinter ships with Python on Windows and macOS. On Debian/Ubuntu install it with `sudo apt install python3-tk`.)

1. **Choose a background.** It starts out filling the header. The area outside the
   orange 2480 × 520 frame is dimmed, so you can see what will be cut off.
   Drag to move it; use the mouse wheel, the corner handles or the size slider to resize it.
2. **Next: choose logo.** Pick a PNG with a transparent background. It is placed in the
   profile-picture circle. Move and resize it the same way. Switch between the layers with
   the *Editing* buttons, by clicking a layer, or with **Tab**.
3. Tick **Preview** to see the result as it will look on SoundCloud, then **Export PNGs…**.

When you upload the profile picture, don't zoom or move it in SoundCloud's crop dialog,
or it won't line up with the header.

### Controls

- Drag: move · Ctrl+drag: snap to the header and avatar edges and centres
- Mouse wheel or corner handles: resize (Shift + wheel for finer steps)
- Arrow keys: nudge 1 px (Shift: 10 px)
- Tab: switch between background and logo
- Ctrl+O: choose background · Ctrl+S: export

### Options

- **Include logo in header**: also draws the logo into the header image. Leave it on if your
  logo reaches outside the avatar circle so it carries on into the header.
- **Show name/label area (approx.)**: a rough guide to where SoundCloud puts your name and location.
- **Profile picture size**: 400 px is 1:1 with the header; 1000 or 2000 px is rendered from your
  original images for a sharper picture.
