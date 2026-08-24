import glob
import os
import re
import shutil
import sys
import sysconfig

from pathlib import Path
from setuptools import setup, Extension
from setuptools.command.build_ext import build_ext
from setuptools.command.sdist import sdist
from subprocess import check_call, run

TRACY_REPO = "https://github.com/wolfpld/tracy"
TRACY_TAG = "v0.14.1"
# A Tracy checkout at the repo root (fetched with scripts/vendor_tracy.sh,
# or present in sdists - MANIFEST.in packages it) makes builds work without
# git/network access.
LOCAL_TRACY_DIR = "tracy"


def read_version():
	"""Single source of truth for the version is pyproject.toml."""
	text = Path(__file__).parent.joinpath("pyproject.toml").read_text(encoding="utf-8")
	return re.search(r'^version\s*=\s*"([^"]+)"', text, re.M).group(1)


def ensure_local_tracy():
	"""Clone Tracy into LOCAL_TRACY_DIR (shallow, pinned tag) if absent."""
	if os.path.exists(os.path.join(LOCAL_TRACY_DIR, "CMakeLists.txt")):
		return LOCAL_TRACY_DIR
	print(f"Cloning Tracy {TRACY_TAG} into ./{LOCAL_TRACY_DIR} ...")
	check_call(["git", "clone", "--depth", "1", "--branch", TRACY_TAG, TRACY_REPO, LOCAL_TRACY_DIR])
	return LOCAL_TRACY_DIR


class VendoredSdist(sdist):
	def run(self):
		# An sdist must carry the full Tracy client sources so that
		# `pip install <sdist>` never needs git or network access.
		ensure_local_tracy()
		super().run()


class CMakeBuildExt(build_ext):
	def run(self):
		# Ensure that cmake is installed
		try:
			check_call(['cmake', '--version'])
		except OSError:
			raise RuntimeError(
				"cmake is not installed. Please install cmake and try again."
			)
		
		# current directory
		cwd = os.getcwd()

		# Do a clean build every time
		# if os.path.exists(self.build_temp):
		# 	shutil.rmtree(self.build_temp)

		print("Building Tracy...")

		os.makedirs(self.build_temp, exist_ok=True)

		if os.path.exists(os.path.join(cwd, LOCAL_TRACY_DIR, "CMakeLists.txt")):
			tracy_dir = os.path.join(cwd, LOCAL_TRACY_DIR)
			print(f"Using vendored Tracy source: {tracy_dir}")
		else:
			# Clone Tracy repository using Git (shallow, pinned tag).
			tracy_dir = os.path.join(self.build_temp, 'tracy')
			if not os.path.exists(tracy_dir):
				check_call(['git', 'clone', '--depth', '1', '--branch', TRACY_TAG,
							TRACY_REPO, tracy_dir])

		# Run cmake so that it generates shared libraries
		# Compile with flags -fPIC -Wl and --no-undefined
		# NOTE: since Tracy 0.13/0.14, TRACY_ENABLE defaults to OFF and must
		# be passed explicitly, otherwise libTracyClient.a is built as a
		# no-op and the extension fails to import (undefined zone symbols).
		if os.name == "posix":
			cxx_flags = "-fPIC"
		elif os.name == "nt":
			cxx_flags = ""
		else:
			raise Exception("Unsupported OS")

		build_type = "Debug" if self.debug else "Release"

		tracy_build_dir = os.path.join(self.build_temp, 'tracy-build')
		cache_file = os.path.join(tracy_build_dir, 'CMakeCache.txt')
		if os.path.exists(cache_file):
			# A cache generated from a different Tracy source directory
			# (e.g. an sdist/wheel build vs. a vendored checkout) makes
			# cmake refuse to configure - start fresh in that case.
			with open(cache_file, encoding="utf-8", errors="ignore") as f:
				if f"SOURCE_DIR:INTERNAL={os.path.abspath(tracy_dir)}" not in f.read():
					print("Removing stale Tracy build cache...")
					shutil.rmtree(tracy_build_dir, ignore_errors=True)

		check_call(['cmake', '-S', tracy_dir, '-B', tracy_build_dir,
					f'-DCMAKE_CXX_FLAGS={cxx_flags}', f'-DCMAKE_BUILD_TYPE={build_type}',
					'-DTRACY_STATIC=ON', '-DTRACY_ENABLE=ON'])

		# # Run make to build Tracy
		check_call(['cmake', '--build', tracy_build_dir, '--config', build_type])

		self.include_dirs.append(os.path.join(tracy_dir, 'public', 'tracy'))

		if os.name == 'nt':
			tracy_lib_path = glob.glob(os.path.join(self.build_temp, 'tracy-build', '**', 'TracyClient.lib'), recursive=True)
			tracy_lib_path = [x for x in tracy_lib_path if build_type.lower() in str(x).lower()]

			print(tracy_lib_path)
			assert len(tracy_lib_path) == 1

			tracy_lib_dir = Path(tracy_lib_path[0]).parent.resolve()

			print(f"Found TracyClient.lib in {tracy_lib_dir}", file=sys.stderr)

			self.library_dirs.append(str(tracy_lib_dir))
		else:
			self.library_dirs.append(tracy_build_dir)

		print("Building capture module...")

		if os.name == 'nt':
			extra_compile_args = ["/std:c++20"]
			extra_link_args = []
		else:
			extra_compile_args = ["-std=c++20"]
			extra_link_args = ["-Wno-undef", "-ldl", "-lm"]

		# Disable GIL if it is disabled in Python
		if sysconfig.get_config_var('Py_GIL_DISABLED'):
			extra_compile_args.append('-DPy_GIL_DISABLED=1')

		if os.getenv("SPECIAL_ARGS") is not None:
			extra_compile_args.extend(os.getenv("SPECIAL_ARGS").split(" "))
		print("Extra compile args: ", extra_compile_args)

		if self.debug:
			if os.name == "nt":
				extra_compile_args.extend(["/Od", "/Zi", "/DEBUG", "/Yd"])
				extra_link_args.extend(["/DEBUG", "/Zi"])
			# Linux rm
			elif os.name == "posix":
				extra_compile_args.extend(["-O0", "-g3"])
				extra_link_args.extend(["-O0", "-g3"])

				# extra_compile_args.extend(["-fsanitize=address", "-fsanitize=undefined"])
				# extra_link_args.extend(["-fsanitize=address", "-fsanitize=undefined"])
			else:
				raise Exception("Unsupported OS")

		if self.extensions is not None:
			for extension in self.extensions:
				extension.extra_compile_args.extend(extra_compile_args)
				extension.extra_link_args.extend(extra_link_args)

		super().run()


# Define the custom extension module
extension = Extension(
	'pytracy',
	['src/pyTracy.cpp'],
	include_dirs=[
		"tracy/public/tracy",
		"pybind11/include",
		"src"
	],
	libraries=['TracyClient']
)

setup(name = 'pytracy',
	version = read_version(),
	cmdclass={
	'build_ext': CMakeBuildExt,
	'sdist': VendoredSdist,
	},
	ext_modules=[extension],
	packages=[],
)
