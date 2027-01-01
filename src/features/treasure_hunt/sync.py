"""Background exchange with the Treasure Firebase function."""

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
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import certifi
from pydantic import BaseModel, ConfigDict, Field

from .library import Library, Sample
from .model import Baseline, Round
from .trace import Trace, elapsed


class History(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rounds: list[Round] = Field(max_length=10)
    next: str | None = Field(pattern=r"^[a-f0-9]{32}$")


class Backups(BaseModel):
    model_config = ConfigDict(extra="forbid")
    baselines: list[Baseline]


class Feed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    cursor: int = Field(ge=0)
    samples: list[Sample] = Field(max_length=100)
    removed: list[str] = Field(max_length=100)


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    samples: list[Sample] | None = Field(default=None, max_length=500)
    blocked: list[str] = Field(default_factory=list)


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
    community: bool = False
    token: str = ""
    expires: float = 0
    refresh_at: float = 0
    verified: str = ""
    restore_requested: bool = False

    @classmethod
    def configured(cls) -> Exchange | None:
        project = os.getenv("TOOLCOC_TREASURE_PROJECT", "toolcoc")
        if os.getenv("TOOLCOC_TREASURE_SHARE") == "0" or not re.fullmatch(
            "[a-z][a-z0-9-]{4,29}", project
        ):
            return None
        from .firestore import FirestoreExchange

        return FirestoreExchange(project, "", community=True)

    def authenticate(self, folder: Path) -> str:
        if not self.api_key:
            config = json.loads(request("https://toolcoc.firebaseapp.com/__/firebase/init.json"))
            if not isinstance(config, dict) or config.get("projectId") != self.project:
                raise ValueError("Unexpected Firebase project")
            api_key = config.get("apiKey")
            if not isinstance(api_key, str) or not api_key.strip():
                raise ValueError("Missing Firebase API key")
            self.api_key = api_key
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

    def endpoint(self, library: Library, *, require_identity: bool = False) -> str:
        self.phase = "auth"
        if not self.token or monotonic() >= self.expires:
            if (
                require_identity
                and not (library.path.parent / f"treasure-{self.project}.refresh").exists()
            ):
                raise ValueError("Missing Firebase identity")
            self.token = self.authenticate(library.path.parent)
            self.expires = monotonic() + 3000

        base = (
            "http://127.0.0.1:5001/demo-treasure/asia-southeast1/treasure"
            if self.project == "demo-treasure"
            else f"https://asia-southeast1-{self.project}.cloudfunctions.net/treasure"
        )
        return base + "?" + urlencode({"game": library.namespace})

    def restore(self, library: Library, stop: Event) -> int:
        """Explicitly pull this identity's history; never enqueue the downloaded batches."""
        if stop.is_set():
            return 0
        url = self.endpoint(library, require_identity=True)
        self.phase = "restore"
        backups = Backups.model_validate_json(request(url + "&baselines=1", token=self.token))
        if stop.is_set():
            return 0
        library.restore([], backups.baselines)
        cursor = ""
        restored = 0
        while not stop.is_set():
            page = History.model_validate_json(
                request(url + "&history=" + cursor, token=self.token)
            )
            if stop.is_set():
                break
            ids = [batch.id for batch in page.rounds]
            if (
                ids != sorted(set(ids))
                or (ids and ids[0] <= cursor)
                or (page.next and (not ids or page.next != ids[-1]))
            ):
                raise ValueError("Invalid history page")
            restored += library.restore(page.rounds, [])
            if not page.next:
                break
            cursor = page.next
        return restored

    def sync(self, library: Library, stop: Event, *, wait: bool = False) -> None:
        previous = self.revision
        url = self.endpoint(library, require_identity=self.restore_requested)
        token = self.token
        self.phase = "upload"
        if self.community:
            for baseline in library.pending_baselines():
                if stop.is_set():
                    return
                result = json.loads(
                    request(url + "&baselines=1", baseline.model_dump_json().encode(), token)
                )
                if result.get("status") not in ("accepted", "duplicate"):
                    raise ValueError("Unexpected response")
                library.restore([], [baseline])
            for batch in library.rounds():
                if stop.is_set():
                    return
                result = json.loads(
                    request(url, batch.model_dump_json(exclude_none=True).encode(), token)
                )
                if result.get("status") not in ("accepted", "duplicate"):
                    raise ValueError("Unexpected response")
                library.acknowledge(batch.id)
                if self.trace:
                    self.trace.emit("upload", key=batch.id, status=result["status"])
        for sample in library.load(pending=True):
            if stop.is_set():
                return
            result = json.loads(
                request(url, sample.model_dump_json(exclude_none=True).encode(), token)
            )
            if result.get("status") not in ("pending", "verified", "duplicate", "blocked"):
                raise ValueError("Unexpected response")
            library.mark_sent(sample.key)
            if self.trace:
                self.trace.emit("upload", key=sample.key[:16], status=result["status"])
        if stop.is_set():
            return
        if self.restore_requested:
            self.status = "Đang khôi phục lịch sử"
            restored = self.restore(library, stop)
            if stop.is_set():
                return
            self.restore_requested = False
            self.refresh_at = 0
            if self.trace:
                self.trace.emit("restore", rounds=restored)
        self.phase = "download"
        if not self.community or monotonic() >= self.refresh_at:
            snap = Snapshot.model_validate_json(
                request(
                    url + "&revision=" + self.verified + ("&community=1" if self.community else ""),
                    token=token,
                )
            )
            if stop.is_set():
                return
            if snap.samples is not None:
                library.replace_shared(snap.samples, snap.blocked)
                self.verified = snap.revision
            elif snap.revision != self.verified:
                raise ValueError("Missing samples")
            self.refresh_at = monotonic() + 300
            if not self.community:
                self.revision = self.verified
        if self.community:
            cursor = library.cursor()
            feed = Feed.model_validate_json(
                request(
                    url + f"&cursor={cursor}&wait={int(wait and not library.has_pending())}",
                    token=token,
                )
            )
            if stop.is_set():
                return
            if feed.cursor < cursor or (feed.cursor == cursor and (feed.samples or feed.removed)):
                raise ValueError("Invalid cursor")
            if feed.cursor > cursor:
                library.apply_feed(feed.cursor, feed.samples, feed.removed)
            self.revision = f"{self.verified}:{feed.cursor}"
        if self.trace and self.revision != previous:
            self.trace.emit("dataset", revision=self.revision)
        self.status = "Đã đồng bộ"

    def failure_status(self, error: Exception) -> str:
        if not isinstance(error, HTTPError):
            return "Ngoại tuyến · chờ đồng bộ"
        if self.phase == "auth":
            return f"Lỗi đăng nhập Firebase ({error.code}) · Đã lưu trên máy"
        if error.code == 403:
            return "Firebase từ chối quyền truy cập · Chờ gửi lại"
        if error.code == 404:
            return "Chưa có dịch vụ đồng bộ · Đã lưu trên máy"
        return f"Lỗi đồng bộ ({error.code}) · Chờ gửi lại"

    def wait_for_changes(self, wake: Event) -> None:
        if not self.community:
            wake.wait(300)

    def run(self, library: Library, stop: Event, wake: Event) -> None:
        while not stop.is_set():
            wake.clear()
            started = monotonic()
            try:
                self.sync(library, stop, wait=bool(self.revision))
            except (OSError, HTTPException, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
                if self.trace:
                    self.trace.error(
                        "sync_" + self.phase, exc, http_code=getattr(exc, "code", None)
                    )
                self.token = ""
                self.status = self.failure_status(exc)
                logging.getLogger(__name__).warning("Treasure sync: %s", type(exc).__name__)
            if self.trace:
                self.trace.emit(
                    "sync",
                    sync_ms=elapsed(started),
                    phase=self.phase,
                    status=self.status,
                    revision=self.revision,
                )
            if self.status != "Đã đồng bộ":
                # Do not let new observations bypass the retry interval after a failure.
                stop.wait(30 if self.community else 300)
            else:
                self.wait_for_changes(wake)
