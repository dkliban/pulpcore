from django.db import migrations, models
from django.db.models import F, Func, Value


# Add a Postgres stored generated column ``normalized_path = rtrim(relative_path, '/')`` and a
# unique index over all rows (both is_dir=false and is_dir=true) on
# (pulp_domain_id, repository_id, normalized_path).  This ensures a file row at "a/b" (is_dir
# false) and a directory row at "a/b/" (is_dir true) normalize to the same value and collide,
# even though their raw relative_path strings are distinct.
ADD_NORMALIZED_PATH_AND_INDEX = """
ALTER TABLE core_repositorycontentartifact
    ADD COLUMN normalized_path text
        GENERATED ALWAYS AS (rtrim(relative_path, '/')) STORED;

CREATE UNIQUE INDEX unique_rca_normalized_path
    ON core_repositorycontentartifact (pulp_domain_id, repository_id, normalized_path);
"""

REMOVE_NORMALIZED_PATH_AND_INDEX = """
DROP INDEX unique_rca_normalized_path;
ALTER TABLE core_repositorycontentartifact DROP COLUMN normalized_path;
"""


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0170_rcks_evict_displaced_trigger"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql=ADD_NORMALIZED_PATH_AND_INDEX,
                    reverse_sql=REMOVE_NORMALIZED_PATH_AND_INDEX,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="repositorycontentartifact",
                    name="normalized_path",
                    field=models.GeneratedField(
                        expression=Func(F("relative_path"), Value("/"), function="RTRIM"),
                        output_field=models.TextField(),
                        db_persist=True,
                    ),
                ),
                migrations.AddConstraint(
                    model_name="repositorycontentartifact",
                    constraint=models.UniqueConstraint(
                        fields=["pulp_domain", "repository", "normalized_path"],
                        name="unique_rca_normalized_path",
                    ),
                ),
            ],
        ),
    ]
