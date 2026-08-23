"""Capture-based verification of pytracy using the Tracy CLI tools.

Each test executes a scenario script in a fresh interpreter under a
tracy-capture-daemon, exports the resulting trace with tracy-csvexport and
asserts on the recorded zone counts / source files.

The Tracy tools are built from a Tracy checkout (see
scripts/build_tracy_tools.sh); tests are skipped when they are missing.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from capture_harness import CaptureSession, SCENARIO_DIR, tools_available

REQUIRES_TOOLS = unittest.skipUnless(tools_available(), "Tracy CLI tools not built (scripts/build_tracy_tools.sh)")


@REQUIRES_TOOLS
class _CaptureTestCase(unittest.TestCase):
	"""Runs one scenario per test to completion, exposing self.session."""

	scenario: str | None = None

	def runScenario(self) -> CaptureSession:
		assert self.scenario is not None
		with CaptureSession(self.scenario) as session:
			pass
		self.session = session
		return session


@REQUIRES_TOOLS
class CaptureControlFlow(_CaptureTestCase):
	scenario = "sc_control_flow.py"

	def test_zone_counts_and_sources(self):
		session = self.runScenario()
		session.require_success()
		zones = session.zones()

		self.assertEqual(zones["aaa"].counts, 10)
		self.assertEqual(zones["bbb"].counts, 10)
		for name in ("aaa", "bbb"):
			self.assertTrue(
				zones[name].src_file.endswith("sc_control_flow.py"),
				f"{name} recorded from unexpected file: {zones[name].src_file}",
			)


@REQUIRES_TOOLS
class CaptureStrayReturn(_CaptureTestCase):
	scenario = "sc_stray_return.py"

	def test_enable_mid_execution_is_safe(self):
		session = self.runScenario()
		session.require_success()
		zones = session.zones()

		# Only calls made after enable_tracing(True) may be recorded.
		self.assertEqual(zones["work"].counts, 2)
		self.assertEqual(zones["helper"].counts, 10)


@REQUIRES_TOOLS
class CaptureThreadChurn(_CaptureTestCase):
	scenario = "sc_thread_churn.py"

	def test_recycled_thread_ids_keep_exact_counts(self):
		# Keep the expectations here as literals so importing the scenario
		# (which enables tracing) into THIS process is not necessary.
		n_threads = 64
		iters = 50

		session = self.runScenario()
		session.require_success()
		zones = session.zones()

		self.assertEqual(zones["worker"].counts, n_threads)
		self.assertEqual(zones["test_function"].counts, n_threads * iters)


@REQUIRES_TOOLS
class CaptureFilteringDefault(_CaptureTestCase):
	scenario = "sc_filtering_default.py"

	def test_default_filters_exclude_stdlib_and_third_party(self):
		session = self.runScenario()
		session.require_success()
		zones = session.zones()

		self.assertGreater(len(zones), 0)
		for zone in zones.values():
			self.assertFalse(
				"site-packages" in zone.src_file or "/lib/python3" in zone.src_file,
				f"Zone {zone.name} leaked through filtering: {zone.src_file}",
			)
		self.assertEqual(zones["mine"].counts, 7)

	def test_user_code_is_recorded_with_default_filters(self):
		# Regression: prepending to sys.path used to push the script's own
		# directory (and '' entries) into the third-party filter list,
		# silently disabling ALL user-code zones.
		session = self.runScenario()
		session.require_success()
		zones = session.zones()

		self.assertIn("mine", zones)


@REQUIRES_TOOLS
class CaptureComplexFrameworks(_CaptureTestCase):
	scenario = "sc_complex_frameworks.py"

	def test_numpy_asyncio_sqlite_and_mode_switching(self):
		session = self.runScenario()
		session.require_success()
		zones = session.zones()
		have_numpy = "HAVE_NUMPY: True" in session.scenario_stdout

		# Phase 1 (enabled): 16 executor tasks + phase 3 (re-enabled): 11 more.
		# Phase 2 ran with tracing disabled and must NOT be recorded at all.
		self.assertEqual(zones["task_body"].counts, 16 + 11)
		self.assertEqual(zones["db_step"].counts, 6)

		if have_numpy:
			self.assertEqual(zones["numpy_kernel"].counts, 3)

		for zone in zones.values():
			self.assertFalse(
				"site-packages" in zone.src_file or "/lib/python3" in zone.src_file,
				f"Third-party/stdlib zone leaked: {zone.name} @ {zone.src_file}",
			)


@REQUIRES_TOOLS
class CaptureGeneratorsAsync(_CaptureTestCase):
	scenario = "sc_generators_async.py"

	def test_suspend_resume_balancing(self):
		session = self.runScenario()
		session.require_success()
		zones = session.zones()

		self.assertEqual(zones["step_gen"].counts, 12)
		self.assertEqual(zones["coro_step"].counts, 8)
		# PY_START fires once per coroutine; PY_RESUME once per suspension -
		# both push a zone named coro_worker, so expect start+resume counts.
		self.assertGreaterEqual(zones["coro_worker"].counts, 8)


if __name__ == "__main__":
	unittest.main()
