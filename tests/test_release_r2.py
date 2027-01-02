import importlib.util
from pathlib import Path
from unittest.mock import Mock, call

import pytest

spec = importlib.util.spec_from_file_location(
    "release_r2", Path(__file__).resolve().parents[1] / "tools" / "release_r2.py"
)
assert spec is not None and spec.loader is not None
release_r2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_r2)


def prefixes(*names: str) -> dict[str, list[dict[str, str]]]:
    return {"CommonPrefixes": [{"Prefix": f"releases/{name}/"} for name in names]}


def test_prune_keeps_published_and_four_highest_versions_across_pages() -> None:
    client = Mock()
    paginate = client.get_paginator.return_value.paginate
    paginate.side_effect = [
        [
            prefixes("v1.9.0", "v1.10.0", "v2.1.1", "archive"),
            prefixes("v1.0.0", "v1.11.0", "v2.0.0", "v2.1.0", "v0.9.0-beta"),
        ],
        [
            {"Contents": [{"Key": "releases/v1.10.0/GameToolUpdate.exe"}]},
            {"Contents": [{"Key": "releases/v1.10.0/nested/assets.zip"}]},
        ],
        [{"Contents": [{"Key": "releases/v1.9.0/assets.zip"}]}],
    ]

    release_r2.prune_release_versions(client, "1.0.0")

    client.get_paginator.assert_called_once_with("list_objects_v2")
    assert paginate.call_args_list == [
        call(Bucket="toolcoc", Prefix="releases/", Delimiter="/"),
        call(Bucket="toolcoc", Prefix="releases/v1.10.0/"),
        call(Bucket="toolcoc", Prefix="releases/v1.9.0/"),
    ]
    assert client.delete_object.call_args_list == [
        call(Bucket="toolcoc", Key="releases/v1.10.0/GameToolUpdate.exe"),
        call(Bucket="toolcoc", Key="releases/v1.10.0/nested/assets.zip"),
        call(Bucket="toolcoc", Key="releases/v1.9.0/assets.zip"),
    ]


@pytest.mark.parametrize("version_count", [1, 5])
def test_prune_does_nothing_with_at_most_five_versions(version_count: int) -> None:
    client = Mock()
    paginate = client.get_paginator.return_value.paginate
    paginate.return_value = [prefixes(*(f"v1.0.{patch}" for patch in range(version_count)))]

    release_r2.prune_release_versions(client, "1.0.0")

    paginate.assert_called_once_with(Bucket="toolcoc", Prefix="releases/", Delimiter="/")
    client.delete_object.assert_not_called()


def test_prune_refuses_to_delete_if_published_version_is_missing() -> None:
    client = Mock()
    client.get_paginator.return_value.paginate.return_value = [
        prefixes(*(f"v1.0.{patch}" for patch in range(6)))
    ]

    with pytest.raises(SystemExit, match="Published R2 release prefix is missing"):
        release_r2.prune_release_versions(client, "2.0.0")

    client.delete_object.assert_not_called()


def test_prune_v2_never_lists_or_deletes_legacy_releases() -> None:
    client = Mock()
    pages = client.get_paginator.return_value.paginate
    pages.side_effect = [
        [{"CommonPrefixes": [
            {"Prefix": f"v2/releases/v2.0.{patch}/"} for patch in range(6)
        ] + [{"Prefix": "releases/v1.4.0/"}]}],
        [{"Contents": [{"Key": "v2/releases/v2.0.0/GameToolUpdate.exe"}]}],
    ]
    release_r2.prune_release_versions(client, "2.0.5")
    assert pages.call_args_list == [
        call(Bucket="toolcoc", Prefix="v2/releases/", Delimiter="/"),
        call(Bucket="toolcoc", Prefix="v2/releases/v2.0.0/"),
    ]
    client.delete_object.assert_called_once_with(
        Bucket="toolcoc", Key="v2/releases/v2.0.0/GameToolUpdate.exe"
    )
