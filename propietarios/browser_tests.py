"""Playwright checks for Phase 1 date inputs and package form behavior."""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import tag
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import sync_playwright

from core.roles import ROL_OPERADOR, asignar_rol
from propietarios.models import Mascota, Propietario
from servicios.models import Paquete, Promocion, Servicio


@tag("browser")
class Phase1DateAndFormBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="phase1-browser", password="test-only-password"
        )
        asignar_rol(self.user, ROL_OPERADOR)
        self.owner = Propietario.objects.create(
            nombre="Dueña Fase 1", dni="p1-browser-1", telefono="70001234"
        )
        self.pet = Mascota.objects.create(
            propietario=self.owner,
            nombre="Toby",
            fecha_nacimiento=date(2024, 5, 10),
        )
        self.service = Servicio.objects.create(
            nombre="Baño Fase 1", precio=Decimal("80.00"), duracion_estimada=45
        )
        self.promo = Promocion.objects.create(
            nombre="Promo Fase 1",
            tipo_promocion="2x1",
            fecha_inicio=date(2026, 12, 1),
            fecha_fin=date(2026, 12, 31),
        )

    def test_editar_mascota_conserva_fecha_nacimiento_y_formularios_fecha_funcionan_en_navegador(self):
        today_iso = timezone.localdate().isoformat()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("phase1-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")

            # 1. Edit Mascota: fecha_nacimiento must be prefilled and preserved on save
            page.goto(
                f"{self.live_server_url}{reverse('propietarios:mascota_editar', args=[self.pet.pk])}",
                wait_until="domcontentloaded",
            )
            self.assertEqual(page.locator("#id_fecha_nacimiento").input_value(), "2024-05-10")
            page.locator("#id_observaciones").fill("Editado desde navegador")
            page.locator("form button[type=submit], form button.btn-primary").click()
            page.wait_for_url(f"**{reverse('propietarios:mascotas')}", wait_until="domcontentloaded")

            # 2. Edit Promocion: both dates prefilled in ISO
            page.goto(
                f"{self.live_server_url}{reverse('servicios:promocion_editar', args=[self.promo.pk])}",
                wait_until="domcontentloaded",
            )
            self.assertEqual(page.locator("#id_fecha_inicio").input_value(), "2026-12-01")
            self.assertEqual(page.locator("#id_fecha_fin").input_value(), "2026-12-31")

            # 3. New Contratacion, Compra, Venta: date inputs prefilled with today's ISO date
            for url_name, field_id in (
                ("servicios:contratacion_nueva", "#id_fecha_referencia"),
                ("inventario:compra_nueva", "#id_fecha"),
                ("inventario:venta_nueva", "#id_fecha"),
            ):
                page.goto(f"{self.live_server_url}{reverse(url_name)}", wait_until="domcontentloaded")
                self.assertEqual(page.locator(field_id).input_value(), today_iso, url_name)

            # 4. New Paquete: selecting modalidad auto-populates readonly fields and saves
            page.goto(
                f"{self.live_server_url}{reverse('servicios:paquete_nuevo')}",
                wait_until="domcontentloaded",
            )
            page.locator("#id_nombre").fill("Paquete Browser")
            page.locator("#id_modalidad").select_option(Paquete.SEMANAL)
            self.assertEqual(page.locator("#id_cantidad_sesiones").input_value(), "4")
            self.assertEqual(page.locator("#id_intervalo_dias").input_value(), "7")
            page.locator("#id_precio").fill("220.00")
            page.locator('input[name="servicios"]').first.check()
            page.locator("form button.btn-primary").click()
            page.wait_for_url(f"**{reverse('servicios:paquetes')}", wait_until="domcontentloaded")

            browser.close()

        self.pet.refresh_from_db()
        self.assertEqual(self.pet.fecha_nacimiento, date(2024, 5, 10))
        self.assertEqual(self.pet.observaciones, "Editado desde navegador")
        pkg = Paquete.objects.get(nombre="Paquete Browser")
        self.assertEqual((pkg.cantidad_sesiones, pkg.intervalo_dias), (4, 7))
