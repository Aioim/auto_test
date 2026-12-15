"""Host-owned pytest launcher for V5.

Loaded from an absolute path in the state directory. It intentionally mimics
``python -m pytest`` by putting the current directory on ``sys.path`` before
invoking pytest; the plugin is loaded by absolute path under a private module
name so project modules cannot shadow it. The host's built-in capability plugin
is loaded the same way when ``AUTOTEST_V5_BUILTIN_PLUGIN`` is set.
"""

import importlib.util
import os
import sys


def _load_plugin(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("unable to load host pytest plugin: " + path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main():
    if len(sys.argv) < 2:
        raise SystemExit(2)
    plugin_path = sys.argv[1]
    args = sys.argv[2:]
    cwd = os.getcwd()
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    import pytest

    plugin = _load_plugin(plugin_path, "_autotest_v5_plugin")
    plugins = [plugin]
    builtin_path = os.environ.get("AUTOTEST_V5_BUILTIN_PLUGIN", "").strip()
    if builtin_path:
        plugins.append(_load_plugin(builtin_path, "_autotest_v5_builtin"))
    raise SystemExit(pytest.main(args, plugins=plugins))


if __name__ == "__main__":
    main()
