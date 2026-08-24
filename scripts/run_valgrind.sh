#!/bin/bash
# Runs the tracing scenarios under valgrind/memcheck to catch memory errors
# (invalid reads/writes, uninitialized values, bad frees) in pytracy.
#
# Usage: scripts/run_valgrind.sh [python_bin]
#
# The extension is expected to be importable from extra/ (built for the
# interpreter passed in, or auto-detected from extra/*.so).
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${1:-$REPO_ROOT/venv313/bin/python}"

# Memcheck slows everything down by orders of magnitude; give the Tracy
# client worker plenty of time to flush before process exit.
export PYTRACY_FLUSH_SLEEP=10
export PYTHONPATH="$REPO_ROOT/extra"

VALGRIND_FLAGS=(
	--tool=memcheck
	--leak-check=full
	--show-leak-kinds=definite
	# Actual memory ERRORS (invalid read/write/free, uninitialized branches)
	# fail the run via exit code. Leak kinds are reported but never fail:
	# pytracy intentionally leaks ProcessedFunctionData / ThreadData /
	# PyTracyState singletons for process lifetime, and CPython itself
	# reports many benign "possibly lost" blocks at shutdown (see
	# scripts/pytracy-valgrind.supp for suppressed known allocations).
	--error-exitcode=97
	--errors-for-leak-kinds=none
	--suppressions="$REPO_ROOT/scripts/pytracy-valgrind.supp"
	--track-origins=yes
	-s
	--num-callers=24
)

SCENARIOS=(
	sc_control_flow.py
	sc_stray_return.py
	sc_generators_async.py
	sc_filtering_default.py
	sc_external_libs.py
	sc_thread_churn.py
)

overall=0
for scenario in "${SCENARIOS[@]}"; do
	echo "=== valgrind: $scenario ==="
	if valgrind "${VALGRIND_FLAGS[@]}" "$PYTHON_BIN" "$REPO_ROOT/tests/scenarios/$scenario" > "/tmp/valgrind_$scenario.log" 2>&1; then
		status="clean"
	else
		rc=$?
		if [ "$rc" -eq 97 ]; then
			status="MEMORY ERRORS (see /tmp/valgrind_$scenario.log)"
			overall=1
		else
			status="scenario failed with rc=$rc"
			overall=1
		fi
	fi
	errors=$(grep -c "ERROR SUMMARY: [0-9]* errors" "/tmp/valgrind_$scenario.log" | sed -E 's/.*ERROR SUMMARY: ([0-9]+).*/\1/')
	echo "    -> $status"
	grep "ERROR SUMMARY" "/tmp/valgrind_$scenario.log" || true
done

exit "$overall"
