from datetime import date
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from propietarios.models import Mascota, Propietario
from .models import Contratacion, Paquete, Sesion

@transaction.atomic
def registrar_contratacion(*, propietario_id, mascota_id, paquete_id, fecha_referencia, fecha_contratacion=None):
    """Crea un contrato pendiente de pago y materializa su historial de sesiones."""
    try:
        mascota = Mascota.objects.select_for_update().select_related("propietario").get(pk=mascota_id, activo=True)
    except Mascota.DoesNotExist as exc:
        raise ValidationError("La mascota no existe o está inactiva.") from exc
    try:
        propietario = Propietario.objects.get(pk=propietario_id, activo=True)
    except Propietario.DoesNotExist as exc:
        raise ValidationError("El propietario no existe o está inactivo.") from exc
    if mascota.propietario_id != propietario.pk:
        raise ValidationError({"mascota": "La mascota seleccionada no pertenece al propietario."})
    try:
        paquete = Paquete.objects.select_for_update().get(pk=paquete_id, activo=True)
    except Paquete.DoesNotExist as exc:
        raise ValidationError("El paquete no existe o está inactivo.") from exc
    if paquete.precio <= 0:
        raise ValidationError("El precio del paquete debe ser mayor que cero para generar una cuenta por cobrar.")
    if Contratacion.objects.filter(mascota=mascota, estado=Contratacion.VIGENTE).exists():
        raise ValidationError({"mascota": "La mascota ya tiene una contratación vigente."})
    contract = Contratacion.objects.create(
        propietario=propietario,
        mascota=mascota,
        paquete=paquete,
        fecha_contratacion=fecha_contratacion or timezone.localdate(),
        fecha_referencia=fecha_referencia,
        precio_contratado=paquete.precio,
        modalidad_contratada=paquete.modalidad,
        intervalo_dias_contratado=paquete.intervalo_dias,
        estado=Contratacion.PENDIENTE_PAGO,
    )
    from finanzas.models import CuentaPorCobrar
    CuentaPorCobrar.objects.create(
        contratacion=contract, importe_total=contract.precio_contratado, importe_pagado=0,
        saldo_pendiente=contract.precio_contratado, estado=CuentaPorCobrar.PENDIENTE,
    )
    Sesion.objects.bulk_create([
        Sesion(contratacion=contract, numero_sesion=n, estado=Sesion.DISPONIBLE)
        for n in range(1, paquete.cantidad_sesiones + 1)
    ])
    return contract

@transaction.atomic
def utilizar_sesion(*, sesion_id, fecha_utilizacion=None):
    """Application hook for the future attention flow; never consumes a session while unpaid."""
    session = Sesion.objects.select_for_update().select_related("contratacion").get(pk=sesion_id)
    contract = Contratacion.objects.select_for_update().get(pk=session.contratacion_id)
    if contract.estado != Contratacion.VIGENTE:
        raise ValidationError("La contratación debe estar vigente y pagada para utilizar sesiones.")
    when = fecha_utilizacion or timezone.localdate()
    if session.estado != Sesion.DISPONIBLE:
        raise ValidationError("La sesión ya no está disponible.")
    if when < session.fecha_elegible_desde:
        raise ValidationError({"fecha_utilizacion": f"La sesión podrá utilizarse desde {session.fecha_elegible_desde:%d/%m/%Y}."})
    session.estado = Sesion.UTILIZADA
    session.fecha_utilizacion = when
    session.save(update_fields=["estado", "fecha_utilizacion"])
    if not contract.sesiones.filter(estado=Sesion.DISPONIBLE).exists():
        contract.estado = Contratacion.FINALIZADA
        contract.save(update_fields=["estado"])
    return session

@transaction.atomic
def perder_sesion(*, sesion_id, fecha_perdida=None):
    """Application hook for the future appointment cancellation flow."""
    session = Sesion.objects.select_for_update().select_related("contratacion").get(pk=sesion_id)
    contract = Contratacion.objects.select_for_update().get(pk=session.contratacion_id)
    if contract.estado != Contratacion.VIGENTE:
        raise ValidationError("Solo se pueden perder sesiones de una contratación vigente.")
    if session.estado != Sesion.DISPONIBLE:
        raise ValidationError("Solo se puede perder una sesión disponible.")
    session.estado = Sesion.PERDIDA
    session.fecha_perdida = fecha_perdida or timezone.localdate()
    session.save(update_fields=["estado", "fecha_perdida"])
    if not contract.sesiones.filter(estado=Sesion.DISPONIBLE).exists():
        contract.estado = Contratacion.FINALIZADA
        contract.save(update_fields=["estado"])
    return session


@transaction.atomic
def habilitar_contratacion_pagada(*, contratacion_id):
    """Finance-only hook: activate only after its persisted account is fully settled."""
    contract = Contratacion.objects.select_for_update().select_related("mascota").get(pk=contratacion_id)
    contract.mascota.__class__.objects.select_for_update().get(pk=contract.mascota_id)
    if contract.estado != Contratacion.PENDIENTE_PAGO:
        raise ValidationError("La contratación no está pendiente de pago.")
    from finanzas.models import CuentaPorCobrar
    try:
        account = CuentaPorCobrar.objects.select_for_update().get(contratacion=contract)
    except CuentaPorCobrar.DoesNotExist as exc:
        raise ValidationError("La contratación no tiene una cuenta por cobrar registrada.") from exc
    if account.estado != "PAGADA" or account.saldo_pendiente != 0 or account.importe_pagado != contract.precio_contratado:
        raise ValidationError("La cuenta por cobrar debe estar pagada completamente para habilitar la contratación.")
    if Contratacion.objects.filter(mascota_id=contract.mascota_id, estado=Contratacion.VIGENTE).exclude(pk=contract.pk).exists():
        raise ValidationError({"mascota": "La mascota ya tiene otra contratación vigente."})
    contract.estado = Contratacion.VIGENTE
    contract.save(update_fields=["estado"])
    return contract
