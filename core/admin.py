from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import ClassGroup, QuizAttempt, Submission, Task, User, AttendanceDay, Payment


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("IELTS", {"fields": ("role", "target_band")}),)
    list_display = ("username", "first_name", "last_name", "role", "is_staff")
    list_filter = ("role", "is_staff")


@admin.register(ClassGroup)
class ClassGroupAdmin(admin.ModelAdmin):
    list_display = ("name", "join_code", "teacher")
    filter_horizontal = ("students",)


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ("short_label", "title", "is_published", "due_date")
    filter_horizontal = ("groups",)


@admin.register(Submission)
class SubmissionAdmin(admin.ModelAdmin):
    list_display = ("student", "task", "submitted_at", "status", "is_rewrite")
    list_filter = ("status", "task", "is_rewrite")
    search_fields = ("student__username", "student__first_name", "student__last_name")


@admin.register(QuizAttempt)
class QuizAttemptAdmin(admin.ModelAdmin):
    list_display = ("student", "task", "submitted_at", "overall_display", "is_rewrite")
    list_filter = ("task", "is_rewrite")
    search_fields = ("student__username", "student__first_name", "student__last_name")


@admin.register(AttendanceDay)
class AttendanceDayAdmin(admin.ModelAdmin):
    list_display = ("group", "date", "note")
    list_filter = ("group",)


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("student", "group", "month", "amount_due", "amount_paid", "paid_on")
    list_filter = ("group", "month")
