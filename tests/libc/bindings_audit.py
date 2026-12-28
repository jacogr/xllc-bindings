# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Run the Clang type recovery tests outside the compiler suite."""

import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


AUDIT = runpy.run_path(str(Path(__file__).resolve().parents[2] / "tools/libc/bindings-audit.py"))
CLANG = os.environ.get("CLANG") or str(Path(os.environ.get("LLVM_BIN", "")) / "clang")
FIXTURES = Path(__file__).with_name("fixtures") / "audit"


def cases(name):
	"""Read independent expectations without saving host-specific Clang output."""
	return json.loads((FIXTURES / name).read_text())["cases"]


class AuditCase(unittest.TestCase):
	def assertFields(self, actual, expected, path=""):
		"""Compare selected fields, requiring exact ownership slot maps."""
		if isinstance(expected, dict) and not path.endswith("/parameters"):
			self.assertIsInstance(actual, dict, path)
			for key, value in expected.items():
				self.assertIn(key, actual, path)
				self.assertFields(actual[key], value, f"{path}/{key}")
		else:
			self.assertEqual(actual, expected, path)


class TargetGuards(unittest.TestCase):
	"""Keep catalogue omissions and exports scoped to the same target."""

	def test_nested_profiles(self):
		"""Retain original byte ranges only for the selected OS and architecture."""
		source = (FIXTURES / "profiles.xlls").read_bytes()
		preamble = source.split(b"&cfg", 1)[0]
		for os_name, arch, expected in cases("recovery.json")["profiles"]:
			with self.subTest(os=os_name, arch=arch):
				ranges = AUDIT["SOURCE"]["selected_ranges"](source, "example", (os_name, arch))
				active = b"".join(source[a:b] for a, b in ranges)
				self.assertEqual(active.removeprefix(preamble).strip(), expected.encode())

	def test_invalid_profile_and_selector(self):
		"""Reject unknown profiles and values from the wrong selector."""
		for os_name, arch, source, error in cases("recovery.json")["invalid"]:
			with self.assertRaisesRegex(ValueError, error):
				list(AUDIT["SOURCE"]["selected_ranges"](source.encode(), "example", (os_name, arch)))


class TypeRecovery(AuditCase):
	"""Check real compiler evidence alongside intentionally incomplete AST fragments."""

	@classmethod
	def setUpClass(cls):
		"""Collect the reviewed batch once and reuse the audited target flags."""
		AUDIT["WORK"].mkdir(parents=True, exist_ok=True)
		cls.types = {}
		cls.profile, _, cls.addresses, cls.ir = AUDIT["probe"](CLANG, types=cls.types)

		def compile_c(text, *args):
			return subprocess.run([CLANG, *cls.profile["flags"], *args, "-x", "c", "-"],
				input=text, capture_output=True, text=True, check=True)

		source = (FIXTURES / "types.c").read_text()
		pre = compile_c(source, "-E", "-dM")
		macros = dict(re.findall(r"^#define (\w+) (.*)$", pre.stdout, re.M))
		cls.expected = cases("types.json")
		# Request a repeated name as well as a repeated C declaration.
		names = [*cls.expected, "example"]
		cls.trees = AUDIT["recover_types"](compile_c, source, names, macros)

	def test_candidates(self):
		"""Check qualified declarations, lowered signatures and required review reasons."""
		self.assertEqual(list(self.trees), list(self.expected))
		for name, expected in self.expected.items():
			with self.subTest(name=name):
				reasons = []
				draft = AUDIT["candidate"]("@" + name, self.trees[name], reasons)
				self.assertEqual(draft, (expected["declaration"], expected["abi"]))
				if "reasons" in expected:
					for reason in expected["reasons"]:
						self.assertIn(reason, reasons)
				else:
					self.assertEqual(reasons, [])

	def test_pilot(self):
		"""Recover only reviewed names and independently check the three bound prototypes."""
		self.assertEqual(list(self.types), AUDIT["REVIEWED"])
		for tree in self.types.values():
			# No declaration-only expression node can substitute for a function prototype.
			self.assertEqual(tree["kind"], "FunctionProtoType")
			self.assertEqual(tree["cc"], "cdecl")
			self.assertFalse(tree["variadic"])
		signatures = AUDIT["signatures"](self.ir)
		for name, expected in cases("llvm.json")["pilot"].items():
			# Check the prediction and independent native declaration against a fixed ABI.
			_, predicted = AUDIT["candidate"]("@" + name, self.types[name], [])
			self.assertEqual(predicted, expected)
			self.assertEqual(signatures[self.addresses[name]], expected)

	def test_recursive(self):
		"""Check information absent from the draft, including the opaque callback."""
		left, right, erased, size, record, callback = self.trees["example"]["parameters"]
		base = AUDIT["qualified_type"]
		# A readonly bit alone would also accept const volatile at either depth.
		char = {"kind": "BuiltinType", "spelling": "char", "bits": 8}
		const_char = {"qualifiers": ["const"], "inner": char}
		const_slot = {"qualifiers": ["const"], "inner": {"kind": "PointerType", "inner": char}}
		self.assertFields(left["inner"], {"kind": "PointerType", "inner": const_char})
		self.assertFields(right["inner"], const_slot)
		self.assertFields(erased, {"bits": 64, "inner": {"spelling": "void"}})
		self.assertEqual(size["spelling"], "size_t")
		self.assertFields(base(size)[0], {"bits": 64, "signed": False})
		tag, _ = base(record["inner"])
		self.assertFields(tag, {"kind": "RecordType", "name": "Handle"})
		self.assertIn("review", tag)
		self.assertEqual(callback["spelling"], "Callback")
		pointer, _ = base(callback)
		proto, _ = base(pointer["inner"])
		self.assertFields(proto, {"kind": "FunctionProtoType", "cc": "cdecl", "variadic": True,
			"result": {"bits": 32, "signed": True}})
		self.assertFields(proto["parameters"][0], {"kind": "PointerType", "inner": const_slot})

	def test_floating_slots(self):
		"""Distinguish floating arguments from integers and reject uncertain storage."""
		for fixed, signature, changed in cases("llvm.json")["floating"].values():
			self.assertEqual(AUDIT["signatures"](fixed, extended=True), {"@pair": signature})
			self.assertNotEqual(AUDIT["abi_declaration"](fixed, "@pair"), AUDIT["abi_declaration"](changed, "@pair"))
		for spelling, profile in cases("recovery.json")["unsupported_float"]:
			node = AUDIT["type_tree"](dict(kind="BuiltinType", type={"qualType": spelling}), profile)
			self.assertIn("review", node)
			self.assertEqual(AUDIT["render_type"](node, []), (None, None))
			self.assertFalse(AUDIT["source_matches"](node, dict(spelling="i64")))

	def test_roots(self):
		"""Ignore unrelated matches, deduplicate equivalent roots and retain gaps explicitly."""
		fixture = cases("recovery.json")
		root = fixture["prototype"]
		roots = [*fixture["other_roots"], root, dict(root, id="another")]
		text = "\n".join(map(json.dumps, roots))
		result = AUDIT["probe_types"](text, ["example", "missing", "partial"], {})
		self.assertEqual(result["example"]["parameters"], [])
		self.assertIn("review", result["missing"])
		self.assertIn("review", result["partial"])
		bad = json.dumps(dict(root, inner=None))
		self.assertIn("conflicting", AUDIT["probe_types"](text + bad, ["example"], {})["example"]["review"])

	def test_incomplete(self):
		"""A display spelling cannot replace missing evidence or a target macro."""
		recover = AUDIT["type_tree"]
		for node in cases("recovery.json")["incomplete"]:
			with self.subTest(node=node):
				self.assertIn("review", recover(node, {}))
		char = dict(kind="BuiltinType", type={"qualType": "char"})
		self.assertFalse(recover(char, {"__CHAR_BIT__": "8", "__CHAR_UNSIGNED__": "1"})["signed"])
		self.assertTrue(recover(char, {"__CHAR_BIT__": "8"})["signed"])

	def test_review(self):
		"""Retain the nested evidence when a convention or qualifier needs review."""
		proto = cases("recovery.json")["missing_convention"]
		tree = AUDIT["type_tree"](proto, {"__CHAR_BIT__": "8"})
		self.assertIn("review", tree)
		param = tree["parameters"][0]
		self.assertIn("review", param)
		self.assertEqual(param["qualifiers"], ["volatile"])
		self.assertEqual(param["inner"]["bits"], 8)

	def test_pointer_attributes(self):
		"""Accept one proven nullability wrapper without losing pointee qualifiers."""
		macros = {"__CHAR_BIT__": "8", "__SIZEOF_POINTER__": "8"}
		pointer = cases("recovery.json")["nullable"]
		inspect = {"kind": "pointer", "readonly": True, "element": {"spelling": "i8"}}
		def matches(node):
			return AUDIT["source_matches"](AUDIT["type_tree"](node, macros), inspect)

		self.assertTrue(matches(pointer))
		for spelling in ("char * _Nullable", "const char * _Unknown", "const char * _Nonnull _Nullable"):
			self.assertFalse(matches(dict(pointer, type={"qualType": spelling})))
		self.assertFalse(matches(dict(pointer, inner=pointer["inner"] * 2)))
		pointer["inner"][0]["inner"][0]["qualifiers"] = "const volatile"
		self.assertFalse(matches(pointer))

	def test_handles(self):
		"""Retain slot const and public handle identities without adopting private layouts."""
		rows = {}
		for name in ("sample", "typed", "single", "twice"):
			draft, _ = AUDIT["candidate"]("@" + name, self.trees[name], [])
			rows[name] = dict(declaration=draft, category="missing")
		definitions = AUDIT["opaque_declarations"](rows)
		self.assertEqual(definitions, "%FILE = type opaque\n%DIR = type opaque\n")
		path = AUDIT["WORK"] / "handles.xlls"
		path.write_text(definitions + "".join(row["declaration"] + "\n" for row in rows.values()))
		doc = json.loads(subprocess.check_output([AUDIT["XLLC"], "inspect", path, "--json"]))
		items = {item["name"]: item for item in doc["declarations"]}
		for name in rows:
			self.assertTrue(AUDIT["prototype_matches"](self.trees[name], items["@" + name]))

	def test_wrong_contracts(self):
		"""Reject independently authored declarations even when pointer ABIs agree."""
		doc = json.loads(subprocess.check_output([AUDIT["XLLC"], "inspect", FIXTURES / "wrong.xlls", "--json"]))
		items = {item["name"]: item for item in doc["declarations"]}
		self.assertTrue(AUDIT["prototype_matches"](self.trees["start"], items["@start"]))
		for name, expected in self.expected.items():
			for wrong in expected.get("reject", []):
				with self.subTest(declaration=wrong):
					self.assertFalse(AUDIT["prototype_matches"](self.trees[name], items[wrong]))

	def test_assembly(self):
		"""Verify a wrong pointer depth and a wrong return against real independent objects."""
		expected = cases("assembly.json")
		rows = {name: dict(declaration=row["declaration"], category=row["category"]) for name, row in expected.items()}
		for name, row in rows.items():
			# Feed the verifier altered declarations without changing Clang's evidence.
			row.update(type=self.types[name], clang_symbol=self.addresses[name], reasons=[])
		report = dict(host=self.profile, suggestions=rows, bound={}, missing=["memmove", "strchr"])
		AUDIT["verify_suggestions"](report, CLANG, self.ir)
		for name, row in expected.items():
			self.assertFields(rows[name], row["expected"], name)
		self.assertEqual(report["verification"]["verified_missing"], 1)
		self.assertEqual(report["verification"]["missing"], 2)
		self.assertEqual(report["verification"]["verified_annotations"], 0)

		with patch.dict(os.environ, PATH=""):
			# Missing tools must invalidate prior successful object evidence.
			self.assertIsNone(AUDIT["object_symbols"]("clang", [], "", "c", "reference"))

	def test_variadic_signatures(self):
		"""Retain the C ellipsis only after a supported fixed prefix."""
		for line, expected in cases("llvm.json")["variadic"].items():
			with self.subTest(line=line):
				self.assertEqual(AUDIT["signatures"](line, extended=True), expected)
				self.assertEqual(AUDIT["signatures"](line), {})

	def test_abi(self):
		"""Retain ABI differences and reject unsupported conventions even on identical inputs."""
		for symbol, pairs in cases("llvm.json")["comparisons"].items():
			names = {AUDIT["linker_name"](symbol)}
			for native, expanded, status in pairs:
				with self.subTest(native=native, expanded=expanded):
					result = AUDIT["compare_evidence"](native, expanded, symbol, symbol, names, names)
					self.assertEqual(result["status"], status)

	def test_symbol_evidence(self):
		"""Separate object evidence from matching signatures on the active host."""
		compare = AUDIT["compare_evidence"]
		link = AUDIT["linker_name"]
		case = cases("llvm.json")["redirect"]
		symbol, line = case["symbol"], case["declaration"]
		names = {link(symbol)}
		self.assertEqual(compare(line, line, symbol, symbol, None, names)["status"], "unverified")
		self.assertEqual(compare(line, line, symbol, symbol, names, set())["status"], "unverified")
		alias = case["alias"]
		redirect = compare(line.replace(symbol, alias), line, alias, symbol, {link(alias)}, names)
		self.assertEqual(redirect["status"], "redirect")
		self.assertEqual(redirect["clang_abi"], redirect["xllc_abi"])


class CallbackSuggestions(AuditCase):
	"""Check both sides of callback erasure with real Clang and XLLC probes."""

	@patch.dict(AUDIT["PILOTS"], {"stdlib.h": AUDIT["ABI"]["CALLBACKS"]})
	def test_comparators(self):
		"""Verify the erased functions even when a wrong comparator survives lowering."""
		work = AUDIT["WORK"]
		work.mkdir(parents=True, exist_ok=True)
		with tempfile.TemporaryDirectory(dir=work) as directory:
			# Use an empty catalogue so later binding adoption cannot change these cases.
			path = Path(directory) / "empty.xlls"
			path.write_text("")
			report = AUDIT["audit"](CLANG, path, suggest=True, header="stdlib.h")
			self.assertEqual(path.read_text(), "")
		rows = report["suggestions"]
		self.assertFields(rows, cases("reports.json")["comparators"])
		for row in rows.values():
			# Neither the object symbol nor an opaque LLVM pointer proves the comparator type.
			self.assertEqual(row["verification"], "verified")
			self.assertTrue(row["evidence"]["source_matches"])
			self.assertEqual(row["evidence"]["clang_abi"], row["evidence"]["xllc_abi"])
			self.assertEqual(row["evidence"]["clang_abi"]["arguments"][-1], "ptr")
		self.assertIn("result may alias protected input", rows["bsearch"]["reasons"])
		self.assertEqual(report["verification"]["verified_missing"], 1)
		draft = AUDIT["review_text"](report)
		self.assertIn("@qsort(", draft)
		self.assertNotIn("@bsearch(", draft)

		native = (work / "probe.ll").read_text()
		qsort = rows["qsort"]
		for wrong in cases("reports.json")["wrong_comparators"]:
			# Corrupt only the source signature. The outer call still has its original ABI.
			with self.subTest(wrong=wrong):
				row = dict(type=qsort["type"], clang_symbol=qsort["clang_symbol"],
					category="missing", declaration=wrong, reasons=[])
				rows["qsort"] = row
				AUDIT["verify_suggestions"](report, CLANG, native)
				self.assertEqual(row["evidence"]["status"], "matched")
				self.assertEqual(row["verification"], "source mismatch")
				self.assertEqual(row["category"], "review")


class Suggestions(AuditCase):
	"""Check the development CLI against controlled binding inputs."""

	def setUp(self):
		"""Keep the expected suggestion categories independent of maintained coverage."""
		AUDIT["WORK"].mkdir(parents=True, exist_ok=True)
		self.strings = FIXTURES / "string.h.xlls"
		self.streams = FIXTURES / "stdio.h.xlls"

	def test_ownership(self):
		"""Compare native prototypes while retaining source-only transfer semantics."""
		path = Path(__file__).with_name("fixtures") / "ownership.h.xlls"
		before = path.read_bytes()
		contracts = {}
		_, _, ir = AUDIT["binding"](path, contracts=contracts)
		self.assertFields(contracts, cases("reports.json")["ownership"])
		self.assertNotIn("@open", contracts)
		for header, names in (("stdlib.h", ["malloc", "free"]), ("unistd.h", ["dup", "close"]),
				("fcntl.h", ["open"])):
			# Get the fixed arguments and ellipsis independently from the host headers.
			report = AUDIT["audit"](CLANG, path, header=header, sample=("ownership", names))
			self.assertEqual(report["counts"]["verified"], len(names))
			for name in names:
				# Audit metadata must follow the physical symbol through expansion.
				self.assertEqual(report["bound"][name].get("ownership"), contracts.get("@" + name))
		self.assertIn("...", AUDIT["signatures"](ir, extended=True)["@open"])

		report = json.loads(self.command("--suggest", "--header", "stdio.h", "--json", "--binding", path))
		target = next(iter(AUDIT["compare_pilots"]([report])["targets"].values()))
		for name in ("tmpfile", "fclose"):
			# Verified ABI evidence never permits an unowned replacement draft.
			row = report["suggestions"][name]
			self.assertEqual(report["bound"][name]["status"], "verified")
			self.assertEqual(row["category"], "review")
			self.assertIsNone(row["declaration"])
			self.assertEqual(row["ownership"], target["ownership"][name])
			self.assertEqual(row["current"], contracts["@" + name]["declaration"])
		self.assertEqual(path.read_bytes(), before)

	def test_mismatch(self):
		"""An ABI error must still expose any authored ownership contract."""
		for filename, expected in cases("mismatch.json").items():
			with self.subTest(filename=filename):
				with self.assertRaises(subprocess.CalledProcessError) as error:
					self.command("--header", expected["header"], "--binding", FIXTURES / filename)
				self.assertEqual(error.exception.returncode, 1)
				self.assertFields(json.loads(error.exception.output), expected)

	def command(self, *args):
		"""Collect stdout exactly as a developer or JSON consumer would receive it."""
		return subprocess.check_output([sys.executable, AUDIT["__file__"], "--clang", CLANG, *args], text=True)

	def test_draft(self):
		"""Keep the baseline intact and split review-only cases from printable declarations."""
		path = self.strings
		before = path.read_bytes()
		default = self.command("--binding", path)
		draft = self.command("--suggest", "--binding", path)
		evidence = self.command("--suggest", "--json", "--binding", path)
		self.assertEqual(self.command("--suggest", "--binding", path), draft)
		self.assertEqual(self.command("--suggest", "--json", "--binding", path), evidence)
		self.assertEqual(path.read_bytes(), before)
		self.assertEqual((AUDIT["WORK"] / "report.json").read_text(), default)
		report = json.loads(evidence)
		rows = report.pop("suggestions")
		stats = report.pop("verification")
		self.assertEqual(stats["missing"], len(AUDIT["REVIEWED"]) - 4)
		self.assertEqual(stats["verified_missing"], sum(row["category"] == "missing" for row in rows.values()))
		self.assertGreater(stats["verified_missing"], 0)
		if sys.platform == "darwin":
			# Darwin may select a distinct realpath entry point for the active SDK.
			case = stats["platform_reviews"]["realpath"]
			self.assertEqual(case["xllc_object"], "_realpath")
			self.assertIn(case["status"], ("redirect", "matched"))
		else:
			# glibc selects a scanner according to its language and feature profile.
			case = stats["platform_reviews"]["sscanf"]
			self.assertEqual(case["xllc_object"], "__isoc99_sscanf")
			self.assertTrue(case["clang_abi"]["variadic"])
			self.assertIn(case["status"], ("redirect", "matched"))
		self.assertEqual(report, json.loads(default))
		self.assertEqual(set(report["bound"]), {"strlen", "memcpy", "memmove"})
		self.assertEqual(report["skipped"], {"memset": "fixture omission"})
		self.assertEqual(set(report["missing"]), set(AUDIT["REVIEWED"]) - report["bound"].keys() - report["skipped"].keys())
		self.assertEqual(report["counts"]["verified"], len(report["bound"]))
		self.assertEqual(set(rows), set(AUDIT["REVIEWED"]))
		missing, annotations = draft.split("; Existing annotation improvements")
		expected = cases("reports.json")[path.name]
		self.assertFields(rows, expected)
		self.assertIn(expected["memcmp"]["declaration"], missing)
		self.assertIn(expected["strlen"]["declaration"], annotations)
		self.assertEqual(rows["strlen"]["predicted_signature"], rows["strlen"]["clang_signature"])
		self.assertNotIn("@strchr(", draft)
		self.assertIn("alias protected input", draft)

	def test_streams(self):
		"""Combine a generated stream provider with a separate opaque FILE identity."""
		evidence = self.command("--suggest", "--header", "stdio.h", "--json", "--binding", self.streams)
		with self.subTest("native stream provider"):
			self.check_streams(json.loads(evidence))
		with self.subTest("synthetic target intersection"):
			self.check_comparison(evidence)

	def check_streams(self, report):
		self.assertEqual(set(report["bound"]), {"tmpfile", "fclose"})
		self.assertFields(report["suggestions"], cases("reports.json")[self.streams.name])
		draft = AUDIT["review_text"](report)
		self.assertEqual(draft.count("%FILE = type opaque"), 1)
		with tempfile.TemporaryDirectory(dir=AUDIT["WORK"]) as directory:
			root = Path(directory)
			(root / "streams.xlls").write_text(draft)
			(root / "maintained.xlls").write_bytes(self.streams.read_bytes())
			path = root / "both.xlls"
			path.write_bytes((FIXTURES / "both.xlls").read_bytes())
			expanded = subprocess.check_output([AUDIT["XLLC"], "expand", path], text=True)
			self.assertEqual(expanded.count("%FILE = type opaque"), 1)
			subprocess.run([CLANG, "-x", "ir", "-c", "-", "-o", root / "both.o"], input=expanded,
				capture_output=True, text=True, check=True)

	def declaration_report(self, source, header):
		"""Audit one complete fixture declaration in its own provider."""
		with tempfile.TemporaryDirectory(dir=AUDIT["WORK"]) as directory:
			path = Path(directory) / "provider.xlls"
			path.write_text(source + "\n")
			return json.loads(self.command("--suggest", "--header", header, "--json", "--binding", path))

	def test_handle_conflict(self):
		"""A concrete FILE declaration prevents sharing the proposed opaque identity."""
		for source in cases("reports.json")["concrete"]:
			with self.subTest(source=source):
				report = self.declaration_report(source, "stdio.h")
				self.assertEqual(report["verification"]["verified_missing"], 0)
				self.assertIn("non-opaque", " ".join(report["suggestions"]["fgetc"]["reasons"]))

	def test_opaque_handle(self):
		"""Matching opaque providers remain shareable under every spelling."""
		for source in cases("reports.json")["opaque"]:
			with self.subTest(source=source):
				report = self.declaration_report(source, "stdio.h")
				self.assertEqual(report["suggestions"]["fgetc"]["verification"], "verified")

	def check_comparison(self, evidence):
		"""Use synthetic profiles to test intersection without claiming native host coverage."""
		fixture = cases("reports.json")["intersection"]
		report = json.loads(evidence)
		compare = AUDIT["compare_pilots"]
		self.assertIsNone(compare([report])["common_verified"])
		with self.assertRaises(ValueError):
			compare([report, report])
		profiles = []
		for host in fixture["hosts"]:
			# Parse a fresh copy for each synthetic target.
			copy = json.loads(evidence)
			copy["host"].update(host)
			profiles.append(copy)
		self.assertEqual(compare(profiles)["common_verified"], report["verification"]["verified_missing"])
		profiles[-1]["suggestions"]["fgetc"]["declaration"] = fixture["different_fgetc"]
		summary = compare(profiles)
		self.assertEqual(summary["missing_targets"], [])
		self.assertNotIn("fgetc", summary["common_declarations"])
		self.assertEqual(summary["common_verified"], report["verification"]["verified_missing"] - 1)

	def test_conflict(self):
		"""Surface contradictory and stale skips while preserving the audit failure."""
		with self.assertRaises(subprocess.CalledProcessError) as error:
			self.command("--suggest", "--binding", FIXTURES / "conflict.xlls")
		self.assertEqual(error.exception.returncode, 1)
		self.assertIn("binding conflicts with skip", error.exception.output)
		self.assertIn("stale skip old_name", error.exception.output)
		self.assertNotIn("@strlen(", error.exception.output)

	def test_additive_aliases(self):
		"""Additional names leave the physical declaration and ownership visible."""
		path = FIXTURES / "alias.xlls"
		self.assertEqual(AUDIT["binding"](path)[0], {"strlen": "@strlen", "length": "@strlen", "size": "@strlen"})
		expected = cases("reports.json")
		report = json.loads(self.command("--suggest", "--json", "--binding", path))
		self.assertFields(report["suggestions"], expected[path.name])
		self.assertEqual(report["bound"]["strlen"]["status"], "verified")
		draft = AUDIT["review_text"](report)
		self.assertNotIn("@strlen(", draft)
		self.assertIn("preserve existing source annotations", draft)

		# The public alias is outside the pilot, but the physical slot still consumes.
		path = FIXTURES / "transfer.xlls"
		report = json.loads(self.command("--suggest", "--json", "--binding", path))
		self.assertFields(report["suggestions"], expected[path.name])
		row = report["suggestions"]["strlen"]
		target = next(iter(AUDIT["compare_pilots"]([report])["targets"].values()))
		self.assertEqual(target["ownership"]["strlen"], row["ownership"])

	def test_quoted_owner(self):
		"""Quoted and byte-escaped spellings occupy the same LLVM function."""
		for current in cases("reports.json")["quoted_owners"]:
			with self.subTest(current=current):
				report = self.declaration_report(current, "string.h")
				self.assertEqual(report["bound"]["strlen"]["status"], "verified")
				row = report["suggestions"]["strlen"]
				self.assertEqual(row["ownership"]["declaration"], current)
				self.assertIsNone(row["declaration"])
				self.assertNotIn("@strlen(", AUDIT["review_text"](report))

	def test_selected_binding(self):
		"""Leave explicit skips, matching declarations and stronger contracts alone."""
		path = FIXTURES / "selected.xlls"
		source = path.read_text()
		report = json.loads(self.command("--suggest", "--json", "--binding", path))
		self.assertEqual(path.read_text(), source)
		self.assertFields(report["suggestions"], cases("reports.json")[path.name])
		draft = AUDIT["review_text"](report)
		self.assertIn("manually omitted", draft)
		for name in ("memmove", "strlen", "strcmp"):
			# No suppressed declaration may appear among the printable candidates.
			self.assertNotIn("@" + name + "(", draft)


if __name__ == "__main__":
	# Support standalone runs as well as make test.
	unittest.main()
