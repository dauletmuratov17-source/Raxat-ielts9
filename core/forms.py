from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import ClassGroup, Submission, Task, User


class StudentSignupForm(UserCreationForm):
    first_name = forms.CharField(max_length=150, label="First name")
    last_name = forms.CharField(max_length=150, label="Last name")
    email = forms.EmailField(required=False, help_text="Optional, in case you forget your password.")
    join_code = forms.CharField(max_length=8, required=False, label="Group code",
                                help_text="Your teacher gives you this code. You can also add it later.")

    class Meta:
        model = User
        fields = ["first_name", "last_name", "username", "email"]

    def clean_join_code(self):
        code = self.cleaned_data.get("join_code", "").strip().upper()
        if code and not ClassGroup.objects.filter(join_code=code).exists():
            raise forms.ValidationError("No group has this code. Check it with your teacher.")
        return code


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
        fields = ["name"]
        labels = {"name": "Group name"}


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ["task_type", "number", "title", "question", "image", "article",
                  "target_language", "groups", "due_date", "is_published"]
        widgets = {
            "question": forms.Textarea(attrs={"rows": 5}),
            "article": forms.Textarea(attrs={"rows": 10}),
            "target_language": forms.Textarea(attrs={"rows": 5}),
            "groups": forms.CheckboxSelectMultiple,
            "due_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, teacher=None, **kwargs):
        super().__init__(*args, **kwargs)
        if teacher is not None and not teacher.is_superuser:
            self.fields["groups"].queryset = ClassGroup.objects.filter(teacher=teacher)
        self.fields["groups"].help_text = "Which groups get this task."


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
        for k in ("t_ta", "t_cc", "t_lr", "t_gra"):
            v = getattr(self.instance, k)
            if v is not None:
                self.initial[k] = f"{v:.1f}"
