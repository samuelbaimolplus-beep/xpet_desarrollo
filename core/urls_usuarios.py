from django.urls import path

from core import views_usuarios

app_name = "usuarios"

urlpatterns = [
    path("", views_usuarios.usuarios_lista, name="lista"),
    path("nuevo/", views_usuarios.usuario_nuevo, name="nuevo"),
    path("<int:pk>/editar/", views_usuarios.usuario_editar, name="editar"),
    path("<int:pk>/<str:accion>/", views_usuarios.usuario_estado, name="estado"),
]
