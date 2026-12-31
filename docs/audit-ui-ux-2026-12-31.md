# Audit UI/UX — Convert2Native 2.1.0

| | |
|---|---|
| Aplikasi | Convert2Native 2.1.0 (GUI) |
| Tanggal audit | 31 Desember 2026 |
| Metode | Aplikasi dibuka langsung dan dipakai alurnya: grid perpustakaan → panel detail → saringan “Terpasang di Sistem” → pencarian → dialog Tambah Aplikasi → file chooser → autofill metadata → dialog Perbarui → konfirmasi Copot (dibatalkan) → jendela ukuran minimum → keadaan kosong perpustakaan. Semua temuan disertai screenshot pengujian. |
| Lingkungan uji | Cinnamon/X11, layar 1366×768, jendela aplikasi 1280×731 |
| Catatan keselamatan uji | Tidak ada instalasi/pencopotan sungguhan yang dijalankan; konfirmasi copot dibatalkan dan MisterDownloadManager terverifikasi tetap terpasang. Keadaan kosong diuji pada instans terpisah dengan data kosong. |

> Fokus laporan ini murni UI/UX aplikasi (tampilan, alur, keterbacaan, aksesibilitas). Temuan keamanan/kode dari audit sebelumnya tidak dibahas di sini.

---

## Ringkasan eksekutif

Konsep visualnya bagus dan terasa modern dibanding aplikasi utilitas Tkinter pada umumnya: sidebar navigasi, grid kartu, pill status, panel detail, dan dialog autofill adalah arah yang tepat (bandingkan dengan desain acuan di `audit-ui-ux/00-design-reference.png`).

Masalahnya ada pada **eksekusi detail**: teks nama aplikasi kepotong di mana-mana, tombol terakhir di panel detail tidak terjangkau di ukuran jendela normal, ikon hanya berupa glyph Unicode yang tampil tidak konsisten, navigasi keyboard praktis tidak ada, dan form tambah aplikasi menumpuk semua field internal sekaligus. Hasilnya aplikasi terlihat jauh lebih “belum selesai” daripada fungsinya yang sebenarnya — padahal autofill metadata-nya sendiri bekerja sangat baik.

**Skor UX kasar: 6/10** — fondasi desain 8/10, perapian visual dan aksesibilitas 4/10.

### Prioritas perbaikan (ringkas)

| Prioritas | Temuan | Dampak |
|---|---|---|
| P0 | Nama aplikasi overflow/kepotong di kartu, panel detail, dan sidebar | Nama aplikasi utama tidak terbaca — kerusakan visual paling kentara |
| P0 | Tombol “Hapus dari Perpustakaan” di bawah lipatan panel detail tanpa scroll | Aksi tidak terjangkau pada jendela 1280×731, apalagi 940×620 |
| P0 | Kartu, sidebar, dan tombol kustom berbasis Canvas tidak bisa difokus keyboard | Pengguna keyboard/screen-reader tidak bisa memakai aplikasi selain mencari |
| P1 | Form Tambah Aplikasi: 14 field terbuka sekaligus, tanpa pengelompokan | Beban kognitif tinggi untuk tugas utama aplikasi |
| P1 | Dialog konfirmasi: fokus default di “Yes”, label Inggris di UI Indonesia | Risiko salah klik destruktif + inkonsistensi bahasa |
| P1 | Ikon sistem banyak yang gagal dimuat → avatar huruf ungu identik | Grid “Terpasang di Sistem” sulit dipindai |
| P1 | File chooser mulai dari Home, tema putih, label Inggris | Terasa seperti aplikasi lain yang menempel |
| P2 | Kontras tombol primer di bawah WCAG AA, font 7–9pt di beberapa tempat | Sulit dibaca sebagian pengguna |

---

## 1. Fidelitas terhadap desain acuan

![Desain acuan](audit-ui-ux/00-design-reference.png)

Desain acuan (`00-design-reference.png`) menunjukkan maksud yang jelas: ikon sidebar penuh (grid, centang, jam, kubus, daun, dokumen, roda gigi), ikon cari berupa kaca pembesar digambar, pill status, tombol aksi berikon (putar, perkakas, tempat sampah, folder), dan scrollbar halus.

Implementasi aktual mengikuti layout itu dengan setia — struktur kotaknya sama persis. Yang hilang adalah **kualitas ikon dan tipografinya**:

- Ikon sidebar diganti glyph Unicode (`▦ ✓ ◷ ⬡ ♣ ▤ ⚙`) yang di mesin uji tampil dengan ukuran, ketebalan, dan baseline berbeda-beda. Ikon “Terpasang” berupa centang kecil hijau yang nyaris tidak terlihat, sedangkan “Semua Aplikasi” kotak-kotak biru.
- Ikon cari `⌕` tampil seperti huruf kecil “ρ”, bukan kaca pembesar.
- Ikon tombol (`▶ ⚒ 🗑 📁`) tampil monokrom kecil dan tidak konsisten — di panel detail, dua aksi berbeda (“Copot dari Sistem” dan “Hapus dari Perpustakaan”) memakai ikon tempat sampah yang sama.
- Titik tiga `⋮` di pojok kartu adalah dekorasi: klik di mana pun pada kartu melakukan hal yang sama (memilih), jadi ia menjanjikan menu yang tidak ada.

**Rekomendasi:** pakai satu set ikon gambar (PNG/SVG 16–24 px, dari desain acuan) untuk sidebar dan tombol; hapus `⋮` dari kartu atau jadikan menu konteks sungguhan.

---

## 2. Layar utama — grid perpustakaan

![Grid perpustakaan](audit-ui-ux/01-library.png)

### Yang sudah baik

- Pengelompokan sidebar logis: status (Semua/Terpasang/Belum) → jenis sumber (AppImage/Flatpak/Tarball) → Sistem.
- Pill status hijau “Terpasang 0.6.1-1” cepat dipindai dan kontrasnya lolos WCAG (6,7:1).
- Indikator distro di kiri bawah informatif.
- Status bar bawah memberi ringkasan jumlah aplikasi.

### Temuan

1. **P0 — Nama kartu kepotong di kedua sisi.** “MisterDownloadManager” tampil sebagai `sterDownloadManag`: huruf awal dan akhir hilang, tanpa elipsis. Teks Canvas digambar dari titik tengah tanpa pengukuran lebar teks, jadi nama panjang selalu overflow melewati batas kartu. Ini terjadi di semua sampel: “Advanced Network Co”, “Atril Document View.”, dst.
2. **Ruang kosong sangat besar.** Dengan satu aplikasi terpasang, ±80% layar adalah kehampaan gelap. Tidak ada statistik, aktivitas terakhir, atau ajakan selain kartu yang ada.
3. **Sidebar tanpa hitungan.** Pengguna harus membuka tiap saringan untuk tahu isinya. Tambahkan badge jumlah (“Terpasang · 1”, “Sistem · 87”) — murah, sangat membantu navigasi.
4. **Scrollbar grid disembunyikan.** Baris kartu terbawah terpotong tanpa petunjuk bisa digulir (lihat §4). Penemuan (discoverability) scroll hanya lewat roda mouse.
5. **Tidak ada tampilan daftar (list view) dan sortir.** Untuk pustaka besar, grid kartu dengan nama kepotong jauh lebih lambat dipindai daripada daftar nama+versi+status yang bisa disortir A–Z.
6. **Label sidebar terpotong.** “Terpasang di Sistem” pada keadaan terpilih kepotong di tepi highlight biru — kelas bug overflow yang sama dengan poin 1.

---

## 3. Panel detail aplikasi

![Panel detail](audit-ui-ux/02-detail-overflow.png)

### Yang sudah baik

- Hierarki aksi masuk akal: primer “Jalankan” (biru), sekunder netral, destruktif “Copot dari Sistem” (merah) terpisah.
- Konsekuensi dijelaskan di dialog konfirmasinya (lihat §8).

### Temuan

1. **P0 — Aksi terakhir tidak terjangkau.** Pada jendela 1280×731, urutan tombol berakhir di “Buka Folder Paket” yang terpotong di tepi bawah; “Hapus dari Perpustakaan” berada di bawah lipatan dan panel tidak punya scrollbar. Pengguna tidak bisa menemukan/mengekliknya. Pada ukuran minimum 940×620 keadaannya lebih buruk.
2. **Nama aplikasi kepotong lagi** di hero panel (`IisterDownloadManage`) — lebih buruk dari kartu karena tidak ada elipsis sama sekali.
3. **Panel menyempitkan grid.** Membuka panel memotong lebar area kartu ±30% padahal isinya sebagian besar ruang kosong di bawah tombol; tidak ada tombol tutup panel — panel hanya hilang bila pilihan dibatalkan lewat saringan lain.
4. **Baris info berantakan.** “Sumber:” label dan nama berkas patah menjadi dua baris dengan kata terpotong di tengah (“…linux / x-x86_64.tar.gz”), ikon baris tidak konsisten (hexagon yang sama dipakai untuk deskripsi dan “Paket:”).
5. **Semantik ikon destruktif bentrok.** “Copot dari Sistem” dan “Hapus dari Perpustakaan” sama-sama berikon tempat sampah; pembeda hanya warna. Untuk aplikasi pengelola paket, beda keduanya adalah inti produk — ikon dan label perlu dibedakan tegas (mis. “Copot dari Sistem” = kotak keluar, “Hapus dari Perpustakaan” = arsip/sembunyikan).
6. **Redundansi.** Status terpasang muncul tiga kali sekaligus: pill di kartu, baris “Status:” di panel, dan teks status bar bawah.

---

## 4. Layar “Terpasang di Sistem”

![Grid aplikasi sistem](audit-ui-ux/03-system-grid.png)

![Detail aplikasi sistem](audit-ui-ux/12-system-detail.png)

### Temuan

1. **Avatar huruf ungu identik di mana-mana.** Sebagian besar aplikasi sistem (Accessibility, Account Details, Actions, Applets…) tampil sebagai lingkaran ungu berisi huruf yang sama. Grid menjadi lautan “A” yang sulit dipindai. Penyebabnya pencarian ikon hanya memeriksa hicolor `*/apps/` ukuran tertentu dan `pixmaps`, melewatkan tema ikon aktif sistem; ditambah warna avatar khusus jenis “system” yang selalu ungu.
2. **Pill “Terpasang di sistem” di setiap kartu tidak memberi informasi** — semua yang ada di layar itu memang terpasang. Ruang itu lebih berguna untuk versi paket atau pengelola asal (pacman/dpkg/rpm).
3. **Baris kartu terbawah terpotong setengah** tanpa scrollbar/petunjuk gulir.
4. **Status bar bawah tidak kontekstual:** saat melihat puluhan aplikasi sistem, teks tetap berbunyi “1 aplikasi di perpustakaan · 1 terpasang”.
5. Detail aplikasi sistem hanya punya satu aksi (“Jalankan”) — ini sebenarnya bersih dan tepat, tapi layar detailnya 80% kosong.
6. Deskripsi aplikasi sistem tampil dalam bahasa Inggris (dari `.desktop` sistem) di tengah UI berbahasa Indonesia — tidak salah secara data, tapi inkonsistensi bahasa perlu disadari sebagai UX (setidaknya jangan diterjemahkan seolah-olah teks aplikasi sendiri).

---

## 5. Pencarian dan saringan

![Hasil pencarian kosong](audit-ui-ux/04-search-empty.png)

### Yang sudah baik

- Pencarian langsung (live) setiap ketikan, mencocokkan nama tampil dan nama paket.
- Keadaan hasil kosong memberi kalimat penjelasan.

### Temuan

1. **Tidak ada tombol hapus (“×”) pada kotak cari** dan tidak ada teks jumlah hasil (“0 hasil untuk ‘zzz’”). Pengguna harus menghapus manual dan menebak apakah kosong karena saringan atau karena pencarian.
2. **Sebagian area visual kotak cari adalah area mati.** Kotak gambar pencarian digambar selebar canvas, tetapi widget teks sesungguhnya lebih kecil di dalamnya; klik di tepi kanan/bawah kotak gambar tidak memfokuskan teks (klik yang sama di tengah kadang gagal, sedangkan Tab berhasil). Samakan ukuran widget teks dengan kotak visualnya.
3. **Tidak ada pintasan keyboard** (mis. Ctrl+F untuk fokus cari, Esc untuk mengosongkan).
4. Penyaringan me-render ulang seluruh grid setiap ketikan — pada pustaka sistem ±87 kartu ini berpotensi terasa berat; tidak terbukti lambat pada uji ini, tetapi pola render-ulang-total berisiko.
5. Placeholder pencarian adalah teks sungguhan di dalam entry yang diperiksa manual — rapuh (mis. pengguna mengetik kalimat placeholder itu sendiri) dan ikon carinya adalah glyph `⌕` (lihat §1).

---

## 6. Keadaan kosong & pertama kali jalan

![Perpustakaan kosong](audit-ui-ux/05-empty-library.png)

### Yang sudah baik

- Ada ajakan bertindak yang jelas: teks penjelasan + tombol “+ Tambah Aplikasi” di tengah.

### Temuan

1. Layar didominasi kehampaan: tidak ada ilustrasi, tidak ada penjelasan 1-2-3 cara kerja (pilih berkas → konversi → terpasang), dan tidak ada petunjuk *drag & drop* (fitur yang tidak ditemukan selama pengujian — pengguna Gear Lever sejenis biasanya mengharapkan menyeret berkas ke jendela).
2. Kotak cari dan semua saringan tetap aktif di perpustakaan kosong — mengkliknya hanya menghasilkan “tidak ada yang cocok”, membingungkan pengguna baru.
3. Dua tombol “Tambah Aplikasi” identik bersaing (header + tengah layar) — tidak berbahaya, tetapi redundant.

---

## 7. Dialog Tambah / Perbarui Aplikasi

![Dialog tambah aplikasi](audit-ui-ux/06-add-dialog.png)

![Setelah berkas dipilih dan metadata terisi otomatis](audit-ui-ux/08-autofill.png)

![Dialog perbarui aplikasi](audit-ui-ux/09-update-dialog.png)

### Yang sudah sangat baik

- **Autofill bekerja luar biasa** (screenshot 08): memilih berkas langsung mengisi nama paket, nama tampil, versi, arsitektur, dan dependensi ketiga format, disertai ringkasan log “76 berkas · ukuran terpasang 65,9 MiB”. Ini nilai jual utama aplikasi dan sudah terasa mulus.

### Temuan

Formulir adalah titik terlemah UX aplikasi:

1. **P1 — Semua dibuka sekaligus.** 14 field tampil sekaligus: berkas sumber, nama paket/tampil, versi/release, arsitektur/lisensi, maintainer, deskripsi, homepage, tiga field dependensi, folder hasil, 5 checkbox. Padahal ±80% pengguna hanya perlu: *pilih berkas → Konversi*. Field lanjutan seharusnya tertutup di balik “Pengaturan lanjutan” (progressive disclosure).
2. **Field kosong terlihat seperti wajib.** “Maintainer” tetap kosong setelah autofill (aplikasi memakai nilai default diam-diam) — pengguna tidak tahu apakah boleh dikosongkan.
3. **Tiga field dependensi tanpa contoh format.** Tidak ada placeholder seperti “libc6, libstdc++6” atau keterangan apakah batas versi (`>=`) diterima. Pengguna awam hanya bisa menebak; pengguna mahir tidak tahu formatnya.
4. **Semua format hasil tercentang default** (`.deb`, `.rpm`, `.pkg.tar.zst`) bahkan di mesin Arch — build tiga paket memakan waktu dan ruang untuk pengguna yang hanya akan memasang yang formatnya cocok dengan distro-nya. Default yang lebih masuk akal: format distro tuan rumah saja.
5. **“Pasang ke sistem setelah konversi selesai” tercentang default** — tindakan berkonsekuensi (prompt kata sandi admin, penulisan ke `/usr` dan `/opt`) sebagai checkbox kecil di tengah form, tanpa penjelasan. Tombol utama pun tidak menyebutkannya (“Konversi & Tambahkan”).
6. **Layout dua kolom sempit:** label kolom kanan (“Nama tampil”, “Release”, “Lisensi”) menempel langsung pada field kiri tanpa celah; field “Berkas sumber” tidak meregang ke tombol “Pilih…” sehingga menyisakan jurang kosong, dan isinya terpotong (`…/MisterDownloadMana`) tanpa tooltip.
7. **Dialog tidak bisa digulir** dan tingginya 780px — pada layar 768px pas-pasan, pada layar 720p bagian bawah (tombol aksi) akan keluar layar. Tidak ada scroll dan tidak ada penyesuaian ukuran otomatis.
8. **Selama pemeriksaan berkas tidak ada indikator progres** — hanya baris log kecil. Tombol “Pilih…” dan “Konversi” tidak dinonaktifkan selama pemeriksaan berlangsung, sehingga pengguna bisa memilih berkas kedua / menekan konversi di tengah jalan dan hasilnya saling menimpa. Umpan balik berikutnya pun hanya berupa teks log di kotak kecil 9pt.
9. **Tidak ada pratinjau hasil** sebelum konfirmasi: nama berkas paket yang akan dibuat, jalur pasang (`/opt/…`, `/usr/bin/…`), dan perintah yang akan dibuat tidak ditampilkan — pengguna menyetujui secara buta. Ringkasan semacam ini (“Akan dibuat: misterdownloadmanager-0.6.1-1-x86_64.pkg.tar.zst → dipasang ke /opt/…”) sangat murah untuk ditambahkan.
10. **Dialog Perbarui membingungkan:** judul “Perbarui aplikasi” tetapi tombol utama tetap “Konversi & Tambahkan”; nama paket/tampil terisi dari aplikasi lama, tetapi versi/deskripsi/dependensi kosong — terlihat seperti data lama terhapus padahal memang menunggu berkas baru.
11. “Batal” membuang isian tanpa konfirmasi — kecil, tetapi menyebalkan setelah autofill terisi.

### File chooser

![File chooser bawaan Tk](audit-ui-ux/07-filechooser.png)

1. Mulai di direktori Home (bukan Downloads, tempat tarball/AppImage biasanya berada; juga tidak mengingat folder pilihan terakhir).
2. Labelnya Inggris (“Directory”, “File name”, “Open”, “Cancel”) di aplikasi yang seluruhnya berbahasa Indonesia.
3. Tema putih terang menabrak tema navy aplikasi; jendelanya kecil dan menampilkan folder tersembunyi (`.cache`, `.config`, …) sehingga Downloads harus dicari manual.
4. Ini keterbatasan widget Tk — solusinya memakai file chooser GTK/zenity, atau minimal `initialdir` ke Downloads dan mengingat folder terakhir.

---

## 8. Dialog konfirmasi

![Konfirmasi copot aplikasi](audit-ui-ux/10-confirm-uninstall.png)

### Yang sudah baik

- Teks konsekuensi jelas: “Aplikasinya tetap ada di perpustakaan dan bisa dipasang lagi.”

### Temuan

1. **Fokus default di “Yes”** (garis terang pada tombol Yes). Satu ketukan Enter/spasi yang tidak disengaja langsung mencopot aplikasi. Untuk aksi destruktif, fokus default yang aman adalah “Tidak/Batal”.
2. **Label Inggris “Yes/No”** di tengah UI berbahasa Indonesia (sama dengan file chooser).
3. Tombol dialog konfirmasi gaya garis-tipis-putih di atas hitam — kontras dan affordance-nya jauh di bawah tombol aplikasi sendiri, terasa seperti aplikasi lain.

---

## 9. Responsivitas & ukuran jendela

![Jendela ukuran minimum 940×620](audit-ui-ux/11-min-size.png)

1. Pada ukuran minimum, header rusak: subjudul “Kelola aplikasi Anda dengan mudah dan cepat” tertutup kotak cari, dan kotak cari menyusut sampai hanya ikonnya yang terlihat (placeholder tidak terbaca).
2. Sidebar tetap 254px (±27% lebar) tanpa mode ringkas ikon-saja.
3. Dekorasi lingkaran di pojok kiri bawah sidebar selalu terpotong jendela — elemen dekoratif yang terlihat seperti sisa render yang belum selesai.
4. Grid dipaksa minimal 2 kolom; kartu berukuran tetap 190px sehingga pada lebar kecil ruang terbuang.
5. Tidak ada mode “jendela menyempit → detail menjadi overlay” — panel detail selalu mengorbankan lebar grid.

---

## 10. Tipografi, warna, ikon, aksesibilitas

### Kontras (dihitung dari palet yang dipakai UI)

| Pasangan | Rasio | WCAG AA teks normal (≥4,5:1) |
|---|---|---|
| Teks utama `#f2f6fc` di atas latar `#0d1526` | 16,8:1 | ✅ |
| Teks sekunder `#9fb0c9` di atas latar | 8,3:1 | ✅ |
| Teks redup `#7186a5` di atas latar | 4,9:1 | ✅ pas-pasan |
| Teks redup `#7186a5` di atas panel `#14213c` | 4,3:1 | ❌ |
| Putih di atas biru primer `#2f7df6` | 3,9:1 | ❌ |
| Putih di atas `#4a90ff` (primer saat hover) | ±3,2:1 | ❌ makin buruk saat hover |
| Hijau pill `#3ecf8e` di atas `#12352b` | 6,7:1 | ✅ |
| Kuning pill `#f5b83d` di atas `#3a2c12` | 7,6:1 | ✅ |

Tombol primer “+ Tambah Aplikasi”, “Jalankan”, dan “Konversi & Tambahkan” memakai putih-di-atas-biru 3,9:1 untuk teks 11pt — di bawah AA. Gelapkan biru primer atau perbesar teksnya.

### Tipografi

- Subjudul merek “.tar.gz · AppImage · Flatpak → paket native terkelola” berukuran font 7 — praktis tidak terbaca dan terlihat seperti noise di bawah logo.
- Pill status 9pt, log 9pt, baris info 10pt — di bawah ambang nyaman; tidak ada penskalaan font mengikuti sistem.
- Campuran gaya: judul sans-bold besar terasa modern, tetapi isi (entry form, dialog sistem) tetap gaya Tk lama — dua dunia dalam satu aplikasi.

### Ikon

Lihat §1. Ringkasnya: glyph Unicode (`▦ ◷ ⬡ ♣ ▤ ⌕ ⚒ 🗑`) dirender berbeda-beda oleh font sistem, sebagian terbaca sebagai huruf. Emoji pada tombol aplikasi yang sama tampil monokrom kecil. Satu set ikon gambar yang konsisten adalah perbaikan berdampak terbesar kedua setelah overflow teks.

### Keyboard & screen reader

- **P0:** Tab pertama langsung mendarat di kotak pencarian; kartu aplikasi, item sidebar, dan semua tombol kustom (berbasis Canvas) tidak dibuat bisa difokus — tidak ada jalur keyboard untuk memilih aplikasi atau menjalankan aksi apa pun, dan tidak ada mnemonic (garis bawah huruf).
- Tidak ada indikator fokus yang terlihat pada kontrol (bingkai fokus entry tidak berubah saat fokus).
- Tombol-tombol Canvas hanya bereaksi terhadap klik mouse (kursor tangan saat hover adalah satu-satunya affordance, itu pun baik).
- Tidak ada tooltip di mana pun (ikon distro di pojok kiri bawah, `⋮` kartu, tombol folder), padahal beberapa kontrol kriptik.

---

## 11. Catatan alur & umpan balik

1. **Tidak ada progres visual** untuk pemeriksaan dan konversi berkas besar — hanya baris teks log di kotak kecil. Tambahkan progress bar tak tentu pada dialog + status bar utama, dan nonaktifkan kontrol yang relevan selama operasi berjalan.
2. **Selesai konversi tidak dirayakan:** dialog tertutup otomatis, pengguna dilempar kembali ke grid tanpa ringkasan “berhasil dibuat: …” / tombol “Buka folder hasil”. Panel log berisi kabar itu hanya sesaat sebelum dialognya hilang.
3. Status bar “Siap digunakan” dengan titik hijau selalu sama — selama operasi berjalan teksnya berganti, tetapi tidak ada spinner visual; pengguna yang tidak melihat status bar tidak tahu aplikasi sedang bekerja.
4. Operasi asinkron global (“busy”) mencegah operasi kedua tanpa penjelasan di UI mengapa klik tidak bereaksi.

---

## 12. Rekomendasi terurut (roadmap UX)

### P0 — sebelum dibagikan ke pengguna lain

1. Perbaiki overflow teks di semua permukaan Canvas: ukur lebar teks (`font.measure`), elipsis di tengah untuk nama berkas/path, elipsis di akhir untuk nama kartu, bungkus/paragraf untuk judul detail, dan batasi label sidebar. Uji dengan nama terpanjang (“MisterDownloadManager”, “Advanced Network Configuration”, “gnome-system-monitor-kde” adalah sampel gratis dari sistem sendiri).
2. Jadikan panel detail bisa digulir *dan* buat aksi utama selalu terlihat: tombol aksi menempel di bawah panel (sticky), atau panel digulir dengan scrollbar terlihat.
3. Sediakan akses keyboard: jadikan kartu/sidebar/tombol widget sungguhan (Button) atau beri `takefocus` + binding Enter/Space + skema panah; tampilkan cincin fokus; tambahkan Ctrl+F dan Esc untuk pencarian.

### P1 — putaran revisi berikutnya

4. Sederhanakan dialog Tambah: langkah 1 hanya “Pilih berkas” (dengan drag & drop ke jendela), langkah 2 ringkasan autofill + “Pengaturan lanjutan” terlipat (dependensi per distro hanya menampilkan distro tuan rumah secara default, format default = format distro sendiri, “pasang setelah konversi” tidak tercentang), langkah 3 pratinjau hasil sebelum konfirmasi.
5. Dialog konfirmasi kustom berbahasa Indonesia (“Ya, copot” / “Batal”), fokus default pada “Batal” untuk aksi destruktif.
6. Perbaiki pencarian ikon aplikasi sistem lewat tema ikon aktif (termasuk `/usr/share/icons/*/apps/**` dan direktori tema pengguna), dan beri warna avatar berdasarkan hash nama — bukan satu warna ungu untuk semua aplikasi sistem.
7. File chooser: pakai dialog GTK/zenity bertema gelap, mulai di Downloads/terakhir dipakai, label Indonesia.
8. Samakan kotak pencarian visual dengan widget teksnya; tambahkan tombol × untuk mengosongkan dan teks jumlah hasil.
9. Satu set ikon gambar untuk sidebar dan tombol; bedakan ikon “Copot dari Sistem” vs “Hapus dari Perpustakaan”; hapus `⋮` dekoratif atau hidupkan sebagai menu.
10. Scrollbar grid yang terlihat (atau fade di tepi bawah) + badge jumlah pada saringan sidebar; status bar bawah mengikuti konteks layar yang sedang dilihat.

### P2 — penyempurnaan

11. Gelapkan biru primer sampai kontras putih ≥4,5:1 (dan jangan lebih terang saat hover); naikkan teks redup di atas panel; minimum font 10–11pt untuk teks isi (subjudul merek saat ini 7pt).
12. Responsif: sidebar menjadi rel ikon <1100px, header menumpuk (judul → cari → tombol) pada lebar kecil, detail menjadi overlay dengan tombol tutup; hapus dekorasi lingkaran yang terpotong.
13. Daftar (list view) + sortir (nama/terbaru/jenis) di samping grid; sorot teks yang cocok pada hasil pencarian.
14. Layar sukses setelah konversi: toast/ringkasan berisi jalur paket hasil + tombol “Buka Folder” dan “Jalankan”, menggantikan dialog yang langsung hilang.
15. Tema terang mengikuti sistem (saat ini navy permanen) dan tooltip pada kontrol ikon. Konsistensi bahasa: semua dialog sistem (chooser, messagebox) berbahasa Indonesia.
16. Keadaan pertama kali: ilustrasi sederhana + tiga langkah singkat dan petunjuk seret berkas, menggantikan kehampaan layar kosong.

---

## Lampiran — layar yang diuji

| Berkas | Isi |
|---|---|
| `audit-ui-ux/00-design-reference.png` | Desain acuan |
| `audit-ui-ux/01-library.png` | Grid perpustakaan (nama kartu kepotong) |
| `audit-ui-ux/02-detail-overflow.png` | Panel detail (judul kepotong, tombol terakhir di bawah lipatan) |
| `audit-ui-ux/03-system-grid.png` | Grid “Terpasang di Sistem” (avatar ungu identik, nama kepotong) |
| `audit-ui-ux/04-search-empty.png` | Pencarian tanpa hasil |
| `audit-ui-ux/05-empty-library.png` | Perpustakaan kosong (instans terisolasi) |
| `audit-ui-ux/06-add-dialog.png` | Dialog tambah aplikasi (form kosong penuh) |
| `audit-ui-ux/07-filechooser.png` | File chooser bawaan |
| `audit-ui-ux/08-autofill.png` | Dialog setelah autofill |
| `audit-ui-ux/09-update-dialog.png` | Dialog perbarui aplikasi |
| `audit-ui-ux/10-confirm-uninstall.png` | Konfirmasi copot (fokus di “Yes”) |
| `audit-ui-ux/11-min-size.png` | Jendela 940×620 (header bertumpang) |
| `audit-ui-ux/12-system-detail.png` | Detail aplikasi sistem |

*Audit ini dilakukan dengan menjalankan aplikasi GUI-nya langsung (bukan melalui terminal/CLI) pada 31 Desember 2026 terhadap Convert2Native 2.1.0.*
