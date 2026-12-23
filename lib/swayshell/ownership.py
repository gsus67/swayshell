"""Cómo se ve a root desde dentro del servicio.

La unidad de usuario (ProtectSystem=, PrivateTmp=) corre en un espacio de usuarios
que no incluye el UID 0: los archivos de root se ven con el UID de desbordamiento,
igual que los de cualquier otro usuario sin correspondencia. Por eso ese UID solo se
admite en lo que se muestra y en Abrir y Desmontar; lo que escribe o ejecuta como
root se comprueba desde el terminal, fuera del servicio, y exige el UID 0.
"""

import os
from pathlib import Path

UID_MAP = Path("/proc/self/uid_map")
OVERFLOW_UID = Path("/proc/sys/kernel/overflowuid")


def hidden_root_uids(uid_map=None, overflow=None):
    """UID con el que se ve a root cuando este espacio de usuarios no lo incluye.

    Vacío si root está incluido, si no se puede saber o si ese UID podría ser de
    alguien identificable: el propio proceso u otro usuario incluido en el mapa.
    """
    try:
        uid = int((overflow or OVERFLOW_UID).read_text(encoding="ascii"))
        # Cada línea: primer UID de dentro, primer UID de fuera y cuántos.
        ranges = [tuple(map(int, line.split()))
                  for line in (uid_map or UID_MAP).read_text(encoding="ascii").splitlines()]
        if uid == os.getuid() or not ranges or any(
                outside == 0 or inside <= uid < inside + count for inside, outside, count in ranges):
            return frozenset()
    except (OSError, ValueError):
        return frozenset()
    return frozenset({uid})
