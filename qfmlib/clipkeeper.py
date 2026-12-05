"""Keeps what qfm copied on the clipboard after qfm quits (when no clipboard manager does):
reads [(target, text)] as JSON on stdin, offers it, and exits once another app copies something."""
import json
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk  # noqa: E402

from . import clipboard  # noqa: E402


def main():
    entries = [tuple(e) for e in json.load(sys.stdin)]
    if not Gtk.init_check()[0] or not entries:
        return 1
    if not clipboard.offer(entries, on_lost=Gtk.main_quit):
        return 1
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
