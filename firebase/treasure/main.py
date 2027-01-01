"""Auth-gated HTTP exchange. Clients cannot promote candidates or write Firestore."""

import hashlib
import json
import os
import re
from datetime import UTC, datetime

from firebase_admin import auth, firestore, initialize_app
from firebase_functions import https_fn
from google.cloud.firestore_v1.base_query import FieldFilter

initialize_app()


def validate(sample):
    if not isinstance(sample, dict) or set(sample) != {
        "mask",
        "width",
        "height",
        "icon",
        "fragments",
    }:
        return False
    w, h = sample["width"], sample["height"]
    if not all(type(d) is int and 1 <= d <= 7 for d in (w, h)) or not 2 <= w * h <= 16:
        return False

    def pixels(v, n):
        return isinstance(v, str) and len(v) == n and re.fullmatch("[0-9a-f]+", v)

    fragments = sample["fragments"]
    return (
        pixels(sample["mask"], 256)
        and 30 < int(sample["mask"], 16).bit_count() < 950
        and pixels(sample["icon"], 3456)
        and isinstance(fragments, dict)
        and w * h - 1 <= len(fragments) <= w * h
        and all(i in map(str, range(w * h)) and pixels(v, 864) for i, v in fragments.items())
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
    if req.method == "GET":
        query = root.collection("models").where(filter=FieldFilter("status", "==", "verified"))
        docs = list(query.limit(501).stream())
        if len(docs) > 500:
            return reply({"error": "snapshot too large"}, 503)
        revision = hashlib.sha256(
            "".join(f"{s.id}:{s.update_time}" for s in docs).encode()
        ).hexdigest()
        if revision == req.args.get("revision"):
            return reply({"revision": revision})
        return reply({"revision": revision, "samples": [doc.get("sample") for doc in docs]})
    if len(req.get_data()) > 20000:
        return reply({}, 413)
    sample = req.get_json(silent=True)
    if not validate(sample):
        return reply({}, 400)
    raw = json.dumps(sample, sort_keys=True, separators=(",", ":")).encode()
    key = hashlib.sha256(raw).hexdigest()
    uid = hashlib.sha256(claims["uid"].encode()).hexdigest()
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
