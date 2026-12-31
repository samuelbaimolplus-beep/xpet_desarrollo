from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connections
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from core.roles import ROL_OPERADOR, asignar_rol

from finanzas.models import Caja, CuentaPorCobrar, MovimientoCaja, Pago, SesionCaja
from finanzas.operaciones import registrar_pago_cuenta
from propietarios.models import Mascota, Propietario
from servicios.models import Contratacion, Paquete, Promocion, Servicio, Sesion
from .forms import CitaForm
from .models import Atencion, Cita, DetalleAtencion, DetalleCita, EvaluacionIngreso
from .operaciones import cancelar_cita, crear_cita, registrar_atencion, validar_disponibilidad_cita


class AgendaAtencionesTests(TestCase):
    def setUp(self):
        self.owner = Propietario.objects.create(nombre="Ana", dni="agenda-1", telefono="70000001")
        self.pet = Mascota.objects.create(propietario=self.owner, nombre="Luna")
        self.service = Servicio.objects.create(nombre="Baño Agenda", precio=Decimal("80.00"), duracion_estimada=45)
        self.extra = Servicio.objects.create(nombre="Corte Agenda", precio=Decimal("60.00"), duracion_estimada=30)
        self.package = Paquete.objects.create(nombre="Plan agenda", modalidad=Paquete.SEMANAL,
            cantidad_sesiones=4, intervalo_dias=7, precio=Decimal("200.00"))
        self.package.servicios.add(self.service)
        self.base_day = timezone.localdate() + timedelta(days=2)
        self.when_day = self.base_day + timedelta(days=10)
        self.contract = Contratacion.objects.create(propietario=self.owner, mascota=self.pet, paquete=self.package,
            fecha_contratacion=self.base_day, fecha_referencia=self.base_day,
            precio_contratado=Decimal("200.00"), modalidad_contratada=Paquete.SEMANAL,
            intervalo_dias_contratado=7, estado=Contratacion.VIGENTE)
        self.session = Sesion.objects.create(contratacion=self.contract, numero_sesion=2)
        self.user = get_user_model().objects.create_user(username="agenda-op", password="Clave-segura-123")
        asignar_rol(self.user, ROL_OPERADOR)
        self.client.force_login(self.user)
        self.when = timezone.make_aware(
            datetime(self.when_day.year, self.when_day.month, self.when_day.day, 10, 0),
            timezone.get_current_timezone(),
        ).astimezone(dt_timezone.utc)

    def create_appointment(self, *, services=None, with_session=False, when=None):
        return crear_cita(mascota_id=self.pet.pk, fecha_hora=when or self.when,
            servicio_ids=[s.pk for s in (services or [self.service])],
            contratacion_id=self.contract.pk if with_session else None,
            sesion_id=self.session.pk if with_session else None)

    def test_reserva_guarda_detalles_y_no_consume_sesion(self):
        cita = self.create_appointment(with_session=True)
        self.assertEqual(cita.detalles.count(), 1)
        self.assertEqual(cita.detalles.get().precio_referencial, Decimal("80.00"))
        self.session.refresh_from_db()
        self.assertEqual(self.session.estado, Sesion.DISPONIBLE)

    def test_no_reserva_sesion_antes_de_intervalo_y_no_duplica_reserva(self):
        too_early = timezone.make_aware(
            datetime(self.base_day.year, self.base_day.month, self.base_day.day, 10, 0),
            timezone.get_current_timezone(),
        ).astimezone(dt_timezone.utc)
        with self.assertRaises(ValidationError):
            self.create_appointment(with_session=True, when=too_early)
        self.create_appointment(with_session=True)
        with self.assertRaises(ValidationError):
            self.create_appointment(with_session=True)

    def test_citas_con_margen_exactamente_de_cinco_minutos_se_permiten(self):
        first = self.create_appointment(when=self.when)
        second = self.create_appointment(when=self.when + timedelta(minutes=50))

        self.assertEqual(first.duracion_total_minutos, 45)
        self.assertEqual(second.fecha_hora, self.when + timedelta(minutes=50))

    def test_margen_de_cuatro_minutos_y_solapamiento_se_rechazan(self):
        self.create_appointment(when=self.when)

        with self.assertRaisesRegex(ValidationError, "5 minutos"):
            self.create_appointment(when=self.when + timedelta(minutes=49))
        with self.assertRaisesRegex(ValidationError, "se cruza"):
            self.create_appointment(when=self.when + timedelta(minutes=40))

    def test_cita_cancelada_libera_disponibilidad(self):
        first = self.create_appointment(when=self.when)
        cancelar_cita(cita_id=first.pk, ahora=self.when - timedelta(minutes=1))

        replacement = self.create_appointment(when=self.when)

        self.assertEqual(replacement.estado, Cita.PROGRAMADA)

    def test_cita_atendida_conserva_ocupacion_historica(self):
        first = self.create_appointment(when=self.when)
        first.estado = Cita.ATENDIDA
        first.save(update_fields=["estado"])

        with self.assertRaises(ValidationError):
            self.create_appointment(when=self.when + timedelta(minutes=49))

    def test_duracion_de_varios_servicios_se_suma_y_se_conserva(self):
        cita = self.create_appointment(services=[self.service, self.extra], when=self.when)
        details = {line.servicio_id: line for line in cita.detalles.all()}
        self.assertEqual(cita.duracion_total_minutos, 75)
        self.assertEqual(details[self.service.pk].duracion_estimada_minutos, 45)
        self.assertEqual(details[self.extra.pk].duracion_estimada_minutos, 30)

        self.service.duracion_estimada = 90
        self.service.save(update_fields=["duracion_estimada"])
        cita.refresh_from_db()

        self.assertEqual(cita.duracion_total_minutos, 75)
        self.assertEqual(cita.detalles.get(servicio=self.service).duracion_estimada_minutos, 45)

    def test_fecha_pasada_se_rechaza_en_la_operacion_y_en_el_formulario(self):
        past = timezone.now() - timedelta(minutes=1)
        with self.assertRaisesRegex(ValidationError, "pasados"):
            self.create_appointment(when=past)

        form = CitaForm(data={
            "mascota": self.pet.pk,
            "fecha_hora": timezone.localtime(past).strftime("%Y-%m-%dT%H:%M"),
            "servicios": [self.service.pk],
            "observaciones": "",
        })
        self.assertFalse(form.is_valid())
        self.assertIn("fecha_hora", form.errors)

    def test_duracion_historica_desconocida_no_se_inventa_y_bloquea_el_dia(self):
        legacy = Cita.objects.create(mascota=self.pet, fecha_hora=self.when)
        DetalleCita.objects.create(
            cita=legacy, servicio=self.service, precio_referencial=self.service.precio
        )
        self.assertIsNone(legacy.duracion_total_minutos)

        with self.assertRaisesRegex(ValidationError, "duración histórica desconocida"):
            self.create_appointment(when=self.when + timedelta(hours=2))

    def test_formulario_tambien_rechaza_solapamientos(self):
        occupied = self.create_appointment(when=self.when)
        next_time = timezone.localtime(self.when + timedelta(minutes=49))
        form = CitaForm(data={
            "mascota": self.pet.pk,
            "fecha_hora": next_time.strftime("%Y-%m-%dT%H:%M"),
            "servicios": [self.service.pk],
            "observaciones": "",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("fecha_hora", form.errors)
        self.assertIn(f"cita #{occupied.pk}", str(form.errors["fecha_hora"]))
        self.assertIn(self.pet.nombre, str(form.errors["fecha_hora"]))

    def test_disponibilidad_muestra_hueco_que_admite_duracion_y_verifica_hora_manual(self):
        self.create_appointment(when=self.when)
        self.create_appointment(when=self.when + timedelta(hours=2))
        selected_date = timezone.localdate(self.when)
        response = self.client.get(
            reverse("agenda:cita_disponibilidad"),
            {
                "fecha": selected_date.isoformat(),
                "servicio": [str(self.service.pk)],
            },
        )

        self.assertEqual(response.status_code, 200)
        gap = response.json()["intervalos_libres"][0]
        self.assertEqual(gap["duracion_minutos"], 65)
        self.assertTrue(gap["admite_cita"])
        self.assertEqual(
            gap["inicio_sugerido"],
            timezone.localtime(self.when + timedelta(minutes=50)).strftime("%H:%M"),
        )
        self.assertEqual(gap["ultimo_inicio"], timezone.localtime(self.when + timedelta(minutes=70)).strftime("%H:%M"))

        valid_response = self.client.get(
            reverse("agenda:cita_disponibilidad"),
            {
                "fecha": selected_date.isoformat(),
                "servicio": [str(self.service.pk)],
                "hora": gap["inicio_sugerido"],
            },
        )
        self.assertTrue(valid_response.json()["hora_valida"])

        conflict_response = self.client.get(
            reverse("agenda:cita_disponibilidad"),
            {
                "fecha": selected_date.isoformat(),
                "servicio": [str(self.service.pk)],
                "hora": timezone.localtime(self.when + timedelta(minutes=10)).strftime("%H:%M"),
            },
        )
        self.assertFalse(conflict_response.json()["hora_valida"])
        self.assertIn("cita #", conflict_response.json()["mensaje_hora"])
        self.assertIn(self.pet.nombre, conflict_response.json()["mensaje_hora"])

    def test_disponibilidad_no_ofrece_hueco_insuficiente_ni_omite_margen_de_cinco_minutos(self):
        self.create_appointment(when=self.when)
        self.create_appointment(when=self.when + timedelta(minutes=95))
        response = self.client.get(
            reverse("agenda:cita_disponibilidad"),
            {
                "fecha": timezone.localdate(self.when).isoformat(),
                "servicio": [str(self.service.pk)],
            },
        )

        short_gap = response.json()["intervalos_libres"][0]
        self.assertEqual(short_gap["duracion_minutos"], 40)
        self.assertFalse(short_gap["admite_cita"])
        self.assertIsNone(short_gap["inicio_sugerido"])

    def test_disponibilidad_respeta_margen_exacto_de_cinco_minutos(self):
        self.create_appointment(when=self.when)
        self.create_appointment(when=self.when + timedelta(minutes=50))
        exact_margin_response = self.client.get(
            reverse("agenda:cita_disponibilidad"),
            {
                "fecha": timezone.localdate(self.when).isoformat(),
                "servicio": [str(self.service.pk)],
            },
        )
        self.assertEqual(exact_margin_response.status_code, 200)
        self.assertEqual(exact_margin_response.json()["intervalos_libres"], [])

    def test_disponibilidad_cita_cancelada_libera_y_atendida_ocupa_horario(self):
        cancelled = self.create_appointment(when=self.when)
        cancelada = cancelar_cita(cita_id=cancelled.pk, ahora=self.when - timedelta(minutes=1))
        attended = self.create_appointment(when=self.when + timedelta(hours=2))
        attended.estado = Cita.ATENDIDA
        attended.save(update_fields=["estado"])

        response = self.client.get(
            reverse("agenda:cita_disponibilidad"),
            {
                "fecha": timezone.localdate(self.when).isoformat(),
                "servicio": [str(self.service.pk)],
            },
        )
        by_id = {appointment["id"]: appointment for appointment in response.json()["citas"]}

        self.assertEqual(cancelada.estado, Cita.CANCELADA)
        self.assertFalse(by_id[cancelled.pk]["ocupa_horario"])
        self.assertTrue(by_id[attended.pk]["ocupa_horario"])

    def test_disponibilidad_bloquea_sugerencias_con_duracion_historica_desconocida(self):
        legacy = Cita.objects.create(mascota=self.pet, fecha_hora=self.when)
        DetalleCita.objects.create(
            cita=legacy,
            servicio=self.service,
            precio_referencial=self.service.precio,
        )
        response = self.client.get(
            reverse("agenda:cita_disponibilidad"),
            {
                "fecha": timezone.localdate(self.when).isoformat(),
                "servicio": [str(self.service.pk)],
            },
        )

        self.assertTrue(response.json()["duracion_desconocida"])
        self.assertEqual(response.json()["intervalos_libres"], [])

    def test_cancelacion_antes_conserva_y_desde_hora_cita_pierde_sesion(self):
        early = self.create_appointment(with_session=True)
        cancelar_cita(cita_id=early.pk, ahora=self.when - timedelta(minutes=1))
        self.session.refresh_from_db()
        self.assertEqual(self.session.estado, Sesion.DISPONIBLE)
        later = self.create_appointment(with_session=True)
        cancelar_cita(cita_id=later.pk, ahora=self.when)
        self.session.refresh_from_db()
        self.assertEqual(self.session.estado, Sesion.PERDIDA)
        self.assertEqual(self.session.fecha_perdida, self.when.date())

    def test_atencion_paquete_consume_sesion_una_vez_y_registra_evaluacion(self):
        cita = self.create_appointment(with_session=True)
        attention = registrar_atencion(cita_id=cita.pk,
            cobertura_por_servicio={str(self.service.pk): DetalleAtencion.PAQUETE},
            evaluacion={"pulgas": True, "observaciones": "Revisado"}, fecha=self.when)
        self.assertEqual(attention.detalles.get().importe_final, Decimal("0.00"))
        self.assertEqual(attention.sesion_id, self.session.pk)
        self.assertEqual(attention.evaluacion_ingreso.pulgas, True)
        self.assertFalse(CuentaPorCobrar.objects.filter(atencion=attention).exists())
        self.session.refresh_from_db()
        self.assertEqual(self.session.estado, Sesion.UTILIZADA)
        self.assertEqual(cita.__class__.objects.get(pk=cita.pk).estado, Cita.ATENDIDA)
        with self.assertRaises(ValidationError):
            registrar_atencion(cita_id=cita.pk, cobertura_por_servicio={str(self.service.pk): DetalleAtencion.PAQUETE}, fecha=self.when)

    def test_servicio_individual_crea_cuenta_y_acepta_abonos(self):
        cita = self.create_appointment(services=[self.extra])
        attention = registrar_atencion(
            cita_id=cita.pk,
            cobertura_por_servicio={str(self.extra.pk): DetalleAtencion.INDIVIDUAL},
            importe_total_sesion=Decimal("60.00"),
            fecha=self.when,
        )
        account = CuentaPorCobrar.objects.get(atencion=attention)
        self.assertEqual(account.importe_total, Decimal("60.00"))
        self.assertEqual(attention.detalles.get().importe_final, Decimal("0.00"))
        box = Caja.objects.create(nombre="Caja agenda test")
        cash = SesionCaja.objects.create(caja=box, saldo_inicial=Decimal("0.00"))
        payment = registrar_pago_cuenta(cuenta_id=account.pk, importe=Decimal("20.00"), medios=[{"medio":"EFECTIVO", "importe":Decimal("20.00")}],
            sesion_caja_id=cash.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        account.refresh_from_db()
        self.assertEqual(payment.cuenta_por_cobrar_id, account.pk)
        self.assertEqual(account.importe_pagado, Decimal("20.00"))
        self.assertEqual(account.saldo_pendiente, Decimal("40.00"))
        self.assertEqual(payment.detalles_medio.get().movimiento_caja.importe, Decimal("20.00"))
        self.assertEqual(MovimientoCaja.objects.filter(detalle_pago_medio__pago=payment).count(), 1)

    def test_atencion_pago_parcial_distribuido_y_segundo_pago_cancela_saldo(self):
        cita = self.create_appointment(services=[self.extra])
        attention = registrar_atencion(
            cita_id=cita.pk,
            cobertura_por_servicio={str(self.extra.pk): DetalleAtencion.INDIVIDUAL},
            importe_total_sesion=Decimal("300.00"),
            fecha=self.when,
        )
        account = CuentaPorCobrar.objects.get(atencion=attention)
        self.assertEqual(CuentaPorCobrar.objects.filter(atencion=attention).count(), 1)
        self.assertEqual(account.importe_total, Decimal("300.00"))

        box = Caja.objects.create(nombre="Caja pagos atención")
        cash = SesionCaja.objects.create(caja=box, saldo_inicial=Decimal("0.00"))
        form_page = self.client.get(reverse("finanzas:pago_cuenta", args=[account.pk]))
        self.assertContains(form_page, "Saldo pendiente")
        self.assertContains(form_page, "Total distribuido")
        self.assertContains(form_page, "Agregar medio")
        self.assertContains(form_page, "Eliminar")
        self.assertNotContains(form_page, "Delete")

        response = self.client.post(reverse("finanzas:pago_cuenta", args=[account.pk]), {
            "importe": "180.00",
            "sesion_caja": cash.pk,
            "idempotencia": str(uuid.uuid4()),
            "medios-TOTAL_FORMS": "2",
            "medios-INITIAL_FORMS": "0",
            "medios-MIN_NUM_FORMS": "1",
            "medios-MAX_NUM_FORMS": "1000",
            "medios-0-medio": "EFECTIVO",
            "medios-0-importe": "100.00",
            "medios-1-medio": "QR",
            "medios-1-importe": "80.00",
        })
        self.assertEqual(response.status_code, 302)
        first = Pago.objects.get(cuenta_por_cobrar=account)
        account.refresh_from_db()
        self.assertEqual(account.importe_pagado, Decimal("180.00"))
        self.assertEqual(account.saldo_pendiente, Decimal("120.00"))
        self.assertEqual(account.estado, CuentaPorCobrar.PENDIENTE)
        self.assertEqual(first.detalles_medio.count(), 2)
        for detail in first.detalles_medio.all():
            movement = detail.movimiento_caja
            self.assertEqual(movement.tipo_movimiento, MovimientoCaja.INGRESO)
            self.assertEqual(movement.detalle_pago_medio_id, detail.pk)
            self.assertEqual(movement.importe, detail.importe)
            self.assertEqual(movement.medio, detail.medio)
            self.assertEqual(movement.responsable, self.user)

        payment_page = self.client.get(reverse("finanzas:pago_detalle", args=[first.pk]))
        self.assertContains(payment_page, "Ingreso #")
        self.assertContains(payment_page, "Sesión #")
        session_page = self.client.get(reverse("finanzas:sesion_detalle", args=[cash.pk]))
        self.assertContains(session_page, f"<td>{self.user.username}</td>")
        account_page = self.client.get(reverse("finanzas:cuenta_detalle", args=[account.pk]))
        self.assertContains(account_page, "Importe total")
        self.assertContains(account_page, "Importe pagado")
        self.assertContains(account_page, "Saldo pendiente")
        self.assertContains(account_page, "Historial de pagos")
        self.assertContains(account_page, "Efectivo: Bs 100,00")
        self.assertContains(account_page, "QR: Bs 80,00")

        second = registrar_pago_cuenta(
            cuenta_id=account.pk,
            importe=Decimal("120.00"),
            medios=[{"medio": "QR", "importe": Decimal("120.00")}],
            sesion_caja_id=cash.pk,
            idempotencia=uuid.uuid4(),
            responsable=self.user,
        )
        account.refresh_from_db()
        self.assertEqual(account.importe_pagado, Decimal("300.00"))
        self.assertEqual(account.saldo_pendiente, Decimal("0.00"))
        self.assertEqual(account.estado, CuentaPorCobrar.PAGADA)
        self.assertEqual(account.pagos.count(), 2)
        self.assertEqual(cash.movimientos.count(), 3)
        self.assertEqual(
            MovimientoCaja.objects.filter(detalle_pago_medio__pago__cuenta_por_cobrar=account).count(),
            3,
        )
        for detail in second.detalles_medio.all():
            self.assertEqual(detail.movimiento_caja.detalle_pago_medio_id, detail.pk)
        paid_page = self.client.get(reverse("finanzas:cuenta_detalle", args=[account.pk]))
        self.assertNotContains(paid_page, "Registrar pago")

    def test_pago_atencion_rechaza_distribucion_importes_invalidos_y_sobrepago(self):
        cita = self.create_appointment(services=[self.extra])
        attention = registrar_atencion(
            cita_id=cita.pk,
            cobertura_por_servicio={str(self.extra.pk): DetalleAtencion.INDIVIDUAL},
            importe_total_sesion=Decimal("300.00"),
            fecha=self.when,
        )
        account = CuentaPorCobrar.objects.get(atencion=attention)
        box = Caja.objects.create(nombre="Caja pagos inválidos")
        cash = SesionCaja.objects.create(caja=box, saldo_inicial=Decimal("0.00"))
        invalid_payments = [
            (Decimal("180.00"), [{"medio": "EFECTIVO", "importe": Decimal("100.00")}, {"medio": "QR", "importe": Decimal("79.00")}]),
            (Decimal("301.00"), [{"medio": "EFECTIVO", "importe": Decimal("301.00")}]),
            (Decimal("0.00"), [{"medio": "EFECTIVO", "importe": Decimal("0.00")}]),
            (Decimal("-1.00"), [{"medio": "EFECTIVO", "importe": Decimal("-1.00")}]),
            (Decimal("1.001"), [{"medio": "EFECTIVO", "importe": Decimal("1.001")}]),
            ("importe-inválido", [{"medio": "EFECTIVO", "importe": Decimal("1.00")}]),
        ]
        for amount, methods in invalid_payments:
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                registrar_pago_cuenta(
                    cuenta_id=account.pk,
                    importe=amount,
                    medios=methods,
                    sesion_caja_id=cash.pk,
                    idempotencia=uuid.uuid4(),
                    responsable=self.user,
                )
        response = self.client.post(reverse("finanzas:pago_cuenta", args=[account.pk]), {
            "importe": "180.00",
            "sesion_caja": cash.pk,
            "idempotencia": str(uuid.uuid4()),
            "medios-TOTAL_FORMS": "2",
            "medios-INITIAL_FORMS": "0",
            "medios-MIN_NUM_FORMS": "1",
            "medios-MAX_NUM_FORMS": "1000",
            "medios-0-medio": "EFECTIVO",
            "medios-0-importe": "100.00",
            "medios-1-medio": "QR",
            "medios-1-importe": "79.00",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "La suma de medios debe coincidir exactamente con el importe del pago.")
        response = self.client.post(reverse("finanzas:pago_cuenta", args=[account.pk]), {
            "importe": "301.00",
            "sesion_caja": cash.pk,
            "idempotencia": str(uuid.uuid4()),
            "medios-TOTAL_FORMS": "1",
            "medios-INITIAL_FORMS": "0",
            "medios-MIN_NUM_FORMS": "1",
            "medios-MAX_NUM_FORMS": "1000",
            "medios-0-medio": "EFECTIVO",
            "medios-0-importe": "301.00",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "El pago no puede superar el saldo pendiente de Bs 300.00.")
        self.assertEqual(Pago.objects.filter(cuenta_por_cobrar=account).count(), 0)
        self.assertEqual(MovimientoCaja.objects.filter(sesion=cash).count(), 0)
        account.refresh_from_db()
        self.assertEqual(account.saldo_pendiente, Decimal("300.00"))

    def test_atencion_mixta_consumo_de_paquete_y_cuenta_saldada_en_abonos(self):
        cita = self.create_appointment(services=[self.service, self.extra], with_session=True)
        attention = registrar_atencion(cita_id=cita.pk,
            cobertura_por_servicio={str(self.service.pk): DetalleAtencion.PAQUETE,
                                    str(self.extra.pk): DetalleAtencion.INDIVIDUAL},
            importe_total_sesion=Decimal("60.00"), fecha=self.when)
        account = CuentaPorCobrar.objects.get(atencion=attention)
        self.assertEqual(account.importe_total, Decimal("60.00"))
        self.assertEqual(attention.detalles.get(servicio=self.service).importe_final, Decimal("0.00"))
        self.assertEqual(attention.detalles.get(servicio=self.extra).importe_final, Decimal("0.00"))
        self.session.refresh_from_db()
        self.assertEqual(self.session.estado, Sesion.UTILIZADA)
        box = Caja.objects.create(nombre="Caja atención mixta")
        cash = SesionCaja.objects.create(caja=box, saldo_inicial=Decimal("0.00"))
        first = registrar_pago_cuenta(cuenta_id=account.pk, importe=Decimal("25.00"),
            medios=[{"medio": "EFECTIVO", "importe": Decimal("10.00")}, {"medio": "QR", "importe": Decimal("15.00")}],
            sesion_caja_id=cash.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        second = registrar_pago_cuenta(cuenta_id=account.pk, importe=Decimal("35.00"),
            medios=[{"medio": "QR", "importe": Decimal("35.00")}],
            sesion_caja_id=cash.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        account.refresh_from_db()
        self.assertEqual(account.estado, CuentaPorCobrar.PAGADA)
        self.assertEqual(account.saldo_pendiente, Decimal("0.00"))
        self.assertEqual(account.pagos.count(), 2)
        self.assertEqual(sum(p.importe for p in (first, second)), account.importe_total)
        self.assertEqual(cash.movimientos.count(), 3)

    def test_promocion_exige_servicio_vigente_y_registra_importe_manual(self):
        promo = Promocion.objects.create(
            nombre="Oferta agenda",
            tipo_promocion="2x1",
            fecha_inicio=self.when_day - timedelta(days=5),
            fecha_fin=self.when_day + timedelta(days=5),
        )
        promo.servicios.add(self.extra)
        cita = self.create_appointment(services=[self.extra])
        attention = registrar_atencion(cita_id=cita.pk, promocion_id=promo.pk,
            cobertura_por_servicio={str(self.extra.pk): DetalleAtencion.PROMOCION},
            importe_total_sesion=Decimal("35.00"), fecha=self.when)
        self.assertEqual(attention.detalles.get().importe_final, Decimal("0.00"))
        self.assertEqual(CuentaPorCobrar.objects.get(atencion=attention).importe_total, Decimal("35.00"))

    def test_importe_total_sesion_con_varios_servicios_no_suma_precios_individuales(self):
        discounted_service = Servicio.objects.create(
            nombre="Baño con importe acordado", precio=Decimal("200.00"), duracion_estimada=45
        )
        cita = self.create_appointment(services=[discounted_service, self.extra])
        with patch("django.utils.timezone.now", return_value=self.when):
            form_page = self.client.get(reverse("agenda:atencion_nueva", args=[cita.pk]))
            self.assertContains(form_page, 'name="importe_total_sesion"')
            self.assertNotContains(form_page, f'name="importe_{discounted_service.pk}"')
            self.assertNotContains(form_page, f'name="importe_{self.extra.pk}"')
            response = self.client.post(reverse("agenda:atencion_nueva", args=[cita.pk]), {
                "promocion": "",
                f"cobertura_{discounted_service.pk}": DetalleAtencion.INDIVIDUAL,
                f"cobertura_{self.extra.pk}": DetalleAtencion.INDIVIDUAL,
                "importe_total_sesion": "180.00",
                "observaciones": "",
                "evaluacion_observaciones": "",
            })

        self.assertEqual(response.status_code, 302)
        attention = Atencion.objects.get(cita=cita)
        details = list(attention.detalles.order_by("servicio_id"))
        account = CuentaPorCobrar.objects.get(atencion=attention)
        list_prices_total = sum(line.precio_lista for line in details)

        self.assertIsNone(attention.promocion_id)
        self.assertEqual(len(details), 2)
        self.assertEqual({line.cobertura for line in details}, {DetalleAtencion.INDIVIDUAL})
        self.assertEqual(
            {line.servicio_id: line.precio_lista for line in details},
            {discounted_service.pk: Decimal("200.00"), self.extra.pk: Decimal("60.00")},
        )
        self.assertEqual(list_prices_total, Decimal("260.00"))
        self.assertEqual({line.importe_final for line in details}, {Decimal("0.00")})
        self.assertEqual(account.importe_total, Decimal("180.00"))
        self.assertEqual(CuentaPorCobrar.objects.filter(atencion=attention).count(), 1)
        self.assertEqual(account.saldo_pendiente, Decimal("180.00"))
        self.assertEqual(account.importe_pagado, Decimal("0.00"))
        self.assertEqual(account.pagos.count(), 0)
        detail_page = self.client.get(reverse("agenda:atencion_detalle", args=[attention.pk]))
        self.assertContains(detail_page, "Importe total de la sesión Bs 180,00")
        self.assertNotContains(detail_page, "Precio lista")

    def test_cobertura_solo_paquete_rechaza_cobro_adicional_y_no_crea_atencion(self):
        cita = self.create_appointment(with_session=True)

        with self.assertRaises(ValidationError):
            registrar_atencion(
                cita_id=cita.pk,
                cobertura_por_servicio={str(self.service.pk): DetalleAtencion.PAQUETE},
                importe_total_sesion=Decimal("10.00"),
                fecha=self.when,
            )

        self.assertFalse(Atencion.objects.filter(cita=cita).exists())
        self.assertFalse(CuentaPorCobrar.objects.filter(atencion__cita=cita).exists())

    def test_servicios_no_cubiertos_exigen_un_solo_total_de_sesion(self):
        cita = self.create_appointment()

        with patch("django.utils.timezone.now", return_value=self.when):
            response = self.client.post(reverse("agenda:atencion_nueva", args=[cita.pk]), {
                "promocion": "",
                f"cobertura_{self.service.pk}": DetalleAtencion.INDIVIDUAL,
                "importe_total_sesion": "",
                "observaciones": "",
                "evaluacion_observaciones": "",
            })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registra el importe total acordado para la sesión de atención.")
        self.assertFalse(Atencion.objects.filter(cita=cita).exists())
        self.assertFalse(CuentaPorCobrar.objects.filter(atencion__cita=cita).exists())

    def test_no_permite_marcar_atendida_cita_futura_hoy_no_iniciada_ni_cancelada(self):
        zona = timezone.get_current_timezone()
        now_1300 = timezone.make_aware(datetime(2026, 12, 30, 13, 0, 0), zona)
        today_1400 = timezone.make_aware(datetime(2026, 12, 30, 14, 0, 0), zona)
        tomorrow_0900 = timezone.make_aware(datetime(2026, 12, 31, 9, 0, 0), zona)

        # Contract & session eligible for both dates on a separate pet
        other_pet = Mascota.objects.create(propietario=self.owner, nombre="Max")
        contract = Contratacion.objects.create(
            propietario=self.owner,
            mascota=other_pet,
            paquete=self.package,
            fecha_contratacion=date(2026, 12, 1),
            fecha_referencia=date(2026, 12, 1),
            precio_contratado=Decimal("200.00"),
            modalidad_contratada=Paquete.SEMANAL,
            intervalo_dias_contratado=7,
            estado=Contratacion.VIGENTE,
        )
        session = Sesion.objects.create(contratacion=contract, numero_sesion=1)

        with patch("django.utils.timezone.now", return_value=now_1300):
            future_cita = crear_cita(
                mascota_id=other_pet.pk,
                fecha_hora=tomorrow_0900,
                servicio_ids=[self.service.pk],
                contratacion_id=contract.pk,
                sesion_id=session.pk,
            )
            later_today_cita = crear_cita(
                mascota_id=self.pet.pk,
                fecha_hora=today_1400,
                servicio_ids=[self.extra.pk],
            )

            # 1. Future appointment (31/12 09:00 at 30/12 13:00): rejected in business logic, model, and direct POST
            with self.assertRaisesRegex(ValidationError, "cita futura"):
                registrar_atencion(
                    cita_id=future_cita.pk,
                    cobertura_por_servicio={str(self.service.pk): DetalleAtencion.PAQUETE},
                )
            future_cita.estado = Cita.ATENDIDA
            with self.assertRaises(ValidationError) as model_ctx:
                future_cita.full_clean()
            self.assertIn("estado", model_ctx.exception.message_dict)
            future_cita.refresh_from_db()

            post_future = self.client.post(reverse("agenda:atencion_nueva", args=[future_cita.pk]), {
                "promocion": "",
                f"cobertura_{self.service.pk}": DetalleAtencion.PAQUETE,
                "importe_total_sesion": "",
                "observaciones": "",
                "evaluacion_observaciones": "",
            })
            self.assertEqual(post_future.status_code, 200)
            self.assertContains(post_future, "No se puede registrar la atención de una cita futura.")

            # 2. Later today (30/12 14:00 at 30/12 13:00): rejected in business logic and direct POST
            with self.assertRaisesRegex(ValidationError, "cita futura"):
                registrar_atencion(
                    cita_id=later_today_cita.pk,
                    cobertura_por_servicio={str(self.extra.pk): DetalleAtencion.INDIVIDUAL},
                    importe_total_sesion=Decimal("60.00"),
                )
            post_today_early = self.client.post(reverse("agenda:atencion_nueva", args=[later_today_cita.pk]), {
                "promocion": "",
                f"cobertura_{self.extra.pk}": DetalleAtencion.INDIVIDUAL,
                "importe_total_sesion": "60.00",
                "observaciones": "",
                "evaluacion_observaciones": "",
            })
            self.assertEqual(post_today_early.status_code, 200)
            self.assertContains(post_today_early, "No se puede registrar la atención de una cita futura.")

            # 6. Verify ZERO side effects from invalid attempts
            future_cita.refresh_from_db()
            later_today_cita.refresh_from_db()
            session.refresh_from_db()
            self.assertEqual(future_cita.estado, Cita.PROGRAMADA)
            self.assertEqual(later_today_cita.estado, Cita.PROGRAMADA)
            self.assertEqual(session.estado, Sesion.DISPONIBLE)
            self.assertEqual(Atencion.objects.count(), 0)
            self.assertEqual(DetalleAtencion.objects.count(), 0)
            self.assertEqual(EvaluacionIngreso.objects.count(), 0)
            self.assertEqual(CuentaPorCobrar.objects.count(), 0)

            # Future appointment CAN still be cancelled normally (preserves session)
            cancelar_cita(cita_id=future_cita.pk, ahora=now_1300)
            future_cita.refresh_from_db()
            session.refresh_from_db()
            self.assertEqual(future_cita.estado, Cita.CANCELADA)
            self.assertEqual(session.estado, Sesion.DISPONIBLE)

        # 3 & 4. Once scheduled time arrives (30/12 14:00):
        with patch("django.utils.timezone.now", return_value=today_1400):
            # 4. Cancelled appointment still cannot transition to ATENDIDA (logic + direct POST + model)
            with self.assertRaisesRegex(ValidationError, "cancelada"):
                registrar_atencion(
                    cita_id=future_cita.pk,
                    cobertura_por_servicio={str(self.service.pk): DetalleAtencion.INDIVIDUAL},
                    importe_total_sesion=Decimal("80.00"),
                )
            post_cancelled = self.client.post(reverse("agenda:atencion_nueva", args=[future_cita.pk]), {
                "promocion": "",
                f"cobertura_{self.service.pk}": DetalleAtencion.INDIVIDUAL,
                "importe_total_sesion": "80.00",
                "observaciones": "",
                "evaluacion_observaciones": "",
            })
            self.assertEqual(post_cancelled.status_code, 200)
            self.assertContains(post_cancelled, "Una cita cancelada no puede marcarse como atendida.")
            self.assertEqual(Atencion.objects.count(), 0)

            # 3. Appointment whose scheduled time has arrived CAN be attended normally
            post_ready = self.client.post(reverse("agenda:atencion_nueva", args=[later_today_cita.pk]), {
                "promocion": "",
                f"cobertura_{self.extra.pk}": DetalleAtencion.INDIVIDUAL,
                "importe_total_sesion": "60.00",
                "observaciones": "Atendida en hora",
                "evaluacion_observaciones": "",
            })
            self.assertEqual(post_ready.status_code, 302)
            later_today_cita.refresh_from_db()
            self.assertEqual(later_today_cita.estado, Cita.ATENDIDA)
            self.assertEqual(Atencion.objects.count(), 1)
            self.assertEqual(CuentaPorCobrar.objects.count(), 1)

    def test_interfaz_citas_atenciones_y_registro(self):
        self.assertEqual(self.client.get(reverse("agenda:citas")).status_code, 200)
        self.assertEqual(self.client.get(reverse("agenda:atenciones")).status_code, 200)
        response = self.client.post(
            reverse("agenda:cita_nueva"),
            {
                "mascota": self.pet.pk,
                "fecha_hora": timezone.localtime(self.when).strftime("%Y-%m-%dT%H:%M"),
                "servicios": [self.service.pk],
                "observaciones": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Cita.objects.count(), 1)

    def test_agenda_diaria_filtra_por_fecha_y_muestra_navegacion(self):
        first = self.create_appointment(when=self.when)
        other_day = self.create_appointment(when=self.when + timedelta(days=1))

        response = self.client.get(reverse("agenda:citas"), {
            "vista": "dia", "fecha": self.when_day.isoformat(), "estado": "todas",
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual([c.pk for c in response.context["appointments"]], [first.pk])
        self.assertContains(response, "Fin estimado: 10:45")
        self.assertContains(response, "Día siguiente")
        self.assertContains(response, (self.when_day + timedelta(days=1)).isoformat())
        self.assertNotContains(response, f"Cita #{other_day.pk}")

    def test_agenda_semanal_muestra_siete_dias_y_selecciona_fecha(self):
        cita = self.create_appointment(when=self.when)

        response = self.client.get(reverse("agenda:citas"), {
            "vista": "semana", "fecha": self.when_day.isoformat(),
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["week_days"]), 7)
        selected = [day for day in response.context["week_days"] if day["is_selected"]]
        self.assertEqual(selected[0]["date"], self.when_day)
        self.assertEqual([item.pk for item in selected[0]["appointments"]], [cita.pk])
        self.assertContains(response, "Semana siguiente")

    def test_agenda_filtros_estados_y_busqueda_se_conservan(self):
        scheduled = self.create_appointment(when=self.when)
        cancelled = self.create_appointment(services=[self.extra], when=self.when + timedelta(minutes=50))
        cancelar_cita(cita_id=cancelled.pk, ahora=self.when)

        response = self.client.get(reverse("agenda:citas"), {
            "vista": "dia", "fecha": self.when_day.isoformat(), "estado": Cita.CANCELADA, "q": "Corte Agenda",
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual([c.pk for c in response.context["appointments"]], [cancelled.pk])
        self.assertNotContains(response, "Registrar atención")
        self.assertNotIn(scheduled.pk, [c.pk for c in response.context["appointments"]])

    def test_nueva_cita_precarga_la_fecha_seleccionada_y_pide_hora_acordada(self):
        prefill_day = self.when_day - timedelta(days=1)
        page = self.client.get(reverse("agenda:cita_nueva"), {"fecha": prefill_day.isoformat()})
        self.assertEqual(page.context["form"].initial["fecha_reserva"], prefill_day)
        self.assertContains(page, 'name="fecha_reserva"')
        self.assertContains(page, f'value="{prefill_day:%d/%m/%Y}"')
        self.assertContains(page, "novalidate")
        self.assertNotContains(page, 'type="date"')
        self.assertNotContains(page, 'type="time"')

        response = self.client.post(reverse("agenda:cita_nueva"), {
            "mascota": self.pet.pk,
            "fecha_reserva": self.when_day.strftime("%d/%m/%Y"),
            "hora_reserva": "16:00",
            "servicios": [self.service.pk],
            "observaciones": "",
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(Cita.objects.count(), 1)

    def test_post_cita_nueva_rechaza_horarios_pasados_y_conflictivos_sin_guardar(self):
        existing = self.create_appointment(when=self.when)
        past_local = timezone.localtime(timezone.now() - timedelta(minutes=15))

        past_response = self.client.post(reverse("agenda:cita_nueva"), {
            "mascota": self.pet.pk,
            "fecha_reserva": past_local.strftime("%d/%m/%Y"),
            "hora_reserva": past_local.strftime("%H:%M"),
            "servicios": [self.service.pk],
            "observaciones": "",
        })
        self.assertEqual(past_response.status_code, 200)
        self.assertContains(past_response, "No se pueden reservar citas en fechas u horarios pasados.")
        self.assertEqual(Cita.objects.count(), 1)

        conflict_local = timezone.localtime(self.when + timedelta(minutes=49))
        conflict_response = self.client.post(reverse("agenda:cita_nueva"), {
            "mascota": self.pet.pk,
            "fecha_reserva": conflict_local.strftime("%d/%m/%Y"),
            "hora_reserva": conflict_local.strftime("%H:%M"),
            "servicios": [self.service.pk],
            "observaciones": "",
        })
        self.assertEqual(conflict_response.status_code, 200)
        self.assertContains(conflict_response, f"cita #{existing.pk}")
        self.assertEqual(Cita.objects.count(), 1)

    def test_disponibilidad_advierte_fecha_pasada_y_hora_pasada_sin_servicios(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        past_date_response = self.client.get(
            reverse("agenda:cita_disponibilidad"),
            {"fecha": yesterday.isoformat()},
        )
        self.assertEqual(past_date_response.status_code, 200)
        self.assertTrue(past_date_response.json()["fecha_pasada"])

        past_time_response = self.client.get(
            reverse("agenda:cita_disponibilidad"),
            {"fecha": yesterday.isoformat(), "hora": "10:00"},
        )
        self.assertEqual(past_time_response.status_code, 200)
        self.assertFalse(past_time_response.json()["hora_valida"])
        self.assertIn("pasados", past_time_response.json()["mensaje_hora"])

    def test_validacion_rechaza_instante_exacto_y_modelo_cita_clean_rechaza_pasado(self):
        now = timezone.now()
        with self.assertRaisesRegex(ValidationError, "pasados"):
            validar_disponibilidad_cita(fecha_hora=now, duracion_minutos=30, ahora=now)

        past_cita = Cita(mascota=self.pet, fecha_hora=now - timedelta(minutes=5))
        with self.assertRaises(ValidationError) as ctx:
            past_cita.full_clean()
        self.assertIn("fecha_hora", ctx.exception.message_dict)

    def test_formulario_rechaza_fecha_pasada_incluso_sin_servicios_ni_hora(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        form = CitaForm(data={
            "mascota": self.pet.pk,
            "fecha_reserva": yesterday.strftime("%d/%m/%Y"),
            "hora_reserva": "",
        })
        self.assertFalse(form.is_valid())
        self.assertIn("fecha_reserva", form.errors)
        self.assertIn("pasados", " ".join(form.errors["fecha_reserva"]))

    def test_escenario_controlado_1458_rechaza_pasados_en_curso_solapados_y_margen_sin_js(self):
        zona = timezone.get_current_timezone()
        controlled_now = timezone.make_aware(datetime(2026, 12, 30, 14, 58, 0), zona)
        long_service = Servicio.objects.create(
            nombre="Baño completo", precio=Decimal("120.00"), duracion_estimada=200
        )
        one_hour_service = Servicio.objects.create(
            nombre="Corte 60 min", precio=Decimal("70.00"), duracion_estimada=60
        )

        # Case 2 (isolated from overlap): start 14:30 already passed at 14:58, even though end 15:30 has not.
        with patch("django.utils.timezone.now", return_value=controlled_now):
            with self.assertRaisesRegex(ValidationError, "pasados"):
                crear_cita(
                    mascota_id=self.pet.pk,
                    fecha_hora=timezone.make_aware(datetime(2026, 12, 30, 14, 30, 0), zona),
                    servicio_ids=[one_hour_service.pk],
                )
            in_progress_post = self.client.post(reverse("agenda:cita_nueva"), {
                "mascota": self.pet.pk,
                "fecha_reserva": "30/12/2026",
                "hora_reserva": "14:30",
                "servicios": [one_hour_service.pk],
                "observaciones": "",
            })
            self.assertEqual(in_progress_post.status_code, 200)
            self.assertContains(in_progress_post, "No se pueden reservar citas en fechas u horarios pasados.")
            self.assertEqual(Cita.objects.count(), 0)

        # Existing attended appointment 14:00-17:20 (200 min)
        attended = Cita.objects.create(
            mascota=self.pet,
            fecha_hora=timezone.make_aware(datetime(2026, 12, 30, 14, 0, 0), zona),
            estado=Cita.ATENDIDA,
        )
        DetalleCita.objects.create(
            cita=attended,
            servicio=long_service,
            precio_referencial=long_service.precio,
            duracion_estimada_minutos=200,
        )

        with patch("django.utils.timezone.now", return_value=controlled_now):
            # Case 1: 14:00 when current time is 14:58 -> rejected (operation + direct POST)
            with self.assertRaisesRegex(ValidationError, "pasados"):
                crear_cita(
                    mascota_id=self.pet.pk,
                    fecha_hora=timezone.make_aware(datetime(2026, 12, 30, 14, 0, 0), zona),
                    servicio_ids=[self.service.pk],
                )
            past_post = self.client.post(reverse("agenda:cita_nueva"), {
                "mascota": self.pet.pk,
                "fecha_reserva": "30/12/2026",
                "hora_reserva": "14:00",
                "servicios": [self.service.pk],
                "observaciones": "",
            })
            self.assertEqual(past_post.status_code, 200)
            self.assertContains(past_post, "No se pueden reservar citas en fechas u horarios pasados.")
            self.assertEqual(Cita.objects.count(), 1)

            # Case 3: 16:00 overlaps attended appointment 14:00-17:20 -> rejected (operation + direct POST)
            with self.assertRaisesRegex(ValidationError, f"cita #{attended.pk}"):
                crear_cita(
                    mascota_id=self.pet.pk,
                    fecha_hora=timezone.make_aware(datetime(2026, 12, 30, 16, 0, 0), zona),
                    servicio_ids=[self.service.pk],
                )
            overlap_post = self.client.post(reverse("agenda:cita_nueva"), {
                "mascota": self.pet.pk,
                "fecha_reserva": "30/12/2026",
                "hora_reserva": "16:00",
                "servicios": [self.service.pk],
                "observaciones": "",
            })
            self.assertEqual(overlap_post.status_code, 200)
            self.assertContains(overlap_post, f"cita #{attended.pk}")
            self.assertEqual(Cita.objects.count(), 1)

            # Case 4: 17:24 violates 5-minute margin after 17:20 -> rejected (operation + direct POST)
            with self.assertRaisesRegex(ValidationError, "5 minutos"):
                crear_cita(
                    mascota_id=self.pet.pk,
                    fecha_hora=timezone.make_aware(datetime(2026, 12, 30, 17, 24, 0), zona),
                    servicio_ids=[self.service.pk],
                )
            margin_post = self.client.post(reverse("agenda:cita_nueva"), {
                "mascota": self.pet.pk,
                "fecha_reserva": "30/12/2026",
                "hora_reserva": "17:24",
                "servicios": [self.service.pk],
                "observaciones": "",
            })
            self.assertEqual(margin_post.status_code, 200)
            self.assertContains(margin_post, "5 minutos")
            self.assertEqual(Cita.objects.count(), 1)

            # Case 5: 17:25 respects exact 5-minute margin -> succeeds via direct POST
            valid_post = self.client.post(reverse("agenda:cita_nueva"), {
                "mascota": self.pet.pk,
                "fecha_reserva": "30/12/2026",
                "hora_reserva": "17:25",
                "servicios": [self.service.pk],
                "observaciones": "",
            })
            self.assertEqual(valid_post.status_code, 302)
            self.assertEqual(Cita.objects.count(), 2)

    def test_formulario_de_cita_muestra_errores_en_espanol(self):
        form = CitaForm(data={})

        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["mascota"], ["Selecciona una mascota activa."])
        self.assertEqual(form.errors["servicios"], ["Selecciona al menos un servicio."])
        self.assertEqual(form.errors["fecha_reserva"], ["Indica la fecha y la hora acordada para la cita."])

    def test_agenda_representa_duraciones_estados_y_margen(self):
        scheduled = self.create_appointment(when=self.when)
        attended = self.create_appointment(services=[self.extra], when=self.when + timedelta(minutes=50))
        attended.estado = Cita.ATENDIDA
        attended.save(update_fields=["estado"])
        cancelled = self.create_appointment(when=self.when + timedelta(minutes=85))
        cancelar_cita(cita_id=cancelled.pk, ahora=self.when)

        response = self.client.get(reverse("agenda:citas"), {
            "vista": "dia", "fecha": self.when_day.isoformat(),
        })

        self.assertEqual(response.status_code, 200)
        events = response.context["appointments"]
        self.assertEqual([c.duracion_minutos for c in events], [45, 30, 45])
        self.assertEqual(events[0].fin_estimado, self.when + timedelta(minutes=45))
        self.assertEqual(events[1].gap_antes, "Margen obligatorio: 5 min")
        self.assertFalse(events[2].ocupa_horario)
        self.assertContains(response, "Programada")
        self.assertContains(response, "Atendida")
        self.assertContains(response, "Cancelada")
        self.assertContains(response, "No ocupa disponibilidad")

    def test_agenda_advierte_duracion_historica_desconocida_en_dia_y_semana(self):
        legacy = Cita.objects.create(mascota=self.pet, fecha_hora=self.when)
        DetalleCita.objects.create(cita=legacy, servicio=self.service, precio_referencial=self.service.precio)

        daily = self.client.get(reverse("agenda:citas"), {
            "vista": "dia", "fecha": self.when_day.isoformat(), "estado": Cita.CANCELADA,
        })
        weekly = self.client.get(reverse("agenda:citas"), {
            "vista": "semana", "fecha": self.when_day.isoformat(),
        })

        self.assertTrue(daily.context["has_unknown_duration"])
        self.assertContains(daily, "Duración histórica desconocida")
        day = next(day for day in weekly.context["week_days"] if day["date"] == self.when_day)
        self.assertTrue(day["has_unknown_duration"])
        self.assertContains(weekly, "Revisar duración")

    def test_atenciones_lista_muestra_paginacion_y_conserva_filtro_q(self):
        base_time = timezone.now() - timedelta(days=2)
        for i in range(21):
            cita = Cita.objects.create(
                mascota=self.pet,
                fecha_hora=base_time + timedelta(minutes=i),
                estado=Cita.ATENDIDA,
            )
            Atencion.objects.create(
                cita=cita,
                mascota=self.pet,
                fecha=base_time + timedelta(minutes=i),
            )

        page1 = self.client.get(reverse("agenda:atenciones"), {"q": "Luna"})
        self.assertEqual(page1.status_code, 200)
        self.assertContains(page1, "1 / 2")
        self.assertContains(page1, "?q=Luna&page=2")

        page2 = self.client.get(reverse("agenda:atenciones"), {"q": "Luna", "page": "2"})
        self.assertEqual(page2.status_code, 200)
        self.assertContains(page2, "2 / 2")
        self.assertContains(page2, "?q=Luna&page=1")


class ConcurrentAgendaReservationsTests(TransactionTestCase):
    reset_sequences = True

    def test_dos_reservas_concurrentes_solo_confirman_una(self):
        service = Servicio.objects.create(
            nombre="Servicio concurrente", precio=Decimal("50.00"), duracion_estimada=45
        )
        pets = []
        for number in (1, 2):
            owner = Propietario.objects.create(
                nombre=f"Concurrente {number}", dni=f"agenda-concurrente-{number}", telefono="70000000"
            )
            pets.append(Mascota.objects.create(propietario=owner, nombre=f"Mascota {number}"))
        when = timezone.now() + timedelta(hours=2)
        barrier = Barrier(2)

        def reserve(pet_id):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                crear_cita(mascota_id=pet_id, fecha_hora=when, servicio_ids=[service.pk])
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(reserve, [pet.pk for pet in pets]))

        self.assertEqual(sum(results), 1)
        self.assertEqual(Cita.objects.filter(estado=Cita.PROGRAMADA).count(), 1)
