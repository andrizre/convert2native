# Changelog

## 3.0.1 — 2027-01-01

Perbaikan audit v3.0.0:
- **Pembaruan Tersedia tidak lagi false positive** — versi dibandingkan
  terurut; sistem yang lebih baru dari perpustakaan bukan pembaruan
  (memasang ulang justru downgrade).
- **Pasang Langsung mencatat entri hanya setelah berhasil** — pembatalan
  pkexec/sudo tidak meninggalkan entri yatim; `command` diambil dari
  `Exec=` .desktop dan ikon dari `Icon=` tema sistem.
- **Bongkar RPM streaming** — header dibaca dari berkas, payload
  didekompresi + cpio dibongkar per potongan (berkas besar tidak masuk
  RAM), guard `namesize` korup.
- Nama camelCase panjang di panel detail dipecah di batas huruf kapital
  ("Mister Download Manager"), pill distro tidak menyentuh tepi,
  screenshot README diperbarui ke kategori berseksi, tes roundtrip
  native skip rapi tanpa zstd. 28 unit test.

## 3.0.0 — 2026-12-31

- **Kategori sidebar berseksi** — Perpustakaan (Semua Aplikasi, Terpasang,
  Belum Terpasang, **Pembaruan Tersedia**, **Baru Ditambah**, **Aplikasi
  Terminal**), Sumber (AppImage, Flatpak, Tarball, Paket Native), dan
  Sistem (Aplikasi Sistem, Perangkat & OS), masing-masing dengan badge
  jumlah. Pembaruan Tersedia = versi perpustakaan berbeda dari yang
  terpasang di sistem.
- Meme Arch user di README: wajah setiap pengguna Arch melihat unduhan
  hanya .deb/.rpm — alasan aplikasi ini dibuat.

## 2.9.0 — 2026-12-31

- **Pasang Langsung tanpa konversi** — bila paket native sudah cocok
  dengan distro ini, dialog Tambah menampilkan tombol **⚡ Pasang Langsung
  (tanpa konversi)**: berkas aslinya dipasang lewat package manager
  (dialog kata sandi admin) dan dicatat di perpustakaan, tanpa copas
  perintah terminal. CLI: `convert2native install-file <berkas>`.
- Perintah apt menunggu kunci dpkg (`DPkg::Lock::Timeout=300`) alih-alih
  langsung gagal.

## 2.8.1 — 2026-12-31

- **Perbaikan dialog Tambah** — seluruh isi dialog kini bisa digulir
  (roda mouse + scrollbar) saat pengaturan lanjutan dibuka di layar kecil,
  tombol Batal/Konversi menempel di bawah, dan tata letak panel lanjutan
  tidak lagi mentok kiri (kolom label tetap, teks panjang membungkus).
- **Peringatan paket sudah native** — bila berkas sumber paket native yang
  sudah cocok dengan distro ini (mis. .pkg.tar.zst di Arch), dialog, log,
  dan CLI memperingatkan tidak perlu dikonversi beserta perintah pasang
  langsungnya.

## 2.8.0 — 2026-12-31

- **Konversi native-ke-native** — `.deb` ↔ `.rpm` ↔ `.pkg.tar.zst` segala
  arah: parser ketiga format ditulis sendiri (ar+control deb, header+cpio
  RPM, .PKGINFO Arch), metadata dibawa, nama dependensi diterjemahkan antar
  keluarga distro, dependensi ELF dideteksi ulang. Skrip maintainer tidak
  ikut dan diperingatkan. GUI: filter sidebar Paket Native, file chooser dan
  file manager menerima .deb/.rpm/.pkg.tar.zst.

## 2.7.0 — 2026-12-31

Audit kesiapan publikasi (detail di `docs/audit-publikasi-v2.7.0.md`):

- **Perbaikan bug dialog error** — tiga lambda tertunda menangkap variabel
  `except` yang sudah dihapus Python; dialog gagal pembaruan/instalasi/
  konversi kini tampil benar. Kode bersih dari pyflakes/vulture.
- **Buka berkas dari file manager** — `.tar.gz`/`.AppImage`/`.flatpak`
  terdaftar sebagai MimeType; klik kanan → Buka dengan Convert2Native, atau
  `convert2native berkas.tar.gz`, langsung ke dialog Tambah Aplikasi.
- **Metadata AppStream** terpasang ke `/usr/share/metainfo/`; `.desktop`
  dwibahasa.
- **README dwibahasa** + badge + screenshot Dark Grey/English;
  `SECURITY.md`, `CONTRIBUTING.md`, template issue; tarball source lengkap.

## 2.6.0 — 2026-12-31

- **Wizard pertama kali dibuka** — pilih bahasa antarmuka
  (**Bahasa Indonesia** / **English**) dan tema warna (**Navy** seperti
  sebelumnya / **Dark Grey**) dengan pratinjau warna; pilihan tersimpan di
  `settings.json` dan aplikasi langsung jalan dengan pilihan itu.
- **Kartu Tampilan & Bahasa** di halaman Perangkat & OS untuk mengganti
  bahasa/tema kapan pun (berlaku setelah jalankan ulang, ditawarkan
  otomatis).
- Antarmuka English mencakup navigasi, dialog Tambah, panel detail,
  halaman Perangkat & OS, konfirmasi, dan status.

## 2.5.0 — 2026-12-31

- **Pasang pembaruan langsung dari aplikasi** — tombol Cek Pembaruan di
  halaman Perangkat & OS kini memunculkan tombol **Pasang Pembaruan** bila
  ada versi baru: paket sesuai distro diunduh dari GitHub Release, checksum
  SHA256 diverifikasi (fail-closed), dipasang lewat package manager distro
  (pkexec/sudo bila perlu), lalu aplikasi menawarkan jalankan ulang.
  Perintah salin-tempel kini hanya cadangan untuk terminal.
- CLI baru `convert2native update` melakukan hal yang sama dari terminal.

## 2.4.1 — 2026-12-31

Perbaikan bug tampilan yang dilaporkan pengguna:

- **Popup file manager tidak tertimpa lagi** — dialog Tambah melepas grab
  modal dan menurunkan jendela aplikasi sebelum membuka zenity
  (`--modal`), lalu memulihkan dialog setelah berkas dipilih/dibatalkan.
- **Pengaturan lanjutan tidak tumpang tindih** — panel lanjutan kini di
  barisnya sendiri di bawah tombol; saat dibuka kotak log menyusut dan
  dialog memanjang sebisa layar agar tombol Batal/Konversi tetap terlihat.
- **Scroll terkunci saat isi kosong/muat** — roda mouse tidak menggulir
  area kosong, posisi reset ke atas tiap render, dan scrollbar disembunyikan
  bila seluruh isi muat di layar.

## 2.4.0 — 2026-12-31

Perbaikan dari audit keamanan & fitur v2.3.0
(`docs/audit-keamanan-v2.3.0.md`).

**Keamanan**
- Ekstraksi tar anti *symlink traversal*: symlink/hardlink dibuat paling
  akhir, symlink yang menunjuk keluar folder tujuan ditolak, dan penulisan
  berkas yang menembus symlink dilewati.
- Wrapper `/usr/bin/<nama>` memakai `shlex.quote`.
- Semua field metadata satu baris (`.desktop`, `control`, `.PKGINFO`,
  ringkasan RPM) dibersihkan dari CR/LF lewat `sanitize_line()`.
- `install.sh` *fail-closed*: instalasi berhenti bila SHA256 tidak bisa
  diverifikasi; `--skip-verify` untuk melewatinya secara eksplisit.
- Berkas besar dibaca *streaming*: pencarian offset squashfs AppImage,
  payload `.pkg.tar.zst` lewat berkas sementara, SHA256 hasil konversi.
- `launch_app` memakai `shlex.split`; tes yang butuh `zstd` di-skip bila
  alatnya tidak ada.

**Fitur**
- `convert2native doctor` — kesiapan alat eksternal + perintah pasang
  sesuai distro.
- Cek pembaruan: `convert2native update-check` dan tombol **Cek
  Pembaruan** di halaman Perangkat & OS.
- Pratinjau isi paket di dialog Tambah (daftar berkas yang akan dipasang).
- Riwayat versi lama tersimpan otomatis saat memperbarui;
  `convert2native rollback <nama>` memasang kembali versi sebelumnya.
- Validasi pasca-build bila tersedia (`dpkg-deb --info`, `rpm --checksig`,
  `namcap`) — masalahnya tampil sebagai peringatan.

**UI/UX**
- Judul panel detail membungkus maksimal 2 baris (nama panjang terbaca utuh).
- Label sidebar "Terpasang di Sistem" → **Aplikasi Sistem**.
- Ikon status panel detail konsisten.
- Toggle **Grid/Daftar** dan sortir (Nama A–Z, Terbaru, Ukuran).
- Drag & drop berkas sumber bila `tkinterdnd2` terpasang (opsional).
- Screenshot README diperbarui (menu Perangkat & OS terlihat).

Belum dikerjakan: pemecahan file monolitik, tema terang, CI GitHub Actions
(token saat ini tanpa scope `workflow`).

## 2.3.0 — 2026-12-31

- **Halaman Perangkat & OS** di sidebar (juga lewat klik pill distro):
  hostname, distro + kernel, keluarga paket, arsitektur, CPU, RAM,
  desktop/sesi, Python, dan alat pendukung yang tersedia.
- **Pengaturan convert ter-setup otomatis** dari perangkat & OS dan tersimpan
  di `~/.local/share/convert2native/settings.json`: format hasil sesuai
  distro, arsitektur paket sesuai mesin, maintainer dari konfigurasi git,
  folder hasil `~/convert2native-hasil`. Dialog Tambah memakai pengaturan
  ini sebagai default dan menyimpan pilihan terakhir.
- **Install lewat satu perintah**:
  `curl -fsSL https://raw.githubusercontent.com/andrizre/convert2native/main/install.sh | sh`
  — mendeteksi distro, mengunduh paket terbaru dari GitHub Release,
  memverifikasi SHA256, memasang dengan package manager distro, lalu
  menjalankan setup otomatis. Mendukung `--dry-run` dan `--version vX.Y.Z`.
- CLI baru: `convert2native info [--json]`, `convert2native setup`, dan
  `convert2native install-command`.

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
