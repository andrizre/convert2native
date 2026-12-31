#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Convert2Native — ubah .tar.gz / .AppImage / .flatpak / paket native menjadi paket native
.deb (Debian/Ubuntu), .rpm (Fedora/RHEL/openSUSE) dan .pkg.tar.zst (Arch).

GUI:  convert2native
CLI:  convert2native convert aplikasi.AppImage --format deb,rpm,pkg --out ./hasil
      convert2native inspect aplikasi.tar.gz

Tanpa dependensi Python pihak ketiga. Builder .deb/.rpm/.pkg.tar.zst ditulis
sendiri (pure Python) supaya jalan di distro mana pun; hanya konversi
.flatpak yang butuh `ostree` atau `flatpak` terpasang (bundle .flatpak adalah
OSTree static-delta, tidak bisa dibaca sebagai arsip biasa), dan
.pkg.tar.zst butuh perintah `zstd`.
"""

from __future__ import annotations

import argparse
import configparser
import gzip
import hashlib
import io
import json
import os
import platform
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

APP_NAME = "Convert2Native"
APP_VERSION = "3.0.1"
BUILD_EPOCH = int(os.environ.get("SOURCE_DATE_EPOCH", "0")) or int(time.time())


class ConvertError(Exception):
    """Kesalahan yang pesannya layak ditampilkan apa adanya ke pengguna."""


# --------------------------------------------------------------------------- #
# Metadata paket
# --------------------------------------------------------------------------- #

@dataclass
class PackageMeta:
    name: str = "aplikasi"                 # nama paket (slug)
    display_name: str = "Aplikasi"         # nama tampil (.desktop)
    version: str = "1.0.0"
    release: str = "1"
    arch: str = "x86_64"                   # x86_64 | aarch64 | all
    maintainer: str = "Convert2Native <convert2native@localhost>"
    description: str = "Aplikasi Linux"
    homepage: str = ""
    license: str = "custom"
    section: str = "utils"
    category: str = "Utility"
    terminal: bool = False
    depends: dict = field(default_factory=lambda: {"deb": [], "rpm": [], "pkg": []})

    def arch_for(self, fmt: str) -> str:
        if self.arch in ("all", "any", "noarch"):
            return {"deb": "all", "rpm": "noarch", "pkg": "any"}[fmt]
        if fmt == "deb":
            return {"x86_64": "amd64", "aarch64": "arm64"}.get(self.arch, self.arch)
        return self.arch

    def version_for(self, fmt: str) -> str:
        v = self.version.strip() or "1.0.0"
        if fmt == "rpm":
            v = v.replace("-", ".").replace(":", ".").replace("~", ".")
        elif fmt == "pkg":
            v = v.replace("-", ".").replace(":", ".").replace("/", ".")
        return v

    def filename_for(self, fmt: str) -> str:
        v, r = self.version_for(fmt), self.release
        if fmt == "deb":
            return f"{self.name}_{v}-{r}_{self.arch_for(fmt)}.deb"
        if fmt == "rpm":
            return f"{self.name}-{v}-{r}.{self.arch_for(fmt)}.rpm"
        return f"{self.name}-{v}-{r}-{self.arch_for(fmt)}.pkg.tar.zst"


def slugify(text: str) -> str:
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9+._-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-._")
    if not text or not text[0].isalnum():
        text = "app-" + text
    return text or "aplikasi"


_VERSION_RE = re.compile(r"(\d+(?:\.\d+){1,3}(?:[-._]?(?:alpha|beta|rc|pre|dev)\d*)?)", re.I)
_ARCH_TOKENS = {
    "x86_64": "x86_64", "amd64": "x86_64", "x64": "x86_64",
    "aarch64": "aarch64", "arm64": "aarch64",
    "armv7l": "armv7h", "armhf": "armv7h", "i386": "i686", "i686": "i686",
}
_NOISE_TOKENS = {
    "linux", "gnu", "glibc", "musl", "portable", "static", "release", "stable",
    "appimage", "flatpak", "tar", "gz", "xz", "bz2", "zst", "tgz", "setup",
    "installer", "bin", "binary", "build", "final", "official", "desktop",
}


def infer_from_filename(path: Path) -> dict:
    """Tebak nama/versi/arsitektur dari nama berkas, mis. Foo-1.2.3-x86_64.AppImage."""
    stem = path.name
    for suffix in (".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst", ".tgz",
                   ".appimage", ".flatpak", ".tar"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    arch = None
    version = None
    for token, normalized in sorted(_ARCH_TOKENS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", stem, re.I):
            arch = normalized
            stem = re.sub(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])",
                          " ", stem, flags=re.I)
            break
    m = _VERSION_RE.search(stem)
    if m:
        version = m.group(1).replace("_", ".")
    tokens = re.split(r"[-_ ]+", stem)
    name_tokens = []
    for tok in tokens:
        low = tok.lower()
        if low in _ARCH_TOKENS:
            arch = _ARCH_TOKENS[low]
            continue
        if low in _NOISE_TOKENS or _VERSION_RE.fullmatch(tok) or re.fullmatch(r"v?\d+(\.\d+)*", low):
            continue
        if version and tok in version:
            continue
        name_tokens.append(tok)
    display = " ".join(name_tokens).strip() or stem
    return {
        "name": slugify("-".join(name_tokens) or stem),
        "display_name": display[:1].upper() + display[1:] if display else "Aplikasi",
        "version": version,
        "arch": arch,
    }


def host_arch() -> str:
    m = platform.machine().lower()
    return _ARCH_TOKENS.get(m, m or "x86_64")


def elf_arch(path: Path):
    """Baca e_machine dari header ELF; None bila bukan ELF."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(20)
    except OSError:
        return None
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return None
    endian = "<" if head[5] == 1 else ">"
    machine = struct.unpack(endian + "H", head[18:20])[0]
    return {62: "x86_64", 183: "aarch64", 40: "armv7h", 3: "i686", 243: "riscv64"}.get(machine)


def is_elf(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == b"\x7fELF"
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# Berkas .desktop & metadata Flatpak
# --------------------------------------------------------------------------- #

def parse_desktop(path: Path) -> dict:
    data = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return data
    in_entry = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            in_entry = line == "[Desktop Entry]"
            continue
        if in_entry and "=" in line:
            key, _, value = line.partition("=")
            data.setdefault(key.strip(), value.strip())
    return data


def parse_flatpak_metadata(text: str) -> dict:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    try:
        parser.read_string(text)
    except configparser.Error:
        return {}
    out = {}
    for section in parser.sections():
        for key, value in parser.items(section):
            out[f"{section}.{key}"] = value
    return out


def desktop_exec_basename(exec_value: str) -> str:
    """Ambil nama program dari baris Exec= (buang %U, env, path, argumen)."""
    parts = re.findall(r'"([^"]+)"|(\S+)', exec_value or "")
    tokens = [a or b for a, b in parts]
    for tok in tokens:
        if tok in ("env", "/usr/bin/env") or "=" in tok and not tok.startswith("/"):
            continue
        return Path(tok).name
    return ""


# --------------------------------------------------------------------------- #
# Deteksi dependensi dari ELF (NEEDED)
# --------------------------------------------------------------------------- #

# soname -> (deb, rpm, arch). Hanya pustaka umum; sisanya dilaporkan sebagai
# peringatan supaya pengguna bisa menambahkannya sendiri di kolom dependensi.
SONAME_MAP = {
    "libc.so.6": ("libc6", "glibc", "glibc"),
    "libm.so.6": ("libc6", "glibc", "glibc"),
    "libdl.so.2": ("libc6", "glibc", "glibc"),
    "libpthread.so.0": ("libc6", "glibc", "glibc"),
    "librt.so.1": ("libc6", "glibc", "glibc"),
    "libstdc++.so.6": ("libstdc++6", "libstdc++", "gcc-libs"),
    "libgcc_s.so.1": ("libgcc-s1", "libgcc", "gcc-libs"),
    "libz.so.1": ("zlib1g", "zlib", "zlib"),
    "libssl.so.3": ("libssl3", "openssl-libs", "openssl"),
    "libcrypto.so.3": ("libssl3", "openssl-libs", "openssl"),
    "libcurl.so.4": ("libcurl4", "libcurl", "curl"),
    "libGL.so.1": ("libgl1", "mesa-libGL", "libglvnd"),
    "libEGL.so.1": ("libegl1", "mesa-libEGL", "libglvnd"),
    "libGLESv2.so.2": ("libgles2", "mesa-libGLES", "libglvnd"),
    "libvulkan.so.1": ("libvulkan1", "vulkan-loader", "vulkan-icd-loader"),
    "libX11.so.6": ("libx11-6", "libX11", "libx11"),
    "libxcb.so.1": ("libxcb1", "libxcb", "libxcb"),
    "libXext.so.6": ("libxext6", "libXext", "libxext"),
    "libXrender.so.1": ("libxrender1", "libXrender", "libxrender"),
    "libXi.so.6": ("libxi6", "libXi", "libxi"),
    "libXrandr.so.2": ("libxrandr2", "libXrandr", "libxrandr"),
    "libXcursor.so.1": ("libxcursor1", "libXcursor", "libxcursor"),
    "libXfixes.so.3": ("libxfixes3", "libXfixes", "libxfixes"),
    "libXcomposite.so.1": ("libxcomposite1", "libXcomposite", "libxcomposite"),
    "libXdamage.so.1": ("libxdamage1", "libXdamage", "libxdamage"),
    "libXScrnSaver.so.1": ("libxss1", "libXScrnSaver", "libxss"),
    "libXtst.so.6": ("libxtst6", "libXtst", "libxtst"),
    "libwayland-client.so.0": ("libwayland-client0", "libwayland-client", "wayland"),
    "libwayland-egl.so.1": ("libwayland-egl1", "libwayland-egl", "wayland"),
    "libgtk-3.so.0": ("libgtk-3-0", "gtk3", "gtk3"),
    "libgtk-4.so.1": ("libgtk-4-1", "gtk4", "gtk4"),
    "libgdk-3.so.0": ("libgtk-3-0", "gtk3", "gtk3"),
    "libglib-2.0.so.0": ("libglib2.0-0", "glib2", "glib2"),
    "libgio-2.0.so.0": ("libglib2.0-0", "glib2", "glib2"),
    "libgobject-2.0.so.0": ("libglib2.0-0", "glib2", "glib2"),
    "libcairo.so.2": ("libcairo2", "cairo", "cairo"),
    "libpango-1.0.so.0": ("libpango-1.0-0", "pango", "pango"),
    "libfreetype.so.6": ("libfreetype6", "freetype", "freetype2"),
    "libfontconfig.so.1": ("libfontconfig1", "fontconfig", "fontconfig"),
    "libpng16.so.16": ("libpng16-16", "libpng", "libpng"),
    "libjpeg.so.8": ("libjpeg-turbo8", "libjpeg-turbo", "libjpeg-turbo"),
    "libdbus-1.so.3": ("libdbus-1-3", "dbus-libs", "dbus"),
    "libsystemd.so.0": ("libsystemd0", "systemd-libs", "systemd-libs"),
    "libasound.so.2": ("libasound2", "alsa-lib", "alsa-lib"),
    "libpulse.so.0": ("libpulse0", "pulseaudio-libs", "libpulse"),
    "libsqlite3.so.0": ("libsqlite3-0", "sqlite-libs", "sqlite"),
    "libxml2.so.2": ("libxml2", "libxml2", "libxml2"),
    "libarchive.so.13": ("libarchive13", "libarchive", "libarchive"),
    "libzstd.so.1": ("libzstd1", "libzstd", "zstd"),
    "liblzma.so.5": ("liblzma5", "xz-libs", "xz"),
    "libbz2.so.1.0": ("libbz2-1.0", "bzip2-libs", "bzip2"),
    "libreadline.so.8": ("libreadline8", "readline", "readline"),
    "libncursesw.so.6": ("libncursesw6", "ncurses-libs", "ncurses"),
    "libtinfo.so.6": ("libtinfo6", "ncurses-libs", "ncurses"),
    "libffi.so.8": ("libffi8", "libffi", "libffi"),
    "libexpat.so.1": ("libexpat1", "expat", "expat"),
    "libudev.so.1": ("libudev1", "systemd-libs", "systemd-libs"),
    "libdrm.so.2": ("libdrm2", "libdrm", "libdrm"),
    "libgbm.so.1": ("libgbm1", "mesa-libgbm", "mesa"),
    "libnss3.so": ("libnss3", "nss", "nss"),
    "libnspr4.so": ("libnspr4", "nspr", "nspr"),
    "libatk-1.0.so.0": ("libatk1.0-0", "atk", "atk"),
    "libcups.so.2": ("libcups2", "cups-libs", "libcups"),
    "libsecret-1.so.0": ("libsecret-1-0", "libsecret", "libsecret"),
    "libnotify.so.4": ("libnotify4", "libnotify", "libnotify"),
}


def elf_needed(path: Path) -> list:
    readelf = shutil.which("readelf")
    if not readelf or not is_elf(path):
        return []
    try:
        out = subprocess.run([readelf, "-d", str(path)], capture_output=True,
                             text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", out)


# --------------------------------------------------------------------------- #
# Ekstraksi sumber
# --------------------------------------------------------------------------- #

@dataclass
class Extracted:
    kind: str                      # tar | appimage | flatpak
    root: Path                     # direktori hasil ekstrak
    desktop: dict = field(default_factory=dict)
    desktop_path: Path | None = None
    entry: str = ""                # perintah utama relatif terhadap payload
    flatpak_meta: dict = field(default_factory=dict)
    native_meta: dict = field(default_factory=dict)  # metadata .deb/.rpm/.pkg sumber
    warnings: list = field(default_factory=list)


def detect_kind(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(".appimage"):
        return "appimage"
    if name.endswith(".flatpak"):
        return "flatpak"
    if name.endswith(".deb"):
        return "deb"
    if name.endswith(".rpm"):
        return "rpm"
    if name.endswith((".pkg.tar.zst", ".pkg.tar.xz", ".pkg.tar.gz")):
        return "pkg"
    if name.endswith((".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar.zst", ".tar")):
        return "tar"
    # Tebak dari isi: ELF dengan penanda AppImage, atau arsip tar.
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError as exc:
        raise ConvertError(f"Tidak bisa membaca berkas: {exc}")
    if head[:8] == b"!<arch>\n":
        return "deb"
    if head[:4] == b"\xed\xab\xee\xdb":
        return "rpm"
    if head[:4] == b"\x7fELF" and head[8:11] in (b"\x02\x00\x00", b"\x01\x00\x00"):
        return "appimage"
    if tarfile.is_tarfile(path):
        return "tar"
    raise ConvertError(
        "Format tidak dikenali. Yang didukung: .tar.gz/.tar.xz/.tgz, .AppImage, .flatpak, .deb, .rpm, .pkg.tar.zst.")


def _safe_join(base: Path, member_name: str) -> Path | None:
    name = member_name.replace("\\", "/").lstrip("/")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    return base.joinpath(*parts) if parts else base


def sanitize_line(text) -> str:
    """Satu baris aman untuk field metadata (desktop/control/.PKGINFO)."""
    return " ".join(str(text or "").replace("\r", " ").replace("\n", " ")
                    .split())


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_tar(path: Path, dest: Path, kind: str = "tar",
                allow_absolute_symlinks: bool = False) -> Extracted:
    dest.mkdir(parents=True, exist_ok=True)
    try:
        tf = tarfile.open(path, "r:*")
    except tarfile.TarError as exc:
        raise ConvertError(f"Arsip tar tidak bisa dibuka: {exc}")
    skipped = 0
    dest_resolved = dest.resolve()
    deferred_links = []
    with tf:
        for member in tf.getmembers():
            target = _safe_join(dest, member.name)
            if target is None:
                skipped += 1
                continue
            if member.issym() or member.islnk():
                # Symlink/hardlink dibuat paling akhir, setelah semua berkas
                # reguler selesai — entri berikutnya tidak bisa menulis
                # menembus symlink ke luar dest.
                deferred_links.append((member, target))
                continue
            if member.isdir():
                if target.is_symlink():
                    skipped += 1
                    continue
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                # Tolak menulis bila ada komponen path yang symlink.
                parent = target.parent
                unsafe = False
                while parent != dest and dest in parent.parents:
                    if parent.is_symlink():
                        unsafe = True
                        break
                    parent = parent.parent
                if unsafe or target.is_symlink():
                    skipped += 1
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with open(target, "wb") as fh:
                    shutil.copyfileobj(src, fh)
                os.chmod(target, member.mode & 0o777 or 0o644)
            # device/fifo dsb. sengaja dilewati: tidak layak masuk paket native
        for member, target in deferred_links:
            if member.islnk():
                src = _safe_join(dest, member.linkname)
                target.parent.mkdir(parents=True, exist_ok=True)
                if src and src.exists() and not src.is_symlink():
                    if target.exists() or target.is_symlink():
                        target.unlink()
                    shutil.copy2(src, target)
                continue
            # Symlink hanya boleh menunjuk ke dalam dest.
            linkname = member.linkname
            if os.path.isabs(linkname):
                if not allow_absolute_symlinks:
                    skipped += 1
                    continue
                # Symlink absolut di paket native menunjuk path sistem
                # tujuan (mis. /usr/bin/...); aman disimpan apa adanya
                # karena penulisan berkas sudah selesai sebelum link dibuat.
            else:
                resolved = (target.parent / linkname).resolve()
                if resolved != dest_resolved and dest_resolved not in resolved.parents:
                    skipped += 1
                    continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                target.unlink()
            os.symlink(linkname, target)
    warnings = []
    if skipped:
        warnings.append(f"{skipped} entri tar dengan path/symlink tidak aman "
                        "dilewati.")
    root = dest if kind != "tar" else _strip_single_root(dest)
    # Tolak tarball source code dengan pesan jelas, bukan paket kosong.
    names = {p.name for p in root.iterdir()} if root.exists() else set()
    if kind == "tar" and names & {"CMakeLists.txt", "configure.ac", "meson.build", "Cargo.toml"} \
            and not _find_executables(root):
        raise ConvertError(
            "Tarball ini kelihatan seperti source code (ada "
            f"{', '.join(sorted(names & {'CMakeLists.txt', 'configure.ac', 'meson.build', 'Cargo.toml'}))}), "
            "belum ada binary-nya. Convert2Native mengemas binary yang sudah jadi — "
            "compile dulu, atau pakai tarball rilis binary dari proyeknya.")
    desktop, desktop_path = _find_desktop(root)
    return Extracted(kind, root, desktop, desktop_path, warnings=warnings)


def _strip_single_root(dest: Path) -> Path:
    entries = [p for p in dest.iterdir() if p.name not in (".", "..")]
    if len(entries) == 1 and entries[0].is_dir() and not entries[0].is_symlink():
        inner = entries[0]
        # Jangan strip bila folder tunggal itu sendiri layout rootfs (usr/, opt/)
        if inner.name not in ("usr", "etc", "opt", "var"):
            return inner
    return dest


def _find_desktop(root: Path):
    candidates = []
    for pattern in ("*.desktop", "usr/share/applications/*.desktop",
                    "share/applications/*.desktop", "export/share/applications/*.desktop"):
        candidates.extend(sorted(root.glob(pattern)))
    if not candidates:
        candidates = sorted(root.rglob("*.desktop"))[:5]
    for cand in candidates:
        data = parse_desktop(cand)
        if data.get("Name") or data.get("Exec"):
            return data, cand
    return {}, None


def _find_executables(root: Path, limit: int = 400) -> list:
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__")]
        for name in filenames:
            p = Path(dirpath) / name
            if p.is_symlink():
                continue
            try:
                if os.access(p, os.X_OK) and p.stat().st_size > 0:
                    found.append(p)
            except OSError:
                pass
            if len(found) >= limit:
                return found
    return found


def extract_appimage(path: Path, dest: Path, log=lambda *_: None) -> Extracted:
    dest.mkdir(parents=True, exist_ok=True)
    payload = None
    warnings = []
    # Cara aman dulu: potong image squashfs-nya dan bongkar dengan unsquashfs,
    # tanpa menjalankan binary AppImage sama sekali.
    unsquashfs = shutil.which("unsquashfs")
    offset = _squashfs_offset(path)
    if unsquashfs and offset is not None:
        image = dest / "image.squashfs"
        with open(path, "rb") as src, open(image, "wb") as out:
            src.seek(offset)
            shutil.copyfileobj(src, out)
        target = dest / "squashfs-root"
        proc = subprocess.run([unsquashfs, "-d", str(target), "-f", str(image)],
                              capture_output=True, text=True, timeout=600)
        image.unlink(missing_ok=True)
        if proc.returncode == 0 and target.exists():
            payload = target
            log("AppImage dibongkar dengan unsquashfs (binary tidak dijalankan).")
    if payload is None:
        warnings.append(
            "AppImage dibongkar dengan --appimage-extract, artinya runtime-nya "
            "dijalankan sekali. Pasang squashfs-tools agar bisa dibongkar tanpa "
            "menjalankan binary.")
        work = dest / "extract"
        work.mkdir(parents=True, exist_ok=True)
        copied = work / "app.AppImage"
        shutil.copy2(path, copied)
        copied.chmod(0o755)
        proc = subprocess.run([str(copied), "--appimage-extract"], cwd=work,
                              capture_output=True, text=True, timeout=600)
        target = work / "squashfs-root"
        if proc.returncode != 0 or not target.exists():
            raise ConvertError(
                "AppImage gagal dibongkar (--appimage-extract gagal). "
                f"Keluaran: {(proc.stderr or proc.stdout).strip()[:400]}")
        payload = target
    desktop, desktop_path = _find_desktop(payload)
    return Extracted("appimage", payload, desktop, desktop_path,
                     entry="AppRun", warnings=warnings)


def _squashfs_offset(path: Path):
    """Cari magic squashfs 'hsqs' di dalam AppImage type-2 (streaming)."""
    try:
        size = path.stat().st_size
        candidates = []
        overlap = b""
        base = 0
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(4 * 1024 * 1024)
                if not chunk:
                    break
                data = overlap + chunk
                start = 0
                while True:
                    pos = data.find(b"hsqs", start)
                    if pos == -1:
                        break
                    candidates.append(base - len(overlap) + pos)
                    start = pos + 1
                overlap = data[-3:]
                base += len(chunk)
            # Magic bisa muncul kebetulan di dalam ELF; ambil kemunculan
            # terakhir yang masuk akal (bytes_used di offset 40 <= sisa).
            for pos in reversed(candidates):
                if pos + 96 <= size:
                    fh.seek(pos + 40)
                    raw = fh.read(8)
                    if len(raw) == 8:
                        bytes_used = struct.unpack("<Q", raw)[0]
                        if 0 < bytes_used <= size - pos + 4096:
                            return pos
    except OSError:
        return None
    return None


def extract_flatpak(path: Path, dest: Path, log=lambda *_: None) -> Extracted:
    """Bundle .flatpak = OSTree static-delta; wajib lewat ostree/flatpak."""
    dest.mkdir(parents=True, exist_ok=True)
    warnings = []
    ostree = shutil.which("ostree")
    flatpak = shutil.which("flatpak")
    checkout = None
    if ostree:
        repo = dest / "repo"
        _run([ostree, "init", f"--repo={repo}", "--mode=bare-user"], "ostree init")
        _run([ostree, f"--repo={repo}", "static-delta", "apply-offline", str(path)],
             "ostree static-delta apply-offline")
        refs = _run([ostree, f"--repo={repo}", "refs"], "ostree refs").stdout.split()
        if refs:
            ref = next((r for r in refs if r.startswith("app/")), refs[0])
        else:
            # apply-offline mengimpor objeknya saja, tanpa membuat ref.
            # Commit-nya ditemukan dari objek *.commit di repo.
            commits = sorted(repo.glob("objects/??/*.commit"))
            if not commits:
                raise ConvertError("Bundle .flatpak tidak berisi commit aplikasi apa pun.")
            ref = commits[0].parent.name + commits[0].name[: -len(".commit")]
        checkout = dest / "checkout"
        _run([ostree, f"--repo={repo}", "checkout", "-U", ref, str(checkout)],
             "ostree checkout")
        log(f"Bundle Flatpak dibongkar via ostree ({ref}).")
    elif flatpak:
        home = dest / "home"
        home.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, HOME=str(home),
                   XDG_DATA_HOME=str(home / ".local/share"))
        proc = subprocess.run(
            [flatpak, "install", "--user", "-y", "--no-deps", "--bundle", str(path)],
            capture_output=True, text=True, timeout=900, env=env)
        apps = list((home / ".local/share/flatpak/app").glob("*/current/active")) \
            if (home / ".local/share/flatpak/app").exists() else []
        if proc.returncode != 0 or not apps:
            raise ConvertError(
                "flatpak install --bundle gagal: "
                f"{(proc.stderr or proc.stdout).strip()[:400]}")
        checkout = apps[0]
        log("Bundle Flatpak dibongkar via flatpak install ke direktori sementara.")
    else:
        raise ConvertError(
            "Konversi .flatpak butuh perintah `ostree` atau `flatpak` terpasang "
            "(bundle .flatpak adalah OSTree static-delta, bukan arsip biasa).\n"
            "  Debian/Ubuntu: sudo apt install ostree\n"
            "  Fedora:        sudo dnf install ostree\n"
            "  Arch:          sudo pacman -S ostree")
    meta_text = ""
    meta_file = checkout / "metadata"
    if meta_file.exists():
        meta_text = meta_file.read_text(encoding="utf-8", errors="replace")
    flat_meta = parse_flatpak_metadata(meta_text)
    desktop, desktop_path = _find_desktop(checkout)
    runtime = flat_meta.get("Application.runtime", "")
    if runtime:
        warnings.append(
            f"Runtime Flatpak ({runtime}) TIDAK ikut di dalam bundle dan tidak "
            "bisa dibundel ke paket native. Paket hasil hanya berisi berkas "
            "aplikasinya; pustaka runtime harus tersedia di sistem tujuan. "
            "Cek dependensi yang terdeteksi sebelum membagikan paketnya.")
    return Extracted("flatpak", checkout, desktop, desktop_path,
                     entry=flat_meta.get("Application.command", ""),
                     flatpak_meta=flat_meta, warnings=warnings)


def _run(cmd, label):
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if proc.returncode != 0:
        raise ConvertError(f"{label} gagal: {(proc.stderr or proc.stdout).strip()[:400]}")
    return proc



# --------------------------------------------------------------------------- #
# Konversi native-ke-native (.deb/.rpm/.pkg.tar.zst saling tukar)
# --------------------------------------------------------------------------- #

# Nama paket non-pustaka yang umum, untuk menerjemahkan dependensi antar
# keluarga distro: (deb, rpm, arch).
_PACKAGE_NAME_MAP = [
    ("python3", "python3", "python"),
    ("python3-tk", "python3-tkinter", "tk"),
    ("zstd", "zstd", "zstd"),
    ("librsvg2-bin", "librsvg2-tools", "librsvg"),
    ("squashfs-tools", "squashfs-tools", "squashfs-tools"),
    ("ostree", "ostree", "ostree"),
    ("flatpak", "flatpak", "flatpak"),
    ("zenity", "zenity", "zenity"),
    ("policykit-1", "polkit", "polkit"),
    ("ca-certificates", "ca-certificates", "ca-certificates"),
    ("fontconfig", "fontconfig", "fontconfig"),
    ("desktop-file-utils", "desktop-file-utils", "desktop-file-utils"),
    ("hicolor-icon-theme", "hicolor-icon-theme", "hicolor-icon-theme"),
    ("shared-mime-info", "shared-mime-info", "shared-mime-info"),
    ("xdg-utils", "xdg-utils", "xdg-utils"),
    ("curl", "curl", "curl"),
    ("wget", "wget", "wget"),
    ("git", "git", "git"),
    ("ffmpeg", "ffmpeg", "ffmpeg"),
    ("imagemagick", "ImageMagick", "imagemagick"),
    ("sqlite3", "sqlite", "sqlite"),
    ("openssl", "openssl", "openssl"),
    ("libnotify-bin", "libnotify", "libnotify"),
    ("dbus", "dbus", "dbus"),
    ("systemd", "systemd", "systemd"),
    ("udev", "systemd-udev", "systemd"),
    ("mesa-utils", "mesa-demos", "mesa-demos"),
    ("vulkan-tools", "vulkan-tools", "vulkan-tools"),
    ("alsa-utils", "alsa-utils", "alsa-utils"),
    ("pulseaudio", "pulseaudio", "pulseaudio"),
    ("pipewire", "pipewire", "pipewire"),
    ("wireplumber", "wireplumber", "wireplumber"),
    ("bluez", "bluez", "bluez"),
    ("network-manager", "NetworkManager", "networkmanager"),
    ("udisks2", "udisks2", "udisks2"),
    ("upower", "upower", "upower"),
    ("accountsservice", "accountsservice", "accountsservice"),
    ("gstreamer1.0-plugins-base", "gstreamer1-plugins-base", "gst-plugins-base"),
    ("gstreamer1.0-plugins-good", "gstreamer1-plugins-good", "gst-plugins-good"),
    ("libreoffice", "libreoffice", "libreoffice-fresh"),
    ("firefox", "firefox", "firefox"),
    ("chromium", "chromium", "chromium"),
    ("default-jre", "java-latest-openjdk", "jre-openjdk"),
    ("nodejs", "nodejs", "nodejs"),
    ("npm", "npm", "npm"),
    ("ruby", "ruby", "ruby"),
    ("perl", "perl", "perl"),
    ("php", "php", "php"),
    ("lua5.4", "lua", "lua"),
    ("tcl", "tcl", "tcl"),
    ("tk", "tk", "tk"),
    ("wine", "wine", "wine"),
    ("steam", "steam", "steam"),
    ("dosbox", "dosbox", "dosbox"),
    ("scummvm", "scummvm", "scummvm"),
    ("retroarch", "retroarch", "retroarch"),
    ("godot", "godot", "godot"),
    ("blender", "blender", "blender"),
    ("gimp", "gimp", "gimp"),
    ("inkscape", "inkscape", "inkscape"),
    ("krita", "krita", "krita"),
    ("obs-studio", "obs-studio", "obs-studio"),
    ("vlc", "vlc", "vlc"),
    ("mpv", "mpv", "mpv"),
    ("audacity", "audacity", "audacity"),
    ("kdenlive", "kdenlive", "kdenlive"),
]


def _dep_name(raw: str) -> str:
    """Nama paket dari entri dependensi (buang versi/alternatif/arsitektur)."""
    name = raw.split("|")[0].strip()
    name = re.split(r"[\s(<>=:]", name)[0].strip()
    return name


def translate_depends(source_fmt: str, raw_deps: list) -> tuple:
    """Terjemahkan dependensi paket sumber ke tiga keluarga distro.

    Mengembalikan (depends dict, daftar nama yang tidak dikenal pemetaannya).
    Nama tak dikenal diteruskan apa adanya ke semua format + diperingatkan,
    karena dependensi dari ELF juga dideteksi ulang saat konversi.
    """
    index = {"deb": 0, "rpm": 1, "pkg": 2}[source_fmt]
    table = {}
    for triple in _PACKAGE_NAME_MAP + list(SONAME_MAP.values()):
        table.setdefault(triple[index], triple)
    depends = {"deb": [], "rpm": [], "pkg": []}
    unknown = []
    for raw in raw_deps:
        if str(raw).strip().startswith(("rpmlib(", "config(")):
            continue
        name = _dep_name(str(raw))
        if not name or name.startswith(("rpmlib(", "/", "config(")):
            continue
        triple = table.get(name)
        if triple:
            for fmt, pkg in zip(("deb", "rpm", "pkg"), triple):
                if pkg not in depends[fmt]:
                    depends[fmt].append(pkg)
        else:
            unknown.append(name)
            for fmt in depends:
                if name not in depends[fmt]:
                    depends[fmt].append(name)
    return depends, unknown


def _normalize_native_arch(arch: str) -> str:
    arch = (arch or "").strip().lower()
    return {"amd64": "x86_64", "arm64": "aarch64", "all": "all",
            "noarch": "all", "any": "all", "x86_64": "x86_64",
            "aarch64": "aarch64", "armhf": "armv7l", "armel": "armv6l",
            "i386": "i686", "i686": "i686"}.get(arch, arch or "all")


def _split_version_release(value: str) -> tuple:
    """'1:2.3.4-5' -> ('2.3.4', '5'); tanpa strip -> (value, '1')."""
    value = (value or "").strip()
    if ":" in value:                      # epoch dibuang
        value = value.split(":", 1)[1]
    if "-" in value:
        version, release = value.rsplit("-", 1)
        return version or "1.0.0", release or "1"
    return value or "1.0.0", "1"


def _payload_stream(stream, compressor: str):
    """Stream dekompresi payload RPM tanpa memuat seluruhnya ke RAM."""
    compressor = (compressor or "gzip").lower()
    if compressor in ("gzip", "gz", ""):
        return gzip.GzipFile(fileobj=stream)
    if compressor in ("xz", "lzma"):
        import lzma
        return lzma.LZMAFile(stream)
    if compressor in ("bzip2", "bz2"):
        import bz2
        return bz2.BZ2File(stream)
    if compressor in ("zstd", "zst"):
        try:
            import zstandard
            return zstandard.ZstdDecompressor().stream_reader(stream)
        except ImportError:
            pass
        zstd = shutil.which("zstd")
        if not zstd:
            raise ConvertError(
                "Payload terkompresi zstd butuh perintah zstd untuk dibongkar.")
        proc = subprocess.Popen([zstd, "-d", "-c"], stdin=stream,
                                stdout=subprocess.PIPE)
        return proc.stdout
    raise ConvertError(f"Kompresor payload RPM tidak dikenal: {compressor}")


def _decompress_payload(data: bytes, compressor: str) -> bytes:
    compressor = (compressor or "gzip").lower()
    if compressor in ("gzip", "gz", ""):
        return gzip.decompress(data)
    if compressor in ("xz", "lzma"):
        import lzma
        return lzma.decompress(data)
    if compressor in ("bzip2", "bz2"):
        import bz2
        return bz2.decompress(data)
    if compressor in ("zstd", "zst"):
        try:
            import zstandard
            return zstandard.ZstdDecompressor().decompress(
                data, max_output_size=1 << 31)
        except ImportError:
            pass
        zstd = shutil.which("zstd")
        if not zstd:
            raise ConvertError(
                "Payload terkompresi zstd butuh perintah zstd untuk dibongkar.")
        proc = subprocess.run([zstd, "-d", "-c"], input=data,
                              capture_output=True, timeout=900)
        if proc.returncode != 0:
            raise ConvertError("Gagal mendekompresi payload zstd.")
        return proc.stdout
    raise ConvertError(f"Kompresi payload tidak dikenal: {compressor}")


def _extract_tar_bytes(data: bytes, dest: Path, kind: str) -> Extracted:
    with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as fh:
        fh.write(data)
        tmp = Path(fh.name)
    try:
        return extract_tar(tmp, dest, kind=kind, allow_absolute_symlinks=True)
    finally:
        tmp.unlink(missing_ok=True)


def _parse_deb_control(text: str) -> dict:
    fields = {}
    key = None
    for line in text.splitlines():
        if line[:1] in (" ", "\t") and key:
            fields[key] += "\n" + line[1:]
        elif ":" in line:
            key, value = line.split(":", 1)
            key = key.strip()
            fields[key] = value.strip()
    return fields


def extract_deb(path: Path, dest: Path, log=lambda *_: None) -> Extracted:
    data = path.read_bytes()
    if not data.startswith(b"!<arch>\n"):
        raise ConvertError("Berkas .deb tidak valid (bukan arsip ar).")
    members = {}
    offset = 8
    while offset + 60 <= len(data):
        header = data[offset:offset + 60]
        name = header[0:16].decode("ascii", "replace").strip().rstrip("/")
        try:
            size = int(header[48:58].decode("ascii", "replace").strip() or 0)
        except ValueError:
            break
        members[name] = data[offset + 60:offset + 60 + size]
        offset += 60 + size + (size % 2)
    control_name = next((n for n in members if n.startswith("control.tar")), None)
    data_name = next((n for n in members if n.startswith("data.tar")), None)
    if not control_name or not data_name:
        raise ConvertError("Berkas .deb tidak punya control.tar/data.tar.")
    control = {}
    scripts = []
    with tarfile.open(fileobj=io.BytesIO(members[control_name]),
                      mode="r:*") as tf:
        for member in tf.getmembers():
            base = Path(member.name).name
            if base in ("preinst", "postinst", "prerm", "postrm", "config"):
                scripts.append(base)
            if base == "control" and member.isfile():
                control = _parse_deb_control(
                    tf.extractfile(member).read().decode("utf-8", "replace"))
    version, release = _split_version_release(control.get("Version", ""))
    depends, unknown = translate_depends(
        "deb", [d for d in control.get("Depends", "").split(",") if d.strip()])
    extracted = _extract_tar_bytes(members[data_name], dest, "deb")
    extracted.native_meta = {
        "name": control.get("Package", ""), "version": version,
        "release": release, "arch": _normalize_native_arch(control.get("Architecture", "")),
        "maintainer": control.get("Maintainer", ""),
        "description": control.get("Description", "").splitlines()[0]
                       if control.get("Description") else "",
        "homepage": control.get("Homepage", ""), "license": "",
        "section": control.get("Section", ""), "depends": depends,
    }
    if scripts:
        extracted.warnings.append(
            "Skrip maintainer .deb (" + ", ".join(scripts) + ") tidak ikut "
            "dikonversi — periksa apakah paket tujuan membutuhkannya.")
    if unknown:
        extracted.warnings.append(
            "Dependensi .deb belum dikenal pemetaannya, diteruskan apa "
            "adanya: " + ", ".join(unknown))
    log(f"Paket .deb: {extracted.native_meta['name']} {version}-{release}")
    return extracted


_RPM_TYPES = {0: ("x", 1), 1: ("B", 1), 2: ("B", 1), 3: ("H", 2),
              4: ("I", 4), 5: ("Q", 8), 6: (None, 1), 7: (None, 1),
              8: (None, 1), 9: (None, 1)}


def _rpm_parse_header(data: bytes, offset: int) -> tuple:
    """Baca satu header RPM; kembalikan (dict tag->nilai, offset sesudahnya)."""
    if data[offset:offset + 3] != b"\x8e\xad\xe8":
        raise ConvertError("Header RPM tidak valid.")
    count, store_size = struct.unpack(">II", data[offset + 8:offset + 16])
    index_at = offset + 16
    store_at = index_at + count * 16
    store = data[store_at:store_at + store_size]
    values = {}
    for i in range(count):
        tag, typ, off, num = struct.unpack(
            ">IIII", data[index_at + i * 16:index_at + i * 16 + 16])
        if typ == 6:                       # string
            end = store.find(b"\x00", off)
            values[tag] = store[off:end].decode("utf-8", "replace")
        elif typ in (8, 9):                # string array / i18n string
            items, pos = [], off
            for _ in range(num):
                end = store.find(b"\x00", pos)
                items.append(store[pos:end].decode("utf-8", "replace"))
                pos = end + 1
            values[tag] = items
        elif typ in _RPM_TYPES and _RPM_TYPES[typ][0]:
            fmt, size = _RPM_TYPES[typ]
            values[tag] = [struct.unpack_from(">" + fmt, store, off + j * size)[0]
                           for j in range(num)]
        elif typ == 7:                     # bin
            values[tag] = store[off:off + num]
    return values, store_at + store_size


def _extract_cpio_stream(stream, dest: Path) -> list:
    """Bongkar payload cpio newc dari stream (format payload RPM) aman.

    Berkas besar disalin per potongan, tidak dimuat seluruhnya ke RAM.
    """
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    warnings, skipped, deferred = [], 0, []
    offset = 0
    while True:
        header = stream.read(110)
        if len(header) < 110 or header[:6] not in (b"070701", b"070702"):
            break
        try:
            fields = [int(header[6 + i * 8:14 + i * 8], 16)
                      for i in range(13)]
        except ValueError:
            break
        mode, filesize, namesize = fields[1], fields[6], fields[11]
        if namesize < 1 or namesize > 65536 or filesize < 0:
            break
        raw_name = stream.read(namesize)
        if len(raw_name) < namesize:
            break
        name = raw_name[:-1].decode("utf-8", "replace")
        offset += 110 + namesize
        pad = (-offset) % 4
        if pad:
            stream.read(pad)
            offset += pad
        body_at = offset
        offset = body_at + filesize + ((-filesize) % 4)
        if name in ("TRAILER!!!", ""):
            break
        target = _safe_join(dest, name)
        kind_bits = mode & 0o170000
        if target is None:
            skipped += 1
            _skip_stream(stream, filesize + ((-filesize) % 4))
            continue
        if kind_bits == 0o120000:          # symlink: buat paling akhir
            body = stream.read(filesize)
            _skip_stream(stream, (-filesize) % 4)
            deferred.append((target, body.decode("utf-8", "replace")))
        elif kind_bits == 0o040000:
            _skip_stream(stream, filesize + ((-filesize) % 4))
            if not target.is_symlink():
                target.mkdir(parents=True, exist_ok=True)
        elif kind_bits == 0o100000:
            parent, unsafe = target.parent, False
            while parent != dest and dest in parent.parents:
                if parent.is_symlink():
                    unsafe = True
                    break
                parent = parent.parent
            if unsafe or target.is_symlink():
                skipped += 1
                _skip_stream(stream, filesize + ((-filesize) % 4))
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            remaining = filesize
            with open(target, "wb") as out:
                while remaining > 0:
                    chunk = stream.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    out.write(chunk)
                    remaining -= len(chunk)
            _skip_stream(stream, (-filesize) % 4)
            os.chmod(target, mode & 0o7777 or 0o644)
        else:                              # device/fifo/socket dilewati
            _skip_stream(stream, filesize + ((-filesize) % 4))
    for target, linkname in deferred:
        if not os.path.isabs(linkname):
            resolved = (target.parent / linkname).resolve()
            if resolved != dest_resolved and dest_resolved not in resolved.parents:
                skipped += 1
                continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            target.unlink()
        os.symlink(linkname, target)
    if skipped:
        warnings.append(f"{skipped} entri payload RPM tidak aman dilewati.")
    return warnings


def _skip_stream(stream, count: int):
    while count > 0:
        chunk = stream.read(min(1 << 20, count))
        if not chunk:
            return
        count -= len(chunk)


def _extract_cpio(data: bytes, dest: Path) -> list:
    return _extract_cpio_stream(io.BytesIO(data), dest)


def _read_rpm_header(stream):
    """Baca satu header RPM dari stream; kembalikan (values, bytes_dibaca)."""
    intro = stream.read(16)
    if len(intro) < 16:
        raise ConvertError("Header RPM terpotong.")
    count, store_size = struct.unpack(">II", intro[8:16])
    rest = stream.read(count * 16 + store_size)
    if len(rest) < count * 16 + store_size:
        raise ConvertError("Header RPM terpotong.")
    values, _end = _rpm_parse_header(intro + rest, 0)
    return values, 16 + len(rest)


def extract_rpm(path: Path, dest: Path, log=lambda *_: None) -> Extracted:
    with open(path, "rb") as stream:
        lead = stream.read(96)
        if len(lead) < 96 or lead[:4] != b"\xed\xab\xee\xdb":
            raise ConvertError(
                "Berkas .rpm tidak valid (lead RPM tidak ditemukan).")
        _sig, read = _read_rpm_header(stream)
        offset = 96 + read
        pad = (-offset) % 8                # signature header di-pad ke 8
        if pad:
            stream.read(pad)
        header, _read = _read_rpm_header(stream)
        compressor = header.get(1125, "gzip")  # PAYLOADCOMPRESSOR
        if isinstance(compressor, list):
            compressor = compressor[0] if compressor else "gzip"
        warnings = _extract_cpio_stream(
            _payload_stream(stream, compressor), dest)
    desktop, desktop_path = _find_desktop(dest)
    requires = header.get(1049, [])        # REQUIRENAME
    if isinstance(requires, str):
        requires = [requires]
    depends, unknown = translate_depends("rpm", requires)
    scripts = [label for tag, label in
               ((1023, "prein"), (1024, "postin"), (1025, "preun"),
                (1026, "postun")) if header.get(tag)]
    if scripts:
        warnings.append(
            "Scriptlet .rpm (" + ", ".join(scripts) + ") tidak ikut "
            "dikonversi — periksa apakah paket tujuan membutuhkannya.")
    if unknown:
        warnings.append(
            "Dependensi .rpm belum dikenal pemetaannya, diteruskan apa "
            "adanya: " + ", ".join(unknown))
    summary = header.get(1004, "")
    if isinstance(summary, list):
        summary = summary[0] if summary else ""
    extracted = Extracted("rpm", dest, desktop, desktop_path, warnings=warnings)
    extracted.native_meta = {
        "name": header.get(1000, ""), "version": header.get(1001, ""),
        "release": str(header.get(1002, "1")).split(".")[0] or "1",
        "arch": _normalize_native_arch(header.get(1022, "")),
        "maintainer": "", "description": summary,
        "homepage": header.get(1020, ""), "license": header.get(1014, ""),
        "section": "", "depends": depends,
    }
    log(f"Paket .rpm: {extracted.native_meta['name']} "
        f"{extracted.native_meta['version']}-{extracted.native_meta['release']}")
    return extracted


def extract_pkg(path: Path, dest: Path, log=lambda *_: None) -> Extracted:
    raw = path.read_bytes()
    name = path.name.lower()
    if name.endswith(".zst"):
        tar_bytes = _decompress_payload(raw, "zstd")
    elif name.endswith(".xz"):
        tar_bytes = _decompress_payload(raw, "xz")
    elif name.endswith(".gz"):
        tar_bytes = _decompress_payload(raw, "gzip")
    else:
        tar_bytes = raw
    info, scripts = {}, []
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for member in tf.getmembers():
            base = Path(member.name).name
            if base == ".INSTALL":
                scripts.append(base)
            if base == ".PKGINFO" and member.isfile():
                for line in tf.extractfile(member).read().decode(
                        "utf-8", "replace").splitlines():
                    if " = " in line:
                        key, value = line.split(" = ", 1)
                        info.setdefault(key.strip(), []).append(value.strip())
    if "pkgname" not in info:
        raise ConvertError("Berkas .pkg.tar tidak punya .PKGINFO — bukan paket Arch?")
    version, release = _split_version_release(info.get("pkgver", [""])[0])
    depends, unknown = translate_depends("pkg", info.get("depend", []))
    # Ekstrak payload tanpa berkas metadata Arch di akar.
    with tempfile.TemporaryDirectory(prefix="convert2native-pkg-") as tmp:
        tmp_tar = Path(tmp) / "payload.tar"
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as src, \
                tarfile.open(tmp_tar, "w") as dst:
            for member in src.getmembers():
                if Path(member.name).name in (".PKGINFO", ".MTREE",
                                              ".INSTALL", ".BUILDINFO") \
                        and "/" not in member.name.strip("./"):
                    continue
                dst.addfile(member, src.extractfile(member)
                            if member.isfile() else None)
        extracted = extract_tar(tmp_tar, dest, kind="pkg",
                                allow_absolute_symlinks=True)
    extracted.native_meta = {
        "name": info["pkgname"][0], "version": version, "release": release,
        "arch": _normalize_native_arch(info.get("arch", [""])[0]),
        "maintainer": info.get("packager", [""])[0],
        "description": info.get("pkgdesc", [""])[0],
        "homepage": info.get("url", [""])[0],
        "license": info.get("license", [""])[0],
        "section": "", "depends": depends,
    }
    if scripts:
        extracted.warnings.append(
            "Skrip .INSTALL Arch tidak ikut dikonversi — periksa apakah "
            "paket tujuan membutuhkannya.")
    if unknown:
        extracted.warnings.append(
            "Dependensi Arch belum dikenal pemetaannya, diteruskan apa "
            "adanya: " + ", ".join(unknown))
    log(f"Paket Arch: {extracted.native_meta['name']} {version}-{release}")
    return extracted


def extract_source(path: Path, dest: Path, log=lambda *_: None) -> Extracted:
    kind = detect_kind(path)
    if kind == "tar":
        return extract_tar(path, dest)
    if kind == "appimage":
        return extract_appimage(path, dest, log)
    if kind == "flatpak":
        return extract_flatpak(path, dest, log)
    if kind == "deb":
        return extract_deb(path, dest, log)
    if kind == "rpm":
        return extract_rpm(path, dest, log)
    if kind == "pkg":
        return extract_pkg(path, dest, log)
    raise ConvertError(f"Jenis sumber tidak dikenal: {kind}")


# --------------------------------------------------------------------------- #
# Menyusun rootfs paket (staging)
# --------------------------------------------------------------------------- #

def _copy_tree(src: Path, dst: Path):
    """Salin pohon berkas mempertahankan symlink & mode, tanpa mengikuti symlink."""
    dst.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src):
        rel = Path(dirpath).relative_to(src)
        out_dir = dst / rel
        out_dir.mkdir(parents=True, exist_ok=True)
        for name in list(dirnames):
            p = Path(dirpath) / name
            if p.is_symlink():
                target = out_dir / name
                if target.exists() or target.is_symlink():
                    target.unlink()
                os.symlink(os.readlink(p), target)
                dirnames.remove(name)
        for name in filenames:
            p = Path(dirpath) / name
            target = out_dir / name
            if p.is_symlink():
                if target.exists() or target.is_symlink():
                    target.unlink()
                os.symlink(os.readlink(p), target)
            else:
                shutil.copy2(p, target)


def _write_file(path: Path, content: str, mode: int = 0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)


def build_staging(extracted: Extracted, meta: PackageMeta, staging: Path,
                  log=lambda *_: None) -> list:
    """Susun isi paket di `staging`. Mengembalikan daftar peringatan."""
    warnings = list(extracted.warnings)
    staging.mkdir(parents=True, exist_ok=True)
    root = extracted.root
    name = meta.name
    wrapper_target = None      # path absolut di sistem tujuan yang dijalankan wrapper
    wrapper_env = []

    if extracted.kind in ("deb", "rpm", "pkg"):
        # Paket native sudah rootfs: salin apa adanya, metadata saja yang
        # diterjemahkan ke format tujuan.
        for part in sorted(root.iterdir()):
            if part.is_dir() and not part.is_symlink():
                _copy_tree(part, staging / part.name)
            elif part.is_symlink():
                target = staging / part.name
                if target.exists() or target.is_symlink():
                    target.unlink()
                os.symlink(os.readlink(part), target)
            elif part.is_file():
                shutil.copy2(part, staging / part.name)
        log(f"Paket {extracted.kind} dibongkar apa adanya (rootfs).")
    elif extracted.kind == "flatpak":
        files_dir = root / "files"
        payload_src = files_dir if files_dir.is_dir() else root
        _copy_tree(payload_src, staging / "opt" / name)
        command = extracted.entry or desktop_exec_basename(extracted.desktop.get("Exec", ""))
        if not command:
            raise ConvertError("Metadata Flatpak tidak menyebut perintah utama aplikasi.")
        rel = command.lstrip("/")
        if not (staging / "opt" / name / rel).exists() and \
                (staging / "opt" / name / "bin" / Path(rel).name).exists():
            rel = f"bin/{Path(rel).name}"
        wrapper_target = f"/opt/{name}/{rel}"
        wrapper_env = [
            f'export PATH="/opt/{name}/bin:$PATH"',
            f'export LD_LIBRARY_PATH="/opt/{name}/lib:/opt/{name}/lib64:${{LD_LIBRARY_PATH}}"',
            f'export XDG_DATA_DIRS="/opt/{name}/share:${{XDG_DATA_DIRS:-/usr/local/share:/usr/share}}"',
        ]
        export_share = root / "export" / "share"
        if export_share.is_dir():
            _install_export_share(export_share, staging, meta)
    elif extracted.kind == "appimage":
        _copy_tree(root, staging / "opt" / name)
        # .DirIcon & .desktop di akar payload tidak perlu ikut ke /opt
        for junk in (".DirIcon",):
            p = staging / "opt" / name / junk
            if p.exists() or p.is_symlink():
                p.unlink()
        if not (staging / "opt" / name / "AppRun").exists():
            raise ConvertError("AppImage tidak punya AppRun — formatnya tidak dikenal.")
        wrapper_target = f"/opt/{name}/AppRun"
        wrapper_env = [f'export APPDIR="/opt/{name}"',
                       f'export PATH="/opt/{name}/usr/bin:$PATH"']
        _install_icons_from(root, staging, meta)
    else:  # tar
        top = {p.name for p in root.iterdir()}
        if top & {"usr", "etc", "opt", "var"}:
            for part in ("usr", "etc", "opt", "var"):
                if (root / part).is_dir():
                    _copy_tree(root / part, staging / part)
            docs = [p for p in root.iterdir()
                    if p.is_file() and p.name not in ("usr", "etc", "opt", "var")]
            for doc in docs:
                dst = staging / "usr/share/doc" / name / doc.name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(doc, dst)
            log("Layout tarball: rootfs (usr/etc/opt) — dipasang apa adanya.")
        elif top & {"bin", "lib", "lib64", "share", "include", "man"}:
            mapping = {"bin": "usr/bin", "lib": "usr/lib", "lib64": "usr/lib",
                       "share": "usr/share", "include": "usr/include",
                       "man": "usr/share/man", "etc": "etc"}
            for part, dst_rel in mapping.items():
                if (root / part).is_dir():
                    _copy_tree(root / part, staging / dst_rel)
            log("Layout tarball: prefix (bin/lib/share) — dipetakan ke /usr.")
        else:
            _copy_tree(root, staging / "opt" / name)
            entry_rel = _pick_entry(staging / "opt" / name, extracted, meta)
            if entry_rel:
                wrapper_target = f"/opt/{name}/{entry_rel}"
                wrapper_env = [f'export PATH="/opt/{name}:$PATH"']
            else:
                warnings.append(
                    "Tidak ditemukan berkas executable di tarball; paket hanya "
                    f"berisi data di /opt/{name} tanpa perintah di /usr/bin.")
            log(f"Layout tarball: longgar — payload di /opt/{name}.")
            _install_icons_from(root, staging, meta)

    if wrapper_target:
        script = ("#!/bin/sh\n" + "\n".join(
            wrapper_env + [f"exec {shlex.quote(wrapper_target)} \"$@\""])
            + "\n")
        _write_file(staging / "usr/bin" / name, script, 0o755)

    _ensure_desktop(staging, extracted, meta, warnings)
    _ensure_doc(staging, meta)
    return warnings


def _pick_entry(payload: Path, extracted: Extracted, meta: PackageMeta):
    execs = _find_executables(payload)
    if not execs:
        return None
    wanted = []
    if extracted.desktop.get("Exec"):
        wanted.append(desktop_exec_basename(extracted.desktop["Exec"]))
    wanted += [meta.name, meta.display_name.lower()]
    for want in wanted:
        for p in execs:
            if p.name.lower() == want.lower():
                return str(p.relative_to(payload))
    # Utamakan ELF terbesar di akar payload / bin/
    def score(p: Path):
        rel = p.relative_to(payload)
        return (0 if len(rel.parts) == 1 else 1 if rel.parts[0] == "bin" else 2,
                0 if is_elf(p) else 1, -p.stat().st_size)
    return str(sorted(execs, key=score)[0].relative_to(payload))


def _install_export_share(export_share: Path, staging: Path, meta: PackageMeta):
    for sub in ("icons", "pixmaps", "metainfo", "mime"):
        if (export_share / sub).is_dir():
            _copy_tree(export_share / sub, staging / "usr/share" / sub)
    apps = export_share / "applications"
    if apps.is_dir():
        for desktop in apps.glob("*.desktop"):
            data = parse_desktop(desktop)
            _write_desktop(staging, meta, data)


def _install_icons_from(root: Path, staging: Path, meta: PackageMeta):
    icons_src = root / "usr/share/icons"
    if icons_src.is_dir():
        _copy_tree(icons_src, staging / "usr/share/icons")
    # Ikon tunggal di akar (AppImage: .DirIcon / <nama>.png|svg)
    for cand in [root / ".DirIcon", *sorted(root.glob("*.png")), *sorted(root.glob("*.svg"))]:
        real = cand.resolve() if cand.exists() else None
        if real and real.is_file() and real.suffix.lower() in (".png", ".svg"):
            ext = real.suffix.lower()
            if ext == ".svg":
                dst = staging / f"usr/share/icons/hicolor/scalable/apps/{meta.name}.svg"
            else:
                dst = staging / f"usr/share/icons/hicolor/256x256/apps/{meta.name}.png"
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(real, dst)
            return


def _write_desktop(staging: Path, meta: PackageMeta, source: dict):
    lines = ["[Desktop Entry]", "Type=Application",
             f"Name={sanitize_line(source.get('Name') or meta.display_name)}"]
    if source.get("GenericName"):
        lines.append(f"GenericName={sanitize_line(source['GenericName'])}")
    comment = source.get("Comment") or meta.description
    if comment:
        lines.append(f"Comment={sanitize_line(comment)}")
    lines.append(f"Exec=/usr/bin/{meta.name} %U")
    icon = source.get("Icon") or meta.name
    # Ikon Flatpak memakai app-id; berkasnya terpasang dengan nama itu juga.
    lines.append(f"Icon={Path(icon).name}")
    lines.append(f"Terminal={'true' if meta.terminal else 'false'}")
    categories = sanitize_line(source.get("Categories") or f"{meta.category};")
    if not categories.endswith(";"):
        categories += ";"
    lines.append(f"Categories={categories}")
    if source.get("MimeType"):
        lines.append(f"MimeType={sanitize_line(source['MimeType'])}")
    if source.get("StartupWMClass"):
        lines.append(f"StartupWMClass={sanitize_line(source['StartupWMClass'])}")
    lines.append("X-Packaged-By=Convert2Native")
    _write_file(staging / f"usr/share/applications/{meta.name}.desktop",
                "\n".join(lines) + "\n")


def _ensure_desktop(staging: Path, extracted: Extracted, meta: PackageMeta, warnings):
    apps_dir = staging / "usr/share/applications"
    existing = sorted(apps_dir.glob("*.desktop")) if apps_dir.is_dir() else []
    has_command = (staging / "usr/bin" / meta.name).exists()
    if existing:
        # Perbaiki Exec yang menunjuk path yang tidak ada di paket.
        for desktop in existing:
            data = parse_desktop(desktop)
            prog = desktop_exec_basename(data.get("Exec", ""))
            if has_command and prog != meta.name and \
                    not (staging / "usr/bin" / prog).exists():
                text = desktop.read_text(encoding="utf-8", errors="replace")
                text = re.sub(r"(?m)^Exec=.*$", f"Exec=/usr/bin/{meta.name} %U", text)
                desktop.write_text(text, encoding="utf-8")
        return
    if not has_command and not list((staging / "usr/bin").glob("*")) \
            if (staging / "usr/bin").is_dir() else not has_command:
        return
    _write_desktop(staging, meta, extracted.desktop)


def _ensure_doc(staging: Path, meta: PackageMeta):
    doc = staging / "usr/share/doc" / meta.name / "README.Convert2Native"
    if not doc.exists():
        _write_file(doc, f"{meta.display_name} {meta.version}\n"
                         f"Dikemas ulang menjadi paket native oleh Convert2Native.\n"
                         f"{meta.description}\n")


# --------------------------------------------------------------------------- #
# Inventaris berkas & dependensi
# --------------------------------------------------------------------------- #

@dataclass
class FileEntry:
    rel: str                 # path relatif tanpa slash awal, mis. usr/bin/foo
    mode: int                # mode lengkap termasuk bit tipe
    size: int
    mtime: int
    linkname: str = ""
    is_dir: bool = False
    is_symlink: bool = False
    sha256: str = ""
    md5: str = ""


def collect_files(staging: Path) -> list:
    entries = []
    for dirpath, dirnames, filenames in os.walk(staging):
        dirnames.sort()
        for name in sorted(dirnames + filenames):
            p = Path(dirpath) / name
            rel = str(p.relative_to(staging))
            st = p.lstat()
            if p.is_symlink():
                entries.append(FileEntry(rel, 0o120777, 0, BUILD_EPOCH,
                                         os.readlink(p), is_symlink=True))
            elif p.is_dir():
                entries.append(FileEntry(rel, 0o40755, 0, BUILD_EPOCH, is_dir=True))
            elif p.is_file():
                data_hash = hashlib.sha256()
                md5_hash = hashlib.md5()
                with open(p, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        data_hash.update(chunk)
                        md5_hash.update(chunk)
                # Normalisasi mode: umask pembuat paket tidak boleh bocor ke
                # paket (folder 2770, berkas 660, dsb. bikin paket tak terbaca
                # pengguna lain). Setuid/setgid dipertahankan.
                mode = 0o755 if st.st_mode & 0o111 else 0o644
                mode |= st.st_mode & 0o6000
                entries.append(FileEntry(
                    rel, 0o100000 | mode, st.st_size, BUILD_EPOCH,
                    sha256=data_hash.hexdigest(), md5=md5_hash.hexdigest()))
    entries.sort(key=lambda e: e.rel)
    return entries


def detect_dependencies(staging: Path, entries: list, log=lambda *_: None):
    """Dependensi dari NEEDED ELF yang tidak dibundel di dalam paket."""
    bundled = {Path(e.rel).name for e in entries if ".so" in Path(e.rel).name}
    needed = set()
    checked = 0
    for entry in entries:
        if entry.is_dir or entry.is_symlink or checked >= 300:
            continue
        p = staging / entry.rel
        if entry.mode & 0o111 or ".so" in entry.rel:
            libs = elf_needed(p)
            if libs:
                checked += 1
                needed.update(libs)
    deps = {"deb": [], "rpm": [], "pkg": []}
    unknown = []
    for soname in sorted(needed):
        if soname in bundled:
            continue
        mapped = SONAME_MAP.get(soname)
        if mapped:
            for fmt, pkg in zip(("deb", "rpm", "pkg"), mapped):
                if pkg not in deps[fmt]:
                    deps[fmt].append(pkg)
        else:
            unknown.append(soname)
    if unknown:
        log("Pustaka yang dibutuhkan tapi belum dikenal pemetaannya "
            "(tambahkan manual bila perlu): " + ", ".join(unknown))
    return deps, unknown


def merge_deps(meta: PackageMeta, detected: dict):
    for fmt in ("deb", "rpm", "pkg"):
        for dep in detected.get(fmt, []):
            if dep not in meta.depends[fmt]:
                meta.depends[fmt].append(dep)
        meta.depends[fmt].sort()


# --------------------------------------------------------------------------- #
# Builder .deb (ar + tar.gz, pure Python)
# --------------------------------------------------------------------------- #

def _tar_bytes(staging: Path, entries: list, prefix: str = "./") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for entry in entries:
            info = tarfile.TarInfo(prefix + entry.rel + ("/" if entry.is_dir else ""))
            info.mtime = entry.mtime
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mode = entry.mode & 0o7777
            if entry.is_dir:
                info.type = tarfile.DIRTYPE
                tf.addfile(info)
            elif entry.is_symlink:
                info.type = tarfile.SYMTYPE
                info.linkname = entry.linkname
                tf.addfile(info)
            else:
                info.size = entry.size
                with open(staging / entry.rel, "rb") as fh:
                    tf.addfile(info, fh)
    return buf.getvalue()


def _gzip(data: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=9, mtime=0) as gz:
        gz.write(data)
    return buf.getvalue()


def _ar_member(name: str, data: bytes) -> bytes:
    header = (f"{name:<16}{BUILD_EPOCH:<12}{0:<6}{0:<6}{0o100644:<8o}"
              f"{len(data):<10}`\n").encode()
    assert len(header) == 60
    return header + data + (b"\n" if len(data) % 2 else b"")


def build_deb(meta: PackageMeta, staging: Path, entries: list, out: Path) -> Path:
    installed_kb = max(1, sum(e.size for e in entries) // 1024)
    control_lines = [
        f"Package: {meta.name}",
        f"Version: {meta.version_for('deb')}-{meta.release}",
        f"Architecture: {meta.arch_for('deb')}",
        f"Maintainer: {sanitize_line(meta.maintainer)}",
        f"Installed-Size: {installed_kb}",
        f"Section: {sanitize_line(meta.section)}",
        "Priority: optional",
    ]
    if meta.depends["deb"]:
        control_lines.append("Depends: " + ", ".join(meta.depends["deb"]))
    if meta.homepage:
        control_lines.append(f"Homepage: {sanitize_line(meta.homepage)}")
    desc = [sanitize_line(d) for d in
            (meta.description or meta.display_name).strip().splitlines()] or [""]
    control_lines.append(f"Description: {desc[0]}")
    for extra in desc[1:]:
        control_lines.append(f" {extra}" if extra.strip() else " .")
    control = ("\n".join(control_lines) + "\n").encode()

    md5sums = "".join(f"{e.md5}  {e.rel}\n" for e in entries
                      if not e.is_dir and not e.is_symlink).encode()
    conffiles = [f"/{e.rel}" for e in entries
                 if e.rel.startswith("etc/") and not e.is_dir and not e.is_symlink]

    control_entries = [
        ("./control", control, 0o644),
        ("./md5sums", md5sums, 0o644),
    ]
    if conffiles:
        control_entries.append(("./conffiles", ("\n".join(conffiles) + "\n").encode(), 0o644))
    cbuf = io.BytesIO()
    with tarfile.open(fileobj=cbuf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for name, data, mode in control_entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = BUILD_EPOCH
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mode = mode
            tf.addfile(info, io.BytesIO(data))

    deb = (b"!<arch>\n"
           + _ar_member("debian-binary", b"2.0\n")
           + _ar_member("control.tar.gz", _gzip(cbuf.getvalue()))
           + _ar_member("data.tar.gz", _gzip(_tar_bytes(staging, entries))))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(deb)
    return out


# --------------------------------------------------------------------------- #
# Builder .pkg.tar.zst (Arch)
# --------------------------------------------------------------------------- #

def build_pkg(meta: PackageMeta, staging: Path, entries: list, out: Path) -> Path:
    total = sum(e.size for e in entries)
    lines = [
        f"pkgname = {meta.name}",
        f"pkgbase = {meta.name}",
        f"pkgver = {meta.version_for('pkg')}-{meta.release}",
        f"pkgdesc = {sanitize_line((meta.description or meta.display_name).splitlines()[0])}",
    ]
    if meta.homepage:
        lines.append(f"url = {sanitize_line(meta.homepage)}")
    lines += [
        f"builddate = {BUILD_EPOCH}",
        f"packager = {sanitize_line(meta.maintainer)}",
        f"size = {total}",
        f"arch = {meta.arch_for('pkg')}",
        f"license = {sanitize_line(meta.license)}",
    ]
    for dep in meta.depends["pkg"]:
        lines.append(f"depend = {sanitize_line(dep)}")
    pkginfo = ("\n".join(lines) + "\n").encode()

    mtree_lines = ["#mtree", "/set type=file uid=0 gid=0 mode=644"]
    for e in entries:
        escaped = e.rel.replace(" ", "\\040").replace("#", "\\043")
        if e.is_dir:
            mtree_lines.append(f"./{escaped} type=dir mode={e.mode & 0o777:o} time={e.mtime}.0")
        elif e.is_symlink:
            mtree_lines.append(f"./{escaped} type=link link={e.linkname} time={e.mtime}.0")
        else:
            mtree_lines.append(
                f"./{escaped} mode={e.mode & 0o777:o} size={e.size} "
                f"time={e.mtime}.0 sha256digest={e.sha256}")
    mtree = _gzip(("\n".join(mtree_lines) + "\n").encode())

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_tar = out.with_suffix(".tmp.tar")
    with tarfile.open(tmp_tar, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for name, data in ((".PKGINFO", pkginfo), (".MTREE", mtree)):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = BUILD_EPOCH
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))
        for entry in entries:
            info = tarfile.TarInfo(entry.rel + ("/" if entry.is_dir else ""))
            info.mtime = entry.mtime
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mode = entry.mode & 0o7777
            if entry.is_dir:
                info.type = tarfile.DIRTYPE
                tf.addfile(info)
            elif entry.is_symlink:
                info.type = tarfile.SYMTYPE
                info.linkname = entry.linkname
                tf.addfile(info)
            else:
                info.size = entry.size
                with open(staging / entry.rel, "rb") as fh:
                    tf.addfile(info, fh)
    try:
        zstd = shutil.which("zstd")
        if zstd:
            proc = subprocess.run(
                [zstd, "-q", "-19", "-T0", "-f", "-o", str(out), str(tmp_tar)],
                capture_output=True, timeout=900)
            if proc.returncode != 0:
                raise ConvertError(
                    f"zstd gagal: {proc.stderr.decode(errors='replace')[:300]}")
        else:
            try:
                import zstandard  # type: ignore
            except ImportError:
                raise ConvertError(
                    "Membuat .pkg.tar.zst butuh perintah `zstd` "
                    "(Debian/Ubuntu: sudo apt install zstd, Fedora: sudo dnf "
                    "install zstd, Arch: sudah bawaan).")
            compressor = zstandard.ZstdCompressor(level=19)
            with open(tmp_tar, "rb") as src, open(out, "wb") as dst:
                compressor.copy_stream(src, dst)
    finally:
        tmp_tar.unlink(missing_ok=True)
    return out


# --------------------------------------------------------------------------- #
# Builder .rpm (pure Python: lead + signature header + header + cpio.gz)
# --------------------------------------------------------------------------- #

_RPM_TYPE_ALIGN = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 1, 9: 1}


def _rpm_header(entries: list, region_tag: int) -> bytes:
    """entries: daftar (tag, type, value). Mengembalikan header RPM utuh.

    Entri pertama adalah region tag (62 untuk signature, 63 untuk header)
    yang menunjuk trailer 16 byte di akhir store; trailer itu sendiri entri
    indeks dengan offset negatif sebesar ukuran indeks region.
    """
    entries = sorted(entries, key=lambda e: e[0])
    store = bytearray()
    index = []
    for tag, typ, value in entries:
        align = _RPM_TYPE_ALIGN[typ]
        while len(store) % align:
            store.append(0)
        offset = len(store)
        if typ == 3:      # INT16
            vals = value if isinstance(value, list) else [value]
            store += b"".join(struct.pack(">H", v & 0xFFFF) for v in vals)
            count = len(vals)
        elif typ == 4:    # INT32
            vals = value if isinstance(value, list) else [value]
            store += b"".join(struct.pack(">I", v & 0xFFFFFFFF) for v in vals)
            count = len(vals)
        elif typ == 5:    # INT64
            vals = value if isinstance(value, list) else [value]
            store += b"".join(struct.pack(">Q", v & 0xFFFFFFFFFFFFFFFF) for v in vals)
            count = len(vals)
        elif typ in (6, 9):   # STRING / I18NSTRING
            data = value.encode() + b"\x00"
            store += data
            count = 1
        elif typ == 8:    # STRING_ARRAY
            for item in value:
                store += item.encode() + b"\x00"
            count = len(value)
        elif typ == 7:    # BIN
            store += value
            count = len(value)
        else:
            raise ValueError(f"tipe RPM tidak didukung: {typ}")
        index.append((tag, typ, offset, count))
    total = len(index) + 1
    index.insert(0, (region_tag, 7, len(store), 16))
    store += struct.pack(">IIiI", region_tag, 7, -(total * 16), 16)
    out = bytearray(b"\x8e\xad\xe8\x01\x00\x00\x00\x00")
    out += struct.pack(">II", total, len(store))
    for tag, typ, offset, count in index:
        out += struct.pack(">IIiI", tag, typ, offset, count)
    out += store
    return bytes(out)


def _cpio_payload(staging: Path, entries: list) -> bytes:
    out = bytearray()

    def add(name: str, mode: int, data: bytes, linkname: str = ""):
        nonlocal out
        name_b = name.encode() + b"\x00"
        body = linkname.encode() if linkname else data
        header = (
            f"070701{len(out) & 0xFFFFFF:08x}{mode:08x}{0:08x}{0:08x}"
            f"{2 if mode & 0o40000 else 1:08x}{BUILD_EPOCH:08x}{len(body):08x}"
            f"{0:08x}{0:08x}{0:08x}{0:08x}{len(name_b):08x}{0:08x}"
        ).encode()
        assert len(header) == 110
        out += header + name_b
        while len(out) % 4:
            out.append(0)
        out += body
        while len(out) % 4:
            out.append(0)

    for entry in entries:
        if entry.is_dir:
            add("./" + entry.rel, entry.mode, b"")
        elif entry.is_symlink:
            add("./" + entry.rel, entry.mode, b"", entry.linkname)
        else:
            add("./" + entry.rel, entry.mode, (staging / entry.rel).read_bytes())
    add("TRAILER!!!", 0, b"")
    return bytes(out)


def build_rpm(meta: PackageMeta, staging: Path, entries: list, out: Path) -> Path:
    payload_cpio = _cpio_payload(staging, entries)
    payload = _gzip(payload_cpio)
    total_size = sum(e.size for e in entries)
    version = meta.version_for("rpm")

    dirnames, basenames, dirindexes = [], [], []
    for entry in entries:
        parent, _, base = entry.rel.rpartition("/")
        dirname = f"/{parent}/" if parent else "/"
        if dirname not in dirnames:
            dirnames.append(dirname)
        dirindexes.append(dirnames.index(dirname))
        basenames.append(base)

    require_names = list(meta.depends["rpm"])
    require_flags = [0] * len(require_names)
    require_versions = [""] * len(require_names)
    for lib, ver in (("rpmlib(CompressedFileNames)", "3.0.4-1"),
                     ("rpmlib(FileDigests)", "4.6.0-1"),
                     ("rpmlib(PayloadFilesHavePrefix)", "4.0-1")):
        require_names.append(lib)
        require_flags.append((1 << 24) | 2 | 8)   # RPMLIB | LESS | EQUAL
        require_versions.append(ver)

    summary = sanitize_line(
        (meta.description or meta.display_name).splitlines()[0])[:120]
    header_entries = [
        (1000, 6, meta.name),
        (1001, 6, version),
        (1002, 6, meta.release),
        (1004, 9, summary),
        (1005, 9, meta.description or summary),
        (1006, 4, BUILD_EPOCH),
        (1007, 6, "convert2native"),
        (1014, 6, meta.license),
        (1015, 6, meta.maintainer),
        (1016, 9, "Applications/System" if meta.terminal else "Applications/Utilities"),
        (1021, 6, "linux"),
        (1022, 6, meta.arch_for("rpm")),
        (1028, 4, [e.size for e in entries]),
        (1030, 3, [e.mode for e in entries]),
        (1033, 3, [0] * len(entries)),
        (1034, 4, [e.mtime for e in entries]),
        (1035, 8, [e.md5 if not e.is_dir and not e.is_symlink else "" for e in entries]),
        (1036, 8, [e.linkname for e in entries]),
        (1037, 4, [1 if e.rel.startswith("etc/") and not e.is_dir else
                   2 if e.rel.startswith("usr/share/doc/") else 0 for e in entries]),
        (1039, 8, ["root"] * len(entries)),
        (1040, 8, ["root"] * len(entries)),
        (1044, 6, f"{meta.name}-{version}-{meta.release}.src.rpm"),
        (1045, 4, [-1] * len(entries)),
        # RPMTAG_ARCHIVESIZE (1046) sengaja tidak di header utama: nilainya
        # datang dari RPMSIGTAG_PAYLOADSIZE di signature, dan rpm modern
        # menolak paket yang punya keduanya ("invalid signature tag").
        (1047, 8, [meta.name]),
        (1048, 4, require_flags),
        (1049, 8, require_names),
        (1050, 8, require_versions),
        (1095, 4, [1] * len(entries)),
        (1096, 4, list(range(1, len(entries) + 1))),
        (1097, 8, [""] * len(entries)),
        (1112, 4, [8]),                       # PROVIDEFLAGS: EQUAL
        (1113, 8, [f"{version}-{meta.release}"]),
        (1116, 4, dirindexes),
        (1117, 8, basenames),
        (1118, 8, dirnames),
        (1124, 6, "cpio"),
        (1125, 6, "gzip"),
        (1126, 6, "9"),
        (5011, 4, 1),                         # FILEDIGESTALGO: MD5
        (5062, 6, "utf-8"),
    ]
    if meta.homepage:
        header_entries.append((1020, 6, meta.homepage))
    if total_size < 2**31:
        header_entries.append((1009, 4, total_size))
    else:
        header_entries.append((271, 5, total_size))
    header_entries.append((100, 8, ["C"]))    # HEADERI18NTABLE
    header = _rpm_header(header_entries, region_tag=63)

    sig_entries = [
        (273, 6, hashlib.sha256(header).hexdigest()),
        (269, 6, hashlib.sha1(header).hexdigest()),
        (1000, 4, len(header) + len(payload)),
        (1004, 7, hashlib.md5(header + payload).digest()),
        (1007, 4, len(payload_cpio)),
    ]
    signature = _rpm_header(sig_entries, region_tag=62)
    signature += b"\x00" * ((-len(signature)) % 8)

    lead_name = f"{meta.name}-{version}-{meta.release}".encode()[:65]
    lead = (b"\xed\xab\xee\xdb" + bytes([3, 0]) + struct.pack(">HH", 0, 1)
            + lead_name.ljust(66, b"\x00") + struct.pack(">HH", 1, 5) + b"\x00" * 16)
    assert len(lead) == 96
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(lead + signature + header + payload)
    return out


BUILDERS = {"deb": build_deb, "rpm": build_rpm, "pkg": build_pkg}


# --------------------------------------------------------------------------- #
# Orkestrasi: inspect & convert
# --------------------------------------------------------------------------- #

def suggest_meta(source: Path, extracted: Extracted) -> PackageMeta:
    guess = infer_from_filename(source)
    meta = PackageMeta()
    meta.name = guess["name"]
    meta.display_name = guess["display_name"]
    if guess["version"]:
        meta.version = guess["version"]
    if guess["arch"]:
        meta.arch = guess["arch"]
    native = extracted.native_meta
    if native:
        if native.get("name"):
            meta.name = slugify(native["name"])
            meta.display_name = native["name"]
        if native.get("version"):
            meta.version = native["version"]
        if native.get("release"):
            meta.release = str(native["release"])
        if native.get("arch"):
            meta.arch = native["arch"]
        if native.get("maintainer"):
            meta.maintainer = native["maintainer"]
        if native.get("description"):
            meta.description = native["description"]
        if native.get("homepage"):
            meta.homepage = native["homepage"]
        if native.get("license"):
            meta.license = native["license"]
        if native.get("section"):
            meta.section = native["section"]
        if native.get("depends"):
            meta.depends = {fmt: list(deps)
                            for fmt, deps in native["depends"].items()}
    desktop = extracted.desktop
    if desktop.get("Name"):
        meta.display_name = desktop["Name"]
        if extracted.kind not in ("flatpak", "deb", "rpm", "pkg"):
            meta.name = slugify(desktop.get("X-Flatpak") or guess["name"])
    if desktop.get("Comment"):
        meta.description = desktop["Comment"]
    if desktop.get("Categories"):
        meta.category = desktop["Categories"].split(";")[0] or meta.category
    if desktop.get("Terminal", "").lower() == "true":
        meta.terminal = True
    if extracted.kind == "flatpak":
        app_id = extracted.flatpak_meta.get("Application.name", "")
        if app_id:
            meta.name = slugify(app_id.split(".")[-1])
            meta.display_name = desktop.get("Name") or app_id.split(".")[-1]
        runtime_parts = extracted.flatpak_meta.get("Application.runtime", "").split("/")
        if len(runtime_parts) >= 2 and runtime_parts[1] in _ARCH_TOKENS:
            meta.arch = _ARCH_TOKENS[runtime_parts[1]]
    # Arsitektur dari binary utama lebih bisa dipercaya daripada nama berkas
    # (kecuali paket native: arsitektur metadata-nya yang benar).
    for candidate in ([] if native else _find_executables(extracted.root, limit=60)):
        arch = elf_arch(candidate)
        if arch:
            meta.arch = arch
            break
    else:
        if not guess["arch"] and extracted.kind != "flatpak":
            meta.arch = "all"
    if meta.description == "Aplikasi Linux":
        meta.description = meta.display_name
    return meta


def native_match_warning(kind: str) -> str | None:
    """Peringatan bila paket native sumber sudah cocok dengan distro ini."""
    if kind not in ("deb", "rpm", "pkg"):
        return None
    if distro_family() != kind:
        return None
    fmt = {"deb": ".deb", "rpm": ".rpm", "pkg": ".pkg.tar.zst"}[kind]
    install = {"deb": "sudo apt install ./<berkas>.deb",
               "rpm": "sudo dnf install ./<berkas>.rpm",
               "pkg": "sudo pacman -U <berkas>.pkg.tar.zst"}[kind]
    return (f"Paket ini sudah native {fmt} dan cocok dengan distro kamu — "
            "tidak perlu dikonversi. Klik Pasang Langsung untuk memasangnya "
            f"dari aplikasi ini (atau manual: {install}). "
            "Konversi hanya perlu bila ingin format distro lain.")


def inspect_source(source: Path, log=lambda *_: None) -> dict:
    source = source.expanduser()
    if not source.is_file():
        raise ConvertError(f"Berkas tidak ditemukan: {source}")
    with tempfile.TemporaryDirectory(prefix="convert2native-") as tmp:
        extracted = extract_source(source, Path(tmp) / "src", log)
        meta = suggest_meta(source, extracted)
        staging = Path(tmp) / "staging"
        warnings = build_staging(extracted, meta, staging, log)
        match = native_match_warning(extracted.kind)
        if match:
            warnings.insert(0, match)
        entries = collect_files(staging)
        deps, unknown = detect_dependencies(staging, entries, log)
        return {
            "source": str(source),
            "kind": extracted.kind,
            "desktop": extracted.desktop or {},
            "meta": asdict(meta),
            "files": len([e for e in entries if not e.is_dir]),
            "installed_size": sum(e.size for e in entries),
            "detected_depends": deps,
            "unknown_libraries": unknown,
            "warnings": warnings,
            "sample_files": [e.rel for e in entries if not e.is_dir][:40],
        }


def convert(source: Path, formats: list, out_dir: Path, overrides: dict | None = None,
            auto_deps: bool = True, log=lambda *_: None) -> dict:
    source = source.expanduser()
    if not source.is_file():
        raise ConvertError(f"Berkas tidak ditemukan: {source}")
    formats = [f for f in formats if f in BUILDERS]
    if not formats:
        raise ConvertError("Pilih minimal satu format tujuan: deb, rpm, pkg.")
    overrides = overrides or {}
    with tempfile.TemporaryDirectory(prefix="convert2native-") as tmp:
        tmp_path = Path(tmp)
        log(f"Membongkar {source.name} …")
        extracted = extract_source(source, tmp_path / "src", log)
        meta = suggest_meta(source, extracted)
        for key, value in overrides.items():
            if value in (None, "", []):
                continue
            if key == "name":
                meta.name = slugify(str(value))
            elif key == "depends":
                for fmt, deps in value.items():
                    meta.depends[fmt] = list(deps)
            elif hasattr(meta, key):
                setattr(meta, key, value)
        staging = tmp_path / "staging"
        warnings = build_staging(extracted, meta, staging, log)
        match = native_match_warning(extracted.kind)
        if match:
            warnings.insert(0, match)
            log(f"PERINGATAN: {match}")
        entries = collect_files(staging)
        if not entries:
            raise ConvertError("Hasil bongkaran kosong — tidak ada yang bisa dikemas.")
        if auto_deps:
            deps, _unknown = detect_dependencies(staging, entries, log)
            merge_deps(meta, deps)
        out_dir = out_dir.expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)
        results = []
        for fmt in formats:
            out = out_dir / meta.filename_for(fmt)
            log(f"Membangun {out.name} …")
            BUILDERS[fmt](meta, staging, entries, out)
            warnings.extend(validate_package(out, fmt))
            results.append({"format": fmt, "path": str(out),
                            "size": out.stat().st_size,
                            "sha256": sha256_file(out)})
            log(f"Selesai: {out} ({out.stat().st_size / 1024:.0f} KiB)")
        icon = _cache_icon(staging, meta)
        command = f"/usr/bin/{meta.name}" if (staging / "usr/bin" / meta.name).exists() else ""
        if not command and (staging / "usr/bin").is_dir():
            bins = sorted(p.name for p in (staging / "usr/bin").iterdir())
            command = f"/usr/bin/{bins[0]}" if bins else ""
        return {"meta": asdict(meta), "kind": extracted.kind, "source": str(source),
                "warnings": warnings, "results": results, "icon": icon,
                "command": command,
                "installed_size": sum(e.size for e in entries)}



# --------------------------------------------------------------------------- #
# Pengelola aplikasi (perpustakaan ala Gear Lever)
# --------------------------------------------------------------------------- #

def data_dir() -> Path:
    override = os.environ.get("CONVERT2NATIVE_HOME")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local/share"
    return base / "convert2native"


def registry_path() -> Path:
    return data_dir() / "registry.json"


def icon_dir() -> Path:
    return data_dir() / "icons"


def _cache_icon(staging: Path, meta: PackageMeta) -> str:
    """Salin ikon aplikasi dari staging ke cache perpustakaan."""
    candidates = []
    icons_root = staging / "usr/share/icons"
    if icons_root.is_dir():
        for pattern in ("**/apps/*.png", "**/apps/*.svg"):
            candidates.extend(icons_root.glob(pattern))
    pixmaps = staging / "usr/share/pixmaps"
    if pixmaps.is_dir():
        candidates.extend(pixmaps.glob("*.png"))
        candidates.extend(pixmaps.glob("*.svg"))
    if not candidates:
        return ""

    def score(p: Path):
        size_hint = 0
        for token in ("512", "256", "192", "128", "96", "64", "48"):
            if token in str(p):
                size_hint = int(token)
                break
        return (0 if p.suffix == ".png" else 1, -size_hint, -p.stat().st_size)

    best = sorted(candidates, key=score)[0]
    try:
        icon_dir().mkdir(parents=True, exist_ok=True)
        if best.suffix == ".svg":
            png_out = icon_dir() / f"{meta.name}.png"
            if _render_svg(best, png_out):
                return str(png_out)
            svg_out = icon_dir() / f"{meta.name}.svg"
            shutil.copy2(best, svg_out)
            return str(svg_out)
        out = icon_dir() / f"{meta.name}.png"
        shutil.copy2(best, out)
        return str(out)
    except OSError:
        return ""


def _render_svg(svg: Path, png_out: Path) -> bool:
    """Render SVG ke PNG dengan alat apa pun yang tersedia."""
    commands = []
    if shutil.which("rsvg-convert"):
        commands.append(["rsvg-convert", "-w", "256", "-h", "256",
                         str(svg), "-o", str(png_out)])
    if shutil.which("resvg"):
        commands.append(["resvg", "-w", "256", "-h", "256", str(svg), str(png_out)])
    if shutil.which("inkscape"):
        commands.append(["inkscape", str(svg), "-w", "256", "-h", "256",
                         "-o", str(png_out)])
    for tool in ("magick", "convert"):
        if shutil.which(tool):
            commands.append([tool, "-background", "none", "-resize", "256x256",
                             str(svg), str(png_out)])
            break
    for cmd in commands:
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode == 0 and png_out.exists() and png_out.stat().st_size:
            return True
    return False


def load_registry() -> list:
    path = registry_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    apps = data.get("apps", []) if isinstance(data, dict) else data
    return [a for a in apps if isinstance(a, dict) and a.get("name")]


def save_registry(apps: list):
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"apps": apps}, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    tmp.replace(path)


def register_app(result: dict) -> dict:
    """Catat/perbarui aplikasi hasil konversi di perpustakaan."""
    meta = result["meta"]
    now = int(time.time())
    apps = load_registry()
    entry = next((a for a in apps if a["name"] == meta["name"]), None)
    if entry is None:
        entry = {"name": meta["name"], "added_at": now}
        apps.append(entry)
    elif entry.get("version") != meta["version"] or \
            entry.get("release") != meta["release"]:
        archived = archive_previous(entry)
        if archived:
            history = entry.setdefault("history", [])
            if not history or history[-1].get("version") != archived["version"]:
                history.append(archived)
    entry.update({
        "display_name": meta["display_name"],
        "version": meta["version"],
        "release": meta["release"],
        "arch": meta["arch"],
        "kind": result["kind"],
        "source": str(Path(result["source"]).resolve()) if result.get("source") else "",
        "description": meta["description"],
        "homepage": meta["homepage"],
        "license": meta["license"],
        "terminal": meta["terminal"],
        "command": result.get("command", ""),
        "icon": result.get("icon", "") or entry.get("icon", ""),
        "installed_size": result.get("installed_size", 0),
        "packages": {r["format"]: str(Path(r["path"]).resolve())
                     for r in result["results"]},
        "updated_at": now,
    })
    apps.sort(key=lambda a: a["display_name"].lower())
    save_registry(apps)
    return entry


def remove_from_library(name: str) -> bool:
    apps = load_registry()
    kept = [a for a in apps if a["name"] != name]
    if len(kept) == len(apps):
        return False
    save_registry(kept)
    return True


def distro_family(os_release_text: str | None = None):
    """Keluarga distro: 'deb' | 'rpm' | 'pkg' | None."""
    if os_release_text is None:
        try:
            os_release_text = Path("/etc/os-release").read_text(
                encoding="utf-8", errors="replace")
        except OSError:
            return None
    fields = {}
    for line in os_release_text.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            fields[key.strip().lower()] = value.strip().strip('"').lower()
    ids = (fields.get("id", "") + " " + fields.get("id_like", "")).split()
    if any(i in ids for i in ("debian", "ubuntu", "linuxmint", "pop", "elementary",
                              "zorin", "kali", "raspbian", "mx", "deepin")):
        return "deb"
    if any(i in ids for i in ("arch", "manjaro", "endeavouros", "garuda",
                              "artix", "cachyos", "arcolinux")):
        return "pkg"
    if any(i in ids for i in ("fedora", "rhel", "centos", "rocky", "almalinux",
                              "opensuse", "suse", "sles", "ol", "amzn", "mageia")):
        return "rpm"
    return None




# --------------------------------------------------------------------------- #
# Doctor, cek pembaruan, validasi paket, riwayat/rollback
# --------------------------------------------------------------------------- #

DOCTOR_TOOLS = {
    "zstd": ("membuat .pkg.tar.zst", {"deb": "zstd", "rpm": "zstd",
                                       "pkg": "zstd"}),
    "unsquashfs": ("membongkar AppImage tanpa menjalankannya",
                   {"deb": "squashfs-tools", "rpm": "squashfs-tools",
                    "pkg": "squashfs-tools"}),
    "ostree": ("mengonversi bundle .flatpak",
               {"deb": "ostree", "rpm": "ostree", "pkg": "ostree"}),
    "flatpak": ("alternatif konversi .flatpak",
                {"deb": "flatpak", "rpm": "flatpak", "pkg": "flatpak"}),
    "rsvg-convert": ("merender ikon SVG ke PNG",
                     {"deb": "librsvg2-bin", "rpm": "librsvg2-tools",
                      "pkg": "librsvg"}),
    "zenity": ("dialog pilih berkas GTK",
               {"deb": "zenity", "rpm": "zenity", "pkg": "zenity"}),
    "pkexec": ("dialog kata sandi admin grafis",
               {"deb": "polkitd", "rpm": "polkit", "pkg": "polkit"}),
}


def doctor_report() -> list:
    family = distro_family()
    install_prefix = {"deb": "sudo apt install", "rpm": "sudo dnf install",
                      "pkg": "sudo pacman -S"}.get(family, "pasang paket")
    report = []
    for tool, (purpose, packages) in DOCTOR_TOOLS.items():
        present = bool(shutil.which(tool))
        report.append({
            "tool": tool, "purpose": purpose, "present": present,
            "install": "" if present else
                       f"{install_prefix} {packages.get(family, tool)}",
        })
    return report


def check_update(timeout: float = 6.0) -> dict:
    """Bandingkan APP_VERSION dengan rilis terbaru GitHub."""
    import urllib.request
    url = ("https://api.github.com/repos/andrizre/convert2native/"
           "releases/latest")
    request = urllib.request.Request(
        url, headers={"Accept": "application/vnd.github+json",
                      "User-Agent": f"convert2native/{APP_VERSION}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # jaringan bisa saja tidak ada
        return {"current": APP_VERSION, "latest": None, "update": False,
                "error": str(exc), "url": "", "assets": {}}
    latest = str(data.get("tag_name", "")).lstrip("v")

    def parts(version):
        return tuple(int(p) if p.isdigit() else 0
                     for p in re.split(r"[.\-]", version))

    assets = {a.get("name", ""): a.get("browser_download_url", "")
              for a in data.get("assets", [])}
    return {"current": APP_VERSION, "latest": latest,
            "update": bool(latest) and parts(latest) > parts(APP_VERSION),
            "error": "", "url": data.get("html_url", ""), "assets": assets}


def _update_asset(assets: dict, family: str | None) -> tuple:
    """Pilih aset paket convert2native untuk keluarga distro ini."""
    suffix = {"deb": ".deb", "rpm": ".rpm", "pkg": ".pkg.tar.zst"}.get(family or "")
    if not suffix:
        return "", ""
    for name, url in assets.items():
        if name.startswith("convert2native") and name.endswith(suffix):
            return name, url
    return "", ""


def self_update(log=lambda *_: None) -> dict:
    """Pasang pembaruan convert2native langsung dari GitHub Release.

    Unduh paket sesuai distro + SHA256SUMS, verifikasi fail-closed, lalu
    pasang lewat package manager distro (pkexec/sudo bila perlu).
    Mengembalikan hasil check_update; "installed" True bila terpasang.
    """
    import tempfile
    import urllib.request

    result = check_update()
    result["installed"] = False
    if result["error"]:
        raise ConvertError(f"Tidak bisa memeriksa pembaruan: {result['error']}")
    if not result["update"]:
        log(f"convert2native {result['current']} sudah versi terbaru.")
        return result
    family = distro_family()
    name, url = _update_asset(result.get("assets", {}), family)
    sums_url = result.get("assets", {}).get("SHA256SUMS", "")
    if not name or not url:
        raise ConvertError(
            f"Paket pembaruan untuk distro ini ({family or 'tidak dikenali'}) "
            "tidak ada di rilis terbaru.")
    if not sums_url:
        raise ConvertError("SHA256SUMS tidak ada di rilis; pembaruan dibatalkan.")

    def download(source_url: str, dest: Path):
        request = urllib.request.Request(
            source_url,
            headers={"User-Agent": f"convert2native/{APP_VERSION}"})
        with urllib.request.urlopen(request, timeout=120) as response, \
                open(dest, "wb") as fh:
            shutil.copyfileobj(response, fh, length=1024 * 256)

    with tempfile.TemporaryDirectory(prefix="convert2native-update-") as tmp:
        package = Path(tmp) / name
        sums = Path(tmp) / "SHA256SUMS"
        log(f"Mengunduh {name} (versi {result['latest']})…")
        download(url, package)
        download(sums_url, sums)
        expected = ""
        for line in sums.read_text(errors="replace").splitlines():
            fields = line.split()
            if len(fields) >= 2 and fields[1].lstrip("*") == name:
                expected = fields[0].lower()
        if not expected:
            raise ConvertError(
                f"Checksum {name} tidak ada di SHA256SUMS; dibatalkan.")
        if sha256_file(package) != expected:
            raise ConvertError(
                "Checksum paket pembaruan tidak cocok; dibatalkan demi keamanan.")
        log("Checksum SHA256 cocok. Memasang (mungkin meminta kata sandi admin)…")
        entry = {"display_name": "convert2native",
                 "packages": {family: str(package)}}
        _run_privileged(install_command(entry),
                        f"Memasang pembaruan {result['latest']}", log)
    result["installed"] = True
    log(f"convert2native {result['latest']} terpasang.")
    return result


def validate_package(path: Path, fmt: str) -> list:
    """Validasi pasca-build bila alat distro tersedia; kembalikan peringatan."""
    checks = {
        "deb": [["dpkg-deb", "--info", str(path)]],
        "rpm": [["rpm", "--checksig", str(path)]],
        "pkg": [["namcap", str(path)]],
    }.get(fmt, [])
    warnings = []
    for cmd in checks:
        if not shutil.which(cmd[0]):
            continue
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip().splitlines()
            warnings.append(
                f"Validasi {cmd[0]} untuk {path.name} bermasalah: "
                f"{detail[0] if detail else 'keluar dengan kode ' + str(proc.returncode)}")
    return warnings


def history_dir(name: str) -> Path:
    return data_dir() / "history" / name


def archive_previous(entry: dict) -> dict | None:
    """Simpan paket versi lama sebelum entri perpustakaan ditimpa."""
    packages = entry.get("packages") or {}
    if not packages:
        return None
    label = f"{entry.get('version', '?')}-{entry.get('release', '1')}"
    dest = history_dir(entry["name"]) / label
    saved = {}
    try:
        dest.mkdir(parents=True, exist_ok=True)
        for fmt, package in packages.items():
            source = Path(package)
            if source.is_file():
                target = dest / source.name
                if source.resolve() != target.resolve():
                    shutil.copy2(source, target)
                saved[fmt] = str(target)
    except OSError:
        return None
    if not saved:
        return None
    return {"version": entry.get("version", ""),
            "release": entry.get("release", "1"),
            "archived_at": int(time.time()), "packages": saved}


def rollback_app(name: str, log=lambda *_: None) -> dict:
    """Pasang kembali versi terakhir dari riwayat untuk aplikasi ini."""
    apps = load_registry()
    entry = next((a for a in apps if a["name"] == name), None)
    if entry is None:
        raise ConvertError(f"{name} tidak ada di perpustakaan.")
    history = entry.get("history") or []
    if not history:
        raise ConvertError(
            f"Belum ada riwayat versi lama untuk {entry['display_name']}.")
    previous = history[-1]
    family = distro_family()
    package = (previous.get("packages") or {}).get(family or "")
    if not package or not Path(package).is_file():
        raise ConvertError(
            "Paket versi lama untuk distro ini tidak ditemukan di riwayat.")
    current_archive = archive_previous(entry)
    restored = dict(entry)
    restored["version"] = previous.get("version", entry["version"])
    restored["release"] = previous.get("release", "1")
    restored["packages"] = previous["packages"]
    restored["history"] = history[:-1] + (
        [current_archive] if current_archive else [])
    restored["updated_at"] = int(time.time())
    install_app(restored, log=log)
    apps[apps.index(entry)] = restored
    save_registry(apps)
    return restored

# --------------------------------------------------------------------------- #
# Informasi perangkat & OS + pengaturan otomatis
# --------------------------------------------------------------------------- #

INSTALL_URL = ("https://raw.githubusercontent.com/andrizre/convert2native/"
               "main/install.sh")


def parse_os_release(text: str | None = None) -> dict:
    if text is None:
        try:
            text = Path("/etc/os-release").read_text(
                encoding="utf-8", errors="replace")
        except OSError:
            return {}
    fields = {}
    for line in text.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            fields[key.strip().lower()] = value.strip().strip('"')
    return fields


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(
                encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name"):
                return line.partition(":")[2].strip()
    except OSError:
        pass
    return platform.processor() or "tidak diketahui"


def _ram_total_bytes() -> int:
    try:
        for line in Path("/proc/meminfo").read_text(
                encoding="utf-8", errors="replace").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def normalize_arch(machine: str | None = None) -> str:
    machine = (machine or platform.machine()).lower()
    if machine in ("x86_64", "amd64"):
        return "x86_64"
    if machine in ("aarch64", "arm64"):
        return "aarch64"
    return machine or "x86_64"


def device_info() -> dict:
    """Informasi perangkat & OS untuk setup otomatis (lokal saja)."""
    os_release = parse_os_release()
    family = distro_family()
    package_manager = {"deb": "apt/dpkg", "rpm": "dnf/rpm",
                       "pkg": "pacman"}.get(family, "tidak dikenal")
    tools = {tool: bool(shutil.which(tool)) for tool in
             ("zstd", "unsquashfs", "ostree", "flatpak", "rsvg-convert",
              "zenity", "pkexec", "sudo")}
    return {
        "hostname": platform.node(),
        "os_name": os_release.get("pretty_name") or os_release.get("name")
                   or "Linux",
        "os_id": os_release.get("id", ""),
        "os_version": os_release.get("version_id", ""),
        "family": family,
        "package_format": {"deb": ".deb", "rpm": ".rpm",
                           "pkg": ".pkg.tar.zst"}.get(family, "semua format"),
        "package_manager": package_manager,
        "kernel": platform.release(),
        "arch": normalize_arch(),
        "machine": platform.machine(),
        "cpu_model": _cpu_model(),
        "cpu_cores": os.cpu_count() or 0,
        "ram_bytes": _ram_total_bytes(),
        "desktop": os.environ.get("XDG_CURRENT_DESKTOP", "") or "tidak diketahui",
        "session": os.environ.get("XDG_SESSION_TYPE", "") or
                   ("wayland" if os.environ.get("WAYLAND_DISPLAY") else
                    "x11" if os.environ.get("DISPLAY") else "tidak diketahui"),
        "python": platform.python_version(),
        "user": os.environ.get("USER") or __import__("getpass").getuser(),
        "home": str(Path.home()),
        "tools": tools,
        "app_version": APP_VERSION,
    }


def _default_maintainer(info: dict | None = None) -> str:
    info = info or device_info()
    name = email = ""
    try:
        proc = subprocess.run(["git", "config", "--global", "user.name"],
                              capture_output=True, text=True, timeout=10)
        name = proc.stdout.strip()
        proc = subprocess.run(["git", "config", "--global", "user.email"],
                              capture_output=True, text=True, timeout=10)
        email = proc.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    if name and email:
        return f"{name} <{email}>"
    if name:
        return name
    user = info.get("user") or "pengguna"
    return f"{user} <{user}@{info.get('hostname') or 'localhost'}>"


def auto_settings(info: dict | None = None) -> dict:
    """Pengaturan convert yang disiapkan otomatis dari perangkat & OS."""
    info = info or device_info()
    family = info.get("family")
    return {
        "formats": [family] if family in ("deb", "rpm", "pkg")
                   else ["deb", "rpm", "pkg"],
        "arch": info.get("arch") or "x86_64",
        "maintainer": _default_maintainer(info),
        "out_dir": str(Path.home() / "convert2native-hasil"),
        "install_after": False,
        "auto_deps": True,
        "language": "id",
        "theme": "navy",
        "onboarded": False,
        "setup_done": True,
        "setup_family": family,
        "setup_os": info.get("os_name", ""),
    }


def settings_path() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict:
    """Pengaturan tersimpan; bila belum ada, setup otomatis dari perangkat."""
    try:
        saved = json.loads(settings_path().read_text(encoding="utf-8"))
        if isinstance(saved, dict) and saved.get("setup_done"):
            merged = auto_settings()
            merged.update(saved)
            return merged
    except (OSError, ValueError):
        pass
    settings = auto_settings()
    save_settings(settings)
    return settings


def save_settings(settings: dict) -> None:
    try:
        data_dir().mkdir(parents=True, exist_ok=True)
        settings_path().write_text(
            json.dumps(settings, indent=2, ensure_ascii=False),
            encoding="utf-8")
    except OSError:
        pass


def apply_auto_settings() -> tuple[dict, dict]:
    info = device_info()
    settings = auto_settings(info)
    try:
        saved = json.loads(settings_path().read_text(encoding="utf-8"))
        for key in ("language", "theme", "onboarded"):
            if key in saved:
                settings[key] = saved[key]
    except (OSError, ValueError):
        pass
    save_settings(settings)
    return info, settings


def self_install_command() -> str:
    """Satu perintah untuk memasang convert2native dari GitHub Release."""
    return f"curl -fsSL {INSTALL_URL} | sh"


def self_uninstall_command(family: str | None = None) -> str:
    family = family or distro_family()
    return {"deb": "sudo apt remove convert2native",
            "rpm": "sudo dnf remove convert2native",
            "pkg": "sudo pacman -R convert2native"}.get(
                family, "hapus paket convert2native lewat package manager distro")

def installed_status(name: str, family: str | None = None):
    """(terpasang?, versi terpasang atau None) menurut package manager sistem."""
    family = family or distro_family()
    try:
        if family == "deb" and shutil.which("dpkg-query"):
            proc = subprocess.run(
                ["dpkg-query", "-W", "-f=${Status}\t${Version}", name],
                capture_output=True, text=True, timeout=30)
            if proc.returncode == 0 and "install ok installed" in proc.stdout:
                return True, proc.stdout.split("\t")[-1].strip()
        elif family == "rpm" and shutil.which("rpm"):
            proc = subprocess.run(["rpm", "-q", "--qf", "%{VERSION}-%{RELEASE}", name],
                                  capture_output=True, text=True, timeout=30)
            if proc.returncode == 0:
                return True, proc.stdout.strip()
        elif family == "pkg" and shutil.which("pacman"):
            proc = subprocess.run(["pacman", "-Q", name],
                                  capture_output=True, text=True, timeout=30)
            if proc.returncode == 0:
                parts = proc.stdout.split()
                return True, parts[1] if len(parts) > 1 else ""
    except (OSError, subprocess.TimeoutExpired):
        pass
    return False, None


def _version_key(value: str) -> tuple:
    """Kunci urut versi: potongan numerik dibandingkan sebagai angka."""
    text = str(value).strip().split(":", 1)[-1]      # buang epoch
    parts = re.split(r"[.\-_+~]", text)
    key = []
    for part in parts:
        match = re.match(r"(\d+)(.*)", part)
        if match:
            key.append((1, int(match.group(1)), match.group(2)))
        elif part:
            key.append((0, 0, part))
    return tuple(key)


def app_has_update(app: dict) -> bool:
    """True hanya bila versi perpustakaan LEBIH BARU dari yang terpasang.

    Sistem yang sudah diperbarui lewat apt/pacman (lebih baru dari
    perpustakaan) bukan pembaruan — memasang ulang justru downgrade.
    """
    if not app.get("installed") or not app.get("installed_version"):
        return False
    library = f"{app.get('version', '')}-{app.get('release', '1')}"
    return _version_key(library) > _version_key(app["installed_version"])


def app_is_recent(app: dict, days: int = 7) -> bool:
    stamp = app.get("updated_at") or app.get("added_at") or 0
    return bool(stamp) and time.time() - stamp <= days * 86400


def refresh_installed(apps: list, family: str | None = None) -> list:
    family = family or distro_family()
    for app in apps:
        installed, version = installed_status(app["name"], family)
        app["installed"] = installed
        app["installed_version"] = version
    return apps


def _privilege_prefix() -> list:
    if os.geteuid() == 0:
        return []
    if shutil.which("pkexec"):
        return ["pkexec"]
    if shutil.which("sudo"):
        return ["sudo"]
    return []


def install_command(entry: dict, family: str | None = None) -> list:
    family = family or distro_family()
    if not family:
        raise ConvertError("Distro tidak dikenali; pasang paketnya manual dari folder hasil.")
    package = entry.get("packages", {}).get(family)
    if not package or not Path(package).is_file():
        raise ConvertError(
            f"Paket .{family} untuk {entry['display_name']} tidak ditemukan "
            f"({package or 'belum dibuat'}). Konversi ulang dari berkas sumbernya.")
    prefix = _privilege_prefix()
    if family == "deb":
        return prefix + ["env", "DEBIAN_FRONTEND=noninteractive",
                         "apt-get", "-o", "DPkg::Lock::Timeout=300", "install", "-y",
                         "--allow-downgrades",
                         str(Path(package).resolve())]
    if family == "rpm":
        if shutil.which("dnf"):
            return prefix + ["dnf", "install", "-y", str(Path(package).resolve())]
        if shutil.which("zypper"):
            return prefix + ["zypper", "--non-interactive", "install",
                             "--allow-unsigned-rpm", str(Path(package).resolve())]
        return prefix + ["rpm", "-Uvh", "--force", str(Path(package).resolve())]
    return prefix + ["pacman", "-U", "--noconfirm", str(Path(package).resolve())]


def uninstall_command(entry: dict, family: str | None = None) -> list:
    family = family or distro_family()
    if not family:
        raise ConvertError("Distro tidak dikenali; copot paketnya manual.")
    prefix = _privilege_prefix()
    name = entry["name"]
    if family == "deb":
        return prefix + ["env", "DEBIAN_FRONTEND=noninteractive",
                         "apt-get", "-o", "DPkg::Lock::Timeout=300", "remove", "-y", name]
    if family == "rpm":
        if shutil.which("dnf"):
            return prefix + ["dnf", "remove", "-y", name]
        if shutil.which("zypper"):
            return prefix + ["zypper", "--non-interactive", "remove", name]
        return prefix + ["rpm", "-e", name]
    return prefix + ["pacman", "-R", "--noconfirm", name]


def _run_privileged(cmd: list, label: str, log=lambda *_: None):
    log("Menjalankan: " + " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    output = (proc.stdout + proc.stderr).strip()
    if output:
        log(output[-3000:])
    if proc.returncode != 0:
        raise ConvertError(f"{label} gagal (kode {proc.returncode}). "
                           "Lihat log untuk rinciannya.")
    return proc


def install_app(entry: dict, log=lambda *_: None):
    _run_privileged(install_command(entry), f"Memasang {entry['display_name']}", log)
    log(f"{entry['display_name']} terpasang.")


def install_native_file(source: Path, log=lambda *_: None) -> dict:
    """Pasang paket native yang sudah cocok distro, tanpa konversi.

    Berkas aslinya dipasang lewat package manager (pkexec/sudo) dan
    dicatat di perpustakaan supaya bisa dijalankan/dicopot dari aplikasi.
    """
    source = source.expanduser()
    info = inspect_source(source, log=log)
    kind = info["kind"]
    if kind not in ("deb", "rpm", "pkg"):
        raise ConvertError(
            "Berkas ini bukan paket native (.deb/.rpm/.pkg.tar.zst); "
            "konversi dulu dari dialog Tambah Aplikasi.")
    if distro_family() != kind:
        raise ConvertError(
            f"Paket {kind} ini tidak cocok dengan distro kamu "
            f"({distro_family() or 'tidak dikenali'}); konversi dulu ke "
            "format distro kamu.")
    meta = info["meta"]
    desktop = info.get("desktop") or {}
    # command dari .desktop (Exec), bukan tebakan usr/bin/<nama paket>
    command = ""
    exec_base = desktop_exec_basename(desktop.get("Exec", "")) \
        if desktop.get("Exec") else ""
    samples = info.get("sample_files", [])
    for candidate in (exec_base, meta["name"]):
        if not candidate:
            continue
        hit = next((s for s in samples
                    if s in (f"usr/bin/{candidate}", f"bin/{candidate}")
                    or s.startswith("opt/") and s.endswith("/" + candidate)),
                   None)
        if hit:
            command = "/" + hit
            break
    if not command and exec_base:
        command = f"/usr/bin/{exec_base}"
    # pasang DULU; entri perpustakaan hanya dicatat bila berhasil,
    # supaya pembatalan pkexec tidak meninggalkan entri yatim.
    pending = {
        "name": meta["name"], "display_name": meta["display_name"],
        "packages": {kind: str(source.resolve())},
    }
    log(f"Memasang {source.name} langsung tanpa konversi …")
    install_app(pending, log=log)
    entry = register_app({
        "meta": meta, "kind": kind, "source": str(source),
        "results": [{"format": kind, "path": str(source.resolve())}],
        "command": command,
        "icon": find_system_icon(desktop.get("Icon", "")),
        "installed_size": info.get("installed_size", 0),
    })
    return entry


def find_system_icon(icon_name: str) -> str:
    """Cari berkas ikon tema sistem dari nama Icon= di .desktop."""
    if not icon_name:
        return ""
    if icon_name.startswith("/") and Path(icon_name).is_file():
        return icon_name
    stem = Path(icon_name).stem
    for base in (Path("/usr/share/icons/hicolor"),
                 Path("/usr/share/pixmaps")):
        if not base.is_dir():
            continue
        for pattern in (f"*/apps/{stem}.png", f"{stem}.png",
                        f"*/apps/{stem}.svg", f"{stem}.svg"):
            hits = sorted(base.glob(pattern))
            if hits:
                return str(hits[-1])
    return ""


def uninstall_app(entry: dict, log=lambda *_: None):
    _run_privileged(uninstall_command(entry), f"Mencopot {entry['display_name']}", log)
    log(f"{entry['display_name']} dicopot dari sistem.")


def launch_app(entry: dict):
    command = entry.get("command") or f"/usr/bin/{entry['name']}"
    if Path(command).exists():
        exe = command
    else:
        try:
            exe = shlex.split(command)[0]
        except (ValueError, IndexError):
            exe = command.split()[0] if command.split() else command
    if not Path(exe).exists() and not shutil.which(exe):
        raise ConvertError(
            f"Perintah {exe} tidak ditemukan — aplikasinya belum terpasang "
            "atau sudah dicopot.")
    subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def scan_system_apps() -> list:
    """Aplikasi GUI yang terpasang di sistem (dari berkas .desktop)."""
    dirs = [Path("/usr/share/applications"),
            Path.home() / ".local/share/applications"]
    seen, apps = set(), []
    for directory in dirs:
        if not directory.is_dir():
            continue
        for desktop in sorted(directory.glob("*.desktop")):
            data = parse_desktop(desktop)
            if data.get("Type", "Application") != "Application":
                continue
            if data.get("NoDisplay", "").lower() == "true" or \
                    data.get("Hidden", "").lower() == "true":
                continue
            name = desktop.stem
            if name in seen or not data.get("Name") or not data.get("Exec"):
                continue
            seen.add(name)
            prog = desktop_exec_basename(data["Exec"])
            apps.append({
                "name": slugify(name),
                "display_name": data["Name"],
                "version": "",
                "kind": "system",
                "description": data.get("Comment", ""),
                "command": prog,
                "icon_name": data.get("Icon", ""),
                "categories": [c for c in data.get("Categories", "").split(";") if c],
                "icon": _find_system_icon(data.get("Icon", "")),
                "installed": True,
                "installed_version": None,
                "packages": {},
                "source": str(desktop),
            })
    apps.sort(key=lambda a: a["display_name"].lower())
    return apps


def _find_system_icon(icon_name: str) -> str:
    if not icon_name:
        return ""
    if icon_name.startswith("/") and Path(icon_name).is_file():
        return icon_name
    roots = [Path.home() / ".icons",
             Path.home() / ".local/share/icons",
             Path("/usr/local/share/icons"),
             Path("/usr/share/icons")]
    # Ukuran terbesar dulu, semua tema (bukan hanya hicolor)
    for size in ("512x512", "256x256", "192x192", "128x128", "96x96", "72x72",
                 "64x64", "48x48", "scalable"):
        for root in roots:
            if not root.is_dir():
                continue
            for ext in ("png", "svg"):
                for candidate in sorted(
                        root.glob(f"*/{size}/apps/{icon_name}.{ext}")):
                    if candidate.is_file():
                        return str(candidate)
    # Tema dengan struktur datar (tema/apps/nama.png) dan pixmaps
    for root in roots:
        if root.is_dir():
            for ext in ("png", "svg"):
                for candidate in sorted(root.glob(f"*/apps/{icon_name}.{ext}")):
                    if candidate.is_file():
                        return str(candidate)
    for ext in ("png", "svg", "xpm"):
        candidate = Path(f"/usr/share/pixmaps/{icon_name}.{ext}")
        if candidate.is_file():
            return str(candidate)
    return ""


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def _parse_formats(text: str) -> list:
    if text.strip().lower() in ("all", "semua", ""):
        return ["deb", "rpm", "pkg"]
    aliases = {"deb": "deb", "rpm": "rpm", "pkg": "pkg", "arch": "pkg",
               "zst": "pkg", "pacman": "pkg"}
    out = []
    for part in re.split(r"[,\s]+", text.strip().lower()):
        if part in aliases and aliases[part] not in out:
            out.append(aliases[part])
    return out


def _split_deps(text: str) -> list:
    return [d.strip() for d in re.split(r"[,\s]+", text or "") if d.strip()]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    commands = {"inspect", "convert", "list", "install", "uninstall",
                "run", "remove", "info", "setup", "doctor", "update-check", "install-file",
                "update", "rollback", "install-command", "gui",
                "-h", "--help", "--version"}
    if argv and argv[0] not in commands and Path(argv[0]).is_file():
        return run_gui(open_file=str(Path(argv[0]).resolve()))
    parser = argparse.ArgumentParser(
        prog="convert2native",
        description="Kelola aplikasi .tar.gz/.AppImage/.flatpak/.deb/.rpm/.pkg.tar.zst sebagai paket native "
                    ".deb/.rpm/.pkg.tar.zst")
    parser.add_argument("--version", action="version",
                        version=f"Convert2Native {APP_VERSION}")
    # Berkas bebas (convert2native berkas.tar.gz) ditangani sebelum
    # argparse agar tidak bentrok dengan subcommand.
    sub = parser.add_subparsers(dest="command")

    p_inspect = sub.add_parser("inspect", help="Lihat isi & tebakan metadata tanpa mengemas")
    p_inspect.add_argument("source")

    p_install_file = sub.add_parser(
        "install-file",
        help="Pasang paket native yang sudah cocok distro, tanpa konversi")
    p_install_file.add_argument("source")

    p_conv = sub.add_parser("convert", help="Konversi ke paket native")
    p_conv.add_argument("source")
    p_conv.add_argument("--format", default="all",
                        help="deb,rpm,pkg atau all (default: all)")
    p_conv.add_argument("--out", default=".", help="Folder hasil (default: folder saat ini)")
    p_conv.add_argument("--name")
    p_conv.add_argument("--display-name")
    p_conv.add_argument("--version", dest="pkg_version")
    p_conv.add_argument("--release", default="1")
    p_conv.add_argument("--arch", choices=["x86_64", "aarch64", "all"])
    p_conv.add_argument("--maintainer")
    p_conv.add_argument("--description")
    p_conv.add_argument("--homepage")
    p_conv.add_argument("--license")
    p_conv.add_argument("--terminal", action="store_true",
                        help="Aplikasi terminal (tanpa jendela)")
    p_conv.add_argument("--depends-deb", default="")
    p_conv.add_argument("--depends-rpm", default="")
    p_conv.add_argument("--depends-pkg", default="")
    p_conv.add_argument("--no-auto-deps", action="store_true",
                        help="Jangan deteksi dependensi dari ELF")
    p_conv.add_argument("--install", action="store_true",
                        help="Langsung pasang paket native untuk distro ini")
    p_conv.add_argument("--no-register", action="store_true",
                        help="Jangan catat ke perpustakaan aplikasi")

    p_list = sub.add_parser("list", help="Daftar aplikasi di perpustakaan")
    p_list.add_argument("--system", action="store_true",
                        help="Juga tampilkan aplikasi GUI yang terpasang di sistem")
    for cmd, help_text in (("install", "Pasang aplikasi dari perpustakaan"),
                           ("uninstall", "Copot aplikasi dari sistem"),
                           ("run", "Jalankan aplikasi"),
                           ("remove", "Hapus dari perpustakaan (tanpa mencopot)")):
        p = sub.add_parser(cmd, help=help_text)
        p.add_argument("name", help="Nama paket aplikasi")

    p_info = sub.add_parser(
        "info", help="Informasi perangkat & OS + pengaturan otomatis")
    p_info.add_argument("--json", action="store_true", help="Keluaran JSON")
    sub.add_parser("setup",
                   help="Setup pengaturan convert otomatis dari perangkat & OS")
    sub.add_parser("doctor",
                   help="Cek kesiapan alat eksternal + perintah pasangnya")
    sub.add_parser("update-check",
                   help="Cek pembaruan convert2native di GitHub")
    sub.add_parser("update",
                   help="Unduh dan pasang pembaruan convert2native")
    p_rollback = sub.add_parser(
        "rollback", help="Pasang kembali versi lama dari riwayat")
    p_rollback.add_argument("name", help="Nama paket aplikasi")
    sub.add_parser("install-command",
                   help="Tampilkan satu perintah untuk memasang convert2native")
    sub.add_parser("gui", help="Buka antarmuka grafis (default bila ada display)")
    args = parser.parse_args(argv)

    if args.command in (None, "gui"):
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            parser.print_help()
            print("\nTidak ada display; pakai subperintah convert/inspect.")
            return 2
        return run_gui()

    try:
        if args.command == "doctor":
            info = device_info()
            print(f"Doctor convert2native {APP_VERSION} — {info['os_name']}")
            missing = 0
            for item in doctor_report():
                mark = "✓" if item["present"] else "✗"
                line = f"  {mark} {item['tool']:<14} {item['purpose']}"
                if not item["present"]:
                    missing += 1
                    line += f"\n      pasang: {item['install']}"
                print(line)
            print("Semua alat siap." if not missing else
                  f"{missing} alat belum terpasang (lihat perintah di atas).")
            return 0
        if args.command == "update":
            result = self_update(log=lambda m: print(m, file=sys.stderr))
            if result["installed"]:
                print(f"convert2native diperbarui: {result['current']} → "
                      f"{result['latest']}. Jalankan ulang aplikasinya.")
            else:
                print(f"convert2native {result['current']} sudah versi "
                      f"terbaru (rilis {result['latest']}).")
            return 0
        if args.command == "update-check":
            result = check_update()
            if result["error"]:
                print(f"Tidak bisa memeriksa pembaruan: {result['error']}",
                      file=sys.stderr)
                return 1
            if result["update"]:
                print(f"Pembaruan tersedia: {result['current']} → "
                      f"{result['latest']}\n{result['url']}\n"
                      "Pasang langsung: convert2native update")
            else:
                print(f"convert2native {result['current']} — rilis terbaru "
                      f"di GitHub: {result['latest']}. Tidak ada pembaruan.")
            return 0
        if args.command == "rollback":
            restored = rollback_app(
                args.name, log=lambda m: print(m, file=sys.stderr))
            print(f"{restored['display_name']} dikembalikan ke versi "
                  f"{restored['version']}-{restored['release']}.")
            return 0
        if args.command in ("info", "setup", "install-command"):
            if args.command == "install-command":
                print(self_install_command())
                return 0
            if args.command == "setup":
                info, settings = apply_auto_settings()
                print("Pengaturan convert disiapkan otomatis dari perangkat ini:")
            else:
                info, settings = device_info(), load_settings()
            if getattr(args, "json", False):
                print(json.dumps({"device": info, "settings": settings},
                                 indent=2, ensure_ascii=False))
                return 0
            ram_gib = info["ram_bytes"] / 1024 ** 3
            print(f"Perangkat : {info['hostname']}")
            print(f"OS        : {info['os_name']} "
                  f"(kernel {info['kernel']})")
            print(f"Distro    : {info['package_format']} via "
                  f"{info['package_manager']}")
            print(f"Arsitektur: {info['arch']} ({info['machine']})")
            print(f"CPU       : {info['cpu_model']} ({info['cpu_cores']} core)")
            print(f"RAM       : {ram_gib:.1f} GiB")
            print(f"Desktop   : {info['desktop']} ({info['session']})")
            print(f"Python    : {info['python']}")
            tools = ", ".join(f"{name}={'ada' if ok else 'tidak ada'}"
                              for name, ok in info["tools"].items())
            print(f"Alat      : {tools}")
            print("\nPengaturan convert otomatis:")
            print(f"  Format hasil    : {', '.join(settings['formats'])}")
            print(f"  Arsitektur      : {settings['arch']}")
            print(f"  Maintainer      : {settings['maintainer']}")
            print(f"  Folder hasil    : {settings['out_dir']}")
            print(f"  Deteksi dependensi: "
                  f"{'ya' if settings['auto_deps'] else 'tidak'}")
            print(f"  Pasang setelah konversi: "
                  f"{'ya' if settings['install_after'] else 'tidak'}")
            print(f"\nPasang convert2native di perangkat lain:\n"
                  f"  {self_install_command()}")
            return 0
        if args.command == "inspect":
            info = inspect_source(Path(args.source),
                                  log=lambda m: print(m, file=sys.stderr))
            print(json.dumps(info, indent=2, ensure_ascii=False))
            return 0
        if args.command == "install-file":
            entry = install_native_file(
                Path(args.source), log=lambda m: print(m, file=sys.stderr))
            print(f"{entry['display_name']} {entry['version']} terpasang "
                  "langsung tanpa konversi.")
            return 0
        if args.command == "list":
            apps = refresh_installed(load_registry())
            if not apps:
                print("Perpustakaan kosong. Konversi aplikasi dulu: "
                      "convert2native convert <berkas>")
            for app in apps:
                status = (f"terpasang {app['installed_version'] or ''}".strip()
                          if app["installed"] else "belum terpasang")
                print(f"{app['name']:<28} {app['display_name']} "
                      f"{app['version']} [{app['kind']}] — {status}")
            if args.system:
                print("\nTerpasang di sistem:")
                for app in scan_system_apps():
                    print(f"{app['name']:<28} {app['display_name']}")
            return 0
        if args.command in ("install", "uninstall", "run", "remove"):
            entry = next((a for a in load_registry() if a["name"] == args.name), None)
            if entry is None:
                print(f"Gagal: {args.name} tidak ada di perpustakaan. "
                      "Lihat: convert2native list", file=sys.stderr)
                return 1
            log = lambda m: print(m, file=sys.stderr)  # noqa: E731
            if args.command == "install":
                install_app(entry, log=log)
            elif args.command == "uninstall":
                uninstall_app(entry, log=log)
            elif args.command == "run":
                launch_app(entry)
            else:
                remove_from_library(args.name)
                print(f"{entry['display_name']} dihapus dari perpustakaan.")
            return 0
        overrides = {
            "name": args.name, "display_name": args.display_name,
            "version": args.pkg_version, "release": args.release,
            "arch": args.arch, "maintainer": args.maintainer,
            "description": args.description, "homepage": args.homepage,
            "license": args.license, "terminal": True if args.terminal else None,
        }
        manual = {"deb": _split_deps(args.depends_deb),
                  "rpm": _split_deps(args.depends_rpm),
                  "pkg": _split_deps(args.depends_pkg)}
        if any(manual.values()):
            overrides["depends"] = manual
        result = convert(Path(args.source), _parse_formats(args.format),
                         Path(args.out), overrides,
                         auto_deps=not args.no_auto_deps,
                         log=lambda m: print(m, file=sys.stderr))
        for warning in result["warnings"]:
            print(f"PERINGATAN: {warning}", file=sys.stderr)
        for item in result["results"]:
            print(item["path"])
        if not args.no_register:
            entry = register_app(result)
            print(f"Tercatat di perpustakaan: {entry['display_name']} "
                  f"({entry['name']})", file=sys.stderr)
            if args.install:
                install_app(entry, log=lambda m: print(m, file=sys.stderr))
        elif args.install:
            print("Gagal: --install butuh pencatatan perpustakaan "
                  "(jangan pakai --no-register).", file=sys.stderr)
            return 1
        return 0
    except ConvertError as exc:
        print(f"Gagal: {exc}", file=sys.stderr)
        return 1



# --------------------------------------------------------------------------- #
# Bahasa antarmuka (Indonesia / English)
# --------------------------------------------------------------------------- #

_LANG = "id"

_EN = {
    "Semua Aplikasi": "All Apps", "Terpasang": "Installed",
    "Belum Terpasang": "Not Installed", "Belum terpasang": "Not installed",
    "Aplikasi Sistem": "System Apps",
    "Paket Native": "Native Packages",
    "Perpustakaan": "Library", "Sumber": "Source", "Sistem": "System",
    "Pembaruan Tersedia": "Updates Available",
    "Baru Ditambah": "Recently Added",
    "Aplikasi Terminal": "Terminal Apps",
    "⚡ Pasang Langsung (tanpa konversi)": "⚡ Install Directly (no conversion)", "Perangkat & OS": "Device & OS",
    "Aplikasi": "Apps", "Sistem": "System",
    "+  Tambah Aplikasi": "+  Add App", "Tambah aplikasi": "Add app",
    "Perbarui aplikasi": "Update app",
    "Cari aplikasi...": "Search apps...",
    "Kelola aplikasi Anda dengan mudah dan cepat":
        "Manage your apps easily and quickly",
    ".tar.gz · AppImage · Flatpak\nNative → paket terkelola":
        ".tar.gz · AppImage · Flatpak\n→ managed native packages",
    "Tampilan: Grid": "View: Grid", "Tampilan: Daftar": "View: List",
    "Sortir: Nama A–Z": "Sort: Name A–Z", "Sortir: Terbaru": "Sort: Newest",
    "Sortir: Ukuran": "Sort: Size",
    "Siap digunakan": "Ready", "Distro:": "Distro:",
    "distro tidak dikenal": "unknown distro",
    "Perpustakaan masih kosong.\n\n1  Pilih berkas .tar.gz, .AppImage, .flatpak, atau paket native\n2  convert2native mengemasnya jadi paket native\n3  Pasang, jalankan, copot, dan perbarui dari sini":
        "Your library is empty.\n\n1  Pick a .tar.gz, .AppImage, .flatpak, or native package file\n2  convert2native packs it into a native package\n3  Install, run, remove, and update it from here",
    "Tidak ada aplikasi pada saringan ini.": "No apps in this filter.",
    "Tidak ada aplikasi GUI terdeteksi di sistem.":
        "No GUI apps detected on this system.",
    "Jalankan": "Run", "Pasang ke Sistem": "Install to System",
    "Perbarui / Pasang Ulang": "Update / Reinstall",
    "Copot dari Sistem": "Remove from System",
    "Perbarui dari Berkas Baru…": "Update from New File…",
    "Buka Folder Paket": "Open Package Folder",
    "Hapus dari Perpustakaan": "Remove from Library",
    "Buka Folder Hasil": "Open Output Folder", "Tutup": "Close",
    "Batal": "Cancel", "Mengerti": "Got it", "Selesai": "Done",
    "Ya, pasang": "Yes, install", "Ya, copot": "Yes, remove",
    "Ya, hapus": "Yes, delete", "Ya, batalkan": "Yes, cancel",
    "Jalankan ulang": "Restart now",
    "Pasang aplikasi": "Install app", "Copot aplikasi": "Remove app",
    "Hapus dari perpustakaan": "Remove from library",
    "Aplikasi sistem — dicopot lewat package manager distro":
        "System app — remove it via your distro package manager",
    "Status: belum terpasang": "Status: not installed",
    "Ukuran terpasang:": "Installed size:", "Sumber:": "Source:",
    "Paket:": "Package:", "Versi": "Version",
    "Pilih berkas aplikasi / paket native":
        "Pick an app file / native package",
    "Pilih berkas versi baru":
        "Pick the new version file",
    "Metadata terisi otomatis dari isi berkas — biasanya cukup pilih berkas lalu konversi.":
        "Metadata is filled in from the file automatically — usually just pick the file and convert.",
    "Berkas sumber": "Source file", "Pilih…": "Browse…",
    "Nama paket": "Package name", "Nama tampil": "Display name",
    "Deskripsi": "Description", "Format hasil:": "Output format:",
    "Pasang ke sistem setelah konversi (meminta kata sandi admin)":
        "Install to system after converting (asks for admin password)",
    "Pratinjau hasil muncul setelah berkas dipilih.":
        "A preview appears after you pick a file.",
    "▸  Pengaturan lanjutan": "▸  Advanced settings",
    "▾  Pengaturan lanjutan": "▾  Advanced settings",
    "Arsitektur": "Architecture", "Lisensi": "License",
    "Maintainer (boleh kosong)": "Maintainer (optional)",
    "Dependensi .deb (cth: libc6, libstdc++6)":
        ".deb dependencies (e.g. libc6, libstdc++6)",
    "Dependensi .rpm (cth: glibc, libstdc++)":
        ".rpm dependencies (e.g. glibc, libstdc++)",
    "Dependensi Arch (cth: glibc, gcc-libs)":
        "Arch dependencies (e.g. glibc, gcc-libs)",
    "Folder hasil": "Output folder",
    "Deteksi dependensi otomatis": "Detect dependencies automatically",
    "Aplikasi terminal": "Terminal app",
    "Tarball harus berisi binary jadi (bukan source code). Bundle .flatpak butuh ostree/flatpak dan runtime-nya tidak ikut terbundel.":
        "Tarballs must contain a ready binary (not source code). .flatpak bundles need ostree/flatpak and their runtime is not bundled.",
    "Konversi & Tambahkan": "Convert & Add",
    "Konversi & Perbarui": "Convert & Update",
    "Konversi, Tambahkan & Pasang": "Convert, Add & Install",
    "Konversi, Perbarui & Pasang": "Convert, Update & Install",
    "Batalkan?": "Cancel?",
    "Isian dan hasil pemeriksaan berkas akan dibuang.":
        "Your entries and the file inspection will be discarded.",
    "Berkas belum dipilih": "No file picked",
    "Pilih dulu berkas sumbernya.": "Pick the source file first.",
    "Format belum dipilih": "No format selected",
    "Pilih minimal satu format hasil.": "Pick at least one output format.",
    "Memeriksa berkas…": "Inspecting file…", "Mengemas…": "Packing…",
    "Konversi gagal": "Conversion failed", "Gagal": "Failed",
    "Perangkat": "Device", "Sistem operasi": "Operating system",
    "Keluarga distro": "Distro family", "Arsitektur paket": "Package arch",
    "Alat pendukung": "Supporting tools",
    "Pengaturan convert otomatis": "Automatic convert settings",
    "Format hasil": "Output format", "Deteksi dependensi": "Dependency detection",
    "Pasang setelah konversi": "Install after converting",
    "Disetup dari": "Set up from", "ya": "yes", "tidak": "no",
    "Pembaruan convert2native": "convert2native updates",
    "Klik Cek Pembaruan; bila ada versi baru, tombol Pasang Pembaruan muncul dan memasangnya langsung dari sini (unduh + verifikasi SHA256 + pasang). Perintah di bawah hanya cadangan untuk terminal:":
        "Click Check for Updates; when a new version exists, an Install Update button appears and installs it right from here (download + SHA256 verify + install). The command below is only a terminal fallback:",
    "Copot:": "Remove:",
    "Salin Perintah Install": "Copy Install Command",
    "Setup Ulang Otomatis": "Re-run Auto Setup",
    "Cek Pembaruan": "Check for Updates",
    "Pasang Pembaruan": "Install Update",
    "Pasang pembaruan?": "Install update?",
    "Pembaruan terpasang": "Update installed",
    "Pembaruan gagal": "Update failed",
    "Memeriksa pembaruan di GitHub…": "Checking GitHub for updates…",
    "Perintah install disalin ke clipboard.":
        "Install command copied to clipboard.",
    "Pengaturan convert disetup ulang dari perangkat ini.":
        "Convert settings re-set-up from this device.",
    "convert2native — pengelola aplikasi native":
        "convert2native — native app manager",
    "Paket aplikasi": "App packages", "Semua berkas": "All files",
    "Pilih berkas aplikasi": "Pick an app file",
    "Folder tidak ditemukan": "Folder not found",
    "Berkas paketnya tidak ditemukan lagi.": "The package file is gone.",
    "Gagal menjalankan": "Failed to run",
    "Tampilan & Bahasa": "Appearance & Language",
    "Bahasa antarmuka dan tema warna. Perubahan berlaku setelah aplikasi dijalankan ulang.":
        "Interface language and color theme. Changes apply after restarting the app.",
    "Jalankan ulang?": "Restart now?",
    "Pengaturan tersimpan. Jalankan ulang aplikasi sekarang untuk menerapkannya?":
        "Settings saved. Restart the app now to apply them?",
}

_EN_PREFIX = [
    ("Pembaruan tersedia:", "Update available:"),
    ("— klik Pasang Pembaruan.", "— click Install Update."),
    ("Gagal memeriksa pembaruan:", "Update check failed:"),
    ("Pembaruan gagal:", "Update failed:"),
    ("Mengunduh pembaruan", "Downloading update"),
    ("Memasang", "Installing"), ("Mencopot", "Removing"),
    ("Menjalankan", "Running"), ("Memeriksa", "Checking"),
    ("Gagal:", "Failed:"), ("Gagal memeriksa:", "Inspection failed:"),
    ("PERINGATAN:", "WARNING:"), ("Jenis:", "Kind:"),
    ("berkas · ukuran terpasang", "files · installed size"),
    ("Metadata terisi otomatis — periksa pratinjau lalu konversi.",
     "Metadata filled in automatically — check the preview, then convert."),
    ("Akan dibuat:", "Will create:"), ("Isi paket:", "Package contents:"),
    ("berkas lain)", "more files)"),
    ("· terpasang sebagai /usr/bin/", "· installed as /usr/bin/"),
    ("(payload di /opt/", "(payload in /opt/"),
    ("bila tarball longgar)", "for loose tarballs)"),
    ("Masuk perpustakaan — pasang dari panel detail kapan pun.",
     "Added to the library — install it from the detail panel any time."),
    ("Sudah terpasang ke sistem.", "Installed to the system."),
    ("Paket hasil:", "Output packages:"), ("Di folder", "In folder"),
    ("berhasil dibuat", "created successfully"),
    ("aplikasi di perpustakaan ·", "apps in library ·"),
    ("terpasang", "installed"), ("aplikasi", "apps"),
    ("aplikasi GUI terpasang di sistem", "GUI apps installed on system"),
    ("Tidak ada hasil untuk '", "No results for '"),
    ("hasil untuk '", "results for '"),
    (".\nCoba kata kunci lain atau hapus pencarian (Esc).",
     ".\nTry another keyword or clear the search (Esc)."),
    ("Status: terpasang (", "Status: installed ("),
    ("akan diperbarui ke", "will be updated to"),
    (". Paket diunduh dari GitHub Release, checksum SHA256 diverifikasi, lalu dipasang lewat package manager distro (mungkin meminta kata sandi admin). Aplikasi perlu dijalankan ulang sesudahnya.",
     ". The package is downloaded from GitHub Release, its SHA256 checksum verified, then installed via your distro package manager (may ask for admin password). The app needs a restart afterwards."),
    ("sudah terpasang. Jalankan ulang aplikasi sekarang untuk memakai versi baru?",
     "is installed. Restart the app now to use the new version?"),
    ("— rilis terbaru", "— latest release"),
    (", tidak ada pembaruan.", ", no update available."),
    ("dari sistem?\nAplikasinya tetap ada di perpustakaan dan bisa dipasang lagi.",
     "from the system?\nIt stays in the library and can be installed again."),
    ("dari perpustakaan convert2native?\nIni tidak mencopotnya dari sistem dan tidak menghapus berkas paketnya.",
     "from the convert2native library?\nThis does not uninstall it or delete its package file."),
    ("ke sistem?\nKamu akan diminta kata sandi administrator.",
     "to the system?\nYou will be asked for the administrator password."),
]


def set_language(language: str):
    global _LANG
    _LANG = "en" if language == "en" else "id"


def soft_wrap_name(name: str) -> str:
    """Pecah nama camelCase panjang di batas huruf kapital untuk wrap."""
    if " " in name or len(name) <= 16:
        return name
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)


def tr(text):
    """Terjemahkan teks antarmuka ke bahasa terpilih (default Indonesia)."""
    if _LANG != "en" or not isinstance(text, str):
        return text
    if text in _EN:
        return _EN[text]
    result = text
    for source, target in _EN_PREFIX:
        if source in result:
            result = result.replace(source, target)
    return result

# --------------------------------------------------------------------------- #
# GUI pengelola aplikasi (Tkinter, tampilan modern membulat)
# --------------------------------------------------------------------------- #

KIND_LABEL = {"appimage": "AppImage", "flatpak": "Flatpak", "tar": "Tarball",
              "deb": ".deb", "rpm": ".rpm", "pkg": "Arch pkg",
              "system": "Sistem"}
NATIVE_KINDS = ("deb", "rpm", "pkg")


def run_gui(open_file: str | None = None) -> int:
    import threading
    import tkinter as tk
    from tkinter import filedialog, font as tkfont, ttk

    ui_settings = load_settings()
    set_language(ui_settings.get("language", "id"))
    if ui_settings.get("theme") == "darkgrey":
        # Tema dark grey netral
        BG = "#1c1c1e"
        SIDEBAR = "#232325"
        PANEL = "#2a2a2d"
        CARD = "#2e2e31"
        CARD_HOVER = "#38383c"
        BORDER = "#45454a"
        TEXT = "#f4f4f5"
        MUTED = "#b8b8be"
        FAINT = "#9c9ca4"
        ACCENT = "#2f7df6"
        ACCENT_HOVER = "#1c64d8"
    else:
        # Palet navy seperti referensi desain
        BG = "#0d1526"
        SIDEBAR = "#101b31"
        PANEL = "#14213c"
        CARD = "#16233d"
        CARD_HOVER = "#1b2a49"
        BORDER = "#24365a"
        TEXT = "#f2f6fc"
        MUTED = "#9fb0c9"
        FAINT = "#8aa0bd"
        ACCENT = "#1c64d8"
        ACCENT_HOVER = "#1857bd"
    GREEN = "#3ecf8e"
    GREEN_BG = "#12352b"
    AMBER = "#f5b83d"
    AMBER_BG = "#3a2c12"
    RED = "#c93a4b"
    RED_HOVER = "#b03040"

    try:
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()
        dnd_available = True
    except Exception:
        root = tk.Tk()
        dnd_available = False
    root.title(tr("convert2native — pengelola aplikasi native"))
    root.geometry(os.environ.get("CONVERT2NATIVE_GEOMETRY", "1280x780"))
    root.minsize(940, 620)
    root.configure(bg=BG)

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=TEXT, fieldbackground=PANEL,
                    bordercolor=BORDER, font=("Sans", 10))
    style.configure("TEntry", padding=7)
    style.configure("TCombobox", padding=6, fieldbackground=PANEL, foreground=TEXT,
                    arrowcolor=TEXT)
    style.map("TCombobox", fieldbackground=[("readonly", PANEL)],
              foreground=[("readonly", TEXT)])
    style.configure("TCheckbutton", background=BG)
    style.configure("Accent.TButton", background=ACCENT, foreground="white",
                    font=("Sans", 11, "bold"), padding=(14, 8))
    style.map("Accent.TButton", background=[("active", ACCENT_HOVER)])
    style.configure("TButton", padding=(10, 6))
    style.configure("Vertical.TScrollbar", background=PANEL, troughcolor=BG,
                    bordercolor=BG, arrowcolor=BG, relief="flat", width=10)
    style.map("Vertical.TScrollbar",
              background=[("active", BORDER), ("!active", PANEL)],
              troughcolor=[("!active", BG)])

    family = distro_family()
    family_label = {"deb": "Debian/Ubuntu (.deb)", "rpm": "Fedora/RHEL (.rpm)",
                    "pkg": "Arch (.pkg.tar.zst)"}.get(family, "distro tidak dikenal")
    state = {"filter": os.environ.get("CONVERT2NATIVE_FILTER", "all"),
             "apps": [], "system_apps": [], "selected": None,
             "busy": False, "images": [], "columns": 0, "compact": False,
             "card_canvases": [], "view": "grid", "sort": "name"}
    search_var = tk.StringVar()
    status_var = tk.StringVar(value=tr("0 aplikasi di perpustakaan"))

    # ---------- helper gambar membulat ---------- #
    def rounded_rect(canvas, x1, y1, x2, y2, radius, **kwargs):
        points = [
            x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
            x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
            x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
        ]
        return canvas.create_polygon(points, smooth=True, **kwargs)

    _font_cache = {}

    def fit_text(text, font_spec, max_width, middle=False):
        """Potong teks dengan elipsis berdasarkan lebar terukur font."""
        font = _font_cache.get(font_spec)
        if font is None:
            font = tkfont.Font(root=root, family=font_spec[0],
                               size=font_spec[1],
                               weight=font_spec[2] if len(font_spec) > 2 else "normal")
            _font_cache[font_spec] = font
        if font.measure(text) <= max_width:
            return text
        if middle:
            keep = text
            while keep and font.measure(keep[:len(keep) // 2] + "…" +
                                        keep[len(keep) // 2:]) > max_width:
                keep = keep[:len(keep) // 2 - 1] + keep[len(keep) // 2 + 1:] \
                    if len(keep) > 4 else keep[:-1]
                if len(keep) <= 4:
                    break
            half = len(keep) // 2
            return keep[:half] + "…" + keep[half:]
        trimmed = text
        while trimmed and font.measure(trimmed + "…") > max_width:
            trimmed = trimmed[:-1]
        return trimmed.rstrip() + "…"

    def draw_icon(canvas, kind, cx, cy, size, color):
        """Ikon gambar sederhana (bukan glyph font) agar konsisten."""
        s = size / 2
        if kind == "grid":
            for dx, dy in ((-s, -s), (1, -s), (-s, 1), (1, 1)):
                rounded_rect(canvas, cx + dx, cy + dy, cx + dx + s - 1,
                             cy + dy + s - 1, 2, fill=color, outline="")
        elif kind == "check":
            canvas.create_oval(cx - s, cy - s, cx + s, cy + s,
                               outline=color, width=2)
            canvas.create_line(cx - s * 0.5, cy, cx - s * 0.1, cy + s * 0.45,
                               cx + s * 0.55, cy - s * 0.45,
                               fill=color, width=2, capstyle="round",
                               joinstyle="round")
        elif kind == "clock":
            canvas.create_oval(cx - s, cy - s, cx + s, cy + s,
                               outline=color, width=2)
            canvas.create_line(cx, cy, cx, cy - s * 0.6, fill=color, width=2,
                               capstyle="round")
            canvas.create_line(cx, cy, cx + s * 0.45, cy + s * 0.2,
                               fill=color, width=2, capstyle="round")
        elif kind == "cube":
            pts = [cx, cy - s, cx + s, cy - s * 0.5, cx + s, cy + s * 0.5,
                   cx, cy + s, cx - s, cy + s * 0.5, cx - s, cy - s * 0.5]
            canvas.create_polygon(pts, outline=color, fill="", width=2,
                                  joinstyle="round")
            canvas.create_line(cx - s, cy - s * 0.5, cx, cy, cx + s,
                               cy - s * 0.5, fill=color, width=2)
            canvas.create_line(cx, cy, cx, cy + s, fill=color, width=2)
        elif kind == "leaf":
            canvas.create_polygon(
                [cx - s, cy + s, cx - s, cy - s * 0.2, cx - s * 0.2, cy - s,
                 cx + s, cy - s, cx + s, cy + s * 0.2, cx + s * 0.2, cy + s],
                fill=color, outline="", smooth=True)
            canvas.create_line(cx - s * 0.7, cy + s * 0.7, cx + s * 0.6,
                               cy - s * 0.6, fill=BG, width=2)
        elif kind == "doc":
            rounded_rect(canvas, cx - s * 0.75, cy - s, cx + s * 0.75, cy + s,
                         3, outline=color, fill="", width=2)
            for i, dy in enumerate((-0.35, 0.05, 0.45)):
                canvas.create_line(cx - s * 0.4, cy + s * dy,
                                   cx + s * (0.4 if i < 2 else 0.1),
                                   cy + s * dy, fill=color, width=2)
        elif kind == "gear":
            import math
            for i in range(8):
                ang = i * math.pi / 4
                canvas.create_line(cx + math.cos(ang) * s * 0.55,
                                   cy + math.sin(ang) * s * 0.55,
                                   cx + math.cos(ang) * s,
                                   cy + math.sin(ang) * s,
                                   fill=color, width=3, capstyle="round")
            canvas.create_oval(cx - s * 0.62, cy - s * 0.62, cx + s * 0.62,
                               cy + s * 0.62, outline=color, width=2)
            canvas.create_oval(cx - s * 0.22, cy - s * 0.22, cx + s * 0.22,
                               cy + s * 0.22, fill=color, outline="")
        elif kind == "cpu":
            rounded_rect(canvas, cx - s * 0.72, cy - s * 0.72, cx + s * 0.72,
                         cy + s * 0.72, 3, outline=color, fill="", width=2)
            rounded_rect(canvas, cx - s * 0.3, cy - s * 0.3, cx + s * 0.3,
                         cy + s * 0.3, 2, fill=color, outline="")
            for offset in (-0.45, 0, 0.45):
                canvas.create_line(cx + s * offset, cy - s,
                                   cx + s * offset, cy - s * 0.72,
                                   fill=color, width=2)
                canvas.create_line(cx + s * offset, cy + s * 0.72,
                                   cx + s * offset, cy + s,
                                   fill=color, width=2)
                canvas.create_line(cx - s, cy + s * offset,
                                   cx - s * 0.72, cy + s * offset,
                                   fill=color, width=2)
                canvas.create_line(cx + s * 0.72, cy + s * offset,
                                   cx + s, cy + s * offset,
                                   fill=color, width=2)
        elif kind == "search":
            canvas.create_oval(cx - s, cy - s, cx + s * 0.55, cy + s * 0.55,
                               outline=color, width=2)
            canvas.create_line(cx + s * 0.4, cy + s * 0.4, cx + s, cy + s,
                               fill=color, width=2, capstyle="round")
        elif kind == "play":
            canvas.create_polygon([cx - s * 0.6, cy - s, cx - s * 0.6, cy + s,
                                   cx + s, cy], fill=color, outline="")
        elif kind == "download":
            canvas.create_line(cx, cy - s, cx, cy + s * 0.45, fill=color,
                               width=3, capstyle="round")
            canvas.create_line(cx - s * 0.55, cy, cx, cy + s * 0.6,
                               cx + s * 0.55, cy, fill=color, width=3,
                               capstyle="round", joinstyle="round")
            canvas.create_line(cx - s, cy + s, cx + s, cy + s, fill=color,
                               width=3, capstyle="round")
        elif kind == "refresh":
            canvas.create_arc(cx - s, cy - s, cx + s, cy + s, start=40,
                              extent=290, style="arc", outline=color, width=2)
            canvas.create_polygon([cx + s * 0.55, cy - s * 1.05,
                                   cx + s * 1.1, cy - s * 0.35,
                                   cx + s * 0.25, cy - s * 0.3],
                                  fill=color, outline="")
        elif kind == "trash":
            rounded_rect(canvas, cx - s * 0.7, cy - s * 0.55, cx + s * 0.7,
                         cy + s, 2, outline=color, fill="", width=2)
            canvas.create_line(cx - s, cy - s * 0.55, cx + s, cy - s * 0.55,
                               fill=color, width=2, capstyle="round")
            canvas.create_line(cx - s * 0.35, cy - s, cx + s * 0.35, cy - s,
                               fill=color, width=2, capstyle="round")
            for dx in (-0.3, 0.3):
                canvas.create_line(cx + s * dx, cy - s * 0.2, cx + s * dx,
                                   cy + s * 0.65, fill=color, width=2)
        elif kind == "archive":
            rounded_rect(canvas, cx - s, cy - s * 0.85, cx + s, cy - s * 0.25,
                         2, outline=color, fill="", width=2)
            rounded_rect(canvas, cx - s * 0.85, cy - s * 0.25, cx + s * 0.85,
                         cy + s, 2, outline=color, fill="", width=2)
            canvas.create_line(cx - s * 0.3, cy + s * 0.35, cx + s * 0.3,
                               cy + s * 0.35, fill=color, width=2,
                               capstyle="round")
        elif kind == "folder":
            canvas.create_polygon(
                [cx - s, cy + s * 0.8, cx - s, cy - s * 0.55,
                 cx - s * 0.25, cy - s * 0.55, cx + s * 0.05, cy - s * 0.2,
                 cx + s, cy - s * 0.2, cx + s, cy + s * 0.8],
                outline=color, fill="", width=2, joinstyle="round")

    def pill(canvas, cx, cy, text, fg, bg, max_width=168):
        text = fit_text(text, ("Sans", 10, "bold"), max_width - 36)
        font = _font_cache[("Sans", 10, "bold")]
        width = min(max_width, max(100, font.measure(text) + 38))
        rounded_rect(canvas, cx - width / 2, cy - 14, cx + width / 2, cy + 14,
                     14, fill=bg, outline="")
        canvas.create_oval(cx - width / 2 + 12, cy - 4, cx - width / 2 + 20,
                           cy + 4, fill=fg, outline="")
        canvas.create_text(cx + 8, cy, text=text, fill=fg,
                           font=("Sans", 10, "bold"))

    def make_button(parent, text, command, bg=PANEL, fg=TEXT, width=260,
                    height=42, font_size=11, bold=False, outline=BORDER,
                    icon=None):
        text = tr(text)
        canvas = tk.Canvas(parent, width=width, height=height, bg=parent["bg"],
                           highlightthickness=0, cursor="hand2", takefocus=1)
        hover_bg = {ACCENT: ACCENT_HOVER, RED: RED_HOVER}.get(bg, CARD_HOVER)
        focused = {"on": False}

        def draw(fill):
            canvas.delete("all")
            rounded_rect(canvas, 2, 2, width - 2, height - 2, 11,
                         fill=fill,
                         outline="#9cc4ff" if focused["on"] else outline,
                         width=2 if focused["on"] else 1)
            font_spec = ("Sans", font_size, "bold" if bold else "normal")
            label = fit_text(text, font_spec, width - (52 if icon else 24))
            if icon:
                font = _font_cache[font_spec]
                text_w = font.measure(label)
                start_x = width / 2 - (text_w + 26) / 2
                draw_icon(canvas, icon, start_x + 8, height / 2, 16, fg)
                canvas.create_text(start_x + 26, height / 2, text=label,
                                   anchor="w", fill=fg, font=font_spec)
            else:
                canvas.create_text(width / 2, height / 2, text=label, fill=fg,
                                   font=font_spec)

        draw(bg)
        canvas.bind("<Enter>", lambda e: draw(hover_bg))
        canvas.bind("<Leave>", lambda e: draw(bg))
        canvas.bind("<Button-1>", lambda e: (canvas.focus_set(), command()))
        canvas.bind("<FocusIn>", lambda e: (focused.update(on=True), draw(bg)))
        canvas.bind("<FocusOut>", lambda e: (focused.update(on=False), draw(bg)))
        canvas.bind("<Return>", lambda e: command())
        canvas.bind("<space>", lambda e: command())
        return canvas

    # ---------- sidebar ---------- #
    sidebar = tk.Frame(root, bg=SIDEBAR, width=254)
    sidebar.pack(side="left", fill="y")
    sidebar.pack_propagate(False)
    tk.Frame(root, bg=BORDER, width=1).pack(side="left", fill="y")

    brand = tk.Frame(sidebar, bg=SIDEBAR)
    brand.pack(fill="x", padx=16, pady=(20, 22))
    logo = tk.Canvas(brand, width=50, height=50, bg=SIDEBAR, highlightthickness=0)
    logo.pack(side="left")
    rounded_rect(logo, 2, 2, 48, 48, 14, fill=ACCENT, outline="")
    rounded_rect(logo, 2, 25, 48, 48, 14, fill="#6a5cff", outline="")
    logo.create_text(25, 24, text=tr("↗"), fill="white", font=("Sans", 24, "bold"))
    brand_text = tk.Frame(brand, bg=SIDEBAR)
    brand_text.pack(side="left", padx=(11, 0))
    tk.Label(brand_text, text=tr("convert2native"), bg=SIDEBAR, fg=TEXT,
             font=("Sans", 14, "bold")).pack(anchor="w")
    tk.Label(brand_text, text=tr(".tar.gz · AppImage · Flatpak\nNative → paket terkelola"),
             bg=SIDEBAR, fg=MUTED, font=("Sans", 8), justify="left").pack(anchor="w")

    # Kategori sidebar berseksi: (seksi, [(key, ikon, label, warna), ...])
    nav_sections = [
        ("Perpustakaan", [
            ("all", "grid", "Semua Aplikasi", "#7db4ff"),
            ("installed", "check", "Terpasang", GREEN),
            ("not_installed", "clock", "Belum Terpasang", AMBER),
            ("updates", "refresh", "Pembaruan Tersedia", "#e5488c"),
            ("recent", "download", "Baru Ditambah", "#2bb3a3"),
            ("terminal", "play", "Aplikasi Terminal", "#b8c7de"),
        ]),
        ("Sumber", [
            ("appimage", "cube", "AppImage", "#b8c7de"),
            ("flatpak", "leaf", "Flatpak", GREEN),
            ("tar", "doc", "Tarball", "#b8c7de"),
            ("native", "archive", "Paket Native", "#e0a32e"),
        ]),
        ("Sistem", [
            ("system", "gear", "Aplikasi Sistem", "#b8c7de"),
            ("device", "cpu", "Perangkat & OS", "#7db4ff"),
        ]),
    ]
    nav_items = [item for _section, items in nav_sections for item in items]

    def nav_count(key):
        apps = state["apps"]
        if key == "all":
            return len(apps)
        if key == "installed":
            return sum(1 for a in apps if a.get("installed"))
        if key == "not_installed":
            return sum(1 for a in apps if not a.get("installed"))
        if key == "system":
            return len(state["system_apps"])
        if key == "device":
            return None
        if key == "native":
            return sum(1 for a in apps if a.get("kind") in NATIVE_KINDS)
        if key == "updates":
            return sum(1 for a in apps if app_has_update(a))
        if key == "recent":
            return sum(1 for a in apps if app_is_recent(a))
        if key == "terminal":
            return sum(1 for a in apps if a.get("terminal"))
        return sum(1 for a in apps if a.get("kind") == key)
    nav_canvases = {}

    def draw_nav(key):
        canvas = nav_canvases[key]
        _k, icon, label, icon_color = next(i for i in nav_items if i[0] == key)
        label = tr(label)
        selected = state["filter"] == key
        focused = root.focus_get() is canvas
        width = int(canvas["width"])
        canvas.delete("all")
        if selected or focused:
            rounded_rect(canvas, 2, 2, width - 2, 38, 11,
                         fill=ACCENT if selected else CARD,
                         outline="#9cc4ff" if focused else "", width=2)
        if state["compact"]:
            draw_icon(canvas, icon, width / 2, 20, 20,
                      "white" if selected else icon_color)
            return
        draw_icon(canvas, icon, 24, 20, 19,
                  "white" if selected else icon_color)
        count = nav_count(key)
        label_font = ("Sans", 10, "bold" if selected else "normal")
        canvas.create_text(48, 20,
                           text=fit_text(label, label_font, width - 84),
                           anchor="w", fill="white" if selected else TEXT,
                           font=label_font)
        if count is None:
            return
        badge = str(count)
        badge_w = max(26, len(badge) * 8 + 14)
        rounded_rect(canvas, width - badge_w - 10, 10, width - 10, 30, 10,
                     fill="#3d7fe0" if selected else PANEL, outline="")
        canvas.create_text(width - badge_w / 2 - 10, 20, text=badge,
                           fill="white" if selected else MUTED,
                           font=("Sans", 10, "bold"))

    def set_filter(key):
        state["filter"] = key
        state["selected"] = None
        for k in nav_canvases:
            draw_nav(k)
        render()

    nav_separators = []
    nav_section_labels = []
    for section, items in nav_sections:
        header = tk.Label(sidebar, text=tr(section).upper(), bg=SIDEBAR,
                          fg=FAINT, font=("Sans", 8, "bold"))
        header.pack(anchor="w", padx=22, pady=(12, 3))
        nav_section_labels.append(header)
        for key, _icon, _label, _color in items:
            canvas = tk.Canvas(sidebar, width=224, height=40, bg=SIDEBAR,
                               highlightthickness=0, cursor="hand2",
                               takefocus=1)
            canvas.pack(padx=14, pady=1, anchor="w")
            canvas.bind("<Button-1>",
                        lambda e, k=key, c=canvas: (c.focus_set(),
                                                    set_filter(k)))
            canvas.bind("<Return>", lambda e, k=key: set_filter(k))
            canvas.bind("<space>", lambda e, k=key: set_filter(k))
            canvas.bind("<FocusIn>", lambda e, k=key: draw_nav(k))
            canvas.bind("<FocusOut>", lambda e, k=key: draw_nav(k))
            nav_canvases[key] = canvas

    # dekorasi lingkaran + pill distro di bawah sidebar
    deco = tk.Canvas(sidebar, width=254, height=150, bg=SIDEBAR,
                     highlightthickness=0)
    deco.pack(side="bottom", fill="x")
    deco.create_oval(-70, 60, 110, 240, fill="#1a2a52", outline="")
    deco.create_oval(30, 95, 230, 275, fill="#14224a", outline="")
    rounded_rect(deco, 16, 104, 238, 140, 10, fill=PANEL, outline=BORDER)
    deco.create_text(34, 122, text=tr("ⓘ"), fill=MUTED, font=("Sans", 12))
    deco.create_text(52, 122, text=fit_text(f"Distro: {family_label}", ("Sans", 10, "bold"), 178), anchor="w",
                     fill=MUTED, font=("Sans", 10))
    deco.configure(cursor="hand2")
    deco.bind("<Button-1>", lambda e: set_filter("device")
              if e.y > 100 else None)

    # ---------- area utama ---------- #
    main = tk.Frame(root, bg=BG)
    main.pack(side="left", fill="both", expand=True)

    header = tk.Frame(main, bg=BG)
    header.pack(fill="x", padx=22, pady=(20, 14))
    title_box = tk.Frame(header, bg=BG)
    title_box.pack(side="left")
    title_row = tk.Frame(title_box, bg=BG)
    title_row.pack(anchor="w")
    grid_icon = tk.Canvas(title_row, width=30, height=30, bg=BG,
                          highlightthickness=0)
    grid_icon.pack(side="left", pady=(4, 0))
    for gx, gy in ((2, 2), (16, 2), (2, 16), (16, 16)):
        rounded_rect(grid_icon, gx, gy, gx + 12, gy + 12, 3,
                     fill="#7db4ff", outline="")
    title_var = tk.StringVar(value=tr("Semua Aplikasi"))
    tk.Label(title_row, textvariable=title_var, bg=BG, fg=TEXT,
             font=("Sans", 21, "bold")).pack(side="left", padx=(10, 0))
    subtitle_label = tk.Label(
        title_box, text=tr("Kelola aplikasi Anda dengan mudah dan cepat"),
        bg=BG, fg=MUTED, font=("Sans", 10))
    subtitle_label.pack(anchor="w", padx=(40, 0))

    add_btn = make_button(header, "+  Tambah Aplikasi",
                          lambda: open_add_dialog(), bg=ACCENT, fg="white",
                          width=196, height=46, bold=True, outline=ACCENT)
    add_btn.pack(side="right", pady=(6, 0))

    search_box = tk.Canvas(header, width=302, height=46, bg=BG,
                           highlightthickness=0)
    search_box.pack(side="right", padx=(0, 14), pady=(6, 0))
    def draw_search_box():
        search_w = state.get("search_w", 302)
        search_box.delete("bg")
        rounded_rect(search_box, 1, 1, search_w - 1, 45, 12, fill=PANEL,
                     outline="#9cc4ff" if root.focus_get() is search_entry
                     else BORDER, width=2 if root.focus_get() is search_entry
                     else 1, tags="bg")
        draw_icon(search_box, "search", 24, 23, 17, MUTED)
        if search_var.get() and search_var.get() != PLACEHOLDER:
            search_box.create_text(search_w - 18, 23, text=tr("×"), fill=MUTED,
                                   font=("Sans", 16, "bold"), tags="bg")

    search_entry = tk.Entry(search_box, textvariable=search_var, width=24,
                            bg=PANEL, fg=TEXT, insertbackground=TEXT,
                            relief="flat", font=("Sans", 11),
                            highlightthickness=0, bd=0)
    search_entry_window = search_box.create_window(
        44, 23, window=search_entry, anchor="w", width=228, height=34)
    search_box.bind("<Button-1>", lambda e: (
        clear_search() if e.x > state.get("search_w", 302) - 36
        and search_var.get() not in ("", PLACEHOLDER)
        else search_entry.focus_set()))

    def clear_search():
        search_var.set(PLACEHOLDER)
        search_entry.configure(fg=FAINT)
        draw_search_box()
        render()
    PLACEHOLDER = tr("Cari aplikasi...")
    search_var.set(PLACEHOLDER)
    search_entry.configure(fg=FAINT)

    def search_focus_in(_event):
        if search_var.get() == PLACEHOLDER:
            search_var.set("")
            search_entry.configure(fg=TEXT)
        draw_search_box()

    def search_focus_out(_event):
        if not search_var.get().strip():
            search_var.set(PLACEHOLDER)
            search_entry.configure(fg=FAINT)
        draw_search_box()

    search_entry.bind("<FocusIn>", search_focus_in)
    search_entry.bind("<FocusOut>", search_focus_out)
    search_entry.bind("<Escape>", lambda e: (clear_search(), root.focus_set()))
    root.bind_all("<Control-f>", lambda e: search_entry.focus_set())
    root.bind_all("<Control-F>", lambda e: search_entry.focus_set())

    content = tk.Frame(main, bg=BG)
    content.pack(fill="both", expand=True, padx=22)

    toolbar = tk.Frame(content, bg=BG)
    toolbar.pack(fill="x", pady=(0, 8))
    view_var = tk.StringVar(value=tr("Tampilan: Grid"))
    sort_var = tk.StringVar(value=tr("Sortir: Nama A–Z"))

    def toolbar_button(textvariable, command):
        btn = tk.Button(toolbar, textvariable=textvariable, command=command,
                        bg=PANEL, fg=TEXT, activebackground=CARD_HOVER,
                        activeforeground=TEXT, font=("Sans", 10), bd=0,
                        highlightbackground=BORDER, highlightthickness=1,
                        padx=14, pady=6, cursor="hand2")
        btn.pack(side="left", padx=(0, 8))
        return btn

    def toggle_view():
        state["view"] = "list" if state["view"] == "grid" else "grid"
        view_var.set(tr("Tampilan: Daftar" if state["view"] == "list"
                        else "Tampilan: Grid"))
        render()

    def cycle_sort():
        order = [("name", "Sortir: Nama A–Z"), ("newest", "Sortir: Terbaru"),
                 ("size", "Sortir: Ukuran")]
        index = [k for k, _ in order].index(state["sort"])
        state["sort"], label = order[(index + 1) % len(order)]
        sort_var.set(tr(label))
        render()

    toolbar_button(view_var, toggle_view)
    toolbar_button(sort_var, cycle_sort)

    canvas = tk.Canvas(content, bg=BG, highlightthickness=0)
    scrollbar = tk.Scrollbar(content, orient="vertical", command=canvas.yview,
                             bg=PANEL, troughcolor=BG, activebackground=BORDER,
                             highlightthickness=0, bd=0, width=10,
                             elementborderwidth=0)
    grid_frame = tk.Frame(canvas, bg=BG)
    grid_window = canvas.create_window((0, 0), window=grid_frame, anchor="nw")
    canvas.configure(yscrollcommand=scrollbar.set)
    canvas.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")
    def update_scrollregion(_event=None):
        bbox = canvas.bbox("all")
        if bbox:
            height = max(bbox[3], canvas.winfo_height())
            canvas.configure(scrollregion=(0, 0, bbox[2], height))
        if scrollable():
            if not scrollbar.winfo_ismapped():
                scrollbar.pack(side="right", fill="y")
        else:
            canvas.yview_moveto(0)
            scrollbar.pack_forget()

    grid_frame.bind("<Configure>", update_scrollregion)

    def on_canvas_configure(event):
        canvas.itemconfigure(grid_window, width=event.width)
        columns = max(2, event.width // 204)
        if columns != state["columns"]:
            state["columns"] = columns
            root.after_idle(render)

    canvas.bind("<Configure>", on_canvas_configure)

    def scrollable():
        region = canvas.cget("scrollregion")
        if not region:
            return False
        try:
            _x1, y1, _x2, y2 = (float(v) for v in str(region).split())
        except ValueError:
            return False
        return (y2 - y1) > canvas.winfo_height() + 4

    def on_wheel(delta):
        # Isi kosong / muat di layar: jangan gulir (tidak ada yang digeser,
        # posisi tetap terkunci di atas).
        if scrollable():
            canvas.yview_scroll(delta, "units")
        else:
            canvas.yview_moveto(0)

    canvas.bind_all("<Button-4>", lambda e: on_wheel(-1))
    canvas.bind_all("<Button-5>", lambda e: on_wheel(1))
    canvas.bind_all("<MouseWheel>",
                    lambda e: on_wheel(int(-e.delta / 120)))

    detail = tk.Frame(content, bg=PANEL, width=304,
                      highlightbackground=BORDER, highlightthickness=1)
    detail.pack_propagate(False)

    status_bar = tk.Frame(main, bg=SIDEBAR, height=38)
    status_bar.pack(fill="x", side="bottom")
    status_bar.pack_propagate(False)
    tk.Label(status_bar, text=tr("ⓘ"), bg=SIDEBAR, fg=MUTED,
             font=("Sans", 11)).pack(side="left", padx=(16, 6))
    tk.Label(status_bar, textvariable=status_var, bg=SIDEBAR, fg=MUTED,
             font=("Sans", 10)).pack(side="left")
    tk.Label(status_bar, text=tr("Siap digunakan"), bg=SIDEBAR, fg=MUTED,
             font=("Sans", 10)).pack(side="right", padx=(6, 18))
    ready_dot = tk.Canvas(status_bar, width=12, height=12, bg=SIDEBAR,
                          highlightthickness=0)
    ready_dot.pack(side="right", pady=13)
    ready_dot.create_oval(2, 2, 10, 10, fill=GREEN, outline="")

    def set_status(message):
        message = tr(message)
        root.after(0, lambda: status_var.set(message))

    # ---------- ikon & kartu ---------- #
    def load_icon_image(app, size=84):
        icon = app.get("icon") or ""
        if icon and Path(icon).is_file():
            if icon.endswith(".svg"):
                rendered = icon_dir() / f"{app['name']}-rendered.png"
                if not rendered.exists():
                    icon_dir().mkdir(parents=True, exist_ok=True)
                    _render_svg(Path(icon), rendered)
                icon = str(rendered) if rendered.exists() else ""
            if icon.endswith(".png"):
                try:
                    image = tk.PhotoImage(file=icon)
                    factor = max(1, (max(image.width(), image.height()) + size - 1) // size)
                    if factor > 1:
                        image = image.subsample(factor, factor)
                    state["images"].append(image)
                    return image
                except tk.TclError:
                    pass
        return None

    AVATAR_COLORS = ["#f2762e", "#2bb3a3", "#7c5cff", "#e5488c", "#3d9bdc",
                     "#57b84c", "#e0a32e"]

    def draw_avatar(canvas, cx, cy, radius, app):
        kind_colors = {"flatpak": "#f2762e", "tar": "#2bb3a3",
                       "appimage": "#3d9bdc"}
        # Aplikasi sistem: warna dari hash nama agar tidak seragam ungu
        color = kind_colors.get(app.get("kind")) or \
            AVATAR_COLORS[sum(app["name"].encode()) % len(AVATAR_COLORS)]
        canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                           fill=color, outline="")
        canvas.create_text(cx, cy + 2,
                           text=(app["display_name"][:1] or "?").upper(),
                           fill="white",
                           font=("Sans", int(radius * 0.95), "bold"))

    def visible_apps():
        key = state["filter"]
        source = state["system_apps"] if key == "system" else state["apps"]
        query = search_var.get().strip().lower()
        if query == PLACEHOLDER.lower():
            query = ""
        out = []
        for app in source:
            if key == "installed" and not app.get("installed"):
                continue
            if key == "not_installed" and app.get("installed"):
                continue
            if key == "native" and app.get("kind") not in NATIVE_KINDS:
                continue
            if key == "updates" and not app_has_update(app):
                continue
            if key == "recent" and not app_is_recent(app):
                continue
            if key == "terminal" and not app.get("terminal"):
                continue
            if key in KIND_LABEL and key != "system" and app.get("kind") != key:
                continue
            if query and query not in app["display_name"].lower() \
                    and query not in app["name"].lower():
                continue
            out.append(app)
        if state["sort"] == "newest":
            out.sort(key=lambda a: -(a.get("updated_at")
                                     or a.get("added_at") or 0))
        elif state["sort"] == "size":
            out.sort(key=lambda a: -(a.get("installed_size") or 0))
        else:
            out.sort(key=lambda a: a["display_name"].lower())
        return out

    def update_status_context(shown=None):
        titles = {k: tr(label) for k, _i, label, _c in nav_items}
        query = search_var.get().strip()
        if query and query != PLACEHOLDER:
            set_status(f"{shown} hasil untuk '{query}' · "
                       f"{titles.get(state['filter'], '')}")
        elif state["filter"] == "system":
            set_status(f"{len(state['system_apps'])} aplikasi GUI terpasang "
                       f"di sistem")
        else:
            set_status(f"{len(state['apps'])} aplikasi di perpustakaan · "
                       f"{sum(1 for a in state['apps'] if a.get('installed'))} "
                       f"terpasang")

    def render_device_page():
        info = device_info()
        settings = load_settings()
        set_status(f"{info['os_name']} · {info['arch']} · format "
                   f"{info['package_format']}")
        page = tk.Frame(grid_frame, bg=BG)
        page.pack(fill="both", expand=True, padx=6, pady=6)

        def info_card(title, rows):
            card = tk.Frame(page, bg=CARD, highlightbackground=BORDER,
                            highlightthickness=1)
            card.pack(fill="x", pady=(0, 14))
            tk.Label(card, text=title, bg=CARD, fg=TEXT,
                     font=("Sans", 14, "bold")).pack(anchor="w", padx=18,
                                                     pady=(14, 8))
            for label_text, value in rows:
                row_frame = tk.Frame(card, bg=CARD)
                row_frame.pack(fill="x", padx=18, pady=2)
                tk.Label(row_frame, text=label_text, bg=CARD, fg=MUTED,
                         font=("Sans", 11), width=24, anchor="w").pack(
                             side="left")
                tk.Label(row_frame, text=value, bg=CARD, fg=TEXT,
                         font=("Sans", 11), wraplength=520,
                         justify="left").pack(side="left")
            tk.Frame(card, bg=CARD, height=12).pack()
            return card

        ram_gib = info["ram_bytes"] / 1024 ** 3
        info_card("Perangkat & OS", [
            ("Perangkat", info["hostname"]),
            ("Sistem operasi", f"{info['os_name']} (kernel {info['kernel']})"),
            ("Keluarga distro",
             f"{info['package_format']} via {info['package_manager']}"),
            ("Arsitektur", f"{info['arch']} ({info['machine']})"),
            ("CPU", f"{info['cpu_model']} ({info['cpu_cores']} core)"),
            ("RAM", f"{ram_gib:.1f} GiB"),
            ("Desktop", f"{info['desktop']} ({info['session']})"),
            ("Python", info["python"]),
            ("Alat pendukung",
             ", ".join(f"{name} {'✓' if ok else '✗'}"
                       for name, ok in info["tools"].items())),
        ])
        format_labels = {"deb": ".deb", "rpm": ".rpm", "pkg": ".pkg.tar.zst"}
        info_card("Pengaturan convert otomatis", [
            ("Format hasil",
             ", ".join(format_labels.get(f, f) for f in settings["formats"])),
            ("Arsitektur paket", settings["arch"]),
            ("Maintainer", settings["maintainer"]),
            ("Folder hasil", settings["out_dir"]),
            ("Deteksi dependensi", "ya" if settings["auto_deps"] else "tidak"),
            ("Pasang setelah konversi",
             "ya" if settings["install_after"] else "tidak"),
            ("Disetup dari", settings.get("setup_os") or info["os_name"]),
        ])

        install_card = tk.Frame(page, bg=CARD, highlightbackground=BORDER,
                                highlightthickness=1)
        install_card.pack(fill="x", pady=(0, 14))
        tk.Label(install_card, text=tr("Pembaruan convert2native"),
                 bg=CARD, fg=TEXT, font=("Sans", 14, "bold")).pack(
                     anchor="w", padx=18, pady=(14, 6))
        tk.Label(install_card,
                 text=tr("Klik Cek Pembaruan; bila ada versi baru, tombol "
                         "Pasang Pembaruan muncul dan memasangnya langsung "
                         "dari sini (unduh + verifikasi SHA256 + pasang). "
                         "Perintah di bawah hanya cadangan untuk terminal:"),
                 bg=CARD, fg=MUTED, font=("Sans", 11), wraplength=640,
                 justify="left").pack(anchor="w", padx=18)
        command_box = tk.Label(install_card, text=self_install_command(),
                               bg=BG, fg=GREEN, font=("Monospace", 11),
                               padx=14, pady=10, anchor="w")
        command_box.pack(fill="x", padx=18, pady=10)
        tk.Label(install_card,
                 text=f"Copot: {self_uninstall_command(info['family'])}",
                 bg=CARD, fg=MUTED, font=("Monospace", 10)).pack(
                     anchor="w", padx=18, pady=(0, 8))
        buttons = tk.Frame(install_card, bg=CARD)
        buttons.pack(anchor="w", padx=18, pady=(0, 16))

        def copy_install_command():
            root.clipboard_clear()
            root.clipboard_append(self_install_command())
            set_status("Perintah install disalin ke clipboard.")

        def reapply_auto():
            apply_auto_settings()
            set_status("Pengaturan convert disetup ulang dari perangkat ini.")
            render()

        make_button(buttons, "Salin Perintah Install", copy_install_command,
                    bg=ACCENT, fg="white", width=240, height=42, bold=True,
                    outline=ACCENT, icon="doc").pack(side="left", padx=(0, 10))
        make_button(buttons, "Setup Ulang Otomatis", reapply_auto,
                    width=240, height=42, icon="refresh").pack(side="left")

        update_state = {"latest": None, "busy": False}
        install_update_btn = make_button(
            buttons, "Pasang Pembaruan", lambda: do_self_update(),
            bg=GREEN, fg="white", width=220, height=42, bold=True,
            outline=GREEN, icon="download")

        def do_self_update():
            if update_state["busy"]:
                return
            latest = update_state["latest"]
            if not ask_confirm(
                    "Pasang pembaruan?",
                    f"convert2native {APP_VERSION} akan diperbarui ke "
                    f"{latest}. Paket diunduh dari GitHub Release, checksum "
                    "SHA256 diverifikasi, lalu dipasang lewat package "
                    "manager distro (mungkin meminta kata sandi admin). "
                    "Aplikasi perlu dijalankan ulang sesudahnya.",
                    "Ya, pasang"):
                return
            update_state["busy"] = True
            set_status(f"Mengunduh pembaruan {latest}…")

            def work():
                try:
                    result = self_update(
                        log=lambda m: root.after(0, lambda: set_status(m)))
                except Exception as exc:
                    message = str(exc)
                    root.after(0, lambda: (
                        set_status(f"Pembaruan gagal: {message}"),
                        show_message("Pembaruan gagal", message)))
                    return
                finally:
                    update_state["busy"] = False
                if result["installed"]:
                    def done():
                        set_status(
                            f"convert2native {result['latest']} terpasang.")
                        if ask_confirm(
                                "Pembaruan terpasang",
                                f"convert2native {result['latest']} sudah "
                                "terpasang. Jalankan ulang aplikasi sekarang "
                                "untuk memakai versi baru?",
                                "Jalankan ulang"):
                            restart_app()
                    root.after(0, done)

            threading.Thread(target=work, daemon=True).start()

        def restart_app():
            exe = shutil.which("convert2native") or sys.argv[0]
            try:
                os.execv(exe, [exe])
            except OSError:
                os.execv(sys.executable,
                         [sys.executable, os.path.abspath(sys.argv[0])])

        def do_update_check():
            set_status("Memeriksa pembaruan di GitHub…")

            def work():
                result = check_update()

                def show():
                    if result["error"]:
                        set_status("Gagal memeriksa pembaruan: "
                                   f"{result['error']}")
                    elif result["update"]:
                        update_state["latest"] = result["latest"]
                        set_status(
                            f"Pembaruan tersedia: {result['current']} → "
                            f"{result['latest']} — klik Pasang Pembaruan.")
                        install_update_btn.pack(side="left", padx=(10, 0))
                    else:
                        set_status(
                            f"convert2native {result['current']} — rilis "
                            f"terbaru {result['latest']}, tidak ada "
                            "pembaruan.")

                root.after(0, show)

            threading.Thread(target=work, daemon=True).start()

        make_button(buttons, "Cek Pembaruan", do_update_check,
                    width=200, height=42, icon="refresh").pack(
                        side="left", padx=(10, 0))

        appearance_card = tk.Frame(page, bg=CARD, highlightbackground=BORDER,
                                   highlightthickness=1)
        appearance_card.pack(fill="x", pady=(0, 14))
        tk.Label(appearance_card, text=tr("Tampilan & Bahasa"),
                 bg=CARD, fg=TEXT, font=("Sans", 14, "bold")).pack(
                     anchor="w", padx=18, pady=(14, 6))
        tk.Label(appearance_card,
                 text=tr("Bahasa antarmuka dan tema warna. Perubahan "
                         "berlaku setelah aplikasi dijalankan ulang."),
                 bg=CARD, fg=MUTED, font=("Sans", 11), wraplength=640,
                 justify="left").pack(anchor="w", padx=18)
        appearance_buttons = tk.Frame(appearance_card, bg=CARD)
        appearance_buttons.pack(anchor="w", padx=18, pady=(10, 16))

        def apply_appearance(language=None, theme=None):
            settings = load_settings()
            if language:
                settings["language"] = language
            if theme:
                settings["theme"] = theme
            settings["onboarded"] = True
            save_settings(settings)
            if ask_confirm(
                    "Jalankan ulang?",
                    "Pengaturan tersimpan. Jalankan ulang aplikasi "
                    "sekarang untuk menerapkannya?",
                    "Jalankan ulang"):
                exe = shutil.which("convert2native") or sys.argv[0]
                try:
                    os.execv(exe, [exe])
                except OSError:
                    os.execv(sys.executable,
                             [sys.executable, os.path.abspath(sys.argv[0])])

        current_lang = ui_settings.get("language", "id")
        current_theme = ui_settings.get("theme", "navy")
        for label, lang in (("Bahasa Indonesia", "id"), ("English", "en")):
            make_button(appearance_buttons, label,
                        lambda lang=lang: apply_appearance(language=lang),
                        bg=ACCENT if current_lang == lang else PANEL,
                        fg="white" if current_lang == lang else TEXT,
                        outline=ACCENT if current_lang == lang else BORDER,
                        width=190, height=42,
                        bold=current_lang == lang).pack(
                            side="left", padx=(0, 10))
        for label, theme in (("Navy", "navy"), ("Dark Grey", "darkgrey")):
            make_button(appearance_buttons, label,
                        lambda theme=theme: apply_appearance(theme=theme),
                        bg=ACCENT if current_theme == theme else PANEL,
                        fg="white" if current_theme == theme else TEXT,
                        outline=ACCENT if current_theme == theme else BORDER,
                        width=150, height=42,
                        bold=current_theme == theme).pack(
                            side="left", padx=(0, 10))

    def render():
        canvas.yview_moveto(0)
        titles = {k: tr(label) for k, _i, label, _c in nav_items}
        title_var.set(titles.get(state["filter"], tr("Aplikasi")))
        for child in grid_frame.winfo_children():
            child.destroy()
        state["images"] = []
        state["card_canvases"] = []
        for k in nav_canvases:
            draw_nav(k)
        draw_search_box()
        if state["filter"] == "device":
            render_device_page()
            render_detail()
            return
        apps = visible_apps()
        update_status_context(len(apps))
        if not apps:
            empty = tk.Frame(grid_frame, bg=BG)
            empty.pack(fill="both", expand=True, pady=80)
            query = search_var.get().strip()
            if query and query != PLACEHOLDER:
                text = f"Tidak ada hasil untuk '{query}'.\nCoba kata kunci lain atau hapus pencarian (Esc)."
            elif state["filter"] == "system":
                text = "Tidak ada aplikasi GUI terdeteksi di sistem."
            elif state["apps"]:
                text = "Tidak ada aplikasi pada saringan ini."
            else:
                text = ("Perpustakaan masih kosong.\n\n"
                        "1  Pilih berkas .tar.gz, .AppImage, .flatpak, atau paket native\n"
                        "2  convert2native mengemasnya jadi paket native\n"
                        "3  Pasang, jalankan, copot, dan perbarui dari sini")
            tk.Label(empty, text=tr(text), bg=BG, fg=MUTED, font=("Sans", 12),
                     justify="center").pack()
            if not state["apps"]:
                make_button(empty, "+  Tambah Aplikasi",
                            lambda: open_add_dialog(), bg=ACCENT, fg="white",
                            width=210, height=46, bold=True,
                            outline=ACCENT).pack(pady=20)
            render_detail()
            return
        if state["view"] == "list":
            for app in apps:
                selected = state["selected"] is app
                row_frame = tk.Frame(
                    grid_frame, bg=CARD_HOVER if selected else CARD,
                    highlightbackground=ACCENT if selected else BORDER,
                    highlightthickness=1, cursor="hand2")
                row_frame.pack(fill="x", padx=6, pady=3)
                icon_canvas = tk.Canvas(row_frame, width=44, height=44,
                                        bg=row_frame["bg"],
                                        highlightthickness=0)
                icon_canvas.pack(side="left", padx=8, pady=4)
                image = load_icon_image(app, 40)
                if image is not None:
                    icon_canvas.create_image(22, 22, image=image)
                else:
                    draw_avatar(icon_canvas, 22, 22, 20, app)
                name_label = tk.Label(
                    row_frame, text=app["display_name"], bg=row_frame["bg"],
                    fg=TEXT, font=("Sans", 12, "bold"), anchor="w")
                name_label.pack(side="left", padx=(2, 10))
                version = app.get("version") or ""
                kind = KIND_LABEL.get(app.get("kind"), "")
                meta_label = tk.Label(
                    row_frame, text=f"{version} · {kind}".strip(" ·"),
                    bg=row_frame["bg"], fg=MUTED, font=("Sans", 10))
                meta_label.pack(side="left")
                if app.get("kind") == "system":
                    status_text, status_color = "Sistem", "#7db4ff"
                elif app.get("installed"):
                    status_text = ("Terpasang " +
                                   (app.get("installed_version") or "")).strip()
                    status_color = GREEN
                else:
                    status_text, status_color = "Belum terpasang", AMBER
                status_label = tk.Label(
                    row_frame, text=status_text, bg=row_frame["bg"],
                    fg=status_color, font=("Sans", 10, "bold"))
                status_label.pack(side="right", padx=14)
                for widget in (row_frame, icon_canvas, name_label, meta_label,
                               status_label):
                    widget.bind("<Button-1>",
                                lambda e, target=app: select_app(target))
                    widget.bind("<Double-Button-1>",
                                lambda e, target=app: do_launch(target)
                                if target.get("installed") else None)
            render_detail()
            return
        columns = state["columns"] or 3
        card_w, card_h = 190, 224
        for index, app in enumerate(apps):
            row, col = divmod(index, columns)
            selected = state["selected"] is app
            card = tk.Canvas(grid_frame, width=card_w, height=card_h, bg=BG,
                             highlightthickness=0, cursor="hand2", takefocus=1)
            card.grid(row=row, column=col, padx=7, pady=7, sticky="nw")
            state["card_canvases"].append(card)

            def draw_card_border(c=card, is_selected=selected):
                c.delete("border")
                focused = root.focus_get() is c
                rounded_rect(c, 2, 2, card_w - 2, card_h - 2, 16, fill="",
                             outline="#9cc4ff" if focused else
                             (ACCENT if is_selected else BORDER),
                             width=3 if (focused or is_selected) else 1,
                             tags="border")

            rounded_rect(card, 2, 2, card_w - 2, card_h - 2, 16,
                         fill=CARD_HOVER if selected else CARD, outline="")
            draw_card_border()
            card.bind("<FocusIn>", lambda e, d=draw_card_border: d())
            card.bind("<FocusOut>", lambda e, d=draw_card_border: d())
            if selected:
                card.create_oval(card_w - 38, 14, card_w - 14, 38,
                                 fill=ACCENT, outline="")
                card.create_text(card_w - 26, 26, text=tr("✓"), fill="white",
                                 font=("Sans", 13, "bold"))
            else:
                card.create_text(card_w - 24, 26, text=tr("⋮"), fill=FAINT,
                                 font=("Sans", 15, "bold"))
            image = load_icon_image(app, 82)
            if image is not None:
                card.create_image(card_w / 2, 76, image=image)
            else:
                draw_avatar(card, card_w / 2, 76, 42, app)
            card.create_text(
                card_w / 2, 142,
                text=fit_text(app["display_name"], ("Sans", 13, "bold"),
                              card_w - 24),
                fill=TEXT, font=("Sans", 13, "bold"))
            version = app.get("version") or ""
            kind = KIND_LABEL.get(app.get("kind"), "")
            card.create_text(card_w / 2, 166,
                             text=f"{version} · {kind}".strip(" ·"),
                             fill=MUTED, font=("Sans", 10))
            if app.get("kind") == "system":
                category = (app.get("categories") or ["Sistem"])[0]
                pill(card, card_w / 2, 196, category, "#7db4ff", PANEL)
            elif app.get("installed"):
                label = f"Terpasang {app.get('installed_version') or ''}".strip()
                pill(card, card_w / 2, 196, label, GREEN, GREEN_BG)
            else:
                pill(card, card_w / 2, 196, "Belum terpasang", AMBER, AMBER_BG)
            def card_click(event, target=app, c=card):
                c.focus_set()
                if event.x > card_w - 48 and event.y < 48:
                    select_app(target)
                    root.after_idle(lambda: show_card_menu(target, c))
                else:
                    select_app(target)

            card.bind("<Button-1>", card_click)
            card.bind("<Button-3>",
                      lambda e, target=app, c=card: show_card_menu(target, c))
            card.bind("<Return>", lambda e, target=app: select_app(target))
            card.bind("<space>", lambda e, target=app: select_app(target))
            card.bind("<Double-Button-1>",
                      lambda e, target=app: do_launch(target)
                      if target.get("installed") else None)
            for keysym, delta in (("<Left>", -1), ("<Right>", 1),
                                  ("<Up>", -columns), ("<Down>", columns)):
                card.bind(keysym, lambda e, i=index, d=delta:
                          focus_card(i + d))
        render_detail()

    def focus_card(index):
        cards = state["card_canvases"]
        if 0 <= index < len(cards):
            cards[index].focus_set()
            apps = visible_apps()
            if index < len(apps):
                state["selected"] = apps[index]
                render()
                root.after_idle(lambda: state["card_canvases"][index].focus_set()
                                if index < len(state["card_canvases"]) else None)

    def show_card_menu(app, card):
        menu = tk.Menu(root, tearoff=0, bg=PANEL, fg=TEXT,
                       activebackground=ACCENT, activeforeground="white",
                       font=("Sans", 11), bd=0)
        if app.get("installed"):
            menu.add_command(label="Jalankan", command=lambda: do_launch(app))
        if app.get("kind") != "system":
            menu.add_command(
                label="Perbarui / Pasang Ulang" if app.get("installed")
                else "Pasang ke Sistem",
                command=lambda: do_install(app))
            if app.get("installed"):
                menu.add_command(label="Copot dari Sistem",
                                 command=lambda: do_uninstall(app))
            menu.add_separator()
            menu.add_command(label="Perbarui dari Berkas Baru…",
                             command=lambda: open_add_dialog(update_of=app))
            menu.add_command(label="Buka Folder Paket",
                             command=lambda: open_package_folder(app))
            menu.add_command(label="Hapus dari Perpustakaan",
                             command=lambda: do_remove_from_library(app))
        x = card.winfo_rootx() + int(card["width"]) - 10
        y = card.winfo_rooty() + 44
        menu.tk_popup(x, y)

    def select_app(app):
        state["selected"] = app
        render()

    # ---------- panel detail ---------- #
    def render_detail():
        for child in detail.winfo_children():
            child.destroy()
        app = state["selected"]
        if app is None:
            detail.pack_forget()
            return
        detail.pack(side="right", fill="y", padx=(14, 0), pady=(0, 14))
        pad = {"padx": 18}

        # Aksi menempel di bawah (selalu terjangkau), info di atas bisa digulir
        actions_frame = tk.Frame(detail, bg=PANEL)
        actions_frame.pack(side="bottom", fill="x", pady=(6, 12))
        tk.Frame(detail, bg=BORDER, height=1).pack(side="bottom", fill="x",
                                                   padx=18)
        detail_canvas = tk.Canvas(detail, bg=PANEL, highlightthickness=0,
                                  width=290)
        detail_scroll = tk.Scrollbar(detail, orient="vertical",
                                     command=detail_canvas.yview, bg=PANEL,
                                     troughcolor=PANEL,
                                     activebackground=BORDER,
                                     highlightthickness=0, bd=0, width=10,
                                     elementborderwidth=0)
        detail_canvas.configure(yscrollcommand=detail_scroll.set)
        detail_canvas.pack(side="left", fill="both", expand=True)
        detail_scroll.pack(side="right", fill="y")
        inner = tk.Frame(detail_canvas, bg=PANEL, width=284)
        inner_window = detail_canvas.create_window((0, 0), window=inner,
                                                   anchor="nw")
        inner.bind("<Configure>", lambda e: detail_canvas.configure(
            scrollregion=detail_canvas.bbox("all")))
        detail_canvas.bind("<Configure>", lambda e: detail_canvas.itemconfigure(
            inner_window, width=e.width))
        detail_canvas.bind("<Button-4>",
                           lambda e: detail_canvas.yview_scroll(-1, "units"))
        detail_canvas.bind("<Button-5>",
                           lambda e: detail_canvas.yview_scroll(1, "units"))

        title_font = tkfont.Font(family="Sans", size=18, weight="bold")
        display_name = soft_wrap_name(app["display_name"])
        title_lines = [display_name]
        if title_font.measure(display_name) > 262:
            words = display_name.split()
            if len(words) > 1:
                first = ""
                for word in words:
                    if title_font.measure((first + " " + word).strip()) <= 262:
                        first = (first + " " + word).strip()
                    else:
                        break
                rest = display_name[len(first):].strip()
                title_lines = [first, fit_text(rest, ("Sans", 18, "bold"), 262)]
            else:
                half = len(display_name) // 2
                title_lines = [display_name[:half], display_name[half:]]
        hero_height = 158 + (40 if len(title_lines) > 1 else 0)
        hero = tk.Canvas(inner, width=284, height=hero_height, bg=PANEL,
                         highlightthickness=0)
        hero.pack(fill="x")
        hero.create_oval(110, -130, 420, 130, fill="#1b2c52", outline="")
        hero.create_oval(-160, 40, 90, 290, fill="#16264a", outline="")
        image = load_icon_image(app, 104)
        if image is not None:
            hero.create_image(142, 64, image=image)
        else:
            draw_avatar(hero, 142, 64, 46, app)
        hero.create_text(142, 112 + 14 * len(title_lines),
                         text="\n".join(title_lines),
                         fill=TEXT, font=("Sans", 18, "bold"),
                         justify="center")
        # tombol tutup panel
        hero.create_oval(250, 10, 276, 36, fill=PANEL, outline=BORDER)
        hero.create_text(263, 23, text=tr("×"), fill=MUTED,
                         font=("Sans", 15, "bold"))
        hero.bind("<Button-1>", lambda e: close_detail()
                  if e.x > 244 and e.y < 42 else None)
        version = app.get("version") or ""
        kind = KIND_LABEL.get(app.get("kind"), "")
        hero.create_text(142, hero_height - 8,
                         text=f"{version} · {kind}".strip(" ·"),
                         fill=MUTED, font=("Sans", 11))

        if app.get("description"):
            desc = tk.Frame(inner, bg=PANEL)
            desc.pack(fill="x", pady=(10, 2), **pad)
            desc_icon = tk.Canvas(desc, width=20, height=20, bg=PANEL,
                                  highlightthickness=0)
            desc_icon.pack(side="left", padx=(0, 8), pady=2)
            draw_icon(desc_icon, "cube", 10, 10, 17, "#7db4ff")
            tk.Label(desc, text=app["description"], bg=PANEL, fg=TEXT,
                     font=("Sans", 11), wraplength=230,
                     justify="left").pack(side="left")
        tk.Frame(inner, bg=BORDER, height=1).pack(fill="x", padx=18, pady=8)

        info_rows = []
        if app.get("kind") == "system":
            info_rows.append(("check", GREEN,
                              "Aplikasi sistem — dicopot lewat package manager distro"))
        else:
            if app.get("installed"):
                info_rows.append(("check", GREEN,
                                  f"Status: terpasang "
                                  f"({app.get('installed_version') or app.get('version')})"))
            else:
                info_rows.append(("clock", AMBER, "Status: belum terpasang"))
            if app.get("installed_size"):
                size = app["installed_size"]
                human = (f"{size / 1024 / 1024:.1f} MiB" if size >= 1024 * 1024
                         else f"{max(1, size // 1024)} KiB")
                info_rows.append(("archive", MUTED, f"Ukuran terpasang: {human}"))
            if app.get("source"):
                info_rows.append(("doc", MUTED,
                                  "Sumber: " + fit_text(
                                      Path(app["source"]).name,
                                      ("Sans", 10), 196, middle=True)))
            packages = app.get("packages") or {}
            if packages:
                labels = {"deb": ".deb", "rpm": ".rpm", "pkg": ".pkg.tar.zst"}
                info_rows.append(("cube", MUTED, "Paket: " + ", ".join(
                    labels.get(fmt, fmt) for fmt in sorted(packages))))
        for icon, color, text in info_rows:
            row_frame = tk.Frame(inner, bg=PANEL)
            row_frame.pack(fill="x", pady=2, **pad)
            icon_canvas = tk.Canvas(row_frame, width=20, height=20, bg=PANEL,
                                    highlightthickness=0)
            icon_canvas.pack(side="left", pady=1)
            draw_icon(icon_canvas, icon, 10, 10, 16, color)
            tk.Label(row_frame, text=text, bg=PANEL, fg=TEXT,
                     font=("Sans", 10), wraplength=226,
                     justify="left").pack(side="left", padx=(6, 0))
        tk.Frame(inner, bg=PANEL, height=12).pack()

        def action(text, command, bg=PANEL, fg=TEXT, bold=False,
                   outline=BORDER, icon=None):
            make_button(actions_frame, text, command, bg=bg, fg=fg, width=266,
                        height=38, bold=bold, outline=outline,
                        icon=icon).pack(pady=3, **pad)

        if app.get("installed"):
            action("Jalankan", lambda: do_launch(app), bg=ACCENT, fg="white",
                   bold=True, outline=ACCENT, icon="play")
        if app.get("kind") != "system":
            if app.get("installed"):
                action("Perbarui / Pasang Ulang", lambda: do_install(app),
                       icon="refresh")
                action("Copot dari Sistem", lambda: do_uninstall(app),
                       bg=RED, fg="white", bold=True, outline=RED,
                       icon="trash")
            else:
                action("Pasang ke Sistem", lambda: do_install(app),
                       bg=ACCENT, fg="white", bold=True, outline=ACCENT,
                       icon="download")
            action("Perbarui dari Berkas Baru…",
                   lambda: open_add_dialog(update_of=app), icon="doc")
            action("Buka Folder Paket", lambda: open_package_folder(app),
                   icon="folder")
            action("Hapus dari Perpustakaan",
                   lambda: do_remove_from_library(app), icon="archive")

    def close_detail():
        state["selected"] = None
        render()

    # ---------- aksi ---------- #
    def run_async(label, work, after=None):
        if state["busy"]:
            return
        state["busy"] = True
        set_status(label)

        def runner():
            try:
                work()
                if after:
                    root.after(0, after)
            except ConvertError as exc:
                message = str(exc)
                root.after(0, lambda: show_message("Gagal", message))
                set_status(f"Gagal: {exc}")
            finally:
                state["busy"] = False

        threading.Thread(target=runner, daemon=True).start()

    def refresh(select_name=None):
        def work():
            apps = refresh_installed(load_registry())
            system = scan_system_apps()

            def apply():
                state["apps"] = apps
                state["system_apps"] = system
                wanted = select_name or os.environ.get("CONVERT2NATIVE_SELECT")
                if wanted:
                    state["selected"] = next(
                        (a for a in apps + system if a["name"] == wanted), None)
                elif state["selected"] is not None:
                    name = state["selected"]["name"]
                    pool = system if state["filter"] == "system" else apps
                    state["selected"] = next(
                        (a for a in pool if a["name"] == name), None)
                render()

            root.after(0, apply)

        threading.Thread(target=work, daemon=True).start()

    # ---------- dialog kustom berbahasa Indonesia ---------- #
    def ask_confirm(title, message, confirm_label, destructive=False):
        """Konfirmasi kustom; fokus default Batal untuk aksi berkonsekuensi."""
        title, message = tr(title), tr(message)
        dialog = tk.Toplevel(root)
        dialog.title(title)
        dialog.configure(bg=BG)
        dialog.transient(root)
        dialog.resizable(False, False)
        result = {"ok": False}
        tk.Label(dialog, text=title, bg=BG, fg=TEXT,
                 font=("Sans", 14, "bold")).pack(anchor="w", padx=20,
                                                 pady=(18, 6))
        tk.Label(dialog, text=message, bg=BG, fg=MUTED, font=("Sans", 11),
                 wraplength=400, justify="left").pack(anchor="w", padx=20)
        buttons = tk.Frame(dialog, bg=BG)
        buttons.pack(fill="x", padx=20, pady=18)

        def finish(ok):
            result["ok"] = ok
            dialog.destroy()

        cancel_btn = make_button(buttons, "Batal", lambda: finish(False),
                                 width=130, height=42)
        cancel_btn.pack(side="right", padx=(10, 0))
        confirm_btn = make_button(
            buttons, confirm_label, lambda: finish(True),
            bg=RED if destructive else ACCENT, fg="white", width=170,
            height=42, bold=True, outline=RED if destructive else ACCENT)
        confirm_btn.pack(side="right")
        dialog.bind("<Escape>", lambda e: finish(False))
        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        dialog.update_idletasks()
        x = root.winfo_rootx() + (root.winfo_width() - dialog.winfo_width()) // 2
        y = root.winfo_rooty() + (root.winfo_height() - dialog.winfo_height()) // 2
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
        dialog.grab_set()
        (cancel_btn if destructive else confirm_btn).focus_set()
        root.wait_window(dialog)
        return result["ok"]

    def show_message(title, message, parent=None):
        dialog = tk.Toplevel(parent or root)
        dialog.title(title)
        dialog.configure(bg=BG)
        dialog.transient(parent or root)
        dialog.resizable(False, False)
        tk.Label(dialog, text=title, bg=BG, fg=TEXT,
                 font=("Sans", 14, "bold")).pack(anchor="w", padx=20,
                                                 pady=(18, 6))
        tk.Label(dialog, text=message, bg=BG, fg=MUTED, font=("Sans", 11),
                 wraplength=420, justify="left").pack(anchor="w", padx=20)
        ok_btn = make_button(dialog, "Mengerti", dialog.destroy, bg=ACCENT,
                             fg="white", width=150, height=42, bold=True,
                             outline=ACCENT)
        ok_btn.pack(anchor="e", padx=20, pady=18)
        dialog.bind("<Escape>", lambda e: dialog.destroy())
        dialog.grab_set()
        ok_btn.focus_set()
        (parent or root).wait_window(dialog)

    def do_launch(app):
        try:
            launch_app(app)
            set_status(f"Menjalankan {app['display_name']} …")
        except ConvertError as exc:
            show_message("Gagal menjalankan", str(exc))

    def do_install(app):
        if not ask_confirm(
                "Pasang aplikasi",
                f"Pasang {app['display_name']} {app.get('version', '')} ke sistem?\n"
                "Kamu akan diminta kata sandi administrator.",
                "Ya, pasang", destructive=True):
            return
        run_async(f"Memasang {app['display_name']} …",
                  lambda: install_app(app, log=set_status),
                  after=lambda: refresh(app["name"]))

    def do_uninstall(app):
        if not ask_confirm(
                "Copot aplikasi",
                f"Copot {app['display_name']} dari sistem?\n"
                "Aplikasinya tetap ada di perpustakaan dan bisa dipasang lagi.",
                "Ya, copot", destructive=True):
            return
        run_async(f"Mencopot {app['display_name']} …",
                  lambda: uninstall_app(app, log=set_status),
                  after=lambda: refresh(app["name"]))

    def do_remove_from_library(app):
        if not ask_confirm(
                "Hapus dari perpustakaan",
                f"Hapus {app['display_name']} dari perpustakaan convert2native?\n"
                "Ini tidak mencopotnya dari sistem dan tidak menghapus berkas paketnya.",
                "Ya, hapus", destructive=True):
            return
        remove_from_library(app["name"])
        state["selected"] = None
        refresh()

    def open_package_folder(app):
        folder = None
        for path in (app.get("packages") or {}).values():
            if Path(path).exists():
                folder = str(Path(path).parent)
                break
        if not folder:
            show_message("Folder tidak ditemukan",
                         "Berkas paketnya tidak ditemukan lagi.")
            return
        opener = shutil.which("xdg-open")
        if opener:
            subprocess.Popen([opener, folder], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)

    # ---------- dialog tambah / perbarui ---------- #
    def _gui_config():
        try:
            return json.loads((data_dir() / "gui.json").read_text())
        except (OSError, ValueError):
            return {}

    def _save_gui_config(config):
        try:
            data_dir().mkdir(parents=True, exist_ok=True)
            (data_dir() / "gui.json").write_text(json.dumps(config))
        except OSError:
            pass

    def pick_file_dialog(parent, title):
        """File chooser GTK (zenity) bila ada; mulai di Downloads/terakhir."""
        config = _gui_config()
        start_dir = config.get("last_dir") or str(Path.home() / "Downloads")
        if not Path(start_dir).is_dir():
            start_dir = str(Path.home())
        zenity = shutil.which("zenity")
        if zenity:
            # Dialog Tambah bersifat modal (grab_set) dan transient di atas
            # jendela utama; tanpa melepas grab, jendela zenity (proses
            # eksternal) muncul DI BELAKANG aplikasi dan tidak bisa diklik.
            # Lepas grab + turunkan jendela kita, zenity --modal naik ke
            # depan, lalu pulihkan dialog setelah selesai.
            try:
                parent.grab_release()
            except Exception:
                pass
            try:
                root.lower()
                parent.lower()
            except Exception:
                pass
            parent.update_idletasks()
            try:
                proc = subprocess.run(
                    [zenity, "--file-selection", "--modal",
                     f"--title={title}",
                     f"--filename={start_dir}/",
                     "--file-filter=Paket aplikasi | *.tar.gz *.tgz *.tar.xz "
                     "*.AppImage *.flatpak *.deb *.rpm *.pkg.tar.zst",
                     "--file-filter=Semua berkas | *"],
                    capture_output=True, text=True)
            finally:
                try:
                    parent.deiconify()
                    parent.lift()
                    parent.focus_force()
                    parent.grab_set()
                except Exception:
                    pass
            path = proc.stdout.strip()
            if proc.returncode == 0 and path:
                config["last_dir"] = str(Path(path).parent)
                _save_gui_config(config)
                return path
            return ""
        path = filedialog.askopenfilename(
            parent=parent, title=title, initialdir=start_dir,
            filetypes=[("Paket aplikasi",
                        "*.tar.gz *.tgz *.tar.xz *.AppImage *.flatpak *.deb *.rpm *.pkg.tar.zst"),
                       ("Semua berkas", "*.*")])
        if path:
            config["last_dir"] = str(Path(path).parent)
            _save_gui_config(config)
        return path or ""

    def open_add_dialog(update_of=None, source_path=None):
        dialog = tk.Toplevel(root)
        dialog.title(tr("Perbarui aplikasi" if update_of else "Tambah aplikasi"))
        height = min(740, root.winfo_screenheight() - 90)
        dialog.geometry(f"700x{height}")
        dialog.minsize(640, 560)
        dialog.configure(bg=BG)
        dialog.transient(root)

        vars_ = {key: tk.StringVar() for key in
                 ("source", "name", "display_name", "version", "release", "arch",
                  "maintainer", "description", "homepage", "license", "out",
                  "depends_deb", "depends_rpm", "depends_pkg")}
        settings = load_settings()
        vars_["release"].set("1")
        vars_["arch"].set(settings.get("arch") or "x86_64")
        vars_["license"].set("custom")
        vars_["maintainer"].set(settings.get("maintainer", ""))
        vars_["out"].set(settings.get("out_dir") or
                         str(Path.home() / "convert2native-hasil"))
        # Default dari setup otomatis perangkat (format distro tuan rumah)
        fmt_vars = {fmt: tk.BooleanVar(
            value=fmt in settings.get("formats", []))
            for fmt in ("deb", "rpm", "pkg")}
        terminal_var = tk.BooleanVar(value=False)
        auto_deps_var = tk.BooleanVar(value=bool(settings.get("auto_deps", True)))
        install_var = tk.BooleanVar(
            value=bool(settings.get("install_after", False)))
        busy = {"inspecting": False, "generation": 0}
        if update_of:
            vars_["name"].set(update_of["name"])
            vars_["display_name"].set(update_of["display_name"])

        # Seluruh isi dialog bisa digulir (panel lanjutan membuat isinya
        # lebih tinggi dari layar kecil); tombol Batal/Konversi tetap
        # menempel di bawah, di luar area gulir.
        footer = tk.Frame(dialog, bg=BG)
        footer.pack(side="bottom", fill="x", padx=18, pady=(4, 14))
        scroll_canvas = tk.Canvas(dialog, bg=BG, highlightthickness=0)
        scroll_bar = ttk.Scrollbar(dialog, orient="vertical",
                                   command=scroll_canvas.yview)
        scroll_canvas.configure(yscrollcommand=scroll_bar.set)
        scroll_bar.pack(side="right", fill="y")
        scroll_canvas.pack(side="left", fill="both", expand=True)
        body = tk.Frame(scroll_canvas, bg=BG)
        body_window = scroll_canvas.create_window(
            (18, 14), window=body, anchor="nw")
        body.columnconfigure(0, minsize=170)
        body.columnconfigure(1, weight=1)
        body.columnconfigure(2, minsize=90)
        body.columnconfigure(3, weight=1)

        def _sync_scroll(_event=None):
            scroll_canvas.configure(
                scrollregion=scroll_canvas.bbox("all"))
            scroll_canvas.itemconfigure(
                body_window,
                width=max(scroll_canvas.winfo_width() - 36, 560))
            body.pack_configure(padx=18, pady=14) \
                if False else None

        body.bind("<Configure>", _sync_scroll)
        scroll_canvas.bind("<Configure>", _sync_scroll)

        def _on_wheel(event):
            if scroll_canvas.bbox("all") is None:
                return
            content_h = scroll_canvas.bbox("all")[3]
            if content_h <= scroll_canvas.winfo_height() + 4:
                scroll_canvas.yview_moveto(0)
                return
            if getattr(event, "num", None) == 4:
                scroll_canvas.yview_scroll(-3, "units")
            elif getattr(event, "num", None) == 5:
                scroll_canvas.yview_scroll(3, "units")
            elif getattr(event, "delta", 0):
                scroll_canvas.yview_scroll(
                    -3 if event.delta > 0 else 3, "units")

        dialog.bind_all("<MouseWheel>", _on_wheel)
        dialog.bind_all("<Button-4>", _on_wheel)
        dialog.bind_all("<Button-5>", _on_wheel)
        dialog.bind("<Destroy>", lambda _e: (
            dialog.unbind_all("<MouseWheel>"),
            dialog.unbind_all("<Button-4>"),
            dialog.unbind_all("<Button-5>")), add="+")

        def label(parent, text, row, col=0):
            tk.Label(parent, text=text, bg=BG, fg=MUTED,
                     wraplength=165, justify="left").grid(
                row=row, column=col, sticky="w", padx=(0, 8), pady=3)

        def entry(parent, key, row, col=1, span=1):
            ttk.Entry(parent, textvariable=vars_[key]).grid(
                row=row, column=col, columnspan=span, sticky="ew", pady=3,
                padx=(0, 12 if col == 1 and span == 1 else 0))

        row = 0
        tk.Label(body, text=("Pilih berkas versi baru"
                             if update_of else
                             "Pilih berkas aplikasi / paket native"),
                 bg=BG, fg=TEXT, font=("Sans", 13, "bold")).grid(
                     row=row, column=0, columnspan=4, sticky="w", pady=(0, 4))
        row += 1
        tk.Label(body, text=tr("Metadata terisi otomatis dari isi berkas — "
                               "biasanya cukup pilih berkas lalu konversi."),
                 bg=BG, fg=MUTED, font=("Sans", 10)).grid(
                     row=row, column=0, columnspan=4, sticky="w", pady=(0, 10))
        row += 1
        label(body, "Berkas sumber", row)
        entry(body, "source", row, span=2)

        inspect_state = {}
        log_box = tk.Text(body, height=6, bg=PANEL, fg=TEXT,
                          insertbackground=TEXT, relief="flat",
                          font=("Monospace", 10), wrap="word")

        def log(message):
            dialog.after(0, lambda: (log_box.insert("end", message + "\n"),
                                     log_box.see("end")))

        progress = ttk.Progressbar(body, mode="indeterminate")

        def set_busy(on, text=""):
            busy["inspecting"] = on
            pick_btn.configure(state="disabled" if on else "normal")
            convert_btn.configure(state="disabled" if on else "normal",
                                  text=text or convert_label())
            if on:
                progress.grid(row=progress_row, column=0, columnspan=4,
                              sticky="ew", pady=(6, 0))
                progress.start(12)
            else:
                progress.stop()
                progress.grid_remove()

        def inspect_async():
            source = vars_["source"].get().strip()
            if not source or busy["inspecting"]:
                return
            busy["generation"] += 1
            generation = busy["generation"]
            set_busy(True, "Memeriksa berkas…")
            log(f"Memeriksa {Path(source).name} …")

            def work():
                try:
                    info = inspect_source(Path(source), log=log)
                    meta = info["meta"]

                    def fill():
                        if generation != busy["generation"]:
                            return
                        for key in ("name", "display_name", "version", "arch",
                                    "description", "homepage", "license"):
                            if meta.get(key) and not (update_of and key == "name"):
                                vars_[key].set(str(meta[key]))
                        terminal_var.set(bool(meta.get("terminal")))
                        inspect_state["kind"] = info.get("kind", "")
                        inspect_state["native_match"] = native_match_warning(
                            info.get("kind", ""))
                        inspect_state["sample_files"] = info.get(
                            "sample_files", [])
                        inspect_state["files"] = info.get("files", 0)
                        for fmt in ("deb", "rpm", "pkg"):
                            vars_[f"depends_{fmt}"].set(
                                ", ".join(info["detected_depends"].get(fmt, [])))
                        update_preview()

                    dialog.after(0, fill)
                    log(f"Jenis: {KIND_LABEL.get(info['kind'], info['kind'])} · "
                        f"{info['files']} berkas · ukuran terpasang "
                        f"{info['installed_size'] / 1024 / 1024:.1f} MiB")
                    for warning in info["warnings"]:
                        log(f"PERINGATAN: {warning}")
                    log("Metadata terisi otomatis — periksa pratinjau lalu konversi.")
                except ConvertError as exc:
                    log(f"Gagal memeriksa: {exc}")
                finally:
                    dialog.after(0, lambda: set_busy(False))

            threading.Thread(target=work, daemon=True).start()

        def pick_source():
            path = pick_file_dialog(
                dialog, "Pilih berkas aplikasi")
            if path:
                vars_["source"].set(path)
                inspect_async()

        pick_btn = ttk.Button(body, text=tr("Pilih…"), command=pick_source)
        pick_btn.grid(row=row, column=3, sticky="e", padx=(8, 0))
        row += 1
        label(body, "Nama paket", row); entry(body, "name", row)
        label(body, "Nama tampil", row, 2); entry(body, "display_name", row, 3)
        row += 1
        label(body, "Versi", row); entry(body, "version", row)
        label(body, "Release", row, 2); entry(body, "release", row, 3)
        row += 1
        label(body, "Deskripsi", row); entry(body, "description", row, span=3)
        row += 1
        options = tk.Frame(body, bg=BG)
        options.grid(row=row, column=0, columnspan=4, sticky="w", pady=(10, 2))
        tk.Label(options, text=tr("Format hasil:"), bg=BG, fg=MUTED).pack(side="left")
        for fmt, text in (("deb", ".deb"), ("rpm", ".rpm"),
                          ("pkg", ".pkg.tar.zst")):
            ttk.Checkbutton(options, text=text, variable=fmt_vars[fmt],
                            command=lambda: update_preview()).pack(
                                side="left", padx=6)
        row += 1
        ttk.Checkbutton(
            body,
            text=tr("Pasang ke sistem setelah konversi (meminta kata sandi admin)"),
            variable=install_var,
            command=lambda: convert_btn.configure(text=convert_label())).grid(
                row=row, column=0, columnspan=4, sticky="w", pady=4)
        row += 1
        preview_var = tk.StringVar(value="Pratinjau hasil muncul setelah "
                                         "berkas dipilih.")
        tk.Label(body, textvariable=preview_var, bg=PANEL, fg=MUTED,
                 font=("Sans", 10), wraplength=640, justify="left",
                 padx=12, pady=8).grid(row=row, column=0, columnspan=4,
                                        sticky="ew", pady=(6, 2))
        row += 1
        native_row = row
        row += 1

        # --- pengaturan lanjutan (terlipat) --- #
        advanced = tk.Frame(body, bg=BG)
        advanced.columnconfigure(0, minsize=170)
        advanced.columnconfigure(1, weight=1)
        advanced.columnconfigure(2, minsize=90)
        advanced.columnconfigure(3, weight=1)
        # Panel lanjutan menempati baris DI BAWAH tombolnya; baris-baris
        # sesudahnya (progress/log/tombol) digeser lewat row di bawah.
        advanced_row = row + 1
        advanced_open = {"on": False}

        def toggle_advanced():
            advanced_open["on"] = not advanced_open["on"]
            if advanced_open["on"]:
                advanced.grid(row=advanced_row, column=0, columnspan=4,
                              sticky="ew")
                advanced_btn.configure(text=tr("▾  Pengaturan lanjutan"))
                # Isi dialog sekarang bisa digulir; bawa panel lanjutan
                # ke pandangan tanpa mengubah ukuran dialog.
                dialog.after(50, lambda: scroll_canvas.yview_moveto(0.45))
            else:
                advanced.grid_remove()
                advanced_btn.configure(text=tr("▸  Pengaturan lanjutan"))
                dialog.after(50, lambda: scroll_canvas.yview_moveto(0))

        advanced_btn = ttk.Button(body, text=tr("▸  Pengaturan lanjutan"),
                                  command=toggle_advanced)
        advanced_btn.grid(row=row, column=0, columnspan=4, sticky="w",
                          pady=(8, 2))
        row += 2  # satu baris tombol + satu baris panel lanjutan
        arow = 0
        label(advanced, "Arsitektur", arow)
        ttk.Combobox(advanced, textvariable=vars_["arch"], state="readonly",
                     values=["x86_64", "aarch64", "all"]).grid(
                         row=arow, column=1, sticky="ew", pady=3, padx=(0, 12))
        label(advanced, "Lisensi", arow, 2); entry(advanced, "license", arow, 3)
        arow += 1
        label(advanced, "Maintainer (boleh kosong)", arow)
        entry(advanced, "maintainer", arow, span=3)
        arow += 1
        label(advanced, "Homepage", arow); entry(advanced, "homepage", arow, span=3)
        arow += 1
        label(advanced, "Dependensi .deb (cth: libc6, libstdc++6)", arow)
        entry(advanced, "depends_deb", arow, span=3)
        arow += 1
        label(advanced, "Dependensi .rpm (cth: glibc, libstdc++)", arow)
        entry(advanced, "depends_rpm", arow, span=3)
        arow += 1
        label(advanced, "Dependensi Arch (cth: glibc, gcc-libs)", arow)
        entry(advanced, "depends_pkg", arow, span=3)
        arow += 1
        label(advanced, "Folder hasil", arow); entry(advanced, "out", arow, span=2)
        ttk.Button(advanced, text=tr("Pilih…"),
                   command=lambda: vars_["out"].set(
                       filedialog.askdirectory(parent=dialog,
                                               title="Folder hasil")
                       or vars_["out"].get())).grid(
                           row=arow, column=3, sticky="e", padx=(8, 0))
        arow += 1
        adv_options = tk.Frame(advanced, bg=BG)
        adv_options.grid(row=arow, column=0, columnspan=4, sticky="w", pady=4)
        ttk.Checkbutton(adv_options, text=tr("Deteksi dependensi otomatis"),
                        variable=auto_deps_var).pack(side="left", padx=(0, 12))
        ttk.Checkbutton(adv_options, text=tr("Aplikasi terminal"),
                        variable=terminal_var).pack(side="left")

        progress_row = row
        row += 1
        log_box.grid(row=row, column=0, columnspan=4, sticky="nsew",
                     pady=(8, 10))
        body.rowconfigure(row, weight=1)
        row += 1
        buttons = tk.Frame(footer, bg=BG)
        buttons.pack(side="right")

        def cancel_dialog():
            if vars_["source"].get().strip() and not ask_confirm(
                    "Batalkan?",
                    "Isian dan hasil pemeriksaan berkas akan dibuang.",
                    "Ya, batalkan", destructive=True):
                return
            dialog.destroy()

        ttk.Button(buttons, text=tr("Batal"),
                   command=cancel_dialog).pack(side="left", padx=(0, 8))

        def convert_label():
            if update_of:
                return ("Konversi, Perbarui & Pasang" if install_var.get()
                        else "Konversi & Perbarui")
            return ("Konversi, Tambahkan & Pasang" if install_var.get()
                    else "Konversi & Tambahkan")

        convert_btn = ttk.Button(buttons, text=convert_label(),
                                 style="Accent.TButton")
        convert_btn.pack(side="left")

        def update_preview(*_args):
            try:
                if inspect_state.get("native_match"):
                    native_btn.grid()
                else:
                    native_btn.grid_remove()
            except NameError:
                pass
            name = slugify(vars_["name"].get()) or "aplikasi"
            version = vars_["version"].get().strip() or "1.0.0"
            release = vars_["release"].get().strip() or "1"
            arch = vars_["arch"].get()
            deb_arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(arch, arch)
            names = {"deb": f"{name}_{version}-{release}_{deb_arch}.deb",
                     "rpm": f"{name}-{version}-{release}.{arch}.rpm",
                     "pkg": f"{name}-{version}-{release}-{arch}.pkg.tar.zst"}
            chosen = [names[fmt] for fmt, var in fmt_vars.items() if var.get()]
            if not vars_["source"].get().strip():
                preview_var.set("Pratinjau hasil muncul setelah berkas dipilih.")
            elif chosen:
                text = ""
                if inspect_state.get("native_match"):
                    text += "⚠ " + inspect_state["native_match"] + "\n"
                text += ("Akan dibuat: " + ", ".join(chosen) +
                        f"\nDi folder {vars_['out'].get()} · terpasang sebagai "
                        f"/usr/bin/{name} (payload di /opt/{name} bila tarball "
                        "longgar)")
                sample = inspect_state.get("sample_files") or []
                if sample:
                    shown = ", ".join("/" + s for s in sample[:5])
                    extra = (f" (+{inspect_state.get('files', len(sample)) - 5} "
                             "berkas lain)" if inspect_state.get("files", 0) > 5
                             else "")
                    text += f"\nIsi paket: {shown}{extra}"
                preview_var.set(text)
            else:
                preview_var.set("Pilih minimal satu format hasil.")

        for key in ("source", "name", "version", "release", "arch", "out"):
            vars_[key].trace_add("write", update_preview)

        def convert_async():
            source = vars_["source"].get().strip()
            if not source:
                show_message("Berkas belum dipilih",
                             "Pilih dulu berkas sumbernya.", parent=dialog)
                return
            formats = [fmt for fmt, var in fmt_vars.items() if var.get()]
            if not formats:
                show_message("Format belum dipilih",
                             "Pilih minimal satu format tujuan.", parent=dialog)
                return
            overrides = {
                "name": vars_["name"].get(),
                "display_name": vars_["display_name"].get(),
                "version": vars_["version"].get(),
                "release": vars_["release"].get() or "1",
                "arch": vars_["arch"].get(),
                "maintainer": vars_["maintainer"].get(),
                "description": vars_["description"].get(),
                "homepage": vars_["homepage"].get(),
                "license": vars_["license"].get(),
                "terminal": True if terminal_var.get() else None,
                "depends": {fmt: _split_deps(vars_[f"depends_{fmt}"].get())
                            for fmt in ("deb", "rpm", "pkg")},
            }
            set_busy(True, "Mengemas…")

            def work():
                try:
                    result = convert(Path(source), formats,
                                     Path(vars_["out"].get()), overrides,
                                     auto_deps=auto_deps_var.get(), log=log)
                    for warning in result["warnings"]:
                        log(f"PERINGATAN: {warning}")
                    entry_app = register_app(result)
                    saved = load_settings()
                    saved.update({
                        "formats": formats,
                        "arch": vars_["arch"].get(),
                        "maintainer": vars_["maintainer"].get(),
                        "out_dir": vars_["out"].get(),
                        "auto_deps": bool(auto_deps_var.get()),
                        "install_after": bool(install_var.get()),
                    })
                    save_settings(saved)
                    installed = False
                    if install_var.get():
                        install_app(entry_app, log=log)
                        installed = True
                    packages = "\n".join(
                        f"• {Path(p).name}" for p in
                        entry_app["packages"].values())

                    def done():
                        dialog.destroy()
                        refresh(entry_app["name"])
                        show_success(entry_app, packages, installed)

                    dialog.after(0, done)
                except ConvertError as exc:
                    log(f"Gagal: {exc}")
                    message = str(exc)
                    dialog.after(0, lambda: (
                        set_busy(False),
                        show_message("Konversi gagal", message,
                                     parent=dialog)))

            threading.Thread(target=work, daemon=True).start()

        convert_btn.configure(command=convert_async)

        def install_direct_async():
            source = vars_["source"].get().strip()
            if not source:
                return
            if not ask_confirm(
                    "Pasang langsung?",
                    f"{Path(source).name} akan dipasang apa adanya lewat "
                    "package manager distro (meminta kata sandi admin), "
                    "tanpa konversi, dan dicatat di perpustakaan.",
                    "Ya, pasang langsung"):
                return
            set_busy(True, "Memasang…")

            def work():
                try:
                    entry_app = install_native_file(Path(source), log=log)

                    def done():
                        dialog.destroy()
                        refresh(entry_app["name"])
                        show_success(entry_app, Path(source).name, True)

                    dialog.after(0, done)
                except ConvertError as exc:
                    message = str(exc)
                    dialog.after(0, lambda: (
                        set_busy(False),
                        show_message("Pasang langsung gagal", message,
                                     parent=dialog)))

            threading.Thread(target=work, daemon=True).start()

        native_btn = ttk.Button(
            body, text=tr("⚡ Pasang Langsung (tanpa konversi)"),
            style="Accent.TButton", command=install_direct_async)
        native_btn.grid(row=native_row, column=0, columnspan=4,
                        sticky="ew", pady=(4, 2))
        native_btn.grid_remove()
        log("Tarball harus berisi binary jadi (bukan source code). "
            "Bundle .flatpak butuh ostree/flatpak dan runtime-nya tidak ikut terbundel.")
        update_preview()
        dialog.grab_set()
        pick_btn.focus_set()
        if source_path:
            vars_["source"].set(str(source_path))
            dialog.after(150, inspect_async)
        if os.environ.get("CONVERT2NATIVE_OPEN_ADVANCED"):
            dialog.after(200, toggle_advanced)

    def show_success(entry_app, packages, installed):
        dialog = tk.Toplevel(root)
        dialog.title("Selesai")
        dialog.configure(bg=BG)
        dialog.transient(root)
        dialog.resizable(False, False)
        tk.Label(dialog, text=f"{entry_app['display_name']} "
                              f"{entry_app.get('version', '')} berhasil dibuat",
                 bg=BG, fg=TEXT, font=("Sans", 14, "bold")).pack(
                     anchor="w", padx=20, pady=(18, 6))
        status = ("Sudah terpasang ke sistem." if installed
                  else "Masuk perpustakaan — pasang dari panel detail kapan pun.")
        tk.Label(dialog, text=f"{status}\n\nPaket hasil:\n{packages}",
                 bg=BG, fg=MUTED, font=("Sans", 11), justify="left").pack(
                     anchor="w", padx=20)
        buttons = tk.Frame(dialog, bg=BG)
        buttons.pack(fill="x", padx=20, pady=18)
        make_button(buttons, "Buka Folder Hasil",
                    lambda: (open_package_folder(entry_app), dialog.destroy()),
                    width=190, height=42, icon="folder").pack(
                        side="left", padx=(0, 10))
        ok_btn = make_button(buttons, "Tutup", dialog.destroy, bg=ACCENT,
                             fg="white", width=130, height=42, bold=True,
                             outline=ACCENT)
        ok_btn.pack(side="left")
        dialog.bind("<Escape>", lambda e: dialog.destroy())
        dialog.grab_set()
        ok_btn.focus_set()

    # ---------- responsif jendela sempit ---------- #
    def on_root_configure(event):
        if event.widget is not root:
            return
        width = event.width
        compact = width < 1040
        if compact != state["compact"]:
            state["compact"] = compact
            sidebar.configure(width=80 if compact else 254)
            for canvas in nav_canvases.values():
                canvas.configure(width=52 if compact else 224)
            for separator in nav_separators:
                separator.pack_configure(padx=14 if compact else 22)
            for header, (section, _items) in zip(nav_section_labels,
                                                 nav_sections):
                header.configure(
                    text="" if compact else tr(section).upper())
            if compact:
                brand_text.pack_forget()
                deco.pack_forget()
            else:
                brand_text.pack(side="left", padx=(11, 0))
                deco.pack(side="bottom", fill="x")
            for k in nav_canvases:
                draw_nav(k)
        if width < 1140:
            subtitle_label.pack_forget()
        elif not subtitle_label.winfo_ismapped():
            subtitle_label.pack(anchor="w", padx=(40, 0))
        search_w = 212 if width < 1140 else 302
        if search_w != state.get("search_w"):
            state["search_w"] = search_w
            search_box.configure(width=search_w)
            search_box.coords(search_entry_window, 44, 23)
            search_box.itemconfigure(search_entry_window,
                                     width=search_w - 74)
            draw_search_box()

    root.bind("<Configure>", on_root_configure)
    search_var.trace_add("write", lambda *_: render())
    for key in nav_canvases:
        draw_nav(key)
    render()
    refresh()
    if dnd_available:
        try:
            from tkinterdnd2 import DND_FILES

            def on_drop(event):
                paths = root.tk.splitlist(event.data)
                if paths:
                    open_add_dialog(source_path=paths[0])

            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", on_drop)
        except Exception:
            pass
    if open_file:
        root.after(400, lambda: open_add_dialog(source_path=open_file))
    elif os.environ.get("CONVERT2NATIVE_OPEN_ADD"):
        root.after(600, open_add_dialog)
    def first_run_wizard():
        """Pilihan bahasa + tema saat pertama kali aplikasi dibuka."""
        root.withdraw()
        wizard = tk.Toplevel(root)
        wizard.title("convert2native")
        wizard.configure(bg=BG)
        wizard.resizable(False, False)
        lang_var = tk.StringVar(value="id")
        theme_var = tk.StringVar(value="navy")
        tk.Label(wizard, text="Selamat datang di convert2native",
                 bg=BG, fg=TEXT, font=("Sans", 17, "bold")).pack(
                     anchor="w", padx=24, pady=(22, 2))
        tk.Label(wizard, text="Welcome to convert2native",
                 bg=BG, fg=MUTED, font=("Sans", 12)).pack(
                     anchor="w", padx=24, pady=(0, 14))
        tk.Label(wizard, text="Bahasa / Language", bg=BG, fg=TEXT,
                 font=("Sans", 12, "bold")).pack(anchor="w", padx=24)
        for label, value in (("Bahasa Indonesia", "id"), ("English", "en")):
            ttk.Radiobutton(wizard, text=label, value=value,
                            variable=lang_var).pack(
                                anchor="w", padx=36, pady=2)
        tk.Label(wizard, text="Tema / Theme", bg=BG, fg=TEXT,
                 font=("Sans", 12, "bold")).pack(
                     anchor="w", padx=24, pady=(14, 0))
        theme_row = tk.Frame(wizard, bg=BG)
        theme_row.pack(anchor="w", padx=24, pady=4)
        for label, value, swatch in (("Navy", "navy", "#14213c"),
                                     ("Dark Grey", "darkgrey", "#2a2a2d")):
            cell = tk.Frame(theme_row, bg=BG)
            cell.pack(side="left", padx=(0, 18))
            preview = tk.Canvas(cell, width=120, height=64, bg=swatch,
                                highlightthickness=1,
                                highlightbackground=BORDER)
            preview.pack()
            preview.create_rectangle(10, 10, 52, 54, fill="#1c64d8",
                                     outline="")
            preview.create_rectangle(62, 10, 110, 30, fill="#3ecf8e",
                                     outline="")
            preview.create_rectangle(62, 38, 110, 54, fill="#f5b83d",
                                     outline="")
            ttk.Radiobutton(cell, text=label, value=value,
                            variable=theme_var).pack(pady=4)
        tk.Label(wizard,
                 text="Bisa diganti lagi di halaman Perangkat & OS.\n"
                      "You can change this later on the Device & OS page.",
                 bg=BG, fg=MUTED, font=("Sans", 10),
                 justify="left").pack(anchor="w", padx=24, pady=(8, 0))

        def start():
            settings = load_settings()
            settings["language"] = lang_var.get()
            settings["theme"] = theme_var.get()
            settings["onboarded"] = True
            save_settings(settings)
            exe = shutil.which("convert2native") or sys.argv[0]
            try:
                os.execv(exe, [exe])
            except OSError:
                os.execv(sys.executable,
                         [sys.executable, os.path.abspath(sys.argv[0])])

        make_button(wizard, "Mulai / Start", start, bg=ACCENT, fg="white",
                    outline=ACCENT, width=220, height=46,
                    bold=True).pack(padx=24, pady=20, anchor="e")
        wizard.update_idletasks()
        x = (root.winfo_screenwidth() - wizard.winfo_width()) // 2
        y = (root.winfo_screenheight() - wizard.winfo_height()) // 2
        wizard.geometry(f"+{max(0, x)}+{max(0, y)}")
        wizard.protocol("WM_DELETE_WINDOW", start)
        wizard.grab_set()
        wizard.focus_force()
        root.wait_window(wizard)

    if not ui_settings.get("onboarded") and not os.environ.get(
            "CONVERT2NATIVE_SKIP_WIZARD"):
        root.after(100, first_run_wizard)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
