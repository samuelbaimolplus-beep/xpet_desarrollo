from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from .forms import PaqueteForm, PromocionForm, ServicioForm
from .models import Paquete, Promocion, Servicio

@login_required
def servicios_lista(request):
    q = request.GET.get("q", "").strip()
    estado = request.GET.get("estado", "activos")
    rows = Servicio.objects.all()
    if q: rows = rows.filter(Q(nombre__icontains=q) | Q(descripcion__icontains=q))
    if estado == "activos": rows = rows.filter(activo=True)
    elif estado == "inactivos": rows = rows.filter(activo=False)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "servicios/servicios_lista.html", {"rows": page, "q": q, "estado": estado})

@login_required
def servicio_form(request, pk=None):
    obj = get_object_or_404(Servicio, pk=pk) if pk else None
    form = ServicioForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save(); messages.success(request, "Servicio guardado."); return redirect("servicios:servicios")
    return render(request, "servicios/form.html", {"form": form, "titulo": "Editar servicio" if obj else "Nuevo servicio", "volver": "servicios:servicios"})

@login_required
@require_POST
def servicio_estado(request, pk, estado):
    obj = get_object_or_404(Servicio, pk=pk)
    obj.activo = estado == "activar"
    obj.save(update_fields=["activo", "actualizado"])
    messages.success(request, "Servicio activado." if obj.activo else "Servicio desactivado; se conservan sus relaciones históricas.")
    return redirect("servicios:servicios")

@login_required
def promociones_lista(request):
    q = request.GET.get("q", "").strip()
    estado = request.GET.get("estado", "activos")
    rows = Promocion.objects.prefetch_related("servicios")
    if q: rows = rows.filter(Q(nombre__icontains=q) | Q(tipo_promocion__icontains=q) | Q(descripcion__icontains=q))
    if estado == "activos": rows = rows.filter(activo=True)
    elif estado == "inactivos": rows = rows.filter(activo=False)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "servicios/promociones_lista.html", {"rows": page, "q": q, "estado": estado})

@login_required
def promocion_form(request, pk=None):
    obj = get_object_or_404(Promocion, pk=pk) if pk else None
    form = PromocionForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save(); messages.success(request, "Promoción guardada."); return redirect("servicios:promociones")
    return render(request, "servicios/form.html", {"form": form, "titulo": "Editar promoción" if obj else "Nueva promoción", "volver": "servicios:promociones"})

@login_required
@require_POST
def promocion_estado(request, pk, estado):
    obj = get_object_or_404(Promocion, pk=pk)
    obj.activo = estado == "activar"
    obj.save(update_fields=["activo", "actualizado"])
    messages.success(request, "Promoción activada." if obj.activo else "Promoción desactivada; se conservan sus servicios asociados.")
    return redirect("servicios:promociones")

@login_required
def paquetes_lista(request):
    q = request.GET.get("q", "").strip()
    estado = request.GET.get("estado", "activos")
    rows = Paquete.objects.prefetch_related("servicios")
    if q: rows = rows.filter(Q(nombre__icontains=q) | Q(descripcion__icontains=q))
    if estado == "activos": rows = rows.filter(activo=True)
    elif estado == "inactivos": rows = rows.filter(activo=False)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "servicios/paquetes_lista.html", {"rows": page, "q": q, "estado": estado})

@login_required
def paquete_form(request, pk=None):
    obj = get_object_or_404(Paquete, pk=pk) if pk else None
    form = PaqueteForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save(); messages.success(request, "Paquete guardado."); return redirect("servicios:paquetes")
    return render(request, "servicios/form.html", {"form": form, "titulo": "Editar paquete" if obj else "Nuevo paquete", "volver": "servicios:paquetes"})

@login_required
@require_POST
def paquete_estado(request, pk, estado):
    obj = get_object_or_404(Paquete, pk=pk)
    obj.activo = estado == "activar"
    obj.save(update_fields=["activo", "actualizado"])
    messages.success(request, "Paquete activado." if obj.activo else "Paquete desactivado; se conservan sus servicios asociados.")
    return redirect("servicios:paquetes")
