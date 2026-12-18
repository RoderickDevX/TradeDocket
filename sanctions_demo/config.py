"""从环境或指定配置文件读取连接参数，不将凭据写入报告。"""
from dataclasses import dataclass, field
import ipaddress
import os
from pathlib import Path
import shlex
import socket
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


_BLOCKED_HOST_SUFFIXES = ('.localhost', '.local', '.localdomain', '.internal', '.home.arpa', '.lan')
_BLOCKED_HOST_EXACT = {'localhost', 'localhost.localdomain', 'metadata.google.internal', 'metadata'}


def _is_public_ip(raw_ip: str) -> bool:
    ip = ipaddress.ip_address(raw_ip)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def validate_public_https_base_url(url: str, *, resolve_dns: bool = True) -> str:
    """严格校验公网 BYOK 接口地址，防止 SSRF 指向本机、内网或云元数据地址。"""
    cleaned = validate_https_base_url(url)
    parsed = urlparse(cleaned)
    host = (parsed.hostname or '').strip().lower().rstrip('.')
    if not host:
        raise ConfigError('自定义模型接口地址缺少有效域名 / Custom API base URL must specify a valid host')
    if host in _BLOCKED_HOST_EXACT or any(host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES):
        raise ConfigError('自定义模型接口地址不允许指向本机或内网域名 / Custom API base URL cannot target local or internal hosts')

    try:
        ip_literal = ipaddress.ip_address(host)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if not _is_public_ip(str(ip_literal)):
            raise ConfigError('自定义模型接口地址不允许指向本机或私有网络 IP / Custom API base URL cannot target private or loopback IPs')
        return cleaned

    if '.' not in host:
        raise ConfigError('自定义模型接口地址必须使用公网域名 / Custom API base URL must use a public domain name')

    if resolve_dns:
        port = parsed.port or 443
        try:
            addr_infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            raise ConfigError('无法解析自定义模型接口域名，请检查接口地址拼写 / Could not resolve custom API host; please check the Base URL') from None
        if not addr_infos:
            raise ConfigError('无法解析自定义模型接口域名 / Could not resolve custom API host')
        for info in addr_infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            resolved_ip = sockaddr[0]
            try:
                if not _is_public_ip(resolved_ip):
                    raise ConfigError('自定义模型接口域名解析到了本机或内网地址，已拒绝连接 / Custom API host resolves to a non-public IP address')
            except ValueError:
                raise ConfigError('自定义模型接口解析结果无效 / Custom API host resolved to an invalid address') from None
    return cleaned


def build_ephemeral_byok_config(
    *,
    api_key: str,
    model: str,
    base_url: str,
    enforce_public_url: bool = True,
    resolve_dns: bool = True,
) -> 'ModelConfig':
    """构建仅存在于本次请求内存中的 BYOK 配置，绝不写入服务器磁盘。"""
    cleaned_key = (api_key or '').strip()
    cleaned_model = (model or '').strip()
    cleaned_url_raw = (base_url or '').strip() or 'https://api.deepseek.com'

    if not cleaned_key:
        raise ConfigError('请填写你的 API 密钥 / Please enter your API key')
    if any(ch in cleaned_key for ch in ('\r', '\n')):
        raise ConfigError('API 密钥格式无效 / Invalid API key format')
    if len(cleaned_key) > 512:
        raise ConfigError('API 密钥长度超出允许范围 / API key exceeds maximum length')
    if not cleaned_model:
        raise ConfigError('请填写模型名称（如 deepseek-chat、gpt-4o-mini）/ Please enter a model name')
    if any(ord(ch) < 32 for ch in cleaned_model) or len(cleaned_model) > 160:
        raise ConfigError('模型名称格式无效 / Invalid model name')

    cleaned_url = (
        validate_public_https_base_url(cleaned_url_raw, resolve_dns=resolve_dns)
        if enforce_public_url
        else validate_https_base_url(cleaned_url_raw)
    )
    lower_url = cleaned_url.lower()
    lower_model = cleaned_model.lower()
    if 'deepseek' in lower_url or 'deepseek' in lower_model:
        provider = 'deepseek'
    elif 'openai' in lower_url:
        provider = 'openai'
    else:
        provider = 'byok'
    return ModelConfig(
        api_key=cleaned_key,
        model=cleaned_model,
        base_url=cleaned_url,
        config_source='user_byok_header',
        provider=provider,
    )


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

