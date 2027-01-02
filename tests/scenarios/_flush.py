"""Shared helpers for capture scenarios."""

import os
import time

# How long to stay connected so the Tracy client flushes its queues. The
# valgrind runner raises this, since everything runs orders of magnitude
# slower under memcheck.
FLUSH_SLEEP_S = float(os.environ.get("PYTRACY_FLUSH_SLEEP", "3.0"))


# Tracy leaves zones of zero duration out of its statistics, and ARM timers are
# too coarse to measure an empty function. Functions whose calls the tests count
# therefore do a little work in C: sum(WORK).
WORK = range(200)


def hold():
	time.sleep(FLUSH_SLEEP_S)
