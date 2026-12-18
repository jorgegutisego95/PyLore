import os

import pytest
from fastapi.testclient import TestClient

from pylore.jobs import GestorTrabajos
from pylore.web.server import crear_app

CABECERA = {"X-PyLore": "1"}


@pytest.fixture
def cliente(carpeta_app):
    (carpeta_app / ".env").write_text("GEMINI_API_KEY=AIzaClaveDePrueba1234567890\n", encoding="utf-8")
    gestor = GestorTrabajos(carpeta_app / "data")  # sin iniciar el hilo: no traduce de verdad
    return TestClient(crear_app(gestor, 8765)), gestor


def test_salud_y_estado_sin_secretos(cliente):
    c, _ = cliente
    assert c.get("/api/salud").json()["app"] == "pylore"
    estado = c.get("/api/estado")
    assert estado.status_code == 200
    assert "AIzaClaveDePrueba1234567890" not in estado.text
    assert estado.json()["proveedor"]["configurado"] is True


def test_host_ajeno_rechazado(cliente):
    c, _ = cliente
    assert c.get("/api/salud", headers={"Host": "ataque.example.com"}).status_code == 403


def test_post_sin_cabecera_rechazado(cliente):
    c, _ = cliente
    assert c.post("/api/ajustes/restablecer").status_code == 403
    assert c.post("/api/ajustes/restablecer", headers=CABECERA).status_code == 200


def test_subir_pdf_lo_pone_en_cola(cliente, fabrica_pdf, carpeta_app):
    c, gestor = cliente
    pdf = fabrica_pdf("Mi manual.pdf", ["Texto"])
    r = c.post("/api/subir", headers=CABECERA, files={"archivos": ("Mi manual.pdf", pdf.read_bytes(), "application/pdf")},
               data={"opciones": '{"paginas": "1", "salida": "mono"}'})
    assert r.status_code == 200, r.text
    t = gestor.obtener(r.json()["anadidos"][0])
    assert t.estado.value == "preparado" and t.opciones["paginas"] == "1"  # espera a que el usuario confirme
    assert c.post(f"/api/trabajos/{t.id}/confirmar", headers=CABECERA).status_code == 200
    assert t.estado.value == "en_cola"
    assert c.post(f"/api/trabajos/{t.id}/confirmar", headers=CABECERA).status_code == 409
    assert (carpeta_app / "manuales" / "Mi manual.pdf").is_file()
    # Subir el mismo archivo otra vez reutiliza el trabajo y no duplica el PDF.
    r2 = c.post("/api/subir", headers=CABECERA, files={"archivos": ("Mi manual.pdf", pdf.read_bytes(), "application/pdf")},
                data={"opciones": '{"paginas": "1", "salida": "mono"}'})
    assert r2.json()["anadidos"] == r.json()["anadidos"]
    assert len(list((carpeta_app / "manuales").glob("*.pdf"))) == 1


def test_subir_algo_que_no_es_pdf(cliente):
    c, _ = cliente
    r = c.post("/api/subir", headers=CABECERA, files={"archivos": ("falso.pdf", b"hola", "application/pdf")})
    assert r.status_code == 400 and "no es un PDF" in r.json()["detail"]


def test_opciones_no_validas(cliente, fabrica_pdf):
    c, _ = cliente
    pdf = fabrica_pdf("a.pdf", ["x"])
    r = c.post("/api/subir", headers=CABECERA, files={"archivos": ("a.pdf", pdf.read_bytes(), "application/pdf")},
               data={"opciones": '{"paginas": "1; rm -rf"}'})
    assert r.status_code == 400


def test_traducir_rutas_y_cancelar(cliente, fabrica_pdf, tmp_path):
    c, gestor = cliente
    fabrica_pdf("uno.pdf", ["x"])
    fabrica_pdf("dos.pdf", ["y"])
    (tmp_path / "traducidos").mkdir()
    fabrica_pdf("traducidos/uno-es.pdf", ["z"])  # salidas previas no se vuelven a traducir
    r = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(tmp_path)], "recursivo": True, "opciones": {}})
    ids = r.json()["anadidos"]
    assert len(ids) == 2
    assert c.post(f"/api/trabajos/{ids[0]}/cancelar", headers=CABECERA).status_code == 200
    assert gestor.obtener(ids[0]).estado.value == "cancelado"
    assert c.get("/api/historial").json()["historial"][0]["id"] == ids[0]


def test_explorar_lista_carpetas_y_pdfs(cliente, fabrica_pdf, tmp_path):
    c, _ = cliente
    fabrica_pdf("libro.pdf", ["x"])
    (tmp_path / "sub").mkdir()
    (tmp_path / "nota.txt").write_text("x")
    r = c.get("/api/explorar", params={"ruta": str(tmp_path)}).json()
    nombres = {(e["nombre"], e["tipo"]) for e in r["entradas"]}
    assert ("libro.pdf", "pdf") in nombres and ("sub", "carpeta") in nombres
    assert all(n != "nota.txt" for n, _ in nombres)


def test_ajustes_validacion(cliente):
    c, _ = cliente
    assert c.put("/api/ajustes", headers=CABECERA, json={"nivel_razonamiento": "minimal"}).status_code == 400
    r = c.put("/api/ajustes", headers=CABECERA, json={"nivel_razonamiento": "high", "concurrencia": 2})
    assert r.status_code == 200 and r.json()["nivel_razonamiento"] == "high"


def test_cola_espera_al_boton_tras_reiniciar(carpeta_app, fabrica_pdf):
    from pylore.engine.pipeline import OpcionesTraduccion

    g1 = GestorTrabajos(carpeta_app / "data")
    t = g1.anadir(fabrica_pdf("m.pdf", ["x"]), OpcionesTraduccion(paginas="1"))
    g2 = GestorTrabajos(carpeta_app / "data")  # simula volver a abrir el programa
    reanudado = g2.obtener(t.id)
    assert reanudado is not None and reanudado.estado.value == "preparado" and reanudado.interrumpido


def test_cola_pausa_mover_y_reintentar(cliente, fabrica_pdf, tmp_path):
    c, gestor = cliente
    a, b = fabrica_pdf("a.pdf", ["x"]), fabrica_pdf("b.pdf", ["y"])
    ids = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(a), str(b)], "opciones": {}}).json()["anadidos"]
    assert c.post("/api/cola/pausa", headers=CABECERA, json={"pausada": True}).json()["pausada"] is True
    c.post(f"/api/trabajos/{ids[1]}/mover", headers=CABECERA, json={"delta": -1})
    assert [t["id"] for t in c.get("/api/estado").json()["trabajos"]] == [ids[1], ids[0]]
    c.post(f"/api/trabajos/{ids[0]}/cancelar", headers=CABECERA)
    assert c.post(f"/api/trabajos/{ids[0]}/reintentar", headers=CABECERA).status_code == 200
    assert gestor.obtener(ids[0]).estado.value == "en_cola"


def test_estimacion_al_encolar(cliente, fabrica_pdf):
    c, gestor = cliente
    pdf = fabrica_pdf("e.pdf", ["Un párrafo de prueba.\n\nOtro párrafo distinto."])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {}}).json()["anadidos"][0]
    assert gestor.obtener(i).estimacion["peticiones"] >= 1


def test_vista_previa_original(cliente, fabrica_pdf):
    c, _ = cliente
    pdf = fabrica_pdf("v.pdf", ["página uno", "página dos"])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {}}).json()["anadidos"][0]
    v = c.get(f"/api/trabajos/{i}/vista").json()
    assert v["paginas_documento"] == 2 and v["hay_traduccion"] is False
    r = c.get(f"/api/trabajos/{i}/pagina/2", params={"lado": "original", "ancho": 300})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:3] == b"\xff\xd8\xff"
    assert c.get(f"/api/trabajos/{i}/pagina/1", params={"lado": "traducido"}).status_code == 404


def test_vista_previa_ve_el_pdf_nuevo_si_cambia(cliente, fabrica_pdf):
    """El PDF se queda abierto entre páginas; si se sustituye (un tramo nuevo), se dibuja el nuevo."""
    c, _ = cliente
    pdf = fabrica_pdf("v.pdf", ["página uno"])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {}}).json()["anadidos"][0]
    antes = c.get(f"/api/trabajos/{i}/pagina/1", params={"ancho": 300}).content
    assert c.get(f"/api/trabajos/{i}/pagina/2", params={"ancho": 300}).status_code == 404
    nuevo = fabrica_pdf("otro.pdf", ["texto distinto en la primera", "y una segunda página"])
    pdf.write_bytes(nuevo.read_bytes())
    os.utime(pdf, (pdf.stat().st_atime, pdf.stat().st_mtime + 5))
    assert c.get(f"/api/trabajos/{i}/pagina/1", params={"ancho": 300}).content != antes
    assert c.get(f"/api/trabajos/{i}/pagina/2", params={"ancho": 300}).status_code == 200


def test_proveedores_y_enlaces(cliente):
    c, _ = cliente
    p = c.get("/api/proveedores").json()["proveedores"]
    assert {x["proveedor"] for x in p} == {"gemini", "openai", "anthropic"}
    assert c.post("/api/abrir-url", headers=CABECERA, json={"url": "https://ejemplo.malo/"}).status_code == 400
    assert c.put("/api/proveedores/gemini/clave", headers=CABECERA, json={"clave": "con espacios dentro"}).status_code == 400
    assert c.put("/api/proveedores/inexistente/clave", headers=CABECERA, json={"clave": "x"}).status_code == 404


def test_glosario_por_la_api(cliente):
    c, _ = cliente
    r = c.put("/api/glosario", headers=CABECERA, json={"entradas": [{"original": "saving throw", "traduccion": "tirada de salvación"}, {"original": "", "traduccion": "x"}]})
    assert r.json()["total"] == 1
    assert c.get("/api/glosario").json()["entradas"] == [{"original": "saving throw", "traduccion": "tirada de salvación", "idioma": "es"}]
    c.put("/api/glosario", headers=CABECERA, json={"entradas": [{"original": "hit points", "traduccion": "pontos de vida", "idioma": "pt-br"},
                                                                {"original": "x", "traduccion": "y", "idioma": "klingon"}]})
    assert [e["idioma"] for e in c.get("/api/glosario").json()["entradas"]] == ["pt-BR", "es"]


def test_idioma_de_destino_en_las_opciones(cliente, fabrica_pdf):
    c, gestor = cliente
    pdf = fabrica_pdf("Libro.pdf", ["Texto"])
    assert {"codigo": "zh-CN", "nombre": "Chino simplificado"} in c.get("/api/estado").json()["idiomas"]
    r = c.post("/api/subir", headers=CABECERA, files={"archivos": ("Libro.pdf", pdf.read_bytes(), "application/pdf")},
               data={"opciones": '{"lang_out": "pt-br"}'})
    assert gestor.obtener(r.json()["anadidos"][0]).opciones["lang_out"] == "pt-BR"
    r = c.post("/api/subir", headers=CABECERA, files={"archivos": ("Libro.pdf", pdf.read_bytes(), "application/pdf")},
               data={"opciones": '{"lang_out": "xx"}'})
    assert r.status_code == 400


def test_confirmar_todo_y_quitar_pendiente(cliente, fabrica_pdf):
    c, gestor = cliente
    a, b, d = fabrica_pdf("a.pdf", ["x"]), fabrica_pdf("b.pdf", ["y"]), fabrica_pdf("d.pdf", ["z"])
    ids = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(a), str(b), str(d)], "opciones": {}}).json()["anadidos"]
    assert {gestor.obtener(i).estado.value for i in ids} == {"preparado"}
    assert c.delete(f"/api/trabajos/{ids[2]}", headers=CABECERA).status_code == 200  # quitar sin empezar
    assert gestor.obtener(ids[2]) is None and c.get("/api/historial").json()["historial"] == []
    assert c.post("/api/cola/confirmar-todo", headers=CABECERA).json()["confirmados"] == 2
    assert {gestor.obtener(i).estado.value for i in ids[:2]} == {"en_cola"}
    directo = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(d)], "opciones": {}, "confirmar": False}).json()
    assert gestor.obtener(directo["anadidos"][0]).estado.value == "en_cola"


def test_ya_traducido_se_pregunta_y_se_sobrescribe(cliente, fabrica_pdf):
    from pylore.engine.pipeline import OpcionesTraduccion, rutas_salida

    c, gestor = cliente
    pdf = fabrica_pdf("hecho.pdf", ["Texto ya traducido."])
    mono, _ = rutas_salida(pdf, None, OpcionesTraduccion().lang_out)
    mono.parent.mkdir(parents=True, exist_ok=True)
    mono.write_bytes(pdf.read_bytes())  # una traducción anterior (cualquier PDF válido)
    nuevo = fabrica_pdf("nuevo.pdf", ["Sin traducir."])
    ids = c.post("/api/traducir-rutas", headers=CABECERA,
                 json={"rutas": [str(pdf), str(nuevo)], "opciones": {"salida": "mono"}}).json()["anadidos"]
    hecho, sin_hacer = gestor.obtener(ids[0]), gestor.obtener(ids[1])
    assert hecho.ya_traducido and not sin_hacer.ya_traducido
    # Sin sobrescribir: se conserva la anterior (el motor la reutilizará).
    assert c.post(f"/api/trabajos/{ids[1]}/confirmar", headers=CABECERA).status_code == 200
    # Sobrescribiendo: se borra la anterior y se rehace sin caché.
    assert c.post(f"/api/trabajos/{ids[0]}/confirmar", headers=CABECERA, json={"sobrescribir": True}).status_code == 200
    t = gestor.obtener(ids[0])
    assert not mono.exists() and not t.ya_traducido
    assert t.opciones["forzar"] and t.opciones["ignorar_cache"]


# --- Funciones nuevas: buscador del visor, términos del manual y EPUB -------------------------
TEXTO_NEHWON = [
    "The city of Lankhmar stands by the Inner Sea. Travellers reach Lankhmar by ship. The Gray Mouser lives in Lankhmar.",
    "In Nehwon, the Gray Mouser and Fafhrd fight. Many say Lankhmar is old. The Inner Sea is wide and the Inner Sea is deep.",
    "Fafhrd drinks in Lankhmar. Later Fafhrd sails to Nehwon again, and Nehwon smiles. The law of the city is the law, later.",
]


def test_buscar_en_el_visor(cliente, fabrica_pdf):
    c, gestor = cliente
    pdf = fabrica_pdf("buscar.pdf", TEXTO_NEHWON + ["The Fatesworn are not Fate itself."])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {}}).json()["anadidos"][0]
    r = c.get(f"/api/trabajos/{i}/buscar", params={"q": "fafhrd"}).json()
    # Cada aparición, en orden de lectura, con su recuadro para resaltarla y un extracto.
    assert [x["pagina"] for x in r["resultados"]] == [2, 3, 3]
    primero = r["resultados"][0]
    assert primero["texto"] == "Fafhrd" and "Gray Mouser and" in primero["antes"] and primero["despues"].startswith("fight")
    assert len(primero["cajas"]) == 1 and primero["cajas"][0][2] > primero["cajas"][0][0]
    # Palabras completas: «fate» no encuentra «Fatesworn»; varias palabras seguidas, sí.
    assert [x["texto"] for x in c.get(f"/api/trabajos/{i}/buscar", params={"q": "fate"}).json()["resultados"]] == ["Fate"]
    assert len(c.get(f"/api/trabajos/{i}/buscar", params={"q": "inner sea"}).json()["resultados"]) == 3
    assert c.get(f"/api/trabajos/{i}/buscar", params={"q": "x"}).json()["resultados"] == []  # demasiado corta
    assert c.get("/api/trabajos/noexiste/buscar", params={"q": "abc"}).status_code == 404


def test_buscar_en_la_traduccion_no_mezcla_idiomas(cliente, fabrica_pdf):
    """Se busca en el documento elegido: un término inglés no devuelve páginas de la traducción donde ya
    está traducido, ni al revés. El PDF parcial tiene el documento entero (numeración original)."""
    c, gestor = cliente
    pdf = fabrica_pdf("orig.pdf", ["uno", "dos", "the sword of Lankhmar"])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {}}).json()["anadidos"][0]
    parcial = fabrica_pdf("parcial.pdf", ["uno", "dos", "la espada de Lankhmar"])  # traducida solo la página 3
    t = gestor.obtener(i)
    t.parcial, t.paginas_hechas = str(parcial), [3]
    traduccion = c.get(f"/api/trabajos/{i}/buscar", params={"q": "espada", "lado": "traduccion"}).json()["resultados"]
    assert [(x["pagina"], x["texto"]) for x in traduccion] == [(3, "espada")]
    assert c.get(f"/api/trabajos/{i}/buscar", params={"q": "espada"}).json()["resultados"] == []  # no está en el original
    assert c.get(f"/api/trabajos/{i}/buscar", params={"q": "sword", "lado": "traduccion"}).json()["resultados"] == []


def test_capa_de_texto_de_una_pagina(cliente, fabrica_pdf):
    c, gestor = cliente
    pdf = fabrica_pdf("texto.pdf", ["Hola mundo", "Segunda página"])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {}}).json()["anadidos"][0]
    r = c.get(f"/api/trabajos/{i}/texto/2").json()
    assert [w[4] for w in r["palabras"]] == ["Segunda", "página"] and r["ancho"] > 0
    assert c.get(f"/api/trabajos/{i}/texto/9").status_code == 404
    assert c.get(f"/api/trabajos/{i}/texto/1", params={"lado": "traducido"}).status_code == 404  # aún sin traducir


def test_terminos_del_manual(cliente, fabrica_pdf):
    c, _ = cliente
    pdf = fabrica_pdf("nehwon.pdf", TEXTO_NEHWON)
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {"lang_out": "fr"}}).json()["anadidos"][0]
    r = c.get(f"/api/trabajos/{i}/terminos").json()
    nombres = {x["original"]: x["veces"] for x in r["terminos"]}
    assert r["lang_out"] == "fr"
    assert nombres == {"Lankhmar": 5, "Nehwon": 3, "Inner Sea": 3, "Fafhrd": 3}  # Gray Mouser: solo 2 veces
    assert "The" not in nombres and "Law" not in nombres and "Many" not in nombres  # palabras corrientes
    # Lo que ya está en el glosario no se vuelve a proponer.
    c.put("/api/glosario", headers=CABECERA, json={"entradas": [{"original": "Lankhmar", "traduccion": "Lankhmar", "idioma": "fr"}]})
    assert "Lankhmar" not in {x["original"] for x in c.get(f"/api/trabajos/{i}/terminos").json()["terminos"]}



def test_terminos_extraidos_por_el_motor_van_primero(cliente, fabrica_pdf, monkeypatch):
    """La terminología que BabelDOC extrajo y tradujo se ofrece primero, con su traducción, y no se
    vuelve a pedir al modelo."""
    import pylore.glossary as glos

    c, gestor = cliente
    pdf = fabrica_pdf("nehwon.pdf", TEXTO_NEHWON)
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {}}).json()["anadidos"][0]
    gestor.obtener(i).terminos = [{"original": "Fafhrd", "traduccion": "Fafhrd"}, {"original": "Inner Sea", "traduccion": "Mar Interior"}]
    pedidos = []
    monkeypatch.setattr(glos, "proponer_traducciones", lambda ts, *a: pedidos.extend(x["original"] for x in ts) or {})
    r = c.get(f"/api/trabajos/{i}/terminos").json()["terminos"]
    assert [(x["original"], x["propuesta"], x["tipo"]) for x in r[:2]] == [("Fafhrd", "Fafhrd", "babeldoc"), ("Inner Sea", "Mar Interior", "babeldoc")]
    assert [x["original"] for x in r].count("Fafhrd") == 1
    assert "Fafhrd" not in pedidos and "Inner Sea" not in pedidos


def test_epub_del_traducido(cliente, fabrica_pdf):
    import zipfile

    c, gestor = cliente
    pdf = fabrica_pdf("libro.pdf", ["Capítulo de prueba", "Second page of the book."])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {}}).json()["anadidos"][0]
    assert c.get(f"/api/trabajos/{i}/descargar/epub").status_code == 404  # aún no hay traducción
    mono = fabrica_pdf("libro-es.pdf", ["La espada y la bru-\njería de Lankhmar.", "Segunda página del libro."])
    gestor.obtener(i).mono = str(mono)
    r = c.get(f"/api/trabajos/{i}/descargar/epub")
    assert r.status_code == 200 and r.headers["content-type"] == "application/epub+zip"
    destino = mono.with_suffix(".epub")
    assert destino.is_file()
    with zipfile.ZipFile(destino) as z:
        assert z.namelist()[0] == "mimetype" and z.read("mimetype") == b"application/epub+zip"
        assert z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        textos = " ".join(z.read(n).decode() for n in z.namelist() if n.startswith("OEBPS/cap"))
    assert "Segunda página del libro." in textos and "brujería" in textos
    # El mismo libro en Markdown (zip con el .md y sus imágenes).
    r = c.get(f"/api/trabajos/{i}/descargar/markdown")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(mono.with_name("libro-es-markdown.zip")) as z:
        md = z.read("libro.md").decode("utf-8")
    assert md.startswith("# libro\n") and "Segunda página del libro." in md
    assert c.get(f"/api/trabajos/{i}/descargar/otra-cosa").status_code == 404


def test_retraducir_una_pagina_la_sustituye(cliente, fabrica_pdf, monkeypatch):
    import pymupdf

    from pylore.engine.pipeline import ResultadoTraduccion

    c, gestor = cliente
    pdf = fabrica_pdf("manual.pdf", ["uno", "dos", "tres"])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {"salida": "mono"}}).json()["anadidos"][0]
    assert c.post(f"/api/trabajos/{i}/retraducir-pagina", headers=CABECERA, json={"pagina": 2}).status_code == 400  # sin terminar
    original = gestor.obtener(i)
    original.mono = str(fabrica_pdf("manual-es.pdf", ["UNO viejo", "DOS mal", "TRES viejo"]))
    original.estado = original.estado.__class__.TERMINADO
    assert c.post(f"/api/trabajos/{i}/retraducir-pagina", headers=CABECERA, json={"pagina": 9}).status_code == 400
    r = c.post(f"/api/trabajos/{i}/retraducir-pagina", headers=CABECERA, json={"pagina": 2})
    assert r.status_code == 200
    nuevo = gestor.obtener(r.json()["id"])
    assert nuevo.sustituye == {"trabajo": i, "pagina": 2} and nuevo.opciones["paginas"] == "2"
    assert nuevo.opciones["forzar"] and nuevo.opciones["ignorar_cache"] and "página 2" in nuevo.nombre

    # Simula que el motor termina la página: se sustituye en el PDF del trabajo original.
    pieza = fabrica_pdf("manual.p2-es.pdf", ["DOS bien"])

    class MotorFalso:
        def traducir(self, *a, **k):
            return ResultadoTraduccion(pdf_original=pdf, mono=pieza, bilingue=None, paginas_traducidas=1)

    import pylore.jobs as tr_mod

    monkeypatch.setattr(tr_mod, "motor", lambda: MotorFalso())
    gestor._procesar(nuevo)
    with pymupdf.open(original.mono) as doc:
        assert [p.get_text().strip() for p in doc] == ["UNO viejo", "DOS bien", "TRES viejo"]
    assert not pieza.exists() and nuevo.mono == original.mono and "sustituida" in nuevo.mensaje


@pytest.mark.parametrize("paginas_trabajo, pieza_completa", [(None, True), (None, False), ("2-3", True)])
def test_retraducir_sustituye_con_el_documento_entero(cliente, fabrica_pdf, monkeypatch, paginas_trabajo, pieza_completa):
    """El motor devuelve el PDF traducido con el documento ENTERO (numeración original), no una sola
    página: antes la sustitución exigía una página y el PDF del trabajo nunca se actualizaba (quedaba
    aparte «manual.p2-es.pdf»). También con un trabajo que solo tradujo parte del manual."""
    import pymupdf

    from pylore.engine.pipeline import ResultadoTraduccion

    c, gestor = cliente
    pdf = fabrica_pdf("manual.pdf", ["uno", "dos", "tres"])
    opciones = {"salida": "ambas"} | ({"paginas": paginas_trabajo} if paginas_trabajo else {})
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": opciones}).json()["anadidos"][0]
    original = gestor.obtener(i)
    original.mono = str(fabrica_pdf("manual-es.pdf", ["UNO viejo", "DOS mal", "TRES viejo"]))
    bilingue = ["DOS mal | dos", "TRES | tres"] if paginas_trabajo else ["UNO | uno", "DOS mal | dos", "TRES | tres"]
    original.bilingue = str(fabrica_pdf("manual-es-bilingue.pdf", bilingue))
    original.estado = original.estado.__class__.TERMINADO
    nuevo = gestor.obtener(c.post(f"/api/trabajos/{i}/retraducir-pagina", headers=CABECERA, json={"pagina": 2}).json()["id"])
    textos = ["uno", "DOS bien", "tres"] if pieza_completa else ["DOS bien"]
    pieza = fabrica_pdf("manual.p2-es.pdf", textos)
    pieza_bil = fabrica_pdf("manual.p2-es-bilingue.pdf", ["DOS bien | dos"])

    class MotorFalso:
        def traducir(self, *a, **k):
            return ResultadoTraduccion(pdf_original=pdf, mono=pieza, bilingue=pieza_bil, paginas_traducidas=1)

    import pylore.jobs as tr_mod

    monkeypatch.setattr(tr_mod, "motor", lambda: MotorFalso())
    gestor._procesar(nuevo)
    with pymupdf.open(original.mono) as doc:
        assert [p.get_text().strip() for p in doc] == ["UNO viejo", "DOS bien", "TRES viejo"]
    with pymupdf.open(original.bilingue) as doc:
        assert "DOS bien | dos" in [p.get_text().strip() for p in doc]
    assert not pieza.exists() and not pieza_bil.exists()


def test_la_pagina_carga_todos_sus_recursos(cliente):
    """Cada CSS, JS e icono que enlaza index.html se sirve (si no, la interfaz sale sin estilos)."""
    import re

    c, _ = cliente
    html = c.get("/").text
    enlaces = set(re.findall(r'(?:href|src)="(/[^"]+)"', html))
    assert {"/static/styles.css", "/static/app.js", "/static/icon.svg"} <= enlaces
    for enlace in enlaces:
        assert c.get(enlace).status_code == 200, enlace


def test_exportar_todo_devuelve_un_zip(cliente):
    import io
    import zipfile

    c, _ = cliente
    r = c.get("/api/diagnostico")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "pylore-diagnostico-" in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert {"version.json", "ajustes.json", "uso.json", "trabajos.json"} <= set(z.namelist())
    assert c.post("/api/diagnostico/guardar-como", headers=CABECERA).status_code == 409  # solo en la ventana propia


def test_retraducir_conserva_los_marcadores(cliente, fabrica_pdf, monkeypatch):
    import pymupdf

    from pylore.engine.pipeline import ResultadoTraduccion

    c, gestor = cliente
    pdf = fabrica_pdf("libro.pdf", ["uno", "dos", "tres"])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {"salida": "mono"}}).json()["anadidos"][0]
    original = gestor.obtener(i)
    original.mono = str(fabrica_pdf("libro-es.pdf", ["UNO", "DOS mal", "TRES"]))
    with pymupdf.open(original.mono) as d:
        d.set_toc([[1, "Uno", 1], [1, "Dos", 2], [1, "Tres", 3]])
        d.saveIncr()
    original.estado = original.estado.__class__.TERMINADO
    nuevo = gestor.obtener(c.post(f"/api/trabajos/{i}/retraducir-pagina", headers=CABECERA, json={"pagina": 2}).json()["id"])
    pieza = fabrica_pdf("libro.p2-es.pdf", ["uno", "DOS bien", "tres"])

    class MotorFalso:
        def traducir(self, *a, **k):
            return ResultadoTraduccion(pdf_original=pdf, mono=pieza, bilingue=None, paginas_traducidas=1)

    import pylore.jobs as tr_mod

    monkeypatch.setattr(tr_mod, "motor", lambda: MotorFalso())
    gestor._procesar(nuevo)
    with pymupdf.open(original.mono) as d:
        assert d.get_toc() == [[1, "Uno", 1], [1, "Dos", 2], [1, "Tres", 3]]
        assert d[1].get_text().strip() == "DOS bien"


def test_terminos_con_traduccion_propuesta(cliente, fabrica_pdf, monkeypatch):
    """«Fate» se proponía con traducción «Fate». Ahora: los nombres que la traducción deja igual se
    proponen igual (sin gastar cuota) y el resto se pide al modelo en una sola petición."""
    c, gestor = cliente
    textos = ["In Lankhmar the Fate of thieves is grim. Ask Lankhmar about Fate, and Lankhmar answers. Fate waits."] * 3
    pdf = fabrica_pdf("fate.pdf", textos)
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {"lang_out": "es"}}).json()["anadidos"][0]
    t = gestor.obtener(i)
    trad = ["En Lankhmar el Destino de los ladrones es sombrío. Pregunta a Lankhmar por el Destino, y Lankhmar responde. El Destino espera."] * 3
    t.parcial, t.paginas_hechas = str(fabrica_pdf("fate-es.pdf", trad)), [1, 2, 3]
    peticiones = []

    def proponer(terminos, lang_in, lang_out):
        peticiones.append([x["original"] for x in terminos])
        return {0: "Destino"}

    monkeypatch.setattr("pylore.glossary.proponer_traducciones", proponer)
    r = c.get(f"/api/trabajos/{i}/terminos").json()["terminos"]
    propuestas = {x["original"]: (x["tipo"], x["propuesta"]) for x in r}
    assert propuestas["Lankhmar"] == ("igual", "Lankhmar")
    assert propuestas["Fate"] == ("traducir", "Destino")
    assert len(peticiones) == 1 and "Fate" in peticiones[0] and "Lankhmar" not in peticiones[0]  # una sola petición


def test_corregir_parrafo_desde_la_vista(cliente, fabrica_pdf):
    import pymupdf

    c, gestor = cliente
    pdf = fabrica_pdf("libro.pdf", ["Page one", "Page two"])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {"paginas": "2"}}).json()["anadidos"][0]
    assert c.get(f"/api/trabajos/{i}/parrafos/2").status_code == 409  # sin terminar
    t = gestor.obtener(i)
    t.mono = str(fabrica_pdf("libro.p2-es.pdf", ["Página uno", "Página dos con un error de traducción."]))
    bil = pymupdf.open()
    bil.new_page(width=1190, height=842).insert_text((50, 80), "vieja")
    ruta_bil = pdf.with_name("libro.p2-es-bilingue.pdf")
    bil.save(ruta_bil)
    t.bilingue = str(ruta_bil)
    t.estado = t.estado.__class__.TERMINADO
    assert c.get(f"/api/trabajos/{i}/parrafos/1").status_code == 404  # no forma parte de la traducción
    datos = c.get(f"/api/trabajos/{i}/parrafos/2").json()
    caja = datos["parrafos"][0]["caja"]
    assert "error de traducción" in datos["parrafos"][0]["html"]

    r = c.post(f"/api/trabajos/{i}/corregir", json={"pagina": 2, "caja": caja, "html": "Página dos bien"})
    assert r.status_code == 403  # sin la cabecera anti-CSRF
    r = c.post(f"/api/trabajos/{i}/corregir", headers=CABECERA, json={"pagina": 2, "caja": caja, "html": "Página dos <i>bien</i><script>x</script>"})
    assert r.status_code == 200 and r.json()["html"] == "Página dos <i>bien</i>x" and r.json()["bilingue"] is True
    with pymupdf.open(t.mono) as d:
        assert "bien" in d[1].get_text() and "error" not in d[1].get_text()
    with pymupdf.open(ruta_bil) as d:
        assert "bien" in d[0].get_text() and "vieja" not in d[0].get_text()
    # La caja ya no coincide con nada; peticiones mal formadas; texto que no cabe.
    assert c.post(f"/api/trabajos/{i}/corregir", headers=CABECERA, json={"pagina": 2, "caja": [400, 700, 500, 800], "html": "x"}).status_code == 409
    assert c.post(f"/api/trabajos/{i}/corregir", headers=CABECERA, json={"pagina": "dos", "caja": caja, "html": "x"}).status_code == 400
    assert c.post(f"/api/trabajos/{i}/corregir", headers=CABECERA, json={"pagina": 2, "caja": [1, 2], "html": "x"}).status_code == 400
    caja = c.get(f"/api/trabajos/{i}/parrafos/2").json()["parrafos"][0]["caja"]
    r = c.post(f"/api/trabajos/{i}/corregir", headers=CABECERA, json={"pagina": 2, "caja": caja, "html": "palabra " * 700})
    assert r.status_code == 422


def test_actualizacion_desde_la_interfaz(cliente, monkeypatch):
    from pylore import updater as A

    c, _ = cliente
    act = c.app.state.actualizador
    llamadas = []
    monkeypatch.setattr(act, "comprobar", lambda forzar=False, esperar=False: llamadas.append(forzar) or {"fase": "comprobando"})
    assert c.get("/api/actualizacion").json()["fase"] == "nada" and llamadas == []  # solo el estado
    c.put("/api/ajustes", headers=CABECERA, json={"buscar_actualizaciones": False})
    c.get("/api/actualizacion?comprobar=1")
    assert llamadas == []  # el ajuste apagado: no pregunta a GitHub al arrancar
    c.get("/api/actualizacion?forzar=1")
    assert llamadas == [True]  # el botón «Buscar actualizaciones» sí
    c.put("/api/ajustes", headers=CABECERA, json={"buscar_actualizaciones": True})
    c.get("/api/actualizacion?comprobar=1")
    assert llamadas == [True, False]
    # Instalar o reiniciar sin nada preparado: 409 con mensaje, y la cabecera anti-CSRF es obligatoria.
    assert c.post("/api/actualizacion/descargar").status_code == 403
    r = c.post("/api/actualizacion/descargar", headers=CABECERA)
    assert r.status_code == 409 and r.json()["detail"]
    assert c.post("/api/actualizacion/aplicar", headers=CABECERA).status_code == 409
    assert c.post("/api/actualizacion/aplicar").status_code == 403
    # Enlaces de las notas: solo páginas de versiones de PyLore en GitHub.
    abiertas = []
    monkeypatch.setattr("pylore.system.abrir_url", abiertas.append)
    for url in (A.PAGINA_VERSIONES + "tag/v0.4.0", A.PAGINA_VERSIONES + "latest"):
        assert c.post("/api/abrir-url", headers=CABECERA, json={"url": url}).status_code == 200
    for url in (A.PAGINA_VERSIONES + "tag/v0.4.0/../../x", "https://github.com/otro/PyLore/releases/tag/v1.0.0", A.PAGINA_VERSIONES + "tag/v1 x"):
        assert c.post("/api/abrir-url", headers=CABECERA, json={"url": url}).status_code == 400
    assert len(abiertas) == 2


def test_retraducir_con_otro_modelo(cliente, fabrica_pdf):
    """«Retraducir esta página» con un modelo más potente solo para ella: va primero y la cadena de
    Ajustes queda de respaldo. Un modelo o nivel inventado se rechaza."""
    c, gestor = cliente
    pdf = fabrica_pdf("manual.pdf", ["uno", "dos"])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {"salida": "mono"}}).json()["anadidos"][0]
    original = gestor.obtener(i)
    original.mono = str(fabrica_pdf("manual-es.pdf", ["UNO", "DOS"]))
    original.estado = original.estado.__class__.TERMINADO
    url = f"/api/trabajos/{i}/retraducir-pagina"
    for malo in ({"proveedor": "inventado", "modelo": "x"}, {"proveedor": "gemini", "modelo": ""},
                 {"proveedor": "gemini", "modelo": "a b"}, {"proveedor": "gemini", "modelo": "m", "nivel": "extremo"}, "texto"):
        assert c.post(url, headers=CABECERA, json={"pagina": 2, "modelo": malo}).status_code == 400, malo
    r = c.post(url, headers=CABECERA, json={"pagina": 2, "modelo": {"proveedor": "anthropic", "modelo": "claude-opus-5-5", "nivel": "high"}})
    assert r.status_code == 200
    assert gestor.obtener(r.json()["id"]).opciones["modelo_preferido"] == {"proveedor": "anthropic", "modelo": "claude-opus-5-5", "nivel": "high"}
    r = c.post(url, headers=CABECERA, json={"pagina": 1, "modelo": None})
    assert gestor.obtener(r.json()["id"]).opciones["modelo_preferido"] is None


def test_cadena_con_modelo_preferido(monkeypatch):
    from pylore import config
    from pylore.engine import pipeline

    creados = []

    def crear(proveedor, modelo, nivel, espera):
        creados.append((proveedor, modelo, nivel))
        return type("Cliente", (), {"modelo": modelo})()

    monkeypatch.setattr(pipeline, "crear_cliente", crear)
    ajustes = config.Ajustes(proveedor="gemini", modelo="gemini-3.8-flash", nivel_razonamiento="low", respaldo_ligero=False,
                             respaldo=[{"proveedor": "openai", "modelo": "gpt-x", "nivel": "low"}])
    pipeline.crear_cadena_clientes(ajustes)
    assert creados == [("gemini", "gemini-3.8-flash", "low"), ("openai", "gpt-x", "low")]
    creados.clear()
    pipeline.crear_cadena_clientes(ajustes, {"proveedor": "openai", "modelo": "gpt-x", "nivel": "high"})
    assert creados == [("openai", "gpt-x", "high"), ("gemini", "gemini-3.8-flash", "low")]  # sin repetirlo


def test_corregir_con_el_pdf_bloqueado_y_version_del_visor(cliente, fabrica_pdf, monkeypatch):
    """Si el PDF está abierto en otro programa, la corrección explica qué pasa (423). La versión del
    visor cambia cuando cambia el traducido: así no se ve la página vieja que guarda el navegador."""
    import os
    import time as _t

    from pylore import corrections, system

    c, gestor = cliente
    pdf = fabrica_pdf("libro.pdf", ["Primera página del libro original.", "Segunda página."])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {"salida": "mono"}}).json()["anadidos"][0]
    t = gestor.obtener(i)
    t.mono = str(fabrica_pdf("libro-es.pdf", ["Primera página del libro traducido.", "Segunda página traducida."]))
    t.estado = t.estado.__class__.TERMINADO
    antes = c.get(f"/api/trabajos/{i}/vista").json()["version"]
    parrafo = c.get(f"/api/trabajos/{i}/parrafos/1").json()["parrafos"][0]

    def bloqueado(*a, **k):
        raise system.ArchivoBloqueado("abierto")

    monkeypatch.setattr(corrections, "corregir", bloqueado)
    r = c.post(f"/api/trabajos/{i}/corregir", headers=CABECERA, json={"pagina": 1, "caja": parrafo["caja"], "html": "Otro texto."})
    assert r.status_code == 423 and "libro-es.pdf" in r.json()["detail"] and "otro programa" in r.json()["detail"]
    monkeypatch.undo()
    futuro = _t.time() + 5
    os.utime(t.mono, (futuro, futuro))
    assert c.get(f"/api/trabajos/{i}/vista").json()["version"] != antes


def test_fuentes_del_trabajo_muestras_y_eleccion(cliente, fabrica_pdf, carpeta_app, monkeypatch, tmp_path):
    """Selector de fuentes: lista las sustitutas completas con muestra, recuerda la elegida y admite un
    archivo de letra propio (sin gastar cuota)."""
    import pymupdf

    from pylore import config
    from pylore.engine import fonts
    from pylore.engine.pipeline import OpcionesTraduccion

    c, gestor = cliente
    letras = tmp_path / "letras"
    letras.mkdir()
    sistema = {}
    for clave, interna in (("helvetica", "helv"), ("courier", "cour")):
        (letras / f"{clave}.cff").write_bytes(pymupdf.Font(interna).buffer)
        sistema[clave] = fonts.Familia(clave.title(), {"regular": letras / f"{clave}.cff"})
    monkeypatch.setattr(fonts, "indice_sistema", lambda *a: sistema)
    fonts._PARECIDAS.clear()
    pdf = fabrica_pdf("Libro.pdf", ["Un texto bastante largo de ejemplo"])
    t = gestor.anadir(pdf, OpcionesTraduccion(lang_out="es"), confirmar=True)

    r = c.get(f"/api/trabajos/{t.id}/fuentes")
    assert r.status_code == 200, r.text
    familia = r.json()["familias"][0]
    assert familia["clave"] == "times" and not familia["instalada"] and not familia["completa"]
    assert [o["nombre"] for o in familia["opciones"]] == ["Helvetica"]  # la de ancho fijo no sustituye a una normal
    assert c.get(f"/api/trabajos/{t.id}/fuentes/times/original").content.startswith(b"\x89PNG")
    assert c.get("/api/fuentes/muestra", params={"valor": "sistema:helvetica"}).content.startswith(b"\x89PNG")
    assert c.get("/api/fuentes/muestra", params={"valor": "sistema:../x"}).status_code == 400

    assert c.put("/api/fuentes/elegida", headers=CABECERA, json={"familia": "times", "valor": "sistema:helvetica"}).status_code == 200
    assert config.cargar_ajustes(carpeta_app).fuentes_elegidas == {"times": "sistema:helvetica"}
    assert c.get(f"/api/trabajos/{t.id}/fuentes").json()["familias"][0]["elegida"] == "sistema:helvetica"
    assert c.put("/api/fuentes/elegida", headers=CABECERA, json={"familia": "times", "valor": "archivo:../../x.ttf"}).status_code == 400

    r = c.post("/api/fuentes/archivo", headers=CABECERA, files={"archivo": ("Mía.otf", pymupdf.Font("tibo").buffer, "font/otf")})
    assert r.json()["valor"] == "archivo:Mía.otf" and (carpeta_app / "data" / "fonts" / "Mía.otf").is_file()
    assert c.post("/api/fuentes/archivo", headers=CABECERA, files={"archivo": ("x.ttf", b"no", "font/ttf")}).status_code == 400
    assert c.put("/api/fuentes/elegida", headers=CABECERA, json={"familia": "times", "valor": ""}).json()["elegidas"] == {}


def test_ver_como_quedaria_un_parrafo_corregido_no_guarda_y_coincide_con_lo_guardado(cliente, fabrica_pdf):
    from pathlib import Path

    import pymupdf

    c, gestor = cliente
    pdf = fabrica_pdf("libro.pdf", ["Page one", "Page two"])
    i = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(pdf)], "opciones": {"paginas": "2"}}).json()["anadidos"][0]
    t = gestor.obtener(i)
    t.mono = str(fabrica_pdf("libro.p2-es.pdf", ["Página uno", "Página dos con un error de traducción."]))
    t.estado = t.estado.__class__.TERMINADO
    caja = c.get(f"/api/trabajos/{i}/parrafos/2").json()["parrafos"][0]["caja"]
    cuerpo = {"pagina": 2, "caja": caja, "html": "Página dos <b>bien</b>", "formato": {"familia": "Sans", "tamano": 13, "color": "#336699"}}
    antes = Path(t.mono).read_bytes()
    assert c.post(f"/api/trabajos/{i}/corregir/vista", json=cuerpo).status_code == 403  # sin la cabecera anti-CSRF
    r = c.post(f"/api/trabajos/{i}/corregir/vista", headers=CABECERA, json=cuerpo)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.headers["x-tamano"] == "13.0"
    assert Path(t.mono).read_bytes() == antes
    assert c.post(f"/api/trabajos/{i}/corregir", headers=CABECERA, json=cuerpo).status_code == 200
    x0, y0 = caja[0] - 6, caja[1] - 6
    previo = pymupdf.Pixmap(r.content)
    with pymupdf.open(t.mono) as d:
        guardado = d[1].get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=pymupdf.Rect(x0, y0, x0 + previo.width / 2, y0 + previo.height / 2), alpha=False)
    assert guardado.samples == previo.samples
    # Formato no válido y tamaño que no cabe.
    mal = {**cuerpo, "formato": {"familia": "Comic"}}
    assert c.post(f"/api/trabajos/{i}/corregir/vista", headers=CABECERA, json=mal).status_code == 400
    caja = c.get(f"/api/trabajos/{i}/parrafos/2").json()["parrafos"][0]["caja"]
    grande = {"pagina": 2, "caja": caja, "html": "palabra " * 400, "formato": {"tamano": 90}}
    assert c.post(f"/api/trabajos/{i}/corregir/vista", headers=CABECERA, json=grande).status_code == 422


def test_cambiar_de_modelo_pide_la_cabecera_y_responde_409_si_no_se_puede(cliente, fabrica_pdf, tmp_path):
    c, _gestor = cliente
    fabrica_pdf("uno.pdf", ["x"])
    ids = c.post("/api/traducir-rutas", headers=CABECERA, json={"rutas": [str(tmp_path)], "recursivo": True, "opciones": {}}).json()["anadidos"]
    assert c.post(f"/api/trabajos/{ids[0]}/cambiar-modelo").status_code == 403
    r = c.post(f"/api/trabajos/{ids[0]}/cambiar-modelo", headers=CABECERA)
    assert r.status_code == 409 and "no está traduciendo" in r.json()["detail"]
