#define TRACY_ENABLE
#include <TracyC.h>
#include <Tracy.hpp>

#include <shared_mutex>
#include <deque>
#include <utility>
#include <vector>
#include <string_view>
#include <fstream>
#include <iostream>

#include "robin_hood.h"

// #define PYTRACY_DEBUG
// #define PYTRACY_PROFILE
// #define PYTRACY_DEBUG_ALLOW_ALL

typedef ___tracy_source_location_data TracySourceLocationData;

#ifdef PYTRACY_PROFILE

TracyCZoneCtx pytracy_zone_start(TracySourceLocationData* srcloc, int active)
{
	return{};
}

void pytracy_zone_end(TracyCZoneCtx ctx)
{
}

#else

#undef ZoneScoped
#undef ZoneScopedN
#define ZoneScoped do { } while (0);
#define ZoneScopedN(name) do { } while (0);

#undef TracySharedLockable
#define TracySharedLockable(type, varname) type varname
#undef SharedLockableBase
#define SharedLockableBase(type) type

TracyCZoneCtx pytracy_zone_start(TracySourceLocationData* srcloc, int active)
{
	return ___tracy_emit_zone_begin(srcloc, active);
}

void pytracy_zone_end(TracyCZoneCtx ctx)
{
	___tracy_emit_zone_end(ctx);
}

#endif

#define PYBIND11_DETAILED_ERROR_MESSAGES 0
#include <pybind11/pybind11.h>

// Use the sys.monitoring API on Python 3.12+ (much lower overhead), and fall
// back to sys.setprofile/threading.setprofile on older versions.
#if PY_VERSION_HEX >= 0x030C0000
	#define PYTRACY_USE_SYS_PROFILING 1
#else
	#define PYTRACY_USE_SYS_PROFILING 0
#endif

namespace py = pybind11;

#include "utility.h"

struct ProcessedFunctionData
{
	TracySourceLocationData tracy_source_location;

	uint32_t line;
	std::string file_name;
	std::string func_name;
	std::string full_qual_name;

	// Caches the results of filtering, so that it doesn't have to be checked on every call
	// It needs to be recalculated when the filtering mode changes (is_filtered_out_dirty == true)
	std::atomic<bool> is_filtered_out_internal;
	std::atomic<bool> is_filtered_out_dirty;
};

struct PyTracyStackFrame
{
	TracyCZoneCtx tracyCtx;
	bool is_active;
#ifdef PYTRACY_DEBUG
	ProcessedFunctionData* func_data;
#endif
};

struct ThreadData
{
	std::deque<PyTracyStackFrame> tracy_stack = {};
	uint64_t thread_id;

#ifdef PYTRACY_DEBUG
	bool is_during_event = false;
	std::ofstream file;
#endif
};

#if PYTRACY_USE_SYS_PROFILING
#else
PyObject* on_trace_event_wrapper_c(PyObject *self, PyObject *const *args, Py_ssize_t nargs);
#endif

enum class TracingMode
{
	Disabled = 0,
	All = 2
};

struct PyTracyState;
static void initialize_filtering(PyTracyState& state);

int on_trace_event(PyObject* obj, PyFrameObject* frame, int what, PyObject *arg);

static ThreadData* get_current_thread_data(PyFrameObject* frame, bool& just_initialized, bool seed_call_stack = true);
static ThreadData* get_current_thread_data_impl(PyFrameObject* frame, bool& just_initialized, bool seed_call_stack);
static TracySourceLocationData* get_source_index_from_code(PyCodeObject* code, bool& is_active);
static ProcessedFunctionData* get_function_data(PyCodeObject* code);
static bool update_should_be_filtered_out(ProcessedFunctionData* data);
static void initialize_call_stack(PyFrameObject* frame, ThreadData* thread_data);

static PyObject* on_enter_c(PyObject *self, PyObject *const *args, Py_ssize_t nargs);
static PyObject* on_exit_c(PyObject *self, PyObject *const *args, Py_ssize_t nargs);
static PyObject* on_empty_c(PyObject *self, PyObject *const *args, Py_ssize_t nargs);

static void set_tracing_internal(PyTracyState& state);

static void print_stack(ThreadData& thread, std::string operation);

struct PyTracyState
{
	TracingMode tracing_mode = TracingMode::Disabled;

	// Filtering
	// Guards filter_list: readers take it shared (the trace hook can read the
	// list with the GIL released), writers exclusive. Leaf lock - never held
	// while running Python code or acquiring other locks.
	std::shared_mutex filter_list_mutex;
	std::unordered_set<std::string> filter_list;

	// Function data
	robin_hood::unordered_map<PyCodeObject*, ProcessedFunctionData*> function_data;
	TracySharedLockable(std::shared_mutex, function_data_mutex);

	py::module os_module;
	py::module sys_module;
	py::module inspect_module;

#if PYTRACY_USE_SYS_PROFILING
	py::handle on_enter_wrapped;
	py::handle on_exit_wrapped;
	py::handle on_empty_wrapped;
#else
	py::module threading_module;
	py::handle on_trace_event_wrapped;
#endif

	py::object inspect_currentframe;
	py::object inspect_getmodule;


#ifdef PYTRACY_DEBUG
	std::ofstream global_stack_file{"global_stack.txt"};
#endif

	// This is intentionally leaked, as it has to be kept alive for the entire program lifetime
	static PyTracyState* instance;
	static std::atomic<bool> during_initialization;

	static PyTracyState& the()
	{
		assert(!during_initialization);

		if (!instance)
		{
			during_initialization = true;
			instance = new PyTracyState{};
			during_initialization = false;
		}
		return *instance;
	}

	PyTracyState()
	{
		// Initialization needs to happen after the Python interpreter has been initialized,
		// and we hold the GIL
		assert(PyGILState_Check());

		os_module = py::module::import("os");
		sys_module = py::module::import("sys");
		inspect_module = py::module::import("inspect");
		inspect_currentframe = inspect_module.attr("currentframe");
		inspect_getmodule =  inspect_module.attr("getmodule");

#if PYTRACY_USE_SYS_PROFILING

		PyMethodDef* on_enter_wrapped_method = new PyMethodDef{
			"on_enter_wrapped_method",
			(PyCFunction)on_enter_c,
			METH_FASTCALL,
			nullptr
		};

		PyMethodDef* on_exit_wrapped_method = new PyMethodDef{
			"on_exit_wrapped_method",
			(PyCFunction)on_exit_c,
			METH_FASTCALL,
			nullptr
		};

		PyMethodDef* on_empty_wrapped_method = new PyMethodDef{
			"on_empty_wrapped_method",
			(PyCFunction)on_empty_c,
			METH_FASTCALL,
			nullptr
		};
		
		on_enter_wrapped = py::handle(PyCFunction_New(on_enter_wrapped_method, nullptr));
		on_enter_wrapped.inc_ref();

		on_exit_wrapped = py::handle(PyCFunction_New(on_exit_wrapped_method, nullptr));
		on_exit_wrapped.inc_ref();

		on_empty_wrapped = py::handle(PyCFunction_New(on_empty_wrapped_method, nullptr));
		on_empty_wrapped.inc_ref();
		

#else
		threading_module = py::module::import("threading");

		PyMethodDef* on_trace_event_wrapper_method = new PyMethodDef{
			"on_trace_event_wrapper",
			(PyCFunction)on_trace_event_wrapper_c,
			METH_FASTCALL,
			nullptr
		};

		on_trace_event_wrapped = py::handle(PyCFunction_New(on_trace_event_wrapper_method, nullptr));
		on_trace_event_wrapped.inc_ref();
#endif

		initialize_filtering(*this);
	}

};

PyTracyState* PyTracyState::instance = nullptr;
std::atomic<bool> PyTracyState::during_initialization = false;

PyObject* on_enter_c(PyObject *self, PyObject *const *args, Py_ssize_t nargs)
{
	PyCodeObject* code = (PyCodeObject*)args[0];

	assert(nargs == 4);

	ProcessedFunctionData* data = get_function_data((PyCodeObject*)code);

	bool just_initialized;
	ThreadData* thread_data = get_current_thread_data(nullptr, just_initialized);

	bool is_active = !update_should_be_filtered_out(data);
	TracySourceLocationData* source_index = &data->tracy_source_location;


	// If we are just initializing the stack, we don't want to push the current frame.
	// This leads to a duplicate entry in the stack
	if (!just_initialized)
	{
		TracyCZoneCtx ctx = pytracy_zone_start(source_index, is_active);
#ifdef PYTRACY_DEBUG
		thread_data->tracy_stack.push_back({ctx, is_active, data});
#else
		thread_data->tracy_stack.push_back({ctx, is_active});
#endif
	}

#ifdef PYTRACY_DEBUG
	thread_data->is_during_event = false;
	print_stack(*thread_data, "After push");
#endif

	Py_INCREF(Py_None);
	Py_RETURN_NONE;
}

py::none enable_tracing(bool enable);

PyObject* on_exit_c(PyObject *self, PyObject *const *args, Py_ssize_t nargs)
{
	bool _;
	// A return event must never seed a fresh thread's stack: the ancestors'
	// zones were opened before tracing started, and pushing them now would
	// leave permanently-open phantom zones in the trace.
	ThreadData* thread_data = get_current_thread_data(nullptr, _, /*seed_call_stack=*/false);

#ifdef PYTRACY_DEBUG
	assert(!thread_data->is_during_event);
	thread_data->is_during_event = true;
	print_stack(*thread_data, "Befor pop");
#endif

	if (thread_data->tracy_stack.size() == 0)
	{
		// Stray return event (see the note in on_trace_event). Ignore it -
		// popping an empty stack is out-of-bounds, and disabling tracing for
		// everyone because of one unbalanced event is worse.
		Py_INCREF(Py_None);
		Py_RETURN_NONE;
	}

	const auto stack_data = thread_data->tracy_stack.back();
	thread_data->tracy_stack.pop_back();
	pytracy_zone_end(stack_data.tracyCtx);

#ifdef PYTRACY_DEBUG
	print_stack(*thread_data, "After pop");
	thread_data->is_during_event = false;
#endif

	Py_INCREF(Py_None);
	Py_RETURN_NONE;
}

PyObject* on_empty_c(PyObject *self, PyObject *const *args, Py_ssize_t nargs)
{
	Py_RETURN_NONE;
}

#ifdef PYTRACY_DEBUG

void _print_stack(ThreadData& thread, std::string operation, std::ostream& file)
{
	file << "T:" << thread.thread_id << " Q: " << thread.tracy_stack.size() << " " << operation << "\n";
	for (auto& frame : thread.tracy_stack)
	{
		file << frame.func_data->full_qual_name << "\n";
	}

	file << std::flush;
}

static void print_stack(ThreadData& thread, std::string operation)
{
	PyTracyState& state = PyTracyState::the();

	_print_stack(thread, operation, thread.file);
	_print_stack(thread, operation, state.global_stack_file);
	_print_stack(thread, operation, std::cout);
}
#endif

py::list internal_get_stdlib_paths(PyTracyState& state)
{
	py::module os_module = state.os_module;
	py::module sys_module = state.sys_module;
	py::module inspect_module = state.inspect_module;

	py::function dirname_func = os_module.attr("path").attr("dirname");
	py::function getsourcefile_func = inspect_module.attr("getsourcefile");

	py::str os_module_dir = dirname_func(getsourcefile_func(os_module));

	py::list result;
	result.append(os_module_dir);

	return result;
}

py::list get_stdlib_paths()
{
	PyTracyState& state = PyTracyState::the();
	return internal_get_stdlib_paths(state);
}

py::list internal_get_libraries_paths(PyTracyState& state)
{
	py::module os_module = state.os_module;
	py::module sys_module = state.sys_module;
	py::list paths = sys_module.attr("path");

	py::list stdlib_paths = internal_get_stdlib_paths(state);
	py::list result;

	// Directories of the entry script and of the current working directory:
	// those hold the user's own code, never third-party libraries. They can
	// appear past index 0 (e.g. via PYTHONPATH entries or when something
	// prepends to sys.path before importing pytracy) and must not be
	// filtered out, or every zone in the user's code would be disabled.
	std::vector<std::pair<py::object, py::object>> user_dirs;
	try {
		py::function dirname = os_module.attr("path").attr("dirname");
		py::function abspath = os_module.attr("path").attr("abspath");

		py::object argv0 = sys_module.attr("argv")[py::int_(0)];
		if (!argv0.is_none())
		{
			std::string argv0_str = argv0.cast<std::string>();
			if (argv0_str.find("/") != std::string::npos)
			{
				py::object script_dir = dirname(argv0);
				user_dirs.emplace_back(script_dir, abspath(script_dir));
			}
		}

		py::object cwd = os_module.attr("getcwd")();
		user_dirs.emplace_back(cwd, cwd); // getcwd() already is absolute.
	} catch (...) {
		// Best effort only; fall through without the user dir hints.
		PyErr_Clear();
	}

	for (size_t i = 1; i < paths.size(); i++)
	{
		py::object entry = paths[i];

		std::string entry_str;
		try {
			entry_str = entry.cast<std::string>();
		} catch (...) {
			PyErr_Clear();
			continue; // Non-string path entry; ignore.
		}

		// Empty or relative entries ('' shows up for `python -c`) must never
		// become filters: an empty prefix matches EVERY path, which would
		// silently disable profiling entirely.
		if (entry_str.empty())
		{
			continue;
		}

#if defined(_WIN32)
		bool is_absolute = entry_str.size() >= 2 && (entry_str[1] == ':' || (entry_str[0] == '\\' && entry_str[1] == '\\'));
#else
		bool is_absolute = entry_str[0] == '/';
#endif
		if (!is_absolute)
		{
			continue;
		}

		if (stdlib_paths.contains(entry))
		{
			continue;
		}

		bool is_user_dir = false;
		for (const auto& [raw, abs] : user_dirs)
		{
			if (entry.equal(raw) || entry.equal(abs))
			{
				is_user_dir = true;
				break;
			}
		}
		if (is_user_dir)
		{
			continue;
		}

		result.append(entry);
	}

	return result;
}

py::list get_libraries_paths()
{
	PyTracyState& state = PyTracyState::the();
	return internal_get_libraries_paths(state);
}

void mark_function_is_filtered_out_dirty(PyTracyState& state)
{
	ZoneScoped;

	py::gil_scoped_release release;

	// Shared lock: the flags themselves are atomics, but iteration must not
	// race with get_function_data inserting into the map.
	SharedLock lock(state.function_data_mutex);

	for (auto& [_, data] : state.function_data)
	{
		data->is_filtered_out_dirty = true;
	}
}

void internal_set_filtering_mode(bool stdlib, bool third_party, bool user, PyTracyState& state)
{
	std::unordered_set<std::string> new_filter_list;

	// Resolve the paths BEFORE taking the lock: querying them runs Python
	// code, which can fire reentrant trace events that read the same lock.
	if (stdlib)
	{
		for (const auto& path : internal_get_stdlib_paths(state))
		{
			new_filter_list.insert(path.cast<std::string>());
		}
	}

	if (third_party)
	{
		for (const auto& path : internal_get_libraries_paths(state))
		{
			new_filter_list.insert(path.cast<std::string>());
		}
	}

	{
		ExclusiveLock lock(state.filter_list_mutex);
		state.filter_list = std::move(new_filter_list);
	}

	mark_function_is_filtered_out_dirty(state);
}

// def set_filtering_mode(stdlib: bool, third_party: bool, user: bool) -> None: ...
py::none set_filtering_mode(bool stdlib, bool third_party, bool user)
{
	PyTracyState& state = PyTracyState::the();
	internal_set_filtering_mode(stdlib, third_party, user, state);
	return py::none();
}

static void initialize_filtering(PyTracyState& state)
{
	internal_set_filtering_mode(true, true, false, state);
}

// Thread data is tracked ONLY via this thread_local pointer: its lifetime is
// exactly the OS thread's lifetime, so a recycled pthread id can never alias
// a dead thread's stack (the old global id-keyed map could, which made the
// hook pop zones that were never pushed and crash on an empty deque).
//
// NOTE: ThreadData is intentionally never freed - there is no safe hook to
// invalidate TLS pointers in other threads without racing in-flight trace
// events. Residual cost is ~100 bytes per thread ever profiled; the zone
// stacks themselves are freed as soon as calls balance out. Valgrind runs
// suppress this known allocation (scripts/pytracy-valgrind.supp).
static thread_local ThreadData* current_thread_data = nullptr;
static ThreadData* get_current_thread_data(PyFrameObject* frame, bool& just_initialized, bool seed_call_stack)
{
	ZoneScoped;

	if(current_thread_data)
	{
		just_initialized = false;
		assert(current_thread_data->thread_id == PyThread_get_thread_ident());
		return current_thread_data;
	}

	return get_current_thread_data_impl(frame, just_initialized, seed_call_stack);
}

static ThreadData* get_current_thread_data_impl(PyFrameObject* frame, bool& just_initialized, bool seed_call_stack)
{
	ZoneScoped;

	ThreadData* thread_data = new ThreadData{};
	thread_data->thread_id = PyThread_get_thread_ident();

#ifdef PYTRACY_DEBUG
	std::string file_name = "threads/" + std::to_string(thread_data->thread_id) + ".txt";
	thread_data->file = std::ofstream{file_name};
#endif

	assert(thread_data);

	// Publish BEFORE initializing: initialize_call_stack runs Python code
	// (inspect.getmodule), which can fire reentrant trace events in this same
	// thread. Those must find this thread's (still partially initialized)
	// data, or they would recursively try to create it again.
	current_thread_data = thread_data;
	just_initialized = false;

	if (seed_call_stack)
	{
#if PYTRACY_USE_SYS_PROFILING
		if (!frame)
		{
			// sys.monitoring callbacks don't pass frames; fall back to the
			// currently executing one so a freshly seen thread gets its
			// ancestor stack seeded instead of dropping its first zone.
			assert(PyGILState_Check());
			frame = PyEval_GetFrame();
		}
#endif
		if (frame)
		{
			py::gil_scoped_acquire acquire;
			initialize_call_stack(frame, thread_data);
		}
	}

	just_initialized = true;

	return thread_data;
}

namespace std
{
	template<>
	struct hash<std::pair<PyCodeObject*, PyFrameObject*>>
	{
		size_t operator()(const std::pair<PyCodeObject*, PyFrameObject*>& pair) const
		{
			return std::hash<void*>{}(pair.first) ^ std::hash<void*>{}(pair.second);
		}
	};
}

// Code can be PyCodeObject* or a callable PyObject*
static ProcessedFunctionData* get_function_data(PyCodeObject* code)
{
	ZoneScoped;

	PyTracyState& state = PyTracyState::the();

	// Fast path: Check if data exists and is ready (most common case).
	// Records are only inserted into the map once fully initialized,
	// so anything found here can be returned directly.
	{
		std::shared_lock lock(state.function_data_mutex);
		auto it = state.function_data.find(code);
		if (it != state.function_data.end()) [[likely]] {
			return it->second;
		}
	}

	// Slow path: build the record completely before publishing it.
	{
		// May be called with or without the GIL held; acquiring is
		// nesting-safe either way.
		py::gil_scoped_acquire acquire;

		assert(PyGILState_Check());

		// This is done on purpose, as we need to keep code alive for the entire program lifetime
		// This way we can be sure that the pointer is always valid
		Py_INCREF(code);

		Py_ssize_t file_name_len = 0;
		Py_ssize_t func_name_len = 0;
		Py_ssize_t qual_name_len = 0;

		// None of the co_* fields are guaranteed non-NULL, and
		// PyUnicode_AsUTF8AndSize can fail; fall back to placeholders instead
		// of dereferencing NULL (the strings below outlive `data`, which leaks
		// by design, so the TracySourceLocationData pointers stay valid).
		const char* file_name = "<unknown>";
		const char* func_name = "<unknown>";
		const char* qual_name = func_name;

		if (code->co_filename != nullptr) {
			if (const char* s = PyUnicode_AsUTF8AndSize(code->co_filename, &file_name_len)) {
				file_name = s;
			} else {
				file_name_len = 0;
				PyErr_Clear();
			}
		}
		if (code->co_name != nullptr) {
			if (const char* s = PyUnicode_AsUTF8AndSize(code->co_name, &func_name_len)) {
				func_name = s;
			} else {
				func_name_len = 0;
				PyErr_Clear();
			}
		}
		PyObject* qual_name_obj =
#if PY_VERSION_HEX >= 0x030B0000
			code->co_qualname;
#else
			code->co_name; // co_qualname does not exist before Python 3.11
#endif
		if (qual_name_obj != nullptr) {
			if (const char* s = PyUnicode_AsUTF8AndSize(qual_name_obj, &qual_name_len)) {
				qual_name = s;
			} else {
				qual_name_len = 0;
				PyErr_Clear();
			}
		}

		uint32_t line = code->co_firstlineno;

		std::string full_qual_name;

		// PyEval_GetFrame returns a borrowed reference and can be NULL (e.g.
		// no current frame); only pass it on when there is one. It is used
		// transiently here and never stored.
		PyFrameObject* frame = PyEval_GetFrame();

		py::object module = py::none{};

		if (frame != nullptr) {
			py::handle f_back = py::handle((PyObject*)frame);

			try {
				ZoneScopedN("inspect_getmodule");
				module = state.inspect_getmodule(f_back);
			} catch(...) {
				// At shutdown, getmodule can throw an exception
				PyErr_Clear();
			}
		}

		if (module.is_none()) {
			full_qual_name = std::string(qual_name, (size_t)qual_name_len);
		} else {
			try {
				py::str module_name = module.attr("__name__");
				full_qual_name = module_name.cast<std::string>() + "." + std::string(qual_name, (size_t)qual_name_len);
			} catch(...) {
				full_qual_name = std::string(qual_name, (size_t)qual_name_len);
				PyErr_Clear();
			}
		}

		full_qual_name = replace_all(full_qual_name, ".", "::");

		std::string owned_file_name(file_name, file_name_len);
		std::string owned_func_name(func_name, func_name_len);

		bool is_filtered_out;
		{
			SharedLock filter_lock(state.filter_list_mutex);
			is_filtered_out = !is_path_acceptable(std::string_view(owned_file_name), state.filter_list);
		}

		ProcessedFunctionData* data = new ProcessedFunctionData{};
		data->line = line;
		data->file_name = std::move(owned_file_name);
		data->func_name = std::move(owned_func_name);
		data->full_qual_name = std::move(full_qual_name);
		data->is_filtered_out_internal = is_filtered_out;
		data->is_filtered_out_dirty = false;

		data->tracy_source_location = TracySourceLocationData{
			.name = data->func_name.c_str(),
			.function = data->full_qual_name.c_str(),
			.file = data->file_name.c_str(),
			.line = data->line,
			.color = 0
		};

		ProcessedFunctionData* result = data;

		{
			// Publish under the exclusive lock. If another thread won the
			// race, its record is fully built too - discard ours (it was
			// never handed out to anyone, so freeing it is safe).
			ExclusiveLock lock(state.function_data_mutex);
			auto emplaced = state.function_data.emplace(code, data);
			if (!emplaced.second)
			{
				delete data;
				result = emplaced.first->second;
			}
		}

		return result;
	}
}

static bool update_should_be_filtered_out(ProcessedFunctionData* data)
{
	ZoneScoped;

#ifdef PYTRACY_DEBUG_ALLOW_ALL
	return false;
#endif

	PyTracyState& state = PyTracyState::the();

	if (data->is_filtered_out_dirty.load()) [[likely]]
	{
		bool filtered;
		{
			SharedLock lock(state.filter_list_mutex);
			filtered = !is_path_acceptable(data->file_name, state.filter_list);
		}
		data->is_filtered_out_internal = filtered;
		data->is_filtered_out_dirty.store(false);
	}

	return data->is_filtered_out_internal;
}

static TracySourceLocationData* get_source_index_from_code(PyCodeObject* code, bool& is_active)
{
	ZoneScoped;
	assert(!PyGILState_Check());

	ProcessedFunctionData* data = get_function_data(code);
	is_active = !update_should_be_filtered_out(data);
	return &data->tracy_source_location;
}

int on_trace_event(PyObject* obj, PyFrameObject* frame, int what, PyObject *arg)
{
	ZoneScoped;
	assert(PyGILState_Check());

	switch (what)
	{
		case PyTrace_CALL:
		{
			ZoneScopedN("PyTrace_CALL");

			if (!frame)
			{
				// No frame -> nothing to attribute this call to.
				break;
			}

			bool is_active = false;
			TracySourceLocationData* source_index = nullptr;

			// PyFrame_GetCode returns a strong reference; keep it alive only
			// for this event and DECREF it once the GIL is back.
			PyCodeObject* code = PyFrame_GetCode(frame);

			{
				py::gil_scoped_release release;

				bool just_initialized;
				ThreadData* thread_data = get_current_thread_data(frame, just_initialized);

				source_index = get_source_index_from_code(code, is_active);

				ProcessedFunctionData* data = nullptr;

#ifdef PYTRACY_DEBUG
				// Return value: New reference.
				// Return a strong reference.
				assert(!thread_data->is_during_event);
				thread_data->is_during_event = true;
				data = get_function_data(code);
#endif

				// If we are just initializing the stack, we don't want to push the current frame.
				// This leads to a duplicate entry in the stack
				if (!just_initialized)
				{
					TracyCZoneCtx ctx = pytracy_zone_start(source_index, is_active);
#ifdef PYTRACY_DEBUG
					thread_data->tracy_stack.push_back({ctx, is_active, data});
#else
					thread_data->tracy_stack.push_back({ctx, is_active});
#endif
				}

#ifdef PYTRACY_DEBUG
				thread_data->is_during_event = false;
				print_stack(*thread_data, "After push");
#endif
			}

			Py_DECREF(code);

			break;
		}
		case PyTrace_EXCEPTION:
			break;
		case PyTrace_LINE:
			break;
		case PyTrace_RETURN:
		{
			ZoneScopedN("PyTrace_RETURN");

			bool _;
			// See on_exit_c: never seed a fresh thread's stack from a
			// return event.
			ThreadData* thread_data = get_current_thread_data(nullptr, _, /*seed_call_stack=*/false);

#ifdef PYTRACY_DEBUG
			assert(!thread_data->is_during_event);
			thread_data->is_during_event = true;
			print_stack(*thread_data, "Befor pop");
#endif

			if (thread_data->tracy_stack.size() == 0)
			{
				// More returns than calls were traced for this thread (e.g.
				// frames that existed before the hook was installed, or a
				// foreign profiler interleaving with this one). Popping an
				// empty stack reads out of bounds; ignore the stray event
				// instead. This must NOT be a debug-only assert: in release
				// builds it used to pop an empty std::deque and dereference
				// uninitialized memory (segfault).
				return 0;
			}

			const auto stack_data = thread_data->tracy_stack.back();
			thread_data->tracy_stack.pop_back();
			pytracy_zone_end(stack_data.tracyCtx);

#ifdef PYTRACY_DEBUG
			print_stack(*thread_data, "After pop");
			thread_data->is_during_event = false;
#endif

			break;
		}
		case PyTrace_C_CALL:
			break;
		case PyTrace_C_EXCEPTION:
			break;
		case PyTrace_C_RETURN:
			break;
		case PyTrace_OPCODE:
			break;
	}

	return 0;
}

#if PYTRACY_USE_SYS_PROFILING
#else
// typedef PyObject *(*PyCFunction)(PyObject *, PyObject *);
PyObject* on_trace_event_wrapper_c(PyObject *self, PyObject *const *args, Py_ssize_t nargs)
{
	ZoneScoped;
	assert(self == nullptr);

	// The wrapper is invoked by the profiling machinery as
	// wrapper(frame, event_str, arg). All of these are borrowed references,
	// valid only for the duration of this call - never stored.
	if (nargs < 2 || args[0] == nullptr || args[1] == nullptr ||
	    !PyFrame_Check(args[0]) || !PyUnicode_Check(args[1]))
	{
		// Malformed/unexpected callback invocation; skip it rather than
		// reading through a garbage frame pointer.
	}
	else
	{
		PyFrameObject* frame = (PyFrameObject*)args[0];

		std::optional<int> what = std::nullopt;

		PyObject* what_obj = args[1];

		Py_ssize_t what_str_len = 0;
		const char* what_str = PyUnicode_AsUTF8AndSize(what_obj, &what_str_len);

		if (what_str != nullptr)
		{
			if (std::strncmp(what_str, "call", what_str_len) == 0){
				what = PyTrace_CALL;
			} else if (std::strncmp(what_str, "return", what_str_len) == 0){
				what = PyTrace_RETURN;
			}
			// We are purposefully not checking other events, as we are not interested in them

			if (what.has_value())
			{
				try
				{
					on_trace_event(nullptr, frame, what.value(), nullptr);
				}
				catch(const std::exception& e)
				{
					std::cerr << e.what() << '\n';
				}
			}
		}
	}

	PyTracyState& state = PyTracyState::the();
	if (state.tracing_mode == TracingMode::All)
	{
		// on_trace_event_wrapper_c needs to return the next trace event function,
		// which is on_trace_event_wrapper_c itself
		Py_INCREF(state.on_trace_event_wrapped.ptr());
		return state.on_trace_event_wrapped.ptr();
	}
	else if (state.tracing_mode == TracingMode::Disabled)
	{
		// unless we are about to change the mode, which means that we need to return None
		Py_INCREF(Py_None);
		Py_RETURN_NONE;
	}
	else
	{
		// Should not be reached
		assert(false);
		Py_RETURN_NONE;
	}
}
#endif

static void initialize_call_stack(PyFrameObject* frame, ThreadData* thread_data)
{
	ZoneScoped;
	assert(PyGILState_Check());
	assert(frame);

	// PyFrameObject *PyFrame_GetBack(PyFrameObject *frame)
    // Return value: New reference.
    // Return a strong reference, or NULL if frame has no outer frame.
	PyFrameObject* back = PyFrame_GetBack(frame);

	if (back)
	{
		initialize_call_stack(back, thread_data);
		Py_DECREF(back);
	}

	bool is_active = false;
	TracySourceLocationData* source_index;
	ProcessedFunctionData* data;

	auto* code = PyFrame_GetCode(frame);
	{
		py::gil_scoped_release release;
		source_index = get_source_index_from_code(code, is_active);
		data = get_function_data(code);
	}
	Py_DECREF(code); // PyFrame_GetCode returned a strong reference

#ifdef PYTRACY_DEBUG
	print_stack(*thread_data, "Befor push");
#endif

	TracyCZoneCtx ctx = pytracy_zone_start(source_index, is_active);

#ifdef PYTRACY_DEBUG
	thread_data->tracy_stack.push_back({ctx, is_active, data});
	print_stack(*thread_data, "After push");
#else
	thread_data->tracy_stack.push_back({ctx, is_active});
#endif
}

static void set_tracing_internal(PyTracyState& state)
{
	ZoneScoped;

	// TODO: Consider mode changes during runtime
	if (state.tracing_mode == TracingMode::Disabled)
	{

#if PYTRACY_USE_SYS_PROFILING
		py::object monitoring = state.sys_module.attr("monitoring");
		py::object events_enum = monitoring.attr("events");
		py::object register_callback = monitoring.attr("register_callback");
		py::object free_tool_id = monitoring.attr("free_tool_id");
		py::object PROFILER_ID = monitoring.attr("PROFILER_ID");

		register_callback(2, events_enum.attr("PY_START"), py::none());
		register_callback(2, events_enum.attr("PY_RESUME"), py::none());
		register_callback(2, events_enum.attr("PY_RETURN"), py::none());
		register_callback(2, events_enum.attr("PY_UNWIND"), py::none());
		register_callback(2, events_enum.attr("PY_YIELD"), py::none());
		monitoring.attr("set_events")(2, 0);
		
		free_tool_id(2);
#else
		py::module threading_module = state.threading_module;
		py::function setprofile = threading_module.attr("setprofile");

		setprofile(py::none());
		PyEval_SetProfile(NULL, NULL);
#endif
	}
	else if (state.tracing_mode == TracingMode::All)
	{
#if PYTRACY_USE_SYS_PROFILING
		py::object monitoring = state.sys_module.attr("monitoring");
		py::object PROFILER_ID = monitoring.attr("PROFILER_ID");

		monitoring.attr("use_tool_id")(PROFILER_ID, "pytracy");

		py::object events_enum = monitoring.attr("events");
		py::object evs = events_enum.attr("PY_START")
					   | events_enum.attr("PY_RESUME")
					   | events_enum.attr("PY_RETURN")
					   | events_enum.attr("PY_UNWIND")
					   | events_enum.attr("PY_YIELD");

		monitoring.attr("set_events")(PROFILER_ID, evs);

		auto register_callback = monitoring.attr("register_callback");
		register_callback(2, events_enum.attr("PY_START"), state.on_enter_wrapped);
		register_callback(2, events_enum.attr("PY_RESUME"), state.on_enter_wrapped);
		register_callback(2, events_enum.attr("PY_RETURN"), state.on_exit_wrapped);
		register_callback(2, events_enum.attr("PY_UNWIND"), state.on_exit_wrapped);
		register_callback(2, events_enum.attr("PY_YIELD"), state.on_exit_wrapped);

#else
		assert(PyGILState_Check());

		py::module threading_module = state.threading_module;
		py::function setprofile = threading_module.attr("setprofile");

		PyObject_CallFunctionObjArgs(setprofile.ptr(), state.on_trace_event_wrapped, NULL);
		PyEval_SetProfile(on_trace_event, NULL);
#endif

	}
	else
	{
		// Should not be reached
		assert(false);
	}
}

static py::none set_tracing_mode(int _mode)
{
	ZoneScoped;

	if (_mode < 0 || _mode > 2)
	{
		throw std::invalid_argument("Invalid tracing mode");
	}

	TracingMode mode = static_cast<TracingMode>(_mode);

	PyTracyState& state = PyTracyState::the();

	if (state.tracing_mode == mode)
	{
		return py::none();
	}

	state.tracing_mode = mode;

	set_tracing_internal(state);

	return py::none();
}

// filtered_out_folders() -> List[str]: ...
py::list get_filtered_out_folders()
{
	ZoneScoped;

	py::list result;

	PyTracyState& state = PyTracyState::the();

	std::vector<std::string> paths;
	{
		SharedLock lock(state.filter_list_mutex);
		paths.assign(state.filter_list.begin(), state.filter_list.end());
	}

	for (const auto& path : paths)
	{
		result.append(path);
	}

	return result;
}

// set_filtered_out_folders(files: List[str]) -> None: ...
py::none set_filtered_out_folders(py::list files)
{
	ZoneScoped;

	PyTracyState& state = PyTracyState::the();

	// Ensure that files are all strings
	for (const auto& path : files)
	{
		if (!py::isinstance<py::str>(path))
		{
			throw std::invalid_argument("All elements of the list must be strings");
		}
	}

	std::unordered_set<std::string> new_filter_list;
	for (const auto& path : files)
	{
		new_filter_list.insert(path.cast<std::string>());
	}

	{
		ExclusiveLock lock(state.filter_list_mutex);
		state.filter_list = std::move(new_filter_list);
	}

	mark_function_is_filtered_out_dirty(state);

	return py::none();
}

py::none enable_tracing(bool enable)
{
	ZoneScoped;

	TracingMode mode = enable ? TracingMode::All : TracingMode::Disabled;
	set_tracing_mode(static_cast<int>(mode));

	return py::none();
}

py::none pytracy_log_message(const std::string& message)
{
	TracyMessage(message.c_str(), message.length());
	return py::none();
}

PYBIND11_MODULE(pytracy, m, py::mod_gil_not_used()) {
	m.doc() = "Tracy Profiler bindings for Python";
	m.def("enable_tracing", &enable_tracing, "Sets Tracy Profiler tracing mode");

	m.def("set_filtered_out_folders", &set_filtered_out_folders, "Sets which folders should be ignored while profiling");
	m.def("get_filtered_out_folders", &get_filtered_out_folders, "Returns a list of filtered out folders");

	m.def("set_filtering_mode", &set_filtering_mode, "Sets the filtering mode for the profiler");
	m.def("log", &pytracy_log_message, "Log a message using TracyMessage api");

	// Initialize the state
	PyTracyState& state = PyTracyState::the();
};
