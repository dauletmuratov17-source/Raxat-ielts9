"""
Marking schemes: which criteria each kind of homework is marked on.

Every scheme has exactly four criteria. They are stored in the same four
columns of a Submission (ta, cc, lr, gra), so old IELTS marks keep working.
"""

IELTS, MULTILEVEL, GENERAL = "ielts", "multilevel", "general"

SCHEMES = {
    IELTS: {
        "name": "IELTS band descriptors",
        "criteria": [
            ("ta", "task_achievement_or_response", "Task Achievement / Response"),
            ("cc", "coherence_and_cohesion", "Coherence & Cohesion"),
            ("lr", "lexical_resource", "Lexical Resource"),
            ("gra", "grammatical_range_and_accuracy", "Grammatical Range & Accuracy"),
        ],
        "short": {"ta": "TA / TR", "cc": "Coherence", "lr": "Vocabulary", "gra": "Grammar"},
        "max": 9, "step": 0.5,
        "overall_label": "Overall band",
        "guide": """BAND SCORES on the four official IELTS criteria, 0 to 9 in half bands, each with two or
three sentences of justification that quote the essay:
- Task Achievement (Task 1) or Task Response (Task 2): does it answer every part of the question?
  Task 1: a clear overview, key features selected and compared, accurate data. Task 2: a clear
  position kept through the essay, ideas extended and supported. Penalise under-length work as an
  examiner would.
- Coherence and Cohesion: paragraphing, logical order, one central idea per paragraph, linking words
  used accurately and not mechanically, referencing.
- Lexical Resource: range and precision of vocabulary, collocation, less common items, spelling and
  word formation errors and whether they block meaning.
- Grammatical Range and Accuracy: range of structures, proportion of error-free sentences, punctuation.
The overall band is the average of the four, rounded the IELTS way.""",
    },
    MULTILEVEL: {
        "name": "Multi-level (CEFR) writing criteria",
        "criteria": [
            ("ta", "task_completion", "Task completion"),
            ("cc", "organisation", "Organisation & cohesion"),
            ("lr", "vocabulary", "Vocabulary"),
            ("gra", "grammar", "Grammar"),
        ],
        "short": {"ta": "Task", "cc": "Organisation", "lr": "Vocabulary", "gra": "Grammar"},
        "max": 6, "step": 0.5,
        "overall_label": "Total score",
        "guide": """SCORES on four criteria for the national Multi-level (CEFR) writing exam, each 0 to 6 in
half points, each with two or three sentences of justification that quote the student's writing:
- Task completion: every point or question in the task is covered, the purpose is clear, the register
  suits the reader (informal for a friend, formal for an organisation or official), and the length is
  right. Penalise missing points, wrong register and under-length work.
- Organisation & cohesion: logical order and paragraphing; for letters, a suitable greeting, opening,
  closing and sign-off; for essays, an introduction, developed body paragraphs and a conclusion;
  accurate linking words.
- Vocabulary: range, accuracy and appropriacy for the register (no slang in formal letters, natural
  everyday phrases in informal ones), collocation, spelling and word formation.
- Grammar: range of structures and accuracy, punctuation.
Score guide for each criterion: 6 = C1 (fully effective, rare slips); 5 = strong B2; 4 = B2;
3 = B1; 2 = A2; 1 = A1; 0 = nothing relevant to assess.
The total is the sum of the four (out of 24).""",
    },
    GENERAL: {
        "name": "General English writing criteria",
        "criteria": [
            ("ta", "content", "Content"),
            ("cc", "communicative_achievement", "Communicative achievement"),
            ("lr", "organisation", "Organisation"),
            ("gra", "language", "Language"),
        ],
        "short": {"ta": "Content", "cc": "Communication", "lr": "Organisation", "gra": "Language"},
        "max": 5, "step": 1,
        "overall_label": "Total score",
        "guide": """SCORES on four criteria, each a whole number from 0 to 5, each with two or three sentences
of justification that quote the student's writing. Judge against the level the task is written for:
- Content: is everything the task asks for included and relevant, so the reader is fully informed?
- Communicative achievement: does the writing suit its purpose and reader (the right text type, tone
  and register), and does it hold the reader's attention?
- Organisation: is it well organised and coherent, with paragraphs and a variety of linking words?
- Language: range and accuracy of vocabulary and grammar; do errors get in the way of meaning?
Score guide for each criterion: 5 = excellent for this level, very few errors; 4 = good;
3 = satisfactory, the message is clear despite errors; 2 = partly successful; 1 = weak;
0 = not relevant or impossible to follow.
The total is the sum of the four (out of 20).""",
    },
}

# Homework kinds the teacher can choose. (number stored in Task.task_type)
KINDS = {
    1: {"label": "IELTS Task 1 report (graph, chart, map, process)", "prefix": "T1", "scheme": IELTS, "words": 150,
        "brief": "IELTS Writing Task 1 report"},
    2: {"label": "IELTS Task 2 essay", "prefix": "T2", "scheme": IELTS, "words": 250,
        "brief": "IELTS Writing Task 2 essay"},
    3: {"label": "Multi-level Task 1.1: informal letter", "prefix": "IL", "scheme": MULTILEVEL, "words": 50,
        "brief": "Multi-level exam Writing Task 1.1, an INFORMAL letter (to a friend or family member)"},
    4: {"label": "Multi-level Task 1.2: formal letter", "prefix": "FL", "scheme": MULTILEVEL, "words": 120,
        "brief": "Multi-level exam Writing Task 1.2, a FORMAL letter (to an organisation, manager or official)"},
    5: {"label": "Multi-level Part 2: essay", "prefix": "ME", "scheme": MULTILEVEL, "words": 180,
        "brief": "Multi-level exam Writing Part 2 essay"},
    6: {"label": "General English / Pre-IELTS writing (any topic)", "prefix": "W", "scheme": GENERAL, "words": 100,
        "brief": "General English writing task (follow the text type the question asks for)"},
}
KIND_CHOICES = [(k, v["label"]) for k, v in KINDS.items()]

# What part of the answer the student writes. "words" replaces the usual minimum.
FOCUS = {
    "full": {"short": "whole answer", "label": "The whole answer", "words": None, "student": "", "brief": ""},
    "intro_overview": {
        "short": "intro + overview only", "label": "Only the introduction and overview (Task 1 reports)", "words": 40,
        "student": "Write only the introduction (paraphrase the question) and the overview (the main trends or features). No body paragraphs.",
        "brief": ("PART-ANSWER PRACTICE: the student was asked to write ONLY the introduction and the overview of this "
                  "Task 1 report, not the body paragraphs. Mark only what was asked. Do not penalise the missing body "
                  "paragraphs, missing details or the low word count. For the first criterion judge (a) whether the "
                  "introduction paraphrases the question accurately in the student's own words, and (b) whether the "
                  "overview clearly picks out the 2-3 main trends, features or comparisons WITHOUT specific numbers. "
                  "Judge the other criteria on the language used. Say in the summary that the scores are an indication "
                  "for these two paragraphs only."),
    },
    "intro": {
        "short": "introduction only", "label": "Only the introduction (Task 2 essays)", "words": 30,
        "student": "Write only the introduction: paraphrase the question and give your thesis (your position or what the essay will do).",
        "brief": ("PART-ANSWER PRACTICE: the student was asked to write ONLY the introduction of this essay. Mark only "
                  "what was asked; do not penalise the missing body or conclusion or the low word count. For the first "
                  "criterion judge the paraphrase of the question and how clear the thesis or position is. Judge the "
                  "other criteria on the language used. Say in the summary that the scores are an indication for the "
                  "introduction only."),
    },
    "body": {
        "short": "one body paragraph", "label": "Only one body paragraph", "words": 80,
        "student": "Write only one body paragraph: a clear topic sentence, explanation and an example or data.",
        "brief": ("PART-ANSWER PRACTICE: the student was asked to write ONLY ONE body paragraph. Mark only what was "
                  "asked; do not penalise the missing introduction, other paragraphs or conclusion, or the low word "
                  "count. For the first criterion judge the topic sentence, development and support. Judge the other "
                  "criteria on the language used. Say in the summary that the scores are an indication for one "
                  "paragraph only."),
    },
}
FOCUS_CHOICES = [(k, v["label"]) for k, v in FOCUS.items()]

# Group types, and the kinds of homework that suit each one.
COURSE_CHOICES = [
    ("ielts", "IELTS"),
    ("multilevel", "Multi-level (CEFR)"),
    ("general", "General English"),
    ("preielts", "Pre-IELTS"),
]
COURSE_SCHEMES = {
    "ielts": {IELTS},
    "multilevel": {MULTILEVEL},
    "general": {GENERAL},
    "preielts": {GENERAL, IELTS},
}
COURSE_DEFAULT_KIND = {"ielts": 2, "multilevel": 4, "general": 6, "preielts": 6}


def scheme(key):
    return SCHEMES.get(key, SCHEMES[IELTS])
