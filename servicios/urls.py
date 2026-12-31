from django.urls import path, re_path
from . import views
from . import views_contrataciones

app_name = "servicios"
urlpatterns = [
    path("", views.servicios_lista, name="servicios"),
    path("nuevo/", views.servicio_form, name="servicio_nuevo"),
    path("<int:pk>/editar/", views.servicio_form, name="servicio_editar"),
    re_path(r"^(?P<pk>[0-9]+)/(?P<estado>activar|desactivar)/$", views.servicio_estado, name="servicio_estado"),
    path("promociones/", views.promociones_lista, name="promociones"),
    path("promociones/nueva/", views.promocion_form, name="promocion_nueva"),
    path("promociones/<int:pk>/editar/", views.promocion_form, name="promocion_editar"),
    re_path(r"^promociones/(?P<pk>[0-9]+)/(?P<estado>activar|desactivar)/$", views.promocion_estado, name="promocion_estado"),
    path("contrataciones/", views_contrataciones.contrataciones_lista, name="contrataciones"),
    path("contrataciones/nueva/", views_contrataciones.contratacion_nueva, name="contratacion_nueva"),
    path("contrataciones/<int:pk>/", views_contrataciones.contratacion_detalle, name="contratacion_detalle"),
    path("contrataciones/por-propietario/<int:pk>/", views_contrataciones.historial_propietario, name="historial_propietario"),
    path("contrataciones/por-mascota/<int:pk>/", views_contrataciones.historial_mascota, name="historial_mascota"),
    path("paquetes/", views.paquetes_lista, name="paquetes"),
    path("paquetes/nuevo/", views.paquete_form, name="paquete_nuevo"),
    path("paquetes/<int:pk>/editar/", views.paquete_form, name="paquete_editar"),
    re_path(r"^paquetes/(?P<pk>[0-9]+)/(?P<estado>activar|desactivar)/$", views.paquete_estado, name="paquete_estado"),
]
