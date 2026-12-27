// Copyright (c) 2026 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

#ifdef __linux__
#define _POSIX_C_SOURCE 200809L
#endif
#include <fcntl.h>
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
