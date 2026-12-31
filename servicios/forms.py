from django import forms
from .models import Paquete, Promocion, Servicio

class ServicioForm(forms.ModelForm):
    class Meta:
        model = Servicio
        fields = ["nombre", "descripcion", "precio", "duracion_estimada", "activo"]
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3}), "precio": forms.NumberInput(attrs={"min": "0", "step": "0.01"}), "duracion_estimada": forms.NumberInput(attrs={"min": "1", "step": "1"}), "activo": forms.CheckboxInput(attrs={"class": "form-check-input"})}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != "activo": field.widget.attrs["class"] = "form-control"
        self.fields["precio"].help_text = "Importe en Bs."

class PromocionForm(forms.ModelForm):
    class Meta:
        model = Promocion
        fields = ["nombre", "descripcion", "tipo_promocion", "condiciones", "fecha_inicio", "fecha_fin", "servicios", "activo"]
        widgets = {
            "descripcion": forms.Textarea(attrs={"rows": 2}),
            "condiciones": forms.Textarea(attrs={"rows": 3}),
            "fecha_inicio": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "autocomplete": "off"}),
            "fecha_fin": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "autocomplete": "off"}),
            "servicios": forms.CheckboxSelectMultiple(),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name not in {"servicios", "activo"}: field.widget.attrs["class"] = "form-control"
        self.fields["servicios"].help_text = "Selecciona los servicios incluidos en esta oferta."

class PaqueteForm(forms.ModelForm):
    class Meta:
        model = Paquete
        fields = ["nombre", "descripcion", "modalidad", "cantidad_sesiones", "intervalo_dias", "precio", "servicios", "activo"]
        widgets = {
            "descripcion": forms.Textarea(attrs={"rows": 3}),
            "cantidad_sesiones": forms.NumberInput(attrs={"min": "1", "step": "1", "readonly": "readonly"}),
            "intervalo_dias": forms.NumberInput(attrs={"min": "1", "step": "1", "readonly": "readonly"}),
            "precio": forms.NumberInput(attrs={"min": "0", "step": "0.01"}),
            "servicios": forms.CheckboxSelectMultiple(),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name not in {"servicios", "activo"}: field.widget.attrs["class"] = "form-control"
        self.fields["cantidad_sesiones"].required = False
        self.fields["intervalo_dias"].required = False
        data = self.data or None
        modalidad = data.get(self.add_prefix("modalidad")) if data else getattr(self.instance, "modalidad", None)
        fixed = {Paquete.SEMANAL: (4, 7), Paquete.QUINCENAL: (2, 15)}.get(modalidad)
        if fixed:
            self.fields["cantidad_sesiones"].initial = fixed[0]
            self.fields["intervalo_dias"].initial = fixed[1]
            if not data:
                self.initial["cantidad_sesiones"], self.initial["intervalo_dias"] = fixed
        self.fields["servicios"].help_text = "Selecciona los servicios que incluye el paquete."

    def clean(self):
        cleaned = super().clean()
        modalidad = cleaned.get("modalidad")
        expected = {Paquete.SEMANAL: (4, 7), Paquete.QUINCENAL: (2, 15)}.get(modalidad)
        if expected:
            cleaned["cantidad_sesiones"], cleaned["intervalo_dias"] = expected
        return cleaned

from datetime import date
from django.utils import timezone
from propietarios.models import Mascota, Propietario

class ContratacionForm(forms.Form):
    propietario = forms.ModelChoiceField(queryset=Propietario.objects.filter(activo=True).order_by("nombre"))
    mascota = forms.ModelChoiceField(queryset=Mascota.objects.filter(activo=True).select_related("propietario").order_by("nombre"))
    paquete = forms.ModelChoiceField(queryset=Paquete.objects.filter(activo=True).order_by("nombre"))
    fecha_referencia = forms.DateField(
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "autocomplete": "off"}),
        initial=timezone.localdate,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control"
        owner_id = self.data.get(self.add_prefix("propietario")) if self.is_bound else None
        if owner_id:
            self.fields["mascota"].queryset = self.fields["mascota"].queryset.filter(propietario_id=owner_id)
        self.fields["propietario"].label = "Propietario"
        self.fields["mascota"].label = "Mascota"
        self.fields["paquete"].label = "Paquete"
        self.fields["fecha_referencia"].label = "Fecha de referencia"
        self.fields["fecha_referencia"].help_text = "Desde esta fecha se calculan los intervalos de las sesiones."

    def clean(self):
        cleaned = super().clean()
        owner, pet = cleaned.get("propietario"), cleaned.get("mascota")
        if owner and pet and pet.propietario_id != owner.pk:
            self.add_error("mascota", "La mascota seleccionada no pertenece al propietario.")
        return cleaned
