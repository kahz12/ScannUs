# ScannUs — Guía de Usuario

Recorrido exhaustivo de cada función, flujo de trabajo y opción de configuración de ScannUs.

---

## Tabla de Contenidos

1. [Primeros Pasos](#1-primeros-pasos)
   - 1.1 [Instalación](#11-instalación)
   - 1.2 [Primera Ejecución](#12-primera-ejecución)
   - 1.3 [Asistente de Configuración](#13-asistente-de-configuración)
2. [Conceptos Centrales](#2-conceptos-centrales)
   - 2.1 [Modo Interactivo vs Modo CLI](#21-modo-interactivo-vs-modo-cli)
   - 2.2 [Casos](#22-casos)
   - 2.3 [La Caché Persistente](#23-la-caché-persistente)
   - 2.4 [Proveedores de IA](#24-proveedores-de-ia)
3. [Búsqueda](#3-búsqueda)
   - 3.1 [Búsqueda Directa](#31-búsqueda-directa)
   - 3.2 [Búsqueda Guiada](#32-búsqueda-guiada)
   - 3.3 [Comparativa de Motores](#33-comparativa-de-motores)
   - 3.4 [Paginación](#34-paginación)
4. [Funciones de IA](#4-funciones-de-ia)
   - 4.1 [Elección de Proveedor](#41-elección-de-proveedor)
   - 4.2 [Generador de Dorks con IA](#42-generador-de-dorks-con-ia)
   - 4.3 [Planificador de Consultas con IA (ReAct)](#43-planificador-de-consultas-con-ia-react)
   - 4.4 [El Catálogo de Herramientas](#44-el-catálogo-de-herramientas)
5. [Análisis por URL](#5-análisis-por-url)
   - 5.1 [Resumir Contenido](#51-resumir-contenido)
   - 5.2 [Extraer PII](#52-extraer-pii)
   - 5.3 [Escaneo de Tecnologías Web](#53-escaneo-de-tecnologías-web)
   - 5.4 [Descargar Archivo](#54-descargar-archivo)
   - 5.5 [Descargar Medios](#55-descargar-medios)
   - 5.6 [Capturar Pantalla](#56-capturar-pantalla)
   - 5.7 [Wayback Machine](#57-wayback-machine)
   - 5.8 [Análisis Profundo con IA](#58-análisis-profundo-con-ia)
   - 5.9 [Grafo de Relaciones entre Entidades](#59-grafo-de-relaciones-entre-entidades)
   - 5.10 [Scraping Profundo (Renderizado JS)](#510-scraping-profundo-renderizado-js)
6. [Búsqueda Inversa de Imágenes](#6-búsqueda-inversa-de-imágenes)
7. [Enumeración de Usuarios](#7-enumeración-de-usuarios)
   - 7.1 [Enumeración de Emails (Holehe)](#71-enumeración-de-emails-holehe)
   - 7.2 [Inteligencia de Teléfono (libphonenumber)](#72-inteligencia-de-teléfono-libphonenumber)
   - 7.3 [Grafo de Identidad (Correlación de Alias y Cambios de Usuario)](#73-grafo-de-identidad-correlación-de-alias-y-cambios-de-usuario)
8. [OSINT de Dominios y Red](#8-osint-de-dominios-y-red)
9. [Inteligencia de Brechas y Filtraciones (HIBP)](#9-inteligencia-de-brechas-y-filtraciones-hibp)
10. [Wayback Machine en Profundidad](#10-wayback-machine-en-profundidad)
11. [Referencia de Extracción de PII y Secretos](#11-referencia-de-extracción-de-pii-y-secretos)
12. [Descargador de Medios](#12-descargador-de-medios)
13. [Inteligencia Visual y Descubrimiento Facial en la Web](#13-inteligencia-visual-y-descubrimiento-facial-en-la-web)
    - 13.1 [Instalación, Hardware y Arquitectura de Privacidad](#131-instalación-hardware-y-arquitectura-de-privacidad)
    - 13.2 [Ingesta Local, Búsqueda Semántica y Búsqueda Facial](#132-ingesta-local-búsqueda-semántica-y-búsqueda-facial)
    - 13.3 [Descubrimiento Facial en la Web](#133-descubrimiento-facial-en-la-web)
    - 13.4 [Comparación Forense Directa 1:1](#134-comparación-forense-directa-11)
    - 13.5 [Co-Ocurrencia Sociométrica](#135-co-ocurrencia-sociométrica)
    - 13.6 [Rastreador Visual Acotado por Dominio y RSS/Atom](#136-rastreador-visual-acotado-por-dominio-y-rssatom)
    - 13.7 [Watchlist Biométrica Persistente y Curación de Clústeres](#137-watchlist-biométrica-persistente-y-curación-de-clústeres)
    - 13.8 [Cuasi-Duplicados Perceptuales y Mantenimiento del Índice](#138-cuasi-duplicados-perceptuales-y-mantenimiento-del-índice)
    - 13.9 [Informes HTML Offline y TUI Interactiva](#139-informes-html-offline-y-tui-interactiva)
14. [Gestión de Casos](#14-gestión-de-casos)
15. [Formatos de Exportación](#15-formatos-de-exportación)
16. [Gestión de Caché](#16-gestión-de-caché)
17. [Recetas de Investigación](#17-recetas-de-investigación)
18. [Solución de Problemas](#18-solución-de-problemas)
19. [Preguntas Frecuentes](#19-preguntas-frecuentes)
20. [Glosario](#20-glosario)

---

## 1. Primeros Pasos

### 1.1 Instalación

#### Linux / macOS / Windows

```bash
git clone https://github.com/kahz12/scannus.git
cd scannus
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -e .
python -m spacy download en_core_web_lg   # modelo de idioma para detección de PII (401 MB)
```

#### Opcional: extra de Inteligencia Visual

Para habilitar biometría facial local, hashing perceptual `PDQ` de 256 bits, búsqueda semántica `CLIP`, descubrimiento facial en la web, comparación forense 1:1, sociometría y el rastreador visual acotado por dominio/RSS:

```bash
pip install -e ".[vision]"
python main.py --vision-pull-models       # descarga y verifica con SHA-256 los modelos ONNX
```

#### Termux (Android)

ScannUs corre sobre Termux con algunas salvedades:

```bash
pkg install python rust firefox
pip install -e .
```

| Módulo | Estado en Termux |
|---|---|
| Sherlock | ✅ Python puro, funciona |
| Maigret | ❌ Fija `aiohttp==3.8.x` sin wheel para aarch64-android |
| Playwright | ❌ Sin Chromium para Android arm — recurre a Selenium |
| Selenium + geckodriver | ✅ `pkg install geckodriver` |
| pycryptodome | ✅ Para validación EIP-55 de Ethereum |

#### Dependencias del sistema

| Herramienta | Requerida para |
|---|---|
| **Firefox + geckodriver** | Capturas con Selenium, scraping profundo, imagen inversa, reproducción click-play |
| **Chromium + Playwright** | Motor preferido de capturas y Wappalyzer (más rápido y fiable) |
| **ffmpeg** (opcional) | Extracción de fotogramas clave por cambio de escena en Inteligencia Visual (`--vision-ingest`) |
| **ollama** (opcional) | Proveedor de LLM local — solo si usas backend `Ollama` |

Instalar los navegadores de Playwright (opcional pero recomendado):

```bash
playwright install chromium
```

### 1.2 Primera Ejecución

```bash
python main.py
```

La primera ejecución hará lo siguiente:

1. Crear el árbol de directorios `outputs/`.
2. Verificar la existencia de `.env` — si falta, ofrecerte ejecutar el asistente.
3. Imprimir el banner con gradiente mostrando qué claves de API fueron detectadas.
4. Llevarte al menú principal de la TUI interactiva.

Si prefieres configurar primero:

```bash
python main.py -c
```

### 1.3 Asistente de Configuración

El asistente (`python main.py -c`) te guía por cada sección de credenciales, solicitando una clave a la vez. Pulsa Enter para omitir cualquier campo.

```
┌─ Google AI (Gemini) ─────────────────────────────
│   GOOGLE_API_KEY_FOR_GEMINI (desde aistudio.google.com)
├─ Brave Search API ───────────────────────────────
│   BRAVE_API_KEY       (desde api.search.brave.com)
├─ Tavily Search API ──────────────────────────────
│   TAVILY_API_KEY      (desde app.tavily.com)
├─ Exa Search API ─────────────────────────────────
│   EXA_API_KEY         (desde dashboard.exa.ai)
├─ Have I Been Pwned (HIBP) ───────────────────────
│   HIBP_API_KEY        (desde haveibeenpwned.com/API/Key)
├─ Shodan ─────────────────────────────────────────
│   SHODAN_API_KEY      (desde account.shodan.io)
├─ Anthropic Claude ───────────────────────────────
│   ANTHROPIC_API_KEY   (desde console.anthropic.com)
├─ Ollama (LLM local) ─────────────────────────────
│   OLLAMA_HOST         (por defecto: http://localhost:11434)
│   OLLAMA_MODEL        (por defecto: llama3)
├─ SerpApi (Búsqueda Inversa Google Lens) ─────────
│   SERPAPI_API_KEY     (desde serpapi.com)
└─ OpenAI (se configura al elegir OpenAI) ─────────
    OPENAI_API_KEY      (desde platform.openai.com)
```

Todos los valores se escriben en `.env` en la raíz del proyecto. Puedes editarlos a mano en cualquier momento (consulta `.env.example` para claves opcionales adicionales como `TINEYE_PUBLIC_KEY`, `TINEYE_PRIVATE_KEY`, `BING_VISUAL_SEARCH_KEY`, `GEMINI_MODEL`, `OPENAI_MODEL` y `ANTHROPIC_MODEL`).

Pulsar Enter conserva la clave guardada; para borrar una, edita `.env`.

ScannUs limita `.env` y `outputs/` a tu usuario cada vez que arranca, y los archivos nuevos solo los puedes leer tú (directorios `0o700`, archivos `0o600`). Además, las peticiones HTTP salientes bloquean por defecto rangos IP privados, loopback y link-local para prevenir SSRF; pasa `--allow-private` únicamente cuando apuntes intencionalmente a un entorno local de laboratorio. Esto no aplica a los archivos que copies fuera de `outputs/`, ni en sistemas de archivos sin permisos de Unix, donde ScannUs te avisa si no puede limitar la carpeta.

#### Configuración mínima viable

Puedes usar ScannUs con **cero claves de API**:

- ✅ Búsqueda en DuckDuckGo
- ✅ Verificación de contraseñas con k-anonimato HIBP (gratis)
- ✅ Brechas de dominio HIBP (gratis)
- ✅ Consulta de brecha individual HIBP (gratis)
- ✅ Enumeración de subdominios vía crt.sh
- ✅ Wayback Machine
- ✅ WHOIS + DNS + TLS + cabeceras HTTP
- ✅ Enumeración de usuarios vía Sherlock y Grafo de Identidad (`--identity-graph`)
- ✅ Inteligencia de teléfono con libphonenumber (offline)
- ✅ Fingerprinting de tecnologías web
- ✅ Imagen inversa — Yandex CBIR + URLs de respaldo manuales
- ✅ Inteligencia Visual local (`EXIF`, `PDQ`, rostros `ONNX`, `CLIP`, comparación 1:1, sociometría, cuasi-duplicados, rastreador acotado por dominio/RSS, informes HTML offline)

Para desbloquear toda la potencia, añade como mínimo una clave de Gemini (capa gratuita) y una clave de un motor de búsqueda. Tavily y Exa tienen crédito mensual gratuito y no piden tarjeta. Añadir `SERPAPI_API_KEY` habilita además coincidencias exactas y visuales de Google Lens en el descubrimiento facial web.

---

## 2. Conceptos Centrales

### 2.1 Modo Interactivo vs Modo CLI

ScannUs ofrece dos interfaces igualmente potentes:

**TUI Interactiva** — ideal para investigaciones donde cada paso informa al siguiente:

```bash
python main.py            # por defecto
python main.py -i         # explícito
```

**Modo CLI** — ideal para scripting, automatización y consultas puntuales:

```bash
python main.py --recon example.com --json out.json
python main.py --hibp-account objetivo@example.com
```

Cada flag de CLI tiene su entrada equivalente en el menú, y viceversa. La TUI internamente despacha a las mismas funciones que la CLI.

#### Códigos de salida

Un comando termina con `0` cuando pudo hacer su trabajo, aunque no encontrara nada, y con `1` cuando no pudo, por ejemplo porque una búsqueda fue bloqueada o falta una clave de API. Con `--media-scrape`, una página sin medios termina con `0`; termina con `1` si no se pudo leer la página o si no se guardó ningún archivo porque fallaron las descargas. Si fallan solo algunas, termina con `0` y el resumen muestra cuántas.

### 2.2 Casos

Un **caso** es una investigación con nombre: tu consulta, sus resultados, cada hallazgo con su origen y, si lo usaste, el informe del planificador. Los casos viven en una base SQLite en `outputs/cases/cases.db`, legible solo por tu usuario, porque contienen datos personales.

#### Guardar un caso

Después de que una búsqueda devuelva resultados, escribe `save` en el prompt de resultados. Se te pedirá un nombre. Si el nombre ya existe, se te pedirá confirmar la sobrescritura.

Desde la línea de comandos, añade `--save-case NOMBRE` a una búsqueda o un plan:

```bash
python main.py -q "acme" --deep --save-case acme-recon
```

Aquí un nombre que ya existe se rechaza, para no sobrescribir nada por accidente.

#### Cargar un caso

```bash
python main.py --load-case
```

O desde el menú principal → "Cargar Caso Guardado". Verás una lista de casos; elige uno para restaurar los resultados y entrar al menú de análisis.

#### Esquema del caso

```sql
CREATE TABLE cases (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    UNIQUE NOT NULL,
    query_data TEXT,             -- JSON: {"type": "direct", "value": "..."}
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    investigation TEXT           -- JSON: objetivo, pasos e informe del planificador
);

CREATE TABLE results (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL,
    result_id   INTEGER,
    title       TEXT,
    description TEXT,
    link        TEXT,
    FOREIGN KEY (case_id) REFERENCES cases (id) ON DELETE CASCADE
);

CREATE TABLE evidence (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id        INTEGER NOT NULL,
    category       TEXT NOT NULL,   -- emails, ipv4, domain, presidio_person...
    value          TEXT NOT NULL,
    confidence     TEXT,            -- high, medium o low
    source         TEXT NOT NULL DEFAULT '',  -- página de la que salió el valor
    tool           TEXT,            -- deep-search, wayback, recon:dns...
    found_at       TEXT,            -- hora UTC
    content_sha256 TEXT,            -- hash del texto del que salió el valor
    UNIQUE (case_id, category, value, source),
    FOREIGN KEY (case_id) REFERENCES cases (id) ON DELETE CASCADE
);
```

Las bases antiguas reciben la tabla y la columna nuevas automáticamente la próxima vez que se abren.

### 2.3 La Caché Persistente

Toda llamada externa costosa pasa por una única caché SQLite en `outputs/cache/cache.db`. La caché:

- **Persiste entre sesiones** — reinicia tu terminal, la caché sobrevive.
- **Usa el modo journal WAL** — múltiples procesos pueden compartirla.
- **Tiene TTLs por namespace** — distintos tipos de contenido expiran a distintos ritmos.
- **Almacena JSON** — las fechas se serializan automáticamente como texto.

#### Namespaces y TTLs

| Namespace | TTL | Qué se cachea |
|---|---|---|
| `search` | 24h | Resultados SERP de todos los motores |
| `http_text` | 6h | Texto de página depurado |
| `whois` | 7d | Metadatos del registrador |
| `dns` | por tipo de registro | A/AAAA/CNAME 1h · TXT 3h · MX/NS/SOA/CAA 24h |
| `wayback` | 30d | Capturas del archivo (inmutables de todos modos) |
| `crtsh` | 7d | Enumeración de subdominios vía CT-log (los logs son append-only) |
| `hibp_account` | 12h | Consultas por email de brechas + pastes |
| `hibp_breach` | 7d | Metadatos de brechas, brechas por dominio, catálogo completo |
| `hibp_password` | 30d | Rangos SHA-1 con k-anonimato |

#### Saltarse la caché temporalmente

```bash
SCANNUS_CACHE_DISABLE=1 python main.py --recon example.com
```

Con esto desactivado, todas las lecturas devuelven `None` y las escrituras no hacen nada — útil para depuración.

#### Inspeccionar la caché

```bash
python main.py --cache-stats
```

Devuelve:

```
hits:        42
misses:      18
hit_ratio:   70.0%
rows:        103
by_namespace: {'search': 24, 'whois': 4, 'wayback': 41, ...}
db_path:     /ruta/a/outputs/cache/cache.db
db_size:     487424
disabled:    False
```

#### Limpiar la caché

```bash
python main.py --cache-clear              # borrar todo
python main.py --cache-clear wayback      # solo un namespace
python main.py --cache-clear hibp_account # invalidar consultas de brechas
```

### 2.4 Proveedores de IA

ScannUs soporta cuatro proveedores de IA, todos detrás de un contrato unificado `generate(prompt)` + `stream(prompt)`:

| Proveedor | Modelo | Coste | Configuración |
|---|---|---|---|
| **Google Gemini** | `gemini-3.6-flash` (configurable) | Capa gratuita | `GOOGLE_API_KEY_FOR_GEMINI` |
| **OpenAI** | `gpt-4o` | De pago | `OPENAI_API_KEY` |
| **Anthropic** | `claude-sonnet-4-6` | De pago | `ANTHROPIC_API_KEY` |
| **Ollama** | `llama3` (configurable) | Gratis (local) | Daemon `OLLAMA_HOST` |

Los proveedores transmiten tokens en streaming — la salida aparece progresivamente en lugar de toda al final.

Sobrescribe el modelo de Gemini, Anthropic u Ollama con una variable de entorno, o defínelo en `.env`:

```bash
GEMINI_MODEL=gemini-3.8-flash python main.py -i
ANTHROPIC_MODEL=claude-opus-4-7 python main.py -i
OLLAMA_MODEL=qwen2.5:7b python main.py -i
```

---

## 3. Búsqueda

### 3.1 Búsqueda Directa

El punto de entrada más común. Pasa cualquier cadena de búsqueda con `-q`:

```bash
python main.py -q "OSINT tools"
python main.py -q 'site:linkedin.com "project manager" "New York"'
python main.py -q 'filetype:xlsx "lista de precios" "productos electrónicos"'
```

Los operadores de dork se pasan al motor tal cual. Estos funcionan en los dos motores:

| Operador | Efecto |
|---|---|
| `site:` | Restringir a un dominio |
| `filetype:` | Restringir a una extensión de archivo (DuckDuckGo: pdf, doc(x), xls(x), ppt(x), html) |
| `intitle:` | Coincidir en `<title>` |
| `"frase exacta"` | Coincidencia literal |
| `-excluir` | Excluir términos |

`inurl:` solo está documentado en DuckDuckGo, y `AND` / `OR` / `NOT` solo en Brave. Los dos motores avisan de que sus operadores no son del todo fiables, y DuckDuckGo muestra resultados relacionados cuando un dork no encuentra nada, así que comprueba que los resultados coincidan de verdad.

Tavily y Exa no documentan estos operadores. ScannUs convierte `site:` y `-site:` en sus filtros de dominio y, en Tavily, activa la coincidencia exacta si la consulta lleva comillas. El resto, como `filetype:` o `intitle:`, llega como texto normal, y ScannUs te avisa cuando ocurre.

### 3.2 Búsqueda Guiada

Para OSINT sobre personas, construye una consulta `AND` compuesta de forma interactiva o por flags:

```bash
python main.py -n "Juan Pérez" -u "jperez88" -e "juan@corp.com" -t "+34-600-123-456"
```

La consulta resultante es:

```
"Juan Pérez" AND "jperez88" AND "juan@corp.com" AND "+34-600-123-456"
```

Si `-e` o `-t` están presentes, ScannUs cambia automáticamente al **modo de extracción profunda** — rastrea cada URL de resultado y ejecuta extracción de PII sobre el contenido.

Flags guiadas disponibles:

| Flag | Corta | Propósito |
|---|---|---|
| `--name` | `-n` | Nombre legal completo |
| `--username` | `-u` | Nombre de usuario / handle |
| `--email` | `-e` | Email (activa `--deep`) |
| `--phone` | `-t` | Teléfono (activa `--deep`) |
| `--search` | `-b` | Palabra clave genérica |

### 3.3 Comparativa de Motores

| Motor | Autenticación | Pros | Contras |
|---|---|---|---|
| **DuckDuckGo** | Ninguna | Gratis | Scraping HTML — puede romperse con cambios de maquetación, y un control anti-bot puede bloquear las búsquedas durante un tiempo |
| **Brave Search** | API key y tarjeta | Índice independiente, API oficial, admite también los operadores `lang:` y `loc:` | De pago tras el crédito mensual gratuito, 10 páginas por consulta |
| **Tavily** | API key, sin tarjeta | API oficial, 1.000 créditos gratis al mes, una búsqueda gasta 1 | Sin paginación, hasta 20 resultados por consulta. No documenta `filetype:` ni `intitle:` |
| **Exa** | API key, sin tarjeta | API oficial, búsqueda semántica, crédito gratis cada mes | Sin paginación, hasta 25 resultados por consulta. No documenta `filetype:` ni `intitle:` |

Elige en tiempo de ejecución:

```bash
python main.py -q "consulta" --engine duckduckgo    # por defecto
python main.py -q "consulta" --engine brave
python main.py -q "consulta" --engine tavily
python main.py -q "consulta" --engine exa
```

Si DuckDuckGo bloquea una búsqueda, ScannUs la pasa al primer motor con clave configurada, en este orden: Brave, Tavily y Exa, y te avisa. Esto consume crédito de ese motor. Sin ninguna clave, verás un error que explica el bloqueo.

### 3.4 Paginación

```bash
python main.py -q "consulta" --pages 3              # traer 3 páginas
python main.py -q "consulta" --start-page 5         # empezar desde la página 5
```

Para filtrar por idioma en Brave, añade el operador a la consulta, por ejemplo `lang:es`.

Tavily y Exa no tienen paginación, así que ScannUs trata cada 10 resultados como una página y hace una sola petición. `--pages 2` pide 20 resultados, y `--start-page 2` también los pide y muestra los últimos 10.

---

## 4. Funciones de IA

### 4.1 Elección de Proveedor

Cuando la TUI necesita un agente de IA, muestra un selector. Desde la CLI, el proveedor se elige de forma perezosa — solo se inicia el agente que necesitas.

**Matriz de decisión:**

| Necesitas… | Elige |
|---|---|
| Mejor opción gratuita, iteración rápida | Gemini |
| Mayor calidad analítica | Claude o GPT-4o |
| Air-gapped / sensible a la privacidad | Ollama |
| Menor coste por token con alta calidad | Claude Sonnet 4.6 |
| Mejor uso de herramientas / salida estructurada | Claude o GPT-4o |

### 4.2 Generador de Dorks con IA

Convierte lenguaje natural en un dork preciso que funciona en los dos motores:

```bash
python main.py -gd "Encontrar listas de precios en Excel de empresas de electrónica"
```

Transmite el dork en vivo a tu terminal:

```
filetype:xlsx "lista de precios" "electrónica" OR "electrónicos"
```

O por TUI: menú principal → **Generador de Dorks con IA**.

**Consejos para buenas descripciones:**

- Menciona los tipos de archivo explícitamente: "PDFs de contratos", "listas de precios en Excel"
- Menciona dominios/TLDs: ".gov", ".edu.co"
- Menciona exclusiones: "excluir sitios de marketing"

### 4.3 Planificador de Consultas con IA (ReAct)

El planificador toma un objetivo en lenguaje natural y lo investiga **paso a paso**. El modelo elige una herramienta de la lista blanca, ScannUs la ejecuta y el modelo ve el resultado antes de decidir el siguiente paso, de modo que un dominio o un email hallado en un paso puede guiar el siguiente. Cuando tiene suficiente, escribe un informe final con las fuentes de cada dato.

```bash
python main.py -p "Investigar brechas que afectan a acme.com y encontrar PII filtrada"
```

Una ejecución típica se ve así:

```
Ask before each step? [Y/n]

Step 1 · domain_recon
  why:   Establecer línea base (WHOIS, DNS, TLS, cabeceras, subdominios)
  args:  {'target': 'acme.com'}
Run this step? [Y/n]
  ✔  recon complete · 14 subdomains · headers 3/7

Step 2 · extract_pii
  why:   Leer la página de contacto hallada en dev.acme.com
  args:  {'url': 'https://dev.acme.com/contact'}
Run this step? [Y/n]
  ...
```

Puedes:

- **Aceptar** un paso → se ejecuta y el modelo lee el resultado.
- **Rechazar** un paso → el modelo lo sabe y busca otra vía. Tras dos pasos seguidos omitidos, la investigación termina.
- **Dejar de preguntar** → responde que no a la primera pregunta. Hazlo solo con objetivos de confianza, por lo que se explica abajo.

Una investigación termina cuando el modelo finaliza, tras 12 pasos o cuando se omiten varios pasos seguidos. Si el modelo deja de responder, ScannUs genera igualmente un informe con los pasos ejecutados.

El informe se muestra en pantalla y se guarda en `outputs/reports/investigation_<fecha>.md`. Todo lo hallado entra en el caso activo, así que `--save-case`, `--json`, `--csv`, `--html` y `--excel` también funcionan con `-p`.

#### Qué llega al proveedor de IA

El modelo lee los resultados de cada paso, incluido el texto de los sitios web, así que esas páginas llegan a tu proveedor de IA. Tenlo en cuenta según su política de datos.

- **Valores retenidos:** los números de tarjeta, cuentas bancarias, documentos de identidad y secretos filtrados llegan al modelo solo como conteos o como `[withheld: <categoría>]`, también dentro de los resultados del buscador y del texto de las páginas. Sus valores se quedan en tu caso local. Solo se retienen los formatos de la [referencia de extracción](#11-referencia-de-extracción-de-pii-y-secretos); nombres, emails, teléfonos y el resto del texto, como datos de salud, sí llegan al modelo.
- **Contraseñas:** el planificador ofrece `hibp_password` con un hash SHA-1, y cualquier contraseña en claro se enmascara en todo lo que se muestra o guarda.
- **El contenido web no es de confianza:** una página podría incluir texto escrito para desviar al modelo. ScannUs marca ese texto como datos para el modelo, pero ningún filtro es perfecto, y por eso cada paso pide confirmación por defecto.

### 4.4 El Catálogo de Herramientas

El planificador solo puede invocar herramientas en lista blanca. A la fecha de esta guía, hay 29 herramientas expuestas:

| Herramienta | Propósito |
|---|---|
| `search` | Ejecutar una búsqueda SERP |
| `deep_search` | Búsqueda + crawl + extracción de PII |
| `extract_pii` | Rastrear una URL y extraer PII |
| `tech_scan` | Fingerprinting de tecnologías web |
| `username_enum` | Enumeración Sherlock/Maigret |
| `identity_graph` | Grafo Noisy-OR ponderado de correlación de alias y cambios de usuario |
| `email_enum` | Búsqueda de registros en ~120 servicios vía Holehe |
| `phone_osint` | Inteligencia de número offline (operador, región, tipo de línea) + huella |
| `screenshot` | Captura de página completa |
| `wayback` | Timeline de capturas |
| `wayback_fetch` | Obtener contenido archivado en bruto |
| `wayback_extract` | Extracción de PII sobre una captura |
| `wayback_diff` | Diff entre dos capturas |
| `summarize_url` | Resumen con IA de una URL |
| `domain_recon` | Barrido completo de OSINT de dominio |
| `whois` | Consulta WHOIS |
| `dns_records` | Registros DNS |
| `tls_certificate` | Inspección de certificado TLS |
| `http_security_headers` | Cabeceras HTTP de hardening |
| `subdomains` | Enumeración crt.sh por CT-log |
| `reverse_image` | Imagen inversa multi-motor |
| `hibp_account` | Búsqueda de brecha por cuenta HIBP |
| `hibp_domain` | Brechas por dominio HIBP (gratis) |
| `hibp_breach` | Metadatos de una brecha individual (gratis) |
| `hibp_password` | Pwned Passwords con k-anonimato (gratis) |
| `vision_search_text` | Búsqueda semántica CLIP local sobre imágenes y fotogramas indexados (solo metadatos redactados) |
| `vision_case_summary` | Resumen local del índice visual: conteo de medios, clústeres faciales, activos con GPS y estado de colas |
| `vision_web_face_search` | Busca dónde aparece una URL pública `http(s)` en la web y verifica candidatos localmente con ArcFace + PDQ (nunca sube archivos locales del disco) |
| `vision_crawl_domain_faces` | Rastreo acotado de un dominio público `http(s)` (respetando `robots.txt` y caché no-face de 14 días) para un `cluster:<id>` o URL pública |

Cada herramienta devuelve `{status, summary, data}`. El modelo lee el resumen y los datos de los últimos 8 pasos, y solo el resumen de los anteriores, para elegir el siguiente paso. Las herramientas de inteligencia visual nunca envían bytes de imágenes ni vectores biométricos a proveedores LLM externos — únicamente resúmenes de metadatos redactados.

---

## 5. Análisis por URL

Tras una búsqueda verás una tabla paginada. Escribe el ID de un resultado para abrir el **Submenú de Análisis de URL**, que ofrece 10 opciones de exploración profunda para esa URL.

### 5.1 Resumir Contenido

```
Análisis de URL → Resumir contenido (IA)
```

Obtiene la página, extrae el texto limpio (pipeline trafilatura → readability → BeautifulSoup), lo trocea si hace falta (ventanas de 12 KB con solape de 500 caracteres) y alimenta cada trozo al proveedor de IA seleccionado. La salida se transmite a la terminal y se renderiza en un panel con borde verde.

### 5.2 Extraer PII

```
Análisis de URL → Extraer PII
```

Obtiene la página y ejecuta la **batería de regex de secretos + PII** sobre el texto. Mira la [Referencia de Extracción de PII y Secretos](#11-referencia-de-extracción-de-pii-y-secretos) para la lista completa de categorías detectadas.

Salida:

```
╭──────────────────────────────────────────────────╮
│ PII Extraído                                     │
├──────────────────────────────────────────────────┤
│ Emails       │ alicia@acme.com                   │
│              │ borja@acme.com                    │
│ Teléfonos    │ +34-600-123-456                   │
│ Iban         │ ES9121000418450200051332          │
│ Aws_keys     │ AKIAIOSFODNN7EXAMPLE              │
│ Github_pat   │ ghp_aBcDeFgHiJ…                   │
│ Btc_wallets  │ 1A1zP1eP5QGefi2DMPTfTL5SLmv7…     │
╰──────────────────────────────────────────────────╯
```

### 5.3 Escaneo de Tecnologías Web

```
Análisis de URL → Escanear tecnologías web
```

Ejecuta Wappalyzer (preferido) o webtech (de respaldo) contra la URL e imprime una tabla categorizada.
Wappalyzer carga la página en el Chromium de Playwright, así que también ve lo que generan los scripts;
ejecuta `playwright install chromium` una vez para activarlo. Sin navegador hace un escaneo HTTP que
detecta menos tecnologías. El escaneo no verifica certificados, así que ScannUs comprueba antes el
certificado y avisa si falla:

```
CMS              WordPress 6.4
Framework        React 18.2
Servidor web     nginx 1.25
CDN              Cloudflare
Analítica        Google Analytics, Mixpanel
Tag managers     Google Tag Manager
```

También disponible de forma independiente:

```bash
python main.py -i    # luego elige "Escaneo de Tecnologías Web"
```

### 5.4 Descargar Archivo

```
Análisis de URL → Descargar archivo
```

Descarga HTTP directa de la URL con extracción automática de metadatos:

| Tipo de archivo | Metadatos extraídos |
|---|---|
| PDF | Título, autor, creador, productor, fecha de creación, número de páginas |
| DOCX | Propiedades core (título, autor, last-modified-by, etc.) |
| XLSX | Propiedades del libro de trabajo |
| Imágenes | EXIF (modelo de cámara, GPS, marca temporal, software) |

Se guarda en `outputs/downloads/`.

### 5.5 Descargar Medios

```
Análisis de URL → Descargar medios
```

Dispara el **descargador de medios de tres niveles** (mira la [Sección 12](#12-descargador-de-medios)). Te preguntará:

1. **Tipo de medio** — `all`, `images`, `videos` o `audio`
2. **¿Usar Selenium para páginas con JS?** — `s`/`N`

Salida: un archivo ZIP estructurado en `outputs/media/`.

### 5.6 Capturar Pantalla

```
Análisis de URL → Capturar pantalla
```

Selecciona automáticamente el motor de capturas:

1. **Playwright (Chromium)** — preferido. El más fiable; maneja web moderna.
2. **Selenium (Firefox headless)** — respaldo. Redimensiona la ventana a la altura total del documento para una PNG de página completa de un solo disparo.

Se guarda en `outputs/screenshots/<host_slug>_<timestamp>.png`.

### 5.7 Wayback Machine

```
Análisis de URL → Historial Wayback Machine
```

Consulta la API CDX de Internet Archive para obtener la línea temporal de capturas de la URL. Renderiza una tabla de marcas temporales + códigos de estado + tipos MIME.

Para flujos más profundos con Wayback, mira la [Sección 10](#10-wayback-machine-en-profundidad).

### 5.8 Análisis Profundo con IA

```
Análisis de URL → Análisis profundo con IA
```

Como Resumir, pero con un prompt orientado a OSINT. Se le pide a la IA que extraiga:

- Personas, organizaciones, ubicaciones mencionadas
- Relaciones implícitas ("X trabaja para Y", "A reporta a B")
- Pistas de investigación ("se menciona el email de Y — prueba el patrón de formato")
- Puntos clave de inteligencia

Se renderiza en un panel con borde amarillo.

### 5.9 Grafo de Relaciones entre Entidades

```
Análisis de URL → Grafo de relaciones entre entidades
```

La IA extrae entidades y sus relaciones en JSON estructurado; Pyvis renderiza un grafo HTML interactivo. Salida: `outputs/graphs/graph_<host>.html`.

Ábrelo en cualquier navegador para explorar, hacer zoom y arrastrar los nodos.

### 5.10 Scraping Profundo (Renderizado JS)

```
Análisis de URL → Scraping profundo
```

Para Single-Page Applications y sitios con mucho JS que el HTTP estático no puede alcanzar:

1. Levanta Firefox headless vía Selenium.
2. Carga la URL, espera a `document.readyState === 'complete'`.
3. Hace scroll hasta el final (dispara cargas lazy).
4. Extrae el texto del DOM renderizado.
5. Ejecuta la extracción de PII contra el texto renderizado.

Más lento que el fetching estático pero revela contenido que de otro modo es invisible para los scrapers.

---

## 6. Búsqueda Inversa de Imágenes

Orquestador multi-motor y multi-nivel. Siempre devuelve *algo* porque el nivel de URLs manuales nunca falla.

```bash
python main.py -rev https://example.com/foto.jpg
```

O vía TUI: menú principal → **Búsqueda Inversa de Imagen**.

Para **fotos locales o carpetas** — y para descargar automáticamente las páginas candidatas y verificar rostros localmente con ArcFace + `PDQ` de 256 bits (filtrando falsos positivos) — usa `--vision-web-search` (consulta la [Sección 13.3](#133-descubrimiento-facial-en-la-web)).

### Desglose por niveles

| Nivel | Motor | Autenticación | Qué devuelve |
|---|---|---|---|
| 1 | **SerpApi Google Lens** | `SERPAPI_API_KEY` | Coincidencias exactas y visuales desde Google Lens (usado en `--vision-web-search` y descubrimiento inverso de candidatos) |
| 2 | **TinEye** | `TINEYE_PUBLIC_KEY` + `TINEYE_PRIVATE_KEY` (o `TINEYE_API_KEY` para cargas locales) | Coincidencias exactas, dominios espejo, fechas de rastreo |
| 3 | **Bing Visual Search** | `BING_VISUAL_SEARCH_KEY` | Imágenes visualmente similares y páginas de origen (admite URLs y cargas locales) |
| 4 | **Yandex CBIR** | Ninguna (carga directa / HTML + respaldo Selenium con cooldown SmartCaptcha) | Fuerte para coincidencia facial y descubrimiento amplio de sitios (expande la pestaña *Sites*) |
| 5 | **Respaldo manual** | Ninguna | URLs a Google Lens, Bing, Yandex, TinEye, SauceNAO con la imagen pre-rellenada |

### Salida de ejemplo

```
Imagen inversa: 14 entradas (tineye×2, bing×3, yandex×4, manual×5)
```

### Lista blanca de motores

```bash
python main.py -rev https://example.com/foto.jpg
# (interactivo — automático)

# O en un paso de plan:
{"tool": "reverse_image",
 "args": {"url": "https://example.com/foto.jpg",
          "engines": ["tineye", "yandex", "manual"]}}
```

---

## 7. Enumeración de Usuarios

Verifica un nombre de usuario contra 400+ sitios (Sherlock) o 3000+ sitios (Maigret) sociales.

```bash
python main.py --username-enum jperez88
python main.py --username-enum jperez88 --enum-backend sherlock
python main.py --username-enum jperez88 --enum-backend maigret    # solo Linux/macOS
python main.py --username-enum jperez88 --enum-backend auto       # prefiere Sherlock
```

O TUI: menú principal → **Enumeración de Usuarios**. Te pedirá:

1. El nombre de usuario/handle
2. Backend (auto/sherlock/maigret)
3. Timeout por sitio (por defecto 20s)

### Comparativa

| Backend | Sitios | Velocidad | Termux | Python 3.13 |
|---|---|---|---|---|
| **Sherlock** | ~400 | Rápido (concurrente) | ✅ | ✅ |
| **Maigret** | ~3000 | Más lento (más exhaustivo) | ❌ | ⚠️ Fija aiohttp 3.8.x |

Los resultados se renderizan en una tabla:

```
╭─────────────┬───────────────────────────────────╮
│ Sitio       │ URL                               │
├─────────────┼───────────────────────────────────┤
│ GitHub      │ https://github.com/jperez88       │
│ Twitter     │ https://twitter.com/jperez88      │
│ Reddit      │ https://reddit.com/user/jperez88  │
╰─────────────┴───────────────────────────────────╯
```

**Falsos positivos:** algunos sitios responden "encontrado" para cualquier usuario con cierta forma (por ejemplo, cualquiera que lleve un punto). Por eso cada búsqueda consulta también un usuario inventado con la misma forma (misma longitud, mismos separadores, dígitos y letras en los mismos sitios), y se quitan los sitios que también lo "encuentren". ScannUs dice cuáles quitó. Los usuarios de menos de 5 letras y dígitos se buscan sin control, porque un usuario inventado tan corto suele existir de verdad.

### 7.1 Enumeración de Emails (Holehe)

El equivalente de Sherlock/Maigret para correos electrónicos. Dado un email,
**Holehe** sondea ~120 servicios (Instagram, Twitter, Pinterest, Spotify,
Adobe, Pornhub, …) mediante sus flujos de recuperación de contraseña y
reporta dónde está registrada la dirección — *sin enviar ningún correo al
objetivo*.

```bash
python main.py --email-enum objetivo@example.com              # solo servicios reclamados
python main.py --email-enum objetivo@example.com --email-enum-all   # reporte completo
```

TUI: menú principal → **Enumeración de Emails**.

**En qué se diferencia de herramientas relacionadas:**

| Herramienta | Qué responde |
|---|---|
| `--hibp-account` | *¿Este email apareció en alguna filtración conocida?* |
| `--email-enum` (Holehe) | *¿Dónde está registrado este email hoy?* |
| `-e/--email` (PII profundo) | *¿Qué dice la web sobre este email — páginas, menciones, PII?* |

Los resultados se cachean 12h bajo el namespace `email_enum`, así que reejecutar
la misma búsqueda es instantáneo. Una ejecución en la que ningún servicio
respondió no se guarda en caché.

**Limitaciones:**

- Los detectores por sitio se degradan a medida que los servicios cambian sus
  flujos de recuperación — espera falsos negativos ocasionales. Fija una
  versión conocida de `holehe` en `pyproject.toml`. ScannUs ejecuta las
  comprobaciones de Holehe dentro de su propio proceso, así que nunca arranca
  el comando `holehe`, que se actualiza solo con pip, y la versión fijada se
  mantiene.
- Holehe informa igual un rate limit que una petición fallida. ScannUs cuenta
  esos servicios como **no comprobados** y los muestra aparte en el total,
  porque el email podría estar registrado ahí. Si no responde ningún servicio,
  el comando falla (código de salida 1) en vez de informar cero registros.
  Vuelve a intentarlo tras unos minutos si una cuenta conocida no aparece.
- **No** lo uses para enumeración masiva: los rate limits + captchas te bloquearán.

**Instalación:** `pip install holehe`. Si falta, `--email-enum` imprime una
sugerencia amistosa de instalación y sale limpiamente.

### 7.2 Inteligencia de Teléfono (libphonenumber)

El equivalente de la enumeración de usuarios/emails para números de teléfono.
Dado un número, ScannUs resuelve todo lo que puede saberse **sin conexión** a
partir de los metadatos de libphonenumber de Google — validez, país/región,
ubicación geográfica, operador, zonas horarias y tipo de línea (móvil / fijo /
VoIP / gratuito) — y luego genera una **huella OSINT**: dorks de búsqueda listos
para ejecutar (sobre las distintas formas escritas del número) más enlaces de
consulta de números (Truecaller, WhatsApp `wa.me`, Sync.me).

```bash
python main.py --phone-osint "+14155552671"      # se prefiere formato internacional
```

TUI: menú principal → **Inteligencia de Teléfono**. Se te pedirá el número y una
pista de región ISO-3166 opcional (p. ej. `US`) para números en formato nacional.

Salida de ejemplo:

```
╭───────────────┬──────────────────────╮
│ Campo         │ Valor                │
├───────────────┼──────────────────────┤
│ Válido        │ sí                   │
│ E.164         │ +14155552671         │
│ Región        │ US                   │
│ Ubicación     │ San Francisco, CA    │
│ Operador      │ —                    │
│ Tipo de línea │ fijo o móvil         │
│ Zonas horarias│ America/Los_Angeles  │
╰───────────────┴──────────────────────╯
```

**En qué se diferencia de herramientas relacionadas:**

| Bandera | Qué responde |
|---|---|
| `--phone-osint` | *¿Qué puedo saber del número en sí — región, operador, tipo de línea — y dónde busco después?* |
| `-t/--phone` (PII profundo) | *¿Qué dice la web sobre este número — páginas, menciones, PII?* |

**Notas:**

- **Offline, sin clave, instantáneo.** libphonenumber incluye sus propios
  metadatos, así que no hay llamada de red, ni API key, ni (a diferencia de los
  enumeradores) caché o rate limit. Funciona en todas partes, incluido Termux.
- Los datos de operador son escasos en algunas regiones (libphonenumber solo
  incluye mapas de operador para rangos móviles en países soportados) — un
  operador en blanco es normal.
- La entrada inválida o no analizable se reporta con una advertencia y metadatos
  de mejor esfuerzo, en lugar de un fallo.

**Los pivotes de huella** alimentan el Findings Hub: ejecutar un dork de búsqueda
de la huella vuelca sus URLs de resultado de vuelta a la sesión, encadenando
`teléfono → búsqueda → URLs → analizar / descargar`.

### 7.3 Grafo de Identidad (Correlación de Alias y Cambios de Usuario)

Las personas cambian de usuario, reparten identidades entre plataformas o dejan
enlaces cruzados en biografías y capturas históricas. `--identity-graph` construye
un **Grafo de Identidad OSINT ponderado y explicable** en Python puro (corre en
todas las plataformas, incluido Termux) y exporta un grafo HTML interactivo con
Pyvis en `outputs/graphs/`.

```bash
python main.py --identity-graph jperez88
python main.py --identity-graph jperez88 --max-pivots 3 --cross-cases --ai
```

TUI: menú principal → **Identity Graph**.

#### Cómo se puntúan las aristas

Cada arista entre dos usuarios conserva registros `EvidenceItem` auditables
combinados mediante agregación probabilística **Noisy-OR**:

```
score = 1 - prod(1 - w_i)
```

Múltiples indicios independientes de peso bajo o medio se refuerzan entre sí de
forma transparente sin cajas negras. Las familias deterministas de señales son:

| Señal | Peso | Significado |
|---|---|---|
| `redirect_rename` / `canonical_rename` | 0.90 | Redirección HTTP de plataforma o `rel="canonical"` del usuario antiguo al nuevo |
| `declared_link` / `shared_selector` | 0.85 | Declaraciones `rel="me"` / JSON-LD `sameAs`, o email/cartera/dominio compartido |
| `wayback_rename` / `avatar_face_high` | 0.80 | Cambio de enlace histórico en Wayback Machine o coincidencia facial ArcFace de alta confianza |
| `avatar_exact` / `avatar_pdq` / `avatar_perceptual` | 0.75 / 0.70 / 0.65 | Reutilización de avatar por SHA-256 exacto, PDQ de 256 bits o dHash perceptual |
| `shared_media_repost` | 0.60 | Medios republicados vinculados entre cuentas mediante Inteligencia Visual |
| `bio_link` / `bio_mention` / `serp_mention` / `ai_hint` | 0.55 / 0.45 | Enlaces en bio, menciones de cambio ("antes @…"), dorks SERP o pistas opcionales con `--ai` |
| `visual_cooccurrence` | 0.35 | Co-aparición sociométrica en el mismo evento lógico fotográfico o de vídeo (`--vision-associates`) |
| `serp_cooccur` / `handle_similarity` | 0.25 / 0.20 | Co-mención en resultados de búsqueda o alta similitud morfológica del handle |

#### Opciones

- `--max-pivots N` — máximo de alias candidatos a expandir automáticamente (por defecto: `2`).
- `--cross-cases` — busca solapamientos de alias, selectores y activos visuales contra otros casos guardados en `cases.db` / `vision.db`.
- `--ai` — enriquece las pistas de alias y añade un resumen narrativo con el LLM configurado.
- También disponible en el Planificador con IA como la herramienta `identity_graph`.

---

## 8. OSINT de Dominios y Red

```bash
python main.py --recon example.com
```

Ejecuta el **barrido completo de reconocimiento** en un solo comando:

```
┌─ WHOIS ─────────────────────────────────
│  Registrador: ICANN
│  Creado:     1995-08-13
│  Expira:     2026-08-12
│  ...
├─ Registros DNS ────────────────────────
│  A      →  93.184.216.34
│  AAAA   →  2606:2800:220:1:248:1893:25c8:1946
│  MX     →  10 mail.example.com
│  NS     →  a.iana-servers.net, b.iana-servers.net
│  ...
├─ Seguridad de email ───────────────────
│  SPF       →  v=spf1 -all
│  DMARC     →  v=DMARC1; p=reject; rua=mailto:...
│  Pista DKIM →  default._domainkey.example.com  (no encontrada)
├─ Certificado TLS ──────────────────────
│  Sujeto    →  www.example.com
│  SANs      →  www.example.com, example.com
│  Válido hasta: 2026-03-15  (245 días restantes)
│  Cifrado   →  TLS_AES_256_GCM_SHA384  (TLSv1.3)
├─ Cabeceras HTTP de seguridad ──────────
│  Puntuación: 6/10
│  HSTS       ✓   max-age=31536000
│  CSP        ✓   presente
│  COOP       ✗   ausente
│  COEP       ✗   ausente
│  X-Frame    ✓   SAMEORIGIN
│  ...
├─ Subdominios (crt.sh) ─────────────────
│  47 subdominios descubiertos
│  api.example.com, dev.example.com, staging…
└─ Consulta de host en Shodan ───────────
   Puertos: 80, 443, 8080
   Servicios: nginx, ssh
```

### Primitivas individuales

Puedes ejecutar cada pieza por separado desde la TUI:

| Entrada de menú | Qué hace |
|---|---|
| Recon completo | Las siete |
| WHOIS | Solo metadatos del registrador |
| Registros DNS | Todos los tipos de registro |
| Seguridad de email (SPF/DMARC) | Autenticación de correo |
| Certificado TLS | Cadena de cert + validez |
| Cabeceras HTTP de seguridad | Puntuación de cabeceras de hardening |
| Subdominios (crt.sh) | Enumeración pasiva CT-log |
| Consulta de host Shodan | Banners de servicios (requiere `SHODAN_API_KEY`) |

### TTLs de caché para recon

WHOIS rara vez cambia (cacheado 7d). DNS cambia con frecuencia (cacheado 1h). crt.sh es append-only (cacheado 24h).

---

## 9. Inteligencia de Brechas y Filtraciones (HIBP)

ScannUs integra toda la superficie de la API de Have I Been Pwned más el endpoint gratuito de Pwned Passwords con k-anonimato.

### 9.1 Consulta por cuenta (de pago)

```bash
python main.py --hibp-account objetivo@example.com
```

Requiere `HIBP_API_KEY`. Devuelve:

- **Brechas** que contienen este email
- **Pastes** que referencian este email (Pastebin, GitHub Gist, etc.)

Salida de ejemplo:

```
╭──────────────────────────────────────────────────────────────╮
│ Brechas para objetivo@example.com  (3 coincidencias)         │
├──────────┬────────────┬──────────┬─────────────┬─────────────┤
│ Nombre   │ Dominio    │ Fecha    │ Cuentas     │ Datos       │
├──────────┼────────────┼──────────┼─────────────┼─────────────┤
│ Adobe    │ adobe.com  │ 2013-10  │ 152,445,165 │ Email…      │
│ LinkedIn │ linkedin.. │ 2012-05  │ 164,611,595 │ Email…      │
│ Dropbox  │ dropbox..  │ 2012-07  │  68,648,009 │ Email…      │
╰──────────┴────────────┴──────────┴─────────────┴─────────────╯
```

### 9.2 Consulta por dominio (gratis)

```bash
python main.py --hibp-domain example.com
```

No requiere clave de API. Lista cada brecha registrada que afecte al dominio. Útil para una verificación rápida de la higiene de una empresa.

### 9.3 Detalles de una brecha (gratis)

```bash
python main.py --hibp-breach Adobe
python main.py --hibp-breach LinkedIn
```

Devuelve metadatos completos de la brecha incluyendo el texto descriptivo, flag de sensibilidad y la lista exacta de clases de datos que se filtraron.

### 9.4 Pwned Passwords (gratis, seguro)

```bash
python main.py --hibp-password
```

Se te pedirá una contraseña con **entrada oculta** (sin eco en terminal). El texto plano se hashea localmente con SHA-1; solo los primeros 5 caracteres hex del hash se envían a `api.pwnedpasswords.com`. El hash completo nunca sale de tu proceso.

Salidas de ejemplo:

```
✔  La contraseña no se encontró en ningún corpus HIBP conocido.
```

```
⚠  Contraseña vista en el corpus HIBP: 3 vez/veces — cámbiala.
```

```
✘  Contraseña vista en el corpus HIBP: 9.999.999 vez/veces — NO la uses en ningún sitio.
```

### 9.5 Garantía de privacidad

| Lo que nunca ocurre | Lo que sí ocurre |
|---|---|
| La contraseña en texto plano sale de tu máquina | El hash SHA-1 se calcula localmente |
| Se envía el hash completo a HIBP | Se envían los 5 primeros caracteres hex a HIBP |
| El texto plano se registra en algún sitio | El texto plano se descarta inmediatamente después de hashear |

Puedes verificar esto ejecutando un sniffer de paquetes (`tcpdump`, `wireshark`) mientras invocas `--hibp-password`. Solo el prefijo aparece en el tráfico saliente.

---

## 10. Wayback Machine en Profundidad

### 10.1 Consulta de línea temporal

```bash
python main.py -q "site:example.com"
# selecciona un resultado → Análisis de URL → Historial Wayback Machine
```

Devuelve una tabla de capturas: marca temporal, código de estado, tipo MIME.

### 10.2 Obtener una captura

Disponible vía el Planificador de Consultas con IA con la herramienta `wayback_fetch`, o programáticamente:

```python
from analysis.advanced_osint import wayback_fetch_snapshot
snap = wayback_fetch_snapshot("https://example.com", "20200615")
# {timestamp, date, archive_url, status, mime, size, text}
```

Formatos de marca temporal aceptados:

| Entrada | Significado |
|---|---|
| `latest` | Captura más reciente |
| `earliest` | Primera captura existente |
| `2020` | Captura más cercana al año 2020 |
| `2020-06` | La más cercana a junio de 2020 |
| `20200615` | Fecha (YYYYMMDD) |
| `20200615120000` | Marca CDX completa de 14 dígitos |

### 10.3 Extracción de PII sobre una captura

Herramienta: `wayback_extract`. Obtiene una captura y ejecuta toda la batería de PII/secretos sobre ella. Surfacea identificadores que han sido eliminados del sitio en producción.

```
Paso del plan: {
  "tool": "wayback_extract",
  "args": {"url": "https://example.com/equipo", "timestamp": "2019"}
}
```

### 10.4 Diff entre capturas

Herramienta: `wayback_diff`. Renderiza un diff unificado entre dos capturas:

```
{
  "tool": "wayback_diff",
  "args": {"url": "https://example.com/sobre-nosotros",
           "ts_a": "2018", "ts_b": "latest"}
}
```

Salida:

```
2018-01-15 -> 2024-08-03: +127 -83
+ Teléfono: +34-600-909-090
+ Email: contacto@nuevaco.example
- Teléfono: +34-600-012-345
- Oficina: Calle Vieja 123
```

Las capturas con huellas digitales de contenido idénticas (SHA-256) se marcan con `(idéntica)`.

---

## 11. Referencia de Extracción de PII y Secretos

El motor de extracción de ScannUs detecta y valida **25+ categorías de identificadores**. Todos los validadores comprueban estructura Y checksums cuando aplica.

### PII estándar

| Categoría | Validación |
|---|---|
| **Emails** | Regex + decodificación de ofuscación (`[at]`, `(dot)`, `&#64;`, con espacios); filtro de falsos positivos excluye `noreply@*`, bots, dominios de prueba y nombres de recursos como `logo@2x.png` |
| **Teléfonos** | libphonenumber (internacional, consciente del país). Los dígitos sin `+` ni separadores necesitan además una palabra cercana como "teléfono" o "tel" |
| **Usuarios** | Una etiqueta como `user:` o `login=`; un texto normal como "the user agent" no cuenta |
| **Personas y lugares** | Presidio, si está instalado. Una persona necesita al menos dos palabras |

### Documentos de identidad

| Categoría | Validación |
|---|---|
| **SSN de EE. UU.** | Regex + rechaza área 000/666/9xx, grupo 00, serie 0000 |
| **CPF brasileño** | Checksum de dos dígitos módulo 11; rechaza dígitos todos iguales |
| **SIN canadiense** | Algoritmo Luhn |
| **CUIT/CUIL argentinos** | Prefijo de tipo + dígito verificador módulo 11. Once dígitos seguidos necesitan además la palabra CUIT o CUIL cerca |
| **DNI argentino** | Necesita una etiqueta `DNI` |
| **RFC mexicano** | Estructural |
| **CC, TI y CE colombianas** | Necesitan una etiqueta delante (`C.C.`, `CC`, `cédula`, `T.I.`, `TI`, `tarjeta de identidad`, `C.E.`, `cédula de extranjería`) y de 6 a 11 dígitos, con o sin puntos |
| **NIT colombiano** | Necesita la etiqueta `NIT`. Si trae dígito de verificación, debe cumplir el módulo 11 de la DIAN |

### Financiero

| Categoría | Validación |
|---|---|
| **IBAN** | Regex por código de país + checksum |
| **Tarjetas de crédito** | Prefijo de emisor + longitud + Luhn. Los números sin agrupar necesitan además una palabra cercana como "tarjeta" o una fecha de caducidad |

### Secretos de nube y API

| Categoría | Patrón |
|---|---|
| **AWS** | `AKIA…` / `ASIA…` + 16 caracteres |
| **GitHub PAT** | `ghp_` / `ghu_` / `gho_` / `ghr_` / `ghs_` + 36 caracteres; o `github_pat_` + 82 caracteres |
| **GitLab PAT** | `glpat-` + 20 caracteres |
| **Tokens Slack** | `xoxa-` / `xoxb-` / `xoxp-` / `xoxr-` / `xoxs-` |
| **Stripe** | `(sk\|rk\|pk)_(live\|test)_…` |
| **Google API** | `AIza` + 35 caracteres |
| **Bot de Discord** | Patrón de token |
| **Bot de Telegram** | `<dígitos>:<35 caracteres>` |
| **Claves privadas PEM** | `-----BEGIN…PRIVATE KEY-----` |
| **JWTs** | Cabecera decodificada; requiere campo `alg` válido |

### Carteras cripto

| Categoría | Validación |
|---|---|
| **Bitcoin P2PKH/P2SH** | base58check decode + checksum |
| **Bitcoin Bech32** | Regex (`bc1q…`) |
| **Ethereum** | Checksum EIP-55 mixed-case con Keccak-256 (vía pycryptodome) |

### Red

| Categoría | Validación |
|---|---|
| **IPv4 pública** | `ipaddress` de stdlib; filtra privadas, loopback, link-local, multicast y versiones de software como `Chrome/124.0.0.0` |
| **IPv6 pública** | `ipaddress` de stdlib; mismos filtros |
| **MAC** | `XX:XX:XX:XX:XX:XX` o `XX-XX-…` |

### Niveles de confianza

Cada hallazgo guardado tiene un nivel de confianza:

| Nivel | Significado | Ejemplos |
|---|---|---|
| **high** | Lo respalda un checksum o un prefijo de proveedor | Emails, IBAN, tarjetas, identificadores fiscales, claves de API, carteras |
| **medium** | Se basa solo en el formato | Teléfonos, usuarios, IPs, MAC, SSN, RFC |
| **low** | Es una estimación estadística, trátalo como una pista | Personas y lugares de Presidio |

### Ejemplo de salida de extracción

```python
from search.smart_search import extract_information

text = """
Contacto: alicia@acme-corp.io o llamar al +34 912 34 56 78
AWS: AKIAIOSFODNN7EXAMPLE
BTC: 1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa
ETH: 0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed
"""

print(extract_information(text))
# {
#   "emails":          ["alicia@acme-corp.io"],
#   "phones":          ["+34 912 34 56 78"],
#   "btc_addresses":   ["1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"],
#   "eth_addresses":   ["0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"],
#   "aws_access_keys": ["AKIAIOSFODNN7EXAMPLE"],
# }
```

---

## 12. Descargador de Medios

Estrategia de fallback de tres niveles. Cada nivel se intenta en orden; si falla, ScannUs pasa al siguiente.

### Nivel 1: yt-dlp (1000+ plataformas)

El primer intento. Cubre YouTube, Vimeo, TikTok, Twitter/X, Instagram, Twitch, Facebook, más de 1000 sitios de nicho. Maneja streams adaptativos HLS/DASH.

### Nivel 2: Reproducción click-play con Selenium

Para reproductores de video personalizados (CMS propietario, reproductores con paywall). ScannUs:

1. Levanta Firefox headless
2. Encuentra el elemento `<video>`
3. Hace clic en el botón de play
4. Espera 2 segundos a que se llene el atributo `src`
5. Lee la URL resuelta y la descarga

### Nivel 3: HTML estático

Para páginas con `<video src="…">` enlazado directamente que no requieren JS. El caso más simple.

### Uso

```bash
python main.py --media-scrape "https://example.com/galeria"
python main.py --media-scrape "https://example.com/galeria" --zip
python main.py --media-scrape "https://example.com/galeria" --index-vision
```

O desde el menú por-URL tras una búsqueda → "Descargar medios".

Te preguntará:

1. **Tipo de medio** — `all`, `images`, `videos`, `audio`
2. **¿Usar Selenium para páginas con JS?** — `s` si el sitio es rico en JS

### Características

- **Concurrente** — `ThreadPoolExecutor` paraleliza las descargas
- **Almacén direccionado por contenido** — los activos se guardan deduplicados por SHA-256 en `outputs/media/store/`
- **Integración con Inteligencia Visual (`--index-vision`)** — registra cada imagen o vídeo descargado directamente en `outputs/vision/vision.db` para EXIF, PDQ, biometría facial y búsqueda CLIP (mira la [Sección 13](#13-inteligencia-visual-y-descubrimiento-facial-en-la-web))
- **Consciente del MIME** — clasifica en subdirectorios `images/`, `videos/`, `audio/`
- **Mínimo 5 KB** — filtra píxeles de tracking y respuestas vacías
- **Reintentos con backoff** — 3 intentos con retraso exponencial (los fallos HTTP permanentes se detienen de inmediato)
- **Empaquetado opcional en ZIP (`--zip`)** — agrupa los activos descargados en un único archivo estructurado

---

## 13. Inteligencia Visual y Descubrimiento Facial en la Web

ScannUs incorpora un subsistema de **Inteligencia Visual local-first** (`analysis/vision/`) diseñado para investigaciones sensibles a la privacidad en hardware modesto. Todo el hashing perceptual, biometría facial, embeddings semánticos, clustering y evaluación de Watchlist se ejecuta **100% en local** sobre ONNX Runtime y SQLite (`sqlite-vec`): ninguna imagen en bruto ni vector biométrico sale hacia proveedores LLM.

### 13.1 Instalación, Hardware y Arquitectura de Privacidad

Instala el extra opcional `vision` y descarga los modelos ONNX verificados mediante SHA-256:

```bash
pip install -e ".[vision]"
python main.py --vision-pull-models
```

Dependencia opcional del sistema: instala `ffmpeg` para habilitar el muestreo de fotogramas clave por cambio de escena en vídeos ingestados.

#### Almacenamiento y modelo de seguridad

- **Base de datos:** `outputs/vision/vision.db` (SQLite WAL + `sqlite-vec`), restringida al propietario (`0o600`).
- **Almacén direccionado por contenido:** `outputs/media/store/` (`0o700`), deduplicado por `SHA-256` con protección frente a bombas de descompresión (`max_image_bytes = 32 MB`, `max_image_pixels = 40 MP`).
- **Recortes faciales:** `outputs/vision/crops/` (`0o700`), recortes alineados de 112×112 para revisión humana e informes offline.
- **Caché de modelos:** `outputs/cache/models/` (pesos verificados contra hashes SHA-256 fijados).
- **Control de RAM y CPU:** el Nivel 3A (biometría facial) y el Nivel 3B (embeddings semánticos CLIP) se drenan **secuencialmente en subprocesos `spawn` aislados** para devolver la RAM al sistema operativo entre etapas, con hilos CPU limitados y prioridad `nice +10`.

#### Opciones compartidas de ejecución

| Flag | Por defecto | Propósito |
|---|---|---|
| `--vision-case NOMBRE` | `""` | Acotar o etiquetar comandos visuales a un caso guardado |
| `--face-profile PERFIL` | `fast` | Extractor facial: `fast` (MobileFaceNet `w600k_mbf`) o `high_precision` (ArcFace `w600k_r50`) |
| `--det-size N` | `640` | Resolución `N×N` del detector SCRFD (súbela a `960` en fotos multitudinarias) |
| `--no-faces` | desactivado | Omitir detección/embeddings faciales (Nivel 3A) durante ingesta o drenado |
| `--no-clip` | desactivado | Omitir indexación semántica CLIP (Nivel 3B) durante ingesta o drenado |

### 13.2 Ingesta Local, Búsqueda Semántica y Búsqueda Facial

La cascada local procesa cada activo visual en orden:

1. **Nivel 1 (Exacto y Forense):** deduplicación `SHA-256` + extracción de metadatos EXIF (marca/modelo de cámara, marcas temporales, coordenadas GPS, software).
2. **Nivel 2 (Perceptual):** hash `PDQ` de 256 bits + `MIH256` (Multi-Index Hashing) para detección en milisegundos de cuasi-duplicados y reposts.
3. **Nivel 3A (Rostros):** detección SCRFD + alineación de 5 puntos + embeddings ArcFace de 512 dimensiones + clustering aglomerativo incremental.
4. **Nivel 3B (Semántico):** embeddings de imagen y texto `FastEmbed` `CLIP ViT-B/32` para recuperación visual en lenguaje natural.
5. **Vídeos:** extracción de fotogramas clave por cambio de escena con `ffmpeg` (hasta 25 fotogramas por vídeo, respaldo cada 5 s) alimentados a los Niveles 2–3B.

```bash
# Ingestar un archivo, directorio o URL pública (etiquetado opcionalmente a un caso)
python main.py --vision-ingest ./fotos_evidencia --vision-case acme
python main.py --vision-ingest https://example.com/foto.jpg --det-size 960 --face-profile high_precision

# Drenar secuencialmente las colas pendientes de Nivel 3A y Nivel 3B
python main.py --vision-process

# Búsqueda semántica CLIP en lenguaje natural sobre imágenes y fotogramas locales
python main.py --vision-search-text "motocicleta roja" --vision-case acme

# Búsqueda visual híbrida (SHA-256 + PDQ + similitud CLIP)
python main.py --vision-search-image ./referencia.jpg

# Búsqueda biométrica facial (umbrales calibrados: Alta >= 0.50, Requiere Revisión 0.38..0.49)
python main.py --vision-search-face ./retrato.jpg

# Listar clústeres faciales recurrentes en los medios indexados
python main.py --vision-clusters
```

> **Garantía de revisión analítica:** las coincidencias faciales nunca se presentan como prueba absoluta. Los puntajes se calibran en niveles **Alta** (`>= 0.50` de similitud coseno) y **Requiere Revisión** (`0.38–0.49`) con recortes alineados lado a lado para verificación humana.

### 13.3 Descubrimiento Facial en la Web

Localiza dónde aparecen en la web pública las fotografías o el rostro de un sujeto, verificando localmente cada candidato descubierto para descartar falsos positivos visuales:

```bash
# Buscar a partir de una foto, carpeta de referencia, URL pública o clúster facial local
python main.py --vision-web-search ./fotos --vision-hint "Juana Pérez" --vision-report caza.html
python main.py --vision-web-search cluster:1 --vision-max-probes 3 --vision-case acme
```

#### Cómo funciona el buscador web facial

1. **Construcción multi-sonda:** extrae embeddings ArcFace alineados, hashes `PDQ` Dihedral D4 y (si hace falta) embeddings `CLIP` de hasta `--vision-max-probes` (por defecto `3`) fotos representativas.
2. **Descubrimiento multi-fuente de candidatos:**
   - Motores de imagen inversa: **SerpApi Google Lens** (`SERPAPI_API_KEY`), **Yandex CBIR** (con expansión de la pestaña *Sites* y cooldown SmartCaptcha), **Bing Visual Search** (`BING_VISUAL_SEARCH_KEY`) y **TinEye** (`TINEYE_API_KEY`).
   - Descubrimiento contextual de imágenes web (cuando se indica `--vision-hint`): consulta **Tavily**, **Exa**, **Brave** y **DuckDuckGo**, extrayendo etiquetas `<img>`, metadatos OpenGraph/Twitter, CSS inline/embebido `background-image: url(...)` y contexto forense HTML (`alt`, `<figcaption>`, `published_at`).
3. **Verificación local anti-evasión multicapa:**
   - **`PDQ` exacto y Dihedral D4:** detecta reposts exactos, recortes, recompresiones, espejados horizontales y rotaciones.
   - **Aumento por espejo en ArcFace:** compara tanto la alineación original como la reflejada horizontalmente para que selfies invertidas también coincidan.
   - **Respaldo secuencial `CLIP` sin rostros:** si la sonda o el candidato no tienen rostro detectable (silueta, espalda, objeto o escena), evalúa similitud visual con `CLIP` local tras liberar el modelo facial.
4. **Integración con Findings Hub y Watchlist:** las URLs confirmadas, handles sociales extraídos y alertas de Watchlist se vuelcan directamente en la sesión y en el informe HTML offline.

### 13.4 Comparación Forense Directa 1:1

Compara dos fotografías cualesquiera (archivos locales o URLs públicas) cara a cara sin necesidad de ingestar un lote completo:

```bash
python main.py --vision-compare ./foto_a.jpg ./foto_b.jpg --vision-report comparacion.html
```

Genera:
- Comprobación exacta `SHA-256` y comparativa de metadatos EXIF.
- Distancia mínima de Hamming `PDQ` **Dihedral D4** en las 8 orientaciones de espejo y rotación (indicando qué transformación coincidió).
- Matriz por pares de similitud coseno **ArcFace** entre todos los rostros detectados en ambas imágenes (con aumento por espejo horizontal) más superposiciones de cuadros delimitadores (*bounding boxes*).
- Respaldo secuencial de similitud visual **CLIP** cuando alguna de las dos imágenes no tiene rostros detectables.

### 13.5 Co-Ocurrencia Sociométrica

Identifica qué otros clústeres faciales recurrentes aparecen **en el mismo evento lógico** junto a un clúster objetivo o una foto de referencia:

```bash
python main.py --vision-associates cluster:1 --vision-case acme --vision-report asociados.html
python main.py --vision-associates ./retrato.jpg
```

- **Agrupación por evento lógico:** colapsa fotogramas de un mismo vídeo y reposts duplicados para que un único clip no infle artificialmente el puntaje de un asociado.
- **Separación de collages:** detecta collages en cuadrícula multipanel y los clasifica aparte como `COLLAGE_COOCCURRENCE` en vez de co-presencia física.
- **Atenuación en multitudes:** reduce el peso de co-ocurrencia en escenas concurridas (6 o más rostros) para que transeúntes del fondo no superen a asociados cercanos.
- **Enriquecimiento del Grafo de Identidad:** las co-apariciones verificadas aportan aristas `visual_cooccurrence` (`w = 0.35`) a `IdentityGraph`.

### 13.6 Rastreador Visual Acotado por Dominio y RSS/Atom

Escanea activamente un único sitio web o un feed RSS/Atom (o un archivo con una lista de feeds) en **modo caza** (con `--vision-target`, registrando solo coincidencias) o en **modo indexación** (sin `--vision-target`, indexando localmente las imágenes con rostros):

```bash
# Buscar un clúster facial en un dominio de noticias u organización
python main.py --vision-crawl-domain https://example.org \
  --vision-target cluster:1 --vision-max-depth 2 --vision-max-pages 30

# Incluir subdominios u omitir explícitamente las reglas Disallow de robots.txt
python main.py --vision-crawl-domain https://example.org \
  --vision-target ./sonda.jpg --include-subdomains --ignore-robots

# Monitorear un feed RSS/Atom o un archivo con URLs de feeds separadas por línea
python main.py --vision-crawl-rss https://example.org/feed.xml --vision-target cluster:1
```

Salvaguardas y optimizaciones clave:
- **Respetuoso por defecto:** interpreta `robots.txt` (`Sitemap:`, `Disallow`, `Crawl-delay`) y aplica protección SSRF (`core/net_safety.py`).
- **Parser XML seguro frente a XXE:** elimina declaraciones `DOCTYPE`/`ENTITY` antes de analizar sitemaps y feeds RSS/Atom.
- **Caché `no-face` de 14 días:** las URLs de imágenes confirmadas con cero rostros se cachean durante 14 días (`checked_web_images`) para evitar redescargar banners, iconos o paisajes en rastreos repetidos; las URLs que *sí* contienen rostros reutilizan directamente sus embeddings guardados en `vision.db` frente a cualquier nuevo `--vision-target`.

### 13.7 Watchlist Biométrica Persistente y Curación de Clústeres

Fija sujetos prioritarios en una **Watchlist** independiente (`watchlist_targets` / `watchlist_hits`) que sobrevive a reconstrucciones completas de clústeres faciales (`reset_clusters()`), y cura los clústeres manualmente cuando lo necesites:

```bash
# Fijar un clúster, foto o carpeta a la Watchlist persistente
python main.py --vision-watch-add cluster:1 --vision-watch-label "Sujeto Alfa"

# Listar objetivos activos en la Watchlist y alertas pendientes o confirmadas
python main.py --vision-watch-list

# Revisar una alerta: confirmar o descartar (las descartadas suprimen avisos repetidos)
python main.py --vision-watch-review 4 confirm
python main.py --vision-watch-review 5 dismiss

# Eliminar un objetivo de la Watchlist
python main.py --vision-watch-remove 1

# Curar clústeres faciales manualmente
python main.py --vision-cluster-label 1 "Juana Pérez"
python main.py --vision-cluster-merge 1 7          # fusionar el clúster 7 en el clúster 1
python main.py --vision-cluster-exclude 42         # separar el rostro #42 + guardar CANNOT_LINK persistente
```

Cada imagen recién ingestada, lote de workers en segundo plano, búsqueda facial en la web y rastreo de dominio/RSS evalúa automáticamente los rostros detectados contra los objetivos activos de la Watchlist y muestra las alertas tanto en terminal como en los informes HTML offline.

### 13.8 Cuasi-Duplicados Perceptuales y Mantenimiento del Índice

#### Agrupación de cuasi-duplicados perceptuales y reposts espejados

```bash
# Agrupación no destructiva de cuasi-duplicados PDQ y espejos/rotaciones D4
python main.py --vision-dupes
python main.py --vision-dupes --pdq-threshold 90%
python main.py --vision-dupes --pdq-threshold 25b --no-dihedral
```

Usa **anti-encadenamiento por medoide** sobre `MIH256` para que cadenas transitivas de imágenes vagamente similares nunca colapsen en un solo megagrupo, nunca borra archivos del disco y acepta umbrales tanto en porcentaje de similitud (`90%`) como en bits de Hamming (`25b`).

#### Purga y fusión de bases de datos entre equipos

```bash
# Eliminar filas huérfanas en vision.db cuyos archivos ya no existen en disco (preserva la Watchlist)
python main.py --vision-prune

# Fusionar un vision.db externo de otro equipo o investigación (sin reinferencia)
python main.py --vision-merge /ruta/a/otro_vision.db
```

`--vision-merge` abre la base origen en modo solo lectura, copia directamente los embeddings precalculados de `PDQ`, `ArcFace` y `CLIP` (sin ejecutar modelos), enlaza los archivos multimedia mediante hardlinks dentro del mismo sistema de archivos (con copia atómica `0o600` como respaldo entre particiones) y reconstruye los índices `MIH256` automáticamente.

### 13.9 Informes HTML Offline y TUI Interactiva

Genera un **informe HTML autocontenido offline** (sin peticiones a CDNs externos, seguro para entregas en entornos aislados) con banners de alertas de Watchlist, tarjetas de clústeres faciales, recortes alineados, tablas EXIF/GPS, avistamientos web, asociados sociométricos o cuadros delimitadores de comparación 1:1:

```bash
python main.py --vision-report reporte_visual.html --vision-case acme
```

Todos los flujos anteriores están también disponibles de forma interactiva desde Menú principal → **Visual Intelligence** (`web-hunt`, `compare`, `associates`, `crawl`, `watchlist`, `dupes`, `maintain`, `ingest`, `text`, `face`, `image`, `clusters`, `process`, `report`, `status`, `pull`).

---

## 14. Gestión de Casos

### Guardar

Después de ejecutar una búsqueda, escribe `save` en el prompt de resultados:

```
> save
Introduce nombre del caso: jperez-investigacion-2025-03
✓ Caso 'jperez-investigacion-2025-03' guardado (47 resultados)
```

Si el nombre ya existe, se te pedirá confirmar la sobrescritura:

```
El caso 'jperez-investigacion-2025-03' ya existe. ¿Sobrescribir? [s/N]
```

Desde la línea de comandos, usa `--save-case NOMBRE`, que rechaza un nombre que ya existe.

Un caso guardado contiene los resultados, cada hallazgo de la sesión con su fuente, herramienta, fecha, hash del contenido y confianza, y el informe del planificador. También se guardan los hallazgos de recon, como subdominios e IPs, y los resultados del Grafo de Identidad. Los medios visuales indexados con `--vision-case NOMBRE` se registran en `outputs/vision/vision.db` y admiten cruce visual de duplicados y rostros entre casos (`--cross-cases`).

### Listar y revisar la evidencia

Lista todos los casos guardados desde la línea de comandos:

```bash
python main.py --list-cases
```

Escribe `evidence` en el prompt de resultados para ver lo que ha encontrado la sesión y de dónde salió cada valor. El comando `excel` incluye esos mismos datos en una hoja `Extracted`.

### Cargar

```bash
python main.py --load-case
python main.py --load-case jperez-investigacion-2025-03
```

O menú principal → **Cargar Caso Guardado**.

Verás todos los casos con marcas temporales:

```
╭──┬───────────────────────────────────┬─────────────────────╮
│ #│ Nombre                            │ Creado              │
├──┼───────────────────────────────────┼─────────────────────┤
│ 1│ jperez-investigacion-2025-03      │ 2025-03-14 18:42:01 │
│ 2│ acme-corp-recon                   │ 2025-03-10 09:15:22 │
│ 3│ campana-phishing-leak             │ 2025-02-28 23:11:09 │
╰──┴───────────────────────────────────┴─────────────────────╯
```

Selecciona por ID; los resultados y hallazgos se restauran, el Findings Hub se rellena y se abre el menú de análisis.

### Actualizar

Después de cargar un caso, ejecuta búsquedas adicionales. Los nuevos resultados se fusionan. Escribe `save` de nuevo para actualizar.

### Eliminar

```bash
python main.py --delete-case casoviejo
```

O vía TUI: Menú principal → **Eliminar Caso Guardado** (o **Cargar Caso Guardado** → elegir → eliminar).

---

## 15. Formatos de Exportación

### Excel (`.xlsx`)

```bash
python main.py -q "consulta" --excel resultados.xlsx
```

Características:
- Fila de cabecera con estilo (negrita, fondo coloreado)
- Colores de fila alternantes para legibilidad
- Hipervínculos clicables en la columna URL
- Ancho de columna auto-ajustado
- Se guarda en `outputs/reports/`

### CSV (`.csv`)

```bash
python main.py -q "consulta" --csv resultados.csv
```

Texto plano separado por comas. Se abre limpiamente en Excel, LibreOffice, pandas, R.

### JSON (`.json`)

```bash
python main.py -q "consulta" --json resultados.json
```

Array estructurado de objetos:

```json
[
  {"id": 1, "title": "…", "description": "…", "link": "https://…"},
  {"id": 2, ...}
]
```

### HTML (`.html`)

```bash
python main.py -q "consulta" --html reporte.html
```

Reporte estilizado autocontenido. Sin assets externos — compártelo por email.

### Varios a la vez

```bash
python main.py -q "consulta" --excel out.xlsx --json out.json --html out.html
```

### Búsquedas profundas

Con `--deep`, `-e`, `-t` o `-p`, las exportaciones incluyen además cada valor hallado, con su categoría, confianza, página de origen, herramienta y fecha. Excel y CSV añaden el SHA-256 del texto del que salió:

| Formato | Dónde van los valores extraídos |
|---|---|
| Excel | Hoja `Extracted` |
| HTML | Sección `Extracted data` |
| JSON | `{"results": [...], "extracted": [...]}` en lugar de la lista simple de resultados |
| CSV | Un segundo archivo, `<nombre>_extracted.csv` |

Estos archivos pueden contener datos personales y secretos filtrados en texto plano, así que guárdalos y compártelos con cuidado. Si la búsqueda falla, no se exporta nada.

---

## 16. Gestión de Caché

### Inspeccionar

```bash
python main.py --cache-stats
```

Muestra hits, misses, ratio de aciertos, conteos de filas por namespace y tamaño del archivo de BD.

### Limpiar

```bash
python main.py --cache-clear              # todo
python main.py --cache-clear search       # solo SERPs
python main.py --cache-clear http_text    # solo contenido de páginas
python main.py --cache-clear hibp_account # invalidar consultas de brechas
python main.py --cache-clear wayback      # raro — los archivos son inmutables
```

### Saltar

```bash
SCANNUS_CACHE_DISABLE=1 python main.py …
```

Cuando la variable de entorno está activa:
- Todos los `get()` devuelven `None` (cache miss)
- Todos los `set()` son no-op
- Las llamadas de red siempre se ejecutan

### Acceso programático

```python
from core.cache import get_cache, cached_call

cache = get_cache()
cache.set("custom", "key1", {"data": "…"}, ttl=3600)
value = cache.get("custom", "key1")

# Helper de alto nivel
result = cached_call(
    "namespace",
    ["clave", "partes"],
    lambda: funcion_costosa(),
    ttl=86400,
)
```

---

## 17. Recetas de Investigación

Flujos de trabajo de extremo a extremo combinando varias funciones de ScannUs.

### Receta 1: Investigando el email filtrado de un empleado

Objetivo: alguien te envió `objetivo@acme.com` como pista de phishing. Averiguar quién es, a qué tiene acceso y si sus credenciales se han filtrado.

```bash
# 1. ¿Ha estado el email en alguna brecha?
python main.py --hibp-account objetivo@acme.com

# 2. ¿Cuál es la postura de seguridad de la empresa?
python main.py --recon acme.com

# 3. ¿Hay otros emails con el mismo patrón?
python main.py -q '"objetivo" site:acme.com' --deep

# 4. Encontrar las cuentas sociales de la persona
python main.py --username-enum objetivo

# 5. Guardar todo
python main.py -i      # → save → "objetivo-acme-investigacion"
```

O deja que el planificador de IA lo orqueste:

```bash
python main.py -p "Investigar objetivo@acme.com — brechas, presencia social, postura de seguridad de la empresa, PII relacionada"
```

### Receta 2: Reconocimiento para una operación de seguridad

```bash
python main.py --recon objetivo.com --json recon.json
python main.py --hibp-domain objetivo.com
python main.py -q "site:objetivo.com filetype:pdf" --pages 3 --excel pdfs.xlsx
python main.py -q "site:objetivo.com inurl:admin OR inurl:login"
```

### Receta 3: Recuperación histórica de una página

Una página ha sido editada; encuentra qué se eliminó.

```bash
python main.py -i
# Menú principal → Búsqueda Directa → "site:objetivo.com/equipo"
# Elige resultado → Historial Wayback Machine → anota dos marcas temporales interesantes
# Usa el Planificador con objetivo:
#   "Hacer diff de la página del equipo entre 2018 y ahora y extraer cualquier PII de la versión más antigua"
```

El planificador invocará `wayback_diff` y `wayback_extract` en secuencia.

### Receta 4: Verificar una imagen sospechosa

Alguien te envió una foto de "[Persona X]". Verifica si es original o reutilizada en otros sitios, o compárala directamente con una foto de referencia conocida.

```bash
# Consulta inversa rápida sobre URL pública
python main.py -rev https://example.com/sospechosa.jpg

# Búsqueda facial en la web desde foto local con verificación ArcFace + PDQ Dihedral
python main.py --vision-web-search ./sospechosa.jpg --vision-hint "Persona X" --vision-report verificar.html

# Comparación forense directa 1:1 frente a un retrato de referencia conocido
python main.py --vision-compare ./sospechosa.jpg ./referencia_conocida.jpg --vision-report comparacion.html
```

La búsqueda inversa multi-motor muestra apariciones previas (con fechas cuando están disponibles), mientras que `--vision-web-search` y `--vision-compare` verifican la identidad localmente con `PDQ` Dihedral D4 de 256 bits y aumento por espejo en ArcFace.

### Receta 5: Auditoría de higiene de contraseñas

Para una lista de tus propias contraseñas antiguas (almacenadas offline), comprueba cada una contra HIBP sin enviarlas nunca a ningún sitio:

```bash
for pw in "p1" "p2" "p3"; do
  echo "$pw" | python main.py --hibp-password
done
```

Cada invocación hashea localmente y solo envía el prefijo de 5 caracteres.

### Receta 6: Traspaso de una investigación

Has hecho parte del trabajo. Ahora se lo pasas a un colega.

```bash
python main.py -i
# Ejecutar búsquedas, extraer URLs en profundidad, construir tablas de PII
# → save → "caso-2025-03-acme"

# Luego exportar todo para el colega:
python main.py -q "<consulta original>" --excel traspaso.xlsx --html traspaso.html --json traspaso.json
```

El colega luego puede hacer `--load-case` para retomar exactamente donde lo dejaste.

### Receta 7: Rastrear un cambio de usuario y su red de alias

Objetivo: un sujeto usaba `@antiguo_handle` en una plataforma; rastrear cuentas renombradas, identidades enlazadas y cruces entre casos.

```bash
python main.py --identity-graph antiguo_handle --max-pivots 2 --cross-cases --ai
```

Revisa la tabla de evidencias Noisy-OR en la terminal y abre el grafo HTML interactivo de Pyvis generado en `outputs/graphs/`.

### Receta 8: Localizar dónde aparecen las fotos de un sujeto y monitorear un sitio o feed RSS

```bash
# 1. Ingestar fotos de referencia en un caso y fijar el clúster principal a la Watchlist
python main.py --vision-ingest ./refs_sujeto --vision-case caso-alfa
python main.py --vision-clusters --vision-case caso-alfa
python main.py --vision-watch-add cluster:1 --vision-watch-label "Sujeto Alfa"

# 2. Buscar en motores de imagen inversa y buscadores web con verificación biométrica local
python main.py --vision-web-search cluster:1 --vision-hint "Sujeto Alfa" \
  --vision-case caso-alfa --vision-report caza_web.html

# 3. Escanear el sitio web o el feed RSS de una organización buscando apariciones coincidentes
python main.py --vision-crawl-domain https://example.org --vision-target cluster:1 --vision-max-depth 2
python main.py --vision-crawl-rss https://example.org/noticias.xml --vision-target cluster:1

# 4. Identificar asociados recurrentes y exportar un dossier HTML offline único
python main.py --vision-associates cluster:1 --vision-case caso-alfa --vision-report dossier.html
```

---

## 18. Solución de Problemas

### "Firefox no encontrado" / "falta geckodriver"

Selenium necesita Firefox + geckodriver en el `PATH`. En Linux:

```bash
sudo apt install firefox-esr
# geckodriver: descarga desde github.com/mozilla/geckodriver/releases
# colócalo en /usr/local/bin/
```

En Termux:

```bash
pkg install firefox geckodriver
```

ScannUs buscará geckodriver primero en `/data/data/com.termux/files/usr/bin/geckodriver`; si no, recurre a la búsqueda por PATH.

### "Chromium de Playwright no instalado"

```bash
playwright install chromium
```

Si no puedes instalar Playwright (p. ej., en Termux), ScannUs recurre automáticamente a Selenium con Firefox.

### "Falta GOOGLE_API_KEY_FOR_GEMINI"

Ejecuta el asistente:

```bash
python main.py -c
```

O edita `.env` directamente. Consigue una clave gratuita en https://aistudio.google.com.

### "Daemon de Ollama no accesible en http://localhost:11434"

Inicia el daemon:

```bash
ollama serve &
ollama pull llama3      # si todavía no lo tienes
```

O apunta a un Ollama remoto:

```bash
export OLLAMA_HOST=http://10.0.0.5:11434
python main.py -i
```

### "ANTHROPIC_API_KEY no definida"

```bash
python main.py -c
# (introduce tu clave en la sección de Anthropic)
```

O:

```bash
export ANTHROPIC_API_KEY=sk-ant-…
python main.py -i
```

### La caché devuelve datos obsoletos

```bash
python main.py --cache-clear <namespace>
```

O sáltatela por completo:

```bash
SCANNUS_CACHE_DISABLE=1 python main.py …
```

### "Módulo no encontrado: phonenumbers" / "Módulo no encontrado: pycryptodome"

```bash
pip install -e .
```

Si estás en Termux y un wheel no compila, prueba:

```bash
pip install --no-build-isolation phonenumbers
```

### Las pruebas de Selenium abren una ventana del navegador

Asegúrate de no estar definiendo `MOZ_HEADLESS=0`. Headless es el valor por defecto; si ha sido sobrescrito, desactívalo:

```bash
unset MOZ_HEADLESS
```

### "Falla la instalación de Maigret"

Maigret fija `aiohttp==3.8.x` que no tiene wheels para aarch64-android. **En Termux usa Sherlock en su lugar**:

```bash
python main.py --username-enum jperez88 --enum-backend sherlock
```

### Salida de log excesiva

ScannUs es deliberadamente verboso por transparencia. Para acallarlo:

```bash
python main.py … 2>/dev/null         # suprimir avisos
python main.py … 2>&1 | tail -n 20   # solo las últimas 20 líneas
```

### "Dependencias opcionales de Inteligencia Visual no instaladas"

Instala el extra `vision` y descarga los pesos ONNX verificados:

```bash
pip install -e ".[vision]"
python main.py --vision-pull-models
```

### Los fotogramas de vídeo se omiten en `--vision-ingest`

Instala `ffmpeg` en tu `PATH` (p. ej. `sudo apt install ffmpeg` o `brew install ffmpeg`). Las imágenes estáticas no requieren `ffmpeg`.

### "URL privada o loopback bloqueada" (protección SSRF)

Por defecto ScannUs bloquea peticiones HTTP salientes hacia direcciones privadas, loopback y link-local (`127.0.0.0/8`, `10.0.0.0/8`, `169.254.0.0/16`, etc.). Si estás inspeccionando intencionalmente un servidor local de laboratorio, pasa `--allow-private`.

---

## 19. Preguntas Frecuentes

**P: ¿Es legal usar ScannUs?**

R: ScannUs solo consulta datos públicamente accesibles: motores de búsqueda, Internet Archive, logs CT públicos, registros WHOIS públicos, etc. Si tu *uso* es legal depende de tu jurisdicción y el propósito. Pruebas de seguridad autorizadas, periodismo, OSINT lícito y auditorías de higiene de tus propias cuentas son usos típicos justos. Apuntar a individuos o sistemas sin autorización puede violar leyes de abuso informático, anti-stalking o protección de datos en tu país. **Tú eres responsable del cumplimiento.**

**P: ¿ScannUs guarda mis consultas o las envía a un servidor?**

R: No. ScannUs corre enteramente en tu máquina. El único tráfico saliente es:
- Tus consultas directas a los motores de búsqueda que has configurado
- Peticiones a la API de HIBP (para consultas de brechas)
- Peticiones a Wayback Machine
- Llamadas opcionales a proveedores de IA (Gemini/OpenAI/Claude) si usas funciones de IA
- Llamadas opcionales a Ollama (local, tu daemon)

Sin telemetría, sin analítica, sin "phone home".

**P: ¿Cuánto suman los costes de API?**

Estimaciones aproximadas para uso moderado (50 investigaciones/mes):

| Servicio | Coste |
|---|---|
| Gemini | Gratis (la capa gratuita tiene límites generosos) |
| OpenAI GPT-4o | ~$2-5/mes |
| Anthropic Claude | ~$2-5/mes |
| Ollama | $0 (local) |
| HIBP (de pago) | $3,50/mes a tanto alzado |
| Brave Search | $5 de crédito gratis al mes (unas 1.000 consultas), luego $5 por 1.000 |
| Tavily | 1.000 créditos gratis al mes; cada búsqueda de ScannUs gasta 1 |
| Exa | $10 de crédito gratis al mes; $0,007 por búsqueda de hasta 10 resultados y $0,001 por cada resultado adicional |
| Shodan | $59/mes por el plan básico |
| SerpApi (opcional) | Capa gratuita (100 búsquedas/mes) para Google Lens y búsqueda facial web |
| Inteligencia Visual (local) | $0 — rostros ONNX, PDQ, CLIP, comparación, sociometría, Watchlist y rastreos se ejecutan en local |

Puedes ejecutar ScannUs con **cero servicios de pago** quedándote con DuckDuckGo + endpoints gratuitos de HIBP + Inteligencia Visual local + Ollama para IA.

**P: ¿La caché hará que me pierda resultados nuevos?**

Los TTLs por defecto son conservadores:
- 24h para SERPs (los resultados no varían rápido)
- 6h para contenido de páginas
- 1h para DNS

Si sospechas datos obsoletos, `--cache-clear <namespace>` y vuelve a ejecutar. Las capturas de Wayback se cachean 30 días porque son inmutables por diseño.

**P: ¿Puedo ejecutar ScannUs en un contenedor Docker?**

Aún no hay un Dockerfile oficial, pero uno mínimo funciona:

```dockerfile
FROM python:3.12-slim
RUN apt-get update && apt-get install -y firefox-esr
RUN wget https://github.com/mozilla/geckodriver/releases/download/v0.34.0/geckodriver-v0.34.0-linux64.tar.gz \
    && tar -xzf geckodriver-v0.34.0-linux64.tar.gz \
    && mv geckodriver /usr/local/bin/
WORKDIR /app
COPY . .
RUN pip install .
RUN python -m spacy download en_core_web_lg
CMD ["python", "main.py", "-i"]
```

**P: ¿Cómo añado un nuevo motor de búsqueda?**

Implementa una clase en `search/engines/` que exponga:

```python
def search(query: str, pages: int, start_page: int, lang: str) -> list[dict]:
    # devolver [{"title": ..., "link": ..., "description": ...}, ...]
```

Regístralo en `cli/actions.py:get_search_engine()` y en `cli/menus.py:_ENGINE_CHOICES`.

**P: ¿Cómo añado un nuevo proveedor de IA?**

Implementa una clase con `generate(prompt)` + `stream(prompt, render)` en `core/providers.py` (re-exportado por `core/ai_agent.py`). Regístrala en `cli/menus.py:select_ia_agent()`. El proveedor debe:

1. Producir trozos de texto desde `stream()`
2. Devolver la cadena unida desde `generate()`

**P: ¿Cómo añado una nueva herramienta al Planificador de Consultas con IA?**

1. Implementa la función en el módulo apropiado (`analysis/`, `search/`, etc.)
2. Añade una entrada de catálogo en `core/planner.py:TOOL_CATALOG` con `desc` y `args`
3. Escribe una función `_dispatch_<nombre>(args, ia_agent)` que devuelva `{status, summary, data}`
4. Regístrala en `core/planner.py:TOOL_DISPATCH`

Eso es todo — el planificador la auto-descubrirá desde `TOOL_CATALOG`.

**P: ¿Puedo controlar ScannUs por script desde Python?**

Sí:

```python
from analysis.hibp import check_account
from analysis.domain_osint import domain_recon
from analysis.advanced_osint import wayback_fetch_snapshot

# Usa cualquier función de módulo directamente
result = check_account("objetivo@example.com")
recon  = domain_recon("example.com")
snap   = wayback_fetch_snapshot("https://example.com", "2020")
```

Todas las llamadas cacheadas funcionan transparentemente — no necesitas conectar la caché tú mismo.

---

## 20. Glosario

| Término | Definición |
|---|---|
| **ArcFace / SCRFD** | Detector facial ONNX (SCRFD) y extractor de embeddings faciales de 512 dimensiones (ArcFace) ejecutados en local para verificación y clustering biométrico |
| **CDX** | API de índice de capturas de Internet Archive |
| **CLIP** | Contrastive Language-Image Pretraining — modelo local de embeddings visión-texto usado para búsqueda de imágenes en lenguaje natural y respaldo visual sin rostros |
| **CT log** | Certificate Transparency log — registro público y append-only de certs TLS emitidos. crt.sh es un frontend. |
| **Deep search** | Modo `--deep` de ScannUs: buscar, luego rastrear cada URL de resultado y extraer PII |
| **Dihedral D4** | Las 8 orientaciones de simetría plana de una imagen (rotaciones y reflejos horizontales/verticales), usadas por `PDQ` para detectar reposts espejados o rotados |
| **DKIM** | DomainKeys Identified Mail — autenticación de email vía claves públicas publicadas en DNS |
| **Dork** | Una consulta de búsqueda que usa operadores avanzados (`site:`, `filetype:`, etc.) para encontrar contenido no obvio |
| **EIP-55** | Esquema de checksum mixed-case para direcciones Ethereum |
| **HIBP** | Have I Been Pwned — base de datos de inteligencia de brechas de Troy Hunt |
| **k-anonimato** | Consulta que preserva la privacidad: enviar un prefijo de hash, comparar el sufijo localmente. Usado por Pwned Passwords. |
| **MIH256** | Multi-Index Hashing sobre hashes `PDQ` binarios de 256 bits (16 cubetas de 16 bits) para búsqueda exacta rápida de cuasi-duplicados |
| **Noisy-OR** | Fórmula de agregación probabilística `1 - prod(1 - w_i)` usada por `IdentityGraph` para combinar señales independientes de correlación de forma transparente |
| **OSINT** | Open-Source Intelligence: recolección de información de fuentes públicas |
| **PDQ** | Hash perceptual de imágenes de 256 bits de Meta, robusto frente a redimensionado, recompresión y ediciones menores |
| **PEM** | Privacy-Enhanced Mail — formato de texto para claves criptográficas (bloques `-----BEGIN…-----`) |
| **PII** | Personally Identifiable Information (información personalmente identificable) |
| **Plan** | Investigación paso a paso ejecutada por el Planificador de Consultas con IA |
| **PWA / SPA** | Single-Page Application — sitio renderizado por JS que el HTTP estático no puede ver |
| **ReAct** | Reasoning + Acting: un patrón de agente LLM que intercala planificación, acción y observación |
| **SAN** | Subject Alternative Name — nombres de host adicionales cubiertos por un cert TLS |
| **SPF / DMARC** | Autenticación de email vía registros DNS TXT |
| **SSRF** | Server-Side Request Forgery — mitigado bloqueando destinos salientes privados/loopback/link-local salvo que se pase `--allow-private` |
| **TUI** | Text User Interface (la interfaz interactiva de menús) |
| **WAL** | Write-Ahead Log — modo journal de SQLite que permite lecturas concurrentes |
| **Wayback** | El servicio de capturas de Internet Archive |

---

<div align="center">

**Feliz investigación.**

Para reportes de bugs y solicitudes de funciones, mira el [repositorio de GitHub](https://github.com/kahz12/scannus/issues).

</div>
