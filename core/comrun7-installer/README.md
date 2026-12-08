# comrun7 installer (gitupacrep package)

The comrun7 installer is intentionally **not installed into the LiveCD image**.
It is a package in the `gitupacrep` repository. There are three supported ways
to put comrun7 on a disk:

1. **Guided** - boot the LiveCD, install `core/comrun7-installer` with upac,
   and run `comrun7-install`. A friendly curses wizard asks for the disk,
   the system identity, user accounts, the root password mode and the disk
   layout, shows a summary, and then calls `install-to-disk.sh`.
2. **Scripted** - call `install-to-disk.sh` directly with an install profile
   for unattended installs.
3. **Manual** - run `install-manual.sh` from the LiveCD (already shipped in
   the image) for a self-contained, question-driven install without the TUI,
   or do the partitioning, copy, identity, user, and GRUB steps yourself.

The selected disk is erased. Nothing is written until you type `YES` on the
confirmation screen.

## Contents

| File | Purpose |
| --- | --- |
| `comrun7-install.py` | Guided curses front end (archinstall-style) |
| `install-to-disk.sh` | Safe backend: GPT, ext4, copy, users, GRUB |
| `comrun7-adduser.sh` | Add users to a target root without shadow-utils |
| `hashpw.c` | Source for the SHA-512 password hash helper |
| `write_grub_cfg.sh` | Kernel-profile-driven GRUB config generator |
| `install.conf.example` | Example non-interactive install profile |
| `build.sh` | Compiles the hash helper and checks the runtime |

## Get the installer from a booted LiveCD

The LiveCD already has Python 3 with `curses`, a compiler, and the disk/GRUB
tools, but it does not carry these scripts or the hash helper. Clone this
repository and run the TUI directly from the checkout:

```sh
git clone --depth 1 https://github.com/UTMSit/gitupacrep /tmp/gitupacrep
cd /tmp/gitupacrep/core/comrun7-installer
sh build.sh
python3 comrun7-install.py
```

`upac -u` refreshes the package database from the same repository. The package
can also be installed directly with `upac ogr:core/comrun7-installer`; its
recipe keeps `DEPENDS` empty because Python 3 and the compiler are already in
the LiveCD. If the LiveCD has no network, copy the `core/comrun7-installer`
directory onto other media, mount it in the live system, and run `sh build.sh`
there.

## 1. Scripted install (recommended)

```sh
python3 comrun7-install.py
```

The wizard is deliberately plain-language:

- every screen has a title, a short explanation and a step number
- every field has a hint line and a working default
- the target disk list shows size, model and a USB/removable warning
- users are added with just username, full name (optional) and password;
  home, shell, groups, UID/GID and permissions live under "Advanced options"
- the root password screen explains each choice in one sentence
- disk layout values are validated (EFI 32-8192 MiB, numeric sizes, swap
  needs mkswap) before anything is written
- the review screen shows all values and the `YES` prompt together
- the install screen shows "Step N of M", a progress bar and the log tail;
  the full log is written to `/tmp/comrun7-install.log`
- the finish screen lists the next steps (remove media, reboot, log in,
  read the handbook)

Keyboard: arrows or `j`/`k` move, Enter selects, Tab moves between fields,
Esc goes back, Ctrl-U clears a field.

Passwords are piped into the local `comrun7-hashpw` helper and only SHA-512
hashes are written to the generated temporary profile. No plaintext password
is placed on a command line.

### Non-interactive script

For automation, edit `install.conf.example` and call the backend directly:

```sh
cp /usr/share/comrun7-installer/install.conf.example install.conf
# edit install.conf: hostname, users, hashes, layout
COMRUN7_INSTALL_CONF=$PWD/install.conf COMRUN7_FORCE_DISK=1 \
    /usr/share/comrun7-installer/install-to-disk.sh /dev/sda
```

The backend refuses a non-removable disk unless `COMRUN7_FORCE_DISK=1` is set.
`INSTALL_SERIAL_ENTRY=0` keeps a single normal GRUB entry; set it to `1` if
you also want the serial console entry.

### Secure Boot

The UEFI boot chain is signed: shim (Microsoft-signed) -> GRUB -> kernel,
with GRUB and the kernel signed by the comrun7 key. The installer copies the
pre-signed payloads from `/usr/share/comrun7/secureboot/` to the EFI system
partition and never signs anything on the target.

On a machine with Secure Boot enabled, the first boot opens MokManager:
enroll `EFI/BOOT/comrun7.cer` from the ESP once, then reboot. The certificate
is also installed as `/etc/comrun7/secureboot/comrun7-db.cer`. See the comrun7
handbook, chapter 14.4, for details.

### Console login on the installed system

The LiveCD console is a root shell. The installer replaces that shell service
on the target with a getty:

    [service:getty]
    exec=/sbin/agetty tty1 38400 linux

plus a `utmp` oneshot and, when `INSTALL_SERIAL_ENTRY=1`, a second getty on
`ttyS0`. The installed system therefore boots to a normal login prompt.
Accounts log in with the password chosen in the installer; `sudo` is granted
to `wheel`. `login` and `su` come from util-linux with Linux-PAM (sfc does not
implement them yet).

## 2. Fully manual install

The same steps the backend performs are wrapped in one script:

```sh
install-manual.sh /dev/sda
```

From a booted LiveCD the script is at `/usr/share/comrun7/install-manual.sh`
(and `/root/install-manual.sh`); in the comrun7 source tree it is
`livecd/install-manual.sh`. Run it as root and answer the final `YES`
confirmation.

The following sections show the individual steps; they mirror what the script
does.

### Partition and format

```sh
DEV=/dev/sda
ROOT=/mnt/comrun7
lsblk -o NAME,SIZE,TYPE,MODEL

# Unmount anything already mounted from this disk.
for p in "${DEV}1" "${DEV}2" "${DEV}3" "${DEV}p1" "${DEV}p2" "${DEV}p3"; do
    mp=$(findmnt -rn -S "$p" -o TARGET 2>/dev/null || true)
    [ -z "$mp" ] || umount "$mp"
done

wipefs -a "$DEV"
sgdisk -Z "$DEV"
sgdisk -n 1:0:+1M    -t 1:ef02 -c 1:COMRUN7-BIOS "$DEV"
sgdisk -n 2:0:+512M  -t 2:ef00 -c 2:COMRUN7-EFI  "$DEV"
sgdisk -n 3:0:0      -t 3:8300 -c 3:COMRUN7-ROOT "$DEV"
partprobe "$DEV"
sleep 1

mkfs.vfat -F32 -n COMRUN7-EFI "${DEV}1"
mkfs.ext4 -F -L COMRUN7-ROOT "${DEV}3"
mount "${DEV}3" "$ROOT"
mkdir -p "$ROOT/boot/efi"
mount "${DEV}2" "$ROOT/boot/efi"
```

For NVMe devices use `${DEV}p1`, `${DEV}p2`, `${DEV}p3` instead.

### Copy the live root

```sh
cd /
tar --exclude=./proc --exclude=./sys --exclude=./dev --exclude=./run \
    --exclude=./mnt --exclude=./boot/efi --exclude=./.old_root \
    --exclude=./home \
    -cf - . | (cd "$ROOT" && tar -xf -)
```

`./home` is excluded on purpose: users are created explicitly below.

### Set identity

```sh
HOST=comrun7
printf '%s\n' "$HOST" > "$ROOT/etc/hostname"
cat > "$ROOT/etc/hosts" <<EOF
127.0.0.1   localhost localhost.localdomain $HOST
::1         localhost ip6-localhost ip6-loopback $HOST
127.0.1.1   $HOST
EOF
printf 'LANG=C.UTF-8\n' > "$ROOT/etc/locale.conf"
printf 'KEYMAP=us\n' > "$ROOT/etc/vconsole.conf"
ln -sfn ../usr/share/zoneinfo/UTC "$ROOT/etc/localtime"
```

Use another timezone by linking to the matching file under
`/usr/share/zoneinfo`.

### Create users and set the root password

If the package is installed, use its helpers directly:

```sh
B=/usr/share/comrun7-installer

printf 'Password for alex: ' >&2
stty -echo
IFS= read -r PW
stty echo
printf '\n' >&2
HASH=$(printf '%s\n' "$PW" | "$B/comrun7-hashpw")

"$B/comrun7-adduser.sh" -D "$ROOT" -c 'Alex' -h /home/alex -s /bin/sh \
    -G wheel,netdev -p "$HASH" alex

# Use the same hash for root, or generate another one with comrun7-hashpw.
awk -F: -v h="$HASH" 'BEGIN { OFS = ":" } $1 == "root" { $2 = h } { print }' \
    "$ROOT/etc/shadow" > "$ROOT/etc/shadow.new"
mv "$ROOT/etc/shadow.new" "$ROOT/etc/shadow"
chmod 0600 "$ROOT/etc/shadow"
```

To lock root instead, set its shadow password field to `!`.

### Install boot files and GRUB

```sh
SRC=/run/initramfs/cdrom/boot
[ -f "$SRC/vmlinuz" ] || SRC=/boot

mkdir -p "$ROOT/boot" "$ROOT/boot/efi/boot" "$ROOT/boot/efi/grub"
cp "$SRC/vmlinuz" "$ROOT/boot/vmlinuz"
cp "$ROOT/boot/vmlinuz" "$ROOT/boot/efi/boot/vmlinuz"

# The active Linux kernel profile needs an initrd.
. "$ROOT/etc/comrun7/kernel.conf"
if [ "${KERNEL_NEEDS_INITRD:-1}" = "1" ]; then
    cp "$SRC/initrd.gz" "$ROOT/boot/initrd.gz"
    cp "$ROOT/boot/initrd.gz" "$ROOT/boot/efi/boot/initrd.gz"
fi

ROOT_UUID=$(blkid -s UUID -o value "${DEV}3")
cat > "$ROOT/etc/fstab" <<EOF
UUID=$ROOT_UUID / ext4 defaults,noatime 0 1
tmpfs /tmp tmpfs defaults,nosuid,nodev 0 0
EOF

COMRUN7_SERIAL_ENTRY=0 "$B/write_grub_cfg.sh" \
    "$ROOT/boot/grub/grub.cfg" \
    "UUID=$ROOT_UUID" \
    "$ROOT/etc/comrun7/kernel.conf" \
    /boot/vmlinuz /boot/initrd.gz \
    --fs-uuid "$ROOT_UUID" ext4

grub-install --target=x86_64-efi --recheck \
    --efi-directory="$ROOT/boot/efi" \
    --boot-directory="$ROOT/boot/efi" --removable
cp "$ROOT/boot/grub/grub.cfg" "$ROOT/boot/efi/grub/grub.cfg"
cp "$ROOT/boot/grub/grub.cfg" "$ROOT/boot/efi/boot/grub/grub.cfg"

grub-install --target=i386-pc --recheck \
    --boot-directory="$ROOT/boot" "$DEV"

sync
umount "$ROOT/boot/efi"
umount "$ROOT"
```

Reboot, remove the live media, and boot the new system. The kernel and
filesystem are selected by the profiles in `/etc/comrun7/kernel.conf` and
`/etc/comrun7/rootfs.conf`; `%ROOTID%` and `%ROOTFSTYPE%` are expanded by
`write_grub_cfg.sh`.

## Testing safely

Use QEMU with a qcow2 image when testing. Never point these commands at a
production disk. The repository installer is not part of the ISO, so a stale
LiveCD cannot silently run an outdated installer.
