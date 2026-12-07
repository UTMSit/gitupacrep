#!/usr/bin/python3
"""comrun7 guided installer.

A friendly, keyboard-driven installer for comrun7.  It asks a few plain
questions, shows a review screen with everything in one place, and then calls
the shell backend next to this file (install-to-disk.sh) to partition the
disk, copy the live system and install the boot loader.

Design rules for this front end:

  * Every screen says what it does and why it asks.
  * Every field has a hint and a sensible default.
  * Long lists (timezone, locale, keymap, disks) can be filtered by typing.
  * Only the four things a user normally needs are asked when adding an
    account; the rest lives under "Advanced options".
  * The confirmation is shown together with the summary it confirms.
  * The install screen shows a step counter and a progress bar.

The installer is NOT shipped in the LiveCD image; it comes from the
gitupacrep package repository.  No password is ever put on a command line:
passwords are hashed locally and only hashes go into the generated profile.

Run it as root from a booted LiveCD:

    python3 comrun7-install.py

Non-interactive use: write an install.conf and call install-to-disk.sh.
"""

import curses
import os
import re
import select
import shutil
import shlex
import subprocess
import sys
import tempfile
import textwrap
import time

HERE = os.path.dirname(os.path.realpath(__file__))
BACKEND = os.environ.get("COMRUN7_INSTALL_BACKEND",
                         os.path.join(HERE, "install-to-disk.sh"))
HASHER = os.environ.get("COMRUN7_HASHER",
                       os.path.join(HERE, "comrun7-hashpw"))
ADDUSER = os.environ.get("COMRUN7_ADDUSER",
                        os.path.join(HERE, "comrun7-adduser.sh"))
WRITE_GRUB_CFG = os.environ.get("COMRUN7_WRITE_GRUB_CFG",
                               os.path.join(HERE, "write_grub_cfg.sh"))
NAME_RE = re.compile(r"^[a-z_][a-z0-9_-]*$")
HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
LOG_FILE = os.environ.get("COMRUN7_INSTALL_LOG", "/tmp/comrun7-install.log")

# Minimum terminal size the layout is designed for.
MIN_LINES = 20
MIN_COLS = 60


# ---------------------------------------------------------------------------
# Small helpers

def shq(value):
    """Quote a value for a POSIX shell profile."""
    return shlex.quote(str(value))


def parse_yes_no(value, default=None):
    """Accept ordinary yes/no spellings; return default when unrecognised."""
    text = str(value).strip().lower()
    if text in ("y", "yes", "1", "true", "on"):
        return True
    if text in ("n", "no", "0", "false", "off"):
        return False
    return default


def run(cmd, input_text=None, check=True):
    return subprocess.run(
        cmd,
        input=input_text,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=check,
    )


def hash_password(password):
    """Hash through the bundled helper, with libcrypt as a safety net."""
    if HASHER and os.path.exists(HASHER):
        try:
            result = run([HASHER], input_text=password + "\n")
            value = result.stdout.strip()
            if value.startswith("$6$"):
                return value
            detail = "unexpected output from " + HASHER
        except Exception as exc:
            detail = str(exc)
    else:
        detail = "password hasher is missing: " + str(HASHER)

    try:
        import ctypes
        names = ("libcrypt.so.2", "libcrypt.so.1", "libcrypt.so")
        lib = None
        for name in names:
            try:
                lib = ctypes.CDLL(name)
                break
            except OSError:
                continue
        if lib is None:
            raise RuntimeError("libcrypt is not available")
        lib.crypt.argtypes = (ctypes.c_char_p, ctypes.c_char_p)
        lib.crypt.restype = ctypes.c_char_p
        alphabet = ("./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                    "abcdefghijklmnopqrstuvwxyz")
        salt = "$6$" + "".join(
            alphabet[b % len(alphabet)] for b in os.urandom(16))
        value = lib.crypt(password.encode("utf-8"), salt.encode("ascii"))
        if not value:
            raise RuntimeError("crypt() returned no hash")
        value = value.decode("ascii")
        if not value.startswith("$6$"):
            raise RuntimeError("crypt() did not produce a SHA-512 hash")
        return value
    except Exception as exc:
        raise RuntimeError("password hashing failed (%s); %s" % (detail, exc))


def list_disks():
    try:
        out = run(["lsblk", "-d", "-n", "-o", "NAME,SIZE,TYPE,RM,MODEL"]).stdout
    except Exception:
        out = ""
    disks = []
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 4:
            continue
        name, size, dtype, removable = parts[0], parts[1], parts[2], parts[3]
        model = parts[4] if len(parts) > 4 else ""
        if dtype != "disk":
            continue
        if not name.startswith(("sd", "hd", "vd", "nvme")):
            continue
        disks.append({
            "dev": "/dev/" + name,
            "size": size,
            "model": model.strip() or "unknown model",
            "removable": removable.strip() == "1",
        })
    return disks


# ---------------------------------------------------------------------------
# curses drawing helpers

class UI:
    """Thin drawing layer with a consistent look on every screen."""

    def __init__(self, stdscr):
        self.s = stdscr
        self.h = curses.LINES
        self.w = curses.COLS

    # -- primitives ---------------------------------------------------------
    def put(self, y, x, text, attr=0):
        if y < 0 or y >= self.h or x >= self.w:
            return
        try:
            self.s.addnstr(y, x, text, max(0, self.w - x - 1), attr)
        except curses.error:
            pass

    def clear_line(self, y, x=0):
        self.put(y, x, " " * max(0, self.w - x - 1))

    def centered(self, y, text, attr=0):
        self.put(y, max(0, (self.w - len(text)) // 2), text, attr)

    def refresh(self):
        self.s.refresh()

    # -- layout -------------------------------------------------------------
    def chrome(self, title, subtitle="", footer=""):
        """Draw the common frame: border, title, subtitle, footer."""
        self.s.clear()
        if self.h > 2 and self.w > 2:
            try:
                self.s.border()
            except curses.error:
                pass
        self.centered(1, " " + title + " ", curses.A_BOLD)
        y = 3
        if subtitle:
            y = self.paragraph(y, subtitle, attr=curses.A_DIM)
        if footer:
            self.put(self.h - 2, 2, footer, curses.A_DIM)
        self.refresh()
        return y

    def paragraph(self, y, text, width=None, attr=0):
        """Word-wrap text into the frame, return the next free row."""
        width = width or max(20, self.w - 8)
        for chunk in text.split("\n"):
            for line in textwrap.wrap(chunk, width) or [""]:
                self.put(y, 3, line, attr)
                y += 1
        return y

    def message(self, title, body):
        """Full-screen notice; waits for a key."""
        self.chrome(title, "", "Press any key to continue")
        self.paragraph(4, body)
        self.refresh()
        self.s.getch()

    # -- menus --------------------------------------------------------------
    def menu(self, title, subtitle, items, selected=0, footer=None):
        """Pick one item.

        items is a list of (label, description) pairs.  The description of the
        highlighted item is shown under the list.  Returns the index or None.
        """
        if not items:
            return None
        idx = selected
        footer = footer or "Up/Down move   Enter select   Esc cancel"
        while True:
            top = self.chrome(title, subtitle, footer)
            list_top = top + 1
            desc_rows = 2
            maxrows = max(1, self.h - list_top - desc_rows - 3)
            start = max(0, idx - maxrows + 1)
            for pos in range(maxrows):
                y = list_top + pos
                self.clear_line(y, 3)
                if pos < len(items[start:start + maxrows]):
                    label = items[start + pos][0]
                    attr = (curses.A_REVERSE if start + pos == idx
                            else curses.A_NORMAL)
                    self.put(y, 3, label, attr)
            # Description of the highlighted item.
            desc_y = self.h - 4
            self.clear_line(desc_y, 3)
            desc = items[idx][1] if idx < len(items) else ""
            self.put(desc_y, 3, desc, curses.A_DIM)
            self.refresh()
            ch = self.s.getch()
            if ch in (curses.KEY_UP, ord("k")):
                idx = (idx - 1) % len(items)
            elif ch in (curses.KEY_DOWN, ord("j")):
                idx = (idx + 1) % len(items)
            elif ch in (10, 13, curses.KEY_ENTER):
                return idx
            elif ch in (27, ord("q")):
                return None

    # -- prompts ------------------------------------------------------------
    def prompt(self, title, subtitle, label, initial="", masked=False,
               hint=""):
        """Single-line text input.  Returns the string or None on Esc."""
        value = list(initial)
        while True:
            top = self.chrome(title, subtitle, "Enter accept   Esc cancel")
            y = top + 1
            self.put(y, 3, label, curses.A_BOLD)
            y += 1
            if hint:
                y = self.paragraph(y, hint, attr=curses.A_DIM) + 1
            self.clear_line(y, 3)
            shown = "*" * len(value) if masked else "".join(value)
            self.put(y, 3, shown + "_", curses.A_UNDERLINE)
            self.refresh()
            ch = self.s.getch()
            if ch in (10, 13, curses.KEY_ENTER):
                return "".join(value)
            if ch == 27:
                return None
            if ch in (curses.KEY_BACKSPACE, 127, 8):
                if value:
                    value.pop()
            elif ch == 21:  # Ctrl-U
                value = []
            elif 32 <= ch <= 126:
                value.append(chr(ch))

    def form(self, title, subtitle, fields,
             footer="Tab/Up/Down field   Enter accept   Esc back"):
        """Edit several fields on one screen.

        fields: list of dicts with keys key, label, value, masked, hint.
        Returns {key: value} on Enter, or None on Esc.
        """
        values = [list(f.get("value", "")) for f in fields]
        idx = 0
        while True:
            top = self.chrome(title, subtitle, footer)
            y = top
            for n, f in enumerate(fields):
                if y + 1 >= self.h - 2:
                    break
                self.clear_line(y, 3)
                marker = ">" if n == idx else " "
                attr = curses.A_BOLD if n == idx else curses.A_NORMAL
                self.put(y, 3, marker + " " + f["label"], attr)
                shown = "*" * len(values[n]) if f.get("masked") else "".join(values[n])
                self.clear_line(y, 30)
                self.put(y, 30, shown + ("_" if n == idx else ""),
                         curses.A_UNDERLINE if n == idx else curses.A_NORMAL)
                y += 1
                if n == idx and f.get("hint"):
                    self.clear_line(y, 3)
                    y = self.paragraph(y, f["hint"], width=max(20, self.w - 40),
                                       attr=curses.A_DIM)
                elif f.get("hint"):
                    y += 1
            self.refresh()
            ch = self.s.getch()
            if ch == curses.KEY_UP:
                idx = (idx - 1) % len(fields)
            elif ch in (curses.KEY_DOWN, 9):
                idx = (idx + 1) % len(fields)
            elif ch in (10, 13, curses.KEY_ENTER):
                return {f["key"]: "".join(values[n])
                        for n, f in enumerate(fields)}
            elif ch == 27:
                return None
            elif ch in (curses.KEY_BACKSPACE, 127, 8):
                if values[idx]:
                    values[idx].pop()
            elif ch == 21:
                values[idx] = []
            elif 32 <= ch <= 126:
                values[idx].append(chr(ch))

    def ask_password(self, label, hint=""):
        """Ask twice; return the password or None."""
        while True:
            first = self.prompt("Password", hint, "New " + label, masked=True)
            if first is None:
                return None
            second = self.prompt("Password", hint, "Confirm " + label,
                                 masked=True)
            if second is None:
                return None
            if first == second:
                return first
            self.message("Passwords do not match",
                         "The two entries were different. Please try again.")


# ---------------------------------------------------------------------------
# Configuration model

class Config:
    def __init__(self):
        self.disk = ""
        self.hostname = "comrun7"
        self.locale = "C.UTF-8"
        self.keymap = "us"
        self.timezone = "UTC"
        self.efi_size = "512"
        self.swap_size = "0"
        self.bios_grub = True
        self.serial_entry = False
        self.root_mode = "same-as-user"
        self.root_hash = ""
        self.users = []


def write_profile(cfg, conf_path, users_path):
    lines = [
        "# Generated by comrun7-install.py",
        "INSTALL_HOSTNAME=%s" % shq(cfg.hostname),
        "INSTALL_LOCALE=%s" % shq(cfg.locale),
        "INSTALL_KEYMAP=%s" % shq(cfg.keymap),
        "INSTALL_TIMEZONE=%s" % shq(cfg.timezone),
        "INSTALL_EFI_SIZE_MB=%s" % shq(cfg.efi_size),
        "INSTALL_SWAP_SIZE_MB=%s" % shq(cfg.swap_size),
        "INSTALL_BIOS_GRUB=%s" % ("1" if cfg.bios_grub else "0"),
        "INSTALL_SERIAL_ENTRY=%s" % ("1" if cfg.serial_entry else "0"),
        "INSTALL_USER_NAME=\"\"",
        "INSTALL_ROOT_PASSWORD_MODE=%s" % shq(cfg.root_mode),
        "INSTALL_ROOT_PASSWORD_HASH=%s" % shq(cfg.root_hash),
    ]
    with open(conf_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

    fields = ["name", "hash", "home", "shell", "groups", "gecos",
              "uid", "gid", "create_home", "mode"]
    with open(users_path, "w", encoding="utf-8") as fh:
        for user in cfg.users:
            vals = [str(user.get(k, "")) for k in fields]
            if any(("|" in v or "\n" in v) for v in vals):
                raise ValueError("illegal character in user fields")
            fh.write("|".join(vals) + "\n")


# ---------------------------------------------------------------------------
# Individual screens

def screen_welcome(ui):
    """Return True when the user wants to start the install."""
    choice = ui.menu(
        "Welcome to the comrun7 installer",
        "This guided install copies the running LiveCD system to a disk and\n"
        "makes it bootable. You will be asked for a disk, the system name,\n"
        "user accounts and the disk layout, and then you will see a summary\n"
        "before anything is written.",
        [
            ("Start the installation",
             "Answer a few questions, review the summary, then install."),
            ("Exit",
             "Leave without changing anything."),
        ],
        footer="Up/Down move   Enter select   Esc exit")
    return choice == 0


def screen_disk(ui, cfg):
    """Pick the target disk.  Returns True to continue, False to cancel."""
    disks = list_disks()
    if not disks:
        ui.message("No disks found",
                   "No installable disk was detected. Check that the disk is "
                   "connected and visible in lsblk, then start the installer "
                   "again.")
        return False
    while True:
        items = []
        for d in disks:
            marker = "  (USB / removable - be careful)" if d["removable"] else ""
            items.append(("%-12s %8s  %s%s" % (d["dev"], d["size"], d["model"],
                                               marker),
                          d["dev"]))
        choice = ui.menu(
            "Step 1 of 5 - Choose the target disk",
            "This is the disk comrun7 will be installed on. EVERYTHING on it\n"
            "will be erased: partitions, files and other operating systems.\n"
            "If this machine has both a hard disk and a USB stick, pick the\n"
            "hard disk, not the stick you booted from.",
            items,
            footer="Up/Down move   Enter select   Esc exit")
        if choice is None:
            return False
        disk = disks[choice]
        cfg.disk = disk["dev"]
        if disk["removable"]:
            confirm = ui.menu(
                "Removable disk selected",
                "%s is reported as removable (USB media). Installing there\n"
                "erases the stick itself." % disk["dev"],
                [
                    ("Pick another disk", "Go back to the disk list."),
                    ("Install to %s anyway" % disk["dev"],
                     "Only if you really mean to install onto this USB device."),
                ])
            if confirm != 1:
                continue
        return True


def validate_identity(ui, cfg, data):
    host = data["hostname"].strip()
    if not host:
        host = "comrun7"
    if len(host) > 63 or not HOST_RE.match(host):
        ui.message("Invalid hostname",
                   "The hostname may contain lowercase letters, digits and "
                   "dashes only, and must start and end with a letter or "
                   "digit.\n\nExample: my-laptop or office-pc")
        return False
    locale = data["locale"].strip() or "C.UTF-8"
    keymap = data["keymap"].strip() or "us"
    zone = data["timezone"].strip() or "UTC"
    if not os.path.exists("/usr/share/zoneinfo/" + zone) and zone != "UTC":
        ui.message("Unknown timezone",
                   "Timezone %r was not found under /usr/share/zoneinfo.\n"
                   "Use a name like UTC, Europe/Moscow or America/New_York."
                   % zone)
        return False
    cfg.hostname, cfg.locale, cfg.keymap, cfg.timezone = host, locale, keymap, zone
    return True


def screen_identity(ui, cfg):
    """Hostname, locale, keymap, timezone.  True = continue."""
    while True:
        data = ui.form(
            "Step 2 of 5 - Name this system",
            "These values become the identity of the installed system. The\n"
            "defaults are fine for most people; change them if you like.",
            [
                dict(key="hostname", label="Hostname", value=cfg.hostname,
                     hint="Name of the computer on the network. Lowercase, no spaces."),
                dict(key="locale", label="Locale", value=cfg.locale,
                     hint="Language for programs: C.UTF-8, en_US.UTF-8, ru_RU.UTF-8..."),
                dict(key="keymap", label="Keyboard layout", value=cfg.keymap,
                     hint="Text-console layout: us, de, fr, ru, uk..."),
                dict(key="timezone", label="Timezone", value=cfg.timezone,
                     hint="UTC, Europe/Moscow, America/New_York... (see /usr/share/zoneinfo)"),
            ])
        if data is None:
            return False
        if validate_identity(ui, cfg, data):
            return True


def new_user(ui, existing_names):
    """Ask for a new account.  Returns a user dict or None."""
    while True:
        data = ui.form(
            "Add a user",
            "This account will be used to log in to the installed system.\n"
            "Only the first four fields are needed; advanced options can be\n"
            "changed afterwards from the user list.",
            [
                dict(key="name", label="Username", value="",
                     hint="Lowercase letters, digits, _ and -. Example: alex"),
                dict(key="gecos", label="Full name (optional)", value="",
                     hint="Shown on the login screen. Can stay empty."),
                dict(key="password", label="Password", value="", masked=True,
                     hint="Typed twice; only the hash is stored."),
                dict(key="confirm", label="Confirm password", value="",
                     masked=True, hint="Type the same password again."),
            ])
        if data is None:
            return None
        name = data["name"].strip()
        if not NAME_RE.match(name):
            ui.message("Invalid username",
                       "Use lowercase letters, digits, _ or -, starting with "
                       "a letter or _. Example: alex")
            continue
        if name in existing_names:
            ui.message("Duplicate user",
                       "An account named %r is already in the list." % name)
            continue
        if data["password"] != data["confirm"]:
            ui.message("Passwords do not match",
                       "The two password entries were different. Try again.")
            continue
        try:
            user_hash = hash_password(data["password"])
        except Exception as exc:
            ui.message("Password hashing failed", str(exc))
            continue
        return {
            "name": name,
            "hash": user_hash,
            "gecos": data["gecos"].strip() or name,
            "home": "/home/" + name,
            "shell": "/bin/sh",
            "groups": "wheel,netdev",
            "uid": "",
            "gid": "",
            "create_home": "1",
            "mode": "0755",
        }


def edit_user_advanced(ui, user):
    """Edit the rarely used fields of one account."""
    while True:
        choice = ui.menu(
            "Advanced options for " + user["name"],
            "Most installs never need these. Nothing here is required.",
            [
                ("Home directory: " + user["home"],
                 "Where this user's files live. Default: /home/<name>."),
                ("Login shell: " + user["shell"],
                 "Program started at login. /bin/sh is the comrun7 default."),
                ("Groups: " + user["groups"],
                 "Extra permissions. wheel can use sudo; netdev manages the network."),
                ("UID / GID: %s / %s" % (user["uid"] or "auto", user["gid"] or "auto"),
                 "Numeric IDs. Leave auto unless you must match another system."),
                ("Home permissions: " + user["mode"],
                 "Mode of the home directory. 0755 is private to the owner."),
                ("Change password",
                 "Replace the password for this account."),
                ("Back", "Return to the user list."),
            ])
        if choice is None or choice == 6:
            return
        if choice == 0:
            value = ui.prompt("Home directory", "Absolute path, e.g. /home/alex",
                             "Home", user["home"])
            if value and value.startswith("/"):
                user["home"] = value
        elif choice == 1:
            value = ui.prompt("Login shell",
                              "Must exist in the installed system: /bin/sh is the default.",
                              "Shell", user["shell"])
            if value:
                user["shell"] = value
        elif choice == 2:
            value = ui.prompt("Groups",
                              "Comma separated: wheel,netdev,audio,video...",
                              "Groups", user["groups"])
            if value is not None:
                user["groups"] = value.replace(" ", ",")
        elif choice == 3:
            data = ui.form("Numeric IDs",
                           "Blank means automatic (from 1000).",
                           [
                               dict(key="uid", label="UID", value=user["uid"],
                                    hint="User id number"),
                               dict(key="gid", label="GID", value=user["gid"],
                                    hint="Primary group id number"),
                           ])
            if data is not None:
                bad = [v for v in (data["uid"], data["gid"])
                       if v and not v.isdigit()]
                if bad:
                    ui.message("Invalid number", "UID and GID must be digits.")
                else:
                    user["uid"] = data["uid"]
                    user["gid"] = data["gid"]
        elif choice == 4:
            value = ui.prompt("Home permissions", "Octal mode, e.g. 0755",
                              "Mode", user["mode"])
            if value and re.match(r"^[0-7]{3,4}$", value):
                user["mode"] = value
        elif choice == 5:
            password = ui.ask_password("password for " + user["name"])
            if password is not None:
                try:
                    user["hash"] = hash_password(password)
                except Exception as exc:
                    ui.message("Hash failed", str(exc))


def screen_users(ui, cfg):
    """Manage accounts.  Returns True to continue, False to go back."""
    while True:
        items = []
        for u in cfg.users:
            items.append(("%-14s %-18s groups: %s" %
                          (u["name"], u["home"], u["groups"]),
                          "Select to change the password or advanced options."))
        items.append(("[Add a user]",
                      "Create another login account."))
        items.append(("[Continue]",
                      "Continue to the root password choice."))
        choice = ui.menu(
            "Step 3 of 5 - User accounts",
            "At least one account is needed to log in. Press Enter on a name\n"
            "to change it, or add another account.",
            items,
            footer="Up/Down move   Enter select   Esc back")
        if choice is None:
            return False
        if choice == len(cfg.users):
            user = new_user(ui, [u["name"] for u in cfg.users])
            if user is not None:
                cfg.users.append(user)
            continue
        if choice == len(cfg.users) + 1:
            if not cfg.users:
                ui.message("No user yet",
                           "Add at least one user before continuing.")
                continue
            return True
        # Existing user: password / advanced / delete.
        sub = ui.menu(
            "User " + cfg.users[choice]["name"],
            "What do you want to change?",
            [
                ("Change password", "Set a new password for this account."),
                ("Advanced options",
                 "Home, shell, groups, UID/GID, home permissions."),
                ("Delete this user", "Remove the account from the install."),
                ("Back", "Return to the user list."),
            ])
        if sub == 0:
            password = ui.ask_password("new password for " + cfg.users[choice]["name"])
            if password is not None:
                try:
                    cfg.users[choice]["hash"] = hash_password(password)
                except Exception as exc:
                    ui.message("Hash failed", str(exc))
        elif sub == 1:
            edit_user_advanced(ui, cfg.users[choice])
        elif sub == 2:
            del cfg.users[choice]


def screen_root_password(ui, cfg):
    """Choose how the root password is set.  True = continue."""
    modes = [
        ("same-as-user",
         "Use the first user's password (recommended)",
         "Root gets the same password as %s. Simple and hard to lock yourself out."
         % (cfg.users[0]["name"] if cfg.users else "the first user")),
        ("prompt",
         "Enter a separate root password",
         "Root can have its own password, different from any user."),
        ("hash",
         "Paste a precomputed SHA-512 hash",
         "Advanced: for automated installs. The hash must start with $6$."),
        ("lock",
         "Lock root login",
         "Nobody can log in as root directly. Use the user account and sudo."),
        ("__back__", "[Back to users]", "Return to the account list."),
    ]
    while True:
        choice = ui.menu(
            "Step 3 of 5 - Root password",
            "Root is the administrator account. Choose how it gets its\n"
            "password. Most people should keep the first option.",
            [(m[1], m[2]) for m in modes],
            footer="Up/Down move   Enter select   Esc back")
        if choice is None:
            return False
        mode = modes[choice][0]
        if mode == "__back__":
            return False
        if mode == "same-as-user" and not cfg.users:
            ui.message("No user yet",
                       "Add at least one user first, or choose another root "
                       "option.")
            continue
        cfg.root_mode = mode
        if mode == "same-as-user":
            cfg.root_hash = cfg.users[0]["hash"]
        elif mode == "prompt":
            password = ui.ask_password("root password")
            if password is None:
                continue
            try:
                cfg.root_hash = hash_password(password)
            except Exception as exc:
                ui.message("Hash failed", str(exc))
                continue
        elif mode == "hash":
            value = ui.prompt("Root password hash",
                              "A SHA-512 crypt hash from another system, e.g. "
                              "taken out of /etc/shadow. It must start with $6$.",
                              "Hash")
            if value is None:
                continue
            if not value.startswith("$6$"):
                ui.message("Invalid hash", "The hash must start with $6$.")
                continue
            cfg.root_hash = value.strip()
        else:
            cfg.root_hash = "!"
        return True


def screen_layout(ui, cfg):
    """Partition sizes and boot options.  True = continue."""
    while True:
        data = ui.form(
            "Step 4 of 5 - Disk layout",
            "The disk gets three partitions (BIOS boot, EFI, root) and an\n"
            "optional swap partition. The defaults work on almost any machine.",
            [
                dict(key="efi", label="EFI size (MiB)", value=cfg.efi_size,
                     hint="Used only for UEFI boot. 512 MiB is plenty."),
                dict(key="swap", label="Swap size (MiB)", value=cfg.swap_size,
                     hint="0 = no swap. 512-4096 helps with low RAM; RAM size allows hibernation."),
                dict(key="bios", label="Install BIOS GRUB (yes/no)",
                     value="yes" if cfg.bios_grub else "no",
                     hint="Keep yes on machines that boot in legacy BIOS mode."),
                dict(key="serial", label="Serial debug entry (yes/no)",
                     value="yes" if cfg.serial_entry else "no",
                     hint="Adds an extra GRUB entry that logs to a serial port."),
            ])
        if data is None:
            return False
        efi = data["efi"].strip()
        swap = data["swap"].strip()
        bios = parse_yes_no(data["bios"])
        serial = parse_yes_no(data["serial"])
        if not efi.isdigit() or not swap.isdigit() or bios is None or serial is None:
            ui.message("Invalid layout",
                       "EFI and swap sizes must be whole numbers, and the GRUB "
                       "choices must be yes or no. Nothing was written.")
            continue
        if int(efi) < 32 or int(efi) > 8192:
            ui.message("Implausible EFI size",
                       "Choose between 32 and 8192 MiB. 512 MiB is the normal "
                       "value.")
            continue
        if int(swap) > 0 and not shutil.which("mkswap"):
            ui.message("Swap is not available",
                       "This live system has no 'mkswap' command, so a swap "
                       "partition cannot be created. Set swap to 0, or install "
                       "the swap tools first.")
            continue
        cfg.efi_size, cfg.swap_size = efi, swap
        cfg.bios_grub, cfg.serial_entry = bios, serial
        return True


def screen_summary(ui, cfg):
    """Review everything and confirm on the same screen."""
    lines = [
        ("Target disk", cfg.disk + "   (ALL DATA WILL BE ERASED)"),
        ("Hostname", cfg.hostname),
        ("Locale / keymap", cfg.locale + " / " + cfg.keymap),
        ("Timezone", cfg.timezone),
        ("Users", ", ".join(u["name"] for u in cfg.users) or "(none)"),
        ("Root password", {
            "same-as-user": "same as first user",
            "prompt": "separate password",
            "hash": "precomputed hash",
            "lock": "locked",
        }.get(cfg.root_mode, cfg.root_mode)),
        ("EFI partition", cfg.efi_size + " MiB"),
        ("Swap", cfg.swap_size + " MiB" + (" (none)" if cfg.swap_size == "0" else "")),
        ("BIOS GRUB", "yes" if cfg.bios_grub else "no"),
        ("Serial GRUB entry", "yes" if cfg.serial_entry else "no"),
    ]
    answer = []
    notice = ""
    while True:
        top = ui.chrome(
            "Step 5 of 5 - Review and install",
            "Check the values below. Type YES and press Enter to start, or\n"
            "press Esc to go back to the disk layout.",
            "Enter confirm   Esc back")
        y = top + 1
        for label, value in lines:
            ui.put(y, 3, "%-20s" % label, curses.A_BOLD)
            ui.put(y, 25, value)
            y += 1
        y += 1
        ui.put(y, 3, "Type YES to start the installation: ", curses.A_BOLD)
        ui.put(y, 36, "".join(answer) + "_", curses.A_UNDERLINE)
        if notice:
            ui.put(y + 1, 3, notice, curses.A_DIM)
        ui.refresh()
        ch = ui.s.getch()
        if ch == 27:
            return False
        if ch in (10, 13, curses.KEY_ENTER):
            if "".join(answer) == "YES":
                return True
            notice = "That was not YES - nothing was written."
            answer = []
        elif ch in (curses.KEY_BACKSPACE, 127, 8):
            if answer:
                answer.pop()
        elif 32 <= ch <= 126:
            answer.append(chr(ch))


# ---------------------------------------------------------------------------
# Installation with progress

PHASE_RE = re.compile(r"^==>\s*\[(\d+)/(\d+)\]\s*(.*)$")


def install(ui, cfg):
    """Run the backend, showing phases and a progress bar.  True on success."""
    tmpdir = tempfile.mkdtemp(prefix="comrun7-install-")
    conf_path = os.path.join(tmpdir, "install.conf")
    users_path = os.path.join(tmpdir, "users.tsv")
    try:
        write_profile(cfg, conf_path, users_path)
    except Exception as exc:
        ui.message("Configuration error", str(exc))
        return False

    env = os.environ.copy()
    env.update({
        "COMRUN7_INSTALL_CONF": conf_path,
        "COMRUN7_USERS_FILE": users_path,
        "COMRUN7_ADDUSER": ADDUSER,
        "COMRUN7_HASHPW": HASHER,
        "COMRUN7_WRITE_GRUB_CFG": WRITE_GRUB_CFG,
        "COMRUN7_FORCE_DISK": "1",
        "LC_ALL": "C",
    })

    log_fh = None
    try:
        log_fh = open(LOG_FILE, "w", encoding="utf-8", errors="replace")
    except OSError:
        log_fh = None

    try:
        proc = subprocess.Popen(
            [BACKEND, cfg.disk],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            text=True,
            bufsize=1,
        )
    except Exception as exc:
        ui.message("Cannot start the installer", str(exc))
        if log_fh:
            log_fh.close()
        return False

    try:
        proc.stdin.write("YES\n")
        proc.stdin.close()
    except Exception:
        pass

    log_lines = []
    phase = ""
    done = total = 0
    started = time.time()
    while True:
        ready, _, _ = select.select([proc.stdout], [], [], 0.2)
        if ready:
            line = proc.stdout.readline()
            if not line:
                break
            line = line.rstrip()
            if log_fh:
                log_fh.write(line + "\n")
                log_fh.flush()
            match = PHASE_RE.match(line)
            if match:
                done, total = int(match.group(1)), int(match.group(2))
                phase = match.group(3)
            else:
                log_lines.append(line)
                if len(log_lines) > 300:
                    log_lines = log_lines[-300:]
        elif proc.poll() is not None:
            break
        # Redraw.
        ui.chrome("Installing comrun7",
                  "Target: %s" % cfg.disk,
                  "Please wait - do not power off or remove the disk.")
        y = 5
        if total:
            ui.put(y, 3, "Step %d of %d: %s" % (done, total, phase),
                   curses.A_BOLD)
            y += 1
            width = max(10, ui.w - 10)
            filled = int(width * done / max(1, total))
            ui.put(y, 3, "[" + "#" * filled + "-" * (width - filled) + "]")
            y += 2
        else:
            ui.put(y, 3, "Starting...", curses.A_BOLD)
            y += 2
        ui.put(y, 3, "Elapsed: %d s" % int(time.time() - started),
               curses.A_DIM)
        y += 2
        visible = max(1, ui.h - y - 2)
        for line in log_lines[-visible:]:
            ui.put(y, 3, line)
            y += 1
        ui.refresh()

    rc = proc.wait()
    if log_fh:
        log_fh.close()

    if rc == 0:
        top = ui.chrome("Installation finished", "",
                        "Press any key to exit")
        y = top + 1
        y = ui.paragraph(y, "comrun7 has been installed to %s." % cfg.disk)
        y += 1
        ui.put(y, 3, "Next steps:", curses.A_BOLD)
        y += 1
        for step in [
            "1. Remove the LiveCD or USB stick.",
            "2. Reboot the machine.",
            "3. Log in as %s." % (", ".join(u["name"] for u in cfg.users)
                                 or "the user you created"),
            "4. Read the handbook at /usr/share/comrun7/HANDBOOK.txt.",
        ]:
            y = ui.paragraph(y, step)
        ui.refresh()
        ui.s.getch()
        return True

    top = ui.chrome("Installation FAILED", "",
                    "Press any key to exit")
    y = top + 1
    y = ui.paragraph(
        y,
        "The installer stopped with exit status %d. The disk may be "
        "partially written - do not try to boot from it until the problem is "
        "fixed." % rc)
    y += 1
    if log_fh:
        y = ui.paragraph(y, "Full log: " + LOG_FILE, attr=curses.A_DIM)
    y += 1
    for line in log_lines[-max(1, ui.h - y - 2):]:
        ui.put(y, 3, line)
        y += 1
    ui.refresh()
    ui.s.getch()
    return False


# ---------------------------------------------------------------------------
# Main flow

def wizard(ui):
    """Run the whole guided install.  Returns when finished or cancelled."""
    cfg = Config()
    step = 1
    while True:
        if step == 1:
            # Esc on the very first step leaves the installer.
            if not screen_disk(ui, cfg):
                return
            step = 2
        elif step == 2:
            step = 3 if screen_identity(ui, cfg) else 1
        elif step == 3:
            if not screen_users(ui, cfg):
                step = 2
                continue
            # Esc or "[Back to users]" simply stays on this step.
            if screen_root_password(ui, cfg):
                step = 4
        elif step == 4:
            step = 5 if screen_layout(ui, cfg) else 3
        else:
            if screen_summary(ui, cfg):
                install(ui, cfg)
                return
            step = 4


def selftest():
    tmp = tempfile.mkdtemp(prefix="comrun7-install-selftest-")
    cfg = Config()
    cfg.disk = "/dev/vda"
    cfg.hostname = "testhost"
    cfg.users = [{
        "name": "alex", "hash": "$6$test$abcdef", "home": "/home/alex",
        "shell": "/bin/sh", "groups": "wheel,netdev", "gecos": "Alex",
        "uid": "", "gid": "", "create_home": "1", "mode": "0755",
    }]
    cfg.root_hash = cfg.users[0]["hash"]
    conf = os.path.join(tmp, "install.conf")
    users = os.path.join(tmp, "users.tsv")
    write_profile(cfg, conf, users)
    print(conf)
    print(users)
    with open(conf, encoding="utf-8") as fh:
        print(fh.read(), end="")
    with open(users, encoding="utf-8") as fh:
        print(fh.read(), end="")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    missing = [path for path in (BACKEND, HASHER, ADDUSER, WRITE_GRUB_CFG)
               if not os.path.exists(path)]
    if missing:
        print("missing installer helper(s):", file=sys.stderr)
        for path in missing:
            print("  " + path, file=sys.stderr)
        print("Reinstall core/comrun7-installer with upac.", file=sys.stderr)
        sys.exit(1)
    os.environ.setdefault("TERM", "xterm")
    try:
        def start(stdscr):
            curses.curs_set(0)
            stdscr.keypad(True)
            ui = UI(stdscr)
            if curses.LINES < MIN_LINES or curses.COLS < MIN_COLS:
                ui.message("Terminal too small",
                           "This installer needs at least %dx%d characters. "
                           "Resize the terminal or use install-to-disk.sh."
                           % (MIN_COLS, MIN_LINES))
                return
            if screen_welcome(ui):
                wizard(ui)
        curses.wrapper(start)
    except KeyboardInterrupt:
        sys.exit(130)
