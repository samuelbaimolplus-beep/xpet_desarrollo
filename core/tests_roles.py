from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
import threading
import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from agenda.models import Atencion, Cita
from agenda.operaciones import crear_cita, registrar_atencion
from core.roles import (
    PERMISOS_POR_ROL,
    ROL_ADMINISTRADOR,
    ROL_CONTABILIDAD,
    ROL_OPERADOR,
    asegurar_roles,
    asignar_rol,
    contar_administradores_activos,
    obtener_rol_usuario,
)
from finanzas.models import Caja, CuentaPorCobrar, MovimientoCaja, Pago, SesionCaja
from finanzas.operaciones import abrir_sesion_caja, crear_caja, registrar_pago_cuenta
from inventario.models import Categoria, Compra, MovimientoInventario, Producto, Proveedor, Venta
from inventario.operaciones import registrar_compra, registrar_venta
from propietarios.models import Mascota, Propietario
from servicios.contrataciones import registrar_contratacion
from servicios.models import Contratacion, Paquete, Servicio

User = get_user_model()


class RolesPermisosTests(TestCase):
    def setUp(self):
        asegurar_roles()
        self.admin = User.objects.create_user(username="admin-rbac", password="Clave-segura-123")
        asignar_rol(self.admin, ROL_ADMINISTRADOR)

        self.operador = User.objects.create_user(username="operador-rbac", password="Clave-segura-123")
        asignar_rol(self.operador, ROL_OPERADOR)

        self.contabilidad = User.objects.create_user(username="conta-rbac", password="Clave-segura-123")
        asignar_rol(self.contabilidad, ROL_CONTABILIDAD)

        self.sin_rol = User.objects.create_user(username="sinrol-rbac", password="Clave-segura-123")
        self.superusuario = User.objects.create_superuser(
            username="super-rbac", email="super@example.test", password="Clave-segura-123"
        )

        # Datos de negocio de prueba
        self.owner = Propietario.objects.create(nombre="Laura RBAC", dni="RBAC-001", telefono="70011111")
        self.pet = Mascota.objects.create(propietario=self.owner, nombre="Kira")
        self.service = Servicio.objects.create(nombre="Baño RBAC", precio=Decimal("90.00"), duracion_estimada=45)
        self.package = Paquete.objects.create(
            nombre="Paquete RBAC",
            modalidad=Paquete.SEMANAL,
            cantidad_sesiones=4,
            intervalo_dias=7,
            precio=Decimal("240.00"),
        )
        self.package.servicios.add(self.service)
        self.contract = registrar_contratacion(
            propietario_id=self.owner.pk,
            mascota_id=self.pet.pk,
            paquete_id=self.package.pk,
            fecha_referencia=date(2026, 12, 1),
        )

        self.category = Categoria.objects.create(nombre="Cat RBAC")
        self.supplier = Proveedor.objects.create(nombre="Prov RBAC", documento="NIT-RBAC", telefono="70022222")
        self.product = Producto.objects.create(
            categoria=self.category, nombre="Shampoo RBAC", precio_venta=Decimal("30.00"), stock_actual=10
        )
        self.purchase = registrar_compra(
            proveedor_id=self.supplier.pk,
            fecha=date(2026, 12, 20),
            observaciones="Compra RBAC",
            detalles=[{"producto_id": self.product.pk, "cantidad": 2, "costo_unitario": Decimal("15.00")}],
        )
        self.sale = registrar_venta(
            fecha=date(2026, 12, 21),
            propietario_id=self.owner.pk,
            detalles=[{"producto_id": self.product.pk, "cantidad": 1}],
        )

        past_when = timezone.now() - timedelta(hours=2)
        self.cita_pasada = Cita.objects.create(mascota=self.pet, fecha_hora=past_when, estado=Cita.PROGRAMADA)
        self.cita_pasada.detalles.create(servicio=self.service, precio_referencial=self.service.precio)
        self.atencion = registrar_atencion(
            cita_id=self.cita_pasada.pk,
            cobertura_por_servicio={str(self.service.pk): "INDIVIDUAL"},
            promocion_id=None,
            importe_total_sesion=Decimal("90.00"),
            observaciones="Atención RBAC",
            evaluacion={"garrapatas": False, "pulgas": False, "alergias": False, "heridas": False, "observaciones": ""},
        )
        self.cuenta_atencion = self.atencion.cuenta_por_cobrar

        self.cita_futura = crear_cita(
            mascota_id=self.pet.pk,
            fecha_hora=(timezone.now() + timedelta(days=2)).replace(second=0, microsecond=0),
            servicio_ids=[self.service.pk],
        )

        self.caja = crear_caja(nombre="Caja RBAC")
        self.sesion = abrir_sesion_caja(
            caja_id=self.caja.pk, saldo_inicial=Decimal("100.00"), responsable=self.operador
        )
        self.pago = registrar_pago_cuenta(
            cuenta_id=self.cuenta_atencion.pk,
            importe=Decimal("40.00"),
            medios=[{"medio": "EFECTIVO", "importe": Decimal("40.00")}],
            sesion_caja_id=self.sesion.pk,
            idempotencia=uuid.uuid4(),
            responsable=self.operador,
        )

    def test_comando_configurar_roles_es_idempotente(self):
        call_command("configurar_roles")
        call_command("configurar_roles")
        for rol, codigos in PERMISOS_POR_ROL.items():
            grupo = Group.objects.get(name=rol)
            asignados = set(
                f"{p.content_type.app_label}.{p.codename}" for p in grupo.permissions.all()
            )
            self.assertEqual(asignados, set(codigos))

    def test_anonimo_redirige_a_login(self):
        rutas = [
            reverse("dashboard"),
            reverse("propietarios:lista"),
            reverse("servicios:servicios"),
            reverse("agenda:citas"),
            reverse("inventario:ventas"),
            reverse("finanzas:cuentas"),
            reverse("finanzas:caja_reporte"),
            reverse("usuarios:lista"),
        ]
        for url in rutas:
            response = self.client.get(url)
            self.assertRedirects(response, f"{reverse('login')}?next={url}")

    def test_usuario_sin_rol_recibe_403_en_modulos_protegidos(self):
        self.client.force_login(self.sin_rol)

        dash = self.client.get(reverse("dashboard"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, "Sin rol asignado")

        rutas_protegidas = [
            reverse("propietarios:lista"),
            reverse("propietarios:nuevo"),
            reverse("servicios:servicios"),
            reverse("servicios:contrataciones"),
            reverse("agenda:citas"),
            reverse("agenda:atenciones"),
            reverse("inventario:productos"),
            reverse("inventario:ventas"),
            reverse("finanzas:cuentas"),
            reverse("finanzas:pagos"),
            reverse("finanzas:caja"),
            reverse("finanzas:caja_reporte"),
            reverse("usuarios:lista"),
        ]
        for url in rutas_protegidas:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, f"Se esperaba 403 en {url}")

    def test_contabilidad_puede_consultar_finanzas_y_trazabilidad_sin_botones_de_escritura(self):
        self.client.force_login(self.contabilidad)

        dash = self.client.get(reverse("dashboard"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, "Panel financiero")
        self.assertNotContains(dash, "Nueva cita")
        self.assertNotContains(dash, reverse("usuarios:lista"))

        lecturas_permitidas = [
            reverse("finanzas:cuentas"),
            reverse("finanzas:cuenta_detalle", args=[self.cuenta_atencion.pk]),
            reverse("finanzas:pagos"),
            reverse("finanzas:pago_detalle", args=[self.pago.pk]),
            reverse("finanzas:caja"),
            reverse("finanzas:sesion_detalle", args=[self.sesion.pk]),
            reverse("finanzas:caja_reporte"),
            reverse("finanzas:caja_reporte_pdf"),
            reverse("finanzas:caja_reporte_excel"),
            reverse("inventario:ventas"),
            reverse("inventario:venta_detalle", args=[self.sale.pk]),
            reverse("inventario:compras"),
            reverse("inventario:compra_detalle", args=[self.purchase.pk]),
            reverse("agenda:atenciones"),
            reverse("agenda:atencion_detalle", args=[self.atencion.pk]),
            reverse("servicios:contrataciones"),
            reverse("servicios:contratacion_detalle", args=[self.contract.pk]),
        ]
        for url in lecturas_permitidas:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, f"Contabilidad debe poder consultar {url}")

        # Verificar que plantillas ocultan acciones de escritura para Contabilidad
        cuenta_html = self.client.get(reverse("finanzas:cuenta_detalle", args=[self.cuenta_atencion.pk]))
        self.assertNotContains(cuenta_html, "Registrar pago")

        caja_html = self.client.get(reverse("finanzas:caja"))
        self.assertNotContains(caja_html, "Crear caja")
        self.assertNotContains(caja_html, "Iniciar sesión")

        sesion_html = self.client.get(reverse("finanzas:sesion_detalle", args=[self.sesion.pk]))
        self.assertNotContains(sesion_html, "Cerrar caja")
        self.assertNotContains(sesion_html, "＋ Egreso")

        ventas_html = self.client.get(reverse("inventario:ventas"))
        self.assertNotContains(ventas_html, "Registrar venta")
        self.assertNotContains(ventas_html, "Registrar pago")

        compras_html = self.client.get(reverse("inventario:compras"))
        self.assertNotContains(compras_html, "Registrar compra")

        contrataciones_html = self.client.get(reverse("servicios:contrataciones"))
        self.assertNotContains(contrataciones_html, "Nueva contratación")

    def test_contabilidad_no_puede_escribir_ni_alterar_bd(self):
        self.client.force_login(self.contabilidad)

        pagos_antes = Pago.objects.count()
        cajas_antes = Caja.objects.count()
        movimientos_antes = MovimientoCaja.objects.count()
        propietarios_antes = Propietario.objects.count()
        ventas_antes = Venta.objects.count()

        rutas_get_prohibidas = [
            reverse("finanzas:pago_cuenta", args=[self.cuenta_atencion.pk]),
            reverse("finanzas:pago_contratacion", args=[self.contract.cuenta_por_cobrar.pk]),
            reverse("finanzas:pago_venta", args=[self.sale.pk]),
            reverse("finanzas:caja_abrir", args=[self.caja.pk]),
            reverse("finanzas:egreso_nuevo", args=[self.sesion.pk]),
            reverse("finanzas:sesion_cerrar", args=[self.sesion.pk]),
            reverse("inventario:venta_nueva"),
            reverse("inventario:compra_nueva"),
            reverse("inventario:ajuste_nuevo"),
            reverse("agenda:cita_nueva"),
            reverse("agenda:atencion_nueva", args=[self.cita_futura.pk]),
            reverse("propietarios:lista"),
            reverse("propietarios:nuevo"),
            reverse("propietarios:editar", args=[self.owner.pk]),
            reverse("servicios:servicio_nuevo"),
            reverse("usuarios:lista"),
            reverse("usuarios:nuevo"),
        ]
        for url in rutas_get_prohibidas:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, f"Contabilidad no debe acceder a {url}")

        # Intentos POST directos
        self.assertEqual(
            self.client.post(reverse("finanzas:caja_crear"), {"nombre": "Caja Ilegal"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("finanzas:egreso_nuevo", args=[self.sesion.pk]),
                {"importe": "10.00", "medio": "EFECTIVO", "descripcion": "Ilegal"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("propietarios:desactivar", args=[self.owner.pk]),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("agenda:cita_cancelar", args=[self.cita_futura.pk]),
            ).status_code,
            403,
        )

        # Cero cambios en BD
        self.owner.refresh_from_db()
        self.cita_futura.refresh_from_db()
        self.sesion.refresh_from_db()
        self.assertTrue(self.owner.activo)
        self.assertEqual(self.cita_futura.estado, Cita.PROGRAMADA)
        self.assertEqual(self.sesion.estado, SesionCaja.ABIERTA)
        self.assertEqual(Pago.objects.count(), pagos_antes)
        self.assertEqual(Caja.objects.count(), cajas_antes)
        self.assertEqual(MovimientoCaja.objects.count(), movimientos_antes)
        self.assertEqual(Propietario.objects.count(), propietarios_antes)
        self.assertEqual(Venta.objects.count(), ventas_antes)

    def test_operador_accede_operacion_diaria_pero_no_a_usuarios_ni_crear_caja(self):
        self.client.force_login(self.operador)

        dash = self.client.get(reverse("dashboard"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, "Resumen del establecimiento")
        self.assertNotContains(dash, reverse("usuarios:lista"))

        caja_html = self.client.get(reverse("finanzas:caja"))
        self.assertEqual(caja_html.status_code, 200)
        self.assertNotContains(caja_html, "Crear caja")

        cajas_antes = Caja.objects.count()
        self.assertEqual(
            self.client.post(reverse("finanzas:caja_crear"), {"nombre": "Caja Operador"}).status_code,
            403,
        )
        self.assertEqual(Caja.objects.count(), cajas_antes)

        # Usuarios prohibidos para Operador
        for url in [
            reverse("usuarios:lista"),
            reverse("usuarios:nuevo"),
            reverse("usuarios:editar", args=[self.contabilidad.pk]),
        ]:
            self.assertEqual(self.client.get(url).status_code, 403)

        self.assertEqual(
            self.client.post(reverse("usuarios:estado", args=[self.contabilidad.pk, "desactivar"])).status_code,
            403,
        )
        self.contabilidad.refresh_from_db()
        self.assertTrue(self.contabilidad.is_active)

    def test_vista_combinada_separa_add_y_change(self):
        solo_crear = User.objects.create_user(username="solo-add", password="Clave-segura-123")
        solo_crear.user_permissions.add(
            Permission.objects.get(content_type__app_label="propietarios", codename="add_propietario")
        )
        self.client.force_login(solo_crear)
        self.assertEqual(self.client.get(reverse("propietarios:nuevo")).status_code, 200)
        self.assertEqual(self.client.get(reverse("propietarios:editar", args=[self.owner.pk])).status_code, 403)

        solo_editar = User.objects.create_user(username="solo-change", password="Clave-segura-123")
        solo_editar.user_permissions.add(
            Permission.objects.get(content_type__app_label="propietarios", codename="change_propietario")
        )
        self.client.force_login(solo_editar)
        self.assertEqual(self.client.get(reverse("propietarios:nuevo")).status_code, 403)
        self.assertEqual(self.client.get(reverse("propietarios:editar", args=[self.owner.pk])).status_code, 200)

    def test_administrador_y_superusuario_tienen_acceso_completo_y_gestion_usuarios(self):
        self.client.force_login(self.admin)

        caja_html = self.client.get(reverse("finanzas:caja"))
        self.assertEqual(caja_html.status_code, 200)
        self.assertContains(caja_html, "Crear caja")
        self.assertContains(caja_html, reverse("usuarios:lista"))

        # Crear caja física permitido a Administrador
        resp_caja = self.client.post(reverse("finanzas:caja_crear"), {"nombre": "Caja Secundaria"})
        self.assertEqual(resp_caja.status_code, 302)
        self.assertTrue(Caja.objects.filter(nombre="Caja Secundaria").exists())

        # Crear usuario Contabilidad
        resp_crear = self.client.post(
            reverse("usuarios:nuevo"),
            {
                "username": "nuevo-conta",
                "first_name": "Ana",
                "last_name": "Contadora",
                "email": "ana@example.test",
                "rol": ROL_CONTABILIDAD,
                "password1": "ClaveSegura#2026",
                "password2": "ClaveSegura#2026",
            },
        )
        self.assertRedirects(resp_crear, reverse("usuarios:lista"))
        nuevo = User.objects.get(username="nuevo-conta")
        self.assertFalse(nuevo.is_staff)
        self.assertFalse(nuevo.is_superuser)
        self.assertTrue(nuevo.is_active)
        self.assertEqual(obtener_rol_usuario(nuevo), ROL_CONTABILIDAD)

        # Editar usuario y cambiar rol a Operador
        resp_editar = self.client.post(
            reverse("usuarios:editar", args=[nuevo.pk]),
            {
                "username": "nuevo-conta",
                "first_name": "Ana María",
                "last_name": "Contadora",
                "email": "ana@example.test",
                "rol": ROL_OPERADOR,
                "nueva_password1": "",
                "nueva_password2": "",
            },
        )
        self.assertRedirects(resp_editar, reverse("usuarios:lista"))
        nuevo.refresh_from_db()
        self.assertEqual(nuevo.first_name, "Ana María")
        self.assertEqual(obtener_rol_usuario(nuevo), ROL_OPERADOR)

        # Desactivar y reactivar usuario
        self.client.post(reverse("usuarios:estado", args=[nuevo.pk, "desactivar"]))
        nuevo.refresh_from_db()
        self.assertFalse(nuevo.is_active)

        self.client.post(reverse("usuarios:estado", args=[nuevo.pk, "activar"]))
        nuevo.refresh_from_db()
        self.assertTrue(nuevo.is_active)

        # No puede desactivarse a sí mismo
        self.client.post(reverse("usuarios:estado", args=[self.admin.pk, "desactivar"]))
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

        # Superusuario conserva acceso completo
        self.client.force_login(self.superusuario)
        self.assertEqual(self.client.get(reverse("usuarios:lista")).status_code, 200)
        self.assertEqual(self.client.get(reverse("finanzas:caja")).status_code, 200)

    def test_proteccion_ultimo_administrador_activo(self):
        # Desactivar superusuario para dejar solo a self.admin como único administrador activo
        self.superusuario.is_active = False
        self.superusuario.save(update_fields=["is_active"])

        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("usuarios:editar", args=[self.admin.pk]),
            {
                "username": self.admin.username,
                "first_name": "",
                "last_name": "",
                "email": "",
                "rol": ROL_OPERADOR,
                "nueva_password1": "",
                "nueva_password2": "",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Debe existir al menos un Administrador activo")
        self.assertEqual(obtener_rol_usuario(self.admin), ROL_ADMINISTRADOR)

    def test_administrador_no_superusuario_no_puede_modificar_ni_desactivar_superusuario(self):
        self.client.force_login(self.admin)

        lista = self.client.get(reverse("usuarios:lista"))
        self.assertEqual(lista.status_code, 200)
        self.assertNotContains(lista, reverse("usuarios:editar", args=[self.superusuario.pk]))
        self.assertNotContains(
            lista, reverse("usuarios:estado", args=[self.superusuario.pk, "desactivar"])
        )

        # GET y POST para cambiar contraseña de superusuario -> 403
        self.assertEqual(
            self.client.get(reverse("usuarios:editar", args=[self.superusuario.pk])).status_code,
            403,
        )
        resp_pass = self.client.post(
            reverse("usuarios:editar", args=[self.superusuario.pk]),
            {
                "username": self.superusuario.username,
                "first_name": "Secuestrado",
                "last_name": "",
                "email": self.superusuario.email,
                "rol": ROL_CONTABILIDAD,
                "nueva_password1": "OtraClave#2026",
                "nueva_password2": "OtraClave#2026",
            },
        )
        self.assertEqual(resp_pass.status_code, 403)
        self.superusuario.refresh_from_db()
        self.assertTrue(self.superusuario.check_password("Clave-segura-123"))
        self.assertEqual(self.superusuario.first_name, "")

        # POST desactivar superusuario -> 403
        resp_des = self.client.post(
            reverse("usuarios:estado", args=[self.superusuario.pk, "desactivar"])
        )
        self.assertEqual(resp_des.status_code, 403)
        self.superusuario.refresh_from_db()
        self.assertTrue(self.superusuario.is_active)

        # Superusuario conserva su capacidad completa de administración
        self.client.force_login(self.superusuario)
        lista_super = self.client.get(reverse("usuarios:lista"))
        self.assertContains(lista_super, reverse("usuarios:editar", args=[self.superusuario.pk]))
        resp_super_edit = self.client.post(
            reverse("usuarios:editar", args=[self.admin.pk]),
            {
                "username": self.admin.username,
                "first_name": "Admin Actualizado",
                "last_name": "",
                "email": "",
                "rol": ROL_ADMINISTRADOR,
                "nueva_password1": "",
                "nueva_password2": "",
            },
        )
        self.assertRedirects(resp_super_edit, reverse("usuarios:lista"))
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.first_name, "Admin Actualizado")

    def test_contabilidad_post_directos_denegados_sin_cambios_en_bd(self):
        self.client.force_login(self.contabilidad)

        pagos_antes = Pago.objects.count()
        ventas_antes = Venta.objects.count()
        compras_antes = Compra.objects.count()
        movs_inv_antes = MovimientoInventario.objects.count()
        atenciones_antes = Atencion.objects.count()

        post_prohibidos = [
            (
                reverse("finanzas:pago_cuenta", args=[self.cuenta_atencion.pk]),
                {"importe": "10.00", "sesion_caja": self.sesion.pk},
            ),
            (
                reverse("finanzas:pago_contratacion", args=[self.contract.cuenta_por_cobrar.pk]),
                {"importe": "240.00", "sesion_caja": self.sesion.pk},
            ),
            (
                reverse("finanzas:pago_venta", args=[self.sale.pk]),
                {"importe": "30.00", "sesion_caja": self.sesion.pk},
            ),
            (
                reverse("finanzas:sesion_cerrar", args=[self.sesion.pk]),
                {"contado_efectivo": "140.00"},
            ),
            (
                reverse("inventario:venta_nueva"),
                {"fecha": "2026-12-30"},
            ),
            (
                reverse("inventario:compra_nueva"),
                {"fecha": "2026-12-30", "proveedor": self.supplier.pk},
            ),
            (
                reverse("inventario:ajuste_nuevo"),
                {"producto": self.product.pk, "tipo_movimiento": "AJUSTE_POSITIVO", "cantidad": "1", "motivo": "x"},
            ),
            (
                reverse("agenda:atencion_nueva", args=[self.cita_futura.pk]),
                {"importe_total_sesion": "90.00"},
            ),
        ]
        for url, payload in post_prohibidos:
            resp = self.client.post(url, payload)
            self.assertEqual(resp.status_code, 403, f"Contabilidad no debe poder hacer POST en {url}")

        self.sesion.refresh_from_db()
        self.assertEqual(self.sesion.estado, SesionCaja.ABIERTA)
        self.assertEqual(Pago.objects.count(), pagos_antes)
        self.assertEqual(Venta.objects.count(), ventas_antes)
        self.assertEqual(Compra.objects.count(), compras_antes)
        self.assertEqual(MovimientoInventario.objects.count(), movs_inv_antes)
        self.assertEqual(Atencion.objects.count(), atenciones_antes)

    def test_usuario_sin_rol_no_puede_descargar_pdf_ni_excel(self):
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(reverse("finanzas:caja_reporte_pdf")).status_code, 403)
        self.assertEqual(self.client.get(reverse("finanzas:caja_reporte_excel")).status_code, 403)

    def test_compra_detalle_condiciona_enlace_de_movimientos_por_permiso(self):
        url_detalle = reverse("inventario:compra_detalle", args=[self.purchase.pk])
        url_movimiento = reverse("inventario:movimientos_producto", args=[self.product.pk])

        self.client.force_login(self.contabilidad)
        resp_conta = self.client.get(url_detalle)
        self.assertEqual(resp_conta.status_code, 200)
        self.assertContains(resp_conta, "Entrada #")
        self.assertNotContains(resp_conta, url_movimiento)

        self.client.force_login(self.operador)
        resp_op = self.client.get(url_detalle)
        self.assertEqual(resp_op.status_code, 200)
        self.assertContains(resp_op, url_movimiento)


class RolesConcurrenciaTests(TransactionTestCase):
    def setUp(self):
        asegurar_roles()
        self.admin1 = User.objects.create_user(username="conc-admin-1", password="Clave-segura-123")
        asignar_rol(self.admin1, ROL_ADMINISTRADOR)
        self.admin2 = User.objects.create_user(username="conc-admin-2", password="Clave-segura-123")
        asignar_rol(self.admin2, ROL_ADMINISTRADOR)

    def test_desactivacion_concurrente_conserva_al_menos_un_administrador_activo(self):
        barrier = threading.Barrier(2)
        errores = []

        def desactivar(actor, objetivo):
            try:
                client = Client()
                client.force_login(actor)
                barrier.wait(timeout=5)
                client.post(reverse("usuarios:estado", args=[objetivo.pk, "desactivar"]))
            except Exception as exc:
                errores.append(exc)
            finally:
                connections.close_all()

        t1 = threading.Thread(target=desactivar, args=(self.admin1, self.admin2))
        t2 = threading.Thread(target=desactivar, args=(self.admin2, self.admin1))
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)

        self.assertEqual(errores, [])
        self.assertEqual(contar_administradores_activos(), 1)

