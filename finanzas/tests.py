import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from threading import Barrier
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from agenda.models import DetalleAtencion
from agenda.operaciones import crear_cita, registrar_atencion
from core.roles import ROL_ADMINISTRADOR, ROL_OPERADOR, asignar_rol
from inventario.models import Categoria, MovimientoInventario, Producto, Proveedor, Venta
from inventario.operaciones import ajustar_stock as ajustar_stock_inventario, registrar_venta
from propietarios.models import Mascota, Propietario
from servicios.contrataciones import registrar_contratacion
from servicios.models import Paquete, Servicio
from .models import Caja, CuentaPorCobrar, DetallePagoMedio, MovimientoCaja, Pago, SesionCaja
from .operaciones import (abrir_sesion_caja, cerrar_sesion_caja, crear_caja, registrar_egreso,
                          registrar_pago_contratacion, registrar_pago_cuenta, registrar_pago_venta,
                          saldo_por_medio, saldos_por_medio)
from .forms import CierreCajaForm, EgresoForm
from .reportes import datos_reporte_diario

class FinanzasCajaTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="finanzas", password="Clave-segura-123")
        asignar_rol(self.user, ROL_ADMINISTRADOR)
        self.client.force_login(self.user)
        self.owner = Propietario.objects.create(nombre="Marta", dni="770001", telefono="70060000")
        self.pet = Mascota.objects.create(propietario=self.owner, nombre="Lola")
        self.package = Paquete.objects.create(nombre="Plan caja semanal", modalidad=Paquete.SEMANAL, cantidad_sesiones=4, intervalo_dias=7, precio=Decimal("200.00"))
        self.contract = registrar_contratacion(propietario_id=self.owner.pk, mascota_id=self.pet.pk, paquete_id=self.package.pk, fecha_referencia=date(2026, 12, 1))
        self.account = self.contract.cuenta_por_cobrar
        self.box = crear_caja(nombre="Principal")
        self.session = abrir_sesion_caja(caja_id=self.box.pk, saldo_inicial=Decimal("50.00"), responsable=self.user)
        self.category = Categoria.objects.create(nombre="Finanzas tests")
        self.product = Producto.objects.create(categoria=self.category, nombre="Producto finanzas", precio_venta=Decimal("25.00"), stock_actual=5)

    def methods(self, cash, qr=0, other=0, transfer=0, card=0):
        result = []
        for medium, amount in (
            ("EFECTIVO", cash), ("QR", qr), ("TRANSFERENCIA", transfer),
            ("TARJETA", card), ("OTRO", other),
        ):
            if Decimal(amount) > 0: result.append({"medio": medium, "importe": Decimal(amount)})
        return result

    def counts(self, cash=0, qr=0, transfer=0, card=0, other=0):
        return {
            "EFECTIVO": Decimal(str(cash)),
            "QR": Decimal(str(qr)),
            "TRANSFERENCIA": Decimal(str(transfer)),
            "TARJETA": Decimal(str(card)),
            "OTRO": Decimal(str(other)),
        }

    def sale(self, quantity=2, fecha=date(2026, 12, 28)):
        return registrar_venta(fecha=fecha, propietario_id=self.owner.pk, detalles=[{"producto_id": self.product.pk, "cantidad": quantity}])

    def test_contrato_genera_exactamente_una_cuenta_pendiente(self):
        self.assertEqual(CuentaPorCobrar.objects.filter(contratacion=self.contract).count(), 1)
        self.assertEqual(self.account.importe_total, Decimal("200.00"))
        self.assertEqual(self.account.importe_pagado, Decimal("0.00"))
        self.assertEqual(self.account.saldo_pendiente, Decimal("200.00"))
        self.assertEqual(self.account.estado, CuentaPorCobrar.PENDIENTE)
        self.assertEqual(self.contract.estado, self.contract.PENDIENTE_PAGO)

    def test_pago_completo_de_paquete_dividido_en_medios_actualiza_cuenta_y_activa_contrato(self):
        payment = registrar_pago_contratacion(cuenta_id=self.account.pk, importe=Decimal("200.00"), medios=self.methods(80, 120), sesion_caja_id=self.session.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        self.account.refresh_from_db(); self.contract.refresh_from_db()
        self.assertEqual(payment.importe, Decimal("200.00"))
        self.assertEqual(self.account.importe_pagado, Decimal("200.00"))
        self.assertEqual(self.account.saldo_pendiente, Decimal("0.00"))
        self.assertEqual(self.account.estado, CuentaPorCobrar.PAGADA)
        self.assertEqual(self.contract.estado, self.contract.VIGENTE)
        self.assertEqual(payment.detalles_medio.count(), 2)
        self.assertEqual(MovimientoCaja.objects.filter(detalle_pago_medio__pago=payment).count(), 2)
        self.assertEqual(list(payment.detalles_medio.order_by("medio").values_list("medio", "importe")), [("EFECTIVO", Decimal("80.00")), ("QR", Decimal("120.00"))])

    def test_paquete_rechaza_abono_sobrepago_y_distribucion_incorrecta(self):
        for amount, methods in ((Decimal("100"), self.methods(100)), (Decimal("201"), self.methods(201)), (Decimal("200"), self.methods(80, 110))):
            with self.subTest(amount=amount, methods=methods), self.assertRaises(ValidationError):
                registrar_pago_contratacion(cuenta_id=self.account.pk, importe=amount, medios=methods, sesion_caja_id=self.session.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        self.assertFalse(Pago.objects.exists())
        self.assertFalse(MovimientoCaja.objects.exists())
        self.account.refresh_from_db(); self.assertEqual(self.account.saldo_pendiente, Decimal("200.00"))

    def test_reintento_idempotente_de_pago_de_paquete_no_duplica_pago_ni_ingresos(self):
        key = uuid.uuid4(); args = dict(cuenta_id=self.account.pk, importe=Decimal("200"), medios=self.methods(100, 100), sesion_caja_id=self.session.pk, idempotencia=key, responsable=self.user)
        first = registrar_pago_contratacion(**args); replay = registrar_pago_contratacion(**args)
        self.assertEqual(first.pk, replay.pk)
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(MovimientoCaja.objects.filter(detalle_pago_medio__pago=first).count(), 2)

    def test_pago_de_venta_admite_abonos_y_confirma_en_el_ultimo_pago(self):
        sale = self.sale(quantity=2)
        first_key = uuid.uuid4()
        first = registrar_pago_venta(venta_id=sale.pk, importe=Decimal("20"), medios=self.methods(10, 10), sesion_caja_id=self.session.pk, idempotencia=first_key, responsable=self.user)
        sale.refresh_from_db(); self.product.refresh_from_db()
        self.assertEqual(sale.estado, Venta.PENDIENTE_PAGO)
        self.assertEqual(self.product.stock_actual, 5)
        self.assertFalse(MovimientoInventario.objects.filter(detalle_venta__venta=sale).exists())
        second = registrar_pago_venta(venta_id=sale.pk, importe=Decimal("30"), medios=self.methods(0, 20, 10), sesion_caja_id=self.session.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        sale.refresh_from_db(); self.product.refresh_from_db()
        self.assertEqual(sale.estado, Venta.CONFIRMADA)
        self.assertEqual(self.product.stock_actual, 3)
        self.assertEqual(sale.pagos.count(), 2)
        self.assertEqual(first.detalles_medio.count(), 2)
        self.assertEqual(second.detalles_medio.count(), 2)
        self.assertEqual(MovimientoInventario.objects.filter(detalle_venta__venta=sale).count(), sale.detalles.count())
        self.assertEqual(MovimientoCaja.objects.filter(detalle_pago_medio__pago__venta=sale).count(), 4)

    def test_venta_impide_sobrepago_y_repeticion_no_genera_movimientos(self):
        sale = self.sale(quantity=2); key = uuid.uuid4()
        args = dict(venta_id=sale.pk, importe=Decimal("20"), medios=self.methods(20), sesion_caja_id=self.session.pk, idempotencia=key, responsable=self.user)
        first = registrar_pago_venta(**args); replay = registrar_pago_venta(**args)
        self.assertEqual(first.pk, replay.pk)
        with self.assertRaises(ValidationError):
            registrar_pago_venta(venta_id=sale.pk, importe=Decimal("31"), medios=self.methods(31), sesion_caja_id=self.session.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        self.assertEqual(sale.pagos.count(), 1)
        self.assertEqual(MovimientoCaja.objects.filter(detalle_pago_medio__pago__venta=sale).count(), 1)
        sale.refresh_from_db(); self.assertEqual(sale.estado, Venta.PENDIENTE_PAGO)

    def test_pago_de_venta_sin_caja_abierta_no_registra_pago(self):
        sale = self.sale(); self.session = cerrar_sesion_caja(
            sesion_id=self.session.pk,
            conteo_por_medio=self.counts(cash=50),
            responsable=self.user,
        )
        with self.assertRaises(ValidationError):
            registrar_pago_venta(venta_id=sale.pk, importe=Decimal("50"), medios=self.methods(50), sesion_caja_id=self.session.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        self.assertFalse(Pago.objects.exists())
        self.assertEqual(sale.estado, Venta.PENDIENTE_PAGO)

    def test_pago_no_puede_tener_ambos_origenes_ni_ninguno_en_postgresql(self):
        sale = self.sale(); payment = Pago.objects.create(venta=sale, importe=Decimal("1"))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Pago.objects.create(venta=sale, cuenta_por_cobrar=self.account, importe=Decimal("1"))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Pago.objects.create(importe=Decimal("1"))
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(payment.venta_id, sale.pk)

    def test_caja_no_permite_dos_sesiones_abiertas(self):
        with self.assertRaises(ValidationError): abrir_sesion_caja(caja_id=self.box.pk, saldo_inicial=0, responsable=self.user)
        with self.assertRaises(IntegrityError):
            with transaction.atomic(): SesionCaja.objects.create(caja=self.box, saldo_inicial=0)
        self.assertEqual(self.box.sesiones.filter(estado=SesionCaja.ABIERTA).count(), 1)

    def test_no_admite_movimientos_sin_sesion_abierta(self):
        other_box = crear_caja(nombre="Otra")
        with self.assertRaises(ValidationError): registrar_egreso(sesion_caja_id=99999, importe=10, descripcion="Taxi", medio="EFECTIVO", responsable=self.user)
        with self.assertRaises(ValidationError): abrir_sesion_caja(caja_id=99999, saldo_inicial=0, responsable=self.user)
        self.assertFalse(other_box.sesiones.exists())

    def test_ingresos_son_uno_por_detalle_y_coinciden_con_pago(self):
        payment = registrar_pago_contratacion(cuenta_id=self.account.pk, importe=Decimal("200"), medios=self.methods(70, 130), sesion_caja_id=self.session.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        for detail in payment.detalles_medio.all():
            movement = detail.movimiento_caja
            self.assertEqual(movement.tipo_movimiento, MovimientoCaja.INGRESO)
            self.assertEqual(movement.medio, detail.medio)
            self.assertEqual(movement.importe, detail.importe)
            self.assertEqual(movement.sesion_id, self.session.pk)
        self.assertEqual(MovimientoCaja.objects.filter(detalle_pago_medio__pago=payment).count(), payment.detalles_medio.count())

    def test_egresos_y_saldos_por_medio_y_cierre_con_diferencia(self):
        sale = self.sale(quantity=2)
        registrar_pago_venta(venta_id=sale.pk, importe=Decimal("50"), medios=self.methods(20, 30), sesion_caja_id=self.session.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        registrar_egreso(sesion_caja_id=self.session.pk, importe=Decimal("5"), descripcion="Insumos de limpieza", medio="EFECTIVO", responsable=self.user)
        registrar_egreso(sesion_caja_id=self.session.pk, importe=Decimal("10"), descripcion="Servicio QR", medio="QR", responsable=self.user)
        balances = saldo_por_medio(self.session)
        self.assertEqual(balances, {"efectivo": Decimal("65.00"), "qr": Decimal("20.00"), "otros": Decimal("0.00"), "total": Decimal("85.00")})
        closed = cerrar_sesion_caja(
            sesion_id=self.session.pk,
            conteo_por_medio=self.counts(cash=62, qr=20),
            responsable=self.user,
            observaciones="Arqueo de prueba",
        )
        self.assertEqual(closed.saldo_esperado, Decimal("85.00"))
        self.assertEqual(closed.saldo_contado, Decimal("82"))
        self.assertEqual(closed.diferencia, Decimal("-3.00"))
        with self.assertRaises(ValidationError): registrar_egreso(sesion_caja_id=closed.pk, importe=1, descripcion="Tarde", medio="EFECTIVO", responsable=self.user)
        self.assertEqual(closed.movimientos.count(), 4)

    def test_apertura_registra_responsable_y_rechaza_importes_invalidos(self):
        self.assertEqual(self.session.abierta_por_id, self.user.pk)
        for amount in ("-1", "NaN", "1.001", "10000000000"):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                abrir_sesion_caja(caja_id=crear_caja(nombre=f"Caja {amount}").pk, saldo_inicial=amount, responsable=self.user)

    def test_ingresos_y_egresos_funcionan_por_cada_medio_disponible(self):
        payment = registrar_pago_contratacion(
            cuenta_id=self.account.pk, importe=Decimal("200.00"),
            medios=self.methods(30, 50, 10, 60, 50),
            sesion_caja_id=self.session.pk, idempotencia=uuid.uuid4(),
            responsable=self.user,
        )
        before = saldos_por_medio(self.session)
        for medium, available in before.items():
            registrar_egreso(
                sesion_caja_id=self.session.pk, importe=Decimal("1.00"),
                descripcion=f"Egreso {medium}", medio=medium, responsable=self.user,
            )
            movement = MovimientoCaja.objects.filter(
                sesion=self.session, tipo_movimiento=MovimientoCaja.EGRESO, medio=medium,
            ).get()
            self.assertEqual(movement.responsable_id, self.user.pk)
            self.assertEqual(movement.importe, Decimal("1.00"))
        after = saldos_por_medio(self.session)
        self.assertEqual(MovimientoCaja.objects.filter(detalle_pago_medio__pago=payment).count(), 5)
        self.assertEqual(
            {medium: before[medium] - Decimal("1.00") for medium in before},
            after,
        )

    def test_egreso_rechaza_saldo_insuficiente_en_el_medio_seleccionado(self):
        for medium, amount in (("EFECTIVO", "50.01"), ("QR", "0.01"), ("OTRO", "0.01")):
            with self.subTest(medium=medium), self.assertRaisesMessage(
                ValidationError, "Saldo insuficiente"
            ):
                registrar_egreso(
                    sesion_caja_id=self.session.pk, importe=amount,
                    descripcion="Compra", medio=medium, responsable=self.user,
                )
        self.assertFalse(self.session.movimientos.exists())

    def test_egreso_rechaza_importes_invalidos_negativos_y_descripcion_vacia(self):
        for amount in ("0", "-1", "NaN", "1.001", "10000000000"):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                registrar_egreso(
                    sesion_caja_id=self.session.pk, importe=amount,
                    descripcion="Compra", medio="EFECTIVO", responsable=self.user,
                )
        with self.assertRaises(ValidationError) as error:
            registrar_egreso(
                sesion_caja_id=self.session.pk, importe="1",
                descripcion="  ", medio="EFECTIVO", responsable=self.user,
            )
        self.assertIn("obligatorio", str(error.exception))
        self.assertFalse(self.session.movimientos.exists())

    def test_arqueo_por_medio_conserva_faltantes_y_sobrantes_compensados(self):
        closed = cerrar_sesion_caja(
            sesion_id=self.session.pk,
            conteo_por_medio=self.counts(cash=40, qr=10),
            responsable=self.user, observaciones="Se revisaron comprobantes QR.",
        )
        rows = {row.medio: row for row in closed.arqueos.all()}
        self.assertEqual(len(rows), len(Pago.MEDIOS))
        self.assertEqual(rows["EFECTIVO"].saldo_esperado, Decimal("50.00"))
        self.assertEqual(rows["EFECTIVO"].diferencia, Decimal("-10.00"))
        self.assertEqual(rows["QR"].diferencia, Decimal("10.00"))
        self.assertEqual(closed.saldo_esperado, Decimal("50.00"))
        self.assertEqual(closed.saldo_contado, Decimal("50.00"))
        self.assertEqual(closed.diferencia, Decimal("0.00"))
        self.assertEqual(closed.cerrada_por_id, self.user.pk)
        self.assertTrue(closed.fecha_hora_cierre)
        self.assertEqual(closed.observaciones_cierre, "Se revisaron comprobantes QR.")
        response = self.client.get(reverse("finanzas:sesion_detalle", args=[closed.pk]))
        self.assertContains(response, "Hay faltantes y sobrantes entre medios")
        self.assertContains(response, "Falta dinero")
        self.assertContains(response, "Sobra dinero")
        self.assertNotContains(response, "Cerrar caja")

    def test_cierre_rechaza_conteos_negativos_o_incompletos(self):
        incomplete = self.counts(cash=50)
        del incomplete["OTRO"]
        with self.assertRaises(ValidationError):
            cerrar_sesion_caja(
                sesion_id=self.session.pk, conteo_por_medio=incomplete,
                responsable=self.user,
            )
        negative = self.counts(cash=-1)
        with self.assertRaises(ValidationError):
            cerrar_sesion_caja(
                sesion_id=self.session.pk, conteo_por_medio=negative,
                responsable=self.user,
            )
        self.session.refresh_from_db()
        self.assertEqual(self.session.estado, SesionCaja.ABIERTA)
        self.assertFalse(self.session.arqueos.exists())

    def test_caja_forms_muestran_validaciones_en_espanol(self):
        egreso = EgresoForm({"importe": "0", "descripcion": "", "medio": "INVALIDO"})
        cierre = CierreCajaForm({})
        self.assertFalse(egreso.is_valid())
        self.assertIn("mayor que cero", str(egreso.errors))
        self.assertIn("obligatoria", str(egreso.errors))
        self.assertFalse(cierre.is_valid())
        self.assertIn("saldo contado", str(cierre.errors).lower())

    def test_reporte_diario_separa_ventas_cobros_cuentas_y_saldos_por_medio(self):
        report_day = timezone.localdate()
        sale = self.sale(fecha=report_day)
        registrar_pago_venta(
            venta_id=sale.pk, importe=Decimal("50.00"),
            medios=self.methods(10, 20, transfer=20),
            sesion_caja_id=self.session.pk, idempotencia=uuid.uuid4(),
            responsable=self.user,
        )
        registrar_egreso(
            sesion_caja_id=self.session.pk, importe=Decimal("5.00"),
            descripcion="Insumos", medio="EFECTIVO", responsable=self.user,
        )
        registrar_egreso(
            sesion_caja_id=self.session.pk, importe=Decimal("2.00"),
            descripcion="Servicio QR", medio="QR", responsable=self.user,
        )
        service = Servicio.objects.create(
            nombre="Servicio del reporte",
            precio=Decimal("300.00"),
            duracion_estimada=45,
        )
        appointment = crear_cita(
            mascota_id=self.pet.pk,
            fecha_hora=timezone.now() + timedelta(hours=2),
            servicio_ids=[service.pk],
        )
        registrar_atencion(
            cita_id=appointment.pk,
            cobertura_por_servicio={str(service.pk): DetalleAtencion.INDIVIDUAL},
            importe_total_sesion=Decimal("300.00"),
            fecha=appointment.fecha_hora,
        )

        report = datos_reporte_diario(report_day)
        by_medium = {line["medio"]: line for line in report["por_medio"]}
        self.assertEqual(report["total_apertura"], Decimal("50.00"))
        self.assertEqual(report["ventas_brutas"], Decimal("50.00"))
        self.assertEqual(report["ventas_netas"], Decimal("50.00"))
        self.assertEqual(report["descuentos"], Decimal("0.00"))
        self.assertEqual(report["total_pagos_registrados"], Decimal("50.00"))
        self.assertEqual(report["total_ingresos"], Decimal("50.00"))
        self.assertEqual(report["total_egresos"], Decimal("7.00"))
        self.assertEqual(report["saldo_esperado"], Decimal("93.00"))
        self.assertEqual(by_medium["EFECTIVO"]["esperado"], Decimal("55.00"))
        self.assertEqual(by_medium["QR"]["esperado"], Decimal("18.00"))
        self.assertEqual(by_medium["EFECTIVO"]["pagos_registrados"], Decimal("10.00"))
        self.assertEqual(by_medium["TRANSFERENCIA"]["ingresos"], Decimal("20.00"))
        self.assertEqual(report["cuentas_generadas_total"], Decimal("500.00"))
        self.assertEqual(report["cuentas_saldo_pendiente"], Decimal("500.00"))
        self.assertEqual(report["servicios_acordados"], Decimal("300.00"))
        self.assertEqual(report["atenciones"][0]["servicios"], "Servicio del reporte")
        self.assertEqual(report["atenciones"][0]["importe_sesion"], Decimal("300.00"))
        self.assertEqual(report["operaciones"], 2)
        self.assertEqual(report["ticket_promedio"], Decimal("50.00"))
        self.assertEqual(report["productos"][0]["cantidad"], 2)

        response = self.client.get(reverse("finanzas:caja_reporte"), {"fecha": report_day.isoformat()})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Las cuentas por cobrar no se suman")
        self.assertContains(response, "Productos vendidos")
        self.assertContains(response, "Servicios realizados")

    def test_reportes_pdf_excel_y_fecha_invalida(self):
        report_day = timezone.localdate()
        pdf = self.client.get(
            reverse("finanzas:caja_reporte_pdf"), {"fecha": report_day.isoformat()},
        )
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))

        excel = self.client.get(
            reverse("finanzas:caja_reporte_excel"), {"fecha": report_day.isoformat()},
        )
        self.assertEqual(excel.status_code, 200)
        self.assertIn("spreadsheetml", excel["Content-Type"])
        from openpyxl import load_workbook
        workbook = load_workbook(BytesIO(excel.content), read_only=True)
        self.assertEqual(
            workbook.sheetnames,
            [
                "Resumen", "Medios", "Productos vendidos", "Servicios realizados",
                "Cuentas por cobrar", "Cartera pendiente", "Cobros del día", "Movimientos",
            ],
        )
        self.assertEqual(workbook["Resumen"]["A1"].value, "Reporte diario de caja")

        invalid = self.client.get(reverse("finanzas:caja_reporte"), {"fecha": "fecha-invalida"})
        self.assertEqual(invalid.status_code, 400)
        self.assertContains(invalid, "Ingresa una fecha válida.", status_code=400)

    def test_interfaces_financieras_y_caja_se_renderizan(self):
        names = ["finanzas:cuentas", "finanzas:pagos", "finanzas:caja", "finanzas:caja_reporte", "finanzas:cuenta_detalle", "finanzas:pago_contratacion", "finanzas:caja_abrir", "finanzas:sesion_detalle", "finanzas:egreso_nuevo", "finanzas:sesion_cerrar"]
        kwargs = {"finanzas:cuenta_detalle": self.account.pk, "finanzas:pago_contratacion": self.account.pk, "finanzas:caja_abrir": self.box.pk, "finanzas:sesion_detalle": self.session.pk, "finanzas:egreso_nuevo": self.session.pk, "finanzas:sesion_cerrar": self.session.pk}
        for name in names:
            with self.subTest(url=name): self.assertEqual(self.client.get(reverse(name, args=[kwargs[name]]) if name in kwargs else reverse(name)).status_code, 200)


    def test_pago_de_contratacion_desde_interfaz_activa_paquete(self):
        operator = get_user_model().objects.create_user(username="cobrador")
        asignar_rol(operator, ROL_OPERADOR)
        self.client.force_login(operator)
        response = self.client.post(reverse("finanzas:pago_contratacion", args=[self.account.pk]), {
            "importe": "200.00", "sesion_caja": self.session.pk, "idempotencia": str(uuid.uuid4()),
            "medios-TOTAL_FORMS": "1", "medios-INITIAL_FORMS": "0", "medios-MIN_NUM_FORMS": "1", "medios-MAX_NUM_FORMS": "1000",
            "medios-0-medio": "EFECTIVO", "medios-0-importe": "200.00",
        })
        self.assertEqual(response.status_code, 302)
        self.account.refresh_from_db(); self.contract.refresh_from_db()
        self.assertEqual(self.account.estado, CuentaPorCobrar.PAGADA)
        self.assertEqual(self.contract.estado, self.contract.VIGENTE)
        self.assertEqual(Pago.objects.filter(cuenta_por_cobrar=self.account).count(), 1)
        movement = MovimientoCaja.objects.get(detalle_pago_medio__pago__cuenta_por_cobrar=self.account)
        self.assertEqual(movement.responsable, operator)
        self.assertNotEqual(movement.responsable_id, self.session.abierta_por_id)
        detail_page = self.client.get(reverse("finanzas:sesion_detalle", args=[self.session.pk]))
        self.assertContains(detail_page, f"<td>{operator.username}</td>")

    def test_egreso_desde_interfaz_guarda_y_muestra_usuario_autenticado(self):
        operator = get_user_model().objects.create_user(username="egresos")
        asignar_rol(operator, ROL_OPERADOR)
        self.client.force_login(operator)
        response = self.client.post(reverse("finanzas:egreso_nuevo", args=[self.session.pk]), {
            "importe": "5.00",
            "descripcion": "Compra de insumos",
            "medio": "EFECTIVO",
        })
        self.assertEqual(response.status_code, 302)
        movement = self.session.movimientos.get(tipo_movimiento=MovimientoCaja.EGRESO)
        self.assertEqual(movement.responsable, operator)
        self.assertNotEqual(movement.responsable_id, self.session.abierta_por_id)
        detail_page = self.client.get(reverse("finanzas:sesion_detalle", args=[self.session.pk]))
        self.assertContains(detail_page, f"<td>{operator.username}</td>")

    def test_movimiento_historico_sin_responsable_conserva_alternativa(self):
        movement = MovimientoCaja.objects.create(
            caja=self.box,
            sesion=self.session,
            tipo_movimiento=MovimientoCaja.EGRESO,
            importe=Decimal("5.00"),
            descripcion="Egreso histórico",
            medio="EFECTIVO",
        )
        detail_page = self.client.get(reverse("finanzas:sesion_detalle", args=[self.session.pk]))
        self.assertContains(detail_page, "No registrado")
        movement.refresh_from_db()
        self.assertIsNone(movement.responsable_id)
        self.assertEqual(self.session.abierta_por_id, self.user.pk)

    def test_pago_de_venta_desde_interfaz_confirma_y_actualiza_stock(self):
        sale = self.sale(quantity=1)
        response = self.client.post(reverse("finanzas:pago_venta", args=[sale.pk]), {
            "importe": "25.00", "sesion_caja": self.session.pk, "idempotencia": str(uuid.uuid4()),
            "medios-TOTAL_FORMS": "1", "medios-INITIAL_FORMS": "0", "medios-MIN_NUM_FORMS": "1", "medios-MAX_NUM_FORMS": "1000",
            "medios-0-medio": "QR", "medios-0-importe": "25.00",
        })
        self.assertEqual(response.status_code, 302)
        sale.refresh_from_db(); self.product.refresh_from_db()
        self.assertEqual(sale.estado, Venta.CONFIRMADA)
        self.assertEqual(self.product.stock_actual, 4)
        self.assertEqual(sale.pagos.count(), 1)

    def test_fallo_al_confirmar_venta_revierte_pago_y_movimientos_de_caja(self):
        from inventario.models import MovimientoInventario
        sale = self.sale(quantity=2)
        ajustar_stock_inventario(producto_id=self.product.pk, tipo_movimiento=MovimientoInventario.AJUSTE_SALIDA, cantidad=4, motivo="Stock usado antes del cobro")
        with self.assertRaises(ValidationError):
            registrar_pago_venta(venta_id=sale.pk, importe=Decimal("50"), medios=self.methods(50), sesion_caja_id=self.session.pk, idempotencia=uuid.uuid4(), responsable=self.user)
        sale.refresh_from_db(); self.product.refresh_from_db()
        self.assertEqual(sale.estado, Venta.PENDIENTE_PAGO)
        self.assertEqual(sale.pagos.count(), 0)
        self.assertEqual(self.product.stock_actual, 1)
        self.assertEqual(MovimientoCaja.objects.count(), 0)
        self.assertEqual(MovimientoInventario.objects.filter(detalle_venta__venta=sale).count(), 0)

    def _crear_cuenta_atencion(self, total=Decimal("200.00"), offset_hours=2):
        service = Servicio.objects.create(
            nombre=f"Servicio finanzas {offset_hours}", precio=total, duracion_estimada=45
        )
        when = timezone.now() + timedelta(hours=offset_hours)
        cita = crear_cita(mascota_id=self.pet.pk, fecha_hora=when, servicio_ids=[service.pk])
        atencion = registrar_atencion(
            cita_id=cita.pk,
            cobertura_por_servicio={str(service.pk): DetalleAtencion.INDIVIDUAL},
            importe_total_sesion=total,
            fecha=when,
        )
        return atencion.cuenta_por_cobrar

    def test_movimiento_caja_usa_exactamente_fecha_pago_explicita_y_cambio_de_dia(self):
        zona = timezone.get_current_timezone()
        cuenta = self._crear_cuenta_atencion(Decimal("120.00"), offset_hours=2)
        explicit_time = timezone.make_aware(datetime(2026, 12, 27, 23, 59, 59), zona)
        next_day_now = timezone.make_aware(datetime(2026, 12, 28, 0, 0, 5), zona)
        self.session.fecha_hora_apertura = explicit_time - timedelta(hours=1)
        self.session.save(update_fields=["fecha_hora_apertura"])

        with patch("django.utils.timezone.now", return_value=next_day_now):
            pago = registrar_pago_cuenta(
                cuenta_id=cuenta.pk,
                importe=Decimal("120.00"),
                medios=[
                    {"medio": "EFECTIVO", "importe": Decimal("70.00")},
                    {"medio": "QR", "importe": Decimal("50.00")},
                ],
                sesion_caja_id=self.session.pk,
                idempotencia=uuid.uuid4(),
                responsable=self.user,
                fecha_pago=explicit_time,
            )

        movs = list(MovimientoCaja.objects.filter(detalle_pago_medio__pago=pago))
        self.assertEqual(len(movs), 2)
        self.assertEqual(pago.fecha_pago, explicit_time)
        self.assertTrue(all(m.fecha == explicit_time for m in movs))

        report_prev = datos_reporte_diario(date(2026, 12, 27))
        report_next = datos_reporte_diario(date(2026, 12, 28))
        self.assertEqual(report_prev["total_pagos_registrados"], Decimal("120.00"))
        self.assertEqual(report_prev["total_ingresos"], Decimal("120.00"))
        self.assertEqual(report_next["total_pagos_registrados"], Decimal("0.00"))
        self.assertEqual(report_next["total_ingresos"], Decimal("0.00"))

    def test_errores_simultaneos_de_formulario_y_formset_se_muestran_en_un_solo_envio(self):
        cuenta = self._crear_cuenta_atencion(Decimal("130.00"), offset_hours=4)
        response = self.client.post(reverse("finanzas:pago_cuenta", args=[cuenta.pk]), {
            "importe": "100.00",
            "sesion_caja": "",
            "idempotencia": str(uuid.uuid4()),
            "medios-TOTAL_FORMS": "2",
            "medios-INITIAL_FORMS": "0",
            "medios-MIN_NUM_FORMS": "1",
            "medios-MAX_NUM_FORMS": "1000",
            "medios-0-medio": "EFECTIVO",
            "medios-0-importe": "60.00",
            "medios-1-medio": "QR",
            "medios-1-importe": "30.00",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn("sesion_caja", response.context["form"].errors)
        self.assertTrue(response.context["formset"].non_form_errors())
        self.assertContains(response, "La suma de medios debe coincidir exactamente con el importe del pago.")
        self.assertEqual(Pago.objects.count(), 0)

    def test_validadores_de_modelo_rechazan_importes_cero_en_coherencia_con_bd(self):
        cuenta_cero = CuentaPorCobrar(
            contratacion=self.contract,
            importe_total=Decimal("0.00"),
            importe_pagado=Decimal("0.00"),
            saldo_pendiente=Decimal("0.00"),
            estado=CuentaPorCobrar.PAGADA,
        )
        with self.assertRaises(ValidationError) as ctx_cuenta:
            cuenta_cero.clean_fields(exclude=["contratacion"])
        self.assertIn("importe_total", ctx_cuenta.exception.message_dict)

        pago_cero = Pago(cuenta_por_cobrar=self.account, importe=Decimal("0.00"))
        with self.assertRaises(ValidationError) as ctx_pago:
            pago_cero.clean_fields()
        self.assertIn("importe", ctx_pago.exception.message_dict)

        dpm_cero = DetallePagoMedio(medio="EFECTIVO", importe=Decimal("0.00"))
        with self.assertRaises(ValidationError) as ctx_dpm:
            dpm_cero.clean_fields(exclude=["pago"])
        self.assertIn("importe", ctx_dpm.exception.message_dict)

        mov_cero = MovimientoCaja(
            caja=self.box,
            sesion=self.session,
            tipo_movimiento=MovimientoCaja.EGRESO,
            importe=Decimal("0.00"),
            descripcion="Cero",
            medio="EFECTIVO",
        )
        with self.assertRaises(ValidationError) as ctx_mov:
            mov_cero.clean_fields()
        self.assertIn("importe", ctx_mov.exception.message_dict)

    def test_reporte_diario_cartera_historica_cobros_del_dia_y_exportaciones(self):
        from openpyxl import load_workbook

        zona = timezone.get_current_timezone()
        day_d = date(2026, 12, 28)
        day_d1 = date(2026, 12, 29)
        day_d2 = date(2026, 12, 30)

        # Remove setup contract account so historical portfolio totals match isolated D/D+1/D+2 data cleanly
        self.account.fecha_generacion = date(2027, 1, 15)
        self.account.save(update_fields=["fecha_generacion"])

        # Open session at start of D+1 with Bs 0.00
        self.session.fecha_hora_apertura = timezone.make_aware(datetime(2026, 12, 29, 0, 41, 0), zona)
        self.session.saldo_inicial = Decimal("0.00")
        self.session.save(update_fields=["fecha_hora_apertura", "saldo_inicial"])

        # Day D: two attentions generating Bs 200 and Bs 130 accounts (total Bs 330)
        cuenta_1 = self._crear_cuenta_atencion(Decimal("200.00"), offset_hours=2)
        cuenta_2 = self._crear_cuenta_atencion(Decimal("130.00"), offset_hours=4)
        cuenta_1.fecha_generacion = day_d
        cuenta_1.save(update_fields=["fecha_generacion"])
        cuenta_2.fecha_generacion = day_d
        cuenta_2.save(update_fields=["fecha_generacion"])
        cuenta_1.atencion.fecha = timezone.make_aware(datetime(2026, 12, 28, 20, 56, 0), zona)
        cuenta_1.atencion.save(update_fields=["fecha"])
        cuenta_2.atencion.fecha = timezone.make_aware(datetime(2026, 12, 28, 21, 12, 0), zona)
        cuenta_2.atencion.save(update_fields=["fecha"])

        # Day D+1: partial cash payment of Bs 180 on cuenta_1
        p_d1 = registrar_pago_cuenta(
            cuenta_id=cuenta_1.pk,
            importe=Decimal("180.00"),
            medios=[{"medio": "EFECTIVO", "importe": Decimal("180.00")}],
            sesion_caja_id=self.session.pk,
            idempotencia=uuid.uuid4(),
            responsable=self.user,
            fecha_pago=timezone.make_aware(datetime(2026, 12, 29, 0, 42, 0), zona),
        )

        # Day D+2: Bs 10 cash on cuenta_1 + Bs 20 split (Bs 12 EFECTIVO + Bs 8 QR) on cuenta_2
        p_d2_a = registrar_pago_cuenta(
            cuenta_id=cuenta_1.pk,
            importe=Decimal("10.00"),
            medios=[{"medio": "EFECTIVO", "importe": Decimal("10.00")}],
            sesion_caja_id=self.session.pk,
            idempotencia=uuid.uuid4(),
            responsable=self.user,
            fecha_pago=timezone.make_aware(datetime(2026, 12, 30, 14, 45, 0), zona),
        )
        p_d2_b = registrar_pago_cuenta(
            cuenta_id=cuenta_2.pk,
            importe=Decimal("20.00"),
            medios=[
                {"medio": "EFECTIVO", "importe": Decimal("12.00")},
                {"medio": "QR", "importe": Decimal("8.00")},
            ],
            sesion_caja_id=self.session.pk,
            idempotencia=uuid.uuid4(),
            responsable=self.user,
            fecha_pago=timezone.make_aware(datetime(2026, 12, 30, 14, 48, 0), zona),
        )

        # Historical check: Day D
        rep_d = datos_reporte_diario(day_d)
        self.assertEqual(rep_d["cuentas_generadas_total"], Decimal("330.00"))
        self.assertEqual(rep_d["cartera_generada_acumulada"], Decimal("330.00"))
        self.assertEqual(rep_d["cartera_pagada_acumulada"], Decimal("0.00"))
        self.assertEqual(rep_d["cartera_saldo_pendiente_acumulado"], Decimal("330.00"))
        self.assertEqual(rep_d["total_ingresos"], Decimal("0.00"))
        self.assertEqual(rep_d["cobros_cuentas_del_dia_total"], Decimal("0.00"))

        # Historical check: Day D+1
        rep_d1 = datos_reporte_diario(day_d1)
        self.assertEqual(rep_d1["cuentas_generadas_total"], Decimal("0.00"))
        self.assertEqual(rep_d1["cartera_generada_acumulada"], Decimal("330.00"))
        self.assertEqual(rep_d1["cartera_pagada_acumulada"], Decimal("180.00"))
        self.assertEqual(rep_d1["cartera_saldo_pendiente_acumulado"], Decimal("150.00"))
        self.assertEqual(rep_d1["total_ingresos"], Decimal("180.00"))
        self.assertEqual(rep_d1["cobros_cuentas_del_dia_total"], Decimal("180.00"))
        self.assertEqual([row["pago_id"] for row in rep_d1["cobros_cuentas_del_dia"]], [p_d1.pk])

        # Historical check: Day D+2 (no duplication of income!)
        rep_d2 = datos_reporte_diario(day_d2)
        self.assertEqual(rep_d2["total_apertura"], Decimal("180.00"))
        self.assertEqual(rep_d2["total_pagos_registrados"], Decimal("30.00"))
        self.assertEqual(rep_d2["total_ingresos"], Decimal("30.00"))
        self.assertEqual(rep_d2["saldo_esperado"], Decimal("210.00"))
        self.assertEqual(rep_d2["cuentas_generadas_total"], Decimal("0.00"))
        self.assertEqual(rep_d2["cartera_generada_acumulada"], Decimal("330.00"))
        self.assertEqual(rep_d2["cartera_pagada_acumulada"], Decimal("210.00"))
        self.assertEqual(rep_d2["cartera_saldo_pendiente_acumulado"], Decimal("120.00"))
        self.assertEqual(rep_d2["cobros_cuentas_del_dia_total"], Decimal("30.00"))
        self.assertEqual(
            [(row["pago_id"], row["cuenta_id"], row["atencion_id"], row["importe"]) for row in rep_d2["cobros_cuentas_del_dia"]],
            [
                (p_d2_a.pk, cuenta_1.pk, cuenta_1.atencion_id, Decimal("10.00")),
                (p_d2_b.pk, cuenta_2.pk, cuenta_2.atencion_id, Decimal("20.00")),
            ],
        )
        # Movement descriptions include origin account & attention without duplicating rows
        self.assertEqual(len(rep_d2["movimientos"]), 3)
        descriptions = " | ".join(m.descripcion_reporte for m in rep_d2["movimientos"])
        self.assertIn(f"Cuenta #{cuenta_1.pk}", descriptions)
        self.assertIn(f"Atención #{cuenta_1.atencion_id}", descriptions)
        self.assertIn(f"Cuenta #{cuenta_2.pk}", descriptions)
        self.assertIn(f"Atención #{cuenta_2.atencion_id}", descriptions)

        # HTML view renders all three sections clearly
        html_resp = self.client.get(reverse("finanzas:caja_reporte"), {"fecha": day_d2.isoformat()})
        self.assertEqual(html_resp.status_code, 200)
        self.assertContains(html_resp, "Cartera pendiente acumulada a esta fecha")
        self.assertContains(html_resp, "Cobros del día sobre cuentas por cobrar")
        self.assertContains(html_resp, f"Atención #{cuenta_2.atencion_id}")

        # Excel export reflects exact totals and new sheets
        excel_resp = self.client.get(reverse("finanzas:caja_reporte_excel"), {"fecha": day_d2.isoformat()})
        self.assertEqual(excel_resp.status_code, 200)
        wb = load_workbook(BytesIO(excel_resp.content))
        self.assertIn("Cartera pendiente", wb.sheetnames)
        self.assertIn("Cobros del día", wb.sheetnames)
        summary_map = {row[0]: row[1] for row in wb["Resumen"].iter_rows(values_only=True)}
        self.assertEqual(summary_map["Ingresos efectivamente recibidos"], 30.0)
        self.assertEqual(summary_map["Cartera acumulada generada hasta la fecha (no es efectivo)"], 330.0)
        self.assertEqual(summary_map["Cartera pagada acumulada hasta la fecha"], 210.0)
        self.assertEqual(summary_map["Cartera pendiente acumulada a esta fecha (no es efectivo)"], 120.0)
        self.assertEqual(summary_map["Cobros del día sobre cuentas por cobrar (informativo, ya en ingresos)"], 30.0)

        # PDF export succeeds and produces valid PDF bytes
        pdf_resp = self.client.get(reverse("finanzas:caja_reporte_pdf"), {"fecha": day_d2.isoformat()})
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b"%PDF-"))

    def test_reporte_diario_carga_inicial_y_consulta_explicita_sincronizan_selector_encabezado_y_enlaces(self):
        controlled_today = date(2026, 12, 31)
        with patch("finanzas.views.timezone.localdate", return_value=controlled_today), \
             patch("finanzas.forms.timezone.localdate", return_value=controlled_today):
            initial_resp = self.client.get(reverse("finanzas:caja_reporte"))

        self.assertEqual(initial_resp.status_code, 200)
        self.assertEqual(initial_resp.context["reporte"]["fecha"], controlled_today)
        self.assertContains(initial_resp, 'value="2026-12-31"')
        self.assertContains(initial_resp, 'autocomplete="off"')
        self.assertNotContains(initial_resp, 'value="31/12/2026"')
        self.assertContains(initial_resp, "<h2 class=\"h4 mb-0\">31/12/2026</h2>", html=True)
        self.assertContains(initial_resp, '?fecha=2026-12-30')
        self.assertContains(initial_resp, '?fecha=2027-01-01')
        self.assertContains(initial_resp, f"{reverse('finanzas:caja_reporte_pdf')}?fecha=2026-12-31")
        self.assertContains(initial_resp, f"{reverse('finanzas:caja_reporte_excel')}?fecha=2026-12-31")

        explicit_resp = self.client.get(reverse("finanzas:caja_reporte"), {"fecha": "2026-12-30"})
        self.assertEqual(explicit_resp.status_code, 200)
        self.assertEqual(explicit_resp.context["reporte"]["fecha"], date(2026, 12, 30))
        self.assertContains(explicit_resp, 'value="2026-12-30"')
        self.assertContains(explicit_resp, "<h2 class=\"h4 mb-0\">30/12/2026</h2>", html=True)
        self.assertContains(explicit_resp, '?fecha=2026-12-29')
        self.assertContains(explicit_resp, '?fecha=2026-12-31')
        self.assertContains(explicit_resp, f"{reverse('finanzas:caja_reporte_pdf')}?fecha=2026-12-30")
        self.assertContains(explicit_resp, f"{reverse('finanzas:caja_reporte_excel')}?fecha=2026-12-30")

    def test_caja_crear_invalido_conserva_contexto_de_cajas_existentes(self):
        resp = self.client.post(reverse("finanzas:caja_crear"), {"nombre": "Principal"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["caja_form"].errors)
        boxes = resp.context["boxes"]
        principal = next(box for box in boxes if box.pk == self.box.pk)
        self.assertEqual(principal.sesion_abierta, self.session)
        self.assertIsNotNone(principal.saldo_medio)
        self.assertContains(resp, "Sesión abierta")

    def test_pagos_lista_muestra_paginacion_y_conserva_filtro_q(self):
        sale = registrar_venta(
            fecha=date(2026, 12, 28),
            propietario_id=self.owner.pk,
            detalles=[{"producto_id": self.product.pk, "cantidad": 2}],
        )
        for _ in range(26):
            registrar_pago_venta(
                venta_id=sale.pk,
                importe=Decimal("1.00"),
                medios=[{"medio": "EFECTIVO", "importe": Decimal("1.00")}],
                sesion_caja_id=self.session.pk,
                idempotencia=uuid.uuid4(),
                responsable=self.user,
            )

        page1 = self.client.get(reverse("finanzas:pagos"), {"q": "EFECTIVO"})
        self.assertEqual(page1.status_code, 200)
        self.assertContains(page1, "1 / 2")
        self.assertContains(page1, "?q=EFECTIVO&page=2")

        page2 = self.client.get(reverse("finanzas:pagos"), {"q": "EFECTIVO", "page": "2"})
        self.assertEqual(page2.status_code, 200)
        self.assertContains(page2, "2 / 2")
        self.assertContains(page2, "?q=EFECTIVO&page=1")


class FinanzasPagosConcurrenciaTests(TransactionTestCase):
    reset_sequences = True

    def _setup_accounts(self, count=1):
        user = get_user_model().objects.create_user(username="conc-fin", password="Clave-segura-123")
        owner = Propietario.objects.create(nombre="Conc Fin", dni="conc-fin-1", telefono="70001111")
        pet = Mascota.objects.create(propietario=owner, nombre="Kira")
        service = Servicio.objects.create(nombre="Baño Conc Fin", precio=Decimal("100.00"), duracion_estimada=45)
        box = Caja.objects.create(nombre="Caja Conc Fin")
        session = abrir_sesion_caja(caja_id=box.pk, saldo_inicial=Decimal("0.00"), responsable=user)
        accounts = []
        for idx in range(count):
            when = timezone.now() + timedelta(hours=2 + idx * 2)
            cita = crear_cita(mascota_id=pet.pk, fecha_hora=when, servicio_ids=[service.pk])
            atencion = registrar_atencion(
                cita_id=cita.pk,
                cobertura_por_servicio={str(service.pk): DetalleAtencion.INDIVIDUAL},
                importe_total_sesion=Decimal("100.00"),
                fecha=when,
            )
            accounts.append(atencion.cuenta_por_cobrar)
        return user, session, accounts

    def test_concurrencia_dos_pagos_sobre_misma_cuenta_solo_uno_prospera(self):
        user, session, [cuenta] = self._setup_accounts(count=1)
        barrier = Barrier(2)

        def pay(_):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                registrar_pago_cuenta(
                    cuenta_id=cuenta.pk,
                    importe=Decimal("100.00"),
                    medios=[
                        {"medio": "EFECTIVO", "importe": Decimal("60.00")},
                        {"medio": "QR", "importe": Decimal("40.00")},
                    ],
                    sesion_caja_id=session.pk,
                    idempotencia=uuid.uuid4(),
                    responsable=user,
                )
                return "ok"
            except ValidationError:
                return "validation_error"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(pay, [1, 2]))

        self.assertEqual(results.count("ok"), 1)
        self.assertEqual(results.count("validation_error"), 1)
        cuenta.refresh_from_db()
        self.assertEqual(cuenta.estado, CuentaPorCobrar.PAGADA)
        self.assertEqual(cuenta.saldo_pendiente, Decimal("0.00"))
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(DetallePagoMedio.objects.count(), 2)
        self.assertEqual(MovimientoCaja.objects.count(), 2)

    def test_colision_concurrente_de_uuid_idempotencia_entre_cuentas_distintas_devuelve_validation_error(self):
        user, session, [cuenta_a, cuenta_b] = self._setup_accounts(count=2)
        shared_uuid = uuid.uuid4()
        barrier = Barrier(2)

        def pay_account(cuenta_id):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                registrar_pago_cuenta(
                    cuenta_id=cuenta_id,
                    importe=Decimal("50.00"),
                    medios=[{"medio": "EFECTIVO", "importe": Decimal("50.00")}],
                    sesion_caja_id=session.pk,
                    idempotencia=shared_uuid,
                    responsable=user,
                )
                return "ok"
            except ValidationError:
                return "validation_error"
            except IntegrityError:
                return "integrity_error"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(pay_account, [cuenta_a.pk, cuenta_b.pk]))

        self.assertNotIn("integrity_error", results)
        self.assertEqual(results.count("ok"), 1)
        self.assertEqual(results.count("validation_error"), 1)
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(MovimientoCaja.objects.count(), 1)
        cuenta_a.refresh_from_db()
        cuenta_b.refresh_from_db()
        self.assertEqual(sorted([cuenta_a.importe_pagado, cuenta_b.importe_pagado]), [Decimal("0.00"), Decimal("50.00")])
