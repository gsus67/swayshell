import ast
import contextlib
import io
import json
import os
import platform
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

MODULE = ROOT / "shell/modules/startmenu"
sys.path.insert(0, str(MODULE))
import android
import android_handler
import maintenance


def manifest(package):
    """A minimal binary AndroidManifest.xml: a string pool and the <manifest> element."""
    strings = ["package", package]
    offsets, pool = b"", b""
    for text in strings:
        offsets += struct.pack("<I", len(pool))
        pool += struct.pack("<H", len(text)) + text.encode("utf-16-le") + b"\0\0"
    pool += b"\0" * (-len(pool) % 4)
    start = 28 + len(offsets)
    strings_chunk = (struct.pack("<HHIIIIII", 1, 28, start + len(pool), len(strings), 0, 0, start, 0)
                     + offsets + pool)
    element = (struct.pack("<HHIII", 0x0102, 16, 56, 1, 0xFFFFFFFF)
               + struct.pack("<IIHHHHHH", 0xFFFFFFFF, 0xFFFFFFFF, 20, 20, 1, 0, 0, 0)
               + struct.pack("<IIIHBBI", 0xFFFFFFFF, 0, 1, 8, 0, 3, 1))
    body = strings_chunk + element
    return struct.pack("<HHI", 3, 8, 8 + len(body)) + body


STOP_CONTAINER = ["/usr/bin/sudo", "--", "/usr/bin/systemctl", "stop", "waydroid-container.service"]


class AndroidTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.state = self.directory / "state"
        self.state.mkdir()
        self.waydroid = self.directory / "waydroid-binary"
        self.waydroid.touch()
        self.said = []
        self.patch(android, "STATE", self.state)
        self.patch(android.task_progress, "active", return_value=None)
        environment = patch.dict(os.environ, {"XDG_DATA_HOME": str(self.directory / "data")})
        environment.start()
        self.addCleanup(environment.stop)

    def patch(self, target, name, *args, **kwargs):
        patcher = patch.object(target, name, *args, **kwargs)
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def host(self):
        return android.Host(
            elevate=lambda command: command,
            held=contextlib.nullcontext,
            install_command=lambda: ["install-waydroid"],
            removal_command=lambda: ["remove-waydroid"],
            preview=lambda commands: "",
            say=self.said.append,
        )

    def apk(self, *names, package="org.example.app", name="app.apk"):
        path = self.directory / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("AndroidManifest.xml", manifest(package))
            for entry in names:
                archive.writestr(entry, b"")
        return str(path)


class InitTest(AndroidTest):
    def test_init_downloads_only_from_the_approved_channels(self):
        for variant, kind in (("", "VANILLA"), ("gapps", "GAPPS")):
            with self.subTest(kind):
                self.assertEqual(android.init_command(variant), [
                    "/usr/bin/sudo", "--", "/usr/bin/env", "PYTHONUNBUFFERED=1", "/usr/bin/waydroid", "init",
                    "-f", "-c", "https://ota.waydro.id/system","-v", "https://ota.waydro.id/vendor", "-s", kind,
                ])

    def test_update_refuses_a_stored_channel_of_another_site(self):
        configuration = self.state / "waydroid.cfg"
        configuration.write_text("[waydroid]\nsystem_ota = https://ota.waydro.id/system/x\n"
                                 "vendor_ota = https://example.org/vendor\n", encoding="utf-8")
        self.assertFalse(android.official_channels())
        configuration.write_text(configuration.read_text(encoding="utf-8").replace(
            "example.org", "ota.waydro.id"), encoding="utf-8")
        self.assertTrue(android.official_channels())

    def test_init_without_images_is_a_failure(self):
        self.patch(android, "WAYDROID", str(self.waydroid))
        self.patch(android, "blocker", return_value="")
        self.patch(android.shutil, "disk_usage").return_value.free = android.FREE_BYTES_NEEDED
        self.patch(android, "only_nvidia", return_value=False)
        self.patch(android, "confirm", return_value=True)
        download = self.patch(android, "download", return_value=0)
        session = self.patch(android, "configure_session")
        self.patch(android, "stop_session")
        self.patch(android, "run_elevated", return_value=0)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(android.install("", self.host()), 1)
        download.assert_called_once()
        session.assert_not_called()
        self.assertEqual(self.said, ["startmenu.android_no_images"])


class VariantTest(AndroidTest):
    """Images that stayed from a former install, and the variant asked for now."""

    def setUp(self):
        super().setUp()
        (self.state / "images").mkdir()
        self.images = [self.state / "images" / name for name in ("system.img", "vendor.img")]
        for image in self.images:
            image.write_bytes(b"old")
        self.patch(android, "WAYDROID", str(self.waydroid))
        self.patch(android, "blocker", return_value="")
        self.disk = self.patch(android.shutil, "disk_usage")
        self.disk.return_value.free = android.FREE_BYTES_NEEDED
        self.patch(android, "only_nvidia", return_value=False)
        self.confirm = self.patch(android, "confirm", return_value=True)
        self.patch(android, "stop_session")
        self.patch(android, "configure_session", return_value=True)
        self.patch(android.android_handler, "configure")
        self.download = self.patch(android, "download", return_value=0)
        self.elevated = self.patch(android, "run_elevated", return_value=0)

    def store(self, kind, off=True, root="https://ota.waydro.id", dates=("5", "5")):
        properties = "[properties]\nwaydroid.updater.disabled = true\n" if off else ""
        noted = "".join(f"{name}_datetime = {date}\n"
                        for name, date in zip(("system", "vendor"), dates, strict=True) if date is not None)
        (self.state / "waydroid.cfg").write_text(
            f"[waydroid]\nsystem_ota = {root}/system/lineage/waydroid_x86_64/{kind}.json\n"
            f"vendor_ota = {root}/vendor/waydroid_x86_64/MAINLINE.json\n{noted}{properties}", encoding="utf-8")

    def install(self, variant):
        def downloaded(host, command):
            for image in self.images:
                image.write_bytes(b"new")
            return 0

        self.download.side_effect = downloaded
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(android.install(variant, self.host()), 0)
        return [call.args[1] for call in self.elevated.call_args_list], printed.getvalue()

    def test_the_other_variant_is_replaced(self):
        for stored, variant in (("VANILLA", "gapps"), ("GAPPS", "")):
            with self.subTest(stored):
                self.store(stored)
                self.elevated.reset_mock()
                self.download.reset_mock()
                commands, _printed = self.install(variant)
                self.assertEqual(commands, [android.prepare_command([str(image) for image in self.images])])
                self.assertEqual(self.download.call_args.args[1], android.init_command(variant))

    def test_a_failed_association_is_said_apart_from_the_installation(self):
        self.store("GAPPS")
        for failure in (OSError("read only"), subprocess.CalledProcessError(1, "xdg-mime")):
            with self.subTest(type(failure).__name__):
                self.said.clear()
                self.patch(android.android_handler, "configure", side_effect=failure)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(android.install("gapps", self.host()), 1)
                self.assertEqual(self.said, ["startmenu.android_association_failed"])

    def test_the_same_variant_is_not_downloaded_again(self):
        self.store("GAPPS")
        commands, _printed = self.install("gapps")
        self.assertEqual(commands, [])
        self.download.assert_not_called()

    def test_missing_images_are_downloaded_again_without_the_stored_dates(self):
        for missing in (self.images, self.images[:1]):
            with self.subTest(len(missing)):
                self.store("GAPPS")
                for image in missing:
                    image.unlink()
                self.elevated.reset_mock()
                self.download.reset_mock()
                commands, printed = self.install("gapps")
                self.assertEqual(commands, [android.prepare_command([str(image) for image in self.images])])
                self.assertEqual(self.download.call_args.args[1], android.init_command("gapps"))
                self.assertNotIn(android.t("startmenu.android_replace"), printed)

    def test_a_download_cut_while_extracting_is_downloaded_again(self):
        # Both files are there, the vendor one half written: only the missing date tells.
        for dates in (("5", "0"), ("5", None), ("0", "0")):
            with self.subTest(dates):
                self.store("GAPPS", dates=dates)
                self.elevated.reset_mock()
                self.download.reset_mock()
                commands, printed = self.install("gapps")
                self.assertEqual(commands, [android.prepare_command([str(image) for image in self.images])])
                self.assertEqual(self.download.call_args.args[1], android.init_command("gapps"))
                self.assertNotIn(android.t("startmenu.android_replace"), printed)

    def test_without_room_the_old_images_are_not_deleted(self):
        self.disk.return_value.free = android.FREE_BYTES_NEEDED - 1
        for stored, dates in (("VANILLA", ("5", "5")), ("GAPPS", ("5", "0"))):
            with self.subTest(stored):
                self.store(stored, dates=dates)
                self.said.clear()
                self.assertEqual(android.install("gapps", self.host()), 1)
                self.assertEqual(self.said, ["startmenu.android_no_space"])
                self.confirm.assert_not_called()
                self.elevated.assert_not_called()
                self.download.assert_not_called()
                self.assertTrue(all(image.exists() for image in self.images))

    def test_a_download_cancelled_before_the_channels_is_downloaded_again(self):
        # What the preparation wrote is all there is: both images are there, maybe half written.
        for variant in ("", "gapps"):
            with self.subTest(variant):
                (self.state / "waydroid.cfg").write_text(
                    "[properties]\nwaydroid.updater.disabled = true\n", encoding="utf-8")
                self.elevated.reset_mock()
                self.download.reset_mock()
                commands, _printed = self.install(variant)
                self.assertEqual(commands, [android.prepare_command([str(image) for image in self.images])])
                self.assertEqual(self.download.call_args.args[1], android.init_command(variant))

    def test_nothing_to_download_needs_no_room(self):
        self.disk.return_value.free = 0
        self.store("GAPPS")
        self.install("gapps")
        self.assertEqual(self.said, [])

    def test_a_launcher_of_another_stops_before_anything(self):
        launcher = android_handler.desktop_path()
        launcher.parent.mkdir(parents=True)
        launcher.write_text("[Desktop Entry]\nExec=/usr/bin/true\n", encoding="utf-8")
        self.store("VANILLA")
        self.assertEqual(android.install("gapps", self.host()), 1)
        self.assertEqual(self.said, ["startmenu.android_launcher_taken"])
        self.confirm.assert_not_called()
        self.elevated.assert_not_called()
        self.download.assert_not_called()

    def test_the_root_step_is_shown_before_the_question(self):
        notice = android.t("startmenu.android_delete_images")
        # Only the window keeps a copy of what is printed, to show it with the question.
        self.patch(android.task_progress, "active", return_value=self.directory)
        self.confirm.return_value = False
        for dates, off, deletes in ((("5", "0"), True, True), (("5", "5"), False, False)):
            with self.subTest(deletes):
                self.store("GAPPS", off=off, dates=dates)
                self.confirm.reset_mock()
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertIsNone(android.install("gapps", self.host()))
                review = self.confirm.call_args.kwargs["review"]
                self.assertIn(android.t("startmenu.android_prepare", path=self.state / "waydroid.cfg"), review)
                self.assertIn(f"-I -c … {self.state / 'waydroid.cfg'}", review)
                self.assertEqual(notice in review, deletes)

    def test_an_update_shows_the_root_step_too(self):
        self.store("GAPPS", off=False)
        self.patch(android, "installed", return_value=True)
        self.patch(android.task_progress, "active", return_value=self.directory)
        self.confirm.return_value = False
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(android.update(self.host()))
        self.assertIn(f"-I -c … {self.state / 'waydroid.cfg'}", self.confirm.call_args.kwargs["review"])
        self.assertIn(android.t("startmenu.android_update_variant"), self.confirm.call_args.kwargs["review"])

    def test_an_update_without_room_does_not_start(self):
        self.disk.return_value.free = android.FREE_BYTES_NEEDED - 1
        self.store("GAPPS", off=False)
        self.patch(android, "installed", return_value=True)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(android.update(self.host()), 1)
        self.assertEqual(self.said, ["startmenu.android_no_space"])
        self.confirm.assert_not_called()
        self.elevated.assert_not_called()
        self.download.assert_not_called()

    def test_the_updater_is_turned_off_without_downloading(self):
        self.store("VANILLA", off=False)
        commands, _printed = self.install("")
        self.assertEqual(commands, [android.prepare_command(), android.regenerate_command()])
        self.download.assert_not_called()

    def test_images_of_another_source_are_kept_and_said(self):
        self.store("VANILLA", root="https://example.org", dates=(None, None))
        commands, printed = self.install("gapps")
        self.assertEqual(commands, [])
        self.download.assert_not_called()
        self.assertIn(android.t("startmenu.android_variant_unknown"), printed)

    def test_an_unparsable_configuration_is_downloaded_anew_and_said(self):
        stale = [str(image) for image in self.images]
        for content in (b"system_ota = x\n", b"\xff\xfe", b"[waydroid]\n[waydroid]\n"):
            with self.subTest(content):
                (self.state / "waydroid.cfg").write_bytes(content)
                self.elevated.reset_mock()
                self.download.reset_mock()
                commands, printed = self.install("")
                self.assertEqual(commands, [android.prepare_command(stale)])
                self.download.assert_called_once()
                self.assertIn(android.t("startmenu.android_config_broken"), printed)

    def test_the_root_program_writes_again_an_unparsable_configuration(self):
        path = self.state / "waydroid.cfg"
        for content in (b"system_ota = x\n", b"\xff\xfe", b"[waydroid]\n[waydroid]\n"):
            with self.subTest(content):
                path.write_bytes(content)
                subprocess.run(  # noqa: S603
                    [sys.executable, "-I", "-c", android.PREPARE_SCRIPT, str(path)], check=True, timeout=10)
                self.assertTrue(android.updater_disabled())

    def test_an_update_says_whether_something_new_was_downloaded(self):
        self.patch(android, "installed", return_value=True)
        note = self.patch(android.task_progress, "note")
        for dates, key in ((("5", "5"), "startmenu.android_up_to_date"),
                           (("6", "5"), "startmenu.android_updated")):
            with self.subTest(key):
                self.store("GAPPS")
                self.download.side_effect = (
                    lambda host, command, dates=dates: self.store("GAPPS", dates=dates) or 0)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(android.update(self.host()), 0)
                self.assertEqual(note.call_args.args[0], android.t(key))

    def test_the_root_program_drops_old_images_and_turns_off_the_updater(self):
        path = self.state / "waydroid.cfg"
        path.write_text("[waydroid]\nsystem_datetime = 5\n[properties]\nro.kept = 1\n", encoding="utf-8")
        subprocess.run(  # noqa: S603
            [sys.executable, "-I", "-c", android.PREPARE_SCRIPT, str(path), str(self.images[0]),
             str(self.state / "images/missing.img")], check=True, timeout=10)
        self.assertFalse(self.images[0].exists())
        parser = android.configuration()
        self.assertFalse(parser.has_section("waydroid"))
        self.assertEqual(parser["properties"]["ro.kept"], "1")
        self.assertTrue(android.updater_disabled())
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)


class InstalledTest(AndroidTest):
    def test_without_the_package_it_is_offered_for_installation_again(self):
        (self.state / "images").mkdir()
        for name in ("system.img", "vendor.img"):
            (self.state / "images" / name).touch()
        self.patch(android.android_handler, "registered", return_value=True)
        self.patch(android, "WAYDROID", str(self.waydroid))
        self.assertTrue(android.state()["installed"])
        self.waydroid.unlink()
        self.assertEqual(android.state(), {"installed": False, "updatable": False, "present": True})
        self.assertEqual(android.update(self.host()), 1)
        self.assertEqual(self.said, ["startmenu.android_apk_not_installed"])

    def test_only_images_of_the_approved_site_are_updatable(self):
        for root, expected in ((android.CHANNEL_ROOT, True), ("https://example.invalid/", False)):
            with self.subTest(root):
                (self.state / "waydroid.cfg").write_text(
                    f"[waydroid]\nsystem_ota = {root}system\nvendor_ota = {root}vendor\n", encoding="utf-8")
                self.assertIs(android.state()["updatable"], expected)


class MaintenanceErrorTest(unittest.TestCase):
    def test_a_failed_removal_preview_gives_its_own_message(self):
        for error in (maintenance.RemovalPreviewError, maintenance.ArchRemovalPreviewError):
            with (self.subTest(error.__name__),
                  patch.object(maintenance, "distribution", return_value="fedora"),
                  patch.object(maintenance.android, "run", side_effect=error),
                  patch.object(maintenance, "say") as say):
                self.assertEqual(maintenance.execute_android("remove-android", ""), 1)
                say.assert_called_once_with(error.message)

    def test_root_commands_in_the_terminal_ignore_the_hang_up(self):
        # Without a window the progress one falls back to a terminal: closing it must not cut root.
        with (patch.object(maintenance, "distribution", return_value="fedora"),
              patch.object(maintenance.android, "run") as run):
            maintenance.execute_android("remove-android", "")
        host = run.call_args.args[2]
        guard = ["/usr/bin/sudo", "--", "/usr/bin/env", "--ignore-signal=HUP,INT,TERM,PIPE"]
        command = android.stop_container_command()
        with (patch.object(android.task_progress, "active", return_value=None),
              patch.object(android.subprocess, "run") as ran):
            android.run_elevated(host, command)
            android.download(host, android.init_command(""))
        self.assertEqual([call.args[0] for call in ran.call_args_list],
                         [guard + command[2:], guard + android.init_command("")[2:]])


class RemoveMessageTest(AndroidTest):
    def test_the_fallback_terminal_says_that_android_is_removed(self):
        self.patch(android, "WAYDROID", str(self.waydroid))
        self.patch(android, "confirm", return_value=True)
        self.patch(android, "stop_session")
        self.patch(android, "run_elevated", return_value=0)
        self.patch(android, "delete_data_accepted", return_value=False)
        self.patch(android.android_handler, "uninstall")
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(android.remove(self.host()), 0)
        self.assertIn(android.t("startmenu.android_removed"), printed.getvalue())


class LinkedAssociationsTest(AndroidTest):
    """A list of default applications that is a link: it is not followed, and the rest goes on."""

    def setUp(self):
        super().setUp()
        config = self.directory / "config"
        config.mkdir()
        environment = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config), "XDG_CURRENT_DESKTOP": "sway"})
        environment.start()
        self.addCleanup(environment.stop)
        self.patch(android_handler, "xdg")
        entry = f"[Default Applications]\n{android_handler.MIME_TYPE}={android_handler.DESKTOP_ID};\n"
        self.target = self.directory / "dotfiles-list"
        self.target.write_text(entry, encoding="utf-8")
        # The list of the desktop is read first: the link must not stop the one after it.
        (config / "sway-mimeapps.list").symlink_to(self.target)
        self.plain = config / "mimeapps.list"
        self.plain.write_text(entry, encoding="utf-8")
        self.launcher = android_handler.desktop_path()
        self.launcher.parent.mkdir(parents=True)
        self.launcher.write_bytes(android_handler.desktop_entry())

    def assert_cleaned_around_the_link(self):
        self.assertFalse(self.launcher.exists())
        self.assertNotIn(android_handler.DESKTOP_ID, self.plain.read_text(encoding="utf-8"))
        self.assertIn(android_handler.DESKTOP_ID, self.target.read_text(encoding="utf-8"))

    def test_uninstall_removes_the_rest_and_then_reports_the_link(self):
        with self.assertRaises(OSError):
            android_handler.uninstall()
        self.assert_cleaned_around_the_link()

    def test_removing_android_still_asks_about_the_data(self):
        self.patch(android, "WAYDROID", str(self.waydroid))
        self.patch(android, "confirm", return_value=True)
        self.patch(android, "stop_session")
        self.patch(android, "run_elevated", return_value=0)
        asked = self.patch(android, "delete_data_accepted", return_value=False)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(android.remove(self.host()), 0)
        asked.assert_called_once_with()
        self.assert_cleaned_around_the_link()


class RefreshTest(AndroidTest):
    """After the copy is moved, the installer points our launcher at it again."""

    def setUp(self):
        super().setUp()
        self.xdg = self.patch(android_handler, "xdg")
        self.launcher = android_handler.desktop_path()

    def test_our_launcher_of_a_moved_copy_is_rewritten(self):
        self.launcher.parent.mkdir(parents=True)
        self.launcher.write_bytes(android_handler.DESKTOP_MARKER + b"Exec=/gone/android_handler.py open %f\n")
        self.assertEqual(android_handler.main(["refresh"]), 0)
        self.assertEqual(self.launcher.read_bytes(), android_handler.desktop_entry())
        self.xdg.assert_not_called()  # The default application stays as the person has it.

    def test_no_launcher_is_created(self):
        self.assertEqual(android_handler.main(["refresh"]), 0)
        self.assertFalse(self.launcher.exists())

    def test_a_launcher_of_another_is_kept(self):
        self.launcher.parent.mkdir(parents=True)
        self.launcher.write_bytes(b"[Desktop Entry]\nExec=/usr/bin/true\n")
        self.assertEqual(android_handler.main(["refresh"]), 0)
        self.assertEqual(self.launcher.read_bytes(), b"[Desktop Entry]\nExec=/usr/bin/true\n")


class TextTest(unittest.TestCase):
    def test_texts_of_work_in_progress_end_with_an_ellipsis(self):
        for language in ("es", "en"):
            texts = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("downloading", "preparing", "starting"):
                with self.subTest(f"{language} {key}"):
                    self.assertTrue(texts[f"startmenu.android_{key}"].endswith("…"))

    def test_the_update_row_is_only_offered_when_it_can_update(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        rows = panel[panel.index("function androidRows()"):panel.index("function removalEntries(")]
        self.assertIn("maintenanceData.android.updatable", rows)

    def test_the_texts_say_what_to_do_next(self):
        for language, again, remove in (("es", "vuelve a abrirlo", "Eliminar → Compatibilidad"),
                                        ("en", "open it again", "Remove → Compatibility")):
            texts = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language):
                self.assertIn(again, texts["startmenu.android_apk_open_failed"])
                self.assertIn(remove, texts["startmenu.android_update_variant"])

    def test_the_row_descriptions_fit_in_one_line(self):
        for language, without, with_store in (("es", "Sin Play Store", "Con Play Store"),
                                              ("en", "Without Play Store", "With Play Store")):
            texts = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language):
                for row in ("android", "android_gapps", "android_update"):
                    self.assertLessEqual(len(texts[f"startmenu.{row}_description"]), 45)
                self.assertTrue(texts["startmenu.android_description"].startswith(without))
                self.assertTrue(texts["startmenu.android_gapps_description"].startswith(with_store))

    def test_the_update_row_has_a_description(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        rows = panel[panel.index("function androidRows()"):panel.index("function removalEntries(")]
        self.assertIn('I18n.t("startmenu.android_update_description")', rows)
        for language in ("es", "en"):
            texts = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language):
                self.assertTrue(texts.get("startmenu.android_update_description"))


class BlockerTest(AndroidTest):
    def computer(self, filesystems, flags, machine="x86_64"):
        self.patch(platform, "machine", return_value=machine)
        contents = {"/proc/filesystems": filesystems, "/proc/cpuinfo": f"flags\t\t: {flags}\n"}
        self.patch(Path, "read_text", lambda path, *args, **kwargs: contents[str(path)])
        self.patch(android.shutil, "disk_usage").return_value.free = android.FREE_BYTES_NEEDED

    def test_missing_binder_stops_before_anything_runs(self):
        self.computer("nodev\tproc\n", "sse2 ssse3")
        run = self.patch(android.subprocess, "run")
        self.assertEqual(android.install("", self.host()), 1)
        self.assertEqual(self.said, ["startmenu.android_no_binder"])
        run.assert_not_called()

    def test_processor_without_ssse3(self):
        self.computer("nodev\tbinder\n", "sse2 sse3")
        self.assertEqual(android.blocker(), "startmenu.android_no_ssse3")

    def test_other_architecture_is_not_blamed_on_the_processor_flags(self):
        self.computer("nodev\tbinder\n", "", "aarch64")
        self.assertEqual(android.blocker(), "startmenu.android_arch")

    def test_supported_computer(self):
        self.computer("nodev\tbinder\n", "sse2 ssse3")
        self.assertEqual(android.blocker(), "")


class ProgressTest(AndroidTest):
    def test_download_lines_become_the_percentage_of_each_part(self):
        update = self.patch(android.task_progress, "update")
        progress = android.Progress(self.directory)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            progress.feed("Preparing\n[Downloading] 10.00 MB/ 200.00 MB   1.2 MB/s\r[Downlo")
            progress.feed("ading] 100.00 MB/ 200.00 MB\r[Downloading] 5.00 MB/ 50.00 MB\r")
            progress.finish()
        self.assertEqual([call.kwargs["percent"] for call in update.call_args_list], [5, 50, 10, -1])
        self.assertEqual(printed.getvalue(), "Preparing\n")


class ApkTest(AndroidTest):
    def test_removal_takes_only_our_id_and_leaves_the_exe_type(self):
        previous = (b"[Default Applications]\n"
                    b"application/vnd.android.package-archive=swayshell-apk.desktop;other.desktop;\n"
                    b"application/x-swayshell-exe=swayshell-run-exe.desktop;\n")
        self.assertEqual(android_handler.cleaned(previous),
                         previous.replace(b"=swayshell-apk.desktop;", b"="))

    def rejected(self, value):
        with self.assertRaises(android_handler.ApkError) as caught:
            android_handler.inspect(value)
        return caught.exception.key

    def test_code_for_x86_or_no_native_code_is_accepted(self):
        for entries in ((), ("lib/arm64-v8a/a.so", "lib/x86_64/a.so")):
            with self.subTest(entries):
                self.assertEqual(android_handler.inspect(self.apk(*entries)), "org.example.app")

    def test_arm_only_is_rejected_with_its_reason(self):
        value = self.apk("lib/arm64-v8a/a.so", "lib/armeabi-v7a/a.so")
        self.assertEqual(self.rejected(value), "startmenu.android_apk_arm_only")

    def test_a_long_string_of_the_manifest_is_not_read(self):
        data = manifest("a." + "b" * android_handler.STRING_LIMIT)
        self.assertEqual(android_handler.manifest_package(data), "")

    def test_only_the_strings_asked_for_are_read(self):
        data = bytearray(manifest("org.example.app"))
        struct.pack_into("<I", data, 16, 0xFFFFFFFF)  # A pool that claims four thousand million strings.
        pool_string = android_handler.pool_string
        with patch.object(android_handler, "pool_string", side_effect=pool_string) as read:
            self.assertEqual(android_handler.manifest_package(bytes(data)), "org.example.app")
        self.assertEqual(read.call_count, 2)

    def test_a_manifest_compressed_in_another_way_is_not_inflated(self):
        path = self.directory / "packed.apk"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_BZIP2) as archive:
            archive.writestr("AndroidManifest.xml", manifest("org.example.app"))
        self.assertEqual(self.rejected(str(path)), "startmenu.android_apk_invalid")

    def test_invalid_files(self):
        text = self.directory / "text.apk"
        text.write_text("not a zip", encoding="utf-8")
        empty = self.directory / "empty.apk"
        with zipfile.ZipFile(empty, "w"):
            pass
        for value in (str(text), str(empty), "relative.apk", str(self.directory / "missing.apk"),
                      self.apk(name="app.zip"), self.apk(package="bad name", name="name.apk")):
            with self.subTest(value):
                self.assertEqual(self.rejected(value), "startmenu.android_apk_invalid")


class OpenFailureTest(AndroidTest):
    """The double click: what the notification blames."""

    def setUp(self):
        super().setUp()
        self.notify = self.patch(android_handler, "xdg")
        self.patch(android_handler, "configured_language", return_value="es")

    def body(self, key):
        with android_handler.using_language("es"):
            return android_handler.t(key)

    def test_a_launch_that_fails_is_not_blamed_on_the_file(self):
        value = self.apk()
        failures = ({"return_value": subprocess.CompletedProcess([], 1)},
                    {"side_effect": subprocess.TimeoutExpired("systemd-run", 10)},
                    {"side_effect": OSError()})
        for failure in failures:
            with self.subTest(failure), patch.object(android_handler.subprocess, "run", **failure):
                self.notify.reset_mock()
                self.assertEqual(android_handler.main(["open", value]), 1)
                self.assertEqual(self.notify.call_args.args[0][-1],
                                 self.body("startmenu.android_apk_open_failed"))

    def test_a_file_that_is_not_an_apk_is_still_said(self):
        with patch.object(android_handler.subprocess, "run") as run:
            self.assertEqual(android_handler.main(["open", "relative.apk"]), 1)
        run.assert_not_called()
        self.assertEqual(self.notify.call_args.args[0][-1], self.body("startmenu.android_apk_invalid"))


class ApkResultTest(AndroidTest):
    """Waydroid does not say whether an .apk was installed."""

    def install(self, before, after):
        self.patch(android, "WAYDROID", str(self.waydroid))
        self.patch(android, "installed", return_value=True)
        self.patch(android, "confirm", return_value=True)
        self.patch(android, "start_session", return_value=True)
        self.patch(android, "output", return_value="")
        lists = [before]
        self.patch(android, "applications", side_effect=lambda: lists.pop() if lists else after)
        self.patch(android, "wait_until", side_effect=lambda ready, timeout: ready())
        note = self.patch(android.task_progress, "note")
        with contextlib.redirect_stdout(io.StringIO()):
            result = android.install_apk(self.apk(), self.host())
        return result, [call.args[0] for call in note.call_args_list]

    def message(self, key):
        return android.t(key, name="app.apk")

    def test_a_new_application_is_installed(self):
        result = self.install(["android"], ["android", "org.example.app"])
        self.assertEqual(result, (0, [self.message("startmenu.android_apk_installed")]))

    def test_an_application_that_was_there_is_not_announced_as_installed(self):
        result = self.install(["org.example.app"], ["org.example.app"])
        self.assertEqual(result, (0, [self.message("startmenu.android_apk_unconfirmed")]))

    def test_an_unread_former_list_proves_nothing(self):
        result = self.install([], ["org.example.app"])
        self.assertEqual(result, (0, [self.message("startmenu.android_apk_unconfirmed")]))

    def test_an_application_that_does_not_appear_failed(self):
        self.assertEqual(self.install(["android"], ["android"]), (1, []))
        self.assertEqual(self.said, ["startmenu.android_apk_failed"])


class SessionTest(AndroidTest):
    def test_status_of_the_session(self):
        output = self.patch(android, "output", return_value="Session:\tSTOPPED\n")
        self.assertFalse(android.session_running())
        output.return_value = "Session:\tRUNNING\n"
        self.assertTrue(android.session_running())

    def clock(self):
        now = [0.0]
        self.patch(android.time, "monotonic", side_effect=lambda: now[0])
        self.patch(android.time, "sleep", side_effect=lambda seconds: now.__setitem__(0, now[0] + seconds))

    def test_a_session_that_left_because_the_old_one_was_closing_is_started_again(self):
        self.clock()
        run = self.patch(android.subprocess, "run", return_value=subprocess.CompletedProcess([], 0))
        self.patch(android, "session_running", side_effect=lambda: run.call_count >= 2)
        self.patch(android, "output", return_value="1\n")
        self.assertTrue(android.start_session())
        self.assertEqual(run.call_count, 2)

    def test_the_restart_waits_for_the_old_session_to_be_gone(self):
        self.clock()
        running = self.patch(android, "session_running", side_effect=[True, True, False])
        start = self.patch(android, "start_session", return_value=True)
        self.patch(android, "stop_session")
        self.patch(android, "output", return_value="true\n")
        self.assertTrue(android.configure_session())
        self.assertEqual(running.call_count, 3)
        self.assertEqual(start.call_count, 2)

    def test_a_session_that_does_not_start_installs_nothing(self):
        self.patch(android, "WAYDROID", str(self.waydroid))
        self.patch(android, "installed", return_value=True)
        self.patch(android, "confirm", return_value=True)
        output = self.patch(android, "output", return_value="Session:\tSTOPPED\n")
        self.patch(android.subprocess, "run", return_value=subprocess.CompletedProcess([], 1))
        self.assertEqual(android.install_apk(self.apk(), self.host()), 1)
        self.assertEqual(self.said, ["startmenu.android_session_failed"])
        output.assert_called_once_with("status")


class DataHomeTest(AndroidTest):
    """XDG_DATA_HOME set in Sway and not in the systemd user manager."""

    def commands(self):
        return android.session_command(), android_handler.open_command("/tmp/app.apk", "es")  # noqa: S108

    def test_the_session_and_the_double_click_get_it(self):
        setting = f"--setenv=XDG_DATA_HOME={self.directory / 'data'}"
        for command in self.commands():
            with self.subTest(command[-1]):
                self.assertIn(setting, command[:command.index("--")])

    def test_a_relative_one_is_not_passed(self):
        with patch.dict(os.environ, {"XDG_DATA_HOME": "data"}):
            for command in self.commands():
                self.assertFalse([part for part in command if "XDG_DATA_HOME" in part])


class RemoveTest(AndroidTest):
    def setUp(self):
        super().setUp()
        self.data = self.directory / "data/waydroid"
        self.data.mkdir(parents=True)
        self.patch(android, "WAYDROID", str(self.waydroid))
        self.patch(android, "confirm", return_value=True)
        self.session = self.patch(android, "stop_session")
        self.patch(android, "discard_typed_input")
        self.patch(android.android_handler, "uninstall")
        self.patch(android.sys, "stdin").isatty.return_value = True
        self.elevated = self.patch(android, "run_elevated", return_value=0)
        self.proc = self.directory / "proc"
        (self.proc / "self").mkdir(parents=True)
        self.patch(maintenance.cleanup, "PROC", self.proc)
        self.mount()

    def mount(self, *points):
        """Un mountinfo simulado: la raíz y esos puntos de montaje."""
        lines = [f"{number} 1 8:1 /origen {str(point).replace(' ', chr(92) + '040')} rw - ext4 /dev/sda1 rw\n"
                 for number, point in enumerate(("/", *points), start=20)]
        (self.proc / "self/mountinfo").write_text("".join(lines), encoding="utf-8")

    def assert_refused(self, mounted):
        note = self.patch(android.task_progress, "note")
        with patch("builtins.input", return_value="s"), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(android.remove(self.host()), 1)
        self.assertEqual([call.args[1] for call in self.elevated.call_args_list],
                         [STOP_CONTAINER, ["remove-waydroid"]])
        message = android.t("startmenu.android_data_mounted", paths=mounted)
        self.assertIn(str(mounted), message)
        self.assertIn(message, output.getvalue())
        note.assert_called_once_with(message, keep=True)

    def test_a_folder_mounted_inside_the_data_is_not_emptied(self):
        mounted = self.data / "data/media/0/Mis fotos"
        self.mount(mounted)
        self.assert_refused(mounted)

    def test_a_folder_mounted_on_the_data_or_inside_the_state_is_not_emptied(self):
        for mounted in (self.data, self.state / "rootfs"):
            with self.subTest(mounted.name):
                self.elevated.reset_mock()
                self.mount(mounted)
                self.assert_refused(mounted)

    def test_a_mount_is_found_behind_a_linked_parent(self):
        parent = self.directory / "data"
        real = self.directory / "real-data"
        parent.rename(real)
        parent.symlink_to(real)
        mounted = real.resolve() / "waydroid/Fotos"
        self.mount(mounted)
        self.assert_refused(mounted)

    def test_unreadable_mounts_keep_the_data(self):
        note = self.patch(android.task_progress, "note")
        mountinfo = self.proc / "self/mountinfo"
        breakages = {
            # El \r parte la línea de mountinfo.
            "línea partida": lambda: self.mount(self.data / "data/media/0/Mis\rfotos"),
            "mountinfo ilegible": mountinfo.unlink,
        }
        for case, breakage in breakages.items():
            with self.subTest(case):
                breakage()
                self.elevated.reset_mock()
                note.reset_mock()
                with patch("builtins.input", return_value="s"), \
                        contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(android.remove(self.host()), 1)
                self.assertEqual([call.args[1] for call in self.elevated.call_args_list],
                                 [STOP_CONTAINER, ["remove-waydroid"]])
                message = android.t("startmenu.android_data_mounts_unknown")
                self.assertNotEqual(message, "startmenu.android_data_mounts_unknown")
                self.assertIn(message, output.getvalue())
                note.assert_called_once_with(message, keep=True)

    def test_mounts_outside_the_data_do_not_stop_the_deletion(self):
        self.mount(self.directory, self.data.parent, f"{self.data}-otro")
        self.assertEqual(self.remove("s")[-1], self.delete_data())

    def test_the_mounts_are_read_after_the_container_has_stopped(self):
        self.mount(self.state / "rootfs")

        def elevate(host, command):
            if command == STOP_CONTAINER:
                self.mount()
            return 0

        self.elevated.side_effect = elevate
        self.assertEqual(self.remove("s")[-1], self.delete_data())

    def test_only_the_function_that_checks_the_mounts_deletes_recursively(self):
        found = []
        for name in ("bin", "lib", "scripts", "shell"):
            for path in (ROOT / name).rglob("*"):
                if not path.is_file() or not (path.suffix == ".py" or path.parent == ROOT / "bin"):
                    continue
                source = path.read_text(encoding="utf-8", errors="replace")
                if "-rf" not in source:
                    continue
                for node in ast.parse(source).body:
                    if any(isinstance(part, ast.Constant) and part.value == "-rf" for part in ast.walk(node)):
                        found.append((path.name, getattr(node, "name", None)))
        self.assertEqual(found, [("android.py", "data_command")])

    def remove(self, answer):
        with patch("builtins.input", return_value=answer), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(android.remove(self.host()), 0)
        return [call.args[1] for call in self.elevated.call_args_list]

    def test_enter_alone_keeps_the_data(self):
        self.assertEqual(self.remove(""), [STOP_CONTAINER, ["remove-waydroid"]])

    def test_an_explicit_yes_deletes_the_data(self):
        self.assertEqual(self.remove("s"), [STOP_CONTAINER, ["remove-waydroid"], self.delete_data()])

    def test_keeping_the_data_is_said_at_the_end_of_the_window_too(self):
        note = self.patch(android.task_progress, "note")
        self.remove("")
        note.assert_any_call(android.t("startmenu.android_data_kept"), keep=True)

    def delete_data(self):
        return ["/usr/bin/sudo", "--", "/usr/bin/rm", "-rf", "--one-file-system", "--",
                str(self.state), str(self.data)]

    def link_data(self):
        """Moves the data of the user elsewhere and leaves a link in its place."""
        target = self.directory / "elsewhere"
        self.data.rename(target)
        self.data.symlink_to(target)
        return target

    def removal_output(self):
        note = self.patch(android.task_progress, "note")
        with patch("builtins.input", return_value="s"), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(android.remove(self.host()), 0)
        return output.getvalue(), note

    def assert_link_reported(self, target):
        output, note = self.removal_output()
        kept = android.t("startmenu.android_removed_link_kept", path=self.data, target=target.resolve())
        self.assertIn(str(self.data), kept)
        self.assertIn(str(target.resolve()), kept)
        self.assertIn(kept, output)
        self.assertNotIn(android.t("startmenu.android_removed"), output)
        note.assert_called_once_with(kept)
        self.assertTrue(self.data.is_symlink())
        self.assertTrue(target.is_dir())

    def test_a_linked_data_directory_is_reported_and_not_deleted_as_root(self):
        target = self.link_data()
        self.assert_link_reported(target)
        command = self.elevated.call_args.args[1]
        self.assertEqual(command, self.delete_data()[:-1])

    def test_when_only_the_link_is_left_it_is_still_reported(self):
        target = self.link_data()
        self.state.rmdir()
        self.waydroid.unlink()
        self.assert_link_reported(target)
        self.elevated.assert_not_called()

    def test_the_links_that_stay_do_not_keep_android_present(self):
        self.patch(android.android_handler, "registered", return_value=False)
        self.waydroid.unlink()
        target = self.link_data()
        self.state.rmdir()
        with self.subTest("data"):
            self.assertFalse(android.state()["present"])
        self.data.unlink()
        self.state.symlink_to(target)
        with self.subTest("state"):
            self.assertFalse(android.state()["present"])

    def test_associations_that_cannot_be_cleaned_do_not_stop_the_removal(self):
        warning = android.t("install.android_handler_remove_failed")
        for failure in (OSError("a link"), subprocess.CalledProcessError(1, "update-desktop-database")):
            with self.subTest(type(failure).__name__):
                self.elevated.reset_mock()
                self.patch(android.android_handler, "uninstall", side_effect=failure)
                output, note = self.removal_output()
                self.assertEqual(self.elevated.call_args.args[1], self.delete_data())
                self.assertIn(warning, output)
                note.assert_any_call(warning, keep=True)

    def test_the_session_stops_before_the_container_and_the_data(self):
        done = []
        self.session.side_effect = lambda: done.append("session")
        self.elevated.side_effect = lambda host, command: done.append(command) or 0
        self.remove("s")
        self.assertEqual(done, ["session", STOP_CONTAINER, ["remove-waydroid"], self.delete_data()])

    def test_without_the_package_the_container_is_still_stopped(self):
        self.waydroid.unlink()
        self.assertEqual(self.remove("s"), [STOP_CONTAINER, self.delete_data()])
        self.session.assert_called_once_with()

    def test_a_container_that_cannot_be_stopped_removes_nothing(self):
        self.elevated.return_value = 1
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(android.remove(self.host()), 1)
        self.elevated.assert_called_once()
        self.assertEqual(self.elevated.call_args.args[1], STOP_CONTAINER)
        android.android_handler.uninstall.assert_not_called()

    def test_a_container_unit_that_does_not_exist_is_not_a_failure(self):
        self.elevated.side_effect = lambda host, command: 5 if command == STOP_CONTAINER else 0
        self.assertEqual(self.remove("s"), [STOP_CONTAINER, ["remove-waydroid"], self.delete_data()])

    def test_a_window_without_answer_keeps_the_data_and_is_not_cancelled(self):
        android.task_progress.active.return_value = self.directory
        self.patch(android.task_progress, "ask", return_value=None)
        update = self.patch(android.task_progress, "update")
        self.assertFalse(android.delete_data_accepted())
        update.assert_called_once_with(self.directory, declined=False)

    def test_only_the_menu_entries_of_waydroid_are_removed(self):
        applications = self.directory / "data/applications"
        applications.mkdir()
        ours = applications / "waydroid.org.example.app.desktop"
        ours.write_text("[Desktop Entry]\nExec=waydroid app launch org.example.app\n", encoding="utf-8")
        other = applications / "waydroid.mine.desktop"
        other.write_text("[Desktop Entry]\nExec=/usr/bin/true\n", encoding="utf-8")
        android.remove_launchers()
        self.assertFalse(ours.exists())
        self.assertTrue(other.exists())


if __name__ == "__main__":
    unittest.main()
