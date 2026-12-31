// Copyright (c) 2026 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

#ifdef __linux__
#define _POSIX_C_SOURCE 200809L
#endif
#include <fcntl.h>
#include <sys/stat.h>
#include <semaphore.h>
/* Capture both promoted creation operands on this target. */
sem_t *create_sem(const char *p) {
	return sem_open(p, O_CREAT | O_EXCL, (mode_t)(S_IRUSR | S_IWUSR), 0u);
}
int create(const char *p) {
	return open(p, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, (mode_t)(S_IRUSR | S_IWUSR));
}
int reopen(const char *p) {
	return open(p, O_RDONLY | O_CLOEXEC);
}
/* Check the combined directory flags without relying on filesystem behavior. */
int open_directory(const char *p) {
	return open(p, O_RDONLY | O_CLOEXEC | O_DIRECTORY | O_NOFOLLOW);
}

/* Fixed arguments and returns retain mode_t. Only the ellipsis promotes it. */
int local_modes(int fd, const char *path) {
	mode_t old = umask(077);
	int status = mkdirat(fd, path, 0700) + chmod(path, 0700);
	umask(old);
	return status + openat(fd, path, O_RDWR | O_CREAT | O_EXCL, (mode_t)0600);
}
