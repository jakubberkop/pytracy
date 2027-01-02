"""Regression: many short-lived threads with recycled OS thread ids.

The old global id-keyed ThreadData map could alias a dead thread's stack to
a new thread, causing bogus pops and crashes on an empty deque.
"""

import threading

from _flush import WORK, hold

import pytracy

pytracy.enable_tracing(True)

N_THREADS = 64
ITERS = 50

def test_function():
	sum(WORK)
	pass

def worker():
	for _ in range(ITERS):
		test_function()

if __name__ == "__main__":
	threads = [threading.Thread(target=worker) for _ in range(N_THREADS)]

	for t in threads:
		t.start()
	for t in threads:
		t.join()

	hold()
