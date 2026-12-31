from django import forms
from .models import Mascota, Propietario

class BootstrapFormMixin:
    def apply_bootstrap(self):
        for field in self.fields.values():
            field.widget.attrs["class"] = (field.widget.attrs.get("class", "") + " form-control").strip()

class PropietarioForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Propietario
        fields = ["nombre", "dni", "telefono", "domicilio", "redes_sociales", "activo"]
        widgets = {"activo": forms.CheckboxInput(attrs={"class": "form-check-input"})}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); self.apply_bootstrap()
        self.fields["activo"].widget.attrs["class"] = "form-check-input"

class MascotaForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Mascota
        fields = ["propietario", "nombre", "raza", "fecha_nacimiento", "sexo", "enfermedades_cronicas", "observaciones", "activo"]
        widgets = {"fecha_nacimiento": forms.DateInput(attrs={"type": "date"}), "enfermedades_cronicas": forms.Textarea(attrs={"rows": 2}), "observaciones": forms.Textarea(attrs={"rows": 2}), "activo": forms.CheckboxInput(attrs={"class": "form-check-input"})}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); self.apply_bootstrap()
        self.fields["activo"].widget.attrs["class"] = "form-check-input"
        self.fields["propietario"].queryset = Propietario.objects.filter(activo=True).order_by("nombre")
