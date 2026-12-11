"""从环境或指定配置文件读取连接参数，不将凭据写入报告。"""
from dataclasses import dataclass, field
import os
from pathlib import Path
import shlex
from urllib.parse import urlparse


class ConfigError(ValueError):
    pass


def read_env(path: Path) -> dict[str, str]:
    if not path.is_file():
        raise ConfigError('指定的模型配置文件不存在')
    values = {}
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        text = line.strip()
        if not text or text.startswith('#'):
            continue
        if text.startswith('export '):
            text = text[7:].lstrip()
        name, sep, value = text.partition('=')
        name = name.strip()
        if name not in {
            'DEEPSEEK_API_KEY', 'DEEPSEEK_MODEL', 'DEEPSEEK_BASE_URL',
            'LLM_API_KEY', 'LLM_MODEL', 'LLM_BASE_URL',
            'OPENAI_API_KEY', 'OPENAI_MODEL', 'OPENAI_BASE_URL',
        }:
            continue
        if not sep:
            raise ConfigError(f'配置文件第{number}行缺少等号')
        try:
            parts = shlex.split(value, comments=True, posix=True)
        except ValueError:
            raise ConfigError(f'配置文件第{number}行格式错误') from None
        if len(parts) > 1:
            raise ConfigError(f'配置文件第{number}行含未加引号的空格')
        values[name] = parts[0] if parts else ''
    return values


@dataclass(frozen=True)
class ModelConfig:
    api_key: str = field(repr=False)
    model: str
    base_url: str
    config_source: str

    @property
    def ready(self):
        return bool(self.api_key and self.model)

    def public(self):
        return dict(model=self.model, base_url=self.base_url,
                    config_source=self.config_source, key_configured=bool(self.api_key))


def load_config(path: Path | None = None) -> ModelConfig:
    default_env = Path(__file__).resolve().parent.parent / '.env'
    chosen = path if path is not None else (default_env if default_env.is_file() else None)
    values = read_env(chosen) if chosen else {}
    source = str(chosen.resolve()) if chosen else '环境变量'
    def setting(*names, default=''):
        for name in names:
            val = os.environ.get(name, values.get(name, '')).strip()
            if val:
                return val
        return default
    config = ModelConfig(
        setting('DEEPSEEK_API_KEY', 'LLM_API_KEY', 'OPENAI_API_KEY'),
        setting('DEEPSEEK_MODEL', 'LLM_MODEL', 'OPENAI_MODEL'),
        setting('DEEPSEEK_BASE_URL', 'LLM_BASE_URL', 'OPENAI_BASE_URL', default='https://api.deepseek.com').rstrip('/'),
        source,
    )
    parsed = urlparse(config.base_url)
    if (parsed.scheme != 'https' or not parsed.hostname
        or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ConfigError('模型接口地址必须为有效的 HTTPS 地址')
    return config


def save_env_config(path: Path, *, api_key: str, model: str, base_url: str) -> ModelConfig:
    cleaned_url = (base_url or 'https://api.deepseek.com').strip().rstrip('/')
    parsed = urlparse(cleaned_url)
    if (parsed.scheme != 'https' or not parsed.hostname
        or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ConfigError('模型接口地址必须为有效的 HTTPS 地址')
    cleaned_model = (model or 'deepseek-flash').strip()
    cleaned_key = (api_key or '').strip()
    if not cleaned_key:
        raise ConfigError('请填写 API 密钥')
    lines = [
        '# 本地模型连接配置（仅保存在本机，不上传页面或记录）',
        f'DEEPSEEK_API_KEY={shlex.quote(cleaned_key)}',
        f'DEEPSEEK_MODEL={shlex.quote(cleaned_model)}',
        f'DEEPSEEK_BASE_URL={shlex.quote(cleaned_url)}',
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return load_config(path)

