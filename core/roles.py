from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from django.db.models import Q

ROL_ADMINISTRADOR = "Administrador"
ROL_CONTABILIDAD = "Contabilidad"
ROL_OPERADOR = "Operador"

ROLES_SISTEMA = (
    ROL_ADMINISTRADOR,
    ROL_CONTABILIDAD,
    ROL_OPERADOR,
)

ROLES_OPCIONES = [
    (ROL_ADMINISTRADOR, "Administrador"),
    (ROL_OPERADOR, "Operador"),
    (ROL_CONTABILIDAD, "Contabilidad"),
]

PERMISOS_OPERADOR = (
    # Propietarios y mascotas
    "propietarios.view_propietario",
    "propietarios.add_propietario",
    "propietarios.change_propietario",
    "propietarios.view_mascota",
    "propietarios.add_mascota",
    "propietarios.change_mascota",
    # Servicios, promociones, paquetes y contrataciones
    "servicios.view_servicio",
    "servicios.add_servicio",
    "servicios.change_servicio",
    "servicios.view_promocion",
    "servicios.add_promocion",
    "servicios.change_promocion",
    "servicios.view_paquete",
    "servicios.add_paquete",
    "servicios.change_paquete",
    "servicios.view_contratacion",
    "servicios.add_contratacion",
    "servicios.view_sesion",
    # Agenda y atenciones
    "agenda.view_cita",
    "agenda.add_cita",
    "agenda.change_cita",
    "agenda.view_atencion",
    "agenda.add_atencion",
    # Inventario, compras, proveedores y ventas
    "inventario.view_categoria",
    "inventario.add_categoria",
    "inventario.change_categoria",
    "inventario.view_proveedor",
    "inventario.add_proveedor",
    "inventario.change_proveedor",
    "inventario.view_producto",
    "inventario.add_producto",
    "inventario.change_producto",
    "inventario.view_compra",
    "inventario.add_compra",
    "inventario.view_venta",
    "inventario.add_venta",
    "inventario.view_movimientoinventario",
    "inventario.add_movimientoinventario",
    # Finanzas, pagos y caja (sin creacion de cajas fisicas)
    "finanzas.view_cuentaporcobrar",
    "finanzas.view_pago",
    "finanzas.add_pago",
    "finanzas.view_detallepagomedio",
    "finanzas.view_caja",
    "finanzas.view_sesioncaja",
    "finanzas.add_sesioncaja",
    "finanzas.change_sesioncaja",
    "finanzas.view_movimientocaja",
    "finanzas.add_movimientocaja",
    "finanzas.view_arqueocajamedio",
)

PERMISOS_CONTABILIDAD = (
    # Finanzas (solo lectura)
    "finanzas.view_caja",
    "finanzas.view_sesioncaja",
    "finanzas.view_movimientocaja",
    "finanzas.view_arqueocajamedio",
    "finanzas.view_cuentaporcobrar",
    "finanzas.view_pago",
    "finanzas.view_detallepagomedio",
    # Trazabilidad financiera de solo lectura
    "inventario.view_venta",
    "inventario.view_compra",
    "agenda.view_atencion",
    "servicios.view_contratacion",
)

PERMISOS_ADMINISTRADOR = PERMISOS_OPERADOR + (
    # Creacion de cajas fisicas
    "finanzas.add_caja",
    # Gestion de usuarios y roles
    "auth.view_user",
    "auth.add_user",
    "auth.change_user",
    "auth.view_group",
)

PERMISOS_POR_ROL = {
    ROL_ADMINISTRADOR: PERMISOS_ADMINISTRADOR,
    ROL_OPERADOR: PERMISOS_OPERADOR,
    ROL_CONTABILIDAD: PERMISOS_CONTABILIDAD,
}


def _resolver_permisos(codigos):
    permisos = []
    faltantes = []
    for codigo in codigos:
        app_label, codename = codigo.split(".", 1)
        permiso = Permission.objects.filter(
            content_type__app_label=app_label,
            codename=codename,
        ).first()
        if permiso is None:
            faltantes.append(codigo)
        else:
            permisos.append(permiso)
    if faltantes:
        raise ValueError(
            f"No se encontraron los permisos de Django requeridos: {', '.join(faltantes)}"
        )
    return permisos


@transaction.atomic
def asegurar_roles():
    """Crea o actualiza de forma idempotente los grupos nativos de XPET."""
    grupos = {}
    for nombre_rol, codigos in PERMISOS_POR_ROL.items():
        grupo, _ = Group.objects.get_or_create(name=nombre_rol)
        grupo.permissions.set(_resolver_permisos(codigos))
        grupos[nombre_rol] = grupo
    return grupos


@transaction.atomic
def asignar_rol(usuario, nombre_rol):
    """Asigna exactamente un rol de sistema al usuario, reemplazando roles previos."""
    if nombre_rol not in PERMISOS_POR_ROL:
        raise ValueError(f"Rol no reconocido: {nombre_rol}")
    grupos = {
        grupo.name: grupo
        for grupo in Group.objects.filter(name__in=ROLES_SISTEMA)
    }
    if len(grupos) != len(ROLES_SISTEMA):
        grupos = asegurar_roles()
    usuario.groups.remove(*grupos.values())
    usuario.groups.add(grupos[nombre_rol])
    # Limpiar caches de permisos en la instancia en memoria
    for attr in ("_perm_cache", "_user_perm_cache", "_group_perm_cache"):
        if hasattr(usuario, attr):
            delattr(usuario, attr)
    return grupos[nombre_rol]


def obtener_rol_usuario(usuario):
    """Devuelve el nombre del rol de negocio asignado al usuario, o None."""
    nombres = list(
        usuario.groups.filter(name__in=ROLES_SISTEMA).values_list("name", flat=True)
    )
    for rol in ROLES_SISTEMA:
        if rol in nombres:
            return rol
    return None


def es_administrador(usuario):
    return usuario.is_superuser or usuario.groups.filter(name=ROL_ADMINISTRADOR).exists()


def bloquear_administradores_activos():
    """Bloquea con FOR UPDATE las filas de administradores activos en orden determinista."""
    User = get_user_model()
    ids_admin = (
        User.objects.filter(is_active=True)
        .filter(Q(is_superuser=True) | Q(groups__name=ROL_ADMINISTRADOR))
        .values("pk")
    )
    return list(User.objects.select_for_update().filter(pk__in=ids_admin).order_by("pk"))


def contar_administradores_activos(excluir_pk=None):
    User = get_user_model()
    qs = User.objects.filter(is_active=True).filter(
        Q(is_superuser=True) | Q(groups__name=ROL_ADMINISTRADOR)
    ).distinct()
    if excluir_pk is not None:
        qs = qs.exclude(pk=excluir_pk)
    return qs.count()
