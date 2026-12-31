from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import render
from django.utils import timezone

from agenda.models import Atencion, Cita
from finanzas.models import CuentaPorCobrar, Pago, SesionCaja
from propietarios.models import Mascota, Propietario


@login_required
def dashboard(request):
    today = timezone.localdate()
    current_timezone = timezone.get_current_timezone()
    today_start = timezone.make_aware(datetime.combine(today, time.min), current_timezone)
    tomorrow_start = timezone.make_aware(
        datetime.combine(today + timedelta(days=1), time.min), current_timezone
    )

    puede_ver_operacion = (
        request.user.has_perm("agenda.view_cita")
        or request.user.has_perm("propietarios.view_propietario")
    )
    puede_ver_finanzas = (
        request.user.has_perm("finanzas.view_sesioncaja")
        or request.user.has_perm("finanzas.view_cuentaporcobrar")
        or request.user.has_perm("finanzas.view_pago")
    )

    context = {
        "puede_ver_operacion": puede_ver_operacion,
        "puede_ver_finanzas": puede_ver_finanzas,
    }

    if puede_ver_operacion:
        citas_programadas_hoy = Cita.objects.filter(
            estado=Cita.PROGRAMADA,
            fecha_hora__gte=today_start,
            fecha_hora__lt=tomorrow_start,
        ).count()
        atenciones_hoy = Atencion.objects.filter(
            fecha__gte=today_start,
            fecha__lt=tomorrow_start,
        ).count()
        proximas_citas = (
            Cita.objects.filter(estado=Cita.PROGRAMADA, fecha_hora__gte=timezone.now())
            .select_related("mascota", "mascota__propietario", "atencion")
            .prefetch_related("detalles__servicio")
            .order_by("fecha_hora", "pk")[:5]
        )
        context.update(
            {
                "propietarios_activos": Propietario.objects.filter(activo=True).count(),
                "mascotas_activas": Mascota.objects.filter(activo=True).count(),
                "citas_programadas_hoy": citas_programadas_hoy,
                "atenciones_hoy": atenciones_hoy,
                "proximas_citas": proximas_citas,
            }
        )
    elif puede_ver_finanzas:
        cuentas_pendientes = CuentaPorCobrar.objects.filter(saldo_pendiente__gt=Decimal("0"))
        saldo_pendiente_total = cuentas_pendientes.aggregate(total=Sum("saldo_pendiente"))["total"] or Decimal("0")
        pagos_hoy = Pago.objects.filter(fecha_pago__gte=today_start, fecha_pago__lt=tomorrow_start)
        pagos_hoy_total = pagos_hoy.aggregate(total=Sum("importe"))["total"] or Decimal("0")
        sesiones_abiertas = SesionCaja.objects.filter(estado=SesionCaja.ABIERTA).count()
        context.update(
            {
                "cuentas_pendientes_count": cuentas_pendientes.count(),
                "saldo_pendiente_total": saldo_pendiente_total,
                "pagos_hoy_count": pagos_hoy.count(),
                "pagos_hoy_total": pagos_hoy_total,
                "sesiones_abiertas": sesiones_abiertas,
            }
        )

    return render(request, "core/dashboard.html", context)
