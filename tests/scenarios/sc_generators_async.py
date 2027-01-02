"""Verifies generator/coroutine suspension balancing.

On the sys.monitoring path each yield/resume pair must push and pop exactly
one zone, otherwise stacks drift and later zones mis-nest or leak.
"""

import asyncio

from _flush import WORK, hold

import pytracy

pytracy.enable_tracing(True)

def step_gen(i):
	sum(WORK)
	return i * 10

def gen(n):
	for i in range(n):
		yield step_gen(i)
	sum(WORK)

def coro_step(i):
	sum(WORK)
	return i * i

async def coro_worker(i):
	sum(WORK)
	await asyncio.sleep(0)
	sum(WORK)
	return coro_step(i)

async def amain(n):
	return await asyncio.gather(*(coro_worker(i) for i in range(n)))

if __name__ == "__main__":
	assert sum(list(gen(6))) + sum(list(gen(6))) == 2 * sum(i * 10 for i in range(6))

	loop = asyncio.new_event_loop()
	try:
		results = loop.run_until_complete(amain(8))
		assert sorted(results) == [i * i for i in range(8)]
	finally:
		loop.close()

	hold()
