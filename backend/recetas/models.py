import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.db import models, transaction
from django.db.models import F, Q
from django.db.models.signals import post_delete, pre_save
from django.dispatch import receiver
from django.utils import timezone

logger = logging.getLogger(__name__)

OTP_TTL = timedelta(minutes=10)
MAX_OTP_ATTEMPTS = 5

# Góndolas de la lista de compras, en el orden en que se recorre el súper.
# Son las secciones que muestra la app (frontend/src/constants/aisles.ts tiene la misma lista).
AISLES = [
    'Verduras y frutas',
    'Carnes y pescados',
    'Lácteos y huevos',
    'Panadería',
    'Almacén',
    'Especias y condimentos',
    'Bebidas',
    'Congelados',
    'Otros',
]
OTHER_AISLE = 'Otros'
AISLE_CHOICES = [(a, a) for a in AISLES]

class Category(models.Model):
    name = models.CharField(max_length=100)
    parent = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='subcategories')
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='categories')

    def __str__(self):
        if self.parent:
            return f"{self.parent.name} -> {self.name}"
        return self.name

class Recipe(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    title = models.CharField(max_length=100)
    description = models.TextField(blank=True, null=True)
    categories = models.ManyToManyField(Category, related_name='recipes', blank=True)
    image = models.ImageField(upload_to='recipes/%Y/%m', blank=True, null=True)
    original_url = models.URLField(max_length=2000, blank=True, null=True)  # con parámetros pasan fácil de 200
    servings = models.PositiveIntegerField(blank=True, null=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recipes') 
    # is_public: se ve por link (/receta/<uuid>). published_at: además aparece en Explorar.
    is_public = models.BooleanField(default=False)
    published_at = models.DateTimeField(blank=True, null=True)
    # La receta de otra persona de la que salió esta copia ("Guardar en mi recetario").
    saved_from = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='copies')
    prep_time = models.PositiveIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # La lista principal: recetas de un usuario, las más nuevas primero (paginación por cursor).
        indexes = [
            models.Index(fields=['user', '-created_at'], name='recipe_user_created_idx'),
            models.Index(fields=['-published_at'], name='recipe_published_idx', condition=Q(published_at__isnull=False)),
        ]
        constraints = [
            # Una sola copia por persona de cada receta, aunque toque "Guardar" dos veces.
            models.UniqueConstraint(fields=['user', 'saved_from'], name='recipe_one_copy_per_user'),
        ]

    def __str__(self):
        return self.title

class Ingredient(models.Model):
    recipe = models.ForeignKey(Recipe, on_delete=models.CASCADE, related_name='ingredients')
    name = models.CharField(max_length=100)
    quantity = models.DecimalField(max_digits=8, decimal_places=2, blank=True, null=True)
    unit = models.CharField(max_length=50, blank=True, default='')
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order']

    def __str__(self):
        qty = self.quantity if self.quantity is not None else ''
        return f"{qty} {self.unit} {self.name}".strip()

class Step(models.Model):
    recipe = models.ForeignKey(Recipe, on_delete=models.CASCADE, related_name='steps')
    order = models.PositiveIntegerField()
    instruction = models.TextField()

    class Meta:
        ordering = ['order']

    def __str__(self):
        return f"Step {self.order} - {self.instruction}"


class Favorite(models.Model):
    """Tabla intermedia para favoritos/likes. Cada fila = 'User X marcó Recipe Y como favorita'."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='favorites')
    recipe = models.ForeignKey(Recipe, on_delete=models.CASCADE, related_name='favorited_by')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'recipe')

    def __str__(self):
        return f"{self.user.username} ♥ {self.recipe.title}"


class ExploreSeen(models.Model):
    """Recetas de Explorar que la persona ya vio: el feed muestra primero las que no."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='explore_seen')
    recipe = models.ForeignKey(Recipe, on_delete=models.CASCADE, related_name='seen_by')
    seen_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'recipe')


class UserUsage(models.Model):
    """Uso diario por usuario — limita importaciones de IA por día."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='usage')
    import_count = models.PositiveIntegerField(default=0)
    image_count = models.PositiveIntegerField(default=0)  # fotos de portada subidas hoy
    aisle_count = models.PositiveIntegerField(default=0)  # llamadas a la IA para ubicar ingredientes en góndolas hoy
    last_reset = models.DateField(auto_now_add=True)

    def reset_if_new_day(self):
        if self.last_reset < timezone.localdate():
            self.import_count = 0
            self.image_count = 0
            self.aisle_count = 0
            self.last_reset = timezone.localdate()
            self.save()

    def try_reserve_import(self, max_daily):
        """Suma una importación solo si queda cupo, en un solo UPDATE: dos pedidos a la vez no pasan los dos."""
        self.reset_if_new_day()
        return UserUsage.objects.filter(pk=self.pk, import_count__lt=max_daily).update(
            import_count=F('import_count') + 1) == 1

    def refund_import(self):
        UserUsage.objects.filter(pk=self.pk, import_count__gt=0).update(import_count=F('import_count') - 1)

    def can_upload_image(self, max_daily):
        self.reset_if_new_day()
        return self.image_count < max_daily

    def record_image(self):
        UserUsage.objects.filter(pk=self.pk).update(image_count=F('image_count') + 1)

    def try_reserve_classification(self, max_daily):
        self.reset_if_new_day()
        return UserUsage.objects.filter(pk=self.pk, aisle_count__lt=max_daily).update(
            aisle_count=F('aisle_count') + 1) == 1

    def __str__(self):
        return f"{self.user.username}: {self.import_count} imports ({self.last_reset})"


class ImportDraft(models.Model):
    """Receta importada que todavía no se guardó (ver drafts.py). `recipe` vacío = en curso."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='import_drafts')
    key = models.CharField(max_length=64)  # hash de lo que se importó
    recipe = models.JSONField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'key')

    def __str__(self):
        return f"{self.user.username}: {'listo' if self.recipe else 'en curso'}"


class GlobalUsage(models.Model):
    """Uso global diario de la API de Gemini (compartido entre todos los usuarios)."""
    date = models.DateField(unique=True)
    gemini_requests = models.PositiveIntegerField(default=0)

    @classmethod
    def get_today(cls):
        obj, _ = cls.objects.get_or_create(date=timezone.localdate())
        return obj

    def can_request(self, max_daily):
        return self.gemini_requests < max_daily

    @classmethod
    def try_reserve(cls, max_daily):
        """Suma una llamada a Gemini solo si queda cupo hoy, en un solo UPDATE (sin carreras)."""
        today = cls.get_today()
        return cls.objects.filter(pk=today.pk, gemini_requests__lt=max_daily).update(
            gemini_requests=F('gemini_requests') + 1) == 1

    def __str__(self):
        return f"Gemini {self.date}: {self.gemini_requests} requests"


class MealPlan(models.Model):
    MEAL_TYPES = [
        ('breakfast', 'Desayuno'),
        ('lunch', 'Almuerzo'),
        ('dinner', 'Cena'),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='meal_plans')
    date = models.DateField()
    meal_type = models.CharField(max_length=20, choices=MEAL_TYPES)
    recipe = models.ForeignKey(Recipe, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        unique_together = ('user', 'date', 'meal_type')
        ordering = ['date', 'meal_type']

    def __str__(self):
        return f"{self.user.username} - {self.date} - {self.meal_type}"


class ShoppingListItem(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='shopping_list')
    week_start = models.DateField()
    ingredient_name = models.CharField(max_length=100)
    quantity = models.CharField(max_length=50, blank=True, null=True)
    category = models.CharField(max_length=50, choices=AISLE_CHOICES, default=OTHER_AISLE)
    is_checked = models.BooleanField(default=False)
    # Lo agregó el usuario a mano: sobrevive a regenerar la lista desde el plan.
    is_manual = models.BooleanField(default=False)

    class Meta:
        ordering = ['user', 'week_start', 'ingredient_name']
        indexes = [models.Index(fields=['user', 'week_start'], name='shopping_user_week_idx')]

    def __str__(self):
        qty = self.quantity if self.quantity is not None else ''
        return f"{qty} {self.category} {self.ingredient_name}".strip()


class ShoppingListRecipe(models.Model):
    """Receta sumada a las compras de una semana sin planificarla. Al regenerar la lista se vuelve a contar."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='shopping_recipes')
    week_start = models.DateField()
    recipe = models.ForeignKey(Recipe, on_delete=models.CASCADE, related_name='in_shopping_lists')
    # Si la receta no dice para cuántos es, cuenta como de 1: acá queda cuántas veces se hace.
    servings = models.PositiveIntegerField()

    class Meta:
        unique_together = ('user', 'week_start', 'recipe')
        ordering = ['id']

    def __str__(self):
        return f"{self.user.username} - {self.week_start} - {self.recipe.title}"


class IngredientAisle(models.Model):
    """
    Caché global de en qué góndola va cada ingrediente (lo decide Gemini una sola vez).
    `name` está normalizado con shopping.normalize_name.
    """
    name = models.CharField(max_length=100, unique=True)
    aisle = models.CharField(max_length=50, choices=AISLE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} → {self.aisle}"


class UserIngredientAisle(models.Model):
    """
    Góndola de un ingrediente solo para este usuario (la eligió a mano o vino en una receta que
    importó con IA): le gana al caché global.
    """
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='ingredient_aisles')
    name = models.CharField(max_length=100)
    aisle = models.CharField(max_length=50, choices=AISLE_CHOICES)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'name'], name='user_ingredient_aisle_unique')]

    def __str__(self):
        return f"{self.user.username}: {self.name} → {self.aisle}"


def _delete_image_after_commit(name):
    """Borra la foto del bucket recién cuando la base confirmó el cambio: si el save falla, la foto sigue."""
    if not name:
        return
    storage = Recipe._meta.get_field('image').storage

    def delete():
        # El cambio ya está guardado: si el bucket falla queda una foto huérfana, no un 500.
        try:
            storage.delete(name)
        except Exception:
            logger.exception('No se pudo borrar la imagen %s', name)

    transaction.on_commit(delete)


@receiver(pre_save, sender=Recipe)
def delete_old_image(sender, instance, **kwargs):
    if not instance.pk:
        return
    old = Recipe.objects.filter(pk=instance.pk).values_list('image', flat=True).first()
    if old != instance.image.name:
        _delete_image_after_commit(old)


@receiver(post_delete, sender=Recipe)
def delete_image_on_recipe_delete(sender, instance, **kwargs):
    """Limpia la imagen de R2/disco cuando se elimina una receta."""
    _delete_image_after_commit(instance.image.name)


def default_otp_expiry():
    return timezone.now() + OTP_TTL


class OTPMixin(models.Model):
    otp_code = models.CharField(max_length=6)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(default=default_otp_expiry)
    # Intentos fallidos: al llegar a MAX_OTP_ATTEMPTS el código deja de servir (frena la fuerza bruta).
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        abstract = True

    def is_expired(self):
        return timezone.now() > self.expires_at

    def is_locked(self):
        return self.attempts >= MAX_OTP_ATTEMPTS

    def register_failed_attempt(self):
        type(self).objects.filter(pk=self.pk).update(attempts=F('attempts') + 1)


class PendingRegistration(OTPMixin):
    username = models.CharField(max_length=150, unique=True)
    email = models.EmailField(unique=True)
    password = models.CharField(max_length=128)  # Hashed password

    def __str__(self):
        return f"Pending: {self.username} ({self.email})"


class PasswordResetOTP(OTPMixin):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='password_reset_otps')

    def __str__(self):
        return f"Reset OTP for {self.user.username}"


class SentEmail(models.Model):
    """
    Códigos mandados por mail en las últimas 24 h. Frena que alguien llene una casilla ajena o gaste
    el cupo diario del proveedor. Va en la base porque el caché de los throttles es por proceso.
    """
    email = models.EmailField(db_index=True)
    ip = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    @classmethod
    def try_reserve(cls, email, ip):
        """Reserva un envío y lo devuelve, o None si se pasó algún tope."""
        now = timezone.now()
        today = GlobalUsage.get_today()
        with transaction.atomic():
            # Una fila que comparten todos: dos pedidos a la vez cuentan de a uno.
            GlobalUsage.objects.select_for_update().get(pk=today.pk)
            cls.objects.filter(created_at__lt=now - timedelta(days=1)).delete()
            to_address = cls.objects.filter(email=email)
            cooldown = timedelta(seconds=settings.PIZCA_EMAIL_COOLDOWN_SECONDS)
            if to_address.filter(created_at__gt=now - cooldown).exists():
                return None
            if (
                to_address.count() >= settings.PIZCA_MAX_EMAILS_PER_ADDRESS_PER_DAY
                or cls.objects.filter(ip=ip).count() >= settings.PIZCA_MAX_EMAILS_PER_IP_PER_DAY
            ):
                return None
            if cls.objects.count() >= settings.PIZCA_MAX_EMAILS_PER_DAY:
                logger.error('Se llegó al tope diario de mails (%s)', settings.PIZCA_MAX_EMAILS_PER_DAY)
                return None
            return cls.objects.create(email=email, ip=ip)

    def __str__(self):
        return f"{self.email} ({self.created_at})"
