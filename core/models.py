import hashlib
import re
import math
import secrets
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.urls import reverse
from django.utils.functional import cached_property

from . import quiz
from . import schemes as sch


def private_storage():
    """Recordings: never served by address, only through the task_audio page, which checks who is asking."""
    return FileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT)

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


WEEKDAYS = [("1", "Mon"), ("2", "Tue"), ("3", "Wed"), ("4", "Thu"), ("5", "Fri"), ("6", "Sat"), ("7", "Sun")]


def days_from_name(name):
    """Lesson days from a group name like MULTI2460900, Multilevel246 or 'IELTS 135 0900': '246' = Tue, Thu, Sat."""
    m = re.match(r"^[A-Za-z]+([1-7]{3})(\d{4})?$", re.sub(r"[^A-Za-z0-9]", "", name or ""))
    return "".join(sorted(set(m.group(1)))) if m else ""


class ClassGroup(models.Model):
    name = models.CharField(max_length=100)
    course = models.CharField("Group type", max_length=12, choices=sch.COURSE_CHOICES, default="ielts",
                              help_text="Decides which homework types and marking criteria fit this group.")
    join_code = models.CharField(max_length=8, unique=True, default=new_join_code)
    open_signup = models.BooleanField("Sign-up link is open", default=False,
                                      help_text="Anyone with the link can make an account and join this group.")
    max_students = models.PositiveIntegerField("Places", null=True, blank=True,
                                               help_text="Leave empty for no limit.")
    monthly_fee = models.PositiveIntegerField("Monthly fee (so'm)", default=0,
                                              help_text="What each student pays per month, e.g. 300000.")
    lesson_days = models.CharField("Lesson days", max_length=7, blank=True, default="",
                                   help_text="Weekdays the group meets, 1=Mon ... 7=Sun, e.g. 135 or 246.")
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="teaching_groups")
    students = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="class_groups", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("teacher_group", args=[self.pk])

    @property
    def is_full(self):
        return self.max_students is not None and self.students.count() >= self.max_students

    @property
    def weekdays(self):
        """Lesson weekdays as numbers, 1=Mon ... 7=Sun."""
        return sorted({int(c) for c in (self.lesson_days or days_from_name(self.name)) if c in "1234567"})

    @property
    def lesson_time(self):
        """Start time from the end of the name: IELTS1350900 -> 09:00."""
        m = re.search(r"(\d{2})(\d{2})$", re.sub(r"[^A-Za-z0-9]", "", self.name or ""))
        if m and int(m.group(1)) < 24 and int(m.group(2)) < 60 and len(re.sub(r"[^0-9]", "", self.name)) >= 7:
            return f"{m.group(1)}:{m.group(2)}"
        return ""

    @property
    def weekday_names(self):
        names = dict(WEEKDAYS)
        return ", ".join(names[str(d)] for d in self.weekdays)

    def save(self, *args, **kwargs):
        if not self.lesson_days:
            self.lesson_days = days_from_name(self.name)
        super().save(*args, **kwargs)


class Task(models.Model):
    TASK1, TASK2 = 1, 2

    task_type = models.PositiveSmallIntegerField("Type of homework", choices=sch.KIND_CHOICES, default=TASK2,
                                                 help_text="This also decides the marking criteria.")
    number = models.PositiveSmallIntegerField(default=1, help_text="Homework number within its type, e.g. 1, 2, 3...")
    word_min = models.PositiveSmallIntegerField("Minimum words", null=True, blank=True,
                                                help_text="Leave empty for the usual length of this type.")
    lesson = models.PositiveSmallIntegerField(null=True, blank=True,
                                              help_text="Lesson number. Tasks with the same lesson number are shown together.")
    lesson_title = models.CharField(max_length=120, blank=True, help_text="Optional, e.g. Introductions and overviews.")
    section = models.CharField("Part of the lesson", max_length=80, blank=True,
                               help_text="Optional heading, e.g. Listening Part 1: Easy. Tasks with the same heading are shown together.")
    focus = models.CharField("What students write", max_length=20, choices=sch.FOCUS_CHOICES, default="full",
                             help_text="Choose a part only (e.g. introduction and overview) for practice homework.")
    title = models.CharField(max_length=200)
    question = models.TextField(help_text="The exam question exactly as students should see it.")
    image = models.ImageField(upload_to="task_images/", blank=True, help_text="Chart, graph, map or diagram for Task 1.")
    article = models.TextField(blank=True, help_text="The homework article students read before writing.")
    audio = models.FileField("Recording", upload_to="audio/", storage=private_storage, blank=True)
    quiz_text = models.TextField("Questions and answers", blank=True)
    target_language = models.TextField(blank=True, help_text="Words and structures from the article you want students to use, one per line.")
    groups = models.ManyToManyField(ClassGroup, related_name="tasks", blank=True)
    due_date = models.DateField(null=True, blank=True)
    is_published = models.BooleanField(default=True, help_text="Students only see published tasks.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = [models.F("lesson").asc(nulls_first=True), "task_type", "number"]

    def __str__(self):
        return f"{self.short_label} {self.title}"

    @property
    def script_first(self):
        """A listening task's text is its script: students read it before the questions open."""
        return self.is_listening and bool(self.article.strip())

    @property
    def coming_soon(self):
        """An empty slot: students see it, but there is nothing to answer yet."""
        if self.is_quiz:
            return not self.quiz or (self.is_listening and not self.audio)
        return not (self.question.strip() or self.image or self.article.strip())

    @property
    def is_quiz(self):
        return self.task_type in sch.QUIZ_KINDS

    @property
    def is_listening(self):
        return self.task_type == sch.LISTENING

    @cached_property
    def quiz(self):
        """The questions of a listening or reading task."""
        return quiz.questions_or_empty(self.quiz_text) if self.is_quiz else []

    @property
    def audio_url(self):
        """A new address for every new recording, so phones never play an old one."""
        if not self.audio:
            return ""
        version = hashlib.sha1(self.audio.name.encode()).hexdigest()[:8]
        return f"{reverse('task_audio', args=[self.pk])}?v={version}"

    @property
    def focus_info(self):
        return sch.FOCUS.get(self.focus, sch.FOCUS["full"])

    @property
    def is_part(self):
        return self.focus != "full" and not self.is_quiz

    @property
    def kind(self):
        return sch.KINDS.get(self.task_type, sch.KINDS[2])

    @property
    def scheme_key(self):
        return self.kind["scheme"]

    @property
    def scheme(self):
        return sch.scheme(self.scheme_key)

    @property
    def short_label(self):
        if self.lesson:
            return f"L{self.lesson}·{self.number}"
        return f"{self.kind['prefix']}·{self.number}"

    @property
    def minutes(self):
        """Suggested time: for the writing timer, or for all the questions."""
        if self.is_quiz:
            return max(5, len(self.quiz) if self.is_listening else 2 * len(self.quiz))
        if self.is_part:
            return {"intro_overview": 10, "intro": 8, "body": 12}.get(self.focus, 10)
        return {1: 20, 2: 40, 3: 15, 4: 20, 5: 40, 6: 30}.get(self.task_type, 30)

    @property
    def min_words(self):
        return self.word_min or self.focus_info["words"] or self.kind["words"]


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
    ai_ps = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)  # 5th criterion (Multi-level)
    article_use = models.PositiveSmallIntegerField(null=True, blank=True)
    cefr = models.CharField(max_length=4, blank=True)
    feedback = models.JSONField(default=dict, blank=True)
    marked_at = models.DateTimeField(null=True, blank=True)

    # Teacher overrides (leave empty to keep the AI mark)
    t_ta = models.DecimalField("Task Achievement / Response", max_digits=2, decimal_places=1, null=True, blank=True)
    t_cc = models.DecimalField("Coherence & Cohesion", max_digits=2, decimal_places=1, null=True, blank=True)
    t_lr = models.DecimalField("Lexical Resource", max_digits=2, decimal_places=1, null=True, blank=True)
    t_gra = models.DecimalField("Grammatical Range & Accuracy", max_digits=2, decimal_places=1, null=True, blank=True)
    t_ps = models.DecimalField("Punctuation & spelling", max_digits=2, decimal_places=1, null=True, blank=True)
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
    def scheme(self):
        return self.task.scheme

    @property
    def is_ielts(self):
        return self.task.scheme_key == sch.IELTS

    @property
    def crit_keys(self):
        """The criteria this piece is marked on. Multi-level work marked before the 5th criterion keeps 4."""
        keys = [k for k, _j, _n in self.scheme["criteria"]]
        if "ps" in keys and self.band("ps") is None and self.band("ta") is not None:
            keys.remove("ps")
        return keys

    @property
    def bands(self):
        sc = self.scheme
        keys = self.crit_keys
        return [
            {"key": k, "name": n, "band": self.band(k), "ai": getattr(self, f"ai_{k}"), "max": sc["max"],
             "overridden": getattr(self, f"t_{k}") is not None,
             "comment": (self.feedback.get("criteria") or {}).get(k, ""),
             "next": (self.feedback.get("next_band") or {}).get(k, ""),
             "target": self._next_level(self.band(k), sc)}
            for k, _json, n in sc["criteria"] if k in keys
        ]

    @staticmethod
    def _next_level(v, sc):
        if v is None:
            return None
        nxt = math.floor(float(v)) + 1
        return f"{min(nxt, sc['max']):g}"

    @property
    def overall(self):
        """IELTS: the overall band. Other schemes: the total of the scores."""
        vals = [self.band(k) for k in self.crit_keys]
        if any(v is None for v in vals):
            return None
        if self.is_ielts:
            return ielts_round(sum(Decimal(v) for v in vals) / 4)
        return float(sum(Decimal(v) for v in vals))

    @property
    def max_total(self):
        return 9 if self.is_ielts else self.scheme["max"] * len(self.crit_keys)

    @property
    def percent(self):
        o = self.overall
        return None if o is None else round(o / self.max_total * 100)

    @property
    def score75(self):
        """Multi-level: the total on the exam's 0-75 scale."""
        o = self.overall
        if o is None or self.task.scheme_key != sch.MULTILEVEL:
            return None
        return int(o / self.max_total * 75 + 0.5)

    @property
    def ml_level(self):
        """Multi-level: below 51 = B1, 51-64 = B2, 65-75 = C1."""
        s = self.score75
        if s is None:
            return ""
        return "C1" if s >= 65 else "B2" if s >= 51 else "B1"

    @property
    def overall_display(self):
        o = self.overall
        if o is None:
            return "–"
        if self.is_ielts:
            return f"{o:.1f}"
        if self.score75 is not None:
            return f"{self.score75}/75 · {self.ml_level}"
        return f"{o:g}/{self.max_total:g}"

    @property
    def is_overridden(self):
        return any(getattr(self, f"t_{k}") is not None for k in self.crit_keys)


class ScriptStep(models.Model):
    """How far a student is in a listening task that shows its script before the questions. Steps only go forward."""
    LISTEN, READ, ANSWER = 1, 2, 3
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="script_steps")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="script_steps")
    step = models.PositiveSmallIntegerField(default=LISTEN)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["task", "student"], name="one_script_step_per_student")]

    def __str__(self):
        return f"{self.student} – {self.task.short_label}: step {self.step}"


class QuizAttempt(models.Model):
    """One try at a listening or reading task. The score always follows the task's current answer key.

    It has the same properties as a Submission where homework lists and registers need them.
    """
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="attempts")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="quiz_attempts")
    answers = models.JSONField(default=dict, blank=True)  # question number -> letter or typed answer
    is_rewrite = models.BooleanField("Tried again", default=False)  # only first tries count for progress
    submitted_at = models.DateTimeField(auto_now_add=True)

    status = Submission.MARKED
    cefr = ""

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"{self.student} – {self.task.short_label}"

    def get_absolute_url(self):
        return reverse("quiz_result", args=[self.pk])

    def get_status_display(self):
        return "Marked"

    @cached_property
    def rows(self):
        return quiz.check(self.task.quiz, self.answers)

    @property
    def score(self):
        return sum(r["ok"] for r in self.rows)

    @property
    def total(self):
        return len(self.rows)

    @property
    def overall(self):
        return self.score if self.total else None

    @property
    def percent(self):
        return round(100 * self.score / self.total) if self.total else None

    @property
    def overall_display(self):
        return f"{self.score}/{self.total}" if self.total else "–"


class Draft(models.Model):
    """A student's unsent answer, saved while they type so it is never lost."""
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="drafts")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="drafts")
    text = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("task", "student")]


class AttendanceDay(models.Model):
    """One lesson day for a group: the teacher marks who came."""
    group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name="attendance_days")
    date = models.DateField()
    note = models.CharField(max_length=120, blank=True, help_text="Optional, e.g. Lesson 3 or Mock test.")

    class Meta:
        ordering = ["-date"]
        unique_together = [("group", "date")]

    def __str__(self):
        return f"{self.group} {self.date}"


class DayOff(models.Model):
    """A lesson day with no lesson (a holiday or a cancelled class). No group = all the teacher's groups."""
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="days_off")
    group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, null=True, blank=True, related_name="days_off")
    date = models.DateField()

    class Meta:
        ordering = ["date"]
        unique_together = [("teacher", "group", "date")]

    def __str__(self):
        return f"{self.date} off ({self.group or 'all groups'})"


class Attendance(models.Model):
    PRESENT, LATE, ABSENT = "present", "late", "absent"
    STATUS_CHOICES = [(PRESENT, "Present"), (LATE, "Late"), (ABSENT, "Absent")]

    day = models.ForeignKey(AttendanceDay, on_delete=models.CASCADE, related_name="marks")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="attendance")
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default=PRESENT)

    class Meta:
        unique_together = [("day", "student")]


class Payment(models.Model):
    """A student's tuition for one group and one month (month is stored as its first day)."""
    group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name="payments")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="payments")
    month = models.DateField()
    amount_due = models.PositiveIntegerField(default=0)
    amount_paid = models.PositiveIntegerField(default=0)
    paid_on = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["-month"]
        unique_together = [("group", "student", "month")]

    @property
    def owed(self):
        return max(0, self.amount_due - self.amount_paid)

    @property
    def over(self):
        return max(0, self.amount_paid - self.amount_due)

    @property
    def status(self):
        if self.amount_paid > self.amount_due:
            return "over"
        if self.amount_due == 0:
            return "free"
        if self.amount_paid >= self.amount_due:
            return "paid"
        return "part" if self.amount_paid else "owes"


class StudentFee(models.Model):
    """A student's usual monthly fee in a group when it differs from the group's fee (discounts, free places)."""
    group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name="student_fees")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="fees")
    fee = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("group", "student")]
