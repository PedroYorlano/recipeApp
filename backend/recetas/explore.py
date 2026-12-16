"""
Explorar: qué hace falta para publicar, en qué orden sale el feed y cómo se guarda una receta ajena.

El feed se ordena en Python (no en SQL): con pocas recetas publicadas es simple, anda igual en
SQLite y Postgres, y deja repartir autores en todo el feed. Todo se calcula "al corte" (cutoff):
lo que la persona ve o guarda mientras scrollea cuenta recién en la próxima sesión, así las
páginas siguientes no se corren.
"""
import logging
import os

from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, IntegerField, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce

from .models import ExploreSeen, Favorite, Ingredient, Recipe, Step

logger = logging.getLogger(__name__)

PAGE_SIZE = 10
MAX_CANDIDATES = 500  # las publicadas más nuevas que entran al ranking
MAX_PAGES = MAX_CANDIDATES // PAGE_SIZE


def publish_missing(recipe):
    """Lo que le falta a la receta para salir en Explorar (vacío = se puede publicar)."""
    missing = []
    if not recipe.image:
        missing.append('image')
    if not (recipe.description or '').strip():
        missing.append('description')
    if not recipe.ingredients.exists():
        missing.append('ingredients')
    if not recipe.steps.exists():
        missing.append('steps')
    return missing


def _count(qs):
    """Cantidad de filas de `qs` (ya agrupado con .values(<fk a la receta>)) como subconsulta."""
    return Coalesce(Subquery(qs.annotate(n=Count('pk')).values('n')[:1], output_field=IntegerField()), Value(0))


def with_social(qs, user):
    """Anota favoritos, guardados y la copia propia, para que el serializer no consulte por receta."""
    authenticated = user is not None and user.is_authenticated
    qs = qs.annotate(
        favorite_count_annotated=_count(Favorite.objects.filter(recipe=OuterRef('pk')).values('recipe')),
        saved_count_annotated=_count(Recipe.objects.filter(saved_from=OuterRef('pk')).values('saved_from')),
    )
    if authenticated:
        qs = qs.annotate(
            is_favorite_annotated=Exists(Favorite.objects.filter(user=user, recipe=OuterRef('pk'))),
            saved_uuid_annotated=Subquery(Recipe.objects.filter(user=user, saved_from=OuterRef('pk')).values('uuid')[:1]),
        )
    return qs


def score(saved, hours):
    """Guardados con decaimiento por antigüedad: lo nuevo tiene chance y lo bueno dura un poco más."""
    return (saved + 1) / (max(hours, 0) + 2) ** 1.5


def spread_authors(items):
    """Reordena lo mínimo para que no salgan dos seguidas del mismo autor (cuando se puede)."""
    result, pending = [], list(items)
    while pending:
        last = result[-1]['user_id'] if result else None
        index = next((i for i, item in enumerate(pending) if item['user_id'] != last), 0)
        result.append(pending.pop(index))
    return result


def ranked_ids(user, cutoff):
    """Ids del feed en orden: primero las no vistas, cada grupo por puntaje y con autores repartidos."""
    before = {'created_at__lt': cutoff}
    candidates = (
        Recipe.objects
        .filter(is_public=True, published_at__isnull=False, published_at__lte=cutoff)
        .exclude(image='').exclude(image__isnull=True)
        .exclude(user=user)
        .exclude(Exists(Recipe.objects.filter(user=user, saved_from=OuterRef('pk'), **before)))
        .annotate(
            saved=_count(Recipe.objects.filter(saved_from=OuterRef('pk'), **before).values('saved_from')),
            seen=Exists(ExploreSeen.objects.filter(user=user, recipe=OuterRef('pk'), seen_at__lt=cutoff)),
        )
        .order_by('-published_at')
        .values('id', 'user_id', 'published_at', 'saved', 'seen')[:MAX_CANDIDATES]
    )
    groups = {False: [], True: []}
    for item in candidates:
        hours = (cutoff - item['published_at']).total_seconds() / 3600
        item['score'] = score(item['saved'], hours)
        groups[item['seen']].append(item)
    ordered = []
    for seen in (False, True):
        group = sorted(groups[seen], key=lambda item: (-item['score'], -item['id']))
        ordered += spread_authors(group)
    return [item['id'] for item in ordered]


def _copy_image(original):
    """Bytes de la foto original, para guardarla como archivo propio (borrar una no rompe la otra)."""
    if not original.image:
        return None
    try:
        with original.image.open('rb') as f:
            return f.read()
    except Exception:
        logger.exception('No se pudo copiar la imagen de la receta %s', original.pk)
        return None


def save_copy(original, user):
    """Copia la receta al recetario de `user`. Devuelve (copia, creada). Si ya la tenía, devuelve esa."""
    existing = Recipe.objects.filter(user=user, saved_from=original).first()
    if existing:
        return existing, False

    copy = Recipe(
        user=user, saved_from=original, title=original.title, description=original.description,
        servings=original.servings, prep_time=original.prep_time, original_url=original.original_url,
    )
    data = _copy_image(original)
    if data:
        copy.image.save(os.path.basename(original.image.name), ContentFile(data), save=False)
    try:
        with transaction.atomic():
            copy.save()
            Ingredient.objects.bulk_create(
                Ingredient(recipe=copy, name=i.name, quantity=i.quantity, unit=i.unit, order=i.order)
                for i in original.ingredients.all()
            )
            Step.objects.bulk_create(
                Step(recipe=copy, order=s.order, instruction=s.instruction) for s in original.steps.all()
            )
    except IntegrityError:
        # Dos "Guardar" a la vez: ganó el otro. La foto que subimos queda sin receta: la borramos.
        if copy.image:
            copy.image.storage.delete(copy.image.name)
        return Recipe.objects.get(user=user, saved_from=original), False
    return copy, True
