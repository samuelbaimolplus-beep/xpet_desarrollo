from pathlib import Path
import tempfile

from django.conf import settings
from django.core.management import call_command
from django.contrib.staticfiles.storage import ManifestStaticFilesStorage
from django.test import TestCase, override_settings
from django.urls import reverse

from core.validacion import parse_positive_id


class Fase3AInfraestructuraYCalidadTests(TestCase):
    def test_parse_positive_id_rechaza_unicode_negativos_y_desbordamiento(self):
        self.assertEqual(parse_positive_id("42"), 42)
        self.assertEqual(parse_positive_id(" 7 "), 7)
        self.assertIsNone(parse_positive_id(""))
        self.assertIsNone(parse_positive_id("0"))
        self.assertIsNone(parse_positive_id("-5"))
        self.assertIsNone(parse_positive_id("+5"))
        self.assertIsNone(parse_positive_id("1_000"))
        self.assertIsNone(parse_positive_id("abc"))
        self.assertIsNone(parse_positive_id("²"))
        self.assertIsNone(parse_positive_id("³"))
        self.assertIsNone(parse_positive_id("999999999999999999999999"))

    def test_bootstrap_se_sirve_localmente_sin_cdn(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "/static/core/vendor/bootstrap/5.3.3/bootstrap.min.css")
        self.assertContains(response, "/static/core/vendor/bootstrap/5.3.3/bootstrap.bundle.min.js")
        self.assertNotContains(response, "cdn.jsdelivr.net")

        css_path = Path(settings.BASE_DIR) / "core/static/core/vendor/bootstrap/5.3.3/bootstrap.min.css"
        js_path = Path(settings.BASE_DIR) / "core/static/core/vendor/bootstrap/5.3.3/bootstrap.bundle.min.js"
        self.assertTrue(css_path.is_file())
        self.assertTrue(js_path.is_file())

    def test_collectstatic_con_manifest_genera_manifiesto_y_resuelve_activos(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storages = {
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "staticfiles": {
                    "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
                },
            }
            with override_settings(STATIC_ROOT=tmpdir, STORAGES=storages):
                call_command("collectstatic", "--noinput", "--clear", verbosity=0)
                manifest_path = Path(tmpdir) / "staticfiles.json"
                self.assertTrue(manifest_path.is_file())

                storage = ManifestStaticFilesStorage(location=tmpdir)
                for asset in [
                    "core/vendor/bootstrap/5.3.3/bootstrap.min.css",
                    "core/vendor/bootstrap/5.3.3/bootstrap.bundle.min.js",
                    "core/app.css",
                    "core/app.js",
                    "agenda/disponibilidad.js",
                    "finanzas/caja.css",
                    "finanzas/medios.js",
                    "finanzas/egreso.js",
                ]:
                    hashed_name = storage.stored_name(asset)
                    self.assertNotEqual(hashed_name, asset)
                    self.assertTrue((Path(tmpdir) / hashed_name).is_file())

    def test_conn_max_age_y_conn_health_checks_configurados(self):
        from config.settings import _parse_conn_max_age

        db_cfg = settings.DATABASES["default"]
        self.assertEqual(db_cfg["CONN_MAX_AGE"], settings.DB_CONN_MAX_AGE)
        self.assertTrue(db_cfg["CONN_HEALTH_CHECKS"])
        self.assertEqual(_parse_conn_max_age(None), 60)
        self.assertEqual(_parse_conn_max_age(""), 60)
        self.assertEqual(_parse_conn_max_age("   "), 60)
        self.assertEqual(_parse_conn_max_age("120"), 120)
        self.assertEqual(_parse_conn_max_age("0"), 0)

        compose_text = (Path(settings.BASE_DIR) / "compose.production.yaml").read_text(
            encoding="utf-8"
        )
        self.assertIn("DJANGO_DB_CONN_MAX_AGE: ${DJANGO_DB_CONN_MAX_AGE:-60}", compose_text)

    def test_healthcheck_compose_usa_allowed_hosts_dinamico(self):
        compose_text = (Path(settings.BASE_DIR) / "compose.production.yaml").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("app.example.com", compose_text)
        self.assertIn("DJANGO_ALLOWED_HOSTS", compose_text)
        self.assertIn("resp.status == 200", compose_text)
