# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Resolve the reviewed intrinsic selection using the LLVM C API."""

import argparse
from collections import defaultdict
from contextlib import ExitStack
import ctypes as c
from pathlib import Path
import subprocess
import sys
import tomllib

import inventory

ROOT = Path(__file__).resolve().parents[2]
VERSION = tuple(map(int, inventory.VERSION.split(".")))

# LLVMGetIntrinsicDeclaration trusts the number and order of independent types.
# Keep the safety boundary independent of the editable selection.
TUPLES = {
	"integer": {"i8", "i16", "i32", "i64", "i128"},
	"fshr_vector": {"v4i64"},
	"even_bytes": {"i16", "i32", "i64", "i128"},
	"float": {"f32", "f64"},
	"copy": {"p0 p0 i32", "p0 p0 i64"},
	"fill": {"p0 i32", "p0 i64"},
	"conversion": {"i32 f32", "i32 f64", "i64 f32", "i64 f64"},
}
FAMILIES = {
	"bit": {"integer": "ctlz cttz ctpop bitreverse fshl fshr", "even_bytes": "bswap", "fshr_vector": "fshr"},
	"memory": {"copy": "memcpy memmove", "fill": "memset"},
	"arithmetic": {
		"integer": (
			"abs smin smax umin umax sadd.with.overflow uadd.with.overflow "
			"ssub.with.overflow usub.with.overflow smul.with.overflow umul.with.overflow "
			"sadd.sat uadd.sat ssub.sat usub.sat sshl.sat ushl.sat"
		),
		"conversion": "fptosi.sat fptoui.sat",
	},
	"math": {"float": "fabs sqrt copysign fma minimum maximum minnum maxnum ceil floor trunc round roundeven"},
	"control": {"plain": "trap debugtrap"},
}


def entries(label, values, allowed):
	if not isinstance(values, list) or not values:
		raise ValueError(f"{label}: expected a nonempty array")
	seen = set()
	for value in values:
		if not isinstance(value, str) or value not in allowed:
			raise ValueError(f"{label}: unsupported {value!r}, expected one of {sorted(allowed)}")
		if value in seen:
			raise ValueError(f"{label}: duplicate {value!r}")
		seen.add(value)
	return values


def selection(path, shapes=None):
	if shapes is None:
		shapes = inventory.load()
	with path.open("rb") as source:
		tables = tomllib.load(source)
	overloads = tables.pop("overloads", {})
	if not isinstance(overloads, dict):
		raise ValueError("expected an [overloads] table")
	for group, values in overloads.items():
		if group not in TUPLES:
			raise ValueError(f"unknown overload group {group!r} (plain is reserved)")
		entries(f"overloads.{group}", values, TUPLES[group])
	overloads["plain"] = [""]
	requests = []
	for module, groups in tables.items():
		if module not in FAMILIES or not isinstance(groups, dict) or not groups:
			raise ValueError(f"expected a nonempty reviewed module table, got {module!r}")
		for group, names in groups.items():
			label = f"{module}.{group}"
			if group not in FAMILIES[module]:
				raise ValueError(f"unsupported overload group {label}")
			if group not in overloads:
				raise ValueError(f"{label}: missing overloads.{group}")
			for name in entries(label, names, FAMILIES[module][group].split()):
				family = "llvm." + name
				if family not in shapes:
					raise ValueError(f"{family}: missing inventory entry")
				for types in overloads[group]:
					args = types.split()
					validate(family, shapes[family], args)
					requests.append((module, family, args))
	if not requests:
		raise ValueError("no intrinsic families selected")
	return requests


# Structural equality does not imply semantic eligibility.
RESTRICTIONS = {
	"llvm.memcpy.inline": "length must be constant",
	"llvm.memset.inline": "length must be constant",
	"llvm.expect": "review the expected-value operand",
}
SCALARS = {
	"int": TUPLES["integer"],
	"float": TUPLES["float"],
	"ptr": {"p0"},
}


def validate(name, shape, args):
	if len(args) != len(shape.slots):
		raise ValueError(f"{name}: expected {len(shape.slots)} independent types, got {len(args)}")
	for index, (category, arg) in enumerate(zip(shape.slots, args)):
		if category not in SCALARS:
			raise ValueError(f"{name}: unsupported slot {index} ({category})")
		# LLVM's integer slot also accepts this one reviewed fixed vector.
		if name == "llvm.fshr" and category == "int" and arg in TUPLES["fshr_vector"]:
			continue
		if arg not in SCALARS[category]:
			raise ValueError(f"{name}: slot {index} expects {category}, got {arg}")
	if name == "llvm.bswap" and args[0] not in TUPLES["even_bytes"]:
		raise ValueError(f"{name}: width must be a multiple of 16 bits")
	if name in RESTRICTIONS:
		raise ValueError(f"{name}: {RESTRICTIONS[name]}")


def suggestions(path):
	shapes = inventory.load()
	selected = {name for _, name, _ in selection(path, shapes)}
	groups = defaultdict(set)
	for module in FAMILIES.values():
		for group, names in module.items():
			# This exception applies only to fshr, never to structural siblings.
			if group == "fshr_vector":
				continue
			for family in selected.intersection("llvm." + name for name in names.split()):
				groups[shapes[family]].add(group)

	siblings = defaultdict(list)
	skipped = defaultdict(list)
	for name, shape in sorted(shapes.items()):
		if name in selected:
			continue
		if name == "llvm.bswap":
			reason = "requires even_bytes, not arbitrary integer widths"
		elif name in RESTRICTIONS:
			reason = RESTRICTIONS[name]
		elif shape in groups:
			siblings[", ".join(sorted(groups[shape]))].append(name)
			continue
		else:
			unsupported = [slot for slot in shape.slots if slot not in SCALARS]
			if unsupported:
				reason = "unsupported slots " + ", ".join(unsupported)
			elif "metadata" in shape.parameters:
				reason = "metadata operands"
			else:
				reason = "no reviewed signature including immediates"
		skipped[reason].append(name)

	yield f"{len(shapes)} families, {len(selected)} selected. Structural matches only. Review semantics and widths."
	for group, names in sorted(siblings.items()):
		yield f"[{group}] " + " ".join(names)
	for reason, names in sorted(skipped.items()):
		examples = " ".join(names[:3]) + (" ..." if len(names) > 3 else "")
		yield f"Skipped {len(names)} ({reason}): {examples}"


def library_path(config):
	libdir = subprocess.check_output([config, "--libdir"], text=True).strip()
	return Path(libdir) / ("libLLVM.dylib" if sys.platform == "darwin" else "libLLVM.so")


def signatures(path, library=None, config="llvm-config"):
	requests = selection(path)
	library = library or library_path(config)
	lib = c.CDLL(str(library))
	ptr = c.c_void_p
	uint = c.c_uint
	size = c.c_size_t

	def bind(name, result, *args):
		fn = getattr(lib, "LLVM" + name)
		fn.argtypes = args
		fn.restype = result
		return fn

	version = [uint() for _ in VERSION]
	out = c.POINTER(uint)
	bind("GetVersion", None, out, out, out)(*version)
	actual = tuple(part.value for part in version)
	if actual != VERSION:
		raise ValueError(f"{library}: expected LLVM {inventory.VERSION}, found {'.'.join(map(str, actual))}")

	lookup = bind("LookupIntrinsicID", uint, c.c_char_p, size)
	overloaded = bind("IntrinsicIsOverloaded", c.c_int, uint)
	declare = bind("GetIntrinsicDeclaration", ptr, ptr, uint, c.POINTER(ptr), size)
	name_of = bind("GetValueName2", ptr, ptr, c.POINTER(size))
	value_type = bind("GlobalGetValueType", ptr, ptr)
	print_type = bind("PrintTypeToString", ptr, ptr)
	dispose_message = bind("DisposeMessage", None, ptr)
	dispose_module = bind("DisposeModule", None, ptr)
	dispose_context = bind("ContextDispose", None, ptr)

	# Preflight the entire batch before constructing even its first declaration.
	ids = {}
	for _, name, types in requests:
		if name in ids:
			continue
		key = name.encode("ascii")
		ident = lookup(key, len(key))
		if not ident or bool(overloaded(ident)) != bool(types):
			raise ValueError(f"{name}: unknown intrinsic or unexpected overload status")
		ids[name] = ident

	with ExitStack() as resources:
		context = bind("ContextCreate", ptr)()
		resources.callback(dispose_context, context)
		integer = bind("IntTypeInContext", ptr, ptr, uint)
		types = {f"i{n}": integer(context, n) for n in (8, 16, 32, 64, 128)}
		types["v4i64"] = bind("VectorType", ptr, ptr, uint)(types["i64"], 4)
		types["f32"] = bind("FloatTypeInContext", ptr, ptr)(context)
		types["f64"] = bind("DoubleTypeInContext", ptr, ptr)(context)
		types["p0"] = bind("PointerTypeInContext", ptr, ptr, uint)(context, 0)
		module = bind("ModuleCreateWithNameInContext", ptr, c.c_char_p, ptr)(b"bindings", context)
		resources.callback(dispose_module, module)

		rows = []
		for category, name, args in requests:
			params = (ptr * len(args))(*(types[t] for t in args))
			value = declare(module, ids[name], params, len(args))
			length = size()
			raw = name_of(value, length)
			symbol = c.string_at(raw, length.value).decode("ascii")
			if symbol != ".".join([name, *args]):
				raise ValueError(f"{name} {args}: unexpected symbol {symbol}")
			message = print_type(value_type(value))
			try:
				signature = c.string_at(message).decode("ascii")
			finally:
				dispose_message(message)
			rows.append((category, symbol, signature))
		return rows


HEADER = """; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

; Generated from tools/llvm/selection.toml with LLVM 22.1.8 by make generate.
"""
IMMEDIATES = {
	"ctlz": "The last i1 must be constant. True makes a zero input produce poison.",
	"cttz": "The last i1 must be constant. True makes a zero input produce poison.",
	"abs": "The last i1 must be constant. True makes the signed minimum produce poison.",
	"memcpy": "The volatile flag must be a constant i1. The ranges must not overlap.",
	"memmove": "The volatile flag must be a constant i1. The ranges may overlap.",
	"memset": "The volatile flag must be a constant i1.",
}


def modules(rows):
	"""Render the selected overloads in their original order."""
	output = {}
	overflow = False
	for category, symbol, signature in rows:
		lines = output.setdefault(category, [HEADER])
		result, params = signature.removesuffix(")").split(" (")
		family = symbol.split(".")[1]
		if ".with.overflow." in symbol:
			# Keep the C API signature authoritative even when adding source labels.
			width = symbol.rsplit(".", 1)[1]
			expected = f"{{ {width}, i1 }} ({width}, {width})"
			if category != "arithmetic" or width not in TUPLES["integer"] or signature != expected:
				raise ValueError(f"{symbol}: unexpected overflow signature {signature}")
			if not overflow:
				lines.insert(1, "%Overflow = &alias<T> { value: T, overflow: i1 }\n")
				overflow = True
			result = f"%Overflow({width})"
		if family in ("memcpy", "memmove"):
			# The C API exposes opaque pointers for both destination and source.
			if not params.startswith("ptr, ptr,"):
				raise ValueError(f"{symbol}: expected destination and source pointers")
			params = params.replace("ptr, ptr,", "ptr, ptr(&const),", 1)
		if family in IMMEDIATES:
			lines.append("; " + IMMEDIATES[family])
		lines.append(f"declare {result} @{symbol}({params})")
	return {name: ("\n".join(lines) + "\n").encode("ascii") for name, lines in output.items()}


def main():
	parser = argparse.ArgumentParser(description=__doc__)
	mode = parser.add_mutually_exclusive_group()
	mode.add_argument("--suggest", action="store_true", help="list structural siblings without loading LLVM")
	mode.add_argument("--verify", action="store_true", help="compare generated modules without writing")
	parser.add_argument("--selection", type=Path, default=Path(__file__).with_name("selection.toml"))
	parser.add_argument("--output-dir", type=Path, default=ROOT / "bindings/llvm")
	parser.add_argument("--llvm-config", default="llvm-config")
	parser.add_argument("--library")
	args = parser.parse_args()
	try:
		if args.suggest:
			for line in suggestions(args.selection):
				print(line)
			return
		rows = signatures(args.selection, args.library, args.llvm_config)
		files = modules(rows)
		if args.verify:
			expected = {args.output_dir / f"{name}.xlls": data for name, data in files.items()}
			paths = expected.keys() | set(args.output_dir.glob("*.xlls"))
			for path in sorted(paths):
				if path not in expected:
					raise ValueError(f"unexpected module {path}")
				if not path.is_file() or path.read_bytes() != expected[path]:
					raise ValueError(f"{path} missing or stale, run make -f tools/llvm/Makefile generate")
			return
		output = ROOT / "build/llvm/signatures.tsv"
		output.parent.mkdir(parents=True, exist_ok=True)
		output.write_bytes("".join("\t".join(row) + "\n" for row in rows).encode("ascii"))
		args.output_dir.mkdir(parents=True, exist_ok=True)
		for name, data in files.items():
			(args.output_dir / f"{name}.xlls").write_bytes(data)
	except (OSError, ValueError, AttributeError, subprocess.CalledProcessError) as error:
		parser.exit(1, f"generate: {error}\n")


if __name__ == "__main__":
	main()
