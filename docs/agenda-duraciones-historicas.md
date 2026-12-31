# Duraciones históricas de citas

La migración `agenda.0002_detallecita_duracion_estimada_minutos` agrega
`DetalleCita.duracion_estimada_minutos` como campo nullable. No contiene un
backfill: el catálogo actual no permite conocer con certeza cuánto duraba un
servicio cuando se registró una cita antigua, por lo que copiar la duración
actual inventaría un dato histórico.

Las citas creadas después de esta migración guardan en cada detalle la duración
vigente del servicio en el momento de la reserva. El total y el fin estimado de
la cita se calculan a partir de esos valores guardados; cambios posteriores al
catálogo no alteran la ocupación histórica.

Si una cita programada o atendida antigua tiene al menos un detalle sin duración,
su duración total se considera desconocida (`None`). Para evitar asignar un
horario que pudiera estar ocupado, el sistema rechaza nuevas reservas en esa
misma fecha local y muestra un mensaje para revisar la cita. La cita cancelada
no ocupa disponibilidad. No se presupone una duración ni se modifica el
historial. La revisión y eventual corrección requieren una fuente histórica
confiable y una acción administrativa explícita; hasta entonces, esas reservas
de la fecha quedan bloqueadas.

La protección de concurrencia usa un advisory lock transaccional de PostgreSQL
antes de validar y crear una cita. Así, dos solicitudes simultáneas se
serializan aunque todavía no haya una fila de cita que ambas puedan bloquear.
