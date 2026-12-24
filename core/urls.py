from django.contrib.auth import views as auth_views
from django.urls import path

from . import quiz_views, records, views

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("signup/", views.signup, name="signup"),
    path("join/<str:code>/", views.join_group, name="join_group"),
    path("password/", auth_views.PasswordChangeView.as_view(success_url="/"), name="password_change"),

    # Student
    path("sw.js", views.service_worker, name="service_worker"),
    path("my/", views.student_dashboard, name="student_dashboard"),
    path("my/homework/", views.student_homework, name="student_homework"),
    path("my/progress/", views.student_progress, name="student_progress"),
    path("my/record/", records.student_record, name="student_record"),
    path("my/lessons/<int:lesson>/", views.student_lesson, name="student_lesson"),
    path("tasks/<int:pk>/", views.task_detail, name="task_detail"),
    path("tasks/<int:pk>/draft/", views.save_draft, name="save_draft"),
    path("tasks/<int:pk>/audio/", quiz_views.task_audio, name="task_audio"),
    path("answers/<int:pk>/", quiz_views.quiz_result, name="quiz_result"),
    path("submissions/<int:pk>/", views.submission_detail, name="submission_detail"),
    path("submissions/<int:pk>/status/", views.submission_status, name="submission_status"),

    # Teacher
    path("teacher/", views.teacher_dashboard, name="teacher_dashboard"),
    path("teacher/groups/<int:pk>/", views.teacher_group, name="teacher_group"),
    path("teacher/groups/<int:pk>/attendance/", records.group_attendance, name="group_attendance"),
    path("teacher/groups/<int:pk>/fees/", records.group_fees, name="group_fees"),
    path("teacher/register/", records.register, name="register"),
    path("teacher/register/save/", records.register_save, name="register_save"),
    path("teacher/fees/", records.fees_overview, name="fees_overview"),
    path("teacher/fees/import/", records.import_excel, name="import_excel"),
    path("teacher/students/<int:pk>/", views.teacher_student, name="teacher_student"),
    path("teacher/tasks/", views.task_list, name="task_list"),
    path("teacher/mark-all/", views.mark_all_waiting, name="mark_all_waiting"),
    path("teacher/tasks/new/", views.task_edit, name="task_new"),
    path("teacher/tasks/lesson/new/", views.lesson_new, name="lesson_new"),
    path("teacher/groups/<int:group_pk>/lessons/<int:lesson>/", views.teacher_lesson, name="teacher_lesson"),
    path("teacher/tasks/<int:pk>/edit/", views.task_edit, name="task_edit"),
    path("teacher/tasks/<int:pk>/results/", quiz_views.quiz_results, name="quiz_results"),
    path("teacher/tasks/<int:pk>/delete/", views.task_delete, name="task_delete"),
    path("teacher/submissions/", views.submission_list, name="submission_list"),
    path("teacher/submissions/<int:pk>/remark/", views.remark, name="remark"),
    path("teacher/pending.json", views.pending_marking, name="pending_marking"),
]
