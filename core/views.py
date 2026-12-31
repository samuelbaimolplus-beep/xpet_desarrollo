from datetime import datetime, time, timedelta

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils import timezone

from agenda.models import Atencion, Cita
from propietarios.models import Mascota, Propietario


@login_required
def dashboard(request):
    today = timezone.localdate()
    current_timezone = timezone.get_current_timezone()
    today_start = timezone.make_aware(datetime.combine(today, time.min), current_timezone)
    tomorrow_start = timezone.make_aware(
        datetime.combine(today + timedelta(days=1), time.min), current_timezone
    )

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

    return render(
        request,
        "core/dashboard.html",
        {
            "propietarios_activos": Propietario.objects.filter(activo=True).count(),
            "mascotas_activas": Mascota.objects.filter(activo=True).count(),
            "citas_programadas_hoy": citas_programadas_hoy,
            "atenciones_hoy": atenciones_hoy,
            "proximas_citas": proximas_citas,
        },
    )
