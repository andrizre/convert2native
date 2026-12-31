#!/bin/sh
# Pasang convert2native dari GitHub Release — satu perintah:
#
#   curl -fsSL https://raw.githubusercontent.com/andrizre/convert2native/main/install.sh | sh
#
# Skrip ini mendeteksi distro, mengunduh paket native terbaru yang cocok
# (.deb/.rpm/.pkg.tar.zst), memverifikasi SHA256-nya, lalu memasangnya
# dengan package manager distro. Opsi:
#   --dry-run          tampilkan rencana tanpa mengunduh/memasang
#   --version v2.4.0   pasang versi tertentu (default: rilis terbaru)
#   --skip-verify      lewati verifikasi SHA256 (tidak disarankan)
set -eu

REPO="andrizre/convert2native"
RELEASE_VERSION="${CONVERT2NATIVE_VERSION:-}"
DRY_RUN=0
SKIP_VERIFY=0
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --skip-verify) SKIP_VERIFY=1 ;;
        --version) RELEASE_VERSION="${2:-}"; shift ;;
        --version=*) RELEASE_VERSION="${1#--version=}" ;;
        *) echo "Opsi tidak dikenal: $1" >&2; exit 2 ;;
    esac
    shift
done

# --- deteksi distro ---
OS_ID="" OS_ID_LIKE="" OS_NAME="Linux"
if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    OS_ID="${ID:-}" OS_ID_LIKE="${ID_LIKE:-}" OS_NAME="${PRETTY_NAME:-${NAME:-Linux}}"
fi
IDS=" $OS_ID $OS_ID_LIKE "
FAMILY="" ASSET_SUFFIX=""
case "$IDS" in
    *" debian "*|*" ubuntu "*|*" linuxmint "*|*" pop "*|*" elementary "*|*" zorin "*|*" kali "*|*" raspbian "*|*" mx "*|*" deepin "*)
        FAMILY="deb" ASSET_SUFFIX="_all.deb" ;;
    *" arch "*|*" manjaro "*|*" endeavouros "*|*" garuda "*|*" artix "*|*" cachyos "*|*" arcolinux "*)
        FAMILY="pkg" ASSET_SUFFIX="-any.pkg.tar.zst" ;;
    *" fedora "*|*" rhel "*|*" centos "*|*" rocky "*|*" almalinux "*|*" opensuse "*|*" suse "*|*" sles "*|*" ol "*|*" amzn "*|*" mageia "*)
        FAMILY="rpm" ASSET_SUFFIX=".noarch.rpm" ;;
    *)
        echo "Distro tidak dikenali ($OS_NAME)." >&2
        echo "Unduh manual dari https://github.com/$REPO/releases" >&2
        exit 1 ;;
esac

ARCH="$(uname -m)"
echo "Perangkat : $(hostname 2>/dev/null || echo tidak-diketahui)"
echo "OS        : $OS_NAME ($ARCH)"
echo "Paket     : *$ASSET_SUFFIX"

if [ -n "$RELEASE_VERSION" ]; then
    API_URL="https://api.github.com/repos/$REPO/releases/tags/$RELEASE_VERSION"
else
    API_URL="https://api.github.com/repos/$REPO/releases/latest"
fi

download() {
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$1" -o "$2"
    elif command -v wget >/dev/null 2>&1; then
        wget -q "$1" -O "$2"
    else
        echo "Butuh curl atau wget." >&2
        exit 1
    fi
}

TMPDIR_WORK="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_WORK"' EXIT INT TERM

echo "Mengambil info rilis dari GitHub…"
download "$API_URL" "$TMPDIR_WORK/release.json"
ASSET_URL="$(grep -o "\"browser_download_url\": \"[^\"]*$ASSET_SUFFIX\"" \
    "$TMPDIR_WORK/release.json" | head -n 1 | cut -d'"' -f4)"
SUMS_URL="$(grep -o '"browser_download_url": "[^"]*/SHA256SUMS"' \
    "$TMPDIR_WORK/release.json" | head -n 1 | cut -d'"' -f4)"
if [ -z "$ASSET_URL" ]; then
    echo "Paket $ASSET_SUFFIX tidak ditemukan pada rilis ${RELEASE_VERSION:-terbaru}." >&2
    exit 1
fi
ASSET_NAME="$(basename "$ASSET_URL")"
echo "Mengunduh : $ASSET_NAME"

if [ "$DRY_RUN" = "1" ]; then
    echo "[dry-run] $ASSET_URL"
    echo "[dry-run] akan dipasang dengan package manager $FAMILY"
    exit 0
fi

download "$ASSET_URL" "$TMPDIR_WORK/$ASSET_NAME"

# --- verifikasi SHA256 (fail-closed) ---
if [ "$SKIP_VERIFY" = "1" ]; then
    echo "SHA256    : dilewati atas permintaan --skip-verify"
else
    if [ -z "$SUMS_URL" ]; then
        echo "SHA256SUMS tidak ditemukan pada rilis — berhenti." >&2
        echo "Pakai --skip-verify bila tetap ingin memasang tanpa verifikasi." >&2
        exit 1
    fi
    if ! command -v sha256sum >/dev/null 2>&1; then
        echo "Perintah sha256sum tidak tersedia — berhenti." >&2
        echo "Pakai --skip-verify bila tetap ingin memasang tanpa verifikasi." >&2
        exit 1
    fi
    download "$SUMS_URL" "$TMPDIR_WORK/SHA256SUMS"
    EXPECTED="$(grep " $ASSET_NAME\$" "$TMPDIR_WORK/SHA256SUMS" | awk '{print $1}')"
    if [ -z "$EXPECTED" ]; then
        echo "Checksum $ASSET_NAME tidak ada di SHA256SUMS — berhenti." >&2
        exit 1
    fi
    ACTUAL="$(sha256sum "$TMPDIR_WORK/$ASSET_NAME" | awk '{print $1}')"
    if [ "$EXPECTED" != "$ACTUAL" ]; then
        echo "SHA256 tidak cocok untuk $ASSET_NAME — berhenti." >&2
        exit 1
    fi
    echo "SHA256    : cocok"
fi

# --- pasang ---
SUDO=""
if [ "$(id -u)" != "0" ]; then
    if command -v sudo >/dev/null 2>&1; then
        SUDO="sudo"
    else
        echo "Butuh sudo untuk memasang paket." >&2
        exit 1
    fi
fi
echo "Memasang  : $ASSET_NAME (mungkin diminta kata sandi admin)"
case "$FAMILY" in
    deb)
        if ! $SUDO apt-get install -y "$TMPDIR_WORK/$ASSET_NAME"; then
            echo "Mencoba lagi setelah apt-get update…"
            $SUDO apt-get update
            $SUDO apt-get install -y "$TMPDIR_WORK/$ASSET_NAME"
        fi ;;
    rpm)
        if command -v dnf >/dev/null 2>&1; then
            $SUDO dnf install -y "$TMPDIR_WORK/$ASSET_NAME"
        elif command -v zypper >/dev/null 2>&1; then
            $SUDO zypper --non-interactive install "$TMPDIR_WORK/$ASSET_NAME"
        else
            $SUDO rpm -Uvh --force "$TMPDIR_WORK/$ASSET_NAME"
        fi ;;
    pkg) $SUDO pacman -U --noconfirm "$TMPDIR_WORK/$ASSET_NAME" ;;
esac

echo ""
convert2native --version
echo "Setup pengaturan convert otomatis untuk perangkat ini:"
convert2native setup | tail -n +2
echo ""
echo "Jalankan GUI dengan: convert2native"
