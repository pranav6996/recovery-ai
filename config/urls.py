from django.contrib.auth import views as auth
from django.urls import path
from recovery import api, views

urlpatterns = [
    path("", views.desk, name="desk"),
    path("login/", auth.LoginView.as_view(template_name="recovery/login.html"), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("cases/new/", views.new_case, name="new_case"),
    path("cases/<uuid:case_id>/", views.case_view, name="case"),
    path("cases/<uuid:case_id>/manual/", views.manual_view, name="manual"),
    path("cases/<uuid:case_id>/simulate/", views.simulate, name="simulate"),
    path("decisions/<uuid:decision_id>/review/", views.review_view, name="review"),
    path("decisions/<uuid:decision_id>/reconcile/", views.reconcile, name="reconcile"),
    path("api/cases/", api.cases),
    path("api/cases/<uuid:case_id>/", api.detail),
    path("api/decisions/<uuid:decision_id>/review/", api.decide),
    path("webhooks/payment/", api.payment_hook),
    path("webhooks/approval/", api.approval_hook),
]
