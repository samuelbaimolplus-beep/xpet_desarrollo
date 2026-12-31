from django import forms
from django.db.models import Q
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
        widgets = {
            "fecha_nacimiento": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "autocomplete": "off"}),
            "enfermedades_cronicas": forms.Textarea(attrs={"rows": 2}),
            "observaciones": forms.Textarea(attrs={"rows": 2}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); self.apply_bootstrap()
        self.fields["activo"].widget.attrs["class"] = "form-check-input"
        owners = Propietario.objects.filter(activo=True)
        if self.instance.pk and self.instance.propietario_id:
            owners = Propietario.objects.filter(Q(activo=True) | Q(pk=self.instance.propietario_id))
        self.fields["propietario"].queryset = owners.order_by("nombre")

    def clean_propietario(self):
        owner = self.cleaned_data["propietario"]
        if not owner.activo and (not self.instance.pk or owner.pk != self.instance.propietario_id):
            raise forms.ValidationError("Selecciona un propietario activo.")
        return owner
