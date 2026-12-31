from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory
from propietarios.models import Propietario
from .models import (Categoria, Compra, DetalleCompra, DetalleVenta, MovimientoInventario,
                     Producto, Proveedor, Venta)

class CategoriaForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ["nombre", "descripcion", "activo"]
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3}), "activo": forms.CheckboxInput(attrs={"class": "form-check-input"})}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); _style(self.fields)

class ProveedorForm(forms.ModelForm):
    class Meta:
        model = Proveedor
        fields = ["nombre", "documento", "telefono", "domicilio", "correo", "activo"]
        widgets = {"activo": forms.CheckboxInput(attrs={"class": "form-check-input"})}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); _style(self.fields)

class ProductoForm(forms.ModelForm):
    class Meta:
        model = Producto
        fields = ["nombre", "descripcion", "categoria", "precio_venta", "activo"]
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3}), "precio_venta": forms.NumberInput(attrs={"min": "0", "step": "0.01"}), "activo": forms.CheckboxInput(attrs={"class": "form-check-input"})}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); _style(self.fields)
        categories = Categoria.objects.filter(activo=True)
        if self.instance.pk and self.instance.categoria_id:
            categories = Categoria.objects.filter(models_q_active_or_pk(self.instance.categoria_id))
        self.fields["categoria"].queryset = categories.order_by("nombre")

    def clean_categoria(self):
        category = self.cleaned_data["categoria"]
        if not category.activo and (not self.instance.pk or category.pk != self.instance.categoria_id):
            raise forms.ValidationError("Selecciona una categoría activa.")
        return category

class CompraForm(forms.ModelForm):
    class Meta:
        model = Compra
        fields = ["proveedor", "fecha", "observaciones"]
        widgets = {
            "fecha": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "autocomplete": "off"}),
            "observaciones": forms.Textarea(attrs={"rows": 2}),
        }
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); _style(self.fields)
        self.fields["proveedor"].queryset = Proveedor.objects.filter(activo=True).order_by("nombre")

class DetalleCompraForm(forms.ModelForm):
    class Meta:
        model = DetalleCompra
        fields = ["producto", "cantidad", "costo_unitario"]
        widgets = {"cantidad": forms.NumberInput(attrs={"min": "1", "step": "1"}), "costo_unitario": forms.NumberInput(attrs={"min": "0", "step": "0.01"})}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); _style(self.fields)
        self.fields["producto"].queryset = Producto.objects.filter(activo=True).order_by("nombre")

class DetalleVentaForm(forms.ModelForm):
    class Meta:
        model = DetalleVenta
        fields = ["producto", "cantidad"]
        widgets = {"cantidad": forms.NumberInput(attrs={"min": "1", "step": "1"})}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); _style(self.fields)
        self.fields["producto"].queryset = Producto.objects.filter(activo=True).order_by("nombre")

class VentaForm(forms.ModelForm):
    class Meta:
        model = Venta
        fields = ["propietario", "fecha"]
        widgets = {"fecha": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "autocomplete": "off"})}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); _style(self.fields)
        self.fields["propietario"].required = False
        self.fields["propietario"].queryset = Propietario.objects.filter(activo=True).order_by("nombre")
        self.fields["propietario"].empty_label = "Venta sin propietario asociado"

class AjusteInventarioForm(forms.Form):
    producto = forms.ModelChoiceField(queryset=Producto.objects.filter(activo=True).order_by("nombre"))
    tipo_movimiento = forms.ChoiceField(choices=[(MovimientoInventario.AJUSTE_ENTRADA, "Entrada"), (MovimientoInventario.AJUSTE_SALIDA, "Salida")])
    cantidad = forms.IntegerField(min_value=1)
    motivo = forms.CharField(max_length=240, widget=forms.TextInput(attrs={"placeholder": "Motivo del ajuste"}))
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); _style(self.fields)

class BaseDetalleFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors): return
        active = [form for form in self.forms if form.cleaned_data and not form.cleaned_data.get("DELETE") and form.cleaned_data.get("producto")]
        if not active:
            raise forms.ValidationError("Incluye al menos un producto.")
        seen = set()
        for form in active:
            product_id = form.cleaned_data["producto"].pk
            if product_id in seen:
                raise forms.ValidationError("Cada producto debe aparecer una sola vez en el detalle.")
            seen.add(product_id)

CompraDetalleFormSet = inlineformset_factory(Compra, DetalleCompra, form=DetalleCompraForm, formset=BaseDetalleFormSet, extra=1, can_delete=True, min_num=1, validate_min=True)
VentaDetalleFormSet = inlineformset_factory(Venta, DetalleVenta, form=DetalleVentaForm, formset=BaseDetalleFormSet, extra=1, can_delete=True, min_num=1, validate_min=True)

def _style(fields):
    for name, field in fields.items():
        if getattr(field.widget, "input_type", None) != "checkbox": field.widget.attrs["class"] = "form-control"

def models_q_active_or_pk(pk):
    from django.db.models import Q
    return Q(activo=True) | Q(pk=pk)
