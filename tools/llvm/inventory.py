# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Reduce LLVM Intrinsics.td to stable target-independent overload shapes."""

import argparse
import json
from pathlib import Path
import re
import subprocess
from typing import NamedTuple

VERSION = "22.1.8"
PATH = Path(__file__).with_suffix(".tsv")
HEADER = """# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0
"""
COLUMNS = "family\tslots\tresults\tparameters"
CATEGORIES = {
	"llvm_any_ty": "any", "llvm_anyint_ty": "int", "llvm_anyfloat_ty": "float",
	"llvm_anyvector_ty": "vector", "llvm_anyptr_ty": "ptr",
}


class Shape(NamedTuple):
	slots: tuple[str, ...]
	results: tuple[str, ...]
	parameters: tuple[str, ...]


def shape(records, intrinsic):
	info = records[intrinsic["TypeInfo"]["def"]]

	# ACTys includes MatchTypeNextArg, even though it has no ordinary ArgCode.
	# Match numbers count only isAny entries, not all slots.
	def dependency(ty):
		index = info["MappingRIdxs"][ty["Number"]]
		kind = ty["!superclasses"][-1]
		if kind == "LLVMOneNthElementsVectorType":
			return f"nth{ty['Sig'][-1]}({index})"
		if kind == "LLVMScalarOrSameVectorWidth" and ty["Sig"][-1] != 1:
			raise ValueError("unexpected mask element")
		op = {
			"LLVMMatchType": "match",
			"LLVMScalarOrSameVectorWidth": "mask",
			"LLVMVectorElementType": "element",
			"LLVMVectorOfAnyPointersToElt": "ptrvector",
		}[kind]
		return f"{op}({index})"

	slots = []
	for ref in info["ACTys"]:
		name = ref["def"]
		ty = records[name]
		slots.append(CATEGORIES[name] if ty["isAny"] else dependency(ty))
	if bool(slots) != bool(info["isOverloaded"]):
		raise ValueError("inconsistent overload status")

	types = []
	for ref, index in zip(info["AllTypes"], info["ACIdxs"], strict=True):
		name = ref["def"]
		ty = records[name]
		if index is not None:
			types.append(f"arg{index}")
		elif "LLVMMatchType" in ty["!superclasses"]:
			types.append(dependency(ty))
		elif not ty["!anonymous"]:
			types.append(name.removeprefix("llvm_").removesuffix("_ty"))
		else:
			raise ValueError(f"unhandled type {ty['!superclasses']}")
	n = len(intrinsic["RetTypes"])
	params = types[n:]
	for ref in intrinsic["IntrProperties"]:
		prop = records[ref["def"]]
		if "ImmArg" in prop["!superclasses"]:
			i = prop["ArgNo"] - 1
			params[i] = "imm:" + params[i]
	return Shape(tuple(slots), tuple(types[:n]), tuple(params))


def render(records):
	if records["!tablegen_json_version"] != 1:
		raise ValueError("unsupported TableGen JSON version")
	rows = {}
	for key in records["!instanceof"]["Intrinsic"]:
		record = records[key]
		if record["TargetPrefix"]:
			continue
		name = record["LLVMName"] or "llvm." + key.removeprefix("int_").replace("_", ".")
		if name in rows:
			raise ValueError(f"duplicate intrinsic {name}")
		rows[name] = shape(records, record)
	lines = [f"# LLVM {VERSION} families {len(rows)}", COLUMNS]
	for name, fields in sorted(rows.items()):
		lines.append("\t".join([name, *(" ".join(field) or "-" for field in fields)]))
	return HEADER + "\n".join(lines) + "\n"


def load(path=PATH):
	version, columns, *rows = path.read_text().removeprefix(HEADER).splitlines()
	if not rows or version != f"# LLVM {VERSION} families {len(rows)}" or columns != COLUMNS:
		raise ValueError(f"{path}: expected LLVM {VERSION} inventory with matching family count")
	result = {}
	for row in rows:
		name, *fields = row.split("\t")
		if len(fields) != 3 or name in result or not name.startswith("llvm."):
			raise ValueError(f"{path}: malformed or duplicate row {name}")
		result[name] = Shape(*(tuple(field.split()) if field != "-" else () for field in fields))
	return result


def refresh(config, tblgen):
	def query(option):
		return subprocess.check_output([config, option], text=True).strip()

	tool = tblgen or Path(query("--bindir")) / "llvm-tblgen"
	banner = subprocess.check_output([tool, "--version"], text=True)
	if query("--version") != VERSION or not re.search(r"\bLLVM version " + re.escape(VERSION) + r"\s", banner):
		raise ValueError(f"expected llvm-config and llvm-tblgen {VERSION}")
	include = Path(query("--includedir"))
	data = subprocess.check_output([tool, "--dump-json", "-I", include, include / "llvm/IR/Intrinsics.td"])
	return render(json.loads(data))


if __name__ == "__main__":
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--llvm-config", default="llvm-config")
	parser.add_argument("--tblgen")
	parser.add_argument("--verify", action="store_true", help="compare without writing")
	args = parser.parse_args()
	try:
		data = refresh(args.llvm_config, args.tblgen).encode("ascii")
		if args.verify:
			if PATH.read_bytes() != data:
				raise ValueError(f"{PATH} differs from TableGen output")
		else:
			PATH.write_bytes(data)
	except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
		parser.exit(1, f"inventory: {error}\n")
