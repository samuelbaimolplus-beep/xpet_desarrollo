from datetime import date, datetime, time, timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from core.permisos import requiere_permiso
from .forms import AtencionForm, CitaForm
from .models import Atencion, Cita
from .operaciones import (
    cancelar_cita,
    crear_cita,
    obtener_disponibilidad_fecha,
    registrar_atencion,
    validar_atencion_cita,
    validar_disponibilidad_cita,
)
from servicios.models import Servicio


@requiere_permiso("agenda.view_cita")
def citas_lista(request):
    q = request.GET.get("q", "").strip(); state = request.GET.get("estado", "todas")
    view_mode = request.GET.get("vista", "dia")
    if view_mode not in {"dia", "semana", "lista"}:
        view_mode = "dia"
    try:
        selected_date = date.fromisoformat(request.GET.get("fecha", ""))
    except (TypeError, ValueError):
        selected_date = timezone.localdate()

    base_rows = Cita.objects.select_related(
        "mascota", "mascota__propietario", "contratacion", "sesion"
    ).prefetch_related("detalles__servicio")
    rows = base_rows
    if state in {Cita.PROGRAMADA, Cita.CANCELADA, Cita.ATENDIDA}:
        rows = rows.filter(estado=state)
    else:
        state = "todas"
    if q:
        rows = rows.filter(
            Q(mascota__nombre__icontains=q)
            | Q(mascota__propietario__nombre__icontains=q)
            | Q(detalles__servicio__nombre__icontains=q)
        ).distinct()

    context = {"q": q, "state": state, "view_mode": view_mode, "selected_date": selected_date}
    if view_mode == "lista":
        context["rows"] = Paginator(rows.order_by("fecha_hora", "id"), 20).get_page(request.GET.get("page"))
        return render(request, "agenda/citas_lista.html", context)

    if view_mode == "semana":
        range_start = selected_date - timedelta(days=selected_date.weekday())
        range_end = range_start + timedelta(days=7)
    else:
        range_start = selected_date
        range_end = selected_date + timedelta(days=1)
    start_at = timezone.make_aware(datetime.combine(range_start, time.min))
    end_at = timezone.make_aware(datetime.combine(range_end, time.min))
    day_rows = list(rows.filter(fecha_hora__gte=start_at, fecha_hora__lt=end_at).order_by("fecha_hora", "id"))

    # Build occupancy metadata from every appointment in the range, regardless of
    # display filters, so filtering never changes the schedule's real intervals.
    all_day_rows = list(base_rows.filter(fecha_hora__gte=start_at, fecha_hora__lt=end_at).order_by("fecha_hora", "id"))
    all_by_id = {cita.pk: cita for cita in all_day_rows}
    for cita in all_day_rows:
        cita.duracion_minutos = cita.duracion_total_minutos
        cita.fin_estimado = cita.fecha_hora_fin_estimada
        cita.ocupa_horario = cita.estado != Cita.CANCELADA
        cita.gap_antes = None
    previous_occupied = None
    for cita in all_day_rows:
        if not cita.ocupa_horario:
            continue
        if previous_occupied:
            if previous_occupied.fin_estimado is None or cita.fin_estimado is None:
                cita.gap_antes = "No se puede calcular el intervalo: falta una duración histórica."
            else:
                gap = int((cita.fecha_hora - previous_occupied.fin_estimado).total_seconds() // 60)
                if gap == 5:
                    cita.gap_antes = "Margen obligatorio: 5 min"
                elif gap > 5:
                    cita.gap_antes = f"Separación: {gap} min · mínimo 5 min"
                else:
                    cita.gap_antes = f"Conflicto histórico: {gap} min entre citas"
        previous_occupied = cita
    display_rows = [all_by_id[cita.pk] for cita in day_rows]
    # Keep the warning independent of state and text filters: it describes the
    # actual occupancy risk for this date, not only the currently visible rows.
    unknown_dates = {
        timezone.localtime(cita.fecha_hora).date()
        for cita in all_day_rows
        if cita.estado in {Cita.PROGRAMADA, Cita.ATENDIDA} and cita.duracion_minutos is None
    }

    if view_mode == "dia":
        appointments = display_rows
    else:
        week_days = []
        for offset in range(7):
            day = range_start + timedelta(days=offset)
            day_appointments = [cita for cita in display_rows if timezone.localtime(cita.fecha_hora).date() == day]
            week_days.append({
                "date": day,
                "is_selected": day == selected_date,
                "appointments": day_appointments,
                "has_unknown_duration": day in unknown_dates,
                "programadas": sum(c.estado == Cita.PROGRAMADA for c in day_appointments),
                "atendidas": sum(c.estado == Cita.ATENDIDA for c in day_appointments),
                "canceladas": sum(c.estado == Cita.CANCELADA for c in day_appointments),
            })
        context["week_days"] = week_days
        appointments = []

    context.update({
        "appointments": appointments,
        "has_unknown_duration": selected_date in unknown_dates,
        "week_start": range_start if view_mode == "semana" else None,
        "week_end": range_end - timedelta(days=1) if view_mode == "semana" else None,
        "previous_date": selected_date - timedelta(days=7 if view_mode == "semana" else 1),
        "next_date": selected_date + timedelta(days=7 if view_mode == "semana" else 1),
    })
    return render(request, "agenda/citas_lista.html", context)


@requiere_permiso("agenda.add_cita")
def cita_nueva(request):
    try:
        agenda_date = date.fromisoformat(request.GET.get("fecha", ""))
    except (TypeError, ValueError):
        agenda_date = None
    initial = {"fecha_reserva": agenda_date} if agenda_date else None
    form = CitaForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            appointment = crear_cita(mascota_id=form.cleaned_data["mascota"].pk, fecha_hora=form.cleaned_data["fecha_hora"],
                servicio_ids=[s.pk for s in form.cleaned_data["servicios"]], observaciones=form.cleaned_data["observaciones"],
                contratacion_id=getattr(form.cleaned_data.get("contratacion"), "pk", None), sesion_id=getattr(form.cleaned_data.get("sesion"), "pk", None))
        except ValidationError as exc: form.add_error(None, exc.messages)
        else:
            messages.success(request, "Cita programada.")
            return redirect("agenda:cita_detalle", pk=appointment.pk)
    return render(request, "agenda/cita_form.html", {"form": form, "agenda_date": agenda_date})


@requiere_permiso("agenda.view_cita")
@require_GET
def cita_disponibilidad(request):
    try:
        selected_date = date.fromisoformat(request.GET.get("fecha", ""))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Selecciona una fecha válida."}, status=400)

    raw_service_ids = request.GET.getlist("servicio")
    try:
        service_ids = list(dict.fromkeys(int(value) for value in raw_service_ids))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Selecciona servicios válidos."}, status=400)
    services = list(Servicio.objects.filter(pk__in=service_ids, activo=True))
    if len(services) != len(service_ids):
        return JsonResponse({"error": "Uno o más servicios ya no están disponibles."}, status=400)
    duration = sum(service.duracion_estimada for service in services) if services else None
    result = obtener_disponibilidad_fecha(fecha=selected_date, duracion_minutos=duration)

    selected_time_value = request.GET.get("hora", "").strip()
    result["hora_valida"] = None
    result["mensaje_hora"] = ""
    if selected_time_value:
        try:
            selected_time = datetime.strptime(selected_time_value, "%H:%M").time()
        except ValueError:
            return JsonResponse({"error": "Ingresa la hora en formato de 24 horas HH:MM."}, status=400)
        candidate = timezone.make_aware(
            datetime.combine(selected_date, selected_time),
            timezone.get_current_timezone(),
        )
        if candidate <= timezone.now():
            result["hora_valida"] = False
            result["mensaje_hora"] = "No se pueden reservar citas en fechas u horarios pasados."
        elif duration is None:
            result["hora_valida"] = False
            result["mensaje_hora"] = "Selecciona al menos un servicio para verificar el horario."
        else:
            try:
                validar_disponibilidad_cita(
                    fecha_hora=candidate,
                    duracion_minutos=duration,
                )
            except ValidationError as exc:
                result["hora_valida"] = False
                result["mensaje_hora"] = " ".join(exc.messages)
            else:
                result["hora_valida"] = True
                result["mensaje_hora"] = "El horario no presenta conflictos con las citas registradas."
    return JsonResponse(result)


@requiere_permiso("agenda.view_cita")
def cita_detalle(request, pk):
    appointment = get_object_or_404(Cita.objects.select_related("mascota", "mascota__propietario", "contratacion", "sesion").prefetch_related("detalles__servicio"), pk=pk)
    return render(request, "agenda/cita_detalle.html", {"cita": appointment})


@requiere_permiso("agenda.change_cita")
@require_POST
def cita_cancelar(request, pk):
    try: cancelar_cita(cita_id=pk)
    except ValidationError as exc: messages.error(request, " ".join(exc.messages))
    else: messages.success(request, "Cita cancelada; se aplicó la regla de conservación o pérdida de sesión.")
    return redirect("agenda:cita_detalle", pk=pk)


@requiere_permiso("agenda.view_atencion")
def atenciones_lista(request):
    q = request.GET.get("q", "").strip()
    rows = Atencion.objects.select_related("mascota", "mascota__propietario", "cita", "promocion").prefetch_related("detalles__servicio")
    if q: rows = rows.filter(Q(mascota__nombre__icontains=q) | Q(mascota__propietario__nombre__icontains=q) | Q(detalles__servicio__nombre__icontains=q)).distinct()
    return render(request, "agenda/atenciones_lista.html", {"rows": Paginator(rows, 20).get_page(request.GET.get("page")), "q": q})


@requiere_permiso("agenda.add_atencion")
def atencion_nueva(request, cita_id):
    cita = get_object_or_404(Cita.objects.prefetch_related("detalles__servicio"), pk=cita_id)
    atencion_bloqueada_msg = None
    try:
        validar_atencion_cita(cita)
    except ValidationError as exc:
        atencion_bloqueada_msg = " ".join(exc.messages)
    form = AtencionForm(request.POST or None, cita=cita)
    if request.method == "POST" and not atencion_bloqueada_msg and form.is_valid():
        coverage = {}
        for line in cita.detalles.all():
            key = str(line.servicio_id)
            coverage[key] = form.cleaned_data[f"cobertura_{key}"]
        evaluation = {key: form.cleaned_data[key] for key in ("garrapatas", "pulgas", "alergias", "heridas", "evaluacion_observaciones")}
        try:
            attention = registrar_atencion(
                cita_id=cita.pk,
                cobertura_por_servicio=coverage,
                promocion_id=getattr(form.cleaned_data.get("promocion"), "pk", None),
                importe_total_sesion=form.cleaned_data["importe_total_sesion"],
                observaciones=form.cleaned_data["observaciones"],
                evaluacion={**evaluation, "observaciones": evaluation.pop("evaluacion_observaciones")},
            )
        except ValidationError as exc: form.add_error(None, exc.messages)
        else:
            messages.success(request, "Atención registrada.")
            return redirect("agenda:atencion_detalle", pk=attention.pk)
    return render(
        request,
        "agenda/atencion_form.html",
        {"form": form, "cita": cita, "atencion_bloqueada_msg": atencion_bloqueada_msg},
    )


@requiere_permiso("agenda.view_atencion")
def atencion_detalle(request, pk):
    attention = get_object_or_404(Atencion.objects.select_related("mascota", "mascota__propietario", "cita", "promocion", "sesion", "evaluacion_ingreso").prefetch_related("detalles__servicio"), pk=pk)
    account = getattr(attention, "cuenta_por_cobrar", None)
    has_legacy_line_amounts = attention.detalles.filter(importe_final__gt=0).exists()
    return render(request, "agenda/atencion_detalle.html", {
        "atencion": attention,
        "cuenta": account,
        "has_legacy_line_amounts": has_legacy_line_amounts,
    })
