"""Validated explicit local profile. No implicit reads of the legacy root .env."""
from pathlib import Path
from typing import Literal
import re
from pydantic import SecretStr, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PREFIX="LEGAL_BACKEND_"
ENV_REL=Path("data/processed/commercial/backend_env/local.env")
DATABASE="legal_commercial_dev"
USER="legal_backend"
SECRET_RE=re.compile(r"[A-Za-z0-9_-]{32,128}")

class Settings(BaseSettings):
    model_config=SettingsConfigDict(env_prefix=PREFIX,case_sensitive=False,
                                    extra="forbid",hide_input_in_errors=True)
    mode: Literal["test","research","commercial"]="research"
    postgres_host: Literal["127.0.0.1","localhost"]="127.0.0.1"
    postgres_port: int=Field(default=55432,ge=1024,le=65535)
    postgres_db: Literal["legal_commercial_dev"]=DATABASE
    postgres_user: Literal["legal_backend"]=USER
    postgres_password: SecretStr | None=None
    redis_host: Literal["127.0.0.1","localhost"]="127.0.0.1"
    redis_port: int=Field(default=56379,ge=1024,le=65535)
    redis_password: SecretStr | None=None
    connect_timeout: int=Field(default=5,ge=1,le=30)

    @model_validator(mode="after")
    def valid_profile(self):
        if self.postgres_port==self.redis_port:
            raise ValueError("service_ports_must_differ")
        for s in (self.postgres_password,self.redis_password):
            if self.mode!="test" and (s is None or not SECRET_RE.fullmatch(s.get_secret_value())):
                raise ValueError("non_test_mode_requires_strong_local_secrets")
        if self.mode!="test" and self.postgres_password.get_secret_value()==self.redis_password.get_secret_value():
            raise ValueError("service_secrets_must_differ")
        return self

    def public(self):
        return {"mode":self.mode,"postgres_host":self.postgres_host,"postgres_port":self.postgres_port,
                "postgres_db":self.postgres_db,"postgres_user":self.postgres_user,"redis_host":self.redis_host,
                "redis_port":self.redis_port,"secrets_configured":bool(self.postgres_password and self.redis_password),
                "connect_timeout":self.connect_timeout,"publication_allowed":False}

    def require_live(self):
        if self.mode=="test":
            raise ValueError("test_profile_cannot_connect_to_services")

def load_settings(root:Path, env_file:Path|None=None):
    path=(env_file or root/ENV_REL).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("environment_file_must_be_inside_project")
    # Pydantic precedence: constructor (none) > environment > explicit local dotenv > defaults.
    # An absent env file is acceptable only for fully provided environment or test mode.
    return Settings(_env_file=path if path.is_file() else None,_env_file_encoding="utf-8")
