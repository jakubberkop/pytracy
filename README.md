# PyTracy

**PyTracy** is a Python package that connects your code to the [Tracy profiler](https://github.com/wolfpld/tracy), a real-time, nanosecond-resolution profiling tool originally designed for games and high-performance applications.
With minimal setup, PyTracy lets you capture detailed profiling data from Python and visualize it instantly in the Tracy GUI.

## Features

* **Low overhead** – see [Performance](#performance) for benchmark results.
* **Easy to use** – enable tracing with two lines of code.
* **Multithreading support** – works with multithreaded applications, including free-threaded Python (3.13).
* **Seamless integration** – profiling results show up directly in the Tracy GUI.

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

## Limitations
* **Multiprocessing is not supported**.
* **[Incompatible with PyTorch Torch.compile](https://buttondown.com/weekly-project-news/archive/weekly-github-report-for-pytorch-july-21-2025-9902/)**. 

### Verification tests

`tests/test_capture.py` verifies real captures end-to-end: it runs scenario scripts under a `tracy-capture-daemon`, exports the traces with `tracy-csvexport` and asserts on recorded zone counts, filtering and thread handling (including stress scenarios with numpy, asyncio and thread pools). Build the Tracy CLI tools from a checkout with `scripts/build_tracy_tools.sh`; the tests skip automatically when the tools are missing.

```bash
python3 -m unittest tests.test_capture -v
```

## Performance

Profiling adds overhead to function calls, since each call/return event must be reported. To measure this, we compare three scenarios:

1. **No profiling** – plain function call/return.
2. **Tracy profiling enabled** – events sent to Tracy.
3. **Empty profiling function** – profiling enabled, but callback does nothing (isolates Python’s profiling API overhead).

Benchmarks are available in `utils/testPerf.py`. Keep in mind that this is a worst case scenario, where we only measure function calls. 

Starting with Python 3.12, the new [`sys.monitoring`](https://docs.python.org/3/library/sys.monitoring.html) API replaces [`sys.setprofile`](https://docs.python.org/3/library/sys.html#sys.setprofile), cutting overhead significantly.

### Benchmark Results (20,000,000 calls)

| Case                                | Python 3.11 (`sys.setprofile`) | Per Call (ns) | Python 3.13 (`sys.monitoring`) | Per Call (ns) |
| ----------------------------------- | ------------------------------ | ------------- | ------------------------------ | ------------- |
| No Profiling                        | 1.310 s                        | 66 ns         | 0.968 s                        | 48 ns         |
| Empty profiling function (baseline) | 7.857 s                        | 393 ns        | 8.162 s                        | 408 ns        |
| Tracy profiling enabled (old API)   | 11.291 s                       | 565 ns        | 12.303 s                       | 615 ns        |
| Tracy profiling enabled (new API)   | –                              | –             | 7.443 s                        | 372 ns        |
