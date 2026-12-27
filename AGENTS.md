<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Repository workflow

- Use `master` as the default branch and the base for pull requests.
- Use Conventional Commits for every commit subject and pull request title. Use `type: description` or `type(scope): description`, for example `docs: define repository workflow`.
- After the initial commit, make all changes on a separate branch and submit them through a pull request. Never push directly to `master`.
- Work only in your assigned folders. Use the assigned checkout as your working repository; do not substitute a temporary checkout or an unassigned worktree. Keep build output, scratch files, logs, and current delivery records in that checkout's `build/` directory.

## Copyright headers

- Start xllc source and fixtures with a copyright header
  `; Copyright (c) 2026 xllc contributors` and
  `; SPDX-License-Identifier: MIT OR Apache-2.0`, in that order.
- Start other checked-in files with the same notices in their own comment syntax.
- Keep a shebang on the first line when present. Preserve the archived license texts verbatim.

## Family checks

- Use `python3 tools/nightly.py --version VERSION` for a reproducible verified compiler. Export `XLLC="$PWD/build/nightly/xllc"` and set `LLVM_BIN` as described in the [root guide](README.md).
- Follow the provenance and prerequisites in the [libc guide](docs/libc/README.md) for `make test-libc`, the [LLVM guide](docs/llvm/README.md) for `make test-llvm` and the [web guide](docs/web/README.md) for `make test-web`.
- Run maintenance targets through `make -f tools/<family>/Makefile` from the root. Keep family artifacts under `build/<family>/` and libc audit steps serial. Check shared changes with all three families.
