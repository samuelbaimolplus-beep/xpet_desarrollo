from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

class Categoria(models.Model):
    nombre = models.CharField(max_length=100, unique=True)
    descripcion = models.TextField(blank=True)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name_plural = "categorías"

    def __str__(self): return self.nombre

class Proveedor(models.Model):
    nombre = models.CharField(max_length=160)
    documento = models.CharField(max_length=40, unique=True)
    telefono = models.CharField(max_length=40)
    domicilio = models.CharField(max_length=240, blank=True)
    correo = models.EmailField(blank=True)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nombre"]

    def __str__(self): return self.nombre

class Producto(models.Model):
    categoria = models.ForeignKey(Categoria, on_delete=models.PROTECT, related_name="productos")
    nombre = models.CharField(max_length=140, unique=True)
    descripcion = models.TextField(blank=True)
    precio_venta = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    stock_actual = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nombre"]
        constraints = [models.CheckConstraint(condition=Q(precio_venta__gte=0), name="producto_precio_no_negativo")]

    def __str__(self): return self.nombre

class Compra(models.Model):
    proveedor = models.ForeignKey(Proveedor, on_delete=models.PROTECT, related_name="compras")
    fecha = models.DateField(default=timezone.localdate)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    observaciones = models.TextField(blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-id"]

    def delete(self, *args, **kwargs):
        raise ValidationError("Las compras registradas se conservan como historial.")

    def __str__(self): return f"Compra #{self.pk} · {self.proveedor.nombre}"

class DetalleCompra(models.Model):
    compra = models.ForeignKey(Compra, on_delete=models.PROTECT, related_name="detalles")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="detalles_compra")
    cantidad = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    costo_unitario = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="detalle_compra_cantidad_positiva"),
            models.CheckConstraint(condition=Q(costo_unitario__gte=0), name="detalle_compra_costo_no_negativo"),
            models.CheckConstraint(condition=Q(subtotal__gte=0), name="detalle_compra_subtotal_no_negativo"),
        ]

class Venta(models.Model):
    PENDIENTE_PAGO = "PENDIENTE_PAGO"
    CONFIRMADA = "CONFIRMADA"
    ESTADOS = [(PENDIENTE_PAGO, "Pendiente de pago"), (CONFIRMADA, "Confirmada")]

    propietario = models.ForeignKey("propietarios.Propietario", on_delete=models.PROTECT, related_name="ventas", null=True, blank=True)
    fecha = models.DateField(default=timezone.localdate)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    estado = models.CharField(max_length=16, choices=ESTADOS, default=PENDIENTE_PAGO)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-id"]
        constraints = [models.CheckConstraint(condition=Q(total__gte=0), name="venta_total_no_negativo")]

    def delete(self, *args, **kwargs):
        raise ValidationError("Las ventas registradas se conservan como historial.")

    def __str__(self): return f"Venta #{self.pk}"

class DetalleVenta(models.Model):
    venta = models.ForeignKey(Venta, on_delete=models.PROTECT, related_name="detalles")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="detalles_venta")
    cantidad = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    precio_unitario = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="detalle_venta_cantidad_positiva"),
            models.CheckConstraint(condition=Q(precio_unitario__gte=0), name="detalle_venta_precio_no_negativo"),
            models.CheckConstraint(condition=Q(subtotal__gte=0), name="detalle_venta_subtotal_no_negativo"),
        ]

class MovimientoInventario(models.Model):
    COMPRA = "COMPRA"
    VENTA = "VENTA"
    AJUSTE_ENTRADA = "AJUSTE_ENTRADA"
    AJUSTE_SALIDA = "AJUSTE_SALIDA"
    TIPOS = [(COMPRA, "Entrada por compra"), (VENTA, "Salida por venta"), (AJUSTE_ENTRADA, "Ajuste de entrada"), (AJUSTE_SALIDA, "Ajuste de salida")]

    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="movimientos")
    fecha = models.DateTimeField(default=timezone.now)
    tipo_movimiento = models.CharField(max_length=20, choices=TIPOS)
    cantidad = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    motivo = models.CharField(max_length=240)
    detalle_compra = models.OneToOneField(DetalleCompra, on_delete=models.PROTECT, related_name="movimiento", null=True, blank=True)
    detalle_venta = models.OneToOneField(DetalleVenta, on_delete=models.PROTECT, related_name="movimiento", null=True, blank=True)

    class Meta:
        ordering = ["-fecha", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="movimiento_cantidad_positiva"),
            models.CheckConstraint(
                condition=(
                    Q(tipo_movimiento="COMPRA", detalle_compra__isnull=False, detalle_venta__isnull=True)
                    | Q(tipo_movimiento="VENTA", detalle_compra__isnull=True, detalle_venta__isnull=False)
                    | Q(tipo_movimiento__in=["AJUSTE_ENTRADA", "AJUSTE_SALIDA"], detalle_compra__isnull=True, detalle_venta__isnull=True)
                ),
                name="movimiento_un_origen_y_tipo",
            ),
        ]

    def clean(self):
        super().clean()
        if self.detalle_compra_id and self.detalle_compra.producto_id != self.producto_id:
            raise ValidationError({"producto": "El producto debe coincidir con el detalle de compra."})
        if self.detalle_venta_id and self.detalle_venta.producto_id != self.producto_id:
            raise ValidationError({"producto": "El producto debe coincidir con el detalle de venta."})

    def delete(self, *args, **kwargs):
        raise ValidationError("Los movimientos de inventario son inmutables y se conservan como historial.")

    @property
    def direccion(self):
        return "ENTRADA" if self.tipo_movimiento in {self.COMPRA, self.AJUSTE_ENTRADA} else "SALIDA"

    def __str__(self): return f"{self.get_tipo_movimiento_display()} · {self.producto.nombre} · {self.cantidad}"
