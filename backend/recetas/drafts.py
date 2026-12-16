"""
Borradores de importación: si el celular corta la conexión, la receta que ya se pagó no se pierde.
Repetir el mismo pedido devuelve el borrador guardado o espera al que está en curso, sin otra
llamada a Gemini ni otro descuento del cupo.
"""
import hashlib
import time
from datetime import timedelta

from django.utils import timezone

from .models import ImportDraft

DRAFT_TTL = timedelta(hours=1)
# Un import sin terminar después de esto se da por muerto (p. ej. se reinició el contenedor).
RUNNING_TTL = timedelta(minutes=3)
MAX_WAIT_SECONDS = 90
POLL_SECONDS = 1


def draft_key(kind, chunks):
    digest = hashlib.sha256(kind.encode() + b'\0')
    for chunk in chunks:
        digest.update(chunk)
    return digest.hexdigest()


def claim_draft(user, key):
    """
    Devuelve (draft, True) si a este pedido le toca importar; (draft, False) si la receta ya está
    lista, y (None, False) si otro pedido igual sigue trabajando después de MAX_WAIT_SECONDS.
    """
    for attempt in range(MAX_WAIT_SECONDS // POLL_SECONDS + 1):
        if attempt:
            time.sleep(POLL_SECONDS)
        now = timezone.now()
        ImportDraft.objects.filter(user=user, created_at__lt=now - DRAFT_TTL).delete()
        ImportDraft.objects.filter(user=user, recipe__isnull=True, created_at__lt=now - RUNNING_TTL).delete()
        draft, created = ImportDraft.objects.get_or_create(user=user, key=key)
        if created or draft.recipe is not None:
            return draft, created
    return None, False
