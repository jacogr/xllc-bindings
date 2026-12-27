<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

## xllc-bindings-llvm

LLVM bindings, usable in [xllc](https://github.com/jacogr/xllc/)

## Generating intrinsic signatures

Maintainers need Make, Python 3.11 or newer and the LLVM 22.1.8 shared library.
Python uses only the standard library. The generator checks the loaded library’s
version. Consumers of the forthcoming committed modules will need no generator
or libLLVM development installation.

With the matching `llvm-config` on `PATH`, run `make generate` and
`make test-generator`. To select a specific installation, use either option below.

```sh
make generate test-generator LLVM_CONFIG=/opt/homebrew/opt/llvm@22/bin/llvm-config
make generate test-generator LIBLLVM=/path/to/libLLVM.so PYTHON=python3.11
```

The first command locates `libLLVM.dylib` on macOS or `libLLVM.so` on Linux
in the directory reported by `llvm-config --libdir`. Set `LIBLLVM` directly
for a versioned filename or an installation without `llvm-config`.

[tools/selection.toml](tools/selection.toml) lists the reviewed families in
module order. Each string under `[overloads]` is one ordered tuple of independent
types. For example, `"p0 p0 i64"` selects two address-space-zero pointers and
a 64-bit length for a copy. The reserved `plain` group takes no overload types.
The generator rejects unreviewed combinations, including `bswap` on `i8`,
before loading LLVM. Adding a family or tuple requires reviewing the corresponding
allowlist in [tools/generate.py](tools/generate.py).

`build/signatures.tsv` contains one row per declaration in selection order.
Its three tab-separated fields are the module, LLVM symbol and LLVM function
type. The generator looks up intrinsic IDs by name and checks overload status
before requesting declarations. It reads each symbol and function type from
LLVM, omitting version-dependent attributes. The sample tests check repeated
generation and reject invalid inputs without constructing declarations.

## License

Choose either [MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE).
