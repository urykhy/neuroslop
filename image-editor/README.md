# Image Editor

A single-image GTK 3 editor for Linux/Xorg. It uses Cairo for the canvas and
Pillow for raster operations. It runs independently of `screenshot/`.

## Run on Debian 13

```sh
sudo apt install python3 python3-gi python3-gi-cairo python3-cairo python3-pil \
  gir1.2-gtk-3.0 gir1.2-gdkpixbuf-2.0 gir1.2-pango-1.0
cd image-editor
./image-editor.py                 # blank canvas
./image-editor.py ~/Pictures/photo.jpg
```

Open a file, drop it on the window, or paste an image on the initial blank
canvas. In **Open image**, select a file to preview its thumbnail, dimensions
and format before opening. **New** creates a white or transparent canvas. Run another instance
for a second window. Supported files are static PNG, JPEG, WebP and BMP, up to
40 megapixels and 32,767 pixels per side. EXIF orientation is applied on open.

### Keyboard and mouse shortcuts

Press **F1** or click **?** in the bottom-left corner to see the shortcuts
and mouse gestures. Search by action, category or key combination (for example,
`Ctrl+Shift+S`). You can keep the window open while editing. Press **Escape**
in the shortcuts window to close it. **Tab** hides or shows the canvas controls,
including the help button; F1 still works with the controls hidden.

### Recent files and folders

Right-click **Open** or press **Ctrl+Shift+O** to browse the 20 most recently
opened or saved images, newest first. Click a thumbnail to open it. **×**
removes one entry and **Clear list** removes all entries without deleting files.
Selection exports update the last folder but do not enter the recent list.

Open, Save As and Save selection start in the current image's directory.
With no file open, they use the last folder used successfully. On first launch
or when the directory is missing, they start in your **home directory**.
Preferences and recent paths are kept in `settings.json` and `recent-files.json`
under `$XDG_CONFIG_HOME/image-editor` (normally `~/.config/image-editor`).

## Tools

- **Select (V)**: click an annotation, drag to move, or pull a corner to
  resize. Use the controls below the toolbar to restyle it or adjust opacity.
  **Shift+click** adds or removes objects from the selection. **Ctrl+A**
  selects all drawing objects. Drag a selection together or use the arrow
  keys to nudge it by one pixel (Shift+arrows for ten). **Ctrl+D** duplicates
  the selection. **Page Up** brings it forward one step, **Page Down** sends
  it backward, and **Delete** removes it.
- **Objects** (list icon on the left, or right-click the canvas) lists objects
  from front to back. Use it to select covered drawings, cut areas or image
  adjustments. **Show / hide objects** toggles visibility without deleting
  anything. Hidden objects are excluded from the canvas and saved image.
- **Group** selected objects with Ctrl+G. Selecting a member now selects the
  whole group. Drag or resize them together, or double-click to work on one
  member. Escape returns to the group. Ctrl+Shift+G ungroups it.
  **Rasterize selection** replaces the visible selected artwork inside the
  canvas with one bitmap, without including the background or other drawings.
  Undo restores the original objects.
- **Area (M)**: drag a rectangle. Drag inside the dashed outline to reposition
  it, or drag an edge or corner to resize it. Arrow keys move the outline by
  one pixel; Shift+arrows adjust its right or bottom edge. Enable **Lock ratio**
  to keep the current proportions or hold Shift while dragging a resize handle
  for a single proportional resize. This also works for moved or pasted pixels.
  These adjustments don't change the image. Copy, cut, delete or save the
  selection directly.
  To move actual pixels, press Enter, double-click inside or click **Move
  pixels**, then drag. Escape returns to adjusting the outline before you
  finish moving. Moving creates a snapshot of the visible pixels and a separate
  **Cut** object that hides the source area. Delete the Cut object to reveal
  the original. Paste adds an image object on an existing canvas.
- **Rotate a selection**: drag the round handle above an Area rectangle or a
  selected pasted image. Hold Shift to snap to 15° increments. Escape cancels
  the preview. **Rotate…** in the properties bar turns only the selection by
  an exact number of degrees. An Area rotates in place without a separate
  move step. Its original location becomes transparent where uncovered. The
  canvas size stays fixed; parts outside the canvas are clipped on export.
  The left toolbar's Transform menu still rotates the entire image.
- **Crop (C)**: choose a ratio, drag a rectangle, then adjust the corners or
  move it. Press Enter to apply or Escape to cancel.
- **Pen (P), Line (L), Arrow (A), Rectangle (R), Ellipse (E), Highlight (H)**:
  drag to draw. Rectangles and ellipses can also be filled.
  Hold **Shift** while dragging to snap lines, arrows, pen, highlighter and
  eraser strokes to horizontal, vertical or 45° diagonals. Shift also draws
  squares and circles, and restricts movement to a single axis when dragging
  objects or selections. Keep Shift held until you release the mouse.
- In **Pen (P)**, open the brush picker to choose Pen, textured Pencil,
  Soft brush or square-ended Marker. Use `[` and `]` to change the diameter
  by one pixel. The circle at the pointer shows the brush size. Size and
  opacity are remembered separately for each brush during the session.
  Each stroke is an editable object: use Select to move, resize, recolor,
  change brush or adjust opacity without changing the preset for new strokes.
- **Text (T)**: choose a font, style, color and pixel size, then click or drag
  a box and type directly on the image. Enter adds a line. Click outside or
  press Ctrl+Enter to apply; Escape cancels. With Text or Select, click a
  block to restyle it, drag to move, or double-click to edit. Clearing the
  text and applying removes the block. Resize the box to reflow clipped text
  without changing its font size.
- **Eraser (X)** clears to transparency with an editable stroke. **Fill (F)**
  records the connected area of matching pixels as a recolorable mask. It
  keeps its original shape if you edit objects underneath. **Pick (I)**
  samples a color and switches to Pen.
- **Blur (B)** and **Pixelate (K)** start in Brush mode. Drag to paint the
  effect or choose Rectangle for a rectangular region. Use `[` and `]` for
  brush diameter, Shift for straight strokes and **Soft** to feather blur
  edges. Size is independent of blur radius or pixel block size. Select the
  stroke or region to move, resize or adjust its settings and opacity.
  These are visual effects, not secure redaction tools.
- **Automatic attachment:** the chain button is on by default when drawing
  over a pasted image. Pen (all brushes), Line, Rectangle, Ellipse, Text and
  Highlight attach where you start drawing and can extend outside the image.
  Arrow checks the tip first, then the tail. With overlapping images the
  topmost visible image at that point wins. Fill, Blur, Pixelate and Eraser
  also attach where you start but are clipped to that image. Turn off the
  chain to draw independently. Pasting another image, moving an Area, picking
  a color, cropping and whole-image operations never create attachments.
- Attached objects follow moves, resizes, rotations and copies. Double-click
  one with Select or choose its indented entry in Objects to edit it. Escape
  selects the parent. Right-click a selected drawing for **Attach to image**
  or **Detach from image**. When multiple images are available, their numbers
  match the Objects list.
- The floating left toolbar contains file actions, undo/redo and clipboard
  actions. Its last three buttons open **Resize**, **Transform** (rotate or
  flip) and **Adjustments** (brightness, contrast and grayscale).
  Brightness and contrast preview on the canvas as you drag the sliders.
  Toggle **Live preview** to compare with the original. Apply commits both
  settings in one undo step; Cancel or Escape discards the preview.

Press Tab on the canvas to hide or restore all controls without moving the
image. Scroll to zoom around the pointer. Middle-drag or hold Space and drag to pan.
Ctrl+0 fits, Ctrl+1 shows actual size. Ctrl+Z undoes and Ctrl+Shift+Z redoes.
### History

Press **Ctrl+H** or click the clock on the left. Click a drawing or effect
entry once to select its current version without undoing later work. History
stays open while you edit. Click the eye at the right to hide an object, or
the crossed eye to show it again. All entries for the same object reflect
its visibility. A disabled eye means the step has no current object to toggle.
Close History with **×** or Escape.

**Go to step** restores the whole document at that step. You can return to
later steps until you make another edit, which replaces the redo branch.
History is in memory and bounded by image size and number of edits.

## Saving

**Ctrl+C** copies the selected objects, **Ctrl+X** cuts them and **Ctrl+V**
pastes them as independently editable objects in the same editor window.
Groups retain their relative positions and stacking order. Other applications
receive a PNG, not editable objects. With an Area or Crop rectangle, Copy
copies its visible pixels. Without a selection it copies the whole canvas.
While typing, the shortcuts operate on text instead.

With an Area or Crop rectangle drawn, click **Save selection…** or press
Ctrl+Alt+S to export just that rectangle, including visible annotations.
The selection stays active, and the original filename, unsaved edits and
undo history are unchanged. Choose a separate filename for the export.

Ctrl+S saves to the current file; Ctrl+Shift+S saves a copy under a new name
and switches to that file. Choose the format with the filename extension.
Save As includes JPEG/WebP quality. JPEG and BMP use white for transparency.
Use PNG to keep transparency without lossy compression. Original metadata is
not guaranteed to survive editing.

Saved files are flat images. Saving leaves the objects
editable in the current window, but reopening the file does not restore them.
Resize, rotate and flip transform the background and keep drawings editable.
Brightness, contrast and grayscale are separate effects, not permanent changes
to the drawings. The editor prompts before closing or replacing unsaved work.

## Tests

```sh
sudo apt install xvfb xauth
xvfb-run -a /usr/bin/python3 -m unittest -v
```
