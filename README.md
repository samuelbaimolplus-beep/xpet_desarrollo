# XPET

Sistema web en Django 5.2 y PostgreSQL 17 para la gestión integral de un spa canino: propietarios, mascotas, servicios, promociones, paquetes, contrataciones, sesiones, agenda, atenciones, inventario, compras, ventas, cuentas por cobrar, pagos, caja y control de acceso basado en roles (RBAC).

---

## Arquitectura actual

- **Backend:** Django 5.2.20 (`config/settings.py`, `config/urls.py`) con separación por capas (`models.py`, `operaciones.py`, `forms.py`, `views.py`, `reportes.py`).
- **Base de datos:** PostgreSQL 17 con restricciones de integridad referencial (`on_delete=PROTECT`, `CheckConstraint`, `UniqueConstraint`), transacciones atómicas y bloqueos de concurrencia (`select_for_update`, `pg_advisory_xact_lock`).
- **Servidor WSGI y proxy:** Gunicorn + Nginx con TLS (`compose.production.yaml`, `deploy/nginx/xpet.conf`).
- **Frontend y estáticos:** Bootstrap 5.3.3 empaquetado localmente en `core/static/core/vendor/bootstrap/5.3.3/` (sin dependencia de CDN) y `ManifestStaticFilesStorage` en producción (`DEBUG=False`).
- **Exportaciones:** Reportes diarios de caja en PDF (`reportlab`) y Excel (`openpyxl`).

### Aplicaciones Django

| App | Responsabilidad |
|---|---|
| `core` | Autenticación, panel principal adaptado por rol, gestión de usuarios (`/usuarios/`), definición centralizada de roles (`core/roles.py`), decoradores de permisos (`core/permisos.py`) y comando `configurar_roles`. |
| `propietarios` | Registro y desactivación lógica de propietarios y mascotas. |
| `servicios` | Catálogo de servicios, promociones, paquetes (`SEMANAL` / `QUINCENAL`), contrataciones y sesiones. |
| `agenda` | Agenda diaria/semanal/lista, verificación de disponibilidad en tiempo real (margen de 5 min), cancelaciones y atenciones clínicas con evaluación de ingreso. |
| `inventario` | Categorías, proveedores, productos, existencias, kardex inmutable (`MovimientoInventario`), ajustes, compras y ventas. |
| `finanzas` | Cuentas por cobrar, pagos parciales y divididos por medio, cajas físicas, sesiones de caja, egresos, arqueos por medio y reporte diario histórico (HTML, PDF y Excel). |

---

## Roles y permisos (RBAC)

XPET utiliza exclusivamente grupos y permisos nativos de Django (`django.contrib.auth.models.Group` y `Permission`) con denegación por defecto (`HTTP 403` para usuarios autenticados sin rol):

- **Administrador (54 permisos):** acceso completo a todos los módulos, gestión de usuarios y roles (`/usuarios/`) y creación de cajas físicas (`finanzas.add_caja`). Un Administrador no superusuario no puede editar ni desactivar cuentas `is_superuser=True`.
- **Operador (49 permisos):** operación diaria completa (propietarios, mascotas, servicios, promociones, paquetes, contrataciones, agenda, atenciones, inventario, compras, ventas, cobros, pagos y apertura/egresos/cierre de cajas existentes). Sin acceso a `/usuarios/` ni creación de cajas físicas.
- **Contabilidad (11 permisos, solo lectura):** consulta de cuentas por cobrar, pagos, caja, arqueos, reportes diarios (PDF/Excel) y trazabilidad de ventas, compras, atenciones y contrataciones. Sin permisos de escritura ni gestión de usuarios.
- **Superusuario (`is_superuser=True`):** conserva acceso administrativo total.

### Provisión de roles

Ejecutar el comando idempotente después de las migraciones:

```sh
.venv/bin/python manage.py configurar_roles
```

El comando crea o sincroniza los tres grupos y sus permisos sin modificar ni crear usuarios.

---

## Configuración y variables de entorno

Copia `.env.example` a `.env` (desarrollo) o `.env.production.example` a `.env.production` (producción/pruebas locales) sin versionar credenciales reales:

- `DJANGO_DEBUG`: `true` en desarrollo, `false` en producción.
- `DJANGO_SECRET_KEY`: clave única obligatoria cuando `DJANGO_DEBUG=false`.
- `DJANGO_ALLOWED_HOSTS`: dominios permitidos separados por coma (también utilizado dinámicamente por el healthcheck de `web` en `compose.production.yaml`).
- `DJANGO_CSRF_TRUSTED_ORIGINS`: orígenes HTTPS confiables separados por coma.
- `DATABASE_URL` o `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT`: conexión a PostgreSQL.
- `DJANGO_DB_CONN_MAX_AGE`: duración máxima de reutilización de conexiones PostgreSQL en segundos (por defecto `60`, con `CONN_HEALTH_CHECKS=True` en ambos modos de conexión).
- `DJANGO_SECURE_SSL_REDIRECT`, `DJANGO_SECURE_HSTS_SECONDS`, `DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS`, `DJANGO_SECURE_HSTS_PRELOAD`, `DJANGO_LOG_LEVEL`: endurecimiento HTTPS y nivel de logs.

---

## Ejecución local

1. Copia `.env.example` a `.env` y define tus variables locales.
2. Instala dependencias en un entorno virtual:
   ```sh
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
3. Inicia PostgreSQL con Docker (`127.0.0.1:5444`) o usa tu instancia local:
   ```sh
   docker compose up -d db
   ```
4. Aplica migraciones, configura los roles y crea un superusuario inicial:
   ```sh
   .venv/bin/python manage.py migrate
   .venv/bin/python manage.py configurar_roles
   .venv/bin/python manage.py createsuperuser
   ```
5. Inicia el servidor de desarrollo:
   ```sh
   .venv/bin/python manage.py runserver
   ```

Para detener el entorno de desarrollo sin borrar datos: `docker compose stop` (no usar `down -v`).

---

## Docker y producción

La guía completa de despliegue con Docker Compose (`compose.production.yaml`), Nginx, TLS, respaldos `pg_dump -Fc`, restauración y actualización está en [`docs/deployment.md`](docs/deployment.md).

En producción (`DJANGO_DEBUG=false`), `web` ejecuta `python manage.py collectstatic --noinput` generando los archivos hasheados y `staticfiles.json` mediante `ManifestStaticFilesStorage` antes de iniciar Gunicorn.

---

## Pruebas y verificación

Las pruebas automatizadas deben ejecutarse siempre contra una base PostgreSQL temporal y descartable (nunca contra datos persistentes):

```sh
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test
```

Con Playwright y Chromium instalados desde `requirements-dev.txt`, ejecuta la suite completa de navegador:

```sh
.venv/bin/python manage.py test core.browser_tests agenda.browser_tests finanzas.browser_tests propietarios.browser_tests -v 2
```
