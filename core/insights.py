"""Radar chart, "fix these 3 things first" and before/after comparison for rewrites."""
import difflib
import math
from collections import Counter

from django.utils.html import escape
from django.utils.safestring import mark_safe

from . import schemes
from .models import CRIT_KEYS

# Errors per 100 words that bring the Grammar / Vocabulary accuracy score down to 0%.
ERRORS_FOR_ZERO = 12.5


def accuracy(sub, part):
    """0-100: how free of errors the writing is (100 = no errors found)."""
    errs = len((sub.feedback or {}).get(part) or [])
    words = max(sub.word_count or 0, 30)
    per100 = errs / words * 100
    return max(0.0, 100.0 - per100 * (100 / ERRORS_FOR_ZERO))


def scores(sub):
    """Six values, 0-100: the four criteria as % of the maximum, then grammar and vocabulary accuracy."""
    mx = float(sub.scheme["max"])
    vals = [float(sub.band(k)) / mx * 100 for k in CRIT_KEYS]
    return vals + [accuracy(sub, "grammar"), accuracy(sub, "vocab")]


def axis_names(subs):
    keys = {s.task.scheme_key for s in subs}
    if len(keys) == 1:
        short = schemes.scheme(keys.pop())["short"]
        names = [short[k] for k in CRIT_KEYS]
    else:
        names = ["Task", "Organisation", "Vocabulary range", "Grammar range"]
    return names + ["Grammar accuracy", "Vocabulary accuracy"]


def _avg(rows):
    return [sum(c) / len(c) for c in zip(*rows)]


def radar(first_rows, latest_rows, names, size=300):
    """SVG geometry for a 6-axis radar chart. Rows are lists of six 0-100 values."""
    if not first_rows:
        return None
    c, r = size / 2, size / 2 - 46
    n = len(names)

    def pt(i, v):
        a = -math.pi / 2 + i * 2 * math.pi / n
        return c + r * v / 100 * math.cos(a), c + r * v / 100 * math.sin(a)

    def poly(vals):
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i, v) for i, v in enumerate(vals)))

    first = _avg(first_rows)
    latest = _avg(latest_rows) if latest_rows else None
    axes = []
    for i, name in enumerate(names):
        x, y = pt(i, 100)
        lx, ly = pt(i, 118)
        anchor = "middle" if abs(lx - c) < 8 else ("start" if lx > c else "end")
        axes.append({"x": f"{x:.1f}", "y": f"{y:.1f}", "lx": f"{lx:.1f}", "ly": f"{ly + 4:.1f}", "anchor": anchor,
                     "name": name, "first": round(first[i]), "latest": round(latest[i]) if latest else None})
    return {
        "size": size, "c": c,
        "rings": [poly([p] * n) for p in (25, 50, 75, 100)],
        "axes": axes,
        "first": poly(first),
        "latest": poly(latest) if latest else None,
        "same": latest_rows is None,
    }


def student_radar(subs):
    """First marked first-draft vs latest one (for one student)."""
    done = sorted([s for s in subs if not s.is_rewrite and s.overall is not None], key=lambda s: s.submitted_at)
    if not done:
        return None
    latest = [scores(done[-1])] if len(done) > 1 else None
    return radar([scores(done[0])], latest, axis_names(done))


def group_radar(subs):
    """Average of each student's first marked piece vs each student's latest one."""
    per = {}
    for s in sorted(subs, key=lambda s: s.submitted_at):
        if not s.is_rewrite and s.overall is not None:
            per.setdefault(s.student_id, []).append(s)
    if not per:
        return None
    firsts = [scores(v[0]) for v in per.values()]
    latest = [scores(v[-1]) for v in per.values() if len(v) > 1]
    every = [s for v in per.values() for s in v]
    return radar(firsts, latest or None, axis_names(every))


def fix_first(sub, n=3):
    """The three most useful things to fix: the most frequent error types, with one example each."""
    fb = sub.feedback or {}
    errs = (fb.get("grammar") or []) + (fb.get("vocab") or [])
    counts = Counter(e.get("type") or "Other" for e in errs)
    out = []
    for kind, k in counts.most_common(n):
        ex = next(e for e in errs if (e.get("type") or "Other") == kind)
        out.append({"title": kind, "count": k, "original": ex.get("original", ""),
                    "correction": ex.get("correction", ""), "reason": ex.get("reason", "")})
    for step in fb.get("next_steps") or []:
        if len(out) >= n:
            break
        out.append({"title": step, "count": 0})
    if len(out) < n and sub.overall is not None:
        low = min(sub.bands, key=lambda b: float(b["band"]))
        if low["comment"]:
            out.append({"title": f"Work on {low['name']}", "count": 0, "reason": low["comment"]})
    return out[:n]


def rewrite_list(sub, n=8):
    """The corrections to make while rewriting: each error once, grammar first, then words."""
    fb = sub.feedback or {}
    out, seen = [], set()
    for e in (fb.get("grammar") or []) + (fb.get("vocab") or []):
        o, c = (e.get("original") or "").strip(), (e.get("correction") or "").strip()
        if not o or not c or o.lower() == c.lower() or o.lower() in seen:
            continue
        seen.add(o.lower())
        out.append({"original": o, "correction": c, "reason": e.get("reason", ""), "type": e.get("type", "")})
        if len(out) >= n:
            break
    return out


def word_diff(old, new):
    """HTML of the new text with removed words struck through and added words highlighted."""
    a, b = old.split(), new.split()
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(escape(" ".join(a[i1:i2])))
        if op in ("delete", "replace"):
            out.append(f"<s>{escape(' '.join(a[i1:i2]))}</s>")
        if op in ("insert", "replace"):
            out.append(f"<ins>{escape(' '.join(b[j1:j2]))}</ins>")
    return mark_safe(" ".join(out))


def compare(before, after):
    """Criterion-by-criterion change from the first draft to the rewrite."""
    if before.overall is None or after.overall is None:
        return None
    rows = []
    for b0, b1 in zip(before.bands, after.bands):
        d = float(b1["band"]) - float(b0["band"])
        rows.append({"name": b0["name"], "before": b0["band"], "after": b1["band"], "delta": d})
    return {"rows": rows, "before": before.overall_display, "after": after.overall_display,
            "errors_before": len((before.feedback or {}).get("grammar") or []) + len((before.feedback or {}).get("vocab") or []),
            "errors_after": len((after.feedback or {}).get("grammar") or []) + len((after.feedback or {}).get("vocab") or [])}


def per100(sub, part):
    return len((sub.feedback or {}).get(part) or []) / max(sub.word_count or 0, 30) * 100


def progress_line(sub):
    """'Since your first homework ...' for a marked first draft, compared with the student's first one."""
    if sub.overall is None or sub.is_rewrite:
        return ""
    from .models import Submission
    first = (Submission.objects.filter(student=sub.student, is_rewrite=False, submitted_at__lt=sub.submitted_at,
                                       task__task_type__in=_same_scheme_types(sub))
             .exclude(feedback={}).order_by("submitted_at").select_related("task").first())
    if not first or first.overall is None:
        return ""
    g0, g1 = per100(first, "grammar"), per100(sub, "grammar")
    v0, v1 = per100(first, "vocab"), per100(sub, "vocab")
    parts = [f"your result went from {first.overall_display} to {sub.overall_display}"]
    if round(g0) != round(g1):
        parts.append(f"grammar mistakes per 100 words went from {g0:.0f} to {g1:.0f}")
    if round(v0) != round(v1):
        parts.append(f"vocabulary mistakes per 100 words went from {v0:.0f} to {v1:.0f}")
    label = f"Lesson {first.task.lesson}" if first.task.lesson else first.task.short_label
    return f"Since your first homework ({label}), " + ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] + "."


def _same_scheme_types(sub):
    return [k for k, v in schemes.KINDS.items() if v["scheme"] == sub.task.scheme_key]
