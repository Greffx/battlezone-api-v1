"""
@module: api config class
"""
import os


class ApiConfig:
    """
    API Configuration parameters
    """

    @classmethod
    def db_host(cls) -> str:
        """db host"""
        return os.getenv("DB_HOST", "localhost")

    @classmethod
    def db_port(cls) -> str:
        """db port"""
        return os.getenv("DB_PORT", "5432")

    @classmethod
    def db_name(cls) -> str:
        """db name"""
        return os.getenv("DB_NAME", "battlezonedb")

    @classmethod
    def db_user(cls) -> str:
        """db user"""
        return os.getenv("DB_USER", "postgres")

    @classmethod
    def db_password(cls) -> str:
        """db password"""
        return os.getenv("DB_PASSWORD", "1234")

    @classmethod
    def resend_api_key(cls) -> str:
        """resend api key"""
        return os.getenv("RESEND_API_KEY")

    @classmethod
    def jwt_secret_key(cls) -> str:
        """jwt secret key"""
        return os.getenv("JWT_SECRET_KEY")

    @classmethod
    def verification_link(cls) -> str:
        """verification link"""
        return os.getenv("VERIFICATION_LINK", "http://localhost:8000")

    @classmethod
    def app_link(cls) -> str:
        """Base URL of the web app, used by the links sent by email"""
        return os.getenv("APP_LINK", cls.verification_link())

    @classmethod
    def email_sender(cls):
        """Email sender"""
        return os.getenv("EMAIL_SENDER", "onboarding@resend.dev")

    @classmethod
    def mercado_pago_access_token(cls) -> str:
        """Mercado Pago access token"""
        return os.getenv("MERCADO_PAGO_ACCESS_TOKEN")

    @classmethod
    def mercado_pago_webhook_secret(cls) -> str:
        """Secret the Mercado Pago webhook notifications are signed with"""
        return os.getenv("MERCADO_PAGO_WEBHOOK_SECRET")

    @classmethod
    def mercado_pago_notification_url(cls) -> str:
        """Public url of the Mercado Pago webhook.

        Optional: without it the gateway notifies the url set on its panel.
        """
        return os.getenv("MERCADO_PAGO_NOTIFICATION_URL")

    @classmethod
    def checkout_return_url(cls) -> str:
        """Page of the web app the buyer returns to after the checkout"""
        return os.getenv("CHECKOUT_RETURN_URL", f"{cls.app_link()}/planos")

    @classmethod
    def media_dir(cls):
        """Folder that holds uploaded files, such as the tournament art"""
        return os.getenv("MEDIA_DIR", "media")

    @classmethod
    def nominatim_user_agent(cls) -> str:
        """User-Agent sent to the OpenStreetMap geocoder.

        Its usage policy requires every request to identify the application,
        and blocks the ones that do not, so this never falls back to empty.
        """
        return os.getenv("NOMINATIM_USER_AGENT", "BattleZone/1.0 (battlezone.net.br)")

