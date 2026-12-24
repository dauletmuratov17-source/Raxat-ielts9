from django import forms

from . import quiz
from . import schemes as sch

from .models import WEEKDAYS, ClassGroup, Submission, Task, User, days_from_name


class StudentSignupForm(forms.ModelForm):
    """Short sign-up: name, username, one password, and the group (picked from a list)."""
    full_name = forms.CharField(max_length=150, label="Your name",
                                widget=forms.TextInput(attrs={"placeholder": "e.g. Aruzhan Karimova", "autofocus": True}))
    password = forms.CharField(min_length=6, label="Password", widget=forms.PasswordInput,
                               help_text="At least 6 characters.")
    group = forms.ModelChoiceField(queryset=ClassGroup.objects.none(), required=False, label="Your group",
                                   empty_label="— choose your group —")

    class Meta:
        model = User
        fields = ["username"]
        help_texts = {"username": "One word you will log in with, e.g. aruzhan"}

    def __init__(self, *args, code="", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields = {k: self.fields[k] for k in ("full_name", "username", "password", "group")}
        groups = ClassGroup.objects.order_by("name")
        self.fields["group"].queryset = groups
        if groups.exists():
            self.fields["group"].required = True
        else:
            del self.fields["group"]
        code = (code or "").strip().upper()
        if code and "group" in self.fields:
            g = groups.filter(join_code=code).first()
            if g:
                self.fields["group"].initial = g.pk

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("This username is taken. Try adding a number, e.g. aruzhan2")
        return username

    def save(self, commit=True):
        user = super().save(commit=False)
        first, _, last = self.cleaned_data["full_name"].strip().partition(" ")
        user.first_name, user.last_name = first, last.strip()
        user.set_password(self.cleaned_data["password"])
        if commit:
            user.save()
        return user


class GroupSignupForm(StudentSignupForm):
    """Sign-up through one group's own link: there is no group to choose, and no other group is shown."""
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.pop("group", None)
        self.fields["website"] = self.base_fields["website"]  # hidden from people; only spam robots fill it in
        self.fields["full_name"].widget.attrs["autocomplete"] = "name"
        self.fields["username"].widget.attrs.update(autocapitalize="none", autocorrect="off", spellcheck="false")
        self.fields["password"].widget.attrs["autocomplete"] = "new-password"

    def clean_website(self):
        if self.cleaned_data.get("website"):
            raise forms.ValidationError("Leave this box empty.")
        return ""


class SignupLinkForm(forms.ModelForm):
    class Meta:
        model = ClassGroup
        fields = ["open_signup", "max_students"]
        widgets = {"max_students": forms.NumberInput(attrs={"min": 1, "placeholder": "No limit"})}


class AddStudentForm(forms.ModelForm):
    """The teacher creates a student account and sends the username and password to the student."""
    full_name = forms.CharField(max_length=150, label="Student's name",
                                widget=forms.TextInput(attrs={"placeholder": "e.g. Aruzhan Karimova"}))
    password = forms.CharField(min_length=6, label="Password",
                               help_text="At least 6 characters. The student can change it later.")

    class Meta:
        model = User
        fields = ["username"]
        help_texts = {"username": "One word, e.g. aruzhan"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields = {k: self.fields[k] for k in ("full_name", "username", "password")}
        if not self.is_bound:
            self.initial["password"] = new_password()

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("This username is taken. Try adding a number, e.g. aruzhan2")
        return username

    def save(self, commit=True):
        user = super().save(commit=False)
        first, _, last = self.cleaned_data["full_name"].strip().partition(" ")
        user.first_name, user.last_name = first, last.strip()
        user.role = User.STUDENT
        user.set_password(self.cleaned_data["password"])
        if commit:
            user.save()
        return user


def new_password():
    """An easy-to-type starting password, e.g. 'kq7m4t' (no 0/o or 1/l)."""
    import secrets
    return "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(6))


class SetPasswordForm(forms.Form):
    new_password = forms.CharField(min_length=6, label="New password")


class JoinGroupForm(forms.Form):
    join_code = forms.CharField(max_length=8, label="Group code")

    def clean_join_code(self):
        code = self.cleaned_data["join_code"].strip().upper()
        try:
            self.group = ClassGroup.objects.get(join_code=code)
        except ClassGroup.DoesNotExist:
            raise forms.ValidationError("No group has this code. Check it with your teacher.")
        if self.group.is_full:
            raise forms.ValidationError("This group is full. Ask your teacher.")
        return code


class GroupForm(forms.ModelForm):
    days = forms.MultipleChoiceField(label="Lesson days", choices=WEEKDAYS, required=False,
                                     widget=forms.CheckboxSelectMultiple(attrs={"class": "wd"}),
                                     help_text="Leave empty to take them from the name (135 = Mon, Wed, Fri; 246 = Tue, Thu, Sat).")

    class Meta:
        model = ClassGroup
        fields = ["name", "course", "monthly_fee"]
        labels = {"name": "Group name"}
        widgets = {"monthly_fee": forms.NumberInput(attrs={"min": 0, "step": 10000, "placeholder": "300000"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["monthly_fee"].required = False
        if self.instance and self.instance.pk:
            self.initial["days"] = [str(d) for d in self.instance.weekdays]

    def save(self, commit=True):
        g = super().save(commit=False)
        g.lesson_days = "".join(sorted(self.cleaned_data.get("days") or [])) or days_from_name(g.name)
        if commit:
            g.save()
        return g

    def clean_monthly_fee(self):
        return self.cleaned_data.get("monthly_fee") or 0


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ["task_type", "focus", "lesson", "lesson_title", "section", "number", "title", "question", "audio", "image", "word_min",
                  "article", "quiz_text", "target_language", "groups", "due_date", "is_published"]
        widgets = {
            "question": forms.Textarea(attrs={"rows": 5}),
            "article": forms.Textarea(attrs={"rows": 10}),
            "quiz_text": forms.Textarea(attrs={"rows": 18, "spellcheck": "false"}),
            "audio": forms.FileInput(attrs={"accept": ".mp3,.m4a,audio/mpeg,audio/mp4"}),
            "target_language": forms.Textarea(attrs={"rows": 5}),
            "groups": forms.CheckboxSelectMultiple,
            "due_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, teacher=None, for_group=None, **kwargs):
        super().__init__(*args, **kwargs)
        if teacher is not None and not teacher.is_superuser:
            self.fields["groups"].queryset = ClassGroup.objects.filter(teacher=teacher)
        self.fields["groups"].queryset = self.fields["groups"].queryset.order_by("course", "name")
        if for_group is not None and self.instance.pk is None:
            # Only offer the homework types that suit this group
            ok = sch.COURSE_SCHEMES.get(for_group.course, set())
            self.fields["task_type"].choices = [(k, n) for k, n in sch.KIND_CHOICES if sch.KINDS[k]["scheme"] in ok]
        self.fields["groups"].help_text = "Which groups get this task."
        self.fields["focus"].required = False
        self.fields["question"].required = False
        self.fields["question"].help_text = (
            "The exam question exactly as students should see it. Leave the question, image and article empty "
            "to show “Coming soon”: students see the slot but can't answer it yet.")
        self.fields["audio"].help_text = "An MP3 or M4A file, up to 40 MB. One recording for the whole task."
        self.fields["groups"].label_from_instance = lambda g: f"{g.name} ({g.get_course_display()})"
        self.fields["task_type"].help_text = (
            "This also decides the marking criteria: IELTS tasks are marked with IELTS bands, "
            "Multi-level tasks with the Multi-level criteria, and General English / Pre-IELTS "
            "writing with the General English criteria. Listening and reading are marked by the site at once.")

    def clean_focus(self):
        return self.cleaned_data.get("focus") or "full"

    def clean_audio(self):
        f = self.cleaned_data.get("audio")
        if f and hasattr(f, "content_type"):  # a new upload, not the recording already saved
            check_recording(f)
        return f

    def clean(self):
        data = super().clean()
        check_groups_suit(self, data)
        if data.get("task_type") in sch.QUIZ_KINDS and data.get("quiz_text", "").strip():
            try:
                quiz.parse(data["quiz_text"])
            except quiz.QuizError as exc:
                self.add_error("quiz_text", str(exc))
        return data


MAX_AUDIO_MB = 40


def check_recording(f):
    """Refuse files that some phones can't play."""
    if f.size > MAX_AUDIO_MB * 1024 * 1024:
        raise forms.ValidationError(f"This file is bigger than {MAX_AUDIO_MB} MB. Save it as an MP3 first.")
    head = f.read(12)
    f.seek(0)
    name = f.name.lower()
    is_mp3 = name.endswith(".mp3") and (head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0))
    is_m4a = name.endswith(".m4a") and head[4:8] == b"ftyp"
    if not (is_mp3 or is_m4a):
        raise forms.ValidationError("This is not an MP3 or M4A recording, so some phones can't play it. "
                                    "Save it as an MP3 and choose it again.")


WRITING_CHOICES = [(k, n) for k, n in sch.KIND_CHOICES if k not in sch.QUIZ_KINDS]


def check_groups_suit(form, data):
    kind = data.get("task_type")
    groups = data.get("groups") or []
    if kind in sch.KINDS:
        scheme_key = sch.KINDS[kind]["scheme"]
        wrong = [g for g in groups if scheme_key not in sch.COURSE_SCHEMES.get(g.course, {scheme_key})]
        if wrong:
            names = ", ".join(f"{g.name} ({g.get_course_display()})" for g in wrong)
            form.add_error("groups", f"This type of homework doesn't suit {names}. "
                                     f"Choose a homework type for that group, or untick it.")


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"accept": "image/*", "multiple": True}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single = super().clean
        if isinstance(data, (list, tuple)):
            return [single(d, initial) for d in data if d]
        return [single(data, initial)] if data else []


class LessonForm(forms.Form):
    """One lesson's homework: shared settings, then many tasks (each with its own question and picture)."""
    groups = forms.ModelMultipleChoiceField(queryset=ClassGroup.objects.none(), widget=forms.CheckboxSelectMultiple,
                                            help_text="Which groups get this lesson's homework.")
    lesson = forms.IntegerField(min_value=1, max_value=999, label="Lesson number")
    lesson_title = forms.CharField(max_length=120, required=False, label="Lesson topic (optional)",
                                   widget=forms.TextInput(attrs={"placeholder": "e.g. Introductions and overviews"}))
    task_type = forms.TypedChoiceField(choices=WRITING_CHOICES, coerce=int, label="Type of homework")
    focus = forms.ChoiceField(choices=sch.FOCUS_CHOICES, label="What students write", initial="full")
    common_question = forms.CharField(
        required=False, label="Question for every task (optional)", widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Used for any task below that has no question of its own, e.g. “Write the introduction and "
                  "overview for the chart.” Handy when the question is printed on the picture.")
    pictures = MultipleImageField(required=False, label="Add many pictures at once (optional)",
                                  help_text="Choose several pictures together: each picture becomes its own task.")
    due_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    word_min = forms.IntegerField(required=False, min_value=1, label="Minimum words (optional)",
                                  help_text="Leave empty for the usual length.")
    is_published = forms.BooleanField(required=False, initial=True, label="Students can see it now")

    def __init__(self, *args, teacher=None, for_group=None, **kwargs):
        super().__init__(*args, **kwargs)
        qs = ClassGroup.objects.all() if teacher is None or teacher.is_superuser else ClassGroup.objects.filter(teacher=teacher)
        self.fields["groups"].queryset = qs.order_by("course", "name")
        self.fields["groups"].label_from_instance = lambda g: f"{g.name} ({g.get_course_display()})"
        if for_group is not None:
            ok = sch.COURSE_SCHEMES.get(for_group.course, set())
            self.fields["task_type"].choices = [(k, n) for k, n in WRITING_CHOICES if sch.KINDS[k]["scheme"] in ok]

    def clean(self):
        data = super().clean()
        check_groups_suit(self, data)
        return data


class LessonTaskForm(forms.Form):
    title = forms.CharField(max_length=200, required=False, widget=forms.TextInput(attrs={"placeholder": "e.g. Coffee exports (optional)"}))
    question = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    image = forms.ImageField(required=False, label="Picture", widget=forms.ClearableFileInput(attrs={"accept": "image/*"}))

    def has_content(self):
        d = getattr(self, "cleaned_data", {}) or {}
        return bool(d.get("question", "").strip() or d.get("image"))


LessonTaskFormSet = forms.formset_factory(LessonTaskForm, extra=3, max_num=30, absolute_max=30)


class SubmissionForm(forms.Form):
    essay = forms.CharField(widget=forms.Textarea(attrs={"rows": 18, "id": "essay"}), label="Your answer")


BAND_CHOICES = [("", "Keep AI band")] + [(f"{b / 2:.1f}", f"{b / 2:.1f}") for b in range(18, -1, -1)]


class OverrideForm(forms.ModelForm):
    t_ta = forms.TypedChoiceField(choices=BAND_CHOICES, required=False, coerce=str, empty_value=None, label="Task Achievement / Response")
    t_cc = forms.TypedChoiceField(choices=BAND_CHOICES, required=False, coerce=str, empty_value=None, label="Coherence & Cohesion")
    t_lr = forms.TypedChoiceField(choices=BAND_CHOICES, required=False, coerce=str, empty_value=None, label="Lexical Resource")
    t_gra = forms.TypedChoiceField(choices=BAND_CHOICES, required=False, coerce=str, empty_value=None, label="Grammatical Range & Accuracy")
    t_ps = forms.TypedChoiceField(choices=BAND_CHOICES, required=False, coerce=str, empty_value=None, label="Punctuation & spelling")

    class Meta:
        model = Submission
        fields = ["t_ta", "t_cc", "t_lr", "t_gra", "t_ps", "teacher_comment"]
        widgets = {"teacher_comment": forms.Textarea(attrs={"rows": 4})}
        labels = {"teacher_comment": "Your comment to the student"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        sc = self.instance.task.scheme
        n = int(sc["max"] / sc["step"])
        choices = [("", "Keep AI score")] + [(f"{i * sc['step']:.1f}", f"{i * sc['step']:g}") for i in range(n, -1, -1)]
        for (k, _j, name) in sc["criteria"]:
            self.fields[f"t_{k}"].choices = choices
            self.fields[f"t_{k}"].label = f"{name} (0–{sc['max']})"
        used = {f"t_{k}" for k in self.instance.crit_keys}
        for k in ("t_ta", "t_cc", "t_lr", "t_gra", "t_ps"):
            if k not in used:
                del self.fields[k]
                continue
            v = getattr(self.instance, k)
            if v is not None:
                self.initial[k] = f"{v:.1f}"
