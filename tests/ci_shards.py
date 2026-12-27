"""Reparte los módulos de `tests/unit` entre los shards del job de pruebas unitarias (#338).

Uso: `python3 tests/ci_shards.py SHARD TOTAL` (SHARD va de 1 a TOTAL). Escribe los módulos de ese shard, uno por
línea y con nombre de punto (`tests.unit.test_x`), para pasarlos a `python3 -m unittest`.

El reparto cubre cada módulo exactamente una vez y es determinista: no depende del orden en que el sistema de
archivos lista los módulos. Un módulo nuevo entra solo, sin tocar este archivo ni el workflow. Falla (código 1) si el
shard pedido no recibe ningún módulo: un shard vacío ejecutaría cero pruebas y saldría en verde.

Cómo se reparte: cada módulo pesa lo que dice `WEIGHTS` (segundos medidos) o `DEFAULT_WEIGHT` si no figura. Los
módulos se ordenan de más a menos pesado (a igual peso, por nombre) y cada uno va al shard con menos carga, o al de
menor número si empatan. Así los módulos lentos de `WEIGHTS` quedan en shards distintos y los pequeños rellenan lo que
falta. Solo usa la biblioteca estándar y no importa el paquete `tests`.
"""
import fnmatch
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIT = "tests/unit"

# Módulos lentos (20 s o más) y su duración medida en local, módulo a módulo, en #500: 2030 s en total.
# Se mantiene a mano: un módulo que ya no existe en `tests/unit` hace fallar `test_ci_shards`.
WEIGHTS = {
    "tests.unit.test_install": 715,
    "tests.unit.test_display": 251,
    "tests.unit.test_startmenu": 139,
    "tests.unit.test_install_packages": 110,
    "tests.unit.test_display_scenes": 64,
    "tests.unit.test_startmenu_first_steps": 44,
    "tests.unit.test_hardware": 44,
    "tests.unit.test_security_window": 42,
    "tests.unit.test_installer": 42,
    "tests.unit.test_startmenu_shell_update": 34,
    "tests.unit.test_replaced_modules": 33,
    "tests.unit.test_network_panel": 33,
    "tests.unit.test_probe_process": 30,
    "tests.unit.test_polkit": 27,
    "tests.unit.test_vpn": 26,
    "tests.unit.test_startmenu_maintenance": 26,
    "tests.unit.test_selinux_alerts": 24,
    "tests.unit.test_audio_network": 23,
    "tests.unit.test_quicksettings": 22,
    "tests.unit.test_project_rules": 21,
    "tests.unit.test_panelhost": 21,
}

# Peso del resto: los demás módulos suman 259 s repartidos en 91 módulos (menos de 20 s cada uno).
DEFAULT_WEIGHT = 3

MODULE = re.compile(r"^tests(\.[A-Za-z_][A-Za-z0-9_]*)+$")


def discover(root: Path = ROOT) -> list[str]:
    """Devuelve los módulos `test*.py` de `tests/unit` con nombre de punto, ordenados.

    Sigue la misma regla que `python3 -m unittest discover`: el patrón es `test*.py` y solo entra en una
    subcarpeta si es un paquete (tiene `__init__.py`); una carpeta sin `__init__.py` no se recorre.
    """
    names: list[str] = []
    stack = [root / UNIT]
    while stack:
        directory = stack.pop()
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            if path.is_dir():
                if (path / "__init__.py").is_file():
                    stack.append(path)
            elif path.is_file() and fnmatch.fnmatchcase(path.name, "test*.py"):
                name = ".".join(path.relative_to(root).with_suffix("").parts)
                if not MODULE.match(name):
                    raise ValueError(f"nombre de módulo de pruebas no importable: {name}")
                names.append(name)
    return sorted(set(names))


def assign(modules, total: int) -> list[list[str]]:
    """Reparte `modules` en `total` shards y devuelve una lista de módulos por shard (ordenados por nombre).

    Lanza ValueError si `total` no es positivo, si hay módulos repetidos o si el reparto no cubre cada módulo una vez.
    """
    if total < 1:
        raise ValueError(f"el número de shards debe ser positivo: {total}")
    names = list(modules)
    if len(set(names)) != len(names):
        raise ValueError("módulos repetidos")
    loads = [0] * total
    shards: list[list[str]] = [[] for _ in range(total)]
    for name in sorted(names, key=lambda n: (-WEIGHTS.get(n, DEFAULT_WEIGHT), n)):
        index = min(range(total), key=lambda i: (loads[i], i))
        shards[index].append(name)
        loads[index] += WEIGHTS.get(name, DEFAULT_WEIGHT)
    shards = [sorted(shard) for shard in shards]
    if sorted(name for shard in shards for name in shard) != sorted(names):
        raise ValueError("el reparto no cubre cada módulo exactamente una vez")
    return shards


def weight(shard) -> int:
    """Carga estimada, en segundos, de una lista de módulos."""
    return sum(WEIGHTS.get(name, DEFAULT_WEIGHT) for name in shard)


def main(argv: list[str], root: Path = ROOT) -> int:
    try:
        index, total = (int(value) for value in argv)
    except ValueError:
        index = total = 0
    if len(argv) != 2 or total < 1 or not 1 <= index <= total:
        print("uso: ci_shards.py SHARD TOTAL (enteros, 1 <= SHARD <= TOTAL)", file=sys.stderr)
        return 2
    try:
        shard = assign(discover(root), total)[index - 1]
    except ValueError as error:
        print(f"ci_shards: {error}", file=sys.stderr)
        return 1
    if not shard:
        print(f"ci_shards: el shard {index} de {total} no recibe ningún módulo de {UNIT}", file=sys.stderr)
        return 1
    print("\n".join(shard))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
