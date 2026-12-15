"""从环境或指定配置文件读取连接参数，不将凭据写入报告。"""
from dataclasses import dataclass, field
import os
from pathlib import Path
import shlex
from urllib.parse import urlparse


class ConfigError(ValueError):
    pass


PROVIDER_SPECS = {
    'deepseek': {
        'api_key': 'DEEPSEEK_API_KEY',
        'model': 'DEEPSEEK_MODEL',
        'base_url': 'DEEPSEEK_BASE_URL',
        'default_base_url': 'https://api.deepseek.com',
    },
    'llm': {
        'api_key': 'LLM_API_KEY',
        'model': 'LLM_MODEL',
        'base_url': 'LLM_BASE_URL',
        'default_base_url': '',
    },
    'openai': {
        'api_key': 'OPENAI_API_KEY',
        'model': 'OPENAI_MODEL',
        'base_url': 'OPENAI_BASE_URL',
        'default_base_url': 'https://api.openai.com/v1',
    },
}

ALLOWED_ENV_KEYS = {
    'LLM_PROVIDER',
    *(key for spec in PROVIDER_SPECS.values() for key in (spec['api_key'], spec['model'], spec['base_url'])),
}


def is_valid_https_base_url(url: str) -> bool:
    cleaned = (url or '').strip().rstrip('/')
    if not cleaned:
        return False
    parsed = urlparse(cleaned)
    return bool(
        parsed.scheme == 'https'
        and parsed.hostname
        and not parsed.username
        and not parsed.password
        and not parsed.query
        and not parsed.fragment
    )


def validate_https_base_url(url: str) -> str:
    cleaned = (url or '').strip().rstrip('/')
    if not is_valid_https_base_url(cleaned):
        raise ConfigError('模型接口地址必须为有效的 HTTPS 地址')
    return cleaned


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
        if name not in ALLOWED_ENV_KEYS:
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
    provider: str = ''

    @property
    def ready(self):
        return bool(
            (self.api_key or '').strip()
            and (self.model or '').strip()
            and is_valid_https_base_url(self.base_url)
        )

    def public(self):
        return dict(
            model=self.model,
            base_url=self.base_url,
            config_source=self.config_source,
            key_configured=bool((self.api_key or '').strip()),
            provider=self.provider,
        )


def diagnose_config_error(config: ModelConfig) -> str:
    """返回不含密钥的配置缺失或格式错误诊断；配置可用时返回空字符串。"""
    spec = PROVIDER_SPECS.get(config.provider)
    key_name = spec['api_key'] if spec else 'API 密钥'
    model_name = spec['model'] if spec else '模型名称'
    url_name = spec['base_url'] if spec else '模型接口地址'
    prefix = f'供应商 {config.provider} ' if config.provider else ''

    missing = []
    if not (config.api_key or '').strip():
        missing.append(key_name)
    if not (config.model or '').strip():
        missing.append(model_name)
    cleaned_url = (config.base_url or '').strip().rstrip('/')
    if not cleaned_url:
        missing.append(url_name)
    if missing:
        return f'{prefix}配置不完整，缺少：{"、".join(missing)}'
    if not is_valid_https_base_url(cleaned_url):
        return f'{prefix}模型接口地址（{url_name}）必须为有效的 HTTPS 地址'
    return ''


def load_config(path: Path | None = None) -> ModelConfig:
    default_env = Path(__file__).resolve().parent.parent / '.env'
    chosen = path if path is not None else (default_env if default_env.is_file() else None)
    values = read_env(chosen) if chosen else {}
    source = str(chosen.resolve()) if chosen else '环境变量'

    def raw_setting(name: str) -> str:
        return os.environ.get(name, values.get(name, '')).strip()

    explicit_provider = raw_setting('LLM_PROVIDER').lower()
    if explicit_provider and explicit_provider not in PROVIDER_SPECS:
        allowed = ', '.join(PROVIDER_SPECS)
        raise ConfigError(f'无效的模型供应商 LLM_PROVIDER={explicit_provider!r}，可选值：{allowed}')

    groups = {
        name: {
            'api_key': raw_setting(spec['api_key']),
            'model': raw_setting(spec['model']),
            'base_url': raw_setting(spec['base_url']),
        }
        for name, spec in PROVIDER_SPECS.items()
    }

    if explicit_provider:
        provider = explicit_provider
    else:
        keyed = [name for name, group in groups.items() if group['api_key']]
        if len(keyed) > 1:
            providers_text = '、'.join(keyed)
            raise ConfigError(
                f'检测到多个模型供应商同时配置了 API 密钥（{providers_text}），请仅保留一组密钥或设置 LLM_PROVIDER 指定供应商'
            )
        if len(keyed) == 1:
            provider = keyed[0]
        else:
            configured = [name for name, group in groups.items() if group['model'] or group['base_url']]
            if len(configured) == 1:
                provider = configured[0]
            else:
                return ModelConfig('', '', '', source, provider='')

    spec = PROVIDER_SPECS[provider]
    group = groups[provider]
    api_key = group['api_key']
    model = group['model']
    raw_base_url = group['base_url'] or spec['default_base_url']

    if raw_base_url:
        base_url = validate_https_base_url(raw_base_url)
    elif api_key:
        raise ConfigError(f"已配置 {spec['api_key']}，但缺少对应的 {spec['base_url']}（必须为有效的 HTTPS 地址）")
    elif explicit_provider and model:
        raise ConfigError(f"已指定供应商 {provider}，但缺少对应的 {spec['base_url']}（必须为有效的 HTTPS 地址）")
    else:
        base_url = ''

    return ModelConfig(api_key, model, base_url, source, provider=provider)


def save_env_config(path: Path, *, api_key: str, model: str, base_url: str) -> ModelConfig:
    cleaned_url = validate_https_base_url(base_url or 'https://api.deepseek.com')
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

