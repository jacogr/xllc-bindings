<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# XLLC bindings

Add one unnamed root to your [XLLC](https://github.com/jacogr/xllc/) command
with `-I bindings`. Use the absolute path to this directory from another
checkout. Consumers use the committed declarations and the matching target
runtime. No generators or browser tooling are required for native programs.

```llvm
&import <stdio.h> { @puts }
&import <llvm/bit> { @llvm.ctpop.i64 }

define i32 @main() {
    @puts(&z"Hello")
    %bits = @llvm.ctpop.i64(42)
    %count = trunc i64 %bits to i32
    &ret %count
}
```

Save as `main.xlls` and run `xllc build main.xlls -I bindings -o hello`.
The program prints Hello and exits with status 3. Web applications import
`<web/dom>` and ship [runtime/web.js](runtime/web.js) from the same revision.

## Family guides and checks

Each guide records the sources, prerequisites and maintenance commands.
Run Make from the repository root with Python 3.11+ and the matching Clang.

| Family | Test | Additional requirements |
| --- | --- | --- |
| [C and POSIX](docs/libc/README.md) | `make test-libc` | Host C headers and llvm-nm |
| [LLVM intrinsics](docs/llvm/README.md) | `make test-llvm` | LLVM 22.1.8 shared library for regeneration only |
| [Web](docs/web/README.md) | `make test-web` | Node.js, npm, Chrome, wasm-ld and web setup below |

Install a verified compiler using curl and Python, or set `XLLC` to an
absolute path to an existing installation. Set `LLVM_BIN` to the directory
containing Clang and its companion tools. On macOS also export
`SDKROOT="$(xcrun --show-sdk-path)"`.

```sh
python3 tools/nightly.py
export XLLC="$PWD/build/nightly/xllc"
export PATH="$LLVM_BIN:$PATH"
make test-llvm
```

For the web checks, first run `make -f tools/web/Makefile idl-setup browser-setup`.
With all prerequisites installed, `make -j3 test` runs the three families
independently under `build/libc/`, `build/llvm/` and `build/web/`.

## Reproducing CI

Each [workflow](.github/workflows/) runs for changes to its family, the root
Makefile or the shared installer. Documentation-only changes skip CI.
For a manual run supply the same version to each workflow. Resolve the latest
pointer once with `version=$(python3 tools/nightly.py --resolve-only)`, then install
with `python3 tools/nightly.py --version "$version"` using that value.
Both the version and its `nightly-` tag are accepted. The installer checks
the versioned archive checksum, manifest platform and revision, and binary
version before replacing `build/nightly/xllc`.

## License

Choose either [MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE).
