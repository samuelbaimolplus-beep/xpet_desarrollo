from decimal import Decimal
import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from servicios.models import Contratacion

class CuentaPorCobrar(models.Model):
    PENDIENTE = "PENDIENTE"
    PAGADA = "PAGADA"
    ESTADOS = [(PENDIENTE, "Pendiente"), (PAGADA, "Pagada")]

    contratacion = models.OneToOneField(Contratacion, on_delete=models.PROTECT, related_name="cuenta_por_cobrar", null=True, blank=True)
    atencion = models.OneToOneField("agenda.Atencion", on_delete=models.PROTECT, related_name="cuenta_por_cobrar", null=True, blank=True)
    fecha_generacion = models.DateField(default=timezone.localdate)
    importe_total = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    importe_pagado = models.DecimalField(max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    saldo_pendiente = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])
    estado = models.CharField(max_length=12, choices=ESTADOS, default=PENDIENTE)

    class Meta:
        ordering = ["-fecha_generacion", "-id"]
        constraints = [
            models.CheckConstraint(condition=(Q(contratacion__isnull=False, atencion__isnull=True) | Q(contratacion__isnull=True, atencion__isnull=False)), name="cuenta_origen_exclusivo"),
            models.CheckConstraint(condition=Q(importe_total__gt=0), name="cuenta_total_positivo"),
            models.CheckConstraint(condition=Q(importe_pagado__gte=0), name="cuenta_pagado_no_negativo"),
            models.CheckConstraint(condition=Q(saldo_pendiente__gte=0), name="cuenta_saldo_no_negativo"),
            models.CheckConstraint(condition=Q(importe_pagado__lte=F("importe_total")), name="cuenta_no_sobrepagada"),
            models.CheckConstraint(condition=Q(importe_pagado=F("importe_total") - F("saldo_pendiente")), name="cuenta_saldo_consistente"),
            models.CheckConstraint(condition=Q(estado="PENDIENTE", saldo_pendiente__gt=0) | Q(estado="PAGADA", saldo_pendiente=0), name="cuenta_estado_consistente"),
        ]

    @property
    def mascota(self):
        return self.contratacion.mascota if self.contratacion_id else self.atencion.mascota

    @property
    def propietario(self):
        return self.contratacion.propietario if self.contratacion_id else self.atencion.mascota.propietario

    @property
    def concepto(self):
        return f"Paquete {self.contratacion.paquete.nombre}" if self.contratacion_id else f"Atención #{self.atencion_id}"

    def __str__(self): return f"Cuenta #{self.pk} · {self.concepto}"

class Pago(models.Model):
    VENTA = "VENTA"
    CUENTA = "CUENTA"
    MEDIOS = [("EFECTIVO", "Efectivo"), ("QR", "QR"), ("TRANSFERENCIA", "Transferencia"), ("TARJETA", "Tarjeta"), ("OTRO", "Otro")]

    fecha_pago = models.DateTimeField(default=timezone.now)
    importe = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    venta = models.ForeignKey("inventario.Venta", on_delete=models.PROTECT, related_name="pagos", null=True, blank=True)
    cuenta_por_cobrar = models.ForeignKey(CuentaPorCobrar, on_delete=models.PROTECT, related_name="pagos", null=True, blank=True)
    idempotencia = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    class Meta:
        ordering = ["-fecha_pago", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(importe__gt=0), name="pago_importe_positivo"),
            models.CheckConstraint(condition=(Q(venta__isnull=False, cuenta_por_cobrar__isnull=True) | Q(venta__isnull=True, cuenta_por_cobrar__isnull=False)), name="pago_un_unico_origen"),
        ]

    def clean(self):
        super().clean()
        if bool(self.venta_id) == bool(self.cuenta_por_cobrar_id):
            raise ValidationError("El pago debe pertenecer a una venta o a una cuenta por cobrar, nunca a ambas ni a ninguna.")

    def __str__(self): return f"Pago #{self.pk} · Bs {self.importe:.2f}"

class DetallePagoMedio(models.Model):
    pago = models.ForeignKey(Pago, on_delete=models.PROTECT, related_name="detalles_medio")
    medio = models.CharField(max_length=16, choices=Pago.MEDIOS)
    importe = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])

    class Meta:
        ordering = ["id"]
        constraints = [models.CheckConstraint(condition=Q(importe__gt=0), name="medio_pago_importe_positivo")]

    def __str__(self): return f"{self.get_medio_display()} · Bs {self.importe:.2f}"

class Caja(models.Model):
    nombre = models.CharField(max_length=100, unique=True)
    activa = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nombre"]

    def __str__(self): return self.nombre

class SesionCaja(models.Model):
    ABIERTA = "ABIERTA"
    CERRADA = "CERRADA"
    ESTADOS = [(ABIERTA, "Abierta"), (CERRADA, "Cerrada")]

    caja = models.ForeignKey(Caja, on_delete=models.PROTECT, related_name="sesiones")
    fecha_hora_apertura = models.DateTimeField(default=timezone.now)
    abierta_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sesiones_caja_abiertas",
        null=True, blank=True,
    )
    saldo_inicial = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])
    fecha_hora_cierre = models.DateTimeField(null=True, blank=True)
    cerrada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sesiones_caja_cerradas",
        null=True, blank=True,
    )
    saldo_esperado = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    saldo_contado = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    diferencia = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    observaciones_cierre = models.TextField(blank=True)
    estado = models.CharField(max_length=10, choices=ESTADOS, default=ABIERTA)

    class Meta:
        ordering = ["-fecha_hora_apertura", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["caja"], condition=Q(estado="ABIERTA"), name="caja_solo_una_sesion_abierta"),
            models.CheckConstraint(condition=Q(saldo_inicial__gte=0), name="caja_saldo_inicial_no_negativo"),
            models.CheckConstraint(condition=Q(estado="ABIERTA", fecha_hora_cierre__isnull=True, saldo_esperado__isnull=True, saldo_contado__isnull=True, diferencia__isnull=True) | Q(estado="CERRADA", fecha_hora_cierre__isnull=False, saldo_esperado__isnull=False, saldo_contado__isnull=False, diferencia__isnull=False), name="caja_estado_cierre_consistente"),
        ]

    def __str__(self): return f"{self.caja.nombre} · {self.fecha_hora_apertura:%d/%m/%Y %H:%M}"


class ArqueoCajaMedio(models.Model):
    sesion = models.ForeignKey(SesionCaja, on_delete=models.PROTECT, related_name="arqueos")
    medio = models.CharField(max_length=16, choices=Pago.MEDIOS)
    saldo_esperado = models.DecimalField(max_digits=12, decimal_places=2)
    saldo_contado = models.DecimalField(max_digits=12, decimal_places=2)
    diferencia = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["medio"]
        constraints = [
            models.UniqueConstraint(fields=["sesion", "medio"], name="arqueo_unico_por_medio_sesion"),
            models.CheckConstraint(
                condition=Q(saldo_contado__gte=0),
                name="arqueo_contado_no_negativo",
            ),
            models.CheckConstraint(
                condition=Q(diferencia=F("saldo_contado") - F("saldo_esperado")),
                name="arqueo_diferencia_consistente",
            ),
        ]


class MovimientoCaja(models.Model):
    INGRESO = "INGRESO"
    EGRESO = "EGRESO"
    TIPOS = [(INGRESO, "Ingreso"), (EGRESO, "Egreso")]

    caja = models.ForeignKey(Caja, on_delete=models.PROTECT, related_name="movimientos")
    sesion = models.ForeignKey(SesionCaja, on_delete=models.PROTECT, related_name="movimientos")
    fecha = models.DateTimeField(default=timezone.now)
    tipo_movimiento = models.CharField(max_length=10, choices=TIPOS)
    importe = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    descripcion = models.CharField(max_length=240)
    medio = models.CharField(max_length=16, choices=Pago.MEDIOS)
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="movimientos_caja",
        null=True, blank=True,
    )
    detalle_pago_medio = models.OneToOneField(DetallePagoMedio, on_delete=models.PROTECT, related_name="movimiento_caja", null=True, blank=True)

    class Meta:
        ordering = ["-fecha", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(importe__gt=0), name="movimiento_caja_importe_positivo"),
            models.CheckConstraint(condition=Q(tipo_movimiento="INGRESO", detalle_pago_medio__isnull=False) | Q(tipo_movimiento="EGRESO", detalle_pago_medio__isnull=True), name="movimiento_caja_origen_coincide"),
        ]

    def clean(self):
        super().clean()
        if self.caja_id and self.sesion_id and self.sesion.caja_id != self.caja_id:
            raise ValidationError({"sesion": "La sesión pertenece a otra caja."})
        if self.detalle_pago_medio_id:
            if self.tipo_movimiento != self.INGRESO:
                raise ValidationError({"tipo_movimiento": "Un detalle de pago solo puede producir un ingreso."})
            if self.importe != self.detalle_pago_medio.importe or self.medio != self.detalle_pago_medio.medio:
                raise ValidationError("El importe y medio deben coincidir con el detalle del pago.")

    def delete(self, *args, **kwargs):
        raise ValidationError("Los movimientos de caja se conservan como historial.")

    def __str__(self): return f"{self.get_tipo_movimiento_display()} · {self.medio} · Bs {self.importe:.2f}"
