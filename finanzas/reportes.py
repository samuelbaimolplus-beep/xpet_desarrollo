from datetime import datetime, time, timedelta
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from django.db.models import Q, Sum
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from agenda.models import Atencion
from inventario.models import Venta
from .models import CuentaPorCobrar, DetallePagoMedio, MovimientoCaja, Pago, SesionCaja


def _rango_local(fecha):
    zona = timezone.get_current_timezone()
    inicio = timezone.make_aware(datetime.combine(fecha, time.min), zona)
    fin = inicio + timedelta(days=1)
    return inicio, fin


def datos_reporte_diario(fecha):
    inicio, fin = _rango_local(fecha)
    media = list(Pago.MEDIOS)
    codigos = [codigo for codigo, _ in media]
    etiquetas = dict(media)

    sesiones = list(
        SesionCaja.objects.filter(fecha_hora_apertura__lt=fin)
        .filter(Q(fecha_hora_cierre__isnull=True) | Q(fecha_hora_cierre__gte=inicio))
        .select_related("caja")
    )
    session_ids = [session.pk for session in sesiones]
    movimientos = list(
        MovimientoCaja.objects.filter(
            sesion_id__in=session_ids, fecha__gte=inicio, fecha__lt=fin,
        ).select_related(
            "sesion__caja",
            "responsable",
            "detalle_pago_medio__pago__cuenta_por_cobrar__contratacion__paquete",
            "detalle_pago_medio__pago__cuenta_por_cobrar__atencion",
            "detalle_pago_medio__pago__venta",
        )
    )
    for movement in movimientos:
        detail = movement.detalle_pago_medio
        if detail and detail.pago.cuenta_por_cobrar_id:
            account = detail.pago.cuenta_por_cobrar
            movement.descripcion_reporte = f"{movement.descripcion} · Cuenta #{account.pk} ({account.concepto})"
        elif detail and detail.pago.venta_id:
            movement.descripcion_reporte = f"{movement.descripcion} · Venta #{detail.pago.venta_id}"
        else:
            movement.descripcion_reporte = movement.descripcion

    apertura = {codigo: Decimal("0.00") for codigo in codigos}
    for session in sesiones:
        apertura["EFECTIVO"] += session.saldo_inicial
    anteriores = MovimientoCaja.objects.filter(
        sesion_id__in=[
            session.pk for session in sesiones if session.fecha_hora_apertura < inicio
        ],
        fecha__lt=inicio,
    ).values_list("medio", "tipo_movimiento", "importe")
    for medio, tipo, importe in anteriores:
        apertura[medio] += importe if tipo == MovimientoCaja.INGRESO else -importe

    por_medio = {
        codigo: {"medio": codigo, "etiqueta": etiqueta, "apertura": apertura[codigo],
                 "pagos_registrados": Decimal("0.00"),
                 "ingresos": Decimal("0.00"), "egresos": Decimal("0.00")}
        for codigo, etiqueta in media
    }
    pagos_registrados = DetallePagoMedio.objects.filter(
        pago__fecha_pago__gte=inicio, pago__fecha_pago__lt=fin,
    ).values("medio").annotate(total=Sum("importe"))
    for row in pagos_registrados:
        por_medio[row["medio"]]["pagos_registrados"] = row["total"]
    total_pagos_registrados = sum(
        (line["pagos_registrados"] for line in por_medio.values()), Decimal("0.00")
    )
    total_ingresos = Decimal("0.00")
    total_egresos = Decimal("0.00")
    for movement in movimientos:
        line = por_medio[movement.medio]
        if movement.tipo_movimiento == MovimientoCaja.INGRESO:
            line["ingresos"] += movement.importe
            total_ingresos += movement.importe
        else:
            line["egresos"] += movement.importe
            total_egresos += movement.importe
    for line in por_medio.values():
        line["esperado"] = line["apertura"] + line["ingresos"] - line["egresos"]

    ventas = list(
        Venta.objects.filter(fecha=fecha).prefetch_related("detalles__producto").order_by("id")
    )
    productos = []
    for venta in ventas:
        for detail in venta.detalles.all():
            productos.append({
                "venta_id": venta.pk,
                "estado": venta.get_estado_display(),
                "producto": detail.producto.nombre,
                "cantidad": detail.cantidad,
                "precio_unitario": detail.precio_unitario,
                "subtotal": detail.subtotal,
            })

    atenciones = list(
        Atencion.objects.filter(fecha__gte=inicio, fecha__lt=fin)
        .select_related("sesion")
        .prefetch_related("detalles__servicio")
        .order_by("fecha", "id")
    )
    cuentas_atencion = dict(
        CuentaPorCobrar.objects.filter(atencion_id__in=[row.pk for row in atenciones])
        .values_list("atencion_id", "importe_total")
    )
    servicios = []
    for attention in atenciones:
        details = list(attention.detalles.all())
        servicios.append({
            "atencion_id": attention.pk,
            "fecha": timezone.localtime(attention.fecha),
            "servicios": ", ".join(detail.servicio.nombre for detail in details),
            "cantidad": len(details),
            "importe_sesion": cuentas_atencion.get(attention.pk, Decimal("0.00")),
            "cobertura": ", ".join(dict(detail.COBERTURAS)[detail.cobertura] for detail in details),
        })

    cuentas_acumuladas = list(
        CuentaPorCobrar.objects.filter(fecha_generacion__lte=fecha)
        .select_related("contratacion__paquete", "atencion")
        .order_by("fecha_generacion", "id")
    )
    pagos_por_cuenta = dict(
        DetallePagoMedio.objects.filter(
            pago__cuenta_por_cobrar_id__in=[account.pk for account in cuentas_acumuladas],
            pago__fecha_pago__lt=fin,
        )
        .values("pago__cuenta_por_cobrar_id")
        .annotate(total=Sum("importe"))
        .values_list("pago__cuenta_por_cobrar_id", "total")
    )
    cuentas_generadas = []
    cartera_acumulada = []
    estados_cuenta = dict(CuentaPorCobrar.ESTADOS)
    for account in cuentas_acumuladas:
        importe_pagado = min(account.importe_total, pagos_por_cuenta.get(account.pk, Decimal("0.00")))
        saldo_pendiente = max(Decimal("0.00"), account.importe_total - importe_pagado)
        estado = CuentaPorCobrar.PAGADA if saldo_pendiente == 0 else CuentaPorCobrar.PENDIENTE
        row = {
            "id": account.pk,
            "fecha_generacion": account.fecha_generacion,
            "concepto": account.concepto,
            "importe_total": account.importe_total,
            "importe_pagado": importe_pagado,
            "saldo_pendiente": saldo_pendiente,
            "estado": estados_cuenta[estado],
        }
        cartera_acumulada.append(row)
        if account.fecha_generacion == fecha:
            cuentas_generadas.append(row)

    cartera_pendiente = [row for row in cartera_acumulada if row["saldo_pendiente"] > 0]
    cartera_generada_acumulada = sum((row["importe_total"] for row in cartera_acumulada), Decimal("0.00"))
    cartera_pagada_acumulada = sum((row["importe_pagado"] for row in cartera_acumulada), Decimal("0.00"))
    cartera_saldo_pendiente_acumulado = sum((row["saldo_pendiente"] for row in cartera_acumulada), Decimal("0.00"))

    pagos_cuentas_dia = list(
        Pago.objects.filter(
            cuenta_por_cobrar__isnull=False,
            fecha_pago__gte=inicio,
            fecha_pago__lt=fin,
        )
        .select_related(
            "cuenta_por_cobrar__contratacion__paquete",
            "cuenta_por_cobrar__atencion",
        )
        .prefetch_related("detalles_medio")
        .order_by("fecha_pago", "id")
    )
    cobros_cuentas_del_dia = []
    for payment in pagos_cuentas_dia:
        account = payment.cuenta_por_cobrar
        cobros_cuentas_del_dia.append({
            "pago_id": payment.pk,
            "fecha": timezone.localtime(payment.fecha_pago),
            "cuenta_id": account.pk,
            "atencion_id": account.atencion_id,
            "concepto": account.concepto,
            "fecha_generacion_cuenta": account.fecha_generacion,
            "medios": ", ".join(
                f"{etiquetas[detail.medio]} Bs {detail.importe:.2f}"
                for detail in payment.detalles_medio.all()
            ),
            "importe": payment.importe,
        })
    cobros_cuentas_del_dia_total = sum((row["importe"] for row in cobros_cuentas_del_dia), Decimal("0.00"))

    gross_sales = sum((sale.total for sale in ventas), Decimal("0.00"))
    service_total = sum((row["importe_sesion"] for row in servicios), Decimal("0.00"))
    receivable_total = sum((row["importe_total"] for row in cuentas_generadas), Decimal("0.00"))
    receivable_paid = sum((row["importe_pagado"] for row in cuentas_generadas), Decimal("0.00"))
    ticket_average = (
        (gross_sales / len(ventas)).quantize(Decimal("0.01"))
        if ventas else None
    )
    operations = len(ventas) + len(atenciones)

    return {
        "fecha": fecha,
        "sesiones": sesiones,
        "movimientos": movimientos,
        "por_medio": list(por_medio.values()),
        "total_apertura": sum(apertura.values(), Decimal("0.00")),
        "total_pagos_registrados": total_pagos_registrados,
        "total_ingresos": total_ingresos,
        "total_egresos": total_egresos,
        "saldo_esperado": sum(
            (line["esperado"] for line in por_medio.values()), Decimal("0.00")
        ),
        "ventas": ventas,
        "productos": productos,
        "ventas_brutas": gross_sales,
        "descuentos": Decimal("0.00"),
        "ventas_netas": gross_sales,
        "ticket_promedio": ticket_average,
        "atenciones": servicios,
        "servicios_acordados": service_total,
        "operaciones": operations,
        "cuentas": cuentas_generadas,
        "cuentas_generadas_total": receivable_total,
        "cuentas_pagadas_hasta_fecha": receivable_paid,
        "cuentas_saldo_pendiente": sum(
            (account["saldo_pendiente"] for account in cuentas_generadas), Decimal("0.00")
        ),
        "cartera_acumulada": cartera_acumulada,
        "cartera_pendiente": cartera_pendiente,
        "cartera_generada_acumulada": cartera_generada_acumulada,
        "cartera_pagada_acumulada": cartera_pagada_acumulada,
        "cartera_saldo_pendiente_acumulado": cartera_saldo_pendiente_acumulado,
        "cobros_cuentas_del_dia": cobros_cuentas_del_dia,
        "cobros_cuentas_del_dia_total": cobros_cuentas_del_dia_total,
        "descuentos_registrados": False,
        "anulaciones_registradas": False,
        "etiquetas_medios": etiquetas,
    }


def _safe_spreadsheet_text(value):
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def generar_excel_reporte(reporte):
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Resumen"
    summary.append(["Reporte diario de caja", reporte["fecha"].isoformat()])
    summary.append(["Saldo de apertura", float(reporte["total_apertura"])])
    summary.append(["Ventas brutas de productos", float(reporte["ventas_brutas"])])
    summary.append(["Descuentos registrados", float(reporte["descuentos"])])
    summary.append(["Ventas netas de productos", float(reporte["ventas_netas"])])
    summary.append(["Operaciones (ventas + atenciones)", reporte["operaciones"]])
    summary.append(["Ticket promedio de productos", float(reporte["ticket_promedio"]) if reporte["ticket_promedio"] is not None else None])
    summary.append(["Servicios acordados en atenciones", float(reporte["servicios_acordados"])])
    summary.append(["Pagos registrados", float(reporte["total_pagos_registrados"])])
    summary.append(["Ingresos efectivamente recibidos", float(reporte["total_ingresos"])])
    summary.append(["Egresos", float(reporte["total_egresos"])])
    summary.append(["Saldo esperado", float(reporte["saldo_esperado"])])
    summary.append(["Cuentas por cobrar generadas en esta fecha (no son efectivo)", float(reporte["cuentas_generadas_total"])])
    summary.append(["Pagos recibidos de cuentas generadas hoy", float(reporte["cuentas_pagadas_hasta_fecha"])])
    summary.append(["Saldo pendiente de cuentas generadas hoy", float(reporte["cuentas_saldo_pendiente"])])
    summary.append(["Cartera acumulada generada hasta la fecha (no es efectivo)", float(reporte["cartera_generada_acumulada"])])
    summary.append(["Cartera pagada acumulada hasta la fecha", float(reporte["cartera_pagada_acumulada"])])
    summary.append(["Cartera pendiente acumulada a esta fecha (no es efectivo)", float(reporte["cartera_saldo_pendiente_acumulado"])])
    summary.append(["Cobros del día sobre cuentas por cobrar (informativo, ya en ingresos)", float(reporte["cobros_cuentas_del_dia_total"])])

    media = workbook.create_sheet("Medios")
    media.append(["Medio", "Saldo apertura", "Pagos registrados", "Ingresos recibidos", "Egresos", "Saldo esperado"])
    for line in reporte["por_medio"]:
        media.append([
            line["etiqueta"], float(line["apertura"]), float(line["pagos_registrados"]),
            float(line["ingresos"]), float(line["egresos"]), float(line["esperado"]),
        ])

    sales = workbook.create_sheet("Productos vendidos")
    sales.append(["Venta", "Estado", "Producto", "Cantidad", "Precio unitario", "Subtotal"])
    for row in reporte["productos"]:
        sales.append([row["venta_id"], row["estado"], _safe_spreadsheet_text(row["producto"]), row["cantidad"], float(row["precio_unitario"]), float(row["subtotal"])])

    services = workbook.create_sheet("Servicios realizados")
    services.append(["Atención", "Fecha y hora", "Servicios", "Cantidad", "Cobertura", "Importe acordado por sesión"])
    for row in reporte["atenciones"]:
        services.append([
            row["atencion_id"], row["fecha"].strftime("%d/%m/%Y %H:%M"),
            _safe_spreadsheet_text(row["servicios"]), row["cantidad"],
            _safe_spreadsheet_text(row["cobertura"]), float(row["importe_sesion"]),
        ])

    receivables = workbook.create_sheet("Cuentas por cobrar")
    receivables.append(["Cuenta", "Origen", "Importe total", "Importe pagado", "Saldo pendiente", "Estado"])
    for row in reporte["cuentas"]:
        receivables.append([
            row["id"], _safe_spreadsheet_text(row["concepto"]), float(row["importe_total"]),
            float(row["importe_pagado"]), float(row["saldo_pendiente"]), row["estado"],
        ])

    portfolio = workbook.create_sheet("Cartera pendiente")
    portfolio.append(["Cuenta", "Fecha generación", "Origen", "Importe total", "Pagado acumulado", "Saldo pendiente", "Estado"])
    for row in reporte["cartera_pendiente"]:
        portfolio.append([
            row["id"], row["fecha_generacion"].strftime("%d/%m/%Y"),
            _safe_spreadsheet_text(row["concepto"]), float(row["importe_total"]),
            float(row["importe_pagado"]), float(row["saldo_pendiente"]), row["estado"],
        ])

    collections = workbook.create_sheet("Cobros del día")
    collections.append(["Pago", "Fecha y hora", "Cuenta", "Origen", "Fecha cuenta", "Medios", "Importe"])
    for row in reporte["cobros_cuentas_del_dia"]:
        collections.append([
            row["pago_id"], row["fecha"].strftime("%d/%m/%Y %H:%M"), row["cuenta_id"],
            _safe_spreadsheet_text(row["concepto"]), row["fecha_generacion_cuenta"].strftime("%d/%m/%Y"),
            _safe_spreadsheet_text(row["medios"]), float(row["importe"]),
        ])

    movements = workbook.create_sheet("Movimientos")
    movements.append(["Fecha y hora", "Caja", "Sesión", "Tipo", "Descripción", "Medio", "Importe"])
    for row in reporte["movimientos"]:
        movements.append([
            timezone.localtime(row.fecha).strftime("%d/%m/%Y %H:%M"),
            _safe_spreadsheet_text(row.sesion.caja.nombre), row.sesion_id,
            row.get_tipo_movimiento_display(), _safe_spreadsheet_text(row.descripcion_reporte),
            row.get_medio_display(), float(row.importe),
        ])

    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="176B5B")
        for column in sheet.columns:
            width = min(max(max(len(str(cell.value or "")) for cell in column) + 2, 12), 48)
            sheet.column_dimensions[column[0].column_letter].width = width

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def generar_pdf_reporte(reporte):
    output = BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=landscape(A4), rightMargin=12 * mm, leftMargin=12 * mm,
        topMargin=12 * mm, bottomMargin=12 * mm,
    )
    styles = getSampleStyleSheet()
    story = [
        Paragraph(f"Reporte diario de caja · {reporte['fecha']:%d/%m/%Y}", styles["Title"]),
        Paragraph(
            "Las ventas y cuentas por cobrar se muestran separadas de los ingresos realmente recibidos.",
            styles["BodyText"],
        ),
        Spacer(1, 5 * mm),
    ]
    summary_rows = [
        ["Saldo de apertura", f"Bs {reporte['total_apertura']:.2f}"],
        ["Ventas brutas de productos", f"Bs {reporte['ventas_brutas']:.2f}"],
        ["Descuentos registrados", f"Bs {reporte['descuentos']:.2f}"],
        ["Ventas netas de productos", f"Bs {reporte['ventas_netas']:.2f}"],
        ["Operaciones (ventas + atenciones)", str(reporte["operaciones"])],
        ["Ticket promedio de productos", f"Bs {reporte['ticket_promedio']:.2f}" if reporte["ticket_promedio"] is not None else "No corresponde"],
        ["Servicios acordados en atenciones", f"Bs {reporte['servicios_acordados']:.2f}"],
        ["Pagos registrados", f"Bs {reporte['total_pagos_registrados']:.2f}"],
        ["Ingresos efectivamente recibidos", f"Bs {reporte['total_ingresos']:.2f}"],
        ["Egresos", f"Bs {reporte['total_egresos']:.2f}"],
        ["Saldo esperado", f"Bs {reporte['saldo_esperado']:.2f}"],
        ["Cuentas por cobrar generadas en esta fecha (no son efectivo)", f"Bs {reporte['cuentas_generadas_total']:.2f}"],
        ["Pagos recibidos de cuentas generadas hoy", f"Bs {reporte['cuentas_pagadas_hasta_fecha']:.2f}"],
        ["Saldo pendiente de cuentas generadas hoy", f"Bs {reporte['cuentas_saldo_pendiente']:.2f}"],
        ["Cartera acumulada generada hasta la fecha (no es efectivo)", f"Bs {reporte['cartera_generada_acumulada']:.2f}"],
        ["Cartera pagada acumulada hasta la fecha", f"Bs {reporte['cartera_pagada_acumulada']:.2f}"],
        ["Cartera pendiente acumulada a esta fecha (no es efectivo)", f"Bs {reporte['cartera_saldo_pendiente_acumulado']:.2f}"],
        ["Cobros del día sobre cuentas por cobrar (informativo)", f"Bs {reporte['cobros_cuentas_del_dia_total']:.2f}"],
    ]
    summary_table = Table([["Resumen", "Importe"]] + summary_rows, colWidths=[100 * mm, 55 * mm])
    summary_table.setStyle(_pdf_table_style())
    story.extend([summary_table, Spacer(1, 5 * mm)])

    methods = [["Medio", "Saldo apertura", "Pagos registrados", "Ingresos", "Egresos", "Saldo esperado"]]
    methods.extend([
        [line["etiqueta"], f"Bs {line['apertura']:.2f}", f"Bs {line['pagos_registrados']:.2f}",
         f"Bs {line['ingresos']:.2f}", f"Bs {line['egresos']:.2f}", f"Bs {line['esperado']:.2f}"]
        for line in reporte["por_medio"]
    ])
    method_table = Table(methods, repeatRows=1)
    method_table.setStyle(_pdf_table_style())
    story.extend([Paragraph("Dinero por medio de pago", styles["Heading2"]), method_table, Spacer(1, 5 * mm)])

    product_rows = [["Venta", "Estado", "Producto", "Cantidad", "Precio unitario", "Subtotal"]]
    product_rows.extend([
        [str(row["venta_id"]), row["estado"], Paragraph(escape(row["producto"]), styles["BodyText"]),
         str(row["cantidad"]), f"Bs {row['precio_unitario']:.2f}", f"Bs {row['subtotal']:.2f}"]
        for row in reporte["productos"]
    ])
    if len(product_rows) == 1:
        product_rows.append(["-", "Sin ventas", "-", "-", "-", "-"])
    product_table = Table(product_rows, repeatRows=1)
    product_table.setStyle(_pdf_table_style())
    story.extend([Paragraph("Productos vendidos", styles["Heading2"]), product_table, Spacer(1, 5 * mm)])

    service_rows = [["Atención", "Fecha", "Servicios", "Cantidad", "Cobertura", "Importe sesión"]]
    service_rows.extend([
        [str(row["atencion_id"]), row["fecha"].strftime("%d/%m/%Y %H:%M"),
         Paragraph(escape(row["servicios"]), styles["BodyText"]), str(row["cantidad"]),
         Paragraph(escape(row["cobertura"]), styles["BodyText"]), f"Bs {row['importe_sesion']:.2f}"]
        for row in reporte["atenciones"]
    ])
    if len(service_rows) == 1:
        service_rows.append(["-", "-", "Sin atenciones", "-", "-", "-"])
    service_table = Table(service_rows, repeatRows=1)
    service_table.setStyle(_pdf_table_style())
    story.extend([Paragraph("Servicios realizados", styles["Heading2"]), service_table, Spacer(1, 5 * mm)])

    receivable_rows = [["Cuenta", "Origen", "Total", "Pagado", "Pendiente", "Estado"]]
    receivable_rows.extend([
        [str(row["id"]), Paragraph(escape(row["concepto"]), styles["BodyText"]),
         f"Bs {row['importe_total']:.2f}", f"Bs {row['importe_pagado']:.2f}",
         f"Bs {row['saldo_pendiente']:.2f}", row["estado"]]
        for row in reporte["cuentas"]
    ])
    if len(receivable_rows) == 1:
        receivable_rows.append(["-", "Sin cuentas generadas", "-", "-", "-", "-"])
    receivable_table = Table(receivable_rows, repeatRows=1)
    receivable_table.setStyle(_pdf_table_style())
    story.extend([Paragraph("Cuentas por cobrar generadas en esta fecha (no son dinero recibido)", styles["Heading2"]), receivable_table])

    portfolio_rows = [["Cuenta", "Generada", "Origen", "Total", "Pagado acum.", "Pendiente", "Estado"]]
    portfolio_rows.extend([
        [
            str(row["id"]), row["fecha_generacion"].strftime("%d/%m/%Y"),
            Paragraph(escape(row["concepto"]), styles["BodyText"]),
            f"Bs {row['importe_total']:.2f}", f"Bs {row['importe_pagado']:.2f}",
            f"Bs {row['saldo_pendiente']:.2f}", row["estado"],
        ]
        for row in reporte["cartera_pendiente"]
    ])
    if len(portfolio_rows) == 1:
        portfolio_rows.append(["-", "-", "Sin cartera pendiente", "-", "-", "-", "-"])
    portfolio_table = Table(portfolio_rows, repeatRows=1)
    portfolio_table.setStyle(_pdf_table_style())
    story.extend([
        Spacer(1, 5 * mm),
        Paragraph("Cartera pendiente acumulada a esta fecha (no es dinero disponible)", styles["Heading2"]),
        portfolio_table,
    ])

    collection_rows = [["Pago", "Fecha y hora", "Cuenta", "Origen", "Medios", "Importe"]]
    collection_rows.extend([
        [
            f"#{row['pago_id']}", row["fecha"].strftime("%d/%m/%Y %H:%M"),
            f"#{row['cuenta_id']}", Paragraph(escape(row["concepto"]), styles["BodyText"]),
            Paragraph(escape(row["medios"]), styles["BodyText"]), f"Bs {row['importe']:.2f}",
        ]
        for row in reporte["cobros_cuentas_del_dia"]
    ])
    if len(collection_rows) == 1:
        collection_rows.append(["-", "-", "-", "Sin cobros de cuentas en esta fecha", "-", "-"])
    collection_table = Table(collection_rows, repeatRows=1)
    collection_table.setStyle(_pdf_table_style())
    story.extend([
        Spacer(1, 5 * mm),
        Paragraph("Cobros del día sobre cuentas por cobrar (informativo · incluidos en ingresos)", styles["Heading2"]),
        collection_table,
    ])

    movement_rows = [["Fecha y hora", "Caja / sesión", "Tipo", "Descripción", "Medio", "Importe"]]
    movement_rows.extend([
        [
            timezone.localtime(row.fecha).strftime("%d/%m/%Y %H:%M"),
            Paragraph(escape(f"{row.sesion.caja.nombre} · #{row.sesion_id}"), styles["BodyText"]),
            row.get_tipo_movimiento_display(),
            Paragraph(escape(row.descripcion_reporte), styles["BodyText"]),
            row.get_medio_display(), f"Bs {row.importe:.2f}",
        ]
        for row in reporte["movimientos"]
    ])
    if len(movement_rows) == 1:
        movement_rows.append(["-", "-", "Sin movimientos", "-", "-", "-"])
    movement_table = Table(movement_rows, repeatRows=1)
    movement_table.setStyle(_pdf_table_style())
    story.extend([
        Spacer(1, 5 * mm),
        Paragraph("Movimientos de caja", styles["Heading2"]),
        movement_table,
    ])

    document.build(story)
    return output.getvalue()


def _pdf_table_style():
    return TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#176B5B")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("LEADING", (0, 0), (-1, -1), 10),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#C8D6D3")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F7F5")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ])
