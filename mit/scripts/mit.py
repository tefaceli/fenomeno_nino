# Descarga el informe diario de la Red Vial Estatal del MIT (PDF enlazado en la portada de mit.gob.ec),
# lo lee y escribe mit_estado_vias.json para la herramienta de vías.
# El PDF guarda el estado de cada vía como ícono (vía cerrada, habilitado un carril, paso controlado):
# el script lee la leyenda de cada página para saber qué ícono es cada estado, y las líneas de cada caja
# de provincia para saber a qué filas corresponde cada ícono (un ícono puede valer para varias filas).
# Si la portada no tiene informe nuevo, no cambia nada. Si la descarga o la lectura fallan, no se escribe
# nada y el script sale con código 1.
# Para probar con un PDF del disco: variable de entorno MIT_PDF=<ruta del PDF>.

import os
import re
import sys
import json
import hashlib
import unicodedata
from datetime import datetime, timedelta, timezone
from operator import attrgetter, itemgetter

import requests
import fitz  # pymupdf

# ---------- Configuración ----------

PORTADA = "https://www.mit.gob.ec/"
HEADERS = {"User-Agent": "Primicias - especial El Nino"}
TIMEOUT = 60

CARPETA_FUENTE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARPETA_RAW = os.path.join(CARPETA_FUENTE, "data", "raw")
SALIDA = os.path.join(CARPETA_FUENTE, "data", "out", "mit_estado_vias.json")

# Textos de la leyenda del PDF y nombre del estado que publicamos
ESTADOS = {
    "VÍA CERRADA": "Vía cerrada",
    "HABILITADO UN CARRIL": "Habilitado un carril",
    "PASO CONTROLADO": "Paso controlado",
}
MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
         "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
DIAS_SIN_INFORME = 2  # si el último informe tiene más días que esto, se avisa (no es error)

ECUADOR = timezone(timedelta(hours=-5))
ahora = datetime.now(ECUADOR)
print("Corrida:", ahora.isoformat(timespec="seconds"))

# ---------- 1. Informe del día ----------

pdf_local = os.environ.get("MIT_PDF", "")
texto_portada = ""
contenido = b""

if not pdf_local:
    try:
        portada = requests.get(PORTADA, headers=HEADERS, timeout=TIMEOUT)
        portada.raise_for_status()
        texto_portada = portada.text
    except requests.RequestException as e:
        print("ERROR: no se pudo abrir la portada del MIT:", e)
        sys.exit(1)

enlaces = re.findall(r'href="(https?://[^"]+/RVE_[^"/]+\.pdf)"', texto_portada, flags=re.IGNORECASE)
if not pdf_local and not enlaces:
    print("ERROR: la portada del MIT no tiene enlace a un informe RVE_*.pdf")
    sys.exit(1)
url_pdf = enlaces[0] if enlaces else "local:" + os.path.basename(pdf_local)
print("Informe:", url_pdf)

if not pdf_local:
    try:
        respuesta = requests.get(url_pdf, headers=HEADERS, timeout=TIMEOUT)
        respuesta.raise_for_status()
        contenido = respuesta.content
    except requests.RequestException as e:
        print("ERROR: no se pudo bajar el PDF:", e)
        sys.exit(1)

if pdf_local:
    with open(pdf_local, "rb") as f:
        contenido = f.read()

if not contenido.startswith(b"%PDF"):
    print("ERROR: lo que se bajó no es un PDF")
    sys.exit(1)

sha1_pdf = hashlib.sha1(contenido).hexdigest()
previo = {}
if os.path.exists(SALIDA):
    with open(SALIDA, encoding="utf-8") as f:
        previo = json.load(f)
if previo.get("sha1_pdf") == sha1_pdf:
    print("Sin informe nuevo: el PDF es el mismo de la corrida anterior (corte", previo.get("corte"), ")")
    sys.exit(0)

# ---------- 2. Lectura del PDF ----------

try:
    documento = fitz.open(stream=contenido, filetype="pdf")
except Exception as e:
    print("ERROR: no se pudo abrir el PDF:", e)
    sys.exit(1)
if documento.page_count < 2:
    print("ERROR: el PDF no tiene páginas de vías (", documento.page_count, "páginas )")
    sys.exit(1)

errores = []
avisos = []

# Hora de corte, en la portada: "21 de diciembre / 10:35". El año no viene: es el de hoy,
# salvo que el mes del corte sea posterior al actual (informe de diciembre leído en enero).
portada_pdf = unicodedata.normalize("NFKC", documento[0].get_text())
m = re.search(r"(\d{1,2})\s+de\s+([a-záéíóú]+)\s*/\s*(\d{1,2}):(\d{2})", portada_pdf, flags=re.IGNORECASE)
if not m:
    print("ERROR: no se encontró la hora de corte en la portada del PDF")
    sys.exit(1)
mes = MESES.get(m.group(2).lower(), 0)
if mes == 0:
    print("ERROR: mes desconocido en la hora de corte:", m.group(2))
    sys.exit(1)
anio = ahora.year - int(mes > ahora.month)
corte = datetime(anio, mes, int(m.group(1)), int(m.group(3)), int(m.group(4)), tzinfo=ECUADOR)
print("Corte del informe:", corte.isoformat())

leyenda_total = {}  # huella del ícono -> estado
vias = []
region = ""
provincia = ""

for numero, pagina in enumerate(documento, start=1):
    # Líneas de texto con posición y si van en negrita
    lineas = []
    for bloque in pagina.get_text("dict")["blocks"]:
        for linea in bloque.get("lines", []):
            texto = unicodedata.normalize("NFKC", "".join(s["text"] for s in linea["spans"]))
            texto = re.sub(r"\s+", " ", texto).strip()
            if not texto:
                continue
            x0, y0, x1, y1 = linea["bbox"]
            lineas.append({"fila": round(y0), "texto": texto, "x0": x0, "x1": x1, "y0": y0, "y1": y1,
                           "xc": (x0 + x1) / 2, "yc": (y0 + y1) / 2,
                           "negrita": bool(linea["spans"][0]["flags"] & 16)})
    lineas.sort(key=itemgetter("fila", "x0"))

    for linea in lineas:
        if linea["texto"].startswith("Región "):
            region = linea["texto"].replace("Región ", "").strip()

    # Íconos: imágenes chicas (las grandes son decoración de la página)
    iconos = []
    for imagen in pagina.get_image_info(hashes=True):
        x0, y0, x1, y1 = imagen["bbox"]
        if x1 - x0 > 70 or y1 - y0 > 70:
            continue
        iconos.append({"huella": imagen["digest"].hex(), "x0": x0, "x1": x1, "y0": y0, "y1": y1,
                       "xc": (x0 + x1) / 2, "yc": (y0 + y1) / 2})

    # Dibujos: cajas de provincia (contorno sin relleno), encabezados (relleno) y líneas separadoras
    cajas = []
    encabezados = []
    separadores = []
    for dibujo in pagina.get_drawings():
        r = dibujo["rect"]
        es_caja = dibujo.get("fill") is None and r.width > 400 and r.height > 30
        es_encabezado = dibujo.get("fill") is not None and 25 < r.height < 70 and r.width > 100
        es_separador = len(dibujo["items"]) == 1 and dibujo["items"][0][0] == "l" and r.height < 3 and r.width > 300
        if es_caja:
            cajas.append(r)
        if es_encabezado:
            encabezados.append(r)
        if es_separador:
            separadores.append(r)
    if not cajas:
        continue
    cajas.sort(key=attrgetter("y0"))
    borde_izquierdo = min(r.x0 for r in cajas)

    # Leyenda: íconos a la izquierda de las cajas; su texto está justo debajo
    leyenda = {}
    for icono in iconos:
        if icono["x1"] > borde_izquierdo:
            continue
        debajo = [l["texto"] for l in lineas
                  if abs(l["xc"] - icono["xc"]) < 60 and icono["y1"] - 5 < l["y0"] < icono["y1"] + 70]
        etiqueta = " ".join(debajo).upper()
        estado = ESTADOS.get(etiqueta, "")
        if not estado:
            errores.append(f"pág. {numero}: texto de leyenda desconocido junto a un ícono: '{etiqueta}'")
            continue
        leyenda[icono["huella"]] = estado
    if sorted(leyenda.values()) != sorted(ESTADOS.values()):
        errores.append(f"pág. {numero}: la leyenda no trae los tres estados: {sorted(leyenda.values())}")
    for huella, estado in leyenda.items():
        if leyenda_total.get(huella, estado) != estado:
            errores.append(f"pág. {numero}: el ícono {huella[:8]} es '{estado}' aquí y '{leyenda_total[huella]}' en otra página")
        leyenda_total[huella] = estado

    for caja in cajas:
        columna_estado = caja.x0 + 0.75 * caja.width

        # Provincia: texto del encabezado pegado arriba de la caja. Sin encabezado, la caja continúa la provincia anterior.
        pegados = [e for e in encabezados if abs(e.y1 - caja.y0) < 6 and abs(e.x0 - caja.x0) < 15]
        if pegados:
            provincia = " ".join(l["texto"] for l in lineas if pegados[0].contains(fitz.Point(l["xc"], l["yc"])))
        if not provincia:
            errores.append(f"pág. {numero}: caja sin provincia (y={caja.y0:.0f})")

        # Celdas de estado: las separan las líneas que cruzan toda la caja (las de fila no llegan a la columna de estado)
        cortes = sorted(s.y0 for s in separadores
                        if caja.y0 + 3 < s.y0 < caja.y1 - 3 and s.x1 > caja.x1 - 15 and abs(s.x0 - caja.x0) < 15)
        bordes = [caja.y0] + cortes + [caja.y1]
        estado_celda = {}
        for icono in iconos:
            dentro = caja.x0 < icono["xc"] < caja.x1 and caja.y0 < icono["yc"] < caja.y1
            if not dentro:
                continue
            celda = sum(icono["yc"] >= b for b in bordes[1:-1])
            estado = leyenda.get(icono["huella"], "")
            if not estado:
                errores.append(f"pág. {numero}: ícono desconocido en la caja de {provincia} ({icono['huella'][:8]})")
                continue
            if estado_celda.get(celda, estado) != estado:
                errores.append(f"pág. {numero}: dos estados distintos en una misma celda ({provincia})")
            estado_celda[celda] = estado

        # Vías: cada una empieza con una línea en negrita "Vía ..."
        entradas = []
        for linea in lineas:
            dentro = caja.x0 < linea["xc"] < columna_estado and caja.y0 < linea["yc"] < caja.y1
            if not dentro:
                continue
            if linea["texto"].startswith("Vía ") and linea["negrita"]:
                entradas.append([])
            if not entradas:
                errores.append(f"pág. {numero}: texto antes de la primera vía en {provincia}: '{linea['texto']}'")
                continue
            entradas[-1].append(linea)
        if not entradas:
            errores.append(f"pág. {numero}: caja de {provincia} sin vías")

        for entrada in entradas:
            celda = sum(entrada[0]["yc"] >= b for b in bordes[1:-1])
            estado = estado_celda.get(celda, "")
            if not estado:
                errores.append(f"pág. {numero}: vía sin ícono de estado en {provincia}: '{entrada[0]['texto']}'")

            # Recomendación: líneas finales en negrita y mayúsculas (CIRCULAR CON PRECAUCIÓN.)
            textos = [l["texto"] for l in entrada]
            n_rec = 0
            for l in reversed(entrada[1:]):
                if not (l["negrita"] and l["texto"] == l["texto"].upper()):
                    break
                n_rec += 1
            recomendacion = " ".join(textos[len(textos) - n_rec:])
            cuerpo = " ".join(textos[:len(textos) - n_rec])

            # Código de vía: E15, E383A, E45/E20... (a veces sin coma después: "Vía E15 Y Rocafuerte-Charapoto,")
            m = re.match(r"Vía\s+([A-Z]\d+[A-Z]?(?:\s*/\s*[A-Z]\d+[A-Z]?)*)\s*,?\s*(.*)$", cuerpo)
            codigo_via = m.group(1).strip() if m else ""
            resto = m.group(2) if m else cuerpo
            if not codigo_via:
                avisos.append(f"pág. {numero}: vía sin código: '{textos[0]}'")

            m = re.search(r"(Sin\s+)?Rutas?\s+alternas?", resto, flags=re.IGNORECASE)  # incluye "Sin ruta alterna."
            rutas_alternas = resto[m.start():].strip() if m else ""
            antes = resto[:m.start()].strip() if m else resto.strip()
            m = re.match(r"(.+?\.)(\s+|$)(.*)$", antes)
            tramo = m.group(1).strip() if m else antes
            detalle = m.group(3).strip() if m else ""

            vias.append({
                "region": region,
                "provincia": provincia,
                "codigo_via": codigo_via,
                "tramo": tramo,
                "detalle": detalle,
                "rutas_alternas": rutas_alternas,
                "recomendacion": recomendacion,
                "estado": estado,
                "texto": "\n".join(textos),
                "pagina": numero,
            })

# ---------- 3. Validación ----------

if not vias:
    errores.append("el PDF no tiene ninguna vía")
if not leyenda_total:
    errores.append("no se encontró la leyenda de íconos")

for aviso in avisos:
    print("Aviso:", aviso)
if errores:
    for error in errores:
        print("ERROR:", error)
    print("No se escribe nada: se conserva el último archivo bueno.")
    sys.exit(1)

dias = (ahora - corte).total_seconds() / 86400
if dias > DIAS_SIN_INFORME:
    print(f"Aviso: el informe de la portada tiene {dias:.1f} días")

# ---------- 4. Escritura ----------

resumen = {"total": len(vias)}
for estado in ESTADOS.values():
    resumen[estado] = sum(v["estado"] == estado for v in vias)

salida = {
    "fuente": "Ministerio de Infraestructura y Tecnología (MIT), Informe de la Red Vial Estatal",
    "url_pdf": url_pdf,
    "corte": corte.isoformat(),
    "actualizado": ahora.isoformat(timespec="seconds"),
    "nota": "Según el MIT, las vías que no constan en el reporte están habilitadas. Incluye solo la Red Vial Estatal.",
    "sha1_pdf": sha1_pdf,
    "resumen": resumen,
    "vias": vias,
}

# Historial: el PDF tal cual, con la hora de corte en el nombre. Va en data/raw/AAAA/MM/.
carpeta_mes = os.path.join(CARPETA_RAW, corte.strftime("%Y"), corte.strftime("%m"))
os.makedirs(carpeta_mes, exist_ok=True)
nombre_pdf = os.path.basename(url_pdf.replace("local:", ""))
archivo_raw = os.path.join(carpeta_mes, corte.strftime("%Y-%m-%d_%H%M") + "_" + nombre_pdf)
with open(archivo_raw + ".tmp", "wb") as f:
    f.write(contenido)

os.makedirs(os.path.dirname(SALIDA), exist_ok=True)
with open(SALIDA + ".tmp", "w", encoding="utf-8") as f:
    json.dump(salida, f, ensure_ascii=False, indent=1)

os.replace(archivo_raw + ".tmp", archivo_raw)
os.replace(SALIDA + ".tmp", SALIDA)
print("PDF guardado:", archivo_raw)
print("Escrito:", SALIDA)
print("Resumen:", resumen)
