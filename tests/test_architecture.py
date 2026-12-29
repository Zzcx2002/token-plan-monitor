"""Automated architecture and layer-isolation guard tests."""
from __future__ import annotations

import ast
import builtins
import pathlib
import re
import symtable
import sys
import tomllib
from types import SimpleNamespace

import pytest

SRC_ROOT = pathlib.Path(__file__).resolve().parents[1] / "src" / "token_plan_monitor"


def _module_name(path: pathlib.Path) -> str:
    rel = path.relative_to(SRC_ROOT).as_posix()
    mod = "token_plan_monitor." + rel[:-3].replace("/", ".")
    if mod.endswith(".__init__"):
        mod = mod[:-9]
    return mod


def _resolve_import_from(current_mod: str, path: pathlib.Path, node: ast.ImportFrom) -> str | None:
    if node.level == 0:
        return node.module
    pkg = current_mod.split(".") if path.name == "__init__.py" else current_mod.split(".")[:-1]
    up = node.level - 1
    if up > len(pkg):
        return None
    base = pkg[: len(pkg) - up]
    if node.module:
        base += node.module.split(".")
    return ".".join(base)


def _subpackage(mod: str) -> str:
    parts = mod.split(".")
    return parts[1] if len(parts) >= 2 and parts[1] in {"core", "providers", "agent", "metered", "ui_tk", "macos"} else ""


def _all_source_files() -> list[pathlib.Path]:
    return sorted(SRC_ROOT.rglob("*.py"))


def test_zero_import_cycles() -> None:
    files = _all_source_files()
    mods = {_module_name(p): p for p in files}
    graph: dict[str, set[str]] = {m: set() for m in mods}

    for mod, path in mods.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                target = _resolve_import_from(mod, path, node)
                if target in mods:
                    graph[mod].add(target)
                elif target:
                    for alias in node.names:
                        cand = f"{target}.{alias.name}"
                        if cand in mods:
                            graph[mod].add(cand)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in mods:
                        graph[mod].add(alias.name)

    visited: set[str] = set()
    active: set[str] = set()
    cycles: list[list[str]] = []

    def dfs(node: str, trail: list[str]) -> None:
        visited.add(node)
        active.add(node)
        for nxt in sorted(graph[node]):
            if nxt in active:
                cycles.append(trail[trail.index(nxt) :] + [nxt])
            elif nxt not in visited:
                dfs(nxt, trail + [nxt])
        active.remove(node)

    for mod in sorted(graph):
        if mod not in visited:
            dfs(mod, [mod])

    assert cycles == [], f"Import cycles detected: {cycles}"


def test_strict_layer_boundaries() -> None:
    violations: list[str] = []
    non_ui_pkgs = {"core", "providers", "agent", "metered"}

    for path in _all_source_files():
        mod = _module_name(path)
        pkg = _subpackage(mod)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.ImportFrom):
                resolved = _resolve_import_from(mod, path, node)
                if resolved:
                    targets.append(resolved)
            elif isinstance(node, ast.Import):
                targets.extend(alias.name for alias in node.names)

            for target in targets:
                top = target.split(".")[0]
                if top == "tests":
                    violations.append(f"{mod} -> {target}")
                target_pkg = _subpackage(target) if target.startswith("token_plan_monitor.") else ""
                if pkg in non_ui_pkgs or mod == "token_plan_monitor.runtime":
                    if target_pkg in {"ui_tk", "macos"} or top in {
                        "tkinter", "AppKit", "Quartz", "pystray", "UserNotifications",
                    }:
                        violations.append(f"{mod} -> {target}")
                    if top in {"Foundation", "objc"} and mod != "token_plan_monitor.core.macos_keychain":
                        violations.append(f"{mod} -> {target}")
                    if top == "winreg" and mod != "token_plan_monitor.core.appearance":
                        violations.append(f"{mod} -> {target}")
                if pkg == "ui_tk":
                    if target_pkg == "macos" or top in {
                        "AppKit", "Foundation", "Quartz", "objc", "UserNotifications",
                    }:
                        violations.append(f"{mod} -> {target}")
                if pkg == "macos":
                    if target_pkg == "ui_tk" or top in {"tkinter", "pystray", "winreg"}:
                        violations.append(f"{mod} -> {target}")
                if pkg == "agent" and target_pkg == "metered":
                    violations.append(f"{mod} -> {target}")
                if pkg == "metered" and target_pkg == "agent":
                    violations.append(f"{mod} -> {target}")

    assert violations == [], f"Layer violations: {violations}"


def test_core_to_metered_dependency_contract() -> None:
    """core is the lower layer: exactly ONE core -> metered edge may exist.

    D6: MeteredStorageMixin composition in core/storage.py is the sanctioned
    seam (Storage composes metered behavior; every other metered need reaches
    core, never the reverse). KEYRING_SERVICE moved to core/secrets_keys.py so
    this edge carries the mixin alone. Any NEW core -> metered import must
    either be eliminated or explicitly approved by widening the allowlist
    below with a comment justifying it.
    """
    allowed = {("token_plan_monitor.core.storage", "token_plan_monitor.metered.storage")}
    edges: set[tuple[str, str]] = set()
    for path in _all_source_files():
        mod = _module_name(path)
        if _subpackage(mod) != "core":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.ImportFrom):
                resolved = _resolve_import_from(mod, path, node)
                if resolved:
                    targets.append(resolved)
            elif isinstance(node, ast.Import):
                targets.extend(alias.name for alias in node.names)
            for target in targets:
                if target.startswith("token_plan_monitor.metered"):
                    edges.add((mod, target))
    assert edges <= allowed, (
        f"core -> metered imports outside the sanctioned seam: {sorted(edges - allowed)}"
    )


def test_core_never_imports_agent() -> None:
    """core is the lower layer: core/**/*.py must have ZERO imports to agent/agent.*."""
    edges: set[tuple[str, str]] = set()
    for path in _all_source_files():
        mod = _module_name(path)
        if _subpackage(mod) != "core":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.ImportFrom):
                resolved = _resolve_import_from(mod, path, node)
                if resolved:
                    targets.append(resolved)
                    for alias in node.names:
                        if alias.name != "*":
                            targets.append(f"{resolved}.{alias.name}")
            elif isinstance(node, ast.Import):
                targets.extend(alias.name for alias in node.names)
            for target in targets:
                if (
                    target == "token_plan_monitor.agent"
                    or target.startswith("token_plan_monitor.agent.")
                    or target == "agent"
                    or target.startswith("agent.")
                ):
                    edges.add((mod, target))
    assert edges == set(), f"Forbidden core -> agent imports: {sorted(edges)}"


def test_stdlib_only_low_level_core_modules() -> None:
    stdlib = sys.stdlib_module_names
    for rel in ("core/process_utils.py", "core/agent_log_common.py", "core/agent_prefs.py"):
        path = SRC_ROOT / rel
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        bad: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.level > 0 or (node.module and node.module.split(".")[0] not in stdlib):
                    bad.append(f"from {'.' * node.level}{node.module or ''}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] not in stdlib:
                        bad.append(alias.name)
        assert bad == [], f"{rel} must stay stdlib-only, found: {bad}"


def test_file_line_count_cap() -> None:
    oversized = []
    for path in _all_source_files():
        lines = len(path.read_text(encoding="utf-8").splitlines())
        if lines > 700:
            oversized.append((path.relative_to(SRC_ROOT).as_posix(), lines))
    assert oversized == [], f"Files exceeding 700 LOC: {oversized}"


def test_clean_package_layout_and_no_cross_subpackage_private_imports() -> None:
    top_files = sorted(p.name for p in SRC_ROOT.iterdir() if p.is_file() and p.suffix == ".py")
    assert top_files == ["__init__.py", "__main__.py", "runtime.py"]

    top_dirs = sorted(p.name for p in SRC_ROOT.iterdir() if p.is_dir() and p.name != "__pycache__")
    assert top_dirs == ["agent", "core", "macos", "metered", "providers", "ui_tk"]
    assert not (SRC_ROOT / "macos" / "preview").exists()

    priv_cross: list[tuple[str, str, str]] = []
    for path in _all_source_files():
        mod = _module_name(path)
        pkg = _subpackage(mod)
        if not pkg:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                target = _resolve_import_from(mod, path, node)
                if not target or not target.startswith("token_plan_monitor."):
                    continue
                target_pkg = _subpackage(target)
                if target_pkg and target_pkg != pkg:
                    for alias in node.names:
                        if alias.name.startswith("_") and not alias.name.startswith("__"):
                            priv_cross.append((mod, target, alias.name))
    assert priv_cross == [], f"Cross-subpackage private imports: {priv_cross}"


def test_no_undefined_globals_via_symtable() -> None:
    allowed_builtins = set(dir(builtins)) | {
        "__name__",
        "__file__",
        "__annotations__",
        "__package__",
        "__doc__",
        "__class__",
    }
    issues: list[tuple[str, str, str]] = []

    def walk_table(tbl: symtable.SymbolTable, module_defs: set[str], rel: str) -> None:
        for sym in tbl.get_symbols():
            if (
                sym.is_global()
                and sym.is_referenced()
                and not sym.is_assigned()
                and not sym.is_imported()
                and not sym.is_parameter()
            ):
                name = sym.get_name()
                if name not in module_defs and name not in allowed_builtins:
                    issues.append((rel, tbl.get_name(), name))
        for child in tbl.get_children():
            walk_table(child, module_defs, rel)

    repo_root = SRC_ROOT.parents[1]
    targets = _all_source_files() + sorted((repo_root / "scripts").glob("*.py"))
    for path in targets:
        rel = path.relative_to(repo_root).as_posix()
        table = symtable.symtable(path.read_text(encoding="utf-8"), str(path), "exec")
        module_defs = {
            sym.get_name()
            for sym in table.get_symbols()
            if sym.is_assigned() or sym.is_imported() or sym.is_declared_global()
        }
        walk_table(table, module_defs, rel)

    assert issues == [], f"Undefined global symbols: {issues}"


def test_monitor_ui_uses_composition_not_mixins() -> None:
    for rel in ("ui_tk/ui.py", "macos/ui.py"):
        path = SRC_ROOT / rel
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        cls = next(
            node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "MonitorUI"
        )
        assert cls.bases == [], f"{rel} MonitorUI must not inherit Mixins: {cls.bases}"


def test_ui_controller_delegation_semantics() -> None:
    from token_plan_monitor.core.controller_base import UiController

    assert "__getattribute__" not in UiController.__dict__

    class AlphaController(UiController):
        def greet(self) -> str:
            return f"hi:{self._ui.name}"

        def call_helper(self) -> str:
            return self._ui._helper()

        def _helper(self) -> str:
            return "default"

    class Host:
        def __init__(self) -> None:
            self.name = "world"
            self.alpha = AlphaController(self)
            self._controllers = (self.alpha,)

        def __getattr__(self, name: str):
            for ctrl in object.__getattribute__(self, "_controllers"):
                if hasattr(type(ctrl), name):
                    return getattr(ctrl, name)
            raise AttributeError(name)

    host = Host()
    assert host.alpha.ui is host
    assert host.greet() == "hi:world"
    assert host.call_helper() == "default"
    host._helper = lambda: "patched"
    assert host.call_helper() == "patched"
    with pytest.raises(AttributeError):
        _ = host.alpha.name
    with pytest.raises(AttributeError):
        _ = host.nonexistent_member

    stub = SimpleNamespace(name="stub")
    assert AlphaController(stub).greet() == "hi:stub"


def test_all_internal_imports_resolve() -> None:
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    tests_root = repo_root / "tests"
    mods: dict[str, pathlib.Path] = {}
    for base, prefix in ((SRC_ROOT, "token_plan_monitor"), (tests_root, "tests")):
        for path in base.rglob("*.py"):
            rel = path.relative_to(base).as_posix()
            mod = f"{prefix}.{rel[:-3].replace('/', '.')}"
            if mod.endswith(".__init__"):
                mod = mod[:-9]
            mods[mod] = path

    exports: dict[str, set[str]] = {}
    for mod, path in mods.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        names: set[str] = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    for n in ast.walk(tgt):
                        if isinstance(n, ast.Name):
                            names.add(n.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names.add(node.target.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    names.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, (ast.If, ast.Try)):
                for sub in ast.walk(node):
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        names.add(sub.name)
                    elif isinstance(sub, ast.Assign):
                        for tgt in sub.targets:
                            if isinstance(tgt, ast.Name):
                                names.add(tgt.id)
                    elif isinstance(sub, (ast.Import, ast.ImportFrom)):
                        for alias in sub.names:
                            names.add(alias.asname or alias.name.split(".")[0])
        exports[mod] = names

    all_files = sorted(
        list((repo_root / "src").rglob("*.py"))
        + list(tests_root.rglob("*.py"))
        + list((repo_root / "scripts").rglob("*.py"))
        + [repo_root / "setup_macos.py"]
    )
    errors: list[str] = []
    for path in all_files:
        rel = path.relative_to(repo_root).as_posix()
        if path.is_relative_to(SRC_ROOT):
            cur_mod = _module_name(path)
            is_init = path.name == "__init__.py"
        elif path.is_relative_to(tests_root):
            r = path.relative_to(tests_root).as_posix()
            cur_mod = "tests." + r[:-3].replace("/", ".")
            if cur_mod.endswith(".__init__"):
                cur_mod = cur_mod[:-9]
            is_init = path.name == "__init__.py"
        else:
            cur_mod = path.stem
            is_init = False

        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    pkg = cur_mod.split(".") if is_init else cur_mod.split(".")[:-1]
                    up = node.level - 1
                    if up >= len(pkg):
                        errors.append(f"{rel}:{node.lineno} relative escape level={node.level} mod={node.module}")
                        continue
                    base = pkg[: len(pkg) - up]
                    if node.module:
                        base += node.module.split(".")
                    target = ".".join(base)
                else:
                    target = node.module or ""
                if target.startswith(("token_plan_monitor", "tests")):
                    if target not in mods:
                        errors.append(f"{rel}:{node.lineno} missing module {target}")
                    else:
                        for alias in node.names:
                            if alias.name == "*":
                                continue
                            if alias.name not in exports[target] and f"{target}.{alias.name}" not in mods:
                                errors.append(f"{rel}:{node.lineno} missing symbol {target}.{alias.name}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(("token_plan_monitor", "tests")) and alias.name not in mods:
                        errors.append(f"{rel}:{node.lineno} missing import {alias.name}")

    assert errors == [], f"Broken internal imports: {errors}"


def test_ui_src_zero_getattr_reliance_and_valid_controller_methods() -> None:
    """Verify ui_tk/ui.py has no __getattr__, src/{ui_tk,macos} never rely on MonitorUI.__getattr__,
    and every explicit .<ctrl>.<member> call targets an attribute defined on that controller hierarchy.
    """
    ui_tk_tree = ast.parse((SRC_ROOT / "ui_tk" / "ui.py").read_text(encoding="utf-8"))
    ui_tk_cls = next(
        n for n in ui_tk_tree.body if isinstance(n, ast.ClassDef) and n.name == "MonitorUI"
    )
    ui_tk_defs = {it.name for it in ui_tk_cls.body if isinstance(it, ast.FunctionDef)}
    assert "__getattr__" not in ui_tk_defs, "ui_tk/ui.py MonitorUI must not define __getattr__"
    assert {"run", "shutdown"} <= ui_tk_defs, "ui_tk/ui.py MonitorUI must expose explicit run/shutdown"

    specs = (
        (
            "ui_tk",
            (
                ("ThemeController", "theme_ctrl"),
                ("PopupController", "popup_ctrl"),
                ("ClaudeUiController", "claude_ctrl"),
                ("CodexUiController", "codex_ctrl"),
                ("GenericHookupUiController", "hookup_ctrl"),
                ("TrayController", "tray_ctrl"),
                ("EventsController", "events_ctrl"),
                ("LifecycleController", "lifecycle_ctrl"),
            ),
        ),
        (
            "macos",
            (
                ("AgentIslandController", "island_ctrl"),
                ("AgentDetailsController", "agent_details_ctrl"),
                ("DetailsWindowController", "details_ctrl"),
                ("HistoryWindowController", "history_ctrl"),
                ("CardWindowController", "card_ctrl"),
                ("SettingsWindowController", "settings_ctrl"),
                ("AgentSettingsController", "agent_settings_ctrl"),
                ("MeteredSettingsController", "metered_settings_ctrl"),
                ("ClaudeSettingsController", "claude_ctrl"),
                ("CodexSettingsController", "codex_ctrl"),
                ("GenericHookupSettingsController", "hookup_ctrl"),
                ("TokenStatsWindowController", "token_stats_ctrl"),
            ),
        ),
    )

    getattr_violations: list[str] = []
    invalid_ctrl_refs: list[str] = []

    for pkg, ctrl_specs in specs:
        pkg_dir = SRC_ROOT / pkg
        classes: dict[str, tuple[set[str], list[str]]] = {}
        for p in list(pkg_dir.glob("*.py")) + [SRC_ROOT / "core" / "controller_base.py"]:
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            for n in tree.body:
                if isinstance(n, ast.ClassDef):
                    members: set[str] = set()
                    for it in n.body:
                        if isinstance(it, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            members.add(it.name)
                            # Collect instance attributes assigned on self inside methods
                            for sub in ast.walk(it):
                                if isinstance(sub, ast.Assign):
                                    for tgt in sub.targets:
                                        if (
                                            isinstance(tgt, ast.Attribute)
                                            and isinstance(tgt.value, ast.Name)
                                            and tgt.value.id == "self"
                                        ):
                                            members.add(tgt.attr)
                                elif (
                                    isinstance(sub, ast.AnnAssign)
                                    and isinstance(sub.target, ast.Attribute)
                                    and isinstance(sub.target.value, ast.Name)
                                    and sub.target.value.id == "self"
                                ):
                                    members.add(sub.target.attr)
                        elif isinstance(it, ast.Assign):
                            for tgt in it.targets:
                                if isinstance(tgt, ast.Name):
                                    members.add(tgt.id)
                        elif isinstance(it, ast.AnnAssign) and isinstance(it.target, ast.Name):
                            members.add(it.target.id)
                    bases = [b.id for b in n.bases if isinstance(b, ast.Name)]
                    classes[n.name] = (members, bases)

        def _resolve(
            cn: str,
            cls_map: dict[str, tuple[set[str], list[str]]] = classes,
            seen: set[str] | None = None,
        ) -> set[str]:
            seen = seen or set()
            if cn in seen or cn not in cls_map:
                return set()
            seen.add(cn)
            m, bases = cls_map[cn]
            out = set(m)
            for b in bases:
                out |= _resolve(b, cls_map, seen)
            return out

        ui_tree = ast.parse((pkg_dir / "ui.py").read_text(encoding="utf-8"))
        ui_cls = next(
            n for n in ui_tree.body if isinstance(n, ast.ClassDef) and n.name == "MonitorUI"
        )
        ui_methods = {it.name for it in ui_cls.body if isinstance(it, ast.FunctionDef)}

        ctrl_by_attr = {attr: _resolve(cn) for cn, attr in ctrl_specs}
        ctrl_only_methods: dict[str, list[str]] = {}
        for cn, attr in ctrl_specs:
            for m in _resolve(cn):
                if not m.startswith("__") and m not in ui_methods:
                    ctrl_only_methods.setdefault(m, []).append(attr)
        unique_ctrl_methods = {m: attrs[0] for m, attrs in ctrl_only_methods.items() if len(attrs) == 1}

        for p in sorted(pkg_dir.glob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))

            class _Checker(ast.NodeVisitor):
                def __init__(
                    self,
                    pkg_name: str,
                    file_name: str,
                    ctrl_map: dict[str, set[str]],
                    unique_map: dict[str, str],
                ) -> None:
                    self.cls: str | None = None
                    self._pkg = pkg_name
                    self._file = file_name
                    self._ctrl_map = ctrl_map
                    self._unique_map = unique_map

                def visit_ClassDef(self, node: ast.ClassDef) -> None:
                    prev = self.cls
                    self.cls = node.name
                    self.generic_visit(node)
                    self.cls = prev

                def visit_Attribute(self, node: ast.Attribute) -> None:
                    val = node.value
                    # (b) Validate explicit .<ctrl_attr>.<member> references
                    if isinstance(val, ast.Attribute) and val.attr in self._ctrl_map:
                        if node.attr not in self._ctrl_map[val.attr] and not node.attr.startswith("__"):
                            invalid_ctrl_refs.append(
                                f"{self._pkg}/{self._file}:{node.lineno} {ast.unparse(node)} (not on {val.attr})"
                            )
                    # (a) Detect MonitorUI.__getattr__ reliance
                    if node.attr in self._unique_map:
                        is_self_ui = (
                            isinstance(val, ast.Attribute)
                            and isinstance(val.value, ast.Name)
                            and val.value.id == "self"
                            and val.attr == "_ui"
                        )
                        is_self_on_ui = (
                            isinstance(val, ast.Name)
                            and val.id == "self"
                            and self.cls == "MonitorUI"
                        )
                        is_ui_var = isinstance(val, ast.Name) and val.id in {"ui", "shell", "owner"}
                        is_self_owner = (
                            isinstance(val, ast.Attribute)
                            and isinstance(val.value, ast.Name)
                            and val.value.id == "self"
                            and val.attr == "owner"
                        )
                        is_app_attr = (
                            isinstance(val, ast.Attribute)
                            and val.attr == "app"
                            and self._pkg == "ui_tk"
                        ) or (isinstance(val, ast.Name) and val.id == "app" and self._pkg == "ui_tk")
                        if is_self_ui or is_self_on_ui or is_ui_var or is_self_owner or is_app_attr:
                            getattr_violations.append(
                                f"{self._pkg}/{self._file}:{node.lineno} {ast.unparse(node)} -> .{self._unique_map[node.attr]}.{node.attr}"
                            )
                    self.generic_visit(node)

            _Checker(pkg, p.name, ctrl_by_attr, unique_ctrl_methods).visit(tree)

    assert getattr_violations == [], f"src/ relies on MonitorUI.__getattr__: {getattr_violations}"
    assert invalid_ctrl_refs == [], f"Invalid controller member references: {invalid_ctrl_refs}"


_RUST_ITEM_KEYWORDS = frozenset(
    {
        "use",
        "mod",
        "fn",
        "struct",
        "enum",
        "union",
        "trait",
        "impl",
        "type",
        "const",
        "static",
        "macro_rules",
        "let",
        "return",
        "if",
        "match",
        "for",
        "while",
        "loop",
    }
)
_RUST_ITEM_MODIFIERS = frozenset({"pub", "default", "async", "unsafe", "extern"})
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CFG_ATTR_RE = re.compile(r"^\s*cfg\s*\((.*)\)\s*$", re.DOTALL)
_CATCH_UNWIND_RE = re.compile(r"\bcatch_unwind\b")
_ELSE_RE = re.compile(r"else\b")


def _blank_rust_comments_and_literals(source: str) -> str:
    """Replace Rust comments and string/char literals with spaces while preserving newlines."""
    n = len(source)
    out: list[str] = []
    i = 0

    def _is_ident_char(idx: int) -> bool:
        return idx >= 0 and (source[idx].isalnum() or source[idx] == "_")

    def _emit_blank(start: int, end: int) -> None:
        for ch in source[start:end]:
            out.append("\n" if ch == "\n" else " ")

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        # Line comment // ...
        if ch == "/" and nxt == "/":
            j = source.find("\n", i + 2)
            j = n if j == -1 else j
            _emit_blank(i, j)
            i = j
            continue
        # Nested block comment /* ... */
        if ch == "/" and nxt == "*":
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if source[j] == "/" and j + 1 < n and source[j + 1] == "*":
                    depth += 1
                    j += 2
                elif source[j] == "*" and j + 1 < n and source[j + 1] == "/":
                    depth -= 1
                    j += 2
                else:
                    j += 1
            _emit_blank(i, j)
            i = j
            continue
        # Raw strings: r"...", r#"..."#, br"...", br#"..."#, cr"...", cr#"..."#
        if not _is_ident_char(i - 1):
            r_idx = i
            if ch in ("b", "c") and nxt == "r":
                r_idx = i + 1
            if r_idx < n and source[r_idx] == "r":
                h = r_idx + 1
                while h < n and source[h] == "#":
                    h += 1
                if h < n and source[h] == '"':
                    hashes = h - (r_idx + 1)
                    closer = '"' + ("#" * hashes)
                    end_pos = source.find(closer, h + 1)
                    j = n if end_pos == -1 else end_pos + len(closer)
                    _emit_blank(i, j)
                    i = j
                    continue
        # Normal, byte, or C string literals: "...", b"...", c"..."
        if ch == '"' or (ch in ("b", "c") and nxt == '"' and not _is_ident_char(i - 1)):
            j = i + 1 if ch == '"' else i + 2
            while j < n:
                if source[j] == "\\":
                    j += 2
                    continue
                if source[j] == '"':
                    j += 1
                    break
                j += 1
            _emit_blank(i, min(j, n))
            i = min(j, n)
            continue
        # Char / byte literals without consuming lifetimes ('a, 'static, '_)
        q_idx = i + 1 if (ch == "b" and nxt == "'" and not _is_ident_char(i - 1)) else (i if ch == "'" else -1)
        if q_idx != -1:
            if q_idx + 1 < n and source[q_idx + 1] == "\\":
                j = q_idx + 1
                while j < n and source[j] != "\n":
                    if source[j] == "\\":
                        j += 2
                        continue
                    if source[j] == "'":
                        j += 1
                        break
                    j += 1
                else:
                    j = q_idx + 1
                if j > q_idx + 1 and j <= n and source[j - 1] == "'":
                    _emit_blank(i, j)
                    i = j
                    continue
            elif q_idx + 2 < n and source[q_idx + 1] != "\n" and source[q_idx + 2] == "'":
                j = q_idx + 3
                _emit_blank(i, j)
                i = j
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _find_matching_delim(text: str, open_idx: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    for idx in range(open_idx, len(text)):
        c = text[idx]
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return idx
    return -1


def _split_cfg_args(text: str) -> list[str]:
    args: list[str] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            part = text[start:idx].strip()
            if part:
                args.append(part)
            start = idx + 1
    tail = text[start:].strip()
    if tail:
        args.append(tail)
    return args


def _eval_cfg_without_test(expr: str) -> tuple[bool, bool]:
    """Return (can_be_true, can_be_false) for a Rust cfg predicate under test=False."""
    s = expr.strip()
    if not s:
        return (True, True)
    if s == "test":
        return (False, True)
    m = re.match(r"^(all|any|not)\s*\(", s)
    if m:
        open_idx = m.end() - 1
        close_idx = _find_matching_delim(s, open_idx, "(", ")")
        if close_idx != -1 and close_idx == len(s) - 1 and s[close_idx] == ")":
            op = m.group(1)
            inner = s[open_idx + 1 : close_idx]
            if op == "not":
                if len(_split_cfg_args(inner)) != 1:
                    return (True, True)
                can_t, can_f = _eval_cfg_without_test(inner)
                return (can_f, can_t)
            args = _split_cfg_args(inner)
            if not args:
                return (op == "all", op == "any")
            vals = [_eval_cfg_without_test(a) for a in args]
            if op == "all":
                return (all(t for t, _ in vals), any(f for _, f in vals))
            return (any(t for t, _ in vals), all(f for _, f in vals))
    return (True, True)


def _is_cfg_test_attr(attr_body: str) -> bool:
    """Return True only when a cfg(...) attribute can never compile under test=False."""
    m = _CFG_ATTR_RE.match(attr_body)
    if not m:
        return False
    can_be_true, _ = _eval_cfg_without_test(m.group(1))
    return not can_be_true


def _peek_is_item_keyword(cleaned: str, start: int) -> bool:
    n = len(cleaned)
    j = start
    while j < n:
        while j < n and cleaned[j].isspace():
            j += 1
        m = _IDENT_RE.match(cleaned, j)
        if not m:
            return False
        word = m.group(0)
        if word in _RUST_ITEM_KEYWORDS:
            return True
        if word in _RUST_ITEM_MODIFIERS:
            j = m.end()
            while j < n and cleaned[j].isspace():
                j += 1
            if word == "pub" and j < n and cleaned[j] == "(":
                close = _find_matching_delim(cleaned, j, "(", ")")
                if close == -1:
                    return False
                j = close + 1
            continue
        return False
    return False


def _find_cfg_test_item_end(cleaned: str, start: int) -> int:
    """Find exclusive end index of the single item/statement following a #[cfg(...test...)] attribute."""
    n = len(cleaned)
    j = start
    # Skip whitespace and any stacked outer attributes #[...].
    while j < n:
        while j < n and cleaned[j].isspace():
            j += 1
        if j + 1 < n and cleaned[j] == "#" and cleaned[j + 1] == "[":
            close = _find_matching_delim(cleaned, j + 1, "[", "]")
            if close == -1:
                return start
            j = close + 1
            continue
        break
    is_item_kw = _peek_is_item_keyword(cleaned, j)
    brace = paren = bracket = 0
    while j < n:
        c = cleaned[j]
        if c == "{":
            brace += 1
        elif c == "}":
            if brace == 0 and paren == 0 and bracket == 0:
                return j
            if brace > 0:
                brace -= 1
                if brace == 0 and paren == 0 and bracket == 0:
                    k = j + 1
                    while k < n and cleaned[k].isspace():
                        k += 1
                    if k < n and cleaned[k] == ";":
                        return k + 1
                    if _ELSE_RE.match(cleaned, k):
                        j = k
                        continue
                    if not is_item_kw and k < n and cleaned[k] == ",":
                        return k + 1
                    return j + 1
        elif c == "(":
            paren += 1
        elif c == ")":
            if paren == 0 and brace == 0 and bracket == 0 and not is_item_kw:
                return j
            if paren > 0:
                paren -= 1
        elif c == "[":
            bracket += 1
        elif c == "]":
            if bracket == 0 and brace == 0 and paren == 0 and not is_item_kw:
                return j
            if bracket > 0:
                bracket -= 1
        elif brace == 0 and paren == 0 and bracket == 0:
            if c == ";":
                return j + 1
            if not is_item_kw and c == ",":
                return j + 1
        j += 1
    return n


def _find_rust_prod_catch_unwind(source: str) -> list[tuple[int, str]]:
    """Return (lineno, original_line) for catch_unwind tokens outside comments, literals, and #[cfg(test)] items."""
    cleaned = _blank_rust_comments_and_literals(source)
    chars = list(cleaned)
    n = len(cleaned)
    i = 0
    while i < n:
        if cleaned[i] == "#" and i + 1 < n and cleaned[i + 1] == "[":
            close = _find_matching_delim(cleaned, i + 1, "[", "]")
            if close == -1:
                break
            body = cleaned[i + 2 : close]
            if _is_cfg_test_attr(body):
                item_end = _find_cfg_test_item_end(cleaned, close + 1)
                for k in range(i, item_end):
                    if chars[k] != "\n":
                        chars[k] = " "
                i = item_end
                continue
            i = close + 1
            continue
        i += 1
    stripped_prod = "".join(chars)
    orig_lines = source.splitlines()
    hits: list[tuple[int, str]] = []
    for lineno, line in enumerate(stripped_prod.splitlines(), 1):
        if _CATCH_UNWIND_RE.search(line):
            hits.append((lineno, orig_lines[lineno - 1].strip()))
    return hits


def test_rust_release_win_panic_abort_guardrails() -> None:
    """Enforce [profile.release-win] panic=abort + zero catch_unwind in tpm-win & tpm-core prod code."""
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    cargo_toml = repo_root / "rust" / "Cargo.toml"
    data = tomllib.loads(cargo_toml.read_text(encoding="utf-8"))
    profiles = data.get("profile", {})
    assert profiles["release"].get("panic", "unwind") == "unwind"
    release_win = profiles.get("release-win", {})
    assert release_win.get("inherits") == "release"
    assert release_win.get("panic") == "abort"

    # Self-tests guarding against early #[cfg(test)] truncation (R2-M1).
    assert [ln for ln, _ in _find_rust_prod_catch_unwind(
        "#[cfg(test)] use x;\nfn prod() { let _ = std::panic::catch_unwind(|| {}); }\n"
    )] == [2]
    assert _find_rust_prod_catch_unwind(
        "#[cfg(test)] mod tests { fn t() { let _ = std::panic::catch_unwind(|| {}); } }\nfn prod() {}\n"
    ) == []
    assert [ln for ln, _ in _find_rust_prod_catch_unwind(
        "#[cfg(test)] fn helper() { let _ = std::panic::catch_unwind(|| {}); }\n"
        "fn prod() { let _ = std::panic::catch_unwind(|| {}); }\n"
    )] == [2]
    assert _find_rust_prod_catch_unwind(
        '#[cfg(all(test, windows))]\nfn t() { let _ = "}"; let _ = \'}\'; let _ = std::panic::catch_unwind(|| {}); }\n'
        '// catch_unwind in comment\nlet s = "catch_unwind"; let r = r#"catch_unwind"#;\n'
    ) == []
    assert [ln for ln, _ in _find_rust_prod_catch_unwind(
        "#[cfg(not(test))]\nfn prod() { let _ = std::panic::catch_unwind(|| {}); }\n"
    )] == [2]
    assert [ln for ln, _ in _find_rust_prod_catch_unwind(
        "#[cfg(any(test, windows))]\nfn prod() { let _ = std::panic::catch_unwind(|| {}); }\n"
    )] == [2]
    assert [ln for ln, _ in _find_rust_prod_catch_unwind(
        '#[cfg(all(any(test, windows), feature = "foo"))]\nfn prod() { let _ = std::panic::catch_unwind(|| {}); }\n'
    )] == [2]
    assert [ln for ln, _ in _find_rust_prod_catch_unwind(
        "#[cfg(not(windows))]\nfn prod() { let _ = std::panic::catch_unwind(|| {}); }\n"
    )] == [2]
    assert _find_rust_prod_catch_unwind(
        "#[cfg(not(not(test)))]\nfn t() { let _ = std::panic::catch_unwind(|| {}); }\n"
    ) == []
    assert _find_rust_prod_catch_unwind(
        '#[cfg(all(test, feature = "foo"))]\nfn t() { let _ = std::panic::catch_unwind(|| {}); }\n'
    ) == []
    assert not _is_cfg_test_attr("cfg(all(test, not(windows))")
    assert [ln for ln, _ in _find_rust_prod_catch_unwind(
        "#[cfg(all(test, not(windows))]\nfn prod() { let _ = std::panic::catch_unwind(|| {}); }\n"
    )] == [2]
    assert [ln for ln, _ in _find_rust_prod_catch_unwind(
        "#[cfg(test)]\n#[allow(unclosed\nfn prod() { let _ = std::panic::catch_unwind(|| {}); }\n"
    )] == [3]
    # Escaped char literals (R3-L2): '\'' and '\\' must not desync lexer.
    assert _find_rust_prod_catch_unwind(
        "#[cfg(test)]\nfn t() { let _ = '\\''; let _ = '\\\\'; let _ = std::panic::catch_unwind(|| {}); }\n"
        "fn prod() {}\n"
    ) == []
    assert [ln for ln, _ in _find_rust_prod_catch_unwind(
        "#[cfg(test)]\nfn t() { let _ = '\\\\'; }\n"
        "fn prod() { let _ = '\\''; let _ = '\\\\'; let _ = std::panic::catch_unwind(|| {}); }\n"
    )] == [3]

    hits: list[str] = []
    for crate in ("tpm-win", "tpm-core"):
        crate_src = repo_root / "rust" / "crates" / crate / "src"
        for rs_path in sorted(crate_src.rglob("*.rs")):
            if (
                rs_path.name == "tests.rs"
                or rs_path.name.endswith("_tests.rs")
                or rs_path.name.startswith("tests_")
            ):
                continue
            text = rs_path.read_text(encoding="utf-8")
            for lineno, snippet in _find_rust_prod_catch_unwind(text):
                hits.append(f"{rs_path.relative_to(repo_root)}:{lineno}: {snippet}")
    assert hits == [], f"tpm-win/tpm-core production code must not call catch_unwind: {hits}"


def _extract_non_ascii_strftime_literals(node: ast.AST | None) -> list[str]:
    if node is None:
        return []
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [] if node.value.isascii() else [node.value]
    if isinstance(node, ast.IfExp):
        return _extract_non_ascii_strftime_literals(node.body) + _extract_non_ascii_strftime_literals(node.orelse)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _extract_non_ascii_strftime_literals(node.left) + _extract_non_ascii_strftime_literals(node.right)
    if isinstance(node, ast.JoinedStr):
        return [
            part.value
            for part in node.values
            if isinstance(part, ast.Constant) and isinstance(part.value, str) and not part.value.isascii()
        ]
    return []


def _find_non_ascii_strftime_calls(source: str, relpath: str) -> list[str]:
    tree = ast.parse(source, filename=relpath)
    hits: list[str] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "strftime"):
            continue
        fmt_arg: ast.AST | None = node.args[0] if node.args else None
        if fmt_arg is None:
            for kw in node.keywords:
                if kw.arg == "format":
                    fmt_arg = kw.value
                    break
        for bad in _extract_non_ascii_strftime_literals(fmt_arg):
            hits.append(f"{relpath}:{node.lineno}: {bad!r}")
    return hits


def test_src_strftime_formats_are_ascii_only() -> None:
    """CPython 3.11 on Windows CP1252 raises UnicodeEncodeError on non-ASCII strftime format strings."""
    sample = (
        'd.strftime("%Y-%m-%d")\n'
        'd.strftime("更新于 %H:%M")\n'
        'd.strftime("%H:%M" if flag else "更新于 %m-%d")\n'
        'd.strftime("更新于 " + "%H:%M")\n'
        'd.strftime(f"更新于 {sep}%H:%M")\n'
        'd.strftime(format="上次 %H:%M")\n'
    )
    sample_hits = _find_non_ascii_strftime_calls(sample, "<self-test>")
    assert len(sample_hits) == 5, f"Unexpected self-test hits: {sample_hits}"

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    violations: list[str] = []
    for path in _all_source_files():
        relpath = path.relative_to(repo_root).as_posix()
        violations.extend(_find_non_ascii_strftime_calls(path.read_text(encoding="utf-8"), relpath))
    assert violations == [], f"Non-ASCII strftime format strings break CPython 3.11 Windows locale: {violations}"
