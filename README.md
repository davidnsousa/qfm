# qfm

A keyboard-driven file manager for Linux (GTK3) with Miller columns.

![qfm](docs/screenshot.png)

## Features

**Browsing**
- Miller columns of a fixed width. The preview takes the rest of the window, so it is
  large near the top of a tree and narrower deeper down, but never narrower than a minimum
  width; past that, the columns scroll sideways. Drag the line before the preview to set
  that minimum. The preview is always there (Space goes back to it from Options, Actions,
  search or the keys).
- Opens as a floating window in the centre of the screen: Esc closes it, and it closes
  after opening something. It can also run as a normal window.
- Places (Home, Applications, Computer, Trash), removable drives, and bookmarks (Delete or
  right-click to remove them).
- Frequent: the 5 folders you open files in most, often and lately (dragging files out
  counts too). Removing one keeps it off until you use it again a few times. Can be turned off or
  cleared in Options.
- Alt+← and Alt+→ (or the mouse's back and forward buttons) go back and forward through
  the places you jumped to.
- Git repositories have their own folder icon, and the status bar shows their branch.
- Archives (zip, tar, 7z, rar, iso) browse like folders, with their own background colour.
  Documents and packages that are archives inside (Office and LibreOffice files, EPUB,
  comic books, JAR, APK, wheels, 3MF…) open normally with Enter; → looks inside them.
  Password-protected archives ask for their password when you open or extract something.
- Encrypted vaults ([Cryptomator](https://cryptomator.org) format): **New Encrypted Vault…**
  makes a folder where everything, file names included, is encrypted with a password. It can
  live anywhere, a USB stick included. Enter on a vault asks its password and opens it like a
  normal folder; **Move into Vault…** puts files in. Unlocked vaults are listed in the sidebar
  with a lock button, and closing qfm locks them all. On other computers and phones the same
  vault opens with the Cryptomator app (Windows, macOS, Linux, Android, iOS).
- Drives (USB sticks, SD cards, external disks) have a right-click menu in the sidebar: Open,
  Open in Terminal, Unmount, Eject, New Encrypted Vault Here, Rename, Check and Repair,
  Format (exFAT, FAT32, NTFS or ext4) and Properties. Only removable drives can be formatted,
  never the system disk. A stick with nothing readable on it is listed as unformatted.
- Optional thumbnails in the columns for images, PDFs and 3D models (and videos with a
  video thumbnailer installed), shared with other file managers' thumbnail cache.
- Folder sizes in the Size column, and sorting folders by size.

**Preview**
- Images (SVG included), text with syntax highlighting, PDFs, Illustrator, PostScript and
  EPS files, 3D models (STL, OBJ, PLY), and video and audio playback.
- Folders show what's in them by kind (folders, images, documents, …), then thumbnails of
  the first 24 images, videos, PDFs and models. Click a thumbnail to open the folder with it
  selected. The thumbnails can be turned off in Options.
- Preview and Properties tabs (Ctrl+I), or one panel. Permissions can be changed in
  Properties with checkboxes.

**Opening and running**
- The status bar shows the apps that open the selection: the default (ringed) is what
  Enter does, Alt+1 to Alt+9 open with the others.
- Enter on a script or program asks whether to run it, run it in a terminal, or open it.
- F4 opens a terminal in the current folder. Apps that need a terminal (Neovim, ranger…)
  open in the one you have, Alacritty and kitty included.
- Your own commands on the selection (Run Command in the menu): a shell command with `%f` /
  `%F` (paths), `%n` / `%N` (names) and `%d` (folder), for the items you choose (`*.png`…),
  optionally in a terminal.

**Files**
- New file (Ctrl+N) and New From Template: text, Markdown, scripts, HTML, JSON, LibreOffice
  and Word documents, or your own once Customize Templates puts them in `~/Templates`.
- Rename several items at once (F2: find and replace, or a new name with numbers), select
  by pattern (Ctrl+S), duplicate (Ctrl+Shift+D), symbolic links (Make Link, or Ctrl+Shift+V
  to paste as links), compress and extract.
- Ctrl+Z undoes renames, moves, copies, trashing, new files and folders, duplicates, links,
  compressing and extracting.
- Copy and paste work between qfm and other file managers; copies show progress and can be
  cancelled.

**Keyboard and panels**
- Every action has a shortcut; F1 lists them all.
- The Actions panel (Ctrl+K) has everything the right-click menu has, with shortcuts, and
  follows the selection. Options (Ctrl+,) is a panel too. ↑ ↓ move through them, F6 jumps
  between them and the columns, Esc closes them.
- Questions (names, confirmations, conflicts, apps) appear in a bar at the bottom of the
  window, not in dialog windows.
- Optionally, qfm can be the default application for folders and for other applications'
  "Show in folder".

## Requirements

Arch Linux and X11. `install.sh` installs the required packages with pacman. For encrypted
vaults it also downloads the official [Cryptomator CLI](https://github.com/cryptomator/cli)
(about 45 MB, checked against its published checksum) into `/opt/qfm/cryptomator-cli`.

## Install

```bash
git clone https://github.com/davidnsousa/qfm.git
cd qfm
./install.sh
```

The installer asks for sudo and installs qfm in `/opt/qfm`. Run `qfm --uninstall` to remove it.

qfm checks GitHub at start and then every hour, and says in the status bar when there is a
newer version. To update, run `git pull` and then `./install.sh` again. The check needs an
install made from a git clone.

## Usage

```bash
qfm           # open where you left off
qfm PATH      # open at PATH (a file is selected in its folder)
```

If qfm is already open, the same window is used. Press F1 for the keyboard shortcuts, or
run `qfm --help`.

Options, bookmarks, folder colours, frequent folders and your commands are stored in `~/.config/qfm/`.

## License

MIT. See [LICENSE](LICENSE).
