// Copyright (c) 2026 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

#include <stddef.h>
struct Handle;
typedef int (*Callback)(char *const *, unsigned long, ...);
int example(const char **, char *const *, void *, size_t, struct Handle *, Callback, ...);
int example(const char **, char *const *, void *, size_t, struct Handle *, Callback, ...);

#include <stdio.h>
#include <dirent.h>
typedef struct Hidden Other;
int sample(const FILE **, FILE *const *, DIR **, const DIR *);
int unknown(Other *);

typedef int (*Read)(const char **, char *const *);
void visit(Read);
void typed(int *(*)(int));
void bare(void *(*)(int));
void start(void *(*)(void *));
void empty(void *(*)(void));
void log_event(int (*)(int, ...));
void narrow(char (*)(int));
void special(int (* __attribute__((preserve_most)))(int));
void restricted(int (*)(volatile int *));

struct Object { int value; };
struct Object unsupported(void);
float single(float, float *);
double twice(double, double *);
