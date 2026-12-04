"""Historias H10 a H13: grabaciones de la nube de Zoom, de punta a punta con Zoom y Google simulados."""
import datetime as dt
import os
import shutil

D = dt.datetime
PUBLICADA_3DIC = {"carpetas": {}, "avisos": [], "clases": {"2026-12-03": {"materiales": {"m": {}}}}}


def test_clase_normal_se_baja_publica_y_va_a_la_papelera(zoom):
    r = zoom.correr([zoom.reunion("u1", D(2026, 12, 7, 18), [zoom.archivo("a", D(2026, 12, 7, 18), 11)])],
                    D(2026, 12, 7, 21), pasadas=2)
    assert r.papelera == ["u1"] and r.bajadas == ["a"]
    assert r.titulos == ["Clase 7 Diciembre"]
    assert not any(r.zoom_dir.iterdir())   # la carpeta local se limpió


def test_sabado_manana_y_tarde_en_una_publicacion(zoom):
    r = zoom.correr([zoom.reunion("s1", D(2026, 12, 12, 8), [zoom.archivo("m", D(2026, 12, 12, 8), 11)]),
                     zoom.reunion("s2", D(2026, 12, 12, 14), [zoom.archivo("t", D(2026, 12, 12, 14), 11)])],
                    D(2026, 12, 12, 18, 30))
    assert sorted(r.papelera) == ["s1", "s2"] and len(r.g.mats) == 1
    assert r.g.subidos == ["Clase 12 Diciembre Mañana.mp4", "Clase 12 Diciembre Tarde.mp4"]


def test_clase_pausada_en_dos_tramos_usa_la_vista_preferida(zoom):
    r = zoom.correr([zoom.reunion("p", D(2026, 12, 8, 18), [
        zoom.archivo("p1", D(2026, 12, 8, 18), 11), zoom.archivo("p2", D(2026, 12, 8, 18, 30), 11),
        zoom.archivo("x", D(2026, 12, 8, 18), 11, vista="gallery_view")])], D(2026, 12, 8, 21))
    assert r.papelera == ["p"] and r.bajadas == ["p1", "p2"]
    assert r.g.subidos == ["Clase 8 Diciembre (parte 1).mp4", "Clase 8 Diciembre (parte 2).mp4"]


def test_fuera_de_horario_avisa_una_vez_y_no_toca_nada(zoom):
    r = zoom.correr([zoom.reunion("f", D(2026, 12, 9, 10), [zoom.archivo("f1", D(2026, 12, 9, 10), 60)])],
                    D(2026, 12, 9, 21), pasadas=2)
    assert not r.papelera and not r.bajadas and len(r.g.correos) == 1
    assert r.estado["nube"]["f"].get("ignorada")


def test_grabacion_corta_avisa_y_se_queda_en_la_nube(zoom):
    r = zoom.correr([zoom.reunion("c", D(2026, 12, 9, 18), [zoom.archivo("c1", D(2026, 12, 9, 18), 3, corto=True)])],
                    D(2026, 12, 9, 21))
    assert not r.papelera and not r.bajadas and len(r.g.correos) == 1


def test_procesandose_espera_sin_avisar(zoom):
    r = zoom.correr([zoom.reunion("w", D(2026, 12, 9, 18), [zoom.archivo("w1", D(2026, 12, 9, 18), 11, status="processing")])],
                    D(2026, 12, 9, 21))
    assert not r.papelera and not r.bajadas and not r.g.correos


def test_credenciales_invalidas_avisan_una_sola_vez(zoom):
    r = zoom.correr([], D(2026, 12, 9, 21), pasadas=2, token_err=True)
    assert r.g.correos.count("[Grabaciones] Revisar la app de Zoom") == 1


def test_papelera_que_falla_avisa_al_tercer_intento_y_reintenta(zoom):
    r = zoom.correr([zoom.reunion("e", D(2026, 12, 10, 18), [zoom.archivo("e1", D(2026, 12, 10, 18), 11)])],
                    D(2026, 12, 10, 21), pasadas=4, papelera_err=3)
    assert r.papelera == ["e"] and r.bajadas == ["e1"] and len(r.g.mats) == 1
    assert any("No se pudo borrar" in c for c in r.g.correos)


def test_marcar_publicada_a_mano_no_baja_y_va_a_la_papelera(zoom):
    r = zoom.correr([zoom.reunion("d3", D(2026, 12, 3, 18, 50), [zoom.archivo("d", D(2026, 12, 3, 18, 50), 108)])],
                    D(2026, 12, 4, 9), marcar="2026-12-03", semilla=PUBLICADA_3DIC)
    assert r.papelera == ["d3"] and not r.bajadas and not r.g.mats


def test_marcar_no_aplica_a_una_reunion_corta(zoom):
    r = zoom.correr([zoom.reunion("mc", D(2026, 12, 3, 18), [zoom.archivo("mc1", D(2026, 12, 3, 18), 3, corto=True)])],
                    D(2026, 12, 4, 9), marcar="2026-12-03", semilla=PUBLICADA_3DIC)
    assert not r.papelera


def test_anterior_a_nube_desde_no_se_toca(zoom):
    r = zoom.correr([zoom.reunion("old", D(2026, 12, 2, 18), [zoom.archivo("o", D(2026, 12, 2, 18), 11)])],
                    D(2026, 12, 3, 9))
    assert not r.papelera and not r.bajadas


def test_tramo_aun_procesandose_bloquea_bajada_y_papelera(zoom):
    r = zoom.correr([zoom.reunion("q", D(2026, 12, 11, 18), [
        zoom.archivo("q1", D(2026, 12, 11, 18), 11),
        zoom.archivo("q2", D(2026, 12, 11, 18, 40), 11, status="processing")])], D(2026, 12, 11, 21))
    assert not r.papelera and not r.bajadas and not r.g.mats


def test_grabada_tambien_en_el_pc_publica_la_local_y_no_baja_la_nube(zoom, videos):
    def local(zd):
        d = zd / "2026-12-14 18.00.04 Clase"
        d.mkdir()
        shutil.copy(videos["largo"], d / "video1.mp4")
        v = D(2026, 12, 14, 18, 11).timestamp()
        os.utime(d / "video1.mp4", (v, v))

    r = zoom.correr([zoom.reunion("l", D(2026, 12, 14, 18), [zoom.archivo("l1", D(2026, 12, 14, 18), 11)])],
                    D(2026, 12, 14, 21), pasadas=2, preparar=local)
    assert r.papelera == ["l"] and not r.bajadas and len(r.g.files) == 1


def test_recien_terminada_espera_por_si_hay_copia_local(zoom):
    r = zoom.correr([zoom.reunion("r", D(2026, 12, 15, 18), [zoom.archivo("r1", D(2026, 12, 15, 18), 11)])],
                    D(2026, 12, 15, 18, 20))
    assert not r.bajadas


def _borrada(rebajadas):
    return {"carpetas": {}, "avisos": [], "clases": {}, "nube": {"k": {
        "tema": "Clase", "inicio": "2026-12-16T18:00:00", "rebajadas": rebajadas,
        "archivos": {"k1": {"carpeta": "2026-12-16 18.00.00 Clase (nube)", "descargado": True}}}}}


def test_carpeta_borrada_a_mano_se_vuelve_a_bajar(zoom):
    r = zoom.correr([zoom.reunion("k", D(2026, 12, 16, 18), [zoom.archivo("k1", D(2026, 12, 16, 18), 11)])],
                    D(2026, 12, 16, 21), semilla=_borrada(0))
    assert r.bajadas == ["k1"] and r.papelera == ["k"]
    assert any("de nuevo" in c for c in r.g.correos)


def test_borrada_dos_veces_se_deja_en_la_nube(zoom):
    r = zoom.correr([zoom.reunion("k", D(2026, 12, 16, 18), [zoom.archivo("k1", D(2026, 12, 16, 18), 11)])],
                    D(2026, 12, 16, 21), semilla=_borrada(1))
    assert not r.bajadas and not r.papelera and len(r.g.correos) == 1
