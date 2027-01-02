// pytracy - sends Python function calls to the Tracy profiler as zones.
//
// Two interpreter hooks are used:
//   * CPython 3.12+: sys.monitoring (PEP 669), which covers every thread.
//   * CPython 3.11:  PyEval_SetProfile / threading.setprofile, which covers
//                    the calling thread and threads started afterwards.
//
// The GIL is never released inside a hook. Doing so costs time, and taking it
// back while the interpreter finalizes kills daemon threads in the middle of a
// C++ frame, which aborts the process.

#ifndef TRACY_ENABLE
#define TRACY_ENABLE
#endif

#define PYBIND11_DETAILED_ERROR_MESSAGES 0
#include <pybind11/pybind11.h>

#include <TracyC.h>
#include <Tracy.hpp>

#include <atomic>
#include <cstdint>
#include <iterator>
#include <memory>
#include <mutex>
#include <shared_mutex>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

#include "utility.h"

#if PY_VERSION_HEX >= 0x030C0000
	#define PYTRACY_USE_SYS_MONITORING 1
#else
	#define PYTRACY_USE_SYS_MONITORING 0
#endif

namespace py = pybind11;

namespace
{

// Everything Tracy needs to know about one code object. Records (and a strong
// reference to their code object) live until the process exits: Tracy keeps
// the pointers to the source location strings.
struct FunctionData
{
	___tracy_source_location_data source_location{};

	std::string file_name;
	std::string func_name;
	std::string full_qual_name;

	// Cached filtering decision: (filter generation << 1) | is_filtered_out.
	// A single word, so a concurrent filter change cannot be lost.
	std::atomic<uint64_t> filter_state{0};
};

struct Filters
{
	// Directory categories, set by set_filtering_mode().
	bool ignore_stdlib = true;
	bool ignore_third_party = true;
	bool ignore_user = false;

	// set_filtered_out_folders() replaces the categories with this list.
	bool use_custom_folders = false;
	std::vector<std::string> custom_folders;             // as given
	std::vector<std::string> normalized_custom_folders;  // for matching
};

#if PYTRACY_USE_SYS_MONITORING
constexpr size_t EVENT_COUNT = 6;
#endif

struct State
{
	std::shared_mutex functions_mutex;
	std::unordered_map<PyCodeObject*, std::unique_ptr<FunctionData>> functions;

	// Never held while running Python code.
	std::shared_mutex filters_mutex;
	Filters filters;
	std::atomic<uint64_t> filter_generation{1};
	std::vector<std::string> stdlib_folders;             // as reported to Python
	std::vector<std::string> normalized_stdlib_folders;  // immutable after import

	// Serializes enable_tracing().
	std::recursive_mutex control_mutex;
	std::atomic<bool> enabled{false};
	// Bumped on every enable and disable. Threads compare it with their own
	// copy to discard zones that belong to an earlier tracing session.
	std::atomic<uint64_t> session{1};

#if PYTRACY_USE_SYS_MONITORING
	PyObject* callbacks[EVENT_COUNT] = {}; // parallel to event_bindings
	PyObject* disable = nullptr;           // sys.monitoring.DISABLE
#else
	PyObject* thread_bootstrap = nullptr;
#endif
};

// Intentionally leaked: hooks can run until the very end of the process.
State* state = nullptr;

struct Zone
{
	TracyCZoneCtx context;
	PyCodeObject* code;
};

struct ThreadState
{
	std::vector<Zone> zones;
	uint64_t session = 0;
	// Whether the frames that were already running when this thread was first
	// seen have been turned into zones.
	bool seeded = false;
};

thread_local ThreadState thread_state;

// Per-thread, direct mapped cache in front of State::functions, so that most
// events need neither the lock nor a hash lookup. Entries never go stale:
// records and their code objects live as long as the process.
struct CacheEntry
{
	PyCodeObject* code;
	FunctionData* data;
};
constexpr size_t CACHE_SIZE = 512;
// On the heap: Tracy puts this library into static TLS, where space is scarce.
thread_local std::unique_ptr<CacheEntry[]> function_cache;

void close_zones(ThreadState& thread)
{
	while (!thread.zones.empty())
	{
		___tracy_emit_zone_end(thread.zones.back().context);
		thread.zones.pop_back();
	}
}

ThreadState& current_thread()
{
	ThreadState& thread = thread_state;
	const uint64_t session = state->session.load(std::memory_order_acquire);

	if (thread.session != session) [[unlikely]]
	{
		close_zones(thread);
		thread.seeded = false;
		thread.session = session;
	}

	return thread;
}

std::string utf8_or_unknown(PyObject* text)
{
	if (text != nullptr)
	{
		Py_ssize_t size = 0;
		if (const char* data = PyUnicode_AsUTF8AndSize(text, &size))
		{
			return std::string(data, static_cast<size_t>(size));
		}
		PyErr_Clear();
	}
	return "<unknown>";
}

// The __name__ of the module whose globals the frame runs in, or "".
std::string module_name_of(PyFrameObject* frame)
{
	std::string result;

	PyObject* globals = PyFrame_GetGlobals(frame);
	if (globals == nullptr)
	{
		PyErr_Clear();
		return result;
	}

	PyObject* name = nullptr;
#if PY_VERSION_HEX >= 0x030D0000
	if (PyDict_GetItemStringRef(globals, "__name__", &name) < 0)
	{
		PyErr_Clear();
	}
#else
	name = PyDict_GetItemString(globals, "__name__");
	Py_XINCREF(name);
#endif

	if (name != nullptr && PyUnicode_Check(name))
	{
		result = utf8_or_unknown(name);
	}

	Py_XDECREF(name);
	Py_DECREF(globals);
	return result;
}

bool is_filtered_out(const std::string& file_name)
{
	// Caller holds filters_mutex.
	// "<string>", "<frozen os>" and friends are not source files.
	if (file_name.empty() || file_name[0] == '<')
	{
		return true;
	}

	const Filters& filters = state->filters;
	const std::string path = normalize_path(file_name);

	if (filters.use_custom_folders)
	{
		return is_in_any_folder(path, filters.normalized_custom_folders);
	}

	// Checked first: site-packages usually lives inside the stdlib directory.
	if (is_third_party_path(path))
	{
		return filters.ignore_third_party;
	}

	if (is_in_any_folder(path, state->normalized_stdlib_folders))
	{
		return filters.ignore_stdlib;
	}

	return filters.ignore_user;
}

bool is_active(FunctionData& data)
{
	const uint64_t cached = data.filter_state.load(std::memory_order_relaxed);
	if ((cached >> 1) == state->filter_generation.load(std::memory_order_acquire)) [[likely]]
	{
		return (cached & 1) == 0;
	}

	std::shared_lock lock(state->filters_mutex);
	const uint64_t generation = state->filter_generation.load(std::memory_order_acquire);
	const bool filtered = is_filtered_out(data.file_name);
	data.filter_state.store((generation << 1) | (filtered ? 1 : 0), std::memory_order_relaxed);
	return !filtered;
}

// `frame` is the frame executing `code`, or nullptr for the current one.
FunctionData& find_or_create_function_data(PyCodeObject* code, PyFrameObject* frame)
{
	{
		std::shared_lock lock(state->functions_mutex);
		auto it = state->functions.find(code);
		if (it != state->functions.end()) [[likely]]
		{
			return *it->second;
		}
	}

	auto data = std::make_unique<FunctionData>();
	data->file_name = utf8_or_unknown(code->co_filename);
	data->func_name = utf8_or_unknown(code->co_name);
	data->full_qual_name = utf8_or_unknown(code->co_qualname);

	if (frame == nullptr)
	{
		frame = PyEval_GetFrame(); // borrowed, may be null
	}

	if (frame != nullptr)
	{
		const std::string module_name = module_name_of(frame);
		if (!module_name.empty())
		{
			data->full_qual_name = module_name + "." + data->full_qual_name;
		}
	}

	data->full_qual_name = replace_all(data->full_qual_name, ".", "::");

	data->source_location.name = data->func_name.c_str();
	data->source_location.function = data->full_qual_name.c_str();
	data->source_location.file = data->file_name.c_str();
	data->source_location.line = static_cast<uint32_t>(code->co_firstlineno);
	data->source_location.color = 0;

	std::unique_lock lock(state->functions_mutex);
	auto [it, inserted] = state->functions.try_emplace(code, std::move(data));
	if (inserted)
	{
		Py_INCREF(code); // the pointer is the key, it must never be reused
	}
	return *it->second;
}

FunctionData& get_function_data(PyCodeObject* code, PyFrameObject* frame)
{
	if (!function_cache) [[unlikely]]
	{
		function_cache = std::make_unique<CacheEntry[]>(CACHE_SIZE);
	}

	// Code objects are at least 16 byte aligned; drop the constant bits.
	CacheEntry& entry = function_cache[(reinterpret_cast<uintptr_t>(code) >> 4) % CACHE_SIZE];
	if (entry.code != code) [[unlikely]]
	{
		entry.data = &find_or_create_function_data(code, frame);
		entry.code = code;
	}
	return *entry.data;
}

// Returns false, and opens nothing, if the code is filtered out.
bool open_zone(ThreadState& thread, PyCodeObject* code, PyFrameObject* frame)
{
	FunctionData& data = get_function_data(code, frame);
	if (!is_active(data))
	{
		return false;
	}

	thread.zones.push_back({___tracy_emit_zone_begin(&data.source_location, 1), code});
	return true;
}

// Opens zones for `frame` and all its callers, outermost first. Iterative, as
// the Python stack can be far deeper than the C stack allows recursing.
void seed_zones(ThreadState& thread, PyFrameObject* frame)
{
	std::vector<PyFrameObject*> frames;

	Py_INCREF(frame);
	while (frame != nullptr)
	{
		frames.push_back(frame);
		frame = PyFrame_GetBack(frame); // strong reference
	}

	for (auto it = frames.rbegin(); it != frames.rend(); ++it)
	{
		PyCodeObject* code = PyFrame_GetCode(*it); // strong reference
		open_zone(thread, code, *it);
		Py_DECREF(code);
		Py_DECREF(*it);
	}
}

// A function started or resumed. `frame` is the frame executing it if the
// caller has it at hand. Returns false if the code is filtered out.
bool handle_enter(PyCodeObject* code, PyFrameObject* frame)
{
	ThreadState& thread = current_thread();

	if (!thread.seeded) [[unlikely]]
	{
		thread.seeded = true;

		PyFrameObject* top = frame != nullptr ? frame : PyEval_GetFrame();
		if (top != nullptr)
		{
			seed_zones(thread, top); // includes the frame being entered
			return is_active(get_function_data(code, frame));
		}
	}

	return open_zone(thread, code, frame);
}

// A function returned, yielded or was unwound. Returns false if the code is
// filtered out.
bool handle_exit(PyCodeObject* code)
{
	ThreadState& thread = current_thread();

	// Only close the zone this code opened: frames that were filtered out, or
	// entered before tracing started, have none.
	if (!thread.zones.empty() && thread.zones.back().code == code)
	{
		___tracy_emit_zone_end(thread.zones.back().context);
		thread.zones.pop_back();
		return true;
	}

	return is_active(get_function_data(code, nullptr));
}

#if PYTRACY_USE_SYS_MONITORING

// All callbacks get the code object as args[0]. Returning
// sys.monitoring.DISABLE stops the interpreter from calling back for that
// place in that code at all, which makes filtered code nearly free. It stays
// that way until restart_events(). PY_THROW and PY_UNWIND cannot be disabled.
template <bool Enter, bool CanDisable>
PyObject* monitoring_callback(PyObject*, PyObject* const* args, Py_ssize_t nargs)
{
	if (nargs >= 1 && PyCode_Check(args[0]) && state->enabled.load(std::memory_order_acquire))
	{
		PyCodeObject* code = reinterpret_cast<PyCodeObject*>(args[0]);
		try
		{
			bool traced;
			if constexpr (Enter)
			{
				traced = handle_enter(code, nullptr);
			}
			else
			{
				traced = handle_exit(code);
			}

			if (CanDisable && !traced)
			{
				Py_INCREF(state->disable);
				return state->disable;
			}
		}
		catch (const std::exception& e)
		{
			PyErr_SetString(PyExc_RuntimeError, e.what());
			return nullptr;
		}
	}
	Py_RETURN_NONE;
}

template <bool Enter, bool CanDisable>
PyMethodDef callback_method()
{
	auto* callback = monitoring_callback<Enter, CanDisable>;
	return {"_monitoring_callback", reinterpret_cast<PyCFunction>(reinterpret_cast<void*>(callback)), METH_FASTCALL, nullptr};
}

struct EventBinding
{
	const char* event;
	PyMethodDef method;
};

EventBinding event_bindings[] = {
	{"PY_START", callback_method<true, true>()},
	{"PY_RESUME", callback_method<true, true>()},
	{"PY_THROW", callback_method<true, false>()},
	{"PY_RETURN", callback_method<false, true>()},
	{"PY_YIELD", callback_method<false, true>()},
	{"PY_UNWIND", callback_method<false, false>()},
};
static_assert(std::size(event_bindings) == EVENT_COUNT);

py::object sys_monitoring()
{
	return py::module_::import("sys").attr("monitoring");
}

// Registers the callbacks, or removes them. Returns the events they cover.
py::object set_callbacks(const py::object& monitoring, const py::object& tool_id, bool install)
{
	py::object events = monitoring.attr("events");
	py::object register_callback = monitoring.attr("register_callback");
	py::object mask = py::int_(0);

	for (size_t i = 0; i < EVENT_COUNT; ++i)
	{
		py::object event = events.attr(event_bindings[i].event);
		register_callback(tool_id, event, py::handle(install ? state->callbacks[i] : Py_None));
		mask = mask | event;
	}

	return mask;
}

void install_hooks()
{
	py::object monitoring = sys_monitoring();
	py::object tool_id = monitoring.attr("PROFILER_ID");

	py::object owner = monitoring.attr("get_tool")(tool_id);
	if (!owner.is_none())
	{
		throw std::runtime_error(
			"cannot enable tracing: the sys.monitoring profiler slot is already used by '"
			+ py::str(owner).cast<std::string>() + "' (is another profiler such as cProfile active?)");
	}
	monitoring.attr("use_tool_id")(tool_id, "pytracy");

	try
	{
		py::object mask = set_callbacks(monitoring, tool_id, true);

		state->session.fetch_add(1, std::memory_order_acq_rel);
		state->enabled.store(true, std::memory_order_release);

		monitoring.attr("set_events")(tool_id, mask);
		// Filters may have changed since locations were last disabled.
		monitoring.attr("restart_events")();
	}
	catch (...)
	{
		state->enabled.store(false, std::memory_order_release);
		monitoring.attr("free_tool_id")(tool_id);
		throw;
	}
}

void remove_hooks()
{
	py::object monitoring = sys_monitoring();
	py::object tool_id = monitoring.attr("PROFILER_ID");

	monitoring.attr("set_events")(tool_id, 0);
	set_callbacks(monitoring, tool_id, false);
	// Otherwise the next tool to use this slot would miss what was disabled.
	monitoring.attr("restart_events")();
	monitoring.attr("free_tool_id")(tool_id);
}

#else // !PYTRACY_USE_SYS_MONITORING

int on_profile_event(PyObject*, PyFrameObject* frame, int what, PyObject*)
{
	if (!state->enabled.load(std::memory_order_acquire))
	{
		// Tracing was disabled from another thread: unhook this one.
		current_thread();
		PyEval_SetProfile(nullptr, nullptr);
		return 0;
	}

	try
	{
		if (what == PyTrace_CALL && frame != nullptr)
		{
			PyCodeObject* code = PyFrame_GetCode(frame); // strong reference
			handle_enter(code, frame);
			Py_DECREF(code);
		}
		else if (what == PyTrace_RETURN && frame != nullptr)
		{
			PyCodeObject* code = PyFrame_GetCode(frame); // strong reference
			handle_exit(code);
			Py_DECREF(code);
		}
	}
	catch (const std::exception& e)
	{
		PyErr_SetString(PyExc_RuntimeError, e.what());
		return -1;
	}

	return 0;
}

// threading.setprofile() only accepts a Python callable. On the first event of
// a new thread this replaces itself with the much cheaper C level hook.
PyObject* thread_bootstrap_callback(PyObject*, PyObject* const* args, Py_ssize_t nargs)
{
	if (!state->enabled.load(std::memory_order_acquire))
	{
		PyEval_SetProfile(nullptr, nullptr);
		Py_RETURN_NONE;
	}

	PyEval_SetProfile(on_profile_event, nullptr);

	if (nargs >= 2 && PyFrame_Check(args[0]) && PyUnicode_Check(args[1]))
	{
		PyFrameObject* frame = reinterpret_cast<PyFrameObject*>(args[0]);

		if (PyUnicode_CompareWithASCIIString(args[1], "call") == 0)
		{
			if (on_profile_event(nullptr, frame, PyTrace_CALL, nullptr) < 0)
			{
				return nullptr;
			}
		}
		else if (PyUnicode_CompareWithASCIIString(args[1], "return") == 0)
		{
			on_profile_event(nullptr, frame, PyTrace_RETURN, nullptr);
		}
	}

	Py_RETURN_NONE;
}

PyMethodDef thread_bootstrap_method = {"_thread_bootstrap", reinterpret_cast<PyCFunction>(reinterpret_cast<void*>(thread_bootstrap_callback)), METH_FASTCALL, nullptr};

void install_hooks()
{
	py::module_::import("threading").attr("setprofile")(py::handle(state->thread_bootstrap));

	state->session.fetch_add(1, std::memory_order_acq_rel);
	state->enabled.store(true, std::memory_order_release);

	PyEval_SetProfile(on_profile_event, nullptr);
}

void remove_hooks()
{
	py::module_::import("threading").attr("setprofile")(py::none());
	PyEval_SetProfile(nullptr, nullptr);
}

#endif // PYTRACY_USE_SYS_MONITORING

void enable_tracing(bool enable)
{
	std::unique_lock<std::recursive_mutex> lock(state->control_mutex, std::defer_lock);
	{
		// Do not block on the mutex while holding the GIL.
		py::gil_scoped_release release;
		lock.lock();
	}

	if (enable == state->enabled.load(std::memory_order_acquire))
	{
		return;
	}

	if (enable)
	{
		install_hooks();
		return;
	}

	state->enabled.store(false, std::memory_order_release);
	state->session.fetch_add(1, std::memory_order_acq_rel);
	// Close this thread's open zones now. Other threads close theirs when they
	// next reach a hook.
	current_thread();
	remove_hooks();
}

void replace_filters(Filters filters)
{
	{
		std::unique_lock lock(state->filters_mutex);
		state->filters = std::move(filters);
		state->filter_generation.fetch_add(1, std::memory_order_acq_rel);
	}

	if (state->enabled.load(std::memory_order_acquire))
	{
		// Zones are only opened for unfiltered code, so start over: every
		// thread closes its zones and reopens those the new filters keep.
		state->session.fetch_add(1, std::memory_order_acq_rel);
		current_thread();
#if PYTRACY_USE_SYS_MONITORING
		sys_monitoring().attr("restart_events")();
#endif
	}
}

void set_filtering_mode(bool stdlib, bool third_party, bool user)
{
	Filters filters;
	filters.ignore_stdlib = stdlib;
	filters.ignore_third_party = third_party;
	filters.ignore_user = user;
	replace_filters(std::move(filters));
}

void set_filtered_out_folders(const py::list& folders)
{
	Filters filters;
	filters.use_custom_folders = true;

	for (const auto& folder : folders)
	{
		if (!py::isinstance<py::str>(folder))
		{
			throw std::invalid_argument("All elements of the list must be strings");
		}
		filters.custom_folders.push_back(folder.cast<std::string>());
		filters.normalized_custom_folders.push_back(normalize_path(filters.custom_folders.back()));
	}

	replace_filters(std::move(filters));
}

py::list get_filtered_out_folders()
{
	Filters filters;
	{
		std::shared_lock lock(state->filters_mutex);
		filters = state->filters;
	}

	py::list result;

	if (filters.use_custom_folders)
	{
		for (const auto& folder : filters.custom_folders)
		{
			result.append(folder);
		}
		return result;
	}

	if (filters.ignore_stdlib)
	{
		for (const auto& folder : state->stdlib_folders)
		{
			result.append(folder);
		}
	}

	if (filters.ignore_third_party)
	{
		for (const auto& entry : py::list(py::module_::import("sys").attr("path")))
		{
			if (!py::isinstance<py::str>(entry))
			{
				continue;
			}
			const std::string folder = entry.cast<std::string>();
			if (is_third_party_path(normalize_path(folder) + PATH_SEPARATOR))
			{
				result.append(folder);
			}
		}
	}

	return result;
}

void log_message(const std::string& message)
{
	// Tracy stores message lengths in 16 bits. Cut on a UTF-8 boundary.
	size_t size = message.size();
	if (size >= 0xFFFF)
	{
		size = 0xFFFE;
		while (size > 0 && (static_cast<unsigned char>(message[size]) & 0xC0) == 0x80)
		{
			--size;
		}
	}
	TracyMessage(message.data(), size);
}

void initialize_state()
{
	if (state != nullptr)
	{
		return;
	}

	auto new_state = std::make_unique<State>();

	// os.__file__ lives in the standard library directory on every platform.
	py::object os_path = py::module_::import("os").attr("path");
	const std::string stdlib = os_path.attr("dirname")(py::module_::import("os").attr("__file__")).cast<std::string>();
	new_state->stdlib_folders.push_back(stdlib);
	new_state->normalized_stdlib_folders.push_back(normalize_path(stdlib));

#if PYTRACY_USE_SYS_MONITORING
	for (size_t i = 0; i < EVENT_COUNT; ++i)
	{
		new_state->callbacks[i] = PyCFunction_New(&event_bindings[i].method, nullptr);
		if (new_state->callbacks[i] == nullptr)
		{
			throw py::error_already_set();
		}
	}
	new_state->disable = py::object(py::module_::import("sys").attr("monitoring").attr("DISABLE")).release().ptr();
#else
	new_state->thread_bootstrap = PyCFunction_New(&thread_bootstrap_method, nullptr);
	if (new_state->thread_bootstrap == nullptr)
	{
		throw py::error_already_set();
	}
#endif

	state = new_state.release();
}

} // namespace

PYBIND11_MODULE(pytracy, m, py::mod_gil_not_used())
{
	m.doc() = "Tracy Profiler bindings for Python";

	initialize_state();

	m.def("enable_tracing", &enable_tracing, py::arg("enabled"), "Starts or stops tracing");
	m.def("set_filtering_mode", &set_filtering_mode, py::arg("stdlib"), py::arg("third_party"), py::arg("user"), "Sets which categories of code are not traced");
	m.def("set_filtered_out_folders", &set_filtered_out_folders, py::arg("files"), "Sets which folders are not traced");
	m.def("get_filtered_out_folders", &get_filtered_out_folders, "Returns the folders which are not traced");
	m.def("log", &log_message, py::arg("message"), "Logs a message using the TracyMessage API");
}
