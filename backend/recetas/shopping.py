"""
Lista de compras: junta los ingredientes del plan semanal y de las recetas sumadas, y los ubica en su góndola.

La góndola de cada ingrediente sale, en este orden, de:
1. Lo que eligió el usuario al mover un ítem (UserIngredientAisle).
   También se llena con las góndolas que trae una receta importada con IA, sin pisar lo que eligió.
2. El caché global (IngredientAisle), que se llena con lo que Gemini clasifica acá. Cada
   ingrediente se le pregunta a la IA una sola vez para todos.
3. Una llamada en lote a Gemini con lo que falta. Si falla o no hay cupo: "Otros".
"""
import logging
import re
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

from django.conf import settings
from django.db import transaction
from django.db.models import Q

from .models import (
    AISLES, OTHER_AISLE, GlobalUsage, IngredientAisle, MealPlan, ShoppingListItem, ShoppingListRecipe,
    UserIngredientAisle, UserUsage,
)
from .serializers import split_quantity_unit
from .units import _unit_key, canonical_unit, normalize_name
from .utils import classify_ingredients

logger = logging.getLogger(__name__)

# Tope por llamada: una semana con muchas recetas puede tener ~150 ingredientes distintos.
MAX_NAMES_PER_CALL = 200


def remember_aisles(pairs) -> None:
    """Guarda en el caché global pares (nombre, góndola). Lo que ya estaba no se pisa."""
    rows = {}
    for name, aisle in pairs:
        key = normalize_name(name or '')
        if key and aisle in AISLES:
            rows.setdefault(key, aisle)
    if rows:
        IngredientAisle.objects.bulk_create(
            [IngredientAisle(name=k, aisle=a) for k, a in rows.items()], ignore_conflicts=True,
        )


def learn_from_recipe(user, recipe: dict) -> None:
    """
    Las importaciones con IA traen la góndola de cada ingrediente (`aisle`): va al caché de ese
    usuario y se saca de la receta, que el frontend no la necesita. Nunca rompe la importación.

    No va al caché global: la receta sale de una página o un video ajeno, y un texto armado a
    propósito podría hacer que la IA ubique mal un ingrediente para todos los usuarios.
    """
    ingredients = [i for i in recipe.get('ingredients') or [] if isinstance(i, dict)]
    rows = {}
    for ingredient in ingredients:
        key = normalize_name(str(ingredient.get('name') or ''))
        aisle = ingredient.pop('aisle', None)
        if key and aisle in AISLES:
            rows.setdefault(key, aisle)
    if not rows:
        return
    try:
        # ignore_conflicts: lo que el usuario ya eligió a mano no se pisa.
        UserIngredientAisle.objects.bulk_create(
            [UserIngredientAisle(user=user, name=k, aisle=a) for k, a in rows.items()], ignore_conflicts=True,
        )
    except Exception:
        logger.exception('No se pudieron guardar las góndolas de una receta importada')


def remember_user_choice(user, name: str, aisle: str) -> None:
    key = normalize_name(name)
    if key:
        UserIngredientAisle.objects.update_or_create(user=user, name=key, defaults={'aisle': aisle})


def _ask_ai(user, names: list[str]) -> dict[str, str]:
    """Clasifica con Gemini (una llamada). Devuelve {clave normalizada: góndola} y lo guarda en el caché."""
    # Dos frenos, porque los nombres los escribe el usuario y cada uno nuevo es una llamada:
    # un tope por persona y una parte del cupo global que queda para importar recetas e Ideas.
    usage = GlobalUsage.get_today()
    if not usage.can_request(settings.PIZCA_MAX_GEMINI_REQUESTS_PER_DAY - settings.PIZCA_GEMINI_REQUESTS_RESERVED):
        logger.warning('Sin cupo diario de Gemini: %s ingredientes quedan en "%s"', len(names), OTHER_AISLE)
        return {}
    # Se cuenta antes y aunque falle: un pedido que hace fallar a Gemini no puede salir gratis.
    # (El cupo global lo descuenta generate_json por cada llamada.)
    user_usage, _ = UserUsage.objects.get_or_create(user=user)
    if not user_usage.try_reserve_classification(settings.PIZCA_MAX_AISLE_CALLS_PER_USER_PER_DAY):
        logger.warning('%s llegó al tope diario de clasificaciones de góndola', user.username)
        return {}
    names = names[:MAX_NAMES_PER_CALL]
    try:
        answer = classify_ingredients(names, AISLES)
    except Exception:
        logger.exception('Gemini no pudo clasificar los ingredientes')
        return {}
    # Solo lo que se preguntó: el caché es de todos, y un nombre con instrucciones adentro
    # podría hacer que la IA devuelva góndolas para ingredientes que nadie pidió.
    asked = {normalize_name(n) for n in names}
    result = {}
    for name, aisle in answer.items():
        key = normalize_name(name) if isinstance(name, str) else ''
        if key in asked and aisle in AISLES:
            result[key] = aisle
    remember_aisles(result.items())
    return result


def resolve_aisles(user, names, use_ai: bool = True) -> dict[str, str]:
    """Devuelve {nombre original: góndola} para cada nombre."""
    keys = {name: normalize_name(name) for name in names}
    wanted = set(keys.values())
    found = dict(IngredientAisle.objects.filter(name__in=wanted).values_list('name', 'aisle'))
    # Lo que eligió el usuario le gana al caché.
    found.update(UserIngredientAisle.objects.filter(user=user, name__in=wanted).values_list('name', 'aisle'))

    missing = sorted(wanted - found.keys())
    if missing and use_ai:
        # A la IA va el nombre como lo escribió la persona (con tildes, que ayudan a entenderlo).
        originals = {}
        for name, key in keys.items():
            if key in missing:
                originals.setdefault(key, name.strip())
        found.update(_ask_ai(user, list(originals.values())))

    return {name: found.get(key, OTHER_AISLE) for name, key in keys.items()}


# Igual que frontend/src/utils/units.ts: las medidas métricas van en decimal, el resto en fracción.
METRIC_UNITS = {
    'g', 'gr', 'grs', 'gramo', 'gramos', 'mg', 'kg', 'kgs', 'kilo', 'kilos', 'ml', 'cc', 'cl', 'l', 'lt', 'lts',
    'litro', 'litros',
}
FRACTIONS = [
    (Fraction(0), ''), (Fraction(1, 8), '1/8'), (Fraction(1, 4), '1/4'), (Fraction(1, 3), '1/3'),
    (Fraction(1, 2), '1/2'), (Fraction(2, 3), '2/3'), (Fraction(3, 4), '3/4'), (Fraction(1), ''),
]
FRACTION_TOLERANCE = Fraction(1, 25)


def _decimal_text(quantity: Decimal) -> str:
    return f'{quantity.normalize():f}'.replace('.', ',')


def _fraction_text(quantity: Decimal) -> str:
    """Decimal('0.25') → '1/4'; Decimal('1.50') → '1 1/2'; Decimal('0.33') → '1/3'."""
    value = Fraction(quantity)
    whole = int(value)
    rest = value - whole
    target, label = min(FRACTIONS, key=lambda f: abs(rest - f[0]))
    if abs(rest - target) >= FRACTION_TOLERANCE:
        return _decimal_text(quantity)
    whole += 1 if target == 1 else 0
    if not label:
        return str(whole) if whole else _decimal_text(quantity)
    return f'{whole} {label}' if whole else label


def format_quantity(quantity: Decimal | None, unit: str) -> str:
    """Decimal('200.00'), 'g' → '200 g'; Decimal('0.50'), 'taza' → '1/2 taza'."""
    if quantity is None:
        return unit
    is_metric = normalize_name(unit or '').replace('.', '') in METRIC_UNITS
    text = _decimal_text(quantity) if is_metric else _fraction_text(quantity)
    return f'{text} {unit}'.strip()


def _display(quantity: Decimal, canonical: str) -> tuple[Decimal, str]:
    """1500 g → 1,5 kg y 2000 ml → 2 l, para que la lista no muestre números enormes."""
    if canonical in ('g', 'ml') and quantity >= 1000:
        return quantity / 1000, 'kg' if canonical == 'g' else 'l'
    return quantity, canonical


def consolidate(ingredients) -> list[dict]:
    """
    Suma las cantidades de un mismo ingrediente cuando las unidades son equivalentes
    ("cdita" y "cucharadita", "g" y "kg"). Si no lo son, se queda con la primera (no se puede
    sumar "1 taza" con "200 g"). Si todas venían en la misma unidad, se muestra tal cual.
    """
    consolidated: dict[str, dict] = {}
    for ingredient in ingredients:
        key = normalize_name(ingredient.name)
        qty, unit = split_quantity_unit(ingredient.quantity, (ingredient.unit or '').strip())
        canonical, factor = canonical_unit(unit)
        current = consolidated.get(key)
        if current is None:
            consolidated[key] = {
                'name': ingredient.name.strip(), 'unit': unit, 'canonical': canonical,
                'base': None if qty is None else qty * factor, 'mixed': False,
            }
        elif qty is not None and current['canonical'] == canonical:
            current['base'] = (current['base'] or 0) + qty * factor
            current['mixed'] |= _unit_key(current['unit']) != _unit_key(unit)
    items = []
    for item in consolidated.values():
        base, unit = item['base'], item['unit']
        if base is None:
            quantity = None
        elif item['mixed']:
            quantity, unit = _display(base, item['canonical'])
        else:
            quantity = base / canonical_unit(unit)[1]
        items.append({'name': item['name'], 'quantity': quantity, 'unit': unit})
    return items


_MIXED = re.compile(r'^(?:(\d+)\s+)?(\d+)\s*/\s*(\d+)\s*(.*)$')
_DECIMAL = re.compile(r'^(\d+(?:[.,]\d+)?)\s*(.*)$')


def parse_quantity(text: str | None) -> tuple[Decimal | None, str]:
    """Al revés que format_quantity: '1 1/2 taza' → (1.5, 'taza'); 'a gusto' → (None, 'a gusto')."""
    text = (text or '').strip()
    if match := _MIXED.match(text):
        whole, num, den, unit = match.groups()
        if int(den) == 0:
            return None, text
        return (int(whole or 0) + Decimal(num) / Decimal(den)).quantize(Decimal('0.0001')), unit.strip()
    if match := _DECIMAL.match(text):
        number, unit = match.groups()
        # '1.000 g' puede ser mil o uno: mejor no sumarlo que sumarlo mal.
        if re.fullmatch(r'\d+\.\d{3}', number):
            return None, text
        return Decimal(number.replace(',', '.')), unit.strip()
    return None, text


def _quantity_text(quantity: Decimal | None, unit: str) -> str:
    return format_quantity(quantity, unit)[:ShoppingListItem._meta.get_field('quantity').max_length]


def scaled_ingredients(recipe, servings: int) -> list[SimpleNamespace]:
    """Los ingredientes de la receta para `servings` porciones."""
    result = []
    for ingredient in recipe.ingredients.all():
        quantity, unit = split_quantity_unit(ingredient.quantity, (ingredient.unit or '').strip())
        if quantity is not None:
            quantity = (quantity * servings / (recipe.servings or 1)).quantize(Decimal('0.01'))
        result.append(SimpleNamespace(name=ingredient.name, quantity=quantity, unit=unit))
    return result


def _merge(rows: list[ShoppingListItem], items: list[dict], new_row) -> list[ShoppingListItem]:
    """
    Suma `items` (de consolidate) a los renglones de la lista y devuelve los que cambiaron o son nuevos.

    No suma a un renglón tachado (eso ya se compró: hace falta más) ni a uno escrito a mano
    (sobrevive a regenerar, y la cantidad de la receta quedaría contada dos veces).
    """
    touched = []
    for item in items:
        key = normalize_name(item['name'])
        same = [r for r in rows if not r.is_manual and normalize_name(r.ingredient_name) == key]
        quantity, unit = item['quantity'], item['unit']
        if quantity is None:
            # "Sal a gusto" no se acumula: con que esté una vez alcanza.
            target = None if same else new_row(item['name'], _quantity_text(None, unit))
        else:
            target = None
            canonical, factor = canonical_unit(unit)
            for row in same:
                if row.is_checked:
                    continue
                if not row.quantity:
                    row.quantity = _quantity_text(quantity, unit)
                    target = row
                    break
                current, current_unit = parse_quantity(row.quantity)
                current_canonical, current_factor = canonical_unit(current_unit)
                if current is None or current_canonical != canonical:
                    continue
                total = current * current_factor + quantity * factor
                if _unit_key(current_unit) == _unit_key(unit):
                    total, shown = total / factor, current_unit
                else:
                    total, shown = _display(total, canonical)
                row.quantity = _quantity_text(total.quantize(Decimal('0.01')), shown)
                target = row
                break
            if target is None:
                target = new_row(item['name'], _quantity_text(quantity, unit))
        if target is None:
            continue
        if target not in touched:
            touched.append(target)
        if target not in rows:
            rows.append(target)
    return touched


def _row_factory(user, week_start, aisles):
    return lambda name, quantity: ShoppingListItem(
        user=user, week_start=week_start, ingredient_name=name, quantity=quantity, category=aisles[name],
    )


def add_recipes(user, week_start, entries) -> None:
    """Suma recetas, como pares (receta, porciones), a la lista de esa semana sin tocar lo que ya tiene."""
    batches = [consolidate(scaled_ingredients(recipe, servings)) for recipe, servings in entries]
    # Antes de la transacción: puede llamar a Gemini con lo que no está en el caché.
    aisles = resolve_aisles(user, [item['name'] for batch in batches for item in batch])
    with transaction.atomic():
        for recipe, servings in entries:
            added, created = ShoppingListRecipe.objects.select_for_update().get_or_create(
                user=user, week_start=week_start, recipe=recipe, defaults={'servings': servings},
            )
            if not created:
                added.servings += servings
                added.save(update_fields=['servings'])
        rows = list(ShoppingListItem.objects.select_for_update().filter(user=user, week_start=week_start))
        touched = []
        for batch in batches:
            touched += [r for r in _merge(rows, batch, _row_factory(user, week_start, aisles)) if r not in touched]
        ShoppingListItem.objects.bulk_create(r for r in touched if r.pk is None)
        ShoppingListItem.objects.bulk_update([r for r in touched if r.pk is not None], ['quantity'])


def rebuild_list(user, week_start, keep_checked: bool = False) -> None:
    """
    Arma la lista de nuevo con el plan de la semana y las recetas sumadas. Se va lo armado antes
    y lo tachado; lo agregado a mano y sin tachar queda. Con keep_checked, lo tachado también queda.
    """
    plans = (
        MealPlan.objects
        .filter(user=user, date__range=(week_start, week_start + timedelta(days=6)), recipe__isnull=False)
        .select_related('recipe')
        .prefetch_related('recipe__ingredients')
    )
    added = (
        ShoppingListRecipe.objects.filter(user=user, week_start=week_start)
        .select_related('recipe').prefetch_related('recipe__ingredients')
    )
    # Una receta planeada dos veces suma sus ingredientes dos veces.
    batches = [consolidate(ing for plan in plans for ing in plan.recipe.ingredients.all())]
    batches += [consolidate(scaled_ingredients(a.recipe, a.servings)) for a in added]
    # Antes de la transacción: puede llamar a Gemini con lo que no está en el caché.
    aisles = resolve_aisles(user, [item['name'] for batch in batches for item in batch])

    rows: list[ShoppingListItem] = []
    for batch in batches:
        _merge(rows, batch, _row_factory(user, week_start, aisles))

    with transaction.atomic():
        week_items = ShoppingListItem.objects.filter(user=user, week_start=week_start)
        bought, pending = set(), set()
        for item in week_items.select_for_update():
            if item.is_checked:
                bought.add(normalize_name(item.ingredient_name))
            elif not item.is_manual:
                pending.add(normalize_name(item.ingredient_name))
        # Si además de lo tachado hay un renglón sin tachar, todavía falta comprar: no se saca.
        bought -= pending
        if keep_checked:
            week_items.filter(is_manual=False, is_checked=False).delete()
        else:
            week_items.filter(Q(is_manual=False) | Q(is_checked=True)).delete()
        ShoppingListItem.objects.bulk_create(r for r in rows if normalize_name(r.ingredient_name) not in bought)
