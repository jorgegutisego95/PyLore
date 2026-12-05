from pylore import verificacion

ORIGINAL = (
    "The heroes enter the flooded crypt at dusk. Each character must make a Reflex save or slip on the "
    "wet stones and take 1d6 damage. The ancient guardian wakes when the first torch is lit. "
    "Read aloud: the air smells of salt and old bones, and somewhere below a bell rings three times."
)
TRADUCIDO = (
    "Los héroes entran en la cripta inundada al anochecer. Cada personaje debe hacer una salvación de Reflejos "
    "o resbalar sobre las piedras mojadas y sufrir 1d6 de daño. El antiguo guardián despierta cuando se enciende "
    "la primera antorcha. Leer en voz alta: el aire huele a sal y a huesos viejos, y en algún lugar de abajo una "
    "campana suena tres veces."
)
PARCIAL = (
    "Los héroes entran en la cripta inundada al anochecer. Cada personaje debe hacer una salvación de Reflejos "
    "o resbalar sobre las piedras mojadas y sufrir 1d6 de daño. El antiguo guardián despierta cuando se enciende "
    "la primera antorcha. Read aloud: the air smells of salt and old bones, and somewhere below a bell rings three times."
)


def test_traduccion_completa_ok(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL, ORIGINAL])
    t = fabrica_pdf("t.pdf", [TRADUCIDO, TRADUCIDO])
    inf = verificacion.verificar(o, t, None, "en")
    assert inf.estado == "ok"
    assert inf.paginas_comprobadas == 2
    assert inf.sin_traducir_global < 0.05
    assert not inf.sospechosas


def test_detecta_frases_sin_traducir(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL])
    t = fabrica_pdf("t.pdf", [PARCIAL])
    inf = verificacion.verificar(o, t, None, "en")
    assert inf.estado == "avisos"
    pag = inf.sospechosas[0]
    assert pag.sin_traducir > 0.10
    assert any("idioma original" in m for m in pag.motivos)
    assert any("Read aloud" in m for m in pag.muestras_sin_traducir)


def test_pagina_sin_traducir_en_absoluto(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL])
    inf = verificacion.verificar(o, o, None, "en")
    assert inf.sospechosas[0].sin_traducir > 0.9


def test_pagina_vacia_y_truncamiento(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL, ORIGINAL])
    t = fabrica_pdf("t.pdf", ["", "Los héroes entran en la cripta."])
    inf = verificacion.verificar(o, t, None, "en")
    motivos = {m.pagina: " ".join(m.motivos) for m in inf.sospechosas}
    assert "vacía" in motivos[1]
    assert "truncamiento" in motivos[2]


def test_marcadores_sin_resolver(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL])
    t = fabrica_pdf("t.pdf", [TRADUCIDO + " {v3} <style id='2'>"])
    inf = verificacion.verificar(o, t, None, "en")
    assert inf.sospechosas[0].marcadores_sueltos == 2


def test_numero_de_paginas_distinto(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL, ORIGINAL])
    t = fabrica_pdf("t.pdf", [TRADUCIDO])
    inf = verificacion.verificar(o, t, None, "en")
    assert inf.estado == "error"
    assert any("Falta" in " ".join(m.motivos) for m in inf.sospechosas)


def test_solo_paginas_pedidas_y_serializable(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL, ORIGINAL, ORIGINAL])
    t = fabrica_pdf("t.pdf", [ORIGINAL, TRADUCIDO, ORIGINAL])
    inf = verificacion.verificar(o, t, [2], "en")
    assert inf.paginas_comprobadas == 1 and inf.estado == "ok"
    d = inf.como_dict()
    assert d["estado"] == "ok" and d["paginas"][0]["sospechosa"] is False
