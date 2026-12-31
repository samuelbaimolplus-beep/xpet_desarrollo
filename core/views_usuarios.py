from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.forms import UsuarioCrearForm, UsuarioEditarForm
from core.permisos import requiere_permiso
from core.roles import (
    ROLES_OPCIONES,
    ROLES_SISTEMA,
    asegurar_roles,
    bloquear_administradores_activos,
    contar_administradores_activos,
    es_administrador,
    obtener_rol_usuario,
)

User = get_user_model()


@requiere_permiso("auth.view_user")
def usuarios_lista(request):
    asegurar_roles()
    q = (request.GET.get("q") or "").strip()
    rol_filtro = (request.GET.get("rol") or "").strip()

    usuarios = User.objects.prefetch_related("groups").order_by("username")
    if q:
        usuarios = usuarios.filter(
            Q(username__icontains=q)
            | Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(email__icontains=q)
        )
    if rol_filtro in ROLES_SISTEMA:
        usuarios = usuarios.filter(groups__name=rol_filtro).distinct()
    else:
        rol_filtro = ""

    filas = []
    for usuario in usuarios:
        rol_actual = obtener_rol_usuario(usuario)
        filas.append(
            {
                "usuario": usuario,
                "rol_actual": rol_actual,
            }
        )

    return render(
        request,
        "core/usuarios_lista.html",
        {
            "filas": filas,
            "q": q,
            "rol_filtro": rol_filtro,
            "roles_opciones": ROLES_OPCIONES,
        },
    )


@requiere_permiso("auth.add_user")
def usuario_nuevo(request):
    asegurar_roles()
    form = UsuarioCrearForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        usuario = form.save()
        messages.success(
            request,
            f"Usuario '{usuario.username}' creado con el rol {form.cleaned_data['rol']}.",
        )
        return redirect("usuarios:lista")
    return render(
        request,
        "core/usuario_form.html",
        {
            "form": form,
            "titulo": "Nuevo usuario",
            "es_edicion": False,
        },
    )


@requiere_permiso("auth.change_user")
def usuario_editar(request, pk):
    asegurar_roles()
    usuario = get_object_or_404(User, pk=pk)
    if usuario.is_superuser and not request.user.is_superuser:
        raise PermissionDenied
    form = UsuarioEditarForm(request.POST or None, instance=usuario)
    if request.method == "POST" and form.is_valid():
        try:
            usuario = form.save()
        except ValidationError as exc:
            form.add_error("rol", exc)
        else:
            messages.success(request, f"Usuario '{usuario.username}' actualizado.")
            return redirect("usuarios:lista")
    return render(
        request,
        "core/usuario_form.html",
        {
            "form": form,
            "titulo": f"Editar usuario: {usuario.username}",
            "usuario_obj": usuario,
            "es_edicion": True,
        },
    )


@requiere_permiso("auth.change_user")
@require_POST
def usuario_estado(request, pk, accion):
    if accion not in ("activar", "desactivar"):
        raise Http404("Acción no válida")

    with transaction.atomic():
        bloquear_administradores_activos()
        usuario = get_object_or_404(User.objects.select_for_update(), pk=pk)

        if usuario.is_superuser and not request.user.is_superuser:
            raise PermissionDenied

        if accion == "desactivar":
            if usuario.pk == request.user.pk:
                messages.error(request, "No puedes desactivar tu propio usuario.")
                return redirect("usuarios:lista")
            if es_administrador(usuario) and contar_administradores_activos(excluir_pk=usuario.pk) == 0:
                messages.error(
                    request,
                    "No se puede desactivar el último Administrador activo del sistema.",
                )
                return redirect("usuarios:lista")
            usuario.is_active = False
            usuario.save(update_fields=["is_active"])
            messages.success(request, f"Usuario '{usuario.username}' desactivado.")
        else:
            usuario.is_active = True
            usuario.save(update_fields=["is_active"])
            messages.success(request, f"Usuario '{usuario.username}' activado.")

    return redirect("usuarios:lista")
