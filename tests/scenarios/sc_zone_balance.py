"""Zones must stay balanced across close(), throw() and cancellation, and
across disabling and re-enabling tracing.

An unbalanced pop closes the caller's zone early, so each `after_*` function
sleeps once the tricky operation is done: its zone can only last that long if
it was not closed by somebody else.
"""

import asyncio
import time

from _flush import WORK, hold

import pytracy

PAUSE_S = 0.1

pytracy.enable_tracing(True)

def gen():
	try:
		while True:
			yield 1
	except KeyError:
		yield 2

def after_close():
	g = gen()
	next(g)
	g.close()
	time.sleep(PAUSE_S)

def after_throw():
	g = gen()
	next(g)
	assert g.throw(KeyError()) == 2
	g.close()
	time.sleep(PAUSE_S)

def after_break():
	assert any(x == 1 for x in gen())
	time.sleep(PAUSE_S)

async def victim():
	await asyncio.sleep(10)

async def after_cancel():
	task = asyncio.ensure_future(victim())
	await asyncio.sleep(0)
	task.cancel()
	try:
		await task
	except asyncio.CancelledError:
		pass
	time.sleep(PAUSE_S)

def inside_session():
	sum(WORK)
	pass

def toggling():
	pytracy.enable_tracing(False)
	time.sleep(PAUSE_S * 5)
	pytracy.enable_tracing(True)
	inside_session()

if __name__ == "__main__":
	after_close()
	after_throw()
	after_break()
	asyncio.run(after_cancel())
	toggling()
	hold()
