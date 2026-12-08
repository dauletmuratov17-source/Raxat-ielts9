from django import forms

from . import schemes as sch

from .models import ClassGroup, Submission, Task, User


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
        return code


class GroupForm(forms.ModelForm):
    class Meta:
        model = ClassGroup
        fields = ["name", "course"]
        labels = {"name": "Group name"}


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ["task_type", "number", "title", "question", "image", "word_min", "article",
                  "target_language", "groups", "due_date", "is_published"]
        widgets = {
            "question": forms.Textarea(attrs={"rows": 5}),
            "article": forms.Textarea(attrs={"rows": 10}),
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
        self.fields["groups"].label_from_instance = lambda g: f"{g.name} ({g.get_course_display()})"
        self.fields["task_type"].help_text = (
            "This also decides the marking criteria: IELTS tasks are marked with IELTS bands, "
            "Multi-level tasks with the Multi-level criteria, and General English / Pre-IELTS "
            "writing with the General English criteria.")

    def clean(self):
        data = super().clean()
        kind = data.get("task_type")
        groups = data.get("groups") or []
        if kind in sch.KINDS:
            scheme_key = sch.KINDS[kind]["scheme"]
            wrong = [g for g in groups if scheme_key not in sch.COURSE_SCHEMES.get(g.course, {scheme_key})]
            if wrong:
                names = ", ".join(f"{g.name} ({g.get_course_display()})" for g in wrong)
                self.add_error("groups", f"This type of homework doesn't suit {names}. "
                                         f"Choose a homework type for that group, or untick it.")
        return data


class SubmissionForm(forms.Form):
    essay = forms.CharField(widget=forms.Textarea(attrs={"rows": 18, "id": "essay"}), label="Your answer")


BAND_CHOICES = [("", "Keep AI band")] + [(f"{b / 2:.1f}", f"{b / 2:.1f}") for b in range(18, -1, -1)]


class OverrideForm(forms.ModelForm):
    t_ta = forms.TypedChoiceField(choices=BAND_CHOICES, required=False, coerce=str, empty_value=None, label="Task Achievement / Response")
    t_cc = forms.TypedChoiceField(choices=BAND_CHOICES, required=False, coerce=str, empty_value=None, label="Coherence & Cohesion")
    t_lr = forms.TypedChoiceField(choices=BAND_CHOICES, required=False, coerce=str, empty_value=None, label="Lexical Resource")
    t_gra = forms.TypedChoiceField(choices=BAND_CHOICES, required=False, coerce=str, empty_value=None, label="Grammatical Range & Accuracy")

    class Meta:
        model = Submission
        fields = ["t_ta", "t_cc", "t_lr", "t_gra", "teacher_comment"]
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
        for k in ("t_ta", "t_cc", "t_lr", "t_gra"):
            v = getattr(self.instance, k)
            if v is not None:
                self.initial[k] = f"{v:.1f}"
