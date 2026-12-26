#!/usr/bin/env bash
# Installs and removes the program in a copy of this system that exists only in memory: an overlay over / with its own
# processes, no network, no systemd and plain files in place of the controller. The real system is not touched.
# Checks that the uninstaller takes away exactly what the installer has brought. Run: tests/test_install.sh (asks sudo)
set -euo pipefail

if [[ -z ${FP_SANDBOX-} ]]; then
    ((EUID)) || { echo "Запустите от своего пользователя." >&2; exit 1; }
    exec sudo unshare --mount --pid --fork --ipc --net --propagation private \
        env FP_SANDBOX=1 FP_USER="$(id -un)" bash "$(realpath "$0")"
fi

project=$(dirname "$(dirname "$(realpath "$0")")")
uid=$(id -u "$FP_USER")

# ── the copy ──
t=$(mktemp -d)
trap 'cd /; umount -l "$t"; rmdir "$t"' EXIT
mount -t tmpfs tmpfs "$t"
mkdir "$t"/{up,work,root}
mount -t overlay overlay -o "lowerdir=/,upperdir=$t/up,workdir=$t/work" "$t/root"
r=$t/root
mount -t proc proc "$r/proc"
mount -t sysfs -o ro sysfs "$r/sys"
mount --rbind /dev "$r/dev"
mount -t tmpfs tmpfs "$r/tmp"
mount -t tmpfs tmpfs "$r/run"
chmod 1777 "$r/tmp"
install -d -o "$FP_USER" "$r/run/user/$uid" "$r/tmp/home"
mkdir "$r/run/lock"
cp -R "$project" "$r/tmp/project"
chown -R "$FP_USER": "$r/tmp/project"

# ── the laptop: files with the same names ──
for v in proc/acpi sys/kernel/debug sys/module sys/class; do mount -t tmpfs tmpfs "$r/$v"; done
mkdir -p "$r"/sys/{kernel/debug/ec/ec0,module/ec_sys/parameters,class/dmi/id}
touch "$r/proc/acpi/call"
head -c 256 /dev/zero >"$r/sys/kernel/debug/ec/ec0/io"
echo N >"$r/sys/module/ec_sys/parameters/write_support"
echo HP >"$r/sys/class/dmi/id/sys_vendor"
echo 10 >"$r/sys/class/dmi/id/chassis_type"
board=$r/sys/class/dmi/id/board_name
echo 8332 >"$board"

# ── commands that would reach outside are written down; sudo asks for a password, as it does on most machines ──
mv "$r/usr/bin/systemctl" "$r/usr/bin/systemctl.real"
cat >"$r/usr/bin/systemctl" <<'SH'
#!/bin/sh
echo "systemctl $*" >>/run/calls
case " $* " in *" is-active "*) exit 3 ;; esac
SYSTEMD_OFFLINE=1 exec /usr/bin/systemctl.real "$@" 2>/dev/null
SH
for v in modprobe rmmod; do
    rm "$r/usr/bin/$v"
    printf '#!/bin/sh\necho "%s $*" >>/run/calls\n' $v >"$r/usr/bin/$v"
done
rm "$r/usr/bin/modinfo" # there is a module for every kernel: nothing has to be fetched
printf '#!/bin/sh\n' >"$r/usr/bin/modinfo"
chmod 755 "$r"/usr/bin/{systemctl,modprobe,rmmod,modinfo}
rm -f "$r"/etc/sudoers.d/*
echo "$FP_USER ALL=(ALL) ALL" >"$r/etc/sudoers.d/test"
mkdir "$r/tmp/bin"
printf '#!/bin/sh\necho test\n' >"$r/tmp/bin/password"
printf '#!/bin/sh\nexec /usr/bin/sudo -A "$@"\n' >"$r/tmp/bin/sudo"
chmod 755 "$r"/tmp/bin/*
chroot "$r" chpasswd <<<"$FP_USER:test"

user() {
    chroot "$r" setpriv --reuid "$FP_USER" --regid "$(id -g "$FP_USER")" --init-groups env -i -C /tmp/home \
        HOME=/tmp/home USER="$FP_USER" LANG=C.UTF-8 XDG_RUNTIME_DIR="/run/user/$uid" SUDO_ASKPASS=/tmp/bin/password \
        PATH=/tmp/bin:/usr/local/bin:/usr/bin "$@"
}
files() { # new or changed, compared with the real system
    {
        find "$t/up" ! -type d ! -type c ! -path '*/var/db/sudo/*' -printf '/%P\n'
        find "$r/run" ! -type d ! -path "$r/run/calls" ! -path "$r/run/s[uy]*/*" ! -path "$r/run/lock/*" -printf '/run/%P\n'
        find "$r/tmp/home" ! -type d ! -name 'ksycoca6*' -printf '/tmp/home/%P\n'
    } | sort
}
gone() { find "$t/up" -type c -printf '/%P\n' | sort; } # no longer there
folders() { find "$r"/{etc,opt,usr/local,var/lib,var/log} -xdev -type d -printf '%P\n' | sort; }
bad=0
say() { # NAME, then a command that has to succeed
    local name=$1
    shift
    if "$@"; then echo "PASS $name"; else
        echo "FAIL $name"
        bad=1
    fi
}
same() { diff "$t/$1" "$t/$2"; }
no() { ! "$@"; }
quiet() { "$@" &>"$t/out" || { sed 's/^/     /' "$t/out"; return 1; }; }
refuses() { # WORDS, then a command that has to fail saying them
    local words=$1
    shift
    if "$@" &>"$t/out"; then return 1; fi
    grep -q "$words" "$t/out" || { sed 's/^/     /' "$t/out"; return 1; }
}

# ── start clean, whatever is installed on this machine ──
say "a clean start" quiet user /tmp/project/uninstall.sh --purge
say "nothing of the program is left" no grep . <(find "$r"/{etc,opt,usr,var} -xdev -iname '*fan*pilot*' ! -name 'systemd-private-*')
files >"$t/f0"
gone >"$t/g0"
folders >"$t/d0"

# ── a computer whose fans can only be watched ──
echo 1234 >"$board"
: >"$r/run/calls"
say "installs on an unknown computer" quiet user /tmp/project/install.sh
say "… and says what it can do there" grep -q "Доступно только наблюдение" "$t/out"
say "… without the modules that command the other laptop" no grep -q "acpi_call\|ec_sys" "$r/run/calls"
say "… and without their files" test ! -e "$r/etc/modules-load.d/fan-pilot.conf" -a ! -e "$r/etc/modprobe.d/fan-pilot.conf"
say "… and removes itself again" quiet user /usr/local/lib/fan-pilot/uninstall.sh --purge
files >"$t/f1"
say "… without a trace" same f0 f1
say "… and without a command to the fan" test ! -s "$r/proc/acpi/call"
echo 8332 >"$board"

# ── the known laptop, with the files an earlier version has left there ──
old=(konsole/FanPilot.profile konsole/FanPilot.colorscheme color-schemes/FanPilot.colors locale/en@fanpilot/LC_MESSAGES/konsole.mo)
for f in "${old[@]}"; do install -Dm644 /dev/null "$r/usr/local/share/$f"; done
say "installs" quiet user /tmp/project/install.sh
files >"$t/f2"
comm -13 "$t/f0" "$t/f2" | sed 's/^/     /'
say "the files of an earlier version are gone" no grep "konsole\|color-schemes\|en@fanpilot" "$t/f2"
say "has taken nothing away" no grep . <(comm -23 "$t/f0" "$t/f2"; comm -13 "$t/g0" <(gone))
say "the service is on" test -L "$r/etc/systemd/system/multi-user.target.wants/fan-pilot.service"
say "the unit file is sound" quiet chroot "$r" systemd-analyze verify --man=no fan-pilot.service
say "the controller's module has been loaded again" grep -q "^modprobe ec_sys$" "$r/run/calls"
say "the installed copy is the one from the project" test -z "$(for f in bin/fan-pilot bin/fan-pilot-app; do
    cmp "$r/tmp/project/$f" "$r/usr/local/$f" 2>&1; done; for f in "$r"/tmp/project/lib/*.py; do
    cmp "$f" "$r/usr/local/lib/fan-pilot/${f##*/}" 2>&1; done)"
say "the installed window draws all its screens" quiet user python3 -B /usr/local/lib/fan-pilot/ui.py --self-test 0/9
say "the installed command finds its other half" quiet user fan-pilot check
say "… and makes its report" quiet user fan-pilot report --json
say "installs over itself" quiet user /tmp/project/install.sh
files >"$t/f3"
say "… and adds nothing" same f2 f3

# ── some use, then away with it ──
mkdir -p "$r/var/log/fan-pilot" "$r/run/fan-pilot"
echo '{}' | tee "$r/etc/fan-pilot.json" "$r/var/log/fan-pilot/log.jsonl" "$r/run/fan-pilot/state.json" >/dev/null
user sh -c 'mkdir -p .config/autostart .local/state
    touch .config/autostart/fan-pilot.desktop .config/fan-pilot.json .local/state/fan-pilot.json $XDG_RUNTIME_DIR/fan-pilot-visible'
files >"$t/f4"
rm "$r/proc/acpi/call"
mkdir "$r/proc/acpi/call"
say "without the firmware nothing is removed" refuses "удаление отменено" user /tmp/project/uninstall.sh
files >"$t/f5"
say "… really nothing" same f4 f5
rmdir "$r/proc/acpi/call"
touch "$r/proc/acpi/call"
: >"$r/run/calls"
say "the installed uninstaller works" quiet user /usr/local/lib/fan-pilot/uninstall.sh
say "it has stopped the service" grep -q "systemctl stop fan-pilot" "$r/run/calls"
say "the last word to the fan was: factory automatic" grep -qi 'STDC 0x0*1AA$' "$r/proc/acpi/call"
files >"$t/f6"
sort >"$t/f7" - "$t/f0" <<'LIST'
/etc/fan-pilot.json
/tmp/home/.config/fan-pilot.json
/tmp/home/.local/state/fan-pilot.json
/var/log/fan-pilot/log.jsonl
LIST
say "only the log and the settings are left" same f7 f6
say "--purge" quiet user /tmp/project/uninstall.sh --purge
files >"$t/f8"
folders >"$t/d8"
say "nothing is left" same f0 f8
say "nothing else is gone" no grep . <(comm -13 "$t/g0" <(gone))
say "no empty folders either" no grep . <(comm -13 "$t/d0" "$t/d8")
say "a wrong option is explained" refuses "uninstall.sh --purge" user /tmp/project/uninstall.sh --what
exit $bad
