# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

.PHONY: test test-libc test-llvm test-web
test: test-libc test-llvm test-web

test-libc test-llvm test-web:
	$(MAKE) -f tools/$(@:test-%=%)/Makefile test
