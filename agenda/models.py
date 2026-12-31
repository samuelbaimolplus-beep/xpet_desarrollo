from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Cita(models.Model):
    PROGRAMADA = "PROGRAMADA"
    CANCELADA = "CANCELADA"
    ATENDIDA = "ATENDIDA"
    ESTADOS = [(PROGRAMADA, "Programada"), (CANCELADA, "Cancelada"), (ATENDIDA, "Atendida")]

    mascota = models.ForeignKey("propietarios.Mascota", on_delete=models.PROTECT, related_name="citas")
    fecha_hora = models.DateTimeField()
    estado = models.CharField(max_length=12, choices=ESTADOS, default=PROGRAMADA)
    observaciones = models.TextField(blank=True)
    contratacion = models.ForeignKey("servicios.Contratacion", null=True, blank=True, on_delete=models.PROTECT, related_name="citas")
    sesion = models.ForeignKey("servicios.Sesion", null=True, blank=True, on_delete=models.PROTECT, related_name="citas")
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["fecha_hora", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(contratacion__isnull=True, sesion__isnull=True) | Q(contratacion__isnull=False, sesion__isnull=False), name="cita_contrato_sesion_juntos"),
            models.UniqueConstraint(fields=["sesion"], condition=Q(estado="PROGRAMADA", sesion__isnull=False), name="cita_sesion_programada_unica"),
        ]

    def clean(self):
        super().clean()
        if self.fecha_hora:
            fecha_hora = (
                timezone.make_aware(self.fecha_hora, timezone.get_current_timezone())
                if timezone.is_naive(self.fecha_hora)
                else self.fecha_hora
            )
            if not self.pk and self.estado == self.PROGRAMADA and fecha_hora <= timezone.now():
                raise ValidationError({"fecha_hora": "No se pueden reservar citas en fechas u horarios pasados."})
            if self.estado == self.ATENDIDA and fecha_hora > timezone.now():
                raise ValidationError({"estado": "No se puede marcar como atendida una cita futura."})
        if self.pk and self.estado == self.ATENDIDA:
            if Cita.objects.filter(pk=self.pk, estado=self.CANCELADA).exists():
                raise ValidationError({"estado": "Una cita cancelada no puede marcarse como atendida."})
        if self.sesion_id and self.contratacion_id:
            if self.sesion.contratacion_id != self.contratacion_id:
                raise ValidationError({"sesion": "La sesión no pertenece a la contratación seleccionada."})
            if self.contratacion.mascota_id != self.mascota_id:
                raise ValidationError({"mascota": "La mascota no corresponde a la contratación."})
            if self.sesion.estado != "DISPONIBLE":
                raise ValidationError({"sesion": "La sesión ya no está disponible."})
            if self.fecha_hora:
                cita_date = (
                    timezone.localtime(self.fecha_hora).date()
                    if timezone.is_aware(self.fecha_hora)
                    else self.fecha_hora.date()
                )
                if cita_date < self.sesion.fecha_elegible_desde:
                    raise ValidationError({"fecha_hora": f"La sesión estará disponible desde {self.sesion.fecha_elegible_desde:%d/%m/%Y}."})

    @property
    def duracion_total_minutos(self):
        durations = [detail.duracion_estimada_minutos for detail in self.detalles.all()]
        if not durations or any(duration is None for duration in durations):
            return None
        return sum(durations)

    @property
    def fecha_hora_fin_estimada(self):
        duration = self.duracion_total_minutos
        return self.fecha_hora + timedelta(minutes=duration) if duration is not None else None

    def puede_atenderse_en(self, ahora=None):
        if self.estado != self.PROGRAMADA or not self.fecha_hora:
            return False
        now = ahora or timezone.now()
        fecha_hora = (
            timezone.make_aware(self.fecha_hora, timezone.get_current_timezone())
            if timezone.is_naive(self.fecha_hora)
            else self.fecha_hora
        )
        return fecha_hora <= now

    @property
    def puede_atenderse(self):
        return self.puede_atenderse_en()

    def delete(self, *args, **kwargs):
        raise ValidationError("Las citas se conservan como historial; puedes cancelarlas.")

    def __str__(self):
        return f"Cita #{self.pk} · {self.mascota.nombre} · {self.fecha_hora:%d/%m/%Y %H:%M}"


class DetalleCita(models.Model):
    cita = models.ForeignKey(Cita, on_delete=models.PROTECT, related_name="detalles")
    servicio = models.ForeignKey("servicios.Servicio", on_delete=models.PROTECT, related_name="detalles_cita")
    precio_referencial = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    # NULL is reserved for historical details whose original service duration is unknown.
    duracion_estimada_minutos = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Duración estimada del servicio al crear la cita, en minutos.",
    )

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["cita", "servicio"], name="servicio_unico_por_cita")]


class Atencion(models.Model):
    cita = models.OneToOneField(Cita, on_delete=models.PROTECT, related_name="atencion")
    mascota = models.ForeignKey("propietarios.Mascota", on_delete=models.PROTECT, related_name="atenciones")
    fecha = models.DateTimeField()
    observaciones = models.TextField(blank=True)
    promocion = models.ForeignKey("servicios.Promocion", null=True, blank=True, on_delete=models.PROTECT, related_name="atenciones")
    sesion = models.OneToOneField("servicios.Sesion", null=True, blank=True, on_delete=models.PROTECT, related_name="atencion")

    class Meta:
        ordering = ["-fecha", "-id"]

    def delete(self, *args, **kwargs):
        raise ValidationError("Las atenciones se conservan como historial.")

    def __str__(self):
        return f"Atención #{self.pk} · {self.mascota.nombre}"


class EvaluacionIngreso(models.Model):
    atencion = models.OneToOneField(Atencion, on_delete=models.PROTECT, related_name="evaluacion_ingreso")
    garrapatas = models.BooleanField(default=False)
    pulgas = models.BooleanField(default=False)
    alergias = models.BooleanField(default=False)
    heridas = models.BooleanField(default=False)
    observaciones = models.TextField(blank=True)


class DetalleAtencion(models.Model):
    PAQUETE = "PAQUETE"
    INDIVIDUAL = "INDIVIDUAL"
    PROMOCION = "PROMOCION"
    COBERTURAS = [(PAQUETE, "Cubierto por paquete"), (INDIVIDUAL, "Servicio individual"), (PROMOCION, "Promoción")]

    atencion = models.ForeignKey(Atencion, on_delete=models.PROTECT, related_name="detalles")
    servicio = models.ForeignKey("servicios.Servicio", on_delete=models.PROTECT, related_name="detalles_atencion")
    cobertura = models.CharField(max_length=12, choices=COBERTURAS)
    precio_lista = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    importe_final = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["atencion", "servicio"], name="servicio_unico_por_atencion"),
            models.CheckConstraint(condition=Q(precio_lista__gte=0, importe_final__gte=0), name="detalle_atencion_importes_no_negativos"),
            models.CheckConstraint(condition=~Q(cobertura="PAQUETE") | Q(importe_final=0), name="servicio_paquete_sin_cobro"),
        ]

    def clean(self):
        super().clean()
        if self.cobertura == self.PAQUETE and self.importe_final != 0:
            raise ValidationError({"importe_final": "Un servicio cubierto por paquete no genera cobro individual."})
