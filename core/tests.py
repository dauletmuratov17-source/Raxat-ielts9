"""Run with:  python manage.py test"""
import datetime as dt
import tempfile
from io import StringIO
from decimal import Decimal
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from . import ai, quiz
from .models import ClassGroup, QuizAttempt, Submission, Task, User, ielts_round

FAKE = {
    "task_achievement_or_response": {"band": 6.5, "comment": "Clear position."},
    "coherence_and_cohesion": {"band": 6, "comment": "Good paragraphs."},
    "lexical_resource": {"band": 6.4, "comment": "Some range."},
    "grammatical_range_and_accuracy": {"band": 5.5, "comment": "Many article errors."},
    "grammar_errors": [{"original": "a informations", "correction": "information", "reason": "uncountable", "type": "Plurals and countability"}],
    "vocabulary_errors": [{"original": "make a research", "correction": "do research", "reason": "collocation", "type": "Collocation"}],
    "upgrades": [{"plain": "big", "better": "substantial"}],
    "article": {"used": ["urban sprawl"], "missed": ["infrastructure"], "ideas": "Adapted well.", "score": 6},
    "cefr": "B2",
    "summary": "Good structure; work on articles.",
    "next_steps": ["Review uncountable nouns."],
}


def sync_mark(pk):
    ai.mark_submission(pk)


@override_settings(ANTHROPIC_API_KEY="test-key")
class FlowTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("rakhat", password="pass12345!", role=User.TEACHER)
        self.group = ClassGroup.objects.create(name="Evening B2", teacher=self.teacher)
        self.task = Task.objects.create(task_type=2, number=1, title="Cities", question="Discuss...", article="Urban sprawl and infrastructure...")
        self.task.groups.add(self.group)

    def test_rounding(self):
        self.assertEqual(ielts_round(6.125), 6.0)
        self.assertEqual(ielts_round(6.25), 6.5)
        self.assertEqual(ielts_round(6.75), 7.0)

    @override_settings(ALLOW_SIGNUP=True)
    @mock.patch("core.ai.mark_in_background", side_effect=sync_mark)
    @mock.patch("core.ai._call_claude", return_value=FAKE)
    def test_full_flow(self, _claude, _bg):
        # Student signs up with the group code
        r = self.client.post(reverse("signup"), {
            "full_name": "Aruzhan K", "username": "aruzhan", "password": "secret1",
            "group": self.group.pk,
        })
        self.assertRedirects(r, reverse("student_dashboard"))
        student = User.objects.get(username="aruzhan")
        self.assertIn(self.group, student.class_groups.all())

        r = self.client.get(reverse("student_dashboard"))
        self.assertContains(r, "Cities")

        # Submit essay, gets marked
        r = self.client.post(reverse("task_detail", args=[self.task.pk]), {"essay": "word " * 260})
        sub = Submission.objects.get()
        self.assertRedirects(r, reverse("submission_detail", args=[sub.pk]))
        sub.refresh_from_db()
        self.assertEqual(sub.status, Submission.MARKED)
        self.assertEqual(sub.ai_lr, Decimal("6.5"))  # snapped to half band
        self.assertEqual(sub.overall, 6.0)  # (6.5+6+6.5+5.5)/4 = 6.125 -> 6
        self.assertEqual(sub.article_use, 6)
        r = self.client.get(sub.get_absolute_url())
        self.assertContains(r, "do research")
        self.assertNotContains(r, "Save marks")  # students can't override

        # Rewrite
        self.client.post(reverse("task_detail", args=[self.task.pk]), {"essay": "better " * 260})
        self.assertTrue(Submission.objects.filter(is_rewrite=True).exists())

        # Student cannot open teacher pages
        self.assertEqual(self.client.get(reverse("teacher_dashboard")).status_code, 302)
        self.assertEqual(self.client.get(reverse("task_list")).status_code, 302)

        # Teacher reviews
        self.client.force_login(self.teacher)
        for name, args in [("teacher_dashboard", []), ("teacher_group", [self.group.pk]),
                           ("teacher_student", [student.pk]), ("task_list", []),
                           ("submission_list", []), ("task_new", [])]:
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200, name)
        r = self.client.get(reverse("teacher_group", args=[self.group.pk]))
        self.assertContains(r, "Aruzhan")
        r = self.client.post(sub.get_absolute_url(), {"t_ta": "", "t_cc": "", "t_lr": "", "t_gra": "6.5", "teacher_comment": "Nice"})
        sub.refresh_from_db()
        self.assertEqual(sub.t_gra, Decimal("6.5"))
        self.assertEqual(sub.overall, 6.5)  # (6.5+6+6.5+6.5)/4 = 6.375 -> 6.5

    @override_settings(ANTHROPIC_API_KEY="")
    @mock.patch("core.ai.mark_in_background", side_effect=sync_mark)
    def test_no_key_goes_to_teacher(self, _bg):
        s = User.objects.create_user("s1", password="pass12345!")
        self.group.students.add(s)
        self.client.force_login(s)
        self.client.post(reverse("task_detail", args=[self.task.pk]), {"essay": "hello " * 50})
        sub = Submission.objects.get()
        self.assertEqual(sub.status, Submission.FAILED)
        self.assertContains(self.client.get(sub.get_absolute_url()), "Your teacher will mark it soon")

    def test_other_student_cannot_see_submission(self):
        a = User.objects.create_user("a", password="pass12345!")
        b = User.objects.create_user("b", password="pass12345!")
        sub = Submission.objects.create(task=self.task, student=a, essay="x")
        self.client.force_login(b)
        self.assertEqual(self.client.get(sub.get_absolute_url()).status_code, 403)

    def test_schema_is_valid_shape(self):
        content = ai._build_content(Submission(task=self.task, essay="Hi", word_count=1))
        self.assertIn("HOMEWORK ARTICLE", content[-1]["text"])
        self.assertFalse(ai.SCHEMA["additionalProperties"])


@override_settings(ALLOW_SIGNUP=True)
class SignupFormTests(TestCase):
    def test_signup_without_groups_needs_only_three_fields(self):
        r = self.client.get(reverse("signup"))
        self.assertNotContains(r, "Your group")
        r = self.client.post(reverse("signup"), {"full_name": "Ali", "username": "ali", "password": "abcdef"})
        self.assertRedirects(r, reverse("student_dashboard"))
        self.assertEqual(User.objects.get(username="ali").first_name, "Ali")

    def test_join_link_preselects_group_and_duplicate_username_rejected(self):
        t = User.objects.create_user("t", password="x" * 8, role=User.TEACHER)
        g = ClassGroup.objects.create(name="Evening", teacher=t)
        r = self.client.get(reverse("signup") + f"?code={g.join_code}")
        self.assertContains(r, f'value="{g.pk}" selected')
        r = self.client.post(reverse("signup"), {"full_name": "T", "username": "T", "password": "abcdef", "group": g.pk})
        self.assertContains(r, "This username is taken")


class TeacherCreatesStudentsTests(TestCase):
    def setUp(self):
        self.t = User.objects.create_user("teach", password="x" * 8, role=User.TEACHER)
        self.g = ClassGroup.objects.create(name="Evening", teacher=self.t)

    def test_signup_closed_by_default(self):
        r = self.client.get(reverse("signup"))
        self.assertRedirects(r, reverse("login"))
        self.assertNotContains(self.client.get(reverse("login")), "Create your account")

    def test_teacher_adds_student_and_resets_password(self):
        self.client.force_login(self.t)
        r = self.client.post(reverse("teacher_group", args=[self.g.pk]),
                             {"add_student": "1", "full_name": "Aruzhan Karimova", "username": "aruzhan", "password": "abc123"},
                             follow=True)
        self.assertContains(r, "password abc123")
        s = User.objects.get(username="aruzhan")
        self.assertEqual((s.first_name, s.last_name, s.role), ("Aruzhan", "Karimova", User.STUDENT))
        self.assertIn(self.g, s.class_groups.all())
        # duplicate username shows the error on the page
        r = self.client.post(reverse("teacher_group", args=[self.g.pk]),
                             {"add_student": "1", "full_name": "X", "username": "Aruzhan", "password": "abc123"})
        self.assertContains(r, "This username is taken")
        # reset password
        self.client.post(reverse("teacher_student", args=[s.pk]), {"new_password": "newpass9"})
        s.refresh_from_db()
        self.assertTrue(s.check_password("newpass9"))
        self.client.logout()
        self.assertTrue(self.client.login(username="aruzhan", password="newpass9"))


class DeleteTests(TestCase):
    def setUp(self):
        self.t = User.objects.create_user("teach", password="x" * 8, role=User.TEACHER)
        self.g = ClassGroup.objects.create(name="Evening", teacher=self.t)
        self.s = User.objects.create_user("stud", password="x" * 8, role=User.STUDENT)
        self.g.students.add(self.s)
        self.client.force_login(self.t)

    def test_group_page_lists_students_without_tasks(self):
        r = self.client.get(reverse("teacher_group", args=[self.g.pk]))
        self.assertContains(r, "Students (1)")
        self.assertContains(r, "stud")

    def test_delete_student_account(self):
        self.client.post(reverse("teacher_group", args=[self.g.pk]), {"delete_student": self.s.pk})
        self.assertFalse(User.objects.filter(username="stud").exists())

    def test_cannot_delete_teacher_via_group(self):
        self.g.students.add(self.t)
        self.client.post(reverse("teacher_group", args=[self.g.pk]), {"delete_student": self.t.pk})
        self.assertTrue(User.objects.filter(username="teach").exists())

    def test_delete_group_keeps_students(self):
        r = self.client.post(reverse("teacher_group", args=[self.g.pk]), {"delete_group": "1"})
        self.assertRedirects(r, reverse("teacher_dashboard"))
        self.assertFalse(ClassGroup.objects.exists())
        self.assertTrue(User.objects.filter(username="stud").exists())


@override_settings(ANTHROPIC_API_KEY="")
class PasteMarkingTests(TestCase):
    def setUp(self):
        self.t = User.objects.create_user("teach", password="x" * 8, role=User.TEACHER, is_superuser=True)
        self.s = User.objects.create_user("stud", password="x" * 8, role=User.STUDENT)
        g = ClassGroup.objects.create(name="G", teacher=self.t)
        g.students.add(self.s)
        self.task = Task.objects.create(task_type=1, number=1, title="Graph", question="Describe", is_published=True)
        self.task.groups.add(g)

    def test_no_key_submit_waits_for_teacher_and_paste_marks(self):
        self.client.force_login(self.s)
        self.client.post(reverse("task_detail", args=[self.task.pk]), {"essay": "word " * 160})
        sub = Submission.objects.get()
        self.assertEqual(sub.status, Submission.FAILED)
        r = self.client.get(sub.get_absolute_url())
        self.assertContains(r, "Your teacher will mark it soon")
        self.assertNotContains(r, "ANTHROPIC")

        self.client.force_login(self.t)
        r = self.client.get(reverse("pending_marking"))
        self.assertEqual(r.json()["pending"][0]["id"], sub.pk)
        data = dict(FAKE)
        import json
        r = self.client.post(sub.get_absolute_url(), {"marking_json": json.dumps(data)}, follow=True)
        self.assertContains(r, "Marking saved")
        sub.refresh_from_db()
        self.assertEqual(sub.status, Submission.MARKED)
        self.assertIsNotNone(sub.overall)
        self.assertEqual(self.client.get(reverse("pending_marking")).json()["pending"], [])

    def test_bad_paste_shows_error(self):
        sub = Submission.objects.create(task=self.task, student=self.s, essay="x", word_count=1, status=Submission.FAILED)
        self.client.force_login(self.t)
        r = self.client.post(sub.get_absolute_url(), {"marking_json": "{not json"}, follow=True)
        self.assertContains(r, "Could not read that marking")


ML = {
    "task_completion": {"band": 4, "comment": "All points covered, a little short."},
    "organisation": {"band": 4.5, "comment": "Clear greeting and closing."},
    "vocabulary": {"band": 3.6, "comment": "Some informal words in a formal letter."},
    "grammar": {"band": 4, "comment": "Mostly accurate."},
    "punctuation_and_spelling": {"band": 4, "comment": "A few missing commas."},
    "grammar_errors": [], "vocabulary_errors": [{"original": "wanna", "correction": "would like to",
                                                 "reason": "Too informal.", "type": "Word choice"}],
    "upgrades": [], "article": {"used": [], "missed": [], "ideas": "", "score": 0},
    "cefr": "B2", "summary": "Good letter.", "next_steps": ["Use formal phrases."],
}
GEN = {
    "content": {"band": 4, "comment": "c"}, "communicative_achievement": {"band": 3, "comment": "c"},
    "organisation": {"band": 3.4, "comment": "c"}, "language": {"band": 3, "comment": "c"},
    "grammar_errors": [], "vocabulary_errors": [], "upgrades": [],
    "article": {"used": [], "missed": [], "ideas": "", "score": 0},
    "cefr": "A2", "summary": "s", "next_steps": [],
}


class GroupTypeTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pass12345!", role=User.TEACHER)
        self.ml = ClassGroup.objects.create(name="MULTI1", teacher=self.teacher, course="multilevel")
        self.ge = ClassGroup.objects.create(name="GE1", teacher=self.teacher, course="general")
        self.letter = Task.objects.create(task_type=4, number=1, title="Complaint", question="Write to the manager...")
        self.letter.groups.add(self.ml)
        self.topic = Task.objects.create(task_type=6, number=1, title="My city", question="Describe your city.")
        self.topic.groups.add(self.ge)
        self.s1 = User.objects.create_user("s1", password="pass12345!")
        self.ml.students.add(self.s1)
        self.s2 = User.objects.create_user("s2", password="pass12345!")
        self.ge.students.add(self.s2)

    def test_multilevel_marking_and_pages(self):
        sub = Submission.objects.create(task=self.letter, student=self.s1, essay="Dear Sir...", word_count=130)
        ai.apply_result(sub, ai.validate_result(dict(ML), "multilevel"))
        sub.refresh_from_db()
        self.assertEqual(self.letter.short_label, "FL·1")
        self.assertEqual(sub.ai_lr, Decimal("3.5"))
        self.assertEqual(sub.overall, 20.0)
        self.assertEqual(sub.overall_display, "50/75 · B1")
        self.assertEqual(sub.ml_level, "B1")
        self.assertEqual(sub.percent, 67)
        self.client.force_login(self.teacher)
        r = self.client.get(sub.get_absolute_url())
        self.assertContains(r, "Task achievement")
        self.assertContains(r, "Punctuation &amp; spelling")
        self.assertContains(r, "Total score")
        self.assertContains(r, "Keep AI score")
        self.assertContains(self.client.get(reverse("teacher_group", args=[self.ml.pk])), "50/75")
        self.assertContains(self.client.get(reverse("teacher_student", args=[self.s1.pk])), "Coherence")
        self.client.force_login(self.s1)
        self.assertContains(self.client.get(reverse("student_dashboard")), "50/75 · B1")
        # teacher override on a 0-6 scale
        self.client.force_login(self.teacher)
        self.client.post(sub.get_absolute_url(), {"t_ta": "5.0", "t_cc": "", "t_lr": "", "t_gra": "", "t_ps": "", "teacher_comment": ""})
        sub.refresh_from_db()
        self.assertEqual(sub.overall, 21.0)
        self.assertEqual(sub.overall_display, "53/75 · B2")
        # work marked before the fifth criterion keeps its four and its total out of 24
        old = Submission.objects.create(task=self.letter, student=self.s1, essay="Dear Sir...", word_count=130,
                                        ai_ta=4, ai_cc=4.5, ai_lr=3.5, ai_gra=4, status=Submission.MARKED)
        self.assertEqual(old.overall_display, "50/75 · B1")
        self.assertEqual(len(old.bands), 4)

    def test_general_scheme_whole_points(self):
        sub = Submission.objects.create(task=self.topic, student=self.s2, essay="My city is...", word_count=110)
        ai.apply_result(sub, ai.validate_result(dict(GEN), "general"))
        sub.refresh_from_db()
        self.assertEqual(sub.ai_lr, Decimal("3"))
        self.assertEqual(sub.overall_display, "13/20")

    def test_wrong_scheme_rejected(self):
        with self.assertRaises(ValueError):
            ai.validate_result(dict(ML), "ielts")

    def test_rubric_and_schema_per_scheme(self):
        self.assertIn("task_completion", ai.schema_for("multilevel")["required"])
        self.assertIn("communicative_achievement", ai.schema_for("general")["properties"])
        self.assertIn("0 to 6", ai.rubric_for("multilevel"))

    def test_task_form_blocks_wrong_group(self):
        self.client.force_login(self.teacher)
        r = self.client.post(reverse("task_new"), {
            "task_type": 2, "number": 1, "title": "Essay", "question": "Q", "groups": [self.ml.pk],
            "is_published": "on"})
        self.assertContains(r, "doesn&#x27;t suit MULTI1")
        r = self.client.post(reverse("task_new"), {
            "task_type": 3, "number": 2, "title": "Letter to a friend", "question": "Q", "groups": [self.ml.pk],
            "is_published": "on"})
        self.assertEqual(r.status_code, 302)

    def test_pending_json_has_scheme(self):
        Submission.objects.create(task=self.letter, student=self.s1, essay="Dear Sir", word_count=2,
                                  status=Submission.FAILED)
        self.client.force_login(self.teacher)
        d = self.client.get(reverse("pending_marking")).json()
        self.assertEqual(d["pending"][0]["marking_scheme"], "multilevel")
        self.assertIn("multilevel", d["rubrics"])

    def test_group_type_on_create(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher_dashboard"), {"name": "PRE1", "course": "preielts"})
        self.assertEqual(ClassGroup.objects.get(name="PRE1").course, "preielts")


class HomeworkByGroupTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pass12345!", role=User.TEACHER)
        self.ielts = ClassGroup.objects.create(name="IELTS1", teacher=self.teacher, course="ielts")
        self.ml = ClassGroup.objects.create(name="MULTI1", teacher=self.teacher, course="multilevel")
        self.essay = Task.objects.create(task_type=2, number=3, title="Cities", question="Discuss...")
        self.essay.groups.add(self.ielts)
        self.letter = Task.objects.create(task_type=4, number=1, title="Complaint", question="Write...")
        self.letter.groups.add(self.ml)
        self.draft = Task.objects.create(task_type=1, number=2, title="Homework 2 (fill in)", question="...")
        self.s = User.objects.create_user("s", password="pass12345!")
        self.ielts.students.add(self.s)
        Submission.objects.create(task=self.essay, student=self.s, essay="x", word_count=1)
        self.client.force_login(self.teacher)

    def test_group_first_page(self):
        url = reverse("task_list")
        r = self.client.get(url)  # first group is chosen
        self.assertContains(r, "IELTS1")
        self.assertContains(r, "Drafts")
        self.assertContains(r, "+ Add homework")
        r = self.client.get(url + f"?g={self.ielts.pk}")
        self.assertContains(r, "Cities")
        self.assertNotContains(r, "Complaint")
        self.assertContains(r, "1/1 sent")
        self.assertContains(r, f"{reverse('lesson_new')}?group={self.ielts.pk}")
        r = self.client.get(url + "?g=none")
        self.assertContains(r, "Homework 2 (fill in)")
        self.assertNotContains(r, ">Cities<")

    def test_teacher_lesson_page(self):
        self.essay.lesson = 1; self.essay.save()
        g2 = ClassGroup.objects.create(name="IELTS2", teacher=self.teacher, course="ielts")
        r = self.client.get(reverse("task_list") + f"?g={self.ielts.pk}")
        self.assertContains(r, reverse("teacher_lesson", args=[self.ielts.pk, 1]))
        self.assertContains(r, "1/1 finished")
        url = reverse("teacher_lesson", args=[self.ielts.pk, 1])
        r = self.client.get(url)
        self.assertContains(r, "Give this whole lesson")
        self.assertContains(r, "IELTS2")
        self.assertNotContains(r, "MULTI1 (")
        r = self.client.post(reverse("task_list"), {"task": [self.essay.pk], "group": g2.pk, "next": url})
        self.assertRedirects(r, url)
        self.assertIn(g2, self.essay.groups.all())
        # deleting the lesson here keeps it for the other group
        self.client.post(url, {"delete_lesson": "1"})
        self.assertTrue(Task.objects.filter(pk=self.essay.pk).exists())
        self.assertNotIn(self.ielts, Task.objects.get(pk=self.essay.pk).groups.all())

    def test_give_and_remove(self):
        url = reverse("task_list")
        self.client.post(url, {"task": self.draft.pk, "group": self.ielts.pk, "tab": "none"})
        self.assertIn(self.ielts, self.draft.groups.all())
        # an IELTS report can't go to a Multi-level group
        r = self.client.post(url, {"task": self.draft.pk, "group": self.ml.pk}, follow=True)
        self.assertNotIn(self.ml, self.draft.groups.all())
        self.assertContains(r, "doesn&#x27;t suit")
        self.client.post(url, {"task": self.draft.pk, "group": self.ielts.pk, "unassign": "1"})
        self.assertNotIn(self.ielts, self.draft.groups.all())

    def test_new_task_for_group(self):
        url = reverse("task_new") + f"?group={self.ml.pk}"
        r = self.client.get(url)
        self.assertContains(r, "New homework for MULTI1")
        types = [k for k, _ in r.context["form"].fields["task_type"].choices]
        self.assertEqual(types, [3, 4, 5, 7, 8])
        self.assertEqual(r.context["form"].initial["task_type"], 4)
        self.assertEqual(r.context["form"].initial["number"], 2)
        r = self.client.post(url, {"task_type": 3, "number": 1, "title": "Birthday", "question": "Write to a friend",
                                   "groups": [self.ml.pk], "is_published": "on"})
        self.assertRedirects(r, reverse("task_list") + f"?g={self.ml.pk}")
        self.assertTrue(self.ml.tasks.filter(title="Birthday").exists())
        self.assertContains(self.client.get(reverse("teacher_group", args=[self.ml.pk])), "New lesson homework")


def png(name="chart.png"):
    import io
    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT="/tmp/test-media")
class LessonHomeworkTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pass12345!", role=User.TEACHER)
        self.g = ClassGroup.objects.create(name="IELTS1", teacher=self.teacher, course="ielts")
        self.s = User.objects.create_user("s", password="pass12345!")
        self.g.students.add(self.s)
        self.client.force_login(self.teacher)

    def post_lesson(self, **extra):
        data = {"groups": [self.g.pk], "lesson": 1, "lesson_title": "Intros and overviews", "task_type": 1,
                "focus": "intro_overview", "common_question": "Write the introduction and overview.",
                "is_published": "on", "t-TOTAL_FORMS": 2, "t-INITIAL_FORMS": 0,
                "t-0-question": "The graph shows coffee exports.", "t-0-image": png("a.png"),
                "t-1-question": "", "pictures": [png("b.png"), png("c.png")]}
        data.update(extra)
        return self.client.post(reverse("lesson_new") + f"?group={self.g.pk}", data)

    def test_many_tasks_in_one_lesson(self):
        r = self.client.get(reverse("lesson_new") + f"?group={self.g.pk}")
        self.assertEqual(r.context["form"].initial["lesson"], 1)
        r = self.post_lesson()
        self.assertRedirects(r, reverse("task_list") + f"?g={self.g.pk}")
        tasks = list(Task.objects.filter(lesson=1).order_by("number"))
        self.assertEqual(len(tasks), 3)
        self.assertEqual([t.short_label for t in tasks], ["L1·1", "L1·2", "L1·3"])
        self.assertTrue(all(t.image for t in tasks))
        self.assertEqual(tasks[1].question, "Write the introduction and overview.")
        self.assertEqual(tasks[0].min_words, 40)
        self.assertTrue(all(self.g in t.groups.all() for t in tasks))
        # adding more to the same lesson carries on numbering; next new lesson is 2
        self.post_lesson(**{"t-TOTAL_FORMS": 1, "t-0-question": "A map", "pictures": []})
        self.assertEqual(Task.objects.filter(lesson=1).count(), 4)
        self.assertEqual(self.client.get(reverse("lesson_new") + f"?group={self.g.pk}").context["form"].initial["lesson"], 2)
        r = self.client.get(reverse("task_list") + f"?g={self.g.pk}")
        self.assertContains(r, "Lesson 1: Intros and overviews")
        # students see the lesson, the part-only note and the lesson navigation
        self.client.force_login(self.s)
        r = self.client.get(reverse("student_homework"))
        self.assertContains(r, reverse("student_lesson", args=[1]))
        self.assertContains(r, "Intros and overviews")
        self.assertNotContains(r, "Task 3")
        r = self.client.get(reverse("student_lesson", args=[1]))
        self.assertContains(r, "Lesson 1: Intros and overviews")
        self.assertContains(r, "0/4 done")
        self.assertContains(r, "Task 3")
        self.assertEqual(self.client.get(reverse("student_lesson", args=[9])).status_code, 404)
        r = self.client.get(reverse("task_detail", args=[tasks[1].pk]))
        self.assertContains(r, "Write only the introduction")
        self.assertContains(r, 'class="lesson-nav"')
        # marking instructions say it is a part answer
        sub = Submission.objects.create(task=tasks[0], student=self.s, essay="The graph...", word_count=45)
        text = ai._build_content(sub)[-1]["text"]
        self.assertIn("ONLY the introduction and the overview", text)

    def test_picture_without_question_needs_common_question(self):
        r = self.post_lesson(common_question="")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "no question")
        self.assertFalse(Task.objects.exists())

    def test_give_whole_lesson(self):
        self.post_lesson()
        g2 = ClassGroup.objects.create(name="IELTS2", teacher=self.teacher, course="ielts")
        ids = list(Task.objects.values_list("pk", flat=True))
        self.client.post(reverse("task_list"), {"task": ids, "group": g2.pk})
        self.assertEqual(g2.tasks.count(), 3)


class DoubleSaveTests(LessonHomeworkTests):
    def test_double_click_saves_once(self):
        self.post_lesson()
        r = self.post_lesson()
        self.assertEqual(Task.objects.count(), 3)

    def test_adding_new_pictures_soon_after_is_allowed(self):
        self.post_lesson()
        self.post_lesson(**{"t-TOTAL_FORMS": 1, "t-0-question": "", "t-0-image": png("new.png"), "pictures": []})
        self.assertEqual(Task.objects.count(), 4)


@override_settings(ANTHROPIC_API_KEY="")
class ImprovementTests(TestCase):
    def setUp(self):
        self.t = User.objects.create_user("teach", password="x" * 8, role=User.TEACHER)
        self.s = User.objects.create_user("stud", password="x" * 8, first_name="Aru")
        self.s2 = User.objects.create_user("stud2", password="x" * 8, first_name="Bek")
        self.g = ClassGroup.objects.create(name="G", teacher=self.t)
        self.g.students.add(self.s, self.s2)
        self.task = Task.objects.create(task_type=2, number=1, title="Cities", question="Discuss", lesson=1)
        self.task.groups.add(self.g)
        self.task2 = Task.objects.create(task_type=2, number=2, title="Work", question="Discuss", lesson=1)
        self.task2.groups.add(self.g)

    def marked(self, task=None, is_rewrite=False, essay="Cities are big and many people live in them.", **bands):
        sub = Submission.objects.create(task=task or self.task, student=self.s, essay=essay, word_count=120,
                                        is_rewrite=is_rewrite)
        data = dict(FAKE)
        for k, v in bands.items():
            data[k] = {"band": v, "comment": "c"}
        ai.apply_result(sub, ai.validate_result(data, "ielts"))
        sub.refresh_from_db()
        return sub

    def test_draft_autosave_and_restore(self):
        self.client.force_login(self.s)
        url = reverse("task_detail", args=[self.task.pk])
        r = self.client.post(reverse("save_draft", args=[self.task.pk]), {"text": "My half answer"})
        self.assertTrue(r.json()["saved"])
        r = self.client.get(url)
        self.assertContains(r, "My half answer")
        self.assertContains(r, "Start 40-min timer")
        self.client.post(url, {"essay": "word " * 260})
        self.assertFalse(self.s.drafts.exists())
        # a teacher can't save drafts
        self.client.force_login(self.t)
        self.assertEqual(self.client.post(reverse("save_draft", args=[self.task.pk]), {"text": "x"}).status_code, 403)

    def test_fix_first_rewrite_and_compare(self):
        first = self.marked()
        self.client.force_login(self.s)
        r = self.client.get(first.get_absolute_url())
        self.assertContains(r, "Fix these 3 things first")
        self.assertContains(r, "Plurals and countability")
        self.assertContains(r, "Rewrite this answer")
        self.assertContains(r, "Rewrite now")
        r = self.client.get(reverse("task_detail", args=[self.task.pk]) + "?rewrite=1")
        self.assertContains(r, "Cities are big and many people live in them.")
        self.assertContains(r, "Fix these while you rewrite")
        second = self.marked(is_rewrite=True, essay="Cities are large and millions of people live in them.",
                             grammatical_range_and_accuracy=6.5)
        r = self.client.get(second.get_absolute_url())
        self.assertContains(r, "Before and after")
        self.assertContains(r, "+1")
        self.assertContains(r, "<ins>large</ins>")

    def test_student_three_pages(self):
        self.marked()
        self.client.force_login(self.s)
        home = self.client.get(reverse("student_dashboard"))
        self.assertContains(home, "Up next")
        self.assertContains(home, "From your latest feedback")
        self.assertContains(home, reverse("student_progress"))
        self.assertContains(self.client.get(reverse("student_homework")), "My homework")
        prog = self.client.get(reverse("student_progress"))
        self.assertContains(prog, 'data-chart="pts"')
        self.assertContains(prog, 'class="radar"')
        self.marked(task=self.task2, task_achievement_or_response=8)
        self.assertContains(self.client.get(reverse("student_progress")), "First piece vs latest")
        self.client.force_login(self.t)
        self.assertRedirects(self.client.get(reverse("student_progress")), reverse("teacher_dashboard"),
                             fetch_redirect_response=False)

    def test_radar_charts(self):
        self.marked()
        self.marked(task=self.task2, task_achievement_or_response=8)
        self.client.force_login(self.s)
        r = self.client.get(reverse("student_progress"))
        self.assertContains(r, 'class="radar"')
        self.assertContains(r, "Grammar accuracy")
        self.assertContains(r, 'class="latest"')
        self.client.force_login(self.t)
        self.assertContains(self.client.get(reverse("teacher_group", args=[self.g.pk])), "Vocabulary accuracy")
        self.assertContains(self.client.get(reverse("teacher_student", args=[self.s.pk])), 'class="radar"')

    def test_missing_work_and_waiting(self):
        Submission.objects.create(task=self.task, student=self.s, essay="x", word_count=1, status=Submission.FAILED)
        self.client.force_login(self.t)
        r = self.client.get(reverse("teacher_group", args=[self.g.pk]))
        self.assertContains(r, "sent their homework")
        self.assertContains(r, "Copy reminder")
        self.assertContains(r, "Bek")
        self.assertContains(r, "1/2")
        r = self.client.get(reverse("teacher_dashboard"))
        self.assertContains(r, "1 essay waiting to be marked")
        r = self.client.post(reverse("mark_all_waiting"), follow=True)
        self.assertContains(r, "check the essays")

    def test_installable(self):
        r = self.client.get("/sw.js")
        self.assertEqual(r["Content-Type"], "application/javascript")
        self.client.force_login(self.s)
        self.assertContains(self.client.get(reverse("student_dashboard")), "manifest.webmanifest")


RICH = dict(FAKE, **{
    "task_achievement_or_response": {"band": 6, "comment": "Clear position.", "next_band_step": "Give a clear example in each body paragraph."},
    "strengths": ["Your overview \"overall, coffee imports rose\" is clear."],
    "sentences": [{"text": "Cities are big.", "verdict": "good", "note": "Clear topic sentence."},
                  {"text": "Many people lives there.", "verdict": "problem", "note": "lives -> live (plural subject)."},
                  {"text": "It is fine.", "verdict": "ok", "note": ""}],
    "model_answer": "Cities are expanding rapidly, and millions of people now live in them.",
    "exercise": [{"question": "There ___ many reasons.", "options": ["is", "are", "be"], "answer": "are", "explanation": "Plural subject."},
                 {"question": "Bad question", "options": ["a", "b"], "answer": "c", "explanation": "dropped"}],
})


class RichFeedbackTests(ImprovementTests):
    def test_rich_feedback_shows(self):
        import copy
        old = self.marked(task=self.task2)
        old.submitted_at = old.submitted_at.replace(year=2025); old.save()
        sub = Submission.objects.create(task=self.task, student=self.s, essay="Cities are big. Many people lives there.", word_count=120)
        ai.apply_result(sub, ai.validate_result(copy.deepcopy(RICH), "ielts"))
        self.client.force_login(self.s)
        r = self.client.get(sub.get_absolute_url())
        for text in ("What you did well", "To reach band 7:", "Give a clear example", 'class="s-problem"',
                     "lives -&gt; live", "Model answer", "millions of people", "Mini exercise", "There ___ many reasons.",
                     "Since your first homework"):
            self.assertContains(r, text)
        self.assertNotContains(r, "Bad question")
        # old feedback without the new parts still renders
        self.assertEqual(self.client.get(old.get_absolute_url()).status_code, 200)


class AttendanceAndFeesTests(TestCase):
    def setUp(self):
        from django.utils import timezone
        self.today = timezone.localdate()
        self.month = self.today.replace(day=1)
        self.teacher = User.objects.create_user("rakhat", password="pass12345!", role=User.TEACHER)
        self.group = ClassGroup.objects.create(name="Multi A", teacher=self.teacher, monthly_fee=300000)
        self.a = User.objects.create_user("ali", password="pass12345!", first_name="Ali")
        self.b = User.objects.create_user("bek", password="pass12345!", first_name="Bek")
        self.group.students.add(self.a, self.b)
        self.client.login(username="rakhat", password="pass12345!")

    def test_take_attendance_and_student_sees_it(self):
        from .models import Attendance
        url = reverse("group_attendance", args=[self.group.pk])
        self.assertContains(self.client.get(url), "not taken yet")
        r = self.client.post(url, {"date": self.today.isoformat(), f"s{self.a.pk}": "present",
                                   f"s{self.b.pk}": "absent", "note": "Lesson 1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Attendance.objects.get(student=self.b).status, "absent")
        # Saving the same day again updates instead of duplicating
        self.client.post(url, {"date": self.today.isoformat(), f"s{self.a.pk}": "late", f"s{self.b.pk}": "absent"})
        self.assertEqual(Attendance.objects.count(), 2)
        self.assertEqual(Attendance.objects.get(student=self.a).status, "late")
        page = self.client.get(url)
        self.assertContains(page, "already saved")
        self.assertContains(page, "100%")  # Ali: late counts as attended
        self.client.logout()
        self.client.login(username="bek", password="pass12345!")
        me = self.client.get(reverse("student_record"))
        self.assertContains(me, "Multi A")
        self.assertContains(me, "0%")
        self.assertContains(me, "You still owe 300 000 so'm")

    def test_fees_paid_in_full_part_and_overview(self):
        from .models import Payment
        url = reverse("group_fees", args=[self.group.pk])
        page = self.client.get(url)
        self.assertContains(page, "600 000")  # expected for 2 students
        self.client.post(url, {"m": self.month.strftime("%Y-%m"), "full": str(self.a.pk),
                               f"due{self.a.pk}": "300000", f"paid{self.a.pk}": "0",
                               f"due{self.b.pk}": "300000", f"paid{self.b.pk}": "0"})
        p = Payment.objects.get(student=self.a)
        self.assertEqual((p.amount_paid, p.status, p.paid_on), (300000, "paid", self.today))
        self.assertFalse(Payment.objects.filter(student=self.b).exists())
        # Bek pays part, with a note
        self.client.post(url, {"m": self.month.strftime("%Y-%m"),
                               f"due{self.a.pk}": "300000", f"paid{self.a.pk}": "300000",
                               f"due{self.b.pk}": "300000", f"paid{self.b.pk}": "100000", f"note{self.b.pk}": "cash"})
        pb = Payment.objects.get(student=self.b)
        self.assertEqual((pb.owed, pb.status, pb.note), (200000, "part", "cash"))
        ov = self.client.get(reverse("fees_overview"))
        self.assertContains(ov, "400 000")  # collected
        self.assertContains(ov, "200 000")  # owed
        self.assertContains(ov, "Bek")

    def test_set_fee_and_students_cannot_open_teacher_pages(self):
        url = reverse("group_fees", args=[self.group.pk])
        self.client.post(url, {"m": self.month.strftime("%Y-%m"), "set_fee": "1", "monthly_fee": "400000"})
        self.group.refresh_from_db()
        self.assertEqual(self.group.monthly_fee, 400000)
        self.client.logout()
        self.client.login(username="ali", password="pass12345!")
        for name in ("group_fees", "group_attendance"):
            r = self.client.get(reverse(name, args=[self.group.pk]))
            self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get(reverse("fees_overview")).status_code, 302)

    def test_group_form_fee_is_optional(self):
        r = self.client.post(reverse("teacher_dashboard"), {"name": "New G", "course": "ielts"})
        self.assertEqual(ClassGroup.objects.get(name="New G").monthly_fee, 0)


def _xlsx(rows_by_sheet):
    import io
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in rows_by_sheet.items():
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    buf.name = "attendance.xlsx"
    return buf


class ExcelImportTests(TestCase):
    def setUp(self):
        import datetime as dt
        self.teacher = User.objects.create_user("rakhat", password="pass12345!", role=User.TEACHER)
        self.group = ClassGroup.objects.create(name="MULTI2460900", teacher=self.teacher)
        self.periy = User.objects.create_user("periy", password="pass12345!", first_name="Perizat", last_name="Xajimuratova")
        self.group.students.add(self.periy)
        d1, d2, d3 = dt.datetime(2026, 11, 10), dt.datetime(2026, 11, 12), dt.datetime(2026, 11, 14)
        hdr = ["№", "Ф.И.О", "Группа", "Мугалим", "Взнос", d1, d2, d3, "Келген кунлери", "Толеген суммасы", "Санеси", "Карыз"]
        self.file = _xlsx({
            "MULTI 246 0900": [["", "", "", "", "1-ай"], ["", 3], hdr,
                               [1, "Xajimuratova Periyzat", None, "Rakhat", 300000, 0, 1, 1, 2, 300000, None, 0],
                               [2, "Baltabaeva Ulbiyke", None, "Rakhat", 240000, "x", 1, 0, 1, None, None, 240000],
                               [3, None, None, "Rakhat", None, None, None, None, 0, None, None, 0]],
            "SHABLON": [hdr],
        })
        self.client.login(username="rakhat", password="pass12345!")

    def test_preview_then_import(self):
        from .models import Attendance, Payment, StudentFee
        url = reverse("import_excel")
        page = self.client.post(url, {"file": self.file})
        self.assertContains(page, "Xajimuratova Periyzat")
        self.assertContains(page, "Perizat Xajimuratova")  # matched despite spelling and word order
        self.assertContains(page, "New account")
        self.assertEqual(Attendance.objects.count(), 0)  # nothing saved before confirming
        r = self.client.post(url, {"confirm": "1", "g0": str(self.group.pk), "s0_0": "match", "s0_1": "match"})
        self.assertEqual(r.status_code, 302)
        self.group.refresh_from_db()
        self.assertEqual(self.group.monthly_fee, 300000)
        ulbiyke = User.objects.get(last_name="Baltabaeva")
        self.assertFalse(ulbiyke.has_usable_password())
        self.assertIn(ulbiyke, self.group.students.all())
        self.assertEqual(Attendance.objects.filter(student=self.periy, status="absent").count(), 1)
        self.assertEqual(Attendance.objects.filter(student=ulbiyke).count(), 2)  # x is left empty
        self.assertEqual(StudentFee.objects.get(student=ulbiyke).fee, 240000)
        p = Payment.objects.get(student=ulbiyke)
        self.assertEqual((p.amount_due, p.amount_paid, str(p.month)), (240000, 0, "2026-11-01"))
        self.assertEqual(Payment.objects.get(student=self.periy).status, "paid")
        # The fees page shows her own fee for the next month too
        nxt = self.client.get(reverse("group_fees", args=[self.group.pk]) + "?m=2026-12")
        self.assertContains(nxt, 'value="240000"')
        # Importing again doesn't double anything
        self.file.seek(0)
        self.client.post(url, {"file": self.file})
        self.client.post(url, {"confirm": "1", "g0": str(self.group.pk), "s0_0": "match", "s0_1": "match"})
        self.assertEqual(Attendance.objects.count(), 5)
        self.assertEqual(Payment.objects.count(), 2)
        self.assertEqual(User.objects.filter(last_name="Baltabaeva").count(), 1)

    def test_overpaid_and_students_cannot_import(self):
        from .models import Payment
        p = Payment(amount_due=240000, amount_paid=300000)
        self.assertEqual((p.status, p.over, p.owed), ("over", 60000, 0))
        self.client.logout()
        self.client.login(username="periy", password="pass12345!")
        self.assertEqual(self.client.get(reverse("import_excel")).status_code, 302)


class RegisterTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("rakhat", password="pass12345!", role=User.TEACHER)
        self.group = ClassGroup.objects.create(name="MULTI2460900", teacher=self.teacher, monthly_fee=300000)
        self.s = User.objects.create_user("ali", password="pass12345!", first_name="Ali")
        self.group.students.add(self.s)
        self.client.login(username="rakhat", password="pass12345!")

    def test_lesson_days_from_name_and_cells_save(self):
        from .models import Attendance, Payment
        from .records import lesson_weekdays
        self.assertEqual(lesson_weekdays(self.group), [2, 4, 6])
        self.assertEqual(lesson_weekdays(ClassGroup(name="IELTS 135 0900")), [1, 3, 5])
        page = self.client.get(reverse("register") + f"?g={self.group.pk}&m=2026-11")
        self.assertContains(page, 'data-d="2026-11-10"')  # a Tuesday
        self.assertNotContains(page, 'data-d="2026-11-09"')  # a Monday
        save = reverse("register_save")
        r = self.client.post(save, {"g": self.group.pk, "s": self.s.pk, "m": "2026-11", "what": "mark", "d": "2026-11-10", "v": "present"})
        self.assertEqual(r.json()["ok"], True)
        self.assertEqual(Attendance.objects.get().status, "present")
        self.client.post(save, {"g": self.group.pk, "s": self.s.pk, "m": "2026-11", "what": "mark", "d": "2026-11-10", "v": ""})
        self.assertEqual(Attendance.objects.count(), 0)
        r = self.client.post(save, {"g": self.group.pk, "s": self.s.pk, "m": "2026-11", "what": "paid", "v": "100 000"})
        self.assertEqual(r.json()["owed"], 200000)
        r = self.client.post(save, {"g": self.group.pk, "s": self.s.pk, "m": "2026-11", "what": "due", "v": "230000"})
        self.assertEqual(Payment.objects.get().amount_due, 230000)
        # another teacher's group or a student outside the group is refused
        other = User.objects.create_user("x", password="pass12345!")
        r = self.client.post(save, {"g": self.group.pk, "s": other.pk, "what": "mark", "d": "2026-11-10", "v": "present"})
        self.assertEqual(r.status_code, 404)

    def test_today_card_and_tap_tally(self):
        from unittest import mock
        with mock.patch("django.utils.timezone.localdate", return_value=dt.date(2026, 12, 15)):  # a Tuesday
            r = self.client.get(reverse("teacher_dashboard"))
            self.assertContains(r, "MULTI2460900")
            self.assertContains(r, "09:00")
            self.assertContains(r, "Take attendance")
            r = self.client.get(reverse("group_attendance", args=[self.group.pk]))
            self.assertContains(r, "Everyone came")
            self.assertContains(r, 'data-d="2026-12-15"')

    def test_lesson_days_days_off_and_group_setting(self):
        from .models import AttendanceDay, Attendance, DayOff, days_from_name
        self.assertEqual(days_from_name("Multilevel246"), "246")
        self.assertEqual(days_from_name("general1351600"), "135")
        self.assertEqual(self.group.lesson_days, "246")
        url = reverse("register") + f"?g={self.group.pk}&m=2026-12"
        page = self.client.get(url)
        self.assertContains(page, 'data-d="2026-12-29"')
        # an empty day off the schedule is not shown; one with marks is (make-up lesson)
        AttendanceDay.objects.create(group=self.group, date=dt.date(2026, 12, 7))
        d2 = AttendanceDay.objects.create(group=self.group, date=dt.date(2026, 12, 14))
        Attendance.objects.create(day=d2, student=self.s, status="present")
        page = self.client.get(url)
        self.assertNotContains(page, 'data-d="2026-12-07"')
        self.assertContains(page, 'data-d="2026-12-14"')
        # take 29 and 31 Dec off for all groups
        for d in ("2026-12-29", "2026-12-31"):
            self.client.post(url, {"off_date": d, "scope": "all"})
        page = self.client.get(url)
        self.assertNotContains(page, 'data-d="2026-12-29"')
        self.assertEqual(DayOff.objects.filter(group__isnull=True).count(), 2)
        other = ClassGroup.objects.create(name="IELTS1350900", teacher=self.teacher)
        other.students.add(self.s)
        page = self.client.get(reverse("register") + f"?g={other.pk}&m=2026-12")
        self.assertContains(page, 'data-d="2026-12-30"')  # a Wednesday, still on
        self.client.post(url, {"restore": DayOff.objects.get(date=dt.date(2026, 12, 29)).pk})
        self.assertContains(self.client.get(url), 'data-d="2026-12-29"')
        # change the lesson days on the group page
        self.client.post(reverse("teacher_group", args=[self.group.pk]),
                         {"rename": "1", "name": "MULTI2460900", "course": self.group.course, "monthly_fee": "300000", "days": ["1", "3"]})
        self.group.refresh_from_db()
        self.assertEqual(self.group.weekdays, [1, 3])
        page = self.client.get(reverse("group_attendance", args=[self.group.pk]) + "?date=2026-12-02")
        self.assertContains(page, "?date=2026-12-07")
        self.assertNotContains(page, "?date=2026-12-08")


@override_settings(ANTHROPIC_API_KEY="")
class ComingSoonTests(TestCase):
    """An empty slot is visible to students but can't be answered until the teacher fills it in."""

    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pass12345!", role=User.TEACHER)
        self.group = ClassGroup.objects.create(name="MULTI1", teacher=self.teacher, course="multilevel")
        self.s = User.objects.create_user("s", password="pass12345!")
        self.group.students.add(self.s)
        self.slot = Task.objects.create(task_type=3, number=1, lesson=2, lesson_title="28 Dec: Listening",
                                        title="Homework 2", question="")
        self.slot.groups.add(self.group)
        self.url = reverse("task_detail", args=[self.slot.pk])

    def test_student_sees_slot_but_cannot_answer(self):
        self.client.force_login(self.s)
        r = self.client.get(self.url)
        self.assertContains(r, "Coming soon")
        self.assertNotContains(r, "Submit for marking")
        self.assertNotContains(r, "informal email")
        self.client.post(self.url, {"essay": "My early answer to nothing at all."})
        self.assertEqual(Submission.objects.count(), 0)
        self.assertEqual(self.client.post(reverse("save_draft", args=[self.slot.pk]), {"text": "x"}).status_code, 403)

    def test_empty_slots_are_not_unfinished_work(self):
        self.client.force_login(self.s)
        r = self.client.get(reverse("student_dashboard"))
        self.assertContains(r, "Your homework is coming soon")
        self.assertNotContains(r, "Start writing")
        r = self.client.get(reverse("student_homework"))
        self.assertContains(r, "28 Dec: Listening")
        self.assertContains(r, "Coming soon")
        self.assertNotContains(r, "Not started")
        self.assertContains(self.client.get(reverse("student_lesson", args=[2])), "Coming soon")
        self.client.force_login(self.teacher)
        r = self.client.get(reverse("task_list") + f"?g={self.group.pk}")
        self.assertContains(r, "coming soon")
        self.assertNotContains(r, "Copy reminder")
        self.assertNotContains(r, "informal email")
        r = self.client.get(reverse("teacher_lesson", args=[self.group.pk, 2]))
        self.assertNotContains(r, "Copy reminder")
        self.assertNotContains(r, "has sent all of this lesson")

    def test_teacher_can_save_empty_and_filling_it_opens_the_slot(self):
        self.client.force_login(self.teacher)
        data = {"task_type": 3, "number": 1, "lesson": 2, "title": "Homework 2", "question": "",
                "groups": [self.group.pk], "is_published": "on"}
        url = reverse("task_edit", args=[self.slot.pk])
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.client.post(url, {**data, "question": "Write an email to a friend."}).status_code, 302)
        self.client.force_login(self.s)
        r = self.client.get(self.url)
        self.assertContains(r, "Submit for marking")
        self.assertNotContains(r, "Coming soon")
        self.client.post(self.url, {"essay": "Dear friend, thank you for your email."})
        self.assertEqual(Submission.objects.count(), 1)


QUIZ = """1.
Type: Requests
Script: Can you give me some SECRETSCRIPT money?
A) Thanks.
B) I am afraid I can’t.
C) No, I will.
Answer: B
Why: SECRETWHY It is a request.
Time: 0:34

2.
Type: Statements
Script: Jeff is happy.
Well, he is moving.
A) You are, too.
B) I do, too.
Answer: B

3. The library closes at
Type: Notes
Answer: 4 pm / four o'clock
"""


class QuizTextTests(TestCase):
    def test_reads_questions(self):
        qs = quiz.parse(QUIZ)
        self.assertEqual([q["n"] for q in qs], [1, 2, 3])
        self.assertEqual(qs[0]["time"], 34)
        self.assertEqual(qs[1]["script"], "Jeff is happy.\nWell, he is moving.")
        self.assertEqual([o["key"] for o in qs[0]["options"]], ["A", "B", "C"])

    def test_typed_answers(self):
        q = quiz.parse(QUIZ)[2]
        for ok in ("4 pm", " 4 PM. ", "four o’clock"):
            self.assertTrue(quiz.is_right(q, ok), ok)
        for bad in ("", ".", "5 pm", "4 pm / four o'clock"):
            self.assertFalse(quiz.is_right(q, bad), bad)

    def test_shared_options_for_matching(self):
        qs = quiz.parse("Options:\nA) home\nB) school\n\n1. Ann\nAnswer: B\n2. Bob\nAnswer: A")
        self.assertEqual([len(q["options"]) for q in qs], [2, 2])

    def test_mistakes_are_explained(self):
        for text, part in (("1.\nA) x\nB) y", "no answer"), ("1.\nA) x\nB) y\nAnswer: D", "no such option"),
                           ("2. q\nAnswer: x\n1. q\nAnswer: x", "Check the numbers"), ("1.\nAnswer: B", "no options"),
                           ("hello", "before question 1"), ("1.\nA) x\nA) y\nAnswer: A", "two options A")):
            with self.assertRaisesMessage(quiz.QuizError, part):
                quiz.parse(text)


class ListeningTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        s = override_settings(PRIVATE_MEDIA_ROOT=tmp.name)
        s.enable()
        self.addCleanup(s.disable)
        # The field keeps the storage it was given at start-up, so point that one at the test folder too
        storage = Task._meta.get_field("audio").storage
        p = mock.patch.dict(storage.__dict__, {"_location": tmp.name, "base_location": tmp.name, "location": tmp.name})
        p.start()
        self.addCleanup(p.stop)

        self.teacher = User.objects.create_user("t", password="pass12345!", role=User.TEACHER)
        self.ann = User.objects.create_user("ann", password="pass12345!", first_name="Ann")
        self.bob = User.objects.create_user("bob", password="pass12345!", first_name="Bob")
        self.group = ClassGroup.objects.create(name="INTENSIVE", course="multilevel", teacher=self.teacher)
        self.group.students.add(self.ann)
        self.sound = b"ID3" + bytes(range(256)) * 4
        self.task = Task.objects.create(task_type=7, lesson=1, number=1, title="Exercise 12", quiz_text=QUIZ,
                                        audio=SimpleUploadedFile("ex12.mp3", self.sound))
        self.task.groups.add(self.group)
        self.url = reverse("task_detail", args=[self.task.pk])

    def send(self, **answers):
        return self.client.post(self.url, answers, follow=True)

    def test_answer_then_see_script(self):
        self.client.force_login(self.ann)
        r = self.client.get(self.url)
        self.assertContains(r, "I am afraid I can’t.")
        for hidden in ("SECRETSCRIPT", "SECRETWHY", "four o"):
            self.assertNotContains(r, hidden)
        r = self.send(q1="B", q2="A", q3="4 PM")
        self.assertContains(r, "SECRETSCRIPT")
        a = QuizAttempt.objects.get()
        self.assertEqual((a.score, a.total, a.is_rewrite), (2, 3, False))
        self.send(q1="B", q2="B", q3="4 pm")
        again = QuizAttempt.objects.first()
        self.assertEqual((again.score, again.is_rewrite), (3, True))
        for name in ("student_dashboard", "student_homework", "student_progress"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        r = self.client.get(reverse("student_progress"))  # opens on listening, counts the first try only
        self.assertEqual(r.context["skill"], "listening")
        self.assertEqual(r.context["latest_display"], "2/3")
        self.assertEqual(r.context["types"][0]["name"], "Statements")
        self.assertContains(self.client.get(reverse("student_lesson", args=[1])), "2/3")

    def test_correcting_the_key_corrects_scores(self):
        a = QuizAttempt.objects.create(task=self.task, student=self.ann, answers={"2": "A"})
        self.assertEqual(a.score, 0)
        self.task.quiz_text = QUIZ.replace("B) I do, too.\nAnswer: B", "B) I do, too.\nAnswer: A")
        self.task.save()
        self.assertEqual(QuizAttempt.objects.get().score, 1)

    def test_recording_is_private_and_can_be_played_in_parts(self):
        url = reverse("task_audio", args=[self.task.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_login(self.ann)
        self.assertEqual(self.client.get("/media/" + self.task.audio.name).status_code, 404)
        r = self.client.get(url)
        self.assertEqual((r.status_code, b"".join(r.streaming_content)), (200, self.sound))
        n = len(self.sound)
        for rng, a, b in (("bytes=0-1", 0, 1), ("bytes=1000-", 1000, n - 1), ("bytes=-5", n - 5, n - 1), ("bytes=5-99999", 5, n - 1)):
            r = self.client.get(url, headers={"Range": rng})
            self.assertEqual((r.status_code, b"".join(r.streaming_content)), (206, self.sound[a:b + 1]), rng)
            self.assertEqual(r["Content-Range"], f"bytes {a}-{b}/{n}")
            self.assertEqual(r["Content-Length"], str(b - a + 1))
        self.assertEqual(self.client.get(url, headers={"Range": f"bytes={n}-"}).status_code, 416)

    def test_no_recording_means_coming_soon(self):
        self.task.audio = ""
        self.task.save()
        self.client.force_login(self.ann)
        r = self.send(q1="B")
        self.assertContains(r, "Coming soon")
        self.assertEqual(QuizAttempt.objects.count(), 0)
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(reverse("teacher_lesson", args=[self.group.pk, 1])), "needs the recording")

    def test_results_are_private(self):
        a = QuizAttempt.objects.create(task=self.task, student=self.ann, answers={"1": "B"})
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(reverse("quiz_result", args=[a.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("quiz_results", args=[self.task.pk])).status_code, 302)

    def test_teacher_pages(self):
        writing = Task.objects.create(task_type=3, lesson=1, number=2, title="Email", question="Write")
        writing.groups.add(self.group)
        a = QuizAttempt.objects.create(task=self.task, student=self.ann, answers={"1": "A", "3": "4 pm"})
        self.client.force_login(self.teacher)
        r = self.client.get(reverse("quiz_results", args=[self.task.pk]) + f"?group={self.group.pk}")
        self.assertEqual(r.context["average"], 33)
        self.assertEqual(r.context["questions"][0]["wrong"], {"given": "A", "n": 1})
        r = self.client.get(self.group.get_absolute_url())
        self.assertContains(r, a.get_absolute_url())
        self.assertContains(r, "1/3")
        for url in (self.url, a.get_absolute_url(), reverse("teacher_student", args=[self.ann.pk]), reverse("teacher_dashboard"),
                    reverse("task_list") + f"?g={self.group.pk}", reverse("teacher_lesson", args=[self.group.pk, 1]),
                    reverse("lesson_new") + f"?group={self.group.pk}&lesson=1", reverse("task_edit", args=[self.task.pk])):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get(reverse("pending_marking")).json()["pending"], [])

    def test_form_checks_questions_and_recording(self):
        self.client.force_login(self.teacher)
        url = reverse("task_edit", args=[self.task.pk])
        data = {"task_type": 7, "lesson": 1, "number": 1, "title": "New", "quiz_text": QUIZ, "groups": [self.group.pk], "is_published": "on"}
        old = self.task.audio.name
        self.assertEqual(self.client.post(url, data).status_code, 302)  # no new file: the old recording stays
        self.task.refresh_from_db()
        self.assertEqual((self.task.title, self.task.audio.name), ("New", old))
        r = self.client.post(url, {**data, "quiz_text": "1.\nA) x\nB) y"})
        self.assertContains(r, "Question 1 has no answer")
        r = self.client.post(url, {**data, "audio": SimpleUploadedFile("x.mp3", b"<html>not a sound")})
        self.assertContains(r, "not an MP3 or M4A")
        self.assertEqual(self.client.post(url, {**data, "audio": SimpleUploadedFile("new.m4a", b"\0\0\0\x20ftypM4A ")}).status_code, 302)
        r = self.client.get(reverse("task_new") + f"?group={self.group.pk}&lesson=1&type=7")
        self.assertEqual((r.context["form"]["number"].value(), r.context["form"]["task_type"].value()), (2, 7))

    def test_reading_needs_no_recording(self):
        t = Task.objects.create(task_type=8, lesson=2, number=1, title="Night train", article="The train left.",
                                quiz_text="1. The train left.\nA) True\nB) False\nAnswer: A")
        t.groups.add(self.group)
        self.client.force_login(self.ann)
        self.url = reverse("task_detail", args=[t.pk])
        self.assertContains(self.client.get(self.url), "The train left.")
        self.assertContains(self.send(q1="A"), "✓ Correct")


class SignupLinkTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pass12345!", role=User.TEACHER)
        self.group = ClassGroup.objects.create(name="INTENSIVE", course="multilevel", teacher=self.teacher, open_signup=True)
        self.other = ClassGroup.objects.create(name="SECRETGROUP", teacher=self.teacher)
        self.url = reverse("join_group", args=[self.group.join_code])
        self.data = {"full_name": "Ann Lee", "username": "ann", "password": "secret1"}

    def test_new_student_joins_only_this_group(self):
        r = self.client.get(self.url.lower().replace("/JOIN/", "/join/"))
        self.assertContains(r, "INTENSIVE")
        self.assertNotContains(r, "SECRETGROUP")
        r = self.client.post(self.url, {**self.data, "group": self.other.pk, "role": "teacher"}, follow=True)
        self.assertContains(r, "Your username is ann")
        ann = User.objects.get(username="ann")
        self.assertEqual((list(ann.class_groups.all()), ann.role, ann.is_staff), ([self.group], User.STUDENT, False))

    def test_closed_wrong_and_full_links(self):
        for g in (self.other,):
            r = self.client.post(reverse("join_group", args=[g.join_code]), self.data)
            self.assertEqual(r.status_code, 404)
        self.assertEqual(self.client.get("/join/NOPE/").status_code, 404)
        self.group.max_students = 1
        self.group.save()
        self.client.post(self.url, self.data)
        self.client.logout()
        r = self.client.post(self.url, {**self.data, "username": "bob"})
        self.assertContains(r, "This group is full")
        self.assertFalse(User.objects.filter(username="bob").exists())
        bob = User.objects.create_user("bob", password="x")
        self.client.force_login(bob)
        self.client.post(self.url)
        r = self.client.post(reverse("student_dashboard"), {"join_code": self.group.join_code})
        self.assertContains(r, "This group is full")
        self.assertEqual(self.group.students.count(), 1)

    def test_robots_and_taken_usernames(self):
        self.client.post(self.url, {**self.data, "website": "http://spam"})
        self.assertFalse(User.objects.filter(username="ann").exists())
        User.objects.create_user("Ann", password="x")
        self.assertContains(self.client.post(self.url, self.data), "This username is taken")

    def test_student_with_account_joins(self):
        self.client.force_login(User.objects.create_user("bob", password="x"))
        self.assertContains(self.client.get(self.url), "You already have an account")
        self.assertRedirects(self.client.post(self.url), reverse("student_dashboard"))
        self.assertEqual(self.group.students.count(), 1)

    def test_teacher_sets_link(self):
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(self.group.get_absolute_url()), self.url)
        self.client.post(self.group.get_absolute_url(), {"signup_link": "1", "max_students": "150"})
        self.group.refresh_from_db()
        self.assertEqual((self.group.open_signup, self.group.max_students), (False, 150))
        self.assertNotContains(self.client.get(self.group.get_absolute_url()), self.url)


class LessonPartsTests(ListeningTests):
    def test_parts_and_many_recordings(self):
        titles = ("Exercise 1", "Exercise 3")
        tasks = [Task.objects.create(task_type=7, lesson=1, number=n, title=t, section="Easy", quiz_text=QUIZ)
                 for n, t in enumerate(titles, 2)]
        for t in tasks:
            t.groups.add(self.group)
        self.client.force_login(self.teacher)
        url = reverse("teacher_lesson", args=[self.group.pk, 1])
        self.assertContains(self.client.get(url), "Easy")
        files = [SimpleUploadedFile("Exercise 3 (1).mp3", self.sound), SimpleUploadedFile("Exercise 1.mp3", self.sound),
                 SimpleUploadedFile("Exercise 9.mp3", self.sound), SimpleUploadedFile("Exercise 12.mp3", b"not a sound")]
        r = self.client.post(url, {"recordings": "1", "files": files}, follow=True)
        self.assertContains(r, "Recordings added: Exercise 3, Exercise 1.")
        self.assertContains(r, "Exercise 9.mp3 was not added: there is no exercise 9 in this lesson")
        self.assertContains(r, "Exercise 12.mp3 was not added. This is not an MP3")
        for t in tasks:
            t.refresh_from_db()
            self.assertTrue(t.audio)
        self.client.force_login(self.ann)
        r = self.client.get(reverse("student_lesson", args=[1]))
        self.assertEqual([p["name"] for p in r.context["sec"]["parts"]], ["", "Easy"])
        self.assertContains(r, 'class="part ', count=0)
        self.assertContains(r, 'class="part"', count=1)
        self.assertEqual((r.context["sec"]["parts"][1]["done"], r.context["sec"]["parts"][1]["ready"]), (0, 2))
        QuizAttempt.objects.create(task=tasks[0], student=self.ann, answers={"1": "B"})
        r = self.client.get(reverse("student_lesson", args=[1]))
        self.assertContains(r, "1/2 done")
        self.assertContains(r, "1/3")

    def test_upload_button_next_to_an_exercise(self):
        a, b = (Task.objects.create(task_type=7, lesson=1, number=n, title=t, section="Hard", quiz_text=QUIZ)
                for n, t in ((2, "Hard: Exercise 40"), (3, "Hard: Exercise 41")))
        for t in (a, b):
            t.groups.add(self.group)
        self.client.force_login(self.teacher)
        url = reverse("teacher_lesson", args=[self.group.pk, 1])
        self.assertContains(self.client.get(url), "Upload the recording for Hard: Exercise 40")

        def send(pk, name, data=None):
            return self.client.post(url, {"recordings": "1", "task": pk, "files": SimpleUploadedFile(
                name, self.sound if data is None else data)}, follow=True)
        r = send(a.pk, "track.mp3")  # any file name works here
        self.assertContains(r, "Recordings added: Hard: Exercise 40.")
        self.assertNotContains(r, "Please check")
        self.assertContains(r, "Replace the recording for Hard: Exercise 40")
        self.assertContains(send(b.pk, "Exercise 40.mp3"), "Please check: Exercise 40.mp3")
        self.assertContains(send(b.pk, "Exercise 41.mp3", b"not a sound"), "was not added. This is not an MP3")
        other = Task.objects.create(task_type=7, title="Other", quiz_text=QUIZ)
        self.assertContains(send(other.pk, "x.mp3"), "no longer in the lesson")
        other.refresh_from_db()
        self.assertFalse(other.audio)


class ScriptFirstTests(ListeningTests):
    """Listen, read the script, then answer with the script closed."""

    def test_steps(self):
        Task.objects.filter(pk=self.task.pk).update(article="WHOLESCRIPT of the talk", question="THEINSTRUCTION")
        self.client.force_login(self.ann)

        def page():
            r = self.client.get(self.url)
            return r, tuple(x in r.content.decode() for x in ("WHOLESCRIPT", "The library closes at"))
        r, seen = page()
        self.assertEqual(seen, (False, False))
        self.assertContains(r, 'id="player"')
        self.assertNotContains(r, "THEINSTRUCTION")
        self.assertEqual(r["Cache-Control"], "no-store")
        self.send(q1="B")  # no answers before the questions are open
        self.assertEqual(QuizAttempt.objects.count(), 0)
        self.send(step="3")  # no jumping over the script
        self.assertEqual(page()[1], (False, False))
        self.send(step="2")
        self.assertEqual(page()[1], (True, False))
        self.send(step="2")  # a double tap changes nothing
        self.assertEqual(page()[1], (True, False))
        self.send(step="3")
        self.assertEqual(page()[1], (False, True))
        self.send(step="2")  # the script stays closed
        self.assertEqual(page()[1], (False, True))
        self.assertEqual(QuizAttempt.objects.count(), 0)
        self.assertContains(self.send(q1="B", q2="B", q3="4 pm"), "SECRETSCRIPT")
        self.assertEqual(QuizAttempt.objects.get().score, 3)
        self.assertEqual(page()[1], (False, True))  # practice again: straight to the questions
        self.client.force_login(self.teacher)
        self.assertEqual(page()[1], (True, True))

    def test_each_student_has_own_step(self):
        Task.objects.filter(pk=self.task.pk).update(article="WHOLESCRIPT")
        self.group.students.add(self.bob)
        self.client.force_login(self.ann)
        self.send(step="2")
        self.client.force_login(self.bob)
        self.assertNotContains(self.client.get(self.url), "WHOLESCRIPT")


class EmptySlotsCommandTests(TestCase):
    def test_works_when_lessons_share_numbers(self):
        for lesson in (1, 2):
            Task.objects.create(task_type=1, number=1, lesson=lesson, title="Chart")
        call_command("create_12_tasks", stdout=StringIO())
        self.assertEqual(Task.objects.filter(task_type=1, number=1).count(), 2)
        self.assertEqual(Task.objects.count(), 13)
