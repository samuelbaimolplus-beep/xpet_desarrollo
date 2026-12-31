from django.urls import path
from . import views
app_name = "propietarios"
urlpatterns = [
    path("", views.propietarios_lista, name="lista"),
    path("nuevo/", views.propietario_form, name="nuevo"),
    path("<int:pk>/editar/", views.propietario_form, name="editar"),
    path("<int:pk>/desactivar/", views.propietario_desactivar, name="desactivar"),
    path("mascotas/", views.mascotas_lista, name="mascotas"),
    path("mascotas/nueva/", views.mascota_form, name="mascota_nueva"),
    path("mascotas/<int:pk>/editar/", views.mascota_form, name="mascota_editar"),
    path("mascotas/<int:pk>/desactivar/", views.mascota_desactivar, name="mascota_desactivar"),
]
