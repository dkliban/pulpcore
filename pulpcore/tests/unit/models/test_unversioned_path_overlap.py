"""
Tests that a file and a directory at the same normalized path cannot coexist in the same
(domain, repository) — enforced by the unique index on the generated ``normalized_path`` column
added in migration 0171.

A leaf row at ``a/b`` and a directory row at ``a/b/`` both normalize to ``a/b`` after the
trailing-slash strip, so the index treats them as the same slot and rejects the second insert.
"""

from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction

from pulpcore.app.models import RepositoryContentArtifact
from pulpcore.plugin.models import Repository


@pytest.fixture
def repository(db):
    return Repository.objects.create(name=uuid4(), versioned=False)


def _rca_leaf(repository, relative_path):
    """Insert a leaf (file) RepositoryContentArtifact row directly into the DB.

    The ``rca_maintain_dirs_insert_trigger`` fires after each leaf insert and auto-creates
    ancestor directory rows.  We do not create them manually here.
    """
    slash = relative_path.rfind("/")
    if slash >= 0:
        parent_dir = relative_path[: slash + 1]
        child_name = relative_path[slash + 1 :]
    else:
        parent_dir = ""
        child_name = relative_path
    return RepositoryContentArtifact.objects.create(
        repository=repository,
        pulp_domain=repository.pulp_domain,
        relative_path=relative_path,
        parent_dir=parent_dir,
        child_name=child_name,
        is_dir=False,
    )


def _rca_dir(repository, relative_path):
    """Insert a directory RepositoryContentArtifact row directly (bypasses the trigger, which
    only fires for leaf rows).  ``relative_path`` must carry a trailing slash."""
    assert relative_path.endswith("/"), "directory relative_path must end with '/'"
    stripped = relative_path.rstrip("/")
    slash = stripped.rfind("/")
    if slash >= 0:
        parent_dir = stripped[: slash + 1]
        child_name = stripped[slash + 1 :] + "/"
    else:
        parent_dir = ""
        child_name = stripped + "/"
    return RepositoryContentArtifact.objects.create(
        repository=repository,
        pulp_domain=repository.pulp_domain,
        relative_path=relative_path,
        parent_dir=parent_dir,
        child_name=child_name,
        is_dir=True,
    )


def test_file_then_directory_overlap_rejected(repository):
    """
    A leaf at ``com/example/mylib`` normalizes to ``com/example/mylib``.
    A directory at ``com/example/mylib/`` also normalizes to ``com/example/mylib``.
    The two must not coexist in the same (domain, repository): the second insert raises
    IntegrityError.
    """
    # Insert the leaf; the trigger auto-creates ancestor directories com/example/ and com/.
    _rca_leaf(repository, "com/example/mylib")

    # Attempting to insert a directory row at the same normalized path must collide.
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            _rca_dir(repository, "com/example/mylib/")


def test_normal_nested_content_ok(repository):
    """
    A leaf at a deep path and its ancestor directories all carry distinct normalized paths —
    the overlap index must accept every row.

    After the leaf insert the trigger auto-creates:
      com/example/mylib/1.0/  -> normalized: com/example/mylib/1.0
      com/example/mylib/      -> normalized: com/example/mylib
      com/example/            -> normalized: com/example
      com/                    -> normalized: com

    None of these collide with the leaf:
      com/example/mylib/1.0/mylib-1.0.jar  -> normalized: com/example/mylib/1.0/mylib-1.0.jar
    """
    _rca_leaf(repository, "com/example/mylib/1.0/mylib-1.0.jar")

    assert RepositoryContentArtifact.objects.filter(
        repository=repository,
        relative_path="com/example/mylib/1.0/mylib-1.0.jar",
        is_dir=False,
    ).exists()

    for dir_path in [
        "com/",
        "com/example/",
        "com/example/mylib/",
        "com/example/mylib/1.0/",
    ]:
        assert RepositoryContentArtifact.objects.filter(
            repository=repository,
            relative_path=dir_path,
            is_dir=True,
        ).exists(), f"Expected ancestor directory row {dir_path!r} not found"
