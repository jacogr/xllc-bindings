// Copyright (c) 2026 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

export function check(condition, message) {
	if (!condition) throw new Error(message);
}
