"""Opt-in, background-only exchange with the Treasure Firebase function."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import ssl
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from threading import Event
from time import monotonic
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import certifi
from pydantic import BaseModel, ConfigDict, Field

from .library import Library, Sample
from .trace import Trace, elapsed


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    samples: list[Sample] | None = Field(default=None, max_length=500)


def request(url: str, body: bytes | None = None, token: str = "", *, form: bool = False) -> bytes:
    headers = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(url, data=body, headers=headers)
    with urlopen(
        req, timeout=10, context=ssl.create_default_context(cafile=certifi.where())
    ) as response:
        return bytes(response.read(10_000_001))


@dataclass
class Exchange:
    project: str
    api_key: str
    revision: str = ""
    status: str = "Chờ đồng bộ"
    trace: Trace | None = None
    phase: str = "idle"

    @classmethod
    def configured(cls) -> Exchange | None:
        project = os.getenv("TOOLCOC_TREASURE_PROJECT", "")
        key = os.getenv("TOOLCOC_TREASURE_API_KEY", "")
        if not (
            os.getenv("TOOLCOC_TREASURE_SHARE") == "1"
            and os.getenv("TOOLCOC_TREASURE_BUILD")
            and re.fullmatch("[a-z][a-z0-9-]{4,29}", project)
            and key
        ):
            return None
        return cls(project, key)

    def authenticate(self, folder: Path) -> str:
        key = urlencode({"key": self.api_key})
        auth = "http://127.0.0.1:9099/" if self.project == "demo-treasure" else "https://"
        path = folder / f"treasure-{self.project}.refresh"
        if path.exists():
            data = urlencode({"grant_type": "refresh_token", "refresh_token": path.read_text()})
            response = json.loads(
                request(
                    auth + "securetoken.googleapis.com/v1/token?" + key, data.encode(), form=True
                )
            )
            refresh = response["refresh_token"]
            token = response["id_token"]
        else:
            response = json.loads(
                request(
                    auth + "identitytoolkit.googleapis.com/v1/accounts:signUp?" + key,
                    b'{"returnSecureToken":true}',
                )
            )
            refresh = response["refreshToken"]
            token = response["idToken"]
        tmp = path.with_suffix(".tmp")
        tmp.touch(mode=0o600)
        tmp.write_text(refresh)
        tmp.replace(path)
        return str(token)

    def sync(self, library: Library, stop: Event) -> None:
        self.phase = "auth"
        token = self.authenticate(library.path.parent)
        base = (
            "http://127.0.0.1:5001/demo-treasure/asia-southeast1/treasure"
            if self.project == "demo-treasure"
            else f"https://asia-southeast1-{self.project}.cloudfunctions.net/treasure"
        )
        url = base + "?" + urlencode({"game": library.namespace})
        self.phase = "upload"
        for sample in library.load(pending=True):
            if stop.is_set():
                return
            result = json.loads(request(url, sample.model_dump_json().encode(), token))
            if result.get("status") not in ("pending", "verified", "duplicate", "blocked"):
                raise ValueError("Unexpected response")
            library.mark_sent(sample.key)
            if self.trace:
                self.trace.emit("upload", key=sample.key[:16], status=result["status"])
        if stop.is_set():
            return
        self.phase = "download"
        snap = Snapshot.model_validate_json(
            request(url + "&revision=" + self.revision, token=token)
        )
        if stop.is_set():
            return
        if snap.samples is not None:
            library.replace_shared(snap.samples)
            self.revision = snap.revision
            if self.trace:
                self.trace.emit("dataset", revision=self.revision, models=len(snap.samples))
        elif snap.revision != self.revision:
            raise ValueError("Missing samples")
        self.status = "Đã đồng bộ"

    def run(self, library: Library, stop: Event, wake: Event) -> None:
        while not stop.is_set():
            wake.clear()
            started = monotonic()
            try:
                self.sync(library, stop)
            except (OSError, HTTPException, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
                if self.trace:
                    self.trace.error(
                        "sync_" + self.phase, exc, http_code=getattr(exc, "code", None)
                    )
                self.status = "Ngoại tuyến · chờ đồng bộ"
                logging.getLogger(__name__).warning("Treasure sync: %s", type(exc).__name__)
            if self.trace:
                self.trace.emit(
                    "sync",
                    sync_ms=elapsed(started),
                    phase=self.phase,
                    status=self.status,
                    revision=self.revision,
                )
            wake.wait(300)
