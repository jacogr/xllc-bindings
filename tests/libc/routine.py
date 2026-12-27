# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise catalogue additions through the same native checks as make abi."""

import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import libc_tests


ABI = runpy.run_path("tools/libc/binding_abi.py")
CLANG = [os.environ.get("CLANG") or str(libc_tests.llvm / "clang")]


class RoutineProbes(unittest.TestCase):
	def setUp(self):
		"""Give each mutation an isolated catalogue and leave maintained sources intact."""
		temp = tempfile.TemporaryDirectory(dir="build/libc")
		self.addCleanup(temp.cleanup)
		self.root = Path(temp.name).resolve() / "bindings/libc"
		shutil.copytree(libc_tests.directory, self.root)
		self.header = self.root / "sched.h.xlls"
		shutil.copyfile("tests/libc/fixtures/sched.h.xlls", self.header)
		scope = patch.object(libc_tests, "directory", self.root)
		scope.start()
		self.addCleanup(scope.stop)

	def catalogue(self):
		"""Check all profiles, retaining the native inputs for the focused host probes."""
		profiles = dict(libc_tests.catalogue_profiles(ABI))
		return profiles[libc_tests.catalogue["SOURCE"]["native_profile"]()]

	def expand(self, key):
		"""Expand the exact fragment generated for this header in the full catalogue."""
		plan = self.catalogue()
		source = self.root.parent / "probe.xlls"
		source.write_text(plan.sources[key])
		expanded = subprocess.check_output([libc_tests.driver, "expand", source, *libc_tests.binding_args()],
			text=True, timeout=30)
		return plan, source, expanded

	def test_nested_key(self):
		"""Even an empty source gets its logical name from its relative path."""
		source = self.root / "sys" / "sample.h.xlls"
		source.touch()
		headers = libc_tests.catalogue["inventory"](self.root)
		self.assertEqual(headers["sys/sample.h"], source)

	def test_missing_header_suffix(self):
		"""Reject filenames that omit the header suffix .h."""
		self.header.rename(self.root / "sched.xlls")
		with self.assertRaisesRegex(ValueError, "invalid binding path"):
			libc_tests.catalogue["inventory"](self.root)

	def test_new_header(self):
		"""Discover, compile and link a new function, constant and reasoned omission."""
		key = "sched.h"
		plan, source, expanded = self.expand(key)
		self.assertIn((key, "sched_get_priority_min"), plan.skips)
		self.assertIn("sched_yield", plan.functions[key])
		self.assertIn("SCHED_OTHER", plan.constants[key]["int", 32])
		libc_tests.check_binding_abi(ABI, CLANG, {key: plan.functions[key]}, expanded)
		libc_tests.check_integer_constants(ABI, CLANG, {key: plan.constants[key]}, expanded)

		# Link the generated address reference without invoking the scheduler.
		with source.open("a") as out:
			out.write("define i32 @main() { ret i32 0 }\n")
		obj = source.with_suffix(".o")
		app = source.with_suffix("")
		subprocess.run([libc_tests.driver, "build", source, *libc_tests.binding_args(), "--emit=obj", "-o", obj],
			check=True, timeout=30)
		# Inspect the object before the linker versions or resolves the reference.
		self.assertIn(ABI["linker_name"]("@sched_yield"), ABI["undefined_symbols"](obj))
		flags = libc_tests.binding_sdk_flags() + shlex.split(os.environ.get("LDFLAGS", ""))
		subprocess.run([*CLANG, *flags, obj, "-o", app], check=True, timeout=30)

	def test_incompatible(self):
		"""A linkable symbol with a different result width must fail the Clang comparison."""
		self.header.write_text(self.header.read_text().replace("i32 @sched_yield", "i64 @sched_yield"))
		key = "sched.h"
		plan, _, expanded = self.expand(key)
		with self.assertRaisesRegex(SystemExit, r"sched\.h sched_yield expected .*i32\(\).*got .*i64\(\)"):
			libc_tests.check_binding_abi(ABI, CLANG, {key: plan.functions[key]}, expanded)

	def test_incorrect_constant(self):
		"""Ask Clang to reject a new macro value outside the committed baseline."""
		path = self.root / "stdio.h.xlls"
		path.write_text(path.read_text() + "\n&const SEEK_CUR = 7\n")
		key = "stdio.h"
		plan, _, expanded = self.expand(key)
		with self.assertRaisesRegex(SystemExit, r"(?s)stdio\.h integer probe failed.*static assertion failed.*SEEK_CUR"):
			libc_tests.check_integer_constants(ABI, CLANG, {key: plan.constants[key]}, expanded)

	def test_omission(self):
		"""An unreasoned skip cannot extend the catalogue."""
		self.header.write_text(self.header.read_text() + "; @skip sched_get_priority_max\n")
		with self.assertRaisesRegex(SystemExit, "invalid sched.h omission"):
			self.catalogue()

	def test_missing_omission(self):
		"""Keep the existing deferrals mandatory when new reasons are added."""
		path = self.root / "errno.h.xlls"
		path.write_text(path.read_text().replace("; @skip errno ", "; @skip other "))
		with self.assertRaisesRegex(SystemExit, r"missing omissions .*errno"):
			self.catalogue()

	def test_missing_function(self):
		"""A different valid name cannot compensate for a lost public declaration."""
		path = self.root / "stdio.h.xlls"
		path.write_text(path.read_text().replace("@dprintf(", "@other("))
		with self.assertRaisesRegex(SystemExit, r"missing stdio\.h .*dprintf"):
			self.catalogue()

	def test_missing_constant(self):
		"""Preserve the reviewed constant set independently of its size."""
		path = self.root / "limits.h.xlls"
		path.write_text(path.read_text().replace("&const INT_MIN ", "&const OTHER_MIN "))
		with self.assertRaisesRegex(SystemExit, r"limits\.h .*missing constants .*INT_MIN"):
			self.catalogue()


if __name__ == "__main__":
	# Support focused runs before the first native build.
	Path("build/libc").mkdir(parents=True, exist_ok=True)
	unittest.main()
