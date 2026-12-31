# Audit kesiapan publikasi — v2.7.0 (31 Dec 2026)

Audit menyeluruh sebelum aplikasi dianggap siap dipublikasikan luas.
Semua temuan di bawah sudah diimplementasikan di v2.7.0 kecuali yang
disebut ditunda.

## Temuan & perbaikan

### Bug nyata (dari pyflakes)
- Tiga lambda tertunda menangkap variabel `exc` dari blok `except` —
  Python menghapus variabel itu setelah blok selesai, jadi dialog error
  pembaruan/instalasi/konversi akan `NameError` persis saat dibutuhkan.
  Diperbaiki dengan menangkap `message = str(exc)` lebih dulu.
- Import `tkinter.messagebox` tidak terpakai — dihapus.
- Hasil akhir: `pyflakes` bersih, `vulture` (≥80%) bersih, tidak ada
  `shell=True`/`eval`/`exec`/`pickle` di seluruh kode.

### Fitur yang kurang untuk publikasi
- Berkas `.tar.gz`/`.AppImage`/`.flatpak` kini bisa dibuka dari file
  manager (MimeType di `.desktop`, `Exec=convert2native %f`) dan dari
  terminal (`convert2native berkas.tar.gz`) — langsung ke dialog Tambah.
- Metadata AppStream (`io.github.andrizre.convert2native.metainfo.xml`)
  terpasang ke `/usr/share/metainfo/` agar software center mengenalnya.
- `.desktop`: `GenericName[en]`, `Comment[en]`, `StartupNotify`.
- README dwibahasa (ringkasan English di atas), badge rilis/lisensi/Python,
  screenshot tema Dark Grey + English, fitur wizard/pembaruan/file-manager
  terdokumentasi.
- `SECURITY.md` (kebijakan + catatan keamanan), `CONTRIBUTING.md`,
  template issue bug/feature di `.github/ISSUE_TEMPLATE/`.
- Tarball source rilis kini menyertakan `docs/`, `CHANGELOG.md`,
  `SECURITY.md`, `CONTRIBUTING.md`, dan `install.sh`.
- Tes baru: terjemahan `tr()` dan default bahasa/tema (total 18 tes).

### Keamanan (sudah ada, diverifikasi ulang)
- Ekstraksi tar anti path/symlink/hardlink traversal + tes arsip jahat.
- Sanitasi newline metadata paket; wrapper `shlex.quote`.
- Self-update dan `install.sh` verifikasi SHA256 fail-closed.
- AppImage dibongkar tanpa menjalankan binary bila `unsquashfs` ada.

## Ditunda (dengan alasan)
- CI GitHub Actions — token saat ini tanpa scope `workflow`.
- Pemecahan file monolitik (±4.800 baris) — disengaja satu berkas agar
  instalasi trivial di distro mana pun; didokumentasikan di CONTRIBUTING.
- Tema terang — belum diminta; Navy + Dark Grey sudah menutup pilihan.
- Penandatanganan paket — butuh kunci maintainer/repositori resmi;
  dicatat sebagai batasan di README.
