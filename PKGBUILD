# Maintainer: arch-net-fix contributors
pkgname=arch-net-fix
pkgver=1.1.1
pkgrel=1
pkgdesc="GUI helper for Arch based distributions: fix slow downloads, unlock pacman, add Chinese mirrors, enable multilib"
arch=('any')
url="https://www.gnu.org/licenses/gpl-3.0.txt"
license=('GPL-3.0-or-later')
depends=('python' 'tk')
optdepends=(
  'reflector: rewrite /etc/pacman.d/mirrorlist on Arch Linux'
  'cachyos-rate-mirrors: the CachyOS mirror script (CachyOS only)'
)
source=("arch-net-fix.py" "arch-net-fix.desktop" "arch-net-fix.png" "LICENSE")
sha256sums=('SKIP' 'SKIP' 'SKIP' 'SKIP')

package() {
  install -Dm755 "${srcdir}/arch-net-fix.py" "${pkgdir}/usr/bin/arch-net-fix"
  install -Dm644 "${srcdir}/arch-net-fix.desktop" \
    "${pkgdir}/usr/share/applications/arch-net-fix.desktop"
  install -Dm644 "${srcdir}/arch-net-fix.png" \
    "${pkgdir}/usr/share/icons/hicolor/256x256/apps/arch-net-fix.png"
  install -Dm644 "${srcdir}/LICENSE" \
    "${pkgdir}/usr/share/licenses/${pkgname}/LICENSE"
}
