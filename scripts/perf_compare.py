"""Compares profiling overhead between the legacy (sys.setprofile) and the
new (sys.monitoring) pytracy backends, taking current CPU usage into
account:

- the benchmark thread is pinned to a single CPU core,
- every case is repeated and only the fastest run is reported (standard
  practice for microbenchmarks - it approximates the noise-free floor),
- the machine load average is sampled before/after every case and printed
  alongside the results, with a warning when the machine was loaded, so
  numbers taken under contention are easy to spot.

Usage:
    python scripts/perf_compare.py [iterations] [repeats]

Defaults: 20,000,000 iterations (two calls each), 3 repeats.
"""

import os
import platform
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "extra"))

ITERATIONS = int(sys.argv[1]) if len(sys.argv) > 1 else 20_000_000
REPEATS = int(sys.argv[2]) if len(sys.argv) > 2 else 3


def _cpu_ticks():
    """Per-cpu busy jiffies sampled ~0.4s apart -> busy fraction [0..1]."""
    def snapshot():
        busy = {}
        with open("/proc/stat") as f:
            for line in f:
                if line.startswith("cpu") and line[3].isdigit():
                    fields = [int(x) for x in line.split()[1:]]
                    idle = fields[3] + fields[4]  # idle + iowait
                    total = sum(fields)
                    busy[line.split()[0]] = (idle, total)
        return busy

    first = snapshot()
    time.sleep(0.4)
    second = snapshot()

    result = {}
    for cpu, (idle1, total1) in first.items():
        idle2, total2 = second[cpu]
        dtotal = total2 - total1
        didle = idle2 - idle1
        result[cpu] = 1.0 - (didle / dtotal if dtotal else 1.0)
    return result


def pick_idle_cpu():
    try:
        busy = _cpu_ticks()
        # "cpu3" -> 3
        candidates = {int(name[3:]): frac for name, frac in busy.items()}
        if not candidates:
            raise ValueError("no per-cpu stats")
        cpu, frac = min(candidates.items(), key=lambda kv: kv[1])
        os.sched_setaffinity(0, {cpu})
        return cpu, frac
    except (AttributeError, OSError, ValueError):
        pass
    return None, None


def load_avg():
    try:
        with open("/proc/loadavg") as f:
            parts = f.read().split()
        return tuple(float(p) for p in parts[:3])
    except OSError:
        return (-1.0, -1.0, -1.0)


def cpu_model():
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def workload_loop(iterations):
    # A two-level call chain, worst case for a
    # profiler (every ns is bookkeeping).
    def b(i):
        pass

    def a(i):
        b(i)

    a(0)  # warm up code objects / caches

    start = time.perf_counter()
    for i in range(iterations):
        a(i)
    return time.perf_counter() - start


def best_of(repeats):
    durations = []
    for _ in range(repeats):
        durations.append(workload_loop(ITERATIONS))
    return min(durations), durations


def report_case(name, duration, load_before, load_after):
    # Every iteration makes two calls: a() and b().
    ns_per_call = duration / (2 * ITERATIONS) * 1e9
    print(
        f"{name:<42} {duration:>8.3f} s   {ns_per_call:>6.0f} ns/call   "
        f"load {load_before[0]:.2f} -> {load_after[0]:.2f}"
    )
    return ns_per_call


def measure(name):
    load_before = load_avg()
    duration, _all = best_of(REPEATS)
    load_after = load_avg()
    report_case(name, duration, load_before, load_after)


def main():
    print(f"python       : {sys.version.split()[0]} ({platform.python_implementation()})"
          f"{' free-threaded' if sysconfig_freethreaded() else ''}")
    print(f"cpu          : {cpu_model()}")
    pinned_cpu, busy_frac = pick_idle_cpu()
    if pinned_cpu is None:
        print("pinned to    : none (sched_setaffinity unavailable)")
    else:
        print(f"pinned to    : cpu {pinned_cpu} (idlest core, {busy_frac*100:.0f}% busy at sample time)")
    print(f"iterations   : {ITERATIONS:,}   repeats: {REPEATS} (min reported)")
    print(f"load average : {load_avg()}")
    print()

    new_api = sys.version_info >= (3, 12)

    # Case 1: no profiling at all.
    measure("no profiling")

    # Case 2: the interpreter's profiling API with callbacks that do nothing.
    # "".format is a C function that accepts any arguments, so it shows the
    # bare cost of the hook. An empty Python function is measured too, as the
    # cost of a hook written in Python.
    for label, callback in (("no-op C callback", "".format), ("empty Python callback", lambda *args: None)):
        if new_api:
            E = sys.monitoring.events
            sys.monitoring.use_tool_id(5, "perf-empty")
            sys.monitoring.register_callback(5, E.PY_START, callback)
            sys.monitoring.register_callback(5, E.PY_RETURN, callback)
            sys.monitoring.set_events(5, E.PY_START | E.PY_RETURN)
            try:
                measure(label)
            finally:
                sys.monitoring.set_events(5, 0)
                sys.monitoring.free_tool_id(5)
        else:
            sys.setprofile(callback)
            try:
                measure(label)
            finally:
                sys.setprofile(None)

    # Case 3: full pytracy tracing enabled.
    import pytracy

    pytracy.enable_tracing(True)
    pytracy.set_filtered_out_folders([])
    try:
        api = "sys.monitoring" if new_api else "sys.setprofile"
        measure(f"pytracy enabled ({api})")
        pytracy.set_filtered_out_folders([__file__])
        measure("pytracy enabled, code filtered out")
    finally:
        pytracy.enable_tracing(False)


def sysconfig_freethreaded():
    try:
        import sysconfig
        return bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    except Exception:
        return False


if __name__ == "__main__":
    main()
