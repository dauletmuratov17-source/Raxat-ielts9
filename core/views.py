import json
import re
from collections import Counter
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Max, Q
from django.urls import reverse
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import ai, insights, quiz, schemes
from .forms import (AddStudentForm, GroupForm, GroupSignupForm, JoinGroupForm, SignupLinkForm, LessonForm, LessonTaskFormSet, SetPasswordForm,
                    OverrideForm, StudentSignupForm, SubmissionForm, TaskForm, check_recording)
from .models import CRIT_KEYS, ClassGroup, Draft, QuizAttempt, Submission, Task, User


# ---------------------------------------------------------------- helpers

def teacher_required(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.is_teacher:
            return redirect("student_dashboard")
        return view(request, *args, **kwargs)
    return wrapper


def count_words(text):
    return len(re.findall(r"[A-Za-z0-9'’-]+", text))


def teacher_groups(user):
    return ClassGroup.objects.all() if user.is_superuser else ClassGroup.objects.filter(teacher=user)


def teacher_tasks(user):
    if user.is_superuser:
        return Task.objects.all()
    return Task.objects.filter(Q(groups__teacher=user) | Q(groups__isnull=True)).distinct()


def teacher_submissions(user):
    qs = Submission.objects.select_related("task", "student")
    if user.is_superuser:
        return qs
    return qs.filter(student__class_groups__teacher=user).distinct()


def student_tasks(user):
    return Task.objects.filter(is_published=True, groups__students=user).distinct()


def progress_points(subs):
    """Chart data: one point per marked first draft, oldest first.

    IELTS-only work is charted in bands (0-9). If any other kind of homework is
    included, everything is charted as a percentage so the lines can be compared.
    """
    subs = [s for s in sorted(subs, key=lambda s: s.submitted_at) if not s.is_rewrite and s.overall is not None]
    as_band = all(s.is_ielts for s in subs)
    pts = []
    for s in subs:
        mx = s.scheme["max"]
        crit = {k: (float(s.band(k)) if as_band else round(float(s.band(k)) / mx * 100)) for k in CRIT_KEYS}
        pts.append({
            "label": s.task.short_label,
            "date": timezone.localtime(s.submitted_at).strftime("%d %b"),
            "overall": s.overall if as_band else s.percent,
            **crit,
        })
    return pts


def chart_names(subs):
    """Legend names for the four criteria lines: the scheme's names if all work uses one scheme."""
    keys = {s.task.scheme_key for s in subs}
    sc = schemes.scheme(keys.pop()) if len(keys) == 1 else None
    if sc:
        return sc["short"]
    return {"ta": "Criterion 1 (task)", "cc": "Criterion 2", "lr": "Criterion 3", "gra": "Criterion 4"}


def error_counts(subs, limit=8):
    c = Counter()
    for s in subs:
        for e in (s.feedback.get("grammar") or []) + (s.feedback.get("vocab") or []):
            c[e.get("type") or "Other"] += 1
    rows = c.most_common(limit)
    top = rows[0][1] if rows else 1
    return [{"name": n, "count": v, "pct": max(4, round(v / top * 100))} for n, v in rows]


def build_register(students, tasks, subs):
    """Rows of students x tasks with the latest first-draft band and rewrite change."""
    first, rewrite = {}, {}
    for s in sorted(subs, key=lambda s: s.submitted_at):
        bucket = rewrite if s.is_rewrite else first
        bucket[(s.student_id, s.task_id)] = s
    as_band = all(t.scheme_key == schemes.IELTS for t in tasks if not t.is_quiz)

    def value(x, t):  # bands for IELTS-only groups, otherwise percentages; listening and reading always percentages
        if x is None or x.overall is None:
            return None
        return x.overall if as_band and not t.is_quiz else x.percent

    rows = []
    for st in students:
        cells, overalls = [], []
        for t in tasks:
            s = first.get((st.id, t.id))
            r = rewrite.get((st.id, t.id))
            band = value(s, t)
            if band is not None and not t.is_quiz:  # "Change" follows writing only
                overalls.append(band)
            delta = (value(r, t) - band) if (band is not None and value(r, t) is not None) else None
            cells.append({"sub": s, "band": band, "text": s.overall_display if s else "",
                          "pct": s.percent if s else None, "delta": delta,
                          "unit": "" if as_band and not t.is_quiz else "%",
                          "pending": bool(s and s.status != Submission.MARKED)})
        latest = [s for s in subs if s.student_id == st.id and not s.is_rewrite and s.cefr]
        latest.sort(key=lambda s: s.submitted_at)
        rows.append({
            "student": st,
            "cells": cells,
            "change": overalls[-1] - overalls[0] if len(overalls) > 1 else None,
            "unit": "" if as_band else "%",
            "level": latest[-1].cefr if latest else "",
        })
    return rows


def band_style(percent):
    """Shade a register cell from pale (about band 4, 45%) to deep blue (band 9, 100%)."""
    if percent is None:
        return ""
    t = max(0.0, min(1.0, (float(percent) - 45) / 55))
    return f"background:color-mix(in srgb,var(--cell) {round(12 + t * 78)}%,var(--bg));color:{'#0b0d08' if t > .5 else 'var(--ink)'}"


# ---------------------------------------------------------------- shared

@login_required
def home(request):
    return redirect("teacher_dashboard" if request.user.is_teacher else "student_dashboard")


def signup(request):
    if request.user.is_authenticated:
        return redirect("home")
    if not settings.ALLOW_SIGNUP:
        messages.info(request, "Accounts are created by your teacher. Ask them for your username and password.")
        return redirect("login")
    form = StudentSignupForm(request.POST or None, code=request.GET.get("code", ""))
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        user.role = User.STUDENT
        user.save()
        group = form.cleaned_data.get("group")
        if group:
            group.students.add(user)
        login(request, user)
        messages.success(request, "Welcome! Your account is ready.")
        return redirect("student_dashboard")
    return render(request, "registration/signup.html", {"form": form})


def join_group(request, code):
    """One group's own sign-up link: make an account (or use yours) and go straight into that group."""
    group = ClassGroup.objects.filter(join_code__iexact=code, open_signup=True).first()
    user = request.user
    ctx = {"group": group}
    if group is None:
        return render(request, "registration/join.html", ctx, status=404)
    if user.is_authenticated:
        if user.is_teacher:
            messages.info(request, "This is the page your students see. Log out to try it.")
            return redirect("teacher_dashboard")
        if group.students.filter(pk=user.pk).exists():
            return redirect("student_dashboard")
        if request.method == "POST" and not group.is_full:
            group.students.add(user)
            messages.success(request, f"You joined {group.name}.")
            return redirect("student_dashboard")
        return render(request, "registration/join.html", ctx)
    form = GroupSignupForm(request.POST or None)
    if request.method == "POST" and not group.is_full and form.is_valid():
        user = form.save(commit=False)
        user.role = User.STUDENT
        user.save()
        group.students.add(user)
        login(request, user)
        messages.success(request, f"Welcome! You are in {group.name}. Your username is {user.username}. "
                                  f"Write it down with your password: you need both to log in next time.")
        return redirect("student_dashboard")
    return render(request, "registration/join.html", {**ctx, "form": form})


@login_required
def submission_detail(request, pk):
    sub = get_object_or_404(Submission.objects.select_related("task", "student"), pk=pk)
    user = request.user
    if user.is_teacher:
        if not user.is_superuser and not sub.student.class_groups.filter(teacher=user).exists():
            raise PermissionDenied
    elif sub.student_id != user.id:
        raise PermissionDenied

    form = None
    if user.is_teacher and request.method == "POST" and "marking_json" in request.POST:
        import json
        try:
            data = ai.validate_result(json.loads(request.POST["marking_json"]), sub.task.scheme_key)
            ai.apply_result(sub, data)
            messages.success(request, "Marking saved. The student can see it now.")
        except (ValueError, KeyError, TypeError) as exc:
            messages.error(request, f"Could not read that marking: {exc}")
        return redirect(sub)
    if user.is_teacher:
        form = OverrideForm(request.POST or None, instance=sub)
        if request.method == "POST" and form.is_valid():
            s = form.save(commit=False)
            s.reviewed_at = timezone.now()
            if s.status == Submission.FAILED and all(s.band(k) is not None for k in s.crit_keys):
                s.status = Submission.MARKED
            s.save()
            messages.success(request, "Saved. The student now sees your marks.")
            return redirect(sub)

    others = Submission.objects.filter(task=sub.task, student=sub.student).exclude(pk=sub.pk)
    before = None
    if sub.is_rewrite:
        before = (Submission.objects.filter(task=sub.task, student=sub.student, submitted_at__lt=sub.submitted_at)
                  .order_by("-submitted_at").first())
    is_latest = not others.filter(submitted_at__gt=sub.submitted_at).exists()
    return render(request, "core/submission_detail.html", {
        "is_latest": is_latest,
        "n_fixes": len(insights.rewrite_list(sub)) if sub.overall is not None else 0,
        "fix": insights.fix_first(sub) if sub.overall is not None else [],
        "progress_line": insights.progress_line(sub),
        "before": before, "cmp": insights.compare(before, sub) if before else None,
        "diff": insights.word_diff(before.essay, sub.essay) if before else "",
        "ai_on": ai.ai_enabled(),
        "sub": sub, "form": form, "others": others, "fb": sub.feedback or {},
    })


@login_required
def submission_status(request, pk):
    sub = get_object_or_404(Submission, pk=pk)
    if not (request.user.is_teacher or sub.student_id == request.user.id):
        raise PermissionDenied
    return JsonResponse({"status": sub.status})


# ---------------------------------------------------------------- student

def student_attempts(user):
    return list(user.quiz_attempts.select_related("task"))


def attempts_for(students, tasks):
    """Listening and reading answers of these students, to show next to their writing."""
    ids = [t.pk for t in tasks if t.is_quiz]
    return list(QuizAttempt.objects.filter(student__in=students, task__in=ids).select_related("task")) if ids else []


def student_task_rows(user, tasks, subs=None):
    subs = list(user.submissions.select_related("task")) + student_attempts(user) if subs is None else subs
    by_task = {}
    for s in sorted(subs, key=lambda s: s.submitted_at):
        by_task.setdefault(s.task_id, []).append(s)
    rows = []
    for t in tasks:
        mine = by_task.get(t.id, [])
        first = next((s for s in mine if not s.is_rewrite), None)
        rows.append({"task": t, "first": first, "count": len(mine), "latest": mine[-1] if mine else None})
    return rows


def by_section(items, name):
    """Split a lesson's tasks into its parts (e.g. easy, medium, hard), in the order the parts first appear."""
    parts = {}
    for x in items:
        parts.setdefault(name(x), []).append(x)
    return [{"name": k, "rows": v} for k, v in parts.items()]


def lesson_groups(task_rows):
    """Student homework split into lessons, newest first; homework without a lesson last."""
    lessons = {}
    for r in task_rows:
        t = r["task"]
        sec = lessons.setdefault(t.lesson or 0, {"lesson": t.lesson, "title": "", "rows": [], "done": 0,
                                                 "due": None, "marked": 0, "ready": 0})
        sec["rows"].append(r)
        sec["ready"] += 0 if t.coming_soon else 1
        sec["title"] = sec["title"] or t.lesson_title
        sec["done"] += 1 if r["first"] and not t.coming_soon else 0
        sec["marked"] += 1 if r["first"] and r["first"].overall is not None else 0
        if t.due_date and (sec["due"] is None or t.due_date > sec["due"]):
            sec["due"] = t.due_date
    out = [lessons[k] for k in sorted(lessons, key=lambda k: -k)]
    for sec in out:
        sec["parts"] = by_section(sec["rows"], lambda r: r["task"].section)
        for p in sec["parts"]:
            ready = [r for r in p["rows"] if not r["task"].coming_soon]
            p["ready"], p["done"] = len(ready), sum(1 for r in ready if r["first"])
            p["pct"] = round(100 * p["done"] / len(ready)) if ready else 0
        sec["coming_soon"] = not sec["ready"]
        sec["all_done"] = bool(sec["ready"]) and sec["done"] == sec["ready"]
        sec["pct"] = round(100 * sec["done"] / sec["ready"]) if sec["ready"] else 0
    return out


@login_required
def student_lesson(request, lesson):
    user = request.user
    if user.is_teacher:
        return redirect("task_list")
    rows = student_task_rows(user, student_tasks(user).filter(lesson=lesson).order_by("number"))
    if not rows:
        raise Http404
    sec = lesson_groups(rows)[0]
    return render(request, "core/student/lesson.html", {"sec": sec})


def _student_data(user):
    """Everything the three student pages share: homework rows and marked work."""
    subs = list(user.submissions.select_related("task"))
    attempts = student_attempts(user)
    work = sorted(subs + attempts, key=lambda s: s.submitted_at, reverse=True)
    task_rows = student_task_rows(user, student_tasks(user), work)
    marked = [s for s in subs if s.status == Submission.MARKED or s.overall is not None]
    points = progress_points(marked)
    firsts = [p["overall"] for p in points]
    as_band = all(s.is_ielts for s in marked)
    fmt = (lambda v: f"{v:.1f}") if as_band else (lambda v: f"{v:.0f}%")
    change = firsts[-1] - firsts[0] if len(firsts) > 1 else None
    latest_display = fmt(firsts[-1]) if firsts else "–"
    change_display = ("+" if change > 0 else "") + fmt(change) if change is not None else "–"
    ml = sorted((s for s in marked if not s.is_rewrite and s.score75 is not None), key=lambda s: s.submitted_at)
    if ml and len(ml) == len([s for s in marked if not s.is_rewrite and s.overall is not None]):
        latest_display = ml[-1].overall_display  # Multi-level: score out of 75 and its level
        d75 = ml[-1].score75 - ml[0].score75 if len(ml) > 1 else None
        change_display = (("+" if d75 > 0 else "") + f"{d75} of 75") if d75 is not None else "–"
    if not firsts and attempts:  # only listening or reading so far
        latest_display, change_display = quiz_summary(attempts)
    return {
        "work": work, "attempts": attempts, "subs": subs, "task_rows": task_rows, "marked": marked, "points": points,
        "fmt": fmt, "as_band": as_band,
        "latest_display": latest_display,
        "change_display": change_display,
        "done": sum(1 for r in task_rows if r["first"] and not r["task"].coming_soon),
        "ready": sum(1 for r in task_rows if not r["task"].coming_soon),
        "groups": user.class_groups.all(),
    }


def quiz_summary(attempts):
    """Latest result, and the change in percentage points since the first one, over first tries."""
    firsts = sorted((a for a in attempts if not a.is_rewrite and a.total), key=lambda a: a.submitted_at)
    if not firsts:
        return "–", "–"
    change = firsts[-1].percent - firsts[0].percent
    return firsts[-1].overall_display, (f"{change:+d}%" if change else "0%") if len(firsts) > 1 else "–"


@login_required
def student_dashboard(request):
    """Student home: a quick summary and what to do next."""
    user = request.user
    if user.is_teacher:
        return redirect("teacher_dashboard")
    join_form = JoinGroupForm(request.POST or None)
    if request.method == "POST" and join_form.is_valid():
        join_form.group.students.add(user)
        messages.success(request, f"You joined {join_form.group.name}.")
        return redirect("student_dashboard")
    d = _student_data(user)
    todo = [r for r in d["task_rows"] if not r["first"] and not r["task"].coming_soon]
    todo.sort(key=lambda r: (r["task"].due_date is None, r["task"].due_date or 0, r["task"].lesson or 0, r["task"].number))
    last_marked = next((s for s in sorted(d["marked"], key=lambda s: s.submitted_at, reverse=True)), None)
    hero = None
    if todo:
        t = todo[0]["task"]
        dr = Draft.objects.filter(task=t, student=user).first()
        left = (t.due_date - timezone.localdate()).days if t.due_date else None
        hero = {"task": t, "draft": dr if dr and dr.text.strip() else None,
                "draft_words": count_words(dr.text) if dr else 0, "left": left,
                "late": -left if left is not None and left < 0 else 0}
    return render(request, "core/student/home.html", {
        "hero": hero,
        **{k: d[k] for k in ("latest_display", "change_display", "done", "ready", "groups", "task_rows")},
        "join_form": join_form,
        "todo": todo[1:4],
        "todo_count": len(todo),
        "last_marked": last_marked,
        "fix": insights.fix_first(last_marked) if last_marked else [],
        "recent": d["work"][:5],
    })


@login_required
def student_homework(request):
    """All the student's homework, lesson by lesson."""
    user = request.user
    if user.is_teacher:
        return redirect("task_list")
    d = _student_data(user)
    return render(request, "core/student/homework.html", {
        "task_rows": d["task_rows"], "task_sections": lesson_groups(d["task_rows"]),
        "done": d["done"], "ready": d["ready"], "groups": d["groups"],
    })


@login_required
def student_progress(request):
    """Improvement: line graph over time, radar of six areas, and most common errors."""
    user = request.user
    if user.is_teacher:
        return redirect("teacher_dashboard")
    d = _student_data(user)
    skills = [("writing", "Writing")]
    for kind, name in ((schemes.LISTENING, "Listening"), (schemes.READING, "Reading")):
        if any(r["task"].task_type == kind and not r["task"].coming_soon for r in d["task_rows"]) \
                or any(a.task.task_type == kind for a in d["attempts"]):
            skills.append((schemes.KINDS[kind]["skill"], name))
    skill = request.GET.get("skill", "")
    if skill not in dict(skills):  # open on something that has results
        skill = d["attempts"][0].task.kind["skill"] if d["attempts"] and not d["points"] else "writing"
    if skill != "writing":
        mine = [a for a in d["attempts"] if a.task.kind["skill"] == skill]
        latest, change = quiz_summary(mine)
        types = quiz.type_scores(mine)
        return render(request, "core/student/quiz_progress.html", {
            "skills": skills, "skill": skill, "skill_name": dict(skills)[skill], "attempts": mine,
            "latest_display": latest, "change_display": change, "points": quiz.points(mine), "types": types,
            "right": sum(t["right"] for t in types), "total": sum(t["total"] for t in types),
            "weakest": next((t for t in types if t["total"] >= 3 and t["pct"] < 80), None),
        })
    marked, points, fmt = d["marked"], d["points"], d["fmt"]
    firsts_subs = [s for s in marked if not s.is_rewrite]
    names = chart_names(firsts_subs)
    crit_rows = []
    if points:
        a, b = points[0], points[-1]
        for k in ("overall",) + tuple(CRIT_KEYS):
            diff = b[k] - a[k]
            crit_rows.append({"name": "Overall" if k == "overall" else names.get(k, k),
                              "first": fmt(a[k]), "latest": fmt(b[k]),
                              "diff": diff, "diff_display": ("+" if diff > 0 else "") + fmt(diff)})
    return render(request, "core/student/progress.html", {
        "skills": skills, "skill": skill,
        "latest_display": d["latest_display"], "change_display": d["change_display"],
        "marked_count": len(points),
        "rewrites": sum(1 for s in marked if s.is_rewrite),
        "chart_names_json": json.dumps(names),
        "is_percent": not d["as_band"],
        "points": points,
        "crit_rows": crit_rows if len(points) > 1 else [],
        "errors": error_counts(firsts_subs),
        "radar": insights.student_radar(marked),
    })


@login_required
@require_POST
def save_draft(request, pk):
    """Autosave: keep the student's unsent answer on the server while they type."""
    user = request.user
    if user.is_teacher:
        return JsonResponse({"ok": False}, status=403)
    task = get_object_or_404(student_tasks(user), pk=pk)
    if task.coming_soon or task.is_quiz:
        return JsonResponse({"ok": False}, status=403)
    text = request.POST.get("text", "")[:30000]
    if text.strip():
        d, _ = Draft.objects.update_or_create(task=task, student=user, defaults={"text": text})
        when = timezone.localtime(d.updated_at).strftime("%H:%M")
    else:
        Draft.objects.filter(task=task, student=user).delete()
        when = ""
    return JsonResponse({"ok": True, "saved": when})


@login_required
def task_detail(request, pk):
    user = request.user
    if user.is_teacher:
        task = get_object_or_404(Task, pk=pk)
    else:
        task = get_object_or_404(student_tasks(user), pk=pk)
    if task.is_quiz:
        from . import quiz_views
        return quiz_views.take(request, task)
    mine = Submission.objects.filter(task=task, student=user).order_by("submitted_at") if not user.is_teacher else []
    has_first = any(not s.is_rewrite for s in mine)

    draft = None if user.is_teacher else Draft.objects.filter(task=task, student=user).first()
    initial = {}
    if draft and draft.text.strip():
        initial["essay"] = draft.text
    elif request.GET.get("rewrite") and mine:
        initial["essay"] = list(mine)[-1].essay  # start the rewrite from the last version
    form = SubmissionForm(request.POST or None, initial=initial)
    if request.method == "POST" and not user.is_teacher and task.coming_soon:
        messages.info(request, "This homework hasn't been added yet, so nothing was sent.")
        return redirect("task_detail", pk=task.pk)
    if request.method == "POST" and not user.is_teacher and form.is_valid():
        essay = form.cleaned_data["essay"].strip()
        sub = Submission.objects.create(
            task=task, student=user, essay=essay,
            word_count=count_words(essay), is_rewrite=has_first,
        )
        Draft.objects.filter(task=task, student=user).delete()
        if ai.ai_enabled():
            ai.mark_in_background(sub.pk)
        else:  # no AI key: the teacher (with Claude's help) marks it
            sub.status = Submission.FAILED
            sub.save(update_fields=["status"])
        return redirect(sub)

    siblings, done_ids = [], set()
    if task.lesson:
        pool = (teacher_tasks(user).filter(groups__in=task.groups.all()) if user.is_teacher else student_tasks(user))
        siblings = list(pool.filter(lesson=task.lesson).distinct().order_by("number"))
        if not user.is_teacher:
            from . import quiz_views
            done_ids = quiz_views.sent_ids(user, siblings)
    last_marked = next((x for x in reversed(list(mine)) if x.overall is not None), None) if mine else None
    return render(request, "core/student/task_detail.html", {
        "rewriting": bool(request.GET.get("rewrite")) or (has_first and last_marked is not None),
        "last_marked": last_marked,
        "fix_now": insights.rewrite_list(last_marked) if last_marked else [],
        "siblings": siblings, "done_ids": done_ids, "draft": draft if draft and draft.text.strip() else None,
        "task": task, "form": form, "mine": mine, "has_first": has_first,
        "targets": [l.strip() for l in task.target_language.splitlines() if l.strip()],
    })


# ---------------------------------------------------------------- teacher

@teacher_required
def teacher_dashboard(request):
    user = request.user
    group_form = GroupForm(request.POST or None)
    if request.method == "POST" and group_form.is_valid():
        g = group_form.save(commit=False)
        g.teacher = user
        g.save()
        messages.success(request, f"Group created. Students join with code {g.join_code}.")
        return redirect(g)

    groups = teacher_groups(user).prefetch_related("students")
    subs = list(teacher_submissions(user))
    students = User.objects.filter(class_groups__in=groups).distinct()
    marked_firsts = [s for s in subs if not s.is_rewrite and s.overall is not None]
    latest = {}
    for s in sorted(marked_firsts, key=lambda s: s.submitted_at):
        if s.is_ielts:
            latest[s.student_id] = s.overall
    art = [s.article_use for s in subs if s.article_use is not None]
    return render(request, "core/teacher/dashboard.html", {
        "day": today_panel(user, list(groups)),
        "group_form": group_form,
        "groups": groups,
        "n_students": students.count(),
        "n_subs": len(subs),
        "class_avg": round(sum(latest.values()) / len(latest), 1) if latest else None,
        "art_avg": round(sum(art) / len(art), 1) if art else None,
        "n_tasks": teacher_tasks(user).count(),
        "to_review": [s for s in subs if s.status == Submission.FAILED][:10],
        "recent": subs[:12],
        "errors": error_counts(marked_firsts),
        **waiting_info(user),
    })


SERVICE_WORKER = """
// Lets the site be installed on the home screen. Pages always come fresh from the server;
// if there is no internet, a short offline message is shown instead.
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  if (e.request.mode !== 'navigate') return;
  e.respondWith(fetch(e.request).catch(() => new Response(
    '<meta name=viewport content="width=device-width"><body style="font:18px system-ui;padding:40px">' +
    '<h2>No internet connection</h2><p>Your draft is saved on this phone. Connect and try again.</p>',
    {headers: {'Content-Type': 'text/html'}})));
});
"""


def service_worker(request):
    return HttpResponse(SERVICE_WORKER, content_type="application/javascript")


def today_panel(user, groups):
    """The 'Today' card on the teacher's overview: today's lessons, essays to mark, money owed this month."""
    import datetime as _dt
    from . import records
    from .models import Attendance, AttendanceDay
    today = timezone.localdate()
    month = today.replace(day=1)

    def on(g, d):
        return d in records.lesson_dates(g, d.replace(day=1))

    lessons = []
    for g in groups:
        if not on(g, today):
            continue
        n = len(g.students.all())
        day = AttendanceDay.objects.filter(group=g, date=today).first()
        marks = list(day.marks.all()) if day else []
        came = sum(1 for m in marks if m.status in (Attendance.PRESENT, Attendance.LATE))
        lessons.append({"g": g, "n": n, "taken": bool(marks), "came": came, "absent": len(marks) - came})
    lessons.sort(key=lambda x: x["g"].lesson_time or "99")
    nxt = None
    if not lessons:
        for i in range(1, 15):
            d = today + _dt.timedelta(days=i)
            gs = [g for g in groups if on(g, d)]
            if gs:
                nxt = {"d": d, "groups": sorted(gs, key=lambda g: g.lesson_time or "99")}
                break
    owed, owers = 0, 0
    for g in groups:
        rows = records.month_rows(g, records._students(g), month)
        owed += records.totals(rows)["owed"]
        owers += sum(1 for r in rows if r["p"].owed)
    return {"today": today, "lessons": lessons, "next": nxt, "owed": owed, "owers": owers,
            "waiting": len(waiting_subs(user))}


def waiting_subs(user):
    return [s for s in teacher_submissions(user).filter(status=Submission.FAILED) if s.overall is None]


def waiting_info(user):
    return {"n_waiting": len(waiting_subs(user)), "ai_on": ai.ai_enabled()}


@teacher_required
@require_POST
def mark_all_waiting(request):
    subs = waiting_subs(request.user)
    if not ai.ai_enabled():
        messages.info(request, f"{len(subs)} essays are waiting. Automatic marking is off, so tell Claude "
                               f"“check the essays” and they will all be marked.")
    else:
        for s in subs:
            Submission.objects.filter(pk=s.pk).update(status=Submission.PENDING, error="")
            ai.mark_in_background(s.pk)
        messages.success(request, f"Marking {len(subs)} essays now. Refresh in a minute or two.")
    return redirect(request.POST.get("next") or "submission_list")


def missing_work(request, students, tasks, subs, limit=6):
    """Per lesson (or single task): who hasn't sent their work yet, with a reminder ready to paste."""
    sent = {(s.student_id, s.task_id) for s in subs}
    units = {}
    for t in tasks:
        if not t.is_published or t.coming_soon:
            continue
        key = ("L", t.lesson) if t.lesson else ("T", t.pk)
        units.setdefault(key, []).append(t)
    out = []
    for key, ts in units.items():
        if key[0] == "L":
            name = f"Lesson {key[1]}" + (f": {ts[0].lesson_title}" if ts[0].lesson_title else "")
            url = request.build_absolute_uri(reverse("student_lesson", args=[key[1]]))
        else:
            name = f"{ts[0].short_label} {ts[0].title}"
            url = request.build_absolute_uri(reverse("task_detail", args=[ts[0].pk]))
        due = max((t.due_date for t in ts if t.due_date), default=None)
        waiting = []
        for st in students:
            done = sum(1 for t in ts if (st.pk, t.pk) in sent)
            if done < len(ts):
                waiting.append({"name": st.display_name, "done": done, "total": len(ts)})
        names = ", ".join(w["name"] + (f" ({w['done']}/{w['total']})" if w["total"] > 1 else "") for w in waiting)
        text = (f"Reminder: {name}" + (f" is due {due:%d %B}" if due else "") + ".\n"
                f"Still waiting for: {names}.\nOpen it here: {url}")
        out.append({"name": name, "due": due, "total": len(ts), "waiting": waiting, "sent": len(students) - len(waiting),
                    "text": text, "order": (key[0] == "L", key[1] if key[0] == "L" else ts[0].created_at.timestamp())})
    out.sort(key=lambda u: u["order"], reverse=True)
    return out[:limit]


@teacher_required
def teacher_group(request, pk):
    group = get_object_or_404(teacher_groups(request.user), pk=pk)
    add_form = AddStudentForm(request.POST if "add_student" in request.POST else None)
    if request.method == "POST":
        if "add_student" in request.POST:
            if add_form.is_valid():
                student = add_form.save()
                group.students.add(student)
                messages.success(request, f"Account created for {student.display_name}. Send them: "
                                          f"site {request.get_host()} · username {student.username} · "
                                          f"password {add_form.cleaned_data['password']}")
                return redirect(group)
        elif "delete_group" in request.POST:
            name = group.name
            group.delete()
            messages.success(request, f"Group {name} deleted. Student accounts were kept.")
            return redirect("teacher_dashboard")
        elif "delete_student" in request.POST:
            student = group.students.filter(pk=request.POST.get("delete_student"), role=User.STUDENT).first()
            if student:
                name = student.display_name
                student.delete()
                messages.success(request, f"{name}'s account and work were deleted.")
            return redirect(group)
        elif "signup_link" in request.POST:
            form = SignupLinkForm(request.POST, instance=group)
            if form.is_valid():
                form.save()
                messages.success(request, "The sign-up link is open." if group.open_signup else "The sign-up link is closed.")
            else:
                messages.error(request, "Places must be a number, or empty for no limit.")
        elif "rename" in request.POST:
            form = GroupForm(request.POST, instance=group)
            if form.is_valid():
                form.save()
                messages.success(request, "Group saved.")
        elif "remove" in request.POST:
            group.students.remove(request.POST.get("remove"))
            messages.success(request, "Student removed from the group.")
        if "add_student" not in request.POST:
            return redirect(group)

    students = list(group.students.order_by("first_name", "last_name", "username"))
    tasks = list(group.tasks.all())
    subs = list(Submission.objects.filter(student__in=students, task__in=tasks).select_related("task"))
    attempts = attempts_for(students, tasks)
    work = subs + attempts
    rows = build_register(students, tasks, work)
    for r in rows:
        for c in r["cells"]:
            c["style"] = band_style(c["pct"])

    firsts = [s for s in subs if not s.is_rewrite and s.overall is not None]
    as_band = all(s.is_ielts for s in firsts)
    # Group average per task (first drafts): bands for IELTS, otherwise percentages
    task_avgs = []
    for t in tasks:
        vals = [(s.overall if as_band else s.percent) for s in firsts if s.task_id == t.id]
        if vals:
            task_avgs.append({"label": t.short_label, "overall": round(sum(vals) / len(vals), 2), "n": len(vals)})
    crit = []
    names = chart_names(firsts)
    one_scheme = len({s.task.scheme_key for s in firsts}) == 1
    for k in CRIT_KEYS:
        pcts = [float(s.band(k)) / s.scheme["max"] * 100 for s in firsts]
        if pcts:
            avg = sum(pcts) / len(pcts)
            if one_scheme:
                mx = firsts[0].scheme["max"]
                shown = f"{avg * mx / 100:.1f}" + ("" if as_band else f"/{mx}")
            else:
                shown = f"{avg:.0f}%"
            crit.append({"name": names[k], "count": shown, "pct": round(avg), "v": avg})
    crit.sort(key=lambda c: c["v"])
    missing = missing_work(request, students, tasks, work)
    join_url = request.build_absolute_uri(reverse("join_group", args=[group.join_code]))
    return render(request, "core/teacher/group.html", {
        "group": group, "rows": rows, "tasks": tasks, "task_avgs": task_avgs,
        "quiz_types": quiz.type_scores(attempts), "quiz_tasks": quiz_averages(tasks, attempts),
        "crit": crit, "errors": error_counts(firsts), "join_url": join_url,
        "link_form": SignupLinkForm(instance=group),
        "radar": insights.group_radar(firsts), "missing": missing,
        "is_percent": not as_band, "scheme_names": sorted({s.task.scheme["name"] for s in firsts}),
        "rename_form": GroupForm(instance=group), "add_form": add_form, "students": students,
    })


def quiz_averages(tasks, attempts):
    """The group's average first try for each listening or reading task."""
    out = []
    for t in tasks:
        vals = [a.percent for a in attempts if a.task_id == t.pk and not a.is_rewrite and a.total]
        if vals:
            out.append({"task": t, "n": len(vals), "pct": round(sum(vals) / len(vals))})
    return out


@teacher_required
def teacher_student(request, pk):
    student = get_object_or_404(User, pk=pk)
    if not request.user.is_superuser and not student.class_groups.filter(teacher=request.user).exists():
        raise PermissionDenied
    if request.method == "POST" and "new_password" in request.POST:
        pw_form = SetPasswordForm(request.POST)
        if pw_form.is_valid():
            student.set_password(pw_form.cleaned_data["new_password"])
            student.save(update_fields=["password"])
            messages.success(request, f"New password for {student.username}: {pw_form.cleaned_data['new_password']}")
        else:
            messages.error(request, "Use a password of at least 6 characters.")
        return redirect("teacher_student", pk=pk)
    if request.method == "POST":
        tb = request.POST.get("target_band") or None
        student.target_band = tb
        student.save(update_fields=["target_band"])
        messages.success(request, "Target band saved.")
        return redirect("teacher_student", pk=pk)
    subs = list(student.submissions.select_related("task"))
    marked = [s for s in subs if s.overall is not None]
    attempts = student_attempts(student)
    return render(request, "core/teacher/student.html", {
        "attempts": attempts, "quiz_types": quiz.type_scores(attempts), "quiz_points": quiz.points(attempts),
        "student": student, "subs": subs, "points": progress_points(marked),
        "chart_names_json": json.dumps(chart_names([s for s in marked if not s.is_rewrite])),
        "is_percent": not all(s.is_ielts for s in marked),
        "errors": error_counts([s for s in marked if not s.is_rewrite]),
        "radar": insights.student_radar(marked),
        "groups": student.class_groups.all(),
        "target_choices": [f"{b / 2:.1f}" for b in range(18, 7, -1)],
    })


def suits(task, group):
    return task.scheme_key in schemes.COURSE_SCHEMES.get(group.course, {task.scheme_key})


def homework_url(tab=None):
    url = reverse("task_list")
    return f"{url}?g={tab}" if tab else url


@teacher_required
def task_list(request):
    user = request.user
    groups = list(teacher_groups(user).annotate(n_students=Count("students", distinct=True)).order_by("course", "name"))
    if request.method == "POST":
        tasks = list(teacher_tasks(user).filter(pk__in=request.POST.getlist("task")))
        group = get_object_or_404(teacher_groups(user), pk=request.POST.get("group"))
        if not tasks:
            raise Http404
        what = tasks[0].short_label + " " + tasks[0].title if len(tasks) == 1 else f"{len(tasks)} tasks"
        if "unassign" in request.POST:
            for t in tasks:
                t.groups.remove(group)
            messages.success(request, f"{what} taken away from {group.name}. Work already sent is kept.")
        else:
            ok = [t for t in tasks if suits(t, group)]
            if not ok:
                messages.error(request, f"{tasks[0].kind['label']} doesn't suit {group.name} "
                                        f"({group.get_course_display()}), so nothing was given.")
            else:
                for t in ok:
                    t.groups.add(group)
                what = ok[0].short_label + " " + ok[0].title if len(ok) == 1 else f"{len(ok)} tasks"
                messages.success(request, f"{what} now given to {group.name}.")
        nxt = request.POST.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else homework_url(request.POST.get("tab")))

    tab = request.GET.get("g", "")
    group_by_id = {g.pk: g for g in groups}
    drafts = list(teacher_tasks(user).filter(groups__isnull=True).order_by("task_type", "number"))
    for g in groups:
        g.n_lessons = g.tasks.exclude(lesson=None).values("lesson").distinct().count()
    if tab == "none" or (not groups and drafts):
        return render(request, "core/teacher/task_list.html", {
            "groups": groups, "current": None, "drafts": drafts, "show_drafts": True, "tab": "none"})
    current = group_by_id.get(int(tab)) if tab.isdigit() else None
    current = current or (groups[0] if groups else None)
    ctx = {"groups": groups, "current": current, "drafts": drafts, "tab": str(current.pk) if current else ""}
    if current:
        tasks = list(current.tasks.all())
        students = list(current.students.all())
        subs = list(Submission.objects.filter(task__in=tasks, student__in=students).only("task_id", "student_id"))
        subs += attempts_for(students, tasks)
        sent = {(x.student_id, x.task_id) for x in subs}
        lessons, others = {}, []
        for t in tasks:
            t.n_done = sum(1 for st in students if (st.pk, t.pk) in sent)
            if t.lesson:
                lessons.setdefault(t.lesson, []).append(t)
            else:
                others.append(t)
        cards = []
        for n, ts in sorted(lessons.items(), reverse=True):
            ready = [t for t in ts if not t.coming_soon]
            finished = sum(1 for st in students if ready and all((st.pk, t.pk) in sent for t in ready))
            cards.append({"lesson": n, "title": next((t.lesson_title for t in ts if t.lesson_title), ""),
                          "n": len(ts), "finished": finished, "due": max((t.due_date for t in ts if t.due_date), default=None),
                          "kind": ts[0].kind["label"].split(" (")[0], "part": ts[0].focus_info["short"] if ts[0].is_part else "",
                          "coming_soon": not ready,
                          "hidden": not any(t.is_published for t in ts),
                          "pct": round(100 * finished / len(students)) if students else 0})
        others.sort(key=lambda t: t.created_at, reverse=True)
        ctx.update(cards=cards, others=others, n_students=len(students),
                   missing=[m for m in missing_work(request, students, tasks, subs, limit=3) if m["waiting"]])
    return render(request, "core/teacher/task_list.html", ctx)


def last_number(text):
    found = re.findall(r"\d+", text)
    return int(found[-1]) if found else None


def add_recordings(request, tasks):
    """Save recordings sent from the lesson page.

    With "task" in the form, one file goes to that task whatever its name is. Without it, several
    files are matched by number: "Exercise 3.mp3" goes to the task whose title ends in "Exercise 3".
    """
    listening = [t for t in tasks if t.is_listening]
    chosen = None
    if "task" in request.POST:
        chosen = next((t for t in listening if str(t.pk) == request.POST["task"]), None)
        if chosen is None:
            messages.error(request, "This exercise is no longer in the lesson. Open the page again.")
            return
    done, problems = [], []
    for f in request.FILES.getlist("files")[:1 if chosen else None]:
        n = last_number(re.sub(r"\s*\(\d+\)$", "", f.name.rsplit(".", 1)[0]))  # "Exercise 3 (1)" is a second download
        match = [t for t in listening if n is not None and last_number(t.title) == n]
        if not chosen and len(match) != 1:
            why = "more than one exercise has this number" if match else (
                f"there is no exercise {n} in this lesson" if n is not None else "there is no exercise number in the file name")
            problems.append(f"{f.name} was not added: {why}. Use the Upload button next to the right exercise.")
            continue
        try:
            check_recording(f)
        except ValidationError as exc:
            problems.append(f"{f.name} was not added. {exc.messages[0]}")
            continue
        task = chosen or match[0]
        task.audio.save(f.name, f)
        done.append(task.title)
        if match and task not in match:
            problems.append(f"Please check: {f.name} was added to “{task.title}”, but its name fits “{match[0].title}”. "
                            "If that is a mistake, press Replace and choose the right file.")
    if done:
        messages.success(request, "Recordings added: " + ", ".join(done) + ".")
    for p in problems:
        messages.error(request, p)
    if not done and not problems:
        messages.error(request, "Choose the recordings first.")


@teacher_required
def teacher_lesson(request, group_pk, lesson):
    """One lesson of one group: its tasks, who hasn't sent them, and actions for the whole lesson."""
    group = get_object_or_404(teacher_groups(request.user), pk=group_pk)
    tasks = list(group.tasks.filter(lesson=lesson).order_by("number").prefetch_related("groups"))
    if not tasks:
        raise Http404
    if request.method == "POST" and "recordings" in request.POST:
        add_recordings(request, tasks)
        return redirect("teacher_lesson", group.pk, lesson)
    if request.method == "POST" and "delete_lesson" in request.POST:
        n = 0
        for t in tasks:
            if t.groups.count() > 1:
                t.groups.remove(group)  # other groups keep it
            else:
                t.delete()
                n += 1
        messages.success(request, f"Lesson {lesson} removed from {group.name}.")
        return redirect(homework_url(group.pk))
    students = list(group.students.order_by("first_name", "last_name", "username"))
    subs = list(Submission.objects.filter(task__in=tasks, student__in=students)) + attempts_for(students, tasks)
    sent = {(x.student_id, x.task_id) for x in subs}
    for t in tasks:
        t.n_done = sum(1 for st in students if (st.pk, t.pk) in sent)
        t.other_groups = [g for g in t.groups.all() if g.pk != group.pk]
    others = [g for g in teacher_groups(request.user).order_by("course", "name")
              if g.pk != group.pk and suits(tasks[0], g)]
    return render(request, "core/teacher/lesson.html", {
        "parts": by_section(tasks, lambda t: t.section), "has_listening": any(t.is_listening for t in tasks),
        "group": group, "lesson": lesson, "tasks": tasks, "n_students": len(students),
        "title": next((t.lesson_title for t in tasks if t.lesson_title), ""),
        "missing": missing_work(request, students, tasks, subs, limit=1),
        "give_to": others, "ids": [t.pk for t in tasks],
        "has_work": bool(subs),
    })


def lesson_sections(tasks, by_groups=False):
    """Split tasks into lessons, newest lesson first; tasks without a lesson go last."""
    sections = {}
    for t in tasks:
        gkey = tuple(sorted(g.pk for g in getattr(t, "group_list", []))) if by_groups else ()
        key = (t.lesson or 0, gkey)
        sec = sections.setdefault(key, {"lesson": t.lesson, "title": "", "tasks": [], "due": None,
                                        "groups": getattr(t, "group_list", []) if by_groups else []})
        sec["tasks"].append(t)
        sec["title"] = sec["title"] or t.lesson_title
        if t.due_date and (sec["due"] is None or t.due_date > sec["due"]):
            sec["due"] = t.due_date
    out = sorted(sections.values(), key=lambda s: -(s["lesson"] or 0))
    for sec in out:
        sec["ids"] = [t.pk for t in sec["tasks"]]
        sec["can_give"] = []
        if sec["lesson"]:
            seen = set()
            for t in sec["tasks"]:
                for g in getattr(t, "can_give", []):
                    if g.pk not in seen:
                        seen.add(g.pk)
                        sec["can_give"].append(g)
    return out


def next_lesson_number(user, group=None):
    qs = group.tasks.all() if group else teacher_tasks(user)
    return (qs.aggregate(m=Max("lesson"))["m"] or 0) + 1


def _just_saved(d, items):
    """True when the same lesson was saved in the last few minutes (a double click on Save)."""
    recent = Task.objects.filter(lesson=d["lesson"], task_type=d["task_type"], groups__in=list(d["groups"]),
                                 created_at__gte=timezone.now() - timezone.timedelta(minutes=5)).distinct()
    def seen(q, img):
        same = recent.filter(question=(q or d["common_question"].strip()))
        if img:
            stem = img.name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            same = same.filter(image__contains=stem)
        return same.exists()
    return recent.count() >= len(items) and all(seen(q, i) for _t, q, i in items)


@teacher_required
def lesson_new(request):
    """Post one lesson's homework: several tasks at once, each with its own question and picture."""
    user = request.user
    gid = request.GET.get("group", "")
    for_group = teacher_groups(user).filter(pk=gid).first() if gid.isdigit() else None
    lesson_no = request.GET.get("lesson", "")
    initial = {"is_published": True, "focus": "full",
               "task_type": schemes.COURSE_DEFAULT_KIND.get(for_group.course, 2) if for_group else 2}
    if for_group:
        initial["groups"] = [for_group.pk]
    existing = None
    if lesson_no.isdigit():
        pool = for_group.tasks.all() if for_group else teacher_tasks(user)
        existing = pool.filter(lesson=int(lesson_no)).order_by("number").first()
        initial["lesson"] = int(lesson_no)
        if existing:
            if not existing.is_quiz:
                initial.update(task_type=existing.task_type, focus=existing.focus)
            initial.update(lesson_title=existing.lesson_title,
                           due_date=existing.due_date, groups=[g.pk for g in existing.groups.all()],
                           is_published=existing.is_published)
    else:
        initial["lesson"] = next_lesson_number(user, for_group)
    form = LessonForm(request.POST or None, request.FILES or None, teacher=user, for_group=for_group, initial=initial)
    formset = LessonTaskFormSet(request.POST or None, request.FILES or None, prefix="t")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        d = form.cleaned_data
        common = d["common_question"].strip()
        items = [(f.cleaned_data.get("title", "").strip(), f.cleaned_data.get("question", "").strip(),
                  f.cleaned_data.get("image")) for f in formset if f.has_content()]
        items += [("", "", pic) for pic in d["pictures"]]
        if not items:
            form.add_error(None, "Add at least one task: a question, a picture, or both.")
        elif not common and any(not q for _t, q, _i in items):
            form.add_error("common_question", "Some tasks have a picture but no question. Write a question for "
                                              "every task here, or type one below each picture.")
        elif _just_saved(d, items):
            messages.info(request, f"Lesson {d['lesson']} was already saved a moment ago, so it wasn't saved twice.")
            return redirect(homework_url(for_group.pk if for_group else d["groups"][0].pk))
        else:
            groups = list(d["groups"])
            same = Task.objects.filter(lesson=d["lesson"], groups__in=groups).distinct()
            start = (same.aggregate(m=Max("number"))["m"] or 0) + 1
            for i, (title, q, img) in enumerate(items):
                t = Task.objects.create(
                    task_type=d["task_type"], focus=d["focus"], lesson=d["lesson"], lesson_title=d["lesson_title"],
                    number=start + i, title=title or f"Task {start + i}", question=q or common,
                    image=img or "", word_min=d["word_min"], due_date=d["due_date"], is_published=d["is_published"])
                t.groups.set(groups)
            names = ", ".join(g.name for g in groups)
            messages.success(request, f"Lesson {d['lesson']} homework saved: {len(items)} task"
                                      f"{'s' if len(items) != 1 else ''} for {names}.")
            back = for_group.pk if for_group else groups[0].pk
            return redirect(homework_url(back))
    return render(request, "core/teacher/lesson_form.html", {
        "form": form, "formset": formset, "for_group": for_group, "adding_to": existing,
    })


@teacher_required
def task_edit(request, pk=None):
    user = request.user
    task = get_object_or_404(teacher_tasks(user), pk=pk) if pk else None
    for_group = None
    gid = request.GET.get("group", "")
    if gid.isdigit():
        for_group = teacher_groups(user).filter(pk=gid).first()
    initial = {}
    if task is None and for_group:
        initial = {"groups": [for_group.pk], "task_type": schemes.COURSE_DEFAULT_KIND.get(for_group.course, 2)}
    next_numbers = {k: n + 1 for k, n in teacher_tasks(user).order_by().values_list("task_type")
                    .annotate(n=Max("number"))}
    if task is None:
        kind, lesson = request.GET.get("type", ""), request.GET.get("lesson", "")
        if kind.isdigit() and int(kind) in schemes.KINDS:
            initial["task_type"] = int(kind)
        initial["number"] = next_numbers.get(initial.get("task_type", Task.TASK2), 1)
        if for_group and lesson.isdigit():  # one more task in a lesson that is already there
            others = list(for_group.tasks.filter(lesson=int(lesson)).order_by("number"))
            initial["lesson"] = int(lesson)
            if others:
                initial.update(number=others[-1].number + 1, lesson_title=others[0].lesson_title, due_date=others[0].due_date)
    form = TaskForm(request.POST or None, request.FILES or None, instance=task, teacher=user,
                    initial=initial, for_group=for_group)
    if request.method == "POST" and form.is_valid():
        task = form.save()
        messages.success(request, f"{task.short_label} {task.title} saved.")
        back = request.GET.get("g") or (str(for_group.pk) if for_group else "")
        if not back:
            first = task.groups.order_by("name").first()
            back = str(first.pk) if first else "none"
        return redirect(homework_url(back))
    return render(request, "core/teacher/task_form.html", {
        "quiz_kinds": list(schemes.QUIZ_KINDS), "has_attempts": bool(task) and task.attempts.exists(),
        "form": form, "task": task, "for_group": for_group, "back": request.GET.get("g", ""),
        "next_numbers_json": json.dumps({str(k): v for k, v in next_numbers.items()}),
    })


@teacher_required
@require_POST
def task_delete(request, pk):
    task = get_object_or_404(teacher_tasks(request.user), pk=pk)
    task.delete()
    messages.success(request, "Task deleted.")
    return redirect("task_list")


@teacher_required
def submission_list(request):
    qs = teacher_submissions(request.user)
    groups = teacher_groups(request.user)
    tasks = teacher_tasks(request.user)
    g, t, st = request.GET.get("group"), request.GET.get("task"), request.GET.get("status")
    if g:
        qs = qs.filter(student__class_groups__id=g)
    if t:
        qs = qs.filter(task_id=t)
    if st:
        qs = qs.filter(status=st)
    return render(request, "core/teacher/submission_list.html", {
        "subs": qs[:300], "groups": groups, "tasks": tasks,
        "f": {"group": g or "", "task": t or "", "status": st or ""},
        "statuses": Submission.STATUS_CHOICES,
        **waiting_info(request.user),
    })


@teacher_required
@require_POST
def remark(request, pk):
    sub = get_object_or_404(teacher_submissions(request.user), pk=pk)
    if not ai.ai_enabled():
        messages.info(request, "Automatic AI marking is off on this site. Paste the marking below, or enter bands by hand.")
        return redirect(sub)
    sub.status = Submission.PENDING
    sub.error = ""
    sub.save(update_fields=["status", "error"])
    ai.mark_in_background(sub.pk)
    messages.info(request, "Sent to the AI again. This usually takes under a minute.")
    return redirect(sub)


@teacher_required
def pending_marking(request):
    """Essays waiting to be marked, as JSON (used to mark them with Claude)."""
    subs = (teacher_submissions(request.user).filter(status=Submission.FAILED)
            .select_related("task", "student").order_by("submitted_at"))
    out = []
    for s in subs:
        if s.overall is not None:
            continue
        t = s.task
        out.append({
            "id": s.pk, "url": request.build_absolute_uri(s.get_absolute_url()),
            "student": s.student.display_name, "task_type": t.task_type, "kind": t.kind["label"],
            "marking_scheme": t.scheme_key, "criteria_json_keys": [j for _k, j, _n in t.scheme["criteria"]],
            "score_max": t.scheme["max"], "score_step": t.scheme["step"], "min_words": t.min_words,
            "title": t.title, "question": t.question, "lesson": t.lesson,
            "part_only": t.focus_info["brief"] if t.is_part else "",
            "image_url": request.build_absolute_uri(t.image.url) if t.image else "",
            "article": t.article, "target_language": t.target_language,
            "is_rewrite": s.is_rewrite, "word_count": s.word_count, "essay": s.essay,
        })
    rubrics = {k: ai.rubric_for(k) for k in {p["marking_scheme"] for p in out}}
    return JsonResponse({"pending": out, "rubrics": rubrics, "error_types": ai.ERROR_TYPES, "cefr_levels": ai.CEFR_LEVELS})
