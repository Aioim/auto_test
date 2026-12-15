"""Native pytest configuration resolver for V5.

This plugin runs inside pytest itself. At ``pytest_configure`` the framework
has already merged its configuration sources and resolved the rootdir; the
plugin records that native result and exits before collection executes.
"""

import json
import os


def _list(config, name):
    try:
        value = config.getini(name)
    except Exception:
        return []
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    if isinstance(value, str):
        return [value] if value else []
    return [str(value)]


def _markers(config):
    markers = []
    for raw in _list(config, "markers"):
        name, separator, description = raw.partition(":")
        name = name.strip()
        if name:
            markers.append(
                {
                    "name": name,
                    "description": description.strip() if separator else "",
                }
            )
    return markers


def pytest_configure(config):
    output = os.environ.get("AUTOTEST_RESOLVE_OUT")
    if output:
        plugin_names = []
        try:
            for name, _plugin in config.pluginmanager.list_name_plugin():
                if isinstance(name, str) and name and not name.startswith("_"):
                    plugin_names.append(name)
        except Exception:
            plugin_names = []
        data = {
            "schemaVersion": 1,
            "rootdir": str(config.rootpath),
            "inipath": str(config.inipath) if config.inipath else None,
            "testpaths": _list(config, "testpaths"),
            "addopts": _list(config, "addopts"),
            "pythonFiles": _list(config, "python_files"),
            "pythonClasses": _list(config, "python_classes"),
            "pythonFunctions": _list(config, "python_functions"),
            "markers": _markers(config),
            "plugins": sorted(set(plugin_names))[:200],
            "invocationArgs": [
                str(item)
                for item in getattr(config, "invocation_params", None).args
            ]
            if getattr(config, "invocation_params", None) is not None
            else [],
        }
        with open(output, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
    import pytest

    pytest.exit("autotest native resolution complete", 0)
