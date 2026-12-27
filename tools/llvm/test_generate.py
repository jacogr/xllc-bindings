# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise real C API results and the selection guard before loading LLVM."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import inventory
from generate import ROOT, modules, signatures, suggestions, validate


class GeneratorTests(unittest.TestCase):
	def setUp(self):
		build = ROOT / "build"
		build.mkdir(exist_ok=True)
		tmp = tempfile.TemporaryDirectory(dir=build)
		self.addCleanup(tmp.cleanup)
		self.path = Path(tmp.name) / "sample.toml"

	def test_signatures(self):
		self.path.write_text("""
[overloads]
integer = ["i32"]
copy = ["p0 p0 i64"]
[arithmetic]
integer = ["sadd.with.overflow"]
[memory]
copy = ["memcpy"]
[control]
plain = ["trap"]
""")
		for _ in range(2):
			self.assertEqual(
				signatures(self.path, os.getenv("LIBLLVM"), os.getenv("LLVM_CONFIG", "llvm-config")),
				[
					("arithmetic", "llvm.sadd.with.overflow.i32", "{ i32, i1 } (i32, i32)"),
					("memory", "llvm.memcpy.p0.p0.i64", "void (ptr, ptr, i64, i1)"),
					("control", "llvm.trap", "void ()"),
				],
			)

	def test_overflow_alias(self):
		rows = [
			("arithmetic", "llvm.sadd.with.overflow.i8", "{ i8, i1 } (i8, i8)"),
			("arithmetic", "llvm.umul.with.overflow.i128", "{ i128, i1 } (i128, i128)"),
		]
		source = modules(rows)["arithmetic"]
		self.assertEqual(source.count(b"%Overflow = &alias<T> { value: T, overflow: i1 }"), 1)
		self.assertIn(b"declare %Overflow(i8) @llvm.sadd.with.overflow.i8(i8, i8)", source)
		self.assertIn(b"declare %Overflow(i128) @llvm.umul.with.overflow.i128(i128, i128)", source)
		with self.assertRaisesRegex(ValueError, "unexpected overflow signature"):
			modules([("arithmetic", "llvm.sadd.with.overflow.i8", "{ i8, i8 } (i8, i8)")])

	def test_reject_before_loading(self):
		for text, reason in [
			('[control]\nplain = ["unknown"]', "unknown"),
			('[control]\nplain = ["trap", "trap"]', "duplicate"),
			('[overloads]\ninteger = ["i8", "i8"]', "duplicate"),
			('[overloads]\neven_bytes = ["i8"]', "even_bytes"),
			('[overloads]\ninteger = ["i8"]\n[bit]\ninteger = ["bswap"]', "bswap"),
			('[overloads]\ncopy = ["p0 i32"]', "copy"),
			('[overloads]\nconversion = ["f32 i32"]', "conversion"),
			('[overloads]\nplain = ["i32"]', "reserved"),
			('[bit]\ninteger = ["ctlz"]', "missing overloads.integer"),
		]:
			with self.subTest(text=text):
				self.path.write_text(text)
				with self.assertRaisesRegex(ValueError, reason):
					signatures(self.path, self.path.parent / "missing-libLLVM")

	def test_inventory(self):
		shapes = inventory.load()
		self.assertEqual(shapes["llvm.va_start"].slots, ("ptr",))
		self.assertEqual(shapes["llvm.sadd.with.overflow"], inventory.Shape(
			("int",), ("arg0", "mask(0)"), ("match(0)", "match(0)")))
		self.assertEqual(shapes["llvm.memcpy"], inventory.Shape(
			("ptr", "ptr", "int"), (), ("arg0", "arg1", "arg2", "imm:i1")))
		self.assertEqual(shapes["llvm.masked.gather"].slots, ("vector", "ptrvector(0)"))
		self.assertEqual(shapes["llvm.vector.deinterleave2"].results, ("nth2(0)", "nth2(0)"))

	def test_inventory_header(self):
		data = inventory.PATH.read_text()
		for malformed in (data.replace(inventory.VERSION, "21.0.0"), data.rsplit("\n", 2)[0]):
			self.path.write_text(malformed)
			with self.assertRaisesRegex(ValueError, "inventory"):
				inventory.load(self.path)

	def test_inventory_preflight(self):
		self.path.write_text('[overloads]\ncopy = ["p0 p0 i64"]\n[memory]\ncopy = ["memcpy"]')
		shapes = inventory.load()
		for slots, reason in [
			(("ptr", "int"), "expected 2 independent"),
			(("ptr", "int", "ptr"), "slot 1 expects int"),
			(("ptr", "ptr", "any"), "unsupported slot"),
		]:
			shapes["llvm.memcpy"] = shapes["llvm.memcpy"]._replace(slots=slots)
			with self.subTest(slots=slots), patch("inventory.load", return_value=shapes):
				with self.assertRaisesRegex(ValueError, reason):
					signatures(self.path, self.path.parent / "missing-libLLVM")

	def test_suggestions(self):
		self.path.write_text('[overloads]\nfloat = ["f32"]\n[math]\nfloat = ["sqrt"]')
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
