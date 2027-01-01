"""Capture-based verification of pytracy using the Tracy CLI tools.

Each test executes a scenario script in a fresh interpreter under a
tracy-capture-daemon, exports the resulting trace with tracy-csvexport and
asserts on the recorded zone counts / source files.

The Tracy tools are built from a Tracy checkout (see
scripts/build_tracy_tools.sh); tests are skipped when they are missing.
"""

import os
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
class CaptureExternalLibraries(_CaptureTestCase):
	scenario = "sc_external_libs.py"

	def test_c_and_extension_boundaries_record_exactly(self):
		session = self.runScenario()
		session.require_success()
		zones = session.zones()
		have_numpy = "HAVE_NUMPY: True" in session.scenario_stdout

		self.assertEqual(zones["compress_chunk"].counts, 20)
		self.assertEqual(zones["digest_chunk"].counts, 20)
		self.assertEqual(zones["populate_db"].counts, 1)
		self.assertEqual(zones["query_db"].counts, 1)
		self.assertEqual(zones["failing_call"].counts, 6)

		if have_numpy:
			self.assertEqual(zones["numpy_eigh_small"].counts, 1)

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


@REQUIRES_TOOLS
class CaptureZoneBalance(_CaptureTestCase):
	scenario = "sc_zone_balance.py"

	def test_zones_survive_close_throw_cancel_and_reenable(self):
		session = self.runScenario()
		session.require_success()
		zones = session.zones()

		pause_ns = 0.1e9
		for name in ("after_close", "after_throw", "after_break", "after_cancel"):
			self.assertGreaterEqual(zones[name].total_ns, pause_ns, f"{name} was closed too early")

		# Disabling closes the open zones, so the pause is not part of them;
		# re-enabling opens them again.
		self.assertEqual(zones["toggling"].counts, 2)
		self.assertEqual(zones["inside_session"].counts, 1)
		self.assertLess(zones["toggling"].total_ns, 3 * pause_ns)


@REQUIRES_TOOLS
class CaptureFilteringModes(_CaptureTestCase):
	scenario = "sc_filtering_modes.py"

	def test_folder_boundaries_module_names_and_user_flag(self):
		session = self.runScenario()
		session.require_success()
		rows = session.zone_rows()
		names = {row.name: row for row in rows}

		# Filtering "app" must not filter its sibling "app2".
		self.assertNotIn("in_app", names)
		self.assertIn("in_app2", names)
		# Installed packages and the user's own code can be told apart.
		self.assertIn("in_package", names)
		self.assertNotIn("after_ignoring_user", names)
		self.assertEqual(names["filtered_then_traced"].counts, 3)
		self.assertEqual(names["traced_then_filtered"].counts, 3)


OLD_API_PYTHON = os.environ.get("PYTRACY_OLD_API_PYTHON")

EQUIVALENCE_SCENARIOS = [
    # (scenario, {zone name: expected call count})
    ("sc_control_flow.py", {"<module>": 1, "aaa": 10, "bbb": 10}),
    ("sc_zone_balance.py", {"after_close": 1, "after_throw": 1, "inside_session": 1}),
    (
        "sc_external_libs.py",
        {
            "<module>": 1,
            "compress_chunk": 20,
            "digest_chunk": 20,
            "populate_db": 1,
            "query_db": 1,
            "failing_call": 6,
        },
    ),
]


# Since Python 3.12 (PEP 709) list/set/dict comprehensions are inlined into
# their enclosing frame: they no longer produce frames, so the interpreter
# itself never reports call/return events for them. Those zone rows exist
# only on the legacy-API interpreter and are excluded from the comparison;
# everything else - including generator expressions, which stay real frames
# on every version - must match EXACTLY.
PEP709_INLINED_FRAMES = {"<listcomp>", "<setcomp>", "<dictcomp>"}


@unittest.skipUnless(
    OLD_API_PYTHON,
    "Set PYTRACY_OLD_API_PYTHON to a Python <3.12 interpreter (legacy sys.setprofile build of pytracy) to compare both APIs",
)
@REQUIRES_TOOLS
class CaptureApiEquivalence(unittest.TestCase):
	"""The legacy (sys.setprofile) and the new (sys.monitoring) API must
	report EXACTLY the same profiling results - identical zones with
	identical names, source files, lines and call counts."""

	def _zone_rows(self, scenario: str, python_bin: str | None):
		with CaptureSession(scenario, python_bin=python_bin) as session:
			pass
		session.require_success()
		return session.zone_rows()

	def test_old_and_new_api_report_identical_zones(self):
		for scenario, expected_counts in EQUIVALENCE_SCENARIOS:
			with self.subTest(scenario=scenario):
				old_rows = self._zone_rows(scenario, OLD_API_PYTHON)
				new_rows = self._zone_rows(scenario, None)  # current interpreter -> sys.monitoring

				# numpy may be installed for only one of the two interpreters.
				numpy_in_both = all(
					any(zone.name.startswith("numpy_") for zone in rows) for rows in (old_rows, new_rows)
				)
				if not numpy_in_both:
					old_rows, new_rows = (
						[zone for zone in rows if not zone.name.startswith("numpy_")]
						for rows in (old_rows, new_rows)
					)

				old_identity = sorted(
					zone.identity() for zone in old_rows if zone.name not in PEP709_INLINED_FRAMES
				)
				new_identity = sorted(
					zone.identity() for zone in new_rows if zone.name not in PEP709_INLINED_FRAMES
				)

				self.assertEqual(
					old_identity,
					new_identity,
					f"Legacy and monitoring APIs disagree on {scenario}",
				)

				by_name = {zone.name: zone.counts for zone in new_rows}

				for name, count in expected_counts.items():
					self.assertIn(name, by_name, f"Missing zone {name} in {scenario}")
					self.assertEqual(by_name[name], count, f"Wrong count for {name} in {scenario}")

	def test_comprehension_frames_follow_interpreter_semantics(self):
		rows = self._zone_rows("sc_external_libs.py", OLD_API_PYTHON)
		names = {zone.name for zone in rows}
		self.assertTrue(
			names & PEP709_INLINED_FRAMES,
			"Legacy interpreter (<3.12) must still record comprehension frames",
		)


if __name__ == "__main__":
	unittest.main()
