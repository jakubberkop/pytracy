"""Shared helpers for capture scenarios."""

import os
import time

# How long to stay connected so the Tracy client flushes its queues. The
# valgrind runner raises this, since everything runs orders of magnitude
# slower under memcheck.
FLUSH_SLEEP_S = float(os.environ.get("PYTRACY_FLUSH_SLEEP", "3.0"))


def hold():
	time.sleep(FLUSH_SLEEP_S)
