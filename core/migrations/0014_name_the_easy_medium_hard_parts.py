from django.db import migrations


def name_parts(apps, schema_editor):
    """Listening tasks titled "Easy: ...", "Medium ..." or "Hard ..." go under that heading in their lesson."""
    tasks = apps.get_model("core", "Task").objects.filter(task_type=7, section="", lesson__isnull=False)
    for part in ("Easy", "Medium", "Hard"):
        tasks.filter(title__startswith=part).update(section=part)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0013_lesson_sections"),
    ]

    operations = [
        migrations.RunPython(name_parts, migrations.RunPython.noop),
    ]
