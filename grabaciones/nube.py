"""Grabaciones de la nube de Zoom: bajar, y mandar a la papelera lo ya publicado (H10 a H13)."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

from .avisos import olvidar_aviso
from .base import CONFIG, DURACION_MINIMA, MAX_FALLOS, RE_CARPETA, SECRETOS, SinInternet, ahora_iso, guardar_estado, log
from .local import analizar, en_horario

# ---------------------------------------------------------------- nube de Zoom (H10 a H13)

ZOOM_SECRETO = SECRETOS / "zoom.json"
ZOOM_API = "https://api.zoom.us/v2"
DIAS_NUBE = 7
MARGEN_GEMELA = 5 * 60   # segundos que la copia local puede durar menos que la nube y aún reemplazarla
REDIRECCIONES = (301, 302, 303, 307, 308)


class ZoomSinPermiso(Exception):
    pass


def es_url_zoom(url: str) -> bool:
    """Solo https hacia zoom.us o un subdominio: el token nunca sale hacia otro servidor."""
    from urllib.parse import urlsplit
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (host == "zoom.us" or host.endswith(".zoom.us"))


def permiso_zoom(ex: Exception, clave: str = "zoom_permiso") -> tuple[str, str, str]:
    return (clave, "Revisar la app de Zoom",
            f"{ex}\n\nLas grabaciones de la nube no se están bajando ni borrando; lo local sigue igual. "
            f"Las credenciales están en {ZOOM_SECRETO}.")


def zoom_pedir(metodo: str, url: str, token: list[str], **kw):
    """Petición a Zoom con el token en token[0]; si venció (401), lo renueva una vez y reintenta.
    Las redirecciones se siguen a mano: el token solo viaja a zoom.us. Los errores de red se
    vuelven SinInternet para no contarlos como fallos de Zoom."""
    from urllib.parse import urljoin

    import requests
    if not es_url_zoom(url):
        raise ValueError(f"URL fuera de zoom.us, no se envía el token: {url[:80]}")
    extra = kw.pop("headers", {})
    sin_params = {k: v for k, v in kw.items() if k != "params"}
    for intento in range(2):
        try:
            r = requests.request(metodo, url, headers={**extra, "Authorization": f"Bearer {token[0]}"},
                                 allow_redirects=False, **kw)
            actual, m = url, metodo
            for _ in range(5 if metodo == "GET" else 0):
                if r.status_code not in REDIRECCIONES or not r.headers.get("Location"):
                    break
                actual = urljoin(actual, r.headers["Location"])
                m = "GET" if r.status_code == 303 else m
                r.close()
                cab = {**extra, "Authorization": f"Bearer {token[0]}"} if es_url_zoom(actual) else dict(extra)
                r = requests.request(m, actual, headers=cab, allow_redirects=False, **sin_params)
        except requests.RequestException as ex:
            raise SinInternet(f"Zoom: {ex}") from ex
        if r.status_code in REDIRECCIONES:
            r.close()
            raise RuntimeError(f"Zoom respondió con una redirección ({r.status_code}) que no se sigue")
        if r.status_code != 401 or intento == 1:
            return r
        r.close()
        token[0] = zoom_token()


def zoom_token() -> str | None:
    """Token de la app Server-to-Server OAuth; None si la nube no está configurada."""
    import requests
    if not ZOOM_SECRETO.exists():
        return None
    s = json.loads(ZOOM_SECRETO.read_text(encoding="utf-8"))
    try:
        r = requests.post("https://zoom.us/oauth/token",
                          params={"grant_type": "account_credentials", "account_id": s["account_id"]},
                          auth=(s["client_id"], s["client_secret"]), timeout=30)
    except requests.RequestException as ex:
        raise SinInternet(f"Zoom: {ex}") from ex
    if r.status_code in (400, 401, 403):
        log.warning("  Zoom respondió %s al pedir el token: %s", r.status_code, r.text[:200])
        raise ZoomSinPermiso(f"Zoom rechazó las credenciales ({r.status_code}); detalle en el registro")
    r.raise_for_status()
    return r.json()["access_token"]


def zoom_listar(token: list[str], ahora: dt.datetime) -> list[dict]:
    desde = max(ahora.date() - dt.timedelta(days=DIAS_NUBE), dt.date.fromisoformat(CONFIG["nube_desde"]))
    reuniones, pagina = [], None
    while True:
        params = {"from": (desde - dt.timedelta(days=1)).isoformat(),
                  "to": (ahora.date() + dt.timedelta(days=1)).isoformat(), "page_size": 300}
        if pagina:
            params["next_page_token"] = pagina
        r = zoom_pedir("GET", f"{ZOOM_API}/users/me/recordings", token, params=params, timeout=60)
        if r.status_code in (401, 403):
            log.warning("  Zoom respondió %s al listar: %s", r.status_code, r.text[:200])
            raise ZoomSinPermiso(f"Zoom negó listar grabaciones ({r.status_code}); detalle en el registro")
        r.raise_for_status()
        d = r.json()
        reuniones += d.get("meetings", [])
        pagina = d.get("next_page_token")
        if not pagina:
            return reuniones


def hora_local(iso: str) -> dt.datetime:
    """'2026-12-03T23:50:37Z' -> hora del PC sin zona (la misma que usan las carpetas de Zoom)."""
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)


def tramos(reunion: dict) -> tuple[list[dict], str]:
    """MP4 de la vista preferida, uno por tramo. Devuelve ([], motivo) si aún no están listos."""
    mp4 = [f for f in reunion.get("recording_files", []) if f.get("file_type") == "MP4"]
    if not mp4:
        return [], "sin MP4 (aún procesando o solo audio)"
    vistas = CONFIG.get("vista_nube", ["shared_screen_with_speaker_view", "active_speaker"])
    vista = next((v for v in vistas if any(f.get("recording_type") == v for f in mp4)),
                 sorted(mp4, key=lambda f: f["recording_start"])[0].get("recording_type"))
    elegidos = sorted((f for f in mp4 if f.get("recording_type") == vista), key=lambda f: f["recording_start"])
    if any(f.get("status", "completed") != "completed" for f in reunion.get("recording_files", [])):
        return [], "Zoom la está procesando"
    return elegidos, ""


def duracion_tramos(ts: list[dict]) -> float:
    return sum((hora_local(t["recording_end"]) - hora_local(t["recording_start"])).total_seconds() for t in ts)


def nombre_carpeta(inicio: dt.datetime, tema: str) -> str:
    limpio = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", tema).strip().rstrip(".")[:60] or "Reunion"
    return f"{inicio:%Y-%m-%d %H.%M.%S} {limpio} (nube)"


def zoom_descargar(token: list[str], f: dict, destino: Path) -> None:
    """Baja a video.mp4.part (retoma si quedó a medias) y renombra solo si el tamaño coincide."""
    import requests
    destino.mkdir(parents=True, exist_ok=True)
    parte, final = destino / "video.mp4.part", destino / "video.mp4"
    total = int(f["file_size"])
    if final.exists() and final.stat().st_size == total:
        return   # ya se había bajado en una pasada que se cortó después
    for intento in range(5):
        hecho = parte.stat().st_size if parte.exists() else 0
        if hecho > total:
            parte.unlink()
            hecho = 0
        if hecho < total:
            cab = {"Range": f"bytes={hecho}-"} if hecho else {}
            r = zoom_pedir("GET", f["download_url"], token, headers=cab, stream=True, timeout=(30, 300))
            try:
                if r.status_code in (401, 403):
                    raise ZoomSinPermiso(f"Zoom negó la descarga ({r.status_code})")
                r.raise_for_status()
                with parte.open("ab" if hecho and r.status_code == 206 else "wb") as out:
                    for bloque in r.iter_content(8 * 1024 * 1024):
                        out.write(bloque)
            except requests.RequestException as ex:
                log.warning("  descarga cortada (%s), intento %d", ex, intento + 1)
                continue
            finally:
                r.close()
        if parte.stat().st_size == total:
            parte.replace(final)
            # Completo y verificado por tamaño: se marca con la hora en que terminó la grabación
            # para que la espera de 2 min (pensada para Zoom escribiendo) no retrase la publicación.
            fin = hora_local(f["recording_end"]).timestamp()
            os.utime(final, (fin, fin))
            return
        log.warning("  descarga incompleta (%d de %d bytes), intento %d", parte.stat().st_size, total, intento + 1)
    raise RuntimeError(f"no se pudo bajar {destino.name} tras 5 intentos; se retoma en la próxima pasada")


def zoom_papelera(token: list[str], uuid: str) -> None:
    from urllib.parse import quote
    q = quote(uuid, safe="")
    if uuid.startswith("/") or "//" in uuid:
        q = quote(q, safe="")
    r = zoom_pedir("DELETE", f"{ZOOM_API}/meetings/{q}/recordings", token, params={"action": "trash"}, timeout=60)
    if r.status_code in (401, 403):
        log.warning("  Zoom respondió %s al mandar a la papelera: %s", r.status_code, r.text[:200])
        raise ZoomSinPermiso(f"Zoom negó mandar a la papelera ({r.status_code}); detalle en el registro")
    if r.status_code == 404:
        try:
            codigo = r.json().get("code")
        except ValueError:
            codigo = None
        if codigo == 3301:   # «no hay grabación»: ya estaba en la papelera o borrada
            return
    r.raise_for_status()
    if r.status_code not in (200, 204):
        raise RuntimeError(f"Zoom respondió {r.status_code} al mandar a la papelera")


def sincronizar_nube(estado: dict, ahora: dt.datetime, ensayo: bool, zoom_dir: Path,
                     marcar: str | None = None) -> tuple[list[str] | None, list[tuple[str, str, str]]]:
    """Baja las grabaciones nuevas de la nube a zoom_dir. Devuelve (token, avisos pendientes)."""
    avisos: list[tuple[str, str, str]] = []
    try:
        t = zoom_token()
        if t is None:
            if ensayo:
                print("  nube: sin configurar (falta secretos\\zoom.json)")
            return None, avisos
        token = [t]
        reuniones = zoom_listar(token, ahora)
    except ZoomSinPermiso as ex:
        avisos.append(permiso_zoom(ex))
        return None, avisos
    olvidar_aviso(estado, "zoom_permiso")   # solo cuando el token y el listado funcionan
    nube = estado.setdefault("nube", {})
    preparando = zoom_dir / ".nube_descargando"   # no coincide con RE_CARPETA: el flujo local no la ve
    if ensayo:
        print(f"\n== nube de Zoom ({len(reuniones)} reuniones con grabación desde {CONFIG['nube_desde']})")
    for reu in sorted(reuniones, key=lambda x: x["start_time"]):
        uuid = reu["uuid"]
        inicio = hora_local(reu["start_time"])
        rotulo = f"{inicio:%Y-%m-%d %H:%M} «{reu.get('topic', '')}»"
        e = nube.get(uuid, {})
        if inicio.date() < dt.date.fromisoformat(CONFIG["nube_desde"]) or e.get("papelera"):
            continue
        ts, motivo = tramos(reu)
        if e:
            # Solo va a la papelera si en ESTE listado todos sus MP4 están completos y registrados (H12).
            e["completa"] = bool(ts) and all(t["id"] in e.get("archivos", {}) for t in ts)
        if not ts:
            if ensayo:
                print(f"  [nube] esperar {rotulo}: {motivo}")
            continue
        dur, ini_tramo = duracion_tramos(ts), hora_local(ts[0]["recording_start"])
        es_clase = dur >= DURACION_MINIMA and en_horario(ini_tramo)

        if marcar and inicio.date().isoformat() == marcar and not e.get("archivos"):
            # Publicada a mano (bajada desde la web): no se baja y queda lista para la papelera.
            publicada = bool(estado["clases"].get(marcar, {}).get("materiales"))
            if not es_clase or not publicada:
                print(f"  [nube] NO se marca {rotulo}: " +
                      ("no parece clase (corta o fuera de horario)" if not es_clase else
                       "ese día no tiene publicación registrada en estado.json"))
                continue
            if ensayo:
                print(f"  [nube] MARCAR como ya publicada {rotulo}: {len(ts)} MP4, "
                      f"{', '.join(str(t.get('file_size')) for t in ts)} bytes")
                continue
            nube[uuid] = {"tema": reu.get("topic", ""), "inicio": inicio.isoformat(), "completa": True,
                          "archivos": {t["id"]: {"carpeta": None, "manual": True} for t in ts}}
            log.info("  nube: %s marcada como ya publicada a mano", rotulo)
            continue

        if e.get("ignorada") and e.get("filtro") and es_clase:
            # Se ignoró por horario o duración, pero con la configuración actual sí es clase.
            if ensayo:
                print(f"  [nube] volver a evaluar {rotulo}: ahora cumple horario_clases")
            else:
                for k in ("ignorada", "filtro"):
                    e.pop(k)
                olvidar_aviso(estado, f"nube_ignorada:{uuid}")
                log.info("  nube: %s ahora cumple horario_clases; se vuelve a evaluar", rotulo)
        if e.get("ignorada"):
            if ensayo:
                print(f"  [nube] ignorar {rotulo}: {e['ignorada']}")
            continue
        if not es_clase and not e.get("archivos"):
            razon = (f"dura {dur / 60:.1f} min (< 10): parece prueba" if dur < DURACION_MINIMA
                     else f"empezó {ini_tramo:%a %H:%M}, fuera del horario de clases")
            if ensayo:
                print(f"  [nube] ignorar {rotulo}: {razon}")
                continue
            nube[uuid] = {"tema": reu.get("topic", ""), "inicio": inicio.isoformat(), "ignorada": razon,
                          "filtro": True}
            avisos.append((f"nube_ignorada:{uuid}", f"Grabación de la nube sin publicar ({inicio:%d/%m %H:%M})",
                           f"{rotulo}: {razon}. No se bajó ni se borró; sigue en la nube de Zoom. "
                           "Si era una clase, bájala desde zoom.us y publícala a mano, y luego corre "
                           f"--marcar-publicada {inicio:%Y-%m-%d} para que vaya a la papelera de Zoom."))
            continue

        # Carpeta bajada que alguien borró antes de publicarse: se vuelve a bajar una vez; si la
        # borran otra vez, se deja en la nube y se avisa (para descartar una clase se borra en Zoom).
        limpiadas = {n for c in estado["clases"].values() for n in c.get("limpiadas", [])}
        perdidas = [i for i, a in e.get("archivos", {}).items() if a.get("descargado")
                    and a["carpeta"] not in limpiadas and not (zoom_dir / a["carpeta"]).exists()]
        if perdidas:
            if e.get("rebajadas", 0) >= 1:
                if ensayo:
                    print(f"  [nube] dejar en la nube {rotulo}: su carpeta se borró a mano otra vez")
                    continue
                e["ignorada"] = "su carpeta bajada se borró a mano dos veces sin publicarse"
                avisos.append((f"nube_borrada2:{uuid}", f"Grabación de la nube sin publicar ({inicio:%d/%m %H:%M})",
                               f"{rotulo}: la carpeta bajada se borró a mano otra vez antes de publicarse. "
                               "No se vuelve a bajar; sigue en la nube de Zoom. Si era una clase, publícala a mano "
                               f"y corre --marcar-publicada {inicio:%Y-%m-%d}; si no, bórrala desde zoom.us."))
                guardar_estado(estado)
                continue
            if ensayo:
                print(f"  [nube] VOLVER A BAJAR {rotulo}: su carpeta se borró antes de publicarse")
            else:
                for i in perdidas:
                    del e["archivos"][i]
                e["rebajadas"] = e.get("rebajadas", 0) + 1
                avisos.append((f"nube_borrada:{uuid}", f"Grabación de la nube bajada de nuevo ({inicio:%d/%m %H:%M})",
                               f"{rotulo}: la carpeta bajada se borró antes de publicarse, así que se baja otra vez. "
                               "Para descartar una grabación de la nube, bórrala desde zoom.us, no la carpeta local."))
                guardar_estado(estado)

        locales = [n for a in e.get("archivos", {}).values() for n in a.get("locales", [a.get("local")]) if n]
        if locales and all(n not in limpiadas and not (zoom_dir / n).exists() for n in locales):
            log.info("  nube: la copia local de %s se borró sin publicarse; se vuelve a evaluar", rotulo)
            if not ensayo:
                nube.pop(uuid)
            e = {}

        faltan = [t for t in ts if not any(e.get("archivos", {}).get(t["id"], {}).get(k)
                                           for k in ("descargado", "local", "locales", "manual"))]
        if faltan and not e.get("archivos"):
            # Grabada también en el PC: se publica la local y la de la nube solo espera su limpieza
            # para ir a la papelera de Zoom (así no sale dos veces).
            fin = max(hora_local(t["recording_end"]) for t in ts)
            gemelas, decision = gemela_local(estado, zoom_dir, inicio, ini_tramo, fin, limpiadas, ahora, dur)
            gemela = ", ".join(gemelas)
            if decision == "esperar":
                if ensayo:
                    print(f"  [nube] esperar {rotulo}: la copia del PC ({gemela}) aún se está convirtiendo")
                continue
            if decision in ("usar", "corta"):
                if ensayo:
                    print(f"  [nube] NO BAJAR {rotulo}: también se grabó en el PC ({gemela}); " +
                          ("va a la papelera de Zoom cuando esa se publique" if decision == "usar" else
                           "la del PC es mucho más corta, así que la de la nube se conserva y se avisa"))
                    continue
                nube[uuid] = {"tema": reu.get("topic", ""), "inicio": inicio.isoformat(), "completa": True,
                              "archivos": {t["id"]: {"carpeta": None, "locales": gemelas} for t in ts}}
                if decision == "corta":
                    nube[uuid]["conservar"] = "la copia del PC es mucho más corta"
                    avisos.append((f"nube_mas_larga:{uuid}", f"La grabación de la nube es más larga ({inicio:%d/%m %H:%M})",
                                   f"{rotulo}: se publica la grabación del PC ({gemela}), pero dura bastante menos que "
                                   f"la de la nube ({dur / 60:.0f} min). La de la nube no se baja ni se borra: revísala "
                                   "en zoom.us y, si hace falta, bájala y publícala a mano."))
                log.info("  nube: %s tiene copia local (%s, %s); no se baja", rotulo, gemela, decision)
                guardar_estado(estado)
                continue
            # Margen para que una grabación local de la misma clase termine de convertirse y se vea.
            espera = dt.timedelta(minutes=CONFIG.get("espera_nube_min", 20))
            if ahora - fin < espera:
                if ensayo:
                    print(f"  [nube] esperar {rotulo}: terminó hace menos de {espera.seconds // 60} min "
                          "(por si también se grabó en el PC)")
                continue
        if ensayo:
            for t in faltan:
                print(f"  [nube] BAJAR {rotulo} -> {nombre_carpeta(hora_local(t['recording_start']), reu.get('topic', ''))}"
                      f"\\video.mp4 ({int(t['file_size']) / 2**20:.0f} MB)")
            continue
        if not faltan:
            continue
        e = nube.setdefault(uuid, {"tema": reu.get("topic", ""), "inicio": inicio.isoformat()})
        e.setdefault("archivos", {})
        try:
            # Todos los tramos se bajan aparte y entran juntos a la carpeta de Zoom: así una clase
            # pausada no se publica a medias si un tramo falla.
            carpetas = [nombre_carpeta(hora_local(t["recording_start"]), reu.get("topic", "")) for t in faltan]
            for t, carpeta in zip(faltan, carpetas, strict=True):
                if (zoom_dir / carpeta / "video.mp4").exists() and not (preparando / carpeta).exists():
                    # La movió una pasada que se cortó: vuelve a preparación para entrar con las demás.
                    preparando.mkdir(exist_ok=True)
                    (zoom_dir / carpeta).replace(preparando / carpeta)
                log.info("  nube: bajando %s (%.0f MB)", carpeta, int(t["file_size"]) / 2**20)
                zoom_descargar(token, t, preparando / carpeta)
            movidas = []
            try:
                for carpeta in carpetas:
                    (preparando / carpeta).replace(zoom_dir / carpeta)
                    movidas.append(carpeta)
            except OSError:
                for carpeta in movidas:   # o entran todas, o ninguna
                    (zoom_dir / carpeta).replace(preparando / carpeta)
                raise
            for t, carpeta in zip(faltan, carpetas, strict=True):
                e["archivos"][t["id"]] = {"carpeta": carpeta, "descargado": True}
            e["completa"] = all(t["id"] in e["archivos"] for t in ts)
            olvidar_aviso(estado, "zoom_permiso_bajar")
            guardar_estado(estado)
            try:
                preparando.rmdir()   # solo si quedó vacía
            except OSError:
                pass
        # Sin red o sin permiso no tiene sentido seguir con las demás; los avisos ya reunidos se conservan.
        except SinInternet as ex:
            log.warning("  nube: sin conexión al bajar %s (%s); se retoma en la próxima pasada", rotulo, ex)
            break
        except ZoomSinPermiso as ex:
            avisos.append(permiso_zoom(ex, "zoom_permiso_bajar"))
            break
        except Exception as ex:   # una reunión que falla no frena a las demás
            log.exception("  nube: falló bajar %s: %s", rotulo, ex)
            e["fallos_bajada"] = e.get("fallos_bajada", 0) + 1
            if e["fallos_bajada"] >= MAX_FALLOS:
                avisos.append((f"fallo_bajada:{uuid}", f"No se pudo bajar una grabación de la nube ({inicio:%d/%m})",
                               f"{rotulo}: falló {e['fallos_bajada']} veces. Último error:\n{ex}\n\n"
                               "Sigue en la nube; el script sigue reintentando."))
            guardar_estado(estado)
    if ensayo:
        for e in nube.values():
            if not e.get("papelera") and listo_para_papelera(e, estado):
                print(f"  [nube] A LA PAPELERA DE ZOOM {e['inicio'][:16]} «{e['tema']}»")
    return token, avisos


def gemela_local(estado: dict, zoom_dir: Path, inicio: dt.datetime, ini_tramo: dt.datetime, fin: dt.datetime,
                 limpiadas: set[str], ahora: dt.datetime, dur_nube: float) -> tuple[list[str], str]:
    """Copia local (no bajada de la nube) de esta reunión: las carpetas que empiezan entre 10 min antes
    de la reunión y su final, si alguna empieza a 10 min o menos de ella (una clase pausada en el PC deja
    varias). Devuelve (carpetas, decisión): «esperar» si alguna aún se convierte; «usar» si ya se publicó
    o las listas suman casi lo de la nube; «corta» si suman bastante menos; «bajar» si no hay ninguna que
    sirva (una corta, dañada o fuera de horario no reemplaza a la nube)."""
    candidatas = []
    for n in sorted({p.name for p in zoom_dir.iterdir() if p.is_dir()} | limpiadas):
        m = RE_CARPETA.match(n)
        if not m or n.endswith("(nube)"):
            continue
        h = dt.datetime(*map(int, m.groups()))
        if inicio - dt.timedelta(minutes=10) <= h <= fin:
            candidatas.append((n, min(abs(h - inicio), abs(h - ini_tramo)) <= dt.timedelta(minutes=10)))
    if not any(ancla for _, ancla in candidatas):
        return [], "bajar"
    publicadas, listas, total = [], [], 0.0
    for n, _ in candidatas:
        if n in limpiadas:
            publicadas.append(n)
            continue
        try:
            c = analizar(zoom_dir / n, ahora, estado)
        except FileNotFoundError:
            return [n], "esperar"
        if c is None:
            continue
        if c.situacion in ("convirtiendo", "sin_convertir", "relanzar"):
            return [n], "esperar"
        if c.situacion == "lista":
            listas.append(n)
            total += c.duracion
    if publicadas:
        return publicadas + listas, "usar"
    if not listas:
        return [], "bajar"
    return listas, "usar" if total >= dur_nube - MARGEN_GEMELA else "corta"


def listo_para_papelera(e: dict, estado: dict) -> bool:
    """Todos sus MP4 (vistos completos en el último listado) ya se limpiaron (H6) o se publicaron a mano."""
    if e.get("ignorada") or e.get("conservar") or not e.get("archivos") or not e.get("completa"):
        return False
    limpiadas = {n for c in estado["clases"].values() for n in c.get("limpiadas", [])}
    return all(a.get("manual") or a.get("local") in limpiadas
               or (a.get("locales") and all(n in limpiadas for n in a["locales"]))
               or (a.get("descargado") and a["carpeta"] in limpiadas)
               for a in e["archivos"].values())


def papelera_nube(token: list[str] | None, estado: dict) -> list[tuple[str, str, str]]:
    """H12: manda a la papelera de Zoom lo que ya está publicado y verificado."""
    avisos = []
    if not token:
        return avisos
    for uuid, e in estado.get("nube", {}).items():
        if e.get("papelera") or not listo_para_papelera(e, estado):
            continue
        try:
            zoom_papelera(token, uuid)
            e["papelera"] = ahora_iso()
            olvidar_aviso(estado, "zoom_permiso_borrar")
            olvidar_aviso(estado, f"fallo_papelera:{uuid}")
            log.info("  nube: a la papelera de Zoom %s «%s»", e["inicio"][:16], e["tema"])
            avisos.append((f"papelera:{uuid}", f"Grabación de la nube en la papelera de Zoom ({e['inicio'][:10]})",
                           f"«{e['tema']}» ({e['inicio'][:16]}) ya está publicada en Classroom y se envió a la "
                           "papelera de Zoom (se recupera desde zoom.us durante 30 días)."))
        except ZoomSinPermiso as ex:
            avisos.append(("zoom_permiso_borrar", "La app de Zoom no tiene permiso para borrar",
                           f"{ex}\n\nLas clases se siguen publicando, pero quedan en la nube de Zoom."))
            break
        except SinInternet as ex:
            log.warning("  nube: sin conexión para la papelera (%s); se reintenta", ex)
            break
        except Exception as ex:
            e["fallos_papelera"] = e.get("fallos_papelera", 0) + 1
            log.error("  falló mandar a la papelera de Zoom %s (%d): %s", uuid, e["fallos_papelera"], ex)
            if e["fallos_papelera"] >= MAX_FALLOS:
                avisos.append((f"fallo_papelera:{uuid}", "No se pudo borrar una grabación de la nube",
                               f"«{e['tema']}» ({e['inicio'][:16]}) ya está publicada, pero Zoom no la dejó "
                               f"mandar a la papelera tras {e['fallos_papelera']} intentos. Último error:\n{ex}"))
        guardar_estado(estado)
    return avisos
