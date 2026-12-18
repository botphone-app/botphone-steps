"""The package stands alone: standard library only, nothing from the host."""
import ast
import os
import sys

PKG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "botphone_steps")
OPTIONAL = {"piexif"}  # imported inside the functions that write EXIF; the rest of the package never needs it
FORBIDDEN = {"sqlite3", "socket", "ssl", "http", "urllib", "requests", "ftplib", "smtplib", "ctypes", "multiprocessing"}


def imports(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            yield from (a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and not n.level:
            yield (n.module or "").split(".")[0]


def test_only_the_standard_library_and_itself_are_imported():
    stdlib = set(sys.stdlib_module_names)
    for name in sorted(os.listdir(PKG)):
        if name.endswith(".py"):
            found = set(imports(os.path.join(PKG, name)))
            assert found <= stdlib | OPTIONAL | {"botphone_steps"}, (name, found - stdlib)
            assert not found & FORBIDDEN, (name, found & FORBIDDEN)
