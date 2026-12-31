# Changelog

## 2.2.0 — 2026-12-31

Perbaikan dari audit UI/UX 31 Desember 2026:

- **Overflow teks diperbaiki di semua permukaan**: nama kartu, judul panel
  detail, label sidebar, dan nama berkas sumber kini dielipsis berdasarkan
  lebar font terukur.
- **Panel detail bisa digulir** dan tombol aksinya menempel di bawah —
  "Hapus dari Perpustakaan" selalu terjangkau, termasuk pada jendela
  940×620. Ada tombol tutup panel.
- **Akses keyboard**: kartu, sidebar, dan tombol bisa difokus (Tab) dengan
  cincin fokus terlihat, Enter/Space untuk mengaktifkan, tombol panah untuk
  berpindah kartu, Ctrl+F fokus pencarian, Esc mengosongkan pencarian.
- **Dialog Tambah disederhanakan**: field lanjutan terlipat di "Pengaturan
  lanjutan", format default hanya format distro tuan rumah, "pasang setelah
  konversi" tidak tercentang secara default, ada pratinjau nama paket hasil,
  progress bar, dan kontrol nonaktif selama pemeriksaan/konversi.
- **Dialog konfirmasi kustom berbahasa Indonesia** ("Ya, copot" / "Batal")
  dengan fokus default pada Batal untuk aksi destruktif; dialog sukses
  setelah konversi dengan tombol Buka Folder Hasil.
- Ikon sidebar/tombol kini **gambar vektor** yang konsisten (bukan glyph
  font); ikon "Copot dari Sistem" dan "Hapus dari Perpustakaan" dibedakan;
  titik tiga kartu membuka menu konteks sungguhan.
- Pencarian ikon aplikasi sistem memeriksa **semua tema ikon** dan direktori
  pengguna; avatar tanpa ikon berwarna dari hash nama; pill aplikasi sistem
  menampilkan kategorinya.
- File chooser memakai dialog GTK (zenity) bila tersedia, mulai di
  Downloads / folder terakhir dipakai.
- Badge jumlah pada saringan sidebar, scrollbar terlihat, status bar
  mengikuti konteks layar, tombol × pada pencarian + jumlah hasil.
- Kontras tombol primer dinaikkan melewati WCAG AA, font minimum dinaikkan,
  sidebar menjadi rel ikon pada jendela sempit (<1040px), dan keadaan
  perpustakaan kosong menampilkan tiga langkah cara kerja.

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
