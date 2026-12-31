"""Capture key XPET screens at desktop, tablet, and phone widths."""

import os
from pathlib import Path

from playwright.sync_api import sync_playwright


BASE_URL = os.environ.get("XPET_BASE_URL", "https://localhost").rstrip("/")
USERNAME = os.environ["XPET_TEST_USERNAME"]
PASSWORD = os.environ["XPET_TEST_PASSWORD"]
OUTPUT = Path(os.environ.get("XPET_SCREENSHOT_DIR", "artifacts/playwright"))

PAGES = [
    ("panel", "/"),
    ("propietarios", "/propietarios/"),
    ("propietario_formulario", "/propietarios/nuevo/"),
    ("mascotas", "/propietarios/mascotas/"),
    ("mascota_formulario", "/propietarios/mascotas/nueva/"),
    ("servicios", "/servicios/"),
    ("promociones", "/servicios/promociones/"),
    ("paquetes", "/servicios/paquetes/"),
    ("contrataciones", "/servicios/contrataciones/"),
    ("productos", "/inventario/productos/"),
    ("categorias", "/inventario/categorias/"),
    ("proveedores", "/inventario/proveedores/"),
    ("existencias", "/inventario/existencias/"),
    ("movimientos", "/inventario/movimientos/"),
    ("compras", "/inventario/compras/"),
    ("ventas", "/inventario/ventas/"),
    ("agenda_citas", "/agenda/citas/"),
    ("cita_formulario", "/agenda/citas/nueva/"),
    ("atenciones", "/agenda/atenciones/"),
    ("cuentas", "/finanzas/cuentas/"),
    ("pagos", "/finanzas/pagos/"),
    ("caja", "/finanzas/caja/"),
]
if os.environ.get("XPET_CITA_ID"):
    PAGES.append(("atencion_formulario", f"/agenda/citas/{os.environ['XPET_CITA_ID']}/atender/"))
if os.environ.get("XPET_CUENTA_ID"):
    PAGES.append(("cuenta_detalle", f"/finanzas/cuentas/{os.environ['XPET_CUENTA_ID']}/"))
if os.environ.get("XPET_SESION_CAJA_ID"):
    PAGES.append(("sesion_caja", f"/finanzas/caja/sesiones/{os.environ['XPET_SESION_CAJA_ID']}/"))
VIEWPORTS = [("desktop", 1440, 1000), ("tablet", 768, 1024), ("phone", 390, 844)]


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        launch_args = []
        if os.environ.get("XPET_CHROMIUM_SANDBOX_LIMITED") == "1":
            launch_args = ["--no-sandbox", "--disable-setuid-sandbox", "--disable-seccomp-filter-sandbox",
                           "--no-zygote", "--single-process", "--disable-gpu", "--disable-dev-shm-usage"]
        browser = playwright.chromium.launch(headless=True, args=launch_args)
        context = browser.new_context(ignore_https_errors=True)
        page = context.new_page()
        page.set_default_timeout(12_000)
        login = page.goto(f"{BASE_URL}/accounts/login/", wait_until="domcontentloaded")
        if not login or login.status >= 400:
            raise RuntimeError("No se pudo cargar la pantalla de acceso.")
        page.locator("input[name=username]").fill(USERNAME)
        page.locator("input[name=password]").fill(PASSWORD)
        page.locator("form button").click()
        page.wait_for_load_state("domcontentloaded")
        if "/accounts/login/" in page.url:
            raise RuntimeError("El inicio de sesión de prueba no fue aceptado.")

        failures = []
        for label, path in PAGES:
            for size_name, width, height in VIEWPORTS:
                page.set_viewport_size({"width": width, "height": height})
                response = page.goto(f"{BASE_URL}{path}", wait_until="domcontentloaded")
                status = response.status if response else 0
                overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
                file = OUTPUT / f"{label}-{size_name}-{width}x{height}.png"
                page.screenshot(path=str(file), full_page=True)
                print(f"{status} {label} {size_name} overflow={overflow} {file}")
                if status >= 400 or overflow:
                    failures.append(f"{label} {size_name}: HTTP {status}, overflow={overflow}")

        browser.close()
        if failures:
            raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
