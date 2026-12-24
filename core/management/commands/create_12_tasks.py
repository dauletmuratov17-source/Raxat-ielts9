from django.core.management.base import BaseCommand

from core.models import Task


class Command(BaseCommand):
    help = "Create the 12 empty homework slots (6 Task 1 reports, 6 Task 2 essays), hidden until you fill them in."

    def handle(self, **opts):
        made = 0
        for t in (1, 2):
            for n in range(1, 7):
                if Task.objects.filter(task_type=t, number=n).exists():  # there can be several, one per lesson
                    continue
                Task.objects.create(task_type=t, number=n, title=f"Homework {n} (fill in)",
                                    question="Write the question here.", is_published=False)
                made += 1
        self.stdout.write(self.style.SUCCESS(f"Created {made} empty tasks. Fill them in on the Homework page and tick 'Is published'."))
