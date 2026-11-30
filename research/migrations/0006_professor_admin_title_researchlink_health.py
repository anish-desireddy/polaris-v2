from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("research", "0005_professor_is_emeritus_alter_reviewqueue_reason"),
    ]

    operations = [
        migrations.AddField(
            model_name="professor",
            name="admin_title",
            field=models.CharField(
                blank=True,
                help_text="Administrative role found alongside a verified faculty rank.",
                max_length=200,
            ),
        ),
        migrations.AddField(
            model_name="researchlink",
            name="health_error",
            field=models.CharField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name="researchlink",
            name="page_excerpt",
            field=models.TextField(
                blank=True,
                help_text="First 3,000 characters of cleaned one-hop page text.",
            ),
        ),
        migrations.AddField(
            model_name="researchlink",
            name="page_title",
            field=models.CharField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name="researchlink",
            name="professor_feedback",
            field=models.CharField(
                blank=True,
                choices=[("outdated", "Outdated"), ("incorrect", "Incorrect")],
                help_text="Faculty feedback; flagged links are preserved and shown as flagged.",
                max_length=20,
            ),
        ),
    ]
