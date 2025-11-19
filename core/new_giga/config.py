import os
from logging import DEBUG, INFO
import ssl
from typing import Any

from dotenv import load_dotenv
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings

import tenacity

load_dotenv()

class BaseAppSettings(BaseSettings):
    """
    Базовый класс для настроек.
    """

    local: bool = Field(validation_alias="LOCAL", default=False)
    debug: bool = Field(validation_alias="DEBUG", default=False)

    @property
    def protocol(self) -> str:
        return "https" if self.local else "http"


class AppSettings(BaseAppSettings):
    """
    Настройки приложения.
    """

    app_host: str = Field(validation_alias="APP_HOST", default="0.0.0.0")
    app_port: int = Field(validation_alias="APP_PORT", default=8080)
    kube_net_name: str = Field(validation_alias="PROJECT_NAME", default="AIGATEWAY")
    timezone: str = Field(validation_alias="TIMEZONE", default="Europe/Moscow")


class LogSettings(BaseAppSettings):
    """
    Настройки логирования.
    """

    private_log_file_path: str = Field(validation_alias="LOG_PATH", default=os.getcwd())
    private_log_file_name: str = Field(validation_alias="LOG_FILE_NAME", default="app.log")
    log_rotation: str = Field(validation_alias="LOG_ROTATION", default="10 MB")
    private_metric_file_path: str = Field(validation_alias="METRIC_PATH", default=os.getcwd())
    private_metric_file_name: str = Field(validation_alias="METRIC_FILE_NAME", default="app-metric.log")
    private_audit_file_path: str = Field(validation_alias="AUDIT_LOG_PATH", default=os.getcwd())
    private_audit_file_name: str = Field(validation_alias="AUDIT_LOG_FILE_NAME", default="events.log")
    audit_host_ip: str = Field(validation_alias="HOST_IP", default="127.0.0.1")
    audit_host_uid: str = Field(validation_alias="HOST_UID", default="63bd6cbe-170b-49bf-a65c-3ce967398ccd")

    @field_validator(
        "private_log_file_path",
        "private_metric_file_path",
        "private_audit_file_path",
    )
    @classmethod
    def validate_path(cls, value):
        if not os.path.exists(value):
            raise ValueError(f"Path does not exist: {value}")
        if not os.path.isdir(value):
            raise ValueError(f"Path is not a directory: {value}")
        return value

    @staticmethod
    def get_file_abs_path(path_name: str, file_name: str) -> str:
        return os.path.join(path_name.strip(), file_name.lstrip("/").strip())

    @property
    def log_file_abs_path(self) -> str:
        return self.get_file_abs_path(self.private_log_file_path, self.private_log_file_name)

    @property
    def metric_file_abs_path(self) -> str:
        return self.get_file_abs_path(self.private_metric_file_path, self.private_metric_file_name)

    @property
    def audit_file_abs_path(self) -> str:
        return self.get_file_abs_path(self.private_audit_file_path, self.private_audit_file_name)

    @property
    def log_lvl(self) -> int:
        return DEBUG if self.debug else INFO


class GigachatSettings(BaseAppSettings):
    """
    Настройки GigaChat.
    """

    gigachat_host: str = Field(validation_alias="GIGACHAT_HOST")
    gigachat_port: str = Field(validation_alias="GIGACHAT_PORT")
    gigachat_endpoint: str = Field(validation_alias="GIGACHAT_ENDPOINT", default="/v1")
    gigachat_tls_cert_filepath: None | str = Field(validation_alias="GIGACHAT_TLS_CERT_FILEPATH", default="")
    gigachat_key_filepath: None | str = Field(validation_alias="GIGACHAT_KEY_FILEPATH", default="")
    gigachat_ca_bundle_filepath: None | str = Field(validation_alias="GIGACHAT_CA_BUNDLE_FILEPATH", default="")

    gigachat_api_concurrency: int = Field(validation_alias="GIGACHAT_API_CONC_EXTENDED", default=5) 
    gigachat_api_limiter: int = Field(validation_alias="GIGACHAT_API_LIM_EXTENDED", default=3)  
    embed_api_concurrency: int = Field(validation_alias="EMBED_API_CONC_EXTENDED", default=5)  
    embed_api_limiter: int = Field(validation_alias="EMBED_API_LIM_EXTENDED", default=3)  
    
    # @TODO: обновить
    @model_validator(mode="after")
    def validate_file_path(self):
        if not self.local:
            return self
        for gigachat_cert_file in [
            self.gigachat_tls_cert_filepath,
            self.gigachat_ca_bundle_filepath,
            self.gigachat_key_filepath,
        ]:           
            if self.local:
                if not os.path.exists(gigachat_cert_file):
                    raise ValueError(f"Path does not exist: {gigachat_cert_file}")
                if os.path.isdir(gigachat_cert_file):
                    raise ValueError(f"Path is a directory: {gigachat_cert_file}")
        return self

    @property
    def gigachat_base_url(self) -> str:
        return f"{self.protocol}://{self.gigachat_host}:{self.gigachat_port}{self.gigachat_endpoint}"

    @property
    def gigachat_certs(self) -> dict:
        ssl_context = None
        if self.local:
            # ssl-context корректно работает локально с текущим окружением
            ssl_context = ssl.create_default_context(
                cafile=self.gigachat_ca_bundle_filepath)
            
            ssl_context.load_cert_chain(
                certfile=self.gigachat_tls_cert_filepath,
                keyfile=self.gigachat_key_filepath
            )
        return ssl_context

    @property
    def base_params(self) -> dict:
        return {
            "base_url": self.gigachat_base_url,
            "verify_ssl_certs": False,
            "ssl_context": self.gigachat_certs,
        }

class TeneraSettings(BaseAppSettings):
    """
    Настройки приложения.
    """

    news_host: str = Field(validation_alias="TENERA_NEWS_HOST", default="ci03801737-ift-tenera-giga.delta.sbrf.ru")
    news_port: int = Field(validation_alias="TENERA_NEWS_PORT", default=10501)
    news_domen: str = Field(validation_alias="TENERA_NEWS_DOMEN", default="/atlant360bc")
    news_endpoint: str = Field(validation_alias="TENERA_NEWS_ENDPOINT", default="/get_gigaparser_news")
    
    auth_api_key: None | str = None
    request_timeout: int = 30 
    retry_limit: int = 2
    retry_waiting_timer: int = 2
    api_version: None | str = "v1"
    service_host: None | str = None

    @property
    def wait_timer(self):
        return tenacity.wait_fixed(self.retry_waiting_timer)

    @property
    def socket_address(self) -> str:
        host_port = f"{self.news_host}:{self.news_port}" if self.news_port else self.news_host
        return f"{self.protocol}://{host_port}"

    @property
    def connector_configuration(self) -> dict[str, Any]:
        return dict(
            auth_system_id_key=self.auth_api_key,
            base_url_no_path=self.socket_address,
            api_version=self.api_version,
            retry_limit=self.retry_limit,
            wait_timer=self.wait_timer,
            request_timeout=self.request_timeout,
            local=self.local
        )

class PKAPSettings(BaseAppSettings):
    """
    Настройки PKAP KKSB клиента.
    """
    # TODO: Возможно потребуется настройка mTLS для geo-mtls хоста

    host: str = Field(validation_alias="PKAP_KKSB_HOST", default="geo-mtls-ai-pcapkksb-ift.delta.sbrf.ru")
    port: int = Field(validation_alias="PKAP_KKSB_PORT", default=10501)
    domen: str = Field(validation_alias="PKAP_KKSB_DOMEN", default="/api/v1/pcap-kksb-pg/ai_gateway")
    curr_endpoint: str = Field(validation_alias="PKAP_KKSB_CURR_ENDPOINT", default="/PCAPKKSBGetAiGatewayCurrencyRate")
    ref_endpoint: str = Field(validation_alias="PKAP_KKSB_REF_ENDPOINT", default="/PCAPKKSBGetAiGatewayLeadgenReference")
    epk_endpoint: str = Field(validation_alias="PKAP_KKSB_EPK_ENDPOINT", default="/PCAPKKSBGetAiGatewayCustomerData")

    auth_api_key: None | str = None
    request_timeout: int = 30
    retry_limit: int = 2
    retry_waiting_timer: int = 2
    api_version: None | str = "v1"

    @property
    def wait_timer(self):
        return tenacity.wait_fixed(self.retry_waiting_timer)

    @property
    def socket_address(self) -> str:
        host_port = f"{self.host}:{self.port}" if self.port else self.host
        return f"{self.protocol}://{host_port}"

    @property
    def connector_configuration(self) -> dict[str, Any]:
        return dict(
            auth_system_id_key=self.auth_api_key,
            base_url_no_path=self.socket_address,
            api_version=self.api_version,
            retry_limit=self.retry_limit,
            wait_timer=self.wait_timer,
            request_timeout=self.request_timeout,
            local=self.local
        )

class Secrets:
    """
    Класс, агрегирующий все настройки приложения.
    """

    app: AppSettings = AppSettings()
    log: LogSettings = LogSettings()
    gigachat: GigachatSettings = GigachatSettings()
    tenera: TeneraSettings = TeneraSettings()
    pkap: PKAPSettings = PKAPSettings()


APP_CONFIG = Secrets()

__all__ = [
    "Secrets",
    "APP_CONFIG",
]

