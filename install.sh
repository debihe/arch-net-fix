#!/usr/bin/env bash
# install.sh — Arch Net Fix 安装脚本
#
#   ./install.sh            安装到系统（/usr/bin，需要 sudo 或 root）
#   ./install.sh --user     只装到当前用户（~/.local，不需要 root）
#   ./install.sh --uninstall 卸载
#
# 适用于 Arch Linux 系发行版（Arch / CachyOS / EndeavourOS / Garuda / Artix ...）
set -u

APP="arch-net-fix"
HERE="$(cd "$(dirname "$0")" && pwd)"
MODE="system"

case "${1:-}" in
    --user|-u)        MODE="user" ;;
    --system|-s)      MODE="system" ;;
    --uninstall|-r)   MODE="uninstall" ;;
    -h|--help)
        sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
        exit 0 ;;
    "") ;;
    *) echo "未知参数：$1（可用：--user / --uninstall / --help）" >&2; exit 2 ;;
esac

if [ -t 1 ]; then
    B=$'\033[1m'; D=$'\033[2m'; R=$'\033[0m'
    BLUE=$'\033[1;34m'; YEL=$'\033[1;33m'; RED=$'\033[1;31m'; GRN=$'\033[1;32m'
else
    B=""; D=""; R=""; BLUE=""; YEL=""; RED=""; GRN=""
fi
info() { printf '%s==>%s %s\n' "$BLUE" "$R" "$*"; }
warn() { printf '%s!!%s  %s\n' "$YEL" "$R" "$*"; }
ok()   { printf '%s ✓%s  %s\n' "$GRN" "$R" "$*"; }
die()  { printf '%s xx%s %s\n' "$RED" "$R" "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 路径
SYS_BIN="/usr/bin"
SYS_APPS="/usr/share/applications"
SYS_ICONS="/usr/share/icons/hicolor/256x256/apps"
SYS_LIC="/usr/share/licenses/$APP"

USR_BIN="$HOME/.local/bin"
USR_APPS="$HOME/.local/share/applications"
USR_ICONS="$HOME/.local/share/icons/hicolor/256x256/apps"

have_sudo() { command -v sudo >/dev/null 2>&1; }
as_root()   { if [ "$(id -u)" -eq 0 ]; then "$@"; elif have_sudo; then sudo "$@"; else return 1; fi; }

# ---------------------------------------------------------------- 卸载
if [ "$MODE" = "uninstall" ]; then
    info "卸载 $APP"
    if [ "$(id -u)" -eq 0 ] || have_sudo; then
        as_root rm -f "$SYS_BIN/$APP" "$SYS_APPS/$APP.desktop" "$SYS_ICONS/$APP.png" 2>/dev/null
        as_root rm -rf "$SYS_LIC" 2>/dev/null
    fi
    rm -f "$USR_BIN/$APP" "$USR_APPS/$APP.desktop" "$USR_ICONS/$APP.png" 2>/dev/null
    ok "已删除程序与桌面项（个人配置 ~/.config/$APP 已保留，如需清空请自行删除）"
    exit 0
fi

# ---------------------------------------------------------------- 前置检查
[ -f "$HERE/arch-net-fix.py" ] || die "找不到 arch-net-fix.py —— 请在解压后的源码包目录里运行本脚本"

command -v python3 >/dev/null 2>&1 || die "没有 python3，请先安装：sudo pacman -S python"

if ! python3 -c "import tkinter" >/dev/null 2>&1; then
    warn "当前 Python 缺少 tkinter（需要 tk 包）"
    if command -v pacman >/dev/null 2>&1; then
        info "安装 tk：sudo pacman -S --needed tk"
        as_root pacman -S --needed --noconfirm tk || die "tk 安装失败，请手动执行：sudo pacman -S tk"
    else
        die "请先安装 tk / python3-tk 后重试"
    fi
    python3 -c "import tkinter" >/dev/null 2>&1 || die "tkinter 仍不可用，无法继续"
fi
ok "tkinter 可用"

if command -v pacman >/dev/null 2>&1 && ! command -v reflector >/dev/null 2>&1; then
    warn "未找到 reflector（Arch 系修镜像需要）"
    info "安装 reflector：sudo pacman -S --needed reflector"
    as_root pacman -S --needed --noconfirm reflector || warn "reflector 未安装，修镜像按钮会提示你先装"
fi

# 系统安装但当前不是 root 又没有 sudo -> 自动降级为用户安装
if [ "$MODE" = "system" ] && [ "$(id -u)" -ne 0 ] && ! have_sudo; then
    warn "没有 root 权限也没有 sudo，改为安装到当前用户（~/.local）"
    MODE="user"
fi

# ---------------------------------------------------------------- 安装
if [ "$MODE" = "user" ]; then
    info "用户级安装到 ~/.local"
    mkdir -p "$USR_BIN" "$USR_APPS" "$USR_ICONS"
    install -m 755 "$HERE/arch-net-fix.py" "$USR_BIN/$APP" || die "复制失败"
    sed "s|^Exec=.$|&|; s|^Exec=arch-net-fix$|Exec=$USR_BIN/$APP|" \
        "$HERE/$APP.desktop" > "$USR_APPS/$APP.desktop" 2>/dev/null || true
    [ -s "$USR_APPS/$APP.desktop" ] || printf '[Desktop Entry]\nType=Application\nName=Arch Net Fix\nExec=%s\nIcon=%s\nTerminal=false\nCategories=System;Utility;\n' \
        "$USR_BIN/$APP" "$APP" > "$USR_APPS/$APP.desktop"
    [ -f "$HERE/$APP.png" ] && install -m 644 "$HERE/$APP.png" "$USR_ICONS/$APP.png"
    ok "程序：$USR_BIN/$APP"
    ok "桌面项：$USR_APPS/$APP.desktop"
    echo
    info "运行方式（~/.local/bin 可能不在 PATH 里）："
    echo "    $USR_BIN/$APP"
    echo "  加入 PATH 后可简写："
    echo "    echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.bashrc"
else
    info "系统安装到 /usr/bin（需要 root）"
    as_root install -Dm755 "$HERE/arch-net-fix.py" "$SYS_BIN/$APP" || die "安装失败（权限不足？）"
    as_root install -Dm644 "$HERE/$APP.desktop" "$SYS_APPS/$APP.desktop" 2>/dev/null || true
    as_root install -Dm644 "$HERE/$APP.png" "$SYS_ICONS/$APP.png" 2>/dev/null || true
    [ -f "$HERE/LICENSE" ] && as_root install -Dm644 "$HERE/LICENSE" "$SYS_LIC/LICENSE" 2>/dev/null || true
    ok "程序：$SYS_BIN/$APP"
    ok "桌面项：$SYS_APPS/$APP.desktop"
    echo
    info "运行方式："
    echo "    $APP"
fi

command -v update-desktop-database >/dev/null 2>&1 && \
    update-desktop-database "$USR_APPS" >/dev/null 2>&1 || true

echo
printf '%s安装完成！%s\n' "$B$GRN" "$R"
echo "${D}提示：如果使用 NVIDIA 显卡且在 Wayland 下窗口显示异常，可尝试"
echo "      LIBGL_ALWAYS_SOFTWARE=1 arch-net-fix"
echo "      或切换到 X11 会话运行。${R}"
echo "${D}卸载：$HERE/install.sh --uninstall${R}"
