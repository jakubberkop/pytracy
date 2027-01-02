"""Regression: enabling tracing while frames are already active.

Returns of frames that existed before tracing was enabled arrive without a
matching push. The hook must ignore such stray returns instead of popping
an empty stack (which used to read out-of-bounds memory and crash release
builds) or disabling tracing for everyone.
"""

from _flush import WORK, hold

import pytracy

def helper(x):
	sum(WORK)
	return x * 2

def work(n):
	total = 0
	for i in range(n):
		total += helper(i)
	return total

if __name__ == "__main__":
	# Warm up WITHOUT tracing so these frames exist before the hook.
	assert work(4) == 12

	# Enable mid-execution, inside an already-running frame chain.
	pytracy.enable_tracing(True)

	assert work(5) == 20
	assert work(5) == 20

	hold()
