from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path
from core import views as core_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/login/", auth_views.LoginView.as_view(template_name="core/login.html"), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", core_views.dashboard, name="dashboard"),
    path("usuarios/", include("core.urls_usuarios")),
    path("propietarios/", include("propietarios.urls")),
    path("servicios/", include("servicios.urls")),
    path("inventario/", include("inventario.urls")),
    path("finanzas/", include("finanzas.urls")),
    path("agenda/", include("agenda.urls")),
]
