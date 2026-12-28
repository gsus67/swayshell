"""Reparte las pruebas de `tests/unit` entre los shards del job de pruebas unitarias (#338, #529).

Uso: `python3 tests/ci_shards.py SHARD TOTAL` (SHARD va de 1 a TOTAL). Escribe las unidades de ese shard, una por
línea y con nombre de punto, para pasarlas a `python3 -m unittest`. Una unidad es un módulo entero
(`tests.unit.test_x`) o, en los módulos de `SPLIT_MODULES`, una prueba suelta (`tests.unit.test_x.Clase.test_y`).

El reparto cubre cada prueba exactamente una vez y es determinista: no depende del orden en que el sistema de
archivos lista los módulos. Un módulo, una clase o una prueba nuevos entran solos, sin tocar este archivo ni el
workflow. Falla (código 1) si el shard pedido no recibe ninguna unidad: un shard vacío ejecutaría cero pruebas y
saldría en verde.

Por qué se parte un módulo: `test_install` pesa 715 s él solo (más de un tercio de la suite) y su única clase no se
puede repartir entera: el shard que lo recibía tardaba 24-30 min en CI y a veces se cancelaba por tiempo (#529).
Repartido, los cuatro shards tardaron en CI (#530, con la instalación de las dependencias) 10 min 48 s, 15 min 48 s,
12 min 19 s y 12 min 42 s.
Cada módulo de `SPLIT_MODULES` se reparte por pruebas (`Clase.test_y`, descubiertas leyendo el código fuente con
`ast`, sin importarlo) y su peso de `WEIGHTS` se divide a partes iguales entre ellas.

Cómo se reparte: cada unidad pesa lo que dice `WEIGHTS` (segundos medidos) o `DEFAULT_WEIGHT` si no figura. Las
unidades se ordenan de más a menos pesadas (a igual peso, por nombre) y cada una va al shard con menos carga, o al de
menor número si empatan. Así los módulos lentos de `WEIGHTS` quedan en shards distintos y los pequeños rellenan lo que
falta. Solo usa la biblioteca estándar y no importa el paquete `tests`.

El descubrimiento por `ast` solo ve las clases de primer nivel que heredan de `TestCase` (directa o por otra clase
del mismo módulo) y los `def test*` de su cuerpo o de sus bases del módulo. Lo que genere pruebas de otra manera
(`setattr`, bases importadas) quedaría fuera: `test_ci_shards` carga las pruebas de cada shard con `unittest` y exige
que su unión sea exactamente la de `unittest discover`, así que ese hueco hace fallar la prueba, no pasa en silencio.
"""
import ast
import fnmatch
import re
import sys
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIT = "tests/unit"

# Módulos que se reparten prueba a prueba en lugar de ir enteros a un shard (#529): los que pesan tanto que un shard
# con ellos solos se pasa del tiempo que se quiere para todos. `test_ci_shards` exige que ningún shard supere a la
# media más un 5 %, así que un módulo nuevo y lento hace fallar esa prueba hasta que se añade aquí.
SPLIT_MODULES = frozenset({"tests.unit.test_install"})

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


def find_tests(source: str) -> list[str]:
    """Devuelve las pruebas (`Clase.test_y`, ordenadas) que `unittest` hallaría en el código fuente de un módulo.

    Lee el código con `ast` sin importarlo: una clase de primer nivel cuenta si hereda de `TestCase` (cualquier base
    cuyo nombre termine en `TestCase`) o de otra clase del módulo que cuente; sus pruebas son los `def test*` de su
    cuerpo y los de sus bases del módulo, como en `unittest.TestLoader.getTestCaseNames`. Lanza ValueError si el
    código no se puede analizar.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as error:  # ValueError: el código fuente contiene bytes nulos
        raise ValueError(f"no se puede analizar el módulo de pruebas: {error}") from error
    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}

    def collect(name: str, visiting: tuple[str, ...]) -> tuple[bool, set[str]]:
        is_case = False
        tests = {
            item.name
            for item in classes[name].body
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test")
        }
        for base in classes[name].bases:
            base_name = getattr(base, "id", None) or getattr(base, "attr", "")  # Name o Attribute; otra base, ""
            if base_name in classes and base_name != name and base_name not in visiting:
                base_case, base_tests = collect(base_name, (*visiting, name))
                is_case = is_case or base_case
                tests |= base_tests
            elif base_name.endswith("TestCase"):
                is_case = True
        return is_case, tests

    found: list[str] = []
    for name in classes:
        is_case, tests = collect(name, ())
        if is_case:
            found.extend(f"{name}.{test}" for test in tests)
    return sorted(found)


def units(root: Path = ROOT) -> dict[str, float]:
    """Devuelve las unidades de reparto de `tests/unit` y su peso estimado, en segundos.

    Cada módulo es una unidad (`tests.unit.test_x`), salvo los de `SPLIT_MODULES`: esos aportan una unidad por prueba
    (`tests.unit.test_x.Clase.test_y`) y su peso se divide a partes iguales entre ellas. Lanza ValueError si un
    módulo partido no se puede leer, analizar o no tiene ninguna prueba: no se reparte en silencio sin sus pruebas.
    """
    result: dict[str, float] = {}
    for module in discover(root):
        total = WEIGHTS.get(module, DEFAULT_WEIGHT)
        if module not in SPLIT_MODULES:
            result[module] = total
            continue
        path = root.joinpath(*module.split(".")).with_suffix(".py")
        tests = find_tests(path.read_text(encoding="utf-8"))
        if not tests:
            raise ValueError(f"{module} está en SPLIT_MODULES pero no se le encuentra ninguna prueba")
        for test in tests:
            result[f"{module}.{test}"] = total / len(tests)
    return result


def assign(items, total: int) -> list[list[str]]:
    """Reparte `items` en `total` shards y devuelve una lista de unidades por shard (ordenadas por nombre).

    `items` es un mapa de unidad a peso (el de `units()`) o una lista de nombres, que pesan lo que dice `WEIGHTS` (o
    `DEFAULT_WEIGHT`). Lanza ValueError si `total` no es positivo, si hay unidades repetidas o si el reparto no cubre
    cada unidad una vez.
    """
    if total < 1:
        raise ValueError(f"el número de shards debe ser positivo: {total}")
    names = list(items)
    if len(set(names)) != len(names):
        raise ValueError("unidades repetidas")
    weights = dict(items) if isinstance(items, Mapping) else {}

    def cost(name: str) -> float:
        return weights.get(name, WEIGHTS.get(name, DEFAULT_WEIGHT))

    loads = [0.0] * total
    shards: list[list[str]] = [[] for _ in range(total)]
    for name in sorted(names, key=lambda n: (-cost(n), n)):
        index = min(range(total), key=lambda i: (loads[i], i))
        shards[index].append(name)
        loads[index] += cost(name)
    shards = [sorted(shard) for shard in shards]
    if sorted(name for shard in shards for name in shard) != sorted(names):
        raise ValueError("el reparto no cubre cada unidad exactamente una vez")
    return shards


def weight(shard, weights: Mapping[str, float] | None = None) -> float:
    """Carga estimada, en segundos, de una lista de unidades (`weights` es el mapa de `units()`, si se tiene)."""
    known = weights or {}
    return sum(known.get(name, WEIGHTS.get(name, DEFAULT_WEIGHT)) for name in shard)


def main(argv: list[str], root: Path = ROOT) -> int:
    try:
        index, total = (int(value) for value in argv)
    except ValueError:
        index = total = 0
    if len(argv) != 2 or total < 1 or not 1 <= index <= total:
        print("uso: ci_shards.py SHARD TOTAL (enteros, 1 <= SHARD <= TOTAL)", file=sys.stderr)
        return 2
    try:
        shard = assign(units(root), total)[index - 1]
    except (OSError, ValueError) as error:
        print(f"ci_shards: {error}", file=sys.stderr)
        return 1
    if not shard:
        print(f"ci_shards: el shard {index} de {total} no recibe ningún módulo de {UNIT}", file=sys.stderr)
        return 1
    print("\n".join(shard))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
