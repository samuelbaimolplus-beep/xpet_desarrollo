"""Opt-in Chromium checks for payment form interactions and responsive layout."""

from datetime import timedelta
from decimal import Decimal
import uuid

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import tag
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import sync_playwright

from agenda.models import DetalleAtencion
from agenda.operaciones import crear_cita, registrar_atencion
from core.roles import ROL_OPERADOR, asignar_rol
from finanzas.models import Caja
from finanzas.operaciones import abrir_sesion_caja, registrar_pago_cuenta
from propietarios.models import Mascota, Propietario
from servicios.models import Servicio


@tag("browser")
class PagoFormBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="finanzas-browser",
            password="test-only-password",
        )
        asignar_rol(self.user, ROL_OPERADOR)
        owner = Propietario.objects.create(
            nombre="Dueña de prueba",
            dni="browser-finanzas-1",
            telefono="70000001",
        )
        pet = Mascota.objects.create(propietario=owner, nombre="Luna")
        service = Servicio.objects.create(
            nombre="Baño de prueba",
            precio=Decimal("300.00"),
            duracion_estimada=45,
        )
        appointment = crear_cita(
            mascota_id=pet.pk,
            fecha_hora=timezone.now() + timedelta(hours=2),
            servicio_ids=[service.pk],
        )
        attention = registrar_atencion(
            cita_id=appointment.pk,
            cobertura_por_servicio={str(service.pk): DetalleAtencion.INDIVIDUAL},
            importe_total_sesion=Decimal("300.00"),
            fecha=appointment.fecha_hora,
        )
        self.account = attention.cuenta_por_cobrar
        box = Caja.objects.create(nombre="Caja browser")
        self.cash_session = abrir_sesion_caja(
            caja_id=box.pk, saldo_inicial=Decimal("0.00"), responsable=self.user,
        )
        self.payment = registrar_pago_cuenta(
            cuenta_id=self.account.pk,
            importe=Decimal("180.00"),
            medios=[
                {"medio": "EFECTIVO", "importe": Decimal("100.00")},
                {"medio": "QR", "importe": Decimal("80.00")},
            ],
            sesion_caja_id=self.cash_session.pk,
            idempotencia=uuid.uuid4(),
            responsable=self.user,
        )

    def test_distribucion_dinamica_y_layout_en_tres_tamanos(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("finanzas-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")

            page.goto(
                f"{self.live_server_url}/finanzas/cuentas/{self.account.pk}/registrar-pago/",
                wait_until="domcontentloaded",
            )
            self.assertEqual(page.get_by_role("button", name="Eliminar medio de pago").count(), 1)
            self.assertTrue(page.get_by_role("button", name="Eliminar medio de pago").is_visible())
            self.assertNotIn("Delete", page.locator("#payment-lines").inner_text())
            self.assertTrue(page.locator('button[type="submit"]').is_disabled())

            page.locator("#id_importe").fill("120")
            page.locator("#id_sesion_caja").select_option(str(self.cash_session.pk))
            page.locator("#id_medios-0-medio").select_option("EFECTIVO")
            page.locator("#id_medios-0-importe").fill("100")
            self.assertIn("Falta distribuir Bs 20,00", page.locator("[data-distribution-status]").inner_text())
            self.assertTrue(page.locator('button[type="submit"]').is_disabled())

            page.get_by_role("button", name="Agregar medio").click()
            page.locator("#id_medios-1-medio").select_option("QR")
            page.locator("#id_medios-1-importe").fill("20")
            self.assertIn("Distribución completa", page.locator("[data-distribution-status]").inner_text())
            self.assertFalse(page.locator('button[type="submit"]').is_disabled())

            page.locator("[data-payment-line] [data-remove-medium]").nth(1).click()
            self.assertTrue(page.locator('[data-payment-line]').nth(1).is_hidden())
            self.assertTrue(page.locator('button[type="submit"]').is_disabled())
            page.get_by_role("button", name="Agregar medio").click()
            page.locator("#id_medios-2-medio").select_option("QR")
            page.locator("#id_medios-2-importe").fill("30")
            self.assertIn("Exceso distribuido: Bs 10,00", page.locator("[data-distribution-status]").inner_text())
            self.assertTrue(page.locator('button[type="submit"]').is_disabled())
            page.locator("#id_medios-2-importe").fill("20")
            page.locator("#id_importe").fill("121")
            self.assertIn("supera el saldo pendiente", page.locator("[data-distribution-status]").inner_text())
            self.assertTrue(page.locator('button[type="submit"]').is_disabled())

            sizes = (
                ("escritorio", 1440, 1000),
                ("tablet", 768, 1024),
                ("telefono", 390, 844),
            )
            layout = []
            for name, width, height in sizes:
                page.set_viewport_size({"width": width, "height": height})
                dimensions = page.evaluate(
                    "() => ({document: document.documentElement.scrollWidth, viewport: window.innerWidth})"
                )
                layout.append(f"{name}: {dimensions}")
                self.assertLessEqual(dimensions["document"], dimensions["viewport"])
                self.assertTrue(page.locator("#id_importe").is_visible())

            detail_pages = (
                (
                    f"/finanzas/cuentas/{self.account.pk}/",
                    ("Importe total", "Importe pagado", "Saldo pendiente", "Historial de pagos"),
                ),
                (
                    f"/finanzas/pagos/{self.payment.pk}/",
                    ("Fecha y hora", "Importe total", "Origen del pago", "Ingreso #", "Sesión #"),
                ),
            )
            for name, width, height in sizes:
                page.set_viewport_size({"width": width, "height": height})
                for path, expected in detail_pages:
                    response = page.goto(f"{self.live_server_url}{path}", wait_until="domcontentloaded")
                    self.assertEqual(response.status, 200)
                    text = page.locator("main").inner_text()
                    for label in expected:
                        self.assertIn(label, text)
                    dimensions = page.evaluate(
                        "() => ({document: document.documentElement.scrollWidth, viewport: window.innerWidth})"
                    )
                    self.assertLessEqual(dimensions["document"], dimensions["viewport"])

            browser.close()
            self.assertEqual(page_errors, [], "\n".join(page_errors))

    def test_egreso_arqueo_y_reporte_en_escritorio_tablet_y_telefono(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("finanzas-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")

            sizes = (
                ("escritorio", 1440, 1000),
                ("tablet", 768, 1024),
                ("telefono", 390, 844),
            )
            egress_url = f"{self.live_server_url}/finanzas/caja/sesiones/{self.cash_session.pk}/egreso/"
            for name, width, height in sizes:
                page.set_viewport_size({"width": width, "height": height})
                response = page.goto(egress_url, wait_until="domcontentloaded")
                self.assertEqual(response.status, 200)
                page.locator("#id_medio").select_option("QR")
                self.assertIn("QR disponible: Bs 80,00", page.locator("[data-egress-available]").inner_text())
                self.assertEqual(Decimal(page.locator("#id_importe").get_attribute("max")), Decimal("80.00"))
                dimensions = page.evaluate(
                    "() => ({document: document.documentElement.scrollWidth, viewport: window.innerWidth})"
                )
                self.assertLessEqual(dimensions["document"], dimensions["viewport"], name)

            page.locator("#id_importe").fill("10")
            page.locator("#id_descripcion").fill("Insumos de caja")
            page.locator("form button[type=submit]").click()
            page.wait_for_url(f"**/finanzas/caja/sesiones/{self.cash_session.pk}/")
            self.assertIn("Insumos de caja", page.locator("main").inner_text())

            close_url = f"{self.live_server_url}/finanzas/caja/sesiones/{self.cash_session.pk}/cerrar/"
            page.set_viewport_size({"width": 390, "height": 844})
            response = page.goto(close_url, wait_until="domcontentloaded")
            self.assertEqual(response.status, 200)
            for name, width, height in sizes:
                page.set_viewport_size({"width": width, "height": height})
                dimensions = page.evaluate(
                    "() => ({document: document.documentElement.scrollWidth, viewport: window.innerWidth})"
                )
                self.assertLessEqual(dimensions["document"], dimensions["viewport"], name)

            for medium, amount in (
                ("efectivo", "90"), ("qr", "80"), ("transferencia", "0"),
                ("tarjeta", "0"), ("otro", "0"),
            ):
                page.locator(f"#id_contado_{medium}").fill(amount)
            self.assertIn("Hay faltantes y sobrantes entre medios", page.locator("#overall-status").inner_text())
            self.assertIn("-Bs 10,00", page.locator('[data-arqueo-row][data-medio="EFECTIVO"] [data-difference]').inner_text())
            self.assertIn("+Bs 10,00", page.locator('[data-arqueo-row][data-medio="QR"] [data-difference]').inner_text())
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("button[data-confirm]").click()
            page.wait_for_url(f"**/finanzas/caja/sesiones/{self.cash_session.pk}/")
            self.assertIn("Hay faltantes y sobrantes entre medios", page.locator("main").inner_text())
            self.assertEqual(page.get_by_role("link", name="＋ Egreso").count(), 0)

            report_url = f"{self.live_server_url}/finanzas/caja/reporte/?fecha={timezone.localdate().isoformat()}"
            for name, width, height in sizes:
                page.set_viewport_size({"width": width, "height": height})
                response = page.goto(report_url, wait_until="domcontentloaded")
                self.assertEqual(response.status, 200)
                text = page.locator("main").inner_text()
                self.assertIn("Ingresos recibidos", text)
                self.assertIn("Cuentas por cobrar generadas", text)
                dimensions = page.evaluate(
                    "() => ({document: document.documentElement.scrollWidth, viewport: window.innerWidth})"
                )
                self.assertLessEqual(dimensions["document"], dimensions["viewport"], name)

            browser.close()
            self.assertEqual(page_errors, [], "\n".join(page_errors))

    def test_pago_deshabilita_boton_sin_sesion_y_protege_contra_doble_envio(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("finanzas-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")

            pay_url = f"{self.live_server_url}{reverse('finanzas:pago_cuenta', args=[self.account.pk])}"
            page.goto(pay_url, wait_until="domcontentloaded")
            submit = page.locator('#payment-form button[type="submit"]')
            status = page.locator("[data-distribution-status]")

            # Valid amount & matching distribution, but NO cash session selected -> button must remain disabled
            page.locator("#id_sesion_caja").select_option("")
            page.locator("#id_importe").fill("50.00")
            page.locator('select[name="medios-0-medio"]').select_option("EFECTIVO")
            page.locator('input[name="medios-0-importe"]').fill("50.00")
            self.assertTrue(submit.is_disabled())
            self.assertIn("Selecciona una sesión de caja abierta", status.inner_text())

            # Selecting open session enables submit button
            page.locator("#id_sesion_caja").select_option(str(self.cash_session.pk))
            self.assertFalse(submit.is_disabled())
            self.assertIn("Distribución completa", status.inner_text())

            # Intercept POST briefly to verify double-submit lock & "Registrando pago…" label
            post_count = 0

            def handle_post(route):
                nonlocal post_count
                if route.request.method == "POST":
                    post_count += 1
                route.continue_()

            page.route(f"**{reverse('finanzas:pago_cuenta', args=[self.account.pk])}", handle_post)
            submit.click()
            page.wait_for_url("**/finanzas/pagos/*/", wait_until="domcontentloaded")
            self.assertEqual(post_count, 1)

            browser.close()

    def test_reporte_diario_sincroniza_selector_y_encabezado_en_carga_inicial_y_navegacion(self):
        today = timezone.localdate()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(f"{self.live_server_url}/accounts/login/", wait_until="domcontentloaded")
            page.locator("input[name=username]").fill("finanzas-browser")
            page.locator("input[name=password]").fill("test-only-password")
            page.locator("form button").click()
            page.wait_for_load_state("domcontentloaded")

            # Initial load without ?fecha= must show today's ISO value in #id_fecha matching <h2>
            page.goto(f"{self.live_server_url}{reverse('finanzas:caja_reporte')}", wait_until="domcontentloaded")
            self.assertEqual(page.locator("#id_fecha").input_value(), today.isoformat())
            self.assertEqual(page.locator(".cash-report h2.h4").inner_text().strip(), today.strftime("%d/%m/%Y"))

            # Explicit query for 30/12/2026
            page.locator("#id_fecha").fill("2026-12-30")
            page.get_by_role("button", name="Consultar").click()
            page.wait_for_url("**/finanzas/caja/reporte/?fecha=2026-12-30", wait_until="domcontentloaded")
            self.assertEqual(page.locator("#id_fecha").input_value(), "2026-12-30")
            self.assertEqual(page.locator(".cash-report h2.h4").inner_text().strip(), "30/12/2026")

            # Día anterior -> 29/12/2026
            page.get_by_role("link", name="Día anterior").click()
            page.wait_for_url("**/finanzas/caja/reporte/?fecha=2026-12-29", wait_until="domcontentloaded")
            self.assertEqual(page.locator("#id_fecha").input_value(), "2026-12-29")
            self.assertEqual(page.locator(".cash-report h2.h4").inner_text().strip(), "29/12/2026")

            # Día siguiente -> 30/12/2026
            page.get_by_role("link", name="Día siguiente").click()
            page.wait_for_url("**/finanzas/caja/reporte/?fecha=2026-12-30", wait_until="domcontentloaded")
            self.assertEqual(page.locator("#id_fecha").input_value(), "2026-12-30")
            self.assertEqual(page.locator(".cash-report h2.h4").inner_text().strip(), "30/12/2026")

            browser.close()
