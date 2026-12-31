from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from core.permisos import requiere_permiso, requiere_permiso_guardar
from core.validacion import parse_positive_id
from .forms import (AjusteInventarioForm, CategoriaForm, CompraDetalleFormSet, CompraForm,
                    ProductoForm, ProveedorForm, VentaDetalleFormSet, VentaForm)
from .models import (Categoria, Compra, MovimientoInventario, Producto, Proveedor, Venta)
from .operaciones import ajustar_stock, registrar_compra, registrar_venta

@requiere_permiso("inventario.view_producto")
def productos_lista(request):
    q = request.GET.get("q", "").strip(); estado = request.GET.get("estado", "activos")
    rows = Producto.objects.select_related("categoria")
    if q: rows = rows.filter(Q(nombre__icontains=q) | Q(descripcion__icontains=q) | Q(categoria__nombre__icontains=q))
    if estado == "activos": rows = rows.filter(activo=True)
    elif estado == "inactivos": rows = rows.filter(activo=False)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "inventario/productos_lista.html", {"rows": page, "q": q, "estado": estado})

@requiere_permiso_guardar("inventario.add_producto", "inventario.change_producto")
def producto_form(request, pk=None):
    obj = get_object_or_404(Producto, pk=pk) if pk else None
    form = ProductoForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save(); messages.success(request, "Producto guardado. El stock solo cambia mediante compras, ventas confirmadas o ajustes.")
        return redirect("inventario:productos")
    return render(request, "inventario/form.html", {"form": form, "titulo": "Editar producto" if obj else "Nuevo producto", "volver": "inventario:productos"})

@requiere_permiso("inventario.change_producto")
@require_POST
def producto_estado(request, pk, estado):
    obj = get_object_or_404(Producto, pk=pk); obj.activo = estado == "activar"; obj.save(update_fields=["activo", "actualizado"])
    messages.success(request, "Producto activado." if obj.activo else "Producto desactivado; se conserva su historial.")
    return redirect("inventario:productos")

@requiere_permiso("inventario.view_categoria")
def categorias_lista(request):
    q = request.GET.get("q", "").strip(); estado = request.GET.get("estado", "activos")
    rows = Categoria.objects.all()
    if q: rows = rows.filter(Q(nombre__icontains=q) | Q(descripcion__icontains=q))
    if estado == "activos": rows = rows.filter(activo=True)
    elif estado == "inactivos": rows = rows.filter(activo=False)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "inventario/categorias_lista.html", {"rows": page, "q": q, "estado": estado})

@requiere_permiso_guardar("inventario.add_categoria", "inventario.change_categoria")
def categoria_form(request, pk=None):
    obj = get_object_or_404(Categoria, pk=pk) if pk else None
    form = CategoriaForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save(); messages.success(request, "Categoría guardada."); return redirect("inventario:categorias")
    return render(request, "inventario/form.html", {"form": form, "titulo": "Editar categoría" if obj else "Nueva categoría", "volver": "inventario:categorias"})

@requiere_permiso("inventario.change_categoria")
@require_POST
def categoria_estado(request, pk, estado):
    obj = get_object_or_404(Categoria, pk=pk); obj.activo = estado == "activar"; obj.save(update_fields=["activo", "actualizado"])
    messages.success(request, "Categoría activada." if obj.activo else "Categoría desactivada; se conservan los productos asociados.")
    return redirect("inventario:categorias")

@requiere_permiso("inventario.view_proveedor")
def proveedores_lista(request):
    q = request.GET.get("q", "").strip(); estado = request.GET.get("estado", "activos")
    rows = Proveedor.objects.all()
    if q: rows = rows.filter(Q(nombre__icontains=q) | Q(documento__icontains=q) | Q(telefono__icontains=q))
    if estado == "activos": rows = rows.filter(activo=True)
    elif estado == "inactivos": rows = rows.filter(activo=False)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "inventario/proveedores_lista.html", {"rows": page, "q": q, "estado": estado})

@requiere_permiso_guardar("inventario.add_proveedor", "inventario.change_proveedor")
def proveedor_form(request, pk=None):
    obj = get_object_or_404(Proveedor, pk=pk) if pk else None
    form = ProveedorForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save(); messages.success(request, "Proveedor guardado."); return redirect("inventario:proveedores")
    return render(request, "inventario/form.html", {"form": form, "titulo": "Editar proveedor" if obj else "Nuevo proveedor", "volver": "inventario:proveedores"})

@requiere_permiso("inventario.change_proveedor")
@require_POST
def proveedor_estado(request, pk, estado):
    obj = get_object_or_404(Proveedor, pk=pk); obj.activo = estado == "activar"; obj.save(update_fields=["activo", "actualizado"])
    messages.success(request, "Proveedor activado." if obj.activo else "Proveedor desactivado; se conserva su historial de compras.")
    return redirect("inventario:proveedores")

@requiere_permiso("inventario.view_producto")
def inventario_lista(request):
    q = request.GET.get("q", "").strip(); categoria = request.GET.get("categoria", "").strip()
    rows = Producto.objects.select_related("categoria")
    if q: rows = rows.filter(Q(nombre__icontains=q) | Q(categoria__nombre__icontains=q))
    categoria_id = parse_positive_id(categoria)
    if categoria_id is not None:
        rows = rows.filter(categoria_id=categoria_id)
        categoria = str(categoria_id)
    else:
        categoria = ""
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    return render(request, "inventario/inventario_lista.html", {"rows": page, "q": q, "categorias": Categoria.objects.filter(activo=True), "categoria": categoria})

@requiere_permiso("inventario.view_movimientoinventario")
def movimientos_lista(request, producto_pk=None):
    q = request.GET.get("q", "").strip()
    rows = MovimientoInventario.objects.select_related("producto")
    product = None
    if producto_pk:
        product = get_object_or_404(Producto, pk=producto_pk); rows = rows.filter(producto=product)
    if q: rows = rows.filter(Q(producto__nombre__icontains=q) | Q(motivo__icontains=q) | Q(tipo_movimiento__icontains=q))
    page = Paginator(rows, 30).get_page(request.GET.get("page"))
    return render(request, "inventario/movimientos_lista.html", {"rows": page, "q": q, "producto": product})

@requiere_permiso("inventario.add_movimientoinventario")
def ajuste_nuevo(request):
    form = AjusteInventarioForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            movement = ajustar_stock(producto_id=form.cleaned_data["producto"].pk, tipo_movimiento=form.cleaned_data["tipo_movimiento"], cantidad=form.cleaned_data["cantidad"], motivo=form.cleaned_data["motivo"])
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Ajuste registrado en el historial de inventario.")
            return redirect("inventario:movimientos_producto", producto_pk=movement.producto_id)
    return render(request, "inventario/form.html", {"form": form, "titulo": "Ajustar existencias", "volver": "inventario:lista"})

@requiere_permiso("inventario.view_compra")
def compras_lista(request):
    q = request.GET.get("q", "").strip(); rows = Compra.objects.select_related("proveedor")
    if q: rows = rows.filter(Q(proveedor__nombre__icontains=q) | Q(observaciones__icontains=q))
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "inventario/compras_lista.html", {"rows": page, "q": q})

@requiere_permiso("inventario.add_compra")
def compra_nueva(request):
    instance = Compra()
    form = CompraForm(request.POST or None, instance=instance)
    formset = CompraDetalleFormSet(request.POST or None, instance=instance, prefix="detalles")
    if request.method == "POST":
        form_valid = form.is_valid()
        formset_valid = formset.is_valid()
        if form_valid and formset_valid:
            lines = [{"producto_id": f.cleaned_data["producto"].pk, "cantidad": f.cleaned_data["cantidad"], "costo_unitario": f.cleaned_data["costo_unitario"]} for f in formset.forms if f.cleaned_data and not f.cleaned_data.get("DELETE") and f.cleaned_data.get("producto")]
            try:
                purchase = registrar_compra(proveedor_id=form.cleaned_data["proveedor"].pk, fecha=form.cleaned_data["fecha"], observaciones=form.cleaned_data["observaciones"], detalles=lines)
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Compra registrada; existencias y movimientos se actualizaron.")
                return redirect("inventario:compra_detalle", pk=purchase.pk)
    return render(request, "inventario/compra_form.html", {"form": form, "formset": formset})

@requiere_permiso("inventario.view_compra")
def compra_detalle(request, pk):
    purchase = get_object_or_404(Compra.objects.select_related("proveedor").prefetch_related("detalles__producto", "detalles__movimiento"), pk=pk)
    return render(request, "inventario/compra_detalle.html", {"purchase": purchase})

@requiere_permiso("inventario.view_venta")
def ventas_lista(request):
    q = request.GET.get("q", "").strip(); state = request.GET.get("estado", "todas")
    rows = Venta.objects.select_related("propietario")
    if q: rows = rows.filter(Q(propietario__nombre__icontains=q) | Q(detalles__producto__nombre__icontains=q)).distinct()
    if state != "todas": rows = rows.filter(estado=state)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "inventario/ventas_lista.html", {"rows": page, "q": q, "state": state})

@requiere_permiso("inventario.add_venta")
def venta_nueva(request):
    instance = Venta()
    form = VentaForm(request.POST or None, instance=instance)
    formset = VentaDetalleFormSet(request.POST or None, instance=instance, prefix="detalles")
    if request.method == "POST":
        form_valid = form.is_valid()
        formset_valid = formset.is_valid()
        if form_valid and formset_valid:
            lines = [{"producto_id": f.cleaned_data["producto"].pk, "cantidad": f.cleaned_data["cantidad"]} for f in formset.forms if f.cleaned_data and not f.cleaned_data.get("DELETE") and f.cleaned_data.get("producto")]
            try:
                sale = registrar_venta(fecha=form.cleaned_data["fecha"], propietario_id=form.cleaned_data["propietario"].pk if form.cleaned_data["propietario"] else None, detalles=lines)
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Venta registrada pendiente de pago. No se descontó inventario.")
                return redirect("inventario:venta_detalle", pk=sale.pk)
    return render(request, "inventario/venta_form.html", {"form": form, "formset": formset})

@requiere_permiso("inventario.view_venta")
def venta_detalle(request, pk):
    sale = get_object_or_404(Venta.objects.select_related("propietario").prefetch_related("detalles__producto"), pk=pk)
    return render(request, "inventario/venta_detalle.html", {"sale": sale})
