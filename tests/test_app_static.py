import ast
import builtins
import pathlib
import symtable
import unittest

import guardia_energia.app as app
from guardia_energia.core.power import PROFILES
from guardia_energia.i18n import LANG_EN, profile_label, set_language

SRC_ROOT = pathlib.Path(app.__file__).resolve().parent


def _undefined_globals(path):
    """Return sorted global names referenced in path that are neither builtins nor defined."""
    source = path.read_text(encoding="utf-8")
    table = symtable.symtable(source, str(path), "exec")

    defined = set(dir(builtins)) | {
        "__name__", "__file__", "__doc__", "__package__", "__spec__", "__builtins__",
        "__annotations__",
    }

    def collect(tbl, enclosing=None):
        bindings = set()
        for sym in tbl.get_symbols():
            if sym.is_assigned() or sym.is_imported() or sym.is_parameter() or sym.is_namespace():
                bindings.add(sym.get_name())
        is_module = tbl.get_type() == "module"
        if is_module:
            defined.update(bindings)
            local_visible = set()
        else:
            local_visible = set(enclosing or ()) | bindings

        undefined = set()
        for sym in tbl.get_symbols():
            name = sym.get_name()
            if sym.is_referenced() and sym.is_global() and not sym.is_assigned() and not sym.is_imported():
                if name not in defined and name not in local_visible:
                    undefined.add(name)
        for child in tbl.get_children():
            undefined |= collect(child, local_visible)
        return undefined

    return sorted(collect(table))


class TestAppStatic(unittest.TestCase):
    def test_profile_label_maps(self):
        set_language(LANG_EN)
        self.assertTrue(hasattr(app, "PROFILE_LABELS"), "app must define PROFILE_LABELS")
        self.assertTrue(hasattr(app, "LABEL_TO_PROFILE"), "app must define LABEL_TO_PROFILE")
        for profile in PROFILES:
            self.assertIn(profile, app.PROFILE_LABELS)
            self.assertEqual(app.PROFILE_LABELS[profile], profile_label(profile))
        self.assertEqual(len(app.LABEL_TO_PROFILE), len(app.PROFILE_LABELS))
        for profile, label in app.PROFILE_LABELS.items():
            self.assertEqual(app.LABEL_TO_PROFILE[label], profile)

    def test_app_ast_syntax(self):
        ast.parse((SRC_ROOT / "app.py").read_text(encoding="utf-8"))

    def test_no_undefined_global_names(self):
        files = [SRC_ROOT / "app.py"] + sorted((SRC_ROOT / "core").glob("*.py"))
        self.assertGreater(len(files), 1)
        problems = {}
        for path in files:
            if path.name == "__init__.py":
                continue
            missing = _undefined_globals(path)
            if missing:
                problems[path.name] = missing
        self.assertEqual(problems, {}, f"undefined globals: {problems}")


if __name__ == "__main__":
    unittest.main()
