// Copyright (c) 2026 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

// Include the legacy strings interfaces. The separate address probe
// selects the XSI realpath symbol independently of this type check.
#ifdef __linux__
#define _DEFAULT_SOURCE
#define _XOPEN_SOURCE 700
#else
#define _DARWIN_C_SOURCE
#endif
#include <arpa/inet.h>
#include <dirent.h>
#include <fcntl.h>
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif
#include <unistd.h>
#include <wchar.h>
#include <wctype.h>

// Check pointee qualifiers before Clang erases them in the LLVM address probe.
#define CHECK(name, type) _Static_assert(_Generic(&name, type: 1, default: 0), #name)
CHECK(memcpy, void *(*)(void *, const void *, size_t));
// C returns void * even when the source is const. XLLC protects the alias.
CHECK(memchr, void *(*)(const void *, int, size_t));
CHECK(strlen, size_t (*)(const char *));
CHECK(strcmp, int (*)(const char *, const char *));
CHECK(opendir, DIR *(*)(const char *));
CHECK(fdopendir, DIR *(*)(int));
CHECK(dirfd, int (*)(DIR *));
CHECK(readdir, struct dirent *(*)(DIR *));
CHECK(rewinddir, void (*)(DIR *));
CHECK(telldir, long (*)(DIR *));
CHECK(seekdir, void (*)(DIR *, long));
CHECK(closedir, int (*)(DIR *));
CHECK(waitpid, pid_t (*)(pid_t, int *, int));
CHECK(clock_gettime, int (*)(clockid_t, struct timespec *));
#ifdef __APPLE__
CHECK(_NSGetExecutablePath, int (*)(char *, uint32_t *));
#endif
CHECK(realpath, char *(*)(const char *, char *));
CHECK(fopen, FILE *(*)(const char *, const char *));
CHECK(fwrite, size_t (*)(const void *, size_t, size_t, FILE *));
CHECK(fread, size_t (*)(void *, size_t, size_t, FILE *));
CHECK(write, ssize_t (*)(int, const void *, size_t));
CHECK(read, ssize_t (*)(int, void *, size_t));
