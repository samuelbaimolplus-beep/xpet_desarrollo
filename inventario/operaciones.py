from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from propietarios.models import Propietario
from .models import (Categoria, Compra, DetalleCompra, DetalleVenta, MovimientoInventario,
                     Producto, Proveedor, Venta)


def _bloquear_productos(product_ids):
    ids = sorted(set(product_ids))
    products = list(Producto.objects.select_for_update().filter(pk__in=ids).order_by("pk"))
    by_id = {product.pk: product for product in products}
    missing = set(ids) - set(by_id)
    if missing:
        raise ValidationError("Uno o más productos ya no existen.")
    inactive = [p.nombre for p in products if not p.activo]
    if inactive:
        raise ValidationError(f"No se pueden operar productos inactivos: {', '.join(inactive)}.")
    return by_id

@transaction.atomic
def registrar_compra(*, proveedor_id, fecha, observaciones, detalles):
    """Registra la compra, sus detalles y una entrada por cada detalle, atómicamente."""
    if not detalles:
        raise ValidationError("La compra debe incluir al menos un detalle.")
    proveedor = Proveedor.objects.select_for_update().filter(pk=proveedor_id, activo=True).first()
    if not proveedor:
        raise ValidationError("El proveedor no existe o está inactivo.")
    products = _bloquear_productos([line["producto_id"] for line in detalles])
    normalized = []
    for line in detalles:
        quantity = int(line["cantidad"])
        cost = Decimal(line["costo_unitario"])
        if quantity <= 0 or cost < 0:
            raise ValidationError("Las cantidades deben ser positivas y los costos no negativos.")
        product = products[line["producto_id"]]
        normalized.append((product, quantity, cost, cost * quantity))
    total = sum((subtotal for _, _, _, subtotal in normalized), Decimal("0.00"))
    purchase = Compra.objects.create(proveedor=proveedor, fecha=fecha, observaciones=observaciones.strip(), total=total)
    for product, quantity, cost, subtotal in normalized:
        detail = DetalleCompra.objects.create(compra=purchase, producto=product, cantidad=quantity, costo_unitario=cost, subtotal=subtotal)
        product.stock_actual += quantity
        product.save(update_fields=["stock_actual", "actualizado"])
        MovimientoInventario.objects.create(
            producto=product, tipo_movimiento=MovimientoInventario.COMPRA, cantidad=quantity,
            motivo=f"Compra #{purchase.pk}", detalle_compra=detail,
        )
    return purchase

@transaction.atomic
def ajustar_stock(*, producto_id, tipo_movimiento, cantidad, motivo):
    if tipo_movimiento not in {MovimientoInventario.AJUSTE_ENTRADA, MovimientoInventario.AJUSTE_SALIDA}:
        raise ValidationError("El tipo de movimiento debe ser un ajuste de entrada o salida.")
    if int(cantidad) <= 0:
        raise ValidationError({"cantidad": "La cantidad debe ser mayor a cero."})
    reason = (motivo or "").strip()
    if not reason:
        raise ValidationError({"motivo": "El motivo del ajuste es obligatorio."})
    product = _bloquear_productos([producto_id])[producto_id]
    if tipo_movimiento == MovimientoInventario.AJUSTE_SALIDA and product.stock_actual < int(cantidad):
        raise ValidationError({"cantidad": f"Stock insuficiente. Disponible: {product.stock_actual}."})
    delta = int(cantidad) if tipo_movimiento == MovimientoInventario.AJUSTE_ENTRADA else -int(cantidad)
    product.stock_actual += delta
    product.save(update_fields=["stock_actual", "actualizado"])
    return MovimientoInventario.objects.create(producto=product, tipo_movimiento=tipo_movimiento, cantidad=int(cantidad), motivo=reason)

@transaction.atomic
def registrar_venta(*, fecha, propietario_id=None, detalles):
    """Crea una venta pendiente con precios históricos; no reserva ni descuenta stock."""
    if not detalles:
        raise ValidationError("La venta debe incluir al menos un producto.")
    owner = None
    if propietario_id:
        owner = Propietario.objects.filter(pk=propietario_id, activo=True).first()
        if not owner:
            raise ValidationError("El propietario no existe o está inactivo.")
    products = _bloquear_productos([line["producto_id"] for line in detalles])
    needed = {}
    normalized = []
    for line in detalles:
        product_id = line["producto_id"]
        quantity = int(line["cantidad"])
        if quantity <= 0:
            raise ValidationError("Las cantidades de venta deben ser mayores a cero.")
        product = products[product_id]
        needed[product_id] = needed.get(product_id, 0) + quantity
        normalized.append((product, quantity, product.precio_venta, product.precio_venta * quantity))
    for product_id, amount in needed.items():
        product = products[product_id]
        if product.stock_actual < amount:
            raise ValidationError({"detalles": f"Stock insuficiente para {product.nombre}. Disponible: {product.stock_actual}; solicitado: {amount}."})
    total = sum((subtotal for _, _, _, subtotal in normalized), Decimal("0.00"))
    if total <= 0:
        raise ValidationError("El total de la venta debe ser mayor que cero.")
    sale = Venta.objects.create(propietario=owner, fecha=fecha, total=total, estado=Venta.PENDIENTE_PAGO)
    for product, quantity, price, subtotal in normalized:
        DetalleVenta.objects.create(venta=sale, producto=product, cantidad=quantity, precio_unitario=price, subtotal=subtotal)
    return sale

@transaction.atomic
def confirmar_venta_pagada(*, venta_id, total_pagado):
    """Called by Finance inside its transaction after summing persisted payments.

    This function intentionally creates no payment records. It verifies the amount passed
    by Finance, rechecks stock under row locks, then confirms the sale and generates one
    outbound movement per sale detail. No HTTP route exposes this integration hook.
    """
    sale = Venta.objects.select_for_update().get(pk=venta_id)
    if sale.estado != Venta.PENDIENTE_PAGO:
        raise ValidationError("La venta no está pendiente de confirmación.")
    paid = Decimal(total_pagado)
    if paid != sale.total:
        raise ValidationError({"total_pagado": "La venta solo puede confirmarse cuando los pagos cubran exactamente el total."})
    details = list(sale.detalles.select_related("producto").order_by("producto_id", "pk"))
    if not details:
        raise ValidationError("No se puede confirmar una venta sin detalles.")
    products = _bloquear_productos([detail.producto_id for detail in details])
    needed = {}
    for detail in details:
        needed[detail.producto_id] = needed.get(detail.producto_id, 0) + detail.cantidad
    for product_id, amount in needed.items():
        product = products[product_id]
        if product.stock_actual < amount:
            raise ValidationError({"detalles": f"Stock insuficiente para {product.nombre} al confirmar la venta. Disponible: {product.stock_actual}; solicitado: {amount}."})
    for detail in details:
        product = products[detail.producto_id]
        product.stock_actual -= detail.cantidad
        product.save(update_fields=["stock_actual", "actualizado"])
        MovimientoInventario.objects.create(
            producto=product, tipo_movimiento=MovimientoInventario.VENTA, cantidad=detail.cantidad,
            motivo=f"Venta #{sale.pk}", detalle_venta=detail,
        )
    sale.estado = Venta.CONFIRMADA
    sale.save(update_fields=["estado"])
    return sale
