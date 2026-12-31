from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

class Propietario(models.Model):
    nombre = models.CharField(max_length=160)
    dni = models.CharField("DNI", max_length=30, unique=True)
    telefono = models.CharField(max_length=40)
    domicilio = models.CharField(max_length=240, blank=True)
    redes_sociales = models.CharField(max_length=240, blank=True)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name_plural = "propietarios"

    def __str__(self):
        return f"{self.nombre} ({self.dni})"

class Mascota(models.Model):
    SEXO = [("M", "Macho"), ("H", "Hembra"), ("N", "No especificado")]
    propietario = models.ForeignKey(Propietario, on_delete=models.PROTECT, related_name="mascotas")
    nombre = models.CharField(max_length=100)
    raza = models.CharField(max_length=100, blank=True)
    fecha_nacimiento = models.DateField(null=True, blank=True)
    sexo = models.CharField(max_length=1, choices=SEXO, default="N")
    enfermedades_cronicas = models.TextField(blank=True)
    observaciones = models.TextField(blank=True)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nombre"]

    def clean(self):
        super().clean()
        if self.fecha_nacimiento and self.fecha_nacimiento > timezone.localdate():
            from django.core.exceptions import ValidationError
            raise ValidationError({"fecha_nacimiento": "La fecha de nacimiento no puede estar en el futuro."})

    @property
    def edad(self):
        if not self.fecha_nacimiento:
            return None
        today = timezone.localdate()
        return today.year - self.fecha_nacimiento.year - ((today.month, today.day) < (self.fecha_nacimiento.month, self.fecha_nacimiento.day))

    def __str__(self):
        return self.nombre
