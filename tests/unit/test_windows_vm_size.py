"""Tabla de operaciones y hechos sobre el tamaño de la máquina de Windows."""

import io
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.test_windows_vm import GIB, FakePodman, FlowCase, windows_vm

import windows_setup

# FlowCase los cambia por valores fijos; esta tabla usa los que calcula el código.
REAL_LIMITS = windows_vm.resource_limits
REAL_PREFLIGHT = windows_vm.preflight

SAVED = {"ram": 6, "cpu": 3, "disk": 100}
CONTAINER = {"ram": 8, "cpu": 4, "disk": 80}
CHOSEN = {"ram": 10, "cpu": 5, "disk": 72}  # Cabe en el equipo «roomy».
ORIGINAL = {"ram": 4, "cpu": 2, "disk": 64}
NONE, KNOWN, UNKNOWN = "none", "known", "unknown"

# Equipos simulados, todos con 16 GiB de memoria y 8 núcleos (de 4 a 14 GiB y de 2 a 7 núcleos):
# (GiB del sistema de archivos donde va el disco, GiB libres ahora).
HOSTS = {
    "roomy": (500, 300),
    # Se eligió un disco de 184 GiB con 200 libres y Windows ya escribió 30.
    "filled": (220, 170),
    # El disco lo ocupa casi todo: queda menos de lo que pide uno nuevo.
    "tight": (220, 20),
}
REAL_DISK = 184  # El disco que la persona creó cuando ya no consta su tamaño.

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


def deduced(want, state):
    """¿El tamaño es el original supuesto, que nadie ha leído? El disco real puede ser mayor."""
    return state.startswith("legacy") and want == (KNOWN, ORIGINAL)


def disk_rule(want, state, total, free):
    """La regla del disco al instalar sin contenedor: (mínimo, máximo, ¿lo impide el poco espacio?).

    Escrita aparte del código y con los números a la vista (64 de disco original, 16 para el
    equipo, 40 para un disco nuevo). want es lo que da expected() con ese estado.
    """
    kind, resources = want
    used = state.endswith(("used", "complete"))
    fits = max(64, free - 16)
    if kind == UNKNOWN or deduced(want, state):
        # Pudo crearse con más espacio libre que ahora: vale lo que cabe en el sistema de archivos.
        return 64, max(fits, total - 16), False
    if kind == KNOWN and used:
        return resources["disk"], max(fits, resources["disk"]), False
    return 64, fits, free < 40


class SizeTableTests(FlowCase):
    def setUp(self):
        super().setUp()
        self.host(*HOSTS["roomy"])
        for patcher in (patch.object(windows_vm, "resource_limits", REAL_LIMITS),
                        patch.object(windows_vm, "preflight", REAL_PREFLIGHT),
                        patch.object(windows_vm, "memory_gib",
                                     return_value={"MemTotal": 16.0, "MemAvailable": 12.0}),
                        patch.object(windows_vm, "port_busy", return_value=False),
                        patch("os.cpu_count", return_value=8),
                        patch("shutil.disk_usage", side_effect=lambda folder: self.usage)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def host(self, total, free):
        """El equipo simulado: lo único que no se calcula de verdad es lo que mide el sistema."""
        self.usage = SimpleNamespace(total=total * GIB, free=free * GIB)

    def facts(self, volume, container, state):
        """Deja el Podman simulado y el archivo de estado como dicen los hechos."""
        self.podman = FakePodman()
        self.podman.password = "clave"  # noqa: S105 - clave falsa de prueba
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

    def window(self, disk):
        """«Instalar» desde la ventana, con ese disco."""
        return self.call(windows_vm.install, ensure=lambda: 0, language="es",
                         setup=windows_vm.Unattended({**CHOSEN, "disk": disk}))

    def terminal(self, disk):
        """«Instalar» desde la terminal, escribiendo ese disco."""
        return self.call(windows_vm.install, ensure=lambda: 0, language="es",
                         answers=(str(CHOSEN["ram"]), str(CHOSEN["cpu"]), str(disk)))

    def test_the_single_decision(self):
        for *_, want in self.combinations():
            self.assertEqual(self.size(), want)

    def test_the_disk_rule_on_every_host(self):
        for name, (total, free) in HOSTS.items():
            self.host(total, free)
            for volume, _, state, want in self.combinations(containers=("absent",)):
                with self.subTest(host=name):
                    self.check_disk_rule(volume, state, want, total, free)

    def check_disk_rule(self, volume, state, want, total, free):
        used = state.endswith(("used", "complete"))
        minimum, maximum, blocked = disk_rule(want, state, total, free)
        with patch.object(windows_setup.maintenance, "component_available", return_value=True):
            shown = windows_setup.status(self.podman)["resources"]["disk"]
        # La ventana ofrece los mismos límites que luego comprueba «Instalar».
        self.assertEqual((shown["have"], shown["min"], shown["max"]), (free, minimum, maximum))
        for disk in (minimum - 1, maximum + 1):
            self.facts(volume, "absent", state)
            before = windows_vm.read_state()
            result, _ = self.window(disk)
            self.assertEqual((result, self.podman.changes), (1, []), disk)
            self.assertEqual(windows_vm.read_state(), before, disk)
        self.facts(volume, "absent", state)
        before = windows_vm.read_state()
        result, output = self.window(maximum)
        if blocked:
            # Solo un disco nuevo o sin usar: no hay nada que perder y «Reparar» sigue valiendo.
            self.assertEqual((result, self.podman.changes), (1, []))
            self.assertEqual(windows_vm.read_state(), before)
            self.assertIn(windows_vm.t("startmenu.windows_vm_disk_low", free=free, needed=40), output)
        else:
            self.assertEqual(result, 0)
            self.assertIn(windows_vm.run_argv("es", {**CHOSEN, "disk": maximum}), self.podman.argvs)
            self.assertEqual(windows_vm.saved_resources(windows_vm.read_state()),
                             {**CHOSEN, "disk": maximum})
        if want[0] == KNOWN:
            # Con el tamaño conocido, «Reparar» nunca depende del espacio libre.
            self.facts(volume, "absent", state)
            self.assertEqual(self.repair()[0], 0)
            self.assertIn(windows_vm.run_argv("es", want[1]), self.podman.argvs)
        guessed = want[0] == UNKNOWN or deduced(want, state)
        if not (guessed or (want[0] == KNOWN and used)):
            return
        # Un disco que pudo usarse: nadie queda sin salida ni con un disco menor. El tamaño que
        # tiene se puede elegir en cualquier equipo, quede el espacio que quede.
        real = REAL_DISK if guessed else want[1]["disk"]
        for how in (self.window, self.terminal):
            with self.subTest(install=how.__name__):
                self.facts(volume, "absent", state)
                self.assertEqual(how(real)[0], 0)
                self.assertIn(windows_vm.run_argv("es", {**CHOSEN, "disk": real}), self.podman.argvs)
        if want[0] == KNOWN:
            # La terminal tampoco acepta uno menor: vuelve a preguntar y, sin respuesta, no hace nada.
            self.facts(volume, "absent", state)
            before = windows_vm.read_state()
            result, _ = self.terminal(want[1]["disk"] - 1)
            self.assertEqual((result, self.podman.changes), (None, []))
            self.assertEqual(windows_vm.read_state(), before)

    def test_install(self):
        for volume, _, state, want in self.combinations(containers=("absent",)):
            used = state.endswith(("used", "complete"))
            # Un disco conocido que ya se usó, o deducido, no admite uno menor: se escribe uno mayor.
            kept = want[0] == KNOWN and (used or deduced(want, state))
            typed = {**CHOSEN, "disk": max(CHOSEN["disk"], want[1]["disk"] + 8)} if kept else CHOSEN
            for step in ("pull", "run", ""):
                with self.subTest(fail=step):
                    self.facts(volume, "absent", state)
                    self.podman.image = False
                    self.podman.fail = step
                    result, output = self.call(windows_vm.install, ensure=lambda: 0, language="es",
                                               answers=[str(value) for value in typed.values()])
                    self.assertEqual(result, 125 if step else 0)
                    warned = windows_vm.t("startmenu.windows_vm_size_unknown_install") in output
                    self.assertEqual(warned, want[0] == UNKNOWN)
                    saved = windows_vm.saved_resources(windows_vm.read_state())
                    keeps = step and (want[0] == UNKNOWN or kept)
                    # De un estado antiguo no se anota lo deducido, pero se sigue deduciendo.
                    unread = keeps and deduced(want, state)
                    self.assertEqual(saved, {} if unread else want[1] if keeps else typed)
                    if unread:
                        self.assertEqual(self.size(), want)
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
            # El equipo simulado admite de 4 a 14 GiB y de 2 a 7 núcleos.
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

    def test_a_ready_windows_keeps_its_disk_without_the_container(self):
        for state in ("missing", "legacy", "saved"):
            with self.subTest(state=state):
                self.facts(True, "readable", state)
                windows_vm.mark_ready(self.podman)
                del self.podman.objects["container"]
                current = windows_vm.read_state()
                kind, resources = windows_vm.disk_size(True, {}, current)
                self.assertEqual(kind, windows_vm.KNOWN_SIZE)
                self.assertTrue(windows_vm.disk_kept(kind, current))
                limits = windows_vm.resource_limits(saved=resources, keep_disk=True)
                self.assertEqual(limits["disk"][1], resources["disk"])

    def test_starting_the_machine_changes_no_size(self):
        for *_, want in self.combinations(volumes=(True,), containers=("readable", "unreadable")):
            result, _ = self.call(windows_vm.install, ensure=lambda: 0, language="es",
                                  setup=windows_vm.Unattended())
            self.assertEqual(result, 0)
            self.assertEqual(self.size(), want)

    def test_a_size_nobody_read_is_never_recorded(self):
        def install():
            return self.call(windows_vm.install, ensure=lambda: 0, language="es",
                             setup=windows_vm.Unattended(CHOSEN))

        # (acción, contenedor, estado, orden de Podman que falla)
        cases = {
            "start": (install, "unreadable", "legacy", ""),
            "ready": (lambda: windows_vm.mark_ready(self.podman), "unreadable", "legacy", ""),
            "new_resources": (lambda: self.call(windows_vm.reconfigure, 12, 6, language="es"),
                              "unreadable", "legacy", "rename"),
            # Un cambio fallido tampoco deja anotados los originales deducidos.
            "new_resources_run": (lambda: self.call(windows_vm.reconfigure, 12, 6, language="es"),
                                  "unreadable", "legacy", "run"),
            "repair": (self.repair, "unreadable", "legacy", "rename"),
            "remove": (lambda: self.call(windows_vm.remove, answers=("n",)), "unreadable", "legacy", "rm"),
            "install": (install, "absent", "legacy_complete", "run"),
        }
        for name, (action, container, state, fail) in cases.items():
            with self.subTest(action=name):
                self.facts(True, container, state)
                self.podman.fail = fail
                action()
                self.assertEqual(windows_vm.saved_resources(windows_vm.read_state()), {})
                # Sigue siendo un estado antiguo, y lo que diga el contenedor manda sobre él.
                self.assertEqual(windows_vm.disk_size(True, {}, windows_vm.read_state()),
                                 (windows_vm.KNOWN_SIZE, ORIGINAL))
                self.assertEqual(windows_vm.disk_size(True, CONTAINER, windows_vm.read_state()),
                                 (windows_vm.KNOWN_SIZE, CONTAINER))

    def test_an_interrupted_run_keeps_the_chosen_disk(self):
        real = FakePodman.__call__

        def die(podman, argv, **kwargs):
            result = real(podman, argv, **kwargs)
            if argv == windows_vm.run_argv("es", chosen):
                raise KeyboardInterrupt  # El proceso muere con el contenedor ya creado.
            return result

        for state, disk in (("legacy_complete", CHOSEN["disk"]), ("saved_used", 108)):
            with self.subTest(state=state):
                chosen = {**CHOSEN, "disk": disk}
                self.facts(True, "absent", state)
                with patch.object(FakePodman, "__call__", die), self.assertRaises(KeyboardInterrupt):
                    self.window(disk)
                self.assertIn("container", self.podman.objects)
                # Ni el contenedor dice nada: «Reparar» usa lo elegido, no lo anterior.
                self.podman.env = []
                self.podman.argvs.clear()
                self.assertEqual(self.repair()[0], 0)
                self.assertIn(windows_vm.run_argv("es", chosen), self.podman.argvs)

    def test_an_interrupted_change_keeps_the_chosen_memory_and_cores(self):
        real = FakePodman.__call__
        chosen = {"ram": 12, "cpu": 6, "disk": SAVED["disk"]}

        def die(podman, argv, **kwargs):
            result = real(podman, argv, **kwargs)
            if argv == windows_vm.run_argv("es", chosen):
                raise KeyboardInterrupt  # El proceso muere con el contenedor ya creado.
            return result

        self.facts(True, "readable", "saved_used")
        with patch.object(FakePodman, "__call__", die), self.assertRaises(KeyboardInterrupt):
            self.call(windows_vm.reconfigure, 12, 6, language="es")
        self.assertIn("container", self.podman.objects)
        self.assertEqual(windows_vm.saved_resources(windows_vm.read_state()), chosen)

    def test_a_failed_run_that_leaves_the_container_keeps_the_chosen_values(self):
        real = FakePodman.__call__

        def half(podman, argv, **kwargs):
            result = real(podman, argv, **kwargs)
            if argv == windows_vm.run_argv("es", chosen):
                result.returncode, podman.fail = 125, "rm"  # Queda creado y no se deja borrar.
            return result

        def change():
            return self.call(windows_vm.reconfigure, CHOSEN["ram"], CHOSEN["cpu"], language="es")

        cases = (("install", "absent", "legacy_complete", 72),
                 ("install", "absent", "saved_used", 108),
                 ("change", "readable", "saved_used", SAVED["disk"]))
        for action, container, state, disk in cases:
            with self.subTest(action=action, state=state):
                chosen = {**CHOSEN, "disk": disk}
                self.facts(True, container, state)
                with patch.object(FakePodman, "__call__", half):
                    result = self.window(disk) if action == "install" else change()
                self.assertEqual(result[0], 125)
                self.assertIn("container", self.podman.objects)
                self.assertEqual(windows_vm.saved_resources(windows_vm.read_state()), chosen)

    def test_the_window_cannot_install_over_a_disk_it_could_not_see(self):
        warning = windows_vm.t("startmenu.windows_vm_size_unknown_install")
        for state in ("missing", "null_used"):
            with self.subTest(state=state):
                self.facts(True, "absent", state)
                before = windows_vm.read_state()
                installed = []
                with patch.object(windows_vm, "podman_installed",
                                  side_effect=lambda installed=installed: bool(installed)), \
                        patch.object(windows_setup.maintenance, "component_available", return_value=True):
                    # Sin Podman la ventana no ve el disco y manda sus valores sin confirmar.
                    self.assertEqual(windows_setup.status(self.podman)["size_unknown"], "")
                    result, output = self.call(windows_vm.install,
                                               ensure=lambda installed=installed: installed.append(True) or 0,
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
