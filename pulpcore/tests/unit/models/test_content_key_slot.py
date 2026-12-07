"""Tests for RepositoryContentKeySlot model and eviction trigger.

These are DB-trigger tests: they require the real test database (run with
PULP_DATABASES__default__USER=postgres and -p no:pulpcore).
"""

from uuid import uuid4

import pytest

from pulpcore.app.models import (
    ContentArtifact,
    Repository,
    RepositoryContent,
    RepositoryContentArtifact,
    RepositoryContentKeySlot,
    RepositoryVersion,
)
from pulpcore.plugin.models import Content


@pytest.fixture
def repo(db):
    r = Repository.objects.create(name=uuid4(), versioned=False)
    r.CONTENT_TYPES = [Content]
    return r


def _make_content(pulp_type="core.content"):
    return Content.objects.create(pulp_type=pulp_type)


def _make_leaf(repository, content_artifact):
    """Create a file (leaf, is_dir=False) RepositoryContentArtifact row."""
    rpath = str(uuid4())
    return RepositoryContentArtifact.objects.create(
        repository=repository,
        pulp_domain=repository.pulp_domain,
        content_artifact=content_artifact,
        relative_path=rpath,
        parent_dir="",
        child_name=rpath,
        is_dir=False,
    )


def _make_live_rc(repository, content):
    """Create a live (version_added IS NULL) RepositoryContent row."""
    return RepositoryContent.objects.create(
        repository=repository,
        content=content,
        version_added=None,
        version_removed=None,
    )


def test_slot_update_evicts_displaced_membership_and_all_leaves(repo):
    """Updating a slot's content_id deletes the displaced content's live RepositoryContent and
    all its leaf RepositoryContentArtifact rows; a versioned RepositoryContent is untouched."""
    old = _make_content()
    new = _make_content()
    unrelated = _make_content()

    # Give `old` two ContentArtifacts and two corresponding leaf rows
    ca1 = ContentArtifact.objects.create(content=old, relative_path="a.txt")
    ca2 = ContentArtifact.objects.create(content=old, relative_path="b.txt")
    leaf1 = _make_leaf(repo, ca1)
    leaf2 = _make_leaf(repo, ca2)

    # Live RepositoryContent for `old`
    live_rc = _make_live_rc(repo, old)

    # Versioned RepositoryContent for `unrelated` — trigger's version_added IS NULL guard must
    # spare it even though it lives in the same repository.
    version = RepositoryVersion.objects.create(repository=repo, number=1, complete=True)
    versioned_rc = RepositoryContent.objects.create(
        repository=repo,
        content=unrelated,
        version_added=version,
        version_removed=None,
    )

    # Create the slot pointing at old
    slot = RepositoryContentKeySlot.objects.create(
        repository=repo,
        pulp_domain=repo.pulp_domain,
        pulp_type="core.content",
        repo_key="key-001",
        content=old,
    )

    # Update slot's content to new — fires rcks_evict_displaced trigger
    RepositoryContentKeySlot.objects.filter(pk=slot.pk).update(content=new)

    # old's live RepositoryContent must be deleted
    assert not RepositoryContent.objects.filter(pk=live_rc.pk).exists(), (
        "live RepositoryContent for displaced content was not deleted"
    )
    # Both leaf rows must be deleted
    assert not RepositoryContentArtifact.objects.filter(pk=leaf1.pk).exists(), (
        "first leaf row for displaced content was not deleted"
    )
    assert not RepositoryContentArtifact.objects.filter(pk=leaf2.pk).exists(), (
        "second leaf row for displaced content was not deleted"
    )
    # Versioned RepositoryContent for unrelated must still exist
    assert RepositoryContent.objects.filter(pk=versioned_rc.pk).exists(), (
        "versioned RepositoryContent was incorrectly deleted by trigger"
    )


def test_slot_update_evicts_zero_artifact_content(repo):
    """Updating a slot's content_id when displaced content has zero artifacts still deletes its
    live RepositoryContent row (no leaf rows exist, but membership must go)."""
    old = _make_content()
    new = _make_content()

    # old has NO ContentArtifacts — no leaf rows in RepositoryContentArtifact

    # Live RepositoryContent for `old`
    live_rc = _make_live_rc(repo, old)

    # Create the slot pointing at old
    slot = RepositoryContentKeySlot.objects.create(
        repository=repo,
        pulp_domain=repo.pulp_domain,
        pulp_type="core.content",
        repo_key="key-002",
        content=old,
    )

    # Update slot's content to new — fires rcks_evict_displaced trigger
    RepositoryContentKeySlot.objects.filter(pk=slot.pk).update(content=new)

    # old's live RepositoryContent must be deleted
    assert not RepositoryContent.objects.filter(pk=live_rc.pk).exists(), (
        "live RepositoryContent for displaced content was not deleted"
    )
