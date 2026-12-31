# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check the maintained libc catalogue against independent host ABI evidence."""

import itertools
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import sys
import tempfile
import time

from typing import NamedTuple


build = Path("build/libc")
llvm = Path(os.environ.get("LLVM_BIN", ""))
catalogue = runpy.run_path("tools/libc/bindings.py")
driver = catalogue["XLLC"]
directory = catalogue["LIBC"]


def binding_args():
	"""Pass the complete maintained tree as one directory root."""
	return ("-I", str(directory))


def selected(data, item, key="range"):
	"""Read a half-open selection from the original bytes, before UTF-8 decoding."""
	start, end = item[key]
	if not 0 <= start <= end <= len(data):
		# Python slicing alone would silently clamp out-of-bounds endpoints.
		sys.exit(f"bad {key}: {item}")
	return data[start:end].decode()


def binding_sdk_flags():
	"""Select the same Darwin SDK for the C address probe and consumer object."""
	if sys.platform != "darwin":
		# Linux uses the native toolchain's default search paths.
		return []
	sdk = os.environ.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
	return ["-isysroot", sdk]


def check_ownership(functions):
	"""Check policy independently of the ordinary C types used for comparison."""
	for name in ("malloc", "calloc", "fopen", "opendir"):
		item = functions[name]
		if not item.get("owned") or item.get("failure_sentinel") != "null" or item.get("outcome") != "optional":
			sys.exit(f"native_c_bindings: changed acquisition contract for {name}")
	for name in ("free", "fclose", "closedir"):
		# Consumption precedes any status check, including on error.
		if functions[name]["parameters"][0]["mode"] != "&owned":
			sys.exit(f"native_c_bindings: expected unconditional consumption by {name}")
	resize = functions["realloc"]
	if resize.get("owned") or resize.get("outcome") or any(p["mode"] != "ordinary" for p in resize["parameters"]):
		# Zero-size resize has no portable success-only transfer contract.
		sys.exit("native_c_bindings: realloc must remain unmanaged")


def build_bitcode(driver, env, source, bitcode):
	"""Build against the same complete binding tree for every native probe."""
	subprocess.run([driver, "build", source, *binding_args(), "-o", bitcode], env=env, check=True, timeout=30)


def check_binding_abi(abi, clang, reviewed, expanded):
	"""Check physical symbols and lowered prototypes against the native C headers."""
	flags = [*binding_sdk_flags(), "-std=c11", "-O0", "-fno-builtin", "-S", "-emit-llvm", "-x", "c", "-", "-o", "-"]
	linker = abi["linker_name"]
	actual = abi["signatures"](expanded, extended=True)
	for key, functions in reviewed.items():
		if not functions:
			# Constant-only and inactive headers have no addresses to take.
			continue
		# errno_location is an XLLC alias for a host-specific accessor.
		names = {public: physical[1:] if (key, public) == ("errno.h", "errno_location") else public
			for public, physical in functions.items()}
		probe = abi["address_probe"](key, names.values())
		# Select the plain Darwin realpath symbol and expose glibc's POSIX extensions
		# only for native ABI checks. Keep suggestion samples on their original profile.
		if key == "stdlib.h":
			probe = "#define _XOPEN_SOURCE 700\n" + probe
		if key == "stdio.h" and sys.platform == "linux":
			# dprintf and fileno are hidden in strict glibc C11 mode.
			probe = "#define _POSIX_C_SOURCE 200809L\n" + probe
		ir = subprocess.check_output([*clang, *flags], input=probe, text=True, timeout=30)
		symbols = abi["addresses"](ir)
		expected = abi["signatures"](ir, extended=True)
		for name, physical in functions.items():
			# A missing or unsupported signature must never compare equal by accident.
			target = symbols.get(names[name])
			if target not in expected or linker(target) != linker(physical) or actual.get(physical) != expected[target]:
				sys.exit(f"native_c_bindings: {key} {name} expected {target} {expected.get(target)}, got {physical} {actual.get(physical)}")


def check_integer_constants(abi, clang, constants, expanded):
	"""Compare imported decimal operands with the host's C types and mathematical values."""
	values = {(name, int(width)): int(value) for name, width, value in
		re.findall(r"^@integer_(\w+) = constant i(\d+) (-?\d+)$", expanded, re.M)}
	for key, groups in constants.items():
		# Use a separate translation unit per header to avoid incidental macro definitions.
		probe = [abi["probe_header"](key)]
		if key == "sys/un.h":
			# Public helpers mirror the native record, including room for the terminator.
			probe.extend(["#include <stddef.h>", "#define SunPathOffset ((int)offsetof(struct sockaddr_un, sun_path))",
				"#define SunPathCapacity ((int)sizeof(((struct sockaddr_un *)0)->sun_path))"])
		if key == "dirent.h":
			# Compare the two public byte offsets directly with the native record.
			probe.extend(["#include <stddef.h>", "#define DirentTypeOffset offsetof(struct dirent, d_type)",
				"#define DirentNameOffset offsetof(struct dirent, d_name)"])
		for (ctype, bits), names in groups.items():
			# Check the C type before widening both sides to avoid unsigned wraparound.
			for name in names:
				if (name, bits) not in values:
					# A missing or malformed expansion must not silently reduce the probe.
					sys.exit(f"native_c_bindings: missing integer expansion {key} {name}")
				value = values[name, bits]
				# Apply the sign after widening so even the minimum signed long is exact.
				literal = f"(__int128){abs(value)}ULL"
				sign = "-" if value < 0 else ""
				probe.append(f'_Static_assert(_Generic(({name}), {ctype}: 1, default: 0) && '
					f'sizeof({name}) * __CHAR_BIT__ == {bits} && (__int128)({name}) == {sign}{literal}, "{name}");')
		result = subprocess.run([*clang, *binding_sdk_flags(), "-std=c11", "-fsyntax-only", "-x", "c", "-"],
			input="\n".join(probe) + "\n", text=True, stderr=subprocess.PIPE, timeout=30)
		if result.returncode:
			# Identify the generating header as well as Clang's failing assertion.
			sys.exit(f"native_c_bindings: {key} integer probe failed\n{result.stderr}")


def check_record_layout(abi, driver, env, clang, work, header, record, native, fields):
	"""Compare imported storage and field addresses with the native record definition."""
	source = [f"&import <{header}> {{ %{record} }}"]
	checks = {"size": (f"&sizeof(%{record})", f"sizeof({native})"),
		"alignment": (f"&alignof(%{record})", f"_Alignof({native})")}
	if header == "time.h" and record == "Timespec":
		# File timestamps borrow two consecutive records from the caller.
		checks["pair_size"] = ("&sizeof([2 x %Timespec])", "sizeof(struct timespec[2])")
		checks["pair_alignment"] = ("&alignof([2 x %Timespec])", "_Alignof(struct timespec[2])")
	probe = [abi["probe_header"](header), "#include <stddef.h>"]
	for field, (ctype, _) in (fields or {}).items():
		# Measure the address selected by the field name rather than assuming declaration order.
		source.append(f"""define i64 @offset_{field}(ptr(%{record}) %p) {{
	%base = ptrtoint ptr %p to i64
	%field = ptrtoint ptr &addr(%p[]/{field}) to i64
	&ret sub i64 %field, %base
}}""")
		member = f"(({native} *)0)->{field}"
		checks[f"offset_{field}"] = (None, f"offsetof({native}, {field})")
		checks[f"width_{field}"] = (f"&sizeof(%p[]/{field})", f"sizeof({member})")
		probe.append(f'_Static_assert(_Generic(({member}), {ctype}: 1, default: 0), "{field} type");')
	for name, (expression, _) in checks.items():
		# Offset functions above use the actual field address. Size queries need no loads.
		if expression:
			source.append(f"define i64 @{name}(ptr(%{record}) %p) {{ &ret {expression} }}")
	path = work / f"{record}.xlls"
	path.write_text("\n".join(source) + "\n")
	if fields is not None:
		# Layout alone cannot distinguish an integer from a floating field of equal width.
		doc = json.loads(subprocess.check_output([driver, "inspect", path, *binding_args(), "--symbol", "%" + record, "--json"],
			env=env, timeout=30))
		# Nested records carry a type name in place of a scalar spelling.
		actual = {field["name"]: field["type"].get("spelling", field["type"].get("name"))
			for field in doc["symbol"]["fields"]}
		if actual != {name: spelling for name, (_, spelling) in fields.items()}:
			sys.exit(f"native_c_bindings: unexpected {record} fields {actual}")
	bitcode = path.with_suffix(".bc")
	build_bitcode(driver, env, path, bitcode)
	# Fold the target's layout expressions into integer returns for C static assertions.
	ir = subprocess.check_output([*clang, *binding_sdk_flags(), "-O1", "-S", "-emit-llvm", bitcode, "-o", "-"],
		text=True, timeout=30)
	values = dict(re.findall(r"^define [^\n]*?@(\w+)\([^\n]*\{[^}]*?ret i64 (\d+)", ir, re.M))
	for name, (_, expected) in checks.items():
		# A missing result must fail even when the expected offset is zero.
		if name not in values:
			sys.exit(f"native_c_bindings: unresolved {record} layout {name}")
		probe.append(f'_Static_assert({expected} == {values[name]}, "{record} {name}");')
	subprocess.run([*clang, *binding_sdk_flags(), "-std=c11", "-fsyntax-only", "-x", "c", "-"],
		input="\n".join(probe) + "\n", text=True, check=True, timeout=30)


def check_float_constants(clang, groups, bitcode):
	"""Compare LLVM's exact printed operands after both front ends round the literals."""
	probe = ["#include <float.h>"]
	for names in groups.values():
		# Preserve the macro type so a promotion to double remains visible.
		probe.extend(f"const __typeof__({name}) real_{name} = {name};" for name in names)
	flags = [*binding_sdk_flags(), "-std=c11", "-S", "-emit-llvm", "-x", "c", "-", "-o", "-"]
	native = subprocess.check_output([*clang, *flags], input="\n".join(probe), text=True, timeout=30)
	imported = subprocess.check_output([llvm / "llvm-dis", bitcode, "-o", "-"], text=True, timeout=30)
	pattern = r"^@real_(\w+) = .*?constant ((?:float|double) [^,\s]+)"
	expected = dict(re.findall(pattern, native, re.M))
	actual = dict(re.findall(pattern, imported, re.M))
	for ctype, names in groups.items():
		# Require every reviewed operand even if both producers omitted a global.
		for name in names:
			if not expected.get(name, "").startswith(ctype + " ") or actual.get(name) != expected[name]:
				sys.exit(f"native_c_bindings: {name} expected {ctype} from {expected.get(name)}, got {actual.get(name)}")


def check_open_calls(abi, clang, bitcode):
	"""Compare promoted file and semaphore creation arguments and mode-free reopen with Clang."""
	flags = [*binding_sdk_flags(), "-S", "-emit-llvm", "-o", "-"]
	native = subprocess.check_output([*clang, *flags, "-std=c11", "-O0", "-fno-builtin",
		"tests/libc/native/open.c"], text=True, timeout=30)
	# Fold the consumer's flag expressions without changing the executable under test.
	imported = subprocess.check_output([*clang, *flags, "-O1", bitcode], text=True, timeout=30)

	def arguments(ir, name):
		"""Retain the integer widths and values after the path in each variadic creation or reopen call."""
		calls = []
		for symbol, args in re.findall(r"call (?:ptr|i32) \(ptr, i32, \.\.\.\) (@\S+?)\(ptr [^,\n]+, ([^)]+)\)", ir):
			# Darwin may spell the same external name with an explicit assembler prefix.
			if abi["linker_name"](symbol) == abi["linker_name"](name):
				calls.append(args.replace("noundef ", ""))
		return calls

	for name, count in (("@open", 3), ("@sem_open", 1)):
		# Missing calls must fail even when both sets of operands are empty.
		expected, actual = arguments(native, name), arguments(imported, name)
		if len(expected) != count or actual != expected:
			sys.exit(f"native_c_bindings: expected {name} arguments {expected}, got {actual}")


def check_mode_calls(abi, clang, bitcode):
	"""Check actual creation modes and the umask result against native Clang calls."""
	flags = [*binding_sdk_flags(), "-S", "-emit-llvm", "-O0", "-o", "-"]
	native = subprocess.check_output([*clang, *flags, "-std=c11", "-fno-builtin",
		"tests/libc/native/open.c"], text=True, timeout=30)
	imported = subprocess.check_output([*clang, *flags, bitcode], text=True, timeout=30)

	def modes(ir):
		# Compare the return convention and last constant mode, ignoring register names.
		for result, symbol, args in re.findall(r"call ((?:zeroext )?i(?:16|32)) (?:\(i32, ptr, i32, \.\.\.\) )?(@\S+?)\(([^)]+)\)", ir):
			name = abi["linker_name"](symbol)
			if name == abi["linker_name"]("@openat") and args.count(",") != 3:
				continue  # No creation mode on a three-argument openat.
			mode = args.split(", ")[-1].replace("noundef ", "")
			if re.fullmatch(r"i(?:16|32) (?:zeroext )?\d+", mode):
				yield name, (result, mode)

	expected, actual = dict(modes(native)), dict(modes(imported))
	for symbol in ("@umask", "@chmod", "@mkdirat", "@openat"):
		name = abi["linker_name"](symbol)
		if name not in expected or actual.get(name) != expected[name]:
			sys.exit(f"native_c_bindings: {symbol} expected {expected.get(name)}, got {actual.get(name)}")


def check_layouts(abi, driver, env, clang, work, host, declarations):
	"""Check public identities without assuming the layout of private storage."""
	records = json.loads(Path("tests/libc/fixtures/layouts.json").read_text())["records"]
	opaque = {item["name"] for item in declarations if item.get("rhs") == "opaque"}
	for record, spec in records.items():
		if host in spec.get("opaque", []):
			if "%" + record not in opaque:
				sys.exit(f"native_c_bindings: expected opaque %{record} on {host}")
			continue
		# A private typedef promises size and alignment without exposing member names.
		native = f"struct {spec['tag']}" if "tag" in spec else spec["typedef"]
		fields = spec.get("fields")
		if "platform" in spec:
			fields = fields | spec["platform"][host]
		check_record_layout(abi, driver, env, clang, work, spec["header"], record, native, fields)


def check_binding_annotations(functions, symbols, exceptions):
	"""Check exceptional slots by public name, including redirected physical declarations."""
	fixture = json.loads(Path("tests/libc/fixtures/contracts.json").read_text())
	contracts = fixture["common"] | fixture[sys.platform]
	# Keep both exact callback spellings alongside recursive Clang checks.
	difference = contracts.keys() ^ (exceptions | {"signal", "pthread_create"})
	if difference:
		sys.exit(f"native_c_bindings: inconsistent source contracts {sorted(difference)}")
	for name, slots in contracts.items():
		item = functions[symbols[name]]
		if item.get("owned"):
			sys.exit(f"native_c_bindings: unexpected owned result for {name}")
		actual = {"return": item["return"]}
		for index, arg in enumerate(item["parameters"]):
			if arg["mode"] != "ordinary":
				sys.exit(f"native_c_bindings: expected ordinary {name} argument {index}, got {arg}")
			actual[str(index)] = arg["type"]
		# A scalar can rely on the ABI check. A pointer must have an explicit contract.
		for slot, value in actual.items():
			if value["kind"] == "pointer" and slot not in slots:
				sys.exit(f"native_c_bindings: missing {name} pointer slot {slot}")
		for slot, expected in slots.items():
			if actual.get(slot, {}).get("spelling") != expected:
				sys.exit(f"native_c_bindings: expected {name} slot {slot} to be {expected}, got {actual.get(slot)}")


def source_exceptions():
	"""Contracts that cannot be inferred by matching public C types."""
	# Like posix_spawn, execvp borrows pointer slots with erased string pointees.
	names = {"execvp"}
	# Erased socket families, fixed arrays and decayed argument vectors.
	names.update(("bind", "connect", "accept", "getsockname", "getpeername", "sendto", "recvfrom",
		"getnameinfo", "socketpair", "posix_spawn", "posix_spawnp", "futimens", "utimensat"))
	# Loader handles stand for void *, directory entries expose borrowed bytes.
	names.update(("dlopen", "dlsym", "dlclose", "readdir"))
	if sys.platform == "linux":
		# Opaque transformation descriptors and a decayed timeval array.
		names.update(("wctrans", "towctrans", "utimes"))
	else:
		# Darwin clockid_t is an enum, not a builtin integer type.
		names.update(("clock_gettime", "clock_getres"))
	return names


def check_source_types(abi, functions, reviewed, clang):
	"""Recover every active prototype in one native Clang batch."""
	audit = runpy.run_path("tools/libc/bindings-audit.py")
	start = time.perf_counter()
	source = Path("tests/libc/native/readonly.c").read_text()
	symbols = {}
	for header, declarations in reviewed.items():
		if declarations and f"<{header}>" not in source:
			source += f"#include <{header}>\n"
		for public, physical in declarations.items():
			# errno_location is only an XLLC name. scanf and friends have public C names.
			name = physical[1:] if (header, public) == ("errno.h", "errno_location") else public
			if name in symbols:
				sys.exit(f"native_c_bindings: duplicate C probe {name}")
			symbols[name] = physical[1:]
	if set(symbols.values()) != functions.keys() or len(symbols) != len(functions):
		sys.exit("native_c_bindings: prototype inventory differs from inspected functions")

	def compile_c(text, *args):
		return subprocess.run([*clang, *binding_sdk_flags(), "-std=c11", "-fno-builtin", *args, "-x", "c", "-"],
			input=text, text=True, stdout=subprocess.PIPE, check=True, timeout=30)

	macros = dict(re.findall(r"^#define (\w+) (.*)$", compile_c(source, "-E", "-dM").stdout, re.M))
	records = json.loads(Path("tests/libc/fixtures/layouts.json").read_text())["records"]
	tags = {spec["tag"]: "%" + key for key, spec in records.items() if "tag" in spec}
	typedefs = {spec["typedef"]: "%" + key for key, spec in records.items() if "typedef" in spec}
	# The stat probe checks its own platform layout. pthread_t has a platform-dependent alias.
	tags["stat"] = "%Stat"
	typedefs["pthread_t"] = "%Pthread"
	used = set()

	def identity(node):
		# Never infer a public identity from the underlying representation of a typedef.
		name = node.get("name")
		mapped = audit["handle"](node)
		if node.get("kind") == "RecordType" and node.get("spelling") == f"struct {name}":
			mapped = tags.get(name)
		elif node.get("kind") == "TypedefType" and "review" not in node and name not in audit["HANDLES"]:
			mapped = typedefs.get(name)
		if mapped:
			used.add(mapped)
		return mapped

	exceptions = source_exceptions()
	check_binding_annotations(functions, symbols, exceptions)
	protected = {"memchr", "strchr", "strrchr", "strpbrk", "strstr", "index", "rindex",
		"wcschr", "wcsrchr", "wcspbrk", "wcsstr", "wmemchr", "dlerror", "strerror",
		"setlocale", "localeconv", "gmtime", "localtime"}
	numbers = set(itertools.chain.from_iterable(abi["END_POINTERS"].values())).union(abi["WIDE_NUMBERS"])
	direct = named = 0
	for name, tree in audit["recover_types"](compile_c, source, symbols, macros).items():
		if tree.get("kind") != "FunctionProtoType" or "review" in tree:
			sys.exit(f"native_c_bindings: unresolved {name} prototype: {tree}")
		if name in exceptions:
			continue
		item = functions[symbols[name]]
		# Require XLLC's stronger protection before comparing the actual C pointees.
		if name in protected:
			if not item["return"].get("readonly"):
				sys.exit(f"native_c_bindings: writable borrowed result of {name}")
			item = item | {"return": dict(item["return"], readonly=False)}
		elif name in numbers:
			first, end, *rest = item["parameters"]
			element = end["type"].get("element", {})
			if not element.get("readonly"):
				sys.exit(f"native_c_bindings: writable borrowed end pointer of {name}")
			slot = dict(end["type"], element=dict(element, readonly=False))
			item = dict(item, parameters=[first, dict(end, type=slot), *rest])
		# Ownership is checked independently. Compare only the underlying value types here.
		if name in ("fopen", "malloc", "calloc", "opendir"):
			item = dict(item, owned=False)
		if name in ("fclose", "free", "closedir"):
			release, = item["parameters"]
			item = dict(item, parameters=[dict(release, mode="ordinary")])
		used.clear()
		if not audit["prototype_matches"](tree, item, identity):
			sys.exit(f"native_c_bindings: changed {name} access or mode for {tree['spelling']}")
		if used:
			named += 1
		else:
			direct += 1
	if exceptions - symbols.keys():
		sys.exit(f"native_c_bindings: stale exceptions {exceptions - symbols.keys()}")
	print(f"Native prototypes: {len(symbols)} active, {direct} direct, {named} named, "
		f"{len(exceptions)} exceptions in {time.perf_counter() - start:.3f}s")


def check_rejections(result, path, expected):
	"""Match each diagnostic to the offending operand in the consumer fixture."""
	if result.returncode != 1:
		sys.exit(f"native_c_bindings: {path} expected exit 1, got {result.returncode}: {result.stderr!r}")
	source = path.read_bytes()
	try:
		errors = json.loads(result.stdout)["diagnostics"]
		if not errors or len(errors) != len(expected):
			sys.exit(f"native_c_bindings: {path} expected {expected}, got {errors}")
		for error, line in zip(errors, expected):
			code, operand = line.split()
			# Consumer failures point to the last use, including the second free and fclose.
			# The unavailable Mach name must fail at the import, before its call.
			token = operand.encode()
			start = source.index(token) if code == "missing_import_export" else source.rindex(token)
			location = error["location"]
			if (error["code"] != code or Path(location["path"]).resolve() != path.resolve()
					or location["range"] != [start, start + len(token)]):
				sys.exit(f"native_c_bindings: {path} expected {line} at byte {start}, got {error}")
			if operand == "%wrong" and "ptr(%FILE)" not in error["message"]:
				sys.exit(f"native_c_bindings: wrong stream diagnostic {error}")
	except (KeyError, TypeError, ValueError) as exc:
		sys.exit(f"native_c_bindings: {path} invalid diagnostics ({exc}): {result.stdout!r}")


def check_consumers(driver, env):
	"""Check permitted calls and each intentionally rejected operand."""
	subprocess.run([driver, "check", "tests/libc/native/readonly.xlls", *binding_args()],
		env=env, check=True, timeout=30)
	path = Path("tests/libc/native/rejected.xlls")
	result = subprocess.run([driver, "check", path, *binding_args(), "--json"],
		env=env, capture_output=True, timeout=30)
	expected = path.with_suffix(".expected").read_text().splitlines()
	if sys.platform == "darwin":
		expected.append("argument_type_mismatch %words")
	check_rejections(result, path, [line for line in expected if line and not line.startswith("#")])


class Catalogue(NamedTuple):
	"""Validated source evidence and the generated consumer fragment for each header."""
	sources: dict
	functions: dict
	constants: dict
	origins: dict
	alias_refs: dict
	skips: set


def catalogue_profiles(abi):
	"""Validate every target selection independently of the installed toolchain."""
	headers = catalogue["inventory"](directory)
	select = catalogue["SOURCE"]["selected_ranges"]
	for host, arch in catalogue["SOURCE"]["PROFILES"]:
		sources = {}
		exports = abi["aliases"](host)
		origins = {}
		reviewed = {key: {} for key in headers}
		requests = []
		alias_refs = {}
		required = abi["required_constants"](host, arch)
		if required.keys() - headers.keys():
			# Losing a constant-only header also removes every opportunity to probe it.
			sys.exit(f"native_c_bindings: missing constant headers {required.keys() - headers.keys()}")
		constants = {}
		skips = set()
		for index, (key, source) in enumerate(headers.items()):
			# Apply the catalogue selector without opening dependencies on the other host.
			data = source.read_bytes()
			body = b"".join(data[a:b] for a, b in select(data, source, (host, arch))).decode()
			# Audit only active omission comments, retaining the header and reason.
			for reason in re.findall(r"^[ \t]*; @skip\b(.*)$", body, re.M):
				# Every active omission needs one public name and a nonempty reason.
				match = re.fullmatch(r"(\w+) — (.+)", reason.strip())
				if not match or (key, match[1]) in skips:
					sys.exit(f"native_c_bindings: invalid {key} omission {reason!r}")
				skips.add((key, match[1]))
			aliases = {target: alias for alias, target in re.findall(r"^\s*(@\w+)\s*=\s*&alias\s+(@\w+)", body, re.M)}
			for physical, public in aliases.items():
				# Keep exceptional redirects fixed. Other public names are checked by Clang.
				if (key, physical) in exports and exports.pop((key, physical)) != public:
					sys.exit(f"native_c_bindings: unexpected {host} alias {physical} as {public}")
			start = len(requests)
			requests.append(f"&import <{key}> as h{index}")
			active = re.findall(r"^\s*&const\s+(\w+)\s*=", body, re.M)
			groups = {kind: list(names) for kind, names in required.get(key, {}).items()}
			baseline = {name for names in groups.values() for name in names}
			if key == "float.h":
				# Compile real operands at their declared precision alongside the integer limits.
				for ctype, names in abi["FLOAT_VALUES"].items():
					baseline.update(names)
					requests.extend(f"@real_{name} = constant {ctype} h{index}::&{name}" for name in names)
			if key == "wctype.h":
				# The imported -1 sentinel and unsigned host spelling share a bit pattern.
				baseline.add("WEOF")
				requests.append(f"@wide_eof = constant i32 h{index}::&WEOF")
			if len(active) != len(set(active)):
				# A duplicate would generate two identical global operand names.
				sys.exit(f"native_c_bindings: {host} {key} duplicate constants")
			if baseline.difference(active):
				# Reject a lost baseline constant even when another takes its place.
				sys.exit(f"native_c_bindings: {host} {key} missing constants {baseline.difference(active)}")
			for name in active:
				if (key, name) in skips:
					# Active constants cannot also be deferred.
					sys.exit(f"native_c_bindings: conflicting {key} constant {name}")
				if name not in baseline:
					# Ordinary macros must pass the host int type, width and value assertions.
					groups.setdefault(("int", 32), []).append(name)
			if groups:
				# Generate a separate C translation unit only for headers with integers.
				constants[key] = groups
				for (_, bits), names in groups.items():
					requests.extend(f"@integer_{name} = constant i{bits} h{index}::&{name}" for name in names)
			for line in map(str.strip, body.splitlines()):
				# The public spelling may differ from the physical declaration.
				if not re.match(r"declare\b", line):
					continue
				match = re.search(r"@([A-Za-z_]\w*)\s*\(", line)
				if not match:
					# Unsupported spellings must never silently remove a native probe.
					sys.exit(f"native_c_bindings: unsupported {key} declaration {line!r}")
				name = "@" + match[1]
				public = aliases.get(name, name)[1:]
				if (key, public) in skips or (key, name[1:]) in skips or line in origins:
					# Duplicates and contradictory skips can otherwise hide a lost export.
					sys.exit(f"native_c_bindings: conflicting {key} declaration {public}")
				if public in reviewed[key]:
					# Never let a second declaration replace a probe.
					sys.exit(f"native_c_bindings: duplicate {key} declaration {public}")
				reviewed[key][public] = name
				origins[line] = source.resolve()
				requests.append(f"@ref{len(requests)} = constant ptr h{index}::@{public}")
				if name in aliases:
					# Both source names must lower to the same physical address.
					alias_refs[name] = len(requests) - 1
					requests.append(f"@ref{len(requests)} = constant ptr h{index}::{name}")
			sources[key] = "\n".join(requests[start:]) + "\n"
		if exports:
			# The physical functions may still link after losing their public aliases.
			sys.exit(f"native_c_bindings: missing {host} aliases {exports}")
		for key, names in abi["required_functions"](host).items():
			# Missing names cannot be detected by inspecting only the functions that remain.
			missing = names - reviewed.get(key, {}).keys()
			if missing:
				sys.exit(f"native_c_bindings: {host} missing {key} {sorted(missing)}")
		omissions = abi["omissions"](host)
		mach = abi["MACH"]
		if host == "darwin":
			# Require a reason only for Mach calls that remain unbound.
			omissions.update((mach, name) for name in abi["PILOTS"][mach] if name not in reviewed[mach])
			misplaced = skips & abi["LINUX_OMISSIONS"]
			if misplaced:
				sys.exit(f"native_c_bindings: misplaced Linux omissions {misplaced}")
		elif reviewed.pop(mach, {}):
			# There is no native Mach SDK header to probe on Linux.
			sys.exit("native_c_bindings: expected Mach clock omission on Linux")
		if omissions - skips:
			# Additional reasoned omissions are allowed without editing the coverage floor.
			sys.exit(f"native_c_bindings: {host} missing omissions {omissions - skips}")
		yield (host, arch), Catalogue(sources, reviewed, constants, origins, alias_refs, skips)


def native_c_bindings():
	"""Check path-derived header imports against independent host ABI evidence."""
	tools = catalogue
	env = dict(os.environ)
	clang = [os.environ.get("CLANG") or str(llvm / "clang")]
	link = clang + binding_sdk_flags() + shlex.split(os.environ.get("LDFLAGS", ""))
	abi = runpy.run_path("tools/libc/binding_abi.py")
	native = tools["SOURCE"]["native_profile"]()

	def link_consumer(source, app, inputs=()):
		bitcode = app.with_suffix(".bc")
		build_bitcode(driver, env, source, bitcode)
		subprocess.run([*link, *inputs, bitcode, "-o", app], check=True, timeout=30)

	def run_consumer(source, app, *args, inputs=(), timeout=15):
		link_consumer(source, app, inputs)
		subprocess.run([app, *args], check=True, timeout=timeout)

	for (host, arch), plan in catalogue_profiles(abi):
		if (host, arch) != native:
			# Only the native inventory can be linked on this runner.
			continue
		with tempfile.TemporaryDirectory(dir=build, prefix="C bindings ") as folder:
			work = Path(folder)
			all_headers = work / "all.xlls"
			all_headers.write_text("".join(plan.sources.values()))
			reviewed = plan.functions
			doc = json.loads(subprocess.check_output([driver, "inspect", all_headers, *binding_args(), "--json"], env=env))
			actual = {}
			for item in doc["declarations"]:
				# Check original physical spans for every activated function.
				if item["kind"] == "function":
					source = Path(doc["sources"][item["source"]])
					actual[selected(source.read_bytes(), item)] = source
			if actual != plan.origins:
				# Missing or misplaced functions indicate a provider or alias mismatch.
				sys.exit(f"native_c_bindings: wrong host declarations {actual.items() ^ plan.origins.items()}")
			expanded = subprocess.check_output([driver, "expand", all_headers, *binding_args()], env=env, timeout=30).decode()
			if host == "darwin":
				# Darwin declares mkdtemp in unistd.h outside the POSIX realpath profile.
				reviewed["unistd.h"]["mkdtemp"] = reviewed["stdlib.h"].pop("mkdtemp")
			for physical, first in plan.alias_refs.items():
				# Check both operands independently of Clang's public ABI evidence.
				for slot in (first, first + 1):
					if f"@ref{slot} = constant ptr {physical}" not in expanded.splitlines():
						sys.exit(f"native_c_bindings: wrong alias address for {physical}")
				if len(re.findall(rf"^declare .* {physical}\(", expanded, re.M)) != 1:
					# Neither spelling may generate another declaration or a wrapper.
					sys.exit(f"native_c_bindings: expected one declaration of {physical}")
			# The catalogue requires the noreturn annotation separately from the C call shape.
			normalized, matches = re.subn(r"(@_exit\([^()]*\)) noreturn$", r"\1", expanded, flags=re.M)
			if matches != 1:
				sys.exit("native_c_bindings: lost _exit noreturn")
			if "@wide_eof = constant i32 -1" not in expanded.splitlines():
				# The native wctype.h probe separately checks the host bit pattern.
				sys.exit("native_c_bindings: changed WEOF sentinel")
			check_binding_abi(abi, clang, reviewed, normalized)
			check_integer_constants(abi, clang, plan.constants, expanded)
			check_layouts(abi, driver, env, clang, work, host, doc["declarations"])
			functions = {item["name"][1:]: item for item in doc["declarations"] if item["kind"] == "function"}
			check_ownership(functions)
			run_consumer("tests/libc/native/heap.xlls", work / "heap")
			check_source_types(abi, functions, reviewed, clang)
			check_consumers(driver, env)
			run_consumer("tests/libc/native/stat.xlls", work / "stat", inputs=("-std=c11", "tests/libc/native/stat.c"))
			# Short relative socket paths fit even when the checkout path exceeds sun_path.
			local = work / "local"
			link_consumer("tests/libc/native/local.xlls", local)
			check_mode_calls(abi, clang, local.with_suffix(".bc"))
			scratch = work / "scratch"
			scratch.mkdir()
			subprocess.run([local.resolve()], cwd=scratch, check=True, timeout=15)
			if any(scratch.iterdir()):
				sys.exit("native_c_bindings: local socket or directory left behind")
			# Streams need an existing file, its directory and a missing path.
			run_consumer("tests/libc/native/streams.xlls", work / "streams",
				work / "streams.bc", work, work / "absent", timeout=10)
			build_bitcode(driver, env, all_headers, work / "all.bc")
			check_float_constants(clang, abi["FLOAT_VALUES"], work / "all.bc")
			invalid = work / "invalid/bad.name.h.xlls"
			invalid.parent.mkdir()
			invalid.touch()
			try:
				# The inventory must reject sources the disk loader cannot address.
				tools["inventory"](invalid.parent)
			except ValueError as error:
				# A missing directory would not exercise the component grammar.
				if "invalid binding path" not in str(error):
					raise
			else:
				# A silently ignored file would drop part of the maintained surface.
				sys.exit("native_c_bindings: accepted invalid binding filename")
			# Use the same selective import on both sides of the host guard.
			ticks = Path("tests/libc/native/mach_time.xlls")
			if host == "darwin":
				# Exercise the actual SDK symbol with explicit bindings.
				link_consumer(ticks, work / "ticks")
				refs = abi["undefined_symbols"](work / "ticks")
				if abi["linker_name"]("@mach_absolute_time") not in refs:
					# An unused import alone would also build and exit successfully.
					sys.exit("native_c_bindings: missing Mach clock reference")
				subprocess.run([work / "ticks"], check=True, timeout=15)
			else:
				# Reject the unavailable name before lowering or linking.
				result = subprocess.run([driver, "inspect", ticks, *binding_args(), "--json"], env=env, capture_output=True, timeout=15)
				check_rejections(result, ticks, ["missing_import_export @mach_absolute_time"])
			probe = Path("tests/libc/native/c_bindings.xlls")
			bitcode = work / "probe.bc"
			app = work / "probe"
			build_bitcode(driver, env, probe, bitcode)
			check_open_calls(abi, clang, bitcode)
			# Inspect the consumer separately so the address inventory cannot mask folded calls.
			obj = work / "probe.o"
			subprocess.run([*clang, *binding_sdk_flags(), "-c", bitcode, "-o", obj], check=True, timeout=30)
			refs = abi["undefined_symbols"](obj)
			for name in ("@hypot", "@sinf"):
				# The runtime probe must exercise both scalar calling conventions.
				if abi["linker_name"](name) not in refs:
					sys.exit(f"native_c_bindings: missing math reference {name}")
			# Export a known integer only from the temporary library, never the executable.
			library = work / ("fixture.dylib" if host == "darwin" else "fixture.so")
			mode = "-dynamiclib" if host == "darwin" else "-shared"
			subprocess.run([*link, "-fPIC", mode, "tests/libc/native/library.c", "-o", library],
				check=True, timeout=30)
			# Darwin supplies these through libSystem. Keep Linux libraries after both inputs.
			libraries = ["-lm", "-pthread", "-ldl"] if host == "linux" else []
			subprocess.run([*link, obj, work / "all.bc", *libraries, "-o", app], check=True, timeout=30)
			# A private directory and deterministic child umask allow an exclusive create and reopen.
			path = work / "descriptor input"
			# Keep the exclusive semaphore name within Darwin's length limit.
			name = "/xllc-" + os.urandom(10).hex()
			result = subprocess.run([app, path, work, name, library.resolve()], capture_output=True, timeout=10, umask=0o077)
			expected = probe.with_suffix(".stdout").read_bytes().split(b"\n", 2)[2]
			if result.returncode or result.stdout != expected or result.stderr:
				# A correct exit alone cannot demonstrate that the variadic conversion worked.
				sys.exit(f"native_c_bindings: host calls failed: {result}")
			# Distinct whole seconds expose a reversed pair or incorrect stride.
			info = path.stat()
			if (info.st_atime_ns, info.st_mtime_ns) != (1_000_000_000 * 10**9, 1_100_000_000 * 10**9):
				sys.exit("native_c_bindings: incorrect access or modification time")


if __name__ == "__main__":
	# Allow direct execution before any other test has created the output tree.
	build.mkdir(parents=True, exist_ok=True)
	native_c_bindings()
	print("PASS native_c_bindings")
