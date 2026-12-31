from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from agenda.models import Atencion, Cita, DetalleCita
from core.roles import ROL_OPERADOR, asignar_rol
from propietarios.models import Mascota, Propietario
from servicios.models import Servicio


class DashboardTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="dashboard-user", password="test-pass")
        asignar_rol(self.user, ROL_OPERADOR)
        self.client.force_login(self.user)
        self.owner = Propietario.objects.create(nombre="Ana Pérez", dni="DASH-001", telefono="70000000")
        self.pet = Mascota.objects.create(propietario=self.owner, nombre="Luna")
        self.service = Servicio.objects.create(
            nombre="Baño", precio="80.00", duracion_estimada=45
        )

    def local_datetime(self, day, hour=12):
        value = datetime.combine(day, time(hour=hour))
        return timezone.make_aware(value, timezone.get_current_timezone())

    def create_appointment(self, when, *, state=Cita.PROGRAMADA, with_service=True):
        appointment = Cita.objects.create(mascota=self.pet, fecha_hora=when, estado=state)
        if with_service:
            DetalleCita.objects.create(
                cita=appointment,
                servicio=self.service,
                precio_referencial=self.service.precio,
            )
        return appointment

    def test_daily_counts_use_local_day_and_exclude_non_programmed_appointments(self):
        today = timezone.localdate()
        self.create_appointment(self.local_datetime(today, 8))
        self.create_appointment(self.local_datetime(today, 9), state=Cita.CANCELADA)
        self.create_appointment(self.local_datetime(today, 10), state=Cita.ATENDIDA)
        self.create_appointment(self.local_datetime(today - timedelta(days=1), 12))
        self.create_appointment(self.local_datetime(today + timedelta(days=1), 12))

        attended_today = self.create_appointment(
            self.local_datetime(today, 11), state=Cita.ATENDIDA, with_service=False
        )
        Atencion.objects.create(cita=attended_today, mascota=self.pet, fecha=self.local_datetime(today, 11))
        yesterday = self.create_appointment(self.local_datetime(today - timedelta(days=1), 13), with_service=False)
        Atencion.objects.create(cita=yesterday, mascota=self.pet, fecha=self.local_datetime(today - timedelta(days=1), 13))

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["citas_programadas_hoy"], 1)
        self.assertEqual(response.context["atenciones_hoy"], 1)

    def test_upcoming_appointments_are_next_five_chronologically_with_services(self):
        start = timezone.now() + timedelta(minutes=10)
        expected = [
            self.create_appointment(start + timedelta(hours=offset))
            for offset in range(6)
        ]
        self.create_appointment(start + timedelta(minutes=5), state=Cita.CANCELADA)
        self.create_appointment(start + timedelta(minutes=1), state=Cita.ATENDIDA)
        self.create_appointment(timezone.now() - timedelta(minutes=5))

        response = self.client.get(reverse("dashboard"))
        upcoming = list(response.context["proximas_citas"])

        self.assertEqual([item.pk for item in upcoming], [item.pk for item in expected[:5]])
        self.assertEqual(len(upcoming), 5)
        self.assertContains(response, "Baño")
        self.assertContains(response, "Ana Pérez")
        self.assertContains(response, "Luna")
        self.assertContains(response, reverse("agenda:cita_detalle", args=[expected[0].pk]))
        self.assertNotContains(response, reverse("agenda:atencion_nueva", args=[expected[0].pk]))

    def test_no_attention_action_when_appointment_already_has_attention(self):
        appointment = self.create_appointment(timezone.now() + timedelta(minutes=30))
        Atencion.objects.create(cita=appointment, mascota=self.pet, fecha=timezone.now())

        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, reverse("agenda:cita_detalle", args=[appointment.pk]))
        self.assertNotContains(response, reverse("agenda:atencion_nueva", args=[appointment.pk]))

    def test_empty_dashboard_shows_zero_counts_and_create_appointment_link(self):
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["citas_programadas_hoy"], 0)
        self.assertEqual(response.context["atenciones_hoy"], 0)
        self.assertContains(response, "No hay próximas citas programadas")
        self.assertContains(response, reverse("agenda:cita_nueva"))

    def test_service_details_are_prefetched_for_upcoming_appointments(self):
        start = timezone.now() + timedelta(minutes=10)
        for offset in range(5):
            self.create_appointment(start + timedelta(minutes=offset))

        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(reverse("dashboard"))
            response.content

        detail_queries = [query for query in captured if "agenda_detallecita" in query["sql"]]
        self.assertEqual(len(detail_queries), 1)
        self.assertContains(response, "Ver cita")
        self.assertNotContains(response, "Registrar atención")
