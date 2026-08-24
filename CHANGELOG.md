# Changelog

## 1.0.0

First stable release.

### Added
- **`sys.monitoring` backend** on Python 3.12+ (legacy `sys.setprofile`
  backend remains for 3.11). Traced calls are ~34% cheaper end-to-end;
  pytracy itself adds only ~62 ns per call on top of the interpreter's
  profiling machinery.
- Support for Python **3.14, 3.15 and 3.16 pre-releases**, including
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
  valgrind/memcheck for both backends (intentional process-lifetime
  allocations documented and suppressed in `scripts/pytracy-valgrind.supp`).
- `utils/perf_compare.py`: load-aware benchmark harness (pins to the idlest
  CPU core sampled from `/proc/stat`, reports best-of-N, logs load average).
- GitHub Actions test workflow running the capture suite on Linux **and**
  Windows across the supported interpreter matrix, including the API
  equivalence gate.
- Tracy client sources vendored into sdists: `pip install <sdist>.tar.gz`
  no longer requires git or network access at build time
  (`scripts/vendor_tracy.sh` fetches the same sources into a git checkout).

### Fixed
- Crash when OS thread IDs are recycled while profiling is enabled:
  per-thread data is now tracked via a thread-local pointer whose lifetime
  is exactly the OS thread's lifetime (previously a global id-keyed map could
  alias a dead thread's stack).
- Filtering poisoning: filtered-out state can no longer leak between code
  objects after filtering changes mid-run.
- `sys.monitoring` captures truncated under CPU load (flush window is now
  load-aware); capture daemon never leaks on harness failures.
- Tracy upgraded to v0.14.1 and built with an explicit `-DTRACY_ENABLE=ON`
  (since Tracy 0.13/0.14 it defaults to OFF, which produced a no-op client
  library and import errors).

### Changed / Packaging
- Version single-sourced in `pyproject.toml`; this release is marked **1.0.0**.
- macOS wheels are no longer built or published (macOS was never tested);
  classifiers now honestly declare Windows + Linux only.
- PEP 639 license expression (`license = "MIT"`) replaces the deprecated
  license classifier.
- setup.py clones Tracy shallowly at the pinned tag, prefers a vendored
  checkout, and builds Tracy out-of-source.

### Known limitations
- Multiprocessing is not supported.
- Incompatible with PyTorch `torch.compile`.
