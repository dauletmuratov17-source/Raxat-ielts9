"""Pages for listening and reading homework: the recording, answering, results."""
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from . import quiz
from .models import QuizAttempt, ScriptStep, Task, User
from .views import student_tasks, teacher_groups, teacher_required, teacher_tasks

CHUNK = 64 * 1024


def _read(path, start, length):
    with open(path, "rb") as f:
        f.seek(start)
        while length > 0 and (data := f.read(min(CHUNK, length))):
            length -= len(data)
            yield data


def send_file(request, path, size, content_type):
    """Send a file, or the part of it the player asks for (phones need this to play and to jump)."""
    start, end, status = 0, size - 1, 200
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("Range", "").strip())
    if m and (m.group(1) or m.group(2)):
        if m.group(1):
            start = int(m.group(1))
            end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
        else:  # the last N bytes
            start = max(0, size - int(m.group(2)))
        if start > end:
            return HttpResponse(status=416, headers={"Content-Range": f"bytes */{size}"})
        status = 206
    length = end - start + 1
    resp = (HttpResponse(status=status) if request.method == "HEAD"
            else StreamingHttpResponse(_read(path, start, length), status=status))
    resp["Content-Type"] = content_type
    resp["Content-Length"] = str(length)
    resp["Accept-Ranges"] = "bytes"
    resp["Cache-Control"] = "private, max-age=604800"  # the address changes when the recording does
    if status == 206:
        resp["Content-Range"] = f"bytes {start}-{end}/{size}"
    return resp


@login_required
def task_audio(request, pk):
    """The recording, only for signed-in students who have this homework, and for teachers."""
    user = request.user
    task = get_object_or_404(teacher_tasks(user) if user.is_teacher else student_tasks(user), pk=pk)
    if not task.audio or not task.audio.storage.exists(task.audio.name):
        raise Http404
    kind = "audio/mpeg" if task.audio.name.lower().endswith(".mp3") else "audio/mp4"
    return send_file(request, task.audio.path, task.audio.size, kind)


def script_step(request, task, mine):
    """Which step the student is on when the script comes before the questions. Moves on when they ask to."""
    if request.user.is_teacher or mine or not task.script_first:
        return ScriptStep.ANSWER
    row = ScriptStep.objects.filter(task=task, student=request.user).first()
    step = row.step if row else ScriptStep.LISTEN
    if request.method == "POST" and request.POST.get("step") == str(step + 1) and step < ScriptStep.ANSWER:
        step += 1
        ScriptStep.objects.update_or_create(task=task, student=request.user, defaults={"step": step})
    return step


def take(request, task):
    """The homework page for a listening or reading task (called by task_detail)."""
    user = request.user
    mine = [] if user.is_teacher else list(task.attempts.filter(student=user).order_by("submitted_at"))
    step = ScriptStep.LISTEN if task.coming_soon else script_step(request, task, mine)
    if request.method == "POST" and not user.is_teacher:
        if task.coming_soon:
            messages.info(request, "This homework hasn't been added yet, so nothing was sent.")
            return redirect("task_detail", pk=task.pk)
        if "step" in request.POST or step != ScriptStep.ANSWER:  # going to the next step, not sending answers
            return redirect("task_detail", pk=task.pk)
        answers = {str(q["n"]): request.POST.get(f"q{q['n']}", "").strip()[:200] for q in task.quiz}
        attempt = QuizAttempt.objects.create(task=task, student=user, is_rewrite=bool(mine),
                                             answers={k: v for k, v in answers.items() if v})
        return redirect(attempt)
    siblings, done_ids = [], set()
    if task.lesson:
        pool = (teacher_tasks(user).filter(groups__in=task.groups.all()) if user.is_teacher else student_tasks(user))
        siblings = list(pool.filter(lesson=task.lesson).distinct().order_by("number"))
        if not user.is_teacher:
            done_ids = sent_ids(user, siblings)
    resp = render(request, "core/student/quiz.html", {
        "task": task, "mine": mine, "siblings": siblings, "done_ids": done_ids,
        "step": step, "step_names": [(1, "Listen"), (2, "Read the script"), (3, "Questions")],
        "steps": task.script_first and not user.is_teacher and not mine and not task.coming_soon,
    })
    if task.script_first:
        resp["Cache-Control"] = "no-store"  # the Back button must not bring the script back
    return resp


def sent_ids(user, tasks):
    """Which of these tasks the student has sent, of any kind."""
    return (set(user.submissions.filter(task__in=tasks).values_list("task_id", flat=True))
            | set(user.quiz_attempts.filter(task__in=tasks).values_list("task_id", flat=True)))


@login_required
def quiz_result(request, pk):
    """One try: the score, every question with its script, and the score by question type."""
    a = get_object_or_404(QuizAttempt.objects.select_related("task", "student"), pk=pk)
    user = request.user
    if user.is_teacher:
        if not user.is_superuser and not a.student.class_groups.filter(teacher=user).exists():
            raise PermissionDenied
    elif a.student_id != user.id:
        raise PermissionDenied
    types = {}
    for r in a.rows:
        t = types.setdefault(r["q"]["type"], {"name": r["q"]["type"], "right": 0, "total": 0})
        t["total"] += 1
        t["right"] += r["ok"]
    nxt = None
    if not user.is_teacher and a.task.lesson:
        tasks = [t for t in student_tasks(user).filter(lesson=a.task.lesson).order_by("number") if not t.coming_soon]
        done = sent_ids(user, tasks)
        nxt = next((t for t in tasks if t.pk not in done), None)
    # A student who has lost access to the homework keeps the result, but not the recording.
    can_play = bool(a.task.audio) and (user.is_teacher or student_tasks(user).filter(pk=a.task_id).exists())
    return render(request, "core/quiz_result.html", {
        "a": a, "task": a.task, "next": nxt, "can_play": can_play,
        "types": sorted(({**t, "pct": round(100 * t["right"] / t["total"])} for t in types.values()), key=lambda t: t["pct"]),
        "others": QuizAttempt.objects.filter(task=a.task, student=a.student).exclude(pk=a.pk).select_related("task"),
    })


@teacher_required
def quiz_results(request, pk):
    """The teacher's view of one listening or reading task: who got what, and which questions were hard."""
    task = get_object_or_404(teacher_tasks(request.user), pk=pk)
    if not task.is_quiz:
        raise Http404
    groups = teacher_groups(request.user).filter(tasks=task)
    gid = request.GET.get("group", "")
    group = groups.filter(pk=gid).first() if gid.isdigit() else None
    students = list(User.objects.filter(class_groups__in=[group] if group else groups).distinct()
                    .order_by("first_name", "last_name", "username"))
    attempts = list(QuizAttempt.objects.filter(task=task, student__in=students)
                    .select_related("task", "student").order_by("submitted_at"))
    by_student = {}
    for a in attempts:
        by_student.setdefault(a.student_id, []).append(a)
    rows = [{"student": s, "first": by_student[s.pk][0], "latest": by_student[s.pk][-1], "count": len(by_student[s.pk])}
            for s in students if s.pk in by_student]
    rows.sort(key=lambda r: r["first"].percent or 0)
    return render(request, "core/teacher/quiz_results.html", {
        "task": task, "group": group, "groups": groups, "rows": rows, "n_students": len(students),
        "missing": [s for s in students if s.pk not in by_student],
        "average": round(sum(r["first"].percent or 0 for r in rows) / len(rows)) if rows else None,
        "questions": quiz.question_scores(task, attempts), "types": quiz.type_scores(attempts),
    })
