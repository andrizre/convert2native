#!/usr/bin/env python3
"""Tes Convert2Native: jalankan dengan `python3 -m unittest discover -s tests`."""
import gzip
import io
import os
import shutil
import struct
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CONVERT2NATIVE_HOME",
                      tempfile.mkdtemp(prefix="convert2native-test-"))
import convert2native as pn  # noqa: E402


def make_tarball(base: Path) -> Path:
    app = base / "halo-1.2.3"
    app.mkdir(parents=True)
    (app / "halo").write_text('#!/bin/sh\necho halo\n')
    (app / "halo").chmod(0o755)
    (app / "halo.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=HaloApp\n"
        "Comment=Aplikasi halo\nExec=halo %U\nIcon=halo\nCategories=Utility;\n")
    out = base / "halo-1.2.3-linux-x86_64.tar.gz"
    with tarfile.open(out, "w:gz") as tf:
        tf.add(app, arcname="halo-1.2.3")
    return out


def read_ar(data: bytes) -> dict:
    assert data[:8] == b"!<arch>\n"
    members, pos = {}, 8
    while pos < len(data):
        header = data[pos:pos + 60]
        name = header[:16].decode().strip()
        size = int(header[48:58])
        members[name] = data[pos + 60:pos + 60 + size]
        pos += 60 + size + (size % 2)
    return members


def read_rpm_header(data: bytes, offset: int):
    assert data[offset:offset + 3] == b"\x8e\xad\xe8"
    nindex, hsize = struct.unpack(">II", data[offset + 8:offset + 16])
    entries = {}
    store_start = offset + 16 + nindex * 16
    for i in range(nindex):
        tag, typ, off, count = struct.unpack(
            ">IIiI", data[offset + 16 + i * 16: offset + 32 + i * 16])
        entries[tag] = (typ, off, count)
    return entries, data[store_start:store_start + hsize], store_start + hsize


class TestInfer(unittest.TestCase):
    def test_filename(self):
        guess = pn.infer_from_filename(Path("Foo-Bar-2.0.1-x86_64.AppImage"))
        self.assertEqual(guess["name"], "foo-bar")
        self.assertEqual(guess["version"], "2.0.1")
        self.assertEqual(guess["arch"], "x86_64")

    def test_slug(self):
        self.assertEqual(pn.slugify("Halo App!"), "halo-app")

    def test_flatpak_metadata(self):
        meta = pn.parse_flatpak_metadata(
            "[Application]\nname=org.example.Halo\nruntime=org.freedesktop.Platform/x86_64/24.08\n"
            "command=halo\n")
        self.assertEqual(meta["Application.name"], "org.example.Halo")
        self.assertEqual(meta["Application.command"], "halo")


@unittest.skipUnless(shutil.which("zstd"), "butuh perintah zstd")
class TestConvertTar(unittest.TestCase):
    def test_all_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = make_tarball(base)
            result = pn.convert(source, ["deb", "rpm", "pkg"], base / "out",
                                log=lambda *_: None)
            paths = {r["format"]: Path(r["path"]) for r in result["results"]}
            self.assertEqual(set(paths), {"deb", "rpm", "pkg"})
            for path in paths.values():
                self.assertTrue(path.is_file() and path.stat().st_size > 0, path)
            self.assertIn("halo_1.2.3-1_amd64.deb", paths["deb"].name)

            # .deb: struktur ar + control + isi data
            members = read_ar(paths["deb"].read_bytes())
            self.assertEqual(members["debian-binary"], b"2.0\n")
            control = gzip.decompress(members["control.tar.gz"])
            with tarfile.open(fileobj=io.BytesIO(control)) as tf:
                text = tf.extractfile("./control").read().decode()
            self.assertIn("Package: halo", text)
            self.assertIn("Architecture: amd64", text)
            data = gzip.decompress(members["data.tar.gz"])
            with tarfile.open(fileobj=io.BytesIO(data)) as tf:
                names = tf.getnames()
                wrapper = tf.extractfile("./usr/bin/halo").read().decode()
            self.assertIn("./opt/halo/halo", names)
            self.assertIn("/opt/halo/halo", wrapper)

            # .rpm: lead + signature + header bisa dibaca balik
            rpm = paths["rpm"].read_bytes()
            self.assertEqual(rpm[:4], b"\xed\xab\xee\xdb")
            _sig, _store, after_sig = read_rpm_header(rpm, 96)
            after_sig += (-after_sig) % 8
            entries, store, _end = read_rpm_header(rpm, after_sig)
            typ, off, _count = entries[1000]           # NAME
            self.assertEqual(store[off:store.index(b"\x00", off)], b"halo")
            self.assertIn(1117, entries)               # BASENAMES

            # .pkg.tar.zst: .PKGINFO di depan
            import subprocess
            listing = subprocess.run(
                ["tar", "--zstd", "-tf", str(paths["pkg"])],
                capture_output=True, text=True)
            self.assertEqual(listing.returncode, 0, listing.stderr)
            self.assertTrue(listing.stdout.startswith(".PKGINFO"))
            self.assertIn("usr/bin/halo", listing.stdout)

    def test_source_tarball_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "proj-1.0"
            src.mkdir()
            (src / "CMakeLists.txt").write_text("cmake_minimum_required()")
            out = base / "proj-1.0.tar.gz"
            with tarfile.open(out, "w:gz") as tf:
                tf.add(src, arcname="proj-1.0")
            with self.assertRaises(pn.ConvertError):
                pn.convert(out, ["deb"], base / "out", log=lambda *_: None)

    def test_rootfs_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "rootfs"
            (root / "usr/bin").mkdir(parents=True)
            (root / "usr/bin/alat").write_text("#!/bin/sh\necho alat\n")
            (root / "usr/bin/alat").chmod(0o755)
            (root / "etc").mkdir()
            (root / "etc/alat.conf").write_text("x=1\n")
            out = base / "alat-3.0.tar.gz"
            with tarfile.open(out, "w:gz") as tf:
                tf.add(root / "usr", arcname="usr")
                tf.add(root / "etc", arcname="etc")
            result = pn.convert(out, ["deb"], base / "hasil", log=lambda *_: None)
            members = read_ar(Path(result["results"][0]["path"]).read_bytes())
            control = gzip.decompress(members["control.tar.gz"])
            with tarfile.open(fileobj=io.BytesIO(control)) as tf:
                self.assertIn("./conffiles", tf.getnames())


@unittest.skipUnless(shutil.which("zstd"), "butuh perintah zstd")
class TestAppImage(unittest.TestCase):
    def test_mock_appimage_extract(self):
        """AppImage tiruan yang menjawab --appimage-extract seperti aslinya."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            appimage = base / "Halo-2.0-x86_64.AppImage"
            appimage.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--appimage-extract\" ]; then\n"
                "  mkdir -p squashfs-root/usr/bin\n"
                "  printf '#!/bin/sh\\necho halo-appimage\\n' > squashfs-root/AppRun\n"
                "  chmod +x squashfs-root/AppRun\n"
                "  printf '[Desktop Entry]\\nType=Application\\nName=Halo\\n"
                "Exec=AppRun\\nIcon=halo\\nCategories=Utility;\\n' > squashfs-root/halo.desktop\n"
                "fi\n")
            appimage.chmod(0o755)
            result = pn.convert(appimage, ["deb", "pkg"], base / "out",
                                log=lambda *_: None)
            self.assertEqual(result["kind"], "appimage")
            deb = Path(result["results"][0]["path"])
            members = read_ar(deb.read_bytes())
            data = gzip.decompress(members["data.tar.gz"])
            with tarfile.open(fileobj=io.BytesIO(data)) as tf:
                names = tf.getnames()
                wrapper = tf.extractfile("./usr/bin/halo").read().decode()
            self.assertIn("./opt/halo/AppRun", names)
            self.assertIn('APPDIR="/opt/halo"', wrapper)


class TestFlatpakMissingTool(unittest.TestCase):
    def test_clear_error_without_ostree(self):
        import unittest.mock as mock
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "org.example.Halo.flatpak"
            bundle.write_bytes(b"\x00" * 64)
            with mock.patch.object(pn.shutil, "which", return_value=None):
                with self.assertRaises(pn.ConvertError) as ctx:
                    pn.extract_flatpak(bundle, Path(tmp) / "x")
            self.assertIn("ostree", str(ctx.exception))


@unittest.skipUnless(shutil.which("zstd"), "butuh perintah zstd")
class TestManager(unittest.TestCase):
    def test_distro_family(self):
        self.assertEqual(pn.distro_family('ID=ubuntu\nID_LIKE=debian\n'), "deb")
        self.assertEqual(pn.distro_family('ID=manjaro\nID_LIKE=arch\n'), "pkg")
        self.assertEqual(pn.distro_family('ID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n'), "rpm")
        self.assertEqual(pn.distro_family('ID=fedora\n'), "rpm")
        self.assertIsNone(pn.distro_family('ID=void\n'))

    def test_registry_roundtrip_and_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            os.environ["CONVERT2NATIVE_HOME"] = str(base / "home")
            source = make_tarball(base)
            result = pn.convert(source, ["deb", "rpm", "pkg"], base / "out",
                                log=lambda *_: None)
            entry = pn.register_app(result)
            self.assertEqual(entry["name"], "halo")
            self.assertEqual(entry["kind"], "tar")
            self.assertEqual(set(entry["packages"]), {"deb", "rpm", "pkg"})
            apps = pn.load_registry()
            self.assertEqual(len(apps), 1)
            # Perintah pasang/copot per keluarga distro
            deb_cmd = pn.install_command(entry, family="deb")
            self.assertIn("apt-get", deb_cmd)
            self.assertTrue(deb_cmd[-1].endswith(".deb"))
            pkg_cmd = pn.install_command(entry, family="pkg")
            self.assertIn("pacman", pkg_cmd)
            self.assertTrue(pkg_cmd[-1].endswith(".pkg.tar.zst"))
            self.assertIn("apt-get", pn.uninstall_command(entry, family="deb"))
            self.assertIn("pacman", pn.uninstall_command(entry, family="pkg"))
            # Paket yang hilang -> error jelas
            broken = dict(entry, packages={})
            with self.assertRaises(pn.ConvertError):
                pn.install_command(broken, family="deb")
            # Hapus dari perpustakaan
            self.assertTrue(pn.remove_from_library("halo"))
            self.assertEqual(pn.load_registry(), [])
            self.assertFalse(pn.remove_from_library("halo"))


class TestDeviceSetup(unittest.TestCase):
    def test_device_info_and_auto_settings(self):
        info = pn.device_info()
        for key in ("hostname", "os_name", "family", "arch", "cpu_model",
                    "ram_bytes", "tools"):
            self.assertIn(key, info)
        self.assertIn(info["arch"], ("x86_64", "aarch64"))
        settings = pn.auto_settings(info)
        self.assertTrue(settings["setup_done"])
        self.assertEqual(settings["arch"], info["arch"])
        if info["family"] in ("deb", "rpm", "pkg"):
            self.assertEqual(settings["formats"], [info["family"]])
        self.assertTrue(settings["out_dir"].endswith("convert2native-hasil"))
        self.assertIn("install.sh", pn.self_install_command())
        self.assertIn("convert2native", pn.self_uninstall_command("pkg"))

    def test_settings_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["CONVERT2NATIVE_HOME"] = str(Path(tmp) / "home")
            settings = pn.load_settings()  # setup otomatis pertama kali
            self.assertTrue(settings["setup_done"])
            settings["install_after"] = True
            pn.save_settings(settings)
            self.assertTrue(pn.load_settings()["install_after"])


class TestSecurity(unittest.TestCase):
    def test_symlink_traversal_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            outside = base / "outside"
            outside.mkdir()
            evil = base / "evil.tar.gz"
            with tarfile.open(evil, "w:gz") as tf:
                link = tarfile.TarInfo("app/link")
                link.type = tarfile.SYMTYPE
                link.linkname = str(outside)
                tf.addfile(link)
                data = b"pwned"
                info = tarfile.TarInfo("app/link/pwned.txt")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
                exe = tarfile.TarInfo("app/run")
                exe.size = 3
                exe.mode = 0o755
                tf.addfile(exe, io.BytesIO(b"#!/bin/sh\n"[:3]))
            extracted = pn.extract_tar(evil, base / "dest")
            self.assertFalse((outside / "pwned.txt").exists())
            self.assertTrue(extracted.warnings)

    def test_sanitize_line(self):
        self.assertEqual(pn.sanitize_line("Nama\nExec=jahat"), "Nama Exec=jahat")
        self.assertEqual(pn.sanitize_line("a\r\nb"), "a b")

    def test_doctor_report(self):
        report = pn.doctor_report()
        self.assertTrue(report)
        for item in report:
            self.assertIn("tool", item)
            if not item["present"]:
                self.assertTrue(item["install"])


class TestSelfUpdate(unittest.TestCase):
    def test_update_asset_per_family(self):
        assets = {
            "convert2native_2.5.0-1_all.deb": "https://x/deb",
            "convert2native-2.5.0-1.noarch.rpm": "https://x/rpm",
            "convert2native-2.5.0-1-any.pkg.tar.zst": "https://x/pkg",
            "convert2native-2.5.0-source.tar.gz": "https://x/src",
            "SHA256SUMS": "https://x/sums",
        }
        self.assertEqual(pn._update_asset(assets, "deb")[1], "https://x/deb")
        self.assertEqual(pn._update_asset(assets, "rpm")[1], "https://x/rpm")
        self.assertEqual(pn._update_asset(assets, "pkg")[1], "https://x/pkg")
        self.assertEqual(pn._update_asset(assets, None), ("", ""))


class TestLanguageAndSettings(unittest.TestCase):
    def test_tr_english_and_indonesian(self):
        pn.set_language("en")
        self.assertEqual(pn.tr("Semua Aplikasi"), "All Apps")
        self.assertEqual(pn.tr("Pasang Pembaruan"), "Install Update")
        pn.set_language("id")
        self.assertEqual(pn.tr("Semua Aplikasi"), "Semua Aplikasi")

    def test_auto_settings_defaults(self):
        settings = pn.auto_settings()
        self.assertEqual(settings["language"], "id")
        self.assertEqual(settings["theme"], "navy")
        self.assertFalse(settings["onboarded"])


class TestNativeToNative(unittest.TestCase):
    def _build_all(self, tmp):
        if not pn.shutil.which("zstd"):
            try:
                import zstandard  # noqa: F401
            except ImportError:
                self.skipTest("zstd tidak tersedia")
        meta = pn.PackageMeta(name="halo", display_name="HaloApp",
                              version="1.2.3", arch="all",
                              maintainer="Tes <tes@contoh.id>",
                              description="Aplikasi halo",
                              depends={"deb": ["python3", "python3-tk"],
                                       "rpm": ["python3", "python3-tkinter"],
                                       "pkg": ["python", "tk"]})
        staging = Path(tmp) / "staging"
        (staging / "usr/bin").mkdir(parents=True)
        script = staging / "usr/bin/halo"
        script.write_text("#!/bin/sh\necho halo\n")
        script.chmod(0o755)
        entries = pn.collect_files(staging)
        outs = {}
        for fmt, builder in pn.BUILDERS.items():
            out = Path(tmp) / meta.filename_for(fmt)
            builder(meta, staging, entries, out)
            outs[fmt] = out
        return outs

    def test_roundtrip_all_directions(self):
        with tempfile.TemporaryDirectory() as tmp:
            outs = self._build_all(tmp)
            for src_fmt, src in outs.items():
                info = pn.inspect_source(src)
                self.assertEqual(info["kind"], src_fmt)
                self.assertEqual(info["meta"]["name"], "halo")
                self.assertEqual(info["meta"]["version"], "1.2.3")
                self.assertEqual(info["meta"]["depends"]["deb"],
                                 ["python3", "python3-tk"])
                self.assertEqual(info["meta"]["depends"]["rpm"],
                                 ["python3", "python3-tkinter"])
                self.assertEqual(info["meta"]["depends"]["pkg"],
                                 ["python", "tk"])
                targets = [f for f in ("deb", "rpm", "pkg") if f != src_fmt]
                result = pn.convert(src, targets, Path(tmp) / f"out-{src_fmt}")
                self.assertEqual(len(result["results"]), 2)
                for item in result["results"]:
                    again = pn.inspect_source(Path(item["path"]))
                    self.assertEqual(again["kind"], item["format"])
                    self.assertEqual(again["meta"]["name"], "halo")

    def test_translate_depends_unknown_and_rpmlib(self):
        depends, unknown = pn.translate_depends(
            "rpm", ["python3-tkinter", "rpmlib(PayloadFilesHavePrefix) <= 4.0",
                    "paket-aneh >= 1.0"])
        self.assertEqual(depends["deb"], ["python3-tk", "paket-aneh"])
        self.assertEqual(unknown, ["paket-aneh"])


class TestNativeMatchWarning(unittest.TestCase):
    def test_matching_distro_warns(self):
        original = pn.distro_family
        try:
            pn.distro_family = lambda *a, **k: "pkg"
            self.assertIn("sudah native .pkg.tar.zst",
                          pn.native_match_warning("pkg"))
            self.assertIn("pacman -U", pn.native_match_warning("pkg"))
            self.assertIsNone(pn.native_match_warning("deb"))
            self.assertIsNone(pn.native_match_warning("tar"))
        finally:
            pn.distro_family = original


class TestInstallNativeFile(unittest.TestCase):
    def test_mismatched_distro_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            meta = pn.PackageMeta(name="halo", version="1.0.0", arch="all")
            staging = Path(tmp) / "staging"
            (staging / "usr/bin").mkdir(parents=True)
            (staging / "usr/bin/halo").write_text("#!/bin/sh\n")
            entries = pn.collect_files(staging)
            pkg = Path(tmp) / meta.filename_for("pkg")
            try:
                pn.build_pkg(meta, staging, entries, pkg)
            except Exception:
                self.skipTest("zstd tidak tersedia")
            original = pn.distro_family
            try:
                pn.distro_family = lambda *a, **k: "deb"
                with self.assertRaises(pn.ConvertError):
                    pn.install_native_file(pkg)
            finally:
                pn.distro_family = original


class TestCategories(unittest.TestCase):
    def test_has_update(self):
        self.assertTrue(pn.app_has_update(
            {"installed": True, "installed_version": "1.0.0-1",
             "version": "1.1.0", "release": "1"}))
        self.assertFalse(pn.app_has_update(
            {"installed": True, "installed_version": "1.1.0-1",
             "version": "1.1.0", "release": "1"}))
        self.assertFalse(pn.app_has_update(
            {"installed": False, "installed_version": None,
             "version": "1.1.0", "release": "1"}))

    def test_is_recent(self):
        import time as _time
        self.assertTrue(pn.app_is_recent({"added_at": int(_time.time())}))
        self.assertFalse(pn.app_is_recent(
            {"added_at": int(_time.time()) - 30 * 86400}))


class TestAudit301(unittest.TestCase):
    def test_no_update_when_system_newer(self):
        self.assertFalse(pn.app_has_update(
            {"installed": True, "installed_version": "2.0.0-1",
             "version": "1.0.0", "release": "1"}))
        self.assertTrue(pn.app_has_update(
            {"installed": True, "installed_version": "1.9.0-1",
             "version": "1.10.0", "release": "1"}))

    def test_cpio_namesize_zero_guard(self):
        header = b"070701" + b"0" * 104
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(pn._extract_cpio(header, Path(tmp)), [])

    def test_soft_wrap_camelcase(self):
        self.assertEqual(pn.soft_wrap_name("MisterDownloadManager"),
                         "Mister Download Manager")
        self.assertEqual(pn.soft_wrap_name("Halo"), "Halo")

    def test_install_native_no_entry_on_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            meta = pn.PackageMeta(name="halo", version="1.0.0", arch="all")
            staging = Path(tmp) / "staging"
            (staging / "usr/bin").mkdir(parents=True)
            (staging / "usr/bin/halo").write_text("#!/bin/sh\n")
            deb = Path(tmp) / meta.filename_for("deb")
            pn.build_deb(meta, staging, pn.collect_files(staging), deb)
            saved = (pn.distro_family, pn.install_app)
            os.environ["CONVERT2NATIVE_HOME"] = str(Path(tmp) / "home")
            try:
                pn.distro_family = lambda *a, **k: "deb"
                def cancelled(entry, log=lambda *_: None):
                    raise pn.ConvertError("dibatalkan pengguna")
                pn.install_app = cancelled
                with self.assertRaises(pn.ConvertError):
                    pn.install_native_file(deb)
                self.assertEqual(pn.load_registry(), [])
            finally:
                pn.distro_family, pn.install_app = saved
                os.environ.pop("CONVERT2NATIVE_HOME", None)


if __name__ == "__main__":
    unittest.main()
