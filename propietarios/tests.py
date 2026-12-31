from datetime import date, timedelta
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.roles import ROL_OPERADOR, asignar_rol
from .models import Mascota, Propietario

class PropietariosMascotasTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="dueno", password="Clave-segura-123")
        asignar_rol(self.user, ROL_OPERADOR)
        self.owner = Propietario.objects.create(nombre="Ana Pérez", dni="1234567", telefono="70000000")
        self.client.force_login(self.user)

    def test_mascota_requiere_propietario(self):
        dog = Mascota.objects.create(propietario=self.owner, nombre="Luna")
        self.assertEqual(dog.propietario, self.owner)

    def test_edad_se_calcula_desde_fecha_nacimiento(self):
        today = timezone.localdate()
        birth = date(today.year - 4, today.month, today.day) - timedelta(days=1)
        dog = Mascota.objects.create(propietario=self.owner, nombre="Luna", fecha_nacimiento=birth)
        self.assertEqual(dog.edad, 4)

    def test_fecha_nacimiento_futura_no_es_valida(self):
        dog = Mascota(propietario=self.owner, nombre="Luna", fecha_nacimiento=timezone.localdate() + timedelta(days=1))
        with self.assertRaises(ValidationError):
            dog.full_clean()

    def test_desactivar_propietario_conserva_ficha_de_mascota(self):
        dog = Mascota.objects.create(propietario=self.owner, nombre="Luna")
        response = self.client.post(reverse("propietarios:desactivar", args=[self.owner.pk]))
        self.assertRedirects(response, reverse("propietarios:lista"))
        self.owner.refresh_from_db(); dog.refresh_from_db()
        self.assertFalse(self.owner.activo)
        self.assertEqual(dog.propietario_id, self.owner.pk)
        self.assertTrue(dog.activo)

    def test_acceso_a_listado_exige_autenticacion(self):
        self.client.logout()
        response = self.client.get(reverse("propietarios:lista"))
        self.assertRedirects(response, f"{reverse('login')}?next={reverse('propietarios:lista')}")

    def test_alta_web_de_propietario_y_mascota(self):
        response = self.client.post(reverse("propietarios:nuevo"), {
            "nombre": "Rosa Nueva", "dni": "9009090", "telefono": "70090909",
            "domicilio": "Centro", "redes_sociales": "", "activo": "on",
        })
        self.assertRedirects(response, reverse("propietarios:lista"))
        owner = Propietario.objects.get(dni="9009090")
        response = self.client.post(reverse("propietarios:mascota_nueva"), {
            "propietario": owner.pk, "nombre": "Toby", "raza": "Mestizo", "fecha_nacimiento": "",
            "sexo": "M", "enfermedades_cronicas": "", "observaciones": "", "activo": "on",
        })
        self.assertRedirects(response, reverse("propietarios:mascotas"))
        self.assertEqual(Mascota.objects.get(nombre="Toby").propietario_id, owner.pk)

    def test_editar_mascota_renderiza_fecha_iso_y_permite_propietario_actual_inactivo(self):
        other_inactive = Propietario.objects.create(
            nombre="Otro Inactivo", dni="9990001", telefono="70001111", activo=False
        )
        dog = Mascota.objects.create(
            propietario=self.owner, nombre="Luna", fecha_nacimiento=date(2024, 5, 10)
        )
        self.owner.activo = False
        self.owner.save(update_fields=["activo"])

        get_resp = self.client.get(reverse("propietarios:mascota_editar", args=[dog.pk]))
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, 'value="2024-05-10"')
        self.assertNotContains(get_resp, 'value="10/05/2024"')
        self.assertContains(get_resp, 'autocomplete="off"')

        # Editing with the pet's current inactive owner succeeds and preserves fecha_nacimiento
        ok_resp = self.client.post(reverse("propietarios:mascota_editar", args=[dog.pk]), {
            "propietario": self.owner.pk, "nombre": "Luna Editada", "raza": "",
            "fecha_nacimiento": "2024-05-10", "sexo": "H",
            "enfermedades_cronicas": "", "observaciones": "Actualizada", "activo": "on",
        })
        self.assertRedirects(ok_resp, reverse("propietarios:mascotas"))
        dog.refresh_from_db()
        self.assertEqual(dog.nombre, "Luna Editada")
        self.assertEqual(dog.fecha_nacimiento, date(2024, 5, 10))

        # Selecting a DIFFERENT inactive owner is rejected
        bad_resp = self.client.post(reverse("propietarios:mascota_editar", args=[dog.pk]), {
            "propietario": other_inactive.pk, "nombre": "Luna Editada", "raza": "",
            "fecha_nacimiento": "2024-05-10", "sexo": "H",
            "enfermedades_cronicas": "", "observaciones": "", "activo": "on",
        })
        self.assertEqual(bad_resp.status_code, 200)
        self.assertIn("propietario", bad_resp.context["form"].errors)
        dog.refresh_from_db()
        self.assertEqual(dog.propietario_id, self.owner.pk)
