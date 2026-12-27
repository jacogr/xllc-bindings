# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise real C API results and the selection guard before loading LLVM."""

import os
import tempfile
import unittest
from pathlib import Path

from generate import ROOT, signatures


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


if __name__ == "__main__":
	unittest.main()
