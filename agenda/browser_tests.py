"""Opt-in Chromium layout checks for the agenda calendar.

Run with ``python manage.py test agenda.browser_tests`` after installing
``requirements-dev.txt`` and Chromium through Playwright.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import tag
from django.utils import timezone
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from playwright.sync_api import sync_playwright

from core.roles import ROL_OPERADOR, asignar_rol
from propietarios.models import Mascota, Propietario
from servicios.models import Servicio
from .models import Cita, DetalleCita
from .operaciones import crear_cita


@tag("browser")
class AgendaCalendarBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="agenda-browser", password="test-only-password")
        asignar_rol(self.user, ROL_OPERADOR)
        owner = Propietario.objects.create(nombre="Dueña de prueba", dni="browser-agenda-1", telefono="70000001")
        pet = Mascota.objects.create(propietario=owner, nombre="Luna")
        service = Servicio.objects.create(nombre="Baño de prueba", precio=Decimal("80.00"), duracion_estimada=45)
        self.when = (timezone.now() + timedelta(hours=2)).replace(second=0, microsecond=0)
        crear_cita(mascota_id=pet.pk, fecha_hora=self.when, servicio_ids=[service.pk])

    def test_agenda_no_desborda_en_escritorio_tablet_ni_telefono(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("agenda-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")

            failures = []
            screenshots = Path("/tmp/xpet-agenda-visual")
            screenshots.mkdir(parents=True, exist_ok=True)
            selected_day = timezone.localdate(self.when)
            selected_date = selected_day.isoformat()
            for name, width, height in (("desktop", 1440, 1000), ("tablet", 768, 1024), ("phone", 390, 844)):
                page.set_viewport_size({"width": width, "height": height})
                response = page.goto(
                    f"{self.live_server_url}/agenda/citas/?vista=dia&fecha={selected_date}",
                    wait_until="domcontentloaded",
                )
                overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
                page.screenshot(path=str(screenshots / f"agenda-{name}.png"), full_page=True)
                if not response or response.status != 200 or overflow:
                    failures.append(f"{name}: status={response.status if response else 0}, overflow={overflow}")
                page.goto(
                    f"{self.live_server_url}/agenda/citas/nueva/?fecha={selected_date}",
                    wait_until="domcontentloaded",
                )
                prefilled_date = page.locator("input[name=fecha_reserva]").input_value()
                if prefilled_date != selected_day.strftime("%d/%m/%Y"):
                    failures.append(f"{name}: date prefill={prefilled_date!r}")
                if page.locator("input[name=fecha_reserva]").get_attribute("type") != "text":
                    failures.append(f"{name}: date field uses locale-dependent browser input")
                if page.locator("input[name=hora_reserva]").get_attribute("type") != "text":
                    failures.append(f"{name}: time field uses locale-dependent browser input")
                page.screenshot(path=str(screenshots / f"agenda-new-{name}.png"), full_page=True)

            browser.close()
            self.assertFalse(failures, "\n".join(failures))

    def test_disponibilidad_permite_elegir_hueco_en_escritorio_tablet_y_telefono(self):
        crear_cita(
            mascota_id=Mascota.objects.get(nombre="Luna").pk,
            fecha_hora=self.when + timedelta(hours=2),
            servicio_ids=[Servicio.objects.get(nombre="Baño de prueba").pk],
        )
        selected_day = timezone.localdate(self.when)
        selected_date = selected_day.isoformat()
        failures = []

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("agenda-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")
            page.goto(
                f"{self.live_server_url}/agenda/citas/nueva/?fecha={selected_date}",
                wait_until="domcontentloaded",
            )
            page.locator('input[name="servicios"]').check()
            available_button = page.locator("#availability-gaps [data-hora-sugerida]").first
            available_button.wait_for(state="visible")
            suggested_time = available_button.get_attribute("data-hora-sugerida")
            available_button.click()
            page.locator("#availability-hour-result").wait_for(state="visible")
            if page.locator('input[name="hora_reserva"]').input_value() != suggested_time:
                failures.append("La selección del hueco no completó la hora sugerida.")
            if "no presenta conflictos" not in page.locator("#availability-hour-result").inner_text():
                failures.append("La hora sugerida no muestra la validación inmediata.")

            screenshots = Path("/tmp/xpet-cita-disponibilidad")
            screenshots.mkdir(parents=True, exist_ok=True)
            for name, width, height in (("desktop", 1440, 1000), ("tablet", 768, 1024), ("phone", 390, 844)):
                page.set_viewport_size({"width": width, "height": height})
                overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
                controls_overflow = page.evaluate(
                    """() => [...document.querySelectorAll(
                      '#availability-panel, #id_fecha_reserva, #id_hora_reserva, #availability-gaps button'
                    )].some((element) => {
                      const rect = element.getBoundingClientRect();
                      return rect.width > window.innerWidth || rect.left < 0 || rect.right > window.innerWidth;
                    })"""
                )
                page.screenshot(path=str(screenshots / f"disponibilidad-{name}.png"), full_page=True)
                if overflow or controls_overflow:
                    failures.append(f"{name}: overflow={overflow}, controles={controls_overflow}")

            browser.close()
        self.assertFalse(failures, "\n".join(failures))

    def test_formulario_bloquea_guardado_en_fecha_pasada_y_horario_conflictivo(self):
        selected_day = timezone.localdate(self.when)
        selected_date = selected_day.isoformat()
        yesterday = timezone.localdate() - timedelta(days=1)
        past_today = timezone.localtime(timezone.now() - timedelta(minutes=15))
        conflict_time = timezone.localtime(self.when + timedelta(minutes=10)).strftime("%H:%M")
        margin_violation_time = timezone.localtime(self.when + timedelta(minutes=49)).strftime("%H:%M")
        valid_time = timezone.localtime(self.when + timedelta(minutes=50)).strftime("%H:%M")

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("agenda-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")

            for width, height in ((1440, 1000), (768, 1024), (390, 844)):
                page.set_viewport_size({"width": width, "height": height})

                # Past date blocks submit button immediately
                page.goto(
                    f"{self.live_server_url}/agenda/citas/nueva/?fecha={yesterday.isoformat()}",
                    wait_until="domcontentloaded",
                )
                page.locator("#availability-message.alert-danger").wait_for(state="visible")
                self.assertTrue(page.locator("[data-submit-cita]").is_disabled())

                # Past time on today blocks submit button
                page.goto(
                    f"{self.live_server_url}/agenda/citas/nueva/?fecha={past_today.date().isoformat()}",
                    wait_until="domcontentloaded",
                )
                page.locator('input[name="servicios"]').check()
                page.locator('input[name="hora_reserva"]').fill(past_today.strftime("%H:%M"))
                page.locator('input[name="hora_reserva"]').dispatch_event("change")
                page.locator("#availability-hour-result.alert-danger").wait_for(state="visible")
                self.assertTrue(page.locator("[data-submit-cita]").is_disabled())

                # Conflicting time and 4-minute margin violation block submit button
                page.goto(
                    f"{self.live_server_url}/agenda/citas/nueva/?fecha={selected_date}",
                    wait_until="domcontentloaded",
                )
                page.locator('select[name="mascota"]').select_option(index=1)
                page.locator('input[name="servicios"]').check()
                page.locator('input[name="hora_reserva"]').fill(conflict_time)
                page.locator('input[name="hora_reserva"]').dispatch_event("change")
                page.locator("#availability-hour-result.alert-danger").wait_for(state="visible")
                self.assertTrue(page.locator("[data-submit-cita]").is_disabled())

                page.locator('input[name="hora_reserva"]').fill(margin_violation_time)
                page.locator('input[name="hora_reserva"]').dispatch_event("change")
                page.locator("#availability-hour-result.alert-danger").wait_for(state="visible")
                self.assertTrue(page.locator("[data-submit-cita]").is_disabled())

                # Valid non-conflicting time re-enables submit button
                page.locator('input[name="hora_reserva"]').fill(valid_time)
                page.locator('input[name="hora_reserva"]').dispatch_event("change")
                page.locator("#availability-hour-result.alert-success").wait_for(state="visible")
                self.assertFalse(page.locator("[data-submit-cita]").is_disabled())

            browser.close()

    def test_escenarios_controlados_1458_deshabilitan_y_habilitan_guardar_en_tres_dispositivos(self):
        zona = timezone.get_current_timezone()
        controlled_now = timezone.make_aware(datetime(2026, 12, 30, 14, 58, 0), zona)
        pet = Mascota.objects.get(nombre="Luna")
        short_service = Servicio.objects.get(nombre="Baño de prueba")
        long_service = Servicio.objects.create(
            nombre="Baño largo", precio=Decimal("120.00"), duracion_estimada=200
        )
        attended = Cita.objects.create(
            mascota=pet,
            fecha_hora=timezone.make_aware(datetime(2026, 12, 30, 14, 0, 0), zona),
            estado=Cita.ATENDIDA,
        )
        DetalleCita.objects.create(
            cita=attended,
            servicio=long_service,
            precio_referencial=long_service.precio,
            duracion_estimada_minutos=200,
        )

        # Distinct valid slots per viewport so each device submits and creates a real appointment
        viewports = (
            ("desktop", 1440, 1000, "17:25"),
            ("tablet", 768, 1024, "18:20"),
            ("mobile", 390, 844, "19:15"),
        )

        before_count = Cita.objects.count()
        with patch("django.utils.timezone.now", return_value=controlled_now), sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("agenda-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")

            for name, width, height, valid_time in viewports:
                page.set_viewport_size({"width": width, "height": height})
                page.goto(
                    f"{self.live_server_url}/agenda/citas/nueva/?fecha=2026-12-30",
                    wait_until="domcontentloaded",
                )
                page.locator('select[name="mascota"]').select_option(str(pet.pk))
                page.locator(f'input[name="servicios"][value="{short_service.pk}"]').check()
                submit = page.locator("[data-submit-cita]")
                feedback = page.locator("#submit-availability-feedback")

                # A. Conflict with attended appointment 14:00-17:20
                page.locator('input[name="hora_reserva"]').fill("16:00")
                page.locator('input[name="hora_reserva"]').dispatch_event("change")
                page.locator("#availability-hour-result.alert-danger").wait_for(state="visible")
                self.assertTrue(submit.is_disabled(), f"{name}: botón debe estar disabled en conflicto")
                self.assertIsNotNone(submit.get_attribute("disabled"))
                self.assertTrue(feedback.is_visible())

                # B. Past time 14:00 when controlled time is 14:58
                page.locator('input[name="hora_reserva"]').fill("14:00")
                page.locator('input[name="hora_reserva"]').dispatch_event("change")
                page.locator("#availability-hour-result.alert-danger").wait_for(state="visible")
                self.assertTrue(submit.is_disabled(), f"{name}: botón debe estar disabled en horario pasado")
                self.assertIsNotNone(submit.get_attribute("disabled"))
                self.assertIn("pasados", feedback.inner_text())

                # C. Insufficient 5-minute margin (17:24 after 17:20)
                page.locator('input[name="hora_reserva"]').fill("17:24")
                page.locator('input[name="hora_reserva"]').dispatch_event("change")
                page.locator("#availability-hour-result.alert-danger").wait_for(state="visible")
                self.assertTrue(submit.is_disabled(), f"{name}: botón debe estar disabled con margen < 5 min")
                self.assertIsNotNone(submit.get_attribute("disabled"))
                self.assertIn("5 minutos", feedback.inner_text())

                # D. Valid time re-enables button and saves appointment
                page.locator('input[name="hora_reserva"]').fill(valid_time)
                page.locator('input[name="hora_reserva"]').dispatch_event("change")
                page.locator("#availability-hour-result.alert-success").wait_for(state="visible")
                self.assertFalse(submit.is_disabled(), f"{name}: botón debe habilitarse en horario válido")
                self.assertIsNone(submit.get_attribute("disabled"))
                self.assertFalse(feedback.is_visible())

                submit.click()
                page.wait_for_url(re.compile(r"/agenda/citas/\d+/$"), wait_until="domcontentloaded")
                page.locator(".alert-success").wait_for(state="visible")

            browser.close()

        self.assertEqual(Cita.objects.count(), before_count + len(viewports))

    def test_interfaz_no_permite_atender_cita_futura_y_muestra_mensaje_claro(self):
        zona = timezone.get_current_timezone()
        now_1300 = timezone.make_aware(datetime(2026, 12, 30, 13, 0, 0), zona)
        future_when = timezone.make_aware(datetime(2026, 12, 31, 9, 0, 0), zona)
        pet = Mascota.objects.get(nombre="Luna")
        service = Servicio.objects.get(nombre="Baño de prueba")
        with patch("django.utils.timezone.now", return_value=now_1300):
            future_cita = crear_cita(mascota_id=pet.pk, fecha_hora=future_when, servicio_ids=[service.pk])

        with patch("django.utils.timezone.now", return_value=now_1300), sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("agenda-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")

            # Daily agenda hides "Registrar atención" for future appointment
            page.goto(
                f"{self.live_server_url}/agenda/citas/?vista=dia&fecha=2026-12-31",
                wait_until="domcontentloaded",
            )
            self.assertEqual(
                page.locator(f'a[href="/agenda/citas/{future_cita.pk}/atender/"]').count(),
                0,
            )

            # Detail page hides "Registrar atención", explains when it becomes available, keeps "Cancelar cita"
            page.goto(
                f"{self.live_server_url}/agenda/citas/{future_cita.pk}/",
                wait_until="domcontentloaded",
            )
            self.assertEqual(
                page.locator(f'a[href="/agenda/citas/{future_cita.pk}/atender/"]').count(),
                0,
            )
            self.assertIn("31/12/2026 09:00", page.locator("main").inner_text())
            self.assertEqual(page.locator('button:has-text("Cancelar cita")').count(), 1)

            # Direct navigation to /atender/ shows clear error and no submit button
            page.goto(
                f"{self.live_server_url}/agenda/citas/{future_cita.pk}/atender/",
                wait_until="domcontentloaded",
            )
            alert = page.locator(".alert-danger")
            alert.wait_for(state="visible")
            self.assertIn("No se puede registrar la atención de una cita futura.", alert.inner_text())
            self.assertEqual(page.locator('button:has-text("Guardar atención")').count(), 0)

            browser.close()

        # Once scheduled time arrives, the button is offered on the detail page
        with patch("django.utils.timezone.now", return_value=future_when), sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("agenda-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")
            page.goto(
                f"{self.live_server_url}/agenda/citas/{future_cita.pk}/",
                wait_until="domcontentloaded",
            )
            self.assertEqual(
                page.locator(f'a[href="/agenda/citas/{future_cita.pk}/atender/"]').count(),
                1,
            )
            browser.close()
