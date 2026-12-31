from django.core.management.base import BaseCommand

from core.roles import asegurar_roles


class Command(BaseCommand):
    help = "Crea o actualiza los grupos y permisos nativos de XPET (Administrador, Operador, Contabilidad)."

    def handle(self, *args, **options):
        grupos = asegurar_roles()
        for nombre, grupo in grupos.items():
            total = grupo.permissions.count()
            self.stdout.write(
                self.style.SUCCESS(f"Rol '{nombre}' configurado con {total} permisos.")
            )
