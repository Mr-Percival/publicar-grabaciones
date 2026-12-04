"""Casos de robustez: permiso nuevo con --autorizar, copia local que no sirve, avisos que no se pierden,
partes sin duplicar, títulos de otro año, .zoom sobrante, configuración, tramos que no entran a medias
y estados de la conversión local (H1 a H13)."""
import datetime as dt
import json
import os
import shutil
import sys
import types
from pathlib import Path

import pytest
from conftest import GoogleFalso

from grabaciones import avisos, base, google_api, local, nube, publicar
from grabaciones.clases import Clase
from grabaciones.local import Carpeta

D = dt.datetime
RAIZ = Path(__file__).resolve().parents[1]


def _carpeta_local(zd, nombre, video, mtime):
    d = zd / nombre
    d.mkdir()
    shutil.copy(video, d / "video1.mp4")
    os.utime(d / "video1.mp4", (mtime.timestamp(), mtime.timestamp()))
    return d


# ---------------------------------------------------------------- H5: --autorizar con un permiso revocado

def test_autorizar_pide_permiso_nuevo_aunque_haya_token(monkeypatch, tmp_path):
    (tmp_path / "token.json").write_text("{}", encoding="utf-8")
    (tmp_path / "cliente.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(google_api, "TOKEN", tmp_path / "token.json")
    monkeypatch.setattr(google_api, "CLIENTE", tmp_path / "cliente.json")
    monkeypatch.setattr(google_api, "SECRETOS", tmp_path)
    nuevo = types.SimpleNamespace(to_json=lambda: '{"nuevo": true}')
    flujo = types.SimpleNamespace(run_local_server=lambda **k: nuevo)
    import google_auth_oauthlib.flow as f
    monkeypatch.setattr(f.InstalledAppFlow, "from_client_secrets_file", classmethod(lambda cls, *a, **k: flujo))
    assert google_api.credenciales(interactivo=True) is nuevo
    assert json.loads((tmp_path / "token.json").read_text(encoding="utf-8")) == {"nuevo": True}


# ---------------------------------------------------------------- H11: copia local de la misma clase

def test_copia_local_corta_no_bloquea_la_nube(zoom, videos):
    def local(zd):   # grabó 3 min en el PC por error al empezar
        _carpeta_local(zd, "2026-12-14 18.00.04 Clase", videos["corto"], D(2026, 12, 14, 18, 3))

    r = zoom.correr([zoom.reunion("l", D(2026, 12, 14, 18), [zoom.archivo("l1", D(2026, 12, 14, 18), 11)])],
                    D(2026, 12, 14, 21), pasadas=2, preparar=local)
    assert r.bajadas == ["l1"] and r.titulos == ["Clase 14 Diciembre"] and r.papelera == ["l"]
    assert any("Grabación corta" in c for c in r.g.correos)


def test_copia_local_mucho_mas_corta_conserva_la_nube_y_avisa(zoom, videos):
    def local(zd):   # 11 min en el PC; la nube tiene 3 h
        _carpeta_local(zd, "2026-12-14 18.00.04 Clase", videos["largo"], D(2026, 12, 14, 18, 11))

    r = zoom.correr([zoom.reunion("l", D(2026, 12, 14, 18), [zoom.archivo("l1", D(2026, 12, 14, 18), 180)])],
                    D(2026, 12, 14, 21, 30), pasadas=2, preparar=local)
    assert not r.bajadas and not r.papelera and r.titulos == ["Clase 14 Diciembre"]
    assert any("nube es más larga" in c for c in r.g.correos)


def test_copia_local_convirtiendose_hace_esperar_a_la_nube(zoom, videos):
    def local(zd):
        d = zd / "2026-12-14 18.00.04 Clase"
        d.mkdir()
        (d / "recording.tmp").write_bytes(b"x")
        v = D(2026, 12, 14, 21, 25).timestamp()
        os.utime(d / "recording.tmp", (v, v))

    r = zoom.correr([zoom.reunion("l", D(2026, 12, 14, 18), [zoom.archivo("l1", D(2026, 12, 14, 18), 11)])],
                    D(2026, 12, 14, 21, 30), preparar=local)
    assert not r.bajadas and "l" not in r.estado.get("nube", {})


def test_ignorada_por_horario_se_reevalua_si_ahora_es_clase(zoom):
    semilla = {"carpetas": {}, "avisos": ["nube_ignorada:h"], "clases": {}, "nube": {"h": {
        "tema": "Clase", "inicio": "2026-12-14T18:00:00", "ignorada": "empezó fuera del horario", "filtro": True}}}
    r = zoom.correr([zoom.reunion("h", D(2026, 12, 14, 18), [zoom.archivo("h1", D(2026, 12, 14, 18), 11)])],
                    D(2026, 12, 14, 21), semilla=semilla)
    assert r.bajadas == ["h1"] and r.titulos == ["Clase 14 Diciembre"]


# ---------------------------------------------------------------- H11: tramos que no entran a medias

def test_si_un_tramo_no_entra_ninguno_entra(zoom):
    def choque(zd):   # el destino del segundo tramo ya existe y no se puede reemplazar
        d = zd / "2026-12-11 18.40.00 Clase (nube)"
        d.mkdir()
        (d / "otro.txt").write_text("x", encoding="utf-8")

    r = zoom.correr([zoom.reunion("p", D(2026, 12, 11, 18), [
        zoom.archivo("p1", D(2026, 12, 11, 18), 30), zoom.archivo("p2", D(2026, 12, 11, 18, 40), 30)])],
        D(2026, 12, 11, 21), preparar=choque)
    assert not r.g.mats and not (r.zoom_dir / "2026-12-11 18.00.00 Clase (nube)").exists()
    assert r.estado["nube"]["p"]["archivos"] == {} and r.estado["nube"]["p"]["fallos_bajada"] == 1


# ---------------------------------------------------------------- H10: avisos de la nube que no se pierden

def test_avisos_de_la_nube_esperan_a_que_google_responda(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "ESTADO_RUTA", tmp_path / "estado.json")
    monkeypatch.setattr(avisos, "aviso_windows", lambda t, x: None)
    llamadas = iter([[("nube_ignorada:z", "Grabación de la nube sin publicar", "...")], []])
    monkeypatch.setattr(nube, "sincronizar_nube", lambda *a: (None, next(llamadas)))
    g = GoogleFalso()
    caidas = iter([True, False])

    def credenciales():
        if next(caidas):
            raise RuntimeError("Google no respondió")

    monkeypatch.setattr(google_api, "credenciales", credenciales)
    monkeypatch.setattr(google_api, "Google", lambda c: g)
    (tmp_path / "Zoom").mkdir()
    for i in range(2):
        publicar.pasada(False, D(2026, 12, 7, 21, 10 * i), tmp_path / "Zoom")
    assert "[Grabaciones] Grabación de la nube sin publicar" in g.correos
    assert base.cargar_estado()["pendientes"] == []


# ---------------------------------------------------------------- H5: partes sin duplicar

def _clase_con_parte_nueva(tmp_path, videos):
    d = _carpeta_local(tmp_path, "2026-12-07 19.30.00 Clase", videos["largo"], D(2026, 12, 7, 20))
    c = Carpeta(d, D(2026, 12, 7, 19, 30), "lista", [d / "video1.mp4"], 660)
    cl = Clase(dt.date(2026, 12, 7), [c], [(d / "video1.mp4", "Clase 7 Diciembre.mp4")], True)
    estado = {"carpetas": {}, "avisos": ["ok:m0"], "md5": {}, "clases": {"2026-12-07": {
        "titulo": "Clase 7 Diciembre", "materiales": {"m0": {"titulo": "Clase 7 Diciembre", "ids": ["d0"]}},
        "videos": {"viejo": {"nombre": "Clase 7 Diciembre.mp4", "drive_id": "d0", "verificado": True}}}}}
    g = GoogleFalso()
    g.files["d0"] = ("Clase 7 Diciembre.mp4", "x")
    g.mats["m0"] = {"id": "m0", "title": "Clase 7 Diciembre", "state": "PUBLISHED", "topicId": "T",
                    "materials": [{"driveFile": {"driveFile": {"id": "d0"}}}]}
    return cl, estado, g


def test_parte_publicada_a_mano_no_se_duplica(monkeypatch, tmp_path, videos):
    monkeypatch.setattr(base, "ESTADO_RUTA", tmp_path / "estado.json")
    cl, estado, g = _clase_con_parte_nueva(tmp_path, videos)
    g.mats["mx"] = {"id": "mx", "title": "Clase 7 Diciembre (parte 2)", "state": "PUBLISHED", "topicId": "T",
                    "materials": [{"driveFile": {"driveFile": {"id": "otro"}}}]}
    publicar.procesar_clase(g, cl, estado)
    assert len(g.mats) == 2 and estado["clases"]["2026-12-07"]["apartados"] == ["f1"]
    assert g.correos == ["[Grabaciones] Clase 7 Diciembre (parte 2) ya estaba en Classroom"]
    assert cl.carpetas[0].ruta.exists()   # no se borró nada en local


def test_parte_creada_en_una_pasada_cortada_se_adopta(monkeypatch, tmp_path, videos):
    monkeypatch.setattr(base, "ESTADO_RUTA", tmp_path / "estado.json")
    cl, estado, g = _clase_con_parte_nueva(tmp_path, videos)
    md5 = google_api.md5_local(cl.videos[0][0], estado)
    g.files["f9"] = ("Clase 7 Diciembre (parte 2).mp4", md5)
    g.mats["mx"] = {"id": "mx", "title": "Clase 7 Diciembre (parte 2)", "state": "PUBLISHED", "topicId": "T",
                    "materials": [{"driveFile": {"driveFile": {"id": "f9"}}}]}
    publicar.procesar_clase(g, cl, estado)
    assert len(g.mats) == 2 and set(estado["clases"]["2026-12-07"]["materiales"]) == {"m0", "mx"}
    assert not cl.carpetas[0].ruta.exists()   # publicada y verificada: se limpió


def test_titulo_de_otro_ano_no_cuenta():
    m = {"creationTime": "2026-11-17T23:10:00Z"}
    assert google_api.creado_desde(m, dt.date(2026, 11, 17))
    assert not google_api.creado_desde(m, dt.date(2027, 11, 17))
    assert google_api.creado_desde({}, dt.date(2027, 11, 17))


# ---------------------------------------------------------------- H1, H2: estados de una carpeta local

def _local(tmp_path, archivos, ahora, estado=None):
    d = tmp_path / "2026-12-07 18.00.00 Clase"
    d.mkdir()
    for nombre, (origen, cuando) in archivos.items():
        p = d / nombre
        shutil.copy(origen, p) if isinstance(origen, Path) else p.write_bytes(origen)
        os.utime(p, (cuando.timestamp(), cuando.timestamp()))
    return local.analizar(d, ahora, estado or {"carpetas": {}})


def test_zoom_sobrante_con_mp4_valido_posterior_queda_lista(tmp_path, videos):
    c = _local(tmp_path, {"viejo.zoom": (b"x", D(2026, 12, 7, 18, 5)),
                          "video1.mp4": (videos["largo"], D(2026, 12, 7, 20, 30))}, D(2026, 12, 7, 21))
    assert c.situacion == "lista"


def test_zoom_posterior_al_mp4_sigue_siendo_conversion_pendiente(tmp_path, videos):
    c = _local(tmp_path, {"video1.mp4": (videos["largo"], D(2026, 12, 7, 18, 5)),
                          "double_click_to_convert_01.zoom": (b"x", D(2026, 12, 7, 20, 30))}, D(2026, 12, 7, 21))
    assert c.situacion == "relanzar"


@pytest.mark.parametrize("tmp_quieto, zoom_abierto, esperado", [
    (dt.timedelta(minutes=5), False, "convirtiendo"),
    (dt.timedelta(minutes=40), True, "convirtiendo"),
    (dt.timedelta(minutes=40), False, "relanzar"),
    (dt.timedelta(hours=4), True, "relanzar"),
])
def test_tmp_atascado_segun_tiempo_y_zoom_abierto(monkeypatch, tmp_path, tmp_quieto, zoom_abierto, esperado):
    monkeypatch.setattr(local, "zoom_abierto", lambda: zoom_abierto)
    ahora = D(2026, 12, 7, 23)
    c = _local(tmp_path, {"a.tmp": (b"x", ahora - tmp_quieto), "b.zoom": (b"x", ahora - dt.timedelta(hours=5))}, ahora)
    assert c.situacion == esperado


def test_tras_dos_relanzamientos_queda_corrupta(tmp_path):
    ahora = D(2026, 12, 7, 23)
    estado = {"carpetas": {"2026-12-07 18.00.00 Clase": {"relanzados": 2, "ultimo_relanzamiento": "2026-12-07T21:00:00"}}}
    c = _local(tmp_path, {"b.zoom": (b"x", ahora - dt.timedelta(hours=5))}, ahora, estado)
    assert c.situacion == "corrupta"


def test_relanzamientos_separados_30_minutos(tmp_path):
    ahora = D(2026, 12, 7, 23)
    estado = {"carpetas": {"2026-12-07 18.00.00 Clase": {"relanzados": 1, "ultimo_relanzamiento": "2026-12-07T22:45:00"}}}
    c = _local(tmp_path, {"b.zoom": (b"x", ahora - dt.timedelta(hours=5))}, ahora, estado)
    assert c.situacion == "sin_convertir"


# ---------------------------------------------------------------- H8: configuración

def test_validar_config_detecta_valores_de_ejemplo():
    ejemplo = json.loads((RAIZ / "config.example.json").read_text(encoding="utf-8"))
    problemas = " ".join(base.validar_config(ejemplo, con_nube=True))
    for clave in ("carpeta_zoom", "carpeta_drive", "curso", "correo_avisos", "nube_desde"):
        assert clave in problemas
    assert "tema" not in problemas and "horario_clases" not in problemas
    bueno = dict(ejemplo, carpeta_zoom="C:/Zoom", carpeta_drive="abc", curso="123", correo_avisos="a@b.co",
                 nube_desde="2026-12-01")
    assert base.validar_config(bueno, con_nube=True) == []
    assert base.validar_config(dict(bueno, horario_clases=[{"dias": [7], "desde": "8", "hasta": "x"}]), False)


def test_main_con_configuracion_de_ejemplo_sale_con_codigo_2(monkeypatch, tmp_path):
    ejemplo = json.loads((RAIZ / "config.example.json").read_text(encoding="utf-8"))
    vistos = []
    monkeypatch.setattr(publicar, "CONFIG", ejemplo)
    monkeypatch.setattr(publicar, "CONFIG_ERROR", None)
    monkeypatch.setattr(publicar, "REGISTRO", tmp_path / "registro.log")
    monkeypatch.setattr(publicar, "aviso_windows", lambda t, x: vistos.append(t))
    monkeypatch.setattr(sys, "argv", ["publicar_grabaciones.py"])
    with pytest.raises(SystemExit) as fin:
        publicar.main()
    assert fin.value.code == 2 and vistos == ["Grabaciones: revisar la configuración"]


def test_marcar_publicada_exige_fecha_iso(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["publicar_grabaciones.py", "--marcar-publicada", "3-12-2026"])
    with pytest.raises(SystemExit) as fin:
        publicar.main()
    assert fin.value.code == 2


def test_estado_danado_no_hace_nada_y_avisa(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "ESTADO_RUTA", tmp_path / "estado.json")
    base.ESTADO_RUTA.write_text("{roto", encoding="utf-8")
    vistos = []
    monkeypatch.setattr(publicar, "aviso_windows", lambda t, x: vistos.append(t))
    (tmp_path / "Zoom").mkdir()
    publicar.pasada(False, D(2026, 12, 7, 21), tmp_path / "Zoom")
    assert vistos == ["Grabaciones: estado.json dañado"]
    assert base.ESTADO_RUTA.read_text(encoding="utf-8") == "{roto"


# ---------------------------------------------------------------- H9: redirecciones de Zoom

def test_redireccion_fuera_de_zoom_no_lleva_el_token(monkeypatch):
    vistos = []

    def request(metodo, url, headers=None, **kw):
        vistos.append((url, "Authorization" in (headers or {})))
        if len(vistos) == 1:
            return types.SimpleNamespace(status_code=302, headers={"Location": "https://cdn.example/v.mp4"},
                                         close=lambda: None)
        return types.SimpleNamespace(status_code=200, headers={}, close=lambda: None)

    monkeypatch.setattr("requests.request", request)
    nube.zoom_pedir("GET", "https://zoom.us/rec/download/x", ["tok"])
    assert vistos == [("https://zoom.us/rec/download/x", True), ("https://cdn.example/v.mp4", False)]


def test_huella_que_tarda_se_verifica_por_id_sin_resubir(monkeypatch, tmp_path, videos):
    monkeypatch.setattr(base, "ESTADO_RUTA", tmp_path / "estado.json")
    cl, estado, g = _clase_con_parte_nueva(tmp_path, videos)
    real = g.md5_drive
    monkeypatch.setattr(g, "md5_drive", lambda fid: None)
    publicar.procesar_clase(g, cl, estado)
    assert len(g.files) == 2 and len(g.mats) == 1
    monkeypatch.setattr(g, "md5_drive", real)
    publicar.procesar_clase(g, cl, estado)
    assert len(g.files) == 2 and len(g.mats) == 2 and not cl.carpetas[0].ruta.exists()


def test_clase_pausada_en_el_pc_suma_sus_carpetas(zoom, videos):
    def local(zd):   # dos carpetas de 11 min en el PC; la nube tiene 24 min en total
        _carpeta_local(zd, "2026-12-14 18.00.04 Clase", videos["largo"], D(2026, 12, 14, 18, 11))
        _carpeta_local(zd, "2026-12-14 18.12.00 Clase", videos["largo"], D(2026, 12, 14, 18, 23))

    r = zoom.correr([zoom.reunion("l", D(2026, 12, 14, 18), [zoom.archivo("l1", D(2026, 12, 14, 18), 24)])],
                    D(2026, 12, 14, 21, 30), pasadas=2, preparar=local)
    assert not r.bajadas and r.papelera == ["l"]
    assert not any("nube es más larga" in c for c in r.g.correos)


def test_papelera_no_sigue_redirecciones(monkeypatch):
    monkeypatch.setattr("requests.request", lambda *a, **k: types.SimpleNamespace(
        status_code=302, headers={"Location": "https://zoom.us/otra"}, close=lambda: None))
    with pytest.raises(RuntimeError):
        nube.zoom_papelera(["tok"], "abc")
