// Copyright (c) 2026, 2027 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

#define _DEFAULT_SOURCE
#define _DARWIN_C_SOURCE
#include <stddef.h>
#include <sys/stat.h>

// Check pointer qualifiers before LLVM erases the pointees.
_Static_assert(_Generic(&stat, int (*)(const char *, struct stat *): 1, default: 0), "stat prototype");
_Static_assert(_Generic(((struct stat *)0)->st_mode, unsigned short: 1, unsigned int: 1, default: 0),
               "unsigned mode");

_Static_assert(_Generic(((struct stat *)0)->st_uid, unsigned int: 1, default: 0), "unsigned uid");

_Static_assert(_Generic(&fstat, int (*)(int, struct stat *): 1, default: 0), "fstat prototype");
_Static_assert(_Generic(&fstatat, int (*)(int, const char *, struct stat *, int): 1, default: 0), "fstatat prototype");

// Refuse to let libc fill storage until the caller's layout matches the host.
int stat_layout(size_t size, size_t alignment, size_t offset, size_t width, size_t uid_offset, size_t uid_width,
                size_t dev, size_t dev_width, size_t ino, size_t ino_width, size_t links, size_t links_width) {
	return size == sizeof(struct stat) && alignment == _Alignof(struct stat)
	    && offset == offsetof(struct stat, st_mode) && width == sizeof(((struct stat *)0)->st_mode)
	    && uid_offset == offsetof(struct stat, st_uid) && uid_width == sizeof(((struct stat *)0)->st_uid)
	    && dev == offsetof(struct stat, st_dev) && dev_width == sizeof(((struct stat *)0)->st_dev)
	    && ino == offsetof(struct stat, st_ino) && ino_width == sizeof(((struct stat *)0)->st_ino)
	    && links == offsetof(struct stat, st_nlink) && links_width == sizeof(((struct stat *)0)->st_nlink);
}
