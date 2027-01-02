"""Behaviour that can be checked without a capture daemon.

Every case runs in its own interpreter: tracing is process-wide and several of
these used to crash or abort the process.
"""

import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def run_python(code: str, *, expect_success: bool = True) -> subprocess.CompletedProcess:
	env = dict(os.environ)
	env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(REPO_ROOT / "extra"), env.get("PYTHONPATH")]))
	result = subprocess.run(
		[sys.executable, "-c", "import pytracy\n" + textwrap.dedent(code)],
		capture_output=True, text=True, timeout=120, env=env,
	)
	if expect_success and result.returncode != 0:
		raise AssertionError(f"exit code {result.returncode}\n{result.stdout}\n{result.stderr}")
	return result


class Lifecycle(unittest.TestCase):

	def test_enable_and_disable_are_idempotent(self):
		run_python("""
			for _ in range(3):
				pytracy.enable_tracing(True)
				pytracy.enable_tracing(True)
				pytracy.enable_tracing(False)
				pytracy.enable_tracing(False)
		""")

	def test_exit_with_running_daemon_threads(self):
		for disable in ("False", "True"):
			run_python(f"""
				import threading, time
				def spin():
					while True:
						(lambda: None)()
				pytracy.enable_tracing(True)
				for _ in range(4):
					threading.Thread(target=spin, daemon=True).start()
				time.sleep(0.2)
				if {disable}:
					pytracy.enable_tracing(False)
			""")

	def test_enable_deep_in_the_stack(self):
		run_python("""
			import sys
			sys.setrecursionlimit(300_000)
			def down(n):
				if n:
					return down(n - 1)
				pytracy.enable_tracing(True)
				(lambda: None)()
			down(100_000)
			pytracy.enable_tracing(False)
		""")

	def test_concurrent_enable_and_disable(self):
		run_python("""
			import threading
			def toggle():
				for i in range(300):
					pytracy.enable_tracing(i % 2 == 0)
			threads = [threading.Thread(target=toggle) for _ in range(4)]
			for t in threads: t.start()
			for t in threads: t.join()
			pytracy.enable_tracing(False)
		""")

	@unittest.skipIf(sys.version_info < (3, 12), "sys.monitoring only")
	def test_other_profiler_is_left_alone(self):
		run_python("""
			import sys
			monitoring = sys.monitoring
			monitoring.use_tool_id(monitoring.PROFILER_ID, "someone-else")
			for _ in range(2):
				try:
					pytracy.enable_tracing(True)
				except RuntimeError as e:
					assert "someone-else" in str(e), e
				else:
					raise AssertionError("enable_tracing did not raise")
			pytracy.enable_tracing(False)
			assert monitoring.get_tool(monitoring.PROFILER_ID) == "someone-else"
		""")

	def test_filtered_functions_are_visible_to_the_next_profiler(self):
		run_python("""
			import cProfile, pstats
			def filtered():
				pass
			pytracy.set_filtered_out_folders(["<string>"])
			pytracy.enable_tracing(True)
			filtered()
			pytracy.enable_tracing(False)
			with cProfile.Profile() as profile:
				filtered()
			names = [name for _, _, name in pstats.Stats(profile).stats]
			assert "filtered" in names, names
		""")

	def test_long_log_message(self):
		run_python("""
			pytracy.log("x" * 200_000)
			pytracy.log("\\u0105" * 40_000)
		""")


class Filtering(unittest.TestCase):

	def test_default_and_category_folders(self):
		run_python("""
			import os, sys
			sys.path.append(os.path.join(os.sep, "somewhere", "site-packages"))
			sys.path.append(os.path.join(os.sep, "somewhere", "my-sources"))
			stdlib = os.path.dirname(os.__file__)
			folders = pytracy.get_filtered_out_folders()
			assert stdlib in folders, folders
			assert sys.path[-2] in folders, folders
			assert sys.path[-1] not in folders, folders

			pytracy.set_filtering_mode(False, False, False)
			assert pytracy.get_filtered_out_folders() == []
		""")

	def test_manual_folders(self):
		run_python("""
			pytracy.set_filtered_out_folders(["a", "b"])
			assert len(pytracy.get_filtered_out_folders()) == 2
			try:
				pytracy.set_filtered_out_folders([1])
			except ValueError:
				pass
			else:
				raise AssertionError("non-strings must be rejected")
		""")


if __name__ == "__main__":
	unittest.main()
