# Taller Mecánico

Aplicación Flask con PostgreSQL para gestionar clientes, vehículos, órdenes de trabajo e inventario.

## Requisitos

- Python 3.11 o superior.
- PostgreSQL y las tablas principales de la aplicación ya instaladas.
- `pg_dump` disponible en PATH para hacer respaldos.

Instala las dependencias en un entorno virtual:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Preparar el entorno

1. Copia `.env.example` a `.env` y completa los datos de conexión. Usa un usuario PostgreSQL de la aplicación con permisos mínimos, no `postgres`. Para separar permisos, configura `DB_MIGRATION_USER` y `DB_MIGRATION_PASS` con permisos de DDL para ejecutar migraciones; deja `DB_USER` y `DB_PASS` para el uso normal de la aplicación.
2. Para desarrollo local, configura `FLASK_DEBUG=1` y `SESSION_COOKIE_SECURE=0`.
3. Para cualquier despliegue real, genera una clave aleatoria de al menos 32 caracteres (por ejemplo, `python -c "import secrets; print(secrets.token_hex(32))"`), configúrala como `SECRET_KEY`, usa `FLASK_DEBUG=0` y `SESSION_COOKIE_SECURE=1`. No subas `.env` ni compartas la clave.
4. Si PostgreSQL está en otro equipo, configura `DB_SSLMODE=verify-full`, usa como `DB_HOST` un nombre DNS presente en el certificado del servidor y configura `DB_SSLROOTCERT` con la ruta al certificado de la CA. No uses `require` ni desactives la verificación para conexiones remotas. En PostgreSQL local puedes usar `DB_SSLMODE=disable`.
5. Antes de migrar una base con datos, detén la aplicación, crea un respaldo y verifica que puedes restaurarlo.
6. Ejecuta las migraciones explícitamente:

   ```powershell
   python -m flask --app app upgrade-db
   ```

7. Crea la cuenta administradora inicial. La contraseña se solicita de forma interactiva y debe tener al menos 14 caracteres:

   ```powershell
   python -m flask --app app create-admin
   ```

   Este comando permite el alta inicial de una sola cuenta. No pases la contraseña como argumento ni la guardes en el repositorio.

La aplicación rechazará solicitudes si las migraciones no están aplicadas. Tras actualizar el esquema, reinicia todos los procesos web. Cambiar o restablecer una contraseña invalida las demás sesiones del usuario.
El acceso limita a cinco intentos fallidos desde una misma dirección de red en una ventana de 15 minutos. Si la aplicación está detrás de un proxy, revisa cómo Waitress recibe la dirección remota antes de ajustar o compartir ese límite.

## Cuentas y permisos del personal

Después de crear el administrador inicial, entra al panel y selecciona **Personal** para crear y administrar varias cuentas de administradores, cajeros y mecánicos. La aplicación muestra una contraseña temporal al crear o restablecer una cuenta; entrégala al empleado por un canal seguro. El empleado debe cambiarla en su primer acceso. Desactivar una cuenta bloquea sus siguientes solicitudes, y el sistema no permite dejar el taller sin un administrador activo.

- **Administrador:** acceso completo y administración del personal.
- **Cajero:** clientes, vehículos y órdenes; puede asignar órdenes. El inventario es de solo lectura.
- **Mecánico:** solo ve las órdenes asignadas, puede consultar sus detalles y cambiar su estado. El inventario es de solo lectura.

En órdenes finalizadas, administradores y cajeros pueden imprimir un comprobante informativo con el detalle y el total calculado de trabajos y repuestos. Este documento no es una factura legal, no tiene validez fiscal ni acredita pago. La caja permite abrir una sesión única, cobrar órdenes finalizadas de forma total o parcial, registrar movimientos y cerrar con arqueo de efectivo.

La migración `004_staff_roles_and_order_assignment` agrega roles y la asignación de mecánicos a órdenes existentes y nuevas. Antes de aplicarla a una base con datos, crea y comprueba un respaldo. Luego ejecuta `python -m flask --app app upgrade-db` y reinicia el servicio web.

### Límite importante de la migración inicial

La migración `001` convierte y amplía una instalación existente. Asume que ya existen las tablas base `clientes`, `vehiculos`, `ordenes_trabajo`, `repuestos` y `detalle_orden`, con las columnas que usa la aplicación. Este repositorio no incluye el DDL original de esas tablas; por eso **no permite crear una base vacía desde cero ni garantiza compatibilidad con un esquema distinto**. Antes de ejecutar la migración en tu instalación, compara el esquema real con el de la aplicación y conserva un respaldo restaurable.

## Ejecutar

Para desarrollo local:

```powershell
python app.py
```

No uses el servidor integrado de Flask en producción. En Windows, ejecuta Waitress detrás de un proxy HTTPS que termine TLS:

```powershell
waitress-serve --listen=127.0.0.1:8000 app:app
```

No expongas Waitress directamente a Internet. Mantén HTTPS y `SESSION_COOKIE_SECURE=1`; los enlaces públicos de seguimiento son credenciales portadoras: compártelos solo con el cliente.

Si usas cuentas PostgreSQL separadas, después de la migración concede al usuario de ejecución los permisos de lectura y escritura sobre las tablas/secuencias de la aplicación, además de lectura sobre `schema_migrations`, `usuarios` e `intentos_acceso`. Usa una base dedicada al taller y revisa los permisos antes de iniciar el servicio.

## Pruebas

Ejecuta las pruebas de seguridad sin conectarte a la base real:

```powershell
python -m unittest discover -s tests -v
```

Estas pruebas verifican acceso, CSRF, limitación de intentos, permisos por rol y el contenido público del seguimiento. Antes de operar, prueba las migraciones y los flujos de datos con una copia restaurada de la base; el conjunto automatizado no reemplaza esa validación.

## Respaldos y restauración

El script `scripts\backup.ps1` lee la conexión desde `.env` y crea respaldos PostgreSQL en `backups\`. Ejecútalo manualmente o prográmalo con el Programador de tareas de Windows:

```powershell
.\scripts\backup.ps1
```

Restringe los permisos NTFS de `.env` y de `backups\` a la cuenta del servicio y a los administradores autorizados. Conserva copias fuera del equipo del taller y define una política de retención. El script no elimina respaldos antiguos.

Prueba periódicamente la restauración en una base de datos de ensayo, nunca sobre la base de producción:

```powershell
createdb taller_restore
pg_restore --clean --if-exists --no-owner --no-acl --dbname=taller_restore .\backups\NOMBRE-FECHA.dump
```

Sustituye `NOMBRE-FECHA.dump` por el archivo de respaldo que vas a verificar.

Un archivo existente no demuestra que el respaldo sea restaurable; registra el resultado y el tiempo de recuperación de esas pruebas.
