from django.core.management.base import BaseCommand, CommandError

from core.models import User


class Command(BaseCommand):
    help = "Create a teacher account, or turn an existing account into a teacher."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--password", help="Password for a new account (you are asked if left out).")
        parser.add_argument("--first-name", default="")
        parser.add_argument("--last-name", default="")

    def handle(self, username, password=None, first_name="", last_name="", **opts):
        user = User.objects.filter(username=username).first()
        if user is None:
            if not password:
                import getpass
                password = getpass.getpass("Password for the new teacher account: ")
            if len(password) < 8:
                raise CommandError("Use a password of at least 8 characters.")
            user = User.objects.create_user(username=username, password=password,
                                            first_name=first_name, last_name=last_name)
        user.role = User.TEACHER
        user.is_staff = True  # lets the teacher open the /admin/ panel too
        user.is_superuser = True
        user.save()
        self.stdout.write(self.style.SUCCESS(f"{username} is now a teacher."))
