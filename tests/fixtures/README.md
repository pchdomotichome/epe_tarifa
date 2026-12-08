# Fixtures del Cuadro Tarifario Único (CUT)

Los `cut_<mes>_2026_layout.txt` son el **texto** de los PDFs del Cuadro
Tarifario Único que la EPE publica todos los meses en
<https://epe.santafe.gov.ar/institucional/usuarios>: información pública, sin
ningún dato de la cuenta de nadie.

Cada archivo es la salida de `cut.extract_cut_text(pdf_bytes)`, o sea las
**filas visuales** del PDF: una línea por fila de la tabla, las celdas
separadas por tres espacios y las páginas por `\f`. La extracción de octubre
se verificó contra el PDF original: reproduce el archivo línea por línea.

Los PDFs **no se versionan** (≈550 kB cada uno y atarían los tests a un
binario). Para regenerar un fixture desde un PDF nuevo:

```python
from custom_components.epe_tarifa.cut import extract_cut_text

texto = extract_cut_text(open("cut_<mes>_2026.pdf", "rb").read())
open("tests/fixtures/cut_<mes>_2026_layout.txt", "w", encoding="utf-8").write(texto)
```

Los tests de `tests/test_cut_real.py` usan octubre y noviembre porque cambian
los códigos de fila (octubre `1AE/1AF/1AG`, noviembre `1AB/1AC/1AD`), la
cantidad de bloques por tramo y los topes de cada tramo: sirven para
comprobar que el parser no se apoya en códigos fijos.
