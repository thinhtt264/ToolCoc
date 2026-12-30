"""Map the source tree to the published gametool package."""

import json
from pathlib import Path

from setuptools import find_packages, setup
from setuptools.command.build_py import build_py


class BuildPy(build_py):
    def run(self):
        super().run()
        if not self.editable_mode:
            # PyInstaller embeds Python modules in the executable, unlike .dist-info.
            module = Path(self.build_lib) / "gametool" / "_version.py"
            module.write_text(
                f"__version__ = {self.distribution.get_version()!r}\n", encoding="utf-8"
            )


setup(
    version=json.loads(Path("package.json").read_text(encoding="utf-8"))["version"],
    cmdclass={"build_py": BuildPy},
    package_data={"gametool": ["py.typed"]},
    package_dir={"gametool": "src"},
    packages=["gametool", *(f"gametool.{name}" for name in find_packages("src"))],
)
