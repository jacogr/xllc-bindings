# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

XLLC ?= xllc
CLANG ?= $(if $(LLVM_BIN),$(LLVM_BIN)/)clang
export XLLC LLVM_BIN CLANG

.PHONY: test abi audit suggest measure compare

# The audit commands share scratch objects, so run them in sequence even under -j.
test: abi
	python3 -B tests/libc/routine.py
	python3 -B tests/libc/symbols.py
	python3 -B tests/libc/bindings_audit.py
	$(MAKE) -f tools/libc/Makefile audit
	$(MAKE) -f tools/libc/Makefile suggest
	$(MAKE) -f tools/libc/Makefile measure

abi:
	python3 -B tests/libc/libc_tests.py

audit:
	@mkdir -p build/libc
	python3 -B tools/libc/bindings-audit.py --clang "$$CLANG" >build/libc/string-first.json
	python3 -B tools/libc/bindings-audit.py --clang "$$CLANG" >build/libc/string-second.json
	cmp build/libc/string-first.json build/libc/string-second.json
	@python3 -c 'import json; print("Identical reports", json.load(open("build/libc/string-first.json"))["counts"])'

suggest:
	@mkdir -p build/libc
	python3 -B tools/libc/bindings-audit.py --clang "$$CLANG" --suggest --json >build/libc/string-suggestions.json
	python3 -B tools/libc/bindings-audit.py --compare build/libc/string-suggestions.json

measure:
	python3 -B tools/libc/measure_bindings.py "$$CLANG"

# The extraction check uses the original Git objects, independent of working tree edits.
compare:
	python3 -B tools/libc/compare_snapshot.py "$(XLLC_SOURCE)"
