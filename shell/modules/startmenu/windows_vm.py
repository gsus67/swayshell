"""Máquina virtual de Windows con Podman sin root (dockurr/windows).

Nada de este módulo es privilegiado. reason() y read_state() no ejecutan Podman:
se llaman desde swayshell.service, donde NoNewPrivileges impide newuidmap y
ProtectSystem=strict deja el almacén de Podman en solo lectura. run() sí lo
ejecuta y solo se llama desde el terminal flotante. Todo se publica en 127.0.0.1
y la contraseña vive en un secreto de Podman, nunca en un argv ni en el archivo
de estado. La ventana de ajustes la pide solo si la persona quiere verla: llega
por la tubería de windows_setup.py y, al copiarla, por la entrada estándar de
wl-copy.

Al cerrar el usuario la ventana de Windows la máquina se detiene, salvo que
quede otra sesión abierta: otra ventana propia o una conexión ajena al visor
web o al escritorio remoto (se mira en /proc/net, sin ejecutar nada).
"""

import fcntl
import json
import os
import platform
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import time
from contextlib import contextmanager, suppress
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from swayshell import task_progress
from swayshell.config import atomic_json, configured_language, xdg_dir
from swayshell.i18n import (
    confirm,
    discard_typed_input,
    t,
    using_language,
    window_prompt,
)

PODMAN = "/usr/bin/podman"
INSTALL_ACTION = "windows-vm"
STOP_ACTION = "stop-windows-vm"
OPEN_ACTION = "open-windows-vm"
REPAIR_ACTION = "repair-windows-vm"
REMOVE_ACTION = "remove-windows-vm"
ACTIONS = (INSTALL_ACTION, STOP_ACTION, OPEN_ACTION, REPAIR_ACTION, REMOVE_ACTION)
FOOT = "/usr/bin/foot"
NOTIFY = "/usr/bin/notify-send"
MAINTENANCE = Path(__file__).resolve().with_name("maintenance.py")
DESKTOP_ID = "swayshell-windows-vm.desktop"
DESKTOP_MARKER = b"[Desktop Entry]\nX-Swayshell-WindowsVm=true\n"
ICON_SOURCE = Path(__file__).resolve().parents[2] / "icons/system/swayshell-windows-vm.svg"
ICON_MARKER = b"<!-- X-Swayshell-WindowsVm -->\n"
# Cuánto se espera al RDP antes de pasar al visor, y cada cuánto se pregunta.
RDP_WAIT_SECONDS = 120
RDP_POLL_SECONDS = 2
# Un cliente que falla antes de este margen no llegó a abrir el escritorio.
RDP_SETTLE_SECONDS = 10
# Arch añade el sufijo 3 a los clientes de FreeRDP; Fedora no.
RDP_CLIENTS = ("/usr/bin/sdl-freerdp3", "/usr/bin/xfreerdp3",
               "/usr/bin/sdl-freerdp", "/usr/bin/xfreerdp")
KVM = Path("/dev/kvm")
MEMINFO = Path("/proc/meminfo")
PROC = Path("/proc")

NAME = "swayshell-windows"
# El contenedor anterior mientras se prueba el nuevo.
PREVIOUS_NAME = f"{NAME}-previous"
VOLUME = "swayshell-windows-data"
SECRET = "swayshell-windows-password"  # noqa: S105 - name of the Podman secret, not a password
LABEL_KEY = "swayshell.component"
LABEL_VALUE = "windows-vm"
LABEL = f"{LABEL_KEY}={LABEL_VALUE}"
ABSENT = ""  # Respuesta de owned() cuando no hay ningún objeto con ese nombre.
# Objetos de Podman que llevan la etiqueta propia.
OBJECTS = (("container", NAME), ("volume", VOLUME), ("secret", SECRET))
# Una imagen anterior anotada en el estado solo se borra si tiene esta forma.
PINNED_IMAGE = re.compile(r"docker\.io/dockurr/windows@sha256:[0-9a-f]{64}")
# Versión 6.06 fijada por contenido; se actualiza con un cambio revisado.
IMAGE = ("docker.io/dockurr/windows@sha256:"
         "16fd7c39a3e48bb946d29c59dc6015942e5b900a1fa5d7e5552053bfc48ee2ea")
USERNAME = "swayshell"
# Fuera del rango efímero y sin chocar con un servidor RDP local (3389).
WEB_PORT = 18006
RDP_PORT = 13389
PORTS = (WEB_PORT, RDP_PORT)
VIEWER_URL = f"http://127.0.0.1:{WEB_PORT}/"
PUBLISH = (f"127.0.0.1:{WEB_PORT}:8006/tcp", f"127.0.0.1:{RDP_PORT}:3389/tcp")
# Margen para que Windows se apague antes de que Podman mate el contenedor.
STOP_SECONDS = "120"
RAM_GIB = 4
ENVIRONMENT = {
    # Red en modo usuario: sin /dev/net/tun ni capacidades de red.
    "NETWORK": "user",
    # El visor web pide contraseña: el puerto local lo alcanzan otros usuarios.
    "PROTECT": "Y",
    "VERSION": "11",
    "USERNAME": USERNAME,
}
LANGUAGES = {"es": "Spanish", "en": "English"}
DISK_GIB = 64  # Disco disperso: solo ocupa lo que Windows escribe.
MIN_CPU = 2
# Mínimos de Windows: nada elegido ni guardado puede quedar por debajo.
RESOURCES = {"ram": RAM_GIB, "cpu": MIN_CPU, "disk": DISK_GIB}
# Lo que responde disk_size().
NO_DISK, KNOWN_SIZE, UNKNOWN_SIZE = "no-disk", "known", "unknown"
RESOURCE_QUESTIONS = {"ram": "startmenu.windows_vm_ask_ram", "cpu": "startmenu.windows_vm_ask_cpu",
                      "disk": "startmenu.windows_vm_ask_disk"}
# Ventana propia del visor y lo que la hace posible.
VIEWER_SCRIPT = Path(__file__).resolve().with_name("windows_viewer.py")
WEBKIT_TYPELIBS = ("/usr/lib64/girepository-1.0/WebKit-6.0.typelib",
                   "/usr/lib/girepository-1.0/WebKit-6.0.typelib")

GIB = 1024 ** 3
MIN_RAM_GIB = 6  # La memoria de la VM más un margen para el equipo anfitrión.
MIN_DISK_GIB = 40
COMFORT_DISK_GIB = 72
HOST_RAM_GIB = MIN_RAM_GIB - RAM_GIB  # Lo que nunca se le quita al anfitrión.
HOST_DISK_GIB = 16
STATE_LIMIT = 65536
# TPKT + petición de conexión X.224 + negociación RDP (TLS o CredSSP).
CONNECTION_REQUEST = bytes.fromhex("030000130ee000000000000100080003000000")
TPKT_VERSION = b"\x03\x00"
# 127.0.0.1 y «conexión establecida» tal como los escribe /proc/net/tcp.
PROC_LOOPBACK = "0100007F"
PROC_ESTABLISHED = "01"
# Códigos con los que FreeRDP termina al cerrar el usuario su ventana: 0, 11
# (desconectado por el usuario) y 145 (conexión cancelada). Los demás son fallos
# o una sesión que terminó Windows, y no apagan la máquina.
RDP_CLOSED_CODES = frozenset({0, 11, 145})
# Quien cierra la ventana espera a que «Abrir» suelte la máquina.
CLOSE_WAIT_SECONDS = RDP_SETTLE_SECONDS + 5


def _scoped(argv):
    """Ejecuta la orden en un «scope» propio de systemd.

    El terminal flotante es un servicio transitorio y al cerrarlo systemd mata
    todo su cgroup, incluidos conmon y el contenedor que Podman deje en él.
    """
    from disk_actions import SYSTEMD_RUN

    return [SYSTEMD_RUN, "--user", "--scope", "--collect", "--quiet", "--", *argv]


def pull_argv():
    return [PODMAN, "pull", IMAGE]


def run_argv(language, resources=None):
    chosen = {**RESOURCES, **(resources or {})}
    environment = {**ENVIRONMENT, "LANGUAGE": LANGUAGES.get(language, "English"),
                   "RAM_SIZE": f"{chosen['ram']}G", "CPU_CORES": str(chosen["cpu"]),
                   "DISK_SIZE": f"{chosen['disk']}G"}
    argv = [PODMAN, "run", "--detach", "--name", NAME, "--label", LABEL, "--pull", "never",
            "--device", str(KVM)]
    for publication in PUBLISH:
        argv += ["--publish", publication]
    argv += ["--volume", f"{VOLUME}:/storage", "--secret", f"{SECRET},type=env,target=PASSWORD"]
    for key, value in environment.items():
        argv += ["--env", f"{key}={value}"]
    return _scoped(argv + ["--stop-timeout", STOP_SECONDS, IMAGE])


def start_argv():
    return _scoped([PODMAN, "start", NAME])


def fix_root_argv():
    """Las imágenes descargadas con umask 0077 dejan «/» sin paso para «nobody» (dnsmasq)."""
    return [PODMAN, "exec", NAME, "chmod", "555", "/"]


def reload_dns_argv():
    """Un dnsmasq ya arrancado relee sus servidores al cerrarse el archivo abierto para escribir.

    «dd» no escribe nada: conserva el contenido y, si el archivo falta, no lo crea.
    """
    return [PODMAN, "exec", NAME, "dd", "if=/dev/null", "of=/etc/resolv.dnsmasq",
            "conv=nocreat,notrunc", "status=none"]


def stop_argv():
    return [PODMAN, "stop", "--time", STOP_SECONDS, NAME]


def rm_argv(name=NAME):
    return [PODMAN, "rm", name]


def rename_argv(source, target):
    return [PODMAN, "rename", source, target]


def volume_create_argv():
    return [PODMAN, "volume", "create", "--label", LABEL, VOLUME]


def volume_rm_argv():
    return [PODMAN, "volume", "rm", VOLUME]


def secret_create_argv():
    """La contraseña se entrega por la entrada estándar («-»)."""
    return [PODMAN, "secret", "create", "--label", LABEL, SECRET, "-"]


def secret_rm_argv():
    return [PODMAN, "secret", "rm", SECRET]


def secret_show_argv():
    return [PODMAN, "secret", "inspect", "--showsecret", "--format", "{{.SecretData}}", SECRET]


def image_exists_argv(image=IMAGE):
    return [PODMAN, "image", "exists", image]


def image_rm_argv(image=IMAGE):
    # Sin «--force»: Podman la conserva si otro contenedor la usa.
    return [PODMAN, "image", "rm", image]


def _session_unit(environment, *command):
    # Se importa aquí: solo lo necesita el terminal, no quien consulta reason().
    from disk_actions import SESSION_VARIABLES, SYSTEMD_RUN

    session = [f"--setenv={key}={environment[key]}" for key in SESSION_VARIABLES if environment.get(key)]
    # Unidad propia que dura lo que dure la ventana: cerrar el terminal no la cierra.
    return [SYSTEMD_RUN, "--user", "--collect", "--expand-environment=no", "-p", "Type=exec",
            "-p", "ExitType=cgroup", *session, "--", *command]


def viewer_argv(environment):
    """El visor en el navegador, para cuando falta la ventana propia."""
    from disk_actions import XDG_OPEN

    return _session_unit(environment, XDG_OPEN, VIEWER_URL)


def window_argv(environment):
    """El visor en su ventana propia, que entra sola."""
    return _session_unit(environment, "/usr/bin/python3", "-IB", str(VIEWER_SCRIPT))


def viewer_ready():
    """¿Está instalado WebKitGTK 6.0? Solo mira el archivo, sin ejecutar nada."""
    return any(os.path.exists(path) for path in WEBKIT_TYPELIBS)


def running_argv():
    return [PODMAN, "container", "inspect", "--format", "{{.State.Running}}", NAME]


def rdp_client():
    """Primer cliente de FreeRDP instalado, o None."""
    return next((path for path in RDP_CLIENTS if os.access(path, os.X_OK)), None)


def rdp_argv(client):
    """Las opciones, contraseña incluida, llegan solo por la entrada estándar.

    El «scope» mantiene la sesión abierta al cerrarse el terminal flotante. El
    cliente lo lanza windows_viewer.py, que espera a que se cierre su ventana.
    """
    return _scoped(["/usr/bin/python3", "-IB", str(VIEWER_SCRIPT), "rdp", client])


def rdp_input(password):
    options = (f"/v:127.0.0.1:{RDP_PORT}", f"/u:{USERNAME}", f"/p:{password}", "/cert:tofu",
               "+clipboard", "/dynamic-resolution",
               # El mismo nombre que el .desktop: así la barra y el dock usan su icono.
               f"/wm-class:{DESKTOP_ID.removesuffix('.desktop')}")
    return "".join(f"{option}\n" for option in options)


def desktop_path():
    from exe_thumbnail import user_path

    return user_path("XDG_DATA_HOME", ".local/share") / "applications" / DESKTOP_ID


def desktop_entry():
    from exe_handler import desktop_value, exec_argument

    names = {}
    for language in LANGUAGES:
        with using_language(language):
            names[language] = desktop_value(t("startmenu.windows_vm"))
    script = exec_argument(Path(__file__).resolve())
    return DESKTOP_MARKER + (
        f"Type=Application\nName={names['es']}\nName[en]={names['en']}\n"
        f"Exec=/usr/bin/python3 -IB {script} open\n"
        "Terminal=false\nIcon=swayshell-windows-vm\nStartupWMClass=org.swayshell.WindowsVm\n"
        "Categories=System;\n"
    ).encode()


def icon_path():
    from exe_thumbnail import user_path

    return user_path("XDG_DATA_HOME", ".local/share") / "icons/hicolor/scalable/apps" / ICON_SOURCE.name


def _write_icon():
    """Instala el icono propio en el tema del usuario; uno ajeno se conserva."""
    from exe_handler import managed_file, write_file

    path = icon_path()
    try:
        replace = managed_file(path, ICON_MARKER)
    except FileExistsError:
        return
    write_file(path, ICON_SOURCE.read_bytes(), 0o644, replace=replace)


def _remove_icon():
    from exe_handler import managed_file

    path = icon_path()
    try:
        ours = managed_file(path, ICON_MARKER)
    except (OSError, ValueError):
        return
    if ours:
        path.unlink(missing_ok=True)


def write_launcher():
    """Crea o actualiza el acceso directo propio; uno ajeno se conserva."""
    from exe_handler import managed_file, write_file

    try:
        path = desktop_path()
        try:
            replace = managed_file(path, DESKTOP_MARKER)
        except FileExistsError:
            print(t("startmenu.windows_vm_launcher_foreign", path=path))
            return
        write_file(path, desktop_entry(), 0o644, replace=replace)
        _write_icon()
    except (OSError, ValueError):
        print(t("startmenu.windows_vm_launcher_failed"))


def certificate_path():
    """Certificado que FreeRDP 3 guarda con /cert:tofu para nuestro puerto local."""
    from exe_thumbnail import user_path

    return user_path("XDG_CONFIG_HOME", ".config") / "freerdp/server" / f"127.0.0.1_{RDP_PORT}.pem"


def _own_launcher():
    """El acceso directo propio, o None si no existe o es ajeno."""
    from exe_handler import managed_file

    try:
        path = desktop_path()
        return path if managed_file(path, DESKTOP_MARKER) else None
    except (OSError, ValueError):
        return None


def launcher_entry():
    """El acceso directo propio como entrada de aplicación, o None.

    La guía del menú lo abre sin haber leído la lista de aplicaciones.
    """
    path = _own_launcher()
    return {"id": DESKTOP_ID, "path": str(path)} if path else None


def launcher_gone():
    """Ruta del acceso directo cuando ahí no hay nada, o "".

    Una lista de aplicaciones leída antes aún puede incluirlo. Un archivo ajeno con ese
    nombre no es un acceso directo borrado: el menú lo trata como cualquier aplicación.
    """
    try:
        path = desktop_path()
        if os.path.lexists(path):
            return ""
        # La ruta que da apps.py, que resuelve los enlaces de sus carpetas.
        return str(path.parent.resolve() / path.name)
    except (OSError, RuntimeError, ValueError):
        return ""


def podman_installed():
    return os.access(PODMAN, os.X_OK)


def reason(machine=None, kvm=KVM):
    """Clave i18n del motivo que impide usar la VM, o "". No lanza procesos."""
    if (machine or platform.machine()) != "x86_64":
        return "startmenu.windows_vm_arch"
    if not os.access(kvm, os.R_OK | os.W_OK):
        return "startmenu.windows_vm_kvm"
    return ""


def memory_gib(meminfo):
    values = {}
    try:
        for line in meminfo.read_text(encoding="ascii").splitlines():
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                values[key] = int(rest.split()[0]) * 1024 / GIB
    except (OSError, ValueError, IndexError):
        return {}
    return values


def storage_path():
    """Almacén por defecto de Podman sin root."""
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    return (data if data.is_absolute() else Path.home() / ".local/share") / "containers/storage"


def port_busy(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        # Sin esto, una conexión en TIME_WAIT contaría como puerto ocupado.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def _disk_usage(storage):
    """El sistema de archivos donde Podman guarda el disco, o None si no se puede medir."""
    folder = Path(storage or storage_path())
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        return shutil.disk_usage(folder)
    except OSError:
        return None


def _free_gib(storage):
    usage = _disk_usage(storage)
    return None if usage is None else usage.free / GIB


def preflight(*, meminfo=MEMINFO, storage=None, ports=PORTS, ram=RAM_GIB, keep_disk=False):
    """Devuelve (bloqueos, avisos) como listas de (clave i18n, parámetros).

    keep_disk es el de disk_kept(): el espacio que falta solo bloquea un disco nuevo. El que
    ya se usó ocupa parte de lo que falta, y bloquear dejaría sin salida a quien lo tiene.
    """
    blockers, warnings = [], []
    memory = memory_gib(meminfo)
    total, available = memory.get("MemTotal"), memory.get("MemAvailable")
    if total is not None and total < MIN_RAM_GIB:
        blockers.append(("startmenu.windows_vm_ram_low", {"total": int(total), "needed": MIN_RAM_GIB}))
    elif available is not None and available < ram:
        warnings.append(("startmenu.windows_vm_ram_tight",
                         {"available": int(available), "needed": ram}))
    cores = os.cpu_count()
    if cores is not None and cores < MIN_CPU:
        blockers.append(("startmenu.windows_vm_cpu_low", {"total": cores, "needed": MIN_CPU}))
    free = _free_gib(storage)
    if free is not None and free < MIN_DISK_GIB and not keep_disk:
        blockers.append(("startmenu.windows_vm_disk_low", {"free": int(free), "needed": MIN_DISK_GIB}))
    elif free is not None and free < COMFORT_DISK_GIB:
        warnings.append(("startmenu.windows_vm_disk_tight",
                         {"free": int(free), "needed": COMFORT_DISK_GIB}))
    blockers += [("startmenu.windows_vm_port_busy", {"port": port}) for port in ports if port_busy(port)]
    return blockers, warnings


def resource_limits(*, meminfo=MEMINFO, storage=None, cores=None, saved=None, keep_disk=False,
                    deduced=False):
    """{nombre: (lo que tiene el equipo o None, mínimo, máximo, recomendado)}.

    Los máximos dejan memoria, un núcleo y disco al anfitrión. saved son los recursos que da
    disk_size(); keep_disk, lo que responde disk_kept(); deduced, lo que responde
    disk_deduced() sin contenedor. La regla del disco, la misma para la terminal y la ventana:

    - Sin keep_disk (no hay disco o nunca se usó): de DISK_GIB a lo que cabe en el espacio libre.
    - Con keep_disk y tamaño conocido: no se puede encoger y siempre se puede dejar como está,
      aunque ya no quepa en el espacio libre, que él mismo ocupa.
    - Con keep_disk y tamaño desconocido (saved vacío): desde DISK_GIB hasta lo que cabe en el
      sistema de archivos entero. El espacio libre de ahora no vale de tope: ningún disco creado
      aquí pudo ser mayor que eso, así que la persona siempre puede escribir el que tenía.
    - Con keep_disk y deduced: igual, pero el mínimo y el recomendado son el deducido.

    Si el sistema de archivos no se puede medir, el disco se queda en DISK_GIB o en el conocido.
    """
    saved = saved or {}
    limits = {name: (None, minimum, minimum, minimum) for name, minimum in RESOURCES.items()}
    if (total := memory_gib(meminfo).get("MemTotal")) is not None:
        maximum = max(RAM_GIB, int(total - HOST_RAM_GIB))
        limits["ram"] = (int(total), RAM_GIB, maximum, min(maximum, 8 if total >= 15 else RAM_GIB))
    if cores := cores or os.cpu_count():
        maximum = max(MIN_CPU, cores - 1)
        limits["cpu"] = (cores, MIN_CPU, maximum, min(maximum, 4, max(MIN_CPU, cores // 2)))
    if (usage := _disk_usage(storage)) is not None:
        free = usage.free / GIB
        maximum = max(DISK_GIB, int(free) - HOST_DISK_GIB)
        recommended = 128 if free >= 256 and maximum >= 128 else DISK_GIB
        if keep_disk and (deduced or "disk" not in saved):
            maximum = max(maximum, int(usage.total / GIB) - HOST_DISK_GIB)
        limits["disk"] = (int(free), DISK_GIB, maximum, recommended)
    for name, value in saved.items():
        have, minimum, maximum, _ = limits[name]
        if keep_disk and name == "disk":
            # El disco de Windows ya creado no se puede encoger.
            limits[name] = (have, value, max(maximum, value), value)
        elif minimum <= value <= maximum:
            limits[name] = (have, minimum, maximum, value)
    return limits


def ask_resources(limits, *, typed=False):
    """Pregunta memoria, núcleos y disco. None si se cancela o no hay terminal.

    Con typed no hay valores recomendados: la persona tiene que escribir cada uno.
    """
    if sys.stdin is None or not sys.stdin.isatty():
        return None
    print(t("startmenu.windows_vm_size_unknown_install" if typed else "startmenu.windows_vm_ask_hint"))
    chosen = {}
    for name, (have, minimum, maximum, recommended) in limits.items():
        default = None if typed else recommended
        question = t(RESOURCE_QUESTIONS[name], have="?" if have is None else have,
                     min=minimum, max=maximum, recommended="?" if typed else recommended) + " "
        while name not in chosen:
            discard_typed_input()
            try:
                answer = input(question).strip()
                value = int(answer) if answer else default
            except (EOFError, KeyboardInterrupt):
                return None
            except ValueError:
                value = None
            if value is not None and minimum <= value <= maximum:
                chosen[name] = value
            else:
                print(t("startmenu.windows_vm_ask_invalid", min=minimum, max=maximum))
    return chosen


def saved_resources(state):
    """Los valores elegidos al instalar, o {} si el estado no los tiene enteros."""
    values = (state or {}).get("resources")
    if not isinstance(values, dict):
        return {}
    found = {name: values.get(name) for name in RESOURCES}
    valid = all(type(value) is int and value >= RESOURCES[name] for name, value in found.items())
    return found if valid else {}


def legacy_state(state):
    """¿Es anterior a v0.1.127, que solo usaba los originales?

    No tiene ninguna de esas claves; «legacy» lo recuerda cuando ya se anotó algo más sin haber
    podido leer los recursos.
    """
    return bool(state) and (state.get("legacy") is True
                            or not {"resources", "disk_used", "ready"} & state.keys())


def disk_deduced(state):
    """Sin contenedor que leer, ¿el tamaño conocido es el original supuesto, que nadie leyó?"""
    return legacy_state(state) and not saved_resources(state)


def disk_size(volume, container, state):
    """La única decisión sobre lo que usa la máquina: (tamaño, recursos).

    volume: ¿existe el disco?; container: los recursos leídos del contenedor, o {} si no hay
    o no se puede leer; state: el de read_state(). UNKNOWN_SIZE nunca lleva recursos: con él
    no se crea ni se anota nada con los originales. NO_DISK lleva los elegidos antes, si constan.
    """
    saved = saved_resources(state)
    if not volume:
        return NO_DISK, saved
    if found := saved or container:
        return KNOWN_SIZE, found
    # v0.1.127 ya dejaba elegir y, con «disk_used» o «ready», omitía «resources» si no los sabía.
    # Los originales de un estado anterior se deducen cada vez; nunca se anotan como leídos.
    if legacy_state(state):
        return KNOWN_SIZE, dict(RESOURCES)
    return UNKNOWN_SIZE, {}


def current_size(found, state, runner):
    """disk_size() con los hechos de ahora; found es lo que dice owned() de cada objeto."""
    container = _container_resources(runner) if found["container"] is True else {}
    return disk_size(found["volume"] is True, container, state)


def state_path():
    return xdg_dir("XDG_STATE_HOME", ".local/state") / "windows-vm.json"


def read_state(path=None):
    """None si no hay estado; {} si existe pero no se puede leer (hay que quitarlo)."""
    try:
        descriptor = os.open(path or state_path(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        return {}
    try:
        with os.fdopen(descriptor, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                return {}
            raw = source.read(STATE_LIMIT + 1)
        data = json.loads(raw) if len(raw) <= STATE_LIMIT else {}
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def disk_in_use(state):
    """El disco ya pudo llegar al tamaño anotado: no se puede pedir uno menor."""
    # Con «ready» Windows está instalado en él, aunque no conste «disk_used».
    return bool(state.get("complete") or state.get("disk_used") or state.get("ready"))


def disk_kept(size, state, installed=False):
    """¿Hay que conservar el disco? size es el de disk_size(); installed, que hay contenedor.

    Sí cuando pudo usarse: no se sabe su tamaño, o se sabe y un contenedor lo usa o lo usó, o
    es el deducido de un estado antiguo. Entonces no se puede encoger (resource_limits) ni lo
    bloquea el poco espacio (preflight).
    """
    return size == UNKNOWN_SIZE or (size == KNOWN_SIZE and (
        installed or disk_in_use(state) or disk_deduced(state)))


def write_state(path=None, *, complete=False, replaced=False, resources=None, new_disk=False,
                disk_used=None):
    """complete: la instalación terminó y la contraseña ya se mostró.

    La imagen de una versión anterior se conserva en «previous» hasta que la
    reparación ejecuta la nueva sin errores (replaced). Los recursos elegidos se
    conservan aunque no se vuelvan a pasar. «ready» (Windows instalado) y
    «disk_used» (un contenedor ya pudo usar el disco) se conservan mientras el
    disco sea el mismo. «resources»: null es que no constan (no se pasan y no había un
    estado legible que los tuviera); un estado sin la clave es de una versión anterior.
    """
    # atomic_json crea el temporal con modo 0600 y reemplaza de forma atómica.
    data = {"version": 1, "image": IMAGE}
    if complete:
        data["complete"] = True
    if not new_disk and (read_state(path) or {}).get("ready") is True:
        data["ready"] = True
    if disk_used is None:
        disk_used = not new_disk and (read_state(path) or {}).get("disk_used") is True
    if disk_used:
        data["disk_used"] = True
    if not replaced and (previous := _previous_image(path)):
        data["previous"] = previous
    state = read_state(path)
    if resources := resources or saved_resources(state):
        data["resources"] = resources
    elif legacy_state(state):
        data["legacy"] = True
    elif not state or "resources" in state:
        data["resources"] = None
    atomic_json(path or state_path(), data)


def mark_ready(runner):
    """Anota que Windows ya está instalado: su RDP ha respondido."""
    state = read_state() or {}
    if state.get("ready") is True:
        return
    if "resources" not in state:
        # Con «ready» y sin «resources» parecería de v0.1.127: antes se anota lo que se pueda leer.
        if found := _container_resources(runner):
            state = {**state, "resources": found}
        elif legacy_state(state):
            state = {**state, "legacy": True}
        else:
            state = {**state, "resources": None}
    atomic_json(state_path(), {**state, "ready": True})


def owned(kind="container", *, runner=None, name=None):
    """¿Es nuestro el contenedor, volumen o secreto?

    ABSENT si no existe; None si Podman falla o agota el tiempo. Un objeto
    homónimo sin la etiqueta propia devuelve False y no se debe tocar.
    """
    default, section = {"container": (NAME, "Config"), "volume": (VOLUME, None),
                        "secret": (SECRET, "Spec")}[kind]
    name = name or default

    def podman(action):
        return (runner or subprocess.run)([PODMAN, kind, action, name], capture_output=True,
                                          text=True, timeout=30, check=False)

    try:
        # «exists» sale con 1 solo si no existe; otro código distinto de 0 es un error.
        found = podman("exists").returncode
        if found == 1:
            return ABSENT
        if found:
            return None
        result = podman("inspect")
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    try:
        data = json.loads(result.stdout)[0]
        labels = (data[section] if section else data)["Labels"]
        return labels.get(LABEL_KEY) == LABEL_VALUE
    except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
        return False


def rdp_ready(*, port=RDP_PORT, timeout=3):
    """True solo si responde un servidor RDP.

    No basta con conectar: el reenviador de Podman acepta la conexión aunque
    Windows todavía no escuche.
    """
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as connection:
            connection.sendall(CONNECTION_REQUEST)
            answer = b""
            while len(answer) < len(TPKT_VERSION):
                chunk = connection.recv(len(TPKT_VERSION) - len(answer))
                if not chunk:
                    break
                answer += chunk
    except OSError:
        return False
    return answer == TPKT_VERSION


def _objects(runner):
    """Qué existe ya, o None (con el motivo en pantalla) si no se puede continuar."""
    found = {}
    for kind, name in OBJECTS:
        found[kind] = owned(kind, runner=runner)
        if found[kind] is None:
            print(t("startmenu.windows_vm_podman_failed"))
            return None
        if found[kind] is False:
            print(t("startmenu.windows_vm_foreign", name=name))
            return None
    return found


def _step(runner, argv, **options):
    code = runner(argv, check=False, **options).returncode
    if code:
        print(t("startmenu.windows_vm_failed"))
    return code


def _create(runner, argv):
    """_step para descargar y crear: con máscara 077, la imagen queda con «/» en 0500."""
    previous = os.umask(0o022)
    try:
        return _step(runner, argv)
    finally:
        os.umask(previous)


def _fix_root(runner):
    """Tras cada arranque. Si falla, Windows sigue arrancando."""
    for argv in (fix_root_argv(), reload_dns_argv()):
        try:
            runner(argv, check=False, capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _installed(runner):
    """¿Consta que Windows está instalado? Su RDP responde o respondió antes."""
    if (read_state() or {}).get("ready") is True:
        return True
    if not rdp_ready():
        return False
    mark_ready(runner)
    return True


def _installing(runner):
    """¿Apagar ahora cortaría la instalación de Windows? None si Podman no contesta."""
    try:
        running = runner(running_argv(), capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if running.returncode:
        return None
    return running.stdout.strip() == "true" and not _installed(runner)


def _confirm_cut(key):
    """Cortar la instalación puede dañarla: Enter no basta, solo un «sí» escrito o su botón."""
    if task_progress.active() is not None:
        return confirm(key)
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    discard_typed_input()
    try:
        answer = input(t(key) + " ").strip().casefold()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"s", "si", "sí", "y", "yes"}


def _drop_previous(runner):
    """Quita el contenedor apartado, solo si es nuestro.

    False si sigue ahí o no se sabe: aún puede usar su imagen.
    """
    found = owned(runner=runner, name=PREVIOUS_NAME)
    if found is True:
        return not runner(rm_argv(PREVIOUS_NAME), check=False).returncode
    return found == ABSENT


def _set_aside(runner):
    """Para el contenedor y lo aparta con otro nombre: no se borra hasta que arranque el nuevo."""
    # Podman también renombra un contenedor en marcha: si no se para, no se sigue.
    if code := _step(runner, stop_argv()):
        return code
    _drop_previous(runner)
    return _step(runner, rename_argv(NAME, PREVIOUS_NAME))


def _bring_back(runner):
    """«run» falló: quita lo que dejara a medias y devuelve su nombre al contenedor anterior.

    False si el nuevo sigue ahí o no se sabe; entonces el anterior queda apartado.
    """
    left = owned(runner=runner)
    if left is True and not runner(rm_argv(), check=False).returncode:
        left = ABSENT
    if left != ABSENT:
        return False
    _step(runner, rename_argv(PREVIOUS_NAME, NAME))
    return True


def _password(runner):
    """(código, contraseña). Con código distinto de 0 el motivo ya se mostró."""
    result = runner(secret_show_argv(), check=False, capture_output=True, text=True, timeout=30)
    password = result.stdout.rstrip("\n") if not result.returncode else ""
    # Un salto de línea añadiría opciones a la entrada de FreeRDP.
    if not password or not password.isprintable():
        print(t("startmenu.windows_vm_password_unavailable"))
        return result.returncode or 1, ""
    return 0, password


def _show_password(runner):
    code, password = _password(runner)
    if code:
        return code
    print(t("startmenu.windows_vm_credentials", user=USERNAME, password=password))
    return 0


def _open_viewer(runner):
    # La dirección se muestra siempre, por si no se puede abrir ninguna ventana.
    own = viewer_ready()
    print(t("startmenu.windows_vm_window" if own else "startmenu.windows_vm_viewer", url=VIEWER_URL))
    try:
        runner((window_argv if own else viewer_argv)(os.environ), check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _lock_file(suffix):
    path = state_path().with_suffix(suffix)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)


def _try_lock(descriptor):
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@contextmanager
def _exclusive(wait=0):
    """Una sola ventana crea o abre la máquina a la vez; da False si hay otra.

    wait: segundos que se espera a que la otra termine antes de rendirse.
    """
    descriptor = _lock_file(".lock")
    try:
        deadline = time.monotonic() + wait
        while not (free := _try_lock(descriptor)) and time.monotonic() < deadline:
            time.sleep(0.5)
        if not free:
            print(t("startmenu.windows_vm_busy"))
        yield free
    finally:
        os.close(descriptor)


@contextmanager
def open_window():
    """Marca que hay una ventana de Windows abierta mientras dure el bloque."""
    descriptor = _lock_file(".windows")
    try:
        fcntl.flock(descriptor, fcntl.LOCK_SH)
        yield
    finally:
        os.close(descriptor)


def _other_window():
    """¿Queda alguna ventana de Windows abierta?"""
    descriptor = _lock_file(".windows")
    try:
        return not _try_lock(descriptor)
    finally:
        os.close(descriptor)


class Unattended:
    """Instalación desde la ventana: valores ya elegidos, sin preguntas y con aviso de cada paso.

    Sin recursos solo abre una máquina que ya existe.
    """

    def __init__(self, resources=None, report=None):
        self.resources = resources
        self.report = report or (lambda step: None)


def checked_resources(values, limits):
    """Los valores de la ventana si caben en los límites; None, con el motivo en pantalla, si no."""
    if values is None:
        print(t("startmenu.windows_vm_not_created"))
        return None
    for name, value in values.items():
        _, minimum, maximum, _ = limits[name]
        if not minimum <= value <= maximum:
            print(t("startmenu.windows_vm_ask_invalid", min=minimum, max=maximum))
            return None
    return values


def install(*, ensure, language, runner=None, setup=None):
    """Crea o continúa la instalación. Devuelve None si se cancela.

    ensure instala los paquetes que falten. Cada paso comprueba antes lo que ya
    existe, así que repetir la acción retoma una instalación cortada. Con setup
    no pregunta ni muestra la contraseña: la ventana del visor entra sola.
    """
    runner = runner or subprocess.run
    if key := reason():
        print(t(key))
        return 1
    with _exclusive() as free:
        return _install(ensure, language, runner, setup) if free else 1


def _install(ensure, language, runner, setup):
    report = setup.report if setup else lambda step: None
    # Sin Podman, status() no pudo mirar el disco y la ventana no ha podido pedir que se confirme.
    unseen = setup is not None and not podman_installed()
    if (result := ensure()) != 0:
        return result
    report("check")
    if (found := _objects(runner)) is None:
        return 1
    if found["container"] == ABSENT:
        state = read_state() or {}
        size, saved = current_size(found, state, runner)
        unknown = size == UNKNOWN_SIZE
        # Un disco que ya se usó, o del que no se sabe, no admite dar por buenos otros valores.
        kept = disk_kept(size, state)
        # Primero los bloqueos: no se pregunta nada si no se va a poder crear.
        blockers, warnings = preflight(keep_disk=kept)
        if blockers:
            for key, params in blockers + warnings:
                print(t(key, **params))
            return 1
        if unknown and unseen:
            # Al volver a la ventana, status() ya ve el disco y pide confirmarlo.
            print(t("startmenu.windows_vm_size_unknown_install"))
            return 1
        complete = size != NO_DISK and bool(state.get("complete"))
        limits = resource_limits(saved=saved, keep_disk=kept, deduced=disk_deduced(state))
        if setup is None:
            if (chosen := ask_resources(limits, typed=unknown)) is None:
                return None
        elif (chosen := checked_resources(setup.resources, limits)) is None:
            return 1
        blockers, warnings = preflight(ram=chosen["ram"], keep_disk=kept)
        for key, params in blockers + warnings:
            print(t(key, **params))
        if blockers:
            return 1
        if setup is None:
            print(t("startmenu.windows_vm_summary", image=IMAGE, **chosen))
            if not confirm("startmenu.windows_vm_confirm"):
                return None
        # Otra terminal pudo crear algo mientras se esperaba la respuesta.
        if _objects(runner) != found:
            print(t("startmenu.maintenance_unavailable"))
            return 1
        # El estado va primero: si algo falla después, queda constancia para quitarlo.
        # «complete» sigue valiendo mientras el disco exista: con él no se puede pedir uno menor.
        # Con un disco así, hasta «run» se dejan los anteriores.
        previous = saved_resources(state) if kept else chosen
        write_state(complete=complete, resources=previous, new_disk=size == NO_DISK)
        noted = read_state()
        if found["secret"] == ABSENT:
            report("password")
            if code := _step(runner, secret_create_argv(), input=secrets.token_urlsafe(18), text=True):
                return code
            # Con «complete» ya no se enseña al final: se enseña al crearla.
            if complete and setup is None and (code := _show_password(runner)):
                return code
        if found["volume"] == ABSENT:
            report("disk")
            if code := _create(runner, volume_create_argv()):
                return code
        if runner(image_exists_argv(), check=False).returncode:
            report("download")
            if code := _create(runner, pull_argv()):
                return code
        report("create")
        # Lo elegido se anota antes de «run»: si el proceso muere después, el contenedor ya lo usa
        # y el disco pudo crecer. Si no se sabía su tamaño, sigue sin saberse hasta que «run»
        # funcione. De un estado antiguo no hay previous: se parte de lo deducido (saved).
        base = previous or saved
        write_state(complete=complete, disk_used=True, resources=chosen if base else None)
        if code := _create(runner, run_argv(language, chosen)):
            # «run» puede dejarlo creado con los valores nuevos: solo sin él vuelven los anteriores.
            # Si sigue ahí, lo elegido se queda anotado: es con lo que «Instalar» lo arrancaría.
            left = owned(runner=runner) if kept else ABSENT
            if left is True and not runner(rm_argv(), check=False).returncode:
                left = ABSENT
            if left == ABSENT and previous:
                write_state(complete=complete, resources=previous, disk_used=kept)
            elif left == ABSENT:
                # Sin previous (disco conservado), write_state recuperaría lo anotado antes de «run».
                atomic_json(state_path(), {**noted, "disk_used": True})
            return code
        _fix_root(runner)
        write_state(complete=complete, resources=chosen)
    else:
        if read_state() is None:
            write_state()
        report("start")
        if code := _step(runner, start_argv()):
            return code
        _fix_root(runner)
        state = read_state() or {}
        # Con «disk_used» y sin «resources» parecería de v0.1.127: se anota lo que se pueda leer.
        resources = saved_resources(state) or _container_resources(runner)
        write_state(complete=bool(state.get("complete")), resources=resources, disk_used=True)
    if not (read_state() or {}).get("complete"):
        if setup is None and (code := _show_password(runner)):
            return code
        write_state(complete=True)
    write_launcher()
    report("open")
    _open_viewer(runner)
    return 0


def reconfigure(ram, cpu, *, language, runner=None, report=None):
    """Cambia memoria y núcleos: apaga y recrea el contenedor. El disco no se toca.

    Mientras Windows se instala se niega.
    """
    runner = runner or subprocess.run
    if key := reason():
        print(t(key))
        return 1
    with _exclusive() as free:
        if not free:
            return 1
        return _reconfigure({"ram": ram, "cpu": cpu}, language, runner, report or (lambda step: None))


def _reconfigure(values, language, runner, report):
    report("check")
    if (found := _objects(runner)) is None:
        return 1
    if ABSENT in found.values():
        print(t("startmenu.windows_vm_not_created"))
        return 1
    if (installing := _installing(runner)) is None:
        print(t("startmenu.windows_vm_podman_failed"))
        return 1
    if installing:
        print(t("startmenu.windows_vm_apply_installing"))
        return 1
    state = read_state() or {}
    container = _container_resources(runner)
    size, saved = disk_size(True, container, state)
    if size == UNKNOWN_SIZE:
        print(t("startmenu.windows_vm_size_unknown"))
        return 1
    if checked_resources(values, resource_limits(saved=saved, keep_disk=True)) is None:
        return 1
    chosen = {**saved, **values}
    previous = _previous_image()
    # La imagen se descarga antes de apagar nada: si falla, todo sigue como estaba.
    if runner(image_exists_argv(), check=False).returncode:
        report("download")
        if code := _create(runner, pull_argv()):
            return code
    complete = bool(state.get("complete"))
    # Antes de apartar el contenedor: si el proceso muere, «Instalar» lo recrea con los mismos datos.
    write_state(complete=complete, resources=saved_resources(state) or container, disk_used=True)
    noted = read_state()
    report("stop")
    if code := _set_aside(runner):
        return code
    report("create")
    # Lo elegido se anota justo antes de «run»: si el proceso muere después, el contenedor ya lo usa.
    write_state(complete=complete, resources=chosen, disk_used=True)
    if code := _create(runner, run_argv(language, chosen)):
        # «run» puede dejarlo creado con los valores nuevos: solo sin él vuelven los anteriores.
        if _bring_back(runner):
            # Tal cual: si antes no constaban recursos, write_state recuperaría los elegidos.
            atomic_json(state_path(), noted)
        return code
    _fix_root(runner)
    # Si el anterior no se deja borrar, su imagen sigue en uso y no se olvida.
    dropped = _drop_previous(runner)
    write_state(complete=True, replaced=dropped, resources=chosen)
    if previous and dropped:
        runner(image_rm_argv(previous), check=False)
    write_launcher()
    report("open")
    _open_viewer(runner)
    return 0


def _wait_for_rdp():
    # Sin «ready» puede estar instalándose y no responderá: un solo sondeo.
    if (read_state() or {}).get("ready") is not True:
        return rdp_ready()
    print(t("startmenu.windows_vm_waiting"))
    deadline = time.monotonic() + RDP_WAIT_SECONDS
    while not rdp_ready():
        if time.monotonic() >= deadline:
            return False
        time.sleep(RDP_POLL_SECONDS)
    return True


def _connect(client, password, popen):
    """False si el cliente falla antes de abrir el escritorio."""
    print(t("startmenu.windows_vm_connecting"))
    # Sesión y salida propias: cerrar el terminal no corta el escritorio y el
    # registro del cliente no llega a ningún archivo.
    process = popen(rdp_argv(client), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True, text=True)
    try:
        with process.stdin as options:
            options.write(rdp_input(password))
    except BrokenPipeError:
        pass  # El código de salida dice qué pasó.
    try:
        # Cerrar la ventana nada más abrirse no es un fallo: no se abre el visor.
        return process.wait(timeout=RDP_SETTLE_SECONDS) in RDP_CLOSED_CODES
    except subprocess.TimeoutExpired:
        return True


def _fall_back_to_viewer(runner):
    message = t("startmenu.windows_vm_fallback", url=VIEWER_URL)
    print(message)
    _notify(message, runner)
    _open_viewer(runner)


def _notify(message, runner):
    try:
        runner([NOTIFY, "--", t("startmenu.windows_vm"), message], check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass


def open_vm(*, runner=None, popen=None):
    """Arranca la máquina si hace falta y abre su escritorio por RDP.

    Si Windows todavía no responde (sigue instalándose o su usuario aún no
    existe), abre el visor web y avisa con una notificación.
    """
    runner = runner or subprocess.run
    if key := reason():
        print(t(key))
        return 1
    with _exclusive() as free:
        if not free or (found := _objects(runner)) is None:
            return 1
        if found["container"] == ABSENT:
            print(t("startmenu.windows_vm_not_created"))
            return 1
        if (client := rdp_client()) is None:
            print(t("startmenu.windows_vm_missing"))
            return 1
        # Una máquina ya instalada estrena así el icono.
        if _own_launcher():
            write_launcher()
        if code := _step(runner, start_argv()):
            return code
        _fix_root(runner)
        if _wait_for_rdp():
            mark_ready(runner)
            code, password = _password(runner)
            if code:
                return code
            if _connect(client, password, popen or subprocess.Popen):
                return 0
        _fall_back_to_viewer(runner)
        return 0


def stop(*, runner=None):
    # Con el mismo bloqueo que «Abrir»: si no, este acabaría abriendo el visor
    # de una máquina recién detenida.
    with _exclusive() as free:
        return _stop(runner or subprocess.run, ask=True) if free else 1


def _stop(runner, *, ask=False):
    """ask: lo pide una persona, que debe confirmar si Windows se está instalando.

    Devuelve None si se cancela.
    """
    found = owned(runner=runner)
    if found is None:
        print(t("startmenu.windows_vm_podman_failed"))
        return 1
    if found is False:
        print(t("startmenu.windows_vm_foreign", name=NAME))
        return 1
    if found == ABSENT:
        print(t("startmenu.windows_vm_not_created"))
        return 0
    if ask:
        if (installing := _installing(runner)) is None:
            print(t("startmenu.windows_vm_podman_failed"))
            return 1
        if installing:
            if not _confirm_cut("startmenu.windows_vm_stop_installing_confirm"):
                return None
            # Pudo cambiar mientras se preguntaba.
            if owned(runner=runner) is not True:
                print(t("startmenu.maintenance_unavailable"))
                return 1
    print(t("startmenu.windows_vm_stopping"))
    if code := _step(runner, stop_argv()):
        return code
    print(t("startmenu.windows_vm_stopped"))
    return 0


def _own_sockets():
    """Inodos de los sockets de este proceso y de sus hijos (los de la ventana del visor)."""
    children = {}
    for entry in PROC.glob("[0-9]*"):
        try:
            # El nombre del programa va entre paréntesis y puede llevar espacios.
            parent = int((entry / "stat").read_text(errors="replace").rpartition(")")[2].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(parent, []).append(int(entry.name))
    sockets, pending = set(), [os.getpid()]
    while pending:
        pid = pending.pop()
        pending += children.pop(pid, [])
        with suppress(OSError):
            for descriptor in (PROC / str(pid) / "fd").iterdir():
                with suppress(OSError):
                    if (target := os.readlink(descriptor)).startswith("socket:["):
                        sockets.add(target[len("socket:["):-1])
    return sockets


def _other_session():
    """¿Hay una conexión ajena: el visor en un navegador u otro escritorio remoto?"""
    peers = tuple(f"{PROC_LOOPBACK}:{port:04X}" for port in PORTS)
    found = set()
    for name in ("net/tcp", "net/tcp6"):
        try:
            lines = (PROC / name).read_text(errors="replace").splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            # Posición, dirección local, remota, estado… y el inodo en la décima columna.
            fields = line.split()
            if len(fields) > 9 and fields[3] == PROC_ESTABLISHED and fields[2].endswith(peers):
                found.add(fields[9])
    return bool(found) and bool(found - _own_sockets())


def stop_on_close(*, runner=None):
    """El usuario cerró la ventana de Windows: parada normal de la máquina.

    Con otra sesión aún abierta no se detiene. Mientras Windows se instala
    tampoco: la imagen aún no puede pedirle que se apague y cortarlo dañaría la
    instalación. Solo consta que está instalado si su RDP responde o respondió
    antes.
    """
    runner = runner or subprocess.run
    with _exclusive(CLOSE_WAIT_SECONDS) as free:
        # Otra operación en curso está usando la máquina: no se le quita.
        if not free:
            return 1
        if _other_window():
            return 0
        try:
            found = owned(runner=runner)
            if found is False or found == ABSENT:
                return 0
            running = None if found is None else runner(
                running_argv(), capture_output=True, text=True, timeout=30, check=False)
            if running is None or running.returncode:
                _notify(t("startmenu.windows_vm_podman_failed"), runner)
                return 1
            if running.stdout.strip() != "true" or _other_session():
                return 0
            if not _installed(runner):
                _notify(t("startmenu.windows_vm_still_installing"), runner)
                return 0
            code = _stop(runner)
        except (OSError, subprocess.SubprocessError):
            code = 1
        if code:
            _notify(t("startmenu.windows_vm_failed"), runner)
        return code


def repair(*, ensure, language, runner=None):
    """Recrea el contenedor con la imagen fijada y los mismos datos."""
    runner = runner or subprocess.run
    if key := reason():
        print(t(key))
        return 1
    with _exclusive() as free:
        return _repair(ensure, language, runner) if free else 1


def _repair(ensure, language, runner):
    if (result := ensure()) != 0:
        return result
    if (found := _objects(runner)) is None:
        return 1
    if ABSENT in (found["volume"], found["secret"]):
        print(t("startmenu.windows_vm_not_created"))
        return 1
    installing = found["container"] is True and _installing(runner)
    if installing is None:
        print(t("startmenu.windows_vm_podman_failed"))
        return 1
    if installing:
        if not _confirm_cut("startmenu.windows_vm_repair_installing_confirm"):
            return None
    elif not confirm("startmenu.windows_vm_repair_confirm"):
        return None
    if _objects(runner) != found:
        print(t("startmenu.maintenance_unavailable"))
        return 1
    state = read_state() or {}
    complete = bool(state.get("complete"))
    previous = _previous_image()
    absent = found["container"] == ABSENT
    container = {} if absent else _container_resources(runner)
    size, resources = disk_size(found["volume"] is True, container, state)
    if size == UNKNOWN_SIZE:
        # Sin contenedor, reintentar no sirve: la salida es «Instalar».
        print(t("startmenu.windows_vm_size_unknown_absent" if absent
                else "startmenu.windows_vm_size_unknown"))
        return 1
    # La imagen se descarga antes de tocar nada: si falla, todo sigue como estaba.
    if runner(image_exists_argv(), check=False).returncode and (
            code := _create(runner, pull_argv())):
        return code
    # Antes de apartarlo y de «run»: si el proceso muere después, no se puede pedir un disco menor.
    write_state(complete=complete, resources=saved_resources(state) or container, disk_used=True)
    if not absent and (code := _set_aside(runner)):
        return code
    if code := _create(runner, run_argv(language, resources)):
        if not absent:
            _bring_back(runner)
        # Un «run» fallido que no deja contenedor no usó el disco: se anota como estaba.
        elif owned(runner=runner) == ABSENT:
            write_state(complete=complete, disk_used=state.get("disk_used") is True)
        return code
    _fix_root(runner)
    # Si el anterior no se deja borrar, su imagen sigue en uso y no se olvida.
    dropped = _drop_previous(runner)
    # El contenedor ya existe con estos recursos: ahora sí constan.
    write_state(complete=complete, replaced=dropped, resources=resources, disk_used=True)
    if previous and dropped:
        runner(image_rm_argv(previous), check=False)
    if not complete:
        if code := _show_password(runner):
            return code
        write_state(complete=True)
    write_launcher()
    print(t("startmenu.windows_vm_repaired"))
    return 0


def _previous_image(path=None):
    """Imagen de una versión anterior anotada en el estado, o None."""
    state = read_state(path) or {}
    for image in (state.get("previous"), state.get("image")):
        if isinstance(image, str) and image != IMAGE and PINNED_IMAGE.fullmatch(image):
            return image
    return None


def _own_objects(runner):
    """Objetos propios que existen, o None si Podman falla. Los ajenos se ignoran."""
    found = set()
    for kind, name in OBJECTS:
        answer = owned(kind, runner=runner)
        if answer is None:
            print(t("startmenu.windows_vm_podman_failed"))
            return None
        if answer is False:
            print(t("startmenu.windows_vm_foreign", name=name))
        elif answer is True:
            found.add(kind)
    return found


def remove(*, runner=None):
    """Quita la máquina; los datos solo con una segunda confirmación.

    Devuelve None si se cancela. Podman y FreeRDP no se desinstalan.
    """
    runner = runner or subprocess.run
    with _exclusive() as free:
        return _remove(runner) if free else 1


def _remove_launcher():
    # Se comprueba justo antes de borrar: pudo cambiar mientras se preguntaba.
    if path := _own_launcher():
        path.unlink(missing_ok=True)


def _remove_without_podman():
    """Sin Podman se quitan el acceso directo y el certificado.

    El estado se mantiene: el disco puede seguir ahí y su tamaño no se debe olvidar.
    """
    if _own_launcher() and not confirm("startmenu.windows_vm_remove_confirm"):
        return None
    _remove_launcher()
    _remove_icon()
    certificate_path().unlink(missing_ok=True)
    # El disco sigue en el almacén de Podman, que ya no se puede consultar.
    print(t("startmenu.windows_vm_data_kept"))
    task_progress.note(t("startmenu.windows_vm_data_kept"), keep=True)
    return 0


def _container_resources(runner):
    """Los recursos con los que se creó el contenedor, o {} si no se pueden leer."""
    try:
        result = runner([PODMAN, "container", "inspect", NAME], capture_output=True,
                        text=True, timeout=30, check=False)
        if result.returncode:
            return {}
        env = json.loads(result.stdout)[0]["Config"]["Env"]
        values = dict(entry.split("=", 1) for entry in env)
        found = {"ram": int(values["RAM_SIZE"].removesuffix("G")), "cpu": int(values["CPU_CORES"]),
                 "disk": int(values["DISK_SIZE"].removesuffix("G"))}
    except (OSError, subprocess.TimeoutExpired, ValueError, LookupError, TypeError,
            AttributeError, RecursionError):
        return {}
    return saved_resources({"resources": found})


def _remove(runner):
    if not podman_installed():
        return _remove_without_podman()
    if (found := _own_objects(runner)) is None:
        return 1
    launcher = _own_launcher()
    if not found and launcher is None and read_state() is None:
        print(t("startmenu.windows_vm_not_created"))
        return 0
    images = [image for image in (IMAGE, _previous_image())
              if image and not runner(image_exists_argv(image), check=False).returncode]
    if "container" in found or images or launcher:
        if not confirm("startmenu.windows_vm_remove_confirm"):
            return None
        if (found := _own_objects(runner)) is None:
            return 1
        # El estado se mantiene mientras quede algo que quitar. Lo que se sabe del tamaño se anota
        # antes de borrar el contenedor: sin ello se podría pedir un disco menor.
        state = read_state()
        if "container" in found:
            resources = saved_resources(state) or _container_resources(runner)
            write_state(complete=bool((state or {}).get("complete")), resources=resources,
                        disk_used=True)
        elif state is None:
            write_state()
        if "container" in found:
            # El resultado lo decide «rm», que no borra un contenedor en marcha.
            runner(stop_argv(), check=False)
            if code := _step(runner, rm_argv()):
                return code
        # Un resto apartado seguiría usando la imagen y el disco.
        _drop_previous(runner)
        for image in images:
            if runner(image_rm_argv(image), check=False).returncode:
                print(t("startmenu.windows_vm_image_kept"))
        _remove_launcher()
    _remove_icon()
    # Sin él, una máquina nueva no choca con el certificado de la anterior.
    certificate_path().unlink(missing_ok=True)
    print(t("startmenu.windows_vm_packages_kept"))
    return _remove_data(runner)


def _delete_data_accepted():
    """Only an explicit yes deletes the disk: typed in a terminal, or the button of the window."""
    if (task := task_progress.active()) is not None:
        accepted = task_progress.ask(window_prompt("startmenu.windows_vm_data_confirm")) is True
        if not accepted:
            # Keeping the disk does not cancel the task: the machine may already be removed.
            task_progress.update(task, declined=False)
        return accepted
    discard_typed_input()
    answer = input(t("startmenu.windows_vm_data_confirm") + " ").strip().casefold()
    return answer in {"s", "si", "sí", "y", "yes"}


def _remove_data(runner):
    if (found := _own_objects(runner)) is None:
        return 1
    if data := found & {"volume", "secret"}:
        # Borrar el disco no tiene vuelta atrás: solo vale un «sí» explícito.
        if not _delete_data_accepted():
            if read_state() is None:
                write_state()
            print(t("startmenu.windows_vm_data_kept"))
            task_progress.note(t("startmenu.windows_vm_data_kept"), keep=True)
            return 0
        if _own_objects(runner) != found:
            print(t("startmenu.maintenance_unavailable"))
            return 1
        for kind, argv in (("volume", volume_rm_argv()), ("secret", secret_rm_argv())):
            if kind in data and (code := _step(runner, argv)):
                return code
    state_path().unlink(missing_ok=True)
    print(t("startmenu.windows_vm_removed"))
    return 0


def run(action, *, ensure, language, runner=None):
    if action == INSTALL_ACTION:
        return install(ensure=ensure, language=language, runner=runner)
    if action == STOP_ACTION:
        return stop(runner=runner)
    if action == OPEN_ACTION:
        return open_vm(runner=runner)
    if action == REPAIR_ACTION:
        return repair(ensure=ensure, language=language, runner=runner)
    if action == REMOVE_ACTION:
        return remove(runner=runner)
    return 2


def open_terminal(*, execv=os.execv):
    """Orden del acceso directo: abre la VM en un terminal flotante."""
    language = configured_language()
    with using_language(language):
        title = t("startmenu.open_windows_vm")
    # -B y no -I: maintenance.py importa sus módulos vecinos.
    execv(FOOT, [FOOT, "-a", f"swayshell-maintenance-{OPEN_ACTION}", "-T", title,
                 "-o", "locked-title=yes", "--", "/usr/bin/python3", "-B", str(MAINTENANCE),
                 "run-floating", language, OPEN_ACTION, ""])


def main(arguments):
    if arguments != ["open"]:
        return 2
    try:
        open_terminal()
    except OSError:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
