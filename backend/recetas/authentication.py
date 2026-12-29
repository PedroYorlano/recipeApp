from django.contrib.auth import get_user_model
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.utils import get_md5_hash_password


class PizcaJWTAuthentication(JWTAuthentication):
    """
    JWT de la app. Si el bearer no tiene forma de JWT (los tokens OAuth del conector de Claude son
    opacos), no responde 401: devuelve None para que pruebe OAuth2Authentication.
    """

    def get_raw_token(self, header):
        raw = super().get_raw_token(header)
        if raw is not None and raw.count(b'.') != 2:
            return None
        return raw


class PizcaTokenRefreshSerializer(TokenRefreshSerializer):
    """
    simplejwt compara la huella de la contraseña al usar el access, pero no al renovar: devolvería un
    access que no sirve. Acá se rechaza el refresh, así el cliente sabe que tiene que volver a entrar.
    """

    def validate(self, attrs):
        refresh = self.token_class(attrs['refresh'])
        user = get_user_model().objects.filter(pk=refresh.get(api_settings.USER_ID_CLAIM)).first()
        if user is None or refresh.get(api_settings.REVOKE_TOKEN_CLAIM) != get_md5_hash_password(user.password):
            raise AuthenticationFailed('Tu sesión venció. Volvé a entrar.', code='password_changed')
        return super().validate(attrs)
