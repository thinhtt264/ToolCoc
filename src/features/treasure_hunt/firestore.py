"""Direct Firestore transport for public Treasure Hunt sample contributions."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from threading import Event
from time import monotonic
from typing import Any
from urllib.error import HTTPError

from pydantic import TypeAdapter

from .library import Library
from .model import Sample
from .sync import Exchange, request


@dataclass
class FirestoreExchange(Exchange):
    @property
    def database(self) -> str:
        return f"projects/{self.project}/databases/(default)/documents"

    def call(self, path: str, data: dict[str, Any] | None = None) -> Any:
        host = (
            "http://127.0.0.1:8088"
            if self.project == "demo-treasure"
            else "https://firestore.googleapis.com"
        )
        return json.loads(
            request(
                f"{host}/v1/{self.database}{path}",
                json.dumps(data, separators=(",", ":")).encode() if data is not None else None,
            )
        )

    def publish(self, root: str, batch_id: str, samples: list[Sample]) -> None:
        path = f"{root}/contributions/{batch_id}"
        payload = json.dumps([s.model_dump(mode="json") for s in samples], separators=(",", ":"))
        write = {
            "update": {
                "name": self.database + path,
                "fields": {"payload": {"stringValue": payload}},
            },
            "currentDocument": {"exists": False},
            "updateTransforms": [{"fieldPath": "createdAt", "setToServerValue": "REQUEST_TIME"}],
        }
        try:
            self.call(":commit", {"writes": [write]})
        except HTTPError as error:
            if error.code not in (403, 409):
                raise
            try:
                saved = self.call(path)["fields"]["payload"]["stringValue"]
            except HTTPError as lookup:
                if lookup.code in (403, 404):
                    raise error from lookup
                raise
            if saved != payload:
                raise ValueError("Conflicting contribution") from error

    def query(self, root: str, query: dict[str, Any]) -> list[dict[str, Any]]:
        records = self.call(root + ":runQuery", {"structuredQuery": query})
        if not isinstance(records, list):
            raise TypeError("Invalid Firestore response")
        return [row["document"] for row in records if "document" in row]

    def restore(self, library: Library, stop: Event) -> int:
        raise ValueError("Private history is stored in SQLite")

    def download(self, root: str, library: Library, stop: Event) -> None:
        if monotonic() >= self.refresh_at:
            curated = self.query(
                root,
                {
                    "from": [{"collectionId": "models"}],
                    "where": {
                        "fieldFilter": {
                            "field": {"fieldPath": "status"},
                            "op": "EQUAL",
                            "value": {"stringValue": "verified"},
                        }
                    },
                    "limit": 500,
                },
            )
            if stop.is_set():
                return
            library.replace_shared(
                [
                    Sample.model_validate_json(json.dumps(decode(d["fields"]["sample"])))
                    for d in curated
                ]
            )
            self.verified = hashlib.sha256(
                "".join(f"{d['name']}:{d['updateTime']}\n" for d in curated).encode()
            ).hexdigest()
            self.refresh_at = monotonic() + 300
        previous = library.firestore_cursor()
        query: dict[str, Any] = {
            "from": [{"collectionId": "contributions"}],
            "orderBy": [
                {"field": {"fieldPath": name}, "direction": "ASCENDING"}
                for name in ("createdAt", "__name__")
            ],
            "limit": 20,
        }
        if previous:
            created, name = previous
            query["startAt"] = {
                "values": [{"timestampValue": created}, {"referenceValue": name}],
                "before": False,
            }
        docs = self.query(root, query)
        if stop.is_set():
            return
        cursor = previous
        if docs:
            last = docs[-1]
            samples = []
            adapter = TypeAdapter(list[Sample])
            for doc in docs:
                try:
                    samples.extend(adapter.validate_json(doc["fields"]["payload"]["stringValue"]))
                except (KeyError, TypeError, ValueError):
                    if self.trace:
                        self.trace.emit("sample_rejected", reason="invalid_contribution")
            cursor = (last["fields"]["createdAt"]["timestampValue"], last["name"])
            library.import_contributions(previous, cursor, samples)
        self.revision = f"{self.verified}:{cursor!s}"

    def sync(self, library: Library, stop: Event, *, wait: bool = False) -> None:
        previous = self.revision
        if stop.is_set():
            return
        if not re.fullmatch("[A-Za-z0-9_-]{1,48}", library.namespace):
            raise ValueError("Invalid build")
        root = f"/treasure_v1/{library.namespace}"
        self.phase = "upload"
        for batch in library.rounds():
            if stop.is_set():
                return
            self.publish(root, batch.id, batch.samples)
            library.acknowledge(batch.id)
            if self.trace:
                self.trace.emit("upload", key=batch.id, status="accepted")
        for sample in library.load(pending=True):
            if stop.is_set():
                return
            self.publish(root, sample.key[:32], [sample])
            library.mark_sent(sample.key)
        if stop.is_set():
            return
        self.phase = "download"
        self.download(root, library, stop)
        if self.trace and self.revision != previous:
            self.trace.emit("dataset", revision=self.revision)
        self.status = "Đã đồng bộ"

    def wait_for_changes(self, wake: Event) -> None:
        wake.wait(10)


def decode(value: dict[str, Any]) -> object:
    """Decode Firestore's existing curated model documents."""
    if "mapValue" in value:
        return {key: decode(v) for key, v in value["mapValue"].get("fields", {}).items()}
    if "arrayValue" in value:
        return [decode(v) for v in value["arrayValue"].get("values", [])]
    if "integerValue" in value:
        return int(value["integerValue"])
    return str(value["stringValue"])
