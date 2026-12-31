#!/usr/bin/env bash
# Paketkan Convert2Native memakai Convert2Native sendiri (dogfooding):
# susun tarball layout rootfs, lalu konversi ke .deb + .rpm + .pkg.tar.zst.
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION="${VERSION:-3.0.1}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

mkdir -p "$WORK/rootfs/usr/bin" \
         "$WORK/rootfs/usr/share/applications" \
         "$WORK/rootfs/usr/share/icons/hicolor/scalable/apps" \
         "$WORK/rootfs/usr/share/doc/convert2native" \
         "$WORK/rootfs/usr/share/man/man1" \
         "$WORK/rootfs/usr/share/metainfo"

install -m 0755 src/convert2native.py "$WORK/rootfs/usr/bin/convert2native"
install -m 0644 assets/convert2native.desktop "$WORK/rootfs/usr/share/applications/"
install -m 0644 assets/io.github.andrizre.convert2native.metainfo.xml "$WORK/rootfs/usr/share/metainfo/"
install -m 0644 assets/convert2native.svg "$WORK/rootfs/usr/share/icons/hicolor/scalable/apps/"
install -m 0644 README.md README.id.md LICENSE "$WORK/rootfs/usr/share/doc/convert2native/"
gzip -9 -c packaging/convert2native.1 > "$WORK/rootfs/usr/share/man/man1/convert2native.1.gz"

tar -czf "$WORK/convert2native-$VERSION.tar.gz" -C "$WORK/rootfs" usr

mkdir -p dist
python3 src/convert2native.py convert "$WORK/convert2native-$VERSION.tar.gz" \
    --format deb,rpm,pkg --out dist \
    --name convert2native --display-name Convert2Native \
    --version "$VERSION" --arch all \
    --maintainer "Rizky <andmotion3@gmail.com>" \
    --description "Ubah .tar.gz, .AppImage, dan .flatpak menjadi .deb, .rpm, dan .pkg.tar.zst" \
    --license MIT \
    --depends-deb "python3, python3-tk, zstd, librsvg2-bin" \
    --depends-rpm "python3, python3-tkinter, zstd, librsvg2-tools" \
    --depends-pkg "python, tk, zstd, librsvg"

# Tarball source juga diterbitkan apa adanya.
tar -czf "dist/convert2native-$VERSION-source.tar.gz" \
    --exclude='__pycache__' --exclude='*.pyc' \
    --transform "s,^,convert2native-$VERSION/," \
    src assets tests packaging docs README.md README.id.md CHANGELOG.md LICENSE SECURITY.md CONTRIBUTING.md install.sh

cd dist && sha256sum convert2native* > SHA256SUMS && ls -la
