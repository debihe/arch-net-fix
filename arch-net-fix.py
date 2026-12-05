#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# arch-net-fix — 一个针对 Arch Linux 系发行版的网络 / 镜像修复小工具
#
# Copyright (C) 2026 arch-net-fix contributors
#
# 本程序是自由软件：您可以依据自由软件基金会发布的 GNU 通用公共许可证
# （第 3 版，或您选择的任何更新版本）的条款，再分发和/或修改本程序。
#
# 本程序的分发是希望它有用，但不提供任何担保；甚至不提供适销性或
# 特定用途适用性的隐含担保。详见 GNU 通用公共许可证。
#
# 您应已收到 GNU 通用公共许可证的副本；如果没有，请见
# <https://www.gnu.org/licenses/>。
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
"""Arch Net Fix 1.1 — ARCH / CACHYOS 网络与 pacman 小修复工具 (GPL-3.0-or-later)

功能:
  1. 修复软件下载变卡
       Arch     : sudo reflector -p https -a 12 -c cn -v --sort rate --save /etc/pacman.d/mirrorlist
       CachyOS  : sudo cachyos-rate-mirrors
  2. 解锁 pacman
       findmnt -no SOURCE,FSTYPE,OPTIONS /  → 含 overlay 则阻止；否则 sudo rm -rf /var/lib/pacman/db.lck
  3. 引入中国源
       /etc/pacman.conf 追加 [archlinuxcn] 段（USTC），然后 sudo pacman -Sy archlinuxcn-keyring
  4. 允许安装 32 位软件
       取消 /etc/pacman.conf 中 [multilib] / Include 两行的注释
  保险措施:
       每个步骤执行后自动运行 sudo pacman -Sy；改配置前备份 /etc/pacman.conf，
       配置校验失败时自动回滚。
  会话支持:
       智能识别 X11 / Wayland（含 XWayland），Wayland 下不强行定位窗口并支持界面缩放。

依赖: python (>=3.8)、tk (tkinter)、reflector (仅 Arch 分支需要)
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading

# --- tkinter 延迟导入：缺少 libtk 时给出友好提示，而不是一堆 traceback ---------
try:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import messagebox

    TK_OK = True
    TK_ERR = ""
except Exception as exc:  # pragma: no cover
    tk = None
    tkfont = None
    messagebox = None
    TK_OK = False
    TK_ERR = str(exc)

APP_NAME = "Arch Net Fix"
APP_VERSION = "1.1.1"
CONFIG_VERSION = 2  # 免责声明 / 配置版本，改动它可以强制老用户重新确认

# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #

def config_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "arch-net-fix")


def config_path() -> str:
    return os.path.join(config_dir(), "config.json")


def load_config() -> dict:
    try:
        with open(config_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def save_config(cfg: dict) -> None:
    try:
        os.makedirs(config_dir(), exist_ok=True)
        tmp = config_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, config_path())
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# 系统 / 会话探测
# --------------------------------------------------------------------------- #

def read_os_release() -> dict:
    info = {}
    try:
        with open("/etc/os-release", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                info[key.strip()] = val.strip().strip('"').strip("'")
    except OSError:
        pass
    return info


def detect_distro() -> tuple[str, str]:
    """返回 (kind, pretty_name)。kind ∈ {arch, cachyos, manjaro, other}"""
    info = read_os_release()
    ident = " ".join(
        [info.get("ID", ""), info.get("ID_LIKE", ""), info.get("NAME", "")]
    ).lower()
    name = info.get("PRETTY_NAME") or info.get("NAME") or "Linux"

    if "manjaro" in ident:
        return "manjaro", name
    if "cachyos" in ident or os.path.exists("/usr/bin/cachyos-rate-mirrors"):
        return "cachyos", name
    if "arch" in ident or os.path.exists("/etc/arch-release"):
        return "arch", name
    return "other", name


def detect_session() -> dict:
    """智能识别图形会话：Wayland / X11 / Wayland(XWayland) / 未知。"""
    stype = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    display = os.environ.get("DISPLAY") or ""
    wayland_display = os.environ.get("WAYLAND_DISPLAY") or ""

    session = {
        "type": "unknown",
        "xwayland": False,
        "display": display,
        "wayland_display": wayland_display,
        "desktop": os.environ.get("XDG_CURRENT_DESKTOP") or "",
    }
    if stype == "wayland" or (not stype and wayland_display):
        session["type"] = "wayland"
        session["xwayland"] = bool(display)
    elif stype == "x11" or display:
        session["type"] = "x11"
    elif stype == "tty":
        session["type"] = "unknown"
    return session


def auto_ui_scale() -> float:
    """从桌面环境的环境变量 / Xft.dpi 推测缩放比（1.0 ~ 3.0）。"""
    for var in ("GDK_SCALE", "QT_SCALE_FACTOR", "GDK_DPI_SCALE"):
        raw = os.environ.get(var)
        if not raw:
            continue
        try:
            value = float(raw.replace(",", "."))
        except ValueError:
            continue
        if var == "GDK_DPI_SCALE":  # 这个是相对 96dpi 的附加倍数
            value = 1.0 / value if value else 1.0
        if 1.0 <= value <= 3.0:
            return round(value, 2)
    try:
        res = subprocess.run(
            ["xrdb", "-query"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=3, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL,
        )
        match = re.search(r"Xft\.dpi:\s*(\d+)", res.stdout or "")
        if match:
            scale = int(match.group(1)) / 96.0
            if 0.9 <= scale <= 3.0:
                return round(scale, 2)
    except (OSError, subprocess.SubprocessError):
        pass
    return 1.0


def root_fs_info() -> str:
    """findmnt -no SOURCE,FSTYPE,OPTIONS / 的输出"""
    try:
        res = subprocess.run(
            ["findmnt", "-no", "SOURCE,FSTYPE,OPTIONS", "/"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=15,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
        )
        return (res.stdout or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return f"[findmnt error] {exc}"


def in_snapshot(findmnt_output: str) -> bool:
    return "overlay" in (findmnt_output or "").lower()


# --------------------------------------------------------------------------- #
# 命令定义
# --------------------------------------------------------------------------- #

PACMAN_LOCK = "/var/lib/pacman/db.lck"
MIRRORLIST = "/etc/pacman.d/mirrorlist"
PACMAN_CONF = "/etc/pacman.conf"
PACMAN_CONF_BAK = "/etc/pacman.conf.arch-net-fix.bak"

ARCH_MIRROR_CMD = [
    "sudo", "-A", "reflector",
    "-p", "https",
    "-a", "12",
    "-c", "cn",
    "-v",                     # 就是需求里的 --v（--verbose）
    "--sort", "rate",
    "--save", MIRRORLIST,
]
CACHY_MIRROR_CMD = ["sudo", "-A", "cachyos-rate-mirrors"]
UNLOCK_CMD = ["sudo", "-A", "rm", "-rf", PACMAN_LOCK]
REFRESH_CMD = ["sudo", "-A", "pacman", "-Sy"]
KEYRING_CMD = ["sudo", "-A", "pacman", "-Sy", "--noconfirm", "archlinuxcn-keyring"]
ROLLBACK_CMD = ["sudo", "-A", "cp", "-a", PACMAN_CONF_BAK, PACMAN_CONF]
BACKUP_CMD = ["sudo", "-A", "cp", "-a", PACMAN_CONF, PACMAN_CONF_BAK]

# 只使用中科大源：清华 TUNA 源近期不稳定，已不再写入
CN_SECTION = (
    "\n[archlinuxcn]\n"
    "Server = https://mirrors.ustc.edu.cn/archlinuxcn/$arch\n"
)

CN_SERVERS = [
    "https://mirrors.ustc.edu.cn/archlinuxcn/$arch",
]


def cn_present(text: str) -> bool:
    return re.search(r"(?m)^\s*\[\s*archlinuxcn\s*\]", text or "") is not None


def add_cn_section(text: str) -> str:
    body = (text or "").rstrip("\n")
    return body + "\n" + CN_SECTION


def missing_cn_servers(text: str) -> list[str]:
    """返回 [archlinuxcn] 里尚未出现（或被注释掉）的 Server 地址。"""
    active = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        active.append(stripped.lower())
    blob = "\n".join(active)
    return [srv for srv in CN_SERVERS if srv.lower() not in blob]


def _segment_end(lines: list[str], header: int) -> int:
    """返回下一个 [section] 行索引（不含），即当前段的结束位置。"""
    for j in range(header + 1, len(lines)):
        if re.match(r"^\s*\[", lines[j]):
            return j
    return len(lines)


def append_cn_servers(text: str, servers: list[str]) -> str:
    """向已有 [archlinuxcn] 段追加缺失的 Server 行。"""
    lines = (text or "").splitlines(keepends=True)
    header = None
    for i, line in enumerate(lines):
        if re.match(r"^\s*\[\s*archlinuxcn\s*\]", line):
            header = i
            break
    if header is None:
        return add_cn_section(text)
    end = _segment_end(lines, header)
    block = "".join("Server = %s\n" % srv for srv in servers)
    if end > 0 and lines[end - 1].strip():
        block = "\n" + block
    if end < len(lines) and lines[end].lstrip().startswith("["):
        block = block + "\n"
    lines.insert(end, block)
    return "".join(lines)


def enable_multilib(text: str) -> tuple[str, str]:
    """取消 [multilib] 与其后 Include 的注释。

    返回 (新内容, 状态)；状态 ∈ {enabled, patched, missing}
    """
    lines = (text or "").splitlines(keepends=True)
    header = None
    for i, line in enumerate(lines):
        if re.match(r"^\s*#*\s*\[multilib\]\s*$", line):
            header = i
            break
    if header is None:
        return text, "missing"

    changed = False
    if lines[header].lstrip().startswith("#"):
        lines[header] = re.sub(r"#", "", lines[header], count=1)
        changed = True

    end = _segment_end(lines, header)
    for j in range(header + 1, end):
        if re.match(r"^\s*#\s*Include\s*=\s*/etc/pacman\.d/mirrorlist\s*$", lines[j]):
            lines[j] = re.sub(r"#", "", lines[j], count=1)
            changed = True
            break

    if not changed:
        return text, "enabled"
    return "".join(lines), "patched"


# --------------------------------------------------------------------------- #
# sudo 密码桥（SUDO_ASKPASS）
# --------------------------------------------------------------------------- #

class SudoBridge:
    """把 GUI 里输入的密码交给 sudo，避免密码出现在命令行/进程表里。"""

    def __init__(self) -> None:
        self.tmpdir = tempfile.mkdtemp(prefix="arch-net-fix-")
        os.chmod(self.tmpdir, 0o700)
        self.pwfile = os.path.join(self.tmpdir, "pw")
        self.askpass = os.path.join(self.tmpdir, "askpass.sh")
        with open(self.askpass, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\nexec cat -- '%s'\n" % self.pwfile)
        os.chmod(self.askpass, 0o700)

    def store(self, password: str) -> None:
        fd = os.open(self.pwfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(password)

    def forget(self) -> None:
        try:
            os.unlink(self.pwfile)
        except OSError:
            pass

    def env(self) -> dict:
        env = os.environ.copy()
        env["SUDO_ASKPASS"] = self.askpass
        env["SUDO_ASKPASS_REQUIRE"] = "force"
        env.pop("SUDO_PROMPT", None)
        return env

    def validate(self, timeout: int = 60) -> bool:
        """sudo -k -v 验证密码是否可用。"""
        try:
            res = subprocess.run(
                ["sudo", "-A", "-k", "-v"],
                env=self.env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            return res.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def cleanup(self) -> None:
        self.forget()
        try:
            shutil.rmtree(self.tmpdir, ignore_errors=True)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# 多语言
# --------------------------------------------------------------------------- #

GPL_QUOTE = (
    "15. Disclaimer of Warranty.\n\n"
    "THERE IS NO WARRANTY FOR THE PROGRAM, TO THE EXTENT PERMITTED BY APPLICABLE\n"
    "LAW. EXCEPT WHEN OTHERWISE STATED IN WRITING THE COPYRIGHT HOLDERS AND/OR\n"
    "OTHER PARTIES PROVIDE THE PROGRAM \"AS IS\" WITHOUT WARRANTY OF ANY KIND,\n"
    "EITHER EXPRESSED OR IMPLIED, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED\n"
    "WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE. THE\n"
    "ENTIRE RISK AS TO THE QUALITY AND PERFORMANCE OF THE PROGRAM IS WITH YOU.\n"
    "SHOULD THE PROGRAM PROVE DEFECTIVE, YOU ASSUME THE COST OF ALL NECESSARY\n"
    "SERVICING, REPAIR OR CORRECTION.\n\n"
    "16. Limitation of Liability.\n\n"
    "IN NO EVENT UNLESS REQUIRED BY APPLICABLE LAW OR AGREED TO IN WRITING WILL\n"
    "ANY COPYRIGHT HOLDER, OR ANY OTHER PARTY WHO MODIFIES AND/OR CONVEYS THE\n"
    "PROGRAM AS PERMITTED ABOVE, BE LIABLE TO YOU FOR DAMAGES, INCLUDING ANY\n"
    "GENERAL, SPECIAL, INCIDENTAL OR CONSEQUENTIAL DAMAGES ARISING OUT OF THE\n"
    "USE OR INABILITY TO USE THE PROGRAM (INCLUDING BUT NOT LIMITED TO LOSS OF\n"
    "DATA OR DATA BEING RENDERED INACCURATE OR LOSSES SUSTAINED BY YOU OR THIRD\n"
    "PARTIES OR A FAILURE OF THE PROGRAM TO OPERATE WITH ANY OTHER PROGRAMS),\n"
    "EVEN IF SUCH HOLDER OR OTHER PARTY HAS BEEN ADVISED OF THE POSSIBILITY OF\n"
    "SUCH DAMAGES.\n"
    "\n"
    "Full license text: https://www.gnu.org/licenses/gpl-3.0.txt\n"
)

LANGUAGES = [
    ("zh", "中文"),
    ("ja", "日本語"),
    ("en", "English"),
    ("ru", "Русский"),
    ("it", "Italiano"),
]

SCALES = ["auto", "1.0", "1.25", "1.5", "2.0"]

STR: dict[str, dict[str, str]] = {}

# ------------------------------------------------------------------ 中文
STR["zh"] = {
    "app_title": "Arch 网络修复工具",
    "tagline": "适用于 Arch Linux 系发行版（Manjaro 除外）",
    "btn_refresh": "修复软件下载变卡",
    "btn_refresh_sub": "reflector / cachyos-rate-mirrors 重建镜像列表（按发行版自动选择）",
    "btn_unlock": "解锁 pacman",
    "btn_unlock_sub": "删除 /var/lib/pacman/db.lck；处于快照中会阻止",
    "btn_cn": "引入中国源",
    "btn_cn_sub": "写入 [archlinuxcn]（USTC 中科大）并安装 archlinuxcn-keyring",
    "btn_multilib": "允许安装 32 位软件",
    "btn_multilib_sub": "取消 /etc/pacman.conf 中 [multilib] 的注释，启用 32 位仓库",
    "help_btn": "?",
    "settings_btn": "设置",
    "log_title": "运行输出",
    "status_ready": "就绪",
    "status_busy": "正在运行…",
    "status_done": "已完成",
    "disclaimer_title": "免责声明",
    "disclaimer_intro": (
        "《Arch Net Fix》是一个针对 Arch Linux 系发行版的网络与镜像修复小工具。\n\n"
        "本程序是自由软件：您可以依据自由软件基金会发布的 GNU 通用公共许可证（GPL）\n"
        "第 3 版，或（由您选择）任何更新版本的条款，再分发和/或修改本程序。\n\n"
        "本程序的分发是希望它有用，但不提供任何担保；甚至不提供适销性或特定用途\n"
        "适用性的隐含担保。全部风险（程序质量与性能）由您承担。\n\n"
        "本程序需要 root 权限，并会实际修改您的系统：\n"
        "  • 重写 /etc/pacman.d/mirrorlist（Arch：reflector；CachyOS：cachyos-rate-mirrors）\n"
        "  • 删除 /var/lib/pacman/db.lck（用于解锁 pacman）\n"
        "  • 向 /etc/pacman.conf 追加 [archlinuxcn] 源段，并安装 archlinuxcn-keyring\n"
        "  • 取消 /etc/pacman.conf 中 [multilib] / Include 的注释（启用 32 位仓库）\n"
        "  • 每个步骤执行后运行 pacman -Sy 刷新软件数据库\n\n"
        "修改 /etc/pacman.conf 前会自动备份为 /etc/pacman.conf.arch-net-fix.bak，\n"
        "若新配置校验失败会自动回滚。注意：单独使用 pacman -Sy 可能带来部分升级风险，\n"
        "如需完全升级请自行执行 pacman -Syu。\n\n"
        "作者不对数据丢失、系统损坏或任何间接损失承担责任。请自行判断并自担风险。\n\n"
        "继续之前，请阅读下方 GNU 通用公共许可证第 15、16 条原文：\n\n"
    ),
    "agree": "我已阅读并同意",
    "decline": "不同意，退出",
    "decline_msg": "您必须同意免责声明才能使用本软件。",
    "lang_title": "选择语言",
    "lang_prompt": "请选择界面语言：",
    "ok": "确定",
    "cancel": "取消",
    "close": "关闭",
    "apply": "应用",
    "about_title": "这是什么",
    "about_body": (
        "这是一个关于 Arch 发行版的网络修复小工具。\n\n"
        "它能做四件事：\n"
        "  • 修复软件下载变卡：按发行版自动选择镜像优化方式\n"
        "    （Arch Linux → reflector；CachyOS → cachyos-rate-mirrors）。\n"
        "  • 解锁 pacman：删除 /var/lib/pacman/db.lck，执行前会检查是否处于快照\n"
        "    （overlay）中，是则阻止。\n"
        "  • 引入中国源：向 /etc/pacman.conf 追加 [archlinuxcn] 段并安装 keyring。\n"
        "  • 允许安装 32 位软件：取消 [multilib] / Include 两行的注释。\n\n"
        "保险措施：每个步骤执行后自动运行 pacman -Sy；改配置前备份，校验失败自动回滚。\n"
        "会话支持：自动识别 X11 / Wayland（含 XWayland），可在设置里调整界面缩放。\n\n"
        "本软件遵从 GNU 通用公共许可证第 3 版（GPL-3.0-or-later），\n"
        "您可以自由使用、研究、修改和再分发它，但不提供任何担保。\n\n"
        "许可证全文：https://www.gnu.org/licenses/gpl-3.0.txt"
    ),
    "btn_lang": "语言",
    "lang_saved": "界面语言已设置为 {lang}。",
    "pw_title": "需要 root 权限",
    "pw_prompt": "请输入您的密码，以授予本软件 root 权限：",
    "pw_empty": "密码不能为空。",
    "pw_wrong": "密码错误，或授权被取消。",
    "done_title": "任务结束",
    "done_ok": "任务已完成（退出码 {code}）。",
    "done_fail": "任务结束，但返回了错误（退出码 {code}），请查看日志。",
    "err_title": "错误",
    "busy_msg": "已有任务正在运行，请稍候。",
    "need_pkg": "未找到 {prog}，请先安装：sudo pacman -S {prog}",
    "overlay_blocked_title": "已阻止操作",
    "overlay_blocked_msg": (
        "您处于快照当中！\n\n"
        "检测到根文件系统是 overlay（快照环境）。请重启并进入正常启动条目后再试，\n"
        "否则本次修改只会写入快照，重启后就消失了。\n\n"
        "findmnt 输出：\n{out}"
    ),
    "unlock_none": "未发现 /var/lib/pacman/db.lck，无需解锁。",
    "unsupported_title": "不支持的发行版",
    "unsupported_msg": "检测到 {name}。本软件不支持 Manjaro。",
    "distro_ok": "检测到系统：{name}",
    "distro_warn": "检测到 {name}（将按 Arch Linux 的方式运行，可能不适用）",
    "session_x11": "会话：X11",
    "session_wayland_x": "会话：Wayland（XWayland）",
    "session_wayland": "会话：Wayland",
    "session_unknown": "会话：未知",
    "confirm_title": "确认操作",
    "confirm_ok": "执行",
    "cn_confirm": (
        "即将向 /etc/pacman.conf 追加以下内容：\n\n{section}\n"
        "然后安装 archlinuxcn-keyring。\n\n"
        "修改前会备份为 {bak}，校验失败会自动回滚。是否继续？"
    ),
    "cn_merge_confirm": (
        "已存在 [archlinuxcn] 段，将向其中补充缺失的镜像行：\n\n{servers}\n\n"
        "修改前会备份为 {bak}，校验失败会自动回滚。是否继续？"
    ),
    "cn_exists": "/etc/pacman.conf 中已存在 [archlinuxcn]，将跳过写入，直接检查并安装 keyring。",
    "cn_skip_write": "已存在 [archlinuxcn]，跳过写入步骤。",
    "multilib_confirm": (
        "即将取消 /etc/pacman.conf 中 [multilib] 与其后 Include 行的注释：\n\n"
        "[multilib]\nInclude = /etc/pacman.d/mirrorlist\n\n"
        "修改前会备份为 {bak}，校验失败会自动回滚。是否继续？"
    ),
    "multilib_enabled": "[multilib] 已经是启用状态，无需修改。",
    "multilib_missing": "在 /etc/pacman.conf 中找不到 [multilib] 相关配置，无法自动启用。",
    "multilib_done": "已启用 [multilib]，重启后即可安装 lib32-* 软件包。",
    "backup_made": "已备份：{path}",
    "rollback_done": "配置校验失败，已从备份回滚：{path}",
    "refresh_note": "保险措施：刷新 pacman 数据库（pacman -Sy）",
    "file_read_err": "无法读取 {path}：{err}",
    "set_title": "设置",
    "set_lang": "界面语言",
    "set_scale": "界面缩放",
    "set_scale_auto": "自动（{value}×）",
    "set_info": "系统信息",
    "set_info_line": "发行版：{distro}\n会话：{session}\n配置文件：{cfg}",
    "set_applied": "设置已应用。",
    "wayland_only_err": (
        "检测到 Wayland 会话，但没有可用的 XWayland 显示。\n"
        "本程序基于 tkinter，需要 X11 或 XWayland。\n"
        "请启用 XWayland（多数桌面默认开启）或在 X11 会话中运行。"
    ),
    "lang_name": "中文",
}

# ------------------------------------------------------------------ 日本語
STR["ja"] = {
    "app_title": "Arch ネットワーク修復ツール",
    "tagline": "Arch Linux 系ディストリビューション向け（Manjaro を除く）",
    "btn_refresh": "ソフトのダウンロード遅延を修復",
    "btn_refresh_sub": "reflector / cachyos-rate-mirrors でミラーリストを再構築（自動判別）",
    "btn_unlock": "pacman のロックを解除",
    "btn_unlock_sub": "/var/lib/pacman/db.lck を削除（スナップショット内では中止）",
    "btn_cn": "中国ミラーを追加",
    "btn_cn_sub": "[archlinuxcn]（USTC）を追加し archlinuxcn-keyring を導入",
    "btn_multilib": "32 ビットソフトを許可",
    "btn_multilib_sub": "/etc/pacman.conf の [multilib] のコメントを解除",
    "help_btn": "?",
    "settings_btn": "設定",
    "log_title": "実行ログ",
    "status_ready": "準備完了",
    "status_busy": "実行中…",
    "status_done": "完了",
    "disclaimer_title": "免責事項",
    "disclaimer_intro": (
        "「Arch Net Fix」は Arch Linux 系ディストリビューション向けのネットワーク／ミラー修復ツールです。\n\n"
        "本ソフトウェアはフリーソフトウェアです。GNU 一般公衆利用許諾書（GPL）第 3 版、または\n"
        "（あなたが選ぶ）それ以降の版の条件に従って再配布および／または改変できます。\n\n"
        "本ソフトウェアは有用であることを願って配布されますが、いかなる保証もありません。\n"
        "品質と性能に関するすべてのリスクは利用者が負います。\n\n"
        "本ソフトウェアは root 権限を必要とし、実際にシステムを変更します：\n"
        "  • /etc/pacman.d/mirrorlist を書き換え\n"
        "  • /var/lib/pacman/db.lck を削除（pacman のロック解除）\n"
        "  • /etc/pacman.conf に [archlinuxcn] を追加し archlinuxcn-keyring を導入\n"
        "  • /etc/pacman.conf の [multilib] / Include のコメントを解除（32 ビット）\n"
        "  • 各ステップの後に pacman -Sy でデータベースを更新\n\n"
        "/etc/pacman.conf は変更前に /etc/pacman.conf.arch-net-fix.bak へ自動バックアップし、\n"
        "検証に失敗した場合は自動で元に戻します。なお pacman -Sy 単独の使用は部分更新の\n"
        "リスクがあります。完全更新は pacman -Syu を実行してください。\n\n"
        "データの損失、システムの破損、その他間接的な損害について作者は責任を負いません。\n"
        "ご自身の判断と責任でご使用ください。\n\n"
        "続行する前に、以下の GNU GPL 第 15 条・第 16 条の原文をお読みください：\n\n"
    ),
    "agree": "同意して続行",
    "decline": "同意しない（終了）",
    "decline_msg": "免責事項に同意しない限り本ソフトウェアを使用できません。",
    "lang_title": "言語の選択",
    "lang_prompt": "UI の言語を選んでください：",
    "ok": "OK",
    "cancel": "キャンセル",
    "close": "閉じる",
    "apply": "適用",
    "about_title": "これは何？",
    "about_body": (
        "Arch 系ディストリビューション向けのネットワーク修復ツールです。\n\n"
        "できること：\n"
        "  • ダウンロード遅延の修復：ミラーを最適化（Arch → reflector、CachyOS →\n"
        "    cachyos-rate-mirrors）し /etc/pacman.d/mirrorlist を再生成。\n"
        "  • pacman のロック解除：db.lck を削除。スナップショット（overlay）内では中止。\n"
        "  • 中国ミラーの追加：[archlinuxcn] を pacman.conf に追加し keyring を導入。\n"
        "  • 32 ビットソフトの許可：[multilib] / Include のコメントを解除。\n\n"
        "安全策：各ステップ後に pacman -Sy、変更前にバックアップ、検証失敗時は自動復元。\n"
        "セッション：X11 / Wayland（XWayland）を自動判別、設定で表示倍率を調整できます。\n\n"
        "本ソフトウェアは GNU 一般公衆利用許諾書第 3 版（GPL-3.0-or-later）に従います。\n"
        "自由に使用・研究・改変・再配布できますが、いかなる保証もありません。\n\n"
        "ライセンス全文：https://www.gnu.org/licenses/gpl-3.0.txt"
    ),
    "btn_lang": "言語",
    "lang_saved": "言語を {lang} に設定しました。",
    "pw_title": "root 権限が必要です",
    "pw_prompt": "本ソフトウェアに root 権限を与えるため、パスワードを入力してください：",
    "pw_empty": "パスワードを入力してください。",
    "pw_wrong": "パスワードが違うか、認証がキャンセルされました。",
    "done_title": "完了",
    "done_ok": "タスクが終了しました（終了コード {code}）。",
    "done_fail": "タスクは終了しましたが、エラーが返されました（終了コード {code}）。ログを確認してください。",
    "err_title": "エラー",
    "busy_msg": "タスクを実行中です。しばらくお待ちください。",
    "need_pkg": "{prog} が見つかりません。先にインストールしてください：sudo pacman -S {prog}",
    "overlay_blocked_title": "操作を中止しました",
    "overlay_blocked_msg": (
        "スナップショット内にいます！\n\n"
        "ルートファイルシステムが overlay（スナップショット環境）です。再起動して通常の\n"
        "起動エントリに入ってから再試行してください。\n\n"
        "findmnt の出力：\n{out}"
    ),
    "unlock_none": "/var/lib/pacman/db.lck が見つかりません。解除は不要です。",
    "unsupported_title": "サポートされていないディストリビューション",
    "unsupported_msg": "{name} を検出しました。本ソフトウェアは Manjaro をサポートしません。",
    "distro_ok": "検出したシステム：{name}",
    "distro_warn": "{name} を検出（Arch として実行しますが、適用できない場合があります）",
    "session_x11": "セッション：X11",
    "session_wayland_x": "セッション：Wayland（XWayland）",
    "session_wayland": "セッション：Wayland",
    "session_unknown": "セッション：不明",
    "confirm_title": "操作の確認",
    "confirm_ok": "実行",
    "cn_confirm": (
        "/etc/pacman.conf に次を追加します：\n\n{section}\n"
        "その後 archlinuxcn-keyring を導入します。\n\n"
        "変更前に {bak} へバックアップし、検証に失敗したら自動復元します。続行しますか？"
    ),
    "cn_merge_confirm": (
        "[archlinuxcn] は既に存在します。不足しているミラー行を追加します：\n\n{servers}\n\n"
        "変更前に {bak} へバックアップし、検証に失敗したら自動復元します。続行しますか？"
    ),
    "cn_exists": "[archlinuxcn] は既に存在します。書き込みを飛ばして keyring を確認・導入します。",
    "cn_skip_write": "[archlinuxcn] が既にあるため書き込みを省略します。",
    "multilib_confirm": (
        "/etc/pacman.conf の [multilib] とその次の Include 行のコメントを解除します：\n\n"
        "[multilib]\nInclude = /etc/pacman.d/mirrorlist\n\n"
        "変更前に {bak} へバックアップし、検証に失敗したら自動復元します。続行しますか？"
    ),
    "multilib_enabled": "[multilib] は既に有効です。変更は不要です。",
    "multilib_missing": "/etc/pacman.conf に [multilib] の記述が見つからないため自動有効化できません。",
    "multilib_done": "[multilib] を有効にしました。再起動後 lib32-* を導入できます。",
    "backup_made": "バックアップ：{path}",
    "rollback_done": "検証に失敗したためバックアップから復元しました：{path}",
    "refresh_note": "安全策：pacman データベースを更新（pacman -Sy）",
    "file_read_err": "{path} を読み込めません：{err}",
    "set_title": "設定",
    "set_lang": "表示言語",
    "set_scale": "表示倍率",
    "set_scale_auto": "自動（{value}×）",
    "set_info": "システム情報",
    "set_info_line": "ディストリビューション：{distro}\nセッション：{session}\n設定ファイル：{cfg}",
    "set_applied": "設定を適用しました。",
    "wayland_only_err": (
        "Wayland セッションですが、利用可能な XWayland ディスプレイがありません。\n"
        "本プログラムは tkinter ベースのため X11 / XWayland が必要です。\n"
        "XWayland を有効にするか、X11 セッションで実行してください。"
    ),
    "lang_name": "日本語",
}

# ------------------------------------------------------------------ English
STR["en"] = {
    "app_title": "Arch Net Fix",
    "tagline": "For Arch Linux based distributions (except Manjaro)",
    "btn_refresh": "Fix slow downloads",
    "btn_refresh_sub": "Rebuild the mirrorlist with reflector / cachyos-rate-mirrors",
    "btn_unlock": "Unlock pacman",
    "btn_unlock_sub": "Remove /var/lib/pacman/db.lck (refused inside a snapshot)",
    "btn_cn": "Add Chinese mirrors",
    "btn_cn_sub": "Append [archlinuxcn] (USTC) and install archlinuxcn-keyring",
    "btn_multilib": "Allow 32-bit software",
    "btn_multilib_sub": "Uncomment [multilib] in /etc/pacman.conf to enable 32-bit packages",
    "help_btn": "?",
    "settings_btn": "Settings",
    "log_title": "Output log",
    "status_ready": "Ready",
    "status_busy": "Running…",
    "status_done": "Done",
    "disclaimer_title": "Disclaimer",
    "disclaimer_intro": (
        "\"Arch Net Fix\" is a small network / mirror repair helper for Arch Linux based\n"
        "distributions.\n\n"
        "This program is free software: you may redistribute it and/or modify it under the\n"
        "terms of the GNU General Public License (GPL) version 3, or (at your option) any\n"
        "later version, as published by the Free Software Foundation.\n\n"
        "This program is distributed in the hope that it will be useful, but WITHOUT ANY\n"
        "WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A\n"
        "PARTICULAR PURPOSE. The entire risk as to the quality and performance of the\n"
        "program is with you.\n\n"
        "The program needs root privileges and really does modify your system:\n"
        "  - rewrites /etc/pacman.d/mirrorlist (Arch: reflector, CachyOS: cachyos-rate-mirrors)\n"
        "  - deletes /var/lib/pacman/db.lck (to unlock pacman)\n"
        "  - appends an [archlinuxcn] repository block to /etc/pacman.conf and installs\n"
        "    archlinuxcn-keyring\n"
        "  - uncomments [multilib] / Include in /etc/pacman.conf (32-bit packages)\n"
        "  - runs pacman -Sy after every step to refresh the package databases\n\n"
        "/etc/pacman.conf is backed up to /etc/pacman.conf.arch-net-fix.bak before changes\n"
        "and automatically restored if the new configuration fails to verify. Note that\n"
        "using pacman -Sy alone can cause partial upgrades; run pacman -Syu for a full\n"
        "upgrade when needed.\n\n"
        "The author is not liable for data loss, system damage or any other damage.\n"
        "Use your own judgement and use at your own risk.\n\n"
        "Before continuing, please read sections 15 and 16 of the GNU GPL below:\n\n"
    ),
    "agree": "I have read and agree",
    "decline": "Decline and exit",
    "decline_msg": "You must accept the disclaimer to use this software.",
    "lang_title": "Choose a language",
    "lang_prompt": "Select the interface language:",
    "ok": "OK",
    "cancel": "Cancel",
    "close": "Close",
    "apply": "Apply",
    "about_title": "What is this?",
    "about_body": (
        "A small network repair tool for Arch based distributions.\n\n"
        "It does four things:\n"
        "  - Fix slow downloads: pick the right mirror optimizer\n"
        "    (Arch Linux -> reflector, CachyOS -> cachyos-rate-mirrors).\n"
        "  - Unlock pacman: delete /var/lib/pacman/db.lck, refused inside a snapshot.\n"
        "  - Add Chinese mirrors: append [archlinuxcn] to /etc/pacman.conf and install\n"
        "    the keyring.\n"
        "  - Allow 32-bit software: uncomment [multilib] / Include in pacman.conf.\n\n"
        "Safety: pacman -Sy after every step, backup before config changes and an\n"
        "automatic rollback if verification fails.\n"
        "Sessions: X11 / Wayland (XWayland) are detected automatically, UI scaling can be\n"
        "adjusted in the settings.\n\n"
        "This software is licensed under the GNU General Public License v3\n"
        "(GPL-3.0-or-later), with no warranty of any kind.\n\n"
        "Full license text: https://www.gnu.org/licenses/gpl-3.0.txt"
    ),
    "btn_lang": "Language",
    "lang_saved": "Interface language set to {lang}.",
    "pw_title": "Root privileges required",
    "pw_prompt": "Enter your password to grant this program root privileges:",
    "pw_empty": "The password cannot be empty.",
    "pw_wrong": "Wrong password, or authorization was cancelled.",
    "done_title": "Finished",
    "done_ok": "Task finished (exit code {code}).",
    "done_fail": "Task finished with an error (exit code {code}). Check the log.",
    "err_title": "Error",
    "busy_msg": "A task is already running, please wait.",
    "need_pkg": "{prog} not found. Install it first: sudo pacman -S {prog}",
    "overlay_blocked_title": "Action blocked",
    "overlay_blocked_msg": (
        "You are inside a snapshot!\n\n"
        "The root filesystem is overlay (snapshot environment). Reboot into the normal\n"
        "boot entry and try again.\n\n"
        "findmnt output:\n{out}"
    ),
    "unlock_none": "/var/lib/pacman/db.lck not found, nothing to unlock.",
    "unsupported_title": "Unsupported distribution",
    "unsupported_msg": "Detected {name}. Manjaro is not supported by this software.",
    "distro_ok": "Detected system: {name}",
    "distro_warn": "Detected {name} (running the Arch Linux way, may not apply)",
    "session_x11": "Session: X11",
    "session_wayland_x": "Session: Wayland (XWayland)",
    "session_wayland": "Session: Wayland",
    "session_unknown": "Session: unknown",
    "confirm_title": "Confirm action",
    "confirm_ok": "Run",
    "cn_confirm": (
        "The following block will be appended to /etc/pacman.conf:\n\n{section}\n"
        "Then archlinuxcn-keyring will be installed.\n\n"
        "A backup is written to {bak} first and restored automatically if verification\n"
        "fails. Continue?"
    ),
    "cn_merge_confirm": (
        "An [archlinuxcn] block already exists; the missing mirror lines will be added:\n\n"
        "{servers}\n\n"
        "A backup is written to {bak} first and restored automatically if verification\n"
        "fails. Continue?"
    ),
    "cn_exists": "[archlinuxcn] already exists in /etc/pacman.conf, skipping the write and installing the keyring.",
    "cn_skip_write": "[archlinuxcn] already present, write step skipped.",
    "multilib_confirm": (
        "These lines in /etc/pacman.conf will be uncommented:\n\n"
        "[multilib]\nInclude = /etc/pacman.d/mirrorlist\n\n"
        "A backup is written to {bak} first and restored automatically if verification\n"
        "fails. Continue?"
    ),
    "multilib_enabled": "[multilib] is already enabled, nothing to do.",
    "multilib_missing": "No [multilib] entry found in /etc/pacman.conf, cannot enable it automatically.",
    "multilib_done": "[multilib] enabled. After a reboot you can install lib32-* packages.",
    "backup_made": "Backup written: {path}",
    "rollback_done": "Verification failed, restored from backup: {path}",
    "refresh_note": "Safety step: refreshing package databases (pacman -Sy)",
    "file_read_err": "Cannot read {path}: {err}",
    "set_title": "Settings",
    "set_lang": "Interface language",
    "set_scale": "UI scaling",
    "set_scale_auto": "Auto ({value}×)",
    "set_info": "System information",
    "set_info_line": "Distribution: {distro}\nSession: {session}\nConfig file: {cfg}",
    "set_applied": "Settings applied.",
    "wayland_only_err": (
        "A Wayland session was detected but no XWayland display is available.\n"
        "This program is built on tkinter and needs X11 or XWayland.\n"
        "Please enable XWayland (usually on by default) or run in an X11 session."
    ),
    "lang_name": "English",
}

# ------------------------------------------------------------------ Русский
STR["ru"] = {
    "app_title": "Arch Net Fix",
    "tagline": "Для дистрибутивов на базе Arch Linux (кроме Manjaro)",
    "btn_refresh": "Исправить медленную загрузку",
    "btn_refresh_sub": "Пересобрать список зеркал: reflector / cachyos-rate-mirrors",
    "btn_unlock": "Разблокировать pacman",
    "btn_unlock_sub": "Удалить /var/lib/pacman/db.lck (в снимке системы запрещено)",
    "btn_cn": "Добавить китайские зеркала",
    "btn_cn_sub": "Добавить [archlinuxcn] (USTC) и установить archlinuxcn-keyring",
    "btn_multilib": "Разрешить 32-битные программы",
    "btn_multilib_sub": "Раскомментировать [multilib] в /etc/pacman.conf",
    "help_btn": "?",
    "settings_btn": "Настройки",
    "log_title": "Журнал вывода",
    "status_ready": "Готово к работе",
    "status_busy": "Выполняется…",
    "status_done": "Готово",
    "disclaimer_title": "Отказ от гарантий",
    "disclaimer_intro": (
        "«Arch Net Fix» — небольшой инструмент для починки сети и зеркал в дистрибутивах\n"
        "на базе Arch Linux.\n\n"
        "Это свободное программное обеспечение: вы можете распространять и/или изменять его\n"
        "на условиях GNU General Public License (GPL) версии 3 или (по вашему выбору) любой\n"
        "более поздней версии.\n\n"
        "Программа распространяется в надежде, что она будет полезной, но БЕЗ КАКИХ-ЛИБО\n"
        "ГАРАНТИЙ, даже без подразумеваемых гарантий товарной пригодности.\n\n"
        "Программа требует прав root и реально изменяет систему:\n"
        "  • перезаписывает /etc/pacman.d/mirrorlist\n"
        "  • удаляет /var/lib/pacman/db.lck (разблокировка pacman)\n"
        "  • добавляет раздел [archlinuxcn] в /etc/pacman.conf и ставит archlinuxcn-keyring\n"
        "  • раскомментирует [multilib] / Include (32-битные пакеты)\n"
        "  • выполняет pacman -Sy после каждого шага\n\n"
        "Перед изменением /etc/pacman.conf создаётся резервная копия\n"
        "/etc/pacman.conf.arch-net-fix.bak, при неудачной проверке всё откатывается.\n"
        "Учтите: использование только pacman -Sy может привести к частичному обновлению;\n"
        "для полного обновления используйте pacman -Syu.\n\n"
        "Автор не несёт ответственности за потерю данных или повреждение системы.\n"
        "Используйте на свой риск.\n\n"
        "Перед продолжением прочитайте разделы 15 и 16 GNU GPL ниже:\n\n"
    ),
    "agree": "Прочитал(а) и согласен(на)",
    "decline": "Не согласен, выйти",
    "decline_msg": "Чтобы пользоваться программой, нужно принять условия.",
    "lang_title": "Выбор языка",
    "lang_prompt": "Выберите язык интерфейса:",
    "ok": "ОК",
    "cancel": "Отмена",
    "close": "Закрыть",
    "apply": "Применить",
    "about_title": "Что это?",
    "about_body": (
        "Небольшой инструмент для починки сети в дистрибутивах на базе Arch.\n\n"
        "Четыре функции:\n"
        "  • Исправление медленной загрузки: reflector (Arch) или\n"
        "    cachyos-rate-mirrors (CachyOS).\n"
        "  • Разблокировка pacman: удаляет db.lck; внутри снимка (overlay) отказывает.\n"
        "  • Китайские зеркала: добавляет [archlinuxcn] и ставит keyring.\n"
        "  • 32-битные программы: раскомментирует [multilib] / Include.\n\n"
        "Безопасность: pacman -Sy после каждого шага, резервная копия перед правкой\n"
        "конфигурации и автоматический откат при ошибке проверки.\n"
        "Сессии: X11 / Wayland (XWayland) определяются автоматически, масштаб интерфейса\n"
        "настраивается в параметрах.\n\n"
        "Программа распространяется под GNU General Public License v3\n"
        "(GPL-3.0-or-later), без каких-либо гарантий.\n\n"
        "Полный текст лицензии: https://www.gnu.org/licenses/gpl-3.0.txt"
    ),
    "btn_lang": "Язык",
    "lang_saved": "Язык интерфейса: {lang}.",
    "pw_title": "Нужны права root",
    "pw_prompt": "Введите пароль, чтобы дать программе права root:",
    "pw_empty": "Пароль не может быть пустым.",
    "pw_wrong": "Неверный пароль или авторизация отменена.",
    "done_title": "Задача завершена",
    "done_ok": "Задача выполнена (код возврата {code}).",
    "done_fail": "Задача завершилась с ошибкой (код возврата {code}). Смотрите журнал.",
    "err_title": "Ошибка",
    "busy_msg": "Уже выполняется задача, подождите.",
    "need_pkg": "{prog} не найден. Сначала установите: sudo pacman -S {prog}",
    "overlay_blocked_title": "Действие заблокировано",
    "overlay_blocked_msg": (
        "Вы находитесь внутри снимка!\n\n"
        "Корневая файловая система — overlay (окружение снимка). Перезагрузитесь в обычную\n"
        "запись загрузки и повторите попытку.\n\n"
        "Вывод findmnt:\n{out}"
    ),
    "unlock_none": "/var/lib/pacman/db.lck не найден, разблокировка не требуется.",
    "unsupported_title": "Неподдерживаемый дистрибутив",
    "unsupported_msg": "Обнаружен {name}. Manjaro программой не поддерживается.",
    "distro_ok": "Обнаружена система: {name}",
    "distro_warn": "Обнаружен {name} (используется путь Arch Linux, может не подойти)",
    "session_x11": "Сессия: X11",
    "session_wayland_x": "Сессия: Wayland (XWayland)",
    "session_wayland": "Сессия: Wayland",
    "session_unknown": "Сессия: неизвестна",
    "confirm_title": "Подтверждение",
    "confirm_ok": "Выполнить",
    "cn_confirm": (
        "В /etc/pacman.conf будет добавлен блок:\n\n{section}\n"
        "Затем будет установлен archlinuxcn-keyring.\n\n"
        "Перед этим создаётся копия в {bak}; при ошибке проверки всё откатывается.\n"
        "Продолжить?"
    ),
    "cn_merge_confirm": (
        "Раздел [archlinuxcn] уже есть — будут добавлены недостающие строки зеркал:\n\n"
        "{servers}\n\n"
        "Перед этим создаётся копия в {bak}; при ошибке проверки всё откатывается.\n"
        "Продолжить?"
    ),
    "cn_exists": "[archlinuxcn] уже есть в /etc/pacman.conf — запись пропускается, ставим keyring.",
    "cn_skip_write": "[archlinuxcn] уже есть, шаг записи пропущен.",
    "multilib_confirm": (
        "В /etc/pacman.conf будут раскомментированы строки:\n\n"
        "[multilib]\nInclude = /etc/pacman.d/mirrorlist\n\n"
        "Перед этим создаётся копия в {bak}; при ошибке проверки всё откатывается.\n"
        "Продолжить?"
    ),
    "multilib_enabled": "[multilib] уже включён, изменений не требуется.",
    "multilib_missing": "В /etc/pacman.conf нет строки [multilib], автоматически включить нельзя.",
    "multilib_done": "[multilib] включён. После перезагрузки можно ставить пакеты lib32-*.",
    "backup_made": "Создана копия: {path}",
    "rollback_done": "Проверка не удалась, выполнен откат из копии: {path}",
    "refresh_note": "Страховка: обновление баз данных pacman (pacman -Sy)",
    "file_read_err": "Не удаётся прочитать {path}: {err}",
    "set_title": "Настройки",
    "set_lang": "Язык интерфейса",
    "set_scale": "Масштаб интерфейса",
    "set_scale_auto": "Авто ({value}×)",
    "set_info": "Системная информация",
    "set_info_line": "Дистрибутив: {distro}\nСессия: {session}\nФайл настроек: {cfg}",
    "set_applied": "Настройки применены.",
    "wayland_only_err": (
        "Обнаружена сессия Wayland, но доступного XWayland-дисплея нет.\n"
        "Программа основана на tkinter и требует X11 или XWayland.\n"
        "Включите XWayland или запустите в сессии X11."
    ),
    "lang_name": "Русский",
}

# ------------------------------------------------------------------ Italiano
STR["it"] = {
    "app_title": "Arch Net Fix",
    "tagline": "Per distribuzioni basate su Arch Linux (esclusa Manjaro)",
    "btn_refresh": "Ripara i download lenti",
    "btn_refresh_sub": "Rigenera i mirror con reflector / cachyos-rate-mirrors",
    "btn_unlock": "Sblocca pacman",
    "btn_unlock_sub": "Rimuove /var/lib/pacman/db.lck (bloccato negli snapshot)",
    "btn_cn": "Aggiungi mirror cinesi",
    "btn_cn_sub": "Aggiunge [archlinuxcn] (USTC) e installa archlinuxcn-keyring",
    "btn_multilib": "Consenti software a 32 bit",
    "btn_multilib_sub": "Decommenta [multilib] in /etc/pacman.conf",
    "help_btn": "?",
    "settings_btn": "Impostazioni",
    "log_title": "Registro di output",
    "status_ready": "Pronto",
    "status_busy": "In esecuzione…",
    "status_done": "Fatto",
    "disclaimer_title": "Avvertenza legale",
    "disclaimer_intro": (
        "«Arch Net Fix» è un piccolo strumento per riparare rete e mirror nelle distribuzioni\n"
        "basate su Arch Linux.\n\n"
        "È software libero: puoi ridistribuirlo e/o modificarlo secondo i termini della GNU\n"
        "General Public License (GPL) versione 3, o (a tua scelta) qualsiasi versione successiva.\n\n"
        "È distribuito nella speranza che sia utile, ma SENZA ALCUNA GARANZIA, nemmeno la\n"
        "garanzia implicita di commerciabilità o idoneità a uno scopo particolare.\n\n"
        "Il programma richiede i privilegi di root e modifica davvero il sistema:\n"
        "  • riscrive /etc/pacman.d/mirrorlist\n"
        "  • elimina /var/lib/pacman/db.lck (sblocco di pacman)\n"
        "  • aggiunge il blocco [archlinuxcn] in /etc/pacman.conf e installa il keyring\n"
        "  • decommenta [multilib] / Include (pacchetti a 32 bit)\n"
        "  • esegue pacman -Sy dopo ogni passo\n\n"
        "Prima delle modifiche /etc/pacman.conf viene salvato in\n"
        "/etc/pacman.conf.arch-net-fix.bak e ripristinato se la verifica fallisce.\n"
        "Nota: usare solo pacman -Sy può causare aggiornamenti parziali; per un\n"
        "aggiornamento completo usa pacman -Syu.\n\n"
        "L'autore non è responsabile per perdita di dati o danni al sistema.\n"
        "Usa a tuo rischio.\n\n"
        "Prima di continuare, leggi le sezioni 15 e 16 della GNU GPL qui sotto:\n\n"
    ),
    "agree": "Ho letto e accetto",
    "decline": "Rifiuto ed esco",
    "decline_msg": "Per usare questo software devi accettare l'avvertenza.",
    "lang_title": "Scegli la lingua",
    "lang_prompt": "Seleziona la lingua dell'interfaccia:",
    "ok": "OK",
    "cancel": "Annulla",
    "close": "Chiudi",
    "apply": "Applica",
    "about_title": "Che cos'è?",
    "about_body": (
        "Uno strumento per riparare la rete nelle distribuzioni basate su Arch.\n\n"
        "Quattro funzioni:\n"
        "  • Ripara i download lenti: reflector (Arch) o cachyos-rate-mirrors (CachyOS).\n"
        "  • Sblocca pacman: elimina db.lck, bloccato dentro uno snapshot.\n"
        "  • Mirror cinesi: aggiunge [archlinuxcn] e installa il keyring.\n"
        "  • Software a 32 bit: decommenta [multilib] / Include.\n\n"
        "Sicurezza: pacman -Sy dopo ogni passo, backup prima delle modifiche e\n"
        "ripristino automatico se la verifica fallisce.\n"
        "Sessioni: X11 / Wayland (XWayland) rilevate automaticamente, la scala\n"
        "dell'interfaccia si regola nelle impostazioni.\n\n"
        "Questo software è distribuito con GNU General Public License v3\n"
        "(GPL-3.0-or-later), senza alcuna garanzia.\n\n"
        "Testo completo della licenza: https://www.gnu.org/licenses/gpl-3.0.txt"
    ),
    "btn_lang": "Lingua",
    "lang_saved": "Lingua impostata su {lang}.",
    "pw_title": "Servono i privilegi di root",
    "pw_prompt": "Inserisci la password per concedere i privilegi di root al programma:",
    "pw_empty": "La password non può essere vuota.",
    "pw_wrong": "Password errata o autorizzazione annullata.",
    "done_title": "Operazione conclusa",
    "done_ok": "Operazione conclusa (codice di uscita {code}).",
    "done_fail": "Operazione conclusa con errore (codice di uscita {code}). Controlla il registro.",
    "err_title": "Errore",
    "busy_msg": "Un'operazione è già in corso, attendi.",
    "need_pkg": "{prog} non trovato. Installalo prima: sudo pacman -S {prog}",
    "overlay_blocked_title": "Azione bloccata",
    "overlay_blocked_msg": (
        "Sei dentro uno snapshot!\n\n"
        "Il filesystem di root è overlay (ambiente snapshot). Riavvia entrando nella voce di\n"
        "avvio normale e riprova.\n\n"
        "Output di findmnt:\n{out}"
    ),
    "unlock_none": "/var/lib/pacman/db.lck non trovato: nessuno sblocco necessario.",
    "unsupported_title": "Distribuzione non supportata",
    "unsupported_msg": "Rilevato {name}. Manjaro non è supportato da questo software.",
    "distro_ok": "Sistema rilevato: {name}",
    "distro_warn": "Rilevato {name} (procedo come Arch Linux, potrebbe non applicarsi)",
    "session_x11": "Sessione: X11",
    "session_wayland_x": "Sessione: Wayland (XWayland)",
    "session_wayland": "Sessione: Wayland",
    "session_unknown": "Sessione: sconosciuta",
    "confirm_title": "Conferma operazione",
    "confirm_ok": "Esegui",
    "cn_confirm": (
        "In /etc/pacman.conf sarà aggiunto:\n\n{section}\n"
        "Poi verrà installato archlinuxcn-keyring.\n\n"
        "Prima viene creato un backup in {bak} e ripristinato se la verifica fallisce.\n"
        "Continuare?"
    ),
    "cn_merge_confirm": (
        "Il blocco [archlinuxcn] esiste già; saranno aggiunte le righe dei mirror mancanti:\n\n"
        "{servers}\n\n"
        "Prima viene creato un backup in {bak} e ripristinato se la verifica fallisce.\n"
        "Continuare?"
    ),
    "cn_exists": "[archlinuxcn] è già presente in /etc/pacman.conf: salto la scrittura e installo il keyring.",
    "cn_skip_write": "[archlinuxcn] già presente, passo di scrittura saltato.",
    "multilib_confirm": (
        "In /etc/pacman.conf saranno decommentate queste righe:\n\n"
        "[multilib]\nInclude = /etc/pacman.d/mirrorlist\n\n"
        "Prima viene creato un backup in {bak} e ripristinato se la verifica fallisce.\n"
        "Continuare?"
    ),
    "multilib_enabled": "[multilib] è già attivo, nessuna modifica necessaria.",
    "multilib_missing": "Nessuna voce [multilib] in /etc/pacman.conf: impossibile attivarlo.",
    "multilib_done": "[multilib] attivato. Dopo il riavvio puoi installare pacchetti lib32-*.",
    "backup_made": "Backup creato: {path}",
    "rollback_done": "Verifica fallita, ripristinato dal backup: {path}",
    "refresh_note": "Misura di sicurezza: aggiorno i database pacman (pacman -Sy)",
    "file_read_err": "Impossibile leggere {path}: {err}",
    "set_title": "Impostazioni",
    "set_lang": "Lingua dell'interfaccia",
    "set_scale": "Scala dell'interfaccia",
    "set_scale_auto": "Automatica ({value}×)",
    "set_info": "Informazioni di sistema",
    "set_info_line": "Distribuzione: {distro}\nSessione: {session}\nFile di configurazione: {cfg}",
    "set_applied": "Impostazioni applicate.",
    "wayland_only_err": (
        "Rilevata una sessione Wayland ma nessun display XWayland disponibile.\n"
        "Questo programma usa tkinter e richiede X11 o XWayland.\n"
        "Abilita XWayland (di solito attivo) o avvia una sessione X11."
    ),
    "lang_name": "Italiano",
}

DEFAULT_LANG = "en"


def tr(lang_code: str, key: str, **kwargs) -> str:
    table = STR.get(lang_code) or STR[DEFAULT_LANG]
    text = table.get(key) or STR[DEFAULT_LANG].get(key) or key
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return text
    return text


def guess_system_lang() -> str:
    """首次运行时按 locale 猜一个界面语言（免责声明阶段用）。"""
    loc = " ".join(
        os.environ.get(k, "") for k in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE")
    ).lower()
    for code in ("zh", "ja", "ru", "it"):
        if re.search(r"(^|[:_.@-])%s($|[_.@-])" % code, loc):
            return code
    return DEFAULT_LANG


def lang_display(code: str) -> str:
    for c, name in LANGUAGES:
        if c == code:
            return name
    return code


# --------------------------------------------------------------------------- #
# 主题
# --------------------------------------------------------------------------- #

BG = "#f3f5f8"
CARD = "#ffffff"
CARD_HOVER = "#f6f9ff"
INK = "#182231"
SUB = "#5c6b7c"
ACCENT = "#2f6fed"
ACCENT_DOWN = "#1f55c4"
HEADER = "#182231"
HEADER_SUB = "#93a6bb"
LINE = "#dfe5ee"
LOG_BG = "#111a24"
LOG_FG = "#c6d5e4"
WARN = "#b3541a"
OK = "#15803d"


def _font(size: int = 11, weight: str = "normal", mono: bool = False):
    """基于 Tk 命名字体派生，保证在任何语言环境下都有字形。"""
    try:
        base = tkfont.nametofont("TkFixedFont" if mono else "TkDefaultFont").copy()
    except Exception:  # pragma: no cover
        return ("TkDefaultFont", size, weight)
    base.configure(size=size, weight=weight)
    return base


class Fonts:
    """持有字体对象（避免被 GC 回收），并按界面缩放比放大。"""

    def __init__(self, scale: float = 1.0) -> None:
        self.scale = max(0.8, min(3.0, float(scale or 1.0)))

        def s(size: int) -> int:
            return max(8, int(round(size * self.scale)))

        self.title = _font(s(17), "bold")
        self.header_sub = _font(s(10))
        self.body = _font(s(11))
        self.small = _font(s(10))
        self.bold = _font(s(11), "bold")
        self.btn_title = _font(s(13), "bold")
        self.btn_sub = _font(s(10))
        self.mono = _font(s(10), mono=True)
        self.big_q = _font(s(13), "bold")


# --------------------------------------------------------------------------- #
# 通用控件
# --------------------------------------------------------------------------- #

def center_window(win, parent=None, session=None) -> None:
    win.update_idletasks()
    w = max(win.winfo_reqwidth(), 380)
    h = max(win.winfo_reqheight(), 220)
    pure_wayland = bool(session and session.get("type") == "wayland"
                        and not session.get("xwayland"))
    if pure_wayland:
        # 纯 Wayland 下位置由合成器决定，只给尺寸
        win.geometry(f"{w}x{h}")
        return
    if parent is not None and parent.winfo_ismapped():
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        x = px + (pw - w) // 2
        y = py + (ph - h) // 3
    else:
        x = (win.winfo_screenwidth() - w) // 2
        y = (win.winfo_screenheight() - h) // 3
    win.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")


def make_button(parent, text, command, primary=True, font=None, padx=18, pady=8, width=None):
    if primary:
        btn = tk.Button(
            parent, text=text, command=command,
            bg=ACCENT, fg="#ffffff", activebackground=ACCENT_DOWN,
            activeforeground="#ffffff", relief="flat", bd=0, cursor="hand2",
            padx=padx, pady=pady, font=font, highlightthickness=0,
        )
    else:
        btn = tk.Button(
            parent, text=text, command=command,
            bg=CARD, fg=INK, activebackground=LINE,
            activeforeground=INK, relief="flat", bd=0, cursor="hand2",
            padx=padx, pady=pady, font=font, highlightthickness=1,
            highlightbackground=LINE, highlightcolor=LINE,
        )
    if width:
        btn.configure(width=width)
    return btn


class CardButton:
    """大按钮卡片：标题 + 说明（内部包一个 tk.Frame，便于无 tk 环境下导入模块）。"""

    def __init__(self, parent, fonts: Fonts, title: str, subtitle: str, command):
        self.command = command
        self.enabled = True
        self.fonts = fonts

        self.frame = tk.Frame(parent, bg=CARD, highlightthickness=1,
                              highlightbackground=LINE, cursor="hand2")
        inner = tk.Frame(self.frame, bg=CARD)
        inner.pack(fill="both", expand=True, padx=16, pady=11)

        self.title_lbl = tk.Label(inner, text=title, font=fonts.btn_title, bg=CARD,
                                  fg=INK, anchor="w", justify="left")
        self.title_lbl.pack(fill="x")
        self.sub_lbl = tk.Label(inner, text=subtitle, font=fonts.btn_sub, bg=CARD,
                                fg=SUB, anchor="w", justify="left", wraplength=520)
        self.sub_lbl.pack(fill="x", pady=(3, 0))

        self._parts = (self.frame, inner, self.title_lbl, self.sub_lbl)
        for widget in self._parts:
            widget.bind("<Button-1>", self._on_click)
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)

        self.frame.bind("<Configure>", self._on_configure)

    def pack(self, **kwargs):
        self.frame.pack(**kwargs)
        return self

    def _on_configure(self, event) -> None:
        self.sub_lbl.configure(wraplength=max(event.width - 40, 200))

    def _paint(self, bg: str, border: str) -> None:
        for widget in self._parts:
            widget.configure(bg=bg)
        self.frame.configure(highlightbackground=border)

    def _on_enter(self, _event=None) -> None:
        if self.enabled:
            self._paint(CARD_HOVER, ACCENT)

    def _on_leave(self, _event=None) -> None:
        if self.enabled:
            self._paint(CARD, LINE)

    def _on_click(self, _event=None) -> None:
        if self.enabled:
            self.command()

    def set_enabled(self, value: bool) -> None:
        self.enabled = bool(value)
        self.frame.configure(cursor="hand2" if value else "arrow")
        if value:
            self._paint(CARD, LINE)
            self.title_lbl.configure(fg=INK)
        else:
            self._paint("#f0f2f5", LINE)
            self.title_lbl.configure(fg=SUB)


def text_dialog(parent, title: str, body: str, buttons, fonts: Fonts,
                width: int = 74, height: int = 18, default=None,
                session=None, mono: bool = False):
    """通用文本对话框。buttons = [(返回值, 标签, 是否主按钮), ...]"""
    top = tk.Toplevel(parent)
    top.title(title)
    top.configure(bg=BG)
    top.transient(parent)
    top.resizable(True, True)

    outer = tk.Frame(top, bg=BG, padx=20, pady=16)
    outer.pack(fill="both", expand=True)

    tk.Label(outer, text=title, font=fonts.title, bg=BG, fg=INK, anchor="w").pack(fill="x")

    text = tk.Text(outer, wrap="word", width=width, height=height,
                   font=fonts.mono if mono else fonts.body,
                   bg="#ffffff", fg=INK, relief="flat", padx=12, pady=10,
                   highlightthickness=1, highlightbackground=LINE,
                   spacing1=2, spacing3=3)
    text.insert("1.0", body)
    text.configure(state="disabled")
    text.pack(fill="both", expand=True, pady=(12, 12))

    def _select_all(_event=None):
        text.tag_add("sel", "1.0", "end-1c")
        return "break"

    text.bind("<Control-a>", _select_all)

    result = {"value": default}

    def finish(value):
        result["value"] = value
        try:
            top.grab_release()
        except tk.TclError:
            pass
        top.destroy()

    bar = tk.Frame(outer, bg=BG)
    bar.pack(fill="x")

    for value, label, primary in reversed(list(buttons)):
        btn = make_button(bar, label, lambda v=value: finish(v),
                          primary=primary, font=fonts.body, padx=16, pady=7)
        btn.pack(side="right", padx=(8, 0))

    top.protocol("WM_DELETE_WINDOW", lambda: finish(default))
    top.bind("<Escape>", lambda e: finish(default))
    center_window(top, parent, session)
    try:
        top.grab_set()
        top.focus_force()
    except tk.TclError:
        pass
    top.wait_window()
    return result["value"]


def ask_password(parent, fonts: Fonts, lang: str, session=None):
    """密码输入框；取消返回 None。"""
    top = tk.Toplevel(parent)
    top.title(tr(lang, "pw_title"))
    top.configure(bg=BG)
    top.transient(parent)
    top.resizable(False, False)

    outer = tk.Frame(top, bg=BG, padx=22, pady=18)
    outer.pack(fill="both", expand=True)
    tk.Label(outer, text=tr(lang, "pw_title"), font=fonts.title, bg=BG, fg=INK,
             anchor="w").pack(fill="x")
    tk.Label(outer, text=tr(lang, "pw_prompt"), font=fonts.body, bg=BG, fg=SUB,
             anchor="w", justify="left", wraplength=420).pack(fill="x", pady=(8, 10))

    entry = tk.Entry(outer, show="*", font=fonts.body, relief="flat", bd=0,
                     bg="#ffffff", fg=INK, insertbackground=INK,
                     highlightthickness=1, highlightbackground=LINE,
                     highlightcolor=ACCENT)
    entry.pack(fill="x", ipady=6)
    entry.focus_set()

    result = {"value": None}
    error_lbl = tk.Label(outer, text="", font=fonts.small, bg=BG, fg=WARN, anchor="w")
    error_lbl.pack(fill="x", pady=(6, 0))

    def commit(_event=None):
        value = entry.get()
        if not value:
            error_lbl.configure(text=tr(lang, "pw_empty"))
            entry.focus_set()
            return
        result["value"] = value
        close()

    def close():
        try:
            top.grab_release()
        except tk.TclError:
            pass
        top.destroy()

    bar = tk.Frame(outer, bg=BG)
    bar.pack(fill="x", pady=(12, 0))
    make_button(bar, tr(lang, "cancel"), close, primary=False,
                font=fonts.body, padx=14, pady=6).pack(side="right")
    make_button(bar, tr(lang, "ok"), commit, primary=True,
                font=fonts.body, padx=18, pady=6).pack(side="right", padx=(0, 8))

    entry.bind("<Return>", commit)
    top.bind("<Escape>", lambda e: close())
    top.protocol("WM_DELETE_WINDOW", close)
    center_window(top, parent, session)
    try:
        top.grab_set()
    except tk.TclError:
        pass
    top.wait_window()
    return result["value"]


def choose_language(parent, fonts: Fonts, current: str, lang: str, session=None):
    """语言选择对话框，返回语言代码或 None。"""
    top = tk.Toplevel(parent)
    top.title(tr(lang, "lang_title"))
    top.configure(bg=BG)
    top.transient(parent)
    top.resizable(False, False)

    outer = tk.Frame(top, bg=BG, padx=22, pady=18)
    outer.pack(fill="both", expand=True)

    tk.Label(outer, text=tr(lang, "lang_title"), font=fonts.title, bg=BG, fg=INK,
             anchor="w").pack(fill="x")
    tk.Label(outer, text=tr(lang, "lang_prompt"), font=fonts.body, bg=BG, fg=SUB,
             anchor="w").pack(fill="x", pady=(6, 12))

    var = tk.StringVar(value=current if current in dict(LANGUAGES) else "en")
    box = tk.Frame(outer, bg=BG)
    box.pack(fill="x")

    for code, label in LANGUAGES:
        tk.Radiobutton(
            box, text="  " + label, value=code, variable=var,
            font=fonts.btn_title, bg=BG, fg=INK, activebackground=BG,
            activeforeground=INK, selectcolor="#ffffff", anchor="w",
            highlightthickness=0, bd=0, cursor="hand2", padx=2, pady=4,
        ).pack(fill="x")

    result = {"value": None}

    def commit(_event=None):
        result["value"] = var.get()
        close()

    def close():
        try:
            top.grab_release()
        except tk.TclError:
            pass
        top.destroy()

    bar = tk.Frame(outer, bg=BG)
    bar.pack(fill="x", pady=(14, 0))
    make_button(bar, tr(lang, "cancel"), close, primary=False,
                font=fonts.body, padx=14, pady=6).pack(side="right")
    make_button(bar, tr(lang, "ok"), commit, primary=True,
                font=fonts.body, padx=18, pady=6).pack(side="right", padx=(0, 8))

    top.bind("<Return>", commit)
    top.bind("<Escape>", lambda e: close())
    top.protocol("WM_DELETE_WINDOW", close)
    center_window(top, parent, session)
    try:
        top.grab_set()
    except tk.TclError:
        pass
    top.wait_window()
    return result["value"]


def settings_dialog(parent, fonts: Fonts, lang: str, cfg: dict,
                    info: dict, session=None):
    """设置窗口：界面语言 + 界面缩放 + 系统信息。返回 dict 或 None。"""
    top = tk.Toplevel(parent)
    top.title(tr(lang, "set_title"))
    top.configure(bg=BG)
    top.transient(parent)
    top.resizable(False, False)

    outer = tk.Frame(top, bg=BG, padx=22, pady=18)
    outer.pack(fill="both", expand=True)
    tk.Label(outer, text=tr(lang, "set_title"), font=fonts.title, bg=BG, fg=INK,
             anchor="w").pack(fill="x")

    # 语言
    tk.Label(outer, text=tr(lang, "set_lang"), font=fonts.bold, bg=BG, fg=INK,
             anchor="w").pack(fill="x", pady=(14, 4))
    lang_var = tk.StringVar(value=lang if lang in dict(LANGUAGES) else "en")
    lang_box = tk.Frame(outer, bg=BG)
    lang_box.pack(fill="x")
    for i, (code, label) in enumerate(LANGUAGES):
        tk.Radiobutton(
            lang_box, text=label, value=code, variable=lang_var,
            font=fonts.body, bg=BG, fg=INK, activebackground=BG, activeforeground=INK,
            selectcolor="#ffffff", anchor="w", highlightthickness=0, bd=0,
            cursor="hand2", padx=2, pady=2,
        ).grid(row=0, column=i, sticky="w", padx=(0, 14))

    # 缩放
    tk.Label(outer, text=tr(lang, "set_scale"), font=fonts.bold, bg=BG, fg=INK,
             anchor="w").pack(fill="x", pady=(14, 4))
    current_scale = str(cfg.get("ui_scale", "auto"))
    auto_value = info.get("auto_scale", 1.0)
    scale_var = tk.StringVar(value=current_scale if current_scale in SCALES else "auto")
    scale_box = tk.Frame(outer, bg=BG)
    scale_box.pack(fill="x")
    for i, value in enumerate(SCALES):
        label = tr(lang, "set_scale_auto", value=f"{auto_value:g}") if value == "auto" else f"{value}×"
        tk.Radiobutton(
            scale_box, text=label, value=value, variable=scale_var,
            font=fonts.body, bg=BG, fg=INK, activebackground=BG, activeforeground=INK,
            selectcolor="#ffffff", anchor="w", highlightthickness=0, bd=0,
            cursor="hand2", padx=2, pady=2,
        ).grid(row=0, column=i, sticky="w", padx=(0, 14))

    # 信息
    tk.Label(outer, text=tr(lang, "set_info"), font=fonts.bold, bg=BG, fg=INK,
             anchor="w").pack(fill="x", pady=(16, 4))
    info_lbl = tk.Label(
        outer,
        text=tr(lang, "set_info_line", distro=info.get("distro", "?"),
                 session=info.get("session_text", "?"), cfg=config_path()),
        font=fonts.mono, bg="#ffffff", fg=SUB, anchor="w", justify="left",
        padx=10, pady=8, highlightthickness=1, highlightbackground=LINE,
    )
    info_lbl.pack(fill="x")

    result = {"value": None}

    def commit(_event=None):
        result["value"] = {
            "language": lang_var.get(),
            "scale": scale_var.get(),
        }
        close()

    def close():
        try:
            top.grab_release()
        except tk.TclError:
            pass
        top.destroy()

    bar = tk.Frame(outer, bg=BG)
    bar.pack(fill="x", pady=(16, 0))
    make_button(bar, tr(lang, "close"), close, primary=False,
                font=fonts.body, padx=14, pady=6).pack(side="right")
    make_button(bar, tr(lang, "apply"), commit, primary=True,
                font=fonts.body, padx=18, pady=6).pack(side="right", padx=(0, 8))

    top.bind("<Return>", commit)
    top.bind("<Escape>", lambda e: close())
    top.protocol("WM_DELETE_WINDOW", close)
    center_window(top, parent, session)
    try:
        top.grab_set()
    except tk.TclError:
        pass
    top.wait_window()
    return result["value"]


# --------------------------------------------------------------------------- #
# 主程序
# --------------------------------------------------------------------------- #

class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_config()
        self.lang = self.cfg.get("language") or guess_system_lang()
        self.session = detect_session()
        self.scale = self._effective_scale()
        self.fonts = Fonts(self.scale)
        self.sudo = SudoBridge()
        self.busy = False
        self.queue: "queue.Queue[tuple]" = queue.Queue()
        self.distro, self.distro_name = detect_distro()
        self.cards: list[CardButton] = []
        self.settings_btn = None
        self.log = None

        root.withdraw()
        root.title(APP_NAME)
        root.configure(bg=BG)
        # 首次运行的两步弹窗需要一个宿主窗口：先给一个小而居中的中性窗口
        if self.session["type"] == "wayland" and not self.session["xwayland"]:
            root.geometry("460x300")
        else:
            w, h = 460, 300
            x = (root.winfo_screenwidth() - w) // 2
            y = (root.winfo_screenheight() - h) // 3
            root.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")

        if self.distro == "manjaro":
            messagebox.showerror(
                tr(self.lang, "unsupported_title"),
                tr(self.lang, "unsupported_msg", name=self.distro_name),
            )
            sys.exit(0)

        if not self._splash_disclaimer():
            sys.exit(0)
        if not self.cfg.get("language"):
            self._ask_language_once()

        self._build_ui()
        root.deiconify()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------------- 缩放 / 会话 ----------------

    def _effective_scale(self) -> float:
        choice = str(self.cfg.get("ui_scale", "auto"))
        if choice in SCALES and choice != "auto":
            try:
                return max(0.8, min(3.0, float(choice)))
            except ValueError:
                return 1.0
        return auto_ui_scale()

    def _session_plain(self) -> str:
        if self.session["type"] == "wayland":
            return "Wayland (XWayland)" if self.session["xwayland"] else "Wayland"
        if self.session["type"] == "x11":
            return "X11"
        return "?"

    def _session_text(self) -> str:
        if self.session["type"] == "wayland":
            key = "session_wayland_x" if self.session["xwayland"] else "session_wayland"
        elif self.session["type"] == "x11":
            key = "session_x11"
        else:
            key = "session_unknown"
        return tr(self.lang, key)

    # ---------------- 首次运行流程 ----------------

    def _splash_disclaimer(self) -> bool:
        """返回 True = 已同意；False = 用户拒绝。"""
        if self.cfg.get("disclaimer_version", 0) >= CONFIG_VERSION:
            return True

        self.root.deiconify()
        self.root.update()
        body = tr(self.lang, "disclaimer_intro") + GPL_QUOTE
        answer = text_dialog(
            self.root,
            tr(self.lang, "disclaimer_title"),
            body,
            buttons=[
                (True, tr(self.lang, "agree"), True),
                (False, tr(self.lang, "decline"), False),
            ],
            fonts=self.fonts,
            width=76,
            height=20,
            default=False,
            session=self.session,
            mono=True,
        )
        self.root.withdraw()
        if not answer:
            messagebox.showinfo(APP_NAME, tr(self.lang, "decline_msg"))
            return False
        self.cfg["disclaimer_version"] = CONFIG_VERSION
        save_config(self.cfg)
        return True

    def _ask_language_once(self) -> None:
        self.root.deiconify()
        self.root.update()
        code = choose_language(self.root, self.fonts, self.lang, self.lang, self.session)
        self.root.withdraw()
        self.cfg["language"] = code or guess_system_lang()
        self.lang = self.cfg["language"]
        save_config(self.cfg)

    # ---------------- 界面 ----------------

    def _build_ui(self) -> None:
        root = self.root
        root.configure(bg=BG)
        self.cards = []

        header = tk.Frame(root, bg=HEADER, padx=22, pady=14)
        header.pack(fill="x")
        tk.Label(header, text=APP_NAME, font=self.fonts.title, bg=HEADER,
                 fg="#ffffff", anchor="w").pack(fill="x")
        tk.Label(header, text=tr(self.lang, "tagline"), font=self.fonts.header_sub,
                 bg=HEADER, fg=HEADER_SUB, anchor="w").pack(fill="x", pady=(2, 0))

        body = tk.Frame(root, bg=BG, padx=22, pady=14)
        body.pack(fill="both", expand=True)

        # 发行版 / 会话标签
        chips = tk.Frame(body, bg=BG)
        chips.pack(fill="x", pady=(0, 12))
        self.chip = tk.Label(chips, text="", font=self.fonts.small, bg="#e7eefb",
                             fg=ACCENT, padx=10, pady=3, anchor="w", justify="left")
        self.chip.pack(side="left")
        self.session_chip = tk.Label(
            chips, text=self._session_text(), font=self.fonts.small, bg="#eef2f7",
            fg=SUB, padx=10, pady=3, anchor="w", justify="left",
        )
        self.session_chip.pack(side="left", padx=(8, 0))
        self._refresh_chip()

        # 四个功能卡片
        specs = [
            ("btn_refresh", self.on_fix_mirrors),
            ("btn_unlock", self.on_unlock_pacman),
            ("btn_cn", self.on_add_cn_mirrors),
            ("btn_multilib", self.on_enable_multilib),
        ]
        for key, handler in specs:
            card = CardButton(body, self.fonts, tr(self.lang, key),
                              tr(self.lang, key + "_sub"), handler)
            card.pack(fill="x", pady=(0, 9))
            self.cards.append(card)

        # 日志
        tk.Label(body, text=tr(self.lang, "log_title"), font=self.fonts.small,
                 bg=BG, fg=SUB, anchor="w").pack(fill="x", pady=(6, 0))
        log_wrap = tk.Frame(body, bg=LOG_BG)
        log_wrap.pack(fill="both", expand=True, pady=(5, 0))
        self.log = tk.Text(
            log_wrap, height=6, font=self.fonts.mono, bg=LOG_BG, fg=LOG_FG,
            relief="flat", bd=0, padx=12, pady=8, wrap="word",
            insertbackground=LOG_FG, highlightthickness=0,
        )
        self.log.pack(side="left", fill="both", expand=True)
        scroll = tk.Scrollbar(log_wrap, command=self.log.yview,
                              bg=LOG_BG, troughcolor=LOG_BG, bd=0,
                              relief="flat", width=10)
        scroll.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=scroll.set, state="disabled")

        # 底部
        footer = tk.Frame(root, bg=BG, padx=22, pady=10)
        footer.pack(fill="x")
        self.status = tk.Label(footer, text=tr(self.lang, "status_ready"),
                               font=self.fonts.small, bg=BG, fg=SUB, anchor="w")
        self.status.pack(side="left")

        help_btn = tk.Button(
            footer, text=tr(self.lang, "help_btn"), command=self.on_help,
            font=self.fonts.big_q, bg=CARD, fg=ACCENT,
            activebackground="#e7eefb", activeforeground=ACCENT,
            relief="flat", bd=0, highlightthickness=1, highlightbackground=LINE,
            width=3, height=1, cursor="hand2",
        )
        help_btn.pack(side="right")

        self.settings_btn = tk.Button(
            footer, text=tr(self.lang, "settings_btn"), command=self.on_settings,
            font=self.fonts.small, bg=CARD, fg=INK,
            activebackground=LINE, activeforeground=INK,
            relief="flat", bd=0, highlightthickness=1, highlightbackground=LINE,
            padx=12, pady=4, cursor="hand2",
        )
        self.settings_btn.pack(side="right", padx=(0, 8))

        self._center_main()

    def _center_main(self) -> None:
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        w = min(int(720 * self.scale), int(screen_w * 0.92))
        h = min(int(800 * self.scale), int(screen_h * 0.92))
        min_w = min(int(620 * min(self.scale, 1.3)), int(screen_w * 0.6))
        min_h = min(int(640 * min(self.scale, 1.3)), int(screen_h * 0.6))
        try:
            self.root.minsize(max(min_w, 480), max(min_h, 420))
        except tk.TclError:
            pass
        if self.session["type"] == "wayland" and not self.session["xwayland"]:
            self.root.geometry(f"{w}x{h}")
            return
        x = (screen_w - w) // 2
        y = max((screen_h - h) // 4, 0)
        self.root.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")

    def _refresh_chip(self) -> None:
        if self.distro == "cachyos":
            text = tr(self.lang, "distro_ok", name="CachyOS")
            bg, fg = "#e7f6ec", OK
        elif self.distro == "arch":
            text = tr(self.lang, "distro_ok", name="Arch Linux")
            bg, fg = "#e7eefb", ACCENT
        else:
            text = tr(self.lang, "distro_warn", name=self.distro_name)
            bg, fg = "#fdf0e6", WARN
        self.chip.configure(text=text, bg=bg, fg=fg)

    def _rebuild_ui(self) -> None:
        """语言 / 缩放变化后重建界面，尽量保留日志内容。"""
        log_text = ""
        if self.log is not None:
            try:
                log_text = self.log.get("1.0", "end-1c")
            except tk.TclError:
                log_text = ""
        for child in self.root.winfo_children():
            child.destroy()
        self.scale = self._effective_scale()
        self.fonts = Fonts(self.scale)
        self.root.title(APP_NAME)
        self._build_ui()
        if log_text.strip():
            self.log_write(log_text)
        self._set_busy(self.busy)

    # ---------------- 日志 ----------------

    def log_write(self, text: str) -> None:
        try:
            self.log.configure(state="normal")
            self.log.insert("end", text + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
        except tk.TclError:
            pass

    def log_clear(self) -> None:
        try:
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.configure(state="disabled")
        except tk.TclError:
            pass

    # ---------------- 任务执行 ----------------

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for card in self.cards:
            card.set_enabled(not busy)
        if self.settings_btn is not None:
            self.settings_btn.configure(state="normal" if not busy else "disabled")
        self.status.configure(
            text=tr(self.lang, "status_busy" if busy else "status_ready"),
            fg=ACCENT if busy else SUB,
        )

    def _is_root(self) -> bool:
        return os.geteuid() == 0

    def _ask_root(self) -> bool:
        """弹窗要密码并用 sudo 验证；成功返回 True。"""
        if self._is_root():
            return True
        password = ask_password(self.root, self.fonts, self.lang, self.session)
        if not password:
            return False
        self.sudo.store(password)
        if not self.sudo.validate():
            self.sudo.forget()
            messagebox.showerror(APP_NAME, tr(self.lang, "pw_wrong"), parent=self.root)
            return False
        return True

    def _run_stream(self, argv: list[str]) -> int:
        """在后台线程里执行命令，逐行输出到日志，返回退出码。"""
        self.queue.put(("line", "$ " + " ".join(argv)))
        try:
            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=self.sudo.env(),
            )
        except FileNotFoundError:
            self.queue.put(("line", f"[error] command not found: {argv[0]}"))
            return 127
        except Exception as exc:  # pragma: no cover
            self.queue.put(("line", f"[error] {exc}"))
            return 1
        assert proc.stdout is not None
        for line in proc.stdout:
            self.queue.put(("line", line.rstrip("\n")))
        return proc.wait()

    def _start_task(self, steps: list[dict], keep_log: bool = False) -> None:
        if self.busy:
            messagebox.showinfo(APP_NAME, tr(self.lang, "busy_msg"), parent=self.root)
            return
        if not self._ask_root():
            return

        if not keep_log:
            self.log_clear()
        self._set_busy(True)
        threading.Thread(target=self._worker, args=(steps,), daemon=True).start()
        self.root.after(120, self._poll)

    def _exec_step(self, step: dict) -> tuple[bool, int]:
        if step.get("kind") == "fn":
            try:
                ok, code = step["fn"]()
            except Exception as exc:  # pragma: no cover
                self.queue.put(("line", f"[error] {exc}"))
                return False, 1
            return bool(ok), int(code or 0)
        code = self._run_stream(step["argv"])
        return code == 0, code

    def _worker(self, steps: list[dict]) -> None:
        code = 0
        try:
            for step in steps:
                ok, step_code = self._exec_step(step)
                if not ok:
                    code = step_code or 1
                    rollback = step.get("on_fail")
                    if rollback:
                        self.queue.put(("line", ""))
                        self.queue.put((
                            "line",
                            tr(self.lang, "rollback_done", path=PACMAN_CONF_BAK),
                        ))
                        self._run_stream(rollback)
                    break
                # 保险措施：每个步骤之后刷新 pacman 数据库
                if step.get("refresh", True):
                    self.queue.put(("line", ""))
                    self.queue.put(("line", tr(self.lang, "refresh_note")))
                    refresh_code = self._run_stream(REFRESH_CMD)
                    if refresh_code != 0:
                        code = refresh_code
                        rollback = step.get("on_fail")
                        if rollback:
                            self.queue.put(("line", ""))
                            self.queue.put((
                                "line",
                                tr(self.lang, "rollback_done", path=PACMAN_CONF_BAK),
                            ))
                            self._run_stream(rollback)
                        break
        except Exception as exc:  # pragma: no cover
            self.queue.put(("line", f"[error] {exc}"))
            code = 1
        self.queue.put(("exit", code))

    def _poll(self) -> None:
        try:
            while True:
                kind, value = self.queue.get_nowait()
                if kind == "line":
                    self.log_write(value)
                else:
                    self._finish(value)
                    return
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    def _finish(self, code: int) -> None:
        self._set_busy(False)
        self.sudo.forget()
        self.status.configure(text=tr(self.lang, "status_done"), fg=OK)
        if code == 0:
            messagebox.showinfo(tr(self.lang, "done_title"),
                                tr(self.lang, "done_ok", code=code), parent=self.root)
        else:
            messagebox.showerror(tr(self.lang, "done_title"),
                                 tr(self.lang, "done_fail", code=code), parent=self.root)

    # ---------------- 功能 1：修复下载 ----------------

    def on_fix_mirrors(self) -> None:
        if self.distro == "cachyos":
            if not shutil.which("cachyos-rate-mirrors"):
                messagebox.showerror(
                    APP_NAME,
                    tr(self.lang, "need_pkg", prog="cachyos-rate-mirrors"),
                    parent=self.root,
                )
                return
            self._start_task([{"kind": "cmd", "argv": CACHY_MIRROR_CMD}])
        else:
            if not shutil.which("reflector"):
                messagebox.showerror(
                    APP_NAME, tr(self.lang, "need_pkg", prog="reflector"),
                    parent=self.root,
                )
                return
            self._start_task([{"kind": "cmd", "argv": ARCH_MIRROR_CMD}])

    # ---------------- 功能 2：解锁 pacman ----------------

    def on_unlock_pacman(self) -> None:
        if self.busy:
            messagebox.showinfo(APP_NAME, tr(self.lang, "busy_msg"), parent=self.root)
            return

        info = root_fs_info()
        self.log_clear()
        self.log_write("$ findmnt -no SOURCE,FSTYPE,OPTIONS /")
        self.log_write(info or "(no output)")
        self.log_write("")

        if in_snapshot(info):
            messagebox.showerror(
                tr(self.lang, "overlay_blocked_title"),
                tr(self.lang, "overlay_blocked_msg", out=info or "(no output)"),
                parent=self.root,
            )
            self.status.configure(text=tr(self.lang, "overlay_blocked_title"), fg=WARN)
            return

        if not os.path.exists(PACMAN_LOCK):
            self.log_write(tr(self.lang, "unlock_none"))
            messagebox.showinfo(APP_NAME, tr(self.lang, "unlock_none"), parent=self.root)
            return

        self._start_task([{"kind": "cmd", "argv": UNLOCK_CMD}], keep_log=True)

    # ---------------- 功能 3：引入中国源 ----------------

    def _read_conf(self) -> str | None:
        try:
            with open(PACMAN_CONF, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError as exc:
            messagebox.showerror(
                APP_NAME,
                tr(self.lang, "file_read_err", path=PACMAN_CONF, err=exc),
                parent=self.root,
            )
            return None

    def _make_tmp_conf(self, content: str) -> str:
        fd, path = tempfile.mkstemp(prefix="arch-net-fix-", suffix=".conf")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(path, 0o644)
        return path

    def _write_conf_step(self, tmp_path: str) -> dict:
        def apply_conf():
            code = self._run_stream(["sudo", "-A", "cp", tmp_path, PACMAN_CONF])
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            return code == 0, code

        return {"kind": "fn", "fn": apply_conf, "no_refresh": True}

    def on_add_cn_mirrors(self) -> None:
        if self.busy:
            messagebox.showinfo(APP_NAME, tr(self.lang, "busy_msg"), parent=self.root)
            return
        content = self._read_conf()
        if content is None:
            return

        if cn_present(content):
            missing = missing_cn_servers(content)
            if not missing:
                messagebox.showinfo(APP_NAME, tr(self.lang, "cn_exists"),
                                    parent=self.root)
                self._start_task([{"kind": "cmd", "argv": KEYRING_CMD}])
                return
            answer = text_dialog(
                self.root,
                tr(self.lang, "confirm_title"),
                tr(self.lang, "cn_merge_confirm",
                   servers="\n".join("Server = " + srv for srv in missing),
                   bak=PACMAN_CONF_BAK),
                buttons=[
                    (True, tr(self.lang, "confirm_ok"), True),
                    (False, tr(self.lang, "cancel"), False),
                ],
                fonts=self.fonts,
                width=70,
                height=13,
                default=False,
                session=self.session,
                mono=True,
            )
            if not answer:
                return
            new_content = append_cn_servers(content, missing)
        else:
            answer = text_dialog(
                self.root,
                tr(self.lang, "confirm_title"),
                tr(self.lang, "cn_confirm", section=CN_SECTION.strip(),
                   bak=PACMAN_CONF_BAK),
                buttons=[
                    (True, tr(self.lang, "confirm_ok"), True),
                    (False, tr(self.lang, "cancel"), False),
                ],
                fonts=self.fonts,
                width=70,
                height=13,
                default=False,
                session=self.session,
                mono=True,
            )
            if not answer:
                return
            new_content = add_cn_section(content)

        tmp = self._make_tmp_conf(new_content)
        steps = [
            {"kind": "cmd", "argv": BACKUP_CMD, "no_refresh": True},
            self._write_conf_step(tmp),
            {
                "kind": "cmd",
                "argv": REFRESH_CMD,
                "refresh": False,
                "on_fail": ROLLBACK_CMD,
            },
            {"kind": "cmd", "argv": KEYRING_CMD},
        ]
        self._start_task(steps)

    # ---------------- 功能 4：启用 multilib（32 位） ----------------

    def on_enable_multilib(self) -> None:
        if self.busy:
            messagebox.showinfo(APP_NAME, tr(self.lang, "busy_msg"), parent=self.root)
            return
        content = self._read_conf()
        if content is None:
            return

        new_content, status = enable_multilib(content)
        if status == "missing":
            messagebox.showerror(APP_NAME, tr(self.lang, "multilib_missing"),
                                 parent=self.root)
            return
        if status == "enabled":
            messagebox.showinfo(APP_NAME, tr(self.lang, "multilib_enabled"),
                                parent=self.root)
            return

        answer = text_dialog(
            self.root,
            tr(self.lang, "confirm_title"),
            tr(self.lang, "multilib_confirm", bak=PACMAN_CONF_BAK),
            buttons=[
                (True, tr(self.lang, "confirm_ok"), True),
                (False, tr(self.lang, "cancel"), False),
            ],
            fonts=self.fonts,
            width=68,
            height=11,
            default=False,
            session=self.session,
            mono=True,
        )
        if not answer:
            return

        tmp = self._make_tmp_conf(new_content)
        steps = [
            {"kind": "cmd", "argv": BACKUP_CMD, "no_refresh": True},
            self._write_conf_step(tmp),
            {
                "kind": "cmd",
                "argv": REFRESH_CMD,
                "refresh": False,
                "on_fail": ROLLBACK_CMD,
            },
        ]
        self._start_task(steps)

    # ---------------- 设置 / 帮助 ----------------

    def on_settings(self) -> None:
        if self.busy:
            messagebox.showinfo(APP_NAME, tr(self.lang, "busy_msg"), parent=self.root)
            return
        info = {
            "distro": self.distro_name,
            "session_text": self._session_plain(),
            "auto_scale": auto_ui_scale(),
        }
        result = settings_dialog(self.root, self.fonts, self.lang, self.cfg,
                                 info, self.session)
        if not result:
            return

        changed = False
        new_lang = result.get("language") or self.lang
        new_scale = result.get("scale") or "auto"
        if new_lang != self.lang:
            self.lang = new_lang
            self.cfg["language"] = new_lang
            changed = True
        if new_scale != str(self.cfg.get("ui_scale", "auto")):
            self.cfg["ui_scale"] = new_scale
            changed = True
        if changed:
            save_config(self.cfg)
            self._rebuild_ui()
            messagebox.showinfo(APP_NAME, tr(self.lang, "set_applied"),
                                parent=self.root)

    def on_help(self) -> None:
        text_dialog(
            self.root,
            tr(self.lang, "about_title"),
            tr(self.lang, "about_body"),
            buttons=[(True, tr(self.lang, "ok"), True)],
            fonts=self.fonts,
            width=72,
            height=17,
            default=True,
            session=self.session,
        )

    # ---------------- 退出 ----------------

    def on_close(self) -> None:
        try:
            self.sudo.forget()
            self.sudo.cleanup()
        finally:
            self.root.destroy()


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #

def _try_x_displays():
    """纯 Wayland（无 DISPLAY）时，尝试连接存在的 XWayland socket。"""
    import glob

    for path in sorted(glob.glob("/tmp/.X11-unix/X*")):
        num = os.path.basename(path)[1:]
        if not num.isdigit():
            continue
        os.environ["DISPLAY"] = ":" + num
        try:
            root = tk.Tk()
            root.withdraw()
            return root
        except Exception:
            continue
    os.environ.pop("DISPLAY", None)
    return None


def main() -> int:
    if not TK_OK:
        sys.stderr.write(
            "Arch Net Fix: tkinter 不可用 / tkinter is not available.\n"
            f"  详情: {TK_ERR}\n"
            "  请安装 tk： sudo pacman -S tk\n"
            "  Install it with: sudo pacman -S tk\n"
        )
        return 1

    session = detect_session()
    if not os.environ.get("DISPLAY") and session["type"] == "wayland":
        session["type"] = "wayland"
        session["xwayland"] = False

    root = None
    try:
        root = tk.Tk()
    except Exception:
        if session["type"] == "wayland":
            root = _try_x_displays()
    if root is None:
        if session["type"] == "wayland":
            sys.stderr.write(tr(guess_system_lang(), "wayland_only_err") + "\n")
        else:
            sys.stderr.write("Arch Net Fix: cannot open display\n")
        return 1

    try:
        App(root)  # noqa: B018  (构造完成后由引用保持)
    except SystemExit:
        try:
            root.destroy()
        except Exception:
            pass
        return 0

    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
