"""Catálogo de estados y categorías de FocusTrack Pro (RF-01).

Este módulo es la única fuente de verdad sobre qué estados existen, a qué
categoría pertenecen y con qué color se dibujan. Tanto la UI como la base de
datos y la analítica lo importan, de modo que añadir un estado nuevo solo
requiere tocar este archivo.
"""

from __future__ import annotations

from dataclasses import dataclass

# --- Categorías -----------------------------------------------------------
NET_WORK = "NET_WORK"  # Cuenta para la meta diaria
HEALTH = "HEALTH"
DUTIES = "DUTIES"  # Escuela y hogar: obligaciones que no cuentan como horas netas
BREAK = "BREAK"
REST = "REST"

CATEGORY_LABELS: dict[str, str] = {
    NET_WORK: "Trabajo Neto",
    HEALTH: "Bienestar y Salud",
    DUTIES: "Escuela y Hogar",
    BREAK: "Pausas",
    REST: "Inactividad / Descanso",
}

DEFAULT_GOAL_SECONDS: int = 18_000  # 5.0 horas


@dataclass(frozen=True)
class State:
    """Definición inmutable de un estado seleccionable.

    Attributes:
        code: Identificador persistido en la base de datos (p. ej. ``THESIS``).
        label: Texto corto que se muestra en el botón.
        description: Descripción larga del estado.
        category: Una de las constantes de categoría de este módulo.
        color: Color hexadecimal usado en la UI y en el timeline.
    """

    code: str
    label: str
    description: str
    category: str
    color: str

    @property
    def is_net_work(self) -> bool:
        """Indica si el estado suma a la meta diaria de horas netas."""
        return self.category == NET_WORK


STATES: tuple[State, ...] = (
    State("STUDY_DEV", "Estudio / Dev", "Aprendizaje / Código / Proyectos", NET_WORK, "#2ECC71"),
    State("THESIS", "Tesis", "Tesis de Física", NET_WORK, "#3498DB"),
    State("EXERCISE", "Ejercicio", "Ejercicio / Caminata / Pesas", HEALTH, "#E67E22"),
    State("SCHOOL", "Escuela", "Escuela / Asesoría / Clases", DUTIES, "#EC407A"),
    State("HOUSEHOLD", "Hogar", "Tareas domésticas / Mandados", DUTIES, "#A1887F"),
    State("BIO_BREAK", "Pausa", "Baño / Agua / Café", BREAK, "#95A5A6"),
    State("MEAL", "Comida", "Comida / Desayuno / Cena", BREAK, "#F1C40F"),
    State("IDLE_LEISURE", "Ocio", "Ocio / Tiempo Muerto", REST, "#E74C3C"),
    State("SLEEP", "Dormir", "Dormir", REST, "#8E44AD"),
)

STATE_BY_CODE: dict[str, State] = {s.code: s for s in STATES}
NET_WORK_CODES: frozenset[str] = frozenset(s.code for s in STATES if s.is_net_work)

OFFLINE_COLOR: str = "#4A4A4A"


def get_state(code: str) -> State:
    """Devuelve el :class:`State` asociado a ``code``.

    Args:
        code: Código del estado.

    Returns:
        La definición del estado.

    Raises:
        KeyError: Si el código no existe en el catálogo.
    """
    return STATE_BY_CODE[code]
