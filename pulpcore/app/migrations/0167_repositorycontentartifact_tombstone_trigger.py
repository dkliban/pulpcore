from django.db import migrations


# When the content artifact at a path is displaced (an add upserts a new one via
# INSERT ... ON CONFLICT DO UPDATE), delete the displaced content's RepositoryContent row,
# unless that content is still live at another path in the repository. Enforced in the database so
# no writer of the slot table can leave the membership inconsistent.
DELETE_DISPLACED_TRIGGER_UP = """
CREATE FUNCTION rca_delete_displaced()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  AS $$
    DECLARE
      displaced_content uuid;
      still_live boolean;
    BEGIN
      SELECT content_id INTO displaced_content
        FROM core_contentartifact WHERE pulp_id = OLD.content_artifact_id;
      IF displaced_content IS NULL THEN
        RETURN NULL;
      END IF;
      SELECT EXISTS (
        SELECT 1
          FROM core_repositorycontentartifact rca
          JOIN core_contentartifact ca ON ca.pulp_id = rca.content_artifact_id
         WHERE rca.repository_id = OLD.repository_id
           AND rca.is_dir = false
           AND ca.content_id = displaced_content
      ) INTO still_live;
      IF NOT still_live THEN
        DELETE FROM core_repositorycontent
         WHERE repository_id = OLD.repository_id
           AND content_id = displaced_content
           AND version_added_id IS NULL;
      END IF;
      RETURN NULL;
    END;
  $$
;

CREATE TRIGGER rca_delete_displaced_trigger
  AFTER UPDATE OF content_artifact_id
  ON core_repositorycontentartifact
  FOR EACH ROW
  WHEN (OLD.content_artifact_id IS DISTINCT FROM NEW.content_artifact_id)
  EXECUTE FUNCTION rca_delete_displaced()
;
"""

DELETE_DISPLACED_TRIGGER_DOWN = """
DROP TRIGGER rca_delete_displaced_trigger ON core_repositorycontentartifact;
DROP FUNCTION rca_delete_displaced;
"""


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0166_repositorycontentartifact"),
    ]

    operations = [
        migrations.RunSQL(
            sql=DELETE_DISPLACED_TRIGGER_UP, reverse_sql=DELETE_DISPLACED_TRIGGER_DOWN
        ),
    ]
