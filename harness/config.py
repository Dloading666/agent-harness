from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_PROTOCOLS = ("responses", "chat_completions")
PROTOCOL_ALIASES = {
    "responses": "responses",
    "response": "responses",
    "responses_api": "responses",
    "chat": "chat_completions",
    "chat_completions": "chat_completions",
    "openai": "chat_completions",
}


def _env(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else default


def load_dotenv() -> None:
    """Load KEY=VALUE pairs from a local .env without overriding the process environment."""
    roots = [Path.cwd(), Path(__file__).resolve().parents[1]]
    seen: set[Path] = set()
    for root in roots:
        path = (root / ".env").resolve()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'").strip('"')
            if key and key not in os.environ:
                os.environ[key] = value


def config_candidates(explicit: Path | None = None) -> list[Path]:
    paths: list[Path] = []
    if explicit is not None:
        paths.append(explicit.expanduser())
    env_path = _env("HARNESS_CONFIG")
    if env_path:
        paths.append(Path(env_path).expanduser())
    paths.extend(
        [
            Path.cwd() / "harness.toml",
            Path(__file__).resolve().parents[1] / "harness.toml",
            Path.home() / ".harness" / "config.toml",
        ]
    )
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        resolved = path.resolve()
        if resolved not in seen:
            unique.append(resolved)
            seen.add(resolved)
    return unique


def find_config_file(explicit: Path | None = None) -> Path | None:
    if explicit is not None:
        path = explicit.expanduser().resolve()
        if not path.is_file():
            raise RuntimeError(f"配置文件不存在: {path}")
        return path
    for path in config_candidates():
        if path.is_file():
            return path
    return None


def read_config_file(path: Path) -> dict:
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    if not isinstance(data, dict):
        raise RuntimeError(f"配置文件格式无效: {path}")
    return data


def normalize_protocol(value: str) -> str:
    key = value.strip().lower().replace("-", "_")
    protocol = PROTOCOL_ALIASES.get(key)
    if protocol is None:
        supported = ", ".join(SUPPORTED_PROTOCOLS)
        raise RuntimeError(f"不支持的协议 {value!r}。可选: {supported}")
    return protocol


def _pick(*values: str, default: str = "") -> str:
    for value in values:
        if value and str(value).strip():
            return str(value).strip()
    return default


@dataclass(frozen=True)
class Settings:
    api_key: str
    protocol: str
    base_url: str
    model: str
    reasoning_effort: str
    max_steps: int
    max_history_turns: int
    keep_history_turns: int
    data_dir: Path
    workspace: Path
    stream: bool
    request_timeout: int
    tool_retries: int = 2
    max_context_tokens: int = 24000
    user_id: str = "local"
    config_path: Path | None = None

    @classmethod
    def load(
        cls,
        *,
        stream: bool | None = None,
        workspace: Path | None = None,
        config_path: Path | None = None,
    ) -> "Settings":
        preexisting = set(os.environ)
        load_dotenv()
        path = find_config_file(config_path)
        file_data = read_config_file(path) if path else {}
        model_section = file_data.get("model") if isinstance(file_data.get("model"), dict) else file_data
        runtime_section = file_data.get("runtime") if isinstance(file_data.get("runtime"), dict) else {}

        def process_env(*names: str) -> str:
            for name in names:
                if name in preexisting:
                    value = _env(name)
                    if value:
                        return value
            return ""

        def dotenv_env(*names: str) -> str:
            for name in names:
                if name not in preexisting:
                    value = _env(name)
                    if value:
                        return value
            return ""

        protocol = normalize_protocol(
            _pick(
                process_env("HARNESS_PROTOCOL", "DEEPSEEK_PROTOCOL"),
                str(model_section.get("protocol") or ""),
                dotenv_env("HARNESS_PROTOCOL", "DEEPSEEK_PROTOCOL"),
                default="responses",
            )
        )
        data_dir = Path(
            _pick(
                process_env("HARNESS_HOME"),
                str(runtime_section.get("home") or ""),
                dotenv_env("HARNESS_HOME"),
                default=str(Path.cwd() / ".harness"),
            )
        ).expanduser()
        return cls(
            api_key=_pick(
                process_env("HARNESS_API_KEY", "DEEPSEEK_API_KEY"),
                str(model_section.get("api_key") or ""),
                dotenv_env("HARNESS_API_KEY", "DEEPSEEK_API_KEY"),
            ),
            protocol=protocol,
            base_url=_pick(
                process_env("HARNESS_BASE_URL", "DEEPSEEK_BASE_URL"),
                str(model_section.get("base_url") or ""),
                dotenv_env("HARNESS_BASE_URL", "DEEPSEEK_BASE_URL"),
                default="https://api.deepseek.com",
            ).rstrip("/"),
            model=_pick(
                process_env("HARNESS_MODEL", "DEEPSEEK_MODEL"),
                str(model_section.get("name") or model_section.get("model") or ""),
                dotenv_env("HARNESS_MODEL", "DEEPSEEK_MODEL"),
                default="deepseek-flash",
            ),
            reasoning_effort=_pick(
                process_env("HARNESS_REASONING"),
                str(model_section.get("reasoning") or ""),
                dotenv_env("HARNESS_REASONING"),
                default="high",
            ),
            max_steps=int(
                _pick(
                    process_env("HARNESS_MAX_STEPS"),
                    str(runtime_section.get("max_steps") or ""),
                    dotenv_env("HARNESS_MAX_STEPS"),
                    default="8",
                )
            ),
            max_history_turns=int(
                _pick(
                    process_env("HARNESS_MAX_TURNS"),
                    str(runtime_section.get("max_history_turns") or ""),
                    dotenv_env("HARNESS_MAX_TURNS"),
                    default="12",
                )
            ),
            keep_history_turns=int(
                _pick(
                    process_env("HARNESS_KEEP_TURNS"),
                    str(runtime_section.get("keep_history_turns") or ""),
                    dotenv_env("HARNESS_KEEP_TURNS"),
                    default="6",
                )
            ),
            data_dir=data_dir,
            workspace=(workspace or Path.cwd()).resolve(),
            stream=True if stream is None else stream,
            request_timeout=int(
                _pick(
                    process_env("HARNESS_TIMEOUT"),
                    str(runtime_section.get("timeout") or ""),
                    dotenv_env("HARNESS_TIMEOUT"),
                    default="120",
                )
            ),
            tool_retries=max(
                0,
                int(
                    _pick(
                        process_env("HARNESS_TOOL_RETRIES"),
                        str(runtime_section.get("tool_retries") or ""),
                        dotenv_env("HARNESS_TOOL_RETRIES"),
                        default="2",
                    )
                ),
            ),
            max_context_tokens=max(
                1000,
                int(
                    _pick(
                        process_env("HARNESS_MAX_CONTEXT_TOKENS"),
                        str(runtime_section.get("max_context_tokens") or ""),
                        dotenv_env("HARNESS_MAX_CONTEXT_TOKENS"),
                        default="24000",
                    )
                ),
            ),
            user_id=_pick(
                process_env("HARNESS_USER"),
                str(runtime_section.get("user_id") or ""),
                dotenv_env("HARNESS_USER"),
                default="local",
            ),
            config_path=path,
        )

    def require_api_key(self) -> str:
        if not self.api_key:
            location = str(self.config_path) if self.config_path else "harness.toml"
            raise RuntimeError(
                f"未找到 API key。请在 {location} 里填写 api_key，"
                "或设置环境变量 HARNESS_API_KEY / DEEPSEEK_API_KEY。不要把密钥提交到 Git。"
            )
        return self.api_key
