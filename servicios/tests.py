from datetime import date, timedelta
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from .forms import PaqueteForm
from .models import Contratacion, Paquete, Promocion, Servicio, Sesion
from .contrataciones import perder_sesion, registrar_contratacion, utilizar_sesion
from core.roles import ROL_OPERADOR, asignar_rol
from propietarios.models import Mascota, Propietario

class CatalogoComercialTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="dueno", password="Clave-segura-123")
        asignar_rol(user, ROL_OPERADOR)
        self.client.force_login(user)
        self.service = Servicio.objects.create(nombre="Baño", descripcion="Baño completo", precio=Decimal("80.00"), duracion_estimada=60)
        self.other_service = Servicio.objects.create(nombre="Corte", precio=Decimal("45.00"), duracion_estimada=30)

    def service_payload(self, **changes):
        payload = {"nombre": "Baño", "descripcion": "Baño completo", "precio": "80.00", "duracion_estimada": "60", "activo": "on"}
        payload.update(changes)
        return payload

    def promo_payload(self, **changes):
        payload = {"nombre": "Black Friday", "descripcion": "Oferta", "tipo_promocion": "Descuento", "condiciones": "Solo esta semana", "fecha_inicio": "2026-11-20", "fecha_fin": "2026-11-30", "servicios": [str(self.service.pk), str(self.other_service.pk)], "activo": "on"}
        payload.update(changes)
        return payload

    def package_payload(self, **changes):
        payload = {"nombre": "Plan semanal", "descripcion": "Cuatro baños", "modalidad": Paquete.SEMANAL, "cantidad_sesiones": "4", "intervalo_dias": "7", "precio": "250.00", "servicios": [str(self.service.pk)], "activo": "on"}
        payload.update(changes)
        return payload

    def test_formularios_comerciales_se_renderizan(self):
        for name in ("servicios:servicio_nuevo", "servicios:promocion_nueva", "servicios:paquete_nuevo"):
            with self.subTest(formulario=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Guardar")

    def test_servicio_crud_consulta_y_cambio_de_estado(self):
        response = self.client.post(reverse("servicios:servicio_nuevo"), self.service_payload(nombre="Cepillado"))
        self.assertRedirects(response, reverse("servicios:servicios"))
        created = Servicio.objects.get(nombre="Cepillado")
        self.assertContains(self.client.get(reverse("servicios:servicios")), "Cepillado")
        self.client.post(reverse("servicios:servicio_editar", args=[created.pk]), self.service_payload(nombre="Cepillado Premium", precio="99.50"))
        created.refresh_from_db()
        self.assertEqual(created.nombre, "Cepillado Premium")
        self.assertEqual(created.precio, Decimal("99.50"))
        self.client.post(reverse("servicios:servicio_estado", args=[created.pk, "desactivar"]))
        created.refresh_from_db(); self.assertFalse(created.activo)
        self.client.post(reverse("servicios:servicio_estado", args=[created.pk, "activar"]))
        created.refresh_from_db(); self.assertTrue(created.activo)

    def test_servicio_rechaza_precio_y_duracion_invalidos(self):
        response = self.client.post(reverse("servicios:servicio_nuevo"), self.service_payload(nombre="Inválido", precio="-1", duracion_estimada="0"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Servicio.objects.filter(nombre="Inválido").exists())
        self.assertFormError(response.context["form"], "precio", "Asegúrese de que este valor es mayor o igual a 0.")
        self.assertFormError(response.context["form"], "duracion_estimada", "Asegúrese de que este valor es mayor o igual a 1.")

    def test_promocion_crud_y_asociacion_multiple_de_servicios(self):
        response = self.client.post(reverse("servicios:promocion_nueva"), self.promo_payload())
        self.assertRedirects(response, reverse("servicios:promociones"))
        promo = Promocion.objects.get(nombre="Black Friday")
        self.assertSetEqual(set(promo.servicios.all()), {self.service, self.other_service})
        self.assertContains(self.client.get(reverse("servicios:promociones")), "Baño")
        payload = self.promo_payload(nombre="Black Friday editada", servicios=[str(self.service.pk)])
        self.client.post(reverse("servicios:promocion_editar", args=[promo.pk]), payload)
        promo.refresh_from_db()
        self.assertEqual(promo.nombre, "Black Friday editada")
        self.assertSetEqual(set(promo.servicios.all()), {self.service})
        self.client.post(reverse("servicios:promocion_estado", args=[promo.pk, "desactivar"]))
        promo.refresh_from_db(); self.assertFalse(promo.activo)
        self.client.post(reverse("servicios:promocion_estado", args=[promo.pk, "activar"]))
        promo.refresh_from_db(); self.assertTrue(promo.activo)

    def test_promocion_rechaza_fin_anterior_al_inicio(self):
        response = self.client.post(reverse("servicios:promocion_nueva"), self.promo_payload(fecha_inicio="2026-12-01", fecha_fin="2026-11-30"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Promocion.objects.filter(nombre="Black Friday").exists())
        self.assertIn("fecha_fin", response.context["form"].errors)
        with self.assertRaises(ValidationError):
            Promocion(nombre="Fechas mal", tipo_promocion="Oferta", fecha_inicio=date(2026, 12, 1), fecha_fin=date(2026, 11, 30)).full_clean()

    def test_paquete_crud_modalidades_relaciones_y_cambio_de_estado(self):
        response = self.client.post(reverse("servicios:paquete_nuevo"), self.package_payload())
        self.assertRedirects(response, reverse("servicios:paquetes"))
        package = Paquete.objects.get(nombre="Plan semanal")
        self.assertEqual((package.modalidad, package.cantidad_sesiones, package.intervalo_dias), (Paquete.SEMANAL, 4, 7))
        self.assertSetEqual(set(package.servicios.all()), {self.service})
        self.assertContains(self.client.get(reverse("servicios:paquetes")), "Baño")
        changed = self.package_payload(nombre="Plan quincenal", modalidad=Paquete.QUINCENAL, cantidad_sesiones="2", intervalo_dias="15", servicios=[str(self.service.pk), str(self.other_service.pk)])
        self.client.post(reverse("servicios:paquete_editar", args=[package.pk]), changed)
        package.refresh_from_db()
        self.assertEqual((package.modalidad, package.cantidad_sesiones, package.intervalo_dias), (Paquete.QUINCENAL, 2, 15))
        self.assertSetEqual(set(package.servicios.all()), {self.service, self.other_service})
        self.client.post(reverse("servicios:paquete_estado", args=[package.pk, "desactivar"]))
        package.refresh_from_db(); self.assertFalse(package.activo)
        self.client.post(reverse("servicios:paquete_estado", args=[package.pk, "activar"]))
        package.refresh_from_db(); self.assertTrue(package.activo)

    def test_paquete_modalidad_define_sesiones_e_intervalo_en_formulario(self):
        form = PaqueteForm(data=self.package_payload(modalidad=Paquete.QUINCENAL, cantidad_sesiones="4", intervalo_dias="7"))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["cantidad_sesiones"], 2)
        self.assertEqual(form.cleaned_data["intervalo_dias"], 15)
        invalid = Paquete(nombre="Plan inválido", modalidad=Paquete.SEMANAL, cantidad_sesiones=3, intervalo_dias=7, precio=Decimal("100"))
        with self.assertRaises(ValidationError): invalid.full_clean()
        invalid = Paquete(nombre="Plan inválido", modalidad=Paquete.QUINCENAL, cantidad_sesiones=2, intervalo_dias=14, precio=Decimal("100"))
        with self.assertRaises(ValidationError): invalid.full_clean()

    def test_un_servicio_puede_pertenecer_a_varias_promociones_y_paquetes(self):
        p1 = Promocion.objects.create(nombre="Oferta 1", tipo_promocion="2x1", fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 1, 31))
        p2 = Promocion.objects.create(nombre="Oferta 2", tipo_promocion="Descuento", fecha_inicio=date(2026, 2, 1), fecha_fin=date(2026, 2, 28))
        p1.servicios.add(self.service); p2.servicios.add(self.service)
        weekly = Paquete.objects.create(nombre="Semanal A", modalidad=Paquete.SEMANAL, cantidad_sesiones=4, intervalo_dias=7, precio=Decimal("200"))
        biweekly = Paquete.objects.create(nombre="Quincenal B", modalidad=Paquete.QUINCENAL, cantidad_sesiones=2, intervalo_dias=15, precio=Decimal("120"))
        weekly.servicios.add(self.service); biweekly.servicios.add(self.service)
        self.assertSetEqual(set(self.service.promociones.all()), {p1, p2})
        self.assertSetEqual(set(self.service.paquetes.all()), {weekly, biweekly})

    def test_catalogos_requieren_autenticacion(self):
        self.client.logout()
        response = self.client.get(reverse("servicios:servicios"))
        self.assertRedirects(response, f"{reverse('login')}?next={reverse('servicios:servicios')}")


class ContratacionesSesionesTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="operador", password="Clave-segura-123")
        asignar_rol(user, ROL_OPERADOR)
        self.client.force_login(user)
        self.owner = Propietario.objects.create(nombre="Rosa Can", dni="900001", telefono="70010000")
        self.pet = Mascota.objects.create(propietario=self.owner, nombre="Nube")
        self.other_pet = Mascota.objects.create(propietario=self.owner, nombre="Toby")
        self.other_owner = Propietario.objects.create(nombre="Luis Sol", dni="900002", telefono="70020000")
        self.other_owner_pet = Mascota.objects.create(propietario=self.other_owner, nombre="Milo")
        self.service = Servicio.objects.create(nombre="Baño paquete", precio=Decimal("40"), duracion_estimada=30)
        self.weekly = Paquete.objects.create(nombre="Semanal", modalidad=Paquete.SEMANAL, cantidad_sesiones=4, intervalo_dias=7, precio=Decimal("200"))
        self.biweekly = Paquete.objects.create(nombre="Quincenal", modalidad=Paquete.QUINCENAL, cantidad_sesiones=2, intervalo_dias=15, precio=Decimal("120"))

    def register(self, *, owner=None, pet=None, package=None, reference=None):
        from datetime import date
        return registrar_contratacion(
            propietario_id=(owner or self.owner).pk,
            mascota_id=(pet or self.pet).pk,
            paquete_id=(package or self.weekly).pk,
            fecha_referencia=reference or date(2026, 12, 1),
        )

    def activate_for_test(self, contract):
        # Simulates the future finance service after it confirms a fully settled package account.
        contract.estado = Contratacion.VIGENTE
        contract.save(update_fields=["estado"])

    def test_registro_crea_contrato_pendiente_con_relaciones_y_precio_historico(self):
        contract = self.register()
        self.assertEqual(contract.propietario, self.owner)
        self.assertEqual(contract.mascota, self.pet)
        self.assertEqual(contract.paquete, self.weekly)
        self.assertEqual(contract.estado, Contratacion.PENDIENTE_PAGO)
        self.assertEqual(contract.precio_contratado, Decimal("200"))
        self.weekly.precio = Decimal("250"); self.weekly.save(update_fields=["precio"])
        contract.refresh_from_db()
        self.assertEqual(contract.precio_contratado, Decimal("200"))

    def test_formulario_registra_y_lista_contratacion_pendiente(self):
        response = self.client.post(reverse("servicios:contratacion_nueva"), {
            "propietario": self.owner.pk, "mascota": self.pet.pk, "paquete": self.weekly.pk,
            "fecha_referencia": "2026-12-01",
        })
        contract = Contratacion.objects.get(mascota=self.pet)
        self.assertRedirects(response, reverse("servicios:contratacion_detalle", args=[contract.pk]))
        self.assertContains(self.client.get(reverse("servicios:contratacion_detalle", args=[contract.pk])), "Pendiente de pago")
        self.assertContains(self.client.get(reverse("servicios:contrataciones")), "Nube")

    def test_rechaza_mascota_de_otro_propietario(self):
        with self.assertRaises(ValidationError):
            self.register(pet=self.other_owner_pet)
        response = self.client.post(reverse("servicios:contratacion_nueva"), {
            "propietario": self.owner.pk, "mascota": self.other_owner_pet.pk, "paquete": self.weekly.pk,
            "fecha_referencia": "2026-12-01",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Contratacion.objects.exists())

    def test_genera_cuatro_sesiones_semanales_con_intervalos_de_siete_dias(self):
        from datetime import date, timedelta
        contract = self.register()
        sessions = list(contract.sesiones.all())
        self.assertEqual(len(sessions), 4)
        self.assertEqual([s.numero_sesion for s in sessions], [1, 2, 3, 4])
        self.assertEqual([s.fecha_elegible_desde for s in sessions], [date(2026, 12, 1) + timedelta(days=7*n) for n in range(4)])

    def test_genera_dos_sesiones_quincenales_con_intervalos_de_quince_dias(self):
        from datetime import date, timedelta
        contract = self.register(package=self.biweekly)
        sessions = list(contract.sesiones.all())
        self.assertEqual(len(sessions), 2)
        self.assertEqual([s.fecha_elegible_desde for s in sessions], [date(2026, 12, 1), date(2026, 12, 16)])
        self.assertEqual(contract.intervalo_dias_contratado, 15)

    def test_mismo_paquete_puede_contratarse_para_mascotas_distintas_con_sesiones_propias(self):
        first = self.register()
        second = self.register(pet=self.other_pet)
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(first.paquete_id, second.paquete_id)
        self.assertFalse(first.sesiones.filter(pk__in=second.sesiones.values("pk")).exists())
        self.assertEqual(first.sesiones.count(), 4)
        self.assertEqual(second.sesiones.count(), 4)

    def test_mascota_no_puede_tener_dos_contrataciones_vigentes(self):
        first = self.register()
        self.activate_for_test(first)
        with self.assertRaises(ValidationError):
            self.register()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Contratacion.objects.create(
                    propietario=self.owner, mascota=self.pet, paquete=self.weekly,
                    fecha_contratacion=date(2026, 12, 2), fecha_referencia=date(2026, 12, 2),
                    precio_contratado=Decimal("200"), modalidad_contratada=Paquete.SEMANAL,
                    intervalo_dias_contratado=7, estado=Contratacion.VIGENTE,
                )

    def test_sesion_pendiente_no_se_puede_consumir_sin_pago_confirmado(self):
        contract = self.register()
        with self.assertRaises(ValidationError):
            utilizar_sesion(sesion_id=contract.sesiones.first().pk)
        self.assertEqual(contract.sesiones.filter(estado=Sesion.DISPONIBLE).count(), 4)

    def test_sesion_se_utiliza_una_sola_vez_y_conserva_su_fecha(self):
        from datetime import date
        contract = self.register()
        self.activate_for_test(contract)
        session = contract.sesiones.get(numero_sesion=1)
        used = utilizar_sesion(sesion_id=session.pk, fecha_utilizacion=date(2026, 12, 2))
        self.assertEqual(used.estado, Sesion.UTILIZADA)
        self.assertEqual(used.fecha_utilizacion, date(2026, 12, 2))
        with self.assertRaises(ValidationError):
            utilizar_sesion(sesion_id=session.pk, fecha_utilizacion=date(2026, 12, 3))
        used.refresh_from_db()
        self.assertEqual(used.fecha_utilizacion, date(2026, 12, 2))

    def test_sesion_antes_del_intervalo_no_se_utiliza(self):
        from datetime import date
        contract = self.register()
        self.activate_for_test(contract)
        second = contract.sesiones.get(numero_sesion=2)
        with self.assertRaises(ValidationError):
            utilizar_sesion(sesion_id=second.pk, fecha_utilizacion=date(2026, 12, 7))
        self.assertEqual(second.estado, Sesion.DISPONIBLE)

    def test_sesion_perdida_conserva_fecha_y_no_puede_volver_a_usarse(self):
        from datetime import date
        contract = self.register()
        self.activate_for_test(contract)
        session = perder_sesion(sesion_id=contract.sesiones.first().pk, fecha_perdida=date(2026, 12, 9))
        self.assertEqual(session.estado, Sesion.PERDIDA)
        self.assertEqual(session.fecha_perdida, date(2026, 12, 9))
        with self.assertRaises(ValidationError):
            utilizar_sesion(sesion_id=session.pk, fecha_utilizacion=date(2026, 12, 10))

    def test_historial_por_propietario_y_mascota(self):
        contract = self.register()
        self.assertContains(self.client.get(reverse("servicios:historial_propietario", args=[self.owner.pk])), "Nube")
        self.assertContains(self.client.get(reverse("servicios:historial_mascota", args=[self.pet.pk])), "Semanal")
        self.assertEqual(contract.propietario_id, self.owner.pk)

    def test_contratacion_conserva_modalidad_e_intervalo_si_cambia_paquete(self):
        contract = self.register()
        self.weekly.nombre = "Plan semanal actualizado"
        self.weekly.save(update_fields=["nombre"])
        contract.refresh_from_db()
        self.assertEqual(contract.modalidad_contratada, Paquete.SEMANAL)
        self.assertEqual(contract.intervalo_dias_contratado, 7)

    def test_filtros_get_no_numericos_en_contrataciones_no_dan_500(self):
        contract = self.register()
        for params in (
            {"propietario": "abc", "mascota": "xyz"},
            {"propietario": "²", "mascota": "²"},
            {"propietario": "-1", "mascota": "0"},
            {"propietario": "99999999999999999999999999", "mascota": "³"},
        ):
            with self.subTest(params=params):
                resp = self.client.get(reverse("servicios:contrataciones"), params)
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, "Nube")

        valid_resp = self.client.get(reverse("servicios:contrataciones"), {
            "propietario": str(self.owner.pk), "mascota": str(self.pet.pk),
        })
        self.assertEqual(valid_resp.status_code, 200)
        self.assertEqual([c.pk for c in valid_resp.context["rows"]], [contract.pk])

        non_matching = self.client.get(reverse("servicios:contrataciones"), {
            "propietario": str(self.owner.pk + 9999),
        })
        self.assertEqual(non_matching.status_code, 200)
        self.assertEqual(len(non_matching.context["rows"]), 0)

    def test_formularios_promocion_contratacion_fechas_iso_y_paquete_nuevo_sin_campos_readonly(self):
        promo = Promocion.objects.create(
            nombre="Promo ISO", tipo_promocion="2x1",
            fecha_inicio=date(2026, 12, 1), fecha_fin=date(2026, 12, 31),
        )
        promo_resp = self.client.get(reverse("servicios:promocion_editar", args=[promo.pk]))
        self.assertEqual(promo_resp.status_code, 200)
        self.assertContains(promo_resp, 'value="2026-12-01"')
        self.assertContains(promo_resp, 'value="2026-12-31"')
        self.assertNotContains(promo_resp, 'value="01/12/2026"')

        today = timezone.localdate()
        contr_resp = self.client.get(reverse("servicios:contratacion_nueva"))
        self.assertEqual(contr_resp.status_code, 200)
        self.assertContains(contr_resp, f'value="{today.isoformat()}"')

        # Creating a new package without manually posting readonly fields succeeds
        pkg_resp = self.client.post(reverse("servicios:paquete_nuevo"), {
            "nombre": "Plan Quincenal Nuevo",
            "descripcion": "Dos baños",
            "modalidad": Paquete.QUINCENAL,
            "cantidad_sesiones": "",
            "intervalo_dias": "",
            "precio": "150.00",
            "servicios": [self.service.pk],
            "activo": "on",
        })
        self.assertRedirects(pkg_resp, reverse("servicios:paquetes"))
        created = Paquete.objects.get(nombre="Plan Quincenal Nuevo")
        self.assertEqual(created.cantidad_sesiones, 2)
        self.assertEqual(created.intervalo_dias, 15)
