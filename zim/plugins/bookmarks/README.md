# Reorderable Bookmarks for Zim

A horizontal bar above the page in Zim 0.76.3. It replaces the built-in
BookmarksBar workflow without changing its data. No build is required.

```sh
sh install.sh bookmarks
```

Restart Zim and enable **Reorderable Bookmarks** in **Edit → Preferences → Plugins**.
You can disable the built-in **BookmarksBar** to avoid showing two bars. Import
still works when the built-in plugin is disabled.

## Use the bar

- Click **+** to add the current saved page. Clicking an existing bookmark
  opens the page. The current page’s bookmark appears pressed.
- Drag a bookmark onto the left or right half of another bookmark to place it
  before or after it. You can also use **Move Earlier / Move Later** in the
  right-click menu, or **Ctrl+Left / Ctrl+Right** while a bookmark has focus.
- Right-click a bookmark to rename or remove it. **Shift+F10** opens the same
  menu from the keyboard. Leave the label blank to return to the page name.
- When the bar overflows, scroll horizontally to reach the other bookmarks.
- Choose **Import from BookmarksBar…** from the bar’s menu on the right. Import
  appends bookmarks for existing pages in the current notebook in their old
  order, keeps custom labels, skips duplicates, and leaves the original bar’s
  settings untouched.

Order and labels save immediately in Zim’s per-notebook UI state, not in the
wiki pages. Bookmarks follow renamed or moved pages and are removed when their
pages are deleted through Zim. This is a local list; it is not synchronized as
part of page content.

## Tests

From the repository root:

```sh
sh test.sh bookmarks
sh test.sh bookmarks --gtk  # Requires Zim, xvfb, xauth, and libxtst6
```

The GTK test uses a throwaway notebook and checks import, native drag-and-drop,
keyboard reordering, navigation, and saved order.
