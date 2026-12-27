# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Compile the committed modules with no generator or libLLVM dependency."""

import json
from pathlib import Path
import re
import subprocess
import sys

COUNTS = {"bit": 34, "memory": 6, "arithmetic": 93, "math": 26, "control": 2}


def probe():
	"""Build native calls for the closed set of scalar operand types."""
	source = ["; Copyright (c) 2026 xllc contributors", "; SPDX-License-Identifier: MIT OR Apache-2.0", ""]
	for module, count in COUNTS.items():
		path = Path("bindings/llvm") / f"{module}.xlls"
		names = []
		calls = []
		for line in path.read_text().splitlines():
			if not line.startswith("declare "):
				continue
			match = re.fullmatch(r"declare (.+) (@llvm[.\w]+)\((.*)\)", line)
			if not match:
				raise ValueError(f"{path}: unexpected declaration {line}")
			result, name, params = match.groups()
			names.append(name)
			operands = []
			for typ in params.replace("ptr(&const)", "ptr").split(", "):
				if typ:
					value = {"ptr": "null", "float": "0.0", "double": "0.0"}.get(typ, "0")
					operands.append(f"{typ} {value}")
			calls.append(f"\tcall {result} {name}({', '.join(operands)})")
		if len(names) != count or len(set(names)) != count:
			raise ValueError(f"{path}: expected {count} distinct declarations")
		source.append(f"&import <llvm/{module}> {{ {', '.join(names)} }}")
		source.extend([f"define void @probe.{module}() {{", *calls, "\t&ret", "}"])
	return "\n".join(source) + "\n"


def rejected(compiler, fixture, code, detail):
	path = Path("tests/llvm/invalid") / fixture
	run = subprocess.run([compiler, "check", path, "-I", "bindings", "--json"], stdout=subprocess.PIPE)
	if run.returncode != 1:
		raise SystemExit(f"{path}: expected rejection, got exit {run.returncode}")
	diagnostics = json.loads(run.stdout)["diagnostics"]
	if not any(d["code"] == code and detail in d["message"] for d in diagnostics):
		raise SystemExit(f"{path}: expected {code} containing {detail!r}, got {diagnostics}")
	print(f"PASS {fixture} rejected with {code}")


if __name__ == "__main__":
	compiler = sys.argv[1]
	path = Path("build/llvm/all.xlls")
	path.parent.mkdir(parents=True, exist_ok=True)
	path.write_text(probe())
	# The control probe contains trap calls. Never build or run an executable.
	subprocess.run([compiler, "check", path, "-I", "bindings"], check=True)
	print(f"PASS {sum(COUNTS.values())} compile-only calls")
	rejected(compiler, "destination.xlls", "argument_type_mismatch", "ptr(&const i8)")
	rejected(compiler, "immediate.xlls", "llvm_rejected_ir", "immarg")
