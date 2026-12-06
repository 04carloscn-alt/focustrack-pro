# FocusTrack Pro

Registrador de estados de escritorio, inspirado en los paneles de agente de un *call center*. Un widget pequeño y siempre visible te deja cambiar de estado con un clic (Estudio, Tesis, Comida, Ocio…). Cuenta tus horas netas contra una meta diaria (5 h por defecto) y guarda cada transición en SQLite para que puedas analizarla después.

- **9 estados** en cinco categorías: Trabajo neto (Estudio / Dev, Tesis), Bienestar (Ejercicio), Escuela y Hogar (asesorías y clases; tareas domésticas y mandados), Pausas (Pausa, Comida) y Descanso (Ocio, Dormir). Solo Estudio / Dev y Tesis cuentan para la meta de horas netas.
- **Widget always-on-top** con modo compacto/expandido, cronómetro de sesión, acumulado neto y barra de progreso.
- **Persistencia inmediata** en SQLite (WAL) y **recuperación ante cierres inesperados**: al reabrir te pregunta si el tiempo perdido fue *Dormir*, *Ocio*, si seguiste en el mismo estado o si lo dejas sin registrar.
- **Correcciones manuales**: "olvidé cambiar a Comida hace 20 min", insertar bloques pasados, editar y borrar. Los solapamientos se recortan solos.
- **Dashboard** con línea de tiempo de 24 h, vista de 7 días, horas netas frente a la meta y KPIs (eficiencia, Deep Work).
- **Exportación CSV** lista para Pandas, Power BI o Tableau.
- **Roadmap de objetivos** en Markdown: checklist semanal con metas, ritmo y tiempo invertido por tarea.
- **Monitor de ventana activa** (opcional, Fase 2) que clasifica la ventana en primer plano como productiva o de distracción.

<p align="center">
  <img src="docs/widget_expanded.png" alt="Widget en modo expandido con la botonera de estados" height="440">
  &nbsp;&nbsp;
  <img src="docs/widget_compact.png" alt="Widget en modo compacto: estado actual, cronómetro y progreso de la meta" width="270">
</p>

![Dashboard: línea de tiempo del día, vista de 7 días y horas netas por día frente a la meta](docs/dashboard.png)

<sub>Capturas generadas con datos de ejemplo.</sub>

## Roadmap de objetivos

FocusTrack Pro mide **cuánto** tiempo inviertes. El roadmap añade **en qué**: un checklist de objetivos por semana, conectado al registro de tiempo.

![Roadmap: semanas con fechas, meta, ritmo y checklist con cronómetro por tarea](docs/roadmap.png)

- **Tu roadmap es un archivo Markdown** (`roadmap.md`). Lo puedes editar en cualquier editor y GitHub lo muestra como checklist. La primera vez que pulsas **Roadmap**, la app copia la plantilla [`roadmap.example.md`](roadmap.example.md); edítala con tus propios objetivos. `roadmap.md` está en `.gitignore`, así que tu plan personal no se publica.
- **Marcar una casilla** en la app reescribe solo ese `[ ]` → `[x]` en el archivo. Si editas el archivo por fuera, la ventana se recarga sola.
- **▶ en una tarea la vincula a su estado** y arranca el cronómetro. Desde ese momento, cada vez que eliges ese estado en el widget (por ejemplo *Estudio / Dev*), el tiempo cuenta para esa tarea. El botón del estado muestra 🎯 y el widget indica la tarea en curso. El vínculo se desactiva solo al marcar la tarea como completada; también puedes quitarlo antes con **■**. Si escribes una nota manual antes de cambiar de estado, esa nota tiene prioridad para ese bloque.
- **El estado depende de la etiqueta** de la tarea: `#tesis` → *Tesis*, `#escuela` → *Escuela*, `#hogar` → *Hogar*, `#ejercicio` → *Ejercicio*. Sin etiqueta, *Estudio / Dev*. La ventana muestra las horas invertidas por tarea y por semana.
- **Metas por semana**: `Meta: 5 h/día` en una semana fija la meta diaria del widget para esos días. Un periodo marcado como `Descanso` tiene meta 0: el widget muestra "descanso" en vez de una barra sin completar.
- **Ritmo**: la semana actual indica si vas *al día* o *atrasado*, comparando las tareas hechas con los días transcurridos.
- **En el widget**: debajo de la barra de progreso aparece la semana actual y la siguiente tarea pendiente. Un clic abre el roadmap.

Formato mínimo:

```markdown
# Mi roadmap

## Fase 1: Fundamentos

### Semana 1: SQL
> Fechas: 2027-01-04 → 2027-01-10 · Meta: 4 h/día

- [ ] JOINs y GROUP BY
- [ ] Capítulo 2 #tesis

### Vacaciones
> Fechas: 2027-01-11 → 2027-01-17 · Descanso
```

Para usar otra ruta, define `FOCUSTRACK_ROADMAP=/ruta/a/mi_roadmap.md`.

## Instalación

**La forma rápida:** ejecuta **`FocusTrack.bat`** (Windows) o **`./focustrack.sh`** (Linux/macOS). La primera vez crean el entorno virtual e instalan las dependencias; después solo abren el widget, sin consola.

> ⚠️ No abras `main.py` con doble clic ni con el Python del sistema: las dependencias viven en `.venv`. Si lo haces, la app muestra un aviso con estas mismas instrucciones.

Si prefieres hacerlo a mano:

```bash
git clone <tu-repo> focustrack-pro && cd focustrack-pro
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / Ubuntu
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

En Ubuntu, Tkinter viene en un paquete aparte: `sudo apt install python3-tk`. Para el monitor de ventanas hace falta además `sudo apt install xdotool`, y solo funciona en sesiones X11.

## Uso

| Acción | Cómo |
|---|---|
| Cambiar de estado | Clic en el botón del estado. El anterior se cierra solo. |
| Modo compacto / expandido | Botón ▴ / ▾ de la cabecera. |
| Añadir una nota al bloque | Escríbela en "Nota para el próximo bloque" antes de cambiar de estado. |
| Olvidé cambiar hace X min | **Corregir…**: elige el estado y escribe `20` (minutos) o `14:35`. |
| Insertar, editar o borrar bloques | **Registros**: navega por días con ◀ ▶. |
| Cambiar la meta diaria | **Meta…**: aplica desde hoy en adelante y los días pasados conservan la suya. |
| Ver timeline y KPIs | **Dashboard**. |
| Exportar | **Exportar CSV** (widget o dashboard). |
| Pausar el registro | **Detener**: cierra el estado sin abrir otro. |

### Línea de comandos

```bash
python analytics.py                                  # KPIs en consola + dashboard interactivo
python analytics.py --date 2026-03-10 --png dia.png  # guarda el dashboard
python analytics.py --csv export.csv                 # exporta todos los bloques
```

### Análisis en Pandas

```python
import pandas as pd
df = pd.read_csv("export.csv", parse_dates=["start_time", "end_time"])
df.groupby(["date", "state_code"])["duration_hours"].sum().unstack(fill_value=0)
```

`date` y `duration_*` se refieren al bloque completo según su hora de inicio. Un bloque de *Dormir* que cruza la medianoche aparece entero en el día en que empezó. Los KPIs de la app, en cambio, sí lo recortan a 00:00–24:00.

## Arquitectura

```
main.py              UI (CustomTkinter): widget, diálogos, registros y dashboard embebido
states.py            Catálogo de estados, categorías y colores (fuente única de verdad)
database.py          SQLite: CRUD, no-superposición, recuperación ante fallos y KPIs
analytics.py         Gráficas Matplotlib, exportación CSV y CLI
activity_monitor.py  Hilo daemon opcional de ventana activa (Fase 2)
roadmap.py           Parser/escritor del roadmap en Markdown y sincronización de metas
roadmap_ui.py        Ventana del checklist del roadmap
roadmap.example.md   Plantilla editable del roadmap
tests/               Pruebas unitarias de la capa de datos
```

### Modelo de datos

`state_logs` y `daily_goals` siguen el esquema de la especificación. Además hay dos tablas auxiliares:

- `app_meta`: guarda el latido (*heartbeat*) cada 30 s, la hora del último apagado ordenado y la preferencia del monitor. Gracias al latido, tras un apagado brusco se pierden como mucho 30 s.
- `window_activity`: segundos acumulados por día, clasificación y palabra clave del monitor.

La base de datos `timetracker.db` se crea junto al código. Para usar otra ruta, define `FOCUSTRACK_DB=/ruta/a/otra.db`.

### Reglas de negocio

- **Un solo bloque activo** (`end_time IS NULL`) en todo momento.
- **Sin solapamientos**: insertar o editar un bloque recorta, divide o elimina lo que haya debajo. Si insertas un bloque pasado en medio del estado activo, este se divide y sigue en curso después.
- **Horas netas** = `STUDY_DEV` + `THESIS`, recortadas al día. Los bloques que cruzan la medianoche se reparten entre ambos días.
- **Eficiencia** = horas netas / horas despierto × 100. "Despierto" es todo el tiempo registrado menos `SLEEP`.
- **Bloque de Deep Work**: secuencia continua de estados netos (Estudio y Tesis pueden alternarse) que se corta al cambiar a cualquier otro estado o tras un hueco sin registrar de más de 60 s.
- **Monitor de ventanas**: solo mira la ventana en primer plano. YouTube sonando de fondo mientras trabajas en VS Code cuenta como productivo.

### Rendimiento

El reloj de la UI se actualiza una vez por segundo y solo redibuja las etiquetas cuyo texto cambió. El acumulado neto se calcula en memoria y solo se resincroniza con la base de datos al cambiar de estado, cada 5 minutos o al pasar la medianoche. Matplotlib se importa únicamente al abrir el dashboard, para que el widget arranque ligero.

## Pruebas

```bash
python -m unittest discover tests
```
