"""Ratchet the app's import structure: known debt may shrink, never grow.

Static only: parses source with ast, never imports or runs the app.
  python -I -B -X utf8 tools/check_architecture.py            check against the policy
  python -I -B -X utf8 tools/check_architecture.py --print    show current numbers (writes nothing)
"""
import argparse
import ast
import json
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "app" / "src"
POLICY = Path(__file__).with_name("architecture_policy.json")
LONG_FILE = 1500      # lines; longer files are listed individually in the policy
LONG_FUNCTION = 100   # lines
COUNTS = ("top_level_cycle", "cycle_including_lazy_imports", "functions_over_100_lines")
EDGES = ("rules_importing_ui", "stores_importing_ui_or_runtime")


def load(src):
    """Return {module: (tree, is_package, line_count)}. A syntax error is a failure, not a skip."""
    modules = {}
    for path in sorted(src.rglob("*.py")):
        parts = path.relative_to(src).with_suffix("").parts
        package = parts[-1] == "__init__"
        text = path.read_text(encoding="utf-8-sig")
        modules[".".join(parts[:-1] if package else parts)] = (
            ast.parse(text, str(path)), package, len(text.splitlines()))
    return modules


def imports(name, tree, package, known, lazy):
    """Internal modules imported by name; lazy also counts imports inside functions."""
    found = set()
    for node in ast.walk(tree) if lazy else tree.body:
        if isinstance(node, ast.Import):
            found |= {item.name for item in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = name.split(".") if package else name.split(".")[:-1]
                parts = parts[:len(parts) - node.level + 1]
                base = ".".join(parts + ([node.module] if node.module else []))
            members = {f"{base}.{item.name}" for item in node.names} & known
            found |= members or {base}
    return (found & known) - {name}


def largest_cycle(graph):
    """Size of the largest strongly connected component; 1 means no cycle."""
    order, seen = [], set()
    for start in graph:
        if start in seen:
            continue
        seen.add(start)
        stack = [(start, iter(graph[start]))]
        while stack:
            node, rest = stack[-1]
            for target in rest:
                if target not in seen:
                    seen.add(target)
                    stack.append((target, iter(graph[target])))
                    break
            else:
                order.append(node)
                stack.pop()
    reverse = {node: set() for node in graph}
    for node, targets in graph.items():
        for target in targets:
            reverse[target].add(node)
    best, seen = 0, set()
    for start in reversed(order):
        if start in seen:
            continue
        seen.add(start)
        size, stack = 0, [start]
        while stack:
            size += 1
            fresh = reverse[stack.pop()] - seen
            seen |= fresh
            stack.extend(fresh)
        best = max(best, size)
    return best


def is_ui(module):
    return module.endswith("_ui") or ".ui" in module or module.rsplit(".", 1)[-1] in {"app", "ui_components"}


def measure(src=SRC):
    modules = load(src)
    known = set(modules)
    top = {n: imports(n, t, p, known, False) for n, (t, p, _) in modules.items()}
    lazy = {n: imports(n, t, p, known, True) for n, (t, p, _) in modules.items()}
    return {
        "top_level_cycle": largest_cycle(top),
        "cycle_including_lazy_imports": largest_cycle(lazy),
        "functions_over_100_lines": sum(
            node.end_lineno - node.lineno + 1 > LONG_FUNCTION
            for tree, _, _ in modules.values() for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))),
        "files_over_1500_lines": {n: size for n, (_, _, size) in sorted(modules.items()) if size > LONG_FILE},
        "rules_importing_ui": sorted(
            f"{n} -> {m}" for n in lazy if n.startswith("kanamemory.arrangement.rules") for m in lazy[n] if is_ui(m)),
        "stores_importing_ui_or_runtime": sorted(
            f"{n} -> {m}" for n in ("kanamemory.domain", "kanamemory.learning_store") for m in lazy[n]
            if is_ui(m) or m.endswith("_runtime")),
    }


def compare(now, policy):
    problems = []
    for key in COUNTS:
        if now[key] > policy[key]:
            problems.append(f"{key}: {now[key]}，上限 {policy[key]}。请把新依赖改为参数传入，或拆小函数，不要调高上限。")
    for name, size in now["files_over_1500_lines"].items():
        limit = policy["files_over_1500_lines"].get(name, LONG_FILE)
        if size > limit:
            problems.append(f"{name}: {size} 行，上限 {limit}。请把新逻辑放进对应子包，不要继续加长此文件。")
    for key in EDGES:
        for edge in sorted(set(now[key]) - set(policy[key])):
            problems.append(f"{key}: 新增依赖 {edge}。规则层和存储层不得依赖界面或运行控制。")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--print", action="store_true", dest="show")
    args = parser.parse_args()
    now = measure()
    if args.show:
        print(json.dumps(now, ensure_ascii=False, indent=2))
        return 0
    problems = compare(now, json.loads(POLICY.read_text(encoding="utf-8")))
    for line in problems:
        print("FAIL " + line)
    print("architecture: " + ("FAIL" if problems else "OK"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
