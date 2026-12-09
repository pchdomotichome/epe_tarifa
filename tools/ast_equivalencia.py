"""Verifica que partir un módulo haya sido un MOVIMIENTO y no un refactor.

Compara el AST de cada función entre una revisión de git y el árbol de trabajo.

Uso: python tools/ast_equivalencia.py [ref-git]   (por defecto, HEAD)

1. Indexa todas las funciones/métodos del paquete de los dos lados por su
   qualname, normalizando los nombres de clase que cambian por la composición
   con mixins (EpeServices/EpeCutActions -> EpeCoordinator).
2. Compara el AST del cuerpo y de la firma: un cuerpo distinto significa que el
   movimiento no fue textual.
3. Para los dos bloques que SÍ se extraen (el registro y la baja de servicios)
   compara las sentencias movidas contra las que tenía setup/unload.
"""

from __future__ import annotations

import ast
import pathlib
import subprocess
import sys

PKG = "custom_components/epe_tarifa"
REF = sys.argv[1] if len(sys.argv) > 1 else "HEAD"
SOLO = {"__init__.py", "storage.py", "services.py", "cut_actions.py", "coordinator.py"}
# La composición con mixins mueve métodos de clase sin tocarlos.
ALIAS = {
    "EpeServices": "EpeCoordinator",
    "EpeCutActions": "EpeCoordinator",
    # el registro/baja de servicios sale de setup/unload: sus funciones
    # anidadas se comparan contra las que estaban ahí.
    "async_register_services": "async_setup_entry",
    "async_unregister_services": "async_unload_entry",
}


def indexar(src: str, origen: str, acc: dict) -> dict:
    """{qualname: (cuerpo, firma, archivo:ámbito)} de cada función del módulo."""

    def recorrer(nodo, camino: list[str]) -> None:
        for hijo in ast.iter_child_nodes(nodo):
            if isinstance(hijo, (ast.FunctionDef, ast.AsyncFunctionDef)):
                clave = ".".join([*camino, hijo.name])
                acc[clave] = (
                    ast.dump(ast.Module(body=hijo.body, type_ignores=[])),
                    ast.dump(hijo.args),
                    f"{origen}:{'.'.join(camino) or '<módulo>'}",
                )
                recorrer(hijo, [*camino, ALIAS.get(hijo.name, hijo.name)])
            elif isinstance(hijo, ast.ClassDef):
                recorrer(hijo, [*camino, ALIAS.get(hijo.name, hijo.name)])

    recorrer(ast.parse(src), [])
    return acc


def fuente(ref: str, nombre: str) -> str | None:
    res = subprocess.run(["git", "show", f"{ref}:{PKG}/{nombre}"], capture_output=True, text=True, check=False)
    return res.stdout if res.returncode == 0 else None


viejo: dict = {}
for nombre in sorted(SOLO):
    src = fuente(REF, nombre)
    if src is not None:
        indexar(src, nombre, viejo)

nuevo: dict = {}
for ruta in sorted(pathlib.Path(PKG).glob("*.py")):
    if ruta.name in SOLO:
        indexar(ruta.read_text(encoding="utf-8"), ruta.name, nuevo)

iguales, cambiadas, faltan = [], [], []
for nombre, (cuerpo, args, donde) in viejo.items():
    if nombre not in nuevo:
        faltan.append((nombre, donde))
    elif nuevo[nombre][0] != cuerpo:
        cambiadas.append(("CUERPO", nombre, donde, nuevo[nombre][2]))
    elif nuevo[nombre][1] != args:
        cambiadas.append(("FIRMA", nombre, donde, nuevo[nombre][2]))
    else:
        iguales.append((nombre, donde, nuevo[nombre][2]))
sobran = sorted(n for n in nuevo if n not in viejo)

print(f"funciones en {REF}: {len(viejo)} | en el árbol de trabajo: {len(nuevo)}")
print(f"idénticas (AST del cuerpo y de la firma): {len(iguales)}")
movidas = [(n, a, b) for n, a, b in iguales if a.split(":")[0] != b.split(":")[0]]
print(f"  de ellas, movidas de archivo: {len(movidas)}\n")
for nombre, antes, ahora in sorted(movidas):
    print(f"    {nombre:42s} {antes.split(':')[0]:16s} -> {ahora.split(':')[0]}")
if faltan:
    print(f"\nDESAPARECIDAS ({len(faltan)}): {sorted(faltan)}")
if sobran:
    print(f"\nNUEVAS ({len(sobran)}): {sobran}")
if cambiadas:
    print(f"\nCAMBIADAS ({len(cambiadas)}):")
    for que, nombre, antes, ahora in sorted(cambiadas):
        print(f"    {que:7s} {nombre:42s} {antes} -> {ahora}")

# --------------------------------------------------- bloques extraídos de setup
print("\n--- bloques extraídos (sentencia por sentencia) ---")


def cuerpo_de(src: str, nombre: str) -> list[ast.stmt]:
    for nodo in ast.walk(ast.parse(src)):
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)) and nodo.name == nombre:
            return nodo.body
    raise SystemExit(f"no encontré {nombre}")


def dump(stmts: list[ast.stmt]) -> str:
    return ast.dump(ast.Module(body=stmts, type_ignores=[]))


init_viejo = fuente(REF, "__init__.py")
init_nuevo = pathlib.Path(PKG, "__init__.py").read_text(encoding="utf-8")
servicios = pathlib.Path(PKG, "services.py")
svc_nuevo = servicios.read_text(encoding="utf-8") if servicios.exists() else init_nuevo

ok = True
setup_viejo = cuerpo_de(init_viejo, "async_setup_entry")
corte = next(i for i, s in enumerate(setup_viejo) if isinstance(s, ast.FunctionDef) and s.name == "_register")
registro_viejo = setup_viejo[corte:-1]  # def _register + las llamadas (sin el return)
registro_nuevo = cuerpo_de(svc_nuevo, "async_register_services")[1:]  # sin el docstring
igual_registro = dump(registro_viejo) == dump(registro_nuevo)
print(f"registro de servicios: {len(registro_viejo)} sentencias movidas tal cual -> {igual_registro}")
ok &= igual_registro

setup_nuevo = cuerpo_de(init_nuevo, "async_setup_entry")
resto_igual = dump(setup_viejo[:corte]) == dump(setup_nuevo[:corte])
print(f"async_setup_entry: las {corte} sentencias previas intactas -> {resto_igual}")
ok &= resto_igual
llamada = setup_nuevo[corte]
print(f"  y en su lugar quedó: {ast.unparse(llamada)}")

unload_viejo = cuerpo_de(init_viejo, "async_unload_entry")
unload_nuevo = cuerpo_de(init_nuevo, "async_unload_entry")
bajas_viejo = [s for s in unload_viejo if isinstance(s, ast.For)]
bajas_nuevo = cuerpo_de(svc_nuevo, "async_unregister_services")[1:]
igual_baja = dump(bajas_viejo) == dump(bajas_nuevo)
print(f"baja de servicios: el for con los 12 nombres movido tal cual -> {igual_baja}")
ok &= igual_baja
otras_viejo = [s for s in unload_viejo if not isinstance(s, ast.For)]
otras_nuevo = [s for s in unload_nuevo if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Call))]
igual_resto = dump(otras_viejo) == dump(otras_nuevo)
print(f"async_unload_entry: el resto del cuerpo intacto -> {igual_resto}")
ok &= igual_resto

esperadas = {"async_setup_entry", "async_unload_entry"}
inesperadas = [c for c in cambiadas if c[1] not in esperadas]
sys.exit(0 if (ok and not faltan and not inesperadas) else 1)
