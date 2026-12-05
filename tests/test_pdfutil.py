import pytest

from pylore import pdfutil


@pytest.mark.parametrize(
    ("espec", "esperado"),
    [(None, [1, 2, 3, 4, 5]), ("", [1, 2, 3, 4, 5]), ("2", [2]), ("1-2,4", [1, 2, 4]), ("4-", [4, 5]), ("-2", [1, 2]), ("3-99", [3, 4, 5]), (" 1 , 3 ", [1, 3])],
)
def test_analizar_paginas(espec, esperado):
    assert pdfutil.analizar_paginas(espec, 5) == esperado


@pytest.mark.parametrize("espec", ["0", "3-1", "abc", "-", "9", "1;2"])
def test_analizar_paginas_invalidas(espec):
    with pytest.raises(ValueError):
        pdfutil.analizar_paginas(espec, 5)


def test_compactar_paginas():
    assert pdfutil.compactar_paginas([1, 2, 3, 5, 7, 8]) == "1-3,5,7-8"
    assert pdfutil.compactar_paginas([6, 12]) == "6,12"
    assert pdfutil.compactar_paginas([]) == ""


def test_detectar_idioma():
    assert pdfutil.detectar_idioma("The heroes enter the crypt and they will fight the guardian with their swords.") == "en"
    assert pdfutil.detectar_idioma("Les héros entrent dans la crypte et ils sont avec le gardien pour la nuit.") == "fr"
    assert pdfutil.detectar_idioma("1d20 2d6 +3") == "en"  # sin palabras: valor por defecto


def test_es_pdf_valido(fabrica_pdf, tmp_path):
    assert pdfutil.es_pdf_valido(fabrica_pdf("a.pdf", ["hola"]))
    roto = tmp_path / "roto.pdf"
    roto.write_bytes(b"no es un pdf")
    assert not pdfutil.es_pdf_valido(roto)
    assert not pdfutil.es_pdf_valido(tmp_path / "no_existe.pdf")
