from __future__ import annotations

from dataclasses import dataclass
import os


@dataclass(slots=True)
class AppConfig:
    llm_provider: str = "groq"
    groq_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    anomaly_contamination: float = 0.05
    max_rows: int = 50000
    default_api_timeout: int = 30
    default_mongodb_uri: str = "mongodb://localhost:27017/"
    default_mongodb_host: str = "localhost"
    default_mongodb_port: int = 27017
    default_mongodb_user: str = ""
    default_mongodb_password: str = ""
    default_mongodb_database: str = "analytics"
    default_mongodb_collection: str = "sales"
    default_mongodb_history_collection: str = "analysis_history"
    default_alert_webhook_url: str = ""

    @classmethod
    def from_env(cls) -> "AppConfig":
        contamination_raw = os.getenv("ANOMALY_CONTAMINATION", "0.05")
        max_rows_raw = os.getenv("MAX_ROWS", "50000")

        try:
            anomaly_contamination = float(contamination_raw)
        except ValueError:
            anomaly_contamination = 0.05

        try:
            max_rows = int(max_rows_raw)
        except ValueError:
            max_rows = 50000

        return cls(
            llm_provider="groq",
            groq_api_key=os.getenv("GROQ_API_KEY") or None,
            groq_model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
            anomaly_contamination=min(max(anomaly_contamination, 0.01), 0.25),
            max_rows=max(max_rows, 1000),
            default_api_timeout=max(int(os.getenv("DEFAULT_API_TIMEOUT", "30")), 5),
            default_mongodb_uri=os.getenv("DEFAULT_MONGODB_URI", "mongodb://localhost:27017/"),
            default_mongodb_host=os.getenv("DEFAULT_MONGODB_HOST", "localhost"),
            default_mongodb_port=int(os.getenv("DEFAULT_MONGODB_PORT", "27017")),
            default_mongodb_user=os.getenv("DEFAULT_MONGODB_USER", ""),
            default_mongodb_password=os.getenv("DEFAULT_MONGODB_PASSWORD", ""),
            default_mongodb_database=os.getenv("DEFAULT_MONGODB_DATABASE", "analytics"),
            default_mongodb_collection=os.getenv("DEFAULT_MONGODB_COLLECTION", "sales"),
            default_mongodb_history_collection=os.getenv("DEFAULT_MONGODB_HISTORY_COLLECTION", "analysis_history"),
            default_alert_webhook_url=os.getenv("DEFAULT_ALERT_WEBHOOK_URL", ""),
        )

    @property
    def llm_enabled(self) -> bool:
        return bool(self.groq_api_key)

    @property
    def llm_model_name(self) -> str:
        return self.groq_model if self.groq_api_key else "fallback"