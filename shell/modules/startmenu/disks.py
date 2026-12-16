"""Listar discos y gestionar «montar al iniciar» por partición en /etc/fstab.

La zona delicada es /etc/fstab: una línea mala impide arrancar. Por eso las
líneas se marcan con «# swayshell:<uuid>», solo se quitan las marcadas, cada
cambio guarda la copia /etc/fstab.swayshell.bak, la escritura se reemplaza de
forma atómica y findmnt --verify valida el archivo; si falla se restaura la
copia. Los pasos privilegiados son binarios del sistema con argumentos
validados, ejecutados con sudo desde el terminal flotante, nunca desde el
servicio.
"""

from pathlib import Path
import json
import re
import shlex
import socket
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from swayshell.i18n import confirm, t

LSBLK = "/usr/bin/lsblk"
FINDMNT = "/usr/bin/findmnt"
SUDO = "/usr/bin/sudo"
CP = "/usr/bin/cp"
INSTALL = "/usr/bin/install"
MV = "/usr/bin/mv"
MKDIR = "/usr/bin/mkdir"
RMDIR = "/usr/bin/rmdir"
RM = "/usr/bin/rm"
MOUNT = "/usr/bin/mount"
LSBLK_FIELDS = "NAME,UUID,FSTYPE,LABEL,MOUNTPOINT,SIZE,TYPE,RM"

FSTAB = Path("/etc/fstab")
BACKUP = Path("/etc/fstab.swayshell.bak")
STAGED = Path("/etc/fstab.swayshell.new")
MOUNT_ROOT = Path("/mnt")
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
FSTYPES = frozenset({"ntfs3", "exfat", "vfat", "ext4", "btrfs", "xfs"})
MEDIA_FSTYPES = frozenset({"ntfs3", "exfat", "vfat"})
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
    return f"{options},uid={uid},gid={gid}" if fstype in MEDIA_FSTYPES else options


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
    return {fields[1] for fields in entry_fields(text) if len(fields) >= 2 and fields[1].startswith("/")}


def is_system(row):
    point = str(row.get("mountpoint") or "")
    return row.get("fstype") in SYSTEM_FSTYPES or point in SYSTEM_MOUNTPOINTS or point.startswith(SYSTEM_PREFIXES)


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
                })
            visit(children)

    visit(data.get("blockdevices") if isinstance(data, dict) else None)
    return rows


def partitions(runner=None):
    runner = runner or subprocess.run
    try:
        result = runner([LSBLK, "-J", "-o", LSBLK_FIELDS], check=False, stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=5)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        return []
    if getattr(result, "returncode", 1):
        return []
    try:
        return parse_lsblk(result.stdout)
    except (AttributeError, TypeError, ValueError):
        return []


def entries(*, rows=None, fstab=FSTAB, runner=None):
    """Filas del menú con el estado de cada partición para «montar al iniciar»."""
    listing = partitions(runner) if rows is None else rows
    text = read_fstab(fstab) or ""
    marked, referenced, repair = marked_uuids(text), referenced_uuids(text), repair_uuids(text)
    menu = []
    for row in listing:
        uuid = row.get("uuid") or ""
        enabled = valid_uuid(uuid) and uuid in marked
        system = is_system(row)
        entry = {**row, "system": system, "enabled": enabled, "repair": enabled and uuid in repair,
                 "actionable": bool(
            enabled or (valid_uuid(uuid) and not system and valid_fstype(row.get("fstype"))
                        and uuid not in referenced))}
        entry["status"] = status_key(entry)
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
    # Nothing else rules it out, so /etc/fstab already has a line that is not ours.
    if not row.get("actionable", True):
        return "startmenu.disks_in_fstab"
    return "startmenu.disks_available"


def read_fstab(path):
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def backup_step(fstab, backup):
    return ([SUDO, "--", CP, "--", str(fstab), str(backup)], None)


def stage_step(staged, text):
    return ([SUDO, "--", INSTALL, "-m", "0644", "--", "/dev/stdin", str(staged)], text.encode())


def replace_step(staged, fstab):
    return ([SUDO, "--", MV, "-f", "--", str(staged), str(fstab)], None)


def verify_step(fstab):
    return [FINDMNT, "--verify", "--tab-file", str(fstab)]


def build_enable(uuid, uid, gid, *, rows=None, fstab=FSTAB, backup=BACKUP, staged=STAGED,
                 mount_root=MOUNT_ROOT, runner=None):
    """Prepara los pasos de activación. Devuelve (código, plan); código None si es ejecutable."""
    if not (valid_uuid(uuid) and valid_id(uid) and valid_id(gid)):
        return 2, None
    listing = partitions(runner) if rows is None else rows
    row = next((entry for entry in listing if entry.get("uuid") == uuid), None)
    if row is None or is_system(row) or not valid_fstype(row.get("fstype")):
        return 2, None
    text = read_fstab(fstab)
    if text is None:
        return 1, None
    if uuid in marked_uuids(text):
        return build_repair(uuid, text, fstab=fstab, backup=backup, staged=staged)
    if uuid in referenced_uuids(text):
        return 2, None
    name = mount_name(row.get("label", ""), uuid)
    if not valid_name(name):
        return 2, None
    point = mount_root / name
    if point.parent != mount_root or str(point) in used_mountpoints(text):
        return 2, None
    created = not point.exists()
    if point.is_symlink() or (not created and (not point.is_dir() or any(point.iterdir()))):
        return 2, None
    line = fstab_line(uuid, str(point), row["fstype"], int(uid), int(gid))
    updated = text if not text or text.endswith("\n") else text + "\n"
    create = [([SUDO, "--", MKDIR, "-m", "0755", "--", str(point)], None)] if created else []
    return None, {
        "commands": [backup_step(fstab, backup), stage_step(staged, updated + line + "\n"),
                     *create, (verify_step(staged), None), replace_step(staged, fstab)],
        "verify": verify_step(fstab),
        "mount": [SUDO, "--", MOUNT, "--", str(point)],
        "restore": [SUDO, "--", CP, "--", str(backup), str(fstab)],
        "cleanup": [SUDO, "--", RM, "-f", "--", str(staged)],
        "unmountpoint": [SUDO, "--", RMDIR, "--", str(point)],
        "created": created,
        "name": str(point),
        "media": row["fstype"] in MEDIA_FSTYPES,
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
                     (verify_step(staged), None), replace_step(staged, fstab)],
        "verify": verify_step(fstab),
        "mount": None,
        "restore": [SUDO, "--", CP, "--", str(backup), str(fstab)],
        "cleanup": [SUDO, "--", RM, "-f", "--", str(staged)],
        "unmountpoint": None,
        "created": False,
        "name": name,
        "media": True,
        "repair": True,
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
                     (verify_step(staged), None), replace_step(staged, fstab)],
        "verify": verify_step(fstab),
        "mount": None,
        "restore": [SUDO, "--", CP, "--", str(backup), str(fstab)],
        "cleanup": [SUDO, "--", RM, "-f", "--", str(staged)],
        "unmountpoint": None,
        "created": False,
        "name": name,
        "media": True,
    }


def succeeded(result):
    return result is not None and getattr(result, "returncode", 1) == 0


def run_step(runner, args, data=None):
    try:
        return runner(args, check=False, **({"input": data} if data is not None else {}))  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        return None


def apply(plan, runner):
    """Ejecuta el plan; ante cualquier fallo restaura la copia y quita el punto creado."""
    backed_up = False
    point_created = False

    def rollback():
        if not backed_up:
            return 5
        restored = succeeded(run_step(runner, plan["restore"]))
        cleaned = succeeded(run_step(runner, plan["cleanup"]))
        if point_created:
            cleaned = succeeded(run_step(runner, plan["unmountpoint"])) and cleaned
        return 1 if restored and cleaned else 4

    for index, (args, data) in enumerate(plan["commands"]):
        if not succeeded(run_step(runner, args, data)):
            return rollback()
        backed_up = backed_up or index == 0
        if MKDIR in args and plan.get("created"):
            point_created = True
    for args in (plan["verify"], plan.get("mount")):
        if args and not succeeded(run_step(runner, args)):
            return rollback()
    return 0


def run(action, value, uid, gid, *, rows=None, fstab=FSTAB, backup=BACKUP, staged=STAGED,
        mount_root=MOUNT_ROOT, runner=None):
    """Confirma en el terminal y aplica el cambio. Devuelve None si se cancela."""
    runner = runner or subprocess.run
    if action == MOUNT_AT_BOOT:
        code, plan = build_enable(value, uid, gid, rows=rows, fstab=fstab, backup=backup,
                                  staged=staged, mount_root=mount_root, runner=runner)
    elif action == REMOVE_AT_BOOT:
        code, plan = build_disable(value, fstab=fstab, backup=backup, staged=staged)
    else:
        return 2
    if code is not None:
        print(t({2: "startmenu.disks_rejected", 3: "startmenu.disks_already" if action == MOUNT_AT_BOOT
                 else "startmenu.disks_not_enabled"}.get(code, "startmenu.disks_failed")))
        return code
    host = "".join(char for char in socket.gethostname() if char.isprintable())
    label = "startmenu.disks_repair" if plan.get("repair") else ACTIONS_LABELS[action]
    print(t("startmenu.terminal_action", action=t(label)))
    print(t("startmenu.terminal_source", host=host, source=t("startmenu.source_fstab")))
    for args, _ in plan["commands"]:
        print(t("startmenu.terminal_command", command=shlex.join(args)))
    if plan.get("mount"):
        print(t("startmenu.terminal_command", command=shlex.join(plan["mount"])))
    if action == MOUNT_AT_BOOT and not plan["media"]:
        print(t("startmenu.disks_permissions_warning"))
    if not confirm("startmenu.terminal_confirm"):
        return None
    result = apply(plan, runner)
    print(t({4: "startmenu.disks_restore_failed", 5: "startmenu.disks_backup_failed"}.get(
        result, "startmenu.disks_rolled_back")) if result else
          t("startmenu.disks_repaired" if plan.get("repair") else "startmenu.disks_enabled"
            if action == MOUNT_AT_BOOT else "startmenu.disks_disabled", name=plan["name"]))
    return result
