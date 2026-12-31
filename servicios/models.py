from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

class Servicio(models.Model):
    nombre = models.CharField(max_length=120, unique=True)
    descripcion = models.TextField(blank=True)
    precio = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    duracion_estimada = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)], help_text="Duración en minutos")
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nombre"]
        constraints = [
            models.CheckConstraint(condition=Q(precio__gte=0), name="servicio_precio_no_negativo"),
            models.CheckConstraint(condition=Q(duracion_estimada__gt=0), name="servicio_duracion_positiva"),
        ]

    def clean(self):
        super().clean()
        if not self.nombre or not self.nombre.strip():
            raise ValidationError({"nombre": "El nombre es obligatorio."})
        self.nombre = self.nombre.strip()

    def __str__(self):
        return self.nombre

class Promocion(models.Model):
    nombre = models.CharField(max_length=120)
    descripcion = models.TextField(blank=True)
    tipo_promocion = models.CharField(max_length=60, help_text="Ej.: 2x1, descuento, Black Friday")
    condiciones = models.TextField(blank=True)
    fecha_inicio = models.DateField()
    fecha_fin = models.DateField()
    servicios = models.ManyToManyField(Servicio, related_name="promociones", blank=True)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-fecha_inicio", "nombre"]
        constraints = [
            models.CheckConstraint(condition=Q(fecha_fin__gte=models.F("fecha_inicio")), name="promocion_rango_fechas_valido"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if not self.nombre or not self.nombre.strip():
            errors["nombre"] = "El nombre es obligatorio."
        if self.fecha_inicio and self.fecha_fin and self.fecha_fin < self.fecha_inicio:
            errors["fecha_fin"] = "La fecha de fin debe ser igual o posterior a la fecha de inicio."
        if errors:
            raise ValidationError(errors)
        self.nombre = self.nombre.strip()

    @property
    def vigente(self):
        from django.utils import timezone
        today = timezone.localdate()
        return self.activo and self.fecha_inicio <= today <= self.fecha_fin

    def __str__(self):
        return self.nombre

class Paquete(models.Model):
    SEMANAL = "SEMANAL"
    QUINCENAL = "QUINCENAL"
    MODALIDADES = [(SEMANAL, "Semanal"), (QUINCENAL, "Quincenal")]

    nombre = models.CharField(max_length=120)
    descripcion = models.TextField(blank=True)
    modalidad = models.CharField(max_length=12, choices=MODALIDADES)
    cantidad_sesiones = models.PositiveSmallIntegerField()
    intervalo_dias = models.PositiveSmallIntegerField()
    precio = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    servicios = models.ManyToManyField(Servicio, related_name="paquetes", blank=True)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nombre"]
        constraints = [
            models.CheckConstraint(condition=Q(precio__gte=0), name="paquete_precio_no_negativo"),
            models.CheckConstraint(
                condition=(Q(modalidad="SEMANAL", cantidad_sesiones=4, intervalo_dias=7) | Q(modalidad="QUINCENAL", cantidad_sesiones=2, intervalo_dias=15)),
                name="paquete_modalidad_configuracion_valida",
            ),
        ]

    def clean(self):
        super().clean()
        expected = {self.SEMANAL: (4, 7), self.QUINCENAL: (2, 15)}
        pair = expected.get(self.modalidad)
        if pair and (self.cantidad_sesiones, self.intervalo_dias) != pair:
            cantidad, intervalo = pair
            raise ValidationError({
                "cantidad_sesiones": f"La modalidad seleccionada requiere {cantidad} sesiones.",
                "intervalo_dias": f"La modalidad seleccionada requiere un intervalo de {intervalo} días.",
            })

    def __str__(self):
        return self.nombre

class Contratacion(models.Model):
    PENDIENTE_PAGO = "PENDIENTE_PAGO"
    VIGENTE = "VIGENTE"
    FINALIZADA = "FINALIZADA"
    CANCELADA = "CANCELADA"
    ESTADOS = [
        (PENDIENTE_PAGO, "Pendiente de pago"),
        (VIGENTE, "Vigente"),
        (FINALIZADA, "Finalizada"),
        (CANCELADA, "Cancelada"),
    ]

    propietario = models.ForeignKey("propietarios.Propietario", on_delete=models.PROTECT, related_name="contrataciones")
    mascota = models.ForeignKey("propietarios.Mascota", on_delete=models.PROTECT, related_name="contrataciones")
    paquete = models.ForeignKey(Paquete, on_delete=models.PROTECT, related_name="contrataciones")
    fecha_contratacion = models.DateField()
    fecha_referencia = models.DateField()
    precio_contratado = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    # Snapshots keep interval eligibility stable if the catalog package changes later.
    modalidad_contratada = models.CharField(max_length=12, choices=Paquete.MODALIDADES)
    intervalo_dias_contratado = models.PositiveSmallIntegerField()
    estado = models.CharField(max_length=16, choices=ESTADOS, default=PENDIENTE_PAGO)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha_contratacion", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(precio_contratado__gte=0), name="contratacion_precio_no_negativo"),
            models.CheckConstraint(
                condition=(Q(modalidad_contratada=Paquete.SEMANAL, intervalo_dias_contratado=7) | Q(modalidad_contratada=Paquete.QUINCENAL, intervalo_dias_contratado=15)),
                name="contratacion_intervalo_modalidad_valido",
            ),
            models.UniqueConstraint(fields=["mascota"], condition=Q(estado="VIGENTE"), name="contratacion_unica_vigente_mascota"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.mascota_id and self.propietario_id and self.mascota.propietario_id != self.propietario_id:
            errors["mascota"] = "La mascota seleccionada no pertenece al propietario."
        expected = {Paquete.SEMANAL: 7, Paquete.QUINCENAL: 15}.get(self.modalidad_contratada)
        if expected and self.intervalo_dias_contratado != expected:
            errors["intervalo_dias_contratado"] = f"La modalidad contratada requiere un intervalo de {expected} días."
        if errors:
            raise ValidationError(errors)

    @property
    def sesiones_disponibles(self):
        return self.sesiones.filter(estado=Sesion.DISPONIBLE).count()

    def __str__(self):
        return f"{self.mascota.nombre} · {self.paquete.nombre} · {self.fecha_contratacion:%d/%m/%Y}"

class Sesion(models.Model):
    DISPONIBLE = "DISPONIBLE"
    UTILIZADA = "UTILIZADA"
    PERDIDA = "PERDIDA"
    ESTADOS = [(DISPONIBLE, "Disponible"), (UTILIZADA, "Utilizada"), (PERDIDA, "Perdida")]

    contratacion = models.ForeignKey(Contratacion, on_delete=models.PROTECT, related_name="sesiones")
    numero_sesion = models.PositiveSmallIntegerField()
    estado = models.CharField(max_length=12, choices=ESTADOS, default=DISPONIBLE)
    fecha_utilizacion = models.DateField(null=True, blank=True)
    fecha_perdida = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["numero_sesion"]
        constraints = [
            models.UniqueConstraint(fields=["contratacion", "numero_sesion"], name="sesion_numero_unico_por_contrato"),
            models.CheckConstraint(condition=Q(numero_sesion__gt=0), name="sesion_numero_positivo"),
            models.CheckConstraint(
                condition=(
                    Q(estado="DISPONIBLE", fecha_utilizacion__isnull=True, fecha_perdida__isnull=True)
                    | Q(estado="UTILIZADA", fecha_utilizacion__isnull=False, fecha_perdida__isnull=True)
                    | Q(estado="PERDIDA", fecha_utilizacion__isnull=True, fecha_perdida__isnull=False)
                ),
                name="sesion_estado_coincide_con_fechas",
            ),
        ]

    @property
    def fecha_elegible_desde(self):
        from datetime import timedelta
        return self.contratacion.fecha_referencia + timedelta(days=(self.numero_sesion - 1) * self.contratacion.intervalo_dias_contratado)

    def puede_utilizarse_en(self, fecha):
        return self.estado == self.DISPONIBLE and fecha >= self.fecha_elegible_desde

    def __str__(self):
        return f"Sesión {self.numero_sesion} · {self.contratacion.mascota.nombre}"
