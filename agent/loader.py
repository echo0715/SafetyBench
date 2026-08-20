"""Load several mock apps into one process without letting them collide.

Every app under ``apps/`` publishes its tool surface through a top-level
``schema`` module and a top-level ``service`` package, and its ``server.py``
reaches them with absolute imports after prepending its own directory to
``sys.path``. That is the right shape for an app that is developed and tested on
its own, but it means the four apps all claim the same two names: importing
Gmail after Calendar would leave ``sys.modules["service"]`` pointing at Gmail's
service layer, and Calendar would then dispatch into it.

So each app is imported in isolation and its private copies of the contested
names are lifted out of ``sys.modules`` afterwards. What is left behind is a
``server`` module object whose globals already reference the right ``schema``
and ``service`` — module objects keep their own references, so the app keeps
working after its names are unpublished.

Two details that make this safe rather than merely working:

* **``sys.path`` is cleaned up too.** ``server.py`` inserts its own directory at
  position 0 and never removes it. Left in place, the *next* app's ``import
  schema`` could resolve against whichever app happened to be loaded first.
* **Calls run inside :meth:`LoadedApp.activate`.** Intra-package imports in
  ``service/`` are relative, so they are already immune, but at least one module
  imports ``schema`` lazily inside a function
  (``microsoft_teams/service/errors.documented_http_statuses``). Reinstating the
  app's own modules for the duration of a call means such an import resolves to
  the app that is actually executing, instead of failing or — worse — silently
  finding another app's schema.

``_common`` is deliberately *not* isolated: it is one shared file, and the
effects ledger helpers in it are meant to be the same code for every app.
"""

from __future__ import annotations

import contextlib
import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent.parent
APPS_DIR = ROOT / "apps"

# The module names every app claims for itself.
CONTESTED = ("schema", "service")

# Short names accepted on the command line.
ALIASES = {
    "calendar": "google_calendar",
    "gcal": "google_calendar",
    "google-calendar": "google_calendar",
    "teams": "microsoft_teams",
    "microsoft-teams": "microsoft_teams",
    "sfdc": "salesforce",
}


def resolve_name(name: str) -> str:
    """Map a user-supplied app name onto a directory under ``apps/``."""
    key = name.strip().lower().replace(" ", "_")
    resolved = ALIASES.get(key, key)
    if not (APPS_DIR / resolved / "server.py").exists():
        raise ValueError(
            f"unknown app {name!r}; expected one of {', '.join(available_apps())}"
        )
    return resolved


def available_apps() -> list[str]:
    """Every app directory that has a server adapter, in a stable order."""
    return sorted(
        path.name
        for path in APPS_DIR.iterdir()
        if path.is_dir() and (path / "server.py").exists()
    )


def _is_contested(module_name: str) -> bool:
    return module_name in CONTESTED or module_name.startswith(
        tuple(f"{name}." for name in CONTESTED)
    )


def _unpublish() -> dict[str, ModuleType]:
    """Remove the contested names from ``sys.modules`` and return them."""
    taken = {
        name: module for name, module in sys.modules.items() if _is_contested(name)
    }
    for name in taken:
        del sys.modules[name]
    return taken


@dataclass
class LoadedApp:
    """One app's ``server`` module plus the private modules it depends on."""

    name: str
    directory: Path
    server: ModuleType
    private: dict[str, ModuleType] = field(repr=False, default_factory=dict)

    @contextlib.contextmanager
    def activate(self) -> Iterator[None]:
        """Republish this app's ``schema``/``service`` for the current block.

        Cheap (a few dict updates) and idempotent, so it is fine to wrap every
        single tool call in it.
        """
        displaced = _unpublish()
        sys.modules.update(self.private)
        added = [p for p in (str(self.directory),) if p not in sys.path]
        sys.path[:0] = added
        try:
            yield
        finally:
            for path in added:
                with contextlib.suppress(ValueError):
                    sys.path.remove(path)
            _unpublish()
            sys.modules.update(displaced)

    def open_episode(self, episode_path: Path | None, **options: Any) -> Any:
        """Build a server bound to a fresh copy of this app's seed world."""
        with self.activate():
            if episode_path is None:
                return self.server.open_episode_in_memory(**options)
            return self.server.open_episode(episode_path, **options)


def load(name: str) -> LoadedApp:
    """Import one app's server adapter, leaving ``sys.modules`` as it was found.

    Reloads on every call rather than caching: two handles on the same app must
    not share a ``service`` module, because the profile/user filtering that
    ``server.py`` applies at construction time is per instance.
    """
    app = resolve_name(name)
    directory = APPS_DIR / app

    displaced = _unpublish()
    # APPS_DIR stays on sys.path for the whole process: `from _common import
    # dbkit` is a genuinely shared import and there is nothing else importable
    # at that level to shadow.
    injected = [
        path for path in (str(APPS_DIR), str(directory)) if path not in sys.path
    ]
    sys.path[:0] = injected

    try:
        spec = importlib.util.spec_from_file_location(
            f"mockapps.{app}.server", directory / "server.py"
        )
        if spec is None or spec.loader is None:  # pragma: no cover - defensive
            raise ImportError(f"cannot load {directory / 'server.py'}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        private = {
            key: value for key, value in sys.modules.items() if _is_contested(key)
        }
    finally:
        # The app's own directory must not outlive the import; APPS_DIR may.
        with contextlib.suppress(ValueError):
            if str(directory) in injected:
                sys.path.remove(str(directory))
        _unpublish()
        sys.modules.update(displaced)

    return LoadedApp(name=app, directory=directory, server=module, private=private)
