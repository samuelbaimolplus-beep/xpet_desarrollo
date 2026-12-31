from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone

from servicios.contrataciones import perder_sesion, utilizar_sesion
from servicios.models import Contratacion, Promocion, Servicio, Sesion
from propietarios.models import Mascota
from .models import Atencion, Cita, DetalleAtencion, DetalleCita, EvaluacionIngreso


MARGEN_ENTRE_CITAS_MINUTOS = 5
_AGENDA_LOCK_NAMESPACE = 0x58504554
_AGENDA_LOCK_RESOURCE = 0x4147454E


def validar_importe_total_sesion(*, tiene_servicios_cobrables, importe_total_sesion):
    """Validate one agreed charge for the whole attention session."""
    if importe_total_sesion is None:
        if tiene_servicios_cobrables:
            raise ValidationError({
                "importe_total_sesion": "Registra el importe total acordado para la sesión de atención."
            })
        return Decimal("0.00")
    try:
        amount = Decimal(str(importe_total_sesion))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({"importe_total_sesion": "Ingresa un importe total válido para la sesión."})
    if not amount.is_finite() or amount < 0:
        raise ValidationError({"importe_total_sesion": "El importe total de la sesión debe ser un monto válido no negativo."})
    if not tiene_servicios_cobrables and amount > 0:
        raise ValidationError({
            "importe_total_sesion": "Los servicios cubiertos por el paquete no generan un cobro adicional."
        })
    return amount


def bloquear_reservas_agenda():
    """Serialize reservation writes, including when no conflicting row exists yet."""
    if connection.vendor != "postgresql":
        raise RuntimeError("La reserva de citas requiere PostgreSQL para proteger la concurrencia.")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s, %s)",
            [_AGENDA_LOCK_NAMESPACE, _AGENDA_LOCK_RESOURCE],
        )


def _intervalo_se_solapa_con_margen(inicio, fin, inicio_existente, fin_existente):
    margen = timedelta(minutes=MARGEN_ENTRE_CITAS_MINUTOS)
    return inicio < fin_existente + margen and fin + margen > inicio_existente


def obtener_disponibilidad_fecha(*, fecha, duracion_minutos=None, ahora=None):
    """Return occupied appointments and safe gaps between them for a local date."""
    zona = timezone.get_current_timezone()
    inicio_dia = timezone.make_aware(datetime.combine(fecha, time.min), zona)
    fin_dia = timezone.make_aware(datetime.combine(fecha + timedelta(days=1), time.min), zona)
    now = ahora or timezone.now()
    today = timezone.localtime(now).date()
    margen = timedelta(minutes=MARGEN_ENTRE_CITAS_MINUTOS)

    day_appointments = list(
        Cita.objects.filter(fecha_hora__gte=inicio_dia, fecha_hora__lt=fin_dia)
        .select_related("mascota", "mascota__propietario")
        .prefetch_related("detalles")
        .order_by("fecha_hora", "id")
    )
    active_before_end = list(
        Cita.objects.filter(
            estado__in=(Cita.PROGRAMADA, Cita.ATENDIDA),
            fecha_hora__lt=fin_dia,
        )
        .select_related("mascota", "mascota__propietario")
        .prefetch_related("detalles")
        .order_by("fecha_hora", "id")
    )

    occupied = []
    unknown_duration = False
    for cita in active_before_end:
        duration = cita.duracion_total_minutos
        start = cita.fecha_hora
        if duration is None:
            if timezone.localtime(start).date() == fecha:
                unknown_duration = True
                occupied.append((cita, None, None))
            continue
        end = start + timedelta(minutes=duration)
        if timezone.localtime(start).date() == fecha or end + margen > inicio_dia:
            occupied.append((cita, duration, end))

    occupied.sort(key=lambda item: (item[0].fecha_hora, item[0].pk))
    appointment_records = []
    for cita in day_appointments:
        duration = cita.duracion_total_minutos
        end = cita.fecha_hora + timedelta(minutes=duration) if duration is not None else None
        appointment_records.append((cita.fecha_hora, {
            "id": cita.pk,
            "estado": cita.estado,
            "ocupa_horario": cita.estado in {Cita.PROGRAMADA, Cita.ATENDIDA},
            "inicio": timezone.localtime(cita.fecha_hora).strftime("%d/%m %H:%M"),
            "fin": timezone.localtime(end).strftime("%d/%m %H:%M") if end else None,
            "duracion_minutos": duration,
            "mascota": cita.mascota.nombre,
            "propietario": cita.mascota.propietario.nombre,
        }))
    for cita, duration, end in occupied:
        if timezone.localtime(cita.fecha_hora).date() == fecha:
            continue
        appointment_records.append((cita.fecha_hora, {
            "id": cita.pk,
            "estado": cita.estado,
            "ocupa_horario": True,
            "inicio": timezone.localtime(cita.fecha_hora).strftime("%d/%m %H:%M"),
            "fin": timezone.localtime(end).strftime("%d/%m %H:%M") if end else None,
            "duracion_minutos": duration,
            "mascota": cita.mascota.nombre,
            "propietario": cita.mascota.propietario.nombre,
        }))
    appointments = [
        appointment for _, appointment in sorted(appointment_records, key=lambda record: (record[0], record[1]["id"]))
    ]

    gaps = []
    if not unknown_duration and fecha >= today:
        for previous, following in zip(occupied, occupied[1:]):
            previous_end = previous[2]
            next_start = following[0].fecha_hora
            if previous_end is None:
                continue
            gap_start = previous_end + margen
            gap_end = next_start - margen
            if fecha == today:
                gap_start = max(gap_start, now)
            if gap_end <= gap_start:
                continue

            minute_start = gap_start.replace(second=0, microsecond=0)
            if minute_start < gap_start:
                minute_start += timedelta(minutes=1)
            minute_end = gap_end.replace(second=0, microsecond=0)
            available_minutes = max(0, int((gap_end - gap_start).total_seconds() // 60))
            can_fit = (
                duracion_minutos is not None
                and duracion_minutos > 0
                and minute_start + timedelta(minutes=duracion_minutos) <= gap_end
                and minute_start <= minute_end
            )
            gaps.append({
                "inicio": timezone.localtime(gap_start).strftime("%H:%M"),
                "fin": timezone.localtime(gap_end).strftime("%H:%M"),
                "duracion_minutos": available_minutes,
                "admite_cita": can_fit,
                "inicio_sugerido": timezone.localtime(minute_start).strftime("%H:%M") if can_fit else None,
                "ultimo_inicio": (
                    timezone.localtime(gap_end - timedelta(minutes=duracion_minutos)).strftime("%H:%M")
                    if can_fit else None
                ),
            })

    return {
        "citas": appointments,
        "intervalos_libres": gaps,
        "duracion_desconocida": unknown_duration,
        "duracion_requerida": duracion_minutos,
        "fecha_pasada": fecha < today,
    }


def validar_disponibilidad_cita(*, fecha_hora, duracion_minutos, cita_id=None, ahora=None):
    """Validate a complete service interval plus the required five-minute gap."""
    if timezone.is_naive(fecha_hora):
        fecha_hora = timezone.make_aware(fecha_hora, timezone.get_current_timezone())
    if duracion_minutos <= 0:
        raise ValidationError("La duración de la cita debe ser mayor que cero.")

    now = ahora or timezone.now()
    if fecha_hora <= now:
        raise ValidationError("No se pueden reservar citas en fechas u horarios pasados.")

    requested_end = fecha_hora + timedelta(minutes=duracion_minutos)
    margin = timedelta(minutes=MARGEN_ENTRE_CITAS_MINUTOS)
    occupied = Cita.objects.filter(
        estado__in=(Cita.PROGRAMADA, Cita.ATENDIDA),
        fecha_hora__lt=requested_end + margin,
    ).select_related("mascota", "mascota__propietario").prefetch_related("detalles")
    if cita_id is not None:
        occupied = occupied.exclude(pk=cita_id)

    requested_days = {
        timezone.localtime(fecha_hora).date(),
        timezone.localtime(requested_end).date(),
    }
    for existing in occupied:
        existing_duration = existing.duracion_total_minutos
        if existing_duration is None:
            if timezone.localtime(existing.fecha_hora).date() in requested_days:
                raise ValidationError(
                    "No se puede reservar en esta fecha porque hay una cita con duración histórica desconocida. "
                    "Revisa esa cita antes de reservar."
                )
            continue

        existing_end = existing.fecha_hora + timedelta(minutes=existing_duration)
        if _intervalo_se_solapa_con_margen(
            fecha_hora,
            requested_end,
            existing.fecha_hora,
            existing_end,
        ):
            occupied_at = timezone.localtime(existing.fecha_hora)
            end_at = timezone.localtime(existing_end)
            pet = existing.mascota.nombre
            owner = existing.mascota.propietario.nombre
            raise ValidationError(
                f"El horario se cruza con la cita #{existing.pk} de {pet} "
                f"(propietario: {owner}), {occupied_at:%H:%M}–{end_at:%H:%M}. "
                f"Debe haber al menos {MARGEN_ENTRE_CITAS_MINUTOS} minutos entre citas."
            )
    return fecha_hora


@transaction.atomic
def crear_cita(*, mascota_id, fecha_hora, servicio_ids, observaciones="", contratacion_id=None, sesion_id=None):
    bloquear_reservas_agenda()
    if timezone.is_naive(fecha_hora):
        fecha_hora = timezone.make_aware(fecha_hora, timezone.get_current_timezone())
    mascota = Mascota.objects.select_for_update().filter(pk=mascota_id, activo=True).first()
    if not mascota:
        raise ValidationError({"mascota": "Selecciona una mascota activa."})
    ids = list(dict.fromkeys(int(value) for value in servicio_ids))
    services = list(Servicio.objects.filter(pk__in=ids, activo=True))
    if not services or len(services) != len(ids):
        raise ValidationError({"servicios": "Selecciona al menos un servicio activo."})
    contract = None
    session = None
    if bool(contratacion_id) != bool(sesion_id):
        raise ValidationError("Selecciona juntos la contratación y la sesión, o deja ambos vacíos.")
    if sesion_id:
        session = Sesion.objects.select_for_update().select_related("contratacion").filter(pk=sesion_id).first()
        contract = Contratacion.objects.select_for_update().filter(pk=contratacion_id).first()
        if not session or not contract or session.contratacion_id != contract.pk:
            raise ValidationError("La sesión no pertenece a esa contratación.")
        if contract.mascota_id != mascota.pk or contract.estado != Contratacion.VIGENTE:
            raise ValidationError("La contratación debe estar vigente y pertenecer a la mascota seleccionada.")
        if not session.puede_utilizarse_en(timezone.localtime(fecha_hora).date()):
            raise ValidationError("La sesión ya no está disponible o la fecha de cita no respeta su intervalo.")
        if Cita.objects.filter(sesion=session, estado=Cita.PROGRAMADA).exists():
            raise ValidationError({"sesion": "La sesión ya está reservada en otra cita programada."})
        allowed = set(contract.paquete.servicios.values_list("id", flat=True))
        if not allowed.intersection(ids):
            raise ValidationError("La cita debe incluir un servicio del paquete contratado.")
    duration = sum(service.duracion_estimada for service in services)
    fecha_hora = validar_disponibilidad_cita(fecha_hora=fecha_hora, duracion_minutos=duration)
    appointment = Cita.objects.create(mascota=mascota, fecha_hora=fecha_hora, observaciones=observaciones,
                                      contratacion=contract, sesion=session)
    DetalleCita.objects.bulk_create([
        DetalleCita(
            cita=appointment,
            servicio=service,
            precio_referencial=service.precio,
            duracion_estimada_minutos=service.duracion_estimada,
        )
        for service in services
    ])
    return appointment


@transaction.atomic
def cancelar_cita(*, cita_id, ahora=None):
    appointment = Cita.objects.select_for_update(of=("self",)).select_related("sesion").get(pk=cita_id)
    if appointment.estado != Cita.PROGRAMADA:
        raise ValidationError("Solo se pueden cancelar citas programadas.")
    now = ahora or timezone.now()
    if appointment.sesion_id and now >= appointment.fecha_hora:
        perder_sesion(sesion_id=appointment.sesion_id, fecha_perdida=now.date())
    appointment.estado = Cita.CANCELADA
    appointment.save(update_fields=["estado"])
    return appointment


def validar_atencion_cita(appointment, *, ahora=None):
    """Ensure an appointment is scheduled, unattended, and has reached its start time."""
    if appointment.estado != Cita.PROGRAMADA:
        if appointment.estado == Cita.CANCELADA:
            raise ValidationError("Una cita cancelada no puede marcarse como atendida.")
        raise ValidationError("La cita debe estar programada para registrar su atención.")
    if hasattr(appointment, "atencion"):
        raise ValidationError("La cita ya tiene una atención registrada.")
    now = ahora or timezone.now()
    scheduled_at = (
        timezone.make_aware(appointment.fecha_hora, timezone.get_current_timezone())
        if timezone.is_naive(appointment.fecha_hora)
        else appointment.fecha_hora
    )
    if scheduled_at > now:
        scheduled_local = timezone.localtime(scheduled_at)
        raise ValidationError(
            f"No se puede registrar la atención de una cita futura. "
            f"Estará habilitada desde el {scheduled_local:%d/%m/%Y} a las {scheduled_local:%H:%M}."
        )


@transaction.atomic
def registrar_atencion(*, cita_id, cobertura_por_servicio, promocion_id=None, importe_total_sesion=None,
                       observaciones="", evaluacion=None, fecha=None):
    appointment = Cita.objects.select_for_update(of=("self",)).select_related("mascota", "contratacion", "sesion").get(pk=cita_id)
    attention_time = fecha or timezone.now()
    validar_atencion_cita(appointment, ahora=attention_time)
    lines = list(appointment.detalles.select_related("servicio"))
    if not lines:
        raise ValidationError("La cita debe incluir servicios.")
    coverage = cobertura_por_servicio or {}
    promo = None
    if promocion_id:
        promo = Promocion.objects.select_for_update().filter(pk=promocion_id, activo=True).first()
        today = (fecha or timezone.now()).date()
        if not promo or not (promo.fecha_inicio <= today <= promo.fecha_fin):
            raise ValidationError({"promocion": "La promoción debe estar activa y vigente en la fecha de atención."})
    package_services = set(appointment.contratacion.paquete.servicios.values_list("id", flat=True)) if appointment.contratacion_id else set()
    normalized = []
    uses_package = False
    for line in lines:
        kind = coverage.get(str(line.servicio_id), coverage.get(line.servicio_id, "INDIVIDUAL"))
        if kind not in {DetalleAtencion.PAQUETE, DetalleAtencion.INDIVIDUAL, DetalleAtencion.PROMOCION}:
            raise ValidationError("Selecciona una cobertura válida para cada servicio.")
        if kind == DetalleAtencion.PAQUETE:
            if not appointment.sesion_id or line.servicio_id not in package_services:
                raise ValidationError({"cobertura": "Solo un servicio incluido en el paquete de la sesión puede cubrirse así."})
            uses_package = True
        elif kind == DetalleAtencion.PROMOCION:
            if not promo or not promo.servicios.filter(pk=line.servicio_id).exists():
                raise ValidationError({"promocion": "La promoción seleccionada no incluye todos los servicios marcados como promocionales."})
        normalized.append((line.servicio, kind, line.precio_referencial))
    if promo and not any(kind == DetalleAtencion.PROMOCION for _, kind, _ in normalized):
        raise ValidationError({"promocion": "La promoción requiere al menos un servicio promocional."})
    has_chargeable_services = any(kind != DetalleAtencion.PAQUETE for _, kind, _ in normalized)
    session_total = validar_importe_total_sesion(
        tiene_servicios_cobrables=has_chargeable_services,
        importe_total_sesion=importe_total_sesion,
    )
    attention = Atencion.objects.create(cita=appointment, mascota=appointment.mascota, fecha=fecha or timezone.now(),
                                        observaciones=observaciones, promocion=promo)
    if uses_package:
        consumed = utilizar_sesion(sesion_id=appointment.sesion_id, fecha_utilizacion=attention.fecha.date())
        attention.sesion = consumed
        attention.save(update_fields=["sesion"])
    DetalleAtencion.objects.bulk_create([
        DetalleAtencion(
            atencion=attention,
            servicio=service,
            cobertura=kind,
            precio_lista=listed,
            importe_final=Decimal("0.00"),
        )
        for service, kind, listed in normalized
    ])
    evaluation = evaluacion or {}
    EvaluacionIngreso.objects.create(atencion=attention, garrapatas=bool(evaluation.get("garrapatas")),
        pulgas=bool(evaluation.get("pulgas")), alergias=bool(evaluation.get("alergias")),
        heridas=bool(evaluation.get("heridas")), observaciones=evaluation.get("observaciones", ""))
    if session_total > 0:
        from finanzas.models import CuentaPorCobrar
        CuentaPorCobrar.objects.create(
            atencion=attention,
            importe_total=session_total,
            importe_pagado=Decimal("0.00"),
            saldo_pendiente=session_total,
            estado=CuentaPorCobrar.PENDIENTE,
        )
    appointment.estado = Cita.ATENDIDA
    appointment.save(update_fields=["estado"])
    return attention
