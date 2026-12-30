"""Tabla de operaciones y hechos sobre el tamaño de la máquina de Windows."""

import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit.test_windows_vm import FakePodman, FlowCase, windows_vm

import windows_setup

SAVED = {"ram": 6, "cpu": 3, "disk": 100}
CONTAINER = {"ram": 8, "cpu": 4, "disk": 80}
CHOSEN = {"ram": 10, "cpu": 5, "disk": 72}  # Dentro de los LIMITS simulados.
ORIGINAL = {"ram": 4, "cpu": 2, "disk": 64}
NONE, KNOWN, UNKNOWN = "none", "known", "unknown"

# Texto del archivo de estado; None es que no existe.
STATES = {
    "missing": None,
    "damaged": "{",
    "null": '{"resources": null}',
    "null_used": '{"disk_used": true, "resources": null}',
    "null_complete": '{"complete": true, "resources": null}',
    "partial": '{"resources": {"ram": 8}}',
    "legacy": '{"version": 1}',
    "legacy_complete": '{"version": 1, "complete": true}',
    # v0.1.127 ya dejaba elegir tamaño y omitía «resources» si no lo conocía.
    "v127_disk_used": '{"version": 1, "disk_used": true}',
    "v127_ready": '{"version": 1, "ready": true}',
    "saved": json.dumps({"resources": SAVED}),
    "saved_used": json.dumps({"resources": SAVED, "disk_used": True}),
}
CONTAINERS = ("absent", "readable", "unreadable")


def expected(volume, container, state):
    """La tabla: qué se sabe del tamaño con cada combinación de hechos."""
    if not volume:
        return NONE, None
    if state.startswith("saved"):
        return KNOWN, SAVED
    if container == "readable":
        return KNOWN, CONTAINER
    # «v127_…» no entra aquí: sin recursos ni contenedor no se sabe.
    if state.startswith("legacy"):
        return KNOWN, ORIGINAL
    return UNKNOWN, {}


class SizeTableTests(FlowCase):
    def facts(self, volume, container, state):
        """Deja el Podman simulado y el archivo de estado como dicen los hechos."""
        self.podman = FakePodman()
        self.podman.password = "clave"
        self.podman.image = True
        self.podman.objects["secret"] = self.podman.labels
        if volume:
            self.podman.objects["volume"] = self.podman.labels
        if container != "absent":
            self.podman.objects["container"] = self.podman.labels
        if container == "readable":
            self.podman.env = ["RAM_SIZE=8G", "CPU_CORES=4", "DISK_SIZE=80G"]
        path = windows_vm.state_path()
        path.unlink(missing_ok=True)
        if STATES[state] is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(STATES[state])

    def combinations(self, *, volumes=(True, False), containers=CONTAINERS):
        for volume in volumes:
            for container in containers:
                for state in STATES:
                    with self.subTest(volume=volume, container=container, state=state):
                        self.facts(volume, container, state)
                        yield volume, container, state, expected(volume, container, state)

    def size(self):
        """Lo que decide la función con lo que hay ahora."""
        readable = "container" in self.podman.objects and bool(self.podman.env)
        kind, resources = windows_vm.disk_size("volume" in self.podman.objects,
                                               CONTAINER if readable else {}, windows_vm.read_state())
        names = {windows_vm.NO_DISK: NONE, windows_vm.KNOWN_SIZE: KNOWN, windows_vm.UNKNOWN_SIZE: UNKNOWN}
        return names[kind], None if names[kind] == NONE else resources

    def call(self, function, *args, answers=(), **kwargs):
        """Responde «s» a las confirmaciones y answers, en orden, a lo demás."""
        typed = iter(answers)

        def reply(question):
            if "[S/n]" in question or "[Y/n]" in question:
                return "s"
            try:
                return next(typed)
            except StopIteration:
                raise EOFError from None

        with patch("builtins.input", side_effect=reply), \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            result = function(*args, runner=self.podman, **kwargs)
        return result, output.getvalue()

    def repair(self):
        return self.call(windows_vm.repair, ensure=lambda: 0, language="es")

    def test_the_single_decision(self):
        for *_, want in self.combinations():
            self.assertEqual(self.size(), want)

    def test_install(self):
        chosen = [str(value) for value in CHOSEN.values()]
        for volume, _, state, want in self.combinations(containers=("absent",)):
            used = state.endswith(("used", "complete"))
            for step in ("pull", "run", ""):
                with self.subTest(fail=step):
                    self.facts(volume, "absent", state)
                    self.podman.image = False
                    self.podman.fail = step
                    result, output = self.call(windows_vm.install, ensure=lambda: 0, language="es",
                                               answers=chosen)
                    self.assertEqual(result, 125 if step else 0)
                    warned = windows_vm.t("startmenu.windows_vm_size_unknown_install") in output
                    self.assertEqual(warned, want[0] == UNKNOWN)
                    saved = windows_vm.saved_resources(windows_vm.read_state())
                    keeps = step and (want[0] == UNKNOWN or (want[0] == KNOWN and used))
                    self.assertEqual(saved, want[1] if keeps else CHOSEN)
                    if step and want[0] == UNKNOWN:
                        # El caso del informe: «Instalar» falla y «Reparar» sigue negándose.
                        self.podman.changes.clear()
                        result, output = self.repair()
                        self.assertEqual((result, self.podman.changes), (1, []))
                        self.assertIn(windows_vm.t("startmenu.windows_vm_size_unknown_absent"), output)

    def test_the_reported_path_from_remove_to_repair(self):
        for step in ("pull", "run"):
            with self.subTest(fail=step):
                self.facts(True, "absent", "missing")
                self.assertEqual(self.call(windows_vm.remove, answers=("n",))[0], 0)
                self.assertEqual(self.repair()[0], 1)
                self.podman.image = False
                self.podman.fail = step
                result, _ = self.call(windows_vm.install, ensure=lambda: 0, language="es",
                                      answers=("8", "4", "80"))
                self.assertEqual(result, 125)
                self.podman.fail = ""
                self.assertEqual(self.repair()[0], 1)
                self.assertNotIn("container", self.podman.objects)

    def test_install_over_an_unknown_size_takes_no_default(self):
        for _, _, state, want in self.combinations(volumes=(True,), containers=("absent",)):
            if want[0] != UNKNOWN:
                continue
            before = windows_vm.read_state()
            result, _ = self.call(windows_vm.install, ensure=lambda: 0, language="es",
                                  answers=("", "", ""))
            self.assertEqual((result, self.podman.changes), (None, []), state)
            self.assertEqual(windows_vm.read_state(), before)

    def test_repair(self):
        for volume, container, state, want in self.combinations():
            before = windows_vm.read_state()
            result, output = self.repair()
            if not volume:
                self.assertEqual((result, self.podman.changes), (1, []))
            elif want[0] == UNKNOWN:
                self.assertEqual((result, self.podman.changes), (1, []))
                self.assertEqual(windows_vm.read_state(), before)
                key = "size_unknown_absent" if container == "absent" else "size_unknown"
                self.assertIn(windows_vm.t(f"startmenu.windows_vm_{key}"), output)
            else:
                self.assertEqual(result, 0, state)
                self.assertIn(windows_vm.run_argv("es", want[1]), self.podman.argvs)
                self.assertEqual(windows_vm.saved_resources(windows_vm.read_state()), want[1])

    def test_new_memory_and_cores(self):
        for volume, _, state, want in self.combinations(containers=("readable", "unreadable")):
            before = windows_vm.read_state()
            # LIMITS simulado: de 4 a 14 GiB y de 2 a 7 núcleos.
            result, output = self.call(windows_vm.reconfigure, 12, 6, language="es")
            if not volume:
                self.assertEqual((result, self.podman.changes), (1, []))
            elif want[0] == UNKNOWN:
                self.assertEqual((result, self.podman.changes), (1, []))
                self.assertEqual(windows_vm.read_state(), before)
                self.assertIn(windows_vm.t("startmenu.windows_vm_size_unknown"), output)
            else:
                self.assertEqual(result, 0, state)
                self.assertIn(windows_vm.run_argv("es", {**want[1], "ram": 12, "cpu": 6}),
                              self.podman.argvs)

    def test_remove_keeping_or_deleting_the_data(self):
        for volume, container, state, want in self.combinations():
            for data in ("n", "s"):
                with self.subTest(data=data):
                    self.facts(volume, container, state)
                    self.assertEqual(self.call(windows_vm.remove, answers=(data,))[0], 0)
                    self.assertNotIn("container", self.podman.objects)
                    if data == "s":
                        self.assertIsNone(windows_vm.read_state())
                        self.assertNotIn("volume", self.podman.objects)
                    elif volume:
                        # Sin contenedor, lo que se sabía se conserva y lo que no, no se inventa.
                        self.assertEqual(self.size(), want)

    def test_marking_windows_ready_changes_no_size(self):
        for *_, want in self.combinations(volumes=(True,)):
            windows_vm.mark_ready(self.podman)
            self.assertEqual(self.size(), want)

    def test_starting_the_machine_changes_no_size(self):
        for *_, want in self.combinations(volumes=(True,), containers=("readable", "unreadable")):
            result, _ = self.call(windows_vm.install, ensure=lambda: 0, language="es",
                                  setup=windows_vm.Unattended())
            self.assertEqual(result, 0)
            self.assertEqual(self.size(), want)

    def test_the_window_cannot_install_over_a_disk_it_could_not_see(self):
        warning = windows_vm.t("startmenu.windows_vm_size_unknown_install")
        for state in ("missing", "null_used"):
            with self.subTest(state=state):
                self.facts(True, "absent", state)
                before = windows_vm.read_state()
                installed = []
                with patch.object(windows_vm, "podman_installed", side_effect=lambda: bool(installed)), \
                        patch.object(windows_setup.maintenance, "component_available", return_value=True):
                    # Sin Podman la ventana no ve el disco y manda sus valores sin confirmar.
                    self.assertEqual(windows_setup.status(self.podman)["size_unknown"], "")
                    result, output = self.call(windows_vm.install,
                                               ensure=lambda: installed.append(True) or 0,
                                               language="es", setup=windows_vm.Unattended(ORIGINAL))
                    self.assertEqual((result, self.podman.changes), (1, []))
                    self.assertEqual(windows_vm.read_state(), before)
                    self.assertIn(warning, output)
                    # Al volver ya lo ve, pide confirmarlo y entonces instala.
                    self.assertEqual(windows_setup.status(self.podman)["size_unknown"], warning)
                    result, _ = self.call(windows_vm.install, ensure=lambda: 0, language="es",
                                          setup=windows_vm.Unattended(CHOSEN))
                    self.assertEqual(result, 0)
                    self.assertIn(windows_vm.run_argv("es", CHOSEN), self.podman.argvs)

    def test_the_window_asks_before_installing_over_an_unknown_size(self):
        for _, container, _, want in self.combinations():
            with patch.object(windows_setup.maintenance, "component_available", return_value=True):
                status = windows_setup.status(self.podman)
            unknown = container == "absent" and want[0] == UNKNOWN
            self.assertEqual(status["size_unknown"],
                             windows_vm.t("startmenu.windows_vm_size_unknown_install") if unknown else "")


if __name__ == "__main__":
    unittest.main()
