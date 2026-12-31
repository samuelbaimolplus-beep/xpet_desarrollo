from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from inventario.models import Venta
from inventario.operaciones import confirmar_venta_pagada
from servicios.contrataciones import habilitar_contratacion_pagada
from .models import ArqueoCajaMedio, Caja, CuentaPorCobrar, DetallePagoMedio, MovimientoCaja, Pago, SesionCaja


def _decimal_finito(value, field):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({field: "Ingresa un importe válido."})
    if not amount.is_finite():
        raise ValidationError({field: "Ingresa un importe válido."})
    if amount.copy_abs() >= Decimal("10000000000"):
        raise ValidationError({field: "El importe supera el máximo permitido."})
    try:
        if amount.quantize(Decimal("0.01")) != amount:
            raise ValidationError({field: "El importe admite como máximo dos decimales."})
    except InvalidOperation:
        raise ValidationError({field: "Ingresa un importe válido."})
    return amount


def _normalizar_medios(importe, medios):
    total = _decimal_finito(importe, "importe")
    if total <= 0: raise ValidationError({"importe": "El importe debe ser mayor que cero."})
    if not medios: raise ValidationError({"medios": "Registra al menos un medio de pago."})
    normalized = []; seen = set(); valid = dict(Pago.MEDIOS)
    for item in medios:
        medium = item["medio"]; value = _decimal_finito(item["importe"], "medios")
        if medium not in valid: raise ValidationError({"medios": "Selecciona un medio de pago válido."})
        if medium in seen: raise ValidationError({"medios": "Cada medio debe aparecer una sola vez en la distribución."})
        if value <= 0: raise ValidationError({"medios": "Cada importe por medio debe ser mayor que cero."})
        seen.add(medium); normalized.append((medium, value))
    if sum((value for _, value in normalized), Decimal("0.00")) != total:
        raise ValidationError({"medios": "La suma de medios debe coincidir exactamente con el importe del pago."})
    return normalized


def _repeticion_pago(*, idempotencia, venta_id, cuenta_id, importe, medios):
    payment = Pago.objects.filter(idempotencia=idempotencia).first()
    if not payment: return None
    same_source = payment.venta_id == venta_id and payment.cuenta_por_cobrar_id == cuenta_id
    previous = [(row.medio, row.importe) for row in payment.detalles_medio.order_by("medio")]
    requested = sorted(medios, key=lambda row: row[0])
    if not same_source or payment.importe != importe or previous != requested:
        raise ValidationError("La clave de operación ya se usó con datos distintos.")
    return payment


def _sesion_abierta(session_id):
    session = SesionCaja.objects.select_for_update().select_related("caja").filter(pk=session_id, estado=SesionCaja.ABIERTA, caja__activa=True).first()
    if not session: raise ValidationError({"sesion_caja": "Selecciona una sesión de caja abierta."})
    return session


def _validar_responsable(responsable):
    if not responsable or not getattr(responsable, "is_authenticated", False):
        raise ValidationError({"responsable": "No se pudo identificar a la persona responsable."})
    return responsable


def _crear_pago_y_movimientos(*, importe, venta=None, cuenta=None, fecha_pago=None, idempotencia, medios, session, responsable):
    payment_time = fecha_pago or timezone.now()
    try:
        with transaction.atomic():
            payment = Pago.objects.create(
                venta=venta, cuenta_por_cobrar=cuenta, importe=importe,
                fecha_pago=payment_time, idempotencia=idempotencia,
            )
    except IntegrityError:
        replay = _repeticion_pago(
            idempotencia=idempotencia,
            venta_id=venta.pk if venta else None,
            cuenta_id=cuenta.pk if cuenta else None,
            importe=importe,
            medios=medios,
        )
        if replay:
            return replay
        raise
    for medium, value in medios:
        detail = DetallePagoMedio.objects.create(pago=payment, medio=medium, importe=value)
        MovimientoCaja.objects.create(
            caja=session.caja, sesion=session, fecha=payment_time,
            tipo_movimiento=MovimientoCaja.INGRESO,
            importe=detail.importe, descripcion=f"Pago #{payment.pk}", medio=detail.medio,
            detalle_pago_medio=detail, responsable=responsable,
        )
    return payment

@transaction.atomic
def crear_caja(*, nombre):
    name = (nombre or "").strip()
    if not name: raise ValidationError({"nombre": "El nombre de la caja es obligatorio."})
    return Caja.objects.create(nombre=name)

@transaction.atomic
def abrir_sesion_caja(*, caja_id, saldo_inicial, responsable):
    responsible = _validar_responsable(responsable)
    cashbox = Caja.objects.select_for_update().filter(pk=caja_id, activa=True).first()
    if not cashbox: raise ValidationError("La caja no existe o está inactiva.")
    opening = _decimal_finito(saldo_inicial, "saldo_inicial")
    if opening < 0: raise ValidationError({"saldo_inicial": "El saldo inicial no puede ser negativo."})
    if SesionCaja.objects.filter(caja=cashbox, estado=SesionCaja.ABIERTA).exists():
        raise ValidationError("La caja ya tiene una sesión abierta.")
    return SesionCaja.objects.create(
        caja=cashbox, saldo_inicial=opening, abierta_por=responsible,
        estado=SesionCaja.ABIERTA,
    )

@transaction.atomic
def registrar_pago_contratacion(*, cuenta_id, importe, medios, sesion_caja_id, idempotencia, responsable, fecha_pago=None):
    responsible = _validar_responsable(responsable)
    account = CuentaPorCobrar.objects.select_for_update(of=("self",)).select_related("contratacion").get(pk=cuenta_id)
    amount = _decimal_finito(importe, "importe"); normalized = _normalizar_medios(amount, medios)
    replay = _repeticion_pago(idempotencia=idempotencia, venta_id=None, cuenta_id=account.pk, importe=amount, medios=normalized)
    if replay: return replay
    if account.estado != CuentaPorCobrar.PENDIENTE or account.importe_pagado != 0:
        raise ValidationError("La cuenta del paquete ya fue saldada o no está pendiente.")
    if amount != account.importe_total or amount != account.saldo_pendiente:
        raise ValidationError({"importe": "Los paquetes requieren un único pago completo; no se permiten pagos parciales ni sobrepagos."})
    contract = account.contratacion
    if contract.estado != contract.PENDIENTE_PAGO:
        raise ValidationError("La contratación no está pendiente de pago.")
    session = _sesion_abierta(sesion_caja_id)
    payment = _crear_pago_y_movimientos(
        importe=amount, cuenta=account, fecha_pago=fecha_pago, idempotencia=idempotencia,
        medios=normalized, session=session, responsable=responsible,
    )
    account.importe_pagado = amount; account.saldo_pendiente = Decimal("0.00"); account.estado = CuentaPorCobrar.PAGADA
    account.save(update_fields=["importe_pagado", "saldo_pendiente", "estado"])
    habilitar_contratacion_pagada(contratacion_id=contract.pk)
    return payment


@transaction.atomic
def registrar_pago_cuenta(*, cuenta_id, importe, medios, sesion_caja_id, idempotencia, responsable, fecha_pago=None):
    """Collect an attention account, retaining package full-payment activation rules."""
    responsible = _validar_responsable(responsable)
    account = CuentaPorCobrar.objects.select_for_update(of=("self",)).select_related("contratacion", "atencion").get(pk=cuenta_id)
    if account.contratacion_id:
        return registrar_pago_contratacion(cuenta_id=cuenta_id, importe=importe, medios=medios,
            sesion_caja_id=sesion_caja_id, idempotencia=idempotencia,
            responsable=responsible, fecha_pago=fecha_pago)
    amount = _decimal_finito(importe, "importe"); normalized = _normalizar_medios(amount, medios)
    replay = _repeticion_pago(idempotencia=idempotencia, venta_id=None, cuenta_id=account.pk, importe=amount, medios=normalized)
    if replay: return replay
    if account.estado != CuentaPorCobrar.PENDIENTE:
        raise ValidationError("La cuenta ya fue pagada.")
    if amount > account.saldo_pendiente:
        raise ValidationError({"importe": "El pago excede el saldo pendiente."})
    session = _sesion_abierta(sesion_caja_id)
    payment = _crear_pago_y_movimientos(importe=amount, cuenta=account, fecha_pago=fecha_pago,
                                        idempotencia=idempotencia, medios=normalized, session=session,
                                        responsable=responsible)
    account.importe_pagado += amount
    account.saldo_pendiente -= amount
    if account.saldo_pendiente == 0:
        account.estado = CuentaPorCobrar.PAGADA
    account.save(update_fields=["importe_pagado", "saldo_pendiente", "estado"])
    return payment

@transaction.atomic
def registrar_pago_venta(*, venta_id, importe, medios, sesion_caja_id, idempotencia, responsable, fecha_pago=None):
    responsible = _validar_responsable(responsable)
    sale = Venta.objects.select_for_update().get(pk=venta_id)
    amount = _decimal_finito(importe, "importe"); normalized = _normalizar_medios(amount, medios)
    replay = _repeticion_pago(idempotencia=idempotencia, venta_id=sale.pk, cuenta_id=None, importe=amount, medios=normalized)
    if replay: return replay
    if sale.estado != Venta.PENDIENTE_PAGO:
        raise ValidationError("La venta ya fue confirmada y no admite más pagos.")
    paid_before = sum(sale.pagos.values_list("importe", flat=True), Decimal("0.00"))
    balance = sale.total - paid_before
    if amount > balance:
        raise ValidationError({"importe": f"El pago excede el saldo pendiente de Bs {balance:.2f}."})
    session = _sesion_abierta(sesion_caja_id)
    payment = _crear_pago_y_movimientos(
        importe=amount, venta=sale, fecha_pago=fecha_pago, idempotencia=idempotencia,
        medios=normalized, session=session, responsable=responsible,
    )
    paid_total = paid_before + amount
    if paid_total == sale.total:
        confirmar_venta_pagada(venta_id=sale.pk, total_pagado=paid_total)
    return payment

@transaction.atomic
def registrar_egreso(*, sesion_caja_id, importe, descripcion, medio, responsable, fecha=None):
    session = _sesion_abierta(sesion_caja_id)
    amount = _decimal_finito(importe, "importe")
    description = (descripcion or "").strip()
    responsible = _validar_responsable(responsable)
    if amount <= 0: raise ValidationError({"importe": "El importe debe ser mayor que cero."})
    if not description: raise ValidationError({"descripcion": "El motivo del egreso es obligatorio."})
    if medio not in dict(Pago.MEDIOS): raise ValidationError({"medio": "Selecciona un medio válido."})
    available = saldos_por_medio(session)[medio]
    if amount > available:
        label = dict(Pago.MEDIOS)[medio]
        raise ValidationError({
            "importe": f"Saldo insuficiente en {label}. Disponible: Bs {available:.2f}."
        })
    return MovimientoCaja.objects.create(
        caja=session.caja, sesion=session, fecha=fecha or timezone.now(),
        tipo_movimiento=MovimientoCaja.EGRESO, importe=amount,
        descripcion=description, medio=medio, responsable=responsible,
    )


@transaction.atomic
def cerrar_sesion_caja(*, sesion_id, conteo_por_medio, responsable, observaciones=""):
    session = SesionCaja.objects.select_for_update().select_related("caja").get(pk=sesion_id)
    if session.estado != SesionCaja.ABIERTA: raise ValidationError("La sesión ya está cerrada.")
    responsible = _validar_responsable(responsable)
    valid_media = {medium for medium, _ in Pago.MEDIOS}
    if not isinstance(conteo_por_medio, dict) or set(conteo_por_medio) != valid_media:
        raise ValidationError({"conteo_por_medio": "Registra el saldo contado de cada medio de pago."})

    counted_by_medium = {
        medium: _decimal_finito(conteo_por_medio[medium], f"contado_{medium.lower()}")
        for medium, _ in Pago.MEDIOS
    }
    for medium, amount in counted_by_medium.items():
        if amount < 0:
            raise ValidationError({f"contado_{medium.lower()}": "El saldo contado no puede ser negativo."})

    expected_by_medium = saldos_por_medio(session)
    expected = sum(expected_by_medium.values(), Decimal("0.00"))
    counted = sum(counted_by_medium.values(), Decimal("0.00"))
    session.fecha_hora_cierre = timezone.now()
    session.cerrada_por = responsible
    session.observaciones_cierre = (observaciones or "").strip()
    session.saldo_esperado = expected
    session.saldo_contado = counted
    session.diferencia = counted - expected
    session.estado = SesionCaja.CERRADA
    session.save(update_fields=[
        "fecha_hora_cierre", "cerrada_por", "observaciones_cierre",
        "saldo_esperado", "saldo_contado", "diferencia", "estado",
    ])
    ArqueoCajaMedio.objects.bulk_create([
        ArqueoCajaMedio(
            sesion=session, medio=medium, saldo_esperado=expected_by_medium[medium],
            saldo_contado=counted_by_medium[medium],
            diferencia=counted_by_medium[medium] - expected_by_medium[medium],
        )
        for medium, _ in Pago.MEDIOS
    ])
    return session


def saldos_por_medio(sesion):
    balances = {medium: Decimal("0.00") for medium, _ in Pago.MEDIOS}
    balances["EFECTIVO"] += sesion.saldo_inicial
    for movement in sesion.movimientos.all():
        if movement.tipo_movimiento == MovimientoCaja.INGRESO: balances[movement.medio] += movement.importe
        else: balances[movement.medio] -= movement.importe
    return balances


def saldo_por_medio(sesion):
    balances = saldos_por_medio(sesion)
    cash = balances["EFECTIVO"]; qr = balances["QR"]
    others = sum((value for medium, value in balances.items() if medium not in {"EFECTIVO", "QR"}), Decimal("0.00"))
    return {"efectivo": cash, "qr": qr, "otros": others, "total": cash + qr + others}
