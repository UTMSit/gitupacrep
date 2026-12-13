#!/bin/sh
# Install comrun7 onto a disk from a booted LiveCD.
# Usage: ./install-to-disk.sh /dev/sdX
#
# This file comes from the gitupacrep core/comrun7-installer package, not from
# the LiveCD image.  Helpers are found next to this script.
#
# The target disk is erased and repartitioned as:
#   1) 1 MiB BIOS boot partition
#   2) 512 MiB EFI system partition
#   3) remaining space, ext4 root filesystem
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

# Clear, parseable progress output.  The guided installer shows the "==>"
# phase lines as a step counter and a progress bar, and people running this
# script by hand can follow the same messages.
PHASE_TOTAL=6
say() {
    printf '==> %s\n' "$*"
}
phase() {
    printf '==> [%s/%s] %s\n' "$1" "$PHASE_TOTAL" "$3"
}
fail() {
    printf '\nERROR: %s\n' "$*" >&2
    exit 1
}

# Some helper scripts inherited from the build environment expect this to be
# set.  In a booted LiveCD the current root is the install source.
COMRUN7_ROOT="${COMRUN7_ROOT:-/}"
export COMRUN7_ROOT

DEV="${1:-}"

if [ "$(id -u)" != "0" ]; then
    fail "This installer must run as root. Re-run it with: sudo $0 /dev/sdX"
fi

case "$DEV" in
    /dev/sd?|/dev/hd?|/dev/vd?|/dev/nvme?n?) ;;
    *)
        echo "Usage: $0 /dev/sdX" >&2
        echo >&2
        echo "Pick a whole disk, not a partition: /dev/sda, not /dev/sda1." >&2
        echo >&2
        echo "Available disks:" >&2
        lsblk -o NAME,SIZE,TYPE,MODEL >&2 || true
        exit 2
        ;;
esac

[ -b "$DEV" ] || fail "$DEV is not a block device. Run 'lsblk' to see the disks."

for tool in sgdisk partprobe mkfs.ext4 mkfs.vfat mount umount tar awk grep sed; do
    command -v "$tool" >/dev/null 2>&1 || \
        fail "The installer needs '$tool' but it is not available. Install it and run the installer again."
done

REMOVABLE="$(lsblk -no RM "$DEV" 2>/dev/null | head -n 1 | tr -d '[:space:]' || true)"
if [ "$REMOVABLE" != "1" ] && [ "${COMRUN7_FORCE_DISK:-0}" != "1" ]; then
    cat >&2 <<EOF
Refusing to install to $DEV because it is not a removable disk.
This guard exists so a wrong device name cannot erase your real disk.
If $DEV is really the intended install disk, re-run with:

    COMRUN7_FORCE_DISK=1 $0 $DEV
EOF
    exit 2
fi

# Kernel image name / initrd need come from the live system's kernel
# profile: Linux uses vmlinuz+initrd.gz, UTMS7 uses kernel.bin and
# needs no initrd.
KERNEL_IMAGE_NAME="vmlinuz"
KERNEL_NEEDS_INITRD=1
if [ -f /etc/comrun7/kernel.conf ]; then
    # shellcheck disable=SC1090
    . /etc/comrun7/kernel.conf
fi
KERNEL_IMAGE_NAME="${KERNEL_IMAGE_NAME:-vmlinuz}"
KERNEL_NEEDS_INITRD="${KERNEL_NEEDS_INITRD:-1}"

SRC_BOOT=""
for dir in /run/initramfs/cdrom/boot /boot; do
    if [ -f "$dir/$KERNEL_IMAGE_NAME" ] && { [ "$KERNEL_NEEDS_INITRD" != "1" ] || [ -f "$dir/initrd.gz" ]; }; then
        SRC_BOOT="$dir"
        break
    fi
done
[ -n "$SRC_BOOT" ] || fail "Cannot find the kernel ($KERNEL_IMAGE_NAME) on the live media. Boot the LiveCD again and retry."

ROOTFS_PROFILE=/etc/comrun7/rootfs.conf
if [ -f "$ROOTFS_PROFILE" ]; then
    # shellcheck disable=SC1090
    . "$ROOTFS_PROFILE"
fi
FS_NAME="${FS_NAME:-ext4}"
FS_LABEL="${FS_LABEL:-COMRUN7-ROOT}"
FS_GPT_CODE="${FS_GPT_CODE:-8300}"
MKFS_CMD="${MKFS_CMD:-mkfs.ext4 -F -L $FS_LABEL %PART%}"
ROOT_MOUNTOPTS="${ROOT_MOUNTOPTS:-defaults,noatime}"
ROOT_ID_KIND="${ROOT_ID_KIND:-UUID}"

# Installer profile: hostname, users, locale, home layout, etc. Environment
# variables always win over the selected profile.  The LiveCD no longer ships
# an installer profile; the package example is used when nothing is set.
if [ -n "${COMRUN7_INSTALL_CONF:-}" ]; then
    INSTALL_CONF="$COMRUN7_INSTALL_CONF"
elif [ -f /etc/comrun7/install.conf ]; then
    INSTALL_CONF=/etc/comrun7/install.conf
else
    INSTALL_CONF="$SCRIPT_DIR/install.conf.example"
fi
if [ -f "$INSTALL_CONF" ]; then
    # The profile supplies defaults, but variables already in the environment
    # must win. Save exported values before sourcing it, then restore them.
    # Use a here-doc because /tmp is read-only on the live image.
    SAVED_ENV="$(env 2>/dev/null || true)"
    # shellcheck disable=SC1090
    . "$INSTALL_CONF"
    while IFS= read -r _envline; do
        case "$_envline" in
            INSTALL_*=*|COMRUN7_*=*) export "$_envline" ;;
        esac
    done <<EOF
$SAVED_ENV
EOF
fi
INSTALL_HOSTNAME="${INSTALL_HOSTNAME:-comrun7}"
INSTALL_TIMEZONE="${INSTALL_TIMEZONE:-UTC}"
INSTALL_KEYMAP="${INSTALL_KEYMAP:-us}"
INSTALL_LOCALE="${INSTALL_LOCALE:-C.UTF-8}"
INSTALL_USER_NAME="${INSTALL_USER_NAME-}"
INSTALL_USER_GECOS="${INSTALL_USER_GECOS-$INSTALL_USER_NAME}"
INSTALL_USER_HOME="${INSTALL_USER_HOME-/home/$INSTALL_USER_NAME}"
INSTALL_USER_SHELL="${INSTALL_USER_SHELL-/bin/sh}"
INSTALL_USER_GROUPS="${INSTALL_USER_GROUPS-wheel netdev}"
INSTALL_CREATE_HOME="${INSTALL_CREATE_HOME-1}"
INSTALL_HOME_MODE="${INSTALL_HOME_MODE-0755}"
INSTALL_ROOT_PASSWORD_MODE="${INSTALL_ROOT_PASSWORD_MODE-same-as-user}"
INSTALL_ROOT_PASSWORD_HASH="${INSTALL_ROOT_PASSWORD_HASH-}"
INSTALL_ROOT_PASSWORD="${INSTALL_ROOT_PASSWORD-}"
INSTALL_USER_PASSWORD_HASH="${INSTALL_USER_PASSWORD_HASH-}"
INSTALL_USER_PASSWORD="${INSTALL_USER_PASSWORD-}"
INSTALL_USER_UID="${INSTALL_USER_UID-}"
INSTALL_USER_GID="${INSTALL_USER_GID-}"
INSTALL_EFI_SIZE_MB="${INSTALL_EFI_SIZE_MB:-512}"
INSTALL_SWAP_SIZE_MB="${INSTALL_SWAP_SIZE_MB:-0}"
INSTALL_BIOS_GRUB="${INSTALL_BIOS_GRUB:-1}"
INSTALL_SERIAL_ENTRY="${INSTALL_SERIAL_ENTRY:-0}"

case "$INSTALL_EFI_SIZE_MB" in
    *[!0-9]*|'') fail "The EFI partition size must be a whole number of MiB (got '$INSTALL_EFI_SIZE_MB')." ;;
esac
case "$INSTALL_SWAP_SIZE_MB" in
    *[!0-9]*|'') fail "The swap size must be a whole number of MiB (got '$INSTALL_SWAP_SIZE_MB')." ;;
esac
if [ "$INSTALL_SWAP_SIZE_MB" -gt 0 ] && ! command -v mkswap >/dev/null 2>&1; then
    fail "Swap was requested, but 'mkswap' is not available on this live system. Re-run with swap 0, or install the swap tools first."
fi

DISK_INFO="$(lsblk -dn -o SIZE,MODEL "$DEV" 2>/dev/null | sed 's/  */ /g' || true)"
USER_LIST="$INSTALL_USER_NAME"
if [ -n "${COMRUN7_USERS_FILE:-}" ] && [ -f "${COMRUN7_USERS_FILE}" ]; then
    USER_LIST="$(cut -d'|' -f1 "$COMRUN7_USERS_FILE" | tr '\n' ' ')"
fi
cat <<EOF

About to install comrun7
------------------------
  Target disk : $DEV  $DISK_INFO
  Root        : $FS_NAME
  EFI         : ${INSTALL_EFI_SIZE_MB} MiB
  Swap        : ${INSTALL_SWAP_SIZE_MB} MiB$([ "$INSTALL_SWAP_SIZE_MB" = 0 ] && echo ' (none)')
  BIOS GRUB   : $([ "$INSTALL_BIOS_GRUB" = 1 ] && echo yes || echo no)
  Hostname    : $INSTALL_HOSTNAME
  Timezone    : $INSTALL_TIMEZONE
  Users       : ${USER_LIST:-none}

EVERYTHING on $DEV will be erased: partitions, files and other systems.

EOF
# The target is mounted below /mnt/comrun7. If something else is mounted on
# /mnt (a CD, another disk), the install would fail after erasing the disk.
if [ ! -w /mnt ]; then
    fail "/mnt is not writable. Is another filesystem mounted there? Unmount it and run the installer again."
fi

printf 'Type YES to continue, or anything else to cancel: '
read -r ANSWER
[ "$ANSWER" = "YES" ] || { echo "Cancelled. Nothing was written."; exit 0; }

case "$DEV" in
    /dev/nvme?n?) PARTS="${DEV}p1 ${DEV}p2 ${DEV}p3 ${DEV}p4" ;;
    *)            PARTS="${DEV}1 ${DEV}2 ${DEV}3 ${DEV}p1 ${DEV}p2 ${DEV}p3 ${DEV}p4" ;;
esac

for part in $PARTS; do
    mountpoint="$(findmnt -rn -S "$part" -o TARGET 2>/dev/null || true)"
    [ -n "$mountpoint" ] && umount "$mountpoint" 2>/dev/null || true
done

phase 1 $PHASE_TOTAL "Preparing $DEV: unmounting old partitions and writing a new partition table"
wipefs -a "$DEV" 2>/dev/null || true
sgdisk -Z "$DEV"
sgdisk -n 1:0:+1M -t 1:ef02 -c 1:COMRUN7-BIOS "$DEV"
sgdisk -n 2:0:+${INSTALL_EFI_SIZE_MB}M -t 2:ef00 -c 2:COMRUN7-EFI "$DEV"
sgdisk -n 3:0:0 -t 3:$FS_GPT_CODE -c 3:$FS_LABEL "$DEV"
if [ "$INSTALL_SWAP_SIZE_MB" -gt 0 ]; then
    sgdisk -n 4:0:+${INSTALL_SWAP_SIZE_MB}M -t 4:8200 -c 4:COMRUN7-SWAP "$DEV"
fi
partprobe "$DEV" 2>/dev/null || true
sleep 1

case "$DEV" in
    /dev/nvme?n?) P1="${DEV}p1"; P2="${DEV}p2"; P3="${DEV}p3"; P4="${DEV}p4" ;;
    *)            P1="${DEV}1"; P2="${DEV}2"; P3="${DEV}3"; P4="${DEV}4" ;;
esac

phase 2 $PHASE_TOTAL "Formatting the EFI and root filesystems"
mkfs.vfat -F32 -n COMRUN7-EFI "$P2"
FORMAT_CMD=$(printf '%s\n' "$MKFS_CMD" | sed "s|%PART%|$P3|g")
$FORMAT_CMD
if [ "$INSTALL_SWAP_SIZE_MB" -gt 0 ]; then
    mkswap -L COMRUN7-SWAP "$P4"
fi

mkdir -p /mnt/comrun7
mount "$P3" /mnt/comrun7
# Create the EFI mount point on the newly mounted root; creating it before
# mounting P3 would hide it under the root mount.
mkdir -p /mnt/comrun7/boot/efi
mount "$P2" /mnt/comrun7/boot/efi

# Copy the writable view of the live root, excluding virtual and live-only
# mount points. The chroot below is the installed root, not the live overlay.
phase 3 $PHASE_TOTAL "Copying the live system to $DEV (this can take several minutes)"
cd /
tar --exclude=./proc --exclude=./sys --exclude=./dev --exclude=./run \
    --exclude=./mnt --exclude=./boot/efi --exclude=./.old_root \
    --exclude=./home \
    -cf - . | (cd /mnt/comrun7 && tar -xf -)

phase 4 $PHASE_TOTAL "Configuring the system: name, users and passwords"
# --- System identity and user configuration -------------------------------
TARGET=/mnt/comrun7
mkdir -p "$TARGET/etc" "$TARGET/home"

printf '%s\n' "$INSTALL_HOSTNAME" > "$TARGET/etc/hostname"
cat > "$TARGET/etc/hosts" <<EOF
127.0.0.1   localhost localhost.localdomain $INSTALL_HOSTNAME
::1         localhost ip6-localhost ip6-loopback $INSTALL_HOSTNAME
127.0.1.1   $INSTALL_HOSTNAME
EOF
cat > "$TARGET/etc/locale.conf" <<EOF
LANG=$INSTALL_LOCALE
EOF
cat > "$TARGET/etc/vconsole.conf" <<EOF
KEYMAP=$INSTALL_KEYMAP
EOF

if [ "$INSTALL_TIMEZONE" = "UTC" ]; then
    rm -f "$TARGET/etc/localtime"
elif [ -e "$TARGET/usr/share/zoneinfo/$INSTALL_TIMEZONE" ]; then
    ln -sfn "../usr/share/zoneinfo/$INSTALL_TIMEZONE" "$TARGET/etc/localtime"
else
    echo "NOTE: timezone $INSTALL_TIMEZONE does not exist on this system; UTC will be used." >&2
fi

# Password helpers. Plaintext never appears in the process list; the helper
# reads it from a pipe.
read_password() {
    label="$1"
    if [ -t 0 ] && command -v stty >/dev/null 2>&1; then
        printf '%s: ' "$label" >&2
        stty -echo
        trap 'stty echo 2>/dev/null || true' INT TERM
        IFS= read -r PASSWORD_RESULT
        stty echo
        trap - INT TERM
        printf '\n' >&2
    else
        printf '%s: ' "$label" >&2
        IFS= read -r PASSWORD_RESULT
    fi
}

ask_password() {
    label="$1"
    while :; do
        read_password "$label" || return 1
        first="$PASSWORD_RESULT"
        read_password "Confirm $label" || return 1
        [ "$first" = "$PASSWORD_RESULT" ] && break
        echo "Passwords do not match; try again." >&2
    done
    PASSWORD_RESULT="$first"
}

hash_password() {
    printf '%s\n' "$1" | "$HASHPW"
}

TODAY=$(( $(date +%s) / 86400 ))

set_shadow_hash() {
    shadow_file="$1"
    user="$2"
    hash="$3"
    [ -f "$shadow_file" ] || printf 'root:!:%s:0:99999:7:::\n' "$TODAY" > "$shadow_file"
    if grep -q "^$user:" "$shadow_file"; then
        awk -F: -v u="$user" -v h="$hash" -v d="$TODAY" 'BEGIN { OFS = ":" }
            $1 == u { $2 = h; $3 = d }
            { print }' "$shadow_file" > "$shadow_file.new"
    else
        cat "$shadow_file" > "$shadow_file.new"
        printf '%s:%s:%s:0:99999:7:::\n' "$user" "$hash" "$TODAY" >> "$shadow_file.new"
    fi
    mv "$shadow_file.new" "$shadow_file"
    chmod 0600 "$shadow_file" 2>/dev/null || true
}

USERS_FILE="${COMRUN7_USERS_FILE:-}"
ADDUSER="${COMRUN7_ADDUSER:-$SCRIPT_DIR/comrun7-adduser.sh}"
HASHPW="${COMRUN7_HASHPW:-$SCRIPT_DIR/comrun7-hashpw}"
WRITE_GRUB_CFG="${COMRUN7_WRITE_GRUB_CFG:-$SCRIPT_DIR/write_grub_cfg.sh}"
USER_HASH=""

[ -x "$ADDUSER" ] || fail "The user-creation helper is missing: $ADDUSER. Reinstall core/comrun7-installer with upac."
[ -x "$HASHPW" ] || fail "The password helper is missing: $HASHPW. Reinstall core/comrun7-installer with upac."
[ -r "$WRITE_GRUB_CFG" ] || fail "The GRUB configuration helper is missing: $WRITE_GRUB_CFG. Reinstall core/comrun7-installer with upac."

# Additional users can be supplied by the graphical installer as lines of:
# name|hash|home|shell|groups|gecos|uid|gid|create_home|mode
# The GUI leaves INSTALL_USER_NAME empty so users are created here only.
if [ -n "$USERS_FILE" ] && [ -f "$USERS_FILE" ]; then
    first_hash=""
    # Parse with cut, not IFS='|' read: sfsh's read collapses empty fields
    # (uid/gid are often empty), which shifted every later field.
    while IFS= read -r u_line; do
        case "$u_line" in ''|'#'*) continue ;; esac
        u_name=$(printf '%s\n' "$u_line" | cut -d'|' -f1)
        u_hash=$(printf '%s\n' "$u_line" | cut -d'|' -f2)
        u_home=$(printf '%s\n' "$u_line" | cut -d'|' -f3)
        u_shell=$(printf '%s\n' "$u_line" | cut -d'|' -f4)
        u_groups=$(printf '%s\n' "$u_line" | cut -d'|' -f5)
        u_gecos=$(printf '%s\n' "$u_line" | cut -d'|' -f6)
        u_uid=$(printf '%s\n' "$u_line" | cut -d'|' -f7)
        u_gid=$(printf '%s\n' "$u_line" | cut -d'|' -f8)
        u_create_home=$(printf '%s\n' "$u_line" | cut -d'|' -f9)
        u_mode=$(printf '%s\n' "$u_line" | cut -d'|' -f10)
        [ -n "$u_name" ] || continue
        [ -n "$first_hash" ] || first_hash="$u_hash"
        set --
        set -- "$@" -D "$TARGET" -c "$u_gecos" -h "$u_home" -s "$u_shell"
        set -- "$@" -G "$u_groups" -p "$u_hash"
        [ -n "$u_uid" ] && set -- "$@" -u "$u_uid"
        [ -n "$u_gid" ] && set -- "$@" -g "$u_gid"
        [ "$u_create_home" = "1" ] || set -- "$@" -H
        [ -n "$u_mode" ] && set -- "$@" -m "$u_mode"
        "$ADDUSER" "$@" "$u_name"
    done < "$USERS_FILE"
    USER_HASH="$first_hash"
fi

if [ -n "$INSTALL_USER_NAME" ]; then
    if [ -n "$INSTALL_USER_PASSWORD_HASH" ]; then
        USER_HASH="$INSTALL_USER_PASSWORD_HASH"
    elif [ -n "$INSTALL_USER_PASSWORD" ]; then
        USER_HASH=$(hash_password "$INSTALL_USER_PASSWORD")
    else
        ask_password "Password for $INSTALL_USER_NAME" || exit 1
        USER_HASH=$(hash_password "$PASSWORD_RESULT")
    fi

    set --
    set -- "$@" -D "$TARGET" -c "$INSTALL_USER_GECOS" -h "$INSTALL_USER_HOME"
    set -- "$@" -s "$INSTALL_USER_SHELL" -G "$INSTALL_USER_GROUPS"
    set -- "$@" -p "$USER_HASH"
    [ -n "$INSTALL_USER_UID" ] && set -- "$@" -u "$INSTALL_USER_UID"
    [ -n "$INSTALL_USER_GID" ] && set -- "$@" -g "$INSTALL_USER_GID"
    [ "$INSTALL_CREATE_HOME" = "1" ] || set -- "$@" -H
    set -- "$@" -m "$INSTALL_HOME_MODE"
    "$ADDUSER" "$@" "$INSTALL_USER_NAME"
fi

case "$INSTALL_ROOT_PASSWORD_MODE" in
    lock)
        set_shadow_hash "$TARGET/etc/shadow" root '!'
        ;;
    hash)
        [ -n "$INSTALL_ROOT_PASSWORD_HASH" ] || fail "The root password mode is \"hash\" but no hash was provided."
        set_shadow_hash "$TARGET/etc/shadow" root "$INSTALL_ROOT_PASSWORD_HASH"
        ;;
    prompt)
        ask_password "Root password" || exit 1
        set_shadow_hash "$TARGET/etc/shadow" root "$(hash_password "$PASSWORD_RESULT")"
        ;;
    same-as-user)
        [ -n "$USER_HASH" ] || fail "Root should reuse the first user password, but no user password was set. Add a user or choose another root mode."
        set_shadow_hash "$TARGET/etc/shadow" root "$USER_HASH"
        ;;
    *)
        fail "Unknown root password mode: $INSTALL_ROOT_PASSWORD_MODE (expected lock, hash, prompt or same-as-user)."
        ;;
esac

# The LiveCD console is a root shell; the installed system gets a real login
# prompt instead. The shell service is replaced here on the target only.
SERVICES="$TARGET/etc/crinit/services.conf"
if [ -f "$SERVICES" ]; then
    awk '
        /^\[service:shell\]/ { skip = 1; next }
        /^\[service:/ { skip = 0 }
        skip != 1 { print }
    ' "$SERVICES" > "$SERVICES.new"
    cat >> "$SERVICES.new" <<'CRINIT_GETTY'

[service:utmp]
exec=/bin/touch /run/utmp /var/log/wtmp
oneshot=yes
after=dbus

[service:getty]
exec=/sbin/agetty tty1 38400 linux
restart=always
after=utmp
CRINIT_GETTY
    if [ "$INSTALL_SERIAL_ENTRY" = "1" ]; then
        cat >> "$SERVICES.new" <<'CRINIT_SERIAL'

[service:getty-serial]
exec=/sbin/agetty -L ttyS0 115200 vt100
restart=always
after=utmp
CRINIT_SERIAL
    fi
    mv "$SERVICES.new" "$SERVICES"
fi

GRUB_CFG=/mnt/comrun7/boot/grub/grub.cfg
KERNEL_PROFILE=/mnt/comrun7/etc/comrun7/kernel.conf
if [ -f "$KERNEL_PROFILE" ]; then
    # shellcheck disable=SC1090
    . "$KERNEL_PROFILE"
fi
KERNEL_NEEDS_INITRD="${KERNEL_NEEDS_INITRD:-1}"
KERNEL_IMAGE_NAME="${KERNEL_IMAGE_NAME:-vmlinuz}"

mkdir -p /mnt/comrun7/boot /mnt/comrun7/boot/efi/boot
cp "$SRC_BOOT/$KERNEL_IMAGE_NAME" "/mnt/comrun7/boot/$KERNEL_IMAGE_NAME"
cp "/mnt/comrun7/boot/$KERNEL_IMAGE_NAME" "/mnt/comrun7/boot/efi/boot/$KERNEL_IMAGE_NAME"
if [ -f "$SRC_BOOT/$KERNEL_IMAGE_NAME.sig" ]; then
    cp "$SRC_BOOT/$KERNEL_IMAGE_NAME.sig" "/mnt/comrun7/boot/$KERNEL_IMAGE_NAME.sig"
    cp "/mnt/comrun7/boot/$KERNEL_IMAGE_NAME.sig" "/mnt/comrun7/boot/efi/boot/$KERNEL_IMAGE_NAME.sig"
fi
if [ "$KERNEL_NEEDS_INITRD" = "1" ]; then
    [ -f "$SRC_BOOT/initrd.gz" ] || fail "The kernel needs an initrd but initrd.gz is missing on the live media."
    cp "$SRC_BOOT/initrd.gz" /mnt/comrun7/boot/initrd.gz
    cp /mnt/comrun7/boot/initrd.gz /mnt/comrun7/boot/efi/boot/initrd.gz
fi
for MODDIR in "$SRC_BOOT/modules" "$(dirname "$SRC_BOOT")/modules"; do
    if [ -d "$MODDIR" ]; then
        rm -rf /mnt/comrun7/boot/modules
        cp -a "$MODDIR" /mnt/comrun7/boot/modules
        break
    fi
done

ROOT_UUID="$(blkid -s UUID -o value "$P3" 2>/dev/null || true)"
case "$ROOT_ID_KIND" in
    UUID)
        [ -n "$ROOT_UUID" ] || fail "Cannot read the UUID of the new root filesystem $P3."
        ROOT_ID="UUID=$ROOT_UUID"
        ROOT_FSTAB="UUID=$ROOT_UUID"
        SEARCH_OPT="--fs-uuid"
        SEARCH_VALUE="$ROOT_UUID"
        ;;
    LABEL)
        [ -n "$FS_LABEL" ] || fail "The root filesystem profile has no FS_LABEL, so LABEL= boot entries cannot be written."
        ROOT_ID="LABEL=$FS_LABEL"
        ROOT_FSTAB="LABEL=$FS_LABEL"
        SEARCH_OPT="--label"
        SEARCH_VALUE="$FS_LABEL"
        ;;
    DEV)
        ROOT_ID="$P3"
        ROOT_FSTAB="$P3"
        SEARCH_OPT=""
        SEARCH_VALUE=""
        ;;
    *)
        fail "Unknown ROOT_ID_KIND: $ROOT_ID_KIND (expected UUID, LABEL or DEV)."
        ;;
esac

cat > /mnt/comrun7/etc/fstab <<EOF
$ROOT_FSTAB / $FS_NAME $ROOT_MOUNTOPTS 0 1
tmpfs /tmp tmpfs defaults,nosuid,nodev 0 0
EOF
if [ "$INSTALL_SWAP_SIZE_MB" -gt 0 ]; then
    printf '%s\n' "$P4 none swap sw 0 0" >> /mnt/comrun7/etc/fstab
fi

COMRUN7_SERIAL_ENTRY="$INSTALL_SERIAL_ENTRY" \
"$WRITE_GRUB_CFG" "$GRUB_CFG" "$ROOT_ID" "$KERNEL_PROFILE" \
    "/boot/$KERNEL_IMAGE_NAME" /boot/initrd.gz "$SEARCH_OPT" "$SEARCH_VALUE" "$FS_NAME"

# Install both UEFI and legacy BIOS boot paths when the modules are available.
# A bootloader failure must NOT be a warning: reporting success with no boot
# code on the disk is exactly how you get an installed system that will not
# boot.  Fail loudly if nothing was written.
phase 5 $PHASE_TOTAL "Installing the boot loader (GRUB) for BIOS and UEFI"
BOOTLOADER_INSTALLED=0
if [ -d /mnt/comrun7/usr/lib/grub/x86_64-efi ]; then
    ESP=/mnt/comrun7/boot/efi
    SB_PAYLOAD=/usr/share/comrun7/secureboot
    if [ -f "$SB_PAYLOAD/grubx64-esp.efi" ]; then
        # Secure Boot chain: shim (signed by Microsoft) -> comrun7-signed
        # GRUB -> comrun7-signed kernel.  No signing happens here: the
        # binaries are pre-signed at image build time.
        mkdir -p "$ESP/EFI/BOOT" "$ESP/grub" "$ESP/boot/grub"
        cp "$SB_PAYLOAD/grubx64-esp.efi" "$ESP/EFI/BOOT/grubx64.efi"
        if [ -f "$SB_PAYLOAD/shimx64.efi" ]; then
            cp "$SB_PAYLOAD/shimx64.efi" "$ESP/EFI/BOOT/BOOTX64.EFI"
        else
            cp "$SB_PAYLOAD/grubx64-esp.efi" "$ESP/EFI/BOOT/BOOTX64.EFI"
        fi
        if [ -f "$SB_PAYLOAD/mmx64.efi" ]; then
            cp "$SB_PAYLOAD/mmx64.efi" "$ESP/EFI/BOOT/mmx64.efi"
        fi
        cp "$SB_PAYLOAD/comrun7.cer" "$ESP/EFI/BOOT/comrun7.cer"
        cp "$GRUB_CFG" "$ESP/grub/grub.cfg"
        # Compatibility copies for firmware/GRUB paths that look elsewhere.
        cp "$GRUB_CFG" "$ESP/boot/grub/grub.cfg"
        BOOTLOADER_INSTALLED=1
        echo "UEFI: installed the signed shim + GRUB chain"
    else
        echo "WARNING: Secure Boot payloads are missing from this system." >&2
        echo "WARNING: falling back to an UNSIGNED UEFI GRUB installation." >&2
        GRUB_DIR_OPT=""
        [ -d /usr/lib/grub/x86_64-efi ] && GRUB_DIR_OPT="--directory=/usr/lib/grub/x86_64-efi"
        if grub-install --target=x86_64-efi --recheck $GRUB_DIR_OPT \
            --efi-directory="$ESP" --boot-directory="$ESP" --removable; then
            BOOTLOADER_INSTALLED=1
            mkdir -p "$ESP/grub" "$ESP/boot/grub"
            cp "$GRUB_CFG" "$ESP/grub/grub.cfg"
            cp "$GRUB_CFG" "$ESP/boot/grub/grub.cfg"
        else
            echo "WARNING: UEFI GRUB installation failed. The system may still boot in BIOS mode." >&2
        fi
    fi
fi
if [ "$INSTALL_BIOS_GRUB" = "1" ]; then
    if [ ! -d /mnt/comrun7/usr/lib/grub/i386-pc ]; then
        fail "BIOS GRUB was requested, but its modules are missing from the live system. Re-run the install with BIOS GRUB disabled, or use a LiveCD that includes i386-pc GRUB."
    fi
    GRUB_DIR_OPT=""
    [ -d /usr/lib/grub/i386-pc ] && GRUB_DIR_OPT="--directory=/usr/lib/grub/i386-pc"
    if grub-install --target=i386-pc --recheck $GRUB_DIR_OPT \
        --boot-directory=/mnt/comrun7/boot \
        "$DEV"; then
        BOOTLOADER_INSTALLED=1
    else
        fail "GRUB could not be installed in BIOS mode on $DEV."
    fi
fi
if [ "$BOOTLOADER_INSTALLED" != "1" ]; then
    fail "No boot loader could be installed, so this disk will NOT boot. Try again with the other boot mode (BIOS or UEFI)."
fi

phase 6 $PHASE_TOTAL "Finishing up: flushing data and unmounting"
sync
umount /mnt/comrun7/boot/efi 2>/dev/null || true
umount /mnt/comrun7 2>/dev/null || true

echo
echo "comrun7 was installed to $DEV."
echo "Remove the live media, reboot, and boot from the internal disk."
echo "The handbook on the installed system is /usr/share/comrun7/HANDBOOK.txt."
