from django.urls import path, re_path
from . import views

app_name = "inventario"
urlpatterns = [
    path("productos/", views.productos_lista, name="productos"),
    path("productos/nuevo/", views.producto_form, name="producto_nuevo"),
    path("productos/<int:pk>/editar/", views.producto_form, name="producto_editar"),
    re_path(r"^productos/(?P<pk>[0-9]+)/(?P<estado>activar|desactivar)/$", views.producto_estado, name="producto_estado"),
    path("categorias/", views.categorias_lista, name="categorias"),
    path("categorias/nueva/", views.categoria_form, name="categoria_nueva"),
    path("categorias/<int:pk>/editar/", views.categoria_form, name="categoria_editar"),
    re_path(r"^categorias/(?P<pk>[0-9]+)/(?P<estado>activar|desactivar)/$", views.categoria_estado, name="categoria_estado"),
    path("proveedores/", views.proveedores_lista, name="proveedores"),
    path("proveedores/nuevo/", views.proveedor_form, name="proveedor_nuevo"),
    path("proveedores/<int:pk>/editar/", views.proveedor_form, name="proveedor_editar"),
    re_path(r"^proveedores/(?P<pk>[0-9]+)/(?P<estado>activar|desactivar)/$", views.proveedor_estado, name="proveedor_estado"),
    path("existencias/", views.inventario_lista, name="lista"),
    path("movimientos/", views.movimientos_lista, name="movimientos"),
    path("productos/<int:producto_pk>/movimientos/", views.movimientos_lista, name="movimientos_producto"),
    path("ajustes/nuevo/", views.ajuste_nuevo, name="ajuste_nuevo"),
    path("compras/", views.compras_lista, name="compras"),
    path("compras/nueva/", views.compra_nueva, name="compra_nueva"),
    path("compras/<int:pk>/", views.compra_detalle, name="compra_detalle"),
    path("ventas/", views.ventas_lista, name="ventas"),
    path("ventas/nueva/", views.venta_nueva, name="venta_nueva"),
    path("ventas/<int:pk>/", views.venta_detalle, name="venta_detalle"),
]
