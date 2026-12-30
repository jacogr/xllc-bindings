# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Compile the committed modules with no generator or libLLVM dependency."""

import json
from pathlib import Path
import re
import subprocess
import sys

COUNTS = {"bit": 35, "memory": 6, "arithmetic": 93, "math": 26, "control": 2}


def probe():
	"""Build native calls for the closed set of operand types."""
	source = ["; Copyright (c) 2026 xllc contributors", "; SPDX-License-Identifier: MIT OR Apache-2.0", ""]
	for module, count in COUNTS.items():
		path = Path("bindings/llvm") / f"{module}.xlls"
		names = []
		calls = []
		native = []
		for line in path.read_text().splitlines():
			if not line.startswith("declare "):
				continue
			match = re.fullmatch(r"declare (.+) (@llvm[.\w]+)\((.*)\)", line)
			if not match:
				raise ValueError(f"{path}: unexpected declaration {line}")
			result, name, params = match.groups()
			names.append(name)
			if ".with.overflow." in name:
				# A selective consumer can retain its original literal declaration.
				width = name.rsplit(".", 1)[1]
				result = f"{{ {width}, i1 }}"
				native.append(f"declare {result} {name}({width}, {width})")
			operands = []
			for typ in params.replace("ptr(&const)", "ptr").split(", "):
				if typ:
					value = {"<4 x i64>": "zeroinitializer", "ptr": "null", "float": "0.0", "double": "0.0"}.get(typ, "0")
					operands.append(f"{typ} {value}")
			calls.append(f"\tcall {result} {name}({', '.join(operands)})")
		if len(names) != count or len(set(names)) != count:
			raise ValueError(f"{path}: expected {count} distinct declarations")
		source.append(f"&import <llvm/{module}> {{ {', '.join(names)} }}")
		source.extend(native)
		source.extend([f"define void @probe.{module}() {{", *calls, "\t&ret", "}"])
	return "\n".join(source) + "\n"


def check_overflow(compiler):
	"""Check concrete views independently of the consumer's literal declarations."""
	output = subprocess.check_output([compiler, "inspect", "bindings/llvm/arithmetic.xlls", "--json"])
	rows = json.loads(output)["declarations"]
	results = {row["name"]: row["return"] for row in rows if ".with.overflow." in row["name"]}
	if len(results) != 30:
		raise SystemExit(f"expected 30 overflow declarations, got {len(results)}")
	for op in ("sadd", "uadd", "ssub", "usub", "smul", "umul"):
		for width in ("i8", "i16", "i32", "i64", "i128"):
			name = f"@llvm.{op}.with.overflow.{width}"
			result = results[name]
			fields = [(field["name"], field["ordinal"], field["llvm"]) for field in result["fields"]]
			if (result["spelling"] != f"%Overflow({width})" or result["llvm"] != f"{{ {width}, i1 }}"
					or fields != [("value", 0, width), ("overflow", 1, "i1")]):
				raise SystemExit(f"{name}: unexpected result {result}")
	print("PASS 30 labelled overflow results")


def rejected(compiler, path, code, detail):
	run = subprocess.run([compiler, "check", path, "-I", "bindings", "--json"], stdout=subprocess.PIPE)
	if run.returncode != 1:
		raise SystemExit(f"{path}: expected rejection, got exit {run.returncode}")
	diagnostics = json.loads(run.stdout)["diagnostics"]
	if not any(d["code"] == code and detail in d["message"] for d in diagnostics):
		raise SystemExit(f"{path}: expected {code} containing {detail!r}, got {diagnostics}")
	print(f"PASS {path.name} rejected with {code}")


if __name__ == "__main__":
	compiler = sys.argv[1]
	check_overflow(compiler)
	path = Path("build/llvm/all.xlls")
	path.parent.mkdir(parents=True, exist_ok=True)
	path.write_text(probe())
	# The control probe contains trap calls. Never build or run an executable.
	subprocess.run([compiler, "check", path, "-I", "bindings"], check=True)
	print(f"PASS {sum(COUNTS.values())} compile-only calls")
	invalid = Path("tests/llvm/invalid")
	cases = json.loads((invalid / "expected.json").read_text())["cases"]
	if not cases or set(cases) != {source.name for source in invalid.glob("*.xlls")}:
		raise SystemExit(f"{invalid}: expected one diagnostic entry per fixture")
	for fixture, (code, detail) in cases.items():
		rejected(compiler, invalid / fixture, code, detail)
