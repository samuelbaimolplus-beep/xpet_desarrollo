from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from core.permisos import requiere_permiso
from .contrataciones import registrar_contratacion
from .forms import ContratacionForm
from .models import Contratacion

def _parse_positive_id(value):
    raw = (value or "").strip()
    if not raw.isascii():
        return None
    try:
        parsed = int(raw)
    except ValueError:
        return None
    if parsed <= 0 or parsed > 9_223_372_036_854_775_807:
        return None
    return parsed


@requiere_permiso("servicios.view_contratacion")
def contrataciones_lista(request):
    q = request.GET.get("q", "").strip()
    estado = request.GET.get("estado", "todos")
    rows = Contratacion.objects.select_related("propietario", "mascota", "paquete")
    if q:
        rows = rows.filter(Q(propietario__nombre__icontains=q) | Q(mascota__nombre__icontains=q) | Q(paquete__nombre__icontains=q))
    if estado != "todos": rows = rows.filter(estado=estado)
    propietario_raw = request.GET.get("propietario", "").strip()
    mascota_raw = request.GET.get("mascota", "").strip()
    propietario_id = _parse_positive_id(propietario_raw)
    mascota_id = _parse_positive_id(mascota_raw)
    if propietario_id is not None: rows = rows.filter(propietario_id=propietario_id)
    if mascota_id is not None: rows = rows.filter(mascota_id=mascota_id)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "servicios/contrataciones_lista.html", {"rows": page, "q": q, "estado": estado, "estado_choices": Contratacion.ESTADOS, "propietario_id": propietario_id, "mascota_id": mascota_id})

@requiere_permiso("servicios.add_contratacion")
def contratacion_nueva(request):
    form = ContratacionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            contract = registrar_contratacion(
                propietario_id=form.cleaned_data["propietario"].pk,
                mascota_id=form.cleaned_data["mascota"].pk,
                paquete_id=form.cleaned_data["paquete"].pk,
                fecha_referencia=form.cleaned_data["fecha_referencia"],
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Contratación registrada pendiente de pago. Las sesiones se habilitarán al confirmar el pago completo.")
            return redirect("servicios:contratacion_detalle", pk=contract.pk)
    return render(request, "servicios/contratacion_form.html", {"form": form})

@requiere_permiso("servicios.view_contratacion")
def contratacion_detalle(request, pk):
    contract = get_object_or_404(
        Contratacion.objects.select_related("propietario", "mascota", "paquete").prefetch_related("sesiones"), pk=pk
    )
    return render(request, "servicios/contratacion_detalle.html", {"contract": contract})

@requiere_permiso("servicios.view_contratacion")
def historial_propietario(request, pk):
    rows = Contratacion.objects.filter(propietario_id=pk).select_related("propietario", "mascota", "paquete")
    return _historial(request, rows, "Historial de contrataciones por propietario", propietario_id=pk)

@requiere_permiso("servicios.view_contratacion")
def historial_mascota(request, pk):
    rows = Contratacion.objects.filter(mascota_id=pk).select_related("propietario", "mascota", "paquete")
    return _historial(request, rows, "Historial de contrataciones por mascota", mascota_id=pk)

def _historial(request, rows, titulo, **filters):
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "servicios/contrataciones_lista.html", {"rows": page, "q": "", "estado": "todos", "estado_choices": Contratacion.ESTADOS, "titulo": titulo, **filters})
