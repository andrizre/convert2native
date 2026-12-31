| Release | License | Python |
|:---:|:---:|:---:|
| [![Release](https://img.shields.io/github/v/release/andrizre/convert2native)](https://github.com/andrizre/convert2native/releases) | [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) | [![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org) |

## Table of contents

| # | Section | What's inside |
|:---:|---|---|
| 1 | [Why Convert2Native?](#why-convert2native) | The problem, the meme, native vs the rest |
| 2 | [How it works](#how-it-works) | Diagram: source → inspect → build → manage |
| 3 | **[Install](#install)** ⬅ | One command, or download per distro |
| 4 | [Device & OS](#device--os--automatic-setup) | Automatic setup from your machine |
| 5 | [How to use](#how-to-use) | GUI, categories, CLI |
| 6 | [How each source is packed](#how-each-source-is-packed) | tar / AppImage / Flatpak / native |
| 7 | [Limitations to know](#limitations-to-know) | Honest limits |
| 8 | [Build from source](#build-from-source) | Dogfooding packages |
| 9 | [Contributing & security](#contributing--security) | How to help, report issues |
| 10 | [License](#license) | MIT |


# Convert2Native

[Bahasa Indonesia](README.id.md) · **English**

A Gear Lever-style Linux app manager — but for three sources at once:
**`.tar.gz`**, **`.AppImage`**, and **`.flatpak`** files are turned into
native packages, then managed from one library (install, run, remove,
update, roll back, see installed status):

| Output format | For distros | Install with |
|---|---|---|
| `.deb` | Debian, Ubuntu, Linux Mint, Pop!_OS | `sudo apt install ./name.deb` |
| `.rpm` | Fedora, RHEL, Rocky, openSUSE | `sudo dnf install ./name.rpm` |
| `.pkg.tar.zst` | Arch, Manjaro, EndeavourOS | `sudo pacman -U name.pkg.tar.zst` |

There is a GUI and a CLI. The three package builders are written from
scratch (pure Python, no third-party dependencies), so the app runs on any
distro with Python 3.10+ — no `dpkg-deb`, `rpmbuild`, or `makepkg` needed.

![Convert2Native main window](convert2native-gui.png)

![English + Dark Grey theme](convert2native-dark-grey.png)


## Why Convert2Native?

> **In one sentence:** apps you download as `.tar.gz`, `.AppImage`, or
> `.flatpak` live outside your system — Convert2Native turns them into
> **native packages** so your distro installs, updates, and removes them
> like any other app.

| | `.tar.gz` as-is | `.AppImage` as-is | `.flatpak` bundle | **Native package** |
|---|---|---|---|---|
| Menu entry + icon | ✗ manual | ✗ manual | needs Flatpak | ✓ automatic |
| Clean uninstall | ✗ leftover files | delete file, leftovers stay | needs Flatpak | ✓ package manager removes all |
| Dependencies | ✗ unchecked, fails at launch | bundled, duplicated per app | runtime download + sandbox | ✓ declared, shared system libraries |
| Updates | re-extract manually | swap file manually | Flatpak only | ✓ tracked, rollback to previous version |
| Works without extra runtime | ✓ | ✓ | ✗ | ✓ |

![Arch user seeing only .deb and .rpm downloads](docs/meme-arch-user.jpg)

*Every Arch user, every download page. Convert2Native exists so this
face never happens again — that `.deb` becomes a `.pkg.tar.zst` in one
click.*

Native wins because the **package manager owns the app**: it knows every
file, every dependency, and every version — so nothing is left behind,
nothing silently breaks, and one library (this app) manages everything you
converted: install, run, update from a new file, roll back, remove.

## How it works

```mermaid
flowchart LR
    A[".tar.gz"] --> D
    B[".AppImage"] --> D
    C[".flatpak"] --> D
    D["Inspect<br/>name, version, arch,<br/>icon, ELF dependencies"] --> E["Unpack safely<br/>tar: traversal-proof<br/>AppImage: unsquashfs<br/>Flatpak: OSTree checkout"]
    E --> F["Stage rootfs<br/>/opt/&lt;name&gt; + /usr/bin wrapper<br/>menu entry + icon"]
    F --> G["Pure-Python builders<br/>(no dpkg-deb/rpmbuild/makepkg)"]
    G --> H[".deb"]
    G --> I[".rpm"]
    G --> J[".pkg.tar.zst"]
    H --> K["Library<br/>registry + history"]
    I --> K
    J --> K
    K --> L["Install / run / update /<br/>rollback / remove<br/>via apt · dnf · pacman"]
```

Dependencies are detected from the binary's ELF `NEEDED` libraries that are
not bundled, then mapped to each distro's package names — so the native
package declares what it needs instead of failing at launch.

### Why three native formats if it is all Linux?

"Linux" is only the kernel. What you actually install software into is a
**distro** — a full operating system built around that kernel, with its own
package manager, repository, and conventions. The three big families grew
up independently in the 1990s and never merged their packaging:

| Family | Distros | Package | Manager | Origin |
|---|---|---|---|---|
| Debian | Debian, Ubuntu, Mint, Pop!_OS | `.deb` | `apt` / `dpkg` | Debian project, 1993 |
| Red Hat | Fedora, RHEL, Rocky, openSUSE* | `.rpm` | `dnf` / `rpm` | Red Hat, 1995 |
| Arch | Arch, Manjaro, EndeavourOS | `.pkg.tar.zst` | `pacman` | Arch Linux, 2002 |

\* openSUSE uses `.rpm` files with its own `zypper` manager.

A package is more than the app files: it carries metadata (name, version,
architecture), a **dependency list**, install/remove scripts, and file
ownership records — and each family defines all of that differently:

- **Format**: `.deb` is an `ar` archive, `.rpm` is a custom binary header +
  cpio payload, `.pkg.tar.zst` is a zstd-compressed tar. `apt` literally
  cannot read an `.rpm`.
- **Dependency names**: the same library is `libgtk-3-0` on Debian, `gtk3`
  on Fedora, and `gtk3` on Arch; Python's Tkinter is `python3-tk`,
  `python3-tkinter`, and `tk`. A package must name dependencies the way its
  own distro's repository does.
- **Conventions**: where files live, how services are registered, and how
  upgrades are handled differ per family.

The app binary inside can be identical — Convert2Native packs the same
payload three ways, translating the metadata and dependency names for each
family, so every distro's package manager can install, track, update, and
cleanly remove it.

### Native-to-native conversion

Already have a `.deb` but you are on Arch? Or an `.rpm` and you run Ubuntu?
Convert2Native also converts **between native formats** — `.deb` ↔ `.rpm`
↔ `.pkg.tar.zst` in any direction. It unpacks the source package, carries
over name/version/architecture/description, **translates dependency names**
to each distro family (`python3-tk` → `python3-tkinter` → `tk`), re-detects
library dependencies from the binaries, and repacks. If the package already matches your distro (e.g. `.pkg.tar.zst` on
Arch), the dialog warns you and offers **⚡ Install Directly** — the
original file is installed through your package manager and recorded in
the library, no terminal needed (`convert2native install-file <file>`
from the CLI). Maintainer scripts
(`postinst`, RPM scriptlets, Arch `.INSTALL`) are not carried over and are
reported as a warning; unknown dependency names pass through unchanged with
a warning so you can fix them in the dialog.

## Install

One command (detects your distro, downloads the latest package from GitHub
Release, verifies its SHA256, and installs it):

```bash
curl -fsSL https://raw.githubusercontent.com/andrizre/convert2native/main/install.sh | sh
```

Or download a package manually from
[GitHub Releases](https://github.com/andrizre/convert2native/releases):

```bash
# Debian/Ubuntu
sudo apt install ./convert2native_2.7.0-1_all.deb

# Fedora/RHEL
sudo dnf install ./convert2native-2.7.0-1.noarch.rpm

# Arch
sudo pacman -U convert2native-2.7.0-1-any.pkg.tar.zst
```

Remove it with `sudo apt remove convert2native` /
`sudo dnf remove convert2native` / `sudo pacman -R convert2native`.

It also runs without installing: `python3 src/convert2native.py` (GUI) or
`python3 src/convert2native.py convert ...` (CLI).

## Device & OS — automatic setup

The **Device & OS** sidebar menu (or click the distro pill at the bottom
left) shows this machine: hostname, distro + kernel, package family,
architecture, CPU, RAM, desktop/session, and available supporting tools.
Convert settings are prepared automatically from it and saved to
`~/.local/share/convert2native/settings.json`: output format matching your
distro, package architecture matching your machine, maintainer from your
git config, output folder `~/convert2native-hasil`. The Add App dialog uses
these as defaults, and your last choices are saved too.

From the terminal:

```bash
convert2native info             # device & OS info + settings
convert2native info --json      # JSON output
convert2native setup            # re-run automatic setup
convert2native install-command  # print the one-line install command
convert2native doctor           # check external tools + how to install them
convert2native update-check     # check GitHub for updates
convert2native update           # download + install the update directly
convert2native rollback <name>  # reinstall an older version from history
```

## How to use

### GUI

Launch `convert2native` from your app menu or terminal. The library is a
grid of app cards with icons, a filter sidebar (All / Installed / Not
Installed / AppImage / Flatpak / Tarball / System Apps), and search.

On first launch a wizard asks for your **language** (Bahasa Indonesia /
English) and **theme** (Navy / Dark Grey); change them later in the
*Appearance & Language* card on the Device & OS page. Updates install
directly from the app: **Device & OS → Check for Updates → Install Update**
(download + SHA256 verification + install). `.tar.gz`/`.AppImage`/`.flatpak`
files can also be opened from your file manager (right-click → Open With
Convert2Native) or via `convert2native file.tar.gz`.

Click **+ Add App**, pick the source file — metadata (name, version,
architecture, dependencies) is filled in from the file automatically —
review or edit as needed, tick the target formats and *Install to system
after converting*, then click **Convert & Add**. The app enters the library
and can be managed from its card/detail panel: **Run**, **Install/Update**,
**Remove from System**, **Update from New File**, **Open Package Folder**,
and **Remove from Library**. Installed status is read directly from your
distro package manager (dpkg/rpm/pacman), so it always matches the system.
GUI apps already installed on the system are shown too (*System Apps* menu)
and can be launched from here; removing them stays with your distro package
manager.

Library data lives in `~/.local/share/convert2native/registry.json` with
its icon cache.

### CLI

```bash
# All formats at once
convert2native convert Foo-1.2.3-x86_64.AppImage --out ./hasil

# Specific formats + manual metadata
convert2native convert foo.tar.gz --format deb,pkg --name foo --version 1.2.3 \
    --maintainer "Name <email@example.com>" --description "Foo app"

# Inspect contents & guessed metadata without packing (JSON output)
convert2native inspect Foo.flatpak
```

More options: `--arch x86_64|aarch64|all`, `--terminal` (app without a
window), `--depends-deb/--depends-rpm/--depends-pkg "a, b"`,
`--no-auto-deps`, `--license`, `--homepage`, `--release`. See
`convert2native convert --help`.

Conversions are recorded in the library automatically (disable with
`--no-register`); add `--install` to install right away. Manage the library
from the CLI:

```bash
convert2native list              # library apps + installed status
convert2native list --system     # + GUI apps installed on the system
convert2native install <name>    # install the native package for this distro
convert2native uninstall <name>  # remove from system (stays in library)
convert2native run <name>        # run the app
convert2native remove <name>     # remove from library only
```

## How each source is packed

- **`.tar.gz` / `.tar.xz` / `.tgz`** — three layouts are detected
  automatically: rootfs (`usr/`, `etc/`, `opt/` installed as-is, `etc/`
  becomes conffiles), prefix (`bin/`, `lib/`, `share/` mapped to `/usr`),
  and loose (payload goes to `/opt/<name>`, with a `/usr/bin/<name>`
  command + menu entry created). **Source-code** tarballs are rejected with
  a clear message — compile first; this packs ready binaries.
- **`.AppImage`** — unpacked (preferably with `unsquashfs` from
  squashfs-tools, without running the binary; otherwise
  `--appimage-extract` is used and warned about). Contents go to
  `/opt/<name>`, a `/usr/bin/<name>` wrapper runs `AppRun` with the correct
  `APPDIR`, and the icon + menu entry are installed.
- **`.flatpak`** — a `.flatpak` bundle is an OSTree static-delta, so
  unpacking needs `ostree` or `flatpak` installed
  (`sudo apt install ostree` / `sudo dnf install ostree` /
  `sudo pacman -S ostree`). App files (`files/`) go to `/opt/<name>`,
  icons/menu entries from `export/` are installed, and the wrapper sets
  `PATH`, `LD_LIBRARY_PATH`, and `XDG_DATA_DIRS`.

Dependencies are detected from the libraries the binary needs (ELF
`NEEDED`) that are **not** bundled, then mapped to each distro's package
names (e.g. `libgtk-3.so.0` → `libgtk-3-0` / `gtk3` / `gtk3`). Libraries
without a known mapping are reported so you can add them manually.

## Limitations to know

- **The Flatpak runtime is not included.** A `.flatpak` bundle only
  contains the app files; the runtime (e.g. `org.freedesktop.Platform`)
  cannot be bundled into a native package. Converted Flatpak packages only
  run where the needed libraries exist on the target system — check the
  detected dependency list before sharing. Apps that depend heavily on the
  Flatpak runtime are safer kept as Flatpaks.
- **AppImages keep carrying their own libraries** in `/opt/<name>` — that
  is how AppImages work; the native package adds system integration (menu,
  icon, clean uninstall via the package manager), not a smaller size.
- Output packages are **unsigned**. Local package managers install them
  from file fine; official repositories need distro maintainer signatures.
- Architecture follows the binary inside. An `x86_64` package will not run
  on ARM, and vice versa.

## Build from source

```bash
python3 -m unittest discover -s tests   # tests
./packaging/build-packages.sh           # package Convert2Native itself into dist/
```

The packaging script uses Convert2Native itself (dogfooding): it builds a
rootfs-layout tarball and converts it to `.deb`, `.rpm`, and
`.pkg.tar.zst` at once.

## Contributing & security

See `CONTRIBUTING.md` for development and `SECURITY.md` for reporting
vulnerabilities.

## License

MIT — see `LICENSE`.
