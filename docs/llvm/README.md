<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# LLVM intrinsics

[The original five modules](https://github.com/jacogr/xllc-bindings/tree/d476ad9207b7e7418847d7c826bc79929c8c9671/bindings/llvm)
come from the reviewed overload selection and LLVM 22.1.8. The generation
commands below run from the repository root. In generated headers,
`make generate` refers to the LLVM family Makefile.

## Using LLVM intrinsics

Pass the binding root to XLLC with `xllc build main.xlls -I bindings -o main.bc`.
A consumer needs only the committed sources and its usual XLLC toolchain.
There is no bindings runtime or generator dependency.

```llvm
&import <llvm/bit> { @llvm.ctpop.i64 }

define i32 @main() {
    %n = @llvm.ctpop.i64(7)
    %result = trunc i64 %n to i32
    &ret %result
}
```

The five [LLVM modules](../../bindings/llvm/) expose 161 declarations from 44 families.

| Import | Declarations | Examples |
| --- | ---: | --- |
| `<llvm/bit>` | 34 | Population count, byte swap, funnel shifts |
| `<llvm/memory>` | 6 | Copy, move, fill |
| `<llvm/arithmetic>` | 93 | Saturation, overflow, integer minima and maxima |
| `<llvm/math>` | 26 | Square root, fused multiply-add, rounding |
| `<llvm/control>` | 2 | Trap and debug trap |

Copy and move accept a read-only source through `ptr(&const)`. The destination
must be writable. LLVM enforces the constant flags documented beside the
memory, leading/trailing zero count and absolute value declarations.

The 30 overflow declarations return literal aggregates. Use a native call and
`extractvalue` to read the result or overflow flag.

```llvm
&import <llvm/arithmetic> { @llvm.sadd.with.overflow.i32 }

define i32 @main() {
    %pair = call { i32, i1 } @llvm.sadd.with.overflow.i32(i32 40, i32 2)
    %sum = extractvalue { i32, i1 } %pair, 0
    &ret %sum
}
```

## Generating LLVM intrinsic signatures

Maintainers need Make, Python 3.11 or newer and the LLVM 22.1.8 shared library.
Python uses only the standard library. The generator checks the loaded library’s
version and writes the reviewed declarations to `bindings/llvm/`.

With the matching `llvm-config` on `PATH`, run `make -f tools/llvm/Makefile generate` and
`make -f tools/llvm/Makefile test-generator`. To select a specific installation, use either option below.

```sh
make -f tools/llvm/Makefile generate test-generator LLVM_CONFIG=/opt/homebrew/opt/llvm@22/bin/llvm-config
make -f tools/llvm/Makefile generate test-generator LIBLLVM=/path/to/libLLVM.so PYTHON=python3.11
```

The first command locates `libLLVM.dylib` on macOS or `libLLVM.so` on Linux
in the directory reported by `llvm-config --libdir`. Set `LIBLLVM` directly
for a versioned filename or an installation without `llvm-config`.

[tools/llvm/selection.toml](../../tools/llvm/selection.toml) lists the reviewed families in
module order. Each string under `[overloads]` is one ordered tuple of independent
types. For example, `"p0 p0 i64"` selects two address-space-zero pointers and
a 64-bit length for a copy. The reserved `plain` group takes no overload types.
The generator rejects unreviewed combinations, including `bswap` on `i8`,
before loading LLVM. Adding a family or tuple requires reviewing the corresponding
allowlist in [tools/llvm/generate.py](../../tools/llvm/generate.py).

`build/llvm/signatures.tsv` contains one row per declaration in selection order.
Its three tab-separated fields are the module, LLVM symbol and LLVM function
type. The generator looks up intrinsic IDs by name and checks overload status
before requesting declarations. It reads each symbol and function type from
LLVM, omitting version-dependent attributes. The sample tests check repeated
generation and reject invalid inputs without constructing declarations.

## Testing the LLVM modules

Use Make, Python 3.11+ (standard library), a verified
[XLLC nightly](https://github.com/jacogr/xllc/releases/tag/nightly-0.0.261226.2301-a95ee16)
and Clang. Set `XLLC` to the verified binary or put `xllc` on your path.

```sh
make test-llvm XLLC=/path/to/xllc CLANG=/path/to/clang
```

This tests the committed modules without loading libLLVM or regenerating files.
`xllc test` executes the selective consumer in [calls.xlls](../../tests/llvm/calls.xlls).
The remaining checks use `xllc check` to verify all 161 calls in
`build/llvm/all.xlls` and reject a read-only destination and a runtime immediate.
The two trap calls are compile-only.

With the generation prerequisites above, run `make -f tools/llvm/Makefile verify` for a read-only
byte comparison of the five modules. It also detects missing and unexpected
module files. Use `make -f tools/llvm/Makefile generate` to refresh reviewed declarations.

[CI](../../.github/workflows/llvm.yml) verifies the nightly and runs consumer
checks with Clang 21 on Linux x86-64. Regeneration checks use a SHA-256-pinned
LLVM 22.1.8 library extracted locally from the LLVM Ubuntu package.
The generator needs no TableGen installation.
