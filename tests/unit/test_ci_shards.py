"""El reparto de las pruebas unitarias entre shards cubre cada módulo exactamente una vez (#338)."""
import contextlib
import importlib.util
import io
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

# isort: split
from tests import ci_shards

SHARDS = 4  # shards del workflow unit.yml (#500); `test_the_workflow_matrix_has_this_many_shards` lo comprueba
SCRIPT = ROOT / "tests" / "ci_shards.py"
TOTALS = range(1, 7)


STUB = "import unittest\n\n\nclass StubTest(unittest.TestCase):\n    def test_stub(self):\n        pass\n"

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

    def test_the_slowest_modules_are_spread_over_different_shards(self):
        shards = ci_shards.assign(ci_shards.discover(), SHARDS)
        heaviest = sorted(ci_shards.WEIGHTS, key=lambda n: -ci_shards.WEIGHTS[n])[:3]
        homes = [next(i for i, shard in enumerate(shards) if name in shard) for name in heaviest]
        self.assertEqual(len(set(homes)), 3, f"los tres módulos más lentos comparten shard: {heaviest}")

    def test_the_shards_are_balanced(self):
        shards = ci_shards.assign(ci_shards.discover(), SHARDS)
        loads = [ci_shards.weight(shard) for shard in shards]
        # El módulo más lento no se parte: su shard no puede bajar de ese peso. Los demás shards quedan a menos de un
        # módulo pequeño de distancia entre sí.
        slowest = max(ci_shards.WEIGHTS, key=ci_shards.WEIGHTS.get)
        home = next(i for i, shard in enumerate(shards) if slowest in shard)
        others = [load for i, load in enumerate(loads) if i != home]
        self.assertLessEqual(max(others) - min(others), ci_shards.DEFAULT_WEIGHT, loads)
        # Ningún shard pasa de 1/SHARDS de la suite más un 5 %, salvo el del módulo más lento si este pesa más que eso.
        self.assertLessEqual(max(loads), max(sum(loads) / SHARDS * 1.05, ci_shards.WEIGHTS[slowest]), loads)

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


class CommandLineTest(unittest.TestCase):
    def test_each_shard_prints_its_modules_and_together_they_print_the_suite(self):
        printed = []
        for index in range(1, SHARDS + 1):
            code, out, err = run_main([str(index), str(SHARDS)])
            self.assertEqual((code, err), (0, ""), index)
            lines = out.splitlines()
            self.assertTrue(lines)
            printed.extend(lines)
        self.assertEqual(len(printed), len(set(printed)))
        self.assertEqual(sorted(printed), ci_shards.discover())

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
        # El workflow lo lanza como `python3 -B tests/ci_shards.py SHARD TOTAL` y espera una línea por módulo.
        done = subprocess.run(  # noqa: S603 - this interpreter and the repository script
            [sys.executable, "-B", "tests/ci_shards.py", "2", str(SHARDS)],
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(done.stdout.splitlines(), ci_shards.assign(ci_shards.discover(), SHARDS)[1])
        failed = subprocess.run(
            [sys.executable, "-B", "tests/ci_shards.py", "500", "500"],
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual((failed.returncode, failed.stdout), (1, ""))


if __name__ == "__main__":
    unittest.main()
