// POSIX shared memory for Swift: shm_open is variadic in C, which Swift can't call.
#pragma once
#include <sys/types.h>

/// shm_open(name, oflag, mode): a file descriptor, or -1 (errno set).
int cshm_open(const char *name, int oflag, mode_t mode);
