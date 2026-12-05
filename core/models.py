import secrets
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.urls import reverse

CRITERIA = [
    ("ta", "Task Achievement / Response"),
    ("cc", "Coherence & Cohesion"),
    ("lr", "Lexical Resource"),
    ("gra", "Grammatical Range & Accuracy"),
]
CRIT_KEYS = [k for k, _ in CRITERIA]


def ielts_round(x):
    """Average of four bands, rounded the IELTS way (.25 -> .5, .75 -> next band)."""
    if x is None:
        return None
    x = float(x)
    whole = int(x)
    frac = x - whole
    if frac < 0.25:
        return float(whole)
    if frac < 0.75:
        return whole + 0.5
    return float(whole + 1)


def half_band(x):
    """Snap any number to the nearest half band between 0 and 9."""
    if x is None:
        return None
    return max(0.0, min(9.0, round(float(x) * 2) / 2))


class User(AbstractUser):
    TEACHER = "teacher"
    STUDENT = "student"
    ROLE_CHOICES = [(TEACHER, "Teacher"), (STUDENT, "Student")]

    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=STUDENT)
    target_band = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)

    @property
    def is_teacher(self):
        return self.role == self.TEACHER or self.is_superuser

    @property
    def display_name(self):
        return self.get_full_name() or self.username


def new_join_code():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I to avoid confusion
    return "".join(secrets.choice(alphabet) for _ in range(6))


class ClassGroup(models.Model):
    name = models.CharField(max_length=100)
    join_code = models.CharField(max_length=8, unique=True, default=new_join_code)
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="teaching_groups")
    students = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="class_groups", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("teacher_group", args=[self.pk])


class Task(models.Model):
    TASK1, TASK2 = 1, 2
    TYPE_CHOICES = [(TASK1, "Task 1 (report, 150 words)"), (TASK2, "Task 2 (essay, 250 words)")]

    task_type = models.PositiveSmallIntegerField(choices=TYPE_CHOICES, default=TASK2)
    number = models.PositiveSmallIntegerField(default=1, help_text="Homework number within its task type, 1 to 6.")
    title = models.CharField(max_length=200)
    question = models.TextField(help_text="The exam question exactly as students should see it.")
    image = models.ImageField(upload_to="task_images/", blank=True, help_text="Chart, graph, map or diagram for Task 1.")
    article = models.TextField(blank=True, help_text="The homework article students read before writing.")
    target_language = models.TextField(blank=True, help_text="Words and structures from the article you want students to use, one per line.")
    groups = models.ManyToManyField(ClassGroup, related_name="tasks", blank=True)
    due_date = models.DateField(null=True, blank=True)
    is_published = models.BooleanField(default=True, help_text="Students only see published tasks.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["task_type", "number"]

    def __str__(self):
        return f"{self.short_label} {self.title}"

    @property
    def short_label(self):
        return f"T{self.task_type}·{self.number}"

    @property
    def min_words(self):
        return 150 if self.task_type == self.TASK1 else 250


class Submission(models.Model):
    PENDING, MARKED, FAILED = "pending", "marked", "failed"
    STATUS_CHOICES = [(PENDING, "Being marked"), (MARKED, "Marked"), (FAILED, "Waiting for teacher")]

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="submissions")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="submissions")
    essay = models.TextField()
    word_count = models.PositiveIntegerField(default=0)
    is_rewrite = models.BooleanField(default=False)
    submitted_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    error = models.TextField(blank=True)

    # AI marks
    ai_ta = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    ai_cc = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    ai_lr = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    ai_gra = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    article_use = models.PositiveSmallIntegerField(null=True, blank=True)
    cefr = models.CharField(max_length=4, blank=True)
    feedback = models.JSONField(default=dict, blank=True)
    marked_at = models.DateTimeField(null=True, blank=True)

    # Teacher overrides (leave empty to keep the AI mark)
    t_ta = models.DecimalField("Task Achievement / Response", max_digits=2, decimal_places=1, null=True, blank=True)
    t_cc = models.DecimalField("Coherence & Cohesion", max_digits=2, decimal_places=1, null=True, blank=True)
    t_lr = models.DecimalField("Lexical Resource", max_digits=2, decimal_places=1, null=True, blank=True)
    t_gra = models.DecimalField("Grammatical Range & Accuracy", max_digits=2, decimal_places=1, null=True, blank=True)
    teacher_comment = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"{self.student} – {self.task.short_label}"

    def get_absolute_url(self):
        return reverse("submission_detail", args=[self.pk])

    def band(self, key):
        """Final band for one criterion: the teacher's override if there is one, otherwise the AI's."""
        t = getattr(self, f"t_{key}")
        return t if t is not None else getattr(self, f"ai_{key}")

    @property
    def bands(self):
        return [
            {"key": k, "name": n, "band": self.band(k), "ai": getattr(self, f"ai_{k}"),
             "overridden": getattr(self, f"t_{k}") is not None,
             "comment": (self.feedback.get("criteria") or {}).get(k, "")}
            for k, n in CRITERIA
        ]

    @property
    def overall(self):
        vals = [self.band(k) for k in CRIT_KEYS]
        if any(v is None for v in vals):
            return None
        return ielts_round(sum(Decimal(v) for v in vals) / 4)

    @property
    def is_overridden(self):
        return any(getattr(self, f"t_{k}") is not None for k in CRIT_KEYS)
