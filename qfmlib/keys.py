"""Every shortcut, in one table: the F1 panel and `qfm --help` are both made from it.
(No GTK here, so --help works without a display.)"""

SHORTCUTS = [
    ("Navigate", [
        ("↑ ↓  PgUp PgDn  Home End", "move in the column"),
        ("→ / Enter on a folder", "go into it (archives too)"),
        ("← / Backspace / Alt+↑", "back to the parent folder"),
        ("letters", "jump to a matching name"),
        ("Ctrl+L / ✎ button", "the path as text: copy it, or type one (Tab completes, Enter goes)"),
        ("Ctrl+F / 🔍 button", "filter the column; Enter searches everything below it"),
        ("Alt+← / Alt+→ (mouse back / forward)", "back / forward through the places you jumped to"),
        ("Ctrl+B", "show / focus / hide the bookmarks sidebar"),
        ("Delete / right-click (in the sidebar)", "remove the selected bookmark or Frequent folder"),
    ]),
    ("Select", [
        ("Shift+↑ ↓ / Shift+click", "extend the selection"),
        ("Ctrl+click", "add or remove an item"),
        ("Ctrl+S", "select matching: *.jpg, IMG_*, or text the names contain"),
        ("Ctrl+A", "select everything in the column"),
    ]),
    ("Open", [
        ("Enter / double-click on a file", "open it with its default app"),
        ("Enter on a program or script", "asks: run it, run it in a terminal (stays open), or open it"),
        ("Alt+1 … Alt+9", "open with another app in the status bar (hold Alt to see the numbers; Enter: the default, ringed)"),
        ("Alt+0", "open with any other app"),
        ("Ctrl+K / ☰ button", "the Actions panel: the menu's actions as a list that follows the selection"),
        ("Ctrl+O / Menu / Copilot key / Shift+F10", "the actions menu (also right-click)"),
        ("menu: Run Command", "your own commands on the selection (Add or Edit Commands… sets them up)"),
        ("Ctrl+T / F4 / terminal button (status bar)", "open a terminal in this folder"),
        ("Ctrl+E", "show in the system file manager"),
    ]),
    ("Files", [
        ("Ctrl+C / Ctrl+X / Ctrl+V", "copy / cut / paste into the current folder (other file managers too)"),
        ("Ctrl+Z", "undo the last rename, move, copy, trash, restore, new folder, compress or extract"),
        ("F2", "rename right in its row (Enter / Esc); with several selected: find / replace, or a new name with # (number) and * (old name)"),
        ("Ctrl+N", "new file (the menu also has New From Template: common files, or yours in ~/Templates)"),
        ("Ctrl+Shift+D", "duplicate: a copy next to it, “name (copy)”"),
        ("Ctrl+Shift+V", "paste as link: symbolic links to what was copied (the menu also has Make Link)"),
        ("Ctrl+Shift+N", "new folder"),
        ("Delete", "move to the trash - asks: Enter, y or Delete again confirms (Ctrl+Z brings it back)"),
        ("Shift+Delete", "delete permanently (asks y / n)"),
        ("Ctrl+Shift+C", "copy the path(s) as text"),
        ("drag onto a folder", "move (same disk) or copy; hold Ctrl to copy, Shift to move"),
        ("drag onto the sidebar", "into that place, drive or bookmark; onto Trash trashes it"),
        ("k / r / s / n", "a name already exists: keep both / replace (old one to the trash) / skip / cancel - it shows which is newer"),
        ("Esc (while copying)", "cancel the copy or move"),
    ]),
    ("Trash and drives (sidebar)", [
        ("Trash", "browse it; menu: Restore, Delete Permanently, Empty Trash"),
        ("Delete (in the trash)", "delete for good (asks y / n)"),
        ("a drive", "click to open (mounts it if needed); its ⏏ button ejects it"),
        ("right-click a drive", "rename, check and repair, format, properties, a vault on it…"),
    ]),
    ("Archives", [
        ("→ on a .docx, .epub, .jar… (faint ›)", "look inside it like an archive (Enter opens it as usual)"),
        ("→ / Enter on an archive", "browse it like a folder (read-only)"),
        ("Ctrl+C, then Ctrl+V in a folder", "extract what's selected inside it"),
        ("menu: Compress… / Extract Here / Extract To…", "make or unpack archives"),
    ]),
    ("Encrypted vaults (Cryptomator)", [
        ("menu: New Encrypted Vault…", "a folder where everything (names too) is encrypted with a password"),
        ("→ / Enter on a vault (lock icon)", "unlock it with its password and open it"),
        ("menu: Move into Vault…", "move the selection into an unlocked vault (or a new one)"),
        ("an unlocked vault in the sidebar", "click to open; its lock button locks it (closing qfm locks all)"),
        ("on other computers and phones", "open the same vault with the Cryptomator app"),
    ]),
    ("Bookmarks and colors", [
        ("Ctrl+D", "bookmark / unbookmark the selection"),
        ("Ctrl+1 … Ctrl+9, Ctrl+0", "open the 1st … 10th place in the sidebar: places, drives, bookmarks, "
                                    "Frequent (hold Ctrl to see their numbers)"),
        ("Ctrl+Shift+1 … Ctrl+Shift+7", "folder color: red orange yellow green blue purple gray"),
        ("Ctrl+Shift+0", "remove the folder color"),
    ]),
    ("View", [
        ("Space", "back to the preview (from Options, Actions, search or the keys)"),
        ("Ctrl+H", "show / hide hidden files"),
        ("Ctrl+R / F5", "reload"),
        ("Ctrl+I", "preview: switch between the Preview and Properties tabs"),
        ("Ctrl+G / F11 / ⛶ button", "enlarge the preview to the whole window (↑ ↓ still go through the files); Esc returns"),
        ("F6", "switch between the columns and the open side panel (it stays open; Esc closes it)"),
        ("Ctrl+,", "options: sorting, columns, window…"),
        ("hold Ctrl / Alt", "each button that has a Ctrl / Alt shortcut shows its key"),
        ("F1", "this list"),
    ]),
    ("HTML (in the preview)", [
        ("Ctrl+U / Source | Page", "the page (links open in your browser) or its source; remembered"),
    ]),
    ("PDFs (in the preview)", [
        ("Ctrl+PgUp / Ctrl+PgDn (‹ › under the page)", "previous / next page"),
    ]),
    ("Video and audio (in the preview)", [
        ("Ctrl+P", "play / pause"),
        ("Ctrl+← / Ctrl+→", "back / forward 5 seconds"),
        ("Ctrl+M", "sound on / off (previews start muted)"),
    ]),
    ("Questions bar", [
        ("Enter", "answer"),
        ("Esc", "cancel"),
        ("y / n", "yes / cancel, in every question (Alt+Y / Alt+N while typing a name); with several answers, "
                  "each is its first letter. Hold Alt to see them"),
        ("Tab", "complete a folder name (Extract To)"),
        ("Ctrl+Enter", "take the folder you've moved to in the columns (Extract To)"),
    ]),
    ("Window", [
        ("Esc", "cancel a question / clear the filter / close a side panel / cancel copies / keep one of several selected; "
                "else quit (as a quick dialog - ⚙ Options)"),
        ("Ctrl+J / ⧉ button (toolbar)", "switch between a quick dialog and a normal window (also in ⚙ Options)"),
        ("Ctrl+Q / Ctrl+W", "quit"),
    ]),
]


def help_text():
    """The shortcuts as plain text, for `qfm --help`."""
    width = max(len(keys) for _, rows in SHORTCUTS for keys, _ in rows) + 2
    lines = []
    for group, rows in SHORTCUTS:
        lines.append(f"\n{group}:")
        lines += [f"  {keys:<{width}}{what}" for keys, what in rows]
    return "\n".join(lines)
