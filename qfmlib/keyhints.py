"""Hold Ctrl or Alt (alone, a moment) and each visible button that has a shortcut with it shows
the key to press, in a small badge on its corner. Letting go (or pressing a key) hides them."""
from gi.repository import Gdk, GLib, Gtk

DELAY = 350     # ms the modifier is held before the badges show (so Ctrl+C never flashes them)
MODIFIERS = {Gdk.KEY_Control_L: Gdk.ModifierType.CONTROL_MASK, Gdk.KEY_Control_R: Gdk.ModifierType.CONTROL_MASK,
             Gdk.KEY_Alt_L: Gdk.ModifierType.MOD1_MASK, Gdk.KEY_Alt_R: Gdk.ModifierType.MOD1_MASK,
             Gdk.KEY_Meta_L: Gdk.ModifierType.MOD1_MASK, Gdk.KEY_Meta_R: Gdk.ModifierType.MOD1_MASK}


class KeyHints:
    def __init__(self, win, overlay, hints):
        """hints: {modifier mask: function -> [(widget, key text)]} for the buttons with a shortcut."""
        self.win, self.hints = win, hints
        self.overlay = overlay
        self.layer = Gtk.Fixed(no_show_all=True)
        overlay.add_overlay(self.layer)
        overlay.set_overlay_pass_through(self.layer, True)
        # shown only while badges are up: even passing clicks through, a layer over the whole
        # window hides everything under it from drag and drop
        self.timer = 0
        win.connect("key-press-event", self._on_press)
        win.connect("key-release-event", lambda *_: self.hide())
        win.connect("focus-out-event", lambda *_: self.hide())
        win.connect("button-press-event", lambda *_: self.hide())

    def _on_press(self, win, event):
        mod = MODIFIERS.get(event.keyval)
        others = event.state & Gtk.accelerator_get_default_mod_mask() & ~(mod or 0)
        if mod in self.hints and not others:
            if not self.timer and not self.layer.get_children():
                self.timer = GLib.timeout_add(DELAY, self._show, mod)
        else:
            self.hide()
        return False      # the key still does what it does

    def _show(self, mod):
        self.timer = 0
        self.layer.show()
        for widget, text in self.hints[mod]():
            if not widget.is_drawable():
                continue
            spot = widget.translate_coordinates(self.overlay, 0, 0)     # (the layer covers it)
            if spot is None:
                continue
            badge = Gtk.Label(label=text)
            badge.get_style_context().add_class("qfm-key-hint")
            badge.show()
            width = max(badge.get_preferred_width()[1], badge.get_preferred_height()[1])
            height = badge.get_preferred_height()[1]
            badge.set_size_request(width, height)
            alloc = widget.get_allocation()
            x = min(spot[0] + alloc.width - width + 3, self.overlay.get_allocated_width() - width)
            y = min(spot[1] + alloc.height - height + 3, self.overlay.get_allocated_height() - height)
            self.layer.put(badge, max(0, x), max(0, y))
        return False

    def hide(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        for badge in self.layer.get_children():
            badge.destroy()
        self.layer.hide()
        return False
