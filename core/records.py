"""Attendance and tuition fees: teacher pages per group, a fees overview, and the student's own record."""
import datetime as dt
from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .models import Attendance, AttendanceDay, ClassGroup, Payment, User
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
    day_date = _date(request.POST.get("date") or request.GET.get("date"), today)

    if request.method == "POST":
        if "delete_day" in request.POST:
            AttendanceDay.objects.filter(group=group, date=day_date).delete()
            messages.success(request, f"Attendance for {day_date:%d %b} deleted.")
            return redirect(reverse("group_attendance", args=[group.pk]))
        day, _ = AttendanceDay.objects.get_or_create(group=group, date=day_date)
        day.note = request.POST.get("note", "")[:120]
        day.save()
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
    form_rows = [{"student": s, "status": current.get(s.pk, Attendance.PRESENT)} for s in students]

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
    })


# ---------------------------------------------------------------- fees
def month_rows(group, students, month):
    pays = {p.student_id: p for p in Payment.objects.filter(group=group, month=month, student__in=students)}
    rows = []
    for s in students:
        p = pays.get(s.pk) or Payment(group=group, student=s, month=month, amount_due=group.monthly_fee)
        rows.append({"student": s, "p": p})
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
            # Unpaid bills for this month follow the new fee
            Payment.objects.filter(group=group, month=month, amount_paid=0).update(amount_due=group.monthly_fee)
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
            if (due, paid, note) == (p.amount_due, p.amount_paid, p.note) and p.pk:
                continue
            if not p.pk and paid == 0 and due == group.monthly_fee and not note:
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
    for g in groups:  # this month's bill even before the teacher records anything
        if (g.pk, month) not in have and g.monthly_fee:
            pays.append(Payment(group=g, student=user, month=month, amount_due=g.monthly_fee))
    pays = [p for p in pays if p.amount_due or p.amount_paid]
    pays.sort(key=lambda p: (p.month, p.group.name), reverse=True)
    owed = sum(p.owed for p in pays)
    return render(request, "core/student/record.html", {
        "att": att, "pays": pays[:24], "owed": owed, "month": month, "short": SHORT,
    })
