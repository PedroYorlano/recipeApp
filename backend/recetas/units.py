"""
Unidades de medida: cómo se escribe cada una y a cuál equivale. Lo usan la lista de compras
(para sumar "1 cdita" + "1 cucharadita") y los serializers (para guardar todo con la unidad preferida).
"""
import unicodedata
from decimal import Decimal


def normalize_name(name: str) -> str:
    """'  Limón  Tahití ' → 'limon tahiti': la clave del caché no depende de tildes, mayúsculas ni espacios."""
    text = unicodedata.normalize('NFKD', name.lower())
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(text.split())[:100]


# Unidad escrita → (unidad canónica, cuántas canónicas vale una). Sirve para sumar en la lista
# de compras "1 cdita" + "1 cucharadita", o "500 g" + "1 kg". Las claves van como las deja
# _unit_key (sin tildes, puntos ni mayúsculas). Lo que no está acá se suma solo con la misma unidad.
UNIT_ALIASES: dict[str, tuple[str, Decimal]] = {}


def _alias(canonical: str, factor: str | int, *names: str) -> None:
    for name in names:
        UNIT_ALIASES[name] = (canonical, Decimal(factor))


_alias('g', 1, 'g', 'gr', 'grs', 'gramo', 'gramos')
_alias('g', 1000, 'kg', 'kgs', 'kilo', 'kilos', 'kilogramo', 'kilogramos')
_alias('ml', 1, 'ml', 'cc', 'mililitro', 'mililitros')
_alias('ml', 10, 'cl')
_alias('ml', 1000, 'l', 'lt', 'lts', 'litro', 'litros')
_alias('taza', 1, 'taza', 'tazas', 'tz', 'tza', 'cup', 'cups')
_alias('cda', 1, 'cda', 'cdas', 'cucharada', 'cucharadas', 'cucharada sopera', 'cucharadas soperas', 'cs', 'c/s', 'tbsp')
_alias('cdita', 1, 'cdita', 'cditas', 'cdta', 'cdtas', 'cucharadita', 'cucharaditas', 'cucharadita de te',
       'cucharaditas de te', 'c/c', 'tsp')
_alias('unidad', 1, 'unidad', 'unidades', 'u', 'un')
_alias('diente', 1, 'diente', 'dientes')
_alias('pizca', 1, 'pizca', 'pizcas')
_alias('lata', 1, 'lata', 'latas')
_alias('paquete', 1, 'paquete', 'paquetes', 'paq')


def _unit_key(unit: str) -> str:
    return ' '.join(normalize_name(unit).replace('.', ' ').split())


def canonical_unit(unit: str) -> tuple[str, Decimal]:
    """'Cucharaditas' → ('cdita', 1); 'kg' → ('g', 1000); 'lata grande' → ('lata grande', 1)."""
    key = _unit_key(unit)
    return UNIT_ALIASES.get(key, (key, Decimal(1)))


def preferred_unit(unit: str | None) -> str:
    """
    La forma preferida de una unidad, sin cambiar la cantidad: 'Cucharadas' → 'cda', 'gr' → 'g'.
    Lo que no tiene un equivalente exacto queda como vino: 'kg', 'chorro', 'lata grande'.
    """
    text = ' '.join((unit or '').split())
    canonical, factor = UNIT_ALIASES.get(_unit_key(text), (None, None))
    return canonical if factor == 1 else text
