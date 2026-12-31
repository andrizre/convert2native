# Changelog

## 2.1.0 — 2026-12-31

- Tampilan GUI didesain ulang mengikuti referensi dashboard: tema navy gelap,
  sidebar berikon dengan pill distro, kartu aplikasi membulat dengan pill
  status, kartu terpilih beroutline biru + centang, panel detail dengan hero
  dan tombol membulat, pencarian membulat, status bar "Siap digunakan".
- Ikon aplikasi baru: logo panah biru-ungu membulat.
- Warna avatar tanpa ikon mengikuti jenis sumber (Flatpak oranye, Tarball
  teal, AppImage biru, Sistem ungu).

## 2.0.0 — 2026-12-31

- Nama aplikasi menjadi **convert2native**.
- Berubah dari konverter menjadi pengelola aplikasi ala Gear Lever:
  perpustakaan aplikasi berbentuk grid kartu, status terpasang dibaca dari
  package manager distro (dpkg/rpm/pacman), pasang/jalankan/copot/perbarui
  dari GUI dan CLI (`list`, `install`, `uninstall`, `run`, `remove`,
  `convert --install`), plus daftar aplikasi GUI yang terpasang di sistem.
- Hasil konversi tercatat otomatis di
  `~/.local/share/convert2native/registry.json`.

## 1.0.0 — 2026-12-31

- Rilis pertama (nama awal PaketNative): GUI + CLI mengubah `.tar.gz`,
  `.AppImage`, dan `.flatpak` menjadi paket native `.deb`, `.rpm`, dan
  `.pkg.tar.zst` dengan builder pure Python, deteksi dependensi ELF, dan
  peringatan runtime Flatpak.
