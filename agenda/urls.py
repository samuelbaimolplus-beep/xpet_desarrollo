from django.urls import path
from . import views

app_name = "agenda"
urlpatterns = [
    path("citas/", views.citas_lista, name="citas"),
    path("citas/nueva/", views.cita_nueva, name="cita_nueva"),
    path("citas/disponibilidad/", views.cita_disponibilidad, name="cita_disponibilidad"),
    path("citas/<int:pk>/", views.cita_detalle, name="cita_detalle"),
    path("citas/<int:pk>/cancelar/", views.cita_cancelar, name="cita_cancelar"),
    path("citas/<int:cita_id>/atender/", views.atencion_nueva, name="atencion_nueva"),
    path("atenciones/", views.atenciones_lista, name="atenciones"),
    path("atenciones/<int:pk>/", views.atencion_detalle, name="atencion_detalle"),
]
