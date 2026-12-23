"""El reparto de las pruebas unitarias entre shards cubre cada módulo exactamente una vez (#338)."""
import contextlib
import fnmatch
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests import ci_shards

SCRIPT = ROOT / "tests" / "ci_shards.py"
TOTALS = range(1, 7)


def fake_tree(root: Path, names: list[str]) -> Path:
    """Crea `tests/unit/<nombre>.py` vacíos bajo `root` y devuelve `root`."""
    unit = root / "tests" / "unit"
    unit.mkdir(parents=True)
    for name in names:
        (unit / f"{name}.py").write_text("", encoding="utf-8")
    return root


def unittest_modules(root: Path) -> list[str]:
    """Módulos `test*.py` de `tests/unit` según la regla de `unittest discover`, sin usar `ci_shards`.

    Los archivos se toman por el patrón; una subcarpeta solo se recorre si es un paquete (tiene `__init__.py`).
    """
    names = []
    base = root / "tests" / "unit"
    for directory, subdirs, files in os.walk(base):
        subdirs[:] = [name for name in subdirs if (Path(directory) / name / "__init__.py").is_file()]
        for file in files:
            if fnmatch.fnmatchcase(file, "test*.py"):
                relative = (Path(directory) / file).relative_to(root).with_suffix("")
                names.append(".".join(relative.parts))
    return sorted(names)


def run_main(argv: list[str], root: Path = ROOT) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ci_shards.main(argv, root)
    return code, out.getvalue(), err.getvalue()


class DiscoveryTest(unittest.TestCase):
    def test_discovers_every_test_module_of_the_suite(self):
        expected = unittest_modules(ROOT)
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
            self.assertEqual(ci_shards.discover(root), ["tests.unit.test_a", "tests.unit.test_b"])
            (root / "tests" / "unit" / "test_new_feature.py").write_text("", encoding="utf-8")
            self.assertEqual(
                ci_shards.discover(root),
                ["tests.unit.test_a", "tests.unit.test_b", "tests.unit.test_new_feature"],
            )

    def test_modules_of_subpackages_are_discovered_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fake_tree(Path(tmp), ["test_a"])
            sub = root / "tests" / "unit" / "nested"
            deeper = sub / "deeper"
            deeper.mkdir(parents=True)
            for package in (sub, deeper):
                (package / "__init__.py").write_text("", encoding="utf-8")
            (sub / "test_deep.py").write_text("", encoding="utf-8")
            (deeper / "test_deepest.py").write_text("", encoding="utf-8")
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
            (plain / "test_hidden.py").write_text("", encoding="utf-8")
            # Con `__init__.py` solo en la subcarpeta, la carpeta intermedia sin él corta el recorrido.
            (nested / "__init__.py").write_text("", encoding="utf-8")
            (nested / "test_hidden_too.py").write_text("", encoding="utf-8")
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

    def test_the_three_shards_of_the_workflow_all_receive_modules(self):
        for shard in ci_shards.assign(ci_shards.discover(), 3):
            self.assertTrue(shard)

    def test_the_split_does_not_depend_on_the_order_modules_are_listed(self):
        modules = ci_shards.discover()
        expected = ci_shards.assign(modules, 3)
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
            self.assertEqual(ci_shards.assign(reordered, 3), expected, label)
        self.assertEqual(ci_shards.assign(modules, 3), expected)

    def test_a_new_module_lands_in_exactly_one_shard(self):
        modules = ci_shards.discover() + ["tests.unit.test_zz_new_feature"]
        shards = ci_shards.assign(modules, 3)
        self.assertEqual(sum("tests.unit.test_zz_new_feature" in shard for shard in shards), 1)
        self.assertEqual(sorted(name for shard in shards for name in shard), sorted(modules))

    def test_the_slowest_modules_are_spread_over_different_shards(self):
        shards = ci_shards.assign(ci_shards.discover(), 3)
        heaviest = sorted(ci_shards.WEIGHTS, key=lambda n: -ci_shards.WEIGHTS[n])[:3]
        homes = [next(i for i, shard in enumerate(shards) if name in shard) for name in heaviest]
        self.assertEqual(len(set(homes)), 3, f"los tres módulos más lentos comparten shard: {heaviest}")

    def test_the_shards_are_balanced(self):
        shards = ci_shards.assign(ci_shards.discover(), 3)
        loads = [ci_shards.weight(shard) for shard in shards]
        self.assertLessEqual(max(loads) - min(loads), ci_shards.DEFAULT_WEIGHT, loads)
        # Ningún shard pasa de 1/3 de la suite más un 5 %: es lo que acorta el job de 26-30 min.
        self.assertLessEqual(max(loads), sum(loads) / 3 * 1.05, loads)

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
        for index in (1, 2, 3):
            code, out, err = run_main([str(index), "3"])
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
        done = subprocess.run(  # noqa: S603 - this interpreter, fixed script, no shell
            [sys.executable, "-B", "tests/ci_shards.py", "2", "3"],
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(done.stdout.splitlines(), ci_shards.assign(ci_shards.discover(), 3)[1])
        failed = subprocess.run(  # noqa: S603 - this interpreter, fixed script, no shell
            [sys.executable, "-B", "tests/ci_shards.py", "500", "500"],
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual((failed.returncode, failed.stdout), (1, ""))


if __name__ == "__main__":
    unittest.main()
