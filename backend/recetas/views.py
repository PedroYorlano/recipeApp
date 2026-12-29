import logging
import os
import re
import secrets
import shutil
import tempfile
from datetime import date, timedelta
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, IntegerField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.http import Http404
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.dateparse import parse_datetime
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes, throttle_classes
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.generics import RetrieveAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle, ScopedRateThrottle, UserRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .drafts import claim_draft, draft_key
from .explore import MAX_PAGES, PAGE_SIZE, publish_missing, ranked_ids, save_copy, with_social
from .models import (
    OTP_TTL, Category, ExploreSeen, Favorite, GlobalUsage, ImportDraft, Ingredient, MealPlan, PasswordResetOTP,
    PendingRegistration, Recipe, SentEmail, ShoppingListItem, ShoppingListRecipe, UserUsage,
)
from .net import FetchError, fetch_public
from .oauth import revoke_oauth_tokens
from .serializers import (
    AddShoppingRecipesSerializer, CategorySerializer, MealPlanSerializer, RecipeSerializer, ShoppingListItemSerializer,
    ShoppingListRecipeSerializer,
)
from .shopping import add_recipes, learn_from_recipe, rebuild_list, remember_user_choice, resolve_aisles
from .utils import (
    AIInputError, AIQuotaError, AIUnavailableError, build_recipes_summary, call_ideas, convert_audio_to_mp3,
    download_audio_from_url, extract_recipe_from_audio, extract_recipe_from_text, list_collection,
)

logger = logging.getLogger(__name__)

MAX_AUDIO_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_WEB_PAGE_BYTES = 5 * 1024 * 1024
MAX_IMPORT_TEXT_CHARS = 50_000
MAX_IDEAS_MESSAGE_CHARS = 2000

# Dominios de video aceptados (incluye subdominios: www., m., vm., ...).
ALLOWED_VIDEO_DOMAINS = ('youtube.com', 'youtu.be', 'tiktok.com', 'instagram.com', 'facebook.com', 'fb.watch')


class ImportRateThrottle(UserRateThrottle):
    """Limita las importaciones con IA a 5 por minuto por usuario."""
    scope = 'import'


class IdeasRateThrottle(UserRateThrottle):
    """Limita el chat de Ideas a 10 por minuto por usuario."""
    scope = 'ideas'


def error(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({'error': message}, status=code)


# ---------------------------------------------------------------------------
# Límites de uso de la IA
# ---------------------------------------------------------------------------

SYSTEM_LIMIT_MESSAGE = "Se alcanzó el límite diario de importaciones del sistema. ¡Intentá mañana!"
SATURATED_MESSAGE = 'La IA está saturada, probá en unos minutos.'


def reserve_usage(user):
    """
    Reserva una importación del cupo diario del usuario ANTES de llamar a Gemini: un intento
    que falla después de llamar a la IA igual se pagó, así que cuenta. Se devuelve con
    refund_import() solo si Gemini no llegó a cobrar (el video no bajó, Google saturado, sin cupo).
    El cupo global lo descuenta generate_json por cada llamada real.
    Devuelve (usage, None) o (None, mensaje de error).
    """
    max_per_user = settings.PIZCA_MAX_IMPORTS_PER_USER_PER_DAY
    usage, _ = UserUsage.objects.get_or_create(user=user)
    if not GlobalUsage.get_today().can_request(settings.PIZCA_MAX_GEMINI_REQUESTS_PER_DAY):
        return None, SYSTEM_LIMIT_MESSAGE
    if not usage.try_reserve_import(max_per_user):
        return None, f"Alcanzaste tu límite de {max_per_user} importaciones por día. ¡Mañana podés seguir!"
    return usage, None


def _ai_import(request, extract, failure_message, failure_status=status.HTTP_500_INTERNAL_SERVER_ERROR):
    """
    Lo común a todas las importaciones: límites, errores y registro de uso.
    `extract()` devuelve el dict de la receta o None; puede tirar AIInputError/FetchError
    con un mensaje para el usuario, o AIUnavailableError si Gemini está saturado (503).
    Devuelve (receta, None) o (None, Response de error).
    """
    usage, limit_msg = reserve_usage(request.user)
    if limit_msg:
        return None, Response({'error': limit_msg, 'limit': 'daily'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    try:
        recipe = extract()
    except (AIInputError, FetchError) as e:
        # Fallan antes de llegar a Gemini (el video no baja, el audio no se lee, la página no responde).
        usage.refund_import()
        return None, error(str(e))
    except AIQuotaError:
        usage.refund_import()
        return None, Response({'error': SYSTEM_LIMIT_MESSAGE, 'limit': 'daily'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    except AIUnavailableError:
        usage.refund_import()
        logger.warning('Importación fallida: Gemini saturado', exc_info=True)
        return None, error(SATURATED_MESSAGE, status.HTTP_503_SERVICE_UNAVAILABLE)
    except Exception:
        logger.exception('Falló una importación con IA')
        return None, error('Algo falló al armar la receta. Probá de nuevo en un rato.', status.HTTP_500_INTERNAL_SERVER_ERROR)
    if not recipe:
        # La IA ya se llamó (y se pagó): el intento cuenta igual.
        return None, error(failure_message, failure_status)
    learn_from_recipe(request.user, recipe)
    return recipe, None


def run_ai_import(request, key, extract, failure_message, failure_status=status.HTTP_500_INTERNAL_SERVER_ERROR):
    """
    Importación que devuelve un borrador para que el usuario lo revise antes de guardar.
    `key` (draft_key) identifica lo importado: repetir el pedido recupera el borrador sin pagar otra vez.
    """
    draft, is_owner = claim_draft(request.user, key)
    if draft is None:
        return error('Seguimos armando la receta. Probá de nuevo en un minuto.', status.HTTP_503_SERVICE_UNAVAILABLE)
    if not is_owner:
        return Response({'message': 'Receta importada', 'recipe': draft.recipe}, status=status.HTTP_201_CREATED)

    recipe = None
    try:
        recipe, failure = _ai_import(request, extract, failure_message, failure_status)
        if failure:
            return failure
        ImportDraft.objects.filter(pk=draft.pk).update(recipe=recipe)
    finally:
        if not recipe:
            # Falló: el próximo intento arranca de cero.
            ImportDraft.objects.filter(pk=draft.pk).delete()
    return Response({'message': 'Receta importada', 'recipe': recipe}, status=status.HTTP_201_CREATED)


MAX_URL_CHARS = Recipe._meta.get_field('original_url').max_length
URL_TOO_LONG = 'El link es demasiado largo.'  # se avisa antes de gastar la importación: no se podría guardar


def is_allowed_video_url(url):
    host = (urlparse(url).hostname or '').lower()
    return any(host == d or host.endswith('.' + d) for d in ALLOWED_VIDEO_DOMAINS)


VIDEO_FAILURE = 'No pudimos sacar una receta de este video.'


def extract_from_video(url):
    workdir, audio_path, description, thumbnail = download_audio_from_url(url)
    try:
        if not audio_path:
            raise AIInputError(
                'No pudimos bajar el video. Revisá que sea público y que no dure más de 20 minutos.'
            )
        return extract_recipe_from_audio(audio_path, description, thumbnail)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Recetas
# ---------------------------------------------------------------------------

class RecipeViewSet(viewsets.ModelViewSet):
    serializer_class = RecipeSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ['categories']
    search_fields = ['title', 'description', 'ingredients__name']

    def get_queryset(self):
        qs = (
            with_social(Recipe.objects.filter(user=self.request.user), self.request.user)
            .select_related('user')
            # Sin esto, cada receta de la página hace sus propias consultas de ingredientes, pasos y categorías.
            .prefetch_related('ingredients', 'steps', 'categories')
            .order_by('-created_at')
        )
        if self.request.query_params.get('favorites') == 'true':
            qs = qs.filter(is_favorite_annotated=True)
        return qs

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

    @transaction.atomic
    def perform_destroy(self, instance):
        # Sin esto quedan slots del planner "ocupados" por una receta que ya no existe.
        MealPlan.objects.filter(user=self.request.user, recipe=instance).delete()
        instance.delete()

    @action(detail=True, methods=['post'])
    def favorite(self, request, pk=None):
        """Toggle favorito: si ya existe lo elimina, si no existe lo crea."""
        recipe = self.get_object()
        deleted, _ = Favorite.objects.filter(user=request.user, recipe=recipe).delete()
        if deleted:
            return Response({'is_favorite': False, 'message': 'Eliminado de favoritos'})
        Favorite.objects.get_or_create(user=request.user, recipe=recipe)
        return Response({'is_favorite': True, 'message': '¡Agregado a favoritos!'})

    @action(detail=True, methods=['post', 'delete'])
    def publish(self, request, pk=None):
        """POST publica la receta en Explorar (si tiene lo necesario); DELETE la saca (el link sigue andando)."""
        recipe = self.get_object()
        if request.method == 'DELETE':
            if recipe.published_at:
                recipe.published_at = None
                recipe.save(update_fields=['published_at'])
            return Response(self.get_serializer(recipe).data)
        if recipe.saved_from_id:
            return error('Es una copia de la receta de otra persona: solo quien la creó puede publicarla.')
        missing = publish_missing(recipe)
        if missing:
            return Response(
                {'detail': 'Para publicarla le falta completar algunas cosas.', 'missing': missing},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not recipe.published_at:
            # Publicada implica que se pueda abrir por link: el feed abre /receta/<uuid>.
            recipe.published_at = timezone.now()
            recipe.is_public = True
            recipe.save(update_fields=['published_at', 'is_public'])
        return Response(self.get_serializer(recipe).data)


class SharedRecipeView(RetrieveAPIView):
    """Receta por uuid: las públicas para cualquiera y, con sesión, también las propias."""
    serializer_class = RecipeSerializer
    permission_classes = [AllowAny]
    lookup_field = 'uuid'

    def get_queryset(self):
        visible = Q(is_public=True)
        if self.request.user.is_authenticated:
            visible |= Q(user=self.request.user)
        return (
            with_social(Recipe.objects.filter(visible), self.request.user)
            .select_related('user').prefetch_related('ingredients', 'steps', 'categories')
        )

    def get_object(self):
        try:
            return super().get_object()
        except Http404:
            raise NotFound('Esta receta no existe o ya no está compartida.')


class SaveSharedRecipeView(APIView):
    """"Guardar en mi recetario": copia una receta ajena que se ve por link o en Explorar."""
    permission_classes = [IsAuthenticated]

    def post(self, request, uuid):
        original = Recipe.objects.filter(uuid=uuid, is_public=True).first()
        if not original:
            raise NotFound('Esta receta no existe o ya no está compartida.')
        if original.user_id == request.user.id:
            return error('Esta receta ya está en tu recetario.')
        copy, created = save_copy(original, request.user)
        copy = with_social(Recipe.objects.filter(pk=copy.pk), request.user).select_related('user').get()
        data = RecipeSerializer(copy, context={'request': request}).data
        return Response(data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class ExploreView(APIView):
    """
    Feed de Explorar. La primera página fija el corte (`cutoff`) y las siguientes lo repiten,
    así el orden no se mueve mientras se scrollea: GET /api/explorar/?cutoff=<iso>&page=<n>.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        now = timezone.now()
        cutoff = parse_datetime(request.query_params.get('cutoff') or '')
        if cutoff is None or timezone.is_naive(cutoff) or cutoff > now:
            cutoff = now
        try:
            page = min(max(int(request.query_params.get('page', 0)), 0), MAX_PAGES)
        except ValueError:
            page = 0

        ids = ranked_ids(request.user, cutoff)
        page_ids = ids[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        recipes = {
            r.pk: r for r in with_social(Recipe.objects.filter(pk__in=page_ids), request.user)
            .select_related('user').prefetch_related('ingredients', 'steps', 'categories')
        }
        # Una receta que se despublicó entre las dos consultas simplemente no sale.
        ordered = [recipes[pk] for pk in page_ids if pk in recipes]
        has_next = len(ids) > (page + 1) * PAGE_SIZE
        return Response({
            'cutoff': cutoff.isoformat(),
            'page': page,
            'next_page': page + 1 if has_next else None,
            'results': RecipeSerializer(ordered, many=True, context={'request': request}).data,
        })


class ExploreSeenView(APIView):
    """Marca recetas de Explorar como vistas (la app las manda en lote): {"recipes": [ids]}."""
    permission_classes = [IsAuthenticated]
    MAX_IDS = 50

    def post(self, request):
        raw = request.data.get('recipes')
        if not isinstance(raw, list) or len(raw) > self.MAX_IDS:
            return error(f'Mandá una lista de hasta {self.MAX_IDS} recetas.')
        ids = {x for x in raw if isinstance(x, int) and not isinstance(x, bool)}
        valid = Recipe.objects.filter(pk__in=ids, published_at__isnull=False).values_list('pk', flat=True)
        ExploreSeen.objects.bulk_create(
            [ExploreSeen(user=request.user, recipe_id=pk) for pk in valid], ignore_conflicts=True,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class CategoryViewSet(viewsets.ModelViewSet):
    serializer_class = CategorySerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None
    http_method_names = ['get', 'post', 'head', 'options']

    def get_queryset(self):
        return Category.objects.filter(Q(user__isnull=True) | Q(user=self.request.user))

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


# ---------------------------------------------------------------------------
# Registro y recuperación de contraseña (códigos por mail)
# ---------------------------------------------------------------------------

def generate_otp():
    return f'{secrets.randbelow(1_000_000):06d}'


EMAIL_LIMIT_MESSAGE = 'Ya pediste un código hace poco. Esperá un minuto y, si no te llega, probá más tarde.'
EMAIL_FAILED_MESSAGE = 'No pudimos mandarte el mail. Probá de nuevo en un rato.'
IGNORE_REGISTER = 'Si no quisiste crear una cuenta, ignorá este mail.'


def reserve_email(request, email):
    """Reserva un envío para esa casilla, o None si se pasó de los topes (SentEmail)."""
    return SentEmail.try_reserve(email, (BaseThrottle().get_ident(request) or '')[:64])


def send_code(reservation, code, subject, title, intro, ignore):
    """
    Manda el código a la casilla reservada, con la plantilla de la marca y una versión en texto.
    Si falla, devuelve False y libera la reserva para poder reintentar.
    """
    minutes = int(OTP_TTL.total_seconds() // 60)
    text = f'{intro}\n\nTu código es: {code}\n\nVence en {minutes} minutos.\n\n{ignore} No le pases este código a nadie.'
    html = render_to_string('email/codigo.html', {
        'title': title, 'intro': intro, 'code': code, 'ignore': ignore, 'minutes': minutes,
        'web_url': settings.PIZCA_WEB_URL.rstrip('/'),
    })
    try:
        send_mail(subject=subject, message=text, html_message=html, from_email=settings.DEFAULT_FROM_EMAIL,
                  recipient_list=[reservation.email], fail_silently=False)
        return True
    except Exception:
        logger.exception('No se pudo mandar el mail "%s"', subject)
        reservation.delete()
        return False


def check_otp(record, code):
    """Devuelve el mensaje de error, o None si el código es válido. Cada fallo cuenta como intento."""
    if record.is_locked():
        return 'Pasaste el límite de intentos. Pedí un código nuevo.'
    if record.is_expired():
        return 'El código venció. Pedí uno nuevo.'
    if not constant_time_compare(record.otp_code, code):
        record.register_failed_attempt()
        return 'El código es incorrecto.'
    return None


def password_error(password, user):
    """Las reglas de AUTH_PASSWORD_VALIDATORS (largo, contraseñas comunes, parecido al usuario)."""
    try:
        validate_password(password, user=user)
    except DjangoValidationError as e:
        return ' '.join(e.messages)
    return None


def clean_email(value):
    return str(value or '').strip().lower()


class AuthView(APIView):
    """Base de los endpoints sin sesión: limitan pedidos por IP (cada uno manda mails o prueba códigos)."""
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth'


class RegisterView(AuthView):
    def post(self, request):
        username = str(request.data.get('username', '')).strip()
        email = clean_email(request.data.get('email'))
        password = str(request.data.get('password', ''))

        if not username or not email or not password:
            return error('Todos los campos son obligatorios.')
        if not 3 <= len(username) <= 30:
            return error('El nombre de usuario debe tener entre 3 y 30 caracteres.')
        if not re.fullmatch(r'[\w.+-]+', username):
            return error('El nombre de usuario solo puede tener letras, números y . _ + -')
        try:
            validate_email(email)
        except DjangoValidationError:
            return error('El correo electrónico no es válido.')
        pwd_error = password_error(password, User(username=username, email=email))
        if pwd_error:
            return error(pwd_error)

        if User.objects.filter(username__iexact=username).exists():
            return error('Este nombre de usuario ya está registrado.')
        if User.objects.filter(email__iexact=email).exists():
            return error('Este correo electrónico ya está registrado.')

        # Otro registro a medias con el mismo usuario: si venció se libera, si no, está tomado.
        others = PendingRegistration.objects.filter(username__iexact=username).exclude(email=email)
        others.filter(expires_at__lt=timezone.now()).delete()
        if others.exists():
            return error('Este nombre de usuario ya está en uso.')

        reservation = reserve_email(request, email)
        if not reservation:
            return error(EMAIL_LIMIT_MESSAGE, status.HTTP_429_TOO_MANY_REQUESTS)
        otp_code = generate_otp()
        PendingRegistration.objects.update_or_create(
            email=email,
            defaults={
                'username': username,
                'password': make_password(password),
                'otp_code': otp_code,
                'attempts': 0,
                'expires_at': timezone.now() + OTP_TTL,
            },
        )
        if not send_code(
            reservation, otp_code, 'Código de verificación - Pizca', title='¡Te damos la bienvenida!',
            intro='Con este código terminás de crear tu cuenta en Pizca.', ignore=IGNORE_REGISTER,
        ):
            return error(EMAIL_FAILED_MESSAGE, status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({'message': 'Te mandamos un código por mail.', 'email': email})


class RegisterVerifyView(AuthView):
    def post(self, request):
        email = clean_email(request.data.get('email'))
        otp_code = str(request.data.get('otp_code', '')).strip()
        password = str(request.data.get('password', ''))
        if not email or not otp_code:
            return error('Faltan el mail o el código.')

        pending = PendingRegistration.objects.filter(email__iexact=email).first()
        if not pending:
            return error('No encontramos un registro pendiente para este correo.')
        otp_error = check_otp(pending, otp_code)
        if otp_error:
            return error(otp_error)
        # El código le llega al dueño del mail, pero el registro lo pudo haber pisado otra persona
        # con su propia contraseña. Solo quien la eligió puede terminar de crear la cuenta.
        if not check_password(password, pending.password):
            return error('Este registro no coincide con el que empezaste. Volvé a registrarte.')

        try:
            with transaction.atomic():
                # Alguien pudo haber tomado el usuario o el mail mientras tanto.
                if User.objects.filter(Q(username__iexact=pending.username) | Q(email__iexact=pending.email)).exists():
                    pending.delete()
                    return error('Ese usuario o correo ya está registrado. Empezá el registro de nuevo.')
                user = User.objects.create(username=pending.username, email=pending.email, password=pending.password)
                pending.delete()
        except IntegrityError:
            return error('Ese usuario o correo ya está registrado. Empezá el registro de nuevo.')

        refresh = RefreshToken.for_user(user)
        return Response({
            'message': 'Cuenta creada con éxito.',
            'access': str(refresh.access_token),
            'refresh': str(refresh),
        }, status=status.HTTP_201_CREATED)


class RegisterResendView(AuthView):
    def post(self, request):
        email = clean_email(request.data.get('email'))
        if not email:
            return error('El email es requerido.')
        pending = PendingRegistration.objects.filter(email__iexact=email).first()
        if not pending:
            return error('No hay un registro pendiente para este correo.')

        reservation = reserve_email(request, pending.email)
        if not reservation:
            return error(EMAIL_LIMIT_MESSAGE, status.HTTP_429_TOO_MANY_REQUESTS)
        otp_code = generate_otp()
        # Se guarda recién si el mail salió: si no, el código anterior sigue sirviendo.
        if not send_code(
            reservation, otp_code, 'Nuevo código de verificación - Pizca', title='Tu código nuevo',
            intro='Con este código terminás de crear tu cuenta en Pizca. El anterior ya no sirve.', ignore=IGNORE_REGISTER,
        ):
            return error(EMAIL_FAILED_MESSAGE, status.HTTP_503_SERVICE_UNAVAILABLE)
        pending.otp_code = otp_code
        pending.attempts = 0
        pending.expires_at = timezone.now() + OTP_TTL
        pending.save(update_fields=['otp_code', 'attempts', 'expires_at'])
        return Response({'message': 'Te mandamos un código nuevo.'})


class PasswordResetRequestView(AuthView):
    def post(self, request):
        email = clean_email(request.data.get('email'))
        if not email:
            return error('El email es requerido.')

        # Misma respuesta exista o no la cuenta, y también si el mail falla o se pasó del tope: no se
        # revela qué mails están registrados. En esos casos el código anterior sigue sirviendo.
        user = User.objects.filter(email__iexact=email).first()
        reservation = reserve_email(request, clean_email(user.email)) if user else None
        if reservation:
            otp_code = generate_otp()
            if send_code(
                reservation, otp_code, 'Restablecer contraseña - Pizca', title='Recuperá tu cuenta',
                intro=f'Hola, {user.username}. Con este código podés elegir una contraseña nueva.',
                ignore='Si no lo pediste, ignorá este mail: tu contraseña sigue siendo la misma.',
            ):
                with transaction.atomic():
                    PasswordResetOTP.objects.filter(user=user).delete()
                    PasswordResetOTP.objects.create(
                        user=user, otp_code=otp_code, expires_at=timezone.now() + OTP_TTL,
                    )
        return Response({
            'message': 'Si el correo está registrado, te llega un código para restablecer la contraseña.',
            'email': email,
        })


def check_reset_otp(email, code):
    """(otp, None) si el código sirve, o (None, Response de error). `reason` le dice a la app que vuelva a pedirlo."""
    user = User.objects.filter(email__iexact=email).first()
    otp = PasswordResetOTP.objects.filter(user=user).order_by('-created_at').first() if user else None
    # Sin código pendiente, el mismo mensaje que uno equivocado: no se revela si la cuenta existe.
    message = check_otp(otp, code) if otp else 'El código es incorrecto.'
    if message:
        return None, Response({'error': message, 'reason': 'otp'}, status=status.HTTP_400_BAD_REQUEST)
    return otp, None


class PasswordResetCheckView(AuthView):
    """Valida el código antes de pedir la contraseña nueva. No lo gasta: se vuelve a mandar al guardarla."""

    def post(self, request):
        email = clean_email(request.data.get('email'))
        otp_code = str(request.data.get('otp_code', '')).strip()
        if not email or not otp_code:
            return error('Faltan el mail o el código.')
        otp, failure = check_reset_otp(email, otp_code)
        if failure:
            return failure
        # Que no venza mientras la persona piensa la contraseña.
        otp.expires_at = timezone.now() + OTP_TTL
        otp.save(update_fields=['expires_at'])
        return Response({'message': 'Código correcto.'})


class PasswordResetVerifyView(AuthView):
    def post(self, request):
        email = clean_email(request.data.get('email'))
        otp_code = str(request.data.get('otp_code', '')).strip()
        new_password = str(request.data.get('new_password', ''))
        if not email or not otp_code or not new_password:
            return error('Faltan el mail, el código o la contraseña nueva.')

        otp, failure = check_reset_otp(email, otp_code)
        if failure:
            return failure
        user = otp.user
        pwd_error = password_error(new_password, user)
        if pwd_error:
            return error(pwd_error)

        # Los JWT de la app dejan de servir solos (CHECK_REVOKE_TOKEN); los de Claude hay que revocarlos.
        with transaction.atomic():
            user.set_password(new_password)
            user.save(update_fields=['password'])
            PasswordResetOTP.objects.filter(user=user).delete()
            revoke_oauth_tokens(user)
        return Response({'message': 'Contraseña restablecida con éxito.'})


# ---------------------------------------------------------------------------
# Planificador y lista de compras
# ---------------------------------------------------------------------------

def parse_week_start(value):
    """'YYYY-MM-DD' → date. Sin valor (o inválido) es el lunes de esta semana."""
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        today = timezone.localdate()
        return today - timedelta(days=today.weekday())


def shopping_items(user, week_start):
    items = ShoppingListItem.objects.filter(user=user, week_start=week_start).order_by('category', 'ingredient_name')
    return ShoppingListItemSerializer(items, many=True).data


class MealPlanViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    serializer_class = MealPlanSerializer
    pagination_class = None

    def get_queryset(self):
        return MealPlan.objects.filter(user=self.request.user).select_related('recipe')

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

    @action(detail=False, methods=['get'])
    def week(self, request):
        start = parse_week_start(request.query_params.get('week_start'))
        plans = self.get_queryset().filter(date__range=(start, start + timedelta(days=6)), recipe__isnull=False)
        return Response(self.get_serializer(plans, many=True).data)

    @action(detail=False, methods=['post'])
    def generate_shopping_list(self, request):
        start = parse_week_start(request.data.get('week_start'))
        rebuild_list(request.user, start)
        return Response(shopping_items(request.user, start))


class ShoppingListItemViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    serializer_class = ShoppingListItemSerializer
    pagination_class = None

    def get_queryset(self):
        qs = ShoppingListItem.objects.filter(user=self.request.user)
        week_start = self.request.query_params.get('week_start')
        if week_start:
            try:
                qs = qs.filter(week_start=date.fromisoformat(week_start))
            except ValueError:
                raise ValidationError({'week_start': 'Fecha inválida, se espera AAAA-MM-DD.'})
        return qs.order_by('category', 'ingredient_name')

    def perform_create(self, serializer):
        extra = {}
        if 'category' not in serializer.validated_data:
            name = serializer.validated_data['ingredient_name']
            extra['category'] = resolve_aisles(self.request.user, [name])[name]
        serializer.save(user=self.request.user, is_manual=True, **extra)

    def perform_update(self, serializer):
        item = serializer.save()
        # Si el usuario lo movió de góndola, la próxima vez ese ingrediente va directo ahí.
        if 'category' in serializer.validated_data:
            remember_user_choice(self.request.user, item.ingredient_name, item.category)


class ShoppingListRecipeViewSet(viewsets.GenericViewSet):
    """Recetas sumadas a las compras de una semana sin planificarlas."""
    permission_classes = [IsAuthenticated]
    serializer_class = ShoppingListRecipeSerializer
    pagination_class = None

    def get_queryset(self):
        return ShoppingListRecipe.objects.filter(user=self.request.user).select_related('recipe')

    def recipes_data(self, week_start):
        return self.get_serializer(self.get_queryset().filter(week_start=week_start), many=True).data

    def full_list(self, week_start, code=status.HTTP_200_OK):
        return Response({
            'items': shopping_items(self.request.user, week_start),
            'recipes': self.recipes_data(week_start),
        }, status=code)

    def list(self, request):
        try:
            week_start = date.fromisoformat(request.query_params.get('week_start') or '')
        except ValueError:
            raise ValidationError({'week_start': 'Fecha inválida, se espera AAAA-MM-DD.'})
        return Response(self.recipes_data(week_start))

    def create(self, request):
        serializer = AddShoppingRecipesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        uuids = {entry['recipe'] for entry in data['recipes']}
        recipes = {
            r.uuid: r for r in Recipe.objects.filter(user=request.user, uuid__in=uuids).prefetch_related('ingredients')
        }
        if len(recipes) != len(uuids):
            raise ValidationError({'recipes': 'Solo podés sumar tus propias recetas.'})
        entries = [
            (recipes[entry['recipe']], entry.get('servings') or recipes[entry['recipe']].servings or 1)
            for entry in data['recipes']
        ]
        add_recipes(request.user, data['week_start'], entries)
        return self.full_list(data['week_start'], status.HTTP_201_CREATED)

    def destroy(self, request, pk=None):
        added = self.get_object()
        added.delete()
        # Lo tachado queda: si no, al quitar otra receta volvería a aparecer lo que ya se compró.
        rebuild_list(request.user, added.week_start, keep_checked=True)
        return self.full_list(added.week_start)


# ---------------------------------------------------------------------------
# Importar recetas con IA
# ---------------------------------------------------------------------------

@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([ImportRateThrottle])
def import_recipe_view(request):
    """Video de TikTok, Instagram, YouTube o Facebook."""
    url = str(request.data.get('url') or '').strip()
    if not url:
        return error('Falta el link del video.')
    if not is_allowed_video_url(url):
        return error('Solo se pueden importar videos de YouTube, TikTok, Instagram y Facebook.')
    if len(url) > MAX_URL_CHARS:
        return error(URL_TOO_LONG)

    return run_ai_import(request, draft_key('video', [url.encode()]), lambda: extract_from_video(url), VIDEO_FAILURE)


def remaining_imports_today(user):
    usage, _ = UserUsage.objects.get_or_create(user=user)
    usage.reset_if_new_day()
    return max(0, settings.PIZCA_MAX_IMPORTS_PER_USER_PER_DAY - usage.import_count)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([ImportRateThrottle])
def list_collection_view(request):
    """
    Colección de TikTok o playlist de YouTube: lista los videos (sin IA, no gasta cupo).
    Si el link resulta ser un video suelto devuelve is_collection=False y el cliente sigue
    con la importación de siempre (pasa con los links cortos de TikTok, que no dicen qué son).
    """
    url = str(request.data.get('url') or '').strip()
    if not url:
        return error('Falta el link.')
    if not is_allowed_video_url(url):
        return error('Solo se pueden importar colecciones de TikTok y playlists de YouTube.')
    try:
        collection = list_collection(url)
    except AIInputError as e:
        return error(str(e))
    if collection is None:
        return Response({'is_collection': False})

    videos = [v for v in collection['videos'] if is_allowed_video_url(v['url'])]
    urls = [v['url'] for v in videos]
    already = set(
        Recipe.objects.filter(user=request.user, original_url__in=urls).values_list('original_url', flat=True)
    )
    return Response({
        'is_collection': True,
        'title': collection['title'],
        'videos': videos,
        'already_imported': [u for u in urls if u in already],
        'remaining_today': remaining_imports_today(request.user),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([ImportRateThrottle])
def import_collection_item_view(request):
    """
    Un video de una colección: se extrae y se guarda directo (privada), sin borrador.
    Si ya está importado no gasta cupo y devuelve skipped=True.
    """
    url = str(request.data.get('url') or '').strip()
    if not url:
        return error('Falta el link del video.')
    if not is_allowed_video_url(url) or len(url) > MAX_URL_CHARS:
        return error('Link de video inválido.')
    category = request.data.get('category')
    categories = []
    if category not in (None, ''):
        # Se valida antes de gastar la llamada a la IA.
        if not str(category).isdigit() or not Category.objects.filter(
            Q(user__isnull=True) | Q(user=request.user), pk=int(category)
        ).exists():
            return error('Categoría inválida.')
        categories = [int(category)]

    existing = Recipe.objects.filter(user=request.user, original_url=url).first()
    if existing:
        data = RecipeSerializer(existing, context={'request': request}).data
        return Response({'skipped': True, 'recipe': data})

    recipe, failure = _ai_import(request, lambda: extract_from_video(url), VIDEO_FAILURE)
    if failure:
        return failure

    # Sin cupo de fotos se guarda igual, sin portada: la receta ya gastó la llamada a la IA.
    usage, _ = UserUsage.objects.get_or_create(user=request.user)
    if not usage.can_upload_image(settings.PIZCA_MAX_IMAGES_PER_USER_PER_DAY):
        recipe.pop('image_url', None)

    serializer = RecipeSerializer(
        data={**recipe, 'original_url': url, 'categories': categories},
        context={'request': request},
    )
    if not serializer.is_valid():
        logger.warning('Receta de colección inválida %s: %s', url, serializer.errors)
        return error('La receta de este video salió incompleta.')
    serializer.save(user=request.user)
    return Response({'skipped': False, 'recipe': serializer.data}, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([ImportRateThrottle])
def import_recipe_from_file_view(request):
    """Audio subido o grabado en la app."""
    uploaded_file = request.FILES.get('file')
    if not uploaded_file:
        return error('No llegó ningún archivo.')
    if uploaded_file.size > MAX_AUDIO_UPLOAD_BYTES:
        return error('El archivo es demasiado grande (máximo 20 MB).')

    def extract():
        with tempfile.TemporaryDirectory(prefix='pizca-') as workdir:
            # Solo la extensión del nombre original: el nombre lo manda el cliente.
            ext = os.path.splitext(uploaded_file.name or '')[1][:10]
            path = os.path.join(workdir, f'upload{ext}')
            with open(path, 'wb') as f:
                for chunk in uploaded_file.chunks():
                    f.write(chunk)
            mp3_path = convert_audio_to_mp3(path)
            return extract_recipe_from_audio(mp3_path, '', None, require_audio=True)

    key = draft_key('audio', uploaded_file.chunks())
    return run_ai_import(request, key, extract, 'No pudimos entender el audio. Probá de nuevo en un rato.')


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([ImportRateThrottle])
def import_recipe_from_text_view(request):
    text = request.data.get('text')
    if not isinstance(text, str) or not text.strip():
        return error('Falta el texto de la receta.')
    if len(text) > MAX_IMPORT_TEXT_CHARS:
        return error('El texto es demasiado largo (máximo 50.000 caracteres).')

    return run_ai_import(
        request, draft_key('texto', [text.encode()]), lambda: extract_recipe_from_text(text),
        'No encontramos una receta en el texto. Probá sumando ingredientes y pasos.',
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([ImportRateThrottle])
def import_recipe_from_web_view(request):
    """Blog o sitio de recetas: se baja el HTML, se limpia y la IA saca la receta."""
    url = str(request.data.get('url') or '').strip()
    if not url:
        return error('Falta el link.')
    if urlparse(url).scheme != 'https':
        return error('Solo se permiten links con HTTPS.')
    if len(url) > MAX_URL_CHARS:
        return error(URL_TOO_LONG)

    def extract():
        html = fetch_public(url, MAX_WEB_PAGE_BYTES, schemes=('https',))
        soup = BeautifulSoup(html, 'html.parser')
        og_image = soup.find('meta', property='og:image')
        for tag in soup(['script', 'style', 'noscript', 'header', 'footer', 'nav', 'aside']):
            tag.decompose()
        text = soup.get_text(separator=' ', strip=True)[:100_000]
        recipe = extract_recipe_from_text(
            text,
            strict_mode=True,
            source='Es el texto de una página web: dejá afuera historias, publicidades y comentarios del blog.',
        )
        if recipe and og_image and og_image.get('content'):
            # Muchos sitios la ponen relativa ("/img/a.jpg") o sin protocolo ("//cdn.../a.jpg").
            image_url = urljoin(url, str(og_image['content']).strip())
            if urlparse(image_url).scheme in ('http', 'https') and len(image_url) <= 2000:
                recipe['image_url'] = image_url
        return recipe

    return run_ai_import(
        request, draft_key('web', [url.encode()]), extract,
        'No pudimos sacar la receta de este sitio (algunos bloquean la lectura automática). '
        'Copiá el texto de la receta y usá "Pegar texto".',
        failure_status=status.HTTP_400_BAD_REQUEST,
    )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def current_user_view(request):
    user = request.user
    return Response({'id': user.id, 'username': user.username, 'email': user.email})


# ---------------------------------------------------------------------------
# Ideas (chat con IA sobre las recetas del usuario)
# ---------------------------------------------------------------------------

@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([IdeasRateThrottle])
def ideas(request):
    user_message = str(request.data.get('message', '')).strip()
    if not user_message:
        return error('Mensaje vacío')
    if len(user_message) > MAX_IDEAS_MESSAGE_CHARS:
        return error('Mensaje demasiado largo (máximo 2000 caracteres).')

    usage, limit_msg = reserve_usage(request.user)
    if limit_msg:
        return error(limit_msg, status.HTTP_429_TOO_MANY_REQUESTS)

    # Ingredientes y categorías que el usuario nombra en el mensaje (sin distinguir mayúsculas).
    message_lower = user_message.lower()
    ingredient_names = Ingredient.objects.filter(recipe__user=request.user).values_list('name', flat=True).distinct()
    category_names = Category.objects.filter(Q(user__isnull=True) | Q(user=request.user)).values_list('name', flat=True)
    matching_ingredients = {n.lower().strip() for n in ingredient_names if n and n.lower().strip() in message_lower}
    matching_categories = {n.lower().strip() for n in category_names if n and n.lower().strip() in message_lower}

    # Si nombró ingredientes y categorías, tienen que coincidir las dos cosas.
    recipes = Recipe.objects.filter(user=request.user)
    if matching_ingredients:
        q = Q()
        for name in matching_ingredients:
            q |= Q(ingredients__name__icontains=name)
        recipes = recipes.filter(q)
    if matching_categories:
        q = Q()
        for name in matching_categories:
            q |= Q(categories__name__icontains=name)
        recipes = recipes.filter(q)
    limit = 15 if (matching_ingredients or matching_categories) else 20  # sin filtros: las últimas
    recipes = recipes.distinct().order_by('-created_at').prefetch_related('ingredients', 'categories')[:limit]

    try:
        result = call_ideas(user_message, build_recipes_summary(recipes))
    except AIQuotaError:
        usage.refund_import()
        return error(SYSTEM_LIMIT_MESSAGE, status.HTTP_429_TOO_MANY_REQUESTS)
    except AIUnavailableError:
        usage.refund_import()
        logger.warning('Ideas: Gemini saturado', exc_info=True)
        return error(SATURATED_MESSAGE, status.HTTP_503_SERVICE_UNAVAILABLE)
    except Exception:
        logger.exception('Falló Ideas')
        return error('Ideas no está disponible en este momento. Intentá de nuevo.', status.HTTP_503_SERVICE_UNAVAILABLE)

    return Response(result)
