"""Read the teacher's attendance Excel (one sheet per group) and bring it into the site.

Each sheet: row 3 is the header (No, name, group, teacher, fee, one column per date, days came,
paid, date paid, debt). Under a date, 1 means came, 0 means absent, x means not in the group yet.
"""
import datetime as dt
import difflib
import re
import unicodedata

from django.db import transaction

from .models import Attendance, AttendanceDay, ClassGroup, Payment, StudentFee, User

SKIP_SHEETS = {"shablon", "template", "шаблон"}


def norm(text):
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def key(text):
    return norm(text).replace(" ", "")


def _num(v):
    if v in (None, ""):
        return None
    try:
        return int(round(float(str(v).replace(" ", "").replace(",", "."))))
    except ValueError:
        return None


def read_workbook(fileobj):
    import openpyxl
    wb = openpyxl.load_workbook(fileobj, data_only=True, read_only=True)
    sheets = []
    for ws in wb.worksheets:
        if norm(ws.title).split(" ")[0] in SKIP_SHEETS:
            continue
        rows = list(ws.iter_rows(values_only=True))
        hdr_i = next((i for i, r in enumerate(rows[:10]) if r and any(
            isinstance(v, str) and ("Ф.И.О" in v or v.strip().lower() in ("name", "fio")) for v in r)), None)
        if hdr_i is None:
            continue
        hdr = rows[hdr_i]
        name_c = next(i for i, v in enumerate(hdr) if isinstance(v, str) and ("Ф.И.О" in v or v.strip().lower() in ("name", "fio")))
        date_cols = [(i, v.date() if isinstance(v, dt.datetime) else v) for i, v in enumerate(hdr)
                     if isinstance(v, (dt.datetime, dt.date))]
        if not date_cols:
            continue
        def col(*words, default=None):
            for i, v in enumerate(hdr):
                if isinstance(v, str) and any(w in v.lower() for w in words):
                    return i
            return default
        fee_c = col("взнос", "fee", default=date_cols[0][0] - 1)  # just before the dates
        paid_c = col("толеген", "төлеген", "paid", default=date_cols[-1][0] + 2)
        students, seen = [], set()
        for r in rows[hdr_i + 1:]:
            if not r or len(r) <= name_c or not r[name_c] or not str(r[name_c]).strip():
                continue
            name = " ".join(str(r[name_c]).split())
            marks = {}
            for i, d in date_cols:
                v = r[i] if i < len(r) else None
                s = str(v).strip().lower() if v is not None else ""
                if s in ("1", "1.0"):
                    marks[d.isoformat()] = "present"
                elif s in ("0", "0.0"):
                    marks[d.isoformat()] = "absent"
            if key(name) in seen and not marks:
                continue  # a repeated empty row
            seen.add(key(name))
            fee = _num(r[fee_c]) if fee_c < len(r) else None
            paid = _num(r[paid_c]) if paid_c < len(r) else None
            students.append({"name": name, "fee": fee, "paid": paid or 0, "marks": marks})
        if not students:
            continue
        used = sorted({d for s in students for d in s["marks"]})
        if not used:
            continue
        m0 = dt.date.fromisoformat(used[0]).replace(day=1)
        sheets.append({"title": ws.title.strip(), "students": students, "dates": used,
                       "month": m0.isoformat(), "month_label": m0.strftime("%B %Y")})
    return sheets


def _name_keys(user):
    a = norm(f"{user.last_name} {user.first_name}")
    b = norm(f"{user.first_name} {user.last_name}")
    return {k for k in (a, b, norm(user.username).replace(".", " ")) if k.strip()}


def match_student(name, pool):
    """Best account for a name in the sheet, with a score from 0 to 100. Word order doesn't matter."""
    n = norm(name)
    n_sorted = " ".join(sorted(n.split()))
    best, score = None, 0
    for u in pool:
        for k in _name_keys(u):
            r = max(difflib.SequenceMatcher(None, n, k).ratio(),
                    difflib.SequenceMatcher(None, n_sorted, " ".join(sorted(k.split()))).ratio())
            if r > score:
                best, score = u, r
    return (best, round(score * 100)) if score >= 0.8 else (None, round(score * 100))


def plan(sheets, teacher_groups):
    """Add the suggested group and student matches to what was read, for the preview."""
    groups = list(teacher_groups)
    students = list(User.objects.filter(role=User.STUDENT))
    for sh in sheets:
        k = key(sh["title"])
        g = next((g for g in groups if key(g.name) == k), None)
        if not g:
            close = difflib.get_close_matches(k, [key(x.name) for x in groups], n=1, cutoff=0.85)
            g = next((x for x in groups if close and key(x.name) == close[0]), None)
        sh["group_id"] = g.pk if g else None
        sh["group_name"] = g.name if g else ""
        members = list(g.students.all()) if g else []
        fees = [s["fee"] for s in sh["students"] if s["fee"]]
        sh["usual_fee"] = max(set(fees), key=fees.count) if fees else 0
        for st in sh["students"]:
            u, sc = match_student(st["name"], members)
            if not u:
                u, sc = match_student(st["name"], students)
            st["user_id"] = u.pk if u else None
            st["user_name"] = u.display_name if u else ""
            st["score"] = sc
            st["in_group"] = bool(u and u in members)
            st["came"] = sum(1 for v in st["marks"].values() if v == "present")
            st["absent"] = sum(1 for v in st["marks"].values() if v == "absent")
    return sheets


def _username(name):
    parts = norm(name).split()
    base = (".".join(reversed(parts[:2])) if len(parts) > 1 else (parts[0] if parts else "student"))[:24] or "student"
    u, n = base, 1
    while User.objects.filter(username=u).exists():
        n += 1
        u = f"{base}{n}"
    return u


@transaction.atomic
def apply(sheets, teacher, chosen_groups, create_missing=True, new_groups=()):
    """Write the attendance, fees and payments. Safe to run twice: it updates instead of duplicating."""
    out = {"groups": 0, "created": [], "marks": 0, "payments": 0}
    made = {}  # the same new student on two sheets gets one account
    for idx, sh in enumerate(sheets):
        gid = chosen_groups.get(idx)
        if gid == "new" or (gid is None and idx in new_groups):
            group = ClassGroup.objects.create(name=sh["title"].replace(" ", ""), teacher=teacher,
                                              monthly_fee=sh["usual_fee"] or 0)
        elif gid:
            group = ClassGroup.objects.filter(pk=gid).first()
        else:
            continue
        if not group:
            continue
        out["groups"] += 1
        if not group.monthly_fee and sh["usual_fee"]:
            group.monthly_fee = sh["usual_fee"]
            group.save(update_fields=["monthly_fee"])
        month = dt.date.fromisoformat(sh["month"])
        days = {}
        for st in sh["students"]:
            user = User.objects.filter(pk=st.get("user_id")).first() if st.get("user_id") else None
            if not user:
                user = made.get(key(st["name"]))
            if not user:
                if not create_missing:
                    continue
                parts = st["name"].split()
                user = User(username=_username(st["name"]), role=User.STUDENT,
                            last_name=parts[0] if len(parts) > 1 else "", first_name=" ".join(parts[1:]) or parts[0])
                user.set_unusable_password()
                user.save()
                made[key(st["name"])] = user
                out["created"].append(user.display_name)
            group.students.add(user)
            for d, status in st["marks"].items():
                date = dt.date.fromisoformat(d)
                day = days.get(date)
                if not day:
                    day, _ = AttendanceDay.objects.get_or_create(group=group, date=date)
                    days[date] = day
                Attendance.objects.update_or_create(day=day, student=user, defaults={"status": status})
                out["marks"] += 1
            fee = st["fee"] or 0  # an empty fee in the Excel means nothing to pay
            if fee != group.monthly_fee:
                StudentFee.objects.update_or_create(group=group, student=user, defaults={"fee": fee})
            else:
                StudentFee.objects.filter(group=group, student=user).delete()
            Payment.objects.update_or_create(group=group, student=user, month=month, defaults={
                "amount_due": fee, "amount_paid": st["paid"], "paid_on": None, "note": "From Excel"})
            out["payments"] += 1
    return out
