"""Verifies that the default filtering (stdlib + third-party) is applied.

Every recorded zone must originate from the user's own code (this scenario
directory) - nothing from site-packages or the stdlib may leak through.
"""

import time
from pathlib import Path

import pytracy

# Default filtering mode (stdlib + third-party excluded).
pytracy.enable_tracing(True)


def mine():
	pass


if __name__ == "__main__":
	for _ in range(7):
		mine()

	time.sleep(1.5)

	# Sanity print used by the test to locate this scenario's sources.
	print("SCENARIO_DIR:", Path(__file__).resolve().parent)
