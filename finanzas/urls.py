from django.urls import path
from . import views

app_name = "finanzas"
urlpatterns = [
    path("cuentas/", views.cuentas_lista, name="cuentas"),
    path("cuentas/<int:pk>/", views.cuenta_detalle, name="cuenta_detalle"),
    path("cuentas/<int:pk>/pago/", views.pago_contratacion, name="pago_contratacion"),
    path("cuentas/<int:pk>/registrar-pago/", views.pago_cuenta, name="pago_cuenta"),
    path("pagos/", views.pagos_lista, name="pagos"),
    path("pagos/<int:pk>/", views.pago_detalle, name="pago_detalle"),
    path("ventas/<int:pk>/pago/", views.pago_venta, name="pago_venta"),
    path("caja/", views.caja_inicio, name="caja"),
    path("caja/crear/", views.caja_crear, name="caja_crear"),
    path("caja/<int:caja_id>/abrir/", views.caja_abrir, name="caja_abrir"),
    path("caja/sesiones/<int:pk>/", views.sesion_detalle, name="sesion_detalle"),
    path("caja/sesiones/<int:pk>/egreso/", views.egreso_nuevo, name="egreso_nuevo"),
    path("caja/sesiones/<int:pk>/cerrar/", views.sesion_cerrar, name="sesion_cerrar"),
    path("caja/reporte/", views.caja_reporte, name="caja_reporte"),
    path("caja/reporte/pdf/", views.caja_reporte_pdf, name="caja_reporte_pdf"),
    path("caja/reporte/excel/", views.caja_reporte_excel, name="caja_reporte_excel"),
]
