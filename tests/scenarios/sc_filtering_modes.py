"""Folder filtering: boundaries, the three categories and module names."""

import sys
import tempfile
from pathlib import Path

from _flush import WORK, hold

import pytracy

root = Path(tempfile.mkdtemp())
for module, folder in (
	("app", root / "app"),
	("app2", root / "app2"),
	("package", root / "site-packages"),
):
	folder.mkdir()
	(folder / f"{module}.py").write_text(f"def in_{module}():\n\tsum(range(200))\n")
	sys.path.append(str(folder))

import app
import app2
import package

def after_ignoring_user():
	sum(WORK)
	pass

def filtered_then_traced():
	sum(WORK)
	pass

def traced_then_filtered():
	sum(WORK)
	pass

def call_filtered(function, filtered):
	pytracy.set_filtered_out_folders([__file__] if filtered else [])
	for _ in range(3):
		function()

if __name__ == "__main__":
	pytracy.enable_tracing(True)

	pytracy.set_filtered_out_folders([str(root / "app")])
	app.in_app()
	app2.in_app2()

	pytracy.set_filtering_mode(True, False, True)
	package.in_package()
	after_ignoring_user()

	# The same functions under changing filters: what the interpreter was told
	# to stop reporting has to come back.
	call_filtered(filtered_then_traced, True)
	call_filtered(filtered_then_traced, False)
	call_filtered(traced_then_filtered, False)
	call_filtered(traced_then_filtered, True)

	hold()
