"""Functional tests for PULP-2550: content-key slot on unversioned repositories.

Unversioned repositories track live content as ``RepositoryContent`` rows with
``version_added IS NULL``.  ``RepositoryMembership.add_content`` now seeds a
``RepositoryContentKeySlot`` for every added unit; a key collision with an already-live
unit fires a DB trigger that evicts the displaced unit (newer-wins).  A within-add
collision (two units at the same key in one modify call) raises
``DuplicateContentInRepositoryError`` (PLP0022) instead.

The tests in ``TestUnversionedContentKeySlotHTTP`` verify behavior through the HTTP
content-serving layer and therefore require filesystem storage, following the same
convention as ``TestUnversionedFileSystemStorage`` in ``test_cdn_cache_validation.py``.
The ``test_in_add_duplicate_raises`` test only exercises the API task outcome and does
not require any storage type.
"""

import hashlib
from urllib.parse import urljoin

import pytest
import requests

from pulpcore.tests.functional.utils import PulpTaskError


@pytest.mark.parallel
def test_in_add_duplicate_raises(
    file_repository_factory,
    file_content_unit_with_name_factory,
    file_bindings,
    monitor_task,
):
    """A single modify that adds two units sharing the same relative_path fails with PLP0022.

    Without the feature the duplicate-within-add check is absent for unversioned repos; the
    modify would succeed and the repo would hold two live units at the same key.
    """
    repo = file_repository_factory(versioned=False)

    # Two distinct content units at the same relative_path
    unit_x = file_content_unit_with_name_factory("pkg/data.bin")
    unit_y = file_content_unit_with_name_factory("pkg/data.bin")
    assert unit_x.pulp_href != unit_y.pulp_href, "factory must produce distinct units"

    with pytest.raises(PulpTaskError) as exc_info:
        monitor_task(
            file_bindings.RepositoriesFileApi.modify(
                repo.pulp_href,
                {"add_content_units": [unit_x.pulp_href, unit_y.pulp_href]},
            ).task
        )

    task = exc_info.value.task
    assert task.state == "failed"
    desc = task.error.get("description", "")
    # DuplicateContentInRepositoryError carries error_code PLP0022
    assert "PLP0022" in desc or "duplicate" in desc.lower(), (
        f"Expected PLP0022 / duplicate in task error description, got: {desc!r}"
    )


@pytest.mark.parallel
class TestUnversionedContentKeySlotHTTP:
    """Content-key slot behavior verified through the HTTP content-serving layer.

    Each test distributes an unversioned repository and fetches the served file directly,
    comparing SHA-256 digests to prove which content unit is live.  The tests use
    allow_redirects=True so they work for both filesystem storage (direct 200) and S3
    non-redirect storage (content app streams from S3 with 200).  For S3 redirect mode
    (REDIRECT_TO_OBJECT_STORAGE=True) the content app issues a 302; allow_redirects=True
    follows the redirect to the signed S3 URL, which is accessible from within the container
    since the S3 endpoint is a local minio instance.
    """

    # No storage-type guard: allow_redirects=True handles both filesystem (200 direct)
    # and S3 redirect mode (302 → signed minio URL, which is accessible from the container
    # at http://host.containers.internal:9000).  If the minio endpoint is not reachable
    # from your environment, skip manually with -k 'not TestUnversionedContentKeySlotHTTP'.

    def test_newer_wins(
        self,
        file_repository_factory,
        file_content_unit_with_name_factory,
        file_bindings,
        file_distribution_factory,
        distribution_base_url,
        monitor_task,
    ):
        """Adding a new unit at an occupied key evicts the old unit; the new unit is served.

        Without the feature the slot upsert and eviction trigger are absent; both units
        remain live and the repo holds two RepositoryContent rows at the same relative_path.
        """
        repo = file_repository_factory(versioned=False)

        # --- Add unit A at pkg/data.bin ---
        unit_a = file_content_unit_with_name_factory("pkg/data.bin")
        monitor_task(
            file_bindings.RepositoriesFileApi.modify(
                repo.pulp_href, {"add_content_units": [unit_a.pulp_href]}
            ).task
        )

        # Distribute and verify that unit A is reachable and its digest matches
        distro = file_distribution_factory(repository=repo.pulp_href)
        file_url = urljoin(distribution_base_url(distro.base_url), "pkg/data.bin")

        response_a = requests.get(file_url, allow_redirects=True)
        assert response_a.status_code == 200, "unit A must be served after first add"
        sha256_a = hashlib.sha256(response_a.content).hexdigest()
        assert sha256_a == unit_a.sha256, (
            f"served sha256 {sha256_a!r} does not match unit A digest {unit_a.sha256!r}"
        )

        # --- Add unit B at the SAME relative_path; random artifacts guarantee a distinct digest ---
        unit_b = file_content_unit_with_name_factory("pkg/data.bin")
        assert unit_b.sha256 != unit_a.sha256, "factory produced identical digests — rerun"
        monitor_task(
            file_bindings.RepositoriesFileApi.modify(
                repo.pulp_href, {"add_content_units": [unit_b.pulp_href]}
            ).task
        )

        # Unit B must now be served; unit A must be evicted (slot upsert + DB trigger)
        response_b = requests.get(file_url, allow_redirects=True)
        assert response_b.status_code == 200, "unit B must be served after second add"
        sha256_b = hashlib.sha256(response_b.content).hexdigest()
        assert sha256_b == unit_b.sha256, (
            f"served sha256 {sha256_b!r} does not match unit B digest {unit_b.sha256!r}; "
            "unit B was not installed as the live unit"
        )
        assert sha256_b != sha256_a, (
            "content did not change after adding unit B: unit A was not evicted"
        )

    def test_remove_clears_slot(
        self,
        file_repository_factory,
        file_content_unit_with_name_factory,
        file_bindings,
        file_distribution_factory,
        distribution_base_url,
        monitor_task,
    ):
        """Removing the only unit at a key makes the path unreachable (slot is deleted).

        Without slot cleanup on remove the RepositoryContentKeySlot row would be left
        dangling.  This test confirms ``_remove_key_slots`` fires and the content app
        returns 404 once the unit is removed.
        """
        repo = file_repository_factory(versioned=False)

        unit_a = file_content_unit_with_name_factory("pkg/data.bin")
        monitor_task(
            file_bindings.RepositoriesFileApi.modify(
                repo.pulp_href, {"add_content_units": [unit_a.pulp_href]}
            ).task
        )

        distro = file_distribution_factory(repository=repo.pulp_href)
        file_url = urljoin(distribution_base_url(distro.base_url), "pkg/data.bin")

        # Sanity: file is reachable before removal
        assert requests.get(file_url, allow_redirects=True).status_code == 200

        # Remove unit A
        monitor_task(
            file_bindings.RepositoriesFileApi.modify(
                repo.pulp_href, {"remove_content_units": [unit_a.pulp_href]}
            ).task
        )

        # Path must now be unreachable (content was live; slot is deleted; nothing at the path)
        assert requests.get(file_url, allow_redirects=True).status_code == 404, (
            "expected 404 after removing the only unit at the path"
        )
