"""Stress scenario: complex frameworks that can mess with the profiler.

- numpy: heavy C-extension import AFTER tracing is enabled (thousands of
  module-init call events, reentrant inspect.getmodule lookups)
- asyncio: PY_YIELD / PY_RESUME balancing on the sys.monitoring path
- concurrent.futures ThreadPoolExecutor: zones from pool threads
- sqlite3: C API calls interleaved with Python callbacks
- runtime enable/disable switching mid-run
"""

import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor

from _flush import WORK, hold

import pytracy

pytracy.enable_tracing(True)

try:
	import numpy
	HAVE_NUMPY = True
except ImportError:
	HAVE_NUMPY = False

def numpy_kernel(a):
	return a @ a.T

def task_body(i):
	sum(WORK)
	return i * i

def db_step(cur):
	sum(WORK)
	cur.execute("SELECT 1 + 1").fetchall()

async def amain(n):
	with ThreadPoolExecutor(max_workers=4) as pool:
		futures = [asyncio.get_running_loop().run_in_executor(pool, task_body, i) for i in range(n)]
		return await asyncio.gather(*futures)

if __name__ == "__main__":
	# Phase 1: everything enabled.
	if HAVE_NUMPY:
		mat = numpy.eye(8, dtype=float)
		for _ in range(3):
			numpy_kernel(mat)

	loop = asyncio.new_event_loop()
	try:
		assert sum(loop.run_until_complete(amain(16))) == sum(i * i for i in range(16))
	finally:
		loop.close()

	conn = sqlite3.connect(":memory:")
	cur = conn.cursor()
	for _ in range(6):
		db_step(cur)
	conn.close()

	# Phase 2: tracing disabled - these calls must NOT be recorded.
	pytracy.enable_tracing(False)
	for i in range(5):
		task_body(i)

	# Phase 3: re-enabled - only the following are recorded.
	pytracy.enable_tracing(True)
	phase3_results = [task_body(i) for i in range(100, 111)]
	assert sum(phase3_results) == sum(i * i for i in range(100, 111))

	hold()

	print("HAVE_NUMPY:", HAVE_NUMPY)
