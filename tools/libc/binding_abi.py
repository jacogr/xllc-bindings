# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Reviewed C11 inventories and simple LLVM ABI checks shared by tests and the audit."""

import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys


SOURCE = runpy.run_path(str(Path(__file__).resolve().parents[2] / "tools/libc/source.py"))

# Only the minimum and the reviewed samples live here. The native runner
# discovers every active declaration, including additions outside these lists.
COVERAGE = json.loads(Path(__file__).with_name("coverage.json").read_text())
CALLBACKS = COVERAGE["callbacks"]
STREAMS = COVERAGE["streams"]
RWLOCK = COVERAGE["rwlock"]
END_POINTERS = COVERAGE["end_pointers"]
WIDE_NUMBERS = COVERAGE["wide_numbers"]
SHARED_MACROS = COVERAGE["shared_macros"]
FUNCTION_MACROS = COVERAGE["function_macros"]
POINTER_MACROS = COVERAGE["pointer_macros"]
DARWIN = COVERAGE["darwin"]
LINUX = COVERAGE["linux"]
MACH = "mach/mach_time.h"

# Retain the original declaration order within each audit and suggestion sample.
REQUIRED = dict(COVERAGE["required"])
REQUIRED["pthread.h"] = RWLOCK + REQUIRED["pthread.h"]
REQUIRED["stdio.h"] = STREAMS + REQUIRED["stdio.h"]
REQUIRED["wchar.h"] = REQUIRED["wchar.h"] + WIDE_NUMBERS + COVERAGE["wide_conversions"]
REQUIRED["math.h"] = [name + suffix for name in COVERAGE["math"] for suffix in ("", "f")]
for header, names in END_POINTERS.items():
	REQUIRED[header] = REQUIRED.get(header, []) + names

# The native minimum excludes deferred calls. The audit still needs their
# addresses to distinguish genuine omissions from stale skip comments.
PILOTS = {key: names + COVERAGE["deferred"].get(key, []) for key, names in REQUIRED.items()}
PILOTS["stdlib.h"] = CALLBACKS + PILOTS["stdlib.h"]
PILOTS["semaphore.h"] += LINUX["functions"]["semaphore.h"]
PILOTS[MACH] = DARWIN["functions"][MACH] + DARWIN["mach_clocks"]


def required_functions(host):
	"""Require shipped public names even if the corresponding binding disappears."""
	result = {key: set(names) for key, names in REQUIRED.items()}
	for group in (COVERAGE["native_only"], COVERAGE[host]["functions"]):
		for key, names in group.items():
			result.setdefault(key, set()).update(names)
	return result


def aliases(host):
	"""Map physical declarations to required public names on the selected OS."""
	return {(key, physical): public for key, names in COVERAGE[host]["aliases"].items()
		for physical, public in names.items()}


def fcntl_omissions(host):
	"""Only Darwin provides these descriptor commands."""
	return set(DARWIN["fcntl"]) if host == "linux" else set()


def entries(group):
	"""Keep the owning header with each required omission."""
	return {(key, name) for key, names in group.items() for name in names}


# glibc alone has these scheduling and timed wait omissions. No Darwin
# selection may silently acquire them through a misplaced guard.
LINUX_OMISSIONS = entries(LINUX["omitted"]) | entries(DARWIN["functions"])
LINUX_OMISSIONS.update(("spawn.h", "posix_spawnattr_" + op + field)
	for op in ("get", "set") for field in ("schedparam", "schedpolicy"))


def omissions(host):
	"""Require reasons in the selected binding, without duplicating their text."""
	result = entries(COVERAGE["omitted"]) | entries(COVERAGE["deferred"])
	result.update(entries(FUNCTION_MACROS) | entries(POINTER_MACROS) | entries(SHARED_MACROS))
	# Spawn configuration requires additional flags or native records.
	result.update(("spawn.h", "posix_spawnattr_" + op + field)
		for op in ("get", "set") for field in ("flags", "sigmask", "sigdefault", "pgroup"))
	# Long double precision varies even within Linux.
	result.update(("math.h", name + "l") for name in COVERAGE["math"])
	result.update(("fcntl.h", name) for name in fcntl_omissions(host))
	result.update(LINUX_OMISSIONS if host == "linux" else entries(LINUX["functions"]))
	return result


# C11 gives float and double the same families of limits at different precisions.
FLOAT_VALUES = {ctype: [prefix + suffix for suffix in ("MAX", "MIN", "TRUE_MIN", "EPSILON")]
	for ctype, prefix in (("float", "FLT_"), ("double", "DBL_"))}
FLOAT_INTEGERS = ["FLT_RADIX", "FLT_EVAL_METHOD", "DECIMAL_DIG"]
FLOAT_INTEGERS.extend(prefix + suffix for prefix in ("FLT_", "DBL_", "LDBL_")
	for suffix in ("MIN_EXP", "MAX_EXP", "MIN_10_EXP", "MAX_10_EXP", "HAS_SUBNORM"))
FLOAT_INTEGERS.extend(prefix + suffix for prefix in ("FLT_", "DBL_", "LDBL_")
	for suffix in ("MANT_DIG", "DIG", "DECIMAL_DIG"))


def required_constants(host, arch):
	"""Group independent minimum names by C type and width. Clang supplies the values."""
	groups = {key: {("int", 32): list(names)} for key, names in COVERAGE["integers"].items()}
	for key, rows in COVERAGE["typed_integers"].items():
		for ctype, bits, names in rows:
			groups.setdefault(key, {}).setdefault((ctype, bits), []).extend(names)
	groups.setdefault("float.h", {}).setdefault(("int", 32), []).extend(FLOAT_INTEGERS)
	if host == "darwin":
		groups["fcntl.h"]["int", 32].extend(DARWIN["fcntl"])
		groups["sys/socket.h"]["int", 32].append("SO_NOSIGPIPE")
	else:
		groups["sys/socket.h"]["int", 32].append("MSG_NOSIGNAL")
	wide = "unsigned int" if (host, arch) == ("linux", "aarch64") else "int"
	groups.setdefault("wchar.h", {}).setdefault((wide, 32), []).extend(("WCHAR_MIN", "WCHAR_MAX"))
	return groups


def probe_header(header):
	"""Select the native feature profile needed by each reviewed header."""
	prefix = ""
	if header in ("dirent.h", "sys/stat.h", "sys/socket.h", "sys/un.h", "poll.h", "sys/file.h"):
		# Include DT_* extensions and the file creation interfaces under strict C11.
		# Older Clang exposes only the macOS deployment macro. New SDKs test the
		# generic spelling and otherwise select the pre-10.8 dirfd macro.
		prefix = """#ifdef __linux__
#define _DEFAULT_SOURCE
#else
#define _DARWIN_C_SOURCE
#if !defined(__ENVIRONMENT_OS_VERSION_MIN_REQUIRED__) && defined(__ENVIRONMENT_MAC_OS_X_VERSION_MIN_REQUIRED__)
#define __ENVIRONMENT_OS_VERSION_MIN_REQUIRED__ __ENVIRONMENT_MAC_OS_X_VERSION_MIN_REQUIRED__
#endif
#endif
"""
	if header in ("time.h", "semaphore.h", "pthread.h", "netdb.h", "fcntl.h", "spawn.h", "sys/wait.h", "unistd.h"):
		# Keep Darwin's full SDK profile including F_GETPATH.
		prefix = "#ifdef __linux__\n#define _POSIX_C_SOURCE 200809L\n#endif\n"
	if header in ("time.h", "signal.h", "sys/mman.h"):
		# Expose public tm fields, glibc signal and the native anonymous mapping flags.
		prefix += "#ifdef __linux__\n#define _DEFAULT_SOURCE 1\n#endif\n"
	return prefix + f"#include <{header}>\n"


def address_probe(header, names=None):
	"""Take each public address so macros cannot substitute a call or hide a redirect."""
	source = probe_header(header)
	if header == "dlfcn.h":
		# Distinguish borrowed names, loader handles, error text and symbol addresses.
		source += """_Static_assert(_Generic(&dlopen, void *(*)(const char *, int): 1, default: 0), "dlopen");
_Static_assert(_Generic(&dlsym, void *(*)(void *, const char *): 1, default: 0), "dlsym");
_Static_assert(_Generic(&dlerror, char *(*)(void): 1, default: 0), "dlerror");
_Static_assert(_Generic(&dlclose, int (*)(void *): 1, default: 0), "dlclose");
"""
	if header == "sys/mman.h":
		# Check the failure pointer and contracts hidden by opaque LLVM pointers.
		source += """#include <stddef.h>
typedef void *(*map_fn)(void *, size_t, int, int, int, off_t);
typedef int (*lock_fn)(const void *, size_t);
_Static_assert(_Generic(&mmap, map_fn: 1, default: 0), "mmap");
_Static_assert(_Generic(&mlock, lock_fn: 1, default: 0), "mlock");
_Static_assert(_Generic(&munlock, lock_fn: 1, default: 0), "munlock");
_Static_assert(MAP_FAILED == (void *)-1, "mapping failure sentinel");
"""
	if header == "semaphore.h":
		# Check the handle and name before pointer erasure, including the variadic boundary.
		source += """typedef sem_t *(*open_sem_fn)(const char *, int, ...);
_Static_assert(_Generic(&sem_open, open_sem_fn: 1, default: 0), "sem_open");
#ifdef __linux__
_Static_assert(SEM_FAILED == (sem_t *)0, "glibc failure sentinel");
#else
_Static_assert(SEM_FAILED == (sem_t *)-1, "Darwin failure sentinel");
#endif
"""
	if header == "pthread.h":
		# Compare the callback and output pointer depth before LLVM erases their types.
		source += """typedef void *(*worker_fn)(void *);
typedef int (*init_lock_fn)(pthread_rwlock_t *, const pthread_rwlockattr_t *);
_Static_assert(_Generic(&pthread_rwlock_init, init_lock_fn: 1, default: 0), "pthread_rwlock_init");
typedef int (*start_fn)(pthread_t *, const pthread_attr_t *, worker_fn, void *);
_Static_assert(_Generic(&pthread_create, start_fn: 1, default: 0), "pthread_create");
_Static_assert(_Generic(&pthread_join, int (*)(pthread_t, void **): 1, default: 0), "pthread_join");
_Static_assert(sizeof(pthread_t) == 8 && _Alignof(pthread_t) == 8, "thread handle");
#ifdef __linux__
_Static_assert(_Generic((pthread_t)0, unsigned long: 1, default: 0), "glibc handle");
#endif
"""
	if header == "netdb.h":
		# Verify the list output depth and length slots before LLVM erases the pointees.
		source += """typedef int (*lookup)(const char *, const char *, const struct addrinfo *, struct addrinfo **);
typedef int (*format_address)(const struct sockaddr *, socklen_t, char *, socklen_t, char *, socklen_t, int);
_Static_assert(_Generic(&getaddrinfo, lookup: 1, default: 0), "getaddrinfo");
_Static_assert(_Generic(&getnameinfo, format_address: 1, default: 0), "getnameinfo");
_Static_assert(_Generic(&freeaddrinfo, void (*)(struct addrinfo *): 1, default: 0), "freeaddrinfo");
_Static_assert(_Generic(&gai_strerror, const char *(*)(int): 1, default: 0), "gai_strerror");
"""
	if header == "poll.h":
		# nfds_t is unsigned even though the timeout and return are signed.
		source += """_Static_assert((nfds_t)-1 > 0, "unsigned poll count");
_Static_assert(_Generic(&poll, int (*)(struct pollfd *, nfds_t, int): 1, default: 0), "poll");
"""
	if header == "sys/socket.h":
		# Result lengths and descriptor slots pass through opaque pointers.
		source += """_Static_assert(sizeof(int) == 4 && sizeof(socklen_t) == 4 && (socklen_t)-1 > 0, "socket lengths");
_Static_assert(sizeof(size_t) == 8 && sizeof(ssize_t) == 8 && (ssize_t)-1 < 0, "transfer counts");
_Static_assert(_Generic(&socketpair, int (*)(int, int, int, int *): 1, default: 0), "descriptor pair");
"""
	if header == "arpa/inet.h":
		# Verify family-specific storage and C pointer types before LLVM erases them.
		source += """#include <stddef.h>
_Static_assert(sizeof(struct in_addr) == 4 && _Alignof(struct in_addr) == 4, "IPv4 storage");
_Static_assert(sizeof(struct in6_addr) == 16 && _Alignof(struct in6_addr) == 4, "IPv6 storage");
_Static_assert(offsetof(struct in_addr, s_addr) == 0 && offsetof(struct in6_addr, s6_addr) == 0, "address bytes");
_Static_assert(sizeof(socklen_t) == 4 && (socklen_t)-1 > 0, "text capacity");
_Static_assert(_Generic(&inet_pton, int (*)(int, const char *, void *): 1, default: 0), "inet_pton");
_Static_assert(_Generic(&inet_ntop, const char *(*)(int, const void *, char *, socklen_t): 1, default: 0), "inet_ntop");
"""
	if header == "wchar.h":
		# The conversion state remains opaque. Only pointed-to code units use this layout.
		source += """_Static_assert(sizeof(wchar_t) == 4 && _Alignof(wchar_t) == 4, "wide code unit");
_Static_assert(sizeof(wint_t) == 4 && WEOF == (wint_t)-1, "wide sentinel");
_Static_assert(sizeof(size_t) == 8, "wide counts");
_Static_assert(_Generic(&mbsinit, int (*)(const mbstate_t *): 1, default: 0), "state query");
_Static_assert(_Generic(&mbrtowc, size_t (*)(wchar_t *, const char *, size_t, mbstate_t *): 1, default: 0), "decode");
_Static_assert(_Generic(&wcrtomb, size_t (*)(char *, wchar_t, mbstate_t *): 1, default: 0), "encode");
_Static_assert(_Generic(&mbsrtowcs, size_t (*)(wchar_t *, const char **, size_t, mbstate_t *): 1, default: 0), "byte cursor");
_Static_assert(_Generic(&wcsrtombs, size_t (*)(char *, const wchar_t **, size_t, mbstate_t *): 1, default: 0), "wide cursor");
"""
	if header == "locale.h":
		# Verify the borrowed record identity and the input qualification before pointer erasure.
		source += """_Static_assert(_Generic(&localeconv, struct lconv *(*)(void): 1, default: 0), "localeconv");
_Static_assert(_Generic(&setlocale, char *(*)(int, const char *): 1, default: 0), "setlocale");
"""
	if header == "sys/stat.h":
		# C array parameters decay to pointers. LLVM also erases pointee constness.
		source += """#include <time.h>
_Static_assert(_Generic(&futimens, int (*)(int, const struct timespec *): 1, default: 0), "futimens");
_Static_assert(_Generic(&utimensat, int (*)(int, const char *, const struct timespec *, int): 1, default: 0), "utimensat");
_Static_assert(sizeof(struct timespec[2]) == 32 && _Alignof(struct timespec[2]) == 8, "timestamp pair");
"""
	if header == "signal.h":
		# LLVM erases the handler prototype on both sides of the registration call.
		source += """typedef void (*handler_t)(int);
_Static_assert(_Generic(&signal, handler_t (*)(int, handler_t): 1, default: 0), "signal callback");
"""
	if header in ("sys/wait.h", "unistd.h", "signal.h", "spawn.h"):
		# Negative process selectors and errors require a signed pid_t.
		source += '_Static_assert(_Generic((pid_t)0, int: 1, default: 0) && sizeof(pid_t) == 4, "pid_t");\n'
	if header == "dirent.h":
		# The offsets describe a borrowed entry. Never use sizeof as a read length.
		source += """_Static_assert(_Alignof(struct dirent) == 8, "dirent alignment");
#ifdef __APPLE__
_Static_assert(sizeof(struct dirent) == 1048, "Darwin dirent size");
#else
_Static_assert(sizeof(struct dirent) == 280, "glibc dirent size");
#endif
_Static_assert(sizeof(((struct dirent *)0)->d_type) == 1, "entry type byte");
_Static_assert(sizeof(((struct dirent *)0)->d_name[0]) == 1, "entry name byte");
"""
	if header == "time.h":
		# LLVM integers erase the host signedness of clock ticks and identifiers.
		source += """_Static_assert(sizeof(clockid_t) == 4 && sizeof(clock_t) == 8, "clock widths");
_Static_assert(_Generic((time_t)0, long: 1, default: 0) && sizeof(time_t) == 8, "time_t");
#ifdef __APPLE__
_Static_assert((clock_t)-1 > 0 && (clockid_t)-1 > 0, "Darwin clock types");
#else
_Static_assert((clock_t)-1 < 0 && (clockid_t)-1 < 0, "glibc clock types");
#endif
"""
	if header == "wctype.h":
		# WEOF has no linkable address. Check the bits used by the wide import smoke test.
		source += '_Static_assert(sizeof(wint_t) == 4 && WEOF == (wint_t)-1, "unexpected wide sentinel");\n'
	return source + "".join(
		f"__typeof__(&{name}) probe_{name} = &{name};\n" for name in (PILOTS[header] if names is None else names))


def addresses(ir):
	"""Recover the actual LLVM symbol chosen by the active SDK."""
	return dict(re.findall(r"^@probe_(\w+) = .*?ptr (@[^, ]+)", ir, re.M))


def signatures(ir, *, extended=False):
	"""Check simple C prototypes, including fixed floating slots in extended mode."""
	result = {}
	source = ir.encode()
	for span in SOURCE["spans"](source, 0, len(source)):
		# Keep quoted newlines inside their statement, even for an unsupported declaration.
		if not source.startswith(b"declare ", span.start):
			continue
		line = source[span].decode()
		# Ignore non-ABI pointer facts, leaving unfamiliar types and attributes unverified.
		line = re.sub(r"\s+(?:noundef|nocapture|readonly|writeonly|noalias|nonnull)\b", "", line)
		line = re.sub(r"\s*,\s*", ", ", line)
		match = re.fullmatch(r"declare (ptr|i32|i64|void|float|double|zeroext i16) (@[^ (]+)\(([^()]*)\)(?: #\d+)?", line)
		if not match or (not extended and match[1] in ("void", "float", "double", "zeroext i16")):
			# Keep the original string.h subset unchanged.
			continue
		# Require at least one fixed parameter before an optional final C ellipsis.
		fixed = match[3].removesuffix(", ...") if extended else match[3]
		# Floating slots are fixed arguments. No variadic promotions are inferred.
		slot = r"(?:ptr|i32|i64|float|double|i16 zeroext)" if extended else r"(?:ptr|i32|i64)"
		if (extended and not match[3]) or re.fullmatch(rf"{slot}(?:, {slot})*", fixed):
			# Preserve argument order and arity independently of the physical name.
			result[match[2]] = f"{match[1]}({match[3]})"
	return result


def linker_name(symbol):
	"""Compare simple LLVM names after Darwin prefixing and explicit prefix suppression."""
	name = SOURCE["identifier"](symbol)[1:].strip('"')
	if name.startswith(r"\01"):
		# Clang emits this form for Darwin strerror even without a redirect.
		return name[3:]
	return "_" + name if sys.platform == "darwin" else name


def undefined_symbols(path):
	"""Read undefined names once with the selected LLVM toolchain on both platforms."""
	reader = Path(os.environ.get("LLVM_BIN", "")) / "llvm-nm"
	try:
		# Just the symbol names are comparable across Mach-O and ELF.
		output = subprocess.check_output([reader, "-u", "-j", path], text=True, timeout=15)
	except subprocess.TimeoutExpired as error:
		# Identify the stalled reader and object without retrying or masking the failure.
		raise RuntimeError(f"{reader} timed out reading {path} ({path.stat().st_size} bytes)") from error
	return set(output.splitlines())
