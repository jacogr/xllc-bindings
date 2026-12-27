# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise real C API results and the selection guard before loading LLVM."""

import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import inventory
from generate import ROOT, modules, signatures, suggestions, validate


FIXTURES = ROOT / "tests/llvm/generator"
CASES = tomllib.loads((FIXTURES / "cases.toml").read_text())


class GeneratorTests(unittest.TestCase):
	def setUp(self):
		build = ROOT / "build"
		build.mkdir(exist_ok=True)
		tmp = tempfile.TemporaryDirectory(dir=build)
		self.addCleanup(tmp.cleanup)
		self.path = Path(tmp.name) / "sample.toml"

	def test_signatures(self):
		expected = [tuple(row) for row in CASES["signatures"]]
		for _ in range(2):
			rows = signatures(FIXTURES / "sample.toml", os.getenv("LIBLLVM"), os.getenv("LLVM_CONFIG", "llvm-config"))
			self.assertEqual(rows, expected)

	def test_overflow_alias(self):
		case = CASES["overflow"]
		source = modules(case["rows"])["arithmetic"]
		self.assertEqual(source.count(case["alias"].encode()), 1)
		for declaration in case["declarations"]:
			self.assertIn(declaration.encode(), source)
		with self.assertRaisesRegex(ValueError, "unexpected overflow signature"):
			modules([case["invalid"]])

	def test_reject_before_loading(self):
		for text, reason in CASES["invalid"]:
			with self.subTest(text=text):
				self.path.write_text(text)
				with self.assertRaisesRegex(ValueError, reason):
					signatures(self.path, self.path.parent / "missing-libLLVM")

	def test_inventory(self):
		shapes = inventory.load()
		for name, fields in CASES["shapes"].items():
			with self.subTest(name=name):
				for field, expected in fields.items():
					self.assertEqual(getattr(shapes[name], field), tuple(expected), field)

	def test_inventory_header(self):
		data = inventory.PATH.read_text()
		for malformed in (data.replace(inventory.VERSION, "21.0.0"), data.rsplit("\n", 2)[0]):
			self.path.write_text(malformed)
			with self.assertRaisesRegex(ValueError, "inventory"):
				inventory.load(self.path)

	def test_inventory_preflight(self):
		shapes = inventory.load()
		for slots, reason in CASES["copy_slots"]:
			shapes["llvm.memcpy"] = shapes["llvm.memcpy"]._replace(slots=tuple(slots))
			with self.subTest(slots=slots), patch("inventory.load", return_value=shapes):
				with self.assertRaisesRegex(ValueError, reason):
					signatures(FIXTURES / "sample.toml", self.path.parent / "missing-libLLVM")

	def test_suggestions(self):
		self.path.write_bytes((FIXTURES / "suggest.toml").read_bytes())
		before = self.path.read_bytes()
		report = list(suggestions(self.path))
		self.assertEqual(report, list(suggestions(self.path)))
		self.assertEqual(self.path.read_bytes(), before)
		self.assertTrue(report[1].startswith("[float] "))
		self.assertIn("llvm.cos", report[1].split())
		self.assertNotIn("llvm.sqrt", report[1].split())
		self.assertNotIn("llvm.pow", report[1].split())
		self.assertTrue(any("ptrvector" in line for line in report))

	def test_extra_restrictions(self):
		report = list(suggestions(Path(__file__).with_name("selection.toml")))
		self.assertTrue(any("length must be constant" in line and "llvm.memcpy.inline" in line for line in report))
		self.assertFalse(any("llvm.memcpy.inline" in line for line in report if line.startswith("[")))
		with self.assertRaisesRegex(ValueError, "multiple of 16"):
			validate("llvm.bswap", inventory.load()["llvm.bswap"], ["i8"])
		name = "llvm.memcpy.inline"
		with self.assertRaisesRegex(ValueError, "length must be constant"):
			validate(name, inventory.load()[name], ["p0", "p0", "i64"])


if __name__ == "__main__":
	unittest.main()
