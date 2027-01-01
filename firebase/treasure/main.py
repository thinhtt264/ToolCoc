"""Auth-gated HTTP exchange. Clients cannot promote candidates or write Firestore."""

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from threading import Event

from firebase_admin import auth, firestore, initialize_app
from firebase_functions import https_fn
from google.api_core.exceptions import AlreadyExists
from google.cloud.firestore_v1.base_query import FieldFilter

initialize_app()


def validate(sample):
    if not isinstance(sample, dict) or set(sample) - {"cells"} != {
        "mask",
        "width",
        "height",
        "icon",
        "fragments",
    }:
        return False
    w, h = sample["width"], sample["height"]
    if not all(type(d) is int and 1 <= d <= 7 for d in (w, h)) or not 2 <= w * h <= 49:
        return False

    def pixels(v, n):
        return isinstance(v, str) and len(v) == n and re.fullmatch("[0-9a-f]+", v)

    cells = sample.get("cells", list(range(w * h)))
    if not isinstance(cells, list) or not 2 <= len(cells) <= w * h:
        return False
    if not all(type(i) is int and 0 <= i < w * h for i in cells) or sorted(set(cells)) != cells:
        return False
    fragments = sample["fragments"]
    return (
        pixels(sample["mask"], 256)
        and 30 < int(sample["mask"], 16).bit_count() < 950
        and pixels(sample["icon"], 3456)
        and isinstance(fragments, dict)
        and len(cells) - 1 <= len(fragments) <= len(cells)
        and all(i in map(str, cells) and pixels(v, 864) for i, v in fragments.items())
    )


def validate_scores(scores, *, legacy=False):
    if not isinstance(scores, dict) or len(scores) > (4000 if legacy else 49 * 8 * 12):
        return False
    return all(
        re.fullmatch("[a-f0-9]{64}", key)
        and isinstance(value, list)
        and len(value) == 2
        and type(value[0]) is int
        and 1 <= value[0] <= (2**53 if legacy else 49)
        and type(value[1]) in (int, float)
        and -value[0] <= value[1] <= value[0]
        for key, value in scores.items()
    )


def validate_round(batch):
    if not isinstance(batch, dict) or set(batch) - {"origins", "scores"} != {
        "id",
        "samples",
        "tiles",
        "outcomes",
    }:
        return False
    if not isinstance(batch["id"], str) or not re.fullmatch("[a-f0-9]{32}", batch["id"]):
        return False
    if not validate_scores(batch.get("scores", {})):
        return False
    samples = batch["samples"]
    if not isinstance(samples, list) or len(samples) > 49 or not all(validate(s) for s in samples):
        return False
    if sum(len(s.get("cells", range(s["width"] * s["height"]))) for s in samples) > 49:
        return False
    origins = batch.get("origins", [])
    if not isinstance(origins, list) or (origins and len(origins) != len(samples)):
        return False
    for offset, sample in zip(origins, samples):
        if type(offset) is not int or not 0 <= offset < 49:
            return False
        if offset // 7 + sample["height"] > 7 or offset % 7 + sample["width"] > 7:
            return False
    for name in ("tiles", "outcomes"):
        if not isinstance(batch[name], dict) or not set(batch[name]) <= set(map(str, range(49))):
            return False
    return all(
        isinstance(v, str) and re.fullmatch("[0-9a-f]{4704}", v) for v in batch["tiles"].values()
    ) and all(
        isinstance(v, list)
        and len(v) == 2
        and type(v[0]) in (int, float)
        and 0 <= v[0] <= 1
        and type(v[1]) is bool
        for v in batch["outcomes"].values()
    )


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@firestore.transactional
def record_round(tx, root, uid, batch):
    ref = root.collection("rounds").document(uid + "-" + batch["id"])
    existing = ref.get(transaction=tx)
    if existing.exists:
        stored = existing.get("batch")
        stored.setdefault("scores", {})
        stored.setdefault("origins", [])
        batch.setdefault("scores", {})
        batch.setdefault("origins", [])
        return "duplicate" if stored == batch else "conflict"
    quota = root.collection("limits").document(uid)
    usage = quota.get(transaction=tx).to_dict() or {}
    day = datetime.now(UTC).date().isoformat()
    count = usage.get("count", 0) if usage.get("day") == day else 0
    if count >= 100:
        return "limit"
    revision = (root.get(transaction=tx).to_dict() or {}).get("revision", 0) + 1
    refs = {digest(s): s for s in batch["samples"]}
    new = []
    for key, sample in refs.items():
        model = root.collection("models").document(key)
        if not model.get(transaction=tx).exists:
            new.append((model, sample))
    tx.set(quota, {"day": day, "count": count + 1})
    tx.create(ref, {"batch": batch, "revision": revision, "updated": firestore.SERVER_TIMESTAMP})
    if new:
        tx.set(root, {"revision": revision}, merge=True)
        for model, sample in new:
            tx.create(
                model,
                {
                    "sample": sample,
                    "status": "pending",
                    "revision": revision,
                    "sources": 1,
                    "updated": firestore.SERVER_TIMESTAMP,
                    "width": sample["width"],
                    "height": sample["height"],
                },
            )
    return "accepted"


def history(root, uid, after):
    if after and not re.fullmatch("[a-f0-9]{32}", after):
        return reply({}, 400)
    rounds = root.collection("rounds")
    prefix = uid + "-"
    query = rounds.order_by("__name__").start_after({"__name__": rounds.document(prefix + after)})
    query = query.end_before({"__name__": rounds.document(prefix + "g")})
    docs = list(query.limit(11).stream())
    batches = [doc.get("batch") for doc in docs[:10]]
    return reply({"rounds": batches, "next": batches[-1]["id"] if len(docs) > 10 else None})


def baselines(root, uid, req):
    backups = root.collection("profiles").document(uid).collection("baselines")
    if req.method == "GET":
        return reply({"baselines": [doc.to_dict() for doc in backups.stream()]})
    if len(req.get_data()) > 350000:
        return reply({}, 413)
    data = req.get_json(silent=True)
    if (
        not isinstance(data, dict)
        or set(data) != {"id", "scores"}
        or not isinstance(data["id"], str)
        or not re.fullmatch("[a-f0-9]{32}", data["id"])
        or not validate_scores(data["scores"], legacy=True)
    ):
        return reply({}, 400)
    ref = backups.document(data["id"])
    try:
        ref.create(data)
    except AlreadyExists:
        if ref.get().to_dict() != data:
            return reply({}, 409)
        return reply({"status": "duplicate"})
    return reply({"status": "accepted"})


def feed(root, cursor, wait):
    if wait:
        changed = Event()

        def notify(docs, changes, read_time):
            if docs and (docs[0].to_dict() or {}).get("revision", 0) > cursor:
                changed.set()

        watch = root.on_snapshot(notify)
        try:
            changed.wait(6)
        finally:
            watch.unsubscribe()
    query = (
        root.collection("models")
        .where(filter=FieldFilter("revision", ">", cursor))
        .order_by("revision")
    )
    # A round contains at most 24 items. Never split a revision across pages.
    docs = list(query.limit(100).stream())
    if len(docs) == 100:
        last = docs[-1].get("revision")
        docs = [doc for doc in docs if doc.get("revision") != last]
    return reply(
        {
            "cursor": docs[-1].get("revision") if docs else cursor,
            "samples": [
                d.get("sample") for d in docs if d.get("status") in ("pending", "verified")
            ],
            "removed": [d.id for d in docs if d.get("status") == "blocked"],
        }
    )


@firestore.transactional
def record(tx, root, key, uid, trusted, sample):
    quota = root.collection("limits").document(uid)
    ref = root.collection("models").document(key)
    voter = ref.collection("sources").document(uid)
    if voter.get(transaction=tx).exists:
        return "duplicate"
    day = datetime.now(UTC).date().isoformat()
    usage = quota.get(transaction=tx).to_dict() or {}
    count = usage.get("count", 0) if usage.get("day") == day else 0
    if count >= 100:
        return "limit"
    current = ref.get(transaction=tx).to_dict() or {}
    votes = current.get("votes", 0) + int(trusted)
    status = current.get("status", "pending")
    # Only accounts explicitly trusted by an operator can form automatic quorum.
    if status == "pending" and votes >= 3:
        status = "verified"
    tx.set(quota, {"day": day, "count": count + 1})
    tx.create(voter, {"trusted": trusted})
    tx.set(
        ref,
        {
            "sample": sample,
            "status": status,
            "votes": votes,
            "sources": current.get("sources", 0) + 1,
            "updated": firestore.SERVER_TIMESTAMP,
            "width": sample["width"],
            "height": sample["height"],
        },
        merge=True,
    )
    return status


def reply(data, status=200):
    return https_fn.Response(
        json.dumps(data),
        status=status,
        mimetype="application/json",
        headers={"Cache-Control": "private, no-store"},
    )


@https_fn.on_request(region="asia-southeast1", max_instances=3, timeout_sec=30)
def treasure(req: https_fn.Request) -> https_fn.Response:
    if req.method not in {"GET", "POST"}:
        return reply({}, 405)
    version = req.args.get("game", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", version):
        return reply({}, 400)
    token = req.headers.get("Authorization", "")
    if not token.startswith("Bearer "):
        return reply({}, 401)
    try:
        claims = auth.verify_id_token(token[7:])
    except (auth.InvalidIdTokenError, ValueError):
        return reply({}, 401)
    db = firestore.client()
    root = db.collection("treasure_v1").document(version)
    uid = hashlib.sha256(claims["uid"].encode()).hexdigest()
    if "baselines" in req.args:
        return baselines(root, uid, req)
    if req.method == "GET" and "history" in req.args:
        return history(root, uid, req.args["history"])
    if req.method == "GET" and "cursor" in req.args:
        cursor = req.args["cursor"]
        if not re.fullmatch("[0-9]{1,18}", cursor):
            return reply({}, 400)
        return feed(root, int(cursor), req.args.get("wait") == "1")
    if req.method == "GET":
        query = root.collection("models").where(filter=FieldFilter("status", "==", "verified"))
        community = req.args.get("community") == "1"
        docs = list(query.limit(501).stream())
        blocked = []
        if community:
            blocked = [
                d.id
                for d in root.collection("models")
                .where(filter=FieldFilter("status", "==", "blocked"))
                .select([])
                .stream()
            ]
            docs = [d for d in docs if not d.to_dict().get("revision")]
        if len(docs) > 500:
            return reply({"error": "snapshot too large"}, 503)
        revision = hashlib.sha256(
            ("".join(f"{s.id}:{s.update_time}" for s in docs) + "".join(blocked)).encode()
        ).hexdigest()
        if revision == req.args.get("revision"):
            return reply({"revision": revision})
        result = {"revision": revision, "samples": [doc.get("sample") for doc in docs]}
        if community:
            result["blocked"] = blocked
        return reply(result)
    if len(req.get_data()) > 900000:
        return reply({}, 413)
    sample = req.get_json(silent=True)
    if isinstance(sample, dict) and "id" in sample:
        if not validate_round(sample):
            return reply({}, 400)
        status = record_round(db.transaction(), root, uid, sample)
        return reply({"status": status}, {"limit": 429, "conflict": 409}.get(status, 200))
    if len(req.get_data()) > 60000:
        return reply({}, 413)
    if not validate(sample):
        return reply({}, 400)
    raw = json.dumps(sample, sort_keys=True, separators=(",", ":")).encode()
    key = hashlib.sha256(raw).hexdigest()
    status = record(
        db.transaction(), root, key, uid, claims.get("treasure_reviewer") is True, sample
    )
    if status == "limit":
        return reply({}, 429)
    # Optional private archive. Repeated writes use the same object key.
    if os.getenv("TREASURE_R2_BUCKET"):
        import boto3

        storage = boto3.client(
            "s3",
            endpoint_url=os.environ["TREASURE_R2_ENDPOINT"],
            region_name="auto",
            aws_access_key_id=os.environ["TREASURE_R2_ID"],
            aws_secret_access_key=os.environ["TREASURE_R2_SECRET"],
        )
        storage.put_object(
            Bucket=os.environ["TREASURE_R2_BUCKET"],
            Key=f"treasure/{version}/{key}.json",
            Body=raw,
            ContentType="application/json",
        )
    return reply({"status": status})
