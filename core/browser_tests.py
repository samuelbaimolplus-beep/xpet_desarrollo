"""Playwright checks for role-based navigation and action visibility."""

from decimal import Decimal
import uuid

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import tag
from django.urls import reverse
from playwright.sync_api import sync_playwright

from core.roles import ROL_ADMINISTRADOR, ROL_CONTABILIDAD, ROL_OPERADOR, asignar_rol
from finanzas.operaciones import abrir_sesion_caja, crear_caja

User = get_user_model()


@tag("browser")
class RolesBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="browser-admin", password="test-only-password")
        asignar_rol(self.admin, ROL_ADMINISTRADOR)

        self.operador = User.objects.create_user(username="browser-op", password="test-only-password")
        asignar_rol(self.operador, ROL_OPERADOR)

        self.conta = User.objects.create_user(username="browser-conta", password="test-only-password")
        asignar_rol(self.conta, ROL_CONTABILIDAD)

        self.caja = crear_caja(nombre="Caja Browser RBAC")
        self.sesion = abrir_sesion_caja(
            caja_id=self.caja.pk, saldo_inicial=Decimal("50.00"), responsable=self.operador
        )

    def _login(self, page, username):
        page.goto(f"{self.live_server_url}{reverse('login')}", wait_until="domcontentloaded")
        page.locator("input[name=username]").fill(username)
        page.locator("input[name=password]").fill("test-only-password")
        page.locator("form button").click()
        page.wait_for_load_state("domcontentloaded")

    def test_navegacion_y_botones_por_rol_en_navegador(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)

            # 1. Contabilidad: ve panel financiero y reportes, sin botones de escritura ni menú Usuarios
            ctx_conta = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx_conta.new_page()
            self._login(page, "browser-conta")
            self.assertIn("Panel financiero", page.locator("h1").inner_text())
            self.assertEqual(page.locator("a", has_text="Usuarios").count(), 0)

            page.goto(f"{self.live_server_url}{reverse('finanzas:caja')}", wait_until="domcontentloaded")
            self.assertEqual(page.locator("button", has_text="Crear caja").count(), 0)

            page.goto(
                f"{self.live_server_url}{reverse('finanzas:sesion_detalle', args=[self.sesion.pk])}",
                wait_until="domcontentloaded",
            )
            self.assertEqual(page.locator("a", has_text="Cerrar caja").count(), 0)
            self.assertEqual(page.locator("a", has_text="Egreso").count(), 0)
            ctx_conta.close()

            # 2. Operador: ve operación diaria, puede cerrar/egresar, no ve Crear caja ni Usuarios
            ctx_op = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx_op.new_page()
            self._login(page, "browser-op")
            self.assertIn("Resumen del establecimiento", page.locator("h1").inner_text())
            self.assertEqual(page.locator("a", has_text="Usuarios").count(), 0)

            page.goto(f"{self.live_server_url}{reverse('finanzas:caja')}", wait_until="domcontentloaded")
            self.assertEqual(page.locator("button", has_text="Crear caja").count(), 0)

            page.goto(
                f"{self.live_server_url}{reverse('finanzas:sesion_detalle', args=[self.sesion.pk])}",
                wait_until="domcontentloaded",
            )
            self.assertEqual(page.locator("a", has_text="Cerrar caja").count(), 1)
            ctx_op.close()

            # 3. Administrador: ve Usuarios y Crear caja, y Bootstrap local carga sin CDN
            ctx_admin = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx_admin.new_page()
            external_requests = []
            page.on("request", lambda req: external_requests.append(req.url) if "cdn.jsdelivr.net" in req.url else None)
            self._login(page, "browser-admin")
            self.assertEqual(external_requests, [])
            self.assertGreaterEqual(page.locator("a.nav-link", has_text="Usuarios").count(), 1)
            # Verificar que Bootstrap JS local abre el menú desplegable de Operaciones
            page.locator("button.dropdown-toggle", has_text="Operaciones").click()
            self.assertTrue(page.locator("a.dropdown-item", has_text="Caja").is_visible())

            page.goto(f"{self.live_server_url}{reverse('finanzas:caja')}", wait_until="domcontentloaded")
            self.assertEqual(page.locator("button", has_text="Crear caja").count(), 1)
            ctx_admin.close()

            browser.close()
