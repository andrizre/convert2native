# Audit keamanan & fitur convert2native v2.3.0 — 31 Desember 2026

Audit terhadap `src/convert2native.py`, `install.sh`,
`packaging/build-packages.sh`, `tests/`, dan screenshot GUI. Ditindaklanjuti
di v2.4.0 kecuali pemecahan file monolitik, tema terang, dan CI GitHub
Actions (token tanpa scope `workflow`).

## Prioritas tinggi (selesai di v2.4.0)

1. **Symlink traversal saat ekstrak tar** — `os.symlink(member.linkname)`
   tanpa validasi; entri berikutnya bisa menulis menembus symlink ke luar
   folder tujuan. Perbaikan: symlink/hardlink ditunda ke akhir, tujuan
   symlink divalidasi tetap di dalam `dest`, penulisan menembus symlink
   ditolak.
2. **Injeksi shell di wrapper** — `exec "{wrapper_target}" "$@"` rentan
   tanda kutip/`$`/backtick. Perbaikan: `shlex.quote`.
3. **Injeksi newline metadata** — field `.desktop`/`control`/`.PKGINFO`
   tanpa sanitasi CR/LF. Perbaikan: helper `sanitize_line()`.
4. **`install.sh` tidak fail-closed** — verifikasi SHA256 dilewati diam-diam
   bila checksum/alat tidak ada. Perbaikan: berhenti, kecuali
   `--skip-verify` eksplisit.
5. **RAM penuh untuk berkas besar** — `_squashfs_offset` membaca seluruh
   AppImage, `build_pkg` menampung payload tar di `BytesIO`, SHA256 via
   `read_bytes()`. Perbaikan: streaming chunk + berkas sementara.
6. **Bug minor** — `launch_app` `command.split()[0]` rusak untuk path
   berspasi (→ `shlex.split`); tes gagal tanpa `zstd` (→ `skipUnless`).

## Arsitektur & dokumentasi

- File monolitik ±3.800 baris — pemecahan ke paket Python ditunda sebagai
  refactor tersendiri.
- CI GitHub Actions belum ditambah: token GitHub saat ini tidak punya scope
  `workflow`, push berkas workflow akan ditolak.
- Screenshot README diperbarui di v2.4.0 (menu Perangkat & OS terlihat).

## UI/UX lanjutan (selesai di v2.4.0 kecuali tema terang)

Judul panel detail wrap 2 baris; label sidebar "Aplikasi Sistem"; ikon
status konsisten; mode Daftar + sortir; drag & drop opsional via
`tkinterdnd2`. Tema terang mengikuti sistem belum dikerjakan.

## Fitur bernilai tinggi (selesai di v2.4.0)

`convert2native doctor`; pratinjau isi paket di dialog Tambah; riwayat +
`rollback`; validasi pasca-build (`dpkg-deb`/`rpm --checksig`/`namcap`);
pemeriksa pembaruan di halaman Perangkat & OS + `update-check`.
