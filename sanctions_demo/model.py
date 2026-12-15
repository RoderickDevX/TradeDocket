"""统一模型入口：连接检查与角色生成共用官方接口。"""
import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPSHandler, HTTPRedirectHandler
from .config import ModelConfig, diagnose_config_error


class ModelError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class DeepSeekClient:
    def __init__(self, config: ModelConfig, timeout=45):
        self.config = config
        self.timeout = timeout
        context = ssl.create_default_context()
        try:
            import certifi
            context.load_verify_locations(certifi.where())
        except ImportError:
            pass
        self.opener = build_opener(HTTPSHandler(context=context), NoRedirect())

    def _request(self, endpoint, payload=None):
        config_error = diagnose_config_error(self.config)
        if config_error:
            raise ModelError(config_error)
        base_url = self.config.base_url.strip().rstrip('/')
        request = Request(base_url + endpoint,
                          data=None if payload is None else json.dumps(payload, ensure_ascii=False).encode(),
                          headers={'Authorization': 'Bearer ' + self.config.api_key.strip(),
                                   'Content-Type': 'application/json', 'Accept': 'application/json'},
                          method='GET' if payload is None else 'POST')
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                body = response.read(2_000_000)
        except HTTPError as e:
            reason = {401: '访问凭据未被接受', 402: '账户额度不足', 403: '访问被拒绝',
                      404: '模型或接口不存在', 429: '请求受到限流'}.get(e.code, '模型服务返回错误')
            raise ModelError(f'{reason}，HTTP {e.code}') from None
        except (URLError, TimeoutError, OSError):
            raise ModelError('网络连接或证书验证失败，或请求等待超时；本次没有生成有效记录') from None
        try:
            return json.loads(body)
        except (ValueError, UnicodeError):
            raise ModelError('模型服务返回了无法解析的数据') from None

    def available_models(self):
        data = self._request('/models')
        try:
            return [item['id'] for item in data['data'] if isinstance(item['id'], str)]
        except (KeyError, TypeError):
            raise ModelError('模型列表格式不符合预期') from None

    def _uses_deepseek_thinking(self, model_name: str | None = None) -> bool:
        target_url = (self.config.base_url or '').lower()
        target_model = (model_name or self.config.model or '').lower()
        return 'deepseek' in target_url or 'deepseek' in target_model

    def generate(self, payload):
        """保留服务返回，交由角色模块检查；对非 DeepSeek 的 OpenAI 兼容端点自动去除专有 thinking 字段。"""
        outgoing = dict(payload)
        if 'thinking' in outgoing and not self._uses_deepseek_thinking(outgoing.get('model')):
            outgoing.pop('thinking', None)
        return self._request('/chat/completions', outgoing)

    def connection_check(self):
        # 不是角色推演，只验证模型调用与JSON回答；不提交301历史资料。
        messages = [
            {'role': 'system', 'content': '你正在进行模型连接检查。只返回JSON对象，不添加其他文字。'},
            {'role': 'user', 'content': '请返回这个JSON对象：{"status":"ok","message":"模型连接正常"}。'},
        ]
        payload = dict(model=self.config.model, messages=messages, max_tokens=256,
                       temperature=0, response_format={'type': 'json_object'})
        if self._uses_deepseek_thinking():
            payload['thinking'] = {'type': 'disabled'}
        data = self._request('/chat/completions', payload)
        try:
            choice = data['choices'][0]
            content = choice['message']['content']
            finish_reason = choice.get('finish_reason')
            parsed = json.loads(content)
            if finish_reason != 'stop' or parsed != {'status': 'ok', 'message': '模型连接正常'}:
                raise ValueError('unexpected response')
        except (KeyError, IndexError, TypeError, ValueError):
            raise ModelError('已收到模型响应，但内容或结束状态未通过结构化检查') from None
        return dict(request=dict(model=self.config.model, messages=messages,
                                 max_output_tokens=256, temperature=0,
                                 thinking='disabled' if self._uses_deepseek_thinking() else None),
                    response=dict(id=data.get('id'), model=data.get('model'),
                                  content=content, parsed=parsed, finish_reason=finish_reason,
                                  usage=data.get('usage', {})))


OpenAICompatibleClient = DeepSeekClient
