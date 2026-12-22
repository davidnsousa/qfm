"""Encrypted folders: Cryptomator vaults, through the official cryptomator-cli (install.sh puts
it in /opt/qfm/cryptomator-cli). A vault is a folder holding vault.cryptomator; everything in it
(names too) is encrypted. Unlocking mounts it (FUSE) as a normal folder under
$XDG_RUNTIME_DIR/qfm-vaults/ - in memory, outside the home folder, so backup tools never copy
what's decrypted - until it's locked, or qfm quits. The same vault opens with the Cryptomator
apps on Windows, macOS, Linux, Android and iOS."""
import ctypes
import os
import shutil
import signal
import subprocess
import threading
import time

from gi.repository import GLib

MARKER = "vault.cryptomator"
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_PLACES = (os.path.join(APP_DIR, "cryptomator-cli", "bin", "cryptomator-cli"),
              "/opt/qfm/cryptomator-cli/bin/cryptomator-cli")
MOUNTER = "org.cryptomator.frontend.fuse.mount.LinuxFuseMountProvider"
MOUNT_ROOT = os.path.join(GLib.get_user_runtime_dir(), "qfm-vaults")
UNLOCK_TIMEOUT = 30     # seconds to wait for the vault to appear
LOCK_TIMEOUT = 10
HELP_INSTALL = "Vaults need cryptomator-cli - run qfm's install.sh again to get it"


def cli():
    """The cryptomator-cli program, or None."""
    for place in CLI_PLACES:
        if os.access(place, os.X_OK):
            return place
    return shutil.which("cryptomator-cli")


def is_vault(path):
    return os.path.isfile(os.path.join(path, MARKER))


def _die_with_qfm():
    """(In the child) if qfm dies without locking, the vault locks itself (SIGINT = lock)."""
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGINT)    # PR_SET_PDEATHSIG
    except OSError:
        pass


def _error_of(output):
    """A short reason from cryptomator-cli's output (it prints Java stack traces)."""
    if "InvalidPassphraseException" in output:
        return "Wrong password"
    if "FileAlreadyExistsException" in output:
        return "Something with that name is already there"
    if "UnsupportedVaultFormatException" in output:
        return "This vault needs a newer Cryptomator"
    if "fuse" in output.lower() and ("not found" in output.lower() or "unavailable" in output.lower()):
        return "FUSE isn't available (install fuse3)"
    for line in output.splitlines():
        line = line.strip()
        if "Exception" in line and not line.startswith("at "):
            return line.split(":", 1)[-1].strip() or line
    return output.strip().splitlines()[-1] if output.strip() else "cryptomator-cli failed"


def _mounted(path):
    """Is path a mount point (and answering)?"""
    try:
        return os.path.ismount(path)
    except OSError:
        return False


def _unmount(path, lazy=False):
    for tool in ("fusermount3", "fusermount"):
        if shutil.which(tool):
            result = subprocess.run([tool, "-uz" if lazy else "-u", path], capture_output=True)
            return result.returncode == 0
    return False


def create(path, password):
    """Make a new vault (a folder that doesn't exist yet) at path. What went wrong, or None.
    Blocks (about a second): call it from a worker thread."""
    program = cli()
    if program is None:
        return HELP_INSTALL
    try:
        result = subprocess.run([program, "create", "--password:stdin", path], input=password,
                                capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as err:
        return str(err)
    if result.returncode != 0 or not is_vault(path):
        return _error_of(result.stdout + result.stderr)
    return None


class Vaults:
    """The vaults this qfm has unlocked: {vault folder: (process, mount point)}."""

    def __init__(self):
        self.open = {}
        self._lock = threading.Lock()

    # -- what's unlocked --------------------------------------------------------

    def mount_of(self, vault):
        """Where the unlocked vault (folder) is mounted, or None."""
        found = self.open.get(os.path.normpath(vault))
        return found[1] if found else None

    def vault_of(self, path):
        """(vault folder, its mount point) if path is in an unlocked vault, else None."""
        for vault, (_, mount) in list(self.open.items()):
            if path == mount or path.startswith(mount + os.sep):
                return vault, mount
        return None

    def unlocked(self):
        """[(vault folder, mount point)], by name."""
        return sorted(((v, m) for v, (_, m) in self.open.items()), key=lambda vm: os.path.basename(vm[0]).casefold())

    # -- unlock and lock --------------------------------------------------------

    def unlock(self, vault, password, done):
        """Unlock and mount the vault folder; done(mount point, None) or done(None, what went
        wrong) on the main loop. Call from the main loop (the child dies with this thread's process)."""
        vault = os.path.normpath(vault)
        if self.mount_of(vault):
            return GLib.idle_add(done, self.mount_of(vault), None)
        program = cli()
        if program is None:
            return GLib.idle_add(done, None, HELP_INSTALL)
        mount = self._new_mount_point(os.path.basename(vault) or "Vault")
        try:
            process = subprocess.Popen(
                [program, "unlock", "--password:stdin", f"--mounter={MOUNTER}", f"--mountPoint={mount}",
                 f"--volumeName={os.path.basename(vault)}", vault],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                preexec_fn=_die_with_qfm)
            process.stdin.write(password)
            process.stdin.close()
        except OSError as err:
            os.rmdir(mount)
            return GLib.idle_add(done, None, str(err))
        output = []
        threading.Thread(target=lambda: output.extend(process.stdout), daemon=True).start()   # (never blocks it)

        def wait():
            deadline = time.monotonic() + UNLOCK_TIMEOUT
            while time.monotonic() < deadline and process.poll() is None and not _mounted(mount):
                time.sleep(0.1)
            if _mounted(mount) and process.poll() is None:
                with self._lock:
                    self.open[vault] = (process, mount)
                return GLib.idle_add(done, mount, None)
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(LOCK_TIMEOUT)
                except subprocess.TimeoutExpired:
                    process.kill()
            time.sleep(0.1)    # (the rest of the output)
            _rmdir(mount)
            GLib.idle_add(done, None, _error_of("".join(output)) if output else "It didn't open in time")

        threading.Thread(target=wait, daemon=True).start()

    def lock(self, vault, done=None):
        """Lock (unmount) an unlocked vault; done(what went wrong or None) on the main loop."""
        vault = os.path.normpath(vault)
        with self._lock:
            found = self.open.get(vault)
        if found is None:
            return done and GLib.idle_add(done, None)

        def work():
            error = self._lock_now(vault, *found)
            if done:
                GLib.idle_add(done, error)

        threading.Thread(target=work, daemon=True).start()

    def lock_all(self):
        """Lock every vault now (qfm is quitting): files still open in them are cut off."""
        for vault, found in list(self.open.items()):
            if self._lock_now(vault, *found, force=True) is not None:
                _unmount(found[1], lazy=True)

    def _lock_now(self, vault, process, mount, force=False):
        deadline = time.monotonic() + 2         # (qfm's own previews and listings let go quickly)
        while not force and _busy(mount):
            if time.monotonic() > deadline:
                return "Something is still open in it - close it first"
            time.sleep(0.2)
        process.send_signal(signal.SIGINT)
        try:
            process.wait(LOCK_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        if _mounted(mount) and not _unmount(mount):
            if not force:
                return "Something is still open in it - close it first"
            _unmount(mount, lazy=True)
        with self._lock:
            self.open.pop(vault, None)
        _rmdir(mount)
        return None

    def _new_mount_point(self, name):
        os.makedirs(MOUNT_ROOT, mode=0o700, exist_ok=True)
        os.chmod(MOUNT_ROOT, 0o700)
        candidate, n = os.path.join(MOUNT_ROOT, name), 2
        while os.path.lexists(candidate):
            if not _mounted(candidate):
                try:
                    os.rmdir(candidate)     # left over from before (empty): reuse the name
                    break
                except OSError:
                    pass
            candidate = os.path.join(MOUNT_ROOT, f"{name} ({n})")
            n += 1
        os.mkdir(candidate, 0o700)
        return candidate


def _busy(mount):
    """Does some process (this one included) have a file or folder in mount open?"""
    prefix = mount + os.sep
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            if os.readlink(f"/proc/{pid}/cwd").startswith(prefix) and int(pid) != os.getpid():
                return True
            for fd in os.listdir(f"/proc/{pid}/fd"):
                target = os.readlink(f"/proc/{pid}/fd/{fd}")
                if target == mount or target.startswith(prefix):
                    return True
        except OSError:
            continue
    return False


def _rmdir(path):
    try:
        os.rmdir(path)
    except OSError:
        pass


def clean_leftovers():
    """Mount points left by a qfm that crashed (its vaults lock themselves, but the empty
    folders stay): remove them."""
    try:
        names = os.listdir(MOUNT_ROOT)
    except OSError:
        return
    for name in names:
        path = os.path.join(MOUNT_ROOT, name)
        if _mounted(path):
            _unmount(path, lazy=True)
        _rmdir(path)
