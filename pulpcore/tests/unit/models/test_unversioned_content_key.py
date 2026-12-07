"""Tests for the write path of unversioned content-grain key slots.

These drive ``RepositoryMembership.add_content`` directly (without entering the context manager, so
no plugin ``finalize_new_version`` runs) and exercise:

- slot seeding for added content whose type has non-empty ``repo_key_fields``,
- SQL duplicate detection within a single add,
- newer-wins displacement of an already-live unit at the same key, via the Task-1 eviction trigger,
- the keyless-type skip.

They require the real test database (run with PULP_DATABASES__default__USER=postgres and
-p no:pulpcore) because the seeding is server-side SQL and relies on the eviction trigger.
"""

from uuid import uuid4

import pytest

from pulpcore.app.models import (
    ContentArtifact,
    RepositoryContent,
    RepositoryContentArtifact,
    RepositoryContentKeySlot,
)
from pulpcore.exceptions import DuplicateContentInRepositoryError
from pulpcore.plugin.models import Content, Repository

from pulp_file.app.models import FileContent


@pytest.fixture
def repo(db):
    r = Repository.objects.create(name=uuid4(), versioned=False)
    r.CONTENT_TYPES = [FileContent]
    return r


@pytest.fixture
def keyless_repo(db):
    r = Repository.objects.create(name=uuid4(), versioned=False)
    r.CONTENT_TYPES = [Content]
    return r


def _make_file(relative_path, digest=None):
    """Create a FileContent plus a matching leaf ContentArtifact at ``relative_path``."""
    fc = FileContent.objects.create(relative_path=relative_path, digest=digest or uuid4().hex)
    ContentArtifact.objects.create(content=fc, relative_path=relative_path)
    return fc


def _slots(repo):
    return RepositoryContentKeySlot.objects.filter(repository=repo)


def _live_content_ids(repo):
    return set(
        RepositoryContent.objects.filter(
            repository=repo, version_added__isnull=True
        ).values_list("content_id", flat=True)
    )


def test_add_populates_slot(repo):
    """Adding N distinct FileContent creates N slot rows with the right pulp_type and repo_key."""
    files = [_make_file(f"dir/f{i}.txt") for i in range(3)]
    qs = FileContent.objects.filter(pk__in=[f.pk for f in files])

    m = repo.new_version()
    m.add_content(qs)

    slots = _slots(repo)
    assert slots.count() == 3
    assert set(slots.values_list("pulp_type", flat=True)) == {"file.file"}
    assert set(slots.values_list("repo_key", flat=True)) == {f"dir/f{i}.txt" for i in range(3)}
    # Each slot points at the content it was seeded from.
    by_key = {s.repo_key: s.content_id for s in slots}
    for f in files:
        assert by_key[f.relative_path] == f.pk


def test_add_in_batch_duplicate_raises(repo):
    """Two added units with the same key (different digest) raise before any row is written."""
    a = _make_file("same/path.txt", digest="a" * 64)
    b = _make_file("same/path.txt", digest="b" * 64)
    qs = FileContent.objects.filter(pk__in=[a.pk, b.pk])

    m = repo.new_version()
    with pytest.raises(DuplicateContentInRepositoryError):
        m.add_content(qs)

    # Nothing was written: no slot rows and no membership rows.
    assert _slots(repo).count() == 0
    assert _live_content_ids(repo) == set()


def test_add_same_key_as_live_newer_wins(repo):
    """Adding a newer unit at a live unit's key evicts the old unit and points the slot at the new."""
    a = _make_file("app.jar", digest="a" * 64)
    m = repo.new_version()
    m.add_content(FileContent.objects.filter(pk=a.pk))

    # Sanity: A is live and owns the slot.
    assert _live_content_ids(repo) == {a.pk}

    b = _make_file("app.jar", digest="b" * 64)
    m.add_content(FileContent.objects.filter(pk=b.pk))

    # Exactly one live unit at the key — the newer one.
    assert _live_content_ids(repo) == {b.pk}

    # The slot now points at B.
    slot = _slots(repo).get(pulp_type="file.file", repo_key="app.jar")
    assert slot.content_id == b.pk

    # A's leaf was evicted; the single surviving leaf at the path belongs to B.
    leaf = RepositoryContentArtifact.objects.get(
        repository=repo, relative_path="app.jar", is_dir=False
    )
    assert leaf.content_artifact.content_id == b.pk
    assert not RepositoryContentArtifact.objects.filter(
        repository=repo, is_dir=False, content_artifact__content_id=a.pk
    ).exists()


def test_keyless_type_no_slot(keyless_repo):
    """Adding content of a type whose repo_key_fields is empty creates no slot rows."""
    assert Content.repo_key_fields == ()
    contents = [Content.objects.create(pulp_type="core.content") for _ in range(2)]
    qs = Content.objects.filter(pk__in=[c.pk for c in contents])

    m = keyless_repo.new_version()
    m.add_content(qs)

    # Membership was written, but the keyless type is skipped by the seeding loop.
    assert _live_content_ids(keyless_repo) == {c.pk for c in contents}
    assert _slots(keyless_repo).count() == 0


# ---------------------------------------------------------------------------
# Task 3: remove / set_content / FK cascade
# ---------------------------------------------------------------------------


def test_remove_deletes_slot(repo):
    """Removing a subset of added content deletes their slots; survivors' slots remain."""
    files = [_make_file(f"dir/f{i}.txt") for i in range(3)]
    all_qs = FileContent.objects.filter(pk__in=[f.pk for f in files])

    m = repo.new_version()
    m.add_content(all_qs)

    # Sanity: 3 slots seeded.
    assert _slots(repo).count() == 3

    # Remove the first two files.
    to_remove = FileContent.objects.filter(pk__in=[files[0].pk, files[1].pk])
    m.remove_content(to_remove)

    # Their slots must be gone; the third slot must remain.
    slots = _slots(repo)
    assert slots.count() == 1
    assert slots.get().repo_key == files[2].relative_path
    assert slots.get().content_id == files[2].pk


def test_set_content_replaces_slots(repo):
    """set_content to a new set replaces slot rows to match exactly that set."""
    files = [_make_file(f"file{i}.txt") for i in range(3)]
    all_qs = FileContent.objects.filter(pk__in=[f.pk for f in files])

    m = repo.new_version()
    m.add_content(all_qs)
    assert _slots(repo).count() == 3

    # Replace the repository content with just the first two files.
    new_set = FileContent.objects.filter(pk__in=[files[0].pk, files[1].pk])
    m.set_content(new_set)

    slots = _slots(repo)
    assert slots.count() == 2
    assert set(slots.values_list("repo_key", flat=True)) == {
        files[0].relative_path,
        files[1].relative_path,
    }


def test_fk_cascade(repo):
    """Deleting a Content or its Repository cascade-deletes the matching slot rows."""
    # --- Part 1: Content FK cascade (orphan path) ---
    # Create a slot directly without a RepositoryContent row, simulating a dangling slot.
    # RepositoryContent.content is PROTECT, so to test Content deletion we must NOT have
    # a RepositoryContent row.  The slot's content FK is CASCADE.
    f_orphan = _make_file("orphan.txt")
    RepositoryContentKeySlot.objects.create(
        repository=repo,
        pulp_type=FileContent.get_pulp_type(),
        repo_key=f_orphan.relative_path,
        content=f_orphan,
    )
    assert _slots(repo).count() == 1

    # Deleting the Content object (no RepositoryContent row → no PROTECT block)
    # must cascade-delete its slot row.
    f_orphan.delete()
    assert _slots(repo).count() == 0

    # --- Part 2: Repository FK cascade ---
    # Add a content unit via the normal path; then delete the whole repository.
    f_live = _make_file("live.txt")
    m = repo.new_version()
    m.add_content(FileContent.objects.filter(pk=f_live.pk))
    assert _slots(repo).count() == 1

    repo_pk = repo.pk
    repo.delete()
    assert RepositoryContentKeySlot.objects.filter(repository_id=repo_pk).count() == 0


# ---------------------------------------------------------------------------
# Task 3 fix: regression tests for remove-path slot scoping
# ---------------------------------------------------------------------------


def test_remove_nonmember_same_key_keeps_live_slot(repo):
    """
    Mixed remove_content queryset: a non-member that shares a repo_key with a live survivor must NOT
    cause the survivor's slot to be deleted.

    Three content units:
      - C lives at key K in this repo (slot→C); must NOT be touched.
      - B_other lives at key K2 in this repo; will be explicitly removed.
      - A has the same repo_key K as C but was NEVER added to this repo.

    Calling remove_content([A, B_other]) (a mixed queryset that includes both a non-member and a
    genuine member) must remove only B_other's slot.  C's slot at K must survive intact.

    Note: passing ONLY A (with no genuine member) would hit the early-return guard in remove_content
    (`if not removed: return`) and never reach _remove_key_slots, so the bug is only triggered by
    this mixed-queryset scenario.
    """
    c = _make_file("shared/path.txt", digest="c" * 64)
    b_other = _make_file("other/path.txt", digest="b" * 64)
    m = repo.new_version()
    m.add_content(FileContent.objects.filter(pk__in=[c.pk, b_other.pk]))

    # Sanity: both are live.
    assert _live_content_ids(repo) == {c.pk, b_other.pk}
    assert _slots(repo).count() == 2
    assert _slots(repo).get(repo_key="shared/path.txt").content_id == c.pk

    # A is a non-member that collides on repo_key K with the live member C.
    a = _make_file("shared/path.txt", digest="a" * 64)
    assert a.pk not in _live_content_ids(repo)

    # Remove [A (non-member at K), B_other (member at K2)] as a mixed queryset.
    # B_other must be removed; C's slot at K must NOT be deleted.
    m.remove_content(FileContent.objects.filter(pk__in=[a.pk, b_other.pk]))

    # C must still be live and C's slot must still point at C.
    assert _live_content_ids(repo) == {c.pk}
    slot_k = _slots(repo).get(repo_key="shared/path.txt")
    assert slot_k.content_id == c.pk
    # B_other's slot must be gone.
    assert not _slots(repo).filter(repo_key="other/path.txt").exists()


def test_newer_wins_then_remove_is_consistent(repo):
    """
    add A → add B (newer-wins, A evicted) → remove B: slot and membership for K are both gone;
    A must NOT silently reappear.
    """
    a = _make_file("lib.jar", digest="a" * 64)
    b = _make_file("lib.jar", digest="b" * 64)
    m = repo.new_version()

    # Add A: A is live, slot→A.
    m.add_content(FileContent.objects.filter(pk=a.pk))
    assert _live_content_ids(repo) == {a.pk}

    # Add B: newer-wins, A evicted, slot→B.
    m.add_content(FileContent.objects.filter(pk=b.pk))
    assert _live_content_ids(repo) == {b.pk}
    assert _slots(repo).get(repo_key="lib.jar").content_id == b.pk

    # Remove B: slot and membership must both be gone; A must NOT reappear.
    m.remove_content(FileContent.objects.filter(pk=b.pk))

    assert _live_content_ids(repo) == set()
    assert _slots(repo).filter(repo_key="lib.jar").count() == 0


def test_seed_key_slots_dedupes_within_one_statement(repo):
    """Seeding must never emit a raw PostgreSQL ``ON CONFLICT ... cannot affect row a second time``.

    Detection (``_check_in_add_duplicates``) normally raises PLP0022 before seeding runs, so
    ``_seed_key_slots`` never sees two added units sharing a ``repo_key``. This test drives
    ``_seed_key_slots`` directly — the path a would-be bypass of detection would take — with two new
    units at the same ``relative_path`` and asserts the single INSERT ... SELECT ... ON CONFLICT does
    not touch one conflict target twice: it must dedupe to a single slot row instead of erroring.
    """
    a = _make_file("same.jar", digest="a" * 64)
    b = _make_file("same.jar", digest="b" * 64)
    added_content_qs = Content.objects.filter(pk__in=[a.pk, b.pk])

    m = repo.new_version()
    # Call seeding directly, bypassing detection, to exercise the defense in the SQL itself.
    m._seed_key_slots(FileContent, added_content_qs)

    slot = _slots(repo).get(pulp_type="file.file", repo_key="same.jar")
    assert slot.content_id in {a.pk, b.pk}
    assert _slots(repo).filter(repo_key="same.jar").count() == 1
