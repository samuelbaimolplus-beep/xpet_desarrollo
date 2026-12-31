import uuid
from decimal import Decimal
from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.utils import timezone
from .models import Caja, DetallePagoMedio, Pago, SesionCaja

class CajaForm(forms.ModelForm):
    class Meta:
        model = Caja
        fields = ["nombre"]
    def __init__(self, *args, **kwargs): super().__init__(*args, **kwargs); _style(self.fields)

class AperturaCajaForm(forms.Form):
    saldo_inicial = forms.DecimalField(
        min_value=0, max_digits=12, decimal_places=2, initial=Decimal("0.00"),
        error_messages={
            "required": "Ingresa el saldo inicial.",
            "invalid": "Ingresa un importe válido.",
            "min_value": "El saldo inicial no puede ser negativo.",
            "max_digits": "El saldo inicial supera el máximo permitido.",
            "max_decimal_places": "El saldo inicial admite como máximo dos decimales.",
            "max_whole_digits": "El saldo inicial supera el máximo permitido.",
        },
        widget=forms.NumberInput(attrs={"min": "0", "step": "0.01"}),
    )
    def __init__(self, *args, **kwargs): super().__init__(*args, **kwargs); _style(self.fields)

class CierreCajaForm(forms.Form):
    observaciones = forms.CharField(
        label="Observaciones (opcional)", required=False, max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for medium, label in Pago.MEDIOS:
            self.fields[f"contado_{medium.lower()}"] = forms.DecimalField(
                label=f"{label} contado (Bs)",
                min_value=0,
                max_digits=12,
                decimal_places=2,
                error_messages={
                    "required": f"Ingresa el saldo contado de {label}.",
                    "invalid": "Ingresa un importe válido.",
                    "min_value": "El saldo contado no puede ser negativo.",
                    "max_digits": "El saldo contado supera el máximo permitido.",
                    "max_decimal_places": "El saldo contado admite como máximo dos decimales.",
                    "max_whole_digits": "El saldo contado supera el máximo permitido.",
                },
                widget=forms.NumberInput(attrs={
                    "min": "0", "step": "0.01", "inputmode": "decimal",
                    "data-counted-medium": medium,
                }),
            )
        _style(self.fields)

class EgresoForm(forms.Form):
    importe = forms.DecimalField(
        min_value=Decimal("0.01"), max_digits=12, decimal_places=2,
        error_messages={
            "required": "Ingresa el importe del egreso.",
            "invalid": "Ingresa un importe válido.",
            "min_value": "El importe del egreso debe ser mayor que cero.",
            "max_digits": "El importe supera el máximo permitido.",
            "max_decimal_places": "El importe admite como máximo dos decimales.",
            "max_whole_digits": "El importe supera el máximo permitido.",
        },
        widget=forms.NumberInput(attrs={"min": "0.01", "step": "0.01", "inputmode": "decimal"}),
    )
    descripcion = forms.CharField(
        label="Descripción", max_length=240,
        error_messages={"required": "La descripción del egreso es obligatoria."},
        widget=forms.TextInput(attrs={"placeholder": "Motivo del egreso"}),
    )
    medio = forms.ChoiceField(
        label="Medio de pago", choices=Pago.MEDIOS,
        error_messages={"required": "Selecciona un medio de pago.", "invalid_choice": "Selecciona un medio de pago válido."},
    )
    def __init__(self, *args, **kwargs): super().__init__(*args, **kwargs); _style(self.fields)


class ReporteDiarioForm(forms.Form):
    fecha = forms.DateField(
        label="Fecha del reporte",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "autocomplete": "off"}),
        error_messages={
            "required": "Selecciona una fecha.",
            "invalid": "Ingresa una fecha válida.",
        },
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fecha"].initial = timezone.localdate()
        _style(self.fields)

class PagoForm(forms.Form):
    importe = forms.DecimalField(min_value=Decimal("0.01"), max_digits=12, decimal_places=2, widget=forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}))
    sesion_caja = forms.ModelChoiceField(queryset=SesionCaja.objects.none())
    idempotencia = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)
    def __init__(self, *args, importe_fijo=None, saldo_maximo=None, **kwargs):
        super().__init__(*args, **kwargs); self.importe_fijo = importe_fijo; self.saldo_maximo = saldo_maximo
        self.fields["sesion_caja"].queryset = SesionCaja.objects.filter(estado=SesionCaja.ABIERTA, caja__activa=True).select_related("caja").order_by("caja__nombre")
        self.fields["sesion_caja"].label = "Sesión de caja abierta"
        if importe_fijo is not None:
            self.fields["importe"].initial = importe_fijo
            self.fields["importe"].widget.attrs["readonly"] = "readonly"
        if saldo_maximo is not None:
            self.fields["importe"].widget.attrs["max"] = str(saldo_maximo)
        _style(self.fields)
        self.fields["idempotencia"].widget = forms.HiddenInput()
    def clean_importe(self):
        amount = self.cleaned_data["importe"]
        if self.importe_fijo is not None and amount != self.importe_fijo:
            raise forms.ValidationError("El paquete requiere el pago completo en una sola operación.")
        if self.saldo_maximo is not None and amount > self.saldo_maximo:
            raise forms.ValidationError(f"El pago no puede superar el saldo pendiente de Bs {self.saldo_maximo:.2f}.")
        return amount

class DetallePagoMedioForm(forms.ModelForm):
    importe = forms.DecimalField(min_value=Decimal("0.01"), max_digits=12, decimal_places=2, widget=forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}))

    class Meta:
        model = DetallePagoMedio
        fields = ["medio", "importe"]
    def __init__(self, *args, **kwargs): super().__init__(*args, **kwargs); _style(self.fields)

class BasePagoMedioFormSet(BaseInlineFormSet):
    deletion_widget = forms.HiddenInput

    def __init__(self, *args, importe_pago=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.importe_pago = importe_pago

    def clean(self):
        super().clean()
        if any(self.errors): return
        active = [form for form in self.forms if form.cleaned_data and not form.cleaned_data.get("DELETE") and form.cleaned_data.get("medio")]
        if not active: raise forms.ValidationError("Incluye al menos un medio de pago.")
        medios = [form.cleaned_data["medio"] for form in active]
        if len(medios) != len(set(medios)): raise forms.ValidationError("Cada medio de pago debe aparecer una sola vez.")
        if self.importe_pago is not None:
            total_distribuido = sum((form.cleaned_data["importe"] for form in active), Decimal("0.00"))
            if total_distribuido != self.importe_pago:
                raise forms.ValidationError("La suma de medios debe coincidir exactamente con el importe del pago.")

PagoMedioFormSet = inlineformset_factory(Pago, DetallePagoMedio, form=DetallePagoMedioForm, formset=BasePagoMedioFormSet, extra=0, can_delete=True, min_num=1, validate_min=True)

def _style(fields):
    for field in fields.values(): field.widget.attrs["class"] = "form-control"
