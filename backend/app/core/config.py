from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="LSOC_", extra="ignore")
    database_url: str = "postgresql+psycopg://lsoc:lsoc@localhost:5433/lsoc"
    # Production par défaut : un déploiement qui oublie LSOC_ENVIRONMENT garde les contrôles
    # ci-dessous. Le développement local et les tests le déclarent explicitement.
    environment: Literal["development", "production"] = "production"
    secret_key: str = "development-only-change-this-secret-before-deployment"
    frontend_url: str = "http://localhost:5173"
    cors_origins: list[str] = ["http://localhost:5173"]
    cookie_secure: bool = False
    # Déconnexion après ce délai sans activité ; chaque requête active le prolonge.
    session_idle_days: int = 30
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = False
    # TLS implicite dès la connexion (port 465) ; exclusif de STARTTLS.
    smtp_ssl: bool = False
    smtp_from: str = "LSOC <noreply@lsoc.local>"
    # Attente avant l’envoi d’un e-mail de notification, pour le grouper avec ceux de même
    # catégorie (capacité dépassée, annulation, demandes…) adressés au même compte.
    email_group_minutes: int = 10
    worker_poll_seconds: int = 10
    ffvb_interval_minutes: int = 1440
    match_before_minutes: int = 75
    match_after_minutes: int = 150
    match_courts: int = 3
    # Une rencontre dont l’équipe qui reçoit commence par ce nom se joue chez nous.
    ffvb_home_prefix: str = "LSO COLOMBES"
    # PDF des licences : bucket S3 en lecture publique, lu directement par le navigateur.
    s3_bucket: str = ""
    s3_region: str = "eu-west-3"
    # Vide : AWS (https://{bucket}.s3.{region}.amazonaws.com). Sinon un service compatible S3,
    # adressé en style chemin ({endpoint}/{bucket}/{clé}).
    s3_endpoint_url: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    # Base des URL données au navigateur ; vide : l’adresse du bucket.
    s3_public_url: str = ""
    # Passerelle SMS des codes de connexion (vérification en deux étapes). Sans clé, en
    # développement seulement, le SMS n’est pas envoyé : son texte est écrit dans le journal.
    sms_url: str = "https://sms.lac-coloc.fr"
    sms_api_key: str = ""

    @model_validator(mode="after")
    def production(self) -> "Settings":
        if self.environment == "production":
            if self.secret_key.startswith("development-") or len(self.secret_key) < 32:
                raise ValueError(
                    "LSOC_SECRET_KEY doit être un secret aléatoire de 32 caractères minimum"
                )
            if not self.cookie_secure or not self.frontend_url.startswith("https://"):
                raise ValueError("La production exige HTTPS et LSOC_COOKIE_SECURE=true")
            if not self.sms_api_key:
                raise ValueError(
                    "La production exige LSOC_SMS_API_KEY : la connexion passe par un code SMS"
                )
        if self.smtp_ssl and self.smtp_starttls:
            raise ValueError("LSOC_SMTP_SSL et LSOC_SMTP_STARTTLS sont exclusifs")
        return self


settings = Settings()
