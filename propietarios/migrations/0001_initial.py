import django.db.models.deletion
from django.db import migrations, models

class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(
            name="Propietario",
            fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("nombre", models.CharField(max_length=160)), ("dni", models.CharField(max_length=30, unique=True, verbose_name="DNI")), ("telefono", models.CharField(max_length=40)), ("domicilio", models.CharField(blank=True, max_length=240)), ("redes_sociales", models.CharField(blank=True, max_length=240)), ("activo", models.BooleanField(default=True)), ("creado", models.DateTimeField(auto_now_add=True)), ("actualizado", models.DateTimeField(auto_now=True))],
            options={"ordering": ["nombre"], "verbose_name_plural": "propietarios"},
        ),
        migrations.CreateModel(
            name="Mascota",
            fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("nombre", models.CharField(max_length=100)), ("raza", models.CharField(blank=True, max_length=100)), ("fecha_nacimiento", models.DateField(blank=True, null=True)), ("sexo", models.CharField(choices=[("M", "Macho"), ("H", "Hembra"), ("N", "No especificado")], default="N", max_length=1)), ("enfermedades_cronicas", models.TextField(blank=True)), ("observaciones", models.TextField(blank=True)), ("activo", models.BooleanField(default=True)), ("creado", models.DateTimeField(auto_now_add=True)), ("actualizado", models.DateTimeField(auto_now=True)), ("propietario", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="mascotas", to="propietarios.propietario"))],
            options={"ordering": ["nombre"]},
        ),
    ]
