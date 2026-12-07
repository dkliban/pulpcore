import django.db.models.deletion
import pulpcore.app.models.base
import pulpcore.app.util
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0168_repositorycontentartifact_directory_trigger"),
    ]

    operations = [
        migrations.CreateModel(
            name="RepositoryContentKeySlot",
            fields=[
                (
                    "pulp_id",
                    models.UUIDField(
                        default=pulpcore.app.models.base.pulp_uuid,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("pulp_created", models.DateTimeField(auto_now_add=True)),
                ("pulp_last_updated", models.DateTimeField(auto_now=True, null=True)),
                ("pulp_type", models.TextField()),
                ("repo_key", models.TextField()),
                (
                    "content",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="key_slots",
                        to="core.content",
                    ),
                ),
                (
                    "pulp_domain",
                    models.ForeignKey(
                        default=pulpcore.app.util.get_domain_pk,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="core.domain",
                    ),
                ),
                (
                    "repository",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="content_key_slots",
                        to="core.repository",
                    ),
                ),
            ],
            options={
                "abstract": False,
            },
        ),
        migrations.AddConstraint(
            model_name="repositorycontentkeyslot",
            constraint=models.UniqueConstraint(
                fields=["pulp_domain", "repository", "pulp_type", "repo_key"],
                name="unique_repository_content_key_slot",
            ),
        ),
    ]
