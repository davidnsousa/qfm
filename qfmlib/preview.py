"""Preview pane: images, text (GtkSourceView), the first page of PDFs and other vector files,
3D models, folders (item counts, and a grid of thumbnails of what's in them), and file info. Files are read in a worker thread; a newer selection discards older results."""
import grp
import os
import pwd
import shutil
import stat
import subprocess
import threading
import time

import cairo
import gi

gi.require_version("GtkSource", "4")
gi.require_version("Poppler", "0.18")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, GtkSource, Pango, Poppler  # noqa: E402

from . import archive, media, models, thumbs, trash  # noqa: E402
from .columns import ATTRIBUTES, Entry, describe, human_date, human_size, short_path, sort_entries  # noqa: E402

TEXT_LIMIT = 256 * 1024       # bytes of a text file shown
UNKNOWN_TEXT_LIMIT = 1 << 20  # files of unknown type up to this size are tried as text
IMAGE_LIMIT = 2048            # images are decoded at most this big
PDF_WIDTH = 1000              # PDF pages are rendered this wide
COUNT_LIMIT = 100000          # folder items counted
ARCHIVED_LIMIT = 64 << 20     # files inside archives bigger than this aren't extracted to preview
ARCHIVED_IMAGE_LIMIT = 40 * 1024 * 1024   # pictures inside archives bigger than this get no thumbnail
GRID_LIMIT = 24               # thumbnails loaded at a time (more as the grid is scrolled)
GRID_CELL = 80                # their size, in pixels
SIZE_SECONDS = 1.5            # time spent adding up a folder's total size before showing "so far"
# the Preview tab's one line: these properties, worded so they read without their names
SUMMARY = (("Vault", "{}"), ("Size", "{}"), ("Dimensions", "{}"), ("Pages", "{} pages"), ("Duration", "{}"),
           ("Triangles", "{} triangles"), ("Contains", "{}"), ("Items", "{} items"), ("Total size", "{}"),
           ("Files", "{} files"), ("Folders", "{} folders"))
PERMISSION_BITS = (("Owner", (stat.S_IRUSR, stat.S_IWUSR, stat.S_IXUSR)),
                   ("Group", (stat.S_IRGRP, stat.S_IWGRP, stat.S_IXGRP)),
                   ("Others", (stat.S_IROTH, stat.S_IWOTH, stat.S_IXOTH)))
TEXT_TYPES = {"application/json", "application/xml", "application/javascript", "application/x-shellscript",
              "application/toml", "application/x-yaml", "application/yaml", "application/x-desktop",
              "application/sql", "application/x-perl", "application/x-ruby", "application/x-php"}
IMAGE_TYPES = {m for f in GdkPixbuf.Pixbuf.get_formats() for m in f.get_mime_types()}
HTML_TYPES = {"text/html", "application/xhtml+xml"}
# zip-based files whose preview shows the pictures inside (not office documents: they keep their icon)
PICTURE_BOOKS = (".cbz", ".cbr", ".cb7", ".cbt", ".epub")


def webkit():
    """The WebKit2 module (WebKitGTK 4.1, for GTK 3), loaded the first time a page is shown,
    or None if it isn't installed (HTML then only shows its source)."""
    global _webkit
    if _webkit is False:
        try:
            gi.require_version("WebKit2", "4.1")
            from gi.repository import WebKit2
            _webkit = WebKit2
        except (ValueError, ImportError):
            _webkit = None
    return _webkit


_webkit = False
ANIMATED_TYPES = {"image/gif", "image/webp"}
GHOSTSCRIPT = shutil.which("gs")   # renders PostScript and EPS (and PostScript-era Illustrator files)
VECTOR_DPI = 110                   # PostScript pages are rendered at this resolution


def kind_of(entry):
    """How to preview entry: vault, folder, archive, image, pdf, vector, model, media, text, maybe-text or None."""
    if entry.is_dir and entry.vault:
        return "vault"
    if entry.is_dir:
        return "folder"
    if entry.archive is None and archive.is_archive(entry.name):
        return "archive"
    if entry.size == 0 or (entry.archive is not None and entry.size > ARCHIVED_LIMIT):
        return None
    ct = entry.content_type
    if ct in IMAGE_TYPES:
        return "image"
    if ct.startswith(("video/", "audio/")):
        return "media"
    if ct == "application/pdf":
        return "pdf"
    if ct == "application/illustrator" or (GHOSTSCRIPT and Gio.content_type_is_a(ct, "application/postscript")):
        return "vector"
    if entry.archive is None and models.is_model(entry.name) and entry.size <= models.SIZE_LIMIT:
        return "model"
    if ct in TEXT_TYPES or Gio.content_type_is_a(ct, "text/plain"):
        return "text"
    if Gio.content_type_is_unknown(ct) and entry.size <= UNKNOWN_TEXT_LIMIT:
        return "maybe-text"
    return None


def image_from_bytes(data, pixels):
    """A picture file's bytes as a Pixbuf no bigger than needed for a pixels-square thumbnail
    (big photos are scaled down while they load), or None."""
    if not data:
        return None
    loader = GdkPixbuf.PixbufLoader()

    def size_prepared(loader, width, height):
        scale = min(1.0, pixels * 2 / max(width, height, 1))
        loader.set_size(max(1, int(width * scale)), max(1, int(height * scale)))

    loader.connect("size-prepared", size_prepared)
    try:
        loader.write(data)
        loader.close()
    except GLib.Error:
        return None
    pixbuf = loader.get_pixbuf()
    return pixbuf.apply_embedded_orientation() if pixbuf is not None else None


def read_text(path):
    """(text, truncated) or None if the file looks binary."""
    with open(path, "rb") as f:
        data = f.read(TEXT_LIMIT + 1)
    if b"\0" in data[:8192]:
        return None
    truncated = len(data) > TEXT_LIMIT
    return data[:TEXT_LIMIT].decode("utf-8", errors="replace"), truncated


def load_image(path, content_type):
    """(pixbuf or animation, "w × h")."""
    _, width, height = GdkPixbuf.Pixbuf.get_file_info(path)
    size = f"{width} × {height}" if width else ""
    if content_type in ANIMATED_TYPES:
        animation = GdkPixbuf.PixbufAnimation.new_from_file(path)
        if not animation.is_static_image():
            return animation, size
    if "svg" in content_type:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 1024, 1024, True)
    elif width > IMAGE_LIMIT or height > IMAGE_LIMIT:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, IMAGE_LIMIT, IMAGE_LIMIT, True)
    else:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
    return pixbuf.apply_embedded_orientation() or pixbuf, size


def render_pdf(path, index=0):
    """(page index (from 0) as a cairo surface, page count)."""
    document = Poppler.Document.new_from_file(Gio.File.new_for_path(path).get_uri(), None)
    page = document.get_page(min(max(index, 0), document.get_n_pages() - 1))
    width, height = page.get_size()
    scale = PDF_WIDTH / width
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(width * scale), int(height * scale))
    context = cairo.Context(surface)
    context.set_source_rgb(1, 1, 1)
    context.paint()
    context.scale(scale, scale)
    page.render(context)
    surface.flush()
    return surface, document.get_n_pages()


def render_vector(path, content_type):
    """(the first page as a picture, page count or None): Illustrator files are PDFs inside
    (since version 9), PostScript and EPS go through Ghostscript."""
    if content_type == "application/illustrator":
        try:
            return render_pdf(path)
        except GLib.Error:
            if not GHOSTSCRIPT:
                raise
    # -dSAFER: PostScript is a program; this keeps it from touching files
    command = [GHOSTSCRIPT, "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", f"-r{VECTOR_DPI}",
               "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4", "-dEPSCrop", "-dFirstPage=1", "-dLastPage=1",
               "-sOutputFile=-", path]
    try:
        out = subprocess.run(command, capture_output=True, timeout=20, stdin=subprocess.DEVNULL).stdout
    except subprocess.TimeoutExpired:
        raise OSError("Ghostscript took too long") from None
    if not out.startswith(b"\x89PNG"):
        raise OSError("Ghostscript couldn't render this file")
    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    loader.write(out[:out.find(b"IEND") + 8])    # the first page (a later one may follow)
    loader.close()
    return loader.get_pixbuf(), None


def folder_size(paths, deadline):
    """(files, bytes, finished) in the folders/files at paths, all the way down - stopping at
    deadline (time.monotonic()). Symlinks count as themselves, not what they point to."""
    files = size = 0
    stack = list(paths)
    while stack:
        if time.monotonic() > deadline:
            return files, size, False
        path = stack.pop()
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                with os.scandir(path) as it:
                    for d in it:
                        if d.is_dir(follow_symlinks=False):
                            stack.append(d.path)
                        else:
                            files += 1
                            size += d.stat(follow_symlinks=False).st_size
            else:
                files += 1
                size += os.lstat(path).st_size
        except OSError:
            continue
    return files, size, True


def total_row(files, size, finished):
    count = f"{files:,} file{'s' if files != 1 else ''}"
    return ("Total size", f"{human_size(size)} in {count}" + ("" if finished else " (so far - stopped counting)"))


def stat_rows(path):
    """Accessed, permissions, owner and free disk space for a real path."""
    rows = []
    try:
        st = os.stat(path)
    except OSError:
        return rows
    rows.append(("Accessed", human_date(st.st_atime)))
    readable = "you can " + ", ".join(w for w, ok in (("read", os.access(path, os.R_OK)),
                                                      ("write", os.access(path, os.W_OK))) if ok) or "no access for you"
    rows.append(("Permissions", f"{stat.filemode(st.st_mode)}  ({st.st_mode & 0o7777:o})  ·  {readable}"))
    try:
        owner = pwd.getpwuid(st.st_uid).pw_name
    except KeyError:
        owner = str(st.st_uid)
    try:
        group = grp.getgrgid(st.st_gid).gr_name
    except KeyError:
        group = str(st.st_gid)
    rows.append(("Owner", f"{owner}  ·  group {group}"))
    try:
        disk = os.statvfs(path)
        rows.append(("Disk", f"{human_size(disk.f_bavail * disk.f_frsize)} free of "
                             f"{human_size(disk.f_blocks * disk.f_frsize)}"))
    except OSError:
        pass
    return rows


# a folder's contents by kind: group -> (icon, one, many), in the order shown
GROUPS = {
    "folder": ("folder-symbolic", "folder", "folders"),
    "image": ("image-x-generic-symbolic", "image", "images"),
    "video": ("video-x-generic-symbolic", "video", "videos"),
    "audio": ("audio-x-generic-symbolic", "audio file", "audio files"),
    "pdf": ("x-office-document-symbolic", "PDF", "PDFs"),
    "document": ("x-office-document-symbolic", "document", "documents"),
    "spreadsheet": ("x-office-spreadsheet-symbolic", "spreadsheet", "spreadsheets"),
    "presentation": ("x-office-presentation-symbolic", "presentation", "presentations"),
    "archive": ("package-x-generic-symbolic", "archive", "archives"),
    "text": ("text-x-generic-symbolic", "text or code file", "text and code files"),
    "other": ("application-x-generic-symbolic", "other file", "other files"),
}
DOCUMENT_HINTS = ("msword", "wordprocessingml", "opendocument.text", "sun.xml.writer", "rtf", "epub",
                  "abiword", "x-mobipocket", "djvu")
SPREADSHEET_HINTS = ("ms-excel", "spreadsheetml", "opendocument.spreadsheet", "sun.xml.calc", "text/csv",
                     "gnumeric")
PRESENTATION_HINTS = ("ms-powerpoint", "presentationml", "opendocument.presentation", "sun.xml.impress")


def group_of(entry):
    """Which GROUPS line entry counts in."""
    if entry.is_dir:
        return "folder"
    ct = entry.content_type
    if ct == "application/x-zerosize":        # empty: what its name says it is
        ct = Gio.content_type_guess(entry.name, None)[0]
    if ct.startswith(("image/", "video/", "audio/")):
        return ct.split("/")[0]
    if ct == "application/pdf":
        return "pdf"
    for group, hints in (("spreadsheet", SPREADSHEET_HINTS), ("presentation", PRESENTATION_HINTS),
                         ("document", DOCUMENT_HINTS)):
        if any(h in ct for h in hints):
            return group
    if archive.is_archive(entry.name) and not entry.container:
        return "archive"
    if ct.startswith("text/") or ct in TEXT_TYPES or Gio.content_type_is_a(ct, "text/plain"):
        return "text"
    return "other"


def count_items(path, show_hidden):
    count = 0
    with os.scandir(path) as it:
        for d in it:
            if show_hidden or not d.name.startswith("."):
                count += 1
                if count >= COUNT_LIMIT:
                    return f"{count}+"
    return str(count)


class Preview(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                         margin_start=12, margin_end=12, margin_top=10, margin_bottom=10)
        self.window = window
        self.token = 0
        self.picture = None          # Pixbuf or cairo.ImageSurface drawn on the canvas
        self.picture_top = False     # PDFs sit at the top, images in the middle
        self.pdf = None              # [path, page count, page shown] while a PDF is previewed
        self.focused = False         # enlarged to the whole window (F11): just the preview, no properties
        self.html = None             # the HTML file previewed (its source, or its page: Ctrl+U)
        self.web = None              # the WebKit view, made the first time a page is shown
        self._animation_timer = 0

        self.title = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True)
        self.title.get_style_context().add_class("qfm-preview-title")
        self.stack = Gtk.Stack(vexpand=True, homogeneous=False)
        self.canvas = Gtk.DrawingArea()
        self.canvas.connect("draw", self._draw)
        self.stack.add_named(self.canvas, "picture")
        self.source = GtkSource.View(editable=False, cursor_visible=False,
                                     wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=6, top_margin=4)
        self.source.get_style_context().add_class("mono")
        self.buffer = self.source.get_buffer()
        self.buffer.set_highlight_matching_brackets(False)
        text_scroller = Gtk.ScrolledWindow()
        text_scroller.add(self.source)
        self.text_scroller = text_scroller
        self.stack.add_named(text_scroller, "text")
        self.icon = Gtk.Image(valign=Gtk.Align.START, margin_top=24, margin_bottom=16)
        self.stack.add_named(self.icon, "icon")
        self.stack.add_named(self._media_page(), "media")
        self.stack.add_named(self._grid_page(), "grid")
        self.info = Gtk.Grid(column_spacing=12, row_spacing=3)
        self.filler = Gtk.Box()   # keeps icon + info at the top when there's no picture or text
        self.preview_heading = Gtk.Label(label="PREVIEW", xalign=0)
        self.props_heading = Gtk.Label(label="PROPERTIES", xalign=0)
        for heading in (self.preview_heading, self.props_heading):
            heading.get_style_context().add_class("qfm-section")
        # tabs (Options: Preview layout): Preview | Properties, or both in one panel
        self.tabs = Gtk.Box(homogeneous=True, margin_bottom=2)     # each tab half the width
        self.tabs.get_style_context().add_class("qfm-tabs")
        self.tab_buttons, group = {}, None
        for name, label in (("preview", "Preview"), ("properties", "Properties")):
            button = Gtk.RadioButton(label=label, group=group, draw_indicator=False, can_focus=False,
                                     relief=Gtk.ReliefStyle.NONE, tooltip_text="Switch tabs (Ctrl+I)")
            group = group or button
            button.connect("toggled", lambda b, n=name: b.get_active() and self.set_tab(n))
            self.tabs.pack_start(button, True, True, 0)
            self.tab_buttons[name] = button
        self.summary = Gtk.Label(xalign=0.5, wrap=True, justify=Gtk.Justification.CENTER)
        self.summary.get_style_context().add_class("qfm-preview-key")
        # a PDF's pages: ‹ 2 / 14 › (Ctrl+PgUp / Ctrl+PgDn)
        self.pager = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        self.page_back = Gtk.Button.new_from_icon_name("go-previous-symbolic", Gtk.IconSize.MENU)
        self.page_next = Gtk.Button.new_from_icon_name("go-next-symbolic", Gtk.IconSize.MENU)
        self.page_label = Gtk.Label()
        for button, step, tip in ((self.page_back, -1, "Previous page (Ctrl+PgUp)"),
                                  (self.page_next, 1, "Next page (Ctrl+PgDn)")):
            button.set_relief(Gtk.ReliefStyle.NONE)
            button.set_can_focus(False)
            button.set_tooltip_text(tip)
            button.connect("clicked", lambda _, s=step: self.turn_page(s))
        self.pager.pack_start(self.page_back, False, False, 0)
        self.pager.pack_start(self.page_label, False, False, 0)
        self.pager.pack_start(self.page_next, False, False, 0)
        # an HTML file: its source or the page (Ctrl+U)
        self.html_bar = Gtk.Box(halign=Gtk.Align.CENTER)
        self.html_bar.get_style_context().add_class("linked")
        self.html_buttons, group = {}, None
        for page, label in ((False, "Source"), (True, "Page")):
            button = Gtk.RadioButton(label=label, group=group, draw_indicator=False, can_focus=False,
                                     tooltip_text="Show the page or its source (Ctrl+U)")
            group = group or button
            button.connect("toggled", lambda b, p=page: b.get_active() and self.show_html_page(p))
            self.html_bar.pack_start(button, False, False, 0)
            self.html_buttons[page] = button
        self.perms = self._permissions_grid()
        self.pack_start(self.tabs, False, False, 0)
        self.pack_start(self.title, False, False, 0)
        self.pack_start(self.preview_heading, False, False, 0)
        self.pack_start(self.stack, False, True, 0)
        self.pack_start(self.pager, False, False, 0)
        self.pack_start(self.html_bar, False, False, 0)
        self.pack_start(self.summary, False, False, 0)
        self.pack_start(self.props_heading, False, False, 0)
        self.pack_start(self.info, False, False, 0)
        self.pack_start(self.perms, False, False, 0)
        self.pack_start(self.filler, True, True, 0)
        for widget in (self.tabs, self.preview_heading, self.stack, self.pager, self.html_bar, self.summary,
                       self.props_heading, self.info, self.perms):
            widget.show_all()                # (show_all skips what's marked no-show-all: first)
            widget.set_no_show_all(True)     # layout_tabs() decides
        self.tab_buttons[window.store.options["preview_tab"]].set_active(True)
        self.stack.connect("notify::visible-child-name", self._on_mode)
        self.layout_tabs()
        self.connect("style-updated", lambda *_: self._pick_scheme())

    # -- folders: what's in them by kind, and thumbnails of their pictures ---------

    def _grid_page(self):
        self.contents = Gtk.Grid(column_spacing=8, row_spacing=4, margin_bottom=6)
        self.thumbs_heading = Gtk.Label(label="THUMBNAILS", xalign=0, no_show_all=True)
        self.thumbs_heading.get_style_context().add_class("qfm-section")
        self.grid = Gtk.FlowBox(homogeneous=True, selection_mode=Gtk.SelectionMode.NONE,
                                activate_on_single_click=True, valign=Gtk.Align.START,
                                column_spacing=4, row_spacing=4, max_children_per_line=16)
        self.grid.get_style_context().add_class("qfm-folder-grid")
        self.grid.connect("child-activated", self._on_grid_item)
        self.grid_more = Gtk.Label(xalign=0.5, margin_top=4)
        self.grid_more.get_style_context().add_class("qfm-preview-key")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.START)
        box.pack_start(self.contents, False, False, 0)
        box.pack_start(self.thumbs_heading, False, False, 0)
        box.pack_start(self.grid, False, False, 4)
        box.pack_start(self.grid_more, False, False, 0)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)   # all of it scrolls
        scroller.add(box)
        self.grid_scroller = scroller
        # thumbnails load a batch at a time, the next one when you scroll near the end
        self._thumbs = None
        adjustment = scroller.get_vadjustment()
        adjustment.connect("value-changed", lambda *_: self._more_thumbs())
        adjustment.connect("changed", lambda *_: self._more_thumbs())
        return scroller

    def _clear_grid(self):
        self._thumbs = None
        for child in self.grid.get_children() + self.contents.get_children():
            child.destroy()
        self.thumbs_heading.hide()
        self.grid_more.set_text("")
        self.grid_scroller.get_vadjustment().set_value(0)

    def _queue_thumbs(self, token, items, load, pixels):
        """(Main thread) thumbnails for items, made by load(batch) -> [(entry, Pixbuf or None)]
        in a worker thread, GRID_LIMIT at a time: the first batch now, the next ones as the
        grid is scrolled near its end."""
        if token != self.token or not items:
            return False
        self._thumbs = {"token": token, "items": items, "next": 0, "loading": False,
                        "load": load, "pixels": pixels}
        self._more_thumbs()
        return False

    def _more_thumbs(self):
        state = self._thumbs
        if state is None or state["token"] != self.token or state["loading"]:
            return False
        items, start = state["items"], state["next"]
        left = len(items) - start
        self.grid_more.set_text(f"+ {left} more - scroll down for them" if left and start else "")
        if not left:
            return False
        if start:       # past the first batch: only once the end of the grid is in view
            adj = self.grid_scroller.get_vadjustment()
            near_end = adj.get_value() + adj.get_page_size() >= adj.get_upper() - GRID_CELL * 3
            if not self.grid_scroller.get_mapped() or not near_end:
                return False
        batch = items[start:start + GRID_LIMIT]
        state["next"], state["loading"] = start + len(batch), True
        token, pixels = state["token"], state["pixels"]

        def work():
            try:
                for entry, picture in state["load"](batch):
                    if token != self.token:
                        return
                    if picture is not None:
                        GLib.idle_add(self._add_thumb, token, entry, picture, pixels)
            finally:
                def done():
                    state["loading"] = False
                    self._more_thumbs()     # (once the new rows are laid out)
                    return False
                GLib.timeout_add(150, done)

        threading.Thread(target=work, daemon=True).start()
        return False

    def _folder_contents(self, folder, token, pictures):
        """In a thread: how many of each kind of thing are directly in folder, then (with
        pictures) thumbnails of its files that have one, in the columns' sort order, a batch
        at a time as you scroll. An empty folder keeps its icon."""
        options = self.window.store.options
        show_hidden, field, descending = options["show_hidden"], options["sort"], options["descending"]
        pixels = GRID_CELL * self.window.icons.scale
        cache = self.window.view.thumb_cache

        def load(batch):
            for e in batch:
                yield e, cache.get((e.path, e.modified, pixels)) or thumbs.thumbnail(e, pixels)

        def work():
            counts, files, capped = {}, [], False
            try:
                enumerator = Gio.File.new_for_path(folder.path).enumerate_children(
                    ATTRIBUTES, Gio.FileQueryInfoFlags.NONE, None)
                for count, info in enumerate(enumerator):
                    if token != self.token:
                        return
                    if count >= COUNT_LIMIT:
                        capped = True
                        break
                    e = Entry.from_info(folder.path, info)
                    if not show_hidden and e.hidden:
                        continue
                    group = group_of(e)
                    counts[group] = counts.get(group, 0) + 1
                    if pictures and thumbs.can_thumbnail(e):
                        files.append(e)
                enumerator.close(None)
            except GLib.Error:
                return
            if not counts:
                return
            GLib.idle_add(self._show_contents, token, counts, capped)
            GLib.idle_add(self._queue_thumbs, token, sort_entries(files, field, descending), load, pixels)

        if folder.archive is None:
            threading.Thread(target=work, daemon=True).start()

    def _archive_contents(self, path, inner, token, pictures, counts=True):
        """Like _folder_contents, for an archive (or a folder inside one): what's directly in it,
        then thumbnails of the pictures anywhere in it, read straight from it, a batch at a time."""
        options = self.window.store.options
        show_hidden = options["show_hidden"]
        pixels = GRID_CELL * self.window.icons.scale
        folder = os.path.join(path, inner) if inner else path

        def load(batch):
            try:
                data = archive.read_members(path, [e.inner for e in batch], ARCHIVED_IMAGE_LIMIT)
            except (archive.Error, OSError):
                return
            for e in batch:
                picture = image_from_bytes(data.get(e.inner), pixels)
                yield e, thumbs.fit(picture, pixels) if picture is not None else None

        def work():
            try:
                found = archive.listing(path)
            except (archive.Error, OSError):
                return
            if counts:
                tally = {}
                for m in found.folders.get(inner, {}).values():
                    if show_hidden or not m.name.startswith("."):
                        group = group_of(Entry.from_member(folder, path, m))
                        tally[group] = tally.get(group, 0) + 1
                if tally:
                    GLib.idle_add(self._show_contents, token, tally, False)
            if not pictures:
                return
            images = [Entry.from_member(os.path.join(path, where) if where else path, path, m)
                      for where, members in found.folders.items()
                      if not inner or where == inner or where.startswith(inner + "/")
                      for m in members.values()
                      if not m.is_dir and 0 < m.size <= ARCHIVED_IMAGE_LIMIT
                      and (show_hidden or not m.name.startswith("."))
                      and Gio.content_type_guess(m.name, None)[0] in IMAGE_TYPES]
            if not images:
                return
            images.sort(key=lambda e: GLib.utf8_collate_key_for_filename(e.inner, -1))
            if not counts:
                GLib.idle_add(lambda: token == self.token and self.stack.set_visible_child_name("grid") and False)
            GLib.idle_add(self._queue_thumbs, token, images, load, pixels)

        threading.Thread(target=work, daemon=True).start()

    def _show_contents(self, token, counts, capped):
        """One line per kind: a small icon, then "12 folders"."""
        if token != self.token:
            return False
        row = 0
        for group, (icon, one, many) in GROUPS.items():
            n = counts.get(group)
            if not n:
                continue
            image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU)
            image.get_style_context().add_class("qfm-preview-key")
            label = Gtk.Label(label=f"{n}{'+' if capped else ''} {one if n == 1 else many}", xalign=0)
            self.contents.attach(image, 0, row, 1, 1)
            self.contents.attach(label, 1, row, 1, 1)
            row += 1
        self.contents.show_all()
        self.stack.set_visible_child_name("grid")
        return False

    def _add_thumb(self, token, entry, picture, pixels):
        if token != self.token:
            return False
        self.window.view.thumb_cache[(entry.path, entry.modified, pixels)] = picture
        image = Gtk.Image()
        image.set_from_surface(Gdk.cairo_surface_create_from_pixbuf(picture, self.window.icons.scale, None))
        child = Gtk.FlowBoxChild(tooltip_text=entry.display, can_focus=False)
        child.entry = entry
        child.add(image)
        child.show_all()
        self.grid.add(child)
        self.thumbs_heading.show()
        return False

    def _on_grid_item(self, grid, child):
        """A thumbnail clicked: open its folder with it selected."""
        entry = child.entry
        self.window.view.go_to(os.path.dirname(entry.path), select=entry.name)

    # -- video and audio -------------------------------------------------------

    def _media_page(self):
        """The video (or the cover art of audio) and play / seek / time / mute controls."""
        self.player = media.Player(self._media_changed)
        self.media_view = Gtk.Stack(vexpand=True, homogeneous=False)
        # the video widget asks to be as big as the video; as an overlay it just fills the space
        video = Gtk.Overlay()
        video.add(Gtk.DrawingArea())
        video.add_overlay(self.player.widget)
        self.media_view.add_named(video, "video")
        self.cover = Gtk.Image(valign=Gtk.Align.CENTER)
        self.media_view.add_named(self.cover, "cover")
        self.play_button = Gtk.Button(relief=Gtk.ReliefStyle.NONE, can_focus=False,
                                      tooltip_text="Play / pause (Ctrl+P)")
        self.play_button.connect("clicked", lambda *_: self.player.toggle())
        self.seek_bar = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, draw_value=False, hexpand=True,
                                  can_focus=False, adjustment=Gtk.Adjustment(0, 0, 1, 1, 5, 0))
        self.seek_bar.connect("change-value", lambda _, __, value: self.player.seek(int(value * media.Gst.SECOND)))
        self.time = Gtk.Label(xalign=1)
        self.time.get_style_context().add_class("qfm-preview-key")
        self.mute_button = Gtk.Button(relief=Gtk.ReliefStyle.NONE, can_focus=False,
                                      tooltip_text="Sound on / off (Ctrl+M) - previews start muted")
        self.mute_button.connect("clicked", lambda *_: self.player.toggle_mute())
        controls = Gtk.Box(spacing=4)
        for widget, expand in ((self.play_button, False), (self.seek_bar, True), (self.time, False),
                               (self.mute_button, False)):
            controls.pack_start(widget, expand, expand, 0)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        page.pack_start(self.media_view, True, True, 0)
        page.pack_start(controls, False, False, 0)
        self._tick_timer = 0
        self._media_changed()
        return page

    @property
    def media_active(self):
        return self.player.loaded and self.stack.get_visible_child_name() == "media"

    def stop_media(self):
        self.player.stop()
        if self._tick_timer:
            GLib.source_remove(self._tick_timer)
            self._tick_timer = 0

    def _media_changed(self):
        icon = "media-playback-pause-symbolic" if self.player.playing else "media-playback-start-symbolic"
        self.play_button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        muted = self.player.muted
        self.mute_button.set_image(Gtk.Image.new_from_icon_name(
            "audio-volume-muted-symbolic" if muted else "audio-volume-high-symbolic", Gtk.IconSize.BUTTON))
        if self.player.error:
            self.time.set_text(self.player.error)
        self._tick()

    def _tick(self):
        if not self.player.loaded:
            self._tick_timer = 0
            return False
        duration, position = self.player.duration(), self.player.position()
        adj = self.seek_bar.get_adjustment()
        adj.set_upper(max(duration / media.Gst.SECOND, 1))
        adj.set_value(position / media.Gst.SECOND)
        self.time.set_text(f"{media.clock(position)} / {media.clock(duration)}")
        if not self._tick_timer:
            self._tick_timer = GLib.timeout_add(250, self._tick_loop)
        return False

    def _tick_loop(self):
        if not self.player.loaded:
            self._tick_timer = 0
            return False
        self._tick()
        return True

    def _show_media(self, entry, result):
        path, cover, has_video, duration = result
        self.player.load(path, duration=duration)
        if has_video:
            self.media_view.set_visible_child_name("video")
        else:
            if cover is not None:
                scale = min(1.0, 320 / max(cover.get_width(), cover.get_height()))
                cover = cover.scale_simple(max(1, int(cover.get_width() * scale)),
                                           max(1, int(cover.get_height() * scale)), GdkPixbuf.InterpType.BILINEAR)
            if cover is not None:
                self.cover.set_from_pixbuf(cover)
            else:
                self.window.icons.image(self.window.icons.for_entry(entry, self.window.store.colors, 128), self.cover)
            self.media_view.set_visible_child_name("cover")
        self.stack.set_visible_child_name("media")
        self._media_changed()

    def _on_mode(self, stack, _):
        self.layout_tabs()

    # -- tabs: Preview | Properties ------------------------------------------------

    @property
    def tabbed(self):
        return self.window.store.options["preview_layout"] == "tabs"

    def set_tab(self, name):
        options = self.window.store.options
        if options["preview_tab"] != name:
            options["preview_tab"] = name
            self.window.store.save_options()
        if not self.tab_buttons[name].get_active():
            self.tab_buttons[name].set_active(True)
        self.layout_tabs()

    def toggle_tab(self):
        """Ctrl+I: the other tab."""
        self.set_tab("properties" if self.window.store.options["preview_tab"] == "preview" else "preview")

    def layout_tabs(self):
        """Which parts show. Tabs: the picture/text/video, or for folders and the like the big
        icon, with a summary line - or the properties. One panel: everything."""
        has = self.stack.get_visible_child_name() != "icon"
        tabbed, tab = self.tabbed, self.window.store.options["preview_tab"]
        show_preview = not tabbed or tab == "preview" or self.focused
        show_props = (not tabbed or tab == "properties") and not self.focused
        self.tabs.set_visible(tabbed and not self.focused)
        self.preview_heading.set_visible(not tabbed and not self.focused)
        self.props_heading.set_visible(not tabbed and not self.focused)
        self.stack.set_visible(show_preview)
        self.pager.set_visible(show_preview and self.pages > 1 and self.stack.get_visible_child_name() == "picture")
        self.html_bar.set_visible(show_preview and self.html is not None
                                  and self.stack.get_visible_child_name() in ("text", "web"))
        self.summary.set_visible((tabbed and tab == "preview" or self.focused) and bool(self.summary.get_text()))
        self.info.set_visible(show_props)
        self.perms.set_visible(show_props and self._perm_path is not None)
        big = has and show_preview
        self.child_set_property(self.stack, "expand", big)
        self.filler.set_visible(not big)
        self._size_view()

    def fit_to(self, height):
        """The pane is height px tall: pictures, text and video get about half of it (they scale
        to that), the properties go below and scroll - the window's size decides, not the file's."""
        if height != getattr(self, "_pane_height", None):
            self._pane_height = height
            self._size_view()

    def set_focused(self, focused):
        self.focused = focused
        self.layout_tabs()
        self.canvas.queue_draw()

    def _size_view(self):
        height = getattr(self, "_pane_height", 0)
        big = self.stack.get_visible_child_name() != "icon"
        if big and height and self.focused:
            wanted = max(150, height - 110)     # all of it but the title, summary (and page bar)
        elif big and height and self.tabbed:
            wanted = max(150, height - 150)     # the tab is all preview (title, tabs, summary aside)
        else:
            wanted = max(150, int(height * 0.5)) if big and height else -1
        if self.stack.get_size_request()[1] != wanted:
            self.stack.set_size_request(-1, wanted)

    def _pick_scheme(self):
        found, color = self.get_style_context().lookup_color("theme_base_color")
        dark = found and (color.red * 0.299 + color.green * 0.587 + color.blue * 0.114) < 0.5
        scheme = GtkSource.StyleSchemeManager.get_default().get_scheme("oblivion" if dark else "tango")
        if scheme:
            self.buffer.set_style_scheme(scheme)

    # -- showing an entry ----------------------------------------------------

    def show_entry(self, entry):
        self.stop_media()
        self.token += 1
        token = self.token
        self._stop_animation()
        self.picture = None
        self.pdf = None
        self.pager.hide()
        self._leave_html()
        self.buffer.set_text("")
        self._clear_grid()
        if entry is None:
            self.title.set_text("")
            self._set_info([])
            self._set_permissions(None)
            self._show_icon(None)
            return
        self.title.set_text(entry.display)
        rows, rest = self._basic_rows(entry), self._rest_rows(entry)
        self._set_info(rows + rest)
        self._set_permissions(entry)
        self._show_icon(entry)
        kind = kind_of(entry)
        show_hidden = self.window.store.options["show_hidden"]
        pictures = self.window.store.options["folder_thumbnails"]
        if kind == "folder" and entry.archive is not None:
            self._archive_contents(entry.archive, entry.inner, token, pictures)
        elif kind == "folder":
            self._folder_contents(entry, token, pictures)
        elif kind == "archive":
            self._archive_contents(entry.path, "", token, pictures)
        elif entry.archive is None and entry.name.lower().endswith(PICTURE_BOOKS) and pictures:
            self._archive_contents(entry.path, "", token, pictures, counts=False)   # comics' pages, books' pictures

        def work():
            result, extra, sniffed, extracted = None, [], None, None
            try:
                source = entry.path
                if entry.archive is not None and kind not in ("folder", None):
                    # inside an archive: preview a temporary extracted copy (removed below)
                    source = extracted = archive.to_temp(entry.archive, [entry.inner])[0]
                if kind == "folder" and entry.archive is not None:
                    members = archive.listing(entry.archive).folders.get(entry.inner, {})
                    extra = [("Items", str(sum(1 for n in members if show_hidden or not n.startswith("."))))]
                elif kind == "folder":
                    extra = [("Items", count_items(source, show_hidden)),
                             total_row(*folder_size([source], time.monotonic() + SIZE_SECONDS))]
                elif kind == "vault":
                    unlocked = self.window.vaults.mount_of(entry.path)
                    extra = [("Vault", "Unlocked - Enter or → opens it" if unlocked
                              else "Locked - Enter or → asks its password"),
                             ("Elsewhere", "opens with the Cryptomator app (Windows, macOS, Linux, phones)")]
                elif kind == "archive":
                    files, folders, size = archive.listing(source).totals()
                    extra = [("Contains", f"{files} file{'s' if files != 1 else ''}, "
                                          f"{folders} folder{'s' if folders != 1 else ''}"),
                             ("Unpacked", human_size(size)), ("Browse", "Enter or →")]
                elif kind == "image":
                    result, size = load_image(source, entry.content_type)
                    extra = [("Dimensions", size)] if size else []
                elif kind == "pdf":
                    result, pages = render_pdf(source)
                    extra = [("Pages", str(pages))]
                elif kind == "vector":
                    result, pages = render_vector(source, entry.content_type)
                    extra = [("Pages", str(pages))] if pages and pages > 1 else []
                elif kind == "model":
                    result, extra = models.render(source)
                elif kind in ("text", "maybe-text"):
                    result = read_text(source)
                    if result and result[1]:
                        extra = [("Shown", f"first {human_size(TEXT_LIMIT)}")]
                elif kind == "media":
                    extra, cover, has_video, duration = media.discover(source)
                    result = (source, cover, has_video, duration)
                    extracted = None      # the player still needs the file (temp is cleaned after a day)
                if not entry.is_dir and entry.archive is None:
                    info = Gio.File.new_for_path(entry.path).query_info(
                        "standard::content-type", Gio.FileQueryInfoFlags.NONE, None)
                    sniffed = info.get_content_type()
                    rows[0] = ("Kind", describe(sniffed or entry.content_type))
            except (GLib.Error, OSError, ValueError, IndexError, StopIteration, KeyError, MemoryError,
                    cairo.Error, archive.Error) as err:
                message = (getattr(err, "message", None) or str(err)).split(" (errno=")[0]
                if kind == "media" and "missing a plug-in" in message:
                    message = "Can't play this format - a GStreamer codec is missing (gst-libav, gst-plugins-bad)"
                extra = [("Preview", message)]
                result = None
            finally:
                if extracted:      # everything previewed is in memory by now
                    shutil.rmtree(os.path.dirname(extracted), ignore_errors=True)
            GLib.idle_add(self._done, token, entry, kind, result, rows + extra + rest)

        threading.Thread(target=work, daemon=True).start()

    def show_many(self, entries):
        """Several items selected: counts and total size."""
        self.stop_media()
        self.token += 1
        self._stop_animation()
        self.picture = None
        self.pdf = None
        self.pager.hide()
        self._leave_html()
        self.buffer.set_text("")
        self._clear_grid()
        files = [e for e in entries if not e.is_dir]
        folders = len(entries) - len(files)
        self.title.set_text(f"{len(entries)} items selected")
        rows = [("Files", str(len(files))), ("Folders", str(folders))]
        if files:
            rows.append(("Size", human_size(sum(e.size for e in files)) + (" (files only)" if folders else "")))
        where = [("Location", short_path(os.path.dirname(entries[0].path) or "/"))]
        self._set_info(rows + where)
        self._set_permissions(None)
        token = self.token
        if folders and entries[0].archive is None:
            def work():
                total = total_row(*folder_size([e.path for e in entries], time.monotonic() + SIZE_SECONDS))
                GLib.idle_add(lambda: token == self.token and self._set_info(rows + [total] + where) and False)
            threading.Thread(target=work, daemon=True).start()
        self.icon.set_from_icon_name("emblem-documents-symbolic", Gtk.IconSize.DIALOG)
        self.icon.set_pixel_size(96)
        self.stack.set_visible_child_name("icon")

    def _done(self, token, entry, kind, result, rows):
        if token != self.token:
            return False
        self._set_info(rows)
        if result is None:
            return False
        if kind == "image":
            if isinstance(result, GdkPixbuf.PixbufAnimation):
                self._start_animation(result)
            else:
                self._show_picture(result, top=False)
        elif kind in ("pdf", "vector"):
            if kind == "pdf" and entry.archive is None:     # (inside an archive: the copy is gone)
                pages = int(dict(rows).get("Pages", "1"))
                self.pdf = [entry.path, pages, 0]
                self._update_pager()
            self._show_picture(result, top=True)
        elif kind == "model":
            self._show_picture(result, top=False)
        elif kind == "media":
            self._show_media(entry, result)
        elif kind in ("text", "maybe-text"):
            text, _ = result
            language = GtkSource.LanguageManager.get_default().guess_language(entry.name, entry.content_type)
            self.buffer.set_language(language)
            self.buffer.set_text(text)
            self.buffer.place_cursor(self.buffer.get_start_iter())
            self.text_scroller.get_vadjustment().set_value(0)
            self.stack.set_visible_child_name("text")
            if entry.content_type in HTML_TYPES and entry.archive is None and webkit() is not None:
                self.html = entry.path
                page = self.window.store.options["html_page"]
                if self.html_buttons[page].get_active():
                    self.show_html_page(page)
                else:
                    self.html_buttons[page].set_active(True)     # (shows it)
                self.layout_tabs()
        return False

    # -- HTML: the source, or the page ----------------------------------------------

    def show_html_page(self, page):
        """The previewed HTML file as the page (WebKit) or as its source; remembered."""
        self.window.store.options["html_page"] = page
        if self.html is None:
            return
        if not page:
            self.stack.set_visible_child_name("text")
            return
        if self.web is None:
            WebKit2 = webkit()
            self.web = WebKit2.WebView()
            settings = self.web.get_settings()
            settings.set_enable_developer_extras(False)
            settings.set_javascript_can_open_windows_automatically(False)
            self.web.connect("decide-policy", self._web_policy)
            self.web.show()
            self.stack.add_named(self.web, "web")
        uri = Gio.File.new_for_path(self.html).get_uri()
        if self.web.get_uri() != uri:
            self.web.load_uri(uri)
        self.stack.set_visible_child_name("web")

    def _leave_html(self):
        self.html = None
        self.html_bar.hide()
        if self.web is not None and self.web.get_uri() not in (None, "about:blank"):
            self.web.load_uri("about:blank")      # (stops its sounds, scripts)

    def toggle_html(self):
        """Ctrl+U: between the page and its source."""
        if self.html is not None:
            self.html_buttons[not self.window.store.options["html_page"]].set_active(True)

    def _web_policy(self, web, decision, kind):
        """The page stays the file previewed: a link clicked (or a form sent, a new window)
        opens in the default browser; what the page loads by itself (frames, pictures) goes on."""
        WebKit2 = webkit()
        if kind not in (WebKit2.PolicyDecisionType.NAVIGATION_ACTION, WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION):
            return False
        action = decision.get_navigation_action()
        uri = action.get_request().get_uri()
        here = Gio.File.new_for_path(self.html).get_uri() if self.html else None
        user = action.get_navigation_type() in (WebKit2.NavigationType.LINK_CLICKED,
                                                WebKit2.NavigationType.FORM_SUBMITTED)
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION and (not user or uri.split("#")[0] == here):
            return False      # loading the page (and its frames), or a link within it
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except GLib.Error as err:
            self.window.flash(f"Could not open {uri}: {err.message}", error=True)
        decision.ignore()
        return True

    def _basic_rows(self, entry):
        """Kind and size first (the worker adds dimensions, duration, … after them), then where
        it is, dates, permissions, owner, disk. Things inside archives only have what the archive keeps."""
        rows = [("Kind", "Encrypted vault" if entry.vault else "Folder" if entry.is_dir
                 else describe(entry.content_type))]
        if not entry.is_dir:
            rows.append(("Type", entry.content_type))
            exact = f" ({entry.size:,} bytes)" if entry.size >= 1000 else ""
            rows.append(("Size", human_size(entry.size) + exact))
        return rows

    def _rest_rows(self, entry):
        if entry.archive is not None:
            return [("Location", f"inside {short_path(entry.archive)}" +
                     (f", in {os.path.dirname(entry.inner)}" if os.path.dirname(entry.inner) else "")),
                    ("Modified", human_date(entry.modified))]
        if trash.is_top(entry.path):
            found = trash.info(entry.path)
            rows = [("Was in", short_path(os.path.dirname(found[0])) if found else "(not recorded)")]
            if found and found[1]:
                rows.append(("Deleted", human_date(found[1])))
        else:
            rows = [("Location", short_path(os.path.dirname(entry.path) or "/"))]
        if entry.symlink:
            try:
                rows.append(("Link to", short_path(os.path.realpath(entry.path))))
            except OSError:
                pass
        rows.append(("Modified", human_date(entry.modified)))
        rows.append(("Created", human_date(entry.created)))
        return rows + stat_rows(entry.path)

    def _set_info(self, rows):
        found = dict(rows)
        self.summary.set_text("  ·  ".join(form.format(found[k].split(" (")[0]) for k, form in SUMMARY if found.get(k)))
        self.summary.set_visible(self.tabbed and self.stack.get_visible() and bool(self.summary.get_text()))
        for child in self.info.get_children():
            child.destroy()
        for i, (key, value) in enumerate(rows):
            k = Gtk.Label(label=key, xalign=1, yalign=0)
            k.get_style_context().add_class("qfm-preview-key")
            v = Gtk.Label(label=value, xalign=0, selectable=True, wrap=True,
                          wrap_mode=Pango.WrapMode.CHAR, hexpand=True)
            self.info.attach(k, 0, i, 1, 1)
            self.info.attach(v, 1, i, 1, 1)
        self.info.foreach(lambda child: child.show())   # (the grid itself: layout_tabs)

    # -- permissions: who can read, write, run (open, for folders) -------------------

    def _permissions_grid(self):
        """PERMISSIONS: a small table, rows Owner / Group / Others, columns Read / Write / Run."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=14)
        heading = Gtk.Label(label="PERMISSIONS", xalign=0)
        heading.get_style_context().add_class("qfm-section")
        grid = Gtk.Grid(column_spacing=4, row_spacing=4, halign=Gtk.Align.CENTER, column_homogeneous=True)
        grid.get_style_context().add_class("qfm-perms")
        self._perm_path, self._perm_quiet = None, False
        self.perm_checks = {}
        self.perm_headers = []
        for col, text in enumerate(("Read", "Write", "Run")):
            label = Gtk.Label(label=text, halign=Gtk.Align.CENTER)
            label.get_style_context().add_class("qfm-preview-key")
            grid.attach(label, col + 1, 0, 1, 1)
            self.perm_headers.append(label)
        for row, (who, bits) in enumerate(PERMISSION_BITS):
            label = Gtk.Label(label=who, xalign=1, margin_end=8)
            label.get_style_context().add_class("qfm-preview-key")
            grid.attach(label, 0, row + 1, 1, 1)
            for col, bit in enumerate(bits):
                check = Gtk.CheckButton(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, can_focus=True)
                check.connect("toggled", self._on_permission, bit)
                grid.attach(check, col + 1, row + 1, 1, 1)
                self.perm_checks[bit] = check
        self.perm_note = Gtk.Label(xalign=0.5, wrap=True, max_width_chars=30)
        self.perm_note.get_style_context().add_class("qfm-preview-key")
        box.pack_start(heading, False, False, 0)
        box.pack_start(grid, False, False, 0)
        box.pack_start(self.perm_note, False, False, 0)
        return box

    def _set_permissions(self, entry):
        """The checkboxes for entry (a real file or folder, not a link); editable if it's yours."""
        self._perm_path = None
        if entry is None or entry.archive is not None or entry.symlink or trash.in_trash(entry.path):
            return self.perms.set_visible(False)
        try:
            st = os.stat(entry.path)
        except OSError:
            return self.perms.set_visible(False)
        self._perm_path = entry.path
        mine = os.getuid() in (0, st.st_uid)
        self._perm_quiet = True
        for bit, check in self.perm_checks.items():
            check.set_active(bool(st.st_mode & bit))
            check.set_sensitive(mine)
        self._perm_quiet = False
        self.perm_headers[2].set_text("Open" if entry.is_dir else "Run")
        self.perm_note.set_text("" if mine else "Only its owner can change these")
        self.perm_note.set_visible(not mine)
        self.layout_tabs()

    def _on_permission(self, check, bit):
        if self._perm_quiet or self._perm_path is None:
            return
        path = self._perm_path
        try:
            mode = os.stat(path).st_mode
            os.chmod(path, (mode | bit) if check.get_active() else (mode & ~bit))
        except OSError as err:
            self._perm_quiet = True
            check.set_active(not check.get_active())
            self._perm_quiet = False
            return self.window.flash(f"Could not change permissions: {err.strerror}", error=True)
        self.window.flash(f"{os.path.basename(path)}: {stat.filemode(os.stat(path).st_mode)}")
        self.window.refresh_preview()

    def _show_icon(self, entry):
        if entry is None:
            self.icon.clear()
        else:
            self.window.icons.image(self.window.icons.for_entry(entry, self.window.store.colors, 128), self.icon)
        self.stack.set_visible_child_name("icon")

    # -- pictures ------------------------------------------------------------

    @property
    def pages(self):
        """The previewed PDF's page count (0: no PDF)."""
        return self.pdf[1] if self.pdf else 0

    def _update_pager(self):
        path, pages, index = self.pdf
        self.page_label.set_text(f"{index + 1} / {pages}")
        self.page_back.set_sensitive(index > 0)
        self.page_next.set_sensitive(index < pages - 1)
        self.layout_tabs()

    def turn_page(self, step):
        """Show the PDF's previous (-1) or next (+1) page."""
        if not self.pdf:
            return
        pdf = self.pdf
        index = min(max(pdf[2] + step, 0), pdf[1] - 1)
        if index == pdf[2]:
            return
        pdf[2] = index
        self._update_pager()
        token = self.token

        def work():
            try:
                surface, _ = render_pdf(pdf[0], index)
            except (GLib.Error, cairo.Error, MemoryError):
                return
            GLib.idle_add(lambda: (token == self.token and self.pdf is pdf and pdf[2] == index
                                   and self._show_picture(surface, top=True)) and False)

        threading.Thread(target=work, daemon=True).start()

    def _show_picture(self, picture, top):
        self.picture = picture
        self.picture_top = top
        self.stack.set_visible_child_name("picture")
        self.canvas.queue_draw()

    def _draw(self, area, cr):
        picture = self.picture
        if picture is None:
            return
        width, height = picture.get_width(), picture.get_height()
        area_width, area_height = area.get_allocated_width(), area.get_allocated_height()
        # never bigger than it is - except enlarged (F11), where it fills the space
        scale = min(area_width / width, area_height / height, 1.0 if not self.focused else 16.0)
        x = (area_width - width * scale) / 2
        y = 0 if self.picture_top else (area_height - height * scale) / 2
        cr.translate(x, y)
        cr.scale(scale, scale)
        if isinstance(picture, GdkPixbuf.Pixbuf):
            Gdk.cairo_set_source_pixbuf(cr, picture, 0, 0)
        else:
            cr.set_source_surface(picture, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD)
        cr.paint()

    def _start_animation(self, animation):
        frames = animation.get_iter(None)

        def step():
            frames.advance(None)
            self.picture = frames.get_pixbuf()
            self.canvas.queue_draw()
            schedule()
            return False

        def schedule():
            delay = frames.get_delay_time()
            self._animation_timer = GLib.timeout_add(max(delay, 20), step) if delay >= 0 else 0

        self._show_picture(frames.get_pixbuf(), top=False)
        schedule()

    def _stop_animation(self):
        if self._animation_timer:
            GLib.source_remove(self._animation_timer)
            self._animation_timer = 0
