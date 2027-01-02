"""
Python Tracy integration https://github.com/wolfpld/tracy.

Records every Python function call as a Tracy zone.

Importing this module starts the Tracy client (which listens for the Tracy
profiler on the network), but calls are only recorded between
enable_tracing(True) and enable_tracing(False). On Python 3.12+ pytracy uses
sys.monitoring and traces all threads. On 3.11 it uses sys.setprofile and
traces the calling thread and threads started afterwards.
"""
from typing import List

def enable_tracing(enabled: bool) -> None:
	"""
	Starts or stops tracing.

	:param enabled: Whether to enable or disable tracing.
	:raises RuntimeError: on Python 3.12+, if another tool (such as cProfile)
		already holds the sys.monitoring profiler slot.
	"""

def set_filtering_mode(stdlib: bool, third_party: bool, user: bool) -> None:
	"""
	Sets which categories of code are NOT traced.
	Replaces folders set with set_filtered_out_folders.

	:param stdlib: Ignore the standard library.
	:param third_party: Ignore installed packages (site-packages, dist-packages).
	:param user: Ignore everything else.

	The default is stdlib=True, third_party=True, user=False.
	"""

def get_filtered_out_folders() -> List[str]:
	"""
	Returns the folders that are currently ignored when tracing.
	"""

def set_filtered_out_folders(files: List[str]) -> None:
	"""
	Ignores exactly the code inside these folders (or these files), replacing
	the categories set with set_filtering_mode. An empty list traces
	everything.
	"""

def log(message: str) -> None:
	"""
	Shows a message in the Tracy profiler. Messages longer than 65534 bytes
	are truncated.
	"""
