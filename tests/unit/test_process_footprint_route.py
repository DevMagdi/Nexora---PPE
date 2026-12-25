"""The module that answers "how much memory is this process using" imports.

A route module that raises on import takes the whole application with it. Uvicorn imports
app.main, app.main builds the routers, and the process exits before it serves a single
request: the deploy goes red with "Exited with status 1 while running your code" and nothing
in the service says which line did it. That is how this route first shipped, with a role
dependency whose name was never imported.

Importing the module is the smallest test that fails the same way a deploy does, and it needs
no database, no model and no network.
"""

from __future__ import annotations


def test_meta_router_imports_and_exposes_the_process_footprint():
    from app.api.routes import meta

    paths = {route.path for route in meta.router.routes}
    assert "/meta/process" in paths


def test_every_route_module_imports():
    import importlib
    import pkgutil

    import app.api.routes as package

    for module in pkgutil.iter_modules(package.__path__):
        importlib.import_module(f"{package.__name__}.{module.name}")
