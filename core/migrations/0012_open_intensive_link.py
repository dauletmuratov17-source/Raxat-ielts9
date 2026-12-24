from django.db import migrations


def open_link(apps, schema_editor):
    """Rakhat asked for a sign-up link for the free online course, so it is open from the start."""
    apps.get_model("core", "ClassGroup").objects.filter(name="MULTILEVEL INTENSIVE").update(open_signup=True)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0011_group_signup_link"),
    ]

    operations = [
        migrations.RunPython(open_link, migrations.RunPython.noop),
    ]
