# Arch Net Fix 1.1.1

一个针对 **Arch Linux 系发行版**（Arch、CachyOS、EndeavourOS、Garuda、Artix……但**不含 Manjaro**）的
网络 / pacman 修复小工具。纯 Python + tkinter 单文件 GUI，许可证 **GPL-3.0-or-later**。

```
arch-net-fix/
├── arch-net-fix.py        # 主程序（单文件，可直接运行）
├── arch-net-fix.desktop   # 桌面菜单项
├── arch-net-fix.png       # 256x256 图标
├── build-appimage.sh      # 一键构建自包含 AppImage
├── PKGBUILD               # Arch / CachyOS 打包脚本
├── LICENSE                # GNU GPL v3 全文
└── README.md
```

## AppImage（不想装依赖就用这个）

已提供现成产物：**`arch-net-fix-1.1.1-x86_64.AppImage`（约 11 MB）**

> 下载地址（作者没有 GitHub 账号，托管在蓝奏云，需输入提取码）：
> - AppImage：https://wwbie.lanzoue.com/iiWFe4gylwud 提取码 `ebu2`
> - 源码包（zip）：https://wwbie.lanzoue.com/ixzC94gylwve 提取码 `gbwo`
> - 源代码（zip，内含单个 .py）：https://wwbie.lanzoue.com/ipNT04gym1tc 提取码 `3jgw`
>
> 蓝奏云不接受 `.py` 直传，所以源代码那份也是 zip。

它把 **Python 3.14.10 + Tcl/Tk 8.6 整套运行时**打了进去，目标机器**不需要装 `python-tk`**
（Windows 式「解包即用」）：

```bash
chmod +x arch-net-fix-1.1.1-x86_64.AppImage
./arch-net-fix-1.1.1-x86_64.AppImage
```

- 系统仍需提供基础图形库（`libX11`、`libXft`、`libfontconfig`、`libxcb` 等，任何桌面版都自带）；
  `libtk` 需要的 `libXss` 已一起打包。
- 没有 FUSE（或 mount 受限）时：
  ```bash
  ./arch-net-fix-1.1.1-x86_64.AppImage --appimage-extract-and-run
  # 或： APPIMAGE_EXTRACT_AND_RUN=1 ./arch-net-fix-1.1.1-x86_64.AppImage
  ```
- 想进应用菜单：用 AppImageLauncher，或先 `--appimage-extract` 再把
  `squashfs-root/usr/share/applications/arch-net-fix.desktop` 复制到 `~/.local/share/applications/`。
- 配置仍然写在 `~/.config/arch-net-fix/config.json`（AppImage 不改变这点，升级不丢设置）。
- 由 CachyOS（滚动版，glibc 较新）构建，所以在**很旧**的发行版上可能遇到 `GLIBC_x.xx not found`；
  Arch 系发行版基本都是滚动或同代 glibc，正常。

自己重新构建（需要 `tk` 和 `squashfs-tools`）：

```bash
sudo pacman -S tk squashfs-tools
./build-appimage.sh        # 产物在 build/ 下
```

## 功能（主界面 4 个按钮 + 设置 + 帮助）

| 按钮 | 行为 |
| --- | --- |
| **修复软件下载变卡** | 输入密码授权 root → 检测发行版：Arch 系跑 `reflector -p https -a 12 -c cn -v --sort rate --save /etc/pacman.d/mirrorlist`；CachyOS 跑 `cachyos-rate-mirrors` → 自动 `pacman -Sy` |
| **解锁 pacman** | 先 `findmnt -no SOURCE,FSTYPE,OPTIONS /`，输出含 `overlay` → **阻止**并提示「您处于快照当中」；否则 `rm -rf /var/lib/pacman/db.lck`，随后 `pacman -Sy` 验证数据库可用 |
| **引入中国源** | 在 `/etc/pacman.conf` 写入 `[archlinuxcn]` 段（仅 **USTC 中科大**，清华 TUNA 因不稳定已移除）：段不存在则追加，段已存在则**只补齐缺失的 Server 行**（不会动你原有的源）；然后 `pacman -Sy archlinuxcn-keyring` |
| **允许安装 32 位软件** | 找到 `[multilib]` 与其后的 `Include = /etc/pacman.d/mirrorlist`，取消注释；已启用则提示无需修改；随后 `pacman -Sy` |
| 右下角 **设置** | 切换界面语言（中/日/英/俄/意，即时生效）、调整界面缩放（自动 / 100% / 125% / 150% / 200%）、查看发行版 / 会话 / 配置文件路径 |
| 右下角 **?** | 「这是什么」窗口：功能简介 + GPLv3 声明 |

## 保险措施（1.1 新增）

1. **每步之后 `pacman -Sy`**：每个步骤（备份、写配置、安装、解锁、重建镜像列表）执行完都跑一次
   `sudo pacman -Sy` 刷新数据库，刷新失败即视为任务失败并停止，日志里标为「保险措施」。
2. **改配置前自动备份**：改 `/etc/pacman.conf` 前 `cp -a` 到 `/etc/pacman.conf.arch-net-fix.bak`。
3. **校验失败自动回滚**：写入后用 `pacman -Sy` 验证配置合法性，失败立刻
   `cp -a` 还原备份并在日志与弹窗中说明。
4. **改动前二次确认**：写 `pacman.conf` 的两个功能都会先弹出「将写入什么内容 / 备份路径」的确认框。
5. **幂等**：`[archlinuxcn]` 已有时不再重复追加，`[multilib]` 已启用时不重复改。

> ⚠️ 注意：单独使用 `pacman -Sy` 而不升级软件包会带来 partial upgrade 风险（Arch 官方不建议）。
> 本工具按需求把它作为每步后的「保险」，日常仍建议定期 `sudo pacman -Syu` 完整升级。

## 会话支持：X11 / Wayland 智能识别

- 依次读取 `XDG_SESSION_TYPE`、`WAYLAND_DISPLAY`、`DISPLAY` 判断会话类型，界面右上角显示
  `X11` / `Wayland（XWayland）`。
- **纯 Wayland 无 DISPLAY** 时，程序会扫描 `/tmp/.X11-unix/X*` 逐个尝试连接 XWayland，
  都不行才退出，并给出双语提示（启用 XWayland 或用 X11 会话）。
- Wayland 下不强行指定窗口坐标（位置交给合成器），避免窗口跑到屏幕外；
  `-topmost` / `focus_force` 失败也不会崩。
- 界面缩放：设置里可选，`自动` 时从 `GDK_SCALE` / `QT_SCALE_FACTOR` / `xrdb Xft.dpi` 推测
  （KDE/GNOME 高 DPI 下字体不会小得看不清）。

## 首次启动流程

1. **免责声明**（升级到 1.1 会因版本号变化**重新弹出一次**）：GPLv3 权利声明 + §15/§16 原文 +
   本次会改动的系统文件清单（mirrorlist、db.lck、pacman.conf、每步 -Sy）+ 备份/回滚说明。
2. **语言选择**：中文 / 日本語 / English / Русский / Italiano。
3. 主界面。

配置文件：`${XDG_CONFIG_HOME:-~/.config}/arch-net-fix/config.json`
（`language`、`ui_scale`、`disclaimer_version`）。删除即可重走首次流程：

```bash
rm ~/.config/arch-net-fix/config.json
```

## 依赖

```bash
sudo pacman -S python tk    # tkinter 需要 tk 提供的 libtk8.6.so
sudo pacman -S reflector    # Arch 系修镜像需要（CachyOS 用自带 cachyos-rate-mirrors）
```

缺 `tk` 时不会抛一堆 traceback，只提示 `请安装 tk： sudo pacman -S tk`。

## 源码包与 `install.sh`

源码包（zip）解压后可以直接跑，也可以一键装到系统：

```bash
unzip arch-net-fix-1.1.1-src.zip && cd arch-net-fix
./install.sh             # 系统安装（/usr/bin，自动处理 tk / reflector 依赖）
./install.sh --user       # 只装到 ~/.local，不需要 root
./install.sh --uninstall  # 卸载
```

`install.sh` 会检查 `python3` 与 `tkinter`（Arch 系缺 `tk` 就自动 `pacman -S --needed tk`）、
顺带检查 `reflector`，然后安装程序本体、桌面菜单项与图标。

**推荐场景**：不想用 AppImage，或者使用部分 NVIDIA 显卡（在 Wayland 下无法渲染窗口）时，
直接用源码包 + `install.sh` 原生安装 —— 不经过 AppImage 运行时，兼容性更好。
若仍有问题，可试 `LIBGL_ALWAYS_SOFTWARE=1 arch-net-fix` 或切到 X11 会话。

## 运行 / 安装

```bash
chmod +x arch-net-fix.py
./arch-net-fix.py
```

```bash
# 手动安装
sudo install -Dm755 arch-net-fix.py /usr/bin/arch-net-fix
sudo install -Dm644 arch-net-fix.desktop /usr/share/applications/arch-net-fix.desktop
sudo install -Dm644 LICENSE /usr/share/licenses/arch-net-fix/LICENSE

# 或者打包
makepkg -si
```

## 实现细节

- **密码交给 sudo**：走 `SUDO_ASKPASS`（不是 `sudo -S`），密码放 0700 临时目录的 0600 文件，
  先 `sudo -k -v` 校验，失败立即提示「密码错误」；任务结束即删密码文件，退出时清理临时目录。
  密码不会出现在命令行参数或进程表中。
- **写 `/etc/pacman.conf`**：先在内存里改好、写到 `/tmp` 临时文件，再 `sudo cp` 覆盖目标
  （`cp` 保留原文件的 inode 与权限），比 `tee` 更干净；写失败/校验失败都有回滚路径。
- **`--v` → `-v`**：reflector 里 verbose 是 `-v`，`--v` 会与 `--version` 前缀歧义，故用等价写法。
- **任务引擎**：步骤列表在后台线程顺序执行，逐行实时刷新日志；每步可声明 `refresh`（是否追加
  `pacman -Sy`）与 `on_fail`（失败时执行的回滚命令），运行期间所有卡片与设置按钮禁用。
- **语言/缩放切换**：保存配置后重建整个界面（保留日志内容），无需重启程序。

## 已知限制

- 需要图形会话；纯 Wayland 且无 XWayland 时无法启动（会给出提示）。
- `reflector` 测速较慢（十几面镜像逐个测速）。
- `pacman.conf` 若被改动过、没有 `[multilib]` 段，工具不会凭空插入，只提示手动检查。
- 若 sudoers 是 `NOPASSWD`，仍会先弹密码框（程序不区分），随便填也能通过校验。

## 许可证

```
Copyright (C) 2026 arch-net-fix contributors

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program.  If not, see <https://www.gnu.org/licenses/>.
```

SPDX-License-Identifier: `GPL-3.0-or-later`
