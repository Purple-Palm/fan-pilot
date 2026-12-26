#!/usr/bin/env bash
# Removes Fan Pilot. First the firmware gets its fan back; if that does not work out, nothing is removed.
# The journal and the settings stay unless --purge is given.
set -euo pipefail

SHARE=/usr/local/share
APP=org.cactus.FanPilot
TOOL=/usr/local/bin/fan-pilot

die() {
    echo "$*" >&2
    exit 1
}

main() { # read as a whole before it starts: it removes its own installed copy
    local purge=
    case ${1-} in
    '') ;;
    --purge) purge=1 ;;
    *)
        echo "uninstall.sh           удалить программу, сохранить журнал и настройки"
        echo "uninstall.sh --purge   удалить программу, журнал и настройки"
        [[ $1 == -h || $1 == --help ]]
        exit
        ;;
    esac
    ((EUID)) || die "Запустите от имени обычного пользователя, без sudo. Пароль будет запрошен при необходимости."

    # ── the fan first ──
    if [[ -x $TOOL ]]; then
        sudo systemctl stop fan-pilot || die "Не удалось остановить службу, удаление отменено."
        sudo $TOOL reset >/dev/null || {
            sudo systemctl start fan-pilot || true
            die "Не удалось передать управление прошивке, удаление отменено. Требуется модуль ядра acpi_call."
        }
    fi
    busctl --user call $APP /app $APP quit &>/dev/null || true # the icon and its window

    # ── the program ──
    sudo systemctl disable -q fan-pilot 2>/dev/null || true
    sudo rm -f $TOOL $TOOL-app /etc/systemd/system/fan-pilot.service \
        /etc/modules-load.d/fan-pilot.conf /etc/modprobe.d/fan-pilot.conf \
        $SHARE/applications/fan-pilot.desktop $SHARE/color-schemes/FanPilot.colors \
        $SHARE/konsole/FanPilot.profile $SHARE/konsole/FanPilot.colorscheme \
        $SHARE/icons/hicolor/scalable/apps/fanpilot.svg $SHARE/icons/hicolor/256x256/apps/fanpilot.png \
        $SHARE/locale/en@fanpilot/LC_MESSAGES/konsole.mo
    sudo rm -rf /usr/local/lib/fan-pilot /run/fan-pilot
    sudo systemctl daemon-reload
    sudo systemctl reset-failed fan-pilot 2>/dev/null || true
    rm -rf ~/.cache/fan-pilot
    rm -f ~/.config/autostart/fan-pilot.desktop "${XDG_RUNTIME_DIR:-/tmp}/fan-pilot-visible"
    cd $SHARE # folders the installer may have made, if nobody else uses them
    sudo rmdir -p --ignore-fail-on-non-empty applications color-schemes konsole icons/hicolor/scalable/apps \
        icons/hicolor/256x256/apps locale/en@fanpilot/LC_MESSAGES 2>/dev/null || true
    kbuildsycoca6 &>/dev/null || true

    # ── what it has written ──
    if [[ $purge ]]; then
        sudo rm -rf /var/log/fan-pilot /etc/fan-pilot.json
        rm -f ~/.config/fan-pilot.json ~/.local/state/fan-pilot.json
        echo "Fan Pilot удалён вместе с журналом и настройками. Кулером управляет прошивка."
    else
        echo "Fan Pilot удалён. Кулером управляет прошивка."
        echo "Сохранены журнал (/var/log/fan-pilot) и настройки (/etc/fan-pilot.json, ~/.config/fan-pilot.json)."
    fi
    echo "Пакеты не удалены, их могут использовать другие программы: konsole python-pyqt6 qt6-svg libnotify acpi_call ttf-hack."
}

main "$@"
