#!/usr/bin/env bash
# Installs Fan Pilot or brings it up to date. Run it as your normal user, not as root.
# uninstall.sh removes everything that is put in place here; tests/test_install.sh watches over that.
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"

LIB=/usr/local/lib/fan-pilot
SHARE=/usr/local/share
ICONS=$SHARE/icons/hicolor
APP=org.cactus.FanPilot
SWITCH=/sys/module/ec_sys/parameters/write_support

die() {
    echo "$*" >&2
    exit 1
}
put() { sudo install -Dm644 "$@"; }

((EUID)) || die "Запустите установщик от имени обычного пользователя, без sudo. Пароль будет запрошен при необходимости."
command -v pacman >/dev/null || die "Поддерживается только Arch Linux."

# ── a laptop whose fan commands are known? Everywhere else the fans are only watched ──
command -v python3 >/dev/null || sudo pacman -S --needed --noconfirm python
python3 -IB bin/fan-pilot check || die "Проверка программы не пройдена, установка отменена."
control=
! python3 -IB bin/fan-pilot check control >/dev/null || control=1

# ── packages ──
packages=(python-pyqt6 qt6-svg ttf-hack)
if [[ $control ]] && ! modinfo acpi_call &>/dev/null; then
    case $(uname -r) in
    *-arch*) packages+=(acpi_call) ;;
    *-lts) packages+=(acpi_call-lts) ;;
    *) packages+=(acpi_call-dkms) ;; # builds itself for any kernel, but needs the headers of that kernel
    esac
fi
mapfile -t missing < <(pacman -T "${packages[@]}")
if ((${#missing[@]})); then
    sudo pacman -S --needed --noconfirm "${missing[@]}" ||
        die "Не удалось установить пакеты. Обновите систему (sudo pacman -Syu) и запустите установщик повторно."
fi
python3 -B lib/ui.py --self-test 0/9 >/dev/null || die "Проверка программы не пройдена, установка отменена."

# ── kernel modules: ec_sys reads the controller and wakes it, acpi_call talks to the firmware ──
if [[ $control ]]; then
    put share/modules.conf /etc/modules-load.d/fan-pilot.conf
    put share/modprobe.conf /etc/modprobe.d/fan-pilot.conf
    sudo modprobe -a ec_sys acpi_call ||
        die "Не удалось загрузить модули ядра ec_sys и acpi_call. Если ядро недавно обновлялось, перезагрузите компьютер и повторите установку."
fi
if [[ $control && $(cat $SWITCH 2>/dev/null) == N ]]; then
    # ec_sys is loaded without the right to write, so it has to be loaded again. Battery Workout reads through it: step
    # in right after one of its readings.
    state=/run/battery-workout/state.json
    if systemctl is-active -q battery-workout && [[ -e $state ]]; then
        before=$(stat -c %.Y $state)
        for _ in {1..2000}; do
            [[ $(stat -c %.Y $state 2>/dev/null) == "$before" ]] || break
            sleep .01
        done
        sleep .1
    fi
    sudo sh -c 'rmmod ec_sys && modprobe ec_sys' ||
        echo "Модуль ec_sys занят другой программой. Восстановление связи с контроллером заработает после перезагрузки."
fi

# ── the program ──
sudo install -Dm755 -t /usr/local/bin bin/fan-pilot bin/fan-pilot-app
put -t $LIB lib/{fan,draw,window,charts,models,report,rotor,fans,ui,tray}.py
sudo install -Dm755 -t $LIB uninstall.sh
put -t /etc/systemd/system share/systemd/fan-pilot.service
sudo systemctl daemon-reload
sudo systemctl enable -q fan-pilot
sudo systemctl restart fan-pilot || die "Не удалось запустить службу. Подробности: journalctl -u fan-pilot"

# ── the menu entry and the icon; the window of earlier versions was one of Konsole and needed files of its own ──
put -t $SHARE/applications share/fan-pilot.desktop
sudo rm -f $SHARE/konsole/FanPilot.{profile,colorscheme} $SHARE/color-schemes/FanPilot.colors $SHARE/locale/en@fanpilot/LC_MESSAGES/konsole.mo
(cd $SHARE && sudo rmdir -p --ignore-fail-on-non-empty konsole color-schemes locale/en@fanpilot/LC_MESSAGES 2>/dev/null) || true
rm -rf ~/.cache/fan-pilot
put -t $ICONS/scalable/apps share/fanpilot.svg
picture=$(mktemp -d)
QT_QPA_PLATFORM=offscreen python3 -B lib/tray.py --icon share/fanpilot.svg "$picture/fanpilot.png"
put -t $ICONS/256x256/apps "$picture/fanpilot.png"
rm -r "$picture"
sudo touch $ICONS
kbuildsycoca6 &>/dev/null || true

# ── an icon that is already running gives way to the new one, together with its window if that was open ──
running() { busctl --user status $APP &>/dev/null; }
if running; then
    window=--tray
    [[ ! -e ${XDG_RUNTIME_DIR-}/fan-pilot-visible ]] || window=
    busctl --user call $APP /app $APP quit &>/dev/null || true
    for _ in {1..40}; do
        running || break
        sleep .2
    done
    screen=() # not every desktop tells systemd which one it is
    for name in DISPLAY WAYLAND_DISPLAY XAUTHORITY XDG_CURRENT_DESKTOP; do
        [[ -z ${!name-} ]] || screen+=("--setenv=$name")
    done
    systemd-run --user --quiet --collect "${screen[@]}" fan-pilot-app $window
fi

for _ in {1..20}; do
    [[ ! -e /run/fan-pilot/state.json ]] || break
    sleep .2
done
fan-pilot status
echo "Fan Pilot установлен и доступен в меню программ. Удаление: $LIB/uninstall.sh"
