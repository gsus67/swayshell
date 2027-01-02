import io
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, contextmanager, redirect_stderr
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

MODULE = ROOT / "shell/modules/startmenu"
sys.path.insert(0, str(MODULE))
import exe_handler
import exe_thumbnail
from apps import discover

NOTIFY_FAILURE = exe_handler.notify_failure  # setUp replaces it in every test.

def mz_header(offset, size, relocations=0x40):
    """A DOS header whose field at byte 60 points to the Windows header at offset.

    Byte 24, the relocation table offset, is 0x40 in almost every real Windows binary.
    """
    image = bytearray(offset + size)
    image[:4] = b"MZ\x90\x00"
    image[24] = relocations
    struct.pack_into("<I", image, 60, offset)
    return image


def pe_image(offset, *, dll=False, subsystem=2, relocations=0x40):
    """A PE32+ image up to the end of its optional header; subsystem 1 is a driver."""
    image = mz_header(offset, 24 + 240, relocations)
    struct.pack_into("<4sHHIIIHH", image, offset, b"PE\0\0", 0x8664, 1, 0, 0, 0, 240, 0x2022 if dll else 0x0022)
    struct.pack_into("<H", image, offset + 24, 0x20B)
    struct.pack_into("<H", image, offset + 24 + 68, subsystem)
    return bytes(image)


def ne_image(offset, *, library=False, relocations=0x40):
    """A 16-bit Windows NE image up to the end of its header."""
    image = mz_header(offset, 64, relocations)
    image[offset:offset + 4] = b"NE\x05\x0a"
    struct.pack_into("<H", image, offset + 12, 0x8302 if library else 0x0302)
    image[offset + 54] = 2  # Target system: Windows.
    return bytes(image)


class ExeHandlerTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root / "config"),
                    "XDG_DATA_HOME": str(self.root / "data"), "XDG_CACHE_HOME": str(self.root / "cache"),
                    "XDG_DATA_DIRS": str(self.root / "system data"), "XDG_CURRENT_DESKTOP": "sway"}
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        self.notify = self.enterContext(patch.object(exe_handler, "notify_failure"))

    def test_open_without_file_exits_silently(self):
        with patch.object(exe_handler.subprocess, "run") as run, \
                patch("builtins.print") as output:
            self.assertEqual(exe_handler.main(["open"]), 0)
        self.notify.assert_not_called()
        run.assert_not_called()
        output.assert_not_called()

    def test_mime_open_is_direct_uses_user_service_and_keeps_filename_as_one_argument(self):
        target = self.root / 'game $(touch nope) % & "test".EXE'
        target.touch()
        with patch.object(exe_handler.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run, \
                patch("builtins.input", side_effect=AssertionError("A double click must not prompt")), \
                patch.dict(os.environ, {"PROTONPATH": "/custom proton", "DISPLAY": ":99", "LANG": "es_ES.UTF-8",
                                        "LC_MESSAGES": "en_US.UTF-8", "LC_ALL": "es_MX.UTF-8"}):
            self.assertEqual(exe_handler.main(["open", str(target)]), 0)
        args = run.call_args.args[0]
        self.assertEqual(args[0], "/usr/bin/systemd-run")
        self.assertIn("--user", args)
        self.assertIn("--expand-environment=no", args)
        self.assertIn("--setenv=PROTONPATH=/custom proton", args)
        self.assertIn("--setenv=DISPLAY=:99", args)
        # The service that reports a failed launch needs the session's language.
        for setting in ("LANG=es_ES.UTF-8", "LC_MESSAGES=en_US.UTF-8", "LC_ALL=es_MX.UTF-8"):
            self.assertIn(f"--setenv={setting}", args)
        self.assertEqual(args[args.index("--") + 1:],
                         ["/usr/bin/python3", "-IB", str(MODULE / "exe_handler.py"), "launch", str(target)])
        self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)
        self.assertNotIn("shell", run.call_args.kwargs)
        self.notify.assert_not_called()

    def test_invalid_files_and_links_never_launch_or_extract(self):
        target = self.root / "real.exe"
        target.touch()
        linked = self.root / "link.exe"
        linked.symlink_to(target)
        folder = self.root / "linked folder"
        folder.symlink_to(self.root, target_is_directory=True)
        directory = self.root / "directory.exe"
        directory.mkdir()
        pipe = self.root / "pipe.exe"
        os.mkfifo(pipe)
        for path in (linked, folder / target.name, directory, pipe, self.root / "missing.exe",
                     self.root / "wrong.txt", Path("relative.exe"), self.root / ".." / self.root.name / target.name):
            for action in ("open", "launch"):
                with self.subTest(path=path, action=action), patch.object(exe_handler.subprocess, "run") as run:
                    self.assertEqual(exe_handler.main([action, str(path)]), 1)
                    run.assert_not_called()

    def test_service_failure_notifies_without_terminal_or_fallback(self):
        target = self.root / "setup.msi"
        target.touch()
        with patch.object(exe_handler.subprocess, "run", return_value=subprocess.CompletedProcess([], 7)) as run:
            self.assertEqual(exe_handler.main(["open", str(target)]), 7)
        run.assert_called_once()
        self.notify.assert_called_once()

    def test_handler_notification_uses_configured_language_before_locale(self):
        english = "Could not open the file. Use an existing .exe or .msi file and check the Proton installation."
        spanish = ("No se pudo abrir el archivo. Usa un archivo .exe o .msi que exista "
                   "y revisa la instalación de Proton.")
        config = self.root / "config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        for configured, locale, body in (
            ("es", {"LANG": "en_US.UTF-8"}, spanish),
            ("en", {"LANG": "es_ES.UTF-8"}, english),
            (None, {"LANG": "es_ES.UTF-8"}, spanish),
            (None, {"LANG": "es_ES.UTF-8", "LC_MESSAGES": "en_US.UTF-8"}, english),
            (None, {"LC_MESSAGES": "en_US.UTF-8", "LC_ALL": "es_ES.UTF-8"}, spanish),
            (None, {}, spanish),
            # The installer's rule: English only for en, en_*, en-*, en.* and en@*.
            (None, {"LANG": "fr_FR.UTF-8"}, spanish),
            (None, {"LANG": "english"}, spanish),
            (None, {"LANG": "en-GB"}, english),
            (None, {"LANG": "en@euro"}, english),
        ):
            with self.subTest(configured=configured, locale=locale), patch.dict(os.environ, locale), \
                    patch.object(exe_handler, "xdg") as xdg:
                config.write_text(json.dumps({"lang": configured} if configured else {}))
                NOTIFY_FAILURE()
                self.assertEqual(xdg.call_args.args[0],
                                 ["/usr/bin/notify-send", "--", "swayshell · Proton", body])

    def test_handler_notification_with_damaged_config_follows_the_installer_rule(self):
        english = "Could not open the file. Use an existing .exe or .msi file and check the Proton installation."
        spanish = ("No se pudo abrir el archivo. Usa un archivo .exe o .msi que exista "
                   "y revisa la instalación de Proton.")
        config = self.root / "config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        for content, locale, body in (
            (b"{broken", "en_US.UTF-8", english), (b"\xff\xfe", "fr_FR.UTF-8", spanish),
            (b"[]", "en_US.UTF-8", english), (b'{"lang": "fr"}', "en_US.UTF-8", english),
            (b'{"a": 1, "a": 2}', "en_US.UTF-8", english), (b'{"x": 1e999}', "es_ES.UTF-8", spanish),
            (b'{"lang": "en", "bar": 5}', "es_ES.UTF-8", english),
        ):
            with self.subTest(content=content, locale=locale), patch.dict(os.environ, {"LANG": locale}), \
                    patch.object(exe_handler, "xdg") as xdg:
                config.write_bytes(content)
                NOTIFY_FAILURE()
                self.assertEqual(xdg.call_args.args[0],
                                 ["/usr/bin/notify-send", "--", "swayshell · Proton", body])

    def test_launch_reuses_runner_even_if_icon_extraction_fails(self):
        target = self.root / "game.exe"
        target.touch()
        with patch.object(exe_handler, "game_entry", side_effect=OSError), \
                patch.object(exe_handler.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(exe_handler.main(["launch", str(target)]), 0)
        run.assert_called_once_with(["/usr/bin/bash", str(MODULE / "run-exe.sh"), str(target)], check=False)

    def test_unicode_spaces_in_a_program_path_open_and_are_escaped_for_the_launcher(self):
        folder = self.root / "games\u3000here"
        folder.mkdir()
        for name in ("game\u3000one.exe", "setup\u00a0two $x 100%.msi"):
            with self.subTest(name=name):
                target = folder / name
                target.touch()
                self.assertEqual(exe_handler.executable(str(target)), target)
                quoted = str(target).replace("%", "%%").replace("$", "\\\\$")
                self.assertEqual(exe_handler.exec_argument(target), f'"{quoted}"')
                self.assertEqual(exe_handler.desktop_value(name), name)
        with patch.object(exe_handler.subprocess, "run"):
            exe_handler.game_entry(folder / "game\u3000one.exe")
        entry, = discover(self.env)
        self.assertEqual(entry["name"], "game\u3000one")

    def test_control_characters_and_unencodable_names_are_still_rejected(self):
        for name in ("bad\n.exe", "bad\x01.exe", "bad\x7f.exe", os.fsdecode(b"bad\xe9.exe")):
            with self.subTest(name=ascii(name)):
                target = self.root / name
                target.touch()
                with self.assertRaises(ValueError):
                    exe_handler.executable(str(target))
                with self.assertRaises(ValueError):
                    exe_handler.exec_argument(target)
                with self.assertRaises(ValueError):
                    exe_handler.desktop_value(name)

    def test_launcher_update_seeds_the_thumbnail_cache_from_the_user_process(self):
        target = self.root / "game.exe"
        target.touch()
        with patch.object(exe_handler.subprocess, "run") as run:
            exe_handler.game_entry(target)
        self.assertEqual(run.call_args.args[0], ["/usr/bin/python3", "-IB", str(MODULE / "exe_thumbnail.py"),
                                                 "cache", str(target)])
        self.assertLessEqual(run.call_args.kwargs["timeout"], 10)

    def test_install_preserves_other_defaults_and_registers_recommended_app_only(self):
        defaults = dict.fromkeys(exe_handler.MIME_TYPES, "")
        defaults[exe_handler.MIME_TYPES[0]] = "chosen.desktop"
        config = self.root / "config/mimeapps.list"
        config.parent.mkdir()
        previous = f"[Default Applications]\n{exe_handler.MIME_TYPES[0]}=chosen.desktop;fallback.desktop;\n"
        config.write_text(previous)

        def xdg(args, env, *, required=False):
            if args[0] in {exe_handler.UPDATE_DATABASE, exe_handler.UPDATE_MIME}:
                return ""
            self.assertEqual(args[:3], [exe_handler.XDG_MIME, "default", exe_handler.DESKTOP_ID])
            self.assertNotIn(exe_handler.MIME_TYPES[0], args[3:])
            (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
                "[Default Applications]\n" + "".join(f"{mime}={exe_handler.DESKTOP_ID};\n" for mime in args[3:]))
            return ""

        with patch.object(exe_handler, "current_defaults", return_value=defaults), \
                patch.object(exe_handler, "xdg", side_effect=xdg):
            exe_handler.install()
            # The thumbnails are the person's choice: installing or updating never switches them on.
            self.assertFalse(exe_thumbnail.registered())
            self.assertIn(previous.strip(), config.read_text())
            entries = discover(self.env, associations=True)
            handler = next(entry for entry in entries if entry["id"] == exe_handler.DESKTOP_ID)
            self.assertTrue(set(exe_handler.MIME_TYPES) <= set(handler["mime"]))
            self.assertFalse(handler["terminal"])
            self.assertNotIn(exe_handler.DESKTOP_ID, {entry["id"] for entry in discover(self.env)})
            exe_handler.configure(False, self.env)
        self.assertEqual(config.read_text(), previous)
        self.assertFalse(exe_handler.desktop_path().exists())

    def test_exe_type_is_added_on_install_and_removed_with_the_handler(self):
        defaults = dict.fromkeys(exe_handler.MIME_TYPES, "")
        package = exe_handler.mime_package_path()
        # Thumbnails switched on before the type existed are brought up to date.
        thumbnailer = exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION
        thumbnailer.parent.mkdir(parents=True)
        thumbnailer.write_bytes(exe_thumbnail.registration().replace(b"application/x-swayshell-exe;", b""))
        self.assertTrue(exe_thumbnail.registered())

        def xdg(args, env, *, required=False):
            if args[0] == exe_handler.XDG_MIME:
                (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
                    "[Default Applications]\n" + "".join(f"{mime}={exe_handler.DESKTOP_ID};\n" for mime in args[3:]))
            return ""

        with patch.object(exe_handler, "xdg", side_effect=xdg) as call, \
                patch.object(exe_handler, "current_defaults", return_value=defaults):
            exe_handler.install()
            self.assertEqual(package.read_bytes(), exe_handler.MIME_PACKAGE)
            self.assertIn(exe_handler.commands(exe_handler.desktop_path())[2], [c.args[0] for c in call.call_args_list])
            self.assertEqual(thumbnailer.read_bytes(), exe_thumbnail.registration())
            self.assertTrue(exe_handler.removable(exe_handler.xdg_environment()))
            exe_handler.configure(False, self.env)
            self.assertFalse(package.exists())
            exe_handler.configure(True, self.env, expected=defaults)
            self.assertEqual(exe_handler.main(["uninstall"]), 0)
            self.assertFalse(package.exists())

    def test_our_type_inherits_only_the_application_of_an_ordinary_exe(self):
        def xdg(args, env, *, required=False):
            if args[0] == exe_handler.XDG_MIME:
                (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
                    "[Default Applications]\n" + "".join(f"{mime}={exe_handler.DESKTOP_ID};\n" for mime in args[3:]))
            return ""

        config = self.root / "config/mimeapps.list"
        config.parent.mkdir()
        dos, program, download = exe_handler.PE_TYPES
        ours = exe_handler.DESKTOP_ID
        others = {dos: "wine.desktop", download: "wine.desktop"}
        cases = (
            ("chosen for .exe", {program: "chosen.desktop"}, "chosen.desktop"),
            ("chosen for our type", {exe_handler.EXE_TYPE: "chosen.desktop"}, "chosen.desktop"),
            ("chosen for .exe, others differ", {program: "chosen.desktop", **others}, "chosen.desktop"),
            ("only the DOS type claimed", {dos: "wine.desktop"}, ours),
            ("only the download type claimed", {download: "wine.desktop"}, ours),
            (".exe already ours, others differ", {program: ours, **others}, ours),
        )
        for name, chosen, expected in cases:
            defaults = {**dict.fromkeys(exe_handler.MIME_TYPES, ""), **chosen}
            config.write_text("[Default Applications]\n"
                              + "".join(f"{mime}={app};\n" for mime, app in chosen.items()))
            with self.subTest(name), patch.object(exe_handler, "xdg", side_effect=xdg), \
                    patch.object(exe_handler, "current_defaults", return_value=defaults):
                exe_handler.install()
                # The package also stays for a choice made for our type, which would be void without it.
                self.assertTrue(exe_handler.mime_package_path().exists())
                lines = config.read_text().splitlines()
                for mime, app in chosen.items():
                    self.assertIn(f"{mime}={app};", lines)
                self.assertEqual([line for line in lines if line.startswith(f"{exe_handler.EXE_TYPE}=")],
                                 [f"{exe_handler.EXE_TYPE}={expected};"])

    def test_reinstall_follows_the_application_chosen_after_removing_the_handler(self):
        config = self.root / "config/mimeapps.list"
        config.parent.mkdir()
        program = exe_handler.PE_TYPES[1]

        def xdg(args, env, *, required=False):
            if args[0] == exe_handler.XDG_MIME:
                (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
                    "[Default Applications]\n" + "".join(f"{mime}={exe_handler.DESKTOP_ID};\n" for mime in args[3:]))
            return ""

        def current(env):
            entries = dict(line.split("=", 1) for line in config.read_text().splitlines() if "=" in line)
            return {mime: entries.get(mime, "").split(";")[0] for mime in exe_handler.MIME_TYPES}

        removals = {"uninstall": lambda: self.assertEqual(exe_handler.main(["uninstall"]), 0),
                    "menu": lambda: exe_handler.configure(False, self.env)}
        for name, remove in removals.items():
            config.write_text(f"[Default Applications]\n{program}=one.desktop;\n")
            exe_handler.opt_out_path(self.env).unlink(missing_ok=True)
            with self.subTest(name), patch.object(exe_handler, "xdg", side_effect=xdg), \
                    patch.object(exe_handler, "current_defaults", side_effect=current):
                exe_handler.install()
                self.assertIn(f"{exe_handler.EXE_TYPE}=one.desktop;", config.read_text().splitlines())
                remove()
                self.assertEqual(config.read_text(), f"[Default Applications]\n{program}=one.desktop;\n")
                config.write_text(f"[Default Applications]\n{program}=two.desktop;\n")
                exe_handler.opt_out_path(self.env).unlink(missing_ok=True)  # The menu removal opts out.
                exe_handler.install()
                self.assertIn(f"{exe_handler.EXE_TYPE}=two.desktop;", config.read_text().splitlines())

    def test_removing_the_handler_from_the_menu_cleans_every_list(self):
        names = ("mimeapps.list", "sway-mimeapps.list")
        cleaned = self.write_lists(*names)
        for name in names:
            with (self.root / "config" / name).open("a") as stream:
                stream.write(f"{exe_handler.EXE_TYPE}=other.desktop;\n")
        exe_handler.configure(False, self.env)
        for name in names:
            self.assertEqual((self.root / "config" / name).read_text(), cleaned, name)

    def test_removing_the_handler_goes_on_past_a_list_that_cannot_be_edited(self):
        config = self.root / "config"
        target = self.root / "target.list"
        linked = config / "mimeapps.list"
        for kind in ("link", "folder"):
            with self.subTest(kind=kind):
                shutil.rmtree(config, ignore_errors=True)
                cleaned = self.write_lists("sway-mimeapps.list")
                target.write_text(f"[Default Applications]\n{exe_handler.EXE_TYPE}={exe_handler.DESKTOP_ID};\n")
                previous = target.read_text()
                if kind == "link":
                    linked.symlink_to(target)
                else:
                    linked.mkdir()
                launcher = exe_handler.desktop_path()
                package = exe_handler.mime_package_path()
                exe_handler.write_file(launcher, exe_handler.desktop_entry(), 0o644, replace=False)
                exe_handler.write_file(package, exe_handler.MIME_PACKAGE, 0o644, replace=False)
                with patch.object(exe_handler, "xdg", return_value=""), self.assertRaises(OSError):
                    exe_handler.configure(False, self.env)
                self.assertFalse(package.exists())
                self.assertFalse(launcher.exists())
                self.assertEqual((config / "sway-mimeapps.list").read_text(), cleaned)
                self.assertEqual(linked.is_symlink(), kind == "link")
                self.assertEqual(target.read_text(), previous)

    def test_downgrade_steps_name_every_list_that_may_keep_our_line(self):
        text = (ROOT / "docs/ACTUALIZACIONES.md").read_text(encoding="utf-8")
        steps = text.split("### Volver a una versión sin el tipo propio", 1)[1].split("\n## ", 1)[0]
        for name in ("~/.config/mimeapps.list", "~/.config/<escritorio>-mimeapps.list"):
            self.assertIn(name, steps)

    def test_header_rules_cover_every_offset_aligned_to_four_bytes(self):
        rules = exe_handler.windows_program_matches()
        for offset in (64, 0x84, 0xF8, 1020, 1024):
            with self.subTest(offset=offset):
                self.assertIn(f'offset="60" value="{offset}"', rules)

    def test_nothing_is_written_without_update_mime_database(self):
        defaults = dict.fromkeys(exe_handler.MIME_TYPES, "")
        with patch.object(exe_handler, "UPDATE_MIME", str(self.root / "missing")), \
                patch.object(exe_handler, "xdg") as xdg, self.assertRaises(FileNotFoundError):
            exe_handler.configure(True, self.env, expected=defaults)
        xdg.assert_not_called()
        self.assertFalse(exe_handler.desktop_path().exists())
        self.assertFalse(exe_handler.mime_package_path().exists())
        self.assertFalse((self.root / "config/mimeapps.list").exists())

    @unittest.skipUnless(os.access(exe_handler.UPDATE_MIME, os.X_OK) and os.access("/usr/bin/gio", os.X_OK),
                         "needs update-mime-database and gio")
    def test_exe_with_execute_permission_gets_our_type(self):
        env = {**self.env, "XDG_DATA_DIRS": "/usr/share"}
        exe_handler.set_mime_override(True, env)

        def info(path):
            return subprocess.run(  # noqa: S603 - fixed executable, test-owned path, no shell
                ["/usr/bin/gio", "info", "-a", "standard::content-type", str(path)],
                env=env, capture_output=True, text=True, check=True, timeout=10).stdout

        programs = {"GAME.EXE": pe_image(0x80), "setup.exe": pe_image(0xF8), "tool.exe": pe_image(0x80, subsystem=3),
                    "old.exe": ne_image(0x80), "dos.exe": b"MZ" + bytes(126),
                    "odd.exe": pe_image(0x84), "odd old.exe": ne_image(0x84),
                    "new dos.exe": bytes(mz_header(0, 128))}
        for name, content in programs.items():
            for mode in (0o755, 0o644):
                with self.subTest(name=name, mode=oct(mode)):
                    target = self.root / name
                    target.write_bytes(content)
                    target.chmod(mode)
                    self.assertIn(f"standard::content-type: {exe_handler.EXE_TYPE}\n", info(target))
        # Text that merely starts with MZ has no null byte: its name still decides.
        for name, content in (("notes.md", b"MZ are two letters\n"), ("data.json", b'MZ{"a": 1}\n')):
            with self.subTest(name=name):
                text = self.root / name
                text.write_bytes(content)
                output = info(text)
                self.assertIn("standard::content-type: ", output)
                self.assertNotIn(exe_handler.EXE_TYPE, output)
        # The documented limit: without a type from its name, an MZ file that Linux can run, such
        # as an APE program, gets our type too, and the launcher rejects it.
        portable = self.root / "portable program"
        portable.write_bytes(bytes(mz_header(0, 128)))
        portable.chmod(0o755)
        self.assertIn(f"standard::content-type: {exe_handler.EXE_TYPE}\n", info(portable))
        with self.assertRaises(ValueError):
            exe_handler.executable(str(portable))
        # Libraries and drivers are not programs: our header rule must not claim them.
        others = {"library.dll": pe_image(0x80, dll=True), "late.dll": pe_image(0xF8, dll=True),
                  "old.dll": ne_image(0x80, library=True), "driver.sys": pe_image(0x80, subsystem=1),
                  "odd.dll": pe_image(0x84, dll=True)}
        for name, content in others.items():
            with self.subTest(name=name):
                binary = self.root / name
                binary.write_bytes(content)
                output = info(binary)
                self.assertIn("standard::content-type: ", output)
                self.assertNotIn(exe_handler.EXE_TYPE, output)

    @unittest.skipUnless(os.access(exe_handler.UPDATE_MIME, os.X_OK) and os.access("/usr/bin/gio", os.X_OK),
                         "needs update-mime-database and gio")
    def test_libraries_and_drivers_with_a_late_header_keep_the_system_type(self):
        env = {**self.env, "XDG_DATA_DIRS": "/usr/share"}
        # Beyond byte 256 the system rule does not see the header, and these names give no type.
        files = {}
        # The system type depends on byte 24: both sides of 0x40.
        for offset in (0x108, 0x200):
            for byte in (0x3F, 0x40):
                library = pe_image(offset, dll=True, relocations=byte)
                files.update({
                    f"module {offset} {byte}.pyd": library,
                    f"addon {offset} {byte}.node": library,
                    f"plugin {offset} {byte}.asi": library,
                    f"library {offset} {byte}": library,
                    f"driver {offset} {byte}.bin": pe_image(offset, subsystem=1, relocations=byte),
                    f"old {offset} {byte}": ne_image(offset, library=True, relocations=byte),
                })
        for name, content in files.items():
            (self.root / name).write_bytes(content)

        def content_type(name):
            return subprocess.run(  # noqa: S603 - fixed executable, test-owned path, no shell
                ["/usr/bin/gio", "info", "-a", "standard::content-type", str(self.root / name)],
                env=env, capture_output=True, text=True, check=True, timeout=10,
            ).stdout.partition("standard::content-type: ")[2].strip()

        before = {name: content_type(name) for name in files}
        exe_handler.set_mime_override(True, env)
        for name in files:
            with self.subTest(name=name):
                self.assertTrue(before[name])
                self.assertEqual(content_type(name), before[name])

    def test_no_script_copy_is_installed_and_the_one_left_by_earlier_versions_is_removed(self):
        copy = self.root / "data/swayshell/swayshell-run-exe.sh"
        defaults = dict.fromkeys(exe_handler.MIME_TYPES, "")

        def xdg(args, env, *, required=False):
            if args[0] == exe_handler.XDG_MIME:
                (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
                    "[Default Applications]\n" + "".join(
                        f"{mime}={exe_handler.DESKTOP_ID};\n" for mime in args[3:]))
            return ""

        with patch.object(exe_handler, "xdg", side_effect=xdg), \
                patch.object(exe_handler, "current_defaults", return_value=defaults), \
                patch.object(exe_thumbnail, "setup"):
            for name, apply in (("install", exe_handler.install),
                                ("register", lambda: exe_handler.configure(True, self.env, expected=defaults)),
                                ("unregister", lambda: exe_handler.configure(False, self.env))):
                with self.subTest(action=name):
                    apply()
                    self.assertFalse(os.path.lexists(copy))
                    copy.parent.mkdir(parents=True, exist_ok=True)
                    copy.write_bytes(b"#!/usr/bin/bash\n# swayshell run-exe launcher\nexit 0\n")
                    apply()
                    self.assertFalse(os.path.lexists(copy))

    def test_foreign_file_or_link_at_the_old_copy_path_is_kept_and_does_not_block(self):
        copy = self.root / "data/swayshell/swayshell-run-exe.sh"
        copy.parent.mkdir(parents=True)
        foreign = self.root / "foreign"
        # A link is kept even when it points to a file that carries the old marker.
        foreign.write_bytes(b"#!/usr/bin/bash\n# swayshell run-exe launcher\n")
        for symlink in (False, True):
            with self.subTest(symlink=symlink), patch.object(exe_handler, "xdg", return_value=""):
                if symlink:
                    copy.symlink_to(foreign)
                else:
                    copy.write_text("user contents\n")
                try:
                    exe_handler.configure(False, self.env)
                    self.assertEqual(copy.is_symlink(), symlink)
                    self.assertTrue(copy.exists())
                    self.assertFalse(exe_handler.registered())
                finally:
                    copy.unlink()

    def test_failed_change_keeps_the_copy_still_run_by_an_old_desktop_file(self):
        copy = self.root / "data/swayshell/swayshell-run-exe.sh"
        copy.parent.mkdir(parents=True)
        script = b"#!/usr/bin/bash\n# swayshell run-exe launcher\nexit 0\n"
        copy.write_bytes(script)
        desktop = exe_handler.desktop_path()
        desktop.parent.mkdir(parents=True)
        old = exe_handler.DESKTOP_MARKER + f'Type=Application\nExec="{copy}" %f\n'.encode()
        desktop.write_bytes(old)
        config = self.root / "config/mimeapps.list"
        config.parent.mkdir()
        foreign = self.root / "foreign mimeapps.list"
        foreign.write_text("[Default Applications]\n")
        defaults = dict.fromkeys(exe_handler.MIME_TYPES, "")
        changed = dict.fromkeys(exe_handler.MIME_TYPES, "chosen.desktop")
        failure = subprocess.CalledProcessError(1, exe_handler.XDG_MIME)
        for name, enable, linked, current, error in (
            ("register with linked associations", True, True, defaults, None),
            ("unregister with linked associations", False, True, defaults, None),
            ("defaults changed during confirmation", True, False, changed, None),
            ("xdg-mime failure", True, False, defaults, failure),
        ):
            with self.subTest(failure=name), \
                    patch.object(exe_handler, "xdg", return_value="", side_effect=error), \
                    patch.object(exe_handler, "current_defaults", return_value=current):
                if linked:
                    config.symlink_to(foreign)
                try:
                    with self.assertRaises((OSError, subprocess.SubprocessError)):
                        exe_handler.configure(enable, self.env, expected=defaults)
                    self.assertEqual(desktop.read_bytes(), old)
                    self.assertTrue(copy.is_file())
                    self.assertEqual(copy.read_bytes(), script)
                finally:
                    config.unlink(missing_ok=True)

    def test_copy_that_cannot_be_deleted_does_not_block_registering_or_removing(self):
        copy = self.root / "data/swayshell/swayshell-run-exe.sh"
        copy.parent.mkdir(parents=True)
        copy.write_bytes(b"#!/usr/bin/bash\n# swayshell run-exe launcher\nexit 0\n")
        defaults = dict.fromkeys(exe_handler.MIME_TYPES, "")
        unlink = Path.unlink

        def read_only(path, missing_ok=False):
            if path == copy:
                raise PermissionError(13, "Permission denied", str(path))
            unlink(path, missing_ok=missing_ok)

        def xdg(args, env, *, required=False):
            if args[0] == exe_handler.XDG_MIME:
                (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
                    "[Default Applications]\n" + "".join(
                        f"{mime}={exe_handler.DESKTOP_ID};\n" for mime in args[3:]))
            return ""

        with patch.object(Path, "unlink", read_only), patch.object(exe_handler, "xdg", side_effect=xdg), \
                patch.object(exe_handler, "current_defaults", return_value=defaults):
            exe_handler.configure(True, self.env, expected=defaults)
            self.assertTrue(exe_handler.registered())
            exe_handler.configure(False, self.env)
        self.assertFalse(exe_handler.registered())
        self.assertNotIn(exe_handler.DESKTOP_ID, (self.root / "config/mimeapps.list").read_text())
        self.assertTrue(copy.is_file())

    def test_failed_database_update_keeps_the_copy_only_while_the_menu_can_retry(self):
        copy = self.root / "data/swayshell/swayshell-run-exe.sh"
        copy.parent.mkdir(parents=True)
        desktop = exe_handler.desktop_path()
        desktop.parent.mkdir(parents=True)
        defaults = dict.fromkeys(exe_handler.MIME_TYPES, "")

        failing = True

        def xdg(args, env, *, required=False):
            if args[0] == exe_handler.XDG_MIME:
                (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
                    "[Default Applications]\n" + "".join(
                        f"{mime}={exe_handler.DESKTOP_ID};\n" for mime in args[3:]))
            elif required and failing:
                raise subprocess.CalledProcessError(1, args[0])
            return ""

        for name, enable in (("remove", False), ("rewrite", True)):
            with self.subTest(change=name), patch.object(exe_handler, "xdg", side_effect=xdg), \
                    patch.object(exe_handler, "current_defaults", return_value=defaults):
                copy.write_bytes(b"#!/usr/bin/bash\n# swayshell run-exe launcher\nexit 0\n")
                desktop.write_bytes(exe_handler.DESKTOP_MARKER + f'Exec="{copy}" %f\n'.encode())
                failing = True
                with self.assertRaises(subprocess.CalledProcessError):
                    exe_handler.configure(enable, self.env, expected=defaults)
                # A removed desktop file leaves nothing to retry from, so its copy goes with it.
                self.assertEqual(os.path.lexists(copy), enable)
                self.assertEqual(desktop.exists(), enable)
                failing = False
                exe_handler.configure(enable, self.env, expected=defaults)
                self.assertFalse(os.path.lexists(copy))
                self.assertEqual(desktop.exists(), enable)

    def test_custom_data_home_removes_the_old_pair_only_when_registration_cannot_revert(self):
        old = self.root / ".local/share/swayshell/swayshell-run-exe.sh"
        old.parent.mkdir(parents=True)
        desktop = self.root / ".local/share/applications" / exe_handler.DESKTOP_ID
        desktop.parent.mkdir(parents=True)
        script = b"#!/usr/bin/bash\n# swayshell run-exe launcher\nexit 0\n"
        entry = exe_handler.DESKTOP_MARKER + f'Type=Application\nExec="{old}" %f\n'.encode()
        old.write_bytes(script)
        desktop.write_bytes(entry)
        config = self.root / "config/mimeapps.list"
        defaults = dict.fromkeys(exe_handler.MIME_TYPES, "")
        old_refresh = [exe_handler.UPDATE_DATABASE, str(desktop.parent)]
        new_refresh = [exe_handler.UPDATE_DATABASE, str(exe_handler.desktop_path().parent)]
        write_file = exe_handler.write_file
        failure = None
        refreshed = []

        def xdg(args, env, *, required=False):
            if args[0] == exe_handler.XDG_MIME:
                (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
                    "[Default Applications]\n" + "".join(
                        f"{mime}={exe_handler.DESKTOP_ID};\n" for mime in args[3:]))
                return ""
            refreshed.append((args, required))
            if required and failure == "database update":
                raise subprocess.CalledProcessError(1, args[0])
            if required and failure == "settings changed":
                config.write_text("[Added Associations]\n")
            return ""

        def write(path, content, mode, *, replace):
            if path == config and failure == "associations write":
                raise PermissionError(13, "Permission denied", str(path))
            write_file(path, content, mode, replace=replace)

        with patch.object(exe_handler, "xdg", side_effect=xdg), \
                patch.object(exe_handler, "write_file", side_effect=write), \
                patch.object(exe_handler, "current_defaults", return_value=defaults):
            for failure in ("database update", "settings changed", "associations write"):
                with self.subTest(failure=failure):
                    config.unlink(missing_ok=True)
                    refreshed.clear()
                    with self.assertRaises((OSError, subprocess.SubprocessError)):
                        exe_handler.configure(True, self.env, expected=defaults)
                    self.assertFalse(exe_handler.registered())
                    self.assertTrue(desktop.is_file())
                    self.assertEqual(desktop.read_bytes(), entry)
                    self.assertEqual(old.read_bytes(), script)
                    self.assertNotIn(old_refresh, [args for args, _ in refreshed])
            failure = None
            config.unlink(missing_ok=True)
            refreshed.clear()
            exe_handler.configure(True, self.env, expected=defaults)
        self.assertTrue(exe_handler.registered())
        self.assertFalse(os.path.lexists(desktop))
        self.assertFalse(os.path.lexists(old))
        # The old folder is refreshed too, without making the change depend on it.
        mime_refresh = exe_handler.commands(exe_handler.desktop_path())[2]
        self.assertEqual(refreshed, [(new_refresh, True), (mime_refresh, True), (old_refresh, False)])

    def test_copy_in_the_old_fixed_location_is_removed_with_a_custom_data_home(self):
        # Up to v0.1.26 the copy was in ~/.local/share even with XDG_DATA_HOME set.
        old = self.root / ".local/share/swayshell/swayshell-run-exe.sh"
        current = self.root / "data/swayshell/swayshell-run-exe.sh"
        script = b"#!/usr/bin/bash\n# swayshell run-exe launcher\nexit 0\n"
        foreign = self.root / "foreign"
        foreign.write_bytes(script)
        for path in (old, current):
            path.parent.mkdir(parents=True)
            path.write_bytes(script)
        with patch.object(exe_handler, "xdg", return_value=""):
            exe_handler.configure(False, self.env)
            self.assertFalse(os.path.lexists(old))
            self.assertFalse(os.path.lexists(current))
            for symlink in (False, True):
                with self.subTest(symlink=symlink):
                    if symlink:
                        old.symlink_to(foreign)
                    else:
                        old.write_text("user contents\n")
                    try:
                        exe_handler.configure(False, self.env)
                        self.assertEqual(old.is_symlink(), symlink)
                        self.assertTrue(old.exists())
                    finally:
                        old.unlink()

    def test_old_desktop_file_that_runs_the_old_copy_is_removed_with_it_only_if_own(self):
        old = self.root / ".local/share/swayshell/swayshell-run-exe.sh"
        old.parent.mkdir(parents=True)
        desktop = self.root / ".local/share/applications" / exe_handler.DESKTOP_ID
        desktop.parent.mkdir(parents=True)
        script = b"#!/usr/bin/bash\n# swayshell run-exe launcher\nexit 0\n"
        run = f'Exec="{old}" %f\n'.encode()
        foreign = self.root / "foreign desktop"
        foreign.write_bytes(exe_handler.DESKTOP_MARKER + run)
        for kind in ("own", "foreign", "link", "own without the copy"):
            with self.subTest(desktop=kind), patch.object(exe_handler, "xdg", return_value="") as xdg:
                old.write_bytes(script)
                desktop.unlink(missing_ok=True)
                if kind == "link":
                    desktop.symlink_to(foreign)
                elif kind == "own without the copy":
                    desktop.write_bytes(exe_handler.DESKTOP_MARKER + b"Exec=/elsewhere/run-exe.sh %f\n")
                else:
                    desktop.write_bytes((exe_handler.DESKTOP_MARKER if kind == "own" else b"") + run)
                exe_handler.configure(False, self.env)
                self.assertEqual(os.path.lexists(desktop), kind != "own")
                self.assertEqual(os.path.lexists(old), kind in ("foreign", "link"))
                self.assertEqual([call.args[0] for call in xdg.call_args_list],
                                 [[exe_handler.UPDATE_DATABASE, str(desktop.parent)]] if kind == "own" else [])

    def test_tool_output_that_is_not_utf8_does_not_interrupt_install_or_cleanup(self):
        old = self.root / ".local/share/swayshell/swayshell-run-exe.sh"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"#!/usr/bin/bash\n# swayshell run-exe launcher\nexit 0\n")
        desktop = self.root / ".local/share/applications" / exe_handler.DESKTOP_ID
        desktop.parent.mkdir(parents=True)
        desktop.write_bytes(exe_handler.DESKTOP_MARKER + f'Exec="{old}" %f\n'.encode())
        # update-desktop-database names the files it rejects, whatever their encoding.
        tool = self.root / "update-desktop-database"
        tool.write_text("#!/usr/bin/sh\nprintf 'bad\\377.desktop\\n'\nprintf 'bad\\377.desktop\\n' >&2\n")
        tool.chmod(0o700)
        chosen = dict.fromkeys(exe_handler.MIME_TYPES, "chosen.desktop")

        with patch.object(exe_handler, "UPDATE_DATABASE", str(tool)), \
                patch.object(exe_handler, "UPDATE_MIME", str(tool)), \
                patch.object(exe_handler, "current_defaults", return_value=chosen), \
                patch.object(exe_thumbnail, "setup") as setup:
            exe_handler.install()

        setup.assert_not_called()
        self.assertTrue(exe_handler.registered())
        self.assertFalse(os.path.lexists(old))
        self.assertFalse(os.path.lexists(desktop))

    def test_opt_out_survives_install_until_explicitly_enabled(self):
        defaults = dict.fromkeys(exe_handler.MIME_TYPES, "")

        def xdg(args, env, *, required=False):
            if args[0] == exe_handler.XDG_MIME:
                (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
                    "[Default Applications]\n" + "".join(
                        f"{mime}={exe_handler.DESKTOP_ID};\n" for mime in args[3:]))
            return ""

        with patch.object(exe_handler, "xdg", side_effect=xdg), \
                patch.object(exe_handler, "current_defaults", return_value=defaults) as query:
            exe_handler.configure(True, self.env, expected=defaults)
            exe_handler.configure(False, self.env)
            marker = self.root / "config/swayshell/exe-handler-opt-out"
            self.assertTrue(marker.is_file())
            self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
            self.assertEqual(marker.parent.stat().st_mode & 0o777, 0o700)
            query.reset_mock()
            for _ in range(2):
                exe_handler.install()
                self.assertFalse(exe_handler.registered())
                self.assertTrue(marker.exists())
                self.assertNotIn(exe_handler.DESKTOP_ID, (self.root / "config/mimeapps.list").read_text())
            query.assert_not_called()
            # Also cover opting out while an installer was waiting for the lock.
            exe_handler.configure(True, self.env, expected=defaults, preserve_other=True)
            self.assertFalse(exe_handler.registered())
            exe_handler.configure(True, self.env, expected=defaults)
            self.assertFalse(marker.exists())
            self.assertTrue(exe_handler.registered())
            exe_handler.install()
            self.assertTrue(exe_handler.registered())

    def registered_profile(self):
        """Our launcher, thumbnailer and entries next to another application's, as install leaves them."""
        mime = exe_handler.MIME_TYPES
        config = self.root / "config/mimeapps.list"
        config.parent.mkdir()
        config.write_text(f"[Default Applications]\n{mime[0]}={exe_handler.DESKTOP_ID};chosen.desktop;\n"
                          f"{mime[1]}={exe_handler.DESKTOP_ID};\ntext/plain=editor.desktop;\n")
        exe_handler.write_file(exe_handler.desktop_path(), exe_handler.desktop_entry(), 0o644, replace=False)
        exe_thumbnail.setup(True)
        marker = self.root / "config/swayshell/exe-handler-opt-out"
        marker.parent.mkdir()
        marker.write_bytes(b"")
        return config, marker

    def test_uninstall_removes_the_launcher_thumbnailer_and_only_our_entries(self):
        config, marker = self.registered_profile()
        self.assertTrue(exe_handler.registered() and exe_thumbnail.registered())
        with patch.object(exe_handler, "xdg", return_value="") as xdg:
            self.assertEqual(exe_handler.main(["uninstall"]), 0)
        self.assertFalse(exe_handler.registered())
        self.assertFalse(exe_handler.desktop_path().exists())
        self.assertFalse((exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION).exists())
        self.assertEqual(config.read_text(), f"[Default Applications]\n{exe_handler.MIME_TYPES[0]}=chosen.desktop;\n"
                                             "text/plain=editor.desktop;\n")
        self.assertTrue(marker.exists())
        xdg.assert_called_once()
        self.assertEqual(xdg.call_args.args[0][0], exe_handler.UPDATE_DATABASE)
        self.notify.assert_not_called()
        # Running it again, with nothing left, is not an error.
        with patch.object(exe_handler, "xdg", return_value="") as xdg:
            self.assertEqual(exe_handler.main(["uninstall"]), 0)
        xdg.assert_not_called()

    def test_uninstall_with_nothing_installed_creates_nothing(self):
        with patch.object(exe_handler, "xdg", return_value="") as xdg:
            self.assertEqual(exe_handler.main(["uninstall"]), 0)
        xdg.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_uninstall_keeps_files_the_user_changed_or_replaced(self):
        config, marker = self.registered_profile()
        before = config.read_text()
        launcher = exe_handler.desktop_path()
        launcher.write_text("[Desktop Entry]\nName=Mine\n")
        thumbnailer = exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION
        thumbnailer.write_text("[Thumbnailer Entry]\nExec=/usr/bin/mine %i %o\n")
        with patch.object(exe_handler, "xdg", return_value="") as xdg, redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(exe_handler.main(["uninstall"]), 0)
        xdg.assert_not_called()
        self.assertTrue(self.said("startmenu.exe_launcher_kept", errors.getvalue(), path=launcher), errors.getvalue())
        self.assertTrue(self.said("startmenu.exe_thumbnailer_kept", errors.getvalue(), path=thumbnailer),
                        errors.getvalue())
        self.assertEqual(launcher.read_text(), "[Desktop Entry]\nName=Mine\n")
        self.assertEqual(thumbnailer.read_text(), "[Thumbnailer Entry]\nExec=/usr/bin/mine %i %o\n")
        self.assertEqual(config.read_text(), before)
        self.assertTrue(marker.exists())

    def test_uninstall_reports_a_failed_refresh_but_still_removes_the_thumbnailer(self):
        self.registered_profile()
        with patch.object(exe_handler, "xdg", side_effect=subprocess.CalledProcessError(1, "refresh")):
            self.assertEqual(exe_handler.main(["uninstall"]), 1)
        self.assertFalse(exe_thumbnail.registered())
        self.notify.assert_not_called()

    def test_uninstall_removes_the_launcher_even_if_the_exe_type_cannot_be_removed(self):
        package = exe_handler.mime_package_path()
        old = self.root / "data/swayshell/swayshell-run-exe.sh"
        for error in (FileNotFoundError(exe_handler.UPDATE_MIME), subprocess.CalledProcessError(1, "refresh")):
            with self.subTest(error=type(error).__name__):
                exe_handler.write_file(exe_handler.desktop_path(), exe_handler.desktop_entry(), 0o644, replace=False)
                exe_handler.write_file(package, exe_handler.MIME_PACKAGE, 0o644, replace=package.exists())
                old.parent.mkdir(parents=True, exist_ok=True)
                old.write_bytes(exe_handler.SCRIPT_MARKER + b"exit 0\n")

                def xdg(args, env, *, required=False, failure=error):
                    if args[0] == exe_handler.UPDATE_MIME:
                        raise failure
                    return ""

                with patch.object(exe_handler, "xdg", side_effect=xdg) as call:
                    self.assertEqual(exe_handler.main(["uninstall"]), 1)
                self.assertIn(exe_handler.UPDATE_DATABASE, [c.args[0][0] for c in call.call_args_list])
                self.assertFalse(exe_handler.desktop_path().exists())
                self.assertFalse(old.exists())
                # The package stays, so that a later run still refreshes the type database.
                self.assertTrue(package.exists())
        self.assertEqual(self.uninstall(), (0, ""))
        self.assertFalse(package.exists())

    def uninstall(self):
        """Run uninstall with the refresh tools mocked: (status, what it told the user)."""
        with patch.object(exe_handler, "xdg", return_value=""), redirect_stderr(io.StringIO()) as errors:
            return exe_handler.main(["uninstall"]), errors.getvalue()

    def said(self, key, output, **fields):
        """Whether the output carries the message, in whichever language the host uses."""
        catalogs = (json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
                    for language in ("es", "en"))
        return any(catalog[key].format(**fields) in output.splitlines() for catalog in catalogs)

    def test_uninstall_says_when_it_keeps_a_changed_launcher_or_a_thumbnailer_of_another_copy(self):
        # Paths with spaces reach the notices whole.
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root / "user data")}):
            config, _ = self.registered_profile()
            before = config.read_text()
            launcher = exe_handler.desktop_path()
            launcher.write_text("[Desktop Entry]\nName=Mine\n")
            thumbnailer = exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION
            ours = thumbnailer.read_bytes()
            other = ours.replace(b"exe_thumbnail.py", b"other copy/exe_thumbnail.py")
            self.assertNotEqual(other, ours)
            thumbnailer.write_bytes(other)
            status, errors = self.uninstall()
            self.assertEqual(status, 0, errors)
            self.assertTrue(self.said("startmenu.exe_launcher_kept", errors, path=launcher), errors)
            self.assertTrue(self.said("startmenu.exe_thumbnailer_kept", errors, path=thumbnailer), errors)
            self.assertIn("user data", errors)
            self.assertEqual(thumbnailer.read_bytes(), other)
            self.assertEqual(launcher.read_text(), "[Desktop Entry]\nName=Mine\n")
            self.assertEqual(config.read_text(), before)
            # The same files in a second run keep telling it; nothing else is said.
            self.assertEqual(self.uninstall(), (0, errors))

    def test_uninstall_keeps_a_changed_launcher_and_its_lists_but_removes_our_thumbnailer(self):
        config, _ = self.registered_profile()
        before = config.read_text()
        launcher = exe_handler.desktop_path()
        launcher.write_text("[Desktop Entry]\nName=Mine\n")
        thumbnailer = exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION
        status, errors = self.uninstall()
        self.assertEqual(status, 0, errors)
        self.assertTrue(self.said("startmenu.exe_launcher_kept", errors, path=launcher), errors)
        self.assertFalse(self.said("startmenu.exe_thumbnailer_kept", errors, path=thumbnailer), errors)
        self.assertFalse(thumbnailer.exists())
        self.assertEqual(launcher.read_text(), "[Desktop Entry]\nName=Mine\n")
        self.assertEqual(config.read_text(), before)

    def occupy(self, path, kind):
        """Put something that is not a regular file at path: a link to a file, a dangling link or a folder."""
        path.parent.mkdir(parents=True, exist_ok=True)
        if kind == "folder":
            path.mkdir()
            (path / "inside").write_text("mine")
        elif kind == "link":
            target = self.root / "somewhere else"
            target.write_text("mine")
            path.symlink_to(target)
        else:
            path.symlink_to(self.root / "missing")

    def test_uninstall_keeps_links_and_folders_in_place_of_the_launcher_or_thumbnailer_with_a_notice(self):
        # Each case must agree: --check finds nothing to remove, and the real run keeps it, says so and succeeds.
        thumbnailer = exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION
        for which, path, key in (("launcher", exe_handler.desktop_path(), "startmenu.exe_launcher_kept"),
                                 ("thumbnailer", thumbnailer, "startmenu.exe_thumbnailer_kept")):
            for kind in ("folder", "link", "dangling link"):
                with self.subTest(which=which, kind=kind):
                    for child in self.root.iterdir():
                        shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
                    config = self.root / "config/mimeapps.list"
                    if which == "launcher":  # Its entries stay with it.
                        config.parent.mkdir()
                        config.write_text(
                            f"[Default Applications]\n{exe_handler.MIME_TYPES[0]}={exe_handler.DESKTOP_ID};\n")
                    self.occupy(path, kind)
                    mode = os.lstat(path).st_mode
                    before = config.read_bytes() if config.exists() else None
                    with redirect_stderr(io.StringIO()) as checked:
                        self.assertEqual(exe_handler.main(["uninstall", "--check"]), exe_handler.NOTHING_TO_REMOVE)
                    self.assertEqual(checked.getvalue(), "")
                    status, errors = self.uninstall()
                    self.assertEqual(status, 0, errors)
                    self.assertTrue(self.said(key, errors, path=path), errors)
                    self.assertEqual(os.lstat(path).st_mode, mode)
                    self.assertEqual(config.read_bytes() if config.exists() else None, before)
                    self.notify.assert_not_called()

    def test_check_fails_like_uninstall_when_the_thumbnailer_folder_cannot_be_read(self):
        # A link in place of the thumbnailers folder makes both fail; neither may claim there is nothing to do.
        folder = exe_thumbnail.registration_directory()
        folder.parent.mkdir(parents=True)
        (self.root / "elsewhere").mkdir()
        folder.symlink_to(self.root / "elsewhere")
        with redirect_stderr(io.StringIO()) as errors:
            check = exe_handler.main(["uninstall", "--check"])
        self.assertNotIn(check, (0, exe_handler.NOTHING_TO_REMOVE))
        self.assertEqual(errors.getvalue(), "")
        with patch.object(exe_handler, "xdg", return_value=""):
            self.assertEqual(exe_handler.main(["uninstall"]), 1)
        self.notify.assert_not_called()

    def assert_check_and_uninstall_both_fail(self):
        with redirect_stderr(io.StringIO()) as errors:
            check = exe_handler.main(["uninstall", "--check"])
        self.assertNotIn(check, (0, exe_handler.NOTHING_TO_REMOVE))
        self.assertEqual(errors.getvalue(), "")
        with patch.object(exe_handler, "xdg", return_value=""), redirect_stderr(io.StringIO()):
            self.assertEqual(exe_handler.main(["uninstall"]), 1)
        self.notify.assert_not_called()

    def test_check_fails_like_uninstall_when_the_configuration_folder_is_a_link(self):
        (self.root / "elsewhere").mkdir()
        (self.root / "config").symlink_to(self.root / "elsewhere")
        self.assert_check_and_uninstall_both_fail()
        # Even with our thumbnailer to remove, which --check would otherwise announce first.
        exe_thumbnail.setup(True)
        self.assert_check_and_uninstall_both_fail()

    @unittest.skipIf(os.getuid() == 0, "root puede leer pese a los permisos de la carpeta")
    def test_check_fails_like_uninstall_when_the_configuration_folder_cannot_be_read(self):
        config = self.root / "config"
        config.mkdir()
        config.chmod(0o300)
        self.addCleanup(config.chmod, 0o700)
        self.assert_check_and_uninstall_both_fail()

    def test_uninstall_does_not_say_it_kept_a_thumbnailer_it_could_not_even_look_for(self):
        # A data folder with ".." and a path of this copy that is not printable are not a conflict.
        thumbnailer = exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION
        exe_thumbnail.setup(True)
        with patch.object(exe_thumbnail, "registration", side_effect=ValueError("Invalid thumbnailer path")):
            self.assert_thumbnailer_unusable(thumbnailer)
        self.assertTrue(thumbnailer.exists())  # Nothing was removed.
        data = self.root / "data/../other"
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(data)}):
            self.assert_thumbnailer_unusable(exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION)

    def assert_thumbnailer_unusable(self, thumbnailer):
        with redirect_stderr(io.StringIO()) as checked:
            check = exe_handler.main(["uninstall", "--check"])
        self.assertNotIn(check, (0, exe_handler.NOTHING_TO_REMOVE))
        self.assertEqual(checked.getvalue(), "")
        with patch.object(exe_handler, "xdg", return_value=""), redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(exe_handler.main(["uninstall"]), 1)
        self.assertTrue(self.said("startmenu.exe_thumbnailer_unusable", errors.getvalue()), errors.getvalue())
        self.assertFalse(self.said("startmenu.exe_thumbnailer_kept", errors.getvalue(), path=thumbnailer),
                         errors.getvalue())
        self.notify.assert_not_called()

    def test_uninstall_is_silent_when_everything_it_finds_is_ours(self):
        self.registered_profile()
        status, errors = self.uninstall()
        self.assertEqual((status, errors), (0, ""))

    def test_uninstall_removes_a_stale_entry_without_a_launcher(self):
        config = self.root / "config/mimeapps.list"
        config.parent.mkdir()
        config.write_text(
            f"[Default Applications]\n{exe_handler.MIME_TYPES[0]}={exe_handler.DESKTOP_ID};mine.desktop;\n"
            "text/plain=editor.desktop;\n")
        self.assertEqual(exe_handler.main(["uninstall", "--check"]), 0)
        status, errors = self.uninstall()
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(config.read_text(), f"[Default Applications]\n{exe_handler.MIME_TYPES[0]}=mine.desktop;\n"
                                             "text/plain=editor.desktop;\n")
        self.assertEqual(exe_handler.main(["uninstall", "--check"]), exe_handler.NOTHING_TO_REMOVE)

    def legacy_pair(self, *, script=True, desktop=True, entry=None):
        old = self.root / ".local/share/swayshell/swayshell-run-exe.sh"
        launcher = self.root / ".local/share/applications" / exe_handler.DESKTOP_ID
        for path in (old, launcher):
            path.parent.mkdir(parents=True, exist_ok=True)
        if script:
            old.write_bytes(exe_handler.SCRIPT_MARKER + b"exit 0\n")
        if desktop:
            launcher.write_bytes(entry if entry is not None else
                                 exe_handler.DESKTOP_MARKER + f'Type=Application\nExec="{old}" %f\n'.encode())
        return old, launcher

    def write_lists(self, *names):
        """Write the default-application lists, each with our id and another one; return the cleaned text."""
        text = (f"[Default Applications]\n{exe_handler.MIME_TYPES[0]}={exe_handler.DESKTOP_ID};mine.desktop;\n"
                "text/plain=editor.desktop;\n")
        for name in names:
            path = self.root / "config" / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
        return text.replace(f"{exe_handler.DESKTOP_ID};", "")

    def test_uninstall_removes_our_entry_from_every_list_not_only_the_one_install_wrote_to(self):
        # install() wrote to mimeapps.list; sway-mimeapps.list and another desktop's list appeared later.
        cleaned = self.write_lists("mimeapps.list", "sway-mimeapps.list", "wlroots-mimeapps.list",
                                   "other-mimeapps.list")
        exe_handler.write_file(exe_handler.desktop_path(), exe_handler.desktop_entry(), 0o644, replace=False)
        with patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "sway:wlroots"}):
            self.assertEqual(exe_handler.main(["uninstall", "--check"]), 0)
            self.assertEqual(self.uninstall(), (0, ""))
            self.assertEqual(exe_handler.main(["uninstall", "--check"]), exe_handler.NOTHING_TO_REMOVE)
        config = self.root / "config"
        for name in ("mimeapps.list", "sway-mimeapps.list", "wlroots-mimeapps.list"):
            self.assertEqual((config / name).read_text(), cleaned, name)
        # A list of a desktop that is not ours (not in XDG_CURRENT_DESKTOP) is nobody's business here.
        self.assertIn(exe_handler.DESKTOP_ID, (config / "other-mimeapps.list").read_text())
        self.assertFalse(exe_handler.desktop_path().exists())

    def test_check_sees_our_entry_in_a_list_after_the_first_one(self):
        self.write_lists("mimeapps.list")
        (self.root / "config/sway-mimeapps.list").write_text("[Default Applications]\ntext/plain=editor.desktop;\n")
        self.assertEqual(exe_handler.main(["uninstall", "--check"]), 0)

    def test_uninstall_keeps_lists_that_are_links_or_not_regular_files_and_still_cleans_the_others(self):
        for kind in ("link", "dangling link", "folder"):
            with self.subTest(kind=kind):
                config = self.root / "config"
                shutil.rmtree(config, ignore_errors=True)
                cleaned = self.write_lists("mimeapps.list")
                target = self.root / "target.list"
                target.write_text(f"[Default Applications]\n{exe_handler.MIME_TYPES[0]}={exe_handler.DESKTOP_ID};\n")
                other = config / "sway-mimeapps.list"
                if kind == "link":
                    other.symlink_to(target)
                elif kind == "dangling link":
                    other.symlink_to(self.root / "missing.list")
                else:
                    other.mkdir()
                launcher = exe_handler.desktop_path()
                launcher.unlink(missing_ok=True)
                exe_handler.write_file(launcher, exe_handler.desktop_entry(), 0o644, replace=False)
                with redirect_stderr(io.StringIO()) as errors:
                    check = exe_handler.main(["uninstall", "--check"])
                self.assertEqual((check, errors.getvalue()), (0, ""))
                status, _ = self.uninstall()
                self.assertEqual(status, 1)
                # The list that can be edited is clean, the others are left as they were, and the
                # launcher stays so that a retry finds everything again.
                self.assertEqual((config / "mimeapps.list").read_text(), cleaned)
                self.assertTrue(other.is_symlink() if "link" in kind else other.is_dir())
                self.assertIn(exe_handler.DESKTOP_ID, target.read_text())
                self.assertTrue(launcher.exists())
        self.notify.assert_not_called()

    def test_uninstall_removes_the_old_copy_even_if_the_refresh_fails_after_the_launcher_is_gone(self):
        self.registered_profile()
        old, old_launcher = self.legacy_pair()

        def xdg(args, env, *, required=False):
            if required:
                raise subprocess.CalledProcessError(1, args[0])
            return ""

        with patch.object(exe_handler, "xdg", side_effect=xdg):
            self.assertEqual(exe_handler.main(["uninstall"]), 1)
        self.assertFalse(exe_handler.desktop_path().exists())
        self.assertFalse(os.path.lexists(old))
        self.assertFalse(os.path.lexists(old_launcher))
        self.assertFalse(exe_thumbnail.registered())

    def test_uninstall_keeps_the_old_copies_when_the_launcher_is_foreign_or_the_lists_or_launcher_fail(self):
        real_write, real_unlink = exe_handler.write_file, Path.unlink

        def foreign_launcher():
            exe_handler.desktop_path().write_text("[Desktop Entry]\nName=Mine\n")
            return 0, (), False

        def failing_lists():
            def write(path, *args, **options):
                if path.name == "mimeapps.list":
                    raise PermissionError(path)
                return real_write(path, *args, **options)
            return 1, (patch.object(exe_handler, "write_file", side_effect=write),), False

        def failing_launcher_delete():
            launcher = exe_handler.desktop_path()

            def unlink(path, *args, **options):
                if path == launcher:
                    raise PermissionError(path)
                return real_unlink(path, *args, **options)
            # The entries are already gone when the launcher cannot be deleted.
            return 1, (patch.object(Path, "unlink", autospec=True, side_effect=unlink),), True

        for name, scenario in (("foreign launcher", foreign_launcher), ("lists fail", failing_lists),
                               ("launcher cannot be deleted", failing_launcher_delete)):
            with self.subTest(case=name):
                for child in list(self.root.iterdir()):
                    shutil.rmtree(child)
                config, _ = self.registered_profile()
                old, old_launcher = self.legacy_pair()
                status, patches, entries_removed = scenario()
                before = {path: path.read_bytes() for path in (old, old_launcher)}
                lists = config.read_bytes()
                with ExitStack() as stack:
                    for patcher in patches:
                        stack.enter_context(patcher)
                    result, errors = self.uninstall()
                self.assertEqual(result, status, errors)
                self.assertEqual({path: path.read_bytes() for path in (old, old_launcher)}, before)
                self.assertTrue(exe_handler.desktop_path().exists())
                self.assertEqual(config.read_bytes(), exe_handler.update_defaults(lists) if entries_removed else lists)
                self.assertFalse(exe_thumbnail.registered())

    def test_uninstall_keeps_the_old_copies_when_the_configuration_folder_is_a_link_not_a_folder_or_unopenable(self):
        config = self.root / "config"
        for name in ("link", "not a folder", "unreadable"):
            with self.subTest(configuration=name):
                if name == "unreadable" and os.getuid() == 0:
                    self.skipTest("root can read despite the folder permissions")
                for child in list(self.root.iterdir()):
                    if child.is_symlink():
                        child.unlink()
                        continue
                    child.chmod(0o700)
                    if child.is_dir():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                old, old_launcher = self.legacy_pair()
                if name == "link":
                    (self.root / "elsewhere").mkdir()
                    config.symlink_to(self.root / "elsewhere")
                elif name == "not a folder":
                    config.write_text("not a folder\n")
                else:
                    config.mkdir()
                    config.chmod(0o300)
                    self.addCleanup(config.chmod, 0o700)
                before = {path: path.read_bytes() for path in (old, old_launcher)}
                result, errors = self.uninstall()
                self.assertEqual(result, 1, errors)
                self.assertEqual({path: path.read_bytes() for path in (old, old_launcher)}, before)

    @contextmanager
    def deadline(self, seconds=10):
        """Fail instead of hanging if the code under test blocks (for instance, opening a FIFO)."""
        def expired(*_):
            raise AssertionError(f"blocked for more than {seconds} s")

        previous = signal.signal(signal.SIGALRM, expired)
        signal.alarm(seconds)
        try:
            yield
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)

    def test_uninstall_keeps_both_old_copies_when_one_is_not_a_regular_file_or_cannot_be_read(self):
        # The old pair lives in ~/.local/share, apart from XDG_DATA_HOME: either file in a
        # bad state keeps both.
        for target, name in ((0, "script"), (1, "launcher")):
            for kind in ("link", "folder", "FIFO", "unreadable"):
                with self.subTest(replaced=name, kind=kind):
                    if kind == "unreadable" and os.getuid() == 0:
                        self.skipTest("root can read despite the file permissions")
                    for child in list(self.root.iterdir()):
                        shutil.rmtree(child)
                    self.registered_profile()
                    old = self.legacy_pair()
                    if kind == "unreadable":
                        old[target].chmod(0)
                    elif kind == "link":
                        # A link to the real file, which is otherwise valid.
                        real = old[target].with_name("real-copy")
                        old[target].rename(real)
                        old[target].symlink_to(real.name)
                    else:
                        old[target].unlink()
                        if kind == "folder":
                            old[target].mkdir()
                        else:
                            os.mkfifo(old[target])
                    with self.deadline():
                        self.assertEqual(self.uninstall(), (0, ""))
                    self.assertEqual([os.path.lexists(path) for path in old], [True, True])
                    self.assertFalse(exe_handler.desktop_path().exists())

    def test_uninstall_does_not_report_old_copies_that_cannot_be_deleted(self):
        real_unlink = Path.unlink
        for name, index, kept in (("script", 0, (0,)), ("launcher", 1, (0, 1))):
            with self.subTest(failing=name):
                for child in list(self.root.iterdir()):
                    shutil.rmtree(child)
                self.registered_profile()
                old = self.legacy_pair()
                failing = old[index]

                def unlink(path, *args, failing=failing, **options):
                    if path == failing:
                        raise PermissionError(path)
                    return real_unlink(path, *args, **options)

                with patch.object(Path, "unlink", autospec=True, side_effect=unlink):
                    self.assertEqual(self.uninstall(), (0, ""))
                # An old launcher that stays keeps its script.
                self.assertEqual([path.exists() for path in old], [i in kept for i in (0, 1)])
                self.assertFalse(exe_handler.desktop_path().exists())

    def test_uninstall_removes_an_old_launcher_whose_script_is_gone_and_keeps_other_files(self):
        foreign = b"[Desktop Entry]\nName=Mine\nExec=swayshell-run-exe.sh %f\n"
        unrelated = exe_handler.DESKTOP_MARKER + b"Type=Application\nExec=/usr/bin/true\n"
        for name, entry, kept in (("ours", None, False), ("foreign", foreign, True), ("unrelated", unrelated, True)):
            with self.subTest(launcher=name):
                old, launcher = self.legacy_pair(script=False, entry=entry)
                self.assertEqual(self.uninstall(), (0, ""))
                self.assertEqual(os.path.lexists(launcher), kept)
                self.assertFalse(os.path.lexists(old))
                launcher.unlink(missing_ok=True)
        # A script that is not ours keeps even our launcher: it would be left without its script.
        old, launcher = self.legacy_pair()
        old.write_bytes(b"#!/bin/sh\nexit 0\n")
        self.assertEqual(self.uninstall(), (0, ""))
        self.assertTrue(old.exists() and launcher.exists())

    def test_check_tells_whether_uninstall_would_remove_something_and_changes_nothing(self):
        def reset():
            for child in self.root.iterdir():
                shutil.rmtree(child) if child.is_dir() else child.unlink()

        def lists():
            config = self.root / "config/mimeapps.list"
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(f"[Default Applications]\n{exe_handler.MIME_TYPES[0]}={exe_handler.DESKTOP_ID};\n")

        def foreign():
            launcher = exe_handler.desktop_path()
            launcher.parent.mkdir(parents=True)
            launcher.write_text("[Desktop Entry]\nName=Mine\n")
            thumbnailer = exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION
            thumbnailer.parent.mkdir(parents=True)
            thumbnailer.write_text("[Thumbnailer Entry]\nExec=/usr/bin/mine %i %o\n")
            (self.root / "config").mkdir()
            (self.root / "config/mimeapps.list").write_text("[Default Applications]\ntext/plain=editor.desktop;\n")

        scenarios = (
            ("nothing", lambda: None, exe_handler.NOTHING_TO_REMOVE),
            ("foreign files", foreign, exe_handler.NOTHING_TO_REMOVE),
            ("launcher", lambda: exe_handler.write_file(
                exe_handler.desktop_path(), exe_handler.desktop_entry(), 0o644, replace=False), 0),
            ("thumbnailer", lambda: exe_thumbnail.setup(True), 0),
            ("entry in the lists", lists, 0),
            ("old script", lambda: self.legacy_pair(desktop=False), 0),
            ("old launcher without script", lambda: self.legacy_pair(script=False), 0),
        )
        for name, build, expected in scenarios:
            with self.subTest(case=name):
                reset()
                build()
                before = sorted((str(path), path.read_bytes()) for path in self.root.rglob("*") if path.is_file())
                with patch.object(exe_handler, "xdg") as xdg, redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(exe_handler.main(["uninstall", "--check"]), expected)
                xdg.assert_not_called()
                self.assertEqual(errors.getvalue(), "")
                self.notify.assert_not_called()
                self.assertEqual(sorted((str(path), path.read_bytes())
                                        for path in self.root.rglob("*") if path.is_file()), before)

    def test_game_shortcut_exposes_embedded_icon_and_window_class_to_existing_catalog(self):
        target = self.root / 'game $test % "quoted".exe'
        target.write_bytes(b"MZ")
        png = exe_thumbnail.PNG + b"\x00\x00\x00\x0dIHDR" + b"\x00\x00\x00\x01" * 2 + b"\x00" * 9

        extracted = []

        def extract(args, **options):
            self.assertEqual(args[:3], ["/usr/bin/python3", "-IB", str(MODULE / "exe_thumbnail.py")])
            if args[3] == "cache":
                return subprocess.CompletedProcess(args, 0)
            extracted.append(args)
            self.assertEqual(args[-2], str(target))
            exe_thumbnail.write_output(Path(args[-1]), png, self.root / "cache")
            return subprocess.CompletedProcess(args, 0)

        with patch.object(exe_handler.subprocess, "run", side_effect=extract):
            exe_handler.game_entry(target)
            exe_handler.game_entry(target)
            self.assertEqual(len(extracted), 1)
        entry, = discover(self.env)
        self.assertEqual(entry["name"], target.stem)
        self.assertEqual(entry["startupClass"], target.name)
        self.assertTrue(entry["icon"].endswith(".png"))
        from gi.repository import GioUnix

        app = GioUnix.DesktopAppInfo.new_from_filename(entry["path"])
        self.assertIsNotNone(app)
        self.assertIn("%%", app.get_commandline())
