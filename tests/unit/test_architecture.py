"""Enforce the package boundaries without importing application modules or running a service."""

import ast
import unittest
from graphlib import TopologicalSorter
from importlib.util import resolve_name

from tests import ROOT

SOURCE = ROOT / "src"
LAYERS = {
    "core": set(),
    "manuscript": {"core"},
    "providers": {"core"},
    "review": {"core", "manuscript"},
    "editor": {"core", "manuscript", "providers", "review"},
    "research": {"core", "manuscript", "providers", "review"},
    "api": {"core", "manuscript", "providers", "review", "editor", "research"},
    "cli": {"core", "manuscript", "providers", "review", "editor", "research", "api"},
    "__main__": {"cli"},
}


def imports(path, base):
    """Include local imports inside methods, including imports of package siblings."""
    package = ".".join(path.parent.relative_to(base).parts)
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield module + "." + alias.name


def module_name(path):
    return ".".join(path.relative_to(SOURCE).with_suffix("").parts).removesuffix(".__init__")


class Dependencies(unittest.TestCase):
    def test_import_graph_is_acyclic_and_respects_layers(self):
        modules = {module_name(p): p for p in (SOURCE / "polya").rglob("*.py")}
        graph = TopologicalSorter()
        for module, path in modules.items():
            layer = module.split(".")[1] if "." in module else None
            if layer:
                self.assertIn(layer, LAYERS, module)
            graph.add(module)
            for name in imports(path, SOURCE):
                self.assertNotEqual(name.split(".")[0], "tests", module)
                if not name.startswith("polya."):
                    continue
                dependency = name if name in modules else name.rpartition(".")[0]
                self.assertIn(dependency, modules, module)
                graph.add(module, dependency)
                other = dependency.split(".")[1] if "." in dependency else None
                if other and other != layer:
                    self.assertIn(other, LAYERS.get(layer, set()), f"{module} imports {dependency}")
        graph.prepare()  # raises CycleError with the offending chain

    def test_no_test_case_imports_another_test_module(self):
        for path in (ROOT / "tests").rglob("*.py"):
            for name in imports(path, ROOT):
                parts = name.split(".")
                if parts[0] == "tests" or parts[0].startswith("test_"):
                    self.assertFalse(any(part.startswith("test_") for part in parts), f"{path.name} imports {name}")
