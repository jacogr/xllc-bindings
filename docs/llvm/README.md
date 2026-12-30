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

The five [LLVM modules](../../bindings/llvm/) expose 162 declarations from 44 families.

| Import | Declarations | Examples |
| --- | ---: | --- |
| `<llvm/bit>` | 35 | Population count, byte swap, funnel shifts |
| `<llvm/memory>` | 6 | Copy, move, fill |
| `<llvm/arithmetic>` | 93 | Saturation, overflow, integer minima and maxima |
| `<llvm/math>` | 26 | Square root, fused multiply-add, rounding |
| `<llvm/control>` | 2 | Trap and debug trap |

For a four-lane right rotation, pass the same vector twice to
`@llvm.fshr.v4i64` and supply one count per lane. With `-I llvm=bindings/llvm`,
use `&import <llvm:bit> { @llvm.fshr.v4i64 }`. The [selective consumer](../../tests/llvm/fshr.xlls)
checks distinct counts including zero and 63.

Copy and move accept a read-only source through `ptr(&const)`. The destination
must be writable. LLVM enforces the constant flags documented beside the
memory, leading/trailing zero count and absolute value declarations.

The arithmetic module requires XLLC [`ed6c8c97`](https://github.com/jacogr/xllc/commit/ed6c8c97c8d00a614b592681e5f86455154da94a)
or later, first available in verified nightly `0.0.261227.1138-ed6c8c9`.
Signed and unsigned add, subtract and multiply share the result
`%Overflow = &alias<T> { value: T, overflow: i1 }` across i8, i16, i32, i64 and i128.
Import just the intrinsic to read its fields. Select `%Overflow` too if you
want to write the type explicitly.

```llvm
&import <llvm/arithmetic> { @llvm.sadd.with.overflow.i32 }

define i32 @main() {
    %pair = @llvm.sadd.with.overflow.i32(40, 2)
    &if %pair/overflow { &ret 1 }
    &ret %pair/value
}
```

The LLVM result remains `{ i32, i1 }`. Existing native declarations and calls
keep their literal types. For example, `extractvalue { i32, i1 } %pair, 0`
reads the same value as `%pair/value`. Run
`xllc inspect bindings/llvm/arithmetic.xlls --symbol @llvm.sadd.with.overflow.i32 --json`
to see the applied spelling, LLVM layout and both field ordinals.

For a compiler rejection, add a complete consumer under
[tests/llvm/invalid](../../tests/llvm/invalid/) and record the diagnostic
code and distinguishing message fragment in
[expected.json](../../tests/llvm/invalid/expected.json). Run `make test-llvm`.
This path uses the committed modules and does not load the generator.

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

The [generator fixtures](../../tests/llvm/generator/) pair a small selection
with independently written C API signatures, rendered overflow declarations
and inventory fields. Invalid selection examples must fail before loading
the shared library. The separate suggestion input checks repeatability and
selection preservation.

The first command locates `libLLVM.dylib` on macOS or `libLLVM.so` on Linux
in the directory reported by `llvm-config --libdir`. Set `LIBLLVM` directly
for a versioned filename or an installation without `llvm-config`.

[tools/llvm/selection.toml](../../tools/llvm/selection.toml) lists the reviewed families in
module order. Each string under `[overloads]` is one ordered tuple of independent
types. For example, `"p0 p0 i64"` selects two address-space-zero pointers and
a 64-bit length for a copy. The reserved `plain` group takes no overload types.
The `fshr_vector` group admits only `v4i64` for `llvm.fshr`. The shared
`integer` group remains scalar.
The generator rejects unreviewed combinations, including `bswap` on `i8`,
before loading LLVM. Adding a family or tuple requires reviewing the corresponding
allowlist in [tools/llvm/generate.py](../../tools/llvm/generate.py).

`build/llvm/signatures.tsv` contains one row per declaration in selection order.
Its three tab-separated fields are the module, LLVM symbol and LLVM function
type. The generator looks up intrinsic IDs by name and checks overload status
before requesting declarations. It reads each symbol and function type from
LLVM, omitting version-dependent attributes. The sample tests check repeated
generation and reject invalid inputs without constructing declarations.

## Refreshing the optional TableGen inventory

Ordinary generation reads [inventory.tsv](../../tools/llvm/inventory.tsv).
Only inventory maintainers need the LLVM 22.1.8 development headers,
`llvm-config` and `llvm-tblgen`. Use a matching installation on `PATH` or
set `LLVM_CONFIG` to its absolute path. The default TableGen binary comes
from `llvm-config --bindir`. Override it with `LLVM_TBLGEN` if needed.

```sh
make -f tools/llvm/Makefile inventory
make -f tools/llvm/Makefile verify-inventory
git diff -- tools/llvm/inventory.tsv
```

The first command runs `llvm-tblgen --dump-json` on
[Intrinsics.td](https://github.com/llvm/llvm-project/blob/llvmorg-22.1.8/llvm/include/llvm/IR/Intrinsics.td)
and replaces only the inventory. The second repeats extraction and compares
bytes without writing. Both check the tool versions. Review changes in names,
slot order and dependencies. Filtering out records with a target prefix
currently gives 520 families, matching the prototype. That count describes
the input and does not set a selection target.

Each row lists the LLVM name, overload slots, results and parameters.
A dash means an empty list. Slots follow `TypeInfo.ACTys` in order, including
both pointers in `memcpy`. The first occurrence of a slot is `arg0`, `arg1`
and so on. `match(0)` reuses slot zero. `mask(0)` is an i1 or matching vector
of i1, so a scalar overflow pair still needs just one overload type.
`element` and `nthN` describe dependent vector element and subdivision types.
Gather and scatter consume an additional `ptrvector(0)` slot constrained by
the first vector. `imm:` marks TableGen immediate arguments.

### Reviewing siblings

```sh
make -f tools/llvm/Makefile suggest
```

This read-only report needs only Python. It groups unselected families
that match a selected signature, including dependent types and immediate
positions. For example, `llvm.cos` matches the unary floating-point group.
Skipped categories include sample names. TableGen cannot establish every
semantic restriction. The report flags inline memory operations whose
length must be constant even though the recorded shapes match ordinary
memory operations.

Suggestions never extend the selection. Review widths, operands, target
and runtime requirements before changing the family and tuple allowlists
in [generate.py](../../tools/llvm/generate.py) and the selection together.
The generator checks the recorded LLVM version and family count, selected
slot counts and categories, and reviewed restrictions before loading
libLLVM. The existing `bswap` policy still excludes i8.

## Testing the LLVM modules

Use Make, Python 3.11+ (standard library), a verified
[XLLC nightly](https://github.com/jacogr/xllc/releases/tag/nightly-0.0.261227.1138-ed6c8c9)
and Clang. Set `XLLC` to the verified binary or put `xllc` on your path.

```sh
make test-llvm XLLC=/path/to/xllc CLANG=/path/to/clang
```

This tests the committed modules without loading libLLVM or regenerating files.
`xllc test` executes [calls.xlls](../../tests/llvm/calls.xlls) and [fshr.xlls](../../tests/llvm/fshr.xlls).
The remaining checks inspect all 30 overflow results and verify that the
literal declarations still agree. They use `xllc check` to verify all 162 calls in
`build/llvm/all.xlls` and reject a read-only destination and a runtime immediate.
The two trap calls are compile-only.

With the generation prerequisites above, run `make -f tools/llvm/Makefile verify` for a read-only
byte comparison of the five modules. It also detects missing and unexpected
module files. Use `make -f tools/llvm/Makefile generate` to refresh reviewed declarations.

[CI](../../.github/workflows/llvm.yml) verifies the nightly and runs consumer
checks with Clang 21 on Linux x86-64. Regeneration checks use a SHA-256-pinned
LLVM 22.1.8 library extracted locally from the LLVM Ubuntu package.
The generator needs no TableGen installation.
