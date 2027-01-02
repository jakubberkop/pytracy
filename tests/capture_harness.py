"""Harness that verifies pytracy captures using the Tracy CLI tools.

A capture daemon (`tracy-capture-daemon`, shipped with Tracy >= 0.14) is
started on a free port, a scenario script is executed in a fresh Python
process with tracing enabled, and the resulting trace file is exported with
`tracy-csvexport` so tests can assert on recorded zone counts and source
files.

Tool locations can be overridden with:
    TRACY_CAPTURE_BIN    (default: build/tools/capture/tracy-capture-daemon)
    TRACY_CSVEXPORT_BIN  (default: build/tools/csvexport/tracy-csvexport)

Build them from a Tracy checkout with (see scripts/build_tracy_tools.sh):
    cmake -S 3rdparty/tracy/capture   -B build/tools/capture   -DCMAKE_BUILD_TYPE=Release && cmake --build build/tools/capture
    cmake -S 3rdparty/tracy/csvexport -B build/tools/csvexport -DCMAKE_BUILD_TYPE=Release && cmake --build build/tools/csvexport
"""

import os
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCENARIO_DIR = Path(__file__).resolve().parent / "scenarios"

def _tool_path(env_var: str, default: Path) -> Path:
	"""Tool path from env override or default location, tolerating the
	Windows ``.exe`` suffix."""
	path = Path(os.environ.get(env_var, default))
	if not path.exists() and path.suffix == "" and path.with_suffix(".exe").exists():
		return path.with_suffix(".exe")
	return path


CAPTURE_BIN = _tool_path("TRACY_CAPTURE_BIN", REPO_ROOT / "build/tools/capture/tracy-capture-daemon")
CSVEXPORT_BIN = _tool_path("TRACY_CSVEXPORT_BIN", REPO_ROOT / "build/tools/csvexport/tracy-csvexport")

# How long the harness waits for the daemon to persist a trace after the
# client disconnects, and how long scenarios stay alive to let the Tracy
# client flush its queues. Generous values: under CPU load the worker
# thread can lag, which would truncate late zones from the trace.
TRACE_TIMEOUT_S = 30
FLUSH_SLEEP_S = 3.0


@dataclass
class Zone:
    name: str
    src_file: str
    src_line: int
    total_ns: int
    total_perc: float
    counts: int
    mean_ns: int
    min_ns: int
    max_ns: int
    std_ns: int

    def identity(self) -> tuple:
        """Version-stable part of a zone: what both profiler APIs must
        report identically (timings are expected to differ)."""
        return (self.name, self.src_file, self.src_line, self.counts)


def tools_available() -> bool:
    return CAPTURE_BIN.exists() and CSVEXPORT_BIN.exists()


# Tracy clients discover capture instances by broadcasting on this fixed
# UDP port - the daemon must listen there, a custom -p would never be found.
TRACY_DISCOVERY_PORT = 8086


def _port_available(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


class CaptureSession:
    """Runs one scenario under a fresh capture daemon."""

    def __init__(self, scenario: str, python_bin: str | None = None):
        self.scenario_path = SCENARIO_DIR / scenario
        if not self.scenario_path.exists():
            raise FileNotFoundError(f"Scenario not found: {self.scenario_path}")
        self.python_bin = python_bin or _python_bin()
        self.port = TRACY_DISCOVERY_PORT
        self.output_dir = REPO_ROOT / "build" / "test_captures" / f"{self.scenario_path.stem}_{os.getpid()}_{int(time.time())}"
        self.scenario_stdout = ""
        self.scenario_stderr = ""
        self.scenario_exit_code: int | None = None
        self.trace_file: Path | None = None

    def __enter__(self) -> "CaptureSession":
        import shutil

        if not _port_available(self.port):
            raise RuntimeError(
                f"UDP port {self.port} is already in use - another Tracy "
                "capture instance (or stray daemon) is running."
            )

        shutil.rmtree(self.output_dir, ignore_errors=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self.daemon_log = None
        daemon_stdout = subprocess.PIPE
        if os.environ.get("PYTRACY_HARNESS_DEBUG"):
            self.daemon_log = open(self.output_dir / "daemon.log", "w")
            daemon_stdout = self.daemon_log

        self.daemon = subprocess.Popen(
            [str(CAPTURE_BIN), "-o", str(self.output_dir), "-p", str(self.port)],
            stdout=daemon_stdout,
            stderr=subprocess.STDOUT,
            text=True,
        )
        # Give the daemon a moment to bind its UDP port.
        time.sleep(1.0)

        env = dict(os.environ)
        # Build PYTHONPATH without empty segments: a trailing/os.pathsep-only
        # entry puts '' (= cwd) into sys.path, which must never leak into the
        # profiler's third-party filters.
        pythonpath = [str(REPO_ROOT / "extra")]
        if env.get("PYTHONPATH", "").strip():
            pythonpath.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(pythonpath)

        try:
            self.scenario_process = subprocess.Popen(
                [self.python_bin, str(self.scenario_path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                cwd=str(REPO_ROOT),
            )
        except BaseException:
            # Never leak an already-running daemon when the scenario cannot
            # even be started (missing interpreter etc.) - it would hold UDP
            # 8086 and break every subsequent session.
            self.daemon.terminate()
            self.daemon.wait(timeout=10)
            raise
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            stdout, stderr = self.scenario_process.communicate(timeout=120)
            self.scenario_stdout = stdout
            self.scenario_stderr = stderr
            self.scenario_exit_code = self.scenario_process.wait()

            if exc_type is None:
                # Only wait for/persist the trace when the body succeeded.
                self.trace_file = self._wait_for_trace()
        finally:
            # Always tear the daemon down, even if waiting for the trace
            # failed - otherwise stray daemons hold UDP 8086 forever.
            self.daemon.terminate()
            try:
                self.daemon.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.daemon.kill()
            if self.daemon.stdout:
                self.daemon.stdout.close()
        return False

    def _wait_for_trace(self) -> Path:
        deadline = time.time() + TRACE_TIMEOUT_S
        while time.time() < deadline:
            traces = list(self.output_dir.glob("*.tracy"))
            if traces:
                # Give csvexport a stable file (daemon finishes writing right
                # after the client disconnects).
                time.sleep(0.5)
                return traces[0]
            if self.daemon.poll() is not None:
                break
            time.sleep(0.2)
        raise TimeoutError(
            f"No trace produced for {self.scenario_path.name} within {TRACE_TIMEOUT_S}s. "
            f"Daemon output dir: {self.output_dir}"
        )

    def require_success(self):
        if self.scenario_exit_code != 0:
            raise AssertionError(
                f"Scenario {self.scenario_path.name} failed with exit code {self.scenario_exit_code}\n"
                f"stdout:\n{self.scenario_stdout}\nstderr:\n{self.scenario_stderr}"
            )

    def zone_rows(self) -> list[Zone]:
        """All exported rows - csvexport keys zones by (name, source line),
        so the same display name can appear multiple times (e.g. several
        distinct ``<genexpr>`` instances)."""
        out = subprocess.run(
            [str(CSVEXPORT_BIN), str(self.trace_file)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ).stdout.decode("utf-8")

        rows: list[Zone] = []
        lines = out.splitlines()
        for line in lines[1:]:
            if not line.strip():
                continue
            fields = line.split(",")
            rows.append(
                Zone(
                    name=fields[0],
                    src_file=fields[1],
                    src_line=int(fields[2]),
                    total_ns=int(fields[3]),
                    total_perc=float(fields[4]),
                    counts=int(fields[5]),
                    mean_ns=int(fields[6]),
                    min_ns=int(fields[7]),
                    max_ns=int(fields[8]),
                    std_ns=float(fields[9]),
                )
            )
        return rows

    def zones(self) -> dict[str, Zone]:
        """Convenience view keyed by zone name (last row wins for
        duplicated display names; prefer zone_rows() for precision)."""
        return {zone.name: zone for zone in self.zone_rows()}


def _python_bin() -> str:
    # Default to the interpreter running the tests: it is the one expected
    # to have pytracy installed/importable from extra/.
    return os.environ.get("PYTRACY_TEST_PYTHON", sys.executable)
