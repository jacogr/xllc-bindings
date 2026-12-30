# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

PYTHON ?= python3
LLVM_CONFIG ?= llvm-config
LIBLLVM ?=

.PHONY: generate
generate:
	$(PYTHON) tools/llvm/generate.py --llvm-config "$(LLVM_CONFIG)" --library "$(LIBLLVM)"

.PHONY: test-generator
test-generator:
	LLVM_CONFIG="$(LLVM_CONFIG)" LIBLLVM="$(LIBLLVM)" $(PYTHON) tools/llvm/test_generate.py

XLLC ?= xllc

.PHONY: verify test
verify:
	$(PYTHON) tools/llvm/generate.py --llvm-config "$(LLVM_CONFIG)" --library "$(LIBLLVM)" --verify

test:
	"$(XLLC)" test tests/llvm/calls.xlls -I bindings
	"$(XLLC)" test tests/llvm/fshr.xlls -I llvm=bindings/llvm
	$(PYTHON) tests/llvm/check.py "$(XLLC)"

.PHONY: inventory verify-inventory suggest
inventory verify-inventory:
	$(PYTHON) tools/llvm/inventory.py --llvm-config "$(LLVM_CONFIG)" --tblgen "$(LLVM_TBLGEN)" $(if $(filter verify-inventory,$@),--verify)

suggest:
	$(PYTHON) tools/llvm/generate.py --suggest
