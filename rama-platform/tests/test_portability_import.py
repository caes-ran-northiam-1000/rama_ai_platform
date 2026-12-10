"""The portability jobs module must resolve its Sydney worker import to a real module."""
import ast
import os


BACKEND_PKG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "backend", "rama_server")
JOBS = os.path.join(BACKEND_PKG, "v4", "portability", "jobs.py")


def test_sydney_worker_import_resolves_to_existing_module():
    with open(JOBS, encoding="utf-8") as source:
        tree = ast.parse(source.read())
    imports = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module == "sydney.platform_hardening.sydney_workers"
    ]
    assert imports, "expected the current_job import in portability/jobs.py"
    package_parts = ["rama_server", "v4", "portability"]
    for node in imports:
        assert node.level >= 1
        base = package_parts[: len(package_parts) - (node.level - 1)]
        target = ".".join(base + [node.module])
        path = os.path.join(BACKEND_PKG, *target.split(".")[1:]) + ".py"
        assert os.path.isfile(path), f"{target} does not resolve to a module"
