"""Stress scenario: external libraries hammering every subsystem.

Exercises tracing through heavy C-extension boundaries (zlib, hashlib,
sqlite3 - including a generator consumed by executemany), numpy linalg,
JSON round-trips and exception unwinding inside traced regions.
"""

import hashlib
import json
import sqlite3
import zlib

from _flush import WORK, hold

import pytracy

pytracy.enable_tracing(True)

try:
	import numpy
	HAVE_NUMPY = True
except ImportError:
	HAVE_NUMPY = False

N_ROWS = 400


def compress_chunk(data):
	return zlib.compress(data, 6)


def digest_chunk(data):
	h = hashlib.sha256()
	for _ in range(3):
		h.update(data)
	return h.hexdigest()


def populate_db(cur):
	# Generator consumed inside the sqlite3 C engine.
	cur.executemany("INSERT INTO t VALUES (?, ?)", ((i, i * i) for i in range(N_ROWS)))


def query_db(cur):
	cur.execute("SELECT SUM(b) FROM t WHERE a > ?", (10,))
	return cur.fetchone()[0]


def numpy_eigh_small():
	rng = numpy.random.default_rng(0)
	m = rng.normal(size=(48, 48))
	eigenvalues = numpy.linalg.eigvalsh(m @ m.T)
	return float(eigenvalues[0])


def failing_call(i):
	sum(WORK)
	if i % 2 == 0:
		raise ValueError(i)
	return i


if __name__ == "__main__":
	data = bytes(range(256)) * 64

	compressed = [compress_chunk(data) for _ in range(20)]
	assert all(len(c) > 32 for c in compressed)

	digests = {digest_chunk(data[:1024]) for _ in range(20)}
	assert len(digests) == 1

	conn = sqlite3.connect(":memory:")
	cur = conn.cursor()
	cur.execute("CREATE TABLE t (a INTEGER PRIMARY KEY, b INTEGER)")
	populate_db(cur)
	total = query_db(cur)
	conn.close()
	assert total == sum(i * i for i in range(11, N_ROWS)), total

	if HAVE_NUMPY:
		value = numpy_eigh_small()
		assert value == value  # not NaN

	payload = json.dumps({"chunks": [len(c) for c in compressed[:3]]})
	assert json.loads(payload)["chunks"][-1] > 0

	# Exception unwinding while zones are open (half of the calls raise).
	for i in range(6):
		try:
			failing_call(i)
		except ValueError:
			pass

	hold()

	print("HAVE_NUMPY:", HAVE_NUMPY)
