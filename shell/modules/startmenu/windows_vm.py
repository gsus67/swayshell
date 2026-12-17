"""Máquina virtual de Windows con Podman sin root (dockurr/windows).

Este módulo solo construye argv y lee archivos; nada privilegiado. reason() y
read_state() no ejecutan Podman: se llaman desde swayshell.service, donde
NoNewPrivileges impide newuidmap y ProtectSystem=strict deja el almacén de
Podman en solo lectura. Todo se publica en 127.0.0.1 y la contraseña vive en
un secreto de Podman, nunca en un argv ni en el archivo de estado.
"""

from pathlib import Path
import json
import os
import platform
import shutil
import socket
import stat
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from swayshell.config import atomic_json, xdg_dir

PODMAN = "/usr/bin/podman"
# Arch añade el sufijo 3 a los clientes de FreeRDP; Fedora no.
RDP_CLIENTS = ("/usr/bin/sdl-freerdp3", "/usr/bin/xfreerdp3",
               "/usr/bin/sdl-freerdp", "/usr/bin/xfreerdp")
KVM = Path("/dev/kvm")
MEMINFO = Path("/proc/meminfo")

NAME = "swayshell-windows"
VOLUME = "swayshell-windows-data"
SECRET = "swayshell-windows-password"  # noqa: S105 - nombre del secreto de Podman, no una contraseña
LABEL_KEY = "swayshell.component"
LABEL_VALUE = "windows-vm"
LABEL = f"{LABEL_KEY}={LABEL_VALUE}"
ABSENT = ""  # Respuesta de owned() cuando no hay ningún objeto con ese nombre.
# Versión 6.06 fijada por contenido; se actualiza con un cambio revisado.
IMAGE = ("docker.io/dockurr/windows@sha256:"
         "16fd7c39a3e48bb946d29c59dc6015942e5b900a1fa5d7e5552053bfc48ee2ea")
USERNAME = "swayshell"
# Fuera del rango efímero y sin chocar con un servidor RDP local (3389).
WEB_PORT = 18006
RDP_PORT = 13389
PORTS = (WEB_PORT, RDP_PORT)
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
RESOURCES = {"RAM_SIZE": f"{RAM_GIB}G", "CPU_CORES": "2", "DISK_SIZE": "64G"}

GIB = 1024 ** 3
MIN_RAM_GIB = 6  # La memoria de la VM más un margen para el equipo anfitrión.
MIN_DISK_GIB = 40
COMFORT_DISK_GIB = 72
STATE_LIMIT = 65536
# TPKT + petición de conexión X.224 + negociación RDP (TLS o CredSSP).
CONNECTION_REQUEST = bytes.fromhex("030000130ee000000000000100080003000000")
TPKT_VERSION = b"\x03\x00"


def pull_argv():
    return [PODMAN, "pull", IMAGE]


def run_argv(language):
    environment = {**ENVIRONMENT, "LANGUAGE": LANGUAGES.get(language, "English"), **RESOURCES}
    argv = [PODMAN, "run", "--detach", "--name", NAME, "--label", LABEL, "--pull", "never",
            "--device", str(KVM)]
    for publication in PUBLISH:
        argv += ["--publish", publication]
    argv += ["--volume", f"{VOLUME}:/storage", "--secret", f"{SECRET},type=env,target=PASSWORD"]
    for key, value in environment.items():
        argv += ["--env", f"{key}={value}"]
    return argv + ["--stop-timeout", STOP_SECONDS, IMAGE]


def start_argv():
    return [PODMAN, "start", NAME]


def stop_argv():
    return [PODMAN, "stop", "--time", STOP_SECONDS, NAME]


def rm_argv():
    return [PODMAN, "rm", NAME]


def volume_create_argv():
    return [PODMAN, "volume", "create", "--label", LABEL, VOLUME]


def volume_rm_argv():
    return [PODMAN, "volume", "rm", VOLUME]


def secret_create_argv():
    """La contraseña se entrega por la entrada estándar («-»)."""
    return [PODMAN, "secret", "create", "--label", LABEL, SECRET, "-"]


def secret_rm_argv():
    return [PODMAN, "secret", "rm", SECRET]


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


def preflight(*, meminfo=MEMINFO, storage=None, ports=PORTS):
    """Devuelve (bloqueos, avisos) como listas de (clave i18n, parámetros)."""
    blockers, warnings = [], []
    memory = memory_gib(meminfo)
    total, available = memory.get("MemTotal"), memory.get("MemAvailable")
    if total is not None and total < MIN_RAM_GIB:
        blockers.append(("startmenu.windows_vm_ram_low", {"total": int(total), "needed": MIN_RAM_GIB}))
    elif available is not None and available < RAM_GIB:
        warnings.append(("startmenu.windows_vm_ram_tight",
                         {"available": int(available), "needed": RAM_GIB}))
    folder = Path(storage or storage_path())
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        free = shutil.disk_usage(folder).free / GIB
    except OSError:
        free = None
    if free is not None and free < MIN_DISK_GIB:
        blockers.append(("startmenu.windows_vm_disk_low", {"free": int(free), "needed": MIN_DISK_GIB}))
    elif free is not None and free < COMFORT_DISK_GIB:
        warnings.append(("startmenu.windows_vm_disk_tight",
                         {"free": int(free), "needed": COMFORT_DISK_GIB}))
    blockers += [("startmenu.windows_vm_port_busy", {"port": port}) for port in ports if port_busy(port)]
    return blockers, warnings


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


def write_state(path=None):
    # atomic_json crea el temporal con modo 0600 y reemplaza de forma atómica.
    atomic_json(path or state_path(), {"version": 1, "image": IMAGE})


def owned(kind="container", *, runner=None):
    """¿Es nuestro el contenedor, volumen o secreto?

    ABSENT si no existe; None si Podman falla o agota el tiempo. Un objeto
    homónimo sin la etiqueta propia devuelve False y no se debe tocar.
    """
    name, section = {"container": (NAME, "Config"), "volume": (VOLUME, None),
                     "secret": (SECRET, "Spec")}[kind]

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
