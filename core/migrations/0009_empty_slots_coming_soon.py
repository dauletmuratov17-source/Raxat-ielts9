from django.db import migrations

NOTE = "This homework has not been added yet. Your teacher will add it here later."


def clear_notes(apps, schema_editor):
    """Slots that held a stand-in note become truly empty, so they show as "Coming soon"."""
    apps.get_model("core", "Task").objects.filter(question__startswith=NOTE).update(question="")


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0008_punctuation_spelling"),
    ]

    operations = [
        migrations.RunPython(clear_notes, migrations.RunPython.noop),
    ]
