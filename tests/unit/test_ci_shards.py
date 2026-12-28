"""El reparto de las pruebas unitarias entre shards cubre cada prueba exactamente una vez (#338, #529)."""
import collections
import contextlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

# isort: split
from tests import ci_shards

SHARDS = 4  # shards del workflow unit.yml (#500); `test_the_workflow_matrix_has_this_many_shards` lo comprueba
SCRIPT = ROOT / "tests" / "ci_shards.py"
TOTALS = range(1, 7)
# Proporción entre el tiempo en CI y el local (suma de WEIGHTS). Los módulos, en general, tardan un 45 % más (medido
# con tres shards en el run 52066292146 de #500). `test_install` es bastante más lento en CI: con 715 s locales, el
# paso de pruebas tardó 25 min 16 s (2,1 veces) en el segundo intento del run 52201005503, y en el primero el job se
# canceló a los 30 min con las pruebas sin terminar (al menos 2,46 veces). 2,5 es una elección prudente por encima de
# lo medido. El factor va con el módulo, esté partido o entero, para que volver a juntarlo haga fallar la prueba.
CI_SLOWDOWN = 1.45
SLOW_MODULE = "tests.unit.test_install"
SLOW_SLOWDOWN = 2.5
# 18 min: el 60 % del límite de 30 min del job. Medido en #530 con el reparto actual y la instalación incluida, los
# cuatro shards tardaron 10 min 48 s, 15 min 48 s, 12 min 19 s y 12 min 42 s: los 15 min que se pensaron al principio
# no eran realistas (el peor ya los pasaba), y 18 min sigue dejando margen frente al límite.
CI_BUDGET_SECONDS = 18 * 60


def expected_ci_seconds(shard, units):
    """Segundos que se espera que tarde un shard en CI: cada prueba pesa lo suyo por el factor de su módulo."""
    return sum(units[name] * (SLOW_SLOWDOWN if name == SLOW_MODULE or name.startswith(f"{SLOW_MODULE}.")
                              else CI_SLOWDOWN) for name in shard)


STUB = "import unittest\n\n\nclass StubTest(unittest.TestCase):\n    def test_stub(self):\n        pass\n"

# Un módulo con las formas de clase que `unittest` carga: heredar de `TestCase` directa o a través de otra clase del
# módulo, una mezcla sin `TestCase` (sus pruebas pasan a quien la hereda, ella sola no se carga), pruebas `async` y
# con decorador, métodos que no son pruebas y una clase que no es de pruebas aunque tenga un `def test_`.
SAMPLE = '''
import unittest
from unittest import TestCase


class Base(unittest.TestCase):
    def helper(self):
        pass

    def test_base(self):
        pass


class Child(Base):
    def test_child(self):
        pass

    def not_a_test(self):
        pass


class Direct(TestCase):
    async def test_async(self):
        pass

    @unittest.skip("sample")
    def test_skipped(self):
        pass

    def tests_prefix_counts(self):
        pass


class Mixin:
    def test_of_the_mixin(self):
        pass


class Mixed(Mixin, unittest.TestCase):
    def test_mixed(self):
        pass


class Empty(unittest.TestCase):
    def helper(self):
        pass


class NotACase:
    def test_not_collected(self):
        pass
'''

# Un módulo partido en dos clases y tres pruebas, para ver cómo se reparte su peso.
SPLIT_SOURCE = '''
import unittest


class First(unittest.TestCase):
    def test_a(self):
        pass

    def test_b(self):
        pass


class Second(unittest.TestCase):
    def test_c(self):
        pass
'''

# Descubrimiento real de unittest en un intérprete aparte (`-I`: sin la raíz del repo ni el cwd en sys.path), para no
# tocar `sys.path` ni `sys.modules` del resto de la suite. Imprime el módulo de cada prueba hallada.
REAL_DISCOVERY = """
import sys
import unittest

root = sys.argv[1]
found = set()


def walk(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            walk(item)
        elif type(item).__name__ == "_FailedTest":
            sys.exit("importación fallida: " + item.id())
        else:
            found.add(type(item).__module__)


walk(unittest.defaultTestLoader.discover(root + "/tests/unit", pattern="test*.py", top_level_dir=root))
print("\\n".join(sorted(found)))
"""

# Carga de verdad (importando la suite, por eso en un intérprete aparte) las pruebas que halla `unittest discover` y las
# que cargaría cada shard con los nombres que imprime `ci_shards.py`, y guarda el id de cada prueba de unas y otras.
PROOF = """
import json
import sys
import unittest

root, source, target = sys.argv[1:]
with open(source, encoding="utf-8") as handle:
    shards = json.load(handle)
loader = unittest.TestLoader()


def ids(suite, found):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            ids(item, found)
        elif type(item).__name__ == "_FailedTest":
            sys.exit("carga fallida: " + item.id())
        else:
            found.append(item.id())
    return found


expected = ids(loader.discover(root + "/tests/unit", pattern="test*.py", top_level_dir=root), [])
selected = [ids(loader.loadTestsFromNames(names), []) for names in shards]
with open(target, "w", encoding="utf-8") as handle:
    json.dump({"expected": expected, "selected": selected}, handle)
"""


def write_module(path: Path, content: str = "") -> None:
    """Escribe `path`; un `test*.py` lleva una prueba para que `unittest` lo cuente al descubrirlo."""
    path.parent.mkdir(parents=True, exist_ok=True)
    is_test = path.name.startswith("test") and path.suffix == ".py"
    path.write_text(STUB if is_test else content, encoding="utf-8")


def fake_tree(root: Path, names: list[str]) -> Path:
    """Crea `tests/unit/<nombre>.py` (con los paquetes `tests` y `tests.unit`) bajo `root` y devuelve `root`."""
    unit = root / "tests" / "unit"
    for package in (root / "tests", unit):
        write_module(package / "__init__.py")
    for name in names:
        write_module(unit / f"{name}.py")
    return root


def unittest_modules(root: Path) -> list[str]:
    """Módulos con pruebas que halla el `unittest.defaultTestLoader.discover` real sobre `root`, ordenados."""
    done = subprocess.run(  # noqa: S603 - this interpreter, fixed script, no shell
        [sys.executable, "-I", "-B", "-c", REAL_DISCOVERY, str(root)],
        capture_output=True, text=True, timeout=120, check=False, cwd=root,
    )
    if done.returncode != 0:
        raise AssertionError(f"unittest discover falló: {done.stderr}")
    return done.stdout.split()


def run_main(argv: list[str], root: Path = ROOT) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ci_shards.main(argv, root)
    return code, out.getvalue(), err.getvalue()


class DiscoveryTest(unittest.TestCase):
    def test_discovers_every_test_module_of_the_suite(self):
        # Se replica la estructura de `tests/unit` (cada .py, con una prueba en los test*.py) en un árbol temporal y
        # `unittest` lo descubre de verdad: importar la suite real tendría efectos colaterales.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for source in (ROOT / "tests" / "unit").rglob("*.py"):
                write_module(root / source.relative_to(ROOT))
            write_module(root / "tests" / "__init__.py")
            expected = unittest_modules(root)
        self.assertGreater(len(expected), 50)
        self.assertEqual(ci_shards.discover(), expected)

    def test_every_discovered_name_is_an_importable_module(self):
        for name in ci_shards.discover():
            self.assertIsNotNone(importlib.util.find_spec(name), name)

    def test_no_test_module_lives_outside_the_discovered_directory(self):
        # `python3 -m unittest` descubre desde la raíz: un test*.py fuera de tests/unit no entraría en ningún shard.
        found = {
            path.relative_to(ROOT).as_posix()
            for path in ROOT.rglob("test*.py")
            if ".git" not in path.relative_to(ROOT).parts
        }
        inside = {name.replace(".", "/") + ".py" for name in ci_shards.discover()}
        self.assertEqual(sorted(found - inside), [])

    def test_a_new_module_is_discovered_without_touching_the_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_tree(Path(tmp), ["test_a", "test_b", "helper", "layout"])
            (root / "tests" / "unit" / "layout.test.js").write_text("", encoding="utf-8")
            expected = ["tests.unit.test_a", "tests.unit.test_b"]
            self.assertEqual(ci_shards.discover(root), expected)
            self.assertEqual(unittest_modules(root), expected)
            write_module(root / "tests" / "unit" / "test_new_feature.py")
            expected.append("tests.unit.test_new_feature")
            self.assertEqual(ci_shards.discover(root), expected)
            self.assertEqual(unittest_modules(root), expected)

    def test_modules_of_subpackages_are_discovered_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_tree(Path(tmp), ["test_a"])
            sub = root / "tests" / "unit" / "nested"
            deeper = sub / "deeper"
            deeper.mkdir(parents=True)
            for package in (sub, deeper):
                write_module(package / "__init__.py")
            write_module(sub / "test_deep.py")
            write_module(deeper / "test_deepest.py")
            expected = [
                "tests.unit.nested.deeper.test_deepest", "tests.unit.nested.test_deep", "tests.unit.test_a",
            ]
            self.assertEqual(ci_shards.discover(root), expected)
            self.assertEqual(unittest_modules(root), expected)

    def test_a_folder_without_init_is_not_walked_as_unittest_does_not_walk_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_tree(Path(tmp), ["test_a"])
            plain = root / "tests" / "unit" / "plain"
            nested = plain / "nested"
            nested.mkdir(parents=True)
            write_module(plain / "test_hidden.py")
            # Con `__init__.py` solo en la subcarpeta, la carpeta intermedia sin él corta el recorrido.
            write_module(nested / "__init__.py")
            write_module(nested / "test_hidden_too.py")
            self.assertEqual(ci_shards.discover(root), ["tests.unit.test_a"])
            self.assertEqual(unittest_modules(root), ["tests.unit.test_a"])

    def test_a_module_name_that_cannot_be_imported_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_tree(Path(tmp), ["test_a", "test-b"])
            with self.assertRaises(ValueError):
                ci_shards.discover(root)


class FindTestsTest(unittest.TestCase):
    def test_finds_the_tests_of_every_form_of_test_class(self):
        self.assertEqual(
            ci_shards.find_tests(SAMPLE),
            sorted([
                "Base.test_base",
                "Child.test_base", "Child.test_child",
                "Direct.test_async", "Direct.test_skipped", "Direct.tests_prefix_counts",
                "Mixed.test_mixed", "Mixed.test_of_the_mixin",
            ]),
        )

    def test_finds_what_the_unittest_loader_finds(self):
        # La misma muestra, ejecutada y cargada con el cargador real: los nombres han de coincidir uno a uno.
        namespace = {"__name__": "sample"}
        exec(compile(SAMPLE, "sample.py", "exec"), namespace)  # noqa: S102 - fixed sample above, no input
        loader = unittest.TestLoader()
        loaded = sorted(
            f"{case.__name__}.{name}"
            for case in namespace.values()
            if isinstance(case, type) and issubclass(case, unittest.TestCase) and case.__module__ == "sample"
            for name in loader.getTestCaseNames(case)
        )
        self.assertEqual(ci_shards.find_tests(SAMPLE), loaded)

    def test_a_class_that_inherits_from_itself_or_in_a_cycle_does_not_loop(self):
        source = "import unittest\n\n\nclass A(B):\n    def test_a(self):\n        pass\n\n\n"
        source += "class B(A, unittest.TestCase):\n    def test_b(self):\n        pass\n"
        self.assertEqual(ci_shards.find_tests(source), ["A.test_a", "A.test_b", "B.test_a", "B.test_b"])
        self.assertEqual(ci_shards.find_tests("class C(C):\n    def test_c(self):\n        pass\n"), [])

    def test_source_that_cannot_be_parsed_is_refused(self):
        with self.assertRaises(ValueError):
            ci_shards.find_tests("def broken(:\n")


class UnitsTest(unittest.TestCase):
    def test_a_module_is_one_unit_unless_it_is_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_tree(Path(tmp), ["test_a", "test_b"])
            self.assertEqual(
                ci_shards.units(root),
                {"tests.unit.test_a": ci_shards.DEFAULT_WEIGHT, "tests.unit.test_b": ci_shards.DEFAULT_WEIGHT},
            )

    def test_a_split_module_gives_one_unit_per_test_and_shares_its_weight(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_tree(Path(tmp), ["test_small"])
            big = root / "tests" / "unit" / "test_big.py"
            big.write_text(SPLIT_SOURCE, encoding="utf-8")
            with patch.object(ci_shards, "SPLIT_MODULES", frozenset({"tests.unit.test_big"})), \
                    patch.dict(ci_shards.WEIGHTS, {"tests.unit.test_big": 12}):
                self.assertEqual(ci_shards.units(root), {
                    "tests.unit.test_big.First.test_a": 4.0,
                    "tests.unit.test_big.First.test_b": 4.0,
                    "tests.unit.test_big.Second.test_c": 4.0,
                    "tests.unit.test_small": ci_shards.DEFAULT_WEIGHT,
                })
                # Una prueba y una clase nuevas entran solas y el peso del módulo se reparte entre las que hay.
                big.write_text(SPLIT_SOURCE + "\n\nclass Third(unittest.TestCase):\n    def test_d(self):\n"
                               "        pass\n", encoding="utf-8")
                found = ci_shards.units(root)
                self.assertIn("tests.unit.test_big.Third.test_d", found)
                self.assertEqual(found["tests.unit.test_big.First.test_a"], 3.0)
                self.assertEqual(sum(w for n, w in found.items() if n.startswith("tests.unit.test_big.")), 12)

    def test_the_tests_of_a_split_module_land_in_several_shards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_tree(Path(tmp), [])
            (root / "tests" / "unit" / "test_big.py").write_text(SPLIT_SOURCE, encoding="utf-8")
            with patch.object(ci_shards, "SPLIT_MODULES", frozenset({"tests.unit.test_big"})), \
                    patch.dict(ci_shards.WEIGHTS, {"tests.unit.test_big": 30}):
                shards = ci_shards.assign(ci_shards.units(root), 3)
        self.assertEqual([len(shard) for shard in shards], [1, 1, 1])

    def test_a_split_module_without_tests_or_that_cannot_be_read_fails_instead_of_running_nothing(self):
        for label, content in (("sin pruebas", "import unittest\n"), ("ilegible", "def broken(:\n")):
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                root = fake_tree(Path(tmp), ["test_a"])
                (root / "tests" / "unit" / "test_big.py").write_text(content, encoding="utf-8")
                with patch.object(ci_shards, "SPLIT_MODULES", frozenset({"tests.unit.test_big"})):
                    with self.assertRaises(ValueError):
                        ci_shards.units(root)
                    code, out, err = run_main(["1", "2"], root)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("ci_shards:", err)

    def test_the_modules_that_are_split_exist_and_give_several_tests(self):
        units = ci_shards.units()
        modules = set(ci_shards.discover())
        self.assertTrue(ci_shards.SPLIT_MODULES)
        for module in sorted(ci_shards.SPLIT_MODULES):
            self.assertIn(module, modules)
            own = {name: seconds for name, seconds in units.items() if name.startswith(f"{module}.")}
            self.assertNotIn(module, units, "el módulo partido también va entero")
            self.assertGreater(len(own), 1, module)
            weight = ci_shards.WEIGHTS.get(module, ci_shards.DEFAULT_WEIGHT)
            self.assertAlmostEqual(sum(own.values()), weight, msg=module)


class AssignmentTest(unittest.TestCase):
    def test_every_module_runs_in_exactly_one_shard(self):
        modules = ci_shards.discover()
        for total in TOTALS:
            with self.subTest(total=total):
                shards = ci_shards.assign(modules, total)
                self.assertEqual(len(shards), total)
                flat = [name for shard in shards for name in shard]
                self.assertEqual(len(flat), len(set(flat)), "un módulo en más de un shard")
                self.assertEqual(sorted(flat), modules, "un módulo sin shard")

    def test_every_unit_runs_in_exactly_one_shard(self):
        units = ci_shards.units()
        for total in TOTALS:
            with self.subTest(total=total):
                shards = ci_shards.assign(units, total)
                self.assertEqual(len(shards), total)
                flat = [name for shard in shards for name in shard]
                self.assertEqual(len(flat), len(set(flat)), "una unidad en más de un shard")
                self.assertEqual(sorted(flat), sorted(units), "una unidad sin shard")

    def test_the_weights_of_a_mapping_decide_the_split(self):
        self.assertEqual(ci_shards.assign({"a": 10, "b": 1, "c": 1}, 2), [["a"], ["b", "c"]])

    def test_the_workflow_matrix_has_this_many_shards(self):
        text = (ROOT / ".github" / "workflows" / "unit.yml").read_text(encoding="utf-8")
        match = re.search(r"(?m)^        shard: \[([0-9, ]+)\]$", text)
        self.assertIsNotNone(match, "matriz de shards no encontrada en unit.yml")
        self.assertEqual([int(n) for n in match.group(1).split(",")], list(range(1, SHARDS + 1)))

    def test_the_shards_of_the_workflow_all_receive_modules(self):
        for shard in ci_shards.assign(ci_shards.discover(), SHARDS):
            self.assertTrue(shard)

    def test_the_split_does_not_depend_on_the_order_modules_are_listed(self):
        modules = ci_shards.discover()
        expected = ci_shards.assign(modules, SHARDS)
        third = len(modules) // 3
        middle = len(modules) // 2
        orders = {
            "invertido": modules[::-1],
            "rotado un tercio": modules[third:] + modules[:third],
            "rotado en uno": modules[1:] + modules[:1],
            "mitades intercaladas": [
                name for pair in zip(modules[:middle], modules[middle:]) for name in pair
            ] + modules[2 * middle:],
            "pares e impares": modules[::2] + modules[1::2],
        }
        for label, reordered in orders.items():
            self.assertNotEqual(reordered, modules, label)
            self.assertEqual(sorted(reordered), sorted(modules), label)
            self.assertEqual(ci_shards.assign(reordered, SHARDS), expected, label)
        self.assertEqual(ci_shards.assign(modules, SHARDS), expected)

    def test_a_new_module_lands_in_exactly_one_shard(self):
        modules = ci_shards.discover() + ["tests.unit.test_zz_new_feature"]
        shards = ci_shards.assign(modules, SHARDS)
        self.assertEqual(sum("tests.unit.test_zz_new_feature" in shard for shard in shards), 1)
        self.assertEqual(sorted(name for shard in shards for name in shard), sorted(modules))

    def test_the_split_of_units_does_not_depend_on_the_order_they_are_listed(self):
        units = ci_shards.units()
        names = list(units)
        expected = ci_shards.assign(units, SHARDS)
        third = len(names) // 3
        orders = {
            "invertido": names[::-1],
            "rotado un tercio": names[third:] + names[:third],
            "pares e impares": names[::2] + names[1::2],
        }
        for label, reordered in orders.items():
            self.assertNotEqual(reordered, names, label)
            self.assertEqual(ci_shards.assign({name: units[name] for name in reordered}, SHARDS), expected, label)

    def test_the_slowest_modules_are_spread_over_different_shards(self):
        units = ci_shards.units()
        shards = ci_shards.assign(units, SHARDS)
        # Los módulos que van enteros: los partidos reparten sus pruebas (se comprueba más abajo).
        whole = [name for name in ci_shards.WEIGHTS if name in units]
        heaviest = sorted(whole, key=lambda n: -ci_shards.WEIGHTS[n])[:3]
        homes = [next(i for i, shard in enumerate(shards) if name in shard) for name in heaviest]
        self.assertEqual(len(set(homes)), 3, f"los tres módulos enteros más lentos comparten shard: {heaviest}")

    def test_the_tests_of_every_split_module_are_spread_over_every_shard(self):
        shards = ci_shards.assign(ci_shards.units(), SHARDS)
        for module in sorted(ci_shards.SPLIT_MODULES):
            with self.subTest(module=module):
                counts = [sum(name.startswith(f"{module}.") for name in shard) for shard in shards]
                self.assertTrue(all(counts), f"un shard sin pruebas de {module}: {counts}")
                self.assertGreaterEqual(min(counts), max(counts) // 3, counts)

    def test_the_shards_are_balanced(self):
        units = ci_shards.units()
        loads = [ci_shards.weight(shard, units) for shard in ci_shards.assign(units, SHARDS)]
        # Con los módulos lentos partidos por pruebas, los shards quedan a menos de dos módulos pequeños entre sí y
        # ninguno pasa de 1/SHARDS de la suite más un 5 %: ya no hay un módulo que, solo, pese más que eso.
        self.assertLessEqual(max(loads) - min(loads), ci_shards.DEFAULT_WEIGHT * 2, loads)
        self.assertLessEqual(max(loads), sum(loads) / SHARDS * 1.05, loads)
        self.assertAlmostEqual(sum(loads), sum(ci_shards.WEIGHTS.get(m, ci_shards.DEFAULT_WEIGHT)
                                               for m in ci_shards.discover()))

    def test_no_shard_is_expected_to_pass_the_time_budget_of_a_job(self):
        # #529: el shard con `test_install` entero tardaba 24-30 min en CI y se cancelaba por tiempo. Con el peso
        # medido en local y las proporciones medidas en CI (una para los módulos enteros y otra para `test_install`),
        # ninguno pasa de 18 min (la prueba da la alarma antes de que lo haga el workflow si la suite crece sin que
        # crezca la matriz).
        units = ci_shards.units()
        for index, shard in enumerate(ci_shards.assign(units, SHARDS), start=1):
            seconds = expected_ci_seconds(shard, units)
            self.assertLessEqual(seconds, CI_BUDGET_SECONDS, f"el shard {index} tardaría {seconds / 60:.1f} min")

    def test_the_weights_only_name_modules_that_exist(self):
        # Una entrada de un módulo renombrado o borrado dejaría de pesar sin avisar.
        self.assertEqual(sorted(set(ci_shards.WEIGHTS) - set(ci_shards.discover())), [])
        for name, seconds in ci_shards.WEIGHTS.items():
            self.assertGreater(seconds, ci_shards.DEFAULT_WEIGHT, name)

    def test_invalid_input_is_refused(self):
        with self.assertRaises(ValueError):
            ci_shards.assign(["tests.unit.test_a"], 0)
        with self.assertRaises(ValueError):
            ci_shards.assign(["tests.unit.test_a", "tests.unit.test_a"], 2)

    def test_more_shards_than_modules_leaves_some_empty_instead_of_dropping_modules(self):
        shards = ci_shards.assign(["tests.unit.test_a", "tests.unit.test_b"], 3)
        self.assertEqual(sorted(name for shard in shards for name in shard), ["tests.unit.test_a", "tests.unit.test_b"])
        self.assertEqual(sorted(len(shard) for shard in shards), [0, 1, 1])


class CoverageTest(unittest.TestCase):
    def test_the_union_of_the_shards_is_exactly_the_tests_of_the_suite_with_no_overlap(self):
        # Lo que imprime `ci_shards.py` para cada shard se carga con `unittest` (como hace `python3 -m unittest` en el
        # workflow) y se compara con lo que halla `unittest discover` sobre `tests/unit`: ni una prueba de menos
        # (una clase o prueba que el reparto no vea) ni una repetida en dos shards (#529). Se importa la suite entera,
        # por eso va en un intérprete aparte.
        selections = []
        for index in range(1, SHARDS + 1):
            code, out, err = run_main([str(index), str(SHARDS)])
            self.assertEqual((code, err), (0, ""), index)
            selections.append(out.splitlines())
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "shards.json"
            target = Path(tmp) / "ids.json"
            source.write_text(json.dumps(selections), encoding="utf-8")
            done = subprocess.run(  # noqa: S603 - this interpreter, fixed script, paths of a private temp folder
                [sys.executable, "-I", "-B", "-c", PROOF, str(ROOT), str(source), str(target)],
                capture_output=True, text=True, timeout=600, check=False, cwd=tmp,
            )
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            result = json.loads(target.read_text(encoding="utf-8"))
        expected, selected = result["expected"], result["selected"]
        self.assertEqual(len(selected), SHARDS)
        self.assertGreater(len(expected), 500)
        for index, shard in enumerate(selected, start=1):
            self.assertTrue(shard, f"el shard {index} no ejecuta ninguna prueba")
        for first in range(SHARDS):
            for second in range(first + 1, SHARDS):
                both = sorted(set(selected[first]) & set(selected[second]))
                self.assertEqual(both, [], f"pruebas en los shards {first + 1} y {second + 1}: {both[:5]}")
        flat = [name for shard in selected for name in shard]
        self.assertEqual(
            sorted(collections.Counter(expected).items()), sorted(collections.Counter(flat).items()),
            "la unión de los shards no es el conjunto de pruebas de tests/unit",
        )
        # Los módulos partidos sí se reparten: sus pruebas aparecen en más de un shard.
        for module in sorted(ci_shards.SPLIT_MODULES):
            homes = [any(name.startswith(f"{module}.") for name in shard) for shard in selected]
            self.assertGreater(sum(homes), 1, module)


class CommandLineTest(unittest.TestCase):
    def test_each_shard_prints_its_units_and_together_they_print_the_suite(self):
        printed = []
        for index in range(1, SHARDS + 1):
            code, out, err = run_main([str(index), str(SHARDS)])
            self.assertEqual((code, err), (0, ""), index)
            lines = out.splitlines()
            self.assertTrue(lines)
            printed.extend(lines)
        self.assertEqual(len(printed), len(set(printed)))
        self.assertEqual(sorted(printed), sorted(ci_shards.units()))

    def test_a_shard_without_modules_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_tree(Path(tmp), ["test_a", "test_b"])
            codes = [run_main([str(index), "3"], root)[0] for index in (1, 2, 3)]
            self.assertEqual(sorted(codes), [0, 0, 1])
            code, out, err = run_main(["3", "3"], root)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("no recibe ningún módulo", err)

    def test_a_tree_without_test_modules_fails_every_shard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_tree(Path(tmp), [])
            for index in (1, 2, 3):
                self.assertEqual(run_main([str(index), "3"], root)[0], 1, index)

    def test_a_missing_test_directory_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = run_main(["1", "3"], Path(tmp))
            self.assertEqual((code, out), (1, ""))

    def test_bad_arguments_are_refused_without_output(self):
        for argv in ([], ["1"], ["1", "3", "x"], ["0", "3"], ["4", "3"], ["-1", "3"], ["1", "0"], ["a", "3"], ["1", ""]):
            with self.subTest(argv=argv):
                code, out, err = run_main(argv)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("uso:", err)

    def test_the_script_runs_as_the_workflow_runs_it(self):
        # El workflow lo lanza como `python3 -B tests/ci_shards.py SHARD TOTAL` y espera una línea por unidad.
        done = subprocess.run(  # noqa: S603 - this interpreter and the repository script
            [sys.executable, "-B", "tests/ci_shards.py", "2", str(SHARDS)],
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(done.stdout.splitlines(), ci_shards.assign(ci_shards.units(), SHARDS)[1])
        failed = subprocess.run(
            [sys.executable, "-B", "tests/ci_shards.py", "500", "500"],
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual((failed.returncode, failed.stdout), (1, ""))


if __name__ == "__main__":
    unittest.main()
