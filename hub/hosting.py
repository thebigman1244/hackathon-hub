"""Exact HTTPS access profiles for one coordinator. Never probe a user-provided URL."""

import platform
import re
from contextvars import ContextVar
from threading import Lock
from urllib.parse import urlsplit

from .store import now

_route = ContextVar("hub_request_origin", default=None)


def current_mcp(default_url):
    origin = _route.get()
    return origin + "/mcp" if origin else default_url


class AccessPaths:
    def __init__(self, config):
        primary = config.public_url.rstrip("/")
        self.paths = {
            "cloudflare": config.cloudflare_url,
            "zerotier": config.zerotier_url,
            "lan": config.lan_url,
        }
        self.origins = {urlsplit(primary).netloc.lower(): primary}
        sites = {urlsplit(primary).hostname: primary}
        self.last = {}
        self.lock = Lock()
        for name, value in self.paths.items():
            if not value:
                continue
            origin = value.removesuffix("/")
            parts = urlsplit(origin)
            if (
                config.demo
                or not primary.startswith("https://")
                or not origin.startswith("https://")
                or not re.fullmatch(r"https://[a-z0-9][a-z0-9.-]*(?::[0-9]{1,5})?", origin)
                or parts.port in (0, 443)
                or ".." in origin
                or not parts.hostname
                or parts.hostname in {"localhost", "127.0.0.1"}
            ):
                raise ValueError(f"Use a canonical HTTPS origin for {name} and a live HTTPS primary")
            if origin in [v for k, v in self.paths.items() if k != name]:
                raise ValueError("Assign distinct origins to each network path")
            if sites.get(parts.hostname, origin) != origin:
                raise ValueError("Use separate DNS names for routes so browser sessions stay isolated")
            sites[parts.hostname] = origin
            self.paths[name] = origin
            self.origins[parts.netloc] = origin

    def begin(self, host):
        return _route.set(self.origins.get(host.lower()))

    def end(self, token):
        _route.reset(token)

    def observe(self):
        origin = _route.get()
        if origin in self.paths.values() and origin:
            with self.lock:
                self.last[origin] = now()

    def report(self, store):
        with self.lock:
            routes = [
                dict(
                    id=key,
                    configured=bool(value),
                    current=bool(value and _route.get() == value),
                    last_request=self.last.get(value),
                )
                for key, value in self.paths.items()
            ]
        return dict(
            macos=platform.system() == "Darwin",
            database_ready=store.ready(),
            checked_at=now(),
            routes=routes,
        )
