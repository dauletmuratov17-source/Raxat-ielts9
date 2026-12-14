"""Attendance and tuition fees: teacher pages per group, a fees overview, and the student's own record."""
import datetime as dt
from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from django.db.models import Q

from .models import Attendance, AttendanceDay, ClassGroup, DayOff, Payment, StudentFee, User
from .views import teacher_groups, teacher_required

STATUSES = [Attendance.PRESENT, Attendance.LATE, Attendance.ABSENT]
SHORT = {Attendance.PRESENT: "P", Attendance.LATE: "L", Attendance.ABSENT: "A"}


def _date(value, default):
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        return default


def _month(value, default):
    try:
        y, m = value.split("-")
        return dt.date(int(y), int(m), 1)
    except (AttributeError, ValueError):
        return default


def this_month():
    return timezone.localdate().replace(day=1)


def shift_month(d, n):
    m = d.month - 1 + n
    return dt.date(d.year + m // 12, m % 12 + 1, 1)


def _int(value, default=0):
    try:
        return max(0, int(str(value).replace(" ", "").replace(",", "") or default))
    except ValueError:
        return default


def _students(group):
    return list(group.students.filter(role=User.STUDENT).order_by("first_name", "last_name", "username"))


def attendance_summary(marks):
    """Counts and attendance rate (present + late count as attended)."""
    c = {s: 0 for s in STATUSES}
    for m in marks:
        c[m.status] += 1
    total = sum(c.values())
    rate = round((c[Attendance.PRESENT] + c[Attendance.LATE]) / total * 100) if total else None
    return {**c, "total": total, "rate": rate}


# ---------------------------------------------------------------- attendance
@teacher_required
def group_attendance(request, pk):
    group = get_object_or_404(teacher_groups(request.user), pk=pk)
    students = _students(group)
    today = timezone.localdate()
    day_date = _date(request.POST.get("date") or request.GET.get("date"), last_lesson(group, today))

    if request.method == "POST":
        if "delete_day" in request.POST:
            AttendanceDay.objects.filter(group=group, date=day_date).delete()
            messages.success(request, f"Attendance for {day_date:%d %b} deleted.")
            return redirect(reverse("group_attendance", args=[group.pk]))
        day, _ = AttendanceDay.objects.get_or_create(group=group, date=day_date)
        day.note = request.POST.get("note", "")[:120]
        day.save()
        if "note_only" in request.POST:
            messages.success(request, "Note saved.")
            return redirect(reverse("group_attendance", args=[group.pk]) + f"?date={day_date.isoformat()}")
        for s in students:
            status = request.POST.get(f"s{s.pk}", Attendance.PRESENT)
            if status not in STATUSES:
                status = Attendance.PRESENT
            Attendance.objects.update_or_create(day=day, student=s, defaults={"status": status})
        absent = sum(1 for s in students if request.POST.get(f"s{s.pk}") == Attendance.ABSENT)
        messages.success(request, f"Attendance saved for {day_date:%d %b}: {len(students) - absent} came, {absent} absent.")
        return redirect(reverse("group_attendance", args=[group.pk]) + f"?date={day_date.isoformat()}")

    day = AttendanceDay.objects.filter(group=group, date=day_date).first()
    current = {m.student_id: m.status for m in day.marks.all()} if day else {}
    form_rows = [{"student": s, "status": current.get(s.pk, "")} for s in students]

    taken = set(group.attendance_days.filter(marks__isnull=False).values_list("date", flat=True))
    days = list(group.attendance_days.prefetch_related("marks")[:12])[::-1]  # oldest first, newest on the right
    all_marks = list(Attendance.objects.filter(day__group=group, student__in=students))
    by_student = defaultdict(list)
    for m in all_marks:
        by_student[m.student_id].append(m)
    grid = []
    for s in students:
        mk = {m.day_id: m.status for m in by_student[s.pk]}
        grid.append({"student": s, "cells": [mk.get(d.pk) for d in days],
                     "sum": attendance_summary(by_student[s.pk])})
    return render(request, "core/teacher/attendance.html", {
        "group": group, "day_date": day_date, "day": day, "form_rows": form_rows, "today": today,
        "days": days, "grid": grid, "short": SHORT, "total_days": group.attendance_days.count(),
        "chips": [{"d": d, "done": d in taken} for d in register_dates(group, day_date.replace(day=1))],
        "prev": shift_month(day_date.replace(day=1), -1), "next": shift_month(day_date.replace(day=1), 1),
    })


# ---------------------------------------------------------------- fees
def usual_fees(group):
    return {f.student_id: f.fee for f in group.student_fees.all()}


def month_rows(group, students, month):
    pays = {p.student_id: p for p in Payment.objects.filter(group=group, month=month, student__in=students)}
    usual = usual_fees(group)
    rows = []
    for s in students:
        fee = usual.get(s.pk, group.monthly_fee)
        p = pays.get(s.pk) or Payment(group=group, student=s, month=month, amount_due=fee)
        rows.append({"student": s, "p": p, "usual": fee, "own_fee": s.pk in usual})
    return rows


def totals(rows):
    due = sum(r["p"].amount_due for r in rows)
    paid = sum(r["p"].amount_paid for r in rows)
    owed = sum(r["p"].owed for r in rows)
    return {"due": due, "paid": paid, "owed": owed,
            "n_owe": sum(1 for r in rows if r["p"].owed), "n": len(rows)}


@teacher_required
def group_fees(request, pk):
    group = get_object_or_404(teacher_groups(request.user), pk=pk)
    students = _students(group)
    month = _month(request.POST.get("m") or request.GET.get("m"), this_month())
    url = reverse("group_fees", args=[group.pk]) + f"?m={month:%Y-%m}"

    if request.method == "POST":
        if "set_fee" in request.POST:
            group.monthly_fee = _int(request.POST.get("monthly_fee"), group.monthly_fee)
            group.save(update_fields=["monthly_fee"])
            # Unpaid bills for this month follow the new fee, except for students with their own fee
            Payment.objects.filter(group=group, month=month, amount_paid=0).exclude(
                student__in=group.student_fees.values("student")).update(amount_due=group.monthly_fee)
            messages.success(request, f"Monthly fee for {group.name} is now {group.monthly_fee:,} so'm.".replace(",", " "))
            return redirect(url)
        today = timezone.localdate()
        full = request.POST.get("full")
        for r in month_rows(group, students, month):
            s, p = r["student"], r["p"]
            if full:
                if str(s.pk) != full:
                    continue
                due = _int(request.POST.get(f"due{s.pk}"), p.amount_due)
                paid = due
            else:
                due = _int(request.POST.get(f"due{s.pk}"), p.amount_due)
                paid = _int(request.POST.get(f"paid{s.pk}"), p.amount_paid)
            note = request.POST.get(f"note{s.pk}", p.note)[:120]
            if due != r["usual"]:
                # A different fee becomes this student's usual fee for the next months too
                if due == group.monthly_fee:
                    StudentFee.objects.filter(group=group, student=s).delete()
                else:
                    StudentFee.objects.update_or_create(group=group, student=s, defaults={"fee": due})
            if (due, paid, note) == (p.amount_due, p.amount_paid, p.note) and p.pk:
                continue
            if not p.pk and paid == 0 and due == r["usual"] and not note:
                continue  # nothing new to store
            if paid > p.amount_paid:
                p.paid_on = today
            elif paid == 0:
                p.paid_on = None
            p.amount_due, p.amount_paid, p.note = due, paid, note
            p.save()
        if full:
            s = next((x for x in students if str(x.pk) == full), None)
            if s:
                messages.success(request, f"{s.display_name} has paid for {month:%B %Y}.")
        else:
            messages.success(request, f"Fees for {month:%B %Y} saved.")
        return redirect(url)

    rows = month_rows(group, students, month)
    return render(request, "core/teacher/fees.html", {
        "group": group, "rows": rows, "t": totals(rows), "month": month,
        "prev": shift_month(month, -1), "next": shift_month(month, 1), "is_now": month == this_month(),
    })


@teacher_required
def fees_overview(request):
    month = _month(request.GET.get("m"), this_month())
    groups = list(teacher_groups(request.user))
    per_group, owing = [], []
    grand = {"due": 0, "paid": 0, "owed": 0, "n_owe": 0, "n": 0}
    for g in groups:
        rows = month_rows(g, _students(g), month)
        t = totals(rows)
        per_group.append({"group": g, "t": t})
        for k in grand:
            grand[k] += t[k]
        owing += [{"group": g, **r} for r in rows if r["p"].owed]
    owing.sort(key=lambda r: (-r["p"].owed, r["student"].display_name))

    start = shift_month(month, -5)
    income = {d["month"]: d["s"] or 0 for d in Payment.objects.filter(
        group__in=groups, month__gte=start, month__lte=month).values("month").annotate(s=Sum("amount_paid"))}
    months = [shift_month(start, i) for i in range(6)]
    top = max([income.get(m, 0) for m in months] + [1])
    history = [{"month": m, "paid": income.get(m, 0), "pct": round(income.get(m, 0) / top * 100)} for m in months]
    return render(request, "core/teacher/fees_overview.html", {
        "month": month, "prev": shift_month(month, -1), "next": shift_month(month, 1),
        "is_now": month == this_month(), "per_group": per_group, "owing": owing, "grand": grand,
        "history": history,
    })


# ---------------------------------------------------------------- student
@login_required
def student_record(request):
    user = request.user
    groups = list(user.class_groups.all())
    att = []
    for g in groups:
        marks = list(Attendance.objects.filter(student=user, day__group=g).select_related("day").order_by("-day__date"))
        att.append({"group": g, "sum": attendance_summary(marks), "recent": marks[:20]})
    month = this_month()
    pays = list(Payment.objects.filter(student=user, group__in=groups).select_related("group"))
    have = {(p.group_id, p.month) for p in pays}
    own = {f.group_id: f.fee for f in StudentFee.objects.filter(student=user)}
    for g in groups:  # this month's bill even before the teacher records anything
        fee = own.get(g.pk, g.monthly_fee)
        if (g.pk, month) not in have and fee:
            pays.append(Payment(group=g, student=user, month=month, amount_due=fee))
    pays = [p for p in pays if p.amount_due or p.amount_paid]
    pays.sort(key=lambda p: (p.month, p.group.name), reverse=True)
    owed = sum(p.owed for p in pays)
    return render(request, "core/student/record.html", {
        "att": att, "pays": pays[:24], "owed": owed, "month": month, "short": SHORT,
    })


# ---------------------------------------------------------------- Excel import
@teacher_required
def import_excel(request):
    from . import importer
    groups = list(teacher_groups(request.user))
    if request.method == "POST" and "confirm" in request.POST:
        sheets = request.session.get("xl_import")
        if not sheets:
            messages.error(request, "Upload the file again, please.")
            return redirect("import_excel")
        chosen = {}
        for i, sh in enumerate(sheets):
            v = request.POST.get(f"g{i}", "")
            chosen[i] = "new" if v == "new" else (int(v) if v.isdigit() and any(g.pk == int(v) for g in groups) else None)
            for j, st in enumerate(sh["students"]):
                pick = request.POST.get(f"s{i}_{j}", "match")
                if pick == "skip":
                    st["skip"] = True
                elif pick == "new":
                    st["user_id"] = None
            sh["students"] = [st for st in sh["students"] if not st.get("skip")]
        out = importer.apply(sheets, request.user, chosen, create_missing=True)
        del request.session["xl_import"]
        messages.success(request, f"Imported {out['groups']} group{'s' if out['groups'] != 1 else ''}: "
                                  f"{out['marks']} attendance marks and {out['payments']} fees. "
                                  + (f"New student accounts: {', '.join(out['created'])}. They can't log in until you "
                                     f"set a password on their page." if out["created"] else ""))
        month = sheets[0]["month"][:7] if sheets else ""
        return redirect(reverse("fees_overview") + (f"?m={month}" if month else ""))

    sheets, error = None, None
    if request.method == "POST" and request.FILES.get("file"):
        f = request.FILES["file"]
        try:
            sheets = importer.plan(importer.read_workbook(f), groups)
        except Exception:  # not an Excel file, or a layout we can't read
            error = "That file couldn't be read. Upload the .xlsx attendance file."
        else:
            if not sheets:
                error = "No group sheets with dates and names were found in that file."
            else:
                request.session["xl_import"] = sheets
    return render(request, "core/teacher/import.html", {"sheets": sheets, "groups": groups, "error": error})


# ---------------------------------------------------------------- register (the Excel-style tally)
import calendar
import re as _re

CYCLE = ["", Attendance.PRESENT, Attendance.ABSENT, Attendance.LATE]


def lesson_weekdays(group):
    """The group's lesson weekdays, 1=Mon ... 7=Sun (set on the group page, or taken from its name)."""
    return group.weekdays


def days_off(group, month):
    """Days off in the month for this group: its own and the teacher's all-group ones."""
    end = shift_month(month, 1)
    return list(DayOff.objects.filter(Q(group=group) | Q(group__isnull=True), teacher=group.teacher,
                                      date__gte=month, date__lt=end).select_related("group"))


def lesson_dates(group, month, off=None):
    """The month's dates that fall on the group's lesson days, minus days off."""
    wd = lesson_weekdays(group)
    off = {o.date for o in (days_off(group, month) if off is None else off)}
    return [month.replace(day=d) for d in range(1, calendar.monthrange(month.year, month.month)[1] + 1)
            if month.replace(day=d).isoweekday() in wd and month.replace(day=d) not in off]


def register_dates(group, month, off=None):
    """Lesson days only. Any other day shows only if someone was marked on it (a make-up lesson)."""
    end = shift_month(month, 1)
    extra = set(group.attendance_days.filter(date__gte=month, date__lt=end, marks__isnull=False)
                .values_list("date", flat=True))
    planned = lesson_dates(group, month, off)
    if not planned:  # no schedule known: fall back to the days already taken
        extra |= set(group.attendance_days.filter(date__gte=month, date__lt=end).values_list("date", flat=True))
    return sorted(set(planned) | extra)


def last_lesson(group, today):
    """Today if it's a lesson day, otherwise the most recent lesson day."""
    wd = lesson_weekdays(group)
    if not wd:
        return today
    d = today
    while d.isoweekday() not in wd:
        d -= dt.timedelta(days=1)
    return d


@teacher_required
def register(request):
    groups = list(teacher_groups(request.user))
    if not groups:
        return render(request, "core/teacher/register.html", {"groups": []})
    gid = request.GET.get("g")
    group = next((g for g in groups if str(g.pk) == gid), groups[0])
    month = _month(request.GET.get("m"), this_month())
    if request.method == "POST":
        if request.POST.get("add_date"):
            d = _date(request.POST.get("add_date"), None)
            if d:
                AttendanceDay.objects.get_or_create(group=group, date=d)
                DayOff.objects.filter(Q(group=group) | Q(group__isnull=True), teacher=request.user, date=d).delete()
                month = d.replace(day=1)
                messages.success(request, f"{d:%d %b} added as an extra lesson.")
        elif request.POST.get("off_date"):
            d = _date(request.POST.get("off_date"), None)
            if d:
                everyone = request.POST.get("scope") == "all"
                DayOff.objects.get_or_create(teacher=request.user, group=None if everyone else group, date=d)
                month = d.replace(day=1)
                messages.success(request, f"No lesson on {d:%d %b} for {'all groups' if everyone else group.name}. "
                                          "Marks already made that day are kept.")
        elif request.POST.get("restore"):
            DayOff.objects.filter(teacher=request.user, pk=request.POST.get("restore")).delete()
            messages.success(request, "That day is a lesson day again.")
        return redirect(reverse("register") + f"?g={group.pk}&m={month:%Y-%m}")

    students = _students(group)
    off = days_off(group, month)
    dates = register_dates(group, month, off)
    end = shift_month(month, 1)
    marks = {(m.student_id, m.day.date): m.status for m in Attendance.objects.filter(
        day__group=group, day__date__gte=month, day__date__lt=end).select_related("day")}
    rows = month_rows(group, students, month)
    table = []
    for i, r in enumerate(rows, 1):
        s = r["student"]
        cells = [{"d": d, "v": marks.get((s.pk, d), "")} for d in dates]
        came = sum(1 for c in cells if c["v"] in (Attendance.PRESENT, Attendance.LATE))
        table.append({"n": i, **r, "cells": cells, "came": came})
    today = timezone.localdate()
    # Month tabs, like the 1-ай, 2-ай... columns in the Excel: from the group's first month to next month
    first = group.attendance_days.order_by("date").values_list("date", flat=True).first()
    start = min((first or this_month()).replace(day=1), shift_month(this_month(), -2), month)
    last = max(shift_month(this_month(), 1), month)
    tabs, m = [], start
    while m <= last and len(tabs) < 24:
        used = group.attendance_days.filter(date__gte=m, date__lt=shift_month(m, 1)).exists()
        debt = totals(month_rows(group, students, m))["owed"] if used and m <= this_month() else None
        tabs.append({"m": m, "on": m == month, "debt": debt})
        m = shift_month(m, 1)
    return render(request, "core/teacher/register.html", {"tabs": tabs,
        "groups": groups, "group": group, "month": month, "prev": shift_month(month, -1), "next": shift_month(month, 1),
        "dates": dates, "table": table, "t": totals(rows), "short": SHORT, "today": today,
        "weekdays": lesson_weekdays(group), "offs": off,
        "taught": sum(1 for d in dates if d <= today), "left": sum(1 for d in dates if d > today),
        "now": last_lesson(group, today) if month == this_month() else None,
    })


@teacher_required
def register_save(request):
    """One change from the register page: a mark, or a fee or payment. Answers with JSON."""
    from django.http import JsonResponse
    if request.method != "POST":
        return JsonResponse({"ok": False}, status=405)
    group = get_object_or_404(teacher_groups(request.user), pk=request.POST.get("g"))
    student = get_object_or_404(group.students, pk=request.POST.get("s"))
    what = request.POST.get("what")
    if what == "mark":
        d = _date(request.POST.get("d"), None)
        status = request.POST.get("v", "")
        if not d or status not in CYCLE:
            return JsonResponse({"ok": False}, status=400)
        if status:
            day, _ = AttendanceDay.objects.get_or_create(group=group, date=d)
            Attendance.objects.update_or_create(day=day, student=student, defaults={"status": status})
        else:
            Attendance.objects.filter(day__group=group, day__date=d, student=student).delete()
        return JsonResponse({"ok": True})
    if what in ("paid", "due"):
        month = _month(request.POST.get("m"), this_month())
        row = month_rows(group, [student], month)[0]
        p = row["p"]
        val = _int(request.POST.get("v"), 0)
        if what == "due":
            if val != row["usual"]:
                if val == group.monthly_fee:
                    StudentFee.objects.filter(group=group, student=student).delete()
                else:
                    StudentFee.objects.update_or_create(group=group, student=student, defaults={"fee": val})
            p.amount_due = val
        else:
            if val > p.amount_paid:
                p.paid_on = timezone.localdate()
            elif val == 0:
                p.paid_on = None
            p.amount_paid = val
        p.save()
        return JsonResponse({"ok": True, "owed": p.owed, "over": p.over, "status": p.status})
    return JsonResponse({"ok": False}, status=400)
