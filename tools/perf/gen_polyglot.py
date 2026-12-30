#!/usr/bin/env python3
"""Generates a Go + Python Bazel workspace, as a git repository with two commits.

Unlike the genrule workspaces of tools/firecracker/bench/gen_project.py, this one uses real
rulesets (rules_go, gazelle, rules_python) and third-party dependencies from both ecosystems, so
`bazel mod`, `.bzl` loading and macro-heavy rules cost what they do in an ordinary monorepo.

Each package `svc/gNN/pNNNN` holds a go_library, go_test, py_library and py_test, and every tenth
one a go_binary and py_binary. Packages depend on earlier ones only. HEAD~1 is the base revision;
HEAD edits one Go and one Python source.

    python3 tools/perf/gen_polyglot.py --out /tmp/poly --packages 1000
"""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

MODULE = """\
module(name = "polyglot")

bazel_dep(name = "rules_go", version = "0.62.0")
bazel_dep(name = "gazelle", version = "0.51.3")
bazel_dep(name = "rules_python", version = "1.8.4")

go_sdk = use_extension("@rules_go//go:extensions.bzl", "go_sdk")
go_sdk.download(version = "1.25.5")

go_deps = use_extension("@gazelle//:extensions.bzl", "go_deps")
go_deps.from_file(go_mod = "//:go.mod")
use_repo(go_deps, "com_github_google_uuid", "com_github_pkg_errors")

python = use_extension("@rules_python//python/extensions:python.bzl", "python")
python.toolchain(is_default = True, python_version = "3.12")

pip = use_extension("@rules_python//python/extensions:pip.bzl", "pip")
pip.parse(hub_name = "pypi", python_version = "3.12", requirements_lock = "//:requirements.txt")
use_repo(pip, "pypi")
"""

GO_MOD = """\
module example.com/polyglot

go 1.23

require (
	github.com/google/uuid v1.6.0
	github.com/pkg/errors v0.9.1
)
"""

GO_SUM = """\
github.com/google/uuid v1.6.0 h1:NIvaJDMOsjHA8n1jAhLSgzrAzy1Hgr+hNrb57e+94F0=
github.com/google/uuid v1.6.0/go.mod h1:TIyPZe4MgqvfeYDBFedMoGGpEw/LqOeaOT+nhxU+yHo=
github.com/pkg/errors v0.9.1 h1:FEBLx1zS214owpjy7qsBeixbURkuhQAwrK5UwLGTwt4=
github.com/pkg/errors v0.9.1/go.mod h1:bwawxfHBFNV+L2hUp1rHADufV3IMtnDRdf1r5NINEl0=
"""

REQUIREMENTS = "attrs==24.2.0\nidna==3.10\nsix==1.16.0\n"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def package_path(index: int) -> str:
    return f"svc/g{index // 50:02d}/p{index:04d}"


def package_deps(index: int) -> list[int]:
    """Three earlier packages, nearby and far, giving a deep graph with shared bases."""
    return sorted({index - 1, index // 2, index // 7} - {index}) if index else []


def go_source(name: str, part: int, lines: int, revision: int) -> str:
    body = "\n".join(f"\t// filler {part}.{line}" for line in range(lines))
    return f"package {name}\n\nfunc F{part}() int {{\n{body}\n\treturn {revision}\n}}\n"


def py_source(part: int, lines: int, revision: int) -> str:
    body = "\n".join(f"    # filler {part}.{line}" for line in range(lines))
    return f"def f{part}():\n{body}\n    return {revision}\n"


def write_package(out: Path, index: int, files: int, lines: int) -> None:
    path, name = package_path(index), f"p{index:04d}"
    root = out / path
    for part in range(files):
        write(root / f"f{part}.go", go_source(name, part, lines, 0))
        write(root / f"f{part}.py", py_source(part, lines, 0))
    write(root / "f_test.go", f'package {name}\n\nimport "testing"\n\nfunc TestF(t *testing.T) {{}}\n')
    write(root / "f_test.py", "assert True\n")

    deps = [package_path(dep) for dep in package_deps(index)]
    go_deps = [f"//{dep}:go_lib" for dep in deps] + ["@com_github_google_uuid//:uuid"]
    py_deps = [f"//{dep}:py_lib" for dep in deps] + ["@pypi//attrs"]
    go_srcs = [f"f{part}.go" for part in range(files)]
    py_srcs = [f"f{part}.py" for part in range(files)]
    binary = index % 10 == 0
    go_rules = ["go_library", "go_test"] + (["go_binary"] if binary else [])
    build = f"""\
load("@rules_go//go:def.bzl", {", ".join(f'"{rule}"' for rule in sorted(go_rules))})
load("@rules_python//python:defs.bzl", {'"py_binary", ' if binary else ""}"py_library", "py_test")

package(default_visibility = ["//visibility:public"])

go_library(
    name = "go_lib",
    srcs = {go_srcs},
    importpath = "example.com/polyglot/{path}",
    deps = {go_deps},
)

go_test(
    name = "go_test",
    srcs = ["f_test.go"],
    embed = [":go_lib"],
)

py_library(
    name = "py_lib",
    srcs = {py_srcs},
    deps = {py_deps},
)

py_test(
    name = "f_test",
    srcs = ["f_test.py"],
    deps = [":py_lib"],
)
"""
    if binary:
        write(root / "main.go", "package main\n\nfunc main() {}\n")
        write(root / "main.py", "print('hi')\n")
        build += """
go_binary(
    name = "go_bin",
    srcs = ["main.go"],
)

py_binary(
    name = "main",
    srcs = ["main.py"],
    deps = [":py_lib"],
)
"""
    write(root / "BUILD.bazel", build)


def generate(out: Path, packages: int, files: int, lines: int) -> None:
    out.mkdir(parents=True)
    write(out / "MODULE.bazel", MODULE)
    write(out / "BUILD.bazel", 'exports_files(["go.mod", "requirements.txt"])\n')
    write(out / ".bazelversion", "8.8.2\n")
    write(out / ".gitignore", "bazel-*\nMODULE.bazel.lock\n")
    write(out / "go.mod", GO_MOD)
    write(out / "go.sum", GO_SUM)
    write(out / "requirements.txt", REQUIREMENTS)
    for index in range(packages):
        write_package(out, index, files, lines)

    def git(*args: str) -> None:
        identity = ["-c", "user.name=perf", "-c", "user.email=perf@example.invalid"]
        config = [*identity, "-c", "commit.gpgsign=false", "-c", "gc.auto=0"]
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}
        subprocess.run(["git", *config, *args], cwd=out, check=True, env=env)

    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    middle = out / package_path(packages // 2)
    write(middle / "f0.go", go_source(f"p{packages // 2:04d}", 0, lines, 1))
    write(out / package_path(packages * 3 // 4) / "f0.py", py_source(0, lines, 1))
    git("commit", "-q", "-am", "head")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--out", type=Path, required=True, help="directory to create; must not exist")
    parser.add_argument("--packages", type=int, default=1000)
    parser.add_argument("--files", type=int, default=5, help="Go and Python sources per package, each")
    parser.add_argument("--lines", type=int, default=100, help="filler lines per source")
    args = parser.parse_args()
    if args.packages < 1 or args.files < 1:
        parser.error("--packages and --files must be positive")
    generate(args.out, args.packages, args.files, args.lines)


if __name__ == "__main__":
    main()
