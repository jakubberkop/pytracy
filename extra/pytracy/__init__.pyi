"""
Python Tracy integration https://github.com/wolfpld/tracy.
This module provides a way to trace function calls in Python code.
It can be used get a time profile of the code, or to debug the flow of the code.

Importing this module only initializes the default filtered-out folders;
tracing itself stays off until enable_tracing(True) is called. On Python
3.12+ pytracy uses the sys.monitoring API, on 3.11 it falls back to
sys.setprofile.

"""
from typing import List

def enable_tracing(enabled: bool) -> None:
	"""
	Starts or stops tracing.

	:param enabled: Whether to enable or disable tracing.
	"""

def set_filtering_mode(stdlib: bool, third_party: bool, user: bool) -> None:
	"""
	Sets which folders should be ignored when tracing.
	Resets previously set_filtered_out_folders.

	:param stdlib: Whether to ignore standard library folders.
	:param third_party: Whether to ignore third party folders.
	:param user: Whether to ignore user folders.

	By default, stdlib and third_party folders are ignored.
	"""

def get_filtered_out_folders() -> List[str]:
	"""
	Get current list of folders that are ignored when tracing.
	"""

def set_filtered_out_folders(files: List[str]) -> None:
	"""
	Manually sets which folders should be ignored when tracing.
	"""

def log(message: str) -> None:
	"""
	Log a message using TracyMessage api.
	"""
