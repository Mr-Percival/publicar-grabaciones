"""Reglas sueltas: horario, agrupación y títulos (H3), MD5 en caché (H4), validación de MP4 (H1),
permiso vencido (H5), host de Zoom (H9) y avisos de la nube que no se pierden (H10)."""
import datetime as dt
import types

from grabaciones import avisos, base, clases, google_api, local, nube, publicar
from grabaciones.local import Carpeta

D = dt.datetime


def carpeta(tmp_path, inicio, situacion="lista", n=1):
    ruta = tmp_path / f"{inicio:%Y-%m-%d %H.%M.%S} Clase"
    return Carpeta(ruta, inicio, situacion, [ruta / f"video{i}.mp4" for i in range(n)])


def test_en_horario_respeta_dias_y_horas():
    assert local.en_horario(D(2026, 12, 7, 18))        # lunes 18:00
    assert not local.en_horario(D(2026, 12, 7, 10))    # lunes 10:00
    assert local.en_horario(D(2026, 12, 12, 8))        # sábado 08:00
    assert not local.en_horario(D(2026, 12, 13, 18))   # domingo


def test_entre_semana_varias_carpetas_son_partes(tmp_path):
    cs = [carpeta(tmp_path, D(2026, 12, 7, 18)), carpeta(tmp_path, D(2026, 12, 7, 18, 40))]
    [cl] = clases.agrupar(cs, D(2026, 12, 7, 21), {"clases": {}})
    assert cl.publicar and [n for _, n in cl.videos] == ["Clase 7 Diciembre (parte 1).mp4",
                                                          "Clase 7 Diciembre (parte 2).mp4"]


def test_entre_semana_espera_si_otra_se_esta_convirtiendo(tmp_path):
    cs = [carpeta(tmp_path, D(2026, 12, 7, 18)), carpeta(tmp_path, D(2026, 12, 7, 19), "convirtiendo")]
    [cl] = clases.agrupar(cs, D(2026, 12, 7, 21), {"clases": {}})
    assert not cl.publicar


def test_sabado_una_parte_espera_hasta_el_corte(tmp_path):
    cs = [carpeta(tmp_path, D(2026, 12, 12, 8))]
    [antes] = clases.agrupar(cs, D(2026, 12, 12, 22, 50), {"clases": {}})
    [despues] = clases.agrupar(cs, D(2026, 12, 12, 23, 0), {"clases": {}})
    assert not antes.publicar and despues.publicar
    assert [n for _, n in despues.videos] == ["Clase 12 Diciembre Mañana.mp4"]


def test_sabado_lo_que_empieza_a_las_1205_sigue_siendo_manana(tmp_path):
    cs = [carpeta(tmp_path, D(2026, 12, 12, 8)), carpeta(tmp_path, D(2026, 12, 12, 12, 5))]
    [cl] = clases.agrupar(cs, D(2026, 12, 12, 23, 0), {"clases": {}})
    assert all("Mañana" in n for _, n in cl.videos)


def test_titulo_extra_no_repite_titulos(tmp_path):
    cl = clases.Clase(dt.date(2026, 12, 12), [])
    e = {"materiales": {"m1": {"titulo": "Clase 12 Diciembre"}, "m2": {"titulo": "Clase 12 Diciembre Tarde"}}}
    assert clases.titulo_extra(cl, e, ["Clase 12 Diciembre Tarde (parte 2).mp4"]) == "Clase 12 Diciembre Tarde (2)"
    entre = clases.Clase(dt.date(2026, 12, 7), [])
    assert clases.titulo_extra(entre, {"materiales": {}}, ["Clase 7 Diciembre (parte 3).mp4"]) == "Clase 7 Diciembre (parte 3)"
    assert clases.titulo_extra(entre, {"materiales": {}}, ["a.mp4", "b.mp4"]) == "Clase 7 Diciembre (continuación)"


def test_md5_local_usa_cache_y_detecta_cambios(tmp_path):
    p = tmp_path / "v.mp4"
    p.write_bytes(b"abc")
    estado = {}
    assert google_api.md5_local(p, estado) == "900150983cd24fb0d6963f7d28e17f72"
    assert len(estado["md5"]) == 1
    p.write_bytes(b"abcd")
    google_api.md5_local(p, estado)
    assert len(estado["md5"]) == 2


def test_video_valido_rechaza_un_mp4_cortado(tmp_path, videos):
    assert 170 < local.video_valido(videos["corto"]) < 190
    cortado = tmp_path / "cortado.mp4"
    cortado.write_bytes(videos["corto"].read_bytes()[: videos["corto"].stat().st_size // 2])
    assert local.video_valido(cortado) is None


def test_permiso_vencido_avisa_por_windows_una_vez(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "ESTADO_RUTA", tmp_path / "estado.json")
    monkeypatch.setattr(nube, "sincronizar_nube", lambda *a: (None, [("x", "algo", "cuerpo")]))

    def vencido():
        raise base.PermisoVencido("invalid_grant")

    monkeypatch.setattr(google_api, "credenciales", vencido)
    vistos = []
    monkeypatch.setattr(avisos, "aviso_windows", lambda t, x: vistos.append(t))
    (tmp_path / "Zoom").mkdir()
    for _ in range(2):
        publicar.pasada(False, D(2026, 12, 7, 21), tmp_path / "Zoom")
    assert vistos == ["Hay que volver a autorizar Google"]
    assert "permiso" in base.cargar_estado()["avisos"]


def test_el_token_de_zoom_solo_va_a_zoom_us(monkeypatch):
    llamadas = []
    monkeypatch.setattr("requests.request", lambda *a, **k: llamadas.append(a) or types.SimpleNamespace(status_code=200))
    for url in ["https://evil.example/zoom.us", "http://zoom.us/x", "https://zoom.us.evil.example/x",
                "https://notzoom.us/x"]:
        try:
            nube.zoom_pedir("GET", url, ["tok"])
            raise AssertionError(f"debió rechazar {url}")
        except ValueError:
            pass
    assert not llamadas
    nube.zoom_pedir("GET", "https://us06web.zoom.us/rec/download/x", ["tok"])
    assert len(llamadas) == 1


def test_descarga_sin_permiso_avisa_y_no_se_pierde(zoom):
    r = zoom.correr([zoom.reunion("u1", D(2026, 12, 7, 18), [zoom.archivo("a", D(2026, 12, 7, 18), 11)])],
                    D(2026, 12, 7, 21), bajar_err=nube.ZoomSinPermiso("403"))
    assert r.g.correos == ["[Grabaciones] Revisar la app de Zoom"] and not r.papelera


def test_config_ausente_no_rompe_la_importacion(monkeypatch, tmp_path):
    monkeypatch.setenv("GRABACIONES_CONFIG", str(tmp_path / "no_existe.json"))
    config, error = base.cargar_config()
    assert config == {} and "no_existe.json" in error
