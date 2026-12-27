<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# C and POSIX bindings

This catalogue exposes 32 C and POSIX headers to [xllc](https://github.com/jacogr/xllc).
See the [header reference](bindings.md) and [coverage records](libc-coverage.md)
for supported functions, constants and host differences.

## Snapshot

This family preserves the [original libc catalogue](https://github.com/jacogr/xllc-bindings-libc/tree/23946a97b9c669dd03e8da684b5883e0f80ddd6b)
at revision `23946a97b9c669dd03e8da684b5883e0f80ddd6b`. See the
[original history](https://github.com/jacogr/xllc-bindings-libc/commits/23946a97b9c669dd03e8da684b5883e0f80ddd6b/)
for authorship and review. All 32 provider paths, modes and contents match
the original `bindings/` tree `7eb67c9afd3199d8813a441dfa547d7cec13c880`.
Both license texts are identical. The LLVM and web modules share this
directory root and are excluded from libc discovery.

To compare the imported paths, modes and blob IDs with the original repository,
set `LIBC_SOURCE` to a checkout containing the pinned revision and run from the
consolidated repository root at the migration commit.

```sh
mkdir -p build/libc
git -C "$LIBC_SOURCE" ls-tree -r 23946a97b9c669dd03e8da684b5883e0f80ddd6b:bindings >build/libc/original.txt
git ls-tree -r HEAD:bindings | awk '$4 !~ /^(llvm|web)\//' >build/libc/imported.txt
cmp build/libc/original.txt build/libc/imported.txt
```

## Use the catalogue

Set `XLLC` to an xllc executable and `LLVM_BIN` to the matching LLVM tools directory.
Save this example as `build/libc/hello.xlls` after running `mkdir -p build/libc` from the repository root.

```llvm
&import <stdio.h> { @puts }
define i32 @main() {
  @puts(&z"Hello")
  &ret 0
}
```

Pass the `bindings` directory to `-I`. Each filename mirrors the logical header,
including the `.h` and any subdirectories. For example, `<stdio.h>` uses
[`stdio.h.xlls`](../../bindings/stdio.h.xlls) and `<sys/stat.h>` uses
[`sys/stat.h.xlls`](../../bindings/sys/stat.h.xlls). Use nightly `0.0.261226.1146-a27e60c`
or later so the compiler resolves headers from these paths alone.

From this checkout, build the example and link against the host libc.

```sh
"$XLLC" build build/libc/hello.xlls -I "$PWD/bindings" -o build/libc/hello.bc
"$LLVM_BIN/clang" build/libc/hello.bc -o build/libc/hello
build/libc/hello
```

On macOS, supply `-isysroot "$(xcrun --show-sdk-path)"` to Clang if it needs the SDK path.
From another project, pass the absolute path to this repository's `bindings` directory.

## Verify the catalogue

Run `make -f tools/libc/Makefile test` with Python 3, Make, the host C headers, Clang, llvm-nm and xllc.
Run from the repository root with `LLVM_BIN` pointing to LLVM 22 on Darwin
arm64 or LLVM 21 on glibc Linux arm64 and x86-64. Set `XLLC` to an absolute
path to a [verified nightly](https://github.com/jacogr/xllc/releases).
On Darwin export `SDKROOT="$(xcrun --show-sdk-path)"`. The family keeps
scratch files in `build/libc/` and runs the audit steps serially.

Run `make -f tools/libc/Makefile abi` for native checks, `make -f tools/libc/Makefile audit` for two byte-identical string.h reports,
`make -f tools/libc/Makefile suggest` to review [suggestions](binding-suggestions.md) for this host,
or `make -f tools/libc/Makefile measure` for the five sample inventories. See the [migration record](migration.md)
for source history, verification against the original snapshot and test ownership.

## License

Choose either [MIT](../../LICENSE-MIT) or [Apache-2.0](../../LICENSE-APACHE).
