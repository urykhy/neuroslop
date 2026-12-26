# Region screenshots on Debian 13

`screenshot.py` is a standalone Python 3 / GTK 3 script for a single-monitor Xorg session. It captures a selected region and doesn't need to run in the background. It doesn't offer whole-screen or window capture.

## Install and bind a hotkey

On a working Xorg/Fluxbox desktop, install the app dependencies using Debian's packages (no `pip` needed):

```sh
sudo apt install python3 python3-gi python3-cairo python3-gi-cairo \
  gir1.2-gtk-3.0 gir1.2-gdkpixbuf-2.0 ca-certificates
/usr/bin/python3 /absolute/path/to/screenshot.py
```

For optional text recognition, install Tesseract and both language packs for the default **English + Russian** mode. If you install only one language pack, select that language in the editor.

```sh
sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus
```

Add this line to `~/.fluxbox/keys`, replace the path, and use **Reconfigure** in the Fluxbox menu. Replace an existing `Print` binding rather than adding a second one.

```text
Print :Exec /usr/bin/python3 /absolute/path/to/screenshot.py
```

## Use

Closing the editor or starting another capture with unsaved edits offers **Save…**, **Discard**, and **Cancel**. Cancelling the file chooser or a failed save keeps the current editor open. Copying or uploading does not mark edits as saved.

- Press the hotkey and drag to select a region. Drag an edge or corner to resize it, drag inside to move it, or drag away from the selection to start over. The overlay updates its dimensions in pixels as you drag. Press **Enter** or double-click inside to capture; press **Esc** to cancel.
- The Excalidraw-inspired editor has a centered icon toolbar, a properties strip, and a dotted workspace. The window fits the capture up to the monitor's usable area. Small images are centered; larger images scroll at their original size. The dots and controls are never exported. Hover over the tool icons for names and shortcuts: **Select** (V), **Crop** (C), **Pen** (P), **Arrow** (A), **Rectangle** (R), **Highlighter** (H), and **Text** (T). Crop shows the new dimensions as you drag and applies on release. Choose a preset annotation size from the `px` dropdown. Use **Undo** / **Redo** (Ctrl+Z / Ctrl+Shift+Z) to revert or restore edits, including crops.
- Use **Select** (the pointer icon) and drag a drawing or text block to move it. Click an annotation to show its handles, then drag a corner to resize it. With an annotation selected, press **Delete** to remove it, or use **Color** and **Size** to change its color and stroke width or font size. Dragging a text box's handles changes its wrapping area instead of its font size. These edits are undoable and do not change the defaults for new annotations.
- With the **Text** tool, drag a rectangle and type directly on the canvas. The text box is transparent, so you can see the screenshot underneath as you type. Click outside the box or press **Ctrl+Enter** to apply; press **Esc** to cancel. Click a block to select it, drag its bottom-right handle to resize and reflow the text, or double-click it to edit again. Text is clipped at the bottom of the block; make it taller if you need more lines.
- Choose **OCR** (O) and drag a rectangle around the text you want to extract. The default **English + Russian** mode recognizes both scripts in the same region without switching languages. If a short or ambiguous region is misread, select **English** or **Russian** in the **OCR language** dropdown and try again. Choose **Copy text** in the result dialog. OCR runs locally with Tesseract and does not crop, change, or upload the screenshot.
- Click the **camera icon** to capture another region. The editor hides while you wait and choose a region. The `s` dropdown offers 0, 1, 3 (default), 5, and 10 seconds. Confirming a new region replaces the current image; pressing **Esc** restores the existing editor and its edits. The hotkey still opens the region selector immediately.
- Use **Save…** (Ctrl+S) and choose a filename ending in `.png`, `.jpg`, or `.jpeg`, or use **Copy image** (Ctrl+C) to paste directly into another app. Both use the flattened result and contain only the visible crop. While typing in a text box, Ctrl+C still copies selected text. If your desktop doesn't run a clipboard manager, keep the editor open until you've pasted the image.
- Use **Upload…** to send the flattened crop as PNG to tmpfiles.org. This is optional and requires no account. The link opens a page with the image preview and a download button, and expires after 24 hours. Anyone with the link can view the image before it expires; expiration cannot remove copies others made. If the host returns an error, the editor keeps your image so you can save it locally or try again later. If your desktop has no clipboard manager, keep the editor open until you've pasted the copied link.

For uploads, the script uses `https_proxy` if set, otherwise it uses `http_proxy` to tunnel the HTTPS connection. It honors `no_proxy` and their uppercase equivalents. A Fluxbox hotkey inherits the Fluxbox session environment; if your proxy is only set in a terminal, set it in the session or in the hotkey command instead:

```text
Print :Exec env http_proxy=http://proxy.example:3128 /usr/bin/python3 /absolute/path/to/screenshot.py
```

## Tests

To run the tests without a running Xorg desktop, install `xvfb` and `xauth`, then run:

```sh
xvfb-run -a /usr/bin/python3 -m unittest -v
```

Upload tests mock the host and do not send any images over the network.
