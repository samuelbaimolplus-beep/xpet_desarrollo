from decimal import Decimal
from datetime import datetime

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from propietarios.models import Mascota
from servicios.models import Contratacion, Promocion, Servicio, Sesion
from .models import Cita, DetalleAtencion
from .operaciones import validar_atencion_cita, validar_disponibilidad_cita, validar_importe_total_sesion


class CitaForm(forms.Form):
    mascota = forms.ModelChoiceField(
        queryset=Mascota.objects.filter(activo=True),
        error_messages={"required": "Selecciona una mascota activa.", "invalid_choice": "Selecciona una mascota activa."},
    )
    fecha_reserva = forms.DateField(
        label="Fecha",
        required=False,
        input_formats=["%d/%m/%Y"],
        error_messages={"invalid": "Ingresa una fecha válida en formato dd/mm/aaaa."},
        widget=forms.DateInput(
            format="%d/%m/%Y",
            attrs={"type": "text", "placeholder": "dd/mm/aaaa", "inputmode": "numeric", "autocomplete": "off"},
        ),
    )
    hora_reserva = forms.TimeField(
        label="Hora acordada",
        required=False,
        input_formats=["%H:%M"],
        error_messages={"invalid": "Ingresa una hora válida en formato de 24 horas HH:MM."},
        widget=forms.TimeInput(
            format="%H:%M",
            attrs={"type": "text", "placeholder": "HH:MM", "inputmode": "numeric", "autocomplete": "off"},
        ),
    )
    # Keep compatibility with existing form submissions; the interface uses the
    # separate date and time inputs so an agenda-selected date can be prefilled.
    fecha_hora = forms.DateTimeField(required=False, input_formats=["%Y-%m-%dT%H:%M"], widget=forms.HiddenInput())
    servicios = forms.ModelMultipleChoiceField(
        queryset=Servicio.objects.filter(activo=True),
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Selecciona al menos un servicio.", "invalid_choice": "Selecciona servicios activos."},
    )
    contratacion = forms.ModelChoiceField(queryset=Contratacion.objects.filter(estado=Contratacion.VIGENTE), required=False)
    sesion = forms.ModelChoiceField(queryset=Sesion.objects.filter(estado=Sesion.DISPONIBLE, contratacion__estado=Contratacion.VIGENTE), required=False)
    observaciones = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values(): field.widget.attrs.setdefault("class", "form-control")
        self.fields["servicios"].widget.attrs.pop("class", None)

    def clean(self):
        cleaned_data = super().clean()
        fecha_hora = cleaned_data.get("fecha_hora")
        selected_date = cleaned_data.get("fecha_reserva")
        selected_time = cleaned_data.get("hora_reserva")
        if selected_date and selected_time:
            fecha_hora = timezone.make_aware(
                datetime.combine(selected_date, selected_time),
                timezone.get_current_timezone(),
            )
            cleaned_data["fecha_hora"] = fecha_hora
        elif selected_date or selected_time:
            missing = "hora_reserva" if selected_date else "fecha_reserva"
            self.add_error(missing, "Indica la fecha y la hora acordada para la cita.")
            if selected_date and selected_date < timezone.localdate():
                self.add_error("fecha_reserva", "No se pueden reservar citas en fechas u horarios pasados.")
        elif not fecha_hora:
            self.add_error("fecha_reserva", "Indica la fecha y la hora acordada para la cita.")
        elif timezone.is_naive(fecha_hora):
            fecha_hora = timezone.make_aware(fecha_hora, timezone.get_current_timezone())
            cleaned_data["fecha_hora"] = fecha_hora

        services = cleaned_data.get("servicios")
        if fecha_hora and services:
            duration = sum(service.duracion_estimada for service in services)
            try:
                cleaned_data["fecha_hora"] = validar_disponibilidad_cita(
                    fecha_hora=fecha_hora,
                    duracion_minutos=duration,
                )
            except ValidationError as exc:
                self.add_error("fecha_hora", exc)
        elif fecha_hora and fecha_hora <= timezone.now():
            self.add_error("fecha_hora", "No se pueden reservar citas en fechas u horarios pasados.")
        return cleaned_data


class AtencionForm(forms.Form):
    observaciones = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    promocion = forms.ModelChoiceField(
        queryset=Promocion.objects.none(),
        required=False,
        help_text="Si marcas servicios como Promoción, selecciona aquí la oferta aplicable.",
    )
    importe_total_sesion = forms.DecimalField(
        label="Importe total acordado para la sesión (Bs)",
        required=False,
        min_value=Decimal("0.00"),
        max_digits=12,
        decimal_places=2,
        error_messages={"invalid": "Ingresa un importe válido para la sesión."},
        help_text=(
            "Registra una sola vez el total acordado para toda la atención; no sumes importes por servicio. "
            "Déjalo vacío si todos los servicios están cubiertos por paquete."
        ),
        widget=forms.NumberInput(attrs={"min": "0", "step": "0.01", "class": "form-control"}),
    )
    garrapatas = forms.BooleanField(required=False)
    pulgas = forms.BooleanField(required=False)
    alergias = forms.BooleanField(required=False)
    heridas = forms.BooleanField(required=False)
    evaluacion_observaciones = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, cita, **kwargs):
        super().__init__(*args, **kwargs)
        self.cita = cita
        service_ids = list(cita.detalles.values_list("servicio_id", flat=True))
        self.fields["promocion"].queryset = Promocion.objects.filter(activo=True, fecha_inicio__lte=cita.fecha_hora.date(), fecha_fin__gte=cita.fecha_hora.date(), servicios__in=service_ids).distinct()
        package_ids = set(cita.contratacion.paquete.servicios.values_list("id", flat=True)) if cita.contratacion_id else set()
        for item in cita.detalles.select_related("servicio"):
            choices = [(DetalleAtencion.INDIVIDUAL, "Individual")]
            if cita.sesion_id and item.servicio_id in package_ids:
                choices.insert(0, (DetalleAtencion.PAQUETE, "Cubierto por paquete"))
            choices.append((DetalleAtencion.PROMOCION, "Promoción"))
            key = f"cobertura_{item.servicio_id}"
            self.fields[key] = forms.ChoiceField(choices=choices, initial=choices[0][0], label=item.servicio.nombre)
            self.fields[key].widget.attrs["class"] = "form-select"
        self.order_fields([
            "promocion",
            *[f"cobertura_{item.servicio_id}" for item in cita.detalles.all()],
            "importe_total_sesion",
            "observaciones",
            "garrapatas",
            "pulgas",
            "alergias",
            "heridas",
            "evaluacion_observaciones",
        ])
        for name, field in self.fields.items():
            field.widget.attrs.setdefault("class", "form-control")
            if name in {"garrapatas", "pulgas", "alergias", "heridas"}:
                field.widget.attrs["class"] = "form-check-input"

    def clean(self):
        cleaned_data = super().clean()
        try:
            validar_atencion_cita(self.cita)
        except ValidationError as exc:
            self.add_error(None, exc)
        detail_lines = list(self.cita.detalles.all())
        coverage_values = [cleaned_data.get(f"cobertura_{line.servicio_id}") for line in detail_lines]
        if all(value in {DetalleAtencion.PAQUETE, DetalleAtencion.INDIVIDUAL, DetalleAtencion.PROMOCION}
               for value in coverage_values):
            has_chargeable_services = any(value != DetalleAtencion.PAQUETE for value in coverage_values)
            try:
                cleaned_data["importe_total_sesion"] = validar_importe_total_sesion(
                    tiene_servicios_cobrables=has_chargeable_services,
                    importe_total_sesion=cleaned_data.get("importe_total_sesion"),
                )
            except ValidationError as exc:
                self.add_error(None, exc)
        return cleaned_data


def style_form(form):
    for field in form.fields.values(): field.widget.attrs.setdefault("class", "form-control")
