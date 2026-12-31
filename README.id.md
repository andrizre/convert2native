| Release | License | Python |
|:---:|:---:|:---:|
| [![Release](https://img.shields.io/github/v/release/andrizre/convert2native)](https://github.com/andrizre/convert2native/releases) | [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) | [![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org) |

## Daftar isi

| # | Bagian | Isinya |
|:---:|---|---|
| 1 | [Kenapa Convert2Native dibuat?](#kenapa-convert2native-dibuat) | Masalahnya, meme, native vs lainnya |
| 2 | [Cara kerja](#cara-kerja) | Diagram: sumber → inspeksi → bangun → kelola |
| 3 | **[Install](#install)** ⬅ | Satu perintah, atau unduh per distro |
| 4 | [Perangkat & OS](#perangkat--os--setup-otomatis) | Setup otomatis dari mesinmu |
| 5 | [Cara pakai](#cara-pakai) | GUI, kategori, CLI |
| 6 | [Bagaimana tiap sumber dikemas](#bagaimana-tiap-sumber-dikemas) | tar / AppImage / Flatpak / native |
| 7 | [Batasan yang perlu diketahui](#batasan-yang-perlu-diketahui) | Batasan jujur |
| 8 | [Bangun dari source](#bangun-dari-source) | Paket dogfooding |
| 9 | [Kontribusi & keamanan](#kontribusi--keamanan) | Cara membantu, lapor masalah |
| 10 | [Lisensi](#lisensi) | MIT |


# Convert2Native

**Bahasa Indonesia** · [English](README.md)

Aplikasi Linux pengelola aplikasi ala Gear Lever — tapi untuk tiga sumber
sekaligus: **`.tar.gz`**, **`.AppImage`**, dan **`.flatpak`** diubah menjadi
paket native, lalu dikelola dari satu perpustakaan (pasang, jalankan, copot,
perbarui, lihat status terpasang):

| Format hasil | Untuk distro | Cara pasang |
|---|---|---|
| `.deb` | Debian, Ubuntu, Linux Mint, Pop!_OS | `sudo apt install ./nama.deb` |
| `.rpm` | Fedora, RHEL, Rocky, openSUSE | `sudo dnf install ./nama.rpm` |
| `.pkg.tar.zst` | Arch, Manjaro, EndeavourOS | `sudo pacman -U nama.pkg.tar.zst` |

Ada GUI dan CLI. Builder ketiga format ditulis sendiri (pure Python, tanpa
dependensi pihak ketiga), jadi aplikasi ini jalan di distro mana pun yang
punya Python 3.10+ — tidak perlu `dpkg-deb`, `rpmbuild`, atau `makepkg`.

![Tampilan convert2native](convert2native-gui.png)

![English + Dark Grey](convert2native-dark-grey.png)


## Kenapa Convert2Native dibuat?

> **Satu kalimat:** aplikasi yang kamu unduh sebagai `.tar.gz`, `.AppImage`,
> atau `.flatpak` hidup di luar sistemmu — Convert2Native mengubahnya jadi
> **paket native** supaya distromu memasang, memperbarui, dan mencopotnya
> seperti aplikasi lain.

| | `.tar.gz` apa adanya | `.AppImage` apa adanya | bundle `.flatpak` | **Paket native** |
|---|---|---|---|---|
| Entri menu + ikon | ✗ manual | ✗ manual | butuh Flatpak | ✓ otomatis |
| Copot bersih | ✗ berkas sisa | hapus berkas, sisa tertinggal | butuh Flatpak | ✓ package manager menghapus semua |
| Dependensi | ✗ tidak dicek, gagal saat jalan | terbundel, duplikat tiap aplikasi | unduh runtime + sandbox | ✓ terdeklarasi, pustaka sistem bersama |
| Pembaruan | ekstrak ulang manual | tukar berkas manual | hanya Flatpak | ✓ tercatat, rollback ke versi lama |
| Jalan tanpa runtime tambahan | ✓ | ✓ | ✗ | ✓ |

![Pengguna Arch melihat unduhan hanya .deb dan .rpm](docs/meme-arch-user.jpg)

*Setiap pengguna Arch, di setiap halaman unduhan. Convert2Native ada
supaya wajah ini tidak terulang — `.deb` itu jadi `.pkg.tar.zst` dalam
satu klik.*

Native menang karena **package manager yang memiliki aplikasinya**: ia tahu
setiap berkas, setiap dependensi, setiap versi — jadi tidak ada yang
tertinggal, tidak ada yang diam-diam rusak, dan satu perpustakaan (aplikasi
ini) mengelola semua hasil konversimu: pasang, jalankan, perbarui dari
berkas baru, rollback, copot.

## Cara kerja

```mermaid
flowchart LR
    A[".tar.gz"] --> D
    B[".AppImage"] --> D
    C[".flatpak"] --> D
    D["Inspeksi<br/>nama, versi, arsitektur,<br/>ikon, dependensi ELF"] --> E["Bongkar aman<br/>tar: anti-traversal<br/>AppImage: unsquashfs<br/>Flatpak: checkout OSTree"]
    E --> F["Susun rootfs<br/>/opt/&lt;name&gt; + wrapper /usr/bin<br/>entri menu + ikon"]
    F --> G["Builder pure-Python<br/>(tanpa dpkg-deb/rpmbuild/makepkg)"]
    G --> H[".deb"]
    G --> I[".rpm"]
    G --> J[".pkg.tar.zst"]
    H --> K["Perpustakaan<br/>registry + riwayat"]
    I --> K
    J --> K
    K --> L["Pasang / jalankan / perbarui /<br/>rollback / copot<br/>via apt · dnf · pacman"]
```

Dependensi dideteksi dari pustaka ELF `NEEDED` binary yang tidak ikut
terbundel, lalu dipetakan ke nama paket tiap distro — jadi paket native-nya
mendeklarasikan kebutuhannya, bukan gagal saat dijalankan.

### Kenapa tiga format native kalau sama-sama Linux?

"Linux" itu hanya kernel-nya. Tempat kamu memasang aplikasi sebenarnya
adalah **distro** — sistem operasi utuh yang dibangun di sekitar kernel
itu, dengan package manager, repositori, dan konvensinya sendiri. Tiga
keluarga besar distro tumbuh sendiri-sendiri sejak 1990-an dan tidak pernah
menyatukan format paketnya:

| Keluarga | Distro | Paket | Manager | Asal |
|---|---|---|---|---|
| Debian | Debian, Ubuntu, Mint, Pop!_OS | `.deb` | `apt` / `dpkg` | proyek Debian, 1993 |
| Red Hat | Fedora, RHEL, Rocky, openSUSE* | `.rpm` | `dnf` / `rpm` | Red Hat, 1995 |
| Arch | Arch, Manjaro, EndeavourOS | `.pkg.tar.zst` | `pacman` | Arch Linux, 2002 |

\* openSUSE memakai berkas `.rpm` dengan manager-nya sendiri, `zypper`.

Paket itu bukan cuma berkas aplikasinya: ada metadata (nama, versi,
arsitektur), **daftar dependensi**, skrip pasang/copot, dan catatan
kepemilikan berkas — dan tiap keluarga mendefinisikan semuanya secara
berbeda:

- **Format**: `.deb` adalah arsip `ar`, `.rpm` header biner khusus +
  payload cpio, `.pkg.tar.zst` tar terkompresi zstd. `apt` secara harfiah
  tidak bisa membaca `.rpm`.
- **Nama dependensi**: pustaka yang sama bernama `libgtk-3-0` di Debian,
  `gtk3` di Fedora, `gtk3` di Arch; Tkinter Python bernama `python3-tk`,
  `python3-tkinter`, dan `tk`. Paket harus menyebut dependensi sesuai nama
  di repositori distronya sendiri.
- **Konvensi**: letak berkas, cara mendaftarkan service, dan cara upgrade
  berbeda tiap keluarga.

Binary aplikasinya sendiri bisa sama persis — Convert2Native mengemas
payload yang sama dengan tiga cara, menerjemahkan metadata dan nama
dependensinya untuk tiap keluarga, supaya package manager tiap distro bisa
memasang, melacak, memperbarui, dan mencopotnya dengan bersih.

### Konversi native-ke-native

Sudah punya `.deb` tapi kamu di Arch? Atau `.rpm` padahal pakai Ubuntu?
Convert2Native juga mengonversi **antar format native** — `.deb` ↔ `.rpm`
↔ `.pkg.tar.zst` ke segala arah. Paket sumber dibongkar, nama/versi/
arsitektur/deskripsinya dibawa, **nama dependensinya diterjemahkan** ke tiap
keluarga distro (`python3-tk` → `python3-tkinter` → `tk`), dependensi
pustaka dideteksi ulang dari binary-nya, lalu dikemas ulang. Bila paketnya sudah cocok dengan distromu (mis. `.pkg.tar.zst` di
Arch), dialog memperingatkan dan menawarkan **⚡ Pasang Langsung** —
berkas aslinya dipasang lewat package manager dan dicatat di
perpustakaan, tanpa terminal (`convert2native install-file <berkas>`
dari CLI). Skrip
maintainer (`postinst`, scriptlet RPM, `.INSTALL` Arch) tidak ikut
dikonversi dan dilaporkan sebagai peringatan; nama dependensi yang belum
dikenal diteruskan apa adanya dengan peringatan supaya bisa kamu perbaiki
di dialog.

<a id="install"></a>

## Install (Pasang Convert2Native)

Satu perintah (mendeteksi distro, mengunduh paket terbaru dari GitHub
Release, memverifikasi SHA256, lalu memasangnya):

```bash
curl -fsSL https://raw.githubusercontent.com/andrizre/convert2native/main/install.sh | sh
```

Atau unduh paketnya manual dari
[GitHub Release](https://github.com/andrizre/convert2native/releases):

```bash
# Debian/Ubuntu
sudo apt install ./convert2native_2.7.0-1_all.deb

# Fedora/RHEL
sudo dnf install ./convert2native-2.7.0-1.noarch.rpm

# Arch
sudo pacman -U convert2native-2.7.0-1-any.pkg.tar.zst
```

Copot: `sudo apt remove convert2native` / `sudo dnf remove convert2native` /
`sudo pacman -R convert2native`.

Tanpa pasang pun bisa: `python3 src/convert2native.py` (GUI) atau
`python3 src/convert2native.py convert ...` (CLI).

## Perangkat & OS — setup otomatis

Menu **Perangkat & OS** di sidebar (atau klik pill distro di kiri bawah)
menampilkan informasi perangkat ini: hostname, distro + kernel, keluarga
paket, arsitektur, CPU, RAM, desktop/sesi, dan alat pendukung yang tersedia.
Dari situ pengaturan convert disiapkan otomatis dan tersimpan di
`~/.local/share/convert2native/settings.json`: format hasil sesuai distro,
arsitektur paket sesuai mesin, maintainer dari konfigurasi git, folder hasil
`~/convert2native-hasil`. Dialog Tambah Aplikasi memakai pengaturan ini
sebagai default, dan pilihan terakhir yang kamu ubah ikut tersimpan.

Dari terminal:

```bash
convert2native info             # informasi perangkat & OS + pengaturan
convert2native info --json      # keluaran JSON
convert2native setup            # setup ulang pengaturan otomatis
convert2native install-command  # tampilkan perintah install satu baris
convert2native doctor           # cek alat eksternal + perintah pasangnya
convert2native update-check     # cek pembaruan di GitHub
convert2native update           # unduh + pasang pembaruan langsung
convert2native rollback <nama>  # pasang kembali versi lama dari riwayat
```

## Cara pakai

### GUI

Jalankan `convert2native` dari menu aplikasi atau terminal. Tampilannya
perpustakaan aplikasi berbentuk grid kartu berikon dengan sidebar saringan
(Semua / Terpasang / Belum Terpasang / AppImage / Flatpak / Tarball /
Aplikasi Sistem) dan pencarian.

Saat pertama dibuka, wizard meminta pilihan **bahasa** (Bahasa Indonesia /
English) dan **tema** (Navy / Dark Grey); bisa diganti lagi di kartu
*Tampilan & Bahasa* pada halaman Perangkat & OS. Pembaruan dipasang langsung
dari aplikasi: **Perangkat & OS → Cek Pembaruan → Pasang Pembaruan**
(unduh + verifikasi SHA256 + pasang). Berkas `.tar.gz`/`.AppImage`/`.flatpak`
juga bisa dibuka dari file manager (klik kanan → Buka dengan Convert2Native)
atau `convert2native berkas.tar.gz`.

Klik **+ Tambah Aplikasi**, pilih berkas sumber — metadata (nama, versi,
arsitektur, dependensi) terisi otomatis dari isi berkasnya — periksa/ubah
seperlunya, centang format tujuan dan *Pasang ke sistem setelah konversi*,
lalu klik **Konversi & Tambahkan**. Aplikasinya masuk perpustakaan dan bisa
dikelola dari kartu/detailnya: **Jalankan**, **Pasang/Perbarui**, **Copot dari
Sistem**, **Perbarui dari Berkas Baru**, **Buka Folder Paket**, dan **Hapus
dari Perpustakaan**. Status terpasang dibaca langsung dari package manager
distro (dpkg/rpm/pacman), jadi selalu sesuai keadaan sistem. Aplikasi GUI
yang sudah terpasang di sistem juga ditampilkan (menu *Aplikasi Sistem*)
dan bisa dijalankan dari sini; mencopotnya tetap lewat package manager distro.

Data perpustakaan tersimpan di `~/.local/share/convert2native/registry.json`
beserta cache ikonnya.

### CLI

```bash
# Semua format sekaligus
convert2native convert Foo-1.2.3-x86_64.AppImage --out ./hasil

# Format tertentu + metadata manual
convert2native convert foo.tar.gz --format deb,pkg --name foo --version 1.2.3 \
    --maintainer "Nama <email@contoh.id>" --description "Aplikasi Foo"

# Lihat isi & tebakan metadata tanpa mengemas (keluaran JSON)
convert2native inspect Foo.flatpak
```

Opsi lain: `--arch x86_64|aarch64|all`, `--terminal` (aplikasi tanpa jendela),
`--depends-deb/--depends-rpm/--depends-pkg "a, b"`, `--no-auto-deps`,
`--license`, `--homepage`, `--release`. Lihat `convert2native convert --help`.

Hasil konversi otomatis tercatat di perpustakaan (matikan dengan
`--no-register`); tambah `--install` untuk langsung memasangnya. Mengelola
perpustakaan dari CLI:

```bash
convert2native list              # daftar aplikasi + status terpasang
convert2native list --system     # + aplikasi GUI yang terpasang di sistem
convert2native install <nama>    # pasang paket native untuk distro ini
convert2native uninstall <nama>  # copot dari sistem (tetap di perpustakaan)
convert2native run <nama>        # jalankan aplikasi
convert2native remove <nama>     # hapus dari perpustakaan saja
```

## Bagaimana tiap sumber dikemas

- **`.tar.gz` / `.tar.xz` / `.tgz`** — tiga layout dikenali otomatis:
  rootfs (`usr/`, `etc/`, `opt/` dipasang apa adanya, `etc/` jadi conffiles),
  prefix (`bin/`, `lib/`, `share/` dipetakan ke `/usr`), dan longgar (payload
  masuk `/opt/<nama>`, dibuatkan perintah di `/usr/bin/<nama>` + entri menu).
  Tarball **source code** ditolak dengan pesan jelas — compile dulu, yang
  dikemas di sini binary yang sudah jadi.
- **`.AppImage`** — dibongkar (diutamakan `unsquashfs` dari squashfs-tools,
  tanpa menjalankan binary; bila tidak ada, dipakai `--appimage-extract` dan
  itu diperingatkan). Isinya masuk `/opt/<nama>`, wrapper `/usr/bin/<nama>`
  menjalankan `AppRun` dengan `APPDIR` yang benar, ikon + entri menu dipasang.
- **`.flatpak`** — bundle `.flatpak` adalah OSTree static-delta, jadi
  pembongkarannya butuh `ostree` atau `flatpak` terpasang
  (`sudo apt install ostree` / `sudo dnf install ostree` /
  `sudo pacman -S ostree`). Berkas aplikasi (`files/`) masuk `/opt/<nama>`,
  ikon/entri menu dari `export/` dipasang, wrapper mengatur `PATH`,
  `LD_LIBRARY_PATH`, dan `XDG_DATA_DIRS`.

Dependensi dideteksi dari pustaka yang dibutuhkan binary (ELF `NEEDED`) yang
**tidak** ikut terbundel, lalu dipetakan ke nama paket tiap distro
(mis. `libgtk-3.so.0` → `libgtk-3-0` / `gtk3` / `gtk3`). Pustaka yang belum
dikenal pemetaannya dilaporkan supaya bisa ditambahkan manual.

## Batasan yang perlu diketahui

- **Runtime Flatpak tidak ikut.** Bundle `.flatpak` hanya berisi berkas
  aplikasinya; runtime (mis. `org.freedesktop.Platform`) tidak bisa dibundel
  ke paket native. Paket hasil konversi Flatpak hanya akan jalan bila pustaka
  yang dibutuhkan tersedia di sistem tujuan — cek daftar dependensi hasil
  deteksi sebelum membagikannya. Aplikasi yang sangat bergantung pada runtime
  Flatpak lebih aman tetap dipasang sebagai Flatpak.
- **AppImage tetap membawa pustakanya sendiri** di `/opt/<nama>` — itu memang
  cara AppImage bekerja; paket native-nya memberi integrasi sistem (menu,
  ikon, uninstall bersih lewat package manager), bukan mengecilkan ukuran.
- Paket hasil **tidak ditandatangani** (unsigned). Package manager lokal tetap
  bisa memasangnya dari berkas; untuk repositori resmi perlu tanda tangan
  maintainer distro.
- Arsitektur mengikuti binary di dalamnya. Paket `x86_64` tidak akan jalan di
  ARM, dan sebaliknya.

## Bangun dari source

```bash
python3 -m unittest discover -s tests   # tes
./packaging/build-packages.sh           # paketkan Convert2Native sendiri ke dist/
```

Skrip packaging itu memakai Convert2Native sendiri (dogfooding): menyusun
tarball layout rootfs lalu mengonversinya menjadi `.deb`, `.rpm`, dan
`.pkg.tar.zst` sekaligus.

## Kontribusi & keamanan

Lihat `CONTRIBUTING.md` untuk pengembangan dan `SECURITY.md` untuk
melaporkan kerentanan.

## Lisensi

MIT — lihat `LICENSE`.
