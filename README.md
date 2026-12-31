# XPET

Sistema Django con PostgreSQL para propietarios, mascotas, servicios, paquetes, contrataciones, agenda, atenciones, inventario, ventas, finanzas y caja.

## Desarrollo

1. Copia `.env.example` a `.env` y define credenciales locales.
2. Instala `requirements.txt` en un entorno virtual.
3. Inicia PostgreSQL con `docker compose up -d db` o usa el PostgreSQL local configurado en `.env`.
4. Ejecuta `.venv/bin/python manage.py migrate` y, si hace falta, crea un usuario con `.venv/bin/python manage.py createsuperuser`.
5. Ejecuta `.venv/bin/python manage.py runserver`.

El Compose de desarrollo mantiene PostgreSQL en `127.0.0.1:5444` y la web en el puerto `8000`. Para detener el entorno sin borrar datos: `docker compose stop`; no uses `down -v` si quieres conservar el volumen.

## Producción

La configuración independiente de Docker, Nginx, TLS, respaldos, restauración y actualización está en [`docs/deployment.md`](docs/deployment.md). Usa `compose.production.yaml` y una copia privada `.env.production`; no reutiliza el volumen PostgreSQL de desarrollo.

## Verificación

Antes de ejecutar pruebas, configura `DATABASE_URL` para una base PostgreSQL temporal y descartable; no apuntes el ejecutor de pruebas a una base con datos persistentes.

```sh
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test
```

Con Chromium instalado desde `requirements-dev.txt`, también se puede comprobar la interacción de pagos, egresos, arqueo y reportes financieros en escritorio, tablet y teléfono:

```sh
.venv/bin/python manage.py test finanzas.browser_tests
```

El cierre de caja conserva un arqueo por cada medio y los responsables de apertura, egreso y cierre. El reporte diario separa ventas por fecha de venta, pagos registrados por fecha del pago, ingresos/egresos por fecha del movimiento, y cuentas por cobrar por su fecha de generación. Las cuentas por cobrar no se suman a los ingresos de caja; los descuentos y anulaciones no se informan como registrados porque el modelo de ventas no los almacena. Se puede consultar por fecha y exportar a PDF o Excel.
