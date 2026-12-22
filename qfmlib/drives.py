"""Removable drives (USB sticks, SD cards, external disks) through UDisks2, the system service
file managers use: details, rename, check and repair, and format. Calls may ask for a password
through the desktop's polkit agent when the system's rules want one (for removable drives
they usually don't). Every call here blocks: run them in a worker thread."""
import os

from gi.repository import Gio, GLib

BUS_NAME = "org.freedesktop.UDisks2"
ROOT = "/org/freedesktop/UDisks2"
I = "org.freedesktop.UDisks2."
FORMATS = (   # (udisks type, menu label, MBR partition type, longest label)
    ("exfat", "exFAT (any system)", "0x07", 15),
    ("vfat", "FAT32 (old devices, files ≤ 4 GB)", "0x0c", 11),
    ("ntfs", "NTFS (Windows)", "0x07", 32),
    ("ext4", "ext4 (Linux only)", "0x83", 16),
)
NAMES = {"exfat": "exFAT", "vfat": "FAT32", "ntfs": "NTFS", "ext4": "ext4"}
ABOUT = {"exfat": "Windows, macOS, Linux, phones and cameras read and write it; any file size",
         "vfat": "for older devices, car stereos and TVs; no file can be bigger than 4 GB",
         "ntfs": "Windows reads and writes it; macOS only reads it",
         "ext4": "only Linux reads it (Windows and macOS don't)"}
PACKAGES = {"exfat": "exfatprogs", "vfat": "dosfstools", "ntfs": "ntfs-3g"}
INTERACTIVE = Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION
LONG = 30 * 60 * 1000           # formatting or repairing a big slow card can take minutes


class Error(Exception):
    pass


def _bus():
    return Gio.bus_get_sync(Gio.BusType.SYSTEM)


def _call(path, interface, method, args=None, timeout=60_000):
    try:
        result = _bus().call_sync(BUS_NAME, path, I + interface if "." not in interface else interface, method,
                                  args, None, INTERACTIVE, timeout, None)
    except GLib.Error as err:
        message = err.message.split(": ", 1)[-1] if "GDBus.Error" in err.message else err.message
        if "NotAuthorized" in err.message:
            message = "Not allowed (the password was cancelled, or this drive is protected)"
        raise Error(message) from err
    return result.unpack() if result is not None else ()


def _text(value):
    return bytes(value).rstrip(b"\0").decode(errors="replace")


def _objects():
    return _call(ROOT, "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")[0]


def human(size):
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if size < 1000 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}".replace(".0 ", " ")
        size /= 1000


class Drive:
    """What qfm knows of one device (a partition or a whole drive) and the drive it's on."""

    def __init__(self, objects, block_path):
        self.block_path = block_path
        ifaces = objects[block_path]
        block = ifaces[I + "Block"]
        self.device = _text(block["PreferredDevice"]) or _text(block["Device"])
        self.fstype, self.fsversion = block["IdType"], block["IdVersion"]
        self.label, self.size = block["IdLabel"], block["Size"]
        self.system = block["HintSystem"]
        fs = ifaces.get(I + "Filesystem")
        self.is_fs = fs is not None
        self.mounts = [_text(m) for m in fs["MountPoints"]] if fs else []
        loop = ifaces.get(I + "Loop")
        self.mine = bool(loop and loop.get("SetupByUID") == os.getuid())   # a disk image you attached
        self.drive_path = block["Drive"]
        drive = objects.get(self.drive_path, {}).get(I + "Drive", {})
        self.vendor, self.model = drive.get("Vendor", ""), drive.get("Model", "")
        self.removable = bool(drive.get("Removable") or drive.get("MediaRemovable"))
        self.bus = drive.get("ConnectionBus", "") or ("loop" if loop else "")
        self.drive_size = drive.get("Size") or self.size
        # the whole drive's block (where a new partition table goes), and everything on it
        self.whole = block_path
        part = ifaces.get(I + "Partition")
        if part:
            self.whole = part["Table"]
        self.children = [p for p, i in objects.items() if i.get(I + "Partition", {}).get("Table") == self.whole]
        self.all_mounts = []
        for path in [self.whole] + self.children:
            fs2 = objects.get(path, {}).get(I + "Filesystem")
            if fs2:
                self.all_mounts += [_text(m) for m in fs2["MountPoints"]]

    @property
    def title(self):
        """"Kingston DataTraveler 3.0 (31 GB)"."""
        name = " ".join(p for p in (self.vendor, self.model) if p and p != "Generic") or self.label or self.device
        return f"{name} ({human(self.drive_size)})"

    def why_not_format(self):
        """Why this drive must not be formatted from qfm, or None."""
        home = os.path.expanduser("~")
        for mount in self.all_mounts:
            if mount in ("/", "/boot", "/home", "/usr", "/var") or home == mount or home.startswith(mount + os.sep):
                return "This disk holds the system or your home folder"
        if self.system and not self.mine:
            return "This is a system disk"
        if not (self.removable or self.mine):
            return "Only removable drives (USB sticks, SD cards) are formatted here"
        return None


def find(device):
    """The Drive for a device path (/dev/sdb1), or None."""
    objects = _objects()
    for path, ifaces in objects.items():
        block = ifaces.get(I + "Block")
        if block and device in {_text(block["Device"]), _text(block["PreferredDevice"]),
                                *(_text(s) for s in block.get("Symlinks", []))}:
            return Drive(objects, path)
    return None


def find_mounted(mount_path):
    """The Drive whose filesystem is mounted at mount_path, or None."""
    objects = _objects()
    for path, ifaces in objects.items():
        fs = ifaces.get(I + "Filesystem")
        if fs and mount_path in [_text(m) for m in fs["MountPoints"]]:
            return Drive(objects, path)
    return None


def can(action, fstype):
    """(possible, missing program) for "Format" or "Repair" of a filesystem type."""
    try:
        return _call(ROOT + "/Manager", "Manager", "Can" + action, GLib.Variant("(s)", (fstype,)))[0]
    except Error:
        return False, ""


def _unmount_all(drive):
    objects = _objects()
    for path in [drive.whole] + drive.children:
        fs = objects.get(path, {}).get(I + "Filesystem")
        if fs and fs["MountPoints"]:
            _call(path, "Filesystem", "Unmount", GLib.Variant("(a{sv})", ({},)))


def mount(block_path):
    """Mount a filesystem; where it went."""
    return _call(block_path, "Filesystem", "Mount", GLib.Variant("(a{sv})", ({},)))[0]


def format_drive(drive, fstype, label):
    """Erase the whole drive: a new partition table (MBR, which every system reads) with one
    partition of fstype named label, mounted. Returns where it's mounted (or None)."""
    part_type = next(f[2] for f in FORMATS if f[0] == fstype)
    _unmount_all(drive)
    _call(drive.whole, "Block", "Format",
          GLib.Variant("(sa{sv})", ("dos", {"tear-down": GLib.Variant("b", True)})), LONG)
    options = {"label": GLib.Variant("s", label)}
    if fstype == "ext4":
        options["take-ownership"] = GLib.Variant("b", True)     # (so you can write to it)
    new = _call(drive.whole, "PartitionTable", "CreatePartitionAndFormat",
                GLib.Variant("(ttssa{sv}sa{sv})", (1 << 20, 0, part_type, "", {}, fstype, options)), LONG)[0]
    try:
        return mount(new)
    except Error:
        return None


def rename(drive, label):
    _call(drive.block_path, "Filesystem", "SetLabel", GLib.Variant("(sa{sv})", (label, {})))


def check_and_repair(drive):
    """Check the filesystem (unmounted for it) and repair it if needed; mounted again after.
    Returns ("fine" | "repaired", where it's mounted or None)."""
    was_mounted = bool(drive.mounts)
    if was_mounted:
        _call(drive.block_path, "Filesystem", "Unmount", GLib.Variant("(a{sv})", ({},)))
    try:
        consistent = _call(drive.block_path, "Filesystem", "Check", GLib.Variant("(a{sv})", ({},)), LONG)[0]
        outcome = "fine"
        if not consistent:
            _call(drive.block_path, "Filesystem", "Repair", GLib.Variant("(a{sv})", ({},)), LONG)
            outcome = "repaired"
    finally:
        where = None
        if was_mounted:
            try:
                where = mount(drive.block_path)
            except Error:
                pass
    return outcome, where
