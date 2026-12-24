"""The two apps that can run the chat model, and the models JMO offers to install."""

from dataclasses import dataclass

from jmo.agent import lmstudio_client, ollama_client
from jmo.agent.lmstudio_client import LMStudioClient
from jmo.agent.ollama_client import OllamaClient

APPS = {"lmstudio": "LM Studio", "ollama": "Ollama"}
ADDRESSES = {"lmstudio": lmstudio_client.DEFAULT_URL, "ollama": ollama_client.DEFAULT_BASE_URL}
WEBSITES = {"lmstudio": "https://lmstudio.ai/models", "ollama": "https://ollama.com/search?c=tools"}


@dataclass(frozen=True)
class Offer:
    label: str
    names: dict[str, str]  # app -> what it calls this model
    gigabytes: dict[str, float]

    @classmethod
    def of(cls, label, lmstudio, size, ollama, ollama_size) -> "Offer":
        return cls(label, {"lmstudio": lmstudio, "ollama": ollama},
                   {"lmstudio": size, "ollama": ollama_size})


# Neither app can list everything it offers, so this is a hand-picked start: models that can use
# tools, checked in both catalogs in December 2026.
OFFERS = (
    Offer.of("Gemma 4 12B (JMO is tested with it)", "google/gemma-4-12b-qat", 7.2,
             "gemma4:12b", 8.0),
    Offer.of("Granite 4.1 3B", "ibm/granite-4.1-3b", 2.1, "granite4.1:3b", 2.1),
    Offer.of("Qwen 3.5 4B", "qwen/qwen3.5-4b", 3.8, "qwen3.5:4b", 3.3),
    Offer.of("Gemma 4 E2B", "google/gemma-4-e2b-qat", 4.2, "gemma4:e2b", 4.6),
    Offer.of("Granite 4.1 8B", "ibm/granite-4.1-8b", 5.3, "granite4.1:8b", 5.3),
    Offer.of("Gemma 4 E4B", "google/gemma-4-e4b-qat", 5.9, "gemma4:e4b", 6.6),
    Offer.of("Qwen 3.5 9B", "qwen/qwen3.5-9b", 6.6, "qwen3.5:9b", 6.6),
    Offer.of("Ministral 3 8B", "mistralai/ministral-3-8b", 6.6, "ministral-3:8b", 6.0),
    Offer.of("GPT-OSS 20B", "openai/gpt-oss-20b", 12.0, "gpt-oss:20b", 13.8),
    Offer.of("Qwen 3.8 27B", "qwen/qwen3.8-27b", 16.1, "qwen3.8:27b", 17.7),
)


def make_client(app: str, url: str, model: str = ""):
    """Raises ValueError for a bad address."""
    if app == "ollama":
        return OllamaClient(url, model)
    return LMStudioClient(url, model)


class AIClient:
    """The client for the chosen app. The agent keeps this one while the user switches apps."""

    def __init__(self, app: str, url: str, model: str = ""):
        self.use(app, url, model)

    def use(self, app: str, url: str, model: str = "") -> None:
        self.now = make_client(app, url, model)

    @property
    def model(self) -> str:
        return self.now.model

    @model.setter
    def model(self, name: str) -> None:
        self.now.model = name

    def list_models(self) -> list[str]:
        return self.now.list_models()

    def chat(self, messages, tools=None, cancel=None):
        return self.now.chat(messages, tools, cancel)

    def install(self, name: str, report, cancel) -> None:
        self.now.install(name, report, cancel)
