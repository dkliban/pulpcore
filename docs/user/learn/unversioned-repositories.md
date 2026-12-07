# Unversioned Repositories

Most Pulp repositories are **versioned**: every change to a repository's content set creates a
new, immutable `RepositoryVersion`. This version history lets you roll back, promote specific
snapshots, and audit what content was present at any point in time.

Some workloads do not need that history. When a repository is created with `versioned=False`, it
becomes an **unversioned repository**. Its content set is managed in place, always reflecting the
current state — no repository versions are created.

## How content changes work

In a versioned repository, adding and removing content produces a new `RepositoryVersion` that you
can reference later. In an unversioned repository, the same `modify` operation updates the live
content set directly.

### Key-based replacement

Content in an unversioned repository is identified by a **repository key** — a per-content-type
value that uniquely identifies a unit within the repository (for file-like content, the relative
path is typically used as the key). When you add a content unit whose key matches a unit already
present in the repository, the new unit **replaces** the old one — the old unit is removed
automatically and the new unit takes its place.

!!! note
    This newer-wins replacement happens atomically as part of the `modify` call. You do not need
    to explicitly remove the old unit before adding the new one.

### Duplicate keys in a single request are rejected

If a single `modify` call includes two content units that share the same repository key, the
request is rejected with error code `PLP0022` (`DuplicateContentInRepositoryError`). Resolve the
conflict by ensuring each key appears only once per request.

### Removals are immediate and permanent

Removing a content unit from an unversioned repository removes it immediately. Because no version
history is kept, there is no previous version to roll back to.

## Plugin support

Unversioned repository support is **opt in per content plugin**. A plugin must explicitly declare
support for unversioned repositories. Not all plugins do — check your plugin's documentation to
confirm whether unversioned repositories are available for the content type you are managing.

## When to use unversioned repositories

| Scenario | Recommended type |
|---|---|
| High-churn, current-state workloads where only the latest content matters | Unversioned |
| Workloads that rely on rollback, `base_version` promotion, or auditable snapshots | Versioned |
| Distributing a continuously updated artifact (e.g., a nightly build) | Unversioned |
| Staging → production lifecycle promotion via `RepositoryVersion` | Versioned |

!!! note
    Versioned repositories remain the default and are required whenever you rely on version
    history or checkpoints. Use unversioned repositories only when you have confirmed that your
    workflow does not need that history.
