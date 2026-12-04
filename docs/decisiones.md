# Especificación: publicar grabaciones de Zoom en Classroom

Script en Python que corre en el PC de quien dicta el curso. Espera a que Zoom convierta la grabación (o la baja de la nube de Zoom), sube el MP4 a una carpeta de Drive, publica el material en Classroom, avisa por correo y limpia lo local.

## Decisiones de diseño

- Script local con las API de Drive, Classroom y Gmail, sin servicios intermedios (Zapier, Make). Motivo: es gratis, no depende de un navegador abierto y aguanta archivos de varios GB.
- Formato en Classroom: el material se titula `Clase D Mes` (por ejemplo, `Clase 17 Noviembre`), no lleva descripción, va en el tema `tema` de `config.json` y adjunta el video desde Drive.
- Los sábados puede haber dos clases (mañana y tarde). Van en una sola publicación con dos videos: `Clase D Mes Mañana.mp4` y `Clase D Mes Tarde.mp4`.
- Los avisos llegan por correo a `correo_avisos`, enviados desde la misma cuenta que publica (permiso `gmail.send`).
- Requisitos: Windows, Python 3.12 y FFmpeg (`ffprobe` y `ffmpeg` en el PATH).

## Historias y criterios de aceptación

**H1. Detectar una grabación terminada**
- Una carpeta de Zoom cuenta como lista solo si:
  - tiene al menos un `.mp4`;
  - no queda ningún `.tmp` ni ningún `.zoom` (un `.zoom` que sobró se ignora si todos los MP4 son posteriores a él y están completos);
  - ningún archivo de la carpeta cambió en los últimos 2 minutos;
  - `ffprobe` lee la duración del MP4 sin error y `ffmpeg` decodifica sus últimos 15 segundos sin error (un MP4 cortado puede reportar la duración completa).
- Si falla una condición, la carpeta no se toca y se revisa en la siguiente pasada.

**H2. Retomar una conversión que quedó a medias**
- Una conversión está atascada si hay un `.zoom` sin MP4 válido y su `.tmp` lleva quieto 30 minutos con Zoom cerrado, o 3 horas aunque Zoom siga abierto (por ejemplo, se apagó el PC a mitad de la conversión).
- El script relanza la conversión abriendo el `.zoom` (equivale a darle doble clic). Entre dos relanzamientos pasan al menos 30 minutos.
- Si tras 2 intentos sigue sin MP4 válido, avisa que hay que abrirla a mano. No borra nada.
- Un MP4 dañado cuenta como conversión a medias y el `.zoom` original se conserva.

**H3. Agrupar por clase**
- La fecha y la hora salen del nombre de la carpeta de Zoom (`2026-11-17 18.16.29 ...`).
- Solo se publican las grabaciones que empiezan dentro de `horario_clases`. Las demás (una reunión, un domingo) se quedan en local y generan un aviso: así no se publica a los estudiantes una grabación que no es de clase.
- Las grabaciones de menos de 10 minutos no se publican; se avisa y se dejan en local.
- De lunes a viernes, todas las grabaciones del día van en una publicación. Si Zoom partió la clase en varias carpetas, los videos se nombran `Clase D Mes (parte 1).mp4`, `(parte 2)`, etc.
- Sábado: lo que empieza antes de las 13:00 es `Mañana` y lo que empieza desde las 13:00 es `Tarde` (13:00 y no 12:00, para que una mañana que se alarga no termine como «Tarde»). El script espera las dos partes; si a las 23:00 solo hay una, publica esa y avisa.
- Una parte que llega cuando la clase ya está publicada sale en una publicación aparte (`Clase D Mes Tarde`, `Clase D Mes (parte N)` o `(continuación)`), sin repetir títulos ni nombres en Drive.

**H4. Subir a Drive sin duplicar**
- La subida es reanudable, con hasta 5 reintentos espaciados. Si se agotan, la siguiente pasada la empieza de nuevo.
- Antes de subir, busca en la carpeta un archivo con el mismo nombre; si su MD5 coincide con el local, no lo sube otra vez.
- Después de subir, compara el MD5 de Drive con el local. Si no coinciden, borra la copia de Drive y vuelve a subir.
- Si el Drive está lleno, el aviso lo dice.

**H5. Publicar en Classroom sin duplicar**
- Antes de crear un material, también el de una parte que llega tarde, busca uno con el mismo título en el tema, creado desde la víspera de la clase (los títulos no llevan año). Si tiene los mismos videos, lo creó el script en una pasada que se cortó y lo adopta; si no (por ejemplo, publicado a mano), no crea otro, avisa y no borra en local las carpetas de esos videos. Lo que ya estaba publicado por el script se sigue verificando y limpiando.
- Si Drive aún no reporta la huella de un video recién subido, se guarda su id sin verificar y la siguiente pasada lo verifica por id, sin subirlo otra vez.
- Si el tema de `config.json` no existe en el curso, no sube ni publica nada y avisa una vez.
- Después de crearlo, lo vuelve a leer y confirma que está publicado, en el tema correcto y con todos los videos.
- Si falla (red, servidor o cuota), el video se queda en Drive y se reintenta en la siguiente pasada; al tercer fallo, avisa con el error.
- Si alguien borra la publicación en Classroom, no la vuelve a crear, no borra nada en local y avisa.
- Si el permiso de Google venció o se revocó, avisa una vez con el comando `--autorizar` y no hace nada más hasta que se autorice de nuevo. `--autorizar` siempre pide un permiso nuevo, aunque haya uno guardado.

**H6. Limpiar lo local solo cuando todo está confirmado**
- La carpeta local de una clase va a la papelera de Windows (recuperable) solo si cada uno de sus videos tiene el MD5 verificado en Drive y está en una publicación confirmada.
- Si falla cualquier paso anterior, no se borra nada.

**H7. Estado y avisos**
- `estado.json` guarda el avance por clase y por video (ids de Drive y de Classroom, verificaciones, carpetas limpiadas), así que cada pasada retoma donde quedó la anterior sin repetir ni perder nada.
- Cada pasada deja una línea en `registro.log` (rotativo).
- Hay un correo cuando se publica una clase y otro cuando algo necesita atención. Cada aviso se manda una sola vez. Si el correo falla, se muestra un aviso de Windows.

**H8. Cuándo corre**
- Una tarea programada de Windows corre el script cada 10 minutos en las horas que siguen a las clases y al iniciar sesión (para ponerse al día si el PC estuvo apagado). `scripts/instalar_tarea.ps1` la crea con la ventana diaria, una opcional de sábado, el Python y la configuración que se le indiquen, y revisa antes que Python sea 3.12 o posterior y tenga las dependencias.
- Solo una copia corre a la vez (archivo de bloqueo `.cerrojo`).
- Antes de cada pasada valida `config.json` (valores de ejemplo, horario, `nube_desde`); si algo falla, sale con código 2 y un aviso de Windows. Si `estado.json` está dañado, no hace nada y avisa, para no repetir publicaciones. Esos dos avisos de Windows salen una vez por mensaje, no cada 10 minutos, y `estado.json` se escribe con `fsync` para que un apagón no lo deje vacío.
- Una carpeta `(nube)` que no está registrada en el estado (por ejemplo, porque falló un movimiento) no se publica.

**H9. Seguridad**
- Permisos de Google: Drive completo (`drive`), materiales de Classroom, lectura de los temas de Classroom y envío de correo (`gmail.send`). Se usa `drive` y no `drive.file` porque con `drive.file` el script no puede subir a una carpeta que no creó él.
- Las credenciales viven en `secretos/`, que no se versiona. `--autorizar` no escribe la URL ni el código de Google en `registro.log`.
- La app OAuth se pasa a «producción» para que el permiso no venza cada 7 días. Al ser de uso propio y no verificada, Google muestra una advertencia al autorizar.
- El token de Zoom solo se envía por https a `zoom.us` o a un subdominio de `zoom.us`; cualquier otra URL se rechaza. Las redirecciones se siguen a mano (hasta 5) y el token no viaja a un destino fuera de `zoom.us`.
- Lo que responde Zoom en un error solo va a `registro.log`, no a los correos; de los errores de Google, el correo lleva como mucho 300 caracteres.
- Con Zoom solo se siguen redirecciones en descargas (GET); una que no se sigue cuenta como fallo, así que nada se da por enviado a la papelera sin un 200 o 204.

## Grabaciones de la nube de Zoom

Requiere una cuenta de Zoom con grabación en la nube (plan de pago).

**H10. Conectarse a Zoom sin el navegador**
- Una app «Server-to-Server OAuth» del Zoom Marketplace con dos permisos: listar las grabaciones y borrarlas.
- Credenciales en `secretos/zoom.json` (`account_id`, `client_id`, `client_secret`). El token se pide en cada pasada y se renueva si vence durante una pasada larga.
- Si Zoom rechaza las credenciales o niega una descarga, avisa una vez con «Revisar la app de Zoom» y lo local sigue funcionando. Los errores de red se tratan como «sin internet», sin aviso.
- Si Google no responde en esa pasada, los avisos de la nube quedan pendientes en `estado.json` y se mandan en la siguiente.
- Si falta `zoom.json`, la parte de la nube no corre.

**H11. Bajar las grabaciones nuevas**
- Revisa los últimos 7 días, sin ir antes de `nube_desde`.
- Solo baja las que están completas, empiezan dentro de `horario_clases` y duran 10 minutos o más. Las demás generan un aviso una vez y se quedan en la nube; si después se cambia `horario_clases` y ya cumplen, se vuelven a evaluar.
- Baja un MP4 por tramo, de la primera vista de `vista_nube` que exista. Si la grabación se pausó, cada tramo va a su propia carpeta.
- Destino: `<carpeta_zoom>/AAAA-MM-DD HH.MM.SS <tema> (nube)/video.mp4`, con la hora local, así que el resto del flujo (H1 a H7) no cambia.
- Los tramos se bajan primero en `.nube_descargando` y pasan juntos a la carpeta de Zoom, para que una clase pausada no se publique a medias: si uno no se puede mover, los ya movidos vuelven a `.nube_descargando`. Un tramo ya bajado no se baja otra vez.
- El video se baja a `.part`, se retoma con rangos si la descarga se corta y solo se renombra cuando el tamaño coincide con el que reporta Zoom.
- Si la clase también se grabó en el PC (una carpeta local que empieza a 10 minutos o menos), depende de esa copia:
  - si la clase se pausó en el PC hay varias carpetas: cuentan todas las que empiezan antes de que termine la reunión;
  - ya publicada, o lista y con una duración total a 5 minutos o menos de la nube: se publica la local y la de la nube no se baja;
  - lista pero más corta: se publica la local, la de la nube no se baja ni va a la papelera y se avisa;
  - aún convirtiéndose: se espera;
  - corta, dañada o fuera de horario: no cuenta, y se baja la de la nube.
- Si la copia local que reemplazaba a la nube se borra a mano antes de publicarse, la de la nube se vuelve a evaluar. Antes de bajar se esperan `espera_nube_min` minutos desde que terminó, para que la copia local alcance a aparecer.
- Si alguien borra a mano la carpeta bajada antes de publicarse, se baja otra vez y se avisa. Si la borran de nuevo, se deja en la nube y se avisa. Para descartar una grabación de la nube hay que borrarla en zoom.us.
- Un fallo en una reunión no frena a las demás; al tercer fallo, avisa.

**H12. Papelera de Zoom**
- La papelera de Zoom se aplica a la reunión completa, no a un archivo. Por eso una reunión solo va a la papelera (recuperable 30 días) si en el último listado todos sus archivos estaban completos, todos sus MP4 estaban registrados y todas sus carpetas locales quedaron limpiadas con el criterio de H6 (o se marcaron como publicadas a mano).
- Un 404 al borrar cuenta como éxito solo si Zoom responde que no hay grabación (código 3301).
- Si falla, se reintenta y al tercer fallo avisa. Lo publicado no se toca. Cuando la manda a la papelera, también avisa.
- Limitación conocida: si una reunión larga tiene un tramo de menos de 10 minutos, ese tramo no se publica (H3) y la reunión no va a la papelera.
- Tampoco va a la papelera si su copia local era mucho más corta (H11).

**H13. Ensayo y casos manuales**
- `--ensayo` muestra qué haría con lo local y con la nube (bajar, esperar, ignorar, publicar, mandar a la papelera) sin subir, publicar ni borrar nada.
- `--config RUTA` usa otro archivo de configuración.
- `--marcar-publicada AAAA-MM-DD`: las grabaciones de la nube de ese día ya se publicaron a mano, así que no se bajan y van a la papelera de Zoom. Solo aplica si la reunión parece clase y ese día ya tiene una publicación registrada; la fecha debe ir en formato AAAA-MM-DD y hace falta `secretos/zoom.json`.

## Estructura

- Paquete `grabaciones/`: `base` (configuración, constantes y estado), `local` (H1, H2), `clases` (H3), `google_api` (H4, H5), `avisos` (H7), `nube` (H10 a H13) y `publicar` (la pasada y la línea de comandos). `publicar_grabaciones.py` es el punto de entrada.
- `config.json` y `secretos/` no se versionan; `config.example.json` muestra el formato. `GRABACIONES_CONFIG` apunta a otro archivo de configuración (las pruebas usan `tests/config_pruebas.json`).
- Las pruebas usan Zoom y Google simulados, sin red, y corren en GitHub Actions en Windows con zona horaria UTC-5.
