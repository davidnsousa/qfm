"""Copied/cut files on the system clipboard, the way file managers offer them - so Ctrl+C in qfm
then Ctrl+V in Thunar, Nautilus, PCManFM (or a chat app, an editor) works. The formats:
x-special/gnome-copied-files ("copy"/"cut" + URIs), text/uri-list, and the paths as text.
PyGObject can't offer custom formats (Gtk.Clipboard.set_with_data isn't introspectable), so
this calls GTK through ctypes."""
import ctypes
import json
import os
import subprocess
import sys

from gi.repository import Gdk, Gio, GLib

_gtk = ctypes.CDLL("libgtk-3.so.0")
_gdk = ctypes.CDLL("libgdk-3.so.0")


class _Target(ctypes.Structure):
    _fields_ = [("target", ctypes.c_char_p), ("flags", ctypes.c_uint), ("info", ctypes.c_uint)]


_GET = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p)
_CLEAR = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
_gdk.gdk_atom_intern.restype = ctypes.c_void_p
_gdk.gdk_atom_intern.argtypes = [ctypes.c_char_p, ctypes.c_int]
_gtk.gtk_clipboard_get.restype = ctypes.c_void_p
_gtk.gtk_clipboard_get.argtypes = [ctypes.c_void_p]
_gtk.gtk_clipboard_set_with_data.restype = ctypes.c_int
_gtk.gtk_clipboard_set_with_data.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                             _GET, _CLEAR, ctypes.c_void_p]
_gtk.gtk_clipboard_set_can_store.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
_gtk.gtk_selection_data_get_target.restype = ctypes.c_void_p
_gtk.gtk_selection_data_get_target.argtypes = [ctypes.c_void_p]
_gtk.gtk_selection_data_set.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                        ctypes.c_char_p, ctypes.c_int]
_gtk.gtk_selection_data_set_text.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]

_alive = {}     # the callbacks and target table GTK holds pointers to, while they're the clipboard's


def copy_files(paths, cut=False, on_lost=None):
    """Offer paths on the clipboard (as copied, or cut). on_lost() runs once another app
    takes the clipboard over. True if GTK accepted it."""
    uris = [Gio.File.new_for_path(p).get_uri() for p in paths]
    text = "\n".join(paths)
    return offer([("x-special/gnome-copied-files", "\n".join(["cut" if cut else "copy"] + uris)),
                  ("text/uri-list", "\r\n".join(uris) + "\r\n")] + _text(text), on_lost)


def copy_text(text, on_lost=None):
    """Offer plain text (paths copied as text) on the clipboard."""
    return offer(_text(text), on_lost)


def _text(text):
    return [(name, text) for name in ("UTF8_STRING", "text/plain;charset=utf-8", "text/plain", "STRING")]


def offer(entries, on_lost=None):
    """Put [(target, text)] on the clipboard; on_lost() runs once another app takes it over."""
    names = [name.encode() for name, _ in entries]
    payload = [data.encode() for _, data in entries]
    texty = [name in ("UTF8_STRING", "text/plain;charset=utf-8", "text/plain", "STRING") for name, _ in entries]
    targets = (_Target * len(names))(*[_Target(name, 0, i) for i, name in enumerate(names)])

    def get(clipboard, selection, info, data):
        if texty[info]:
            _gtk.gtk_selection_data_set_text(selection, payload[info], len(payload[info]))
        else:
            _gtk.gtk_selection_data_set(selection, _gtk.gtk_selection_data_get_target(selection), 8,
                                        payload[info], len(payload[info]))

    def clear(clipboard, data):
        if _alive.get("token") is token:
            _alive.clear()
            if on_lost:
                GLib.idle_add(lambda: on_lost() and False)

    token = object()
    get_cb, clear_cb = _GET(get), _CLEAR(clear)
    keep = {"token": token, "targets": targets, "get": get_cb, "clear": clear_cb, "entries": entries}
    clipboard = _gtk.gtk_clipboard_get(_gdk.gdk_atom_intern(b"CLIPBOARD", 0))
    previous = dict(_alive)
    _alive.clear()
    _alive.update(keep)
    ok = _gtk.gtk_clipboard_set_with_data(clipboard, targets, len(names), get_cb, clear_cb, None)
    if not ok:
        _alive.clear()
        _alive.update(previous)
        return False
    _gtk.gtk_clipboard_set_can_store(clipboard, targets, len(names))   # for a clipboard manager, if any
    return True


def hand_over():
    """qfm is quitting: if what it copied is still on the clipboard and no clipboard manager will
    keep it, a small background process (clipkeeper) takes it over and offers it until something
    else is copied - so a path copied in qfm can still be pasted after qfm closes."""
    entries = _alive.get("entries")
    display = Gdk.Display.get_default()
    if not entries or display is None or display.supports_clipboard_persistence():
        return
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        keeper = subprocess.Popen([sys.executable, "-m", "qfmlib.clipkeeper"], cwd=root,
                                  stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, start_new_session=True)
        keeper.stdin.write(json.dumps(entries).encode())
        keeper.stdin.close()
    except OSError:
        pass
