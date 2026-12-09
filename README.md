# Job Hunter AI

Agente autónomo de búsqueda y postulación laboral. Busca ofertas en LinkedIn, Indeed y Computrabajo, analiza compatibilidad con tu CV usando Qwen3.5 4B, genera CVs personalizados y envía postulaciones en segundo plano.

---

## Estructura del proyecto

```
apply-bot/
├── agent/                  # Agente principal (NUEVO)
│   ├── core/
│   │   ├── config.py       # Configuración centralizada (desde .env)
│   │   ├── models.py       # Modelos de dominio
│   │   └── orchestrator.py # Pipeline principal: buscar → analizar → aplicar
│   ├── ai/
│   │   └── qwen_client.py  # Cliente LM Studio / Qwen3.5 4B
│   ├── cv/
│   │   ├── extractor.py    # Extrae texto de DOCX y PDF (incluyendo tablas)
│   │   └── generator.py    # Genera CV personalizado conservando formato
│   ├── scrapers/
│   │   ├── base.py         # Interfaz base (Playwright, headless)
│   │   ├── linkedin.py     # LinkedIn Easy Apply
│   │   ├── indeed.py       # Indeed
│   │   └── computrabajo.py # Computrabajo
│   ├── storage/
│   │   └── database.py     # SQLite: ofertas, postulaciones, reportes
│   └── cli/
│       └── main.py         # CLI: run / status / history / check / config
├── backend/                # API FastAPI (original, conservada)
├── frontend/               # Dashboard Vue 3 (original, conservado)
├── workers/                # Workers originales (conservados)
├── integrations/           # Stubs originales (conservados)
├── tests/                  # Tests del agente
├── data/                   # Generado en ejecución
│   ├── cv_output/          # CVs generados por postulación
│   ├── job_hunter.db       # Base de datos SQLite
│   └── logs/
├── .env                    # Tu configuración (crear desde .env.example)
├── .env.example            # Plantilla de configuración
├── run.sh                  # Lanzador CLI
└── apply.py, appGui.py ... # Código original preservado
```

---

## Inicio rápido

### 1. Configuración

```bash
cp .env.example .env
# Editar .env con tus credenciales y posiciones a buscar
```

Campos importantes en `.env`:

```env
LINKEDIN_EMAIL=tu@email.com
LINKEDIN_PASSWORD=tu_password

SEARCH_POSITIONS=Software Engineer,Backend Developer,.NET Developer
SEARCH_LOCATION=Colombia

MIN_MATCH_SCORE=60       # Porcentaje mínimo de compatibilidad para postular
DRY_RUN=true             # Modo seguro: hace todo EXCEPTO enviar postulaciones
HEADLESS=true            # Navegadores invisibles (no interrumpen tu trabajo)

# Preferencias para preguntas de modalidad/ubicación en Easy Apply (JSON)
APPLICATION_PREFERENCES_JSON={"city":"TU_CIUDAD","work_mode":"remote","relocation":"no"}
```

Reemplaza los valores de ejemplo por tus preferencias reales. LinkedIn Easy Apply usa Qwen para responder campos de texto y elegir entre opciones, basándose en el CV y estas preferencias. Si una pregunta de ubicación o modalidad no está configurada, Qwen elegirá una respuesta plausible; los datos factuales que no aparezcan en el CV se dejan vacíos en lugar de inventarlos.

### 2. CV maestro

Coloca tu CV en cualquiera de estas ubicaciones (se detecta automáticamente):

- `cv/cv.docx`  ← **recomendado**
- `cv/resume.docx`
- `~/Downloads/` (archivos con "cv", "resume" o "curriculum")
- El CV `AndresGonzalez_cv.docx` en Downloads ya fue detectado ✓

### 3. Verificar entorno

```bash
./run.sh check
```

Verifica: LM Studio / Qwen3.5, CV, base de datos, credenciales.

### 4. Prueba segura (DRY_RUN=true)

```bash
./run.sh run
```

Con `DRY_RUN=true` el agente busca, analiza y genera CVs **pero no envía postulaciones**. Ideal para verificar que todo funciona.

### 5. Producción (DRY_RUN=false)

Una vez verificado, cambiar en `.env`:

```env
DRY_RUN=false
```

Y ejecutar:

```bash
./run.sh run
```

---

## Comandos disponibles

| Comando                  | Descripción                                          |
|--------------------------|------------------------------------------------------|
| `./run.sh run`           | Iniciar ciclo completo de búsqueda y postulación     |
| `./run.sh check`         | Verificar entorno (AI, CV, DB, credenciales)         |
| `./run.sh status`        | Estado del ciclo actual                              |
| `./run.sh history`       | Historial de ejecuciones anteriores                  |
| `./run.sh applications`  | Historial de postulaciones                           |
| `./run.sh cancel`        | Cancelar ciclo en curso                              |
| `./run.sh config`        | Mostrar configuración activa (sin secrets)           |

---

## Ejecución en segundo plano

El agente usa **Playwright headless** — no toma control del escritorio, no mueve el mouse ni el teclado, no abre ventanas visibles. Puedes seguir trabajando normalmente.

Para ejecutar completamente en segundo plano:

```bash
nohup ./run.sh run > data/logs/run.log 2>&1 &
echo "PID: $!"
```

---

## Qwen3.5 4B (LM Studio)

El agente se conecta a LM Studio en `http://127.0.0.1:1234/v1`.

- Qwen3.5 4B es un modelo **thinking** — cada request tarda ~20-60s
- El cliente maneja automáticamente las etiquetas `<think>…</think>`
- Si el modelo no está disponible, el agente continúa con análisis básico (score por defecto 70%)

---

## Seguridad

- Las credenciales **nunca** se hardcodean — solo en `.env` (excluido de git)
- El agente **nunca** intenta saltarse CAPTCHA, MFA ni verificaciones de identidad
- Si aparece un bloqueo, la postulación se marca como `captcha_required` y continúa con las demás
- `DRY_RUN=true` para probar sin enviar nada real

---

## Tests

```bash
# Tests unitarios (sin servicios externos)
.venv/bin/python -m pytest tests/ -m "not integration" -v

# Tests de integración (requieren LM Studio corriendo)
.venv/bin/python -m pytest tests/ -m integration -v

# Tests del backend FastAPI
cd backend && ../.venv/bin/python -m pytest tests/ -v
```

**Resultados verificados:**
- 26/26 tests unitarios ✓
- 2/2 tests de integración con Qwen3.5 4B ✓
- 7/7 tests del backend FastAPI ✓

---

## Backend API (opcional)

La API FastAPI original sigue funcionando:

```bash
cd backend
../..venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
# Docs en http://127.0.0.1:8001/docs
```

O con Docker:

```bash
docker compose up --build
```

---

## Limitaciones conocidas

| Funcionalidad                    | Estado                                              |
|----------------------------------|-----------------------------------------------------|
| LinkedIn Easy Apply              | ✓ Implementado (requiere credenciales + login)      |
| Indeed apply                     | ✓ Implementado (selectores pueden cambiar)          |
| Computrabajo apply               | ✓ Implementado (requiere login para postular)       |
| CV DOCX (tabla/layout complejo)  | ✓ Extracción funciona                               |
| CV PDF                           | ✓ Extracción con pypdf                              |
| Qwen3.5 4B análisis              | ✓ Verificado (LM Studio 127.0.0.1:1234)             |
| Deduplicación persistente        | ✓ SQLite                                            |
| Ejecución en segundo plano       | ✓ Playwright headless                               |
| **Prueba real de postulación**   | ⚠️ No verificada (requiere credenciales reales)     |
| Scraping LinkedIn sin login      | ⚠️ LinkedIn limita mucho el acceso anónimo          |
| CAPTCHA bypass                   | ✗ No implementado (por diseño)                      |
