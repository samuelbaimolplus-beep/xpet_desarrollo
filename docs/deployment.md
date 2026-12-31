# Despliegue de XPET

La configuración de producción está separada de `compose.yaml`. El Compose de desarrollo conserva su base publicada solo en `127.0.0.1:5444`; producción usa el proyecto `xpet-production`, una base sin puerto publicado y el volumen nuevo `xpet-production-db-data`. No reutiliza ni elimina `postgres_data` ni otros volúmenes.

## Preparar el servidor

Se necesita Docker Engine con Compose v2, un dominio que resuelva al servidor y puertos TCP 80 y 443 accesibles. Configura DNS antes de emitir el certificado TLS.

1. Copia `.env.production.example` a `.env.production` y aplica `chmod 600 .env.production`.
2. Genera `DJANGO_SECRET_KEY` con:

   ```sh
   openssl rand -hex 48
   ```

   Copia la clave hexadecimal a `.env.production`. Para `POSTGRES_PASSWORD`, genera una cadena hexadecimal independiente con `openssl rand -hex 32`.

3. Sustituye `app.example.com` por el dominio real en `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` y `deploy/nginx/xpet.conf`.
4. Genera una contraseña PostgreSQL aleatoria y exclusiva para XPET. No reutilices la del entorno de desarrollo.
5. Coloca `fullchain.pem` y `privkey.pem` en `deploy/nginx/certs/`. Ese directorio está excluido de Git y de la imagen. El servidor Nginx no arranca sin ambos archivos.

El `server_name` del archivo Nginx debe coincidir con el nombre del certificado. `DJANGO_DEBUG=false`, cookies seguras y `SECURE_SSL_REDIRECT` quedan configurados por el archivo de ejemplo. HSTS permanece en `0`; actívalo solo después de comprobar HTTPS estable en el dominio y decidir el alcance de subdominios.

## Validar y arrancar

Ejecuta estos comandos desde la raíz del proyecto. Todos usan el archivo de producción explícitamente:

```sh
docker compose --env-file .env.production -f compose.production.yaml config --quiet
docker compose --env-file .env.production -f compose.production.yaml build
docker compose --env-file .env.production -f compose.production.yaml up -d
docker compose --env-file .env.production -f compose.production.yaml ps
docker compose --env-file .env.production -f compose.production.yaml logs -f db migrate web nginx
```

El orden es PostgreSQL saludable, migración única, `collectstatic`, Gunicorn saludable y Nginx. PostgreSQL no publica puertos al host. Solo Nginx publica 80/443. Los logs Django y Gunicorn van a stdout/stderr para que Docker los capture.

Comprueba redirección y HTTPS:

```sh
curl -I http://app.example.com/
curl -I https://app.example.com/accounts/login/
curl -fI https://app.example.com/static/core/app.css
```

Después, verifica inicio de sesión, navegación, formularios de propietario y mascota, agenda, atención, pago y caja desde el navegador. El static volume se comparte en modo lectura con Nginx; Django lo llena mediante `collectstatic` al arrancar.

Para detener servicios sin eliminar persistencia:

```sh
docker compose --env-file .env.production -f compose.production.yaml down
```

No agregues `-v`: elimina volúmenes. El nombre de proyecto y los volúmenes de producción son distintos a los de desarrollo.

## Actualizar

1. Haz un respaldo PostgreSQL y valida que el archivo no esté vacío.
2. Ejecuta `docker compose --env-file .env.production -f compose.production.yaml build` y luego `docker compose --env-file .env.production -f compose.production.yaml up -d`.
3. Revisa `docker compose --env-file .env.production -f compose.production.yaml ps` y los logs de `migrate`, `web` y `nginx`.
4. Ejecuta `manage.py check`, `makemigrations --check --dry-run` y las pruebas antes de construir la imagen.

El servicio `migrate` ejecuta solo migraciones Django pendientes. No recrea el volumen PostgreSQL.

## Respaldo y restauración

Los datos viven en el volumen Docker `xpet-production-db-data`. Aun así, respalda fuera del host con una política de retención y control de acceso. Crea el directorio con permisos privados y genera un archivo custom-format:

```sh
mkdir -p backups
chmod 700 backups
umask 077
docker compose --env-file .env.production -f compose.production.yaml exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "backups/xpet-$(date +%Y%m%d-%H%M%S).dump"
test -n "$(find backups -maxdepth 1 -type f -name 'xpet-*.dump' -size +0c -print -quit)"
```

Para ensayar restauración sin sobrescribir la base en uso, crea otra base y restaura allí:

```sh
docker compose --env-file .env.production -f compose.production.yaml exec -T db sh -c 'createdb -U "$POSTGRES_USER" xpet_restore'
docker compose --env-file .env.production -f compose.production.yaml exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d xpet_restore --no-owner --exit-on-error' < backups/xpet-YYYYMMDD-HHMMSS.dump
```

Valida la copia restaurada antes de planificar cualquier cambio de base activa. Estas instrucciones no ejecutan `dropdb`, `down -v` ni reemplazan el volumen existente.

## TLS y HSTS

Nginx redirige HTTP a HTTPS y permite TLS 1.2/1.3. Provisiona certificados con Certbot u otra autoridad y renueva antes de caducar; copiar los archivos al directorio montado requiere reiniciar o recargar Nginx. El proyecto no obtiene ni renueva certificados automáticamente. No actives `DJANGO_SECURE_HSTS_SECONDS` hasta confirmar dominio, HTTPS, subdominios y política de preload. HSTS puede persistir en navegadores aun después de retirar una configuración.

Después de reemplazar un certificado, recarga Nginx con:

```sh
docker compose --env-file .env.production -f compose.production.yaml exec nginx nginx -s reload
```

### Ensayo HTTPS local

El certificado autofirmado de `deploy/nginx/certs/` es solo para un ensayo local y está excluido de Git y de la imagen Docker. No lo uses en un servidor público. El archivo `compose.local-test.yaml` limita los puertos publicados a `127.0.0.1` y cambia ambos volúmenes por nombres de prueba distintos a los de producción. Añade temporalmente `127.0.0.1 app.example.com` a `/etc/hosts` para el navegador.

```sh
docker compose --env-file .env.production -p xpet-local-test \
  -f compose.production.yaml -f compose.local-test.yaml config --quiet
docker compose --env-file .env.production -p xpet-local-test \
  -f compose.production.yaml -f compose.local-test.yaml up -d --build
docker compose --env-file .env.production -p xpet-local-test \
  -f compose.production.yaml -f compose.local-test.yaml exec nginx nginx -t
curl -I --resolve app.example.com:80:127.0.0.1 http://app.example.com/
curl --fail --resolve app.example.com:443:127.0.0.1 \
  --cacert deploy/nginx/certs/fullchain.pem \
  https://app.example.com/accounts/login/
```

Al terminar, detén solo ese proyecto y conserva sus volúmenes:

```sh
docker compose --env-file .env.production -p xpet-local-test \
  -f compose.production.yaml -f compose.local-test.yaml down
```

No uses `down -v`. El ensayo usa PostgreSQL propio en `xpet-local-test-db-data`; no se conecta al volumen de producción ni al de desarrollo. HSTS permanece desactivado.

## Prueba local equivalente a producción

Se puede usar una copia local de `.env.production.example`, `DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1` y `DJANGO_CSRF_TRUSTED_ORIGINS=https://localhost`. Nginx requiere certificado: crea uno autofirmado solo para este ensayo en `deploy/nginx/certs/` y confía explícitamente en él desde el navegador de prueba. Mantén la clave y certificado fuera de Git. El ensayo debe revisar `/accounts/login/`, `/static/core/app.css`, una sesión autenticada y los formularios principales. No importes datos reales del entorno productivo.

Para una inspección visual autenticada, instala `requirements-dev.txt`, provisiona en la base de prueba una cuenta autorizada para ese ensayo y ejecuta:

```sh
PLAYWRIGHT_BROWSERS_PATH="$HOME/.cache/ms-playwright" .venv/bin/playwright install chromium
XPET_BASE_URL=https://localhost \
XPET_TEST_USERNAME='usuario-de-prueba' \
XPET_TEST_PASSWORD='contraseña-de-prueba' \
.venv/bin/python scripts/visual_audit.py
```

El script comprueba respuestas HTTP y desbordamiento horizontal en escritorio (1440 px), tablet (768 px) y teléfono (390 px), y guarda capturas en `artifacts/playwright/`. Puede incluir vistas con datos existentes configurando `XPET_CITA_ID`, `XPET_CUENTA_ID` y `XPET_SESION_CAJA_ID`. No pases secretos de producción en estas variables.

## Límites conocidos

- Un operador del servidor debe provisionar el dominio, firewall, TLS y copias fuera del host.
- El proxy Nginx debe usar el mismo dominio configurado en Django y en el certificado.
- La inspección Playwright de 21 vistas, en tres tamaños, devolvió HTTP 200 y no encontró desbordamiento horizontal. Se ejecutó contra un servidor Django efímero con SQLite y datos temporales, no contra PostgreSQL, Nginx ni HTTPS; por tanto no demuestra esos componentes ni sustituye el ensayo de despliegue. En este entorno Chromium solo arrancó con sus restricciones de sandbox deshabilitadas, así que esa ejecución sirve como inspección visual local, no como configuración que se deba copiar a producción. Ejecuta el procedimiento anterior en un host de prueba autorizado.
- La imagen Python, PostgreSQL, Nginx y dependencias Python están fijadas a versiones; el sistema base del Dockerfile todavía instala paquetes Debian al construir, por lo que para reproducibilidad bit a bit también habría que fijar repositorio/snapshot o usar digests de imágenes.
