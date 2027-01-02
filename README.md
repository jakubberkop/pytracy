# PyTracy

[![Tests](https://github.com/jakubberkop/pytracy/actions/workflows/tests.yml/badge.svg)](https://github.com/jakubberkop/pytracy/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/pytracy)](https://pypi.org/project/pytracy/)
[![Python](https://img.shields.io/pypi/pyversions/pytracy)](https://pypi.org/project/pytracy/)

**PyTracy** is a Python package that connects your code to the [Tracy profiler](https://github.com/wolfpld/tracy), a real-time, nanosecond-resolution profiling tool originally designed for games and high-performance applications.
With minimal setup, PyTracy lets you capture detailed profiling data from Python and visualize it instantly in the Tracy GUI.

## Features

* **Low overhead** – see [Performance](#performance) for benchmark results.
* **Easy to use** – enable tracing with two lines of code.
* **Multithreading support** – works with multithreaded applications, including free-threaded Python.
* **Seamless integration** – profiling results show up directly in the Tracy GUI.

Supported platforms: **Windows, Linux and macOS** (macOS is built from source).
Supported Python versions: **3.11 – 3.15**, including free-threaded builds
(3.16 pre-releases are tested on a best-effort basis). On Python 3.12+ pytracy
uses the low-overhead
[`sys.monitoring`](https://docs.python.org/3/library/sys.monitoring.html) API.

Wheels are published for x86-64 Windows and Linux. Free-threaded 3.13 has no
wheel and is built from the source distribution.

There are no macOS wheels, so installing there needs CMake and a C++20
compiler. A macOS build announces itself only to a Tracy viewer on the same
machine; to view from another one, connect to the Mac's address in the viewer.

## Installation

Install PyTracy from PyPI:

```bash
pip install pytracy
```

Building from the source distribution needs a C++20 compiler; CMake is
installed automatically.

You will also need the **Tracy 0.15.1** profiler to view the data. Tracy only
connects to clients built from a matching version.

* **Windows**: download the prebuilt executable from the [Tracy releases page](https://github.com/wolfpld/tracy/releases/latest).
* **Linux**: build Tracy from source (see Tracy documentation for instructions).

### From a git checkout

Tracy and pybind11 are submodules in `3rdparty/`:

```bash
git clone --recurse-submodules https://github.com/jakubberkop/pytracy
pip install ./pytracy
```

## Usage

1. Import and enable tracing in your Python code:

   ```python
   import pytracy
   pytracy.enable_tracing(True)
   ```

2. Run your Python script as usual.
3. Open the Tracy GUI and click **Connect** to start profiling.

The script must still be running when the profiler connects. Set the
`TRACY_NO_EXIT=1` environment variable to make a short script wait until its
data has been received.

## Security and memory

These come from the Tracy client, and apply as soon as `pytracy` is imported:

* It listens on **all network interfaces** (TCP port 8086) and announces itself
  on the local network. Whoever connects gets the profile, which can include
  source code. Do not import pytracy in production or on an untrusted network.
  To build a localhost-only copy:

  ```bash
  PYTRACY_CMAKE_ARGS="-DTRACY_ONLY_LOCALHOST=ON" pip install --no-binary pytracy pytracy
  ```
* Events are **buffered in memory until a profiler connects**, so memory grows
  for as long as tracing is enabled with nobody connected.

If the profiler does not see your program, check that the firewall allows UDP
broadcast on port 8086, or connect to `127.0.0.1` by address.

## API reference

```python
import pytracy
```

| Function | Description |
| -------- | ----------- |
| `enable_tracing(enabled: bool)` | Starts or stops tracing. |
| `set_filtering_mode(stdlib: bool, third_party: bool, user: bool)` | Sets which categories of code are ignored: the standard library, installed packages (`site-packages`/`dist-packages`), and everything else. Default: `True, True, False`. Replaces folders set via `set_filtered_out_folders`. |
| `get_filtered_out_folders() -> list[str]` | Returns the current ignore list. |
| `set_filtered_out_folders(files: list[str])` | Ignores exactly these folders, replacing the categories above. |
| `log(message: str)` | Logs a message to the Tracy GUI via `TracyMessage`. |

The package ships type stubs (`py.typed`), so all functions are visible to type checkers.

### Behavioral notes between Python versions

* On Python **< 3.12** pytracy uses the `sys.setprofile` API, on **3.12+** it
  uses `sys.monitoring`. Both report identical zones; the one documented
  difference is that inlined comprehension frames (PEP 709) only produce
  their own zones on Python < 3.12 — newer interpreters no longer create
  those frames at all.
* On Python **3.11** tracing covers the calling thread and threads started
  afterwards. On 3.12+ it covers every thread.
* Importing `pytracy` does not record anything until
  `pytracy.enable_tracing(True)` is called.
* Filtered code is not traced at all. On 3.12+ the interpreter stops calling
  pytracy for it, so it costs next to nothing.
* Changing the filters while tracing closes the open zones and reopens those
  the new filters keep.
* `enable_tracing(False)` closes the calling thread's open zones at once. Other
  threads close theirs the next time they run a traced event.

## Limitations
* **Multiprocessing is not supported**.
* **greenlet / gevent** switches stacks behind the profiler's back, so zones
  will not nest correctly.
* On Python 3.12+ pytracy cannot run together with another `sys.monitoring`
  profiler such as `cProfile`.
* **[Incompatible with PyTorch Torch.compile](https://buttondown.com/weekly-project-news/archive/weekly-github-report-for-pytorch-july-21-2025-9902/)**. 

### Verification tests

`tests/test_capture.py` verifies real captures end-to-end: it runs scenario scripts under a `tracy-capture-daemon`, exports the traces with `tracy-csvexport` and asserts on recorded zone counts, filtering and thread handling (including stress scenarios with numpy, asyncio and thread pools). Build the Tracy CLI tools from the submodule with `scripts/build_tracy_tools.sh`; the tests skip automatically when the tools are missing.

```bash
python3 -m unittest tests.test_capture -v
```

Set `PYTRACY_OLD_API_PYTHON` to a Python <3.12 interpreter (with a matching pytracy build) to additionally verify that the legacy `sys.setprofile` backend reports exactly the same zones as the new `sys.monitoring` backend:

```bash
PYTRACY_OLD_API_PYTHON=/path/to/python3.11 python3 -m unittest tests.test_capture.CaptureApiEquivalence
```

The same scenarios can be checked for memory errors under valgrind/memcheck (`scripts/run_valgrind.sh [python]`):

```bash
scripts/run_valgrind.sh          # uses `python3` by default
```

## Performance

Every traced call costs time, since both the call and the return are reported. `scripts/perf_compare.py` measures the worst case: two empty Python functions called in a loop, with no Tracy viewer connected.

```
python scripts/perf_compare.py [iterations] [repeats]
```

Time per function call, on an Intel i7-10700 (Linux, fastest of at least 3 runs of 2 to 3 million iterations, two calls each):

| Case                             | Python 3.11 | Python 3.12 | Python 3.14 | Python 3.15 |
| -------------------------------- | ----------: | ----------: | ----------: | ----------: |
| No profiling                     |       31 ns |       27 ns |       21 ns |       28 ns |
| Profiling hook that does nothing |      158 ns |      114 ns |      107 ns |      112 ns |
| PyTracy                          |      169 ns |      122 ns |      119 ns |      120 ns |
| PyTracy, code filtered out       |      129 ns |       28 ns |       21 ns |       24 ns |

* Most of the cost is the interpreter's own profiling hook, measured with a C function that ignores its arguments. PyTracy adds about 10 ns per call on top of it.
* Python 3.12+ uses [`sys.monitoring`](https://docs.python.org/3/library/sys.monitoring.html), which can switch off events for filtered out code, so that code runs at (nearly) full speed. Python 3.11 uses [`sys.setprofile`](https://docs.python.org/3/library/sys.html#sys.setprofile), which has to call the hook for everything.
* Real programs do more work per call than this benchmark, so the relative overhead is usually much lower.
