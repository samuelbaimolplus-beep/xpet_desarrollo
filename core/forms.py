from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction

from core.roles import (
    ROL_ADMINISTRADOR,
    ROLES_OPCIONES,
    asignar_rol,
    bloquear_administradores_activos,
    contar_administradores_activos,
    es_administrador,
    obtener_rol_usuario,
)

User = get_user_model()


class UsuarioCrearForm(forms.ModelForm):
    rol = forms.ChoiceField(
        label="Rol",
        choices=ROLES_OPCIONES,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    password1 = forms.CharField(
        label="Contraseña",
        strip=False,
        widget=forms.PasswordInput(
            attrs={"class": "form-control", "autocomplete": "new-password"}
        ),
    )
    password2 = forms.CharField(
        label="Confirmar contraseña",
        strip=False,
        widget=forms.PasswordInput(
            attrs={"class": "form-control", "autocomplete": "new-password"}
        ),
    )

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email"]
        labels = {
            "username": "Nombre de usuario",
            "first_name": "Nombres",
            "last_name": "Apellidos",
            "email": "Correo electrónico",
        }
        widgets = {
            "username": forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
            "first_name": forms.TextInput(attrs={"class": "form-control"}),
            "last_name": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
        }

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "Las contraseñas no coinciden.")
        elif password1:
            temp_user = User(
                username=cleaned.get("username") or "",
                first_name=cleaned.get("first_name") or "",
                last_name=cleaned.get("last_name") or "",
                email=cleaned.get("email") or "",
            )
            try:
                validate_password(password1, user=temp_user)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        usuario = super().save(commit=False)
        usuario.set_password(self.cleaned_data["password1"])
        usuario.is_staff = False
        usuario.is_superuser = False
        usuario.is_active = True
        if commit:
            usuario.save()
            asignar_rol(usuario, self.cleaned_data["rol"])
        return usuario


class UsuarioEditarForm(forms.ModelForm):
    rol = forms.ChoiceField(
        label="Rol",
        choices=ROLES_OPCIONES,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    nueva_password1 = forms.CharField(
        label="Nueva contraseña (opcional)",
        required=False,
        strip=False,
        widget=forms.PasswordInput(
            attrs={"class": "form-control", "autocomplete": "new-password"}
        ),
    )
    nueva_password2 = forms.CharField(
        label="Confirmar nueva contraseña",
        required=False,
        strip=False,
        widget=forms.PasswordInput(
            attrs={"class": "form-control", "autocomplete": "new-password"}
        ),
    )

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email"]
        labels = {
            "username": "Nombre de usuario",
            "first_name": "Nombres",
            "last_name": "Apellidos",
            "email": "Correo electrónico",
        }
        widgets = {
            "username": forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
            "first_name": forms.TextInput(attrs={"class": "form-control"}),
            "last_name": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            rol_actual = obtener_rol_usuario(self.instance)
            if rol_actual:
                self.fields["rol"].initial = rol_actual
            elif self.instance.is_superuser:
                self.fields["rol"].initial = ROL_ADMINISTRADOR

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("nueva_password1")
        password2 = cleaned.get("nueva_password2")
        if password1 or password2:
            if password1 != password2:
                self.add_error("nueva_password2", "Las contraseñas no coinciden.")
            else:
                try:
                    validate_password(password1, user=self.instance)
                except ValidationError as exc:
                    self.add_error("nueva_password1", exc)

        nuevo_rol = cleaned.get("rol")
        if (
            self.instance
            and self.instance.pk
            and self.instance.is_active
            and es_administrador(self.instance)
            and nuevo_rol != ROL_ADMINISTRADOR
            and not self.instance.is_superuser
            and contar_administradores_activos(excluir_pk=self.instance.pk) == 0
        ):
            self.add_error(
                "rol",
                "Debe existir al menos un Administrador activo en el sistema.",
            )
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        usuario = super().save(commit=False)
        update_fields = list(self._meta.fields)
        nueva_password = self.cleaned_data.get("nueva_password1")
        if nueva_password:
            usuario.set_password(nueva_password)
            update_fields.append("password")
        if commit:
            bloquear_administradores_activos()
            usuario_db = User.objects.select_for_update().get(pk=usuario.pk)
            nuevo_rol = self.cleaned_data["rol"]
            if (
                usuario_db.is_active
                and es_administrador(usuario_db)
                and nuevo_rol != ROL_ADMINISTRADOR
                and not usuario_db.is_superuser
                and contar_administradores_activos(excluir_pk=usuario_db.pk) == 0
            ):
                raise ValidationError(
                    "Debe existir al menos un Administrador activo en el sistema."
                )
            usuario.save(update_fields=update_fields)
            asignar_rol(usuario, nuevo_rol)
        return usuario
