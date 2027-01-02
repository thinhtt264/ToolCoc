"""Keep the published release and four other recent versions in R2."""

from __future__ import annotations

import argparse
import os
import re
from typing import Any

from gametool.updater.channels import channel_prefix
from packaging.version import Version

RELEASE_PREFIX_PATTERN = re.compile(r"releases/v([0-9]+\.[0-9]+\.[0-9]+)/")


def r2_client() -> Any:
    import boto3

    if not os.environ.get("R2_ACCESS_KEY_ID") or not os.environ.get("R2_SECRET_ACCESS_KEY"):
        raise SystemExit("Set R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY")
    return boto3.client(
        "s3",
        endpoint_url="https://d9759ee1fe719d728742e4714564100b.r2.cloudflarestorage.com",
        region_name="auto",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
    )


def prune_release_versions(client: Any, published_version: str) -> None:
    channel = channel_prefix(Version(published_version).major)
    published_prefix = f"{channel}releases/v{published_version}/"
    paginator = client.get_paginator("list_objects_v2")
    versions: dict[str, Version] = {}
    for page in paginator.paginate(Bucket="toolcoc", Prefix=f"{channel}releases/", Delimiter="/"):
        for entry in page.get("CommonPrefixes", []):
            prefix = entry["Prefix"]
            if not prefix.startswith(channel):
                continue
            if match := RELEASE_PREFIX_PATTERN.fullmatch(prefix.removeprefix(channel)):
                versions[prefix] = Version(match[1])

    if published_prefix not in versions:
        raise SystemExit(f"Published R2 release prefix is missing: {published_prefix}")
    del versions[published_prefix]
    other_prefixes = sorted(versions, key=versions.__getitem__, reverse=True)
    for prefix in other_prefixes[4:]:
        keys = [
            entry["Key"]
            for page in paginator.paginate(Bucket="toolcoc", Prefix=prefix)
            for entry in page.get("Contents", [])
        ]
        for key in keys:
            client.delete_object(Bucket="toolcoc", Key=key)
        print(f"Removed {prefix} ({len(keys)} objects)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("published_version")
    args = parser.parse_args()
    prune_release_versions(r2_client(), args.published_version)
