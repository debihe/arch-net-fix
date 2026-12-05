#!/bin/bash
# build-appimage.sh — 把 Arch Net Fix 打包成自包含 AppImage
# （打包自己的 Python 解释器 + tk 运行时，目标机器无需安装 python-tk）
#
# 用法:
#   ./build-appimage.sh
#
# 依赖:
#   - python3 + tkinter      （Arch: sudo pacman -S python tk）
#   - mksquashfs             （Arch: sudo pacman -S squashfs-tools）
#   - curl                   （下载 AppImage type2 runtime）
#
# 产物: build/arch-net-fix-<版本>-x86_64.AppImage
set -e

HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${PYTHON:-python3}"
BUILD="$HERE/build"
APPDIR="$BUILD/ArchNetFix.AppDir"
RUNTIME="$BUILD/runtime-x86_64"
VERSION="$(grep -m1 '^APP_VERSION' "$HERE/arch-net-fix.py" | cut -d'"' -f2)"
OUT="$BUILD/arch-net-fix-${VERSION}-x86_64.AppImage"

need() {
    command -v "$1" >/dev/null 2>&1 || {
        echo "缺少 $1。Arch 系请安装：$2" >&2
        exit 1
    }
}

need mksquashfs "sudo pacman -S squashfs-tools"
need curl "sudo pacman -S curl"
"$PY" -c "import tkinter" 2>/dev/null || {
    echo "当前 Python 缺少 tkinter。请安装：sudo pacman -S tk" >&2
    exit 1
}

PYBIN="$(readlink -f "$(command -v "$PY")")"
TKINTER_SO="$("$PY" -c 'import _tkinter; print(_tkinter.__file__)')"
LIBPY="$("$PY" -c 'import sysconfig; print(sysconfig.get_config_var("INSTSONAME") or "")')"
LIBTK="$(ldd "$TKINTER_SO" | awk '/libtk8\.6/ {print $3}')"
LIBTCL="$(ldd "$TKINTER_SO" | awk '/libtcl8\.6/ {print $3}')"
TKDIR="$(dirname "$LIBTK")/tk8.6"
TCLDIR="$(dirname "$LIBTCL")/tcl8.6"
STDLIB="$("$PY" -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')"
PYVER="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"

for path in "$PYBIN" "$LIBTK" "$LIBTCL" "$TKDIR" "$TCLDIR" "$STDLIB"; do
    [ -e "$path" ] || { echo "找不到：$path" >&2; exit 1; }
done

echo "== Python  $PYVER ($PYBIN)"
echo "== libtk   $LIBTK"
echo "== tcl/tk  $TCLDIR $TKDIR"

rm -rf "$APPDIR" "$OUT" "$BUILD/root.squashfs"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/lib" \
         "$APPDIR/usr/share/applications" \
         "$APPDIR/usr/share/icons/hicolor/256x256/apps"

echo "== 复制解释器 =="
cp "$PYBIN" "$APPDIR/usr/bin/python$PYVER"
if [ -n "$LIBPY" ]; then
    LIBPY_PATH="$(dirname "$PYBIN")/$LIBPY"
    [ -e "$LIBPY_PATH" ] || LIBPY_PATH="$(ldd "$PYBIN" | awk '/libpython/ {print $3}')"
    [ -e "$LIBPY_PATH" ] && cp -L "$LIBPY_PATH" "$APPDIR/usr/lib/"
    ln -sf "$(basename "$LIBPY_PATH")" "$APPDIR/usr/lib/libpython$PYVER.so" 2>/dev/null || true
fi

echo "== 复制标准库（裁剪）=="
cp -a "$STDLIB" "$APPDIR/usr/lib/python$PYVER"
(
    cd "$APPDIR/usr/lib/python$PYVER"
    rm -rf __pycache__ config-* site-packages idlelib ensurepip pydoc_data \
           turtledemo test lib2to3
    find . -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true
    find . -name "*.pyc" -delete 2>/dev/null || true
)

echo "== 复制 tcl/tk =="
cp -a "$TCLDIR" "$APPDIR/usr/lib/"
cp -a "$TKDIR" "$APPDIR/usr/lib/"
cp -L "$LIBTCL" "$APPDIR/usr/lib/$(basename "$LIBTCL")"
cp -L "$LIBTK" "$APPDIR/usr/lib/$(basename "$LIBTK")"
# libtk 需要 libXss，有些发行版默认不装 -> 能拿到就一起带上
XSS="$(ldd "$LIBTK" | awk '/libXss/ {print $3}')"
if [ -n "$XSS" ] && [ -e "$XSS" ]; then
    cp -L "$XSS" "$APPDIR/usr/lib/$(basename "$XSS")"
    echo "== 打包 libXss: $XSS"
fi

echo "== 程序与图标 =="
cp "$HERE/arch-net-fix.py" "$APPDIR/usr/bin/arch-net-fix"
chmod 755 "$APPDIR/usr/bin/arch-net-fix"
cp "$HERE/arch-net-fix.png" "$APPDIR/arch-net-fix.png"
cp "$HERE/arch-net-fix.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/arch-net-fix.png"
cp "$HERE/arch-net-fix.desktop" "$APPDIR/arch-net-fix.desktop"
cp "$HERE/arch-net-fix.desktop" "$APPDIR/usr/share/applications/arch-net-fix.desktop"

cat > "$APPDIR/AppRun" <<RUN
#!/bin/sh
HERE=\$(cd "\$(dirname "\$(readlink -f "\$0")")" && pwd)
export LD_LIBRARY_PATH="\$HERE/usr/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
export PYTHONHOME="\$HERE/usr"
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export TCL_LIBRARY="\$HERE/usr/lib/tcl$PYVER"
export TK_LIBRARY="\$HERE/usr/lib/tk$PYVER"
exec "\$HERE/usr/bin/python$PYVER" "\$HERE/usr/bin/arch-net-fix" "\$@"
RUN
chmod 755 "$APPDIR/AppRun"

echo "== 下载 AppImage runtime =="
if [ ! -s "$RUNTIME" ]; then
    curl -sSL -o "$RUNTIME" \
        "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64"
    chmod 755 "$RUNTIME"
fi

echo "== mksquashfs =="
mksquashfs "$APPDIR" "$BUILD/root.squashfs" -root-owned -noappend \
           -comp zstd -Xcompression-level 19 -b 262144 -no-progress

echo "== 拼接 =="
cat "$RUNTIME" "$BUILD/root.squashfs" > "$OUT"
printf 'AI\x02' >> "$OUT"
chmod 755 "$OUT"

echo
echo "完成: $OUT"
ls -lh "$OUT"
sha256sum "$OUT"
echo "运行: $OUT"
