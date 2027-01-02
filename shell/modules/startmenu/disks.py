"""Listar discos y gestionar «montar al iniciar» por partición en /etc/fstab.

La zona delicada es /etc/fstab: una línea mala impide arrancar. Por eso las
líneas se marcan con «# swayshell:<uuid>», solo se quitan las marcadas, cada
cambio guarda la copia /etc/fstab.swayshell.bak, la escritura se reemplaza de
forma atómica y findmnt --verify valida el archivo; si falla se restaura la
copia. Los pasos privilegiados son binarios del sistema con argumentos
validados, ejecutados con sudo desde el terminal flotante, nunca desde el
servicio. La reparación de iconos (etiqueta SELinux de un /mnt/<nombre>) sigue
la misma regla.
"""

import contextlib
import json
import os
import re
import shlex
import signal
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from swayshell import ownership, selinux_preflight
from swayshell import selinux as se
from swayshell.config import xdg_dir
from swayshell.i18n import confirm, discard_typed_input, t

LSBLK = "/usr/bin/lsblk"
FINDMNT = "/usr/bin/findmnt"
SUDO = "/usr/bin/sudo"
CP = "/usr/bin/cp"
INSTALL = "/usr/bin/install"
PYTHON = "/usr/bin/python3"
MKDIR = "/usr/bin/mkdir"
RMDIR = "/usr/bin/rmdir"
RM = "/usr/bin/rm"
MOUNT = "/usr/bin/mount"
NOTIFY = "/usr/bin/notify-send"
# Del paquete ntfs-3g: la comprobación sin montar y el ayudante que usa «mount -t ntfs».
NTFS_PROBE = "/usr/bin/ntfs-3g.probe"
NTFS_HELPER = "/usr/sbin/mount.ntfs"
SYSTEMCTL = "/usr/bin/systemctl"
SYSTEMD_ESCAPE = "/usr/bin/systemd-escape"
SEMANAGE = "/usr/sbin/semanage"
RESTORECON = "/usr/sbin/restorecon"
SELINUX_ENFORCE = Path("/sys/fs/selinux/enforce")
MOUNTS = Path("/proc/self/mounts")
# Etiqueta con la que Thunar y tumbler pueden leer iconos de .exe y miniaturas.
USER_TYPE = "user_home_t"
# Final de una regla fcontext que abarca una carpeta y todo su contenido.
TREE = "(/.*)?"
REGEX_META = ".^$*+?{}[]|()\\"
LSBLK_FIELDS = "NAME,UUID,FSTYPE,LABEL,MOUNTPOINT,SIZE,TYPE,RM,PARTTYPE"
# Tipo de la partición de recuperación de Windows (GPT y MBR): nunca se monta.
RECOVERY_PARTTYPES = frozenset({"de94bba4-06d1-4d40-a16a-bfd50179d6ac", "0x27"})
# Donde udev publica los discos presentes, y la carpeta de cada clase de fuente de fstab.
DEV_DISK = Path("/dev/disk")
SOURCE_TAGS = {"UUID": "by-uuid", "LABEL": "by-label", "PARTUUID": "by-partuuid", "PARTLABEL": "by-partlabel"}

FSTAB = Path("/etc/fstab")
BACKUP = Path("/etc/fstab.swayshell.bak")
STAGED = Path("/etc/fstab.swayshell.new")
MOUNT_ROOT = Path("/mnt")
ROOT_UIDS = frozenset({0})
# Únicas carpetas reales admitidas cuando MOUNT_ROOT es un enlace.
LINKED_ROOTS = frozenset({"/var/mnt"})
# Códigos de rechazo de «montar al iniciar» con aviso propio.
MNT_LINK = 6
POINT_BUSY = 7
MNT_MISSING = 8
POINT_UNREADABLE = 9
# /etc/fstab cambió tras leerlo para preparar el cambio: se aborta sin tocarlo.
FSTAB_CHANGED = 10
# fstab sin tocar, pero quedó el archivo preparado o el punto creado: hay que retirarlos a mano.
CLEANUP_FAILED = 11
# Ambas cosas a la vez: fstab cambió (no se tocó) y además no se pudo retirar lo temporal.
FSTAB_CHANGED_CLEANUP_FAILED = 12
# NTFS: nada se ha tocado todavía cuando se devuelve cualquiera de estos.
NTFS_HIBERNATED = 13
NTFS_UNCLEAN = 14
NTFS_MOUNTED = 15
NTFS_UNCHECKED = 16
NTFS_NO_DRIVER = 17
# Códigos de salida de ntfs-3g.probe; cualquier otro fallo es NTFS_UNCHECKED.
NTFS_PROBE_CODES = {14: NTFS_HIBERNATED, 15: NTFS_UNCLEAN, 16: NTFS_MOUNTED}
MARKER = "# swayshell:"
# Sin esta opción gvfs oculta el montaje fstab y no aparece en el gestor de archivos.
GVFS_SHOW = "x-gvfs-show"
MARKED = re.compile(r"#\s*swayshell:(\S+)")
UUID = re.compile(
    r"(?:[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"
    r"|[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}|[0-9A-Fa-f]{12}|[0-9A-Fa-f]{16}|[0-9A-Fa-f]{32})"
)
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
DROP = re.compile(r"[^A-Za-z0-9_-]+")
HEX = re.compile(r"[^0-9A-Fa-f]")
MAX_ID = 2**31 - 1
# lsblk llama «ntfs» a un disco NTFS.
FSTYPES = frozenset({"ntfs", "ntfs3", "exfat", "vfat", "ext4", "btrfs", "xfs"})
MEDIA_FSTYPES = frozenset({"ntfs", "ntfs3", "exfat", "vfat"})
SYSTEM_FSTYPES = frozenset({"swap"})
SYSTEM_MOUNTPOINTS = frozenset({
    "/", "/boot", "/boot/efi", "/efi", "/home", "/root", "/opt", "/srv", "/usr", "/var",
})
SYSTEM_PREFIXES = ("/boot/", "/home/", "/usr/", "/var/")

MOUNT_AT_BOOT = "mount-at-boot"
REMOVE_AT_BOOT = "unmount-at-boot"
ACTIONS = frozenset({MOUNT_AT_BOOT, REMOVE_AT_BOOT})
ACTIONS_LABELS = {
    MOUNT_AT_BOOT: "startmenu.disks_enable",
    REMOVE_AT_BOOT: "startmenu.disks_disable",
}
# Fuera de ACTIONS: no toca /etc/fstab y su valor es un punto de montaje, no un UUID.
REPAIR_ICONS = "repair-icons"


def valid_uuid(value):
    return isinstance(value, str) and bool(UUID.fullmatch(value))


def valid_fstype(value):
    return value in FSTYPES


def valid_id(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return 0 <= value <= MAX_ID
    return isinstance(value, str) and value.isdigit() and len(value) <= 10 and int(value) <= MAX_ID


def valid_name(value):
    return isinstance(value, str) and bool(NAME.fullmatch(value))


def mount_name(label, uuid):
    """Etiqueta saneada ([A-Za-z0-9_-]) o nombre derivado del UUID."""
    name = DROP.sub("", str(label or ""))[:64]
    if name:
        return name
    short = HEX.sub("", str(uuid)).lower()[:8]
    return "disk-" + (short or "unknown")


def mount_options(fstype, uid, gid):
    options = f"nofail,x-systemd.device-timeout=5,{GVFS_SHOW}"
    if fstype in MEDIA_FSTYPES:
        options += f",uid={uid},gid={gid}"
    # norecover: ntfs-3g no borra el registro pendiente de Windows; el kernel no admite la opción.
    # windows_names: no deja crear nombres que Windows no admite.
    return f"{options},umask=022,nosuid,nodev,norecover,windows_names" if fstype == "ntfs" else options


def ntfs_ready():
    return all(os.access(path, os.X_OK) for path in (NTFS_PROBE, NTFS_HELPER))


def fstab_line(uuid, mountpoint, fstype, uid, gid):
    return f"UUID={uuid} {mountpoint} {fstype} {mount_options(fstype, uid, gid)} 0 0 {MARKER}{uuid}"


def marker_uuid(line):
    match = MARKED.search(line)
    return match.group(1) if match else ""


def lacks_gvfs_show(line):
    fields = line.strip().split()
    return len(fields) >= 4 and not fields[0].startswith("#") and GVFS_SHOW not in fields[3].split(",")


def with_gvfs_show(line):
    """Añade x-gvfs-show a las opciones de una línea marcada escrita antes."""
    if not lacks_gvfs_show(line):
        return line
    fields = line.strip().split()
    fields[3] += "," + GVFS_SHOW
    return " ".join(fields) + ("\n" if line.endswith("\n") else "")


def repair_uuids(text):
    """UUID marcados cuya línea no lleva x-gvfs-show (escritas por versiones anteriores)."""
    return {uuid for uuid in (marker_uuid(line) for line in text.splitlines()
                              if marker_uuid(line) and lacks_gvfs_show(line)) if valid_uuid(uuid)}


def marked_uuids(text):
    return {uuid for uuid in (marker_uuid(line) for line in text.splitlines()) if valid_uuid(uuid)}


def strip_marked(text, uuid):
    """Quita solo las líneas marcadas con ese UUID y devuelve las quitadas."""
    kept, removed = [], []
    for line in text.splitlines(keepends=True):
        (removed if marker_uuid(line) == uuid else kept).append(line)
    return "".join(kept), [line.rstrip("\n") for line in removed]


def entry_fields(text):
    for line in text.splitlines():
        fields = line.strip().split()
        if fields and not fields[0].startswith("#"):
            yield fields


def referenced_uuids(text):
    return {fields[0][len("UUID="):] for fields in entry_fields(text) if len(fields) >= 2
            and fields[0].startswith("UUID=") and valid_uuid(fields[0][len("UUID="):])}


def used_mountpoints(text):
    # «/mnt/x/», «//mnt/x» y «/mnt/./x» nombran el mismo punto que «/mnt/x».
    return {os.path.normpath("/" + fields[1].lstrip("/")) for fields in entry_fields(text)
            if len(fields) >= 2 and fields[1].startswith("/")}


def fstab_unescape(value):
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), value)


def source_present(source):
    """False solo si la fuente de una línea de fstab nombra un dispositivo que ahora no está."""
    tag, separator, value = source.partition("=")
    if separator and tag in SOURCE_TAGS:
        # udev escribe como \xNN los caracteres que no admite en un nombre.
        name = "".join(char if char.isalnum() or char in "#+-.:=@_" or ord(char) > 127 else f"\\x{ord(char):02x}"
                       for char in fstab_unescape(value).strip("\"'"))
        return (DEV_DISK / SOURCE_TAGS[tag] / name).exists()
    return not source.startswith("/dev/") or os.path.exists(fstab_unescape(source))


def unplugged(fields):
    """Línea bien formada que el arranque no exige (nofail o noauto) y cuyo disco está desenchufado."""
    return (len(fields) >= 4 and not fields[0].startswith("#")
            and (fields[1] == "none" or fields[1].startswith("/"))
            and bool({"nofail", "noauto"} & set(fields[3].split(",")))
            and all(field.isdigit() or field.startswith("#") for field in fields[4:6])
            and not source_present(fields[0]))


def absent_sources(text):
    return {fields[0] for fields in entry_fields(text) if unplugged(fields)}


def linked_root(mount_root=MOUNT_ROOT, *, display=False):
    """Carpeta real de mount_root cuando esa base fija es un enlace de root (/mnt -> var/mnt).

    None si no es un enlace o no es de fiar: solo se admite un salto hacia una carpeta de
    LINKED_ROOTS que, como las que la contienen, sea de root y nadie más pueda cambiar.
    Con display (solo para mostrar, Abrir y Desmontar) vale también el UID con el que se ve
    a root dentro del servicio (swayshell.ownership).
    """
    owners = ROOT_UIDS | (ownership.hidden_root_uids() if display else frozenset())
    try:
        link = os.lstat(mount_root)
        if not stat.S_ISLNK(link.st_mode) or link.st_uid not in owners:
            return None
        real = Path(os.path.realpath(mount_root))
        target = os.path.normpath(mount_root.parent / os.readlink(mount_root))
        if str(real) not in LINKED_ROOTS or target != str(real):
            return None
        chain = [os.lstat(folder) for folder in (real, *real.parents)]
    except OSError:
        return None
    return real if trusted_folders(chain, owners, first=1) else None


def trusted_folders(chain, owners, *, first=0):
    """Si todas las carpetas (lstat) son de un dueño de owners y nadie más puede cambiarlas.

    Solo las de índice menor que first (la carpeta final, no una que la contiene) no admiten «sticky».
    """
    for depth, folder in enumerate(chain):
        # En una carpeta superior con «sticky», como /tmp, nadie puede renombrar lo ajeno.
        sticky = depth >= first and folder.st_mode & stat.S_ISVTX
        if (not stat.S_ISDIR(folder.st_mode) or folder.st_uid not in owners
                or (folder.st_mode & 0o022 and not sticky)):
            return False
    return True


def missing_target(mount_root, *, display=False):
    """Carpeta admitida a la que apunta el enlace de root mount_root y que no existe; None si no es el caso.

    Solo si las carpetas que la contendrían (/var y las de arriba) son de root y nadie más puede
    cambiarlas, como exige linked_root: si no, crearla no haría admisible el enlace.
    Con display vale también el UID con el que se ve a root dentro del servicio (solo para mostrar).
    """
    owners = ROOT_UIDS | (ownership.hidden_root_uids() if display else frozenset())
    try:
        if os.lstat(mount_root).st_uid not in owners:
            return None
        target = os.path.normpath(mount_root.parent / os.readlink(mount_root))
        if target not in LINKED_ROOTS or os.path.lexists(target):
            return None
        parent = Path(target).parent
        chain = [os.lstat(folder) for folder in (parent, *parent.parents)]
    except OSError:
        return None
    return target if trusted_folders(chain, owners) else None


def rejected_bases(mount_root, real_root):
    """Carpetas cuyo contenido llega por mount_root cuando es un enlace que no se admite; None si no.

    Solo cuenta la carpeta real de LINKED_ROOTS a la que lleva (/mnt -> /var/mnt con una ruta que
    otros pueden modificar): lo montado ahí lo puso el usuario. Con cualquier otro destino
    (/mnt -> /var, /home...) no se sabe qué hay detrás: se queda vacío y los montajes de esas
    rutas siguen siendo del sistema.
    """
    if real_root or not mount_root.is_symlink():
        return None
    real = os.path.realpath(mount_root)
    return (real,) if real in LINKED_ROOTS else ()


def is_system(row, mount_root=MOUNT_ROOT, *, display=False, bases=None):
    """bases: carpetas cuyo contenido no es del sistema; si faltan, la real de un mount_root enlazado."""
    point = str(row.get("mountpoint") or "")
    if str(row.get("parttype") or "").lower() in RECOVERY_PARTTYPES:
        return True
    if row.get("fstype") in SYSTEM_FSTYPES or point in SYSTEM_MOUNTPOINTS:
        return True
    if bases is None:
        real_root = linked_root(mount_root, display=display)
        bases = (str(real_root),) if real_root else ()
    # Con /mnt enlazado, lsblk informa la ruta real (/var/mnt o /var/mnt/<nombre>): no es del sistema.
    if any(point == base or point.startswith(f"{base}/") for base in bases):
        return False
    return point.startswith(SYSTEM_PREFIXES)


def parse_lsblk(payload):
    """Aplana el árbol de lsblk: particiones y discos que ya tienen sistema de archivos."""
    data = json.loads(payload) if isinstance(payload, (str, bytes)) else payload
    rows = []

    def visit(nodes):
        for node in nodes or []:
            children = node.get("children") or []
            kind = str(node.get("type") or "")
            fstype = str(node.get("fstype") or "")
            if kind == "part" or (kind == "disk" and not children and fstype):
                rows.append({
                    "name": str(node.get("name") or ""),
                    "uuid": str(node.get("uuid") or ""),
                    "fstype": fstype,
                    "label": str(node.get("label") or ""),
                    "mountpoint": str(node.get("mountpoint") or ""),
                    "size": str(node.get("size") or ""),
                    "type": kind,
                    "rm": node.get("rm") in (True, 1, "1", "true"),
                    **({"parttype": str(node["parttype"])} if node.get("parttype") else {}),
                })
            visit(children)

    visit(data.get("blockdevices") if isinstance(data, dict) else None)
    return rows


def partitions(runner=None):
    runner = runner or subprocess.run
    try:
        result = runner([LSBLK, "-J", "-o", LSBLK_FIELDS], check=False, stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    if getattr(result, "returncode", 1):
        return []
    try:
        return parse_lsblk(result.stdout)
    except (AttributeError, TypeError, ValueError):
        return []


def entries(*, rows=None, fstab=FSTAB, runner=None, mount_root=MOUNT_ROOT):
    """Filas del menú con el estado de cada partición para «montar al iniciar»."""
    listing = partitions(runner) if rows is None else rows
    text = read_fstab(fstab) or ""
    marked, referenced, repair = marked_uuids(text), referenced_uuids(text), repair_uuids(text)
    real_root = linked_root(mount_root, display=True)
    behind = rejected_bases(mount_root, real_root)
    # Enlace admitido a una carpeta que no existe: nada puede estar montado detrás y el motivo es esa carpeta.
    absent = missing_target(mount_root, display=True) if behind is not None else None
    # Una sola vez por lista: is_system no vuelve a mirar /mnt por cada fila.
    bases = behind if behind is not None else ((str(real_root),) if real_root else ())
    menu = []
    for row in listing:
        uuid = row.get("uuid") or ""
        enabled = valid_uuid(uuid) and uuid in marked
        system = is_system(row, mount_root, display=True, bases=bases)
        # Solo parece del sistema por estar tras un enlace no admitido: el motivo es el enlace
        # (también para Abrir y Desmontar, que no funcionan por ese enlace).
        mnt_link = behind is not None and not system and is_system(row, mount_root, bases=())
        # Con un enlace no admitido «montar al iniciar» no escribe nada para ningún disco, esté
        # montado o no; solo la línea propia ya escrita se puede seguir quitando o corrigiendo.
        boot_link = behind is not None and not system and not enabled
        entry = {**row, "system": system, "mnt_link": mnt_link, "boot_link": boot_link,
                 "mnt_missing": boot_link and absent is not None,
                 "enabled": enabled, "repair": enabled and uuid in repair,
                 "actionable": bool(
            enabled or (valid_uuid(uuid) and not system and not boot_link
                        and valid_fstype(row.get("fstype")) and uuid not in referenced))}
        entry["status"] = status_key(entry)
        if entry["status"] == "startmenu.disks_mnt_absent":
            # La carpeta que falta sale del enlace (LINKED_ROOTS), no está escrita en el texto traducido.
            entry["status_args"] = {"name": absent}
        icons = icons_state(row.get("mountpoint"), mount_root=mount_root, display=True, root=real_root)
        if icons is not None:
            entry["icons"] = icons
        menu.append(entry)
    return menu


def status_key(row):
    if row.get("repair"):
        return "startmenu.disks_hidden_in_files"
    if row.get("enabled"):
        return "startmenu.disks_at_boot"
    if row.get("system"):
        return "startmenu.disks_system_partition"
    if not valid_uuid(row.get("uuid") or ""):
        return "startmenu.disks_no_uuid"
    if not valid_fstype(row.get("fstype")):
        return "startmenu.disks_unsupported"
    if row.get("mnt_missing"):
        return "startmenu.disks_mnt_absent"
    if row.get("mnt_link") or row.get("boot_link"):
        return "startmenu.disks_mnt_link"
    # Nothing else rules it out, so /etc/fstab already has a line that is not ours.
    if not row.get("actionable", True):
        return "startmenu.disks_in_fstab"
    return "startmenu.disks_available"


def read_fstab(path):
    try:
        # Sin traducir saltos de línea: debe coincidir byte a byte con lo que compara REPLACE_SCRIPT.
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        return None


def backup_step(fstab, backup):
    return ([SUDO, "--", CP, "--", str(fstab), str(backup)], None)


def stage_step(staged, text):
    return ([SUDO, "--", INSTALL, "-m", "0644", "--", "/dev/stdin", str(staged)], text.encode())


# Un único comando ya elevado, en Python aislado (-I) y sin shell: compara fstab con el texto que se
# leyó al preparar el cambio (llega por la entrada estándar, sin archivo que el usuario pueda tocar) y,
# solo si coincide, lo sustituye con un renombrado atómico (el archivo preparado está en /etc, junto a
# fstab). Las rutas son argumentos: nada se interpola en el texto del programa. Si difiere sale con
# FSTAB_CHANGED sin tocar nada; cualquier otro fallo (lectura, renombrado) sale con 1.
REPLACE_SCRIPT = (
    "import os, sys\n"
    "fstab, staged = sys.argv[1:3]\n"
    "with open(fstab, 'rb') as handle:\n"
    "    current = handle.read()\n"
    "if current != sys.stdin.buffer.read():\n"
    f"    sys.exit({FSTAB_CHANGED})\n"
    # El contenido llega al disco antes que el nombre, y el nombre antes de dar el cambio por hecho.
    "with open(staged, 'rb') as handle:\n"
    "    os.fsync(handle.fileno())\n"
    "os.replace(staged, fstab)\n"
    "folder = os.open(os.path.dirname(fstab), os.O_RDONLY)\n"
    "try:\n"
    "    os.fsync(folder)\n"
    "finally:\n"
    "    os.close(folder)\n")

# Restaura la copia sin truncar fstab: temporal en su misma carpeta, con sus permisos y su etiqueta de
# SELinux, fsync y renombrado atómico.
RESTORE_SCRIPT = (
    "import os, sys, tempfile\n"
    "backup, fstab = sys.argv[1:3]\n"
    "with open(backup, 'rb') as handle:\n"
    "    previous = handle.read()\n"
    "fd, staged = tempfile.mkstemp(prefix='fstab.swayshell.', dir=os.path.dirname(fstab))\n"
    "try:\n"
    "    with os.fdopen(fd, 'wb') as handle:\n"
    "        handle.write(previous)\n"
    "        handle.flush()\n"
    "        os.fchmod(fd, 0o644)\n"
    "        try:\n"
    "            os.setxattr(fd, 'security.selinux', os.getxattr(fstab, 'security.selinux'))\n"
    "        except OSError:\n"
    "            pass\n"
    "        os.fsync(fd)\n"
    "    os.replace(staged, fstab)\n"
    "except BaseException:\n"
    "    os.unlink(staged)\n"
    "    raise\n"
    "folder = os.open(os.path.dirname(fstab), os.O_RDONLY)\n"
    "try:\n"
    "    os.fsync(folder)\n"
    "finally:\n"
    "    os.close(folder)\n")


def replace_step(staged, fstab, original):
    return ([SUDO, "--", PYTHON, "-I", "-c", REPLACE_SCRIPT, str(fstab), str(staged)],
            original.encode())


def restore_step(backup, fstab):
    return [SUDO, "--", PYTHON, "-I", "-c", RESTORE_SCRIPT, str(backup), str(fstab)]


def verify_step(fstab):
    return [FINDMNT, "--verify", "--tab-file", str(fstab)]


def mount_unit(point, runner):
    """Nombre de la unidad .mount que systemd genera desde fstab para point; None si no se obtiene."""
    try:
        result = runner([SYSTEMD_ESCAPE, "--path", "--suffix=mount", point],
                        check=False, capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        return None
    name = result.stdout.strip() if succeeded(result) else ""
    return name if name.endswith(".mount") else None


def build_enable(uuid, uid, gid, *, rows=None, fstab=FSTAB, backup=BACKUP, staged=STAGED,
                 mount_root=MOUNT_ROOT, runner=None):
    """Prepara los pasos de activación. Devuelve (código, plan); código None si es ejecutable.

    Con POINT_BUSY, POINT_UNREADABLE o MNT_MISSING el plan solo lleva «name», la carpeta que no se
    puede usar (en MNT_MISSING, la carpeta real a la que apunta el enlace y que no existe).
    Si mount_root es el enlace admitido, fstab, mkdir y mount usan la ruta real (/var/mnt/<nombre>):
    «findmnt --verify» avisa de que una ruta que pasa por un enlace no es canónica.
    """
    if not (valid_uuid(uuid) and valid_id(uid) and valid_id(gid)):
        return 2, None
    listing = partitions(runner) if rows is None else rows
    row = next((entry for entry in listing if entry.get("uuid") == uuid), None)
    if row is None or not valid_fstype(row.get("fstype")):
        return 2, None
    real_root = linked_root(mount_root)
    # Tras un enlace que no se admite, lo montado detrás parece del sistema: el motivo es el enlace.
    behind = rejected_bases(mount_root, real_root)
    # Antes de leer fstab: una partición del sistema se rechaza igual con fstab ilegible.
    if is_system(row, mount_root, bases=behind):
        return 2, None
    text = read_fstab(fstab)
    if text is None:
        return 1, None
    # La línea propia se puede corregir aunque el enlace no se admita.
    if uuid in marked_uuids(text):
        return build_repair(uuid, text, fstab=fstab, backup=backup, staged=staged)
    # A través de un enlace que no se admite no se crea ni se escribe nada.
    if behind is not None:
        missing = missing_target(mount_root)
        return (MNT_MISSING, {"name": missing}) if missing else (MNT_LINK, None)
    if uuid in referenced_uuids(text):
        return 2, None
    ntfs = row["fstype"] == "ntfs"
    if ntfs and not ntfs_ready():
        return NTFS_NO_DRIVER, None
    # Montado no se puede comprobar.
    if ntfs and row.get("mountpoint"):
        return NTFS_MOUNTED, None
    name = mount_name(row.get("label", ""), uuid)
    if not valid_name(name):
        return 2, None
    # Con un enlace admitido se usa la ruta real; fstab puede nombrar el mismo punto por cualquiera.
    point = (real_root or mount_root) / name
    taken = {str(point), str(mount_root / name)}
    if point.parent != (real_root or mount_root) or taken & used_mountpoints(text):
        return 2, None
    # Solo «no existe» autoriza crearla: cualquier otro fallo del stat no dice nada de la carpeta.
    try:
        info = point.lstat()
    except FileNotFoundError:
        info, created = None, True
    except OSError:
        return POINT_UNREADABLE, {"name": str(point)}
    else:
        created = False
    if info is not None and stat.S_ISLNK(info.st_mode):
        return 2, None
    try:
        busy = not created and (not stat.S_ISDIR(info.st_mode) or any(point.iterdir()))
    except OSError:
        # Sin poder listarla no se puede dar por vacía ni por ocupada.
        return POINT_UNREADABLE, {"name": str(point)}
    if busy:
        return POINT_BUSY, {"name": str(point)}
    mount, reload = [SUDO, "--", MOUNT, "--", str(point)], None
    if ntfs:
        # Lo monta systemd: desde la terminal, el proceso de ntfs-3g podría morir al cerrarla.
        unit = mount_unit(str(point), runner or subprocess.run)
        if unit is None:
            return 1, None
        mount, reload = [SUDO, "--", SYSTEMCTL, "start", unit], [SUDO, "--", SYSTEMCTL, "daemon-reload"]
    line = fstab_line(uuid, str(point), row["fstype"], int(uid), int(gid))
    updated = text if not text or text.endswith("\n") else text + "\n"
    create = [([SUDO, "--", MKDIR, "-m", "0755", "--", str(point)], None)] if created else []
    # Comprueba, sin montar, que Windows no dejó el disco hibernado o sin cerrar. uuid ya está validado.
    probe = [SUDO, "--", NTFS_PROBE, "--readwrite", f"/dev/disk/by-uuid/{uuid}"] if ntfs else None
    return None, {
        "probe": probe,
        "commands": [backup_step(fstab, backup), stage_step(staged, updated + line + "\n"),
                     *create, (verify_step(staged), None), replace_step(staged, fstab, text)],
        "verify": verify_step(fstab),
        "reload": reload,
        "mount": mount,
        "restore": restore_step(backup, fstab),
        "cleanup": [SUDO, "--", RM, "-f", "--", str(staged)],
        "unmountpoint": [SUDO, "--", RMDIR, "--", str(point)],
        "created": created,
        "name": str(point),
        "media": row["fstype"] in MEDIA_FSTYPES,
        "backup": backup,
        "fstab": fstab,
        "staged": staged,
    }


def build_repair(uuid, text, *, fstab=FSTAB, backup=BACKUP, staged=STAGED):
    """Reescribe con x-gvfs-show las líneas ya marcadas de ese UUID; 3 si no falta nada."""
    if uuid not in repair_uuids(text):
        return 3, None
    lines = text.splitlines(keepends=True)
    updated = "".join(with_gvfs_show(line) if marker_uuid(line) == uuid else line for line in lines)
    fields = next(line.split() for line in lines if marker_uuid(line) == uuid)
    name = fields[1] if len(fields) >= 2 and fields[1].startswith("/") else uuid
    return None, {
        "commands": [backup_step(fstab, backup), stage_step(staged, updated),
                     (verify_step(staged), None), replace_step(staged, fstab, text)],
        "verify": verify_step(fstab),
        "mount": None,
        "restore": restore_step(backup, fstab),
        "cleanup": [SUDO, "--", RM, "-f", "--", str(staged)],
        "unmountpoint": None,
        "created": False,
        "name": name,
        "media": True,
        "repair": True,
        "backup": backup,
        "fstab": fstab,
        "staged": staged,
    }


def build_disable(uuid, *, fstab=FSTAB, backup=BACKUP, staged=STAGED):
    """Prepara los pasos de desactivación; solo se quitan líneas marcadas."""
    if not valid_uuid(uuid):
        return 2, None
    text = read_fstab(fstab)
    if text is None:
        return 1, None
    if uuid not in marked_uuids(text):
        return 3, None
    updated, removed = strip_marked(text, uuid)
    name = uuid
    if removed:
        fields = removed[0].strip().split()
        if len(fields) >= 2 and fields[1].startswith("/"):
            name = fields[1]
    return None, {
        "commands": [backup_step(fstab, backup), stage_step(staged, updated),
                     (verify_step(staged), None), replace_step(staged, fstab, text)],
        "verify": verify_step(fstab),
        "reload": [SUDO, "--", SYSTEMCTL, "daemon-reload"],
        "mount": None,
        "restore": restore_step(backup, fstab),
        "cleanup": [SUDO, "--", RM, "-f", "--", str(staged)],
        "unmountpoint": None,
        "created": False,
        "name": name,
        "media": True,
        "backup": backup,
        "fstab": fstab,
        "staged": staged,
    }


def succeeded(result):
    return result is not None and getattr(result, "returncode", 1) == 0


def run_step(runner, args, data=None):
    try:
        return runner(args, check=False, **({"input": data} if data is not None else {}))
    except (OSError, subprocess.SubprocessError):
        return None


def run_verify(runner, args, absent):
    """«findmnt --verify» sin las líneas de discos desenchufados, que daría por errores.

    Solo quedan fuera las líneas cuya fuente está en absent (las del fstab que había, no la nueva).
    """
    text = read_fstab(Path(args[-1])) if absent else None
    lines = (text or "").splitlines(keepends=True)
    kept = [line for line in lines if not (unplugged(line.split()) and line.split()[0] in absent)]
    if len(kept) == len(lines):
        return run_step(runner, args)
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", prefix="swayshell-fstab-") as copy:
            copy.write("".join(kept))
            copy.flush()
            return run_step(runner, [*args[:-1], copy.name])
    except OSError:
        return None


@contextlib.contextmanager
def signals_to(handler):
    """Ctrl+C, terminal cerrado y orden de cierre van a handler mientras dura el bloque."""
    previous = {}
    try:
        for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            previous[number] = signal.signal(number, handler)
    except ValueError:  # fuera del hilo principal no se pueden instalar manejadores
        pass
    try:
        yield
    finally:
        for number, old in previous.items():
            signal.signal(number, signal.SIG_DFL if old is None else old)


# El proceso de root de RootSession. Ignora las señales (las órdenes que lanza lo heredan) y solo
# ejecuta pasos de la lista que llega en la primera línea: después, cada línea es un índice.
ROOT_SESSION_SCRIPT = (
    "import json, signal, subprocess, sys\n"
    "for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):\n"
    "    signal.signal(number, signal.SIG_IGN)\n"
    "steps = json.loads(sys.stdin.readline())\n"
    "for line in iter(sys.stdin.readline, ''):\n"
    "    argv, data = steps[int(line)]\n"
    "    feed = {'stdin': subprocess.DEVNULL} if data is None else {'input': data.encode('latin-1')}\n"
    "    try:\n"
    "        code = subprocess.run(argv, stdout=2, check=False, **feed).returncode\n"
    "    except OSError:\n"
    "        code = 127\n"
    "    print(code, flush=True)\n")


class RootSession:
    """Un solo proceso de root para todos los pasos elevados del plan; se llama como subprocess.run.

    Al cerrar la terminal se pierde la credencial de sudo y uno nuevo para deshacer fallaría: este
    nace con el primer paso, con la terminal viva, y dura hasta el final.
    """

    def __init__(self, plan, elevate=(SUDO, "--")):
        commands = [(plan.get("probe"), None), *plan["commands"]]
        commands += [(plan.get(name), None)
                     for name in ("reload", "mount", "restore", "cleanup", "unmountpoint")]
        self.steps = [self._step(args, data) for args, data in commands if args]
        self.elevate = elevate
        self.process = None

    @staticmethod
    def _step(args, data):
        return [list(args[2:]), None if data is None else data.decode("latin-1")]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.process:
            with contextlib.suppress(OSError):
                self.process.stdin.close()
            self.process.stdout.close()
            self.process.wait()

    def __call__(self, args, check=False, input=None):
        if list(args[:2]) != [SUDO, "--"]:
            return subprocess.run(args, check=check, input=input)  # noqa: S603 - argument list from this module's plan, not elevated here, no shell
        number = self.steps.index(self._step(args, input))
        if self.process is None:
            self.process = subprocess.Popen([*self.elevate, PYTHON, "-I", "-c", ROOT_SESSION_SCRIPT],  # noqa: S603 - fixed sudo (default elevate), interpreter and script, no shell
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            self._send(self.steps)
        self._send(number)
        reply = self.process.stdout.readline()
        if not reply:
            raise OSError("root session ended")
        return SimpleNamespace(returncode=int(reply))

    def _send(self, value):
        self.process.stdin.write(json.dumps(value).encode() + b"\n")
        self.process.stdin.flush()


def apply(plan, runner):
    """Ejecuta el plan sin que una interrupción lo deje a medias.

    La señal solo se anota: el paso en curso termina, no se empieza otro y se deshace lo hecho. Se
    propaga como KeyboardInterrupt si no queda nada que avisar. Si no se confirma la restauración,
    avisa además con una notificación: la terminal puede estar ya cerrada.
    """
    received = []
    with signals_to(lambda *_: received.append(True)):
        code = apply_steps(plan, runner, received)
        if code == 4:
            notice = t("startmenu.disks_restore_failed_notice", fstab=plan["fstab"], backup=plan["backup"])
            run_step(runner, [NOTIFY, "--", "swayshell", notice.replace("\\", "\\\\")])
    if received and code in (1, 5, NTFS_UNCHECKED):
        raise KeyboardInterrupt
    return code


def apply_steps(plan, runner, received):
    """Ejecuta los pasos. Antes de reemplazar fstab no hay nada que restaurar; después, sí.

    El paso de reemplazo (REPLACE_SCRIPT) compara /etc/fstab con el texto con el que se preparó
    el cambio y lo sustituye en el mismo comando elevado, sin pasos intermedios entre ambas
    cosas. Si difiere (se editó durante la confirmación o durante los pasos previos) devuelve
    FSTAB_CHANGED sin reemplazarlo ni restaurar la copia, que pisaría ese cambio (si además no
    se puede retirar lo temporal devuelve FSTAB_CHANGED_CLEANUP_FAILED, para avisar de ambas
    cosas). Un fallo antes del reemplazo deja fstab intacto: solo se retiran el archivo
    preparado y el punto creado (1, o CLEANUP_FAILED si algo queda). Tras el reemplazo, un
    fallo restaura la copia (1, o 4 si no se confirma).
    """
    backup_args = backup_step(plan["fstab"], plan["backup"])[0]
    replace_args = plan["commands"][-1][0]
    backed_up = False
    replaced = False
    point_created = False

    def clean(restore):
        restored = succeeded(run_step(runner, plan["restore"])) if restore else True
        cleaned = succeeded(run_step(runner, plan["cleanup"]))
        if point_created:
            cleaned = succeeded(run_step(runner, plan["unmountpoint"])) and cleaned
        return restored and cleaned

    def abort(restore, done, failed):
        # Deshacer no se interrumpe: los procesos heredan las señales ignoradas.
        with signals_to(signal.SIG_IGN):
            return done if clean(restore) else failed

    def undo():
        if replaced:
            return abort(True, 1, 4)
        return abort(False, 1, CLEANUP_FAILED)

    if plan.get("probe"):
        result = run_step(runner, plan["probe"])
        if not succeeded(result):
            return NTFS_PROBE_CODES.get(getattr(result, "returncode", None), NTFS_UNCHECKED)
        if received:
            return 5
    # El paso de reemplazo lleva por entrada el fstab con el que se preparó el cambio.
    absent = absent_sources(plan["commands"][-1][1].decode("utf-8"))
    for args, data in plan["commands"]:
        result = run_verify(runner, args, absent) if args[0] == FINDMNT else run_step(runner, args, data)
        if not succeeded(result):
            if not backed_up:
                return 5
            if args == replace_args:
                if getattr(result, "returncode", None) == FSTAB_CHANGED:
                    return abort(False, FSTAB_CHANGED, FSTAB_CHANGED_CLEANUP_FAILED)
                # Otro fallo del paso (o sin respuesta si no se pudo ejecutar): el renombrado del archivo
                # preparado es lo último que hace el comando; si ese archivo ya no existe, se reemplazó.
                replaced = not plan["staged"].exists()
            return undo()
        backed_up = backed_up or args == backup_args
        replaced = replaced or args == replace_args
        if MKDIR in args and plan.get("created"):
            point_created = True
        if received:
            return undo() if backed_up else 5
    if not succeeded(run_verify(runner, plan["verify"], absent)) or received:
        return abort(True, 1, 4)
    reload = plan.get("reload")
    # Una señal durante el montaje que termina bien ya no deshace nada.
    if (reload and not succeeded(run_step(runner, reload))) or received or (
            plan.get("mount") and not succeeded(run_step(runner, plan["mount"]))):
        code = abort(True, 1, 4)
        if reload:
            with signals_to(signal.SIG_IGN):
                run_step(runner, reload)  # Para que systemd olvide la línea retirada.
        return code
    return 0


def selinux_active(enforce=SELINUX_ENFORCE):
    """True en Enforcing o Permissive; sin SELinux el archivo no existe."""
    try:
        return enforce.read_text(encoding="ascii").strip() in {"0", "1"}
    except (OSError, UnicodeError):
        return False


_UNSET = object()


def icon_point(value, mount_root=MOUNT_ROOT, *, display=False, root=_UNSET):
    """Directorio real <base>/<nombre>, sin enlaces ni metacaracteres; None si no lo es.

    <base> es mount_root o, si es un enlace de root, su carpeta real. Devuelve la ruta real.
    root: linked_root(mount_root, display=display) ya calculado, para no repetirlo en cada fila.
    """
    if not isinstance(value, str) or not value:
        return None
    point = Path(value)
    if str(point) != value or not valid_name(point.name):
        return None
    real_root = linked_root(mount_root, display=display) if root is _UNSET else root
    if point.parent not in (mount_root, real_root):
        return None
    point = (real_root or mount_root) / point.name
    try:
        real = point.is_dir() and not point.is_symlink() and os.path.realpath(point) == str(point)
    except OSError:
        return None
    return point if real else None


def context_type(path):
    try:
        value = os.getxattr(path, "security.selinux", follow_symlinks=False)
    except OSError:
        return ""
    fields = value.rstrip(b"\0").decode("ascii", "replace").split(":")
    return fields[2] if len(fields) >= 3 else ""


def stores_labels(path, mounts=MOUNTS):
    """restorecon omite en silencio los montajes sin «seclabel» (exFAT, FAT…)."""
    try:
        lines = mounts.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return True
    best, options = "", None
    for fields in (line.split() for line in lines):
        if len(fields) < 4:
            continue
        target = fields[1]
        # El más profundo que contiene la ruta; a igualdad, el montado después.
        if (path == target or path.startswith(target.rstrip("/") + "/")) and len(target) >= len(best):
            best, options = target, fields[3].split(",")
    return options is None or "seclabel" in options


def device_id(path):
    return os.stat(path).st_dev


def mounted_device(value, mounts=MOUNTS, device=device_id):
    """st_dev de lo montado justo en value; None si ahí no hay nada montado."""
    try:
        lines = mounts.read_text(encoding="utf-8", errors="replace").splitlines()
        if not any(line.split()[1:2] == [value] for line in lines):
            return None
        return device(value)
    except OSError:
        return None


def mounts_below(value, mounts=MOUNTS):
    """¿Hay algo montado dentro de value? «restorecon -R» entraría. Si no se puede leer, sí."""
    try:
        lines = mounts.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return True
    return any(fields[1].startswith(value + "/") for fields in (line.split() for line in lines) if len(fields) > 1)


def pending_dir():
    """Marcas de reparaciones sin terminar: la raíz puede quedar etiquetada y el resto no."""
    return xdg_dir("XDG_STATE_HOME", ".local/state") / "icons-repair"


def literal_prefix(spec):
    """Texto fijo con el que empieza una expresión de semanage y si es la expresión entera."""
    text, index = "", 0
    while index < len(spec):
        char = spec[index]
        if char == "\\" and index + 1 < len(spec) and not spec[index + 1].isalnum():
            text += spec[index + 1]
            index += 2
            continue
        if char in REGEX_META:
            # «?», «*» y «{n}» pueden anular el carácter anterior.
            return (text[:-1] if char in "?*{" else text), False
        text += char
        index += 1
    return text, True


def top_level_alternation(spec):
    """¿Tiene un «|» fuera de paréntesis y de clases «[…]»?"""
    depth, in_class, index = 0, False, 0
    while index < len(spec):
        char = spec[index]
        if char == "\\":
            index += 1
        elif in_class:
            in_class = char != "]"
        elif char == "[":
            in_class = True
            # Un «]» al principio de la clase («[]…» o «[^]…») es literal.
            index += spec[index + 1:index + 2] == "^"
            index += spec[index + 1:index + 2] == "]"
        elif char in "()":
            depth += 1 if char == "(" else -1
        elif char == "|" and depth <= 0:
            return True
        index += 1
    return False


def rule_covers(spec, point):
    """¿La regla puede etiquetar point o algo debajo? Ante la duda, sí."""
    # Cada alternativa empieza distinto y queda anclada por un solo lado: no se puede descartar.
    if top_level_alternation(spec):
        return True
    below = point + "/"
    prefix, literal = literal_prefix(spec.removesuffix(TREE))
    if literal:
        if prefix == point or prefix.startswith(below):
            return True
        return spec.endswith(TREE) and below.startswith(prefix.rstrip("/") + "/")
    try:
        # Python no tiene clases POSIX: escapar el «[» interior compila igual y sin FutureWarning.
        if re.fullmatch(spec.replace("[[:", r"[\[:"), point):
            return True
    except re.error:
        pass
    return below.startswith(prefix) or prefix.startswith(below) or ("|" in spec and point in spec)


def rule_path(point, mount_root, reader=None):
    """Ruta con la que escribir la regla de point.

    Si la política declara la carpeta real de una base enlazada equivalente a la fija,
    semanage solo admite la regla con la fija y restorecon la aplica a la real.
    En la práctica decide la equivalencia de la distribución: una local detiene la
    reparación en local_rules, se escriba la regla con una ruta o con la otra.
    """
    if point.parent == mount_root:
        return str(point)
    try:
        equivalences = selinux_preflight.read_equivalences(reader)
    except se.SelinuxError:
        # Sin poder leerlas se usa la real: si no vale, semanage la rechaza sin cambiar nada.
        return str(point)
    if (str(point.parent), str(mount_root)) in equivalences:
        return str(mount_root / point.name)
    return str(point)


def local_rules(output, point, *aliases):
    """(está la regla propia, líneas que chocan) de «fcontext -l -C -n»; None si no se entiende.

    aliases son otras rutas del mismo directorio: sus reglas también chocan.
    """
    paths = (point, *aliases)
    own, conflicts = False, []
    for line in (" ".join(raw.split()) for raw in output.splitlines()):
        if not line:
            continue
        if not line.startswith("/"):
            return None
        if " = " in line:
            # Equivalencia: choca si cualquiera de sus lados contiene a point o está dentro.
            if any(side == path or side.startswith(path + "/") or path.startswith(side.rstrip("/") + "/")
                   for side in line.split(" = ", 1) for path in paths):
                conflicts.append(line)
            continue
        fields = line.split(" ")
        if len(fields) < 3:
            return None
        spec, kind, label = fields[0], " ".join(fields[1:-1]), fields[-1].split(":")
        if spec == point + TREE and kind == "all files" and label[2:3] == [USER_TYPE]:
            own = True
        elif any(rule_covers(spec, path) for path in paths):
            conflicts.append(line)
    return own, conflicts


def query_output(args, runner):
    """Salida de una consulta sin traducir; None si falla."""
    try:
        result = runner(args, check=False, stdout=subprocess.PIPE, text=True,
                        env={**os.environ, "LC_ALL": "C"})
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None
    return (result.stdout or "") if succeeded(result) else None


def icons_state(value, *, mount_root=MOUNT_ROOT, enforce=SELINUX_ENFORCE, mounts=MOUNTS,
                semanage=SEMANAGE, context=context_type, pending=None, display=False, root=_UNSET):
    """None: no ofrecer la reparación; "": disponible; otra cosa: motivo por el que no se puede."""
    point = icon_point(value, mount_root, display=display, root=root)
    if point is None or not selinux_active(enforce) or not os.access(semanage, os.X_OK):
        return None
    if context(point) == USER_TYPE and not ((pending or pending_dir()) / point.name).exists():
        return None
    return "" if stores_labels(str(point), mounts) else "startmenu.disks_labels_unsupported"


def repair_icons(value, *, runner, mount_root=MOUNT_ROOT, enforce=SELINUX_ENFORCE, mounts=MOUNTS,
                 semanage=SEMANAGE, restorecon=RESTORECON, context=context_type, device=device_id,
                 pending=None, reader=None):
    """Etiqueta un /mnt/<nombre> como user_home_t. Devuelve None si se cancela."""
    point = icon_point(value, mount_root)
    # Se opera sobre la ruta real: es la que figura en /proc/self/mounts.
    value = value if point is None else str(point)

    def usable():
        # point no cambia: una carpeta que no valía al empezar se rechaza aunque valga después.
        return (point is not None and icon_point(value, mount_root) == point and selinux_active(enforce)
                and os.access(semanage, os.X_OK) and os.access(restorecon, os.X_OK)
                and stores_labels(value, mounts))

    if not usable():
        print(t("startmenu.disks_icons_rejected"))
        return 2
    disk = mounted_device(value, mounts, device)

    def same_disk():
        return disk is not None and mounted_device(value, mounts, device) == disk

    if not same_disk():
        print(t("startmenu.disks_icons_unmounted", name=value))
        return 2

    def nested():
        found = mounts_below(value, mounts)
        if found:
            print(t("startmenu.disks_icons_nested", name=value))
        return found

    if nested():
        return 2
    ruled = rule_path(point, mount_root, reader)
    spec = ruled + TREE
    query = [SUDO, "--", semanage, "fcontext", "-l", "-C", "-n"]
    rule = [SUDO, "--", semanage, "fcontext", "-a", "-t", USER_TYPE, spec]
    relabel = [SUDO, "--", restorecon, "-R", value]
    host = "".join(char for char in socket.gethostname() if char.isprintable())
    print(t("startmenu.terminal_action", action=t("startmenu.disks_icons")))
    print(t("startmenu.terminal_source", host=host, source=t("startmenu.source_selinux")))
    for args in (query, rule, relabel):
        print(t("startmenu.terminal_command", command=shlex.join(args)))
    print(t("startmenu.disks_icons_warning", name=value))
    if not confirm("startmenu.terminal_confirm"):
        return None

    def recheck():
        # El disco puede haberse desmontado mientras se esperaba una respuesta o la contraseña.
        if not usable():
            print(t("startmenu.disks_icons_rejected"))
            return 2
        if not same_disk():
            print(t("startmenu.disks_icons_unmounted", name=value))
            return 2
        return 2 if nested() else None

    stopped = recheck()
    if stopped is not None:
        return stopped
    # «semanage -a» modificaría sin avisar una regla previa: se consulta antes de aplicar nada,
    # pero solo tras la confirmación, porque la consulta también se ejecuta con sudo.
    output = query_output(query, runner)
    aliases = {value, str(mount_root / point.name)} - {ruled}
    found = None if output is None else local_rules(output, ruled, *aliases)
    if found is None:
        print(t("startmenu.disks_icons_query_failed"))
        return 1
    own, conflicts = found
    if conflicts:
        print(t("startmenu.disks_icons_conflict", name=value))
        for line in conflicts:
            print("  " + "".join(char for char in line if char.isprintable()))
        return 1
    # La consulta con sudo puede haber esperado la contraseña: se repite justo antes de aplicar.
    stopped = recheck()
    if stopped is not None:
        return stopped
    if own:
        print(t("startmenu.disks_icons_rule_exists", name=value))
    marker = (pending or pending_dir()) / Path(value).name
    try:
        marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Una marca previa es de una reparación interrumpida: no se borra si ahora falla la regla.
        created = not marker.exists()
        marker.touch(mode=0o600)
    except OSError:
        print(t("startmenu.disks_icons_state_failed"))
        return 1
    if not own and not succeeded(run_step(runner, rule)):
        if created:
            marker.unlink(missing_ok=True)
        print(t("startmenu.disks_icons_rule_failed"))
        return 1
    try:
        # Sin el disco, restorecon etiquetaría la carpeta vacía que queda debajo.
        relabelled = same_disk() and not nested() and succeeded(run_step(runner, relabel))
    except KeyboardInterrupt:
        relabelled = False
    # No basta con el código de salida: se comprueban el disco y la etiqueta.
    if not (relabelled and same_disk() and context(Path(value)) == USER_TYPE):
        undo = shlex.join([SUDO, "--", semanage, "fcontext", "-d", spec])
        print(t("startmenu.disks_icons_retry_failed", name=value) if own
              else t("startmenu.disks_icons_failed", name=value, command=undo))
        return 1
    marker.unlink(missing_ok=True)
    print(t("startmenu.disks_icons_done", name=value))
    return 0


def confirm_yes(key):
    """Como confirm, pero Enter no acepta: solo vale un sí escrito."""
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    discard_typed_input()
    try:
        answer = input(t(key) + " ").strip().casefold()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"s", "si", "sí", "y", "yes"}


def run(action, value, uid, gid, *, rows=None, fstab=FSTAB, backup=BACKUP, staged=STAGED,
        mount_root=MOUNT_ROOT, runner=None, selinux=None):
    """Confirma en el terminal y aplica el cambio. Devuelve None si se cancela."""
    elevated = runner is None  # Con un runner propio (las pruebas) no se crea el proceso de root.
    runner = runner or subprocess.run
    if action == REPAIR_ICONS:
        return repair_icons(value, runner=runner, mount_root=mount_root, **(selinux or {}))
    if action == MOUNT_AT_BOOT:
        code, plan = build_enable(value, uid, gid, rows=rows, fstab=fstab, backup=backup,
                                  staged=staged, mount_root=mount_root, runner=runner)
    elif action == REMOVE_AT_BOOT:
        code, plan = build_disable(value, fstab=fstab, backup=backup, staged=staged)
    else:
        return 2
    if code is not None:
        print(t({2: "startmenu.disks_rejected", 3: "startmenu.disks_already" if action == MOUNT_AT_BOOT
                 else "startmenu.disks_not_enabled", MNT_LINK: "startmenu.disks_mnt_link_unchanged",
                 POINT_BUSY: "startmenu.disks_point_busy", POINT_UNREADABLE: "startmenu.disks_point_unreadable",
                 MNT_MISSING: "startmenu.disks_mnt_missing", NTFS_MOUNTED: "startmenu.disks_ntfs_mounted",
                 NTFS_NO_DRIVER: "startmenu.disks_ntfs_no_driver"}.get(code, "startmenu.disks_failed"),
                **(plan or {})))
        return code
    host = "".join(char for char in socket.gethostname() if char.isprintable())
    label = "startmenu.disks_repair" if plan.get("repair") else ACTIONS_LABELS[action]
    print(t("startmenu.terminal_action", action=t(label)))
    print(t("startmenu.terminal_source", host=host, source=t("startmenu.source_fstab")))
    if plan.get("probe"):
        print(t("startmenu.terminal_command", command=shlex.join(plan["probe"])))
    for args, _ in plan["commands"]:
        print(t("startmenu.terminal_command", command=shlex.join(args)))
    for args in (plan.get("reload"), plan.get("mount")):
        if args:
            print(t("startmenu.terminal_command", command=shlex.join(args)))
    if action == MOUNT_AT_BOOT and not plan["media"]:
        print(t("startmenu.disks_permissions_warning"))
    # Solo un NTFS lleva comprobación previa. Sin montarlo no se sabe si es donde está Windows.
    if plan.get("probe"):
        print(t("startmenu.disks_ntfs_windows_warning"))
        print(t("startmenu.disks_ntfs_hibernate_warning"))
    accepted = (confirm_yes("startmenu.disks_ntfs_confirm") if plan.get("probe")
                else confirm("startmenu.terminal_confirm"))
    if not accepted:
        return None
    with RootSession(plan) if elevated else contextlib.nullcontext(runner) as session:
        result = apply(plan, session)
    print(t({4: "startmenu.disks_restore_failed", 5: "startmenu.disks_backup_failed",
             FSTAB_CHANGED: "startmenu.disks_fstab_changed",
             CLEANUP_FAILED: "startmenu.disks_cleanup_failed",
             FSTAB_CHANGED_CLEANUP_FAILED: "startmenu.disks_fstab_changed_cleanup_failed",
             NTFS_HIBERNATED: "startmenu.disks_ntfs_hibernated", NTFS_UNCLEAN: "startmenu.disks_ntfs_unclean",
             NTFS_MOUNTED: "startmenu.disks_ntfs_mounted",
             NTFS_UNCHECKED: "startmenu.disks_ntfs_unchecked"}.get(
        result, "startmenu.disks_rolled_back")) if result else
          t("startmenu.disks_repaired" if plan.get("repair") else "startmenu.disks_enabled"
            if action == MOUNT_AT_BOOT else "startmenu.disks_disabled", name=plan["name"]))
    return result
