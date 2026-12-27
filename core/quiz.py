"""Listening and reading homework: the question format, instant marking, and scores by question type.

The teacher writes the questions as plain text (Task.quiz_text), for example:

    1.
    Type: Requests
    Script: Can you give me some money?
    A) Thanks.
    B) I'm afraid I can't.
    C) No, I will.
    Answer: B
    Why: It is a request, so the reply says yes or no.

Text after the number is a question students can read. The script is never shown before they send
their answers. Leave out A, B, C for a typed answer ("Answer: 4 pm / four o'clock"). Options written
above question 1 are shared by every question that has none of its own (matching tasks).
"""
import re
from functools import lru_cache

NO_TYPE = "Other questions"

_NUMBER = re.compile(r"^(\d{1,3})[.)](?:\s+(.*))?$")
_OPTION = re.compile(r"^([A-Z])[.)]\s+(.+)$")
_FIELD = re.compile(r"^(type|script|answer|why|time)\s*:\s*(.*)$", re.I)


class QuizError(ValueError):
    """The question text can't be read; the message says where and why."""


def _seconds(text, n):
    m = re.match(r"^(?:(\d+):)?(\d{1,2}):(\d{2})$", text)
    if not m:
        raise QuizError(f"Question {n}: write the time like 0:34.")
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def _parse(text):
    shared, questions = [], []
    q, last = None, None
    for raw in (text or "").replace("\r", "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if m := _NUMBER.match(line):
            q = {"n": int(m.group(1)), "text": m.group(2) or "", "options": [], "answer": "", "type": "",
                 "script": "", "why": "", "time": ""}
            if questions and q["n"] <= questions[-1]["n"]:
                raise QuizError(f"Question {q['n']} comes after question {questions[-1]['n']}. Check the numbers.")
            questions.append(q)
            last = "text"
        elif m := _OPTION.match(line):
            options = q["options"] if q else shared
            if any(o["key"] == m.group(1) for o in options):
                raise QuizError(f"{f'Question {q['n']}' if q else 'The shared options'}: there are two options {m.group(1)}.")
            options.append({"key": m.group(1), "text": m.group(2)})
            last = "option"
        elif q is None:
            if line.lower().rstrip(":") != "options":
                raise QuizError(f"“{line[:60]}” comes before question 1. Start each question with its number, e.g. “1.”")
        elif m := _FIELD.match(line):
            last = m.group(1).lower()
            q[last] = m.group(2).strip()
        elif last == "option":
            q["options"][-1]["text"] += " " + line
        else:  # a longer question, script or explanation continues on the next line
            q[last] = (q[last] + "\n" + line).strip()

    for q in questions:
        n = q["n"]
        if not q["answer"]:
            raise QuizError(f"Question {n} has no answer. Add a line like “Answer: B”.")
        if not q["options"] and shared and re.fullmatch(r"[A-Za-z]", q["answer"]):
            q["options"] = shared
        if q["options"]:
            q["answer"] = q["answer"].strip(" .)").upper()
            if len(q["options"]) < 2:
                raise QuizError(f"Question {n} has only one option.")
            if q["answer"] not in [o["key"] for o in q["options"]]:
                raise QuizError(f"Question {n}: the answer is “{q['answer']}”, but there is no such option.")
        elif not q["text"]:
            raise QuizError(f"Question {n} has no options A, B, C and no question to read.")
        q["short"] = len(q["options"]) > 4 and all(len(o["text"]) <= 10 for o in q["options"])  # map letters: side by side
        q["type"] = q["type"] or NO_TYPE
        q["time"] = _seconds(q["time"], n) if q["time"] else None
    return questions


@lru_cache(maxsize=256)
def _cached(text):
    try:
        return _parse(text), ""
    except QuizError as exc:
        return [], str(exc)


def parse(text):
    """The questions as a list of dicts. Raises QuizError when something is wrong. Do not change the result."""
    questions, error = _cached(text or "")
    if error:
        raise QuizError(error)
    return questions


def questions_or_empty(text):
    return _cached(text or "")[0]


def _plain(text):
    text = text.lower().replace("’", "'").replace("‘", "'")
    text = re.sub(r"[^\w\s':.%$£€-]", " ", text).strip(" .'")
    return re.sub(r"\s+", " ", re.sub(r"^(a|an|the) ", "", text))


def is_right(q, given):
    if not given:
        return False
    if q["options"]:
        return given == q["answer"]
    return bool(_plain(given)) and _plain(given) in [_plain(a) for a in re.split(r"\s+/\s+", q["answer"])]


def check(questions, answers):
    """One row per question: what the student answered and whether it is right."""
    rows = []
    for q in questions:
        given = str((answers or {}).get(str(q["n"])) or "")
        rows.append({"q": q, "given": given, "ok": is_right(q, given)})
    return rows


def type_scores(attempts):
    """Right answers for each question type over first tries, weakest first."""
    types = {}
    for a in attempts:
        if a.is_rewrite:
            continue
        for r in a.rows:
            t = types.setdefault(r["q"]["type"], {"name": r["q"]["type"], "right": 0, "total": 0})
            t["total"] += 1
            t["right"] += r["ok"]
    for t in types.values():
        t["pct"] = round(100 * t["right"] / t["total"])
    return sorted(types.values(), key=lambda t: (t["pct"], -t["total"]))


def points(attempts):
    """Chart data: one point per first try, oldest first."""
    from django.utils import timezone
    firsts = sorted((a for a in attempts if not a.is_rewrite and a.total), key=lambda a: a.submitted_at)
    return [{"label": a.task.short_label, "date": timezone.localtime(a.submitted_at).strftime("%d %b"),
             "overall": a.percent} for a in firsts]


def question_scores(task, attempts):
    """For the teacher: how many first tries got each question right, and the most common wrong answer."""
    from collections import Counter
    firsts = [a for a in attempts if not a.is_rewrite]
    out = []
    for i, q in enumerate(task.quiz):
        rows = [a.rows[i] for a in firsts]
        right = sum(r["ok"] for r in rows)
        wrong = Counter(r["given"] or "no answer" for r in rows if not r["ok"]).most_common(1)
        out.append({"q": q, "right": right, "total": len(rows),
                    "pct": round(100 * right / len(rows)) if rows else 0,
                    "wrong": {"given": wrong[0][0], "n": wrong[0][1]} if wrong else None})
    return out
