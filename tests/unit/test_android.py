import contextlib
import io
import os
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
                    "-c", "https://ota.waydro.id/system", "-v", "https://ota.waydro.id/vendor", "-s", kind,
                ])

    def test_a_cut_install_is_forced_again(self):
        (self.state / "waydroid.cfg").touch()
        command = android.init_command("")
        self.assertEqual(command[command.index("init") + 1], "-f")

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
        self.patch(android, "only_nvidia", return_value=False)
        self.patch(android, "confirm", return_value=True)
        download = self.patch(android, "download", return_value=0)
        session = self.patch(android, "configure_session")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(android.install("", self.host()), 1)
        download.assert_called_once()
        session.assert_not_called()
        self.assertEqual(self.said, ["startmenu.android_no_images"])


class BlockerTest(AndroidTest):
    def computer(self, filesystems, flags):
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


class SessionTest(AndroidTest):
    def test_status_of_the_session(self):
        output = self.patch(android, "output", return_value="Session:\tSTOPPED\n")
        self.assertFalse(android.session_running())
        output.return_value = "Session:\tRUNNING\n"
        self.assertTrue(android.session_running())

    def test_a_session_that_does_not_start_installs_nothing(self):
        self.patch(android, "WAYDROID", str(self.waydroid))
        self.patch(android, "installed", return_value=True)
        self.patch(android, "confirm", return_value=True)
        output = self.patch(android, "output", return_value="Session:\tSTOPPED\n")
        self.patch(android.subprocess, "run", return_value=subprocess.CompletedProcess([], 1))
        self.assertEqual(android.install_apk(self.apk(), self.host()), 1)
        self.assertEqual(self.said, ["startmenu.android_session_failed"])
        output.assert_called_once_with("status")


class RemoveTest(AndroidTest):
    def setUp(self):
        super().setUp()
        self.data = self.directory / "data/waydroid"
        self.data.mkdir(parents=True)
        self.patch(android, "WAYDROID", str(self.waydroid))
        self.patch(android, "confirm", return_value=True)
        self.patch(android, "stop_session")
        self.patch(android, "discard_typed_input")
        self.patch(android.android_handler, "uninstall")
        self.patch(android.sys, "stdin").isatty.return_value = True
        self.elevated = self.patch(android, "run_elevated", return_value=0)

    def remove(self, answer):
        with patch("builtins.input", return_value=answer), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(android.remove(self.host()), 0)
        return [call.args[1] for call in self.elevated.call_args_list]

    def test_enter_alone_keeps_the_data(self):
        self.assertEqual(self.remove(""), [["remove-waydroid"]])

    def test_an_explicit_yes_deletes_the_data(self):
        self.assertEqual(self.remove("s"), [["remove-waydroid"], [
            "/usr/bin/sudo", "--", "/usr/bin/rm", "-rf", "--one-file-system", "--",
            str(self.state), str(self.data),
        ]])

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
