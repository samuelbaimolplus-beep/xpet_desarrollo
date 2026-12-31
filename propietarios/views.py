from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.core.paginator import Paginator
from django.views.decorators.http import require_POST
from .forms import MascotaForm, PropietarioForm
from .models import Mascota, Propietario

@login_required
def propietarios_lista(request):
    q = request.GET.get("q", "").strip()
    rows = Propietario.objects.all()
    if q:
        rows = rows.filter(Q(nombre__icontains=q) | Q(dni__icontains=q) | Q(telefono__icontains=q))
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "propietarios/propietarios_lista.html", {"rows": page, "q": q})

@login_required
def propietario_form(request, pk=None):
    obj = get_object_or_404(Propietario, pk=pk) if pk else None
    form = PropietarioForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save(); messages.success(request, "Propietario guardado."); return redirect("propietarios:lista")
    return render(request, "propietarios/form.html", {"form": form, "titulo": "Editar propietario" if obj else "Nuevo propietario"})

@login_required
@require_POST
def propietario_desactivar(request, pk):
    obj = get_object_or_404(Propietario, pk=pk); obj.activo = False; obj.save(update_fields=["activo", "actualizado"])
    messages.success(request, "Propietario desactivado; sus registros históricos se conservaron.")
    return redirect("propietarios:lista")

@login_required
def mascotas_lista(request):
    q = request.GET.get("q", "").strip()
    rows = Mascota.objects.select_related("propietario")
    if q:
        rows = rows.filter(Q(nombre__icontains=q) | Q(raza__icontains=q) | Q(propietario__nombre__icontains=q))
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "propietarios/mascotas_lista.html", {"rows": page, "q": q})

@login_required
def mascota_form(request, pk=None):
    obj = get_object_or_404(Mascota, pk=pk) if pk else None
    form = MascotaForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save(); messages.success(request, "Mascota guardada."); return redirect("propietarios:mascotas")
    return render(request, "propietarios/form.html", {"form": form, "titulo": "Editar mascota" if obj else "Nueva mascota"})

@login_required
@require_POST
def mascota_desactivar(request, pk):
    obj = get_object_or_404(Mascota, pk=pk); obj.activo = False; obj.save(update_fields=["activo", "actualizado"])
    messages.success(request, "Mascota desactivada; su ficha e historial se conservaron.")
    return redirect("propietarios:mascotas")
