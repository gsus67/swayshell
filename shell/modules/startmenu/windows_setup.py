"""Trabajo de la ventana «Instalar Windows»: un objeto JSON por línea en la salida.

Uso: windows_setup.py IDIOMA status | install RAM CPU DISCO | open | apply RAM CPU | password

La ventana lo lanza en una unidad de usuario propia. No pregunta nada: la única
clave que se pide es la de Polkit (pkexec), y solo para instalar paquetes.
«password» entrega la contraseña de Windows solo por la tubería del protocolo,
nunca en un mensaje, un argumento ni un registro.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import maintenance
import windows_vm
from swayshell.i18n import t, using_language


def status(runner=subprocess.run):
    """Qué puede ofrecer la ventana: instalar, abrir y ajustar, o el motivo que lo impide."""
    if key := windows_vm.reason():
        return {"state": "blocked", "message": t(key)}
    found = {"container": windows_vm.ABSENT, "volume": windows_vm.ABSENT}
    if windows_vm.podman_installed():
        for kind, name in windows_vm.OBJECTS[:2]:
            found[kind] = windows_vm.owned(kind, runner=runner)
            if found[kind] is None:
                return {"state": "blocked", "message": t("startmenu.windows_vm_podman_failed")}
            if found[kind] is False:
                return {"state": "blocked", "message": t("startmenu.windows_vm_foreign", name=name)}
    state = windows_vm.read_state() or {}
    installed = found["container"] is True
    size, saved = windows_vm.current_size(found, state, runner)
    # Sobre un disco del que no se sabe el tamaño, la ventana confirma antes de instalar.
    unknown = not installed and size == windows_vm.UNKNOWN_SIZE
    usual = windows_vm.resource_limits()
    # Los mismos límites que comprobará install() al recibir los valores.
    limits = windows_vm.resource_limits(saved=saved,
                                        keep_disk=windows_vm.disk_kept(size, state, installed),
                                        deduced=not installed and windows_vm.disk_deduced(state))
    resources = {}
    for name, (have, minimum, maximum, value) in limits.items():
        if installed:
            # Lo que usa ahora la máquina, no lo que se recomendaría.
            value = min(max(saved.get(name, windows_vm.RESOURCES[name]), minimum), maximum)
        resources[name] = {"have": have, "min": minimum, "max": maximum, "value": value,
                           "recommended": usual[name][3]}
    return {"state": "installed" if installed else "new", "resources": resources,
            "size_unknown": t("startmenu.windows_vm_size_unknown_install") if unknown else "",
            "packages": not maintenance.component_available("windows-vm"),
            "notice": t("windows_setup.notice", image=windows_vm.IMAGE)}


def password(runner=subprocess.run):
    """La contraseña de nuestra máquina, o "" con el motivo en pantalla."""
    if windows_vm.owned("secret", runner=runner) is not True:
        print(t("startmenu.windows_vm_password_unavailable"))
        return ""
    return windows_vm._password(runner)[1]


def install_packages(report, runner=subprocess.run):
    """Instala lo que falte con la autorización de administrador de Polkit."""
    if maintenance.component_available("windows-vm"):
        return 0
    report("packages")
    # La misma orden de la instalación desde el terminal, con pkexec en lugar de sudo.
    command = maintenance.component_command("windows-vm")
    if not command or command[:2] != [maintenance.SUDO, "--"] or not maintenance.available(maintenance.PKEXEC):
        print(t("startmenu.maintenance_unavailable"))
        return 1
    code = runner([maintenance.PKEXEC, *command[2:]], check=False).returncode
    if code or not maintenance.component_available("windows-vm"):
        print(t("windows_setup.packages_failed"))
        return 1
    return 0


def run(command, values, language, report, runner=subprocess.run):
    numbers = [int(value) for value in values]
    if command == "apply" and len(numbers) == 2:
        return windows_vm.reconfigure(*numbers, language=language, runner=runner, report=report)
    if command == "install" and len(numbers) == 3:
        resources = dict(zip(("ram", "cpu", "disk"), numbers, strict=True))
    elif command == "open" and not numbers:
        resources = None
    else:
        return 2
    return windows_vm.install(ensure=lambda: install_packages(report, runner), language=language,
                              runner=runner, setup=windows_vm.Unattended(resources, report))


def emit(channel, data):
    # La ventana pudo cerrarse: el trabajo sigue igualmente.
    with contextlib.suppress(OSError):
        channel.write(json.dumps(data) + "\n")
        channel.flush()


def main(arguments, channel, runner=subprocess.run):
    if os.geteuid() == 0 or len(arguments) < 2:
        return 2
    language, command, *values = arguments
    printed = io.StringIO()
    # Los mensajes de la instalación se recogen para mostrarlos en la ventana si algo falla.
    with using_language(language), contextlib.redirect_stdout(printed):
        try:
            if command == "status" and not values:
                emit(channel, status(runner))
                return 0
            if command == "password" and not values:
                if secret := password(runner):
                    emit(channel, {"user": windows_vm.USERNAME, "password": secret})
                result = 0 if secret else 1
            else:
                result = run(command, values, language, lambda step: emit(channel, {"step": step}), runner)
        except (OSError, ValueError, subprocess.SubprocessError):
            print(t("startmenu.maintenance_exec_failed"))
            result = 1
        emit(channel, {"done": result == 0, "message": printed.getvalue().strip()})
    return 0 if result == 0 else 1


def protocol_channel():
    """Reserva la salida para el protocolo; lo que escriban Podman o dnf5 se descarta."""
    channel = os.fdopen(os.dup(1), "w", encoding="utf-8")
    with open(os.devnull, "w", encoding="utf-8") as silent:
        os.dup2(silent.fileno(), 1)
        os.dup2(silent.fileno(), 2)
    return channel


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], protocol_channel()))
