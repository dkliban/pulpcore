from django.db import migrations


# When the content occupying a key slot is displaced (the slot's content_id is updated to a new
# unit), delete the displaced content's live RepositoryContent row (version_added_id IS NULL) and
# all its leaf RepositoryContentArtifact rows (is_dir = false). Enforced in the database so no
# writer of the slot table can leave membership or the path index inconsistent.
RCKS_EVICT_DISPLACED_TRIGGER_UP = """
CREATE FUNCTION rcks_evict_displaced()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  AS $$
    BEGIN
      DELETE FROM core_repositorycontent
       WHERE repository_id = OLD.repository_id
         AND content_id = OLD.content_id
         AND version_added_id IS NULL;
      DELETE FROM core_repositorycontentartifact
       WHERE repository_id = OLD.repository_id
         AND is_dir = false
         AND content_artifact_id IN (
           SELECT pulp_id FROM core_contentartifact WHERE content_id = OLD.content_id
         );
      RETURN NULL;
    END;
  $$
;

CREATE TRIGGER rcks_evict_displaced_trigger
  AFTER UPDATE OF content_id
  ON core_repositorycontentkeyslot
  FOR EACH ROW
  WHEN (OLD.content_id IS DISTINCT FROM NEW.content_id)
  EXECUTE FUNCTION rcks_evict_displaced()
;
"""

RCKS_EVICT_DISPLACED_TRIGGER_DOWN = """
DROP TRIGGER rcks_evict_displaced_trigger ON core_repositorycontentkeyslot;
DROP FUNCTION rcks_evict_displaced;
"""


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0169_repositorycontentkeyslot"),
    ]

    operations = [
        migrations.RunSQL(
            sql=RCKS_EVICT_DISPLACED_TRIGGER_UP,
            reverse_sql=RCKS_EVICT_DISPLACED_TRIGGER_DOWN,
        ),
    ]
