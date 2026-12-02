#!/usr/bin/env python3
"""The backend seam, checked mechanically (IM-302).

Every verb outside the local-only admin set must reach issue storage only
through the backend interface (``lib/backend.py``). This test reads each
handler's source and fails when one imports a storage module, calls a
storage function, or does file I/O of its own -- so a new verb, or an
old habit, cannot quietly reopen a path around the interface.

The rule is derived from the handler sources on disk, never from a list
of "converted" verbs: a handler is checked unless it is named in
LOCAL_ONLY, and LOCAL_ONLY itself is checked against the verbs that
exist.

Run:
    python3 -m unittest tests.test_backend_seam -v
"""

import ast
import inspect
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_DIR = REPO_ROOT / "lib" / "cli"
sys.path.insert(0, str(REPO_ROOT / "lib"))

import backend  # noqa: E402
import backend_local  # noqa: E402

# Verbs that administer the LOCAL store itself -- scaffolding it,
# migrating into it, regenerating its index, sweeping its working tree,
# linting files by path, installing skills, the isolated selftest. They
# have no meaning on another backend and stay off the interface.
LOCAL_ONLY = frozenset({
    "admin_init_project",
    "admin_init_store",
    "admin_install_skills",
    "admin_migrate",
    "admin_reindex",
    "admin_selftest",
    "admin_snapshot",
    "admin_validate",
})

# Modules that ARE the local storage layer. A handler importing one is
# reaching around the interface.
STORAGE_MODULES = frozenset({
    "concurrency", "storescan", "storeresolve", "reindex", "graph",
    "migrate", "backend_local",
})

# Functions that touch storage in modules a handler may otherwise use for
# their pure parts (grammar, parsing, constants, error types).
STORAGE_CALLS = frozenset({
    ("idresolve", "resolve_issue_paths"),
    ("idresolve", "_known_prefixes"),
    ("frontmatter", "read_issue"),
    ("history", "git_log"),
    ("history", "resolve_ref"),
    ("history", "git_show"),
    ("history", "git_pickaxe"),
    ("history", "git_activity"),
    ("reindex_core", "reindex_store"),
    ("reindex_core", "reindex_legacy_dir"),
    ("reindex_core", "parse_frontmatter"),
    ("common", "resolve_store_root"),
})

# File I/O spelled as a method call (pathlib and file objects).
IO_METHODS = frozenset({
    "read_text", "write_text", "read_bytes", "write_bytes", "is_file",
    "is_dir", "exists", "glob", "rglob", "iterdir", "mkdir", "rmdir",
    "unlink", "rename", "replace", "touch", "stat", "lstat", "expanduser",
})
# ...and as an os / os.path / tempfile / subprocess / shutil function.
IO_FUNCTIONS = frozenset({
    ("os", "open"), ("os", "fdopen"), ("os", "access"), ("os", "unlink"),
    ("os", "remove"), ("os", "rename"), ("os", "replace"),
    ("os", "listdir"), ("os", "scandir"), ("os", "walk"), ("os", "stat"),
    ("os", "mkdir"), ("os", "makedirs"),
    ("os.path", "exists"), ("os.path", "isfile"), ("os.path", "isdir"),
    ("os.path", "realpath"),
})
IO_WHOLE_MODULES = frozenset({"tempfile", "subprocess", "shutil"})

# The file I/O a handler legitimately does: reading the caller's INPUT,
# never an issue. Keyed by (handler, function); each entry says why.
INPUT_IO = {
    ("create", "run"):
        "stages --from-file / stdin content before any store is touched",
    ("create", "_build_issue_text"):
        "reads the caller's --from-file body",
}
# `str.replace` and `dict`-style calls share names with path methods; a
# method call on one of these receivers is not file I/O.
_NOT_PATHS = frozenset({"_note", "notecore"})


def handler_names():
    return sorted(
        p.stem for p in CLI_DIR.glob("*.py") if p.stem != "__init__"
    )


def _dotted(node):
    """`a.b.c` for a Name/Attribute chain, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def violations(name, source):
    """The seam violations in one handler's source, as readable strings."""
    tree = ast.parse(source)
    found = []

    # Map local alias -> real module name (``import editcore as _EI``).
    alias = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                alias[a.asname or a.name] = a.name
                # cli/common.py keeps the store-root alias the local-only
                # admin verbs call; no checked handler may call it (below).
                if a.name in STORAGE_MODULES and not (
                        name == "common" and a.name == "storeresolve"):
                    found.append(
                        f"line {node.lineno}: imports storage module "
                        f"`{a.name}`")
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            if node.module in STORAGE_MODULES:
                found.append(
                    f"line {node.lineno}: imports from storage module "
                    f"`{node.module}`")
            for a in node.names:
                alias[a.asname or a.name] = f"{node.module}.{a.name}"
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:  # `from . import common`
                alias[a.asname or a.name] = a.name

    def enclosing(target):
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if any(n is target for n in ast.walk(fn)):
                    return fn.name
        return "<module>"

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        dotted = _dotted(node.func)
        where = None
        if dotted == "open":
            where = "calls open()"
        elif dotted and "." in dotted:
            head, _, attr = dotted.rpartition(".")
            root = head.split(".")[0]
            real = alias.get(root, root)
            real_head = ".".join([real] + head.split(".")[1:])
            if (real_head, attr) in STORAGE_CALLS:
                where = f"calls storage function `{real_head}.{attr}`"
            elif (real_head, attr) in IO_FUNCTIONS:
                where = f"calls `{real_head}.{attr}`"
            elif real in IO_WHOLE_MODULES:
                where = f"calls `{real_head}.{attr}`"
            elif (attr in IO_METHODS and real not in ("os", "errors")
                  and root not in _NOT_PATHS
                  and not (attr == "replace" and _is_str_replace(node))):
                where = f"calls path method `.{attr}()` on `{head}`"
        elif isinstance(node.func, ast.Attribute) \
                and node.func.attr in IO_METHODS \
                and not (node.func.attr == "replace"
                         and _is_str_replace(node)):
            where = f"calls path method `.{node.func.attr}()`"
        if where is None:
            continue
        if (name, enclosing(node)) in INPUT_IO:
            continue
        found.append(f"line {node.lineno}: {where}")
    return found


def _is_str_replace(call):
    """`x.replace(a, b)` with two arguments is the string method; the
    path method takes one."""
    return len(call.args) == 2


class SeamTests(unittest.TestCase):
    def test_every_non_local_handler_stays_on_the_interface(self):
        problems = []
        for name in handler_names():
            if name in LOCAL_ONLY:
                continue
            source = (CLI_DIR / f"{name}.py").read_text(encoding="utf-8")
            for v in violations(name, source):
                problems.append(f"lib/cli/{name}.py {v}")
        self.assertEqual(
            problems, [],
            "handlers must reach storage through lib/backend.py:\n  "
            + "\n  ".join(problems))

    def test_the_local_only_set_names_real_handlers(self):
        # An exemption for a handler that no longer exists is obsolete.
        self.assertEqual(sorted(LOCAL_ONLY - set(handler_names())), [])

    def test_the_local_only_set_is_admin_verbs_only(self):
        self.assertEqual(
            sorted(n for n in LOCAL_ONLY if not n.startswith("admin_")), [])

    def test_the_input_io_allowlist_names_real_functions(self):
        for (name, function) in INPUT_IO:
            tree = ast.parse(
                (CLI_DIR / f"{name}.py").read_text(encoding="utf-8"))
            names = {n.name for n in ast.walk(tree)
                     if isinstance(n, ast.FunctionDef)}
            self.assertIn(function, names, f"{name}.{function}")


class SeamCanBiteTests(unittest.TestCase):
    """The check must fail on each shape it exists to refuse."""

    def assertFlags(self, source, needle, name="verb"):
        got = violations(name, source)
        self.assertTrue(any(needle in v for v in got), got)

    def test_storage_module_import(self):
        self.assertFlags("import concurrency\n", "storage module")

    def test_storage_module_from_import(self):
        self.assertFlags("from storescan import iter_issue_files\n",
                         "storage module")

    def test_storage_function_through_an_alias(self):
        self.assertFlags(
            "import idresolve as _ir\n"
            "def run(a):\n    return _ir.resolve_issue_paths(a, None, None)\n",
            "idresolve.resolve_issue_paths")

    def test_direct_issue_read(self):
        self.assertFlags(
            "import frontmatter\n"
            "def run(p):\n    return frontmatter.read_issue(p)\n",
            "frontmatter.read_issue")

    def test_direct_git_history_call(self):
        self.assertFlags(
            "import history\n"
            "def run(s):\n    return history.git_log(s, 'IM/IM-001.md')\n",
            "history.git_log")

    def test_the_store_root_alias(self):
        self.assertFlags(
            "from . import common\n"
            "def run(a):\n    return common.resolve_store_root(a, None)\n",
            "common.resolve_store_root")

    def test_open_call(self):
        self.assertFlags("def run(p):\n    return open(p).read()\n", "open()")

    def test_path_method(self):
        self.assertFlags("def run(p):\n    return p.read_text()\n",
                         "read_text")

    def test_path_existence_check(self):
        self.assertFlags("def run(be):\n    return be.store_root.is_dir()\n",
                         "is_dir")

    def test_subprocess_call(self):
        self.assertFlags(
            "import subprocess\n"
            "def run():\n    subprocess.run(['git', 'log'])\n",
            "subprocess.run")

    def test_pure_uses_pass(self):
        source = (
            "import idresolve\nimport frontmatter\nimport history\n"
            "from . import common\n"
            "def run(args):\n"
            "    be = common.open_backend(args.store)\n"
            "    r = be.resolve(args.id)\n"
            "    rec = be.get(r.id)\n"
            "    idresolve.split_id(args.id)\n"
            "    frontmatter.get_field(rec.fm_lines, 'status')\n"
            "    history.rel_path_for(r.id)\n"
            "    return 'a-b'.replace('-', '_')\n"
        )
        self.assertEqual(violations("verb", source), [])

    def test_input_io_is_allowed_only_in_the_named_function(self):
        source = "def run(p):\n    return open(p).read()\n"
        self.assertEqual(violations("create", source), [])
        self.assertNotEqual(violations("edit", source), [])


class InterfaceCompletenessTests(unittest.TestCase):
    def test_the_local_backend_implements_every_operation(self):
        declared = {
            n for n, v in vars(backend.Backend).items()
            if callable(v) and not n.startswith("_")
        }
        missing = sorted(
            n for n in declared
            if getattr(backend_local.LocalBackend, n)
            is getattr(backend.Backend, n)
        )
        self.assertEqual(missing, [])

    def test_the_base_interface_implements_nothing(self):
        # backend.Backend is the contract, not a fallback: a backend that
        # forgets an operation fails loudly instead of inheriting one.
        base = backend.Backend()
        for name, fn in vars(backend.Backend).items():
            if not callable(fn) or name.startswith("_"):
                continue
            required = [
                p for p in inspect.signature(fn).parameters.values()
                if p.name != "self" and p.default is inspect.Parameter.empty
                and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
            ]
            kwargs = {p.name: None for p in required}
            with self.assertRaises(NotImplementedError, msg=name):
                getattr(base, name)(**kwargs)


if __name__ == "__main__":
    unittest.main()
