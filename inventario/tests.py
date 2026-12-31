from datetime import date
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.roles import ROL_OPERADOR, asignar_rol
from propietarios.models import Propietario
from .models import (Categoria, Compra, DetalleCompra, DetalleVenta, MovimientoInventario,
                     Producto, Proveedor, Venta)
from .operaciones import ajustar_stock, confirmar_venta_pagada, registrar_compra, registrar_venta

class InventarioTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="inventario", password="Clave-segura-123")
        asignar_rol(user, ROL_OPERADOR)
        self.client.force_login(user)
        self.category = Categoria.objects.create(nombre="Higiene")
        self.other_category = Categoria.objects.create(nombre="Accesorios")
        self.supplier = Proveedor.objects.create(nombre="Distribuidora Uno", documento="NIT-100", telefono="70030000", correo="ventas@example.test")
        self.product = Producto.objects.create(categoria=self.category, nombre="Champú", precio_venta=Decimal("25.00"), stock_actual=10)
        self.other_product = Producto.objects.create(categoria=self.other_category, nombre="Peine", precio_venta=Decimal("12.50"), stock_actual=4)
        self.owner = Propietario.objects.create(nombre="Carla Dueña", dni="880001", telefono="70040000")

    def purchase(self, details=None):
        return registrar_compra(proveedor_id=self.supplier.pk, fecha=date(2026, 12, 28), observaciones="Reposición", detalles=details or [
            {"producto_id": self.product.pk, "cantidad": 3, "costo_unitario": Decimal("12.50")},
            {"producto_id": self.other_product.pk, "cantidad": 2, "costo_unitario": Decimal("7.00")},
        ])

    def sale(self, product=None, quantity=2, owner_id=None):
        return registrar_venta(fecha=date(2026, 12, 28), propietario_id=owner_id, detalles=[{"producto_id": (product or self.product).pk, "cantidad": quantity}])

    def test_productos_crud_borrado_logico_y_stock_no_editable(self):
        payload = {"nombre": "Acondicionador", "descripcion": "Pelo suave", "categoria": self.category.pk, "precio_venta": "32.00", "activo": "on"}
        response = self.client.post(reverse("inventario:producto_nuevo"), payload)
        self.assertRedirects(response, reverse("inventario:productos"))
        product = Producto.objects.get(nombre="Acondicionador")
        self.assertEqual(product.stock_actual, 0)
        payload.update(nombre="Acondicionador Premium", precio_venta="35.00", stock_actual="900")
        self.client.post(reverse("inventario:producto_editar", args=[product.pk]), payload)
        product.refresh_from_db()
        self.assertEqual(product.nombre, "Acondicionador Premium")
        self.assertEqual(product.stock_actual, 0)
        self.client.post(reverse("inventario:producto_estado", args=[product.pk, "desactivar"]))
        product.refresh_from_db(); self.assertFalse(product.activo)
        self.client.post(reverse("inventario:producto_estado", args=[product.pk, "activar"]))
        product.refresh_from_db(); self.assertTrue(product.activo)
        self.assertContains(self.client.get(reverse("inventario:productos")), "Acondicionador Premium")

    def test_categorias_crud_y_desactivacion_logica(self):
        payload = {"nombre": "Cuidado", "descripcion": "Limpieza", "activo": "on"}
        self.client.post(reverse("inventario:categoria_nueva"), payload)
        category = Categoria.objects.get(nombre="Cuidado")
        payload["nombre"] = "Cuidado diario"
        self.client.post(reverse("inventario:categoria_editar", args=[category.pk]), payload)
        category.refresh_from_db(); self.assertEqual(category.nombre, "Cuidado diario")
        self.client.post(reverse("inventario:categoria_estado", args=[category.pk, "desactivar"]))
        category.refresh_from_db(); self.assertFalse(category.activo)
        self.client.post(reverse("inventario:categoria_estado", args=[category.pk, "activar"]))
        category.refresh_from_db(); self.assertTrue(category.activo)
        self.assertContains(self.client.get(reverse("inventario:categorias")), "Cuidado diario")

    def test_proveedores_crud_y_desactivacion_logica(self):
        payload = {"nombre": "Proveedor Dos", "documento": "NIT-200", "telefono": "70050000", "domicilio": "Centro", "correo": "dos@example.test", "activo": "on"}
        self.client.post(reverse("inventario:proveedor_nuevo"), payload)
        supplier = Proveedor.objects.get(documento="NIT-200")
        payload["nombre"] = "Proveedor Dos Editado"
        self.client.post(reverse("inventario:proveedor_editar", args=[supplier.pk]), payload)
        supplier.refresh_from_db(); self.assertEqual(supplier.nombre, "Proveedor Dos Editado")
        self.client.post(reverse("inventario:proveedor_estado", args=[supplier.pk, "desactivar"]))
        supplier.refresh_from_db(); self.assertFalse(supplier.activo)
        self.client.post(reverse("inventario:proveedor_estado", args=[supplier.pk, "activar"]))
        supplier.refresh_from_db(); self.assertTrue(supplier.activo)
        self.assertContains(self.client.get(reverse("inventario:proveedores")), "Proveedor Dos Editado")

    def test_compra_web_actualiza_stock_y_detalle_historico(self):
        response = self.client.post(reverse("inventario:compra_nueva"), {
            "proveedor": self.supplier.pk, "fecha": "2026-12-28", "observaciones": "Compra web",
            "detalles-TOTAL_FORMS": "1", "detalles-INITIAL_FORMS": "0", "detalles-MIN_NUM_FORMS": "1", "detalles-MAX_NUM_FORMS": "1000",
            "detalles-0-producto": self.product.pk, "detalles-0-cantidad": "3", "detalles-0-costo_unitario": "11.25",
        })
        purchase = Compra.objects.get(observaciones="Compra web")
        self.assertRedirects(response, reverse("inventario:compra_detalle", args=[purchase.pk]))
        self.product.refresh_from_db(); self.assertEqual(self.product.stock_actual, 13)
        detail = purchase.detalles.get()
        self.assertEqual(detail.costo_unitario, Decimal("11.25"))
        self.assertEqual(detail.subtotal, Decimal("33.75"))
        self.assertEqual(purchase.total, Decimal("33.75"))
        self.assertEqual(MovimientoInventario.objects.filter(detalle_compra=detail).count(), 1)
        self.assertEqual(detail.movimiento.tipo_movimiento, MovimientoInventario.COMPRA)

    def test_compra_con_varios_detalles_incrementa_stock_y_emite_un_movimiento_por_linea(self):
        purchase = self.purchase()
        self.product.refresh_from_db(); self.other_product.refresh_from_db()
        self.assertEqual((self.product.stock_actual, self.other_product.stock_actual), (13, 6))
        self.assertEqual(purchase.total, Decimal("51.50"))
        self.assertEqual(purchase.detalles.count(), 2)
        self.assertEqual(purchase.detalles.filter(movimiento__isnull=False).count(), 2)
        self.assertEqual(MovimientoInventario.objects.filter(detalle_compra__compra=purchase).count(), 2)

    def test_ajustes_manuales_generan_movimientos_independientes(self):
        entry = ajustar_stock(producto_id=self.product.pk, tipo_movimiento=MovimientoInventario.AJUSTE_ENTRADA, cantidad=5, motivo="Conteo físico")
        exit_ = ajustar_stock(producto_id=self.product.pk, tipo_movimiento=MovimientoInventario.AJUSTE_SALIDA, cantidad=2, motivo="Producto dañado")
        self.product.refresh_from_db(); self.assertEqual(self.product.stock_actual, 13)
        self.assertEqual((entry.tipo_movimiento, entry.cantidad, entry.motivo), (MovimientoInventario.AJUSTE_ENTRADA, 5, "Conteo físico"))
        self.assertEqual((exit_.tipo_movimiento, exit_.cantidad, exit_.motivo), (MovimientoInventario.AJUSTE_SALIDA, 2, "Producto dañado"))
        self.assertIsNone(entry.detalle_compra_id); self.assertIsNone(entry.detalle_venta_id)

    def test_ajuste_salida_no_puede_dejar_stock_negativo(self):
        with self.assertRaises(ValidationError):
            ajustar_stock(producto_id=self.product.pk, tipo_movimiento=MovimientoInventario.AJUSTE_SALIDA, cantidad=11, motivo="Error")
        self.product.refresh_from_db(); self.assertEqual(self.product.stock_actual, 10)
        self.assertFalse(MovimientoInventario.objects.exists())

    def test_venta_pendiente_no_descuenta_stock_ni_crea_movimientos(self):
        sale = self.sale(quantity=3, owner_id=self.owner.pk)
        self.product.refresh_from_db()
        self.assertEqual(sale.estado, Venta.PENDIENTE_PAGO)
        self.assertEqual(self.product.stock_actual, 10)
        self.assertFalse(MovimientoInventario.objects.filter(detalle_venta__venta=sale).exists())
        self.assertEqual(sale.propietario, self.owner)

    def test_venta_puede_omitirse_propietario_y_conserva_precio_historico(self):
        sale = self.sale(quantity=2)
        line = sale.detalles.get()
        self.assertIsNone(sale.propietario)
        self.assertEqual(line.precio_unitario, Decimal("25.00"))
        self.product.precio_venta = Decimal("30.00"); self.product.save(update_fields=["precio_venta"])
        line.refresh_from_db()
        self.assertEqual(line.precio_unitario, Decimal("25.00"))

    def test_venta_web_registra_pendiente_y_precio_historico(self):
        response = self.client.post(reverse("inventario:venta_nueva"), {
            "propietario": "", "fecha": "2026-12-28",
            "detalles-TOTAL_FORMS": "1", "detalles-INITIAL_FORMS": "0", "detalles-MIN_NUM_FORMS": "1", "detalles-MAX_NUM_FORMS": "1000",
            "detalles-0-producto": self.product.pk, "detalles-0-cantidad": "2",
        })
        sale = Venta.objects.get()
        self.assertRedirects(response, reverse("inventario:venta_detalle", args=[sale.pk]))
        self.assertEqual(sale.estado, Venta.PENDIENTE_PAGO)
        self.assertEqual(sale.detalles.get().precio_unitario, Decimal("25.00"))
        self.assertEqual(self.product.stock_actual, 10)

    def test_venta_rechaza_stock_insuficiente_al_registrar(self):
        with self.assertRaises(ValidationError): self.sale(quantity=11)
        self.assertFalse(Venta.objects.exists())
        self.assertFalse(MovimientoInventario.objects.exists())

    def test_venta_confirmada_solo_con_pago_completo_descuenta_y_mueve_una_vez(self):
        sale = self.sale(quantity=3)
        with self.assertRaises(ValidationError): confirmar_venta_pagada(venta_id=sale.pk, total_pagado=Decimal("74.99"))
        sale.refresh_from_db(); self.assertEqual(sale.estado, Venta.PENDIENTE_PAGO)
        self.assertEqual(self.product.stock_actual, 10)
        confirmed = confirmar_venta_pagada(venta_id=sale.pk, total_pagado=Decimal("75.00"))
        self.assertEqual(confirmed.estado, Venta.CONFIRMADA)
        self.product.refresh_from_db(); self.assertEqual(self.product.stock_actual, 7)
        detail = sale.detalles.get()
        self.assertEqual(MovimientoInventario.objects.filter(detalle_venta=detail).count(), 1)
        with self.assertRaises(ValidationError): confirmar_venta_pagada(venta_id=sale.pk, total_pagado=Decimal("75.00"))
        self.assertEqual(MovimientoInventario.objects.filter(detalle_venta=detail).count(), 1)

    def test_revalidacion_de_stock_al_confirmar_dos_ventas_pendientes(self):
        first = self.sale(quantity=7)
        second = self.sale(quantity=7)
        confirmar_venta_pagada(venta_id=first.pk, total_pagado=Decimal("175.00"))
        with self.assertRaises(ValidationError): confirmar_venta_pagada(venta_id=second.pk, total_pagado=Decimal("175.00"))
        second.refresh_from_db(); self.assertEqual(second.estado, Venta.PENDIENTE_PAGO)
        self.product.refresh_from_db(); self.assertEqual(self.product.stock_actual, 3)
        self.assertEqual(MovimientoInventario.objects.filter(detalle_venta__venta=second).count(), 0)

    def test_venta_confirmada_emite_un_movimiento_por_detalle(self):
        sale = registrar_venta(fecha=date(2026, 12, 28), detalles=[
            {"producto_id": self.product.pk, "cantidad": 2}, {"producto_id": self.other_product.pk, "cantidad": 1},
        ])
        confirmar_venta_pagada(venta_id=sale.pk, total_pagado=Decimal("62.50"))
        self.assertEqual(sale.detalles.filter(movimiento__isnull=False).count(), 2)
        self.assertEqual(MovimientoInventario.objects.filter(detalle_venta__venta=sale).count(), 2)

    def test_movimiento_no_acepta_detalles_de_compra_y_venta_simultaneamente(self):
        purchase = Compra.objects.create(proveedor=self.supplier, fecha=date(2026, 12, 28), total=Decimal("5"))
        purchase_detail = DetalleCompra.objects.create(compra=purchase, producto=self.product, cantidad=1, costo_unitario=Decimal("5"), subtotal=Decimal("5"))
        sale = Venta.objects.create(fecha=date(2026, 12, 28), total=Decimal("25"))
        sale_detail = DetalleVenta.objects.create(venta=sale, producto=self.product, cantidad=1, precio_unitario=Decimal("25"), subtotal=Decimal("25"))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MovimientoInventario.objects.create(producto=self.product, tipo_movimiento=MovimientoInventario.COMPRA, cantidad=1, motivo="Origen doble", detalle_compra=purchase_detail, detalle_venta=sale_detail)

    def test_historial_de_movimientos_existencias_y_venta_registrada_no_se_eliminan(self):
        purchase = self.purchase([{"producto_id": self.product.pk, "cantidad": 1, "costo_unitario": Decimal("5")}])
        sale = self.sale(quantity=1)
        self.assertContains(self.client.get(reverse("inventario:lista")), "Champú")
        self.assertContains(self.client.get(reverse("inventario:movimientos_producto", args=[self.product.pk])), "Compra #")
        with self.assertRaises(ValidationError): sale.delete()
        with self.assertRaises(ValidationError): purchase.delete()
        with self.assertRaises(ValidationError): purchase.detalles.get().movimiento.delete()

    def test_listados_y_formularios_de_operacion_se_renderizan(self):
        for name in ("inventario:productos", "inventario:categorias", "inventario:proveedores", "inventario:lista", "inventario:compras", "inventario:ventas", "inventario:compra_nueva", "inventario:venta_nueva", "inventario:ajuste_nuevo"):
            with self.subTest(url=name): self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_formularios_compra_y_venta_renderizan_fecha_iso(self):
        today = timezone.localdate()
        for name in ("inventario:compra_nueva", "inventario:venta_nueva"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, f'value="{today.isoformat()}"')
            self.assertNotContains(resp, f'value="{today:%d/%m/%Y}"')
            self.assertContains(resp, 'autocomplete="off"')

    def test_inventario_lista_ignora_categoria_unicode_y_fuera_de_rango(self):
        for bad in ("²", "³", "abc", "-1", "0", "999999999999999999999999"):
            with self.subTest(categoria=bad):
                resp = self.client.get(reverse("inventario:lista"), {"categoria": bad})
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, "Champú")
                self.assertContains(resp, "Peine")

        valid = self.client.get(reverse("inventario:lista"), {"categoria": str(self.category.pk)})
        self.assertEqual(valid.status_code, 200)
        self.assertContains(valid, "Champú")
        self.assertNotContains(valid, "Peine")

    def test_compra_y_venta_validan_formulario_y_formset_simultaneamente(self):
        compras_antes = Compra.objects.count()
        resp_compra = self.client.post(
            reverse("inventario:compra_nueva"),
            {
                "proveedor": "",
                "fecha": "",
                "observaciones": "",
                "detalles-TOTAL_FORMS": "1",
                "detalles-INITIAL_FORMS": "0",
                "detalles-MIN_NUM_FORMS": "1",
                "detalles-MAX_NUM_FORMS": "1000",
                "detalles-0-producto": str(self.product.pk),
                "detalles-0-cantidad": "0",
                "detalles-0-costo_unitario": "-5.00",
            },
        )
        self.assertEqual(resp_compra.status_code, 200)
        self.assertTrue(resp_compra.context["form"].errors)
        self.assertTrue(resp_compra.context["formset"].errors[0])
        self.assertEqual(Compra.objects.count(), compras_antes)

        ventas_antes = Venta.objects.count()
        resp_venta = self.client.post(
            reverse("inventario:venta_nueva"),
            {
                "fecha": "",
                "propietario": "",
                "detalles-TOTAL_FORMS": "1",
                "detalles-INITIAL_FORMS": "0",
                "detalles-MIN_NUM_FORMS": "1",
                "detalles-MAX_NUM_FORMS": "1000",
                "detalles-0-producto": str(self.product.pk),
                "detalles-0-cantidad": "0",
            },
        )
        self.assertEqual(resp_venta.status_code, 200)
        self.assertTrue(resp_venta.context["form"].errors)
        self.assertTrue(resp_venta.context["formset"].errors[0])
        self.assertEqual(Venta.objects.count(), ventas_antes)
