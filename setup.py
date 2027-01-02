import glob
import os
import platform
import re
import shutil
import sys
import sysconfig

from pathlib import Path
from setuptools import setup, Extension
from setuptools.command.build_ext import build_ext
from subprocess import check_call, run, DEVNULL

# Both are git submodules, pinned to the versions pytracy is tested with.
# Source distributions carry the parts they need (see MANIFEST.in).
TRACY_DIR = "3rdparty/tracy"
PYBIND11_DIR = "3rdparty/pybind11"


def read_version():
	"""Single source of truth for the version is pyproject.toml."""
	text = Path(__file__).parent.joinpath("pyproject.toml").read_text(encoding="utf-8")
	return re.search(r'^version\s*=\s*"([^"]+)"', text, re.M).group(1)


def compiler_accepts(flag):
	compiler = os.getenv("CXX") or "c++"
	command = [*compiler.split(), flag, "-x", "c++", "-fsyntax-only", "-"]
	return run(command, input=b"", stdout=DEVNULL, stderr=DEVNULL).returncode == 0


class CMakeBuildExt(build_ext):
	"""Builds the Tracy client library with CMake, then the extension."""

	def run(self):
		for required in (f"{TRACY_DIR}/CMakeLists.txt", f"{PYBIND11_DIR}/include"):
			if not os.path.exists(required):
				raise RuntimeError(
					f"{required} is missing. Run: git submodule update --init"
				)

		try:
			check_call(['cmake', '--version'])
		except OSError:
			raise RuntimeError("cmake is not installed. Please install cmake and try again.")

		print("Building Tracy...")

		tls_flags = []
		if os.name == "posix":
			cxx_flags = "-fPIC"
			# Each event reads thread local data several times, which by default
			# costs a __tls_get_addr call every time. initial-exec makes it a
			# plain memory read. It needs space in the static TLS block, which
			# Tracy's allocator already requires of this library on glibc.
			# Elsewhere, TLS descriptors at least make the call cheaper.
			if platform.libc_ver()[0] == "glibc":
				tls_flags = ["-ftls-model=initial-exec"]
			elif sys.platform == "linux" and compiler_accepts("-mtls-dialect=gnu2"):
				tls_flags = ["-mtls-dialect=gnu2"]
			cxx_flags = " ".join([cxx_flags, *tls_flags])
			if "musl" in (sysconfig.get_config_var("HOST_GNU_TYPE") or ""):
				# musl cannot dlopen() a library that uses initial-exec TLS,
				# which Tracy's allocator requests. Blank out the attribute.
				cxx_flags += " '-Dtls_model(x)=unused'"
		elif os.name == "nt":
			cxx_flags = ""
		else:
			raise RuntimeError("Unsupported OS")

		build_type = "Debug" if self.debug else "Release"

		tracy_dir = os.path.abspath(TRACY_DIR)
		tracy_build_dir = os.path.join(self.build_temp, 'tracy-build')
		cache_file = os.path.join(tracy_build_dir, 'CMakeCache.txt')
		if os.path.exists(cache_file):
			# cmake refuses a cache generated from another source directory
			# (e.g. left behind by an sdist build), so start fresh then.
			with open(cache_file, encoding="utf-8", errors="ignore") as f:
				if f"SOURCE_DIR:INTERNAL={tracy_dir}" not in f.read():
					print("Removing stale Tracy build cache...")
					shutil.rmtree(tracy_build_dir, ignore_errors=True)

		cmake_args = []
		if sys.platform == "darwin":
			# Tracy's discovery broadcast does not always arrive on macOS (never
			# on CI runners), so announce to a viewer on this machine directly.
			# Viewers elsewhere can still connect by address.
			cxx_flags += """ '-DTRACY_CLIENT_ADDRESS="127.0.0.1"'"""
			# Build Tracy for what the extension is built for, which for a
			# universal2 interpreter is more than the CMake default.
			archs = re.findall(r"-arch\s+(\S+)", os.getenv("ARCHFLAGS") or sysconfig.get_config_var("CFLAGS") or "")
			if archs:
				cmake_args.append(f"-DCMAKE_OSX_ARCHITECTURES={';'.join(dict.fromkeys(archs))}")
			target = os.getenv("MACOSX_DEPLOYMENT_TARGET") or sysconfig.get_config_var("MACOSX_DEPLOYMENT_TARGET")
			if target:
				cmake_args.append(f"-DCMAKE_OSX_DEPLOYMENT_TARGET={target}")

		# Extra compiler flags for the Tracy client, for the settings it only
		# takes as macros, e.g. -DTRACY_CLIENT_ADDRESS.
		cxx_flags = f"{cxx_flags} {os.getenv('PYTRACY_CXX_FLAGS', '')}".strip()

		# TRACY_ENABLE defaults to OFF since Tracy 0.13, which would build a
		# library that does nothing.
		check_call(['cmake', '-S', tracy_dir, '-B', tracy_build_dir,
					f'-DCMAKE_CXX_FLAGS={cxx_flags}', f'-DCMAKE_BUILD_TYPE={build_type}',
					'-DTRACY_STATIC=ON', '-DTRACY_ENABLE=ON',
					# Skips a second event per zone that only checks that zones
					# are matched, which pytracy's own zone stack guarantees.
					'-DTRACY_NO_VERIFY=ON',
					# Spelled out so a cached value from an earlier build is reset.
					'-DTRACY_ONLY_LOCALHOST=OFF', '-DTRACY_NO_BROADCAST=OFF',
					*cmake_args,
					# Extra Tracy options, e.g. "-DTRACY_ONLY_LOCALHOST=ON".
					*os.getenv("PYTRACY_CMAKE_ARGS", "").split()])
		check_call(['cmake', '--build', tracy_build_dir, '--config', build_type, '--parallel'])

		if os.name == 'nt':
			libraries = glob.glob(os.path.join(tracy_build_dir, '**', 'TracyClient.lib'), recursive=True)
			libraries = [x for x in libraries if build_type.lower() in x.lower()]
			assert len(libraries) == 1, f"TracyClient.lib not found: {libraries}"
			library_dir = str(Path(libraries[0]).parent.resolve())
			print(f"Found TracyClient.lib in {library_dir}", file=sys.stderr)
			self.library_dirs.append(library_dir)
			extra_compile_args = ["/std:c++20"]
			extra_link_args = []
		else:
			self.library_dirs.append(tracy_build_dir)
			extra_compile_args = ["-std=c++20", "-fvisibility=hidden", *tls_flags]
			extra_link_args = ["-Wno-undef", "-ldl", "-lm"]

		print("Building capture module...")

		if sysconfig.get_config_var('Py_GIL_DISABLED'):
			extra_compile_args.append('-DPy_GIL_DISABLED=1')

		if os.getenv("SPECIAL_ARGS") is not None:
			extra_compile_args.extend(os.getenv("SPECIAL_ARGS").split(" "))

		if self.debug:
			if os.name == "nt":
				extra_compile_args.extend(["/Od", "/Zi", "/DEBUG", "/Yd"])
				extra_link_args.extend(["/DEBUG", "/Zi"])
			else:
				extra_compile_args.extend(["-O0", "-g3"])
				extra_link_args.extend(["-O0", "-g3"])

		for extension in self.extensions or []:
			extension.extra_compile_args.extend(extra_compile_args)
			extension.extra_link_args.extend(extra_link_args)

		super().run()


extension = Extension(
	'pytracy',
	['src/pyTracy.cpp'],
	include_dirs=[
		f"{TRACY_DIR}/public/tracy",
		f"{PYBIND11_DIR}/include",
		"src"
	],
	libraries=['TracyClient']
)

setup(name = 'pytracy',
	version = read_version(),
	cmdclass={'build_ext': CMakeBuildExt},
	ext_modules=[extension],
	packages=[],
)
