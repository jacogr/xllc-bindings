# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

XLLC ?= xllc
WEB ?= .
APP ?= examples/web
OUT := build/web
RECIPE := $(lastword $(MAKEFILE_LIST))
BINDINGS = $(wildcard $(WEB)/bindings/web/*.xlls $(WEB)/bindings/web/typed/*.xlls)

.PHONY: all serve
all: $(OUT)/app.wasm $(OUT)/index.html $(OUT)/web.js

$(OUT)/app.o $(OUT)/app.wasm: $(APP)/app.xlls $(BINDINGS) $(RECIPE)
$(OUT)/callbacks.wasm: tests/web/callbacks.xlls $(BINDINGS) $(RECIPE)
$(OUT)/typed.wasm: tests/web/typed.xlls $(BINDINGS) $(RECIPE)
$(OUT)/app.wasm $(OUT)/callbacks.wasm $(OUT)/typed.wasm:
	mkdir -p $(OUT)
	"$(XLLC)" build $< --target=wasm32-unknown-unknown --emit=wasm -O2 -I $(WEB)/bindings -o $@ \
		--link-arg=-Wl,--export=start --link-arg=-Wl,--export-if-defined=click \
		--link-arg=-Wl,--export-if-defined=web_event --link-arg=-Wl,--export-if-defined=frame \
		--link-arg=-Wl,--export-if-defined=timer --link-arg=-Wl,--export-if-defined=web_complete

# Keep the standalone object available for consumers with their own linker recipe.
$(OUT)/app.o:
	mkdir -p $(OUT)
	"$(XLLC)" build $< --target=wasm32-unknown-unknown --emit=obj -O2 -I $(WEB)/bindings -o $@

$(OUT)/index.html: $(APP)/index.html
$(OUT)/web.js: $(WEB)/runtime/web.js
$(OUT)/index.html $(OUT)/web.js:
	mkdir -p $(OUT)
	cp $< $@

serve: all
	python3 -m http.server 8000 --bind 127.0.0.1 --directory $(OUT)

# Exercise the package from a consumer with only XLLC and HTML sources.
.PHONY: consumer
consumer: $(OUT)/callbacks.wasm $(OUT)/typed.wasm
	mkdir -p $(OUT)/consumer
	cp examples/web/app.xlls examples/web/index.html $(OUT)/consumer/
	$(MAKE) -C $(OUT)/consumer -f ../../../tools/web/Makefile WEB=../../.. APP=. OUT=build
	python3 tests/web/catalogue.py "$(XLLC)"
	cp tests/web/check.html tests/web/check.js tests/web/runtime.js tests/web/services.js tests/web/typed.js $(OUT)/callbacks.wasm $(OUT)/typed.wasm $(OUT)/consumer/build/

# Maintainers only. Applications consume the checked-in providers and host.
.PHONY: idl-setup generate generate-check generate-test
idl-setup:
	mkdir -p $(OUT)/idl
	npm install --prefix $(OUT)/idl --ignore-scripts --no-save --no-audit --no-fund @webref/idl@3.88.3 webidl2@24.5.0

generate:
	node tools/web/idl/generate.mjs

generate-check:
	node tools/web/idl/generate.mjs --check

generate-test: generate-check
	python3 tests/web/generation.py

# Browser verification uses the installed Chrome with a temporary profile.
.PHONY: browser-setup browser-test
browser-setup:
	mkdir -p $(OUT)/browser
	npm install --prefix $(OUT)/browser --ignore-scripts --no-save --no-audit --no-fund playwright-core@1.66.1

browser-test: consumer
	node tests/web/browser.mjs

.PHONY: test
test: generate-test all browser-test
