# PyTracy

[![Tests](https://github.com/jakubberkop/pytracy/actions/workflows/tests.yml/badge.svg)](https://github.com/jakubberkop/pytracy/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/pytracy)](https://pypi.org/project/pytracy/)
[![Python](https://img.shields.io/pypi/pyversions/pytracy)](https://pypi.org/project/pytracy/)

**PyTracy** is a Python package that connects your code to the [Tracy profiler](https://github.com/wolfpld/tracy), a real-time, nanosecond-resolution profiling tool originally designed for games and high-performance applications.
With minimal setup, PyTracy lets you capture detailed profiling data from Python and visualize it instantly in the Tracy GUI.

## Features

* **Low overhead** – see [Performance](#performance) for benchmark results.
* **Easy to use** – enable tracing with two lines of code.
* **Multithreading support** – works with multithreaded applications, including free-threaded Python (3.13).
* **Seamless integration** – profiling results show up directly in the Tracy GUI.

Supported platforms: **Windows and Linux** (macOS is not supported).
Supported Python versions: **3.11 – 3.16** (including free-threaded builds and
pre-releases; on Python 3.12+ pytracy uses the low-overhead
[`sys.monitoring`](https://docs.python.org/3/library/sys.monitoring.html) API).

## Installation

Install PyTracy from PyPI:

```bash
pip install pytracy
```

You will also need the Tracy GUI to view profiling data:

* **Windows**: download the prebuilt executable from the [Tracy releases page](https://github.com/wolfpld/tracy/releases/latest).
* **Linux**: build Tracy from source (see Tracy documentation for instructions).

## Usage

1. Import and enable tracing in your Python code:

   ```python
   import pytracy
   pytracy.enable_tracing(True)
   ```

2. Run your Python script as usual.
3. Open the Tracy GUI and click **Connect** to start profiling.

## API reference

```python
import pytracy
```

| Function | Description |
| -------- | ----------- |
| `enable_tracing(enabled: bool)` | Starts or stops tracing. |
| `set_filtering_mode(stdlib: bool, third_party: bool, user: bool)` | Sets which folder categories are ignored; resets any folders set via `set_filtered_out_folders`. By default stdlib and third-party folders are ignored. |
| `get_filtered_out_folders() -> list[str]` | Returns the current ignore list. |
| `set_filtered_out_folders(files: list[str])` | Manually sets which folders are ignored when tracing. |
| `log(message: str)` | Logs a message to the Tracy GUI via `TracyMessage`. |

The package ships type stubs (`py.typed`), so all functions are visible to type checkers.

### Behavioral notes between Python versions

* On Python **< 3.12** pytracy uses the `sys.setprofile` API, on **3.12+** it
  uses `sys.monitoring`. Both report identical zones; the one documented
  difference is that inlined comprehension frames (PEP 709) only produce
  their own zones on Python < 3.12 — newer interpreters no longer create
  those frames at all.
* Importing `pytracy` only initializes default filters; tracing stays off
  until `pytracy.enable_tracing(True)` is called.

## Limitations
* **macOS is not supported** (no wheels are built or published).
* **Multiprocessing is not supported**.
* **[Incompatible with PyTorch Torch.compile](https://buttondown.com/weekly-project-news/archive/weekly-github-report-for-pytorch-july-21-2025-9902/)**. 

### Verification tests

`tests/test_capture.py` verifies real captures end-to-end: it runs scenario scripts under a `tracy-capture-daemon`, exports the traces with `tracy-csvexport` and asserts on recorded zone counts, filtering and thread handling (including stress scenarios with numpy, asyncio and thread pools). Build the Tracy CLI tools from a checkout with `scripts/build_tracy_tools.sh`; the tests skip automatically when the tools are missing.

```bash
python3 -m unittest tests.test_capture -v
```

Set `PYTRACY_OLD_API_PYTHON` to a Python <3.12 interpreter (with a matching pytracy build) to additionally verify that the legacy `sys.setprofile` backend reports exactly the same zones as the new `sys.monitoring` backend:

```bash
PYTRACY_OLD_API_PYTHON=/path/to/python3.11 python3 -m unittest tests.test_capture.CaptureApiEquivalence
```

The same scenarios can be checked for memory errors under valgrind/memcheck (`scripts/run_valgrind.sh [python]`; intentional process-lifetime allocations are suppressed via `scripts/pytracy-valgrind.supp`):

```bash
scripts/run_valgrind.sh          # uses venv313/bin/python by default
```

## Performance

Profiling adds overhead to function calls, since each call/return event must be reported. To measure this, we compare three scenarios:

1. **No profiling** – plain function call/return.
2. **Tracy profiling enabled** – events sent to Tracy.
3. **Empty profiling function** – profiling enabled, but callback does nothing (isolates Python’s profiling API overhead).

Benchmarks are available in `utils/testPerf.py`. Keep in mind that this is a worst case scenario, where we only measure function calls. 

Starting with Python 3.12, the new [`sys.monitoring`](https://docs.python.org/3/library/sys.monitoring.html) API replaces [`sys.setprofile`](https://docs.python.org/3/library/sys.html#sys.setprofile), cutting overhead significantly.

### Benchmark Results (20,000,000 calls)

Reproduce with `python utils/perf_compare.py [iterations] [repeats]`. Methodology: the benchmark thread is pinned to the currently idlest CPU core (sampled from `/proc/stat`), every case runs 3 times and only the fastest run is reported, and the system load average is logged alongside each result. Numbers below were measured with load average < 3 on an otherwise idle machine (Intel i7-10700, best of 3).

| Case                              | Python 3.11 (`sys.setprofile`) | Per Call | Python 3.13 (`sys.monitoring`) | Per Call |
| --------------------------------- | ------------------------------ | -------- | ------------------------------ | -------- |
| No profiling                      | 1.405 s                        | 70 ns    | 1.147 s                        | 57 ns    |
| Empty profiler callback (API cost) | 6.916 s                       | 346 ns   | 5.715 s                        | 286 ns   |
| PyTracy profiling enabled         | 10.584 s                       | 529 ns   | 6.963 s                        | 348 ns   |

On Python 3.12+ the `sys.monitoring` backend makes traced calls ~34% cheaper end-to-end (348 ns vs 529 ns per call); most of the remaining overhead comes from the interpreter's profiling machinery itself (286 ns), with PyTracy adding only ~62 ns per call on top of an empty callback.
