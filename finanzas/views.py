from decimal import Decimal
from datetime import timedelta
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from core.permisos import requiere_permiso
from inventario.models import Venta
from .forms import AperturaCajaForm, CajaForm, CierreCajaForm, EgresoForm, PagoForm, PagoMedioFormSet, ReporteDiarioForm
from .models import Caja, CuentaPorCobrar, MovimientoCaja, Pago, SesionCaja
from .operaciones import (abrir_sesion_caja, cerrar_sesion_caja, crear_caja, registrar_egreso,
                          registrar_pago_contratacion, registrar_pago_cuenta, registrar_pago_venta,
                          saldo_por_medio, saldos_por_medio)
from .reportes import datos_reporte_diario, generar_excel_reporte, generar_pdf_reporte

@requiere_permiso("finanzas.view_cuentaporcobrar")
def cuentas_lista(request):
    state = request.GET.get("estado", "todas"); q = request.GET.get("q", "").strip()
    rows = CuentaPorCobrar.objects.select_related("contratacion__propietario", "contratacion__mascota", "contratacion__paquete", "atencion__mascota__propietario")
    if state != "todas": rows = rows.filter(estado=state)
    if q: rows = rows.filter(Q(contratacion__propietario__nombre__icontains=q) | Q(contratacion__mascota__nombre__icontains=q) | Q(contratacion__paquete__nombre__icontains=q) | Q(atencion__mascota__propietario__nombre__icontains=q) | Q(atencion__mascota__nombre__icontains=q))
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "finanzas/cuentas_lista.html", {"rows": page, "state": state, "q": q})

@requiere_permiso("finanzas.view_cuentaporcobrar")
def cuenta_detalle(request, pk):
    account = get_object_or_404(CuentaPorCobrar.objects.select_related("contratacion__propietario", "contratacion__mascota", "contratacion__paquete", "atencion__mascota__propietario").prefetch_related("pagos__detalles_medio"), pk=pk)
    return render(request, "finanzas/cuenta_detalle.html", {"account": account})

@requiere_permiso("finanzas.view_pago")
def pagos_lista(request):
    q = request.GET.get("q", "").strip()
    rows = Pago.objects.select_related("venta", "cuenta_por_cobrar__contratacion__propietario", "cuenta_por_cobrar__atencion__mascota").prefetch_related("detalles_medio")
    if q: rows = rows.filter(Q(venta__id__icontains=q) | Q(cuenta_por_cobrar__contratacion__propietario__nombre__icontains=q) | Q(cuenta_por_cobrar__atencion__mascota__propietario__nombre__icontains=q) | Q(detalles_medio__medio__icontains=q)).distinct()
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    return render(request, "finanzas/pagos_lista.html", {"rows": page, "q": q})

@requiere_permiso("finanzas.view_pago")
def pago_detalle(request, pk):
    payment = get_object_or_404(Pago.objects.select_related("venta", "cuenta_por_cobrar__contratacion", "cuenta_por_cobrar__atencion").prefetch_related("detalles_medio__movimiento_caja"), pk=pk)
    return render(request, "finanzas/pago_detalle.html", {"payment": payment})


def _payment_forms(request, *, fixed_amount=None, saldo_maximo=None):
    form = PagoForm(request.POST or None, importe_fijo=fixed_amount, saldo_maximo=saldo_maximo)
    formset = PagoMedioFormSet(request.POST or None, instance=Pago(), prefix="medios")
    if request.method == "POST":
        form_valid = form.is_valid()
        if "importe" in getattr(form, "cleaned_data", {}):
            formset.importe_pago = form.cleaned_data["importe"]
        formset_valid = formset.is_valid()
        return form, formset, form_valid and formset_valid
    return form, formset, False


def _media_values(formset):
    return [{"medio": row.cleaned_data["medio"], "importe": row.cleaned_data["importe"]} for row in formset.forms if row.cleaned_data and not row.cleaned_data.get("DELETE") and row.cleaned_data.get("medio")]

@requiere_permiso("finanzas.add_pago")
def pago_contratacion(request, pk):
    account = get_object_or_404(CuentaPorCobrar.objects.select_related("contratacion__propietario", "contratacion__mascota"), pk=pk)
    if account.estado == CuentaPorCobrar.PAGADA:
        return redirect("finanzas:cuenta_detalle", pk=account.pk)
    form, formset, forms_valid = _payment_forms(request, fixed_amount=account.saldo_pendiente, saldo_maximo=account.saldo_pendiente)
    if request.method == "POST" and forms_valid:
        try:
            payment = registrar_pago_contratacion(
                cuenta_id=account.pk, importe=form.cleaned_data["importe"], medios=_media_values(formset),
                sesion_caja_id=form.cleaned_data["sesion_caja"].pk, idempotencia=form.cleaned_data["idempotencia"],
                responsable=request.user,
            )
        except ValidationError as exc: form.add_error(None, exc.messages)
        else:
            messages.success(request, "Pago completo registrado. La contratación quedó habilitada.")
            return redirect("finanzas:pago_detalle", pk=payment.pk)
    return render(request, "finanzas/pago_form.html", {"form": form, "formset": formset, "titulo": "Pago completo de paquete", "origen": account, "tipo_origen": "contratación", "saldo": account.saldo_pendiente, "pago_completo": True})

@requiere_permiso("finanzas.add_pago")
def pago_venta(request, pk):
    sale = get_object_or_404(Venta.objects.select_related("propietario"), pk=pk)
    if sale.estado != Venta.PENDIENTE_PAGO:
        messages.info(request, "La venta ya fue confirmada.")
        return redirect("inventario:venta_detalle", pk=sale.pk)
    paid = sum(sale.pagos.values_list("importe", flat=True), start=Decimal("0.00"))
    balance = sale.total - paid
    form, formset, forms_valid = _payment_forms(request, saldo_maximo=balance)
    if request.method == "POST" and forms_valid:
        try:
            payment = registrar_pago_venta(
                venta_id=sale.pk, importe=form.cleaned_data["importe"], medios=_media_values(formset),
                sesion_caja_id=form.cleaned_data["sesion_caja"].pk, idempotencia=form.cleaned_data["idempotencia"],
                responsable=request.user,
            )
        except ValidationError as exc: form.add_error(None, exc.messages)
        else:
            sale.refresh_from_db()
            if sale.estado == Venta.CONFIRMADA: messages.success(request, "Pago completo registrado; la venta se confirmó y el inventario se actualizó.")
            else: messages.success(request, "Pago registrado; queda saldo pendiente para esta venta.")
            return redirect("finanzas:pago_detalle", pk=payment.pk)
    return render(request, "finanzas/pago_form.html", {"form": form, "formset": formset, "titulo": f"Pago de venta #{sale.pk}", "origen": sale, "tipo_origen": "venta", "saldo": balance, "pago_completo": False})


@requiere_permiso("finanzas.add_pago")
def pago_cuenta(request, pk):
    account = get_object_or_404(CuentaPorCobrar.objects.select_related("contratacion", "atencion__mascota"), pk=pk)
    if account.estado == CuentaPorCobrar.PAGADA:
        return redirect("finanzas:cuenta_detalle", pk=account.pk)
    fixed_amount = account.saldo_pendiente if account.contratacion_id else None
    form, formset, forms_valid = _payment_forms(request, fixed_amount=fixed_amount, saldo_maximo=account.saldo_pendiente)
    if request.method == "POST" and forms_valid:
        try:
            payment = registrar_pago_cuenta(cuenta_id=account.pk, importe=form.cleaned_data["importe"],
                medios=_media_values(formset), sesion_caja_id=form.cleaned_data["sesion_caja"].pk,
                idempotencia=form.cleaned_data["idempotencia"], responsable=request.user)
        except ValidationError as exc: form.add_error(None, exc.messages)
        else:
            messages.success(request, "Pago registrado para la cuenta por cobrar.")
            return redirect("finanzas:pago_detalle", pk=payment.pk)
    return render(request, "finanzas/pago_form.html", {"form": form, "formset": formset,
        "titulo": "Pago completo de paquete" if account.contratacion_id else f"Pago de atención #{account.atencion_id}",
        "origen": account, "tipo_origen": "contratación" if account.contratacion_id else "atención",
        "saldo": account.saldo_pendiente, "pago_completo": bool(account.contratacion_id)})

def _caja_inicio_context(caja_form=None):
    boxes = list(Caja.objects.all())
    for box in boxes:
        box.sesion_abierta = box.sesiones.filter(estado=SesionCaja.ABIERTA).first()
        box.ultima_sesion = box.sesiones.first()
        if box.sesion_abierta:
            box.saldo_medio = saldo_por_medio(box.sesion_abierta)
    sessions = SesionCaja.objects.select_related("caja")[:25]
    return {"boxes": boxes, "sessions": sessions, "caja_form": caja_form or CajaForm()}


@requiere_permiso("finanzas.view_sesioncaja")
def caja_inicio(request):
    return render(request, "finanzas/caja_inicio.html", _caja_inicio_context())

@requiere_permiso("finanzas.add_caja")
@require_POST
def caja_crear(request):
    form = CajaForm(request.POST)
    if form.is_valid():
        try: box = crear_caja(nombre=form.cleaned_data["nombre"])
        except ValidationError as exc: form.add_error(None, exc.messages)
        else:
            messages.success(request, "Caja creada.")
            return redirect("finanzas:caja_abrir", caja_id=box.pk)
    return render(request, "finanzas/caja_inicio.html", _caja_inicio_context(form))

@requiere_permiso("finanzas.add_sesioncaja")
def caja_abrir(request, caja_id):
    box = get_object_or_404(Caja, pk=caja_id, activa=True)
    form = AperturaCajaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try: session = abrir_sesion_caja(caja_id=box.pk, saldo_inicial=form.cleaned_data["saldo_inicial"], responsable=request.user)
        except ValidationError as exc: form.add_error(None, exc.messages)
        else:
            messages.success(request, "Caja abierta.")
            return redirect("finanzas:sesion_detalle", pk=session.pk)
    return render(request, "finanzas/caja_abrir.html", {"box": box, "form": form})

@requiere_permiso("finanzas.view_sesioncaja")
def sesion_detalle(request, pk):
    session = get_object_or_404(
        SesionCaja.objects.select_related("caja", "abierta_por", "cerrada_por")
        .prefetch_related("movimientos__detalle_pago_medio__pago", "movimientos__responsable", "arqueos"),
        pk=pk,
    )
    balances = saldo_por_medio(session)
    arqueos = list(session.arqueos.all())
    return render(request, "finanzas/sesion_detalle.html", {
        "session": session,
        "balances": balances,
        "balances_por_medio": saldos_por_medio(session),
        "arqueos": arqueos,
        "estado_arqueo": _estado_arqueo(arqueos) if arqueos else None,
    })

@requiere_permiso("finanzas.add_movimientocaja")
def egreso_nuevo(request, pk):
    session = get_object_or_404(SesionCaja.objects.select_related("caja"), pk=pk, estado=SesionCaja.ABIERTA)
    form = EgresoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            registrar_egreso(
                sesion_caja_id=session.pk, importe=form.cleaned_data["importe"],
                descripcion=form.cleaned_data["descripcion"], medio=form.cleaned_data["medio"],
                responsable=request.user,
            )
        except ValidationError as exc: form.add_error(None, exc.messages)
        else:
            messages.success(request, "Egreso registrado.")
            return redirect("finanzas:sesion_detalle", pk=session.pk)
    return render(request, "finanzas/egreso_form.html", {
        "form": form, "session": session, "balances_por_medio": saldos_por_medio(session),
    })


def _estado_arqueo(arqueos):
    differences = [row.diferencia for row in arqueos]
    faltantes = sum((abs(value) for value in differences if value < 0), Decimal("0.00"))
    sobrantes = sum((value for value in differences if value > 0), Decimal("0.00"))
    if faltantes and sobrantes:
        return "Hay faltantes y sobrantes entre medios"
    if faltantes:
        return f"Falta dinero por Bs {faltantes:.2f}"
    if sobrantes:
        return f"Sobra dinero por Bs {sobrantes:.2f}"
    return "Cuadra"


def _mensaje_cierre(session):
    arqueos = list(session.arqueos.all())
    estado = _estado_arqueo(arqueos)
    if estado == "Cuadra":
        return "Cierre registrado. La caja cuadra."
    if estado.startswith("Hay faltantes"):
        return f"Cierre registrado: {estado.lower()}; revisa el arqueo."
    return f"Cierre registrado. {estado}."


@requiere_permiso("finanzas.change_sesioncaja")
def sesion_cerrar(request, pk):
    session = get_object_or_404(SesionCaja.objects.select_related("caja"), pk=pk, estado=SesionCaja.ABIERTA)
    form = CierreCajaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        conteo = {
            medium: form.cleaned_data[f"contado_{medium.lower()}"]
            for medium, _ in Pago.MEDIOS
        }
        try:
            closed = cerrar_sesion_caja(
                sesion_id=session.pk, conteo_por_medio=conteo,
                responsable=request.user, observaciones=form.cleaned_data["observaciones"],
            )
        except ValidationError as exc: form.add_error(None, exc.messages)
        else:
            messages.success(request, _mensaje_cierre(closed))
            return redirect("finanzas:sesion_detalle", pk=closed.pk)
    expected = saldos_por_medio(session)
    return render(request, "finanzas/caja_cerrar.html", {
        "form": form, "session": session, "balances": saldo_por_medio(session),
        "expected_by_medium": expected,
    })


def _reporte_diario_form(request):
    if "fecha" not in request.GET:
        today = timezone.localdate()
        return ReporteDiarioForm(initial={"fecha": today}), today
    form = ReporteDiarioForm(request.GET)
    if not form.is_valid():
        return form, None
    return form, form.cleaned_data["fecha"]


@requiere_permiso("finanzas.view_sesioncaja")
def caja_reporte(request):
    form, fecha = _reporte_diario_form(request)
    reporte = datos_reporte_diario(fecha) if fecha else None
    return render(request, "finanzas/caja_reporte.html", {
        "form": form, "reporte": reporte,
        "fecha_anterior": fecha - timedelta(days=1) if fecha else None,
        "fecha_siguiente": fecha + timedelta(days=1) if fecha else None,
    }, status=400 if form.errors else 200)


def _export_reporte_diario(request):
    form, fecha = _reporte_diario_form(request)
    if not fecha:
        return None, HttpResponse("Selecciona una fecha válida para el reporte.", status=400)
    return datos_reporte_diario(fecha), None


@requiere_permiso("finanzas.view_sesioncaja")
def caja_reporte_pdf(request):
    reporte, error = _export_reporte_diario(request)
    if error:
        return error
    filename = f"reporte-caja-{reporte['fecha']:%Y-%m-%d}.pdf"
    response = HttpResponse(generar_pdf_reporte(reporte), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@requiere_permiso("finanzas.view_sesioncaja")
def caja_reporte_excel(request):
    reporte, error = _export_reporte_diario(request)
    if error:
        return error
    filename = f"reporte-caja-{reporte['fecha']:%Y-%m-%d}.xlsx"
    response = HttpResponse(
        generar_excel_reporte(reporte),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
