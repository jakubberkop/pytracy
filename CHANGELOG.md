# Changelog

## 1.0.0

First stable release.

Requires the Tracy 0.15.1 profiler.

### Changed since 0.0.2 that may affect you
- Tracy upgraded to **0.15.1** and pybind11 to **3.1.0**.
- "Third party" now means `site-packages` / `dist-packages`. Other `sys.path`
  entries (editable installs, `PYTHONPATH` source folders) are traced as your
  own code.
- Filter folders match whole path components: ignoring `app` no longer ignores
  `app2`.
- `set_filtering_mode(user=True)` now works; it used to be ignored.
- macOS can be built from source and is tested. A macOS build announces itself
  only to a Tracy viewer on the same machine.
- The `robin_hood` dependency (archived upstream) was replaced by the standard
  library.
- Filtered code no longer gets inactive zones, and on Python 3.12+ the
  interpreter stops reporting it altogether.
- Tracy and pybind11 are git submodules in `3rdparty/`.

### Fixed before release
- Zones became unbalanced after `generator.close()`, `generator.throw()`,
  leaving a loop over a generator early, or cancelling an asyncio task on
  Python 3.12+.
- Python 3.11 aborted at exit when daemon threads were running.
- Disabling tracing left zones open, and re-enabling closed the wrong ones.
- Enabling tracing while another profiler such as `cProfile` was active later
  removed that profiler's hooks.
- Functions already running when tracing started were recorded under the wrong
  module name.
- Enabling tracing very deep in the stack crashed.
- The extension could not be imported on musl-based Linux such as Alpine.

### Added
- **`sys.monitoring` backend** on Python 3.12+ (legacy `sys.setprofile`
  backend remains for 3.11). Traced calls are ~34% cheaper end-to-end;
  pytracy itself adds only ~62 ns per call on top of the interpreter's
  profiling machinery.
- Support for Python **3.14 and 3.15** (3.16 pre-releases best-effort), including
  free-threaded builds (`sys.monitoring` backend; extension built with
  `Py_GIL_DISABLED` awareness).
- End-to-end capture verification suite (`tests/test_capture.py`): scenario
  scripts run under a real `tracy-capture-daemon`, traces exported via
  `tracy-csvexport`, with exact assertions on zone names/files/lines/counts —
  including stress scenarios for numpy/sqlite C-extension boundaries,
  asyncio/generators, exception unwinding inside open zones and heavy thread
  churn with recycled thread IDs.
- Old-vs-new API equivalence tests: with `PYTRACY_OLD_API_PYTHON` pointing at
  a <3.12 build, both backends must report byte-identical zones. The only
  sanctioned difference is comprehension frames, which Python 3.12+ itself no
  longer creates (PEP 709).
- `scripts/run_valgrind.sh`: all scenarios verified clean under
  valgrind/memcheck for both backends.
- `scripts/perf_compare.py`: load-aware benchmark harness (pins to the idlest
  CPU core sampled from `/proc/stat`, reports best-of-N, logs load average).
- GitHub Actions test workflow running the capture suite on Linux **and**
  Windows across the supported interpreter matrix, including the API
  equivalence gate.
- Tracy client sources vendored into sdists: `pip install <sdist>.tar.gz`
  no longer requires git or network access at build time.

### Fixed
- Crash when OS thread IDs are recycled while profiling is enabled:
  per-thread data is now tracked via a thread-local pointer whose lifetime
  is exactly the OS thread's lifetime (previously a global id-keyed map could
  alias a dead thread's stack).
- Filtering poisoning: filtered-out state can no longer leak between code
  objects after filtering changes mid-run.
- `sys.monitoring` captures truncated under CPU load (flush window is now
  load-aware); capture daemon never leaks on harness failures.
- Tracy is built with an explicit `-DTRACY_ENABLE=ON` (since Tracy 0.13 it
  defaults to OFF, which produced a no-op client library and import errors).

### Changed / Packaging
- Version single-sourced in `pyproject.toml`; this release is marked **1.0.0**.
- macOS wheels are no longer built or published; macOS is built from source.
- PEP 639 license expression (`license = "MIT"`) replaces the deprecated
  license classifier.
- setup.py builds the Tracy submodule out of source; it no longer clones
  anything during the build.

### Known limitations
- Multiprocessing is not supported.
- Incompatible with PyTorch `torch.compile`.
