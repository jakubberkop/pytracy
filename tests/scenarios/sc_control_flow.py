
from _flush import WORK, hold

import pytracy

pytracy.enable_tracing(True)

def aaa(i):
	bbb(i)

def bbb(i):
	sum(WORK)
	pass

if __name__ == "__main__":
	for i in range(10):
		aaa(i)

	# Stay connected briefly so the Tracy client flushes all queues.
	hold()
