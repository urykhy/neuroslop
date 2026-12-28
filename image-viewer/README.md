# Image Viewer

A GTK 3 image browser for Debian/Xorg and Fluxbox. Python and Pillow handle
image decoding; Cairo draws the grid, fitted photo and filmstrip.

```sh
sudo apt install python3 python3-gi python3-gi-cairo python3-cairo python3-pil \
  gir1.2-gtk-3.0 gir1.2-gdkpixbuf-2.0 gir1.2-pango-1.0
cd image-viewer
./image-viewer.py                        # Pictures or the working directory
./image-viewer.py ~/Pictures             # Brief view
./image-viewer.py ~/Pictures/photo.jpg   # View mode
```

Brief view shows center-cropped thumbnails with a two-pixel gap and no photo
captions. Select a photo to see its filename in the status bar. Double-click to
open the uncropped image. Folder tiles keep their names.
Direct subfolders appear first. Folders without any supported image files in
their subtree are hidden. Visible folders get a collage of up to three photos,
looking in the folder first, then in its descendants.
Double-click a folder or select it and press Enter to open it. Backspace
goes up one level, stopping at the browsing root. Opening a folder from the
command line, chooser or bookmarks sets the root. Paths in the toolbar start
there, e.g. `camera / Trips / Oslo`. Folder tiles are excluded from batch actions.
Select text in the toolbar path and press **Ctrl+C** to copy it, or click the
copy button beside it for the full folder path (including the filename in View mode).

Right-click a tree row, folder tile or photo to bookmark the folder. Expand
folder bookmarks with their arrows or click their names to open them.
Right-click a bookmark and choose **Rename bookmark…** to give it a custom
label in the sidebar and bookmark menus. This never renames the file or folder.
Save a blank label to restore its original name.
Use the vertical tabs on the left to switch between Folders, Bookmarks and Places.
Each tree keeps its selection, expanded branches and scroll position. Switching
tabs does not change the displayed photos. Click the active tab to collapse the
tree to icons, or press **F9** to hide the entire sidebar. Drag the divider beside
the images to resize the tree. The width and last tab are remembered on restart.

Double-click the toolbar path or press **Ctrl+F** to search. Type at least three characters
to search the current folder and its subfolders as you type. All space-separated
text terms must match the full path, ignoring case. This includes the filename,
the current folder and parents above a bookmark or browsing root. Matching a
parent never adds results from sibling folders. Backspace to fewer than three
characters to restore the folder, or press Escape to close search.

Click a folder in either sidebar tree to keep the query and see only its
matches, including subfolders. Within the original search area, switching
branches reuses the results. Selecting a folder outside that area starts the
same search there. Escape returns to normal browsing in the selected folder.

Violet counts include photos in subfolders. They load in the background and
switch to matching counts during search or Photo Sphere filtering. Branches
without results are dimmed, not removed. F5 refreshes cached counts.

For date searches, use an English or Russian month name, optionally with a
four-digit year: `May 2026`, `май 2026`, `мая 2026` or `Beach May 2026`.
Without a year, the month matches any year. A year alone remains a path search.
Dates use EXIF DateTimeOriginal, falling back to the local file modification
date. The first date search reads image metadata; subsequent searches reuse
cached dates for unchanged files.

Results are grouped by directory. Each group follows the current sort order,
and its first matching photo determines the group's position. With newest first,
the directory containing the newest match appears first.

Search and Photo Sphere scans always include subfolders. Scans skip directory
symlinks and inaccessible subfolders. Press Escape to cancel a scan. The sort
menu orders images by filename, modification time, file size or pixel count
(Dimensions), ascending or descending. Newest modified first is the default.
Sorting by dimensions reads image headers.

View mode fits the entire image above a clickable filmstrip. Scroll over the
photo to zoom around the pointer, then drag to pan. For image navigation instead,
choose **Preferences → Mouse wheel over photo → Browse images**. Ctrl+wheel
temporarily switches to the other action. Scroll over the filmstrip
to change photos. When the strip overflows, drag its horizontal scrollbar to
browse thumbnails without changing the large image. Click a thumbnail to open
it. Double-click the large photo to return to the same grid position. If you
choose a different photo in View, the grid scrolls only as needed to show it.

In **Preferences → Photo background**, choose the system theme (default), a
solid preset or custom color, ambient glow from the photo edges, or a blurred
copy of the image. Adjust brightness and diffusion for either dynamic mode.
Changes preview immediately; Cancel restores the previous appearance. Only the
photo area changes, including in fullscreen. Small samples are cached in memory
from already decoded previews without rereading the file.

Press **B** in View mode to cycle through system, black, neutral gray, white,
ambient and blurred backgrounds for this session. Save in Preferences to keep
the current choice for future launches.

| Shortcut | Action |
| --- | --- |
| Ctrl+O | Choose a folder |
| Ctrl+, | Preferences: mouse wheel and image editor |
| Ctrl+F | Search recursively |
| Ctrl+C | Copy the full-resolution image to the clipboard |
| Ctrl+Shift+C | Copy the absolute path (one per line for multiple photos) |
| F9 | Toggle the resizable sidebar |
| Backspace | Open the parent folder |
| F or F11 | Toggle fullscreen; move the pointer to the bottom to reveal the filmstrip |
| + / − / 0 | Zoom in / out / fit |
| I | Image details, including available EXIF and GPS data |
| Arrows, Home, End | Select an image |
| Ctrl+click / Shift+click | Toggle a selection / select a range in the grid |
| Shift+arrows / Ctrl+A | Extend the selection / select all in the grid |
| Enter / Escape | View image / return to grid |
| Space | Switch modes with the canvas focused |
| Ctrl+B | Open bookmarks, bookmark a folder or photo, remove bookmarks |
| Ctrl+D | Toggle the selected image or folder bookmark |
| Right-click or Shift+F10 | File menu, including Copy to and Move to |
| F2 | Rename |
| Delete | Confirm moving selected images to Trash |
| E | Open the selected photo in the configured editor |
| R / C | Rotate / Crop |
| S | Toggle interactive Photo Sphere viewing |
| P | Pause, resume or replay an animated GIF |
| F5 | Refresh the folder (also happens when the editor exits) |
| Ctrl+Q | Quit |

Delete checks Trash support for each selected file. If a mount cannot use
Trash, the viewer lists the affected paths and offers a red **Delete Permanently**
button. Cancel is the default. For mixed selections the viewer confirms Trash
first, then separately asks about unsupported files. Cancelling the second
dialog leaves those files untouched; files already in Trash stay there.
Permission errors are reported rather than automatically retried as deletions.

Copy, move and Trash apply to the grid selection. Copy and move put the files
directly into the chosen destination folder, without recreating subfolders.
Existing names are never overwritten. On a conflict, other files are still
processed and the viewer reports failures. Rename acts on one image at a time.
Bookmarks follow moves and renames made in the viewer. Folder bookmarks open
the grid; image bookmarks open View mode. A violet flag marks saved photos.

Rotate and Crop support static PNG, JPEG, BMP and WebP. In Crop, drag to draw
a rectangle, drag inside it to move, or drag an edge or corner to resize it.
Arrows move by one pixel and Shift+arrows adjust the right or bottom edge.
**Save copy** writes a `-rotated` or `-cropped` sibling and refuses to
overwrite a previous copy. **Replace original**
overwrites the selected file. JPEGs are re-encoded and metadata may be lost.
The saved image stays selected at the same position in the grid or filmstrip.
When saving a copy, the original follows it. F5 reapplies the sort order.

Click the **Photo Spheres only** globe beside Search on the left of the toolbar
to filter the current folder by Google GPano metadata. During scanning the globe
becomes a Stop button. Click it again or press Escape to cancel and keep your
previous results. Closing the viewer also cancels scanning. Only tagged Photo
Spheres are included, even in nested folders. The filter applies to the grid,
filmstrip and search results. After the scan, click the globe again to return to all images.

Google Photo Spheres with equirectangular GPano metadata automatically open in
360° view. Disable **Open tagged Photo Spheres in 360° view** in Preferences
(Ctrl+,) to start flat instead. Press **S** or use the right-click menu to switch views
for the current photo. Untagged images stay flat by default; **S** also works with
untagged 2:1 panoramas. Panoramas start fully zoomed out (125° horizontal field
of view). Drag to look around, zoom with +/− or the zoom wheel, and press 0 to
restore the initial direction and widest view. Rendering is local and does not change the file.
**Copy image** copies the original flat, orientation-corrected pixels, not the
zoomed viewport or the 360° projection. Animated images copy their first frame.

## Offline location search

Right-click a photo and choose **Image details…**, or press **I**, to see its
metadata and GPS coordinates. Search for `gps:yes` or `gps:no`
to filter by the presence of usable coordinates, even without geographic data.
The viewer never sends photos or coordinates to a geocoding service.

For place names, choose **Preferences → Offline locations → Download and install**.
This explicitly downloads about 24 MB of worldwide cities and borders and builds
a local SQLite database (about 63 MiB) in `~/.local/share/image-viewer/geography.db`
or `$XDG_DATA_HOME/image-viewer/geography.db`. Requires SQLite with R-tree support
(included in Debian's Python SQLite). Use the same dialog to update or remove it.
No internet connection is needed after installation. Updates replace the previous
database only after a successful import. The installer shows the current file,
bytes transferred and, when the server provides its size, a progress percentage.
For HTTPS downloads it uses HTTP CONNECT proxies configured via `https_proxy`,
`all_proxy` or `http_proxy` (including uppercase variants), then the desktop's
GIO proxy settings. `no_proxy` exclusions take precedence.

- Type place names directly: `Rome`, `Рим`, `New York`, `Италия май 2026`.
  Combine cities, countries, dates and path terms, e.g. `Rome Italy May 2026`.
  **Include locations in normal searches** is on by default.
- `gps:yes sunset` — photos with coordinates matching the other search terms.

Places, the status bar and Info use `LANG` alone for geographic names. Launch
with `LANG=ru_RU.UTF-8 ./image-viewer.py` for Russian. All other values and an
unset `LANG` use English. Missing Russian names fall back to English, then the
database's primary name. Both languages remain searchable. The bundled
`place-names.zip` works with existing databases without reindexing any photos.

The status bar and Info show the nearest indexed settlement in the country
containing the coordinates, up to 60 km away. These are **not postal addresses**.
Districts, coastlines, disputed borders, rural areas and missing translations
can give approximate or incomplete results. Existing cached coordinates are
reused. The first GPS search over unindexed files may read their headers. Enable
**Resolve locations during background indexing** to prepare indexed bookmarks
in advance. Removing the geography database does not erase the photo cache.

The **Places** pin in the sidebar ranks the 100 most photographed settlements
in the current folder and its subfolders, using the active search and Photo
Sphere filter. It uses cached GPS information first. **Scan for places** checks
remaining files; you can stop this scan and keep the completed work. Click a
city to see its photos, then another to switch cities, or **All places** to
return to the previous results. Photos without a known settlement are omitted
from the ranking. The Places tab also offers installation when data is missing.

Data: [GeoNames cities1000 and countryInfo](https://download.geonames.org/export/dump/)
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), filtered and
converted to SQLite; [Natural Earth 1:10m Admin 0 Countries](https://www.naturalearthdata.com/)
(public domain), converted to latitude bands for point-in-polygon tests.
The bundled labels are derived from [GeoNames alternateNamesV2 and cities1000](https://download.geonames.org/export/dump/)
(CC BY 4.0, filtered to English and Russian settlement names) and Natural Earth
country names. `tools/place_names.py` rebuilds the archive from those local datasets.

## Formats and editing

Supported: PNG, JPEG, BMP, WebP, GIF and TIFF, up to 64 MP. Animated GIFs
play automatically in View mode, including fullscreen. The grid, filmstrip
and folder previews stay still. Other multi-frame formats show the first frame.
Image Editor has its own limits and supports PNG, JPEG, BMP and WebP.

In **Preferences** (Ctrl+,), browse for an editor executable or enter a
command name such as `gimp`. The viewer passes the photo path as one argument;
do not include flags or shell quoting. Clear the field to restore automatic
detection: `image-editor` on `PATH`, then `image-editor.py` on `PATH`, then
`../image-editor/image-editor.py` alongside the viewer project.

On Linux, thumbnail workers run at nice +5 (or their inherited nice value if
higher), separate from the workers that open photos and perform file operations.
The grid decodes up to four thumbnails concurrently, loading visible
thumbnails first. It preloads up to three photo rows in the scroll direction
and one behind, nearest rows first. Each completed read frees a slot for the
next thumbnail without waiting for a redraw. Workers also crop and scale photos
to the grid cell size. The grid redraws just the completed cells and reuses
rendered tiles while scrolling. View mode prioritizes the selected photo,
then preloads one neighbor at a time, starting in the direction of travel.
Recent off-screen photos and thumbnails (including rendered tiles) are kept
in separate RAM caches (up to 128 MiB each)
in addition to the active viewport. Bookmarks and `preferences.json` (sort field,
direction, wheel mode and editor) live in `~/.config/image-viewer/` and
thumbnails in `~/.cache/image-viewer/` (respects XDG overrides). Cached previews
can outlive deleted files; remove the cache directory to clear them.

The viewer keeps a local SQLite search index at `~/.cache/image-viewer/index.db`.
Browsing, background sidebar counts and searches populate it incrementally.
It stores paths, file sizes, modification times and inodes. Capture year/month,
image dimensions and Photo Sphere flags are saved on demand, not read from
every photo at startup. The first search checks directories for changes;
metadata searches also check file versions. Refining a search reuses the
indexed listings. Press **F5** to rescan if files change during a search.

If the index is unavailable, the viewer reads the filesystem directly. Paths
and metadata for previously visited folders may remain in the database. To
clear just the index, close the viewer and delete `index.db`; it will be rebuilt
as needed. This does not affect originals, bookmarks or preferences.

The **Cache** reading in the status bar counts decoded photos and thumbnails in
RAM, not the application's entire memory use. Click it for a breakdown, the
size and count of cached thumbnails and the index size. Disk usage is measured in the
background only when you open the popover.

## Optional background indexing

Right-click a folder bookmark and enable **Index in background** to prepare its
metadata for future searches. This is off by default. **Index now** runs one
incremental pass without changing the saved setting. **Rebuild index** rereads
all headers in that bookmark, including previously unreadable images. Click
**Cache** to see progress or pause and resume the queue.

The **Geographic index** section counts GPS-tagged and untagged photos across
the whole cache, excluding unchecked files and recorded header errors. A location
is resolved when the installed database identifies a country; a nearby city is
not required. Countries and cities are counted once each. During indexing the
open popover and visible Places list refresh about every five seconds as batches
are saved, then again at completion. These updates read SQLite, not photo files.
The Places ranking still follows your current folder and filters.

One worker waits for three seconds of inactivity, checks file versions, then
opens new or changed files one at a time. It yields to browsing, searches and
GIF playback. Enabled bookmarks are checked again every 30 minutes while the
viewer runs. Closing the viewer stops the worker; completed records are reused
on the next pass. No separate daemon or thumbnail generation is involved.

In addition to the search fields, the local index stores available capture
timestamps, EXIF orientation, camera, lens and GPS coordinates. There are no
network requests or changes to originals. Disabling indexing stops future
passes but does not erase cached metadata. Delete the index as described above
to clear it. Linux `ionice` is used when available, but is not required.

## Optional Vulkan acceleration for Photo Spheres

The Python viewer works without Vulkan. To add the optional compute shader on
Debian, install the Vulkan driver for your GPU (e.g. `mesa-vulkan-drivers` for
Intel or AMD), then build in `image-viewer/`:

```sh
sudo apt install build-essential libvulkan-dev glslc
make vulkan
./image-viewer.py ~/Pictures/panorama.jpg
```

In 360° view the status bar shows **360° · Vulkan** or **360° · CPU**. The
shader projects a panorama uploaded once per viewing session. The worker reads
the rendered frame back for GTK/Cairo, so this is not zero-copy. The grid,
filmstrip, ordinary photos and file scans do not use Vulkan.

Automatic mode skips software Vulkan devices and falls back to Pillow if the
helper, driver or compute pipeline is unavailable. Set `IMAGE_VIEWER_SPHERE=cpu`
to disable Vulkan, or `IMAGE_VIEWER_SPHERE=vulkan` to also allow software Vulkan
for testing. `make clean` removes the native module and generated shader data.

## Tests

```sh
sudo apt install xvfb xauth
xvfb-run -a /usr/bin/python3 -m unittest -v
# After make vulkan, with a Vulkan device or Mesa software driver:
IMAGE_VIEWER_SPHERE=vulkan xvfb-run -a /usr/bin/python3 -m unittest -v
```
