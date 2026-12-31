from functools import wraps

from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied


def requiere_permiso(permiso):
    """Exige sesión iniciada (302 a login) y permiso explícito (403 si falta)."""

    def decorador(vista):
        return login_required(permission_required(permiso, raise_exception=True)(vista))

    return decorador


def requiere_permiso_guardar(permiso_crear, permiso_editar, pk_kwarg="pk"):
    """Exige add_* cuando pk es None y change_* cuando se edita un registro existente."""

    def decorador(vista):
        @login_required
        @wraps(vista)
        def _envuelta(request, *args, **kwargs):
            permiso = permiso_editar if kwargs.get(pk_kwarg) is not None else permiso_crear
            if not request.user.has_perm(permiso):
                raise PermissionDenied
            return vista(request, *args, **kwargs)

        return _envuelta

    return decorador
