"""The drives' right-click menu in the sidebar: open, mount / unmount / eject, a new encrypted
vault on it, rename, check and repair, format, properties. The work goes through drives.py
(UDisks2) in worker threads; questions go to the prompt bar."""
import os
import threading

from gi.repository import Gdk, GLib, Gtk, Pango

from . import actions, drives
from .columns import HOME, human_size, short_path


def device_node(device):
    """/dev/… for a sidebar drive (device: one of Window.devices()), or None."""
    volume = device.get("volume") or (device["mount"].get_volume() if device.get("mount") else None)
    if volume is not None:
        return volume.get_identifier("unix-device")
    if device.get("drive") is not None:
        return device["drive"].get_identifier("unix-device")
    return None


class DriveOps:
    def __init__(self, win):
        self.win = win

    # -- the menu --------------------------------------------------------------

    def menu(self, row, event):
        device = row.device
        mount, volume, path = device.get("mount"), device.get("volume"), device.get("path")
        has_fs = mount is not None or volume is not None
        menu = Gtk.Menu()
        menu.attach_to_widget(self.win.sidebar, None)
        sink = actions.MenuSink(menu)
        if path:
            sink.item("Open", lambda: self.win.go_to(path), "folder-open-symbolic")
            sink.item("Open in Terminal", lambda: actions.open_terminal(self.win, path), "utilities-terminal-symbolic")
        elif volume is not None:
            sink.item("Mount", lambda: self.win.mount(volume), "drive-harddisk-symbolic")
        if mount is not None and mount.can_unmount():
            sink.item("Unmount", lambda: self.unmount(mount), "media-eject-symbolic")
        drive = mount.get_drive() if mount is not None else None
        if mount is not None and (mount.can_eject() or (drive is not None and drive.can_stop())):
            sink.item("Eject", lambda: self.win.eject(mount), "media-eject-symbolic")
        sink.separator()
        if path and os.access(path, os.W_OK):
            sink.item("New Encrypted Vault Here…", lambda: self.win.fileops.new_vault(dest=path),
                      "channel-secure-symbolic")
        if has_fs:
            sink.item("Rename…", lambda: self._with_drive(device, self.rename), "document-edit-symbolic")
            sink.item("Check and Repair", lambda: self._with_drive(device, self.check), "emblem-ok-symbolic")
        sink.item("Format…", lambda: self._with_drive(device, self.format), "edit-clear-all-symbolic")
        sink.separator()
        sink.item("Properties", lambda: self._with_drive(device, lambda d: self.properties(row, device, d)),
                  "document-properties-symbolic")
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    def vault_menu(self, row, event):
        menu = Gtk.Menu()
        menu.attach_to_widget(self.win.sidebar, None)
        sink = actions.MenuSink(menu)
        sink.item("Open", lambda: self.win.go_to(row.path), "folder-open-symbolic")
        sink.item("Lock Vault", lambda: self.win.lock_vault(row.vault), "changes-prevent-symbolic")
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    # -- helpers ---------------------------------------------------------------

    def _run(self, busy, work, done):
        """work() in a thread (drives calls block); done(result, error) back on the main loop."""
        if busy:
            self.win.flash(busy)

        def run():
            try:
                result, error = work(), None
            except drives.Error as err:
                result, error = None, str(err)
            except (GLib.Error, OSError) as err:
                result, error = None, getattr(err, "message", None) or str(err)
            GLib.idle_add(lambda: done(result, error) and False)

        threading.Thread(target=run, daemon=True).start()

    def _with_drive(self, device, then):
        """Look the drive up (UDisks), then then(drive)."""
        node = device_node(device)

        def work():
            found = drives.find(node) if node else None
            if found is None and device.get("path"):
                found = drives.find_mounted(device["path"])
            if found is None:
                raise drives.Error("qfm can't manage this drive (it isn't a local disk)")
            return found

        self._run(None, work, lambda drive, error: self.win.flash(error, error=True) if error else then(drive))

    def _leave(self, drive):
        """Step out of the drive (open folders keep it busy); False if a vault on it is unlocked."""
        for vault, _ in self.win.vaults.unlocked():
            if any(vault.startswith(m + os.sep) for m in drive.all_mounts):
                self.win.flash(f"Lock the vault {os.path.basename(vault)} first (it's on this drive)", error=True)
                return False
        column = self.win.view.focused_column
        if column is not None and any(column.path == m or column.path.startswith(m + os.sep) for m in drive.all_mounts):
            self.win.go_to(HOME)
        return True

    def unmount(self, mount):
        name = mount.get_name()

        def done(mount, result):
            try:
                mount.unmount_with_operation_finish(result)
                self.win.flash(f"Unmounted {name}")
            except GLib.Error as err:
                self.win.flash(f"Could not unmount {name}: {err.message}", error=True)

        column = self.win.view.focused_column
        root = mount.get_root().get_path() or ""
        if column is not None and root and (column.path == root or column.path.startswith(root + os.sep)):
            self.win.go_to(HOME)
        mount.unmount_with_operation(0, Gtk.MountOperation(parent=self.win), None, done)

    # -- format ----------------------------------------------------------------

    def format(self, drive):
        problem = drive.why_not_format()
        if problem:
            return self.win.flash(f"Can't format {drive.title}: {problem}", error=True)
        formats = Gtk.ComboBoxText()
        for fstype, label, _, _ in drives.FORMATS:
            formats.append(fstype, label)
        formats.set_active_id("exfat")
        longest = {f[0]: f[3] for f in drives.FORMATS}
        icon = Gtk.Image.new_from_icon_name("drive-removable-media-symbolic", Gtk.IconSize.MENU)

        def check(label):
            limit = longest[formats.get_active_id()]
            return f"At most {limit} characters for {drives.NAMES[formats.get_active_id()]}" if len(label) > limit else None

        def named(label):
            fstype = formats.get_active_id()
            if check(label):
                return check(label)
            possible, missing = drives.can("Format", fstype)
            if not possible:
                package = drives.PACKAGES.get(fstype, missing)
                return f"{drives.NAMES[fstype]} needs {package} - run qfm's install.sh again"
            self.win.prompt.confirm(
                f"Erase everything on {drive.title} and format it as {drives.NAMES[fstype]}?",
                lambda: self._format_now(drive, fstype, label), "Erase and Format")

        def about(*_):
            formats.set_tooltip_text(drives.ABOUT[formats.get_active_id()])
            self.win.prompt.revalidate()

        initial = (drive.label or "USB")[:longest["exfat"]]
        self.win.prompt.ask_text(f"Format {drive.title} named", initial, named, "Next",
                                 extra=formats, check=check, icon=icon)
        formats.connect("changed", about)
        about()

    def _format_now(self, drive, fstype, label):
        if not self._leave(drive):
            return

        def done(where, error):
            if error:
                return self.win.flash(f"Could not format {drive.title}: {error}", error=True)
            self.win.flash(f"Formatted {drive.title} as {drives.NAMES[fstype]} - it's ready")
            if where:
                self.win.go_to(where)

        self._run(f"Formatting {drive.title}… (don't remove it)",
                  lambda: drives.format_drive(drive, fstype, label), done)

    # -- rename, check -----------------------------------------------------------

    def rename(self, drive):
        if not drive.is_fs:
            return self.win.flash("This drive has no filesystem to rename - format it", error=True)

        def named(label):
            def done(_, error):
                self.win.flash(f"Could not rename it: {error}" if error else f"Renamed it to {label}",
                               error=bool(error))
                self.win.rebuild_sidebar()
            self._run(None, lambda: drives.rename(drive, label), done)

        self.win.prompt.ask_text(f"Rename {drive.title} to:", drive.label, named, "Rename",
                                 icon=Gtk.Image.new_from_icon_name("drive-removable-media-symbolic", Gtk.IconSize.MENU))

    def check(self, drive):
        if not drive.is_fs:
            return self.win.flash("This drive has no filesystem to check - format it", error=True)
        possible, missing = drives.can("Repair", drive.fstype)
        if not possible:
            package = drives.PACKAGES.get(drive.fstype, missing)
            return self.win.flash(f"Checking {drives.NAMES.get(drive.fstype, drive.fstype)} needs {package} - "
                                  "run qfm's install.sh again", error=True)
        if not self._leave(drive):
            return

        def done(result, error):
            if error:
                return self.win.flash(f"Could not check {drive.title}: {error}", error=True)
            outcome, where = result
            self.win.flash(f"Repaired {drive.title}" if outcome == "repaired" else f"No problems on {drive.title}")

        self._run(f"Checking {drive.title}… (it's unmounted meanwhile)", lambda: drives.check_and_repair(drive), done)

    # -- properties --------------------------------------------------------------

    def properties(self, row, device, drive):
        rows = [("Drive", drive.title), ("Name", drive.label or "(none)")]
        if drive.is_fs:
            name = drives.NAMES.get(drive.fstype, drive.fstype)
            rows.append(("Format", name + (f" ({drive.fsversion})" if drive.fsversion and drive.fsversion != name else "")))
        elif drive.fstype:
            rows.append(("Contains", drive.fstype))
        else:
            rows.append(("Format", "none (unformatted or unreadable)"))
        if drive.mounts:
            try:
                st = os.statvfs(drive.mounts[0])
                total, free = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
                rows.append(("Space", f"{human_size(total - free)} used, {human_size(free)} free"))
            except OSError:
                pass
            rows.append(("Mounted at", short_path(drive.mounts[0])))
        rows.append(("Device", drive.device if drive.whole == drive.block_path
                     else f"{drive.device} (on {os.path.basename(drive.whole)})"))
        rows.append(("Connected", {"usb": "USB", "sdio": "SD card reader", "loop": "disk image",
                                   "ieee1394": "FireWire"}.get(drive.bus, drive.bus or "internal")))
        grid = Gtk.Grid(column_spacing=12, row_spacing=4, margin=12)
        for i, (key, value) in enumerate(rows):
            k = Gtk.Label(label=key, xalign=1)
            k.get_style_context().add_class("qfm-preview-key")
            v = Gtk.Label(label=value, xalign=0, selectable=True, ellipsize=Pango.EllipsizeMode.MIDDLE,
                          max_width_chars=40)
            grid.attach(k, 0, i, 1, 1)
            grid.attach(v, 1, i, 1, 1)
        popover = Gtk.Popover(relative_to=row, position=Gtk.PositionType.RIGHT)
        popover.add(grid)
        popover.show_all()
        popover.popup()
