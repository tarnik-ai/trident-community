"""Terminal text only. Keep evaluator records and benchmark inputs language independent."""
import argparse
import json
import locale
import os
from pathlib import Path
import re
import sys
import urllib.error

LANGS = ('zh-Hans', 'zh-Hant', 'en', 'ja', 'ko')
_language = 'zh-Hans'


def default_language():
    name = (os.getenv('LC_ALL') or os.getenv('LC_MESSAGES') or os.getenv('LANG')
            or locale.getlocale()[0] or '')
    parts = name.lower().split('.')[0].split('@')[0].replace('_', '-').split('-')
    if parts[0] != 'zh':
        return 'en'
    if 'hans' in parts:
        return 'zh-Hans'
    return 'zh-Hant' if {'hant', 'hk', 'tw', 'mo'}.intersection(parts) else 'zh-Hans'


def select_language(interactive=False):
    global _language
    preferred = os.getenv('TRIDENT_LANG')
    _language = preferred if preferred in LANGS else default_language()
    probe = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    probe.add_argument('--lang', nargs='?')
    args, _ = probe.parse_known_args()
    if args.lang in LANGS:
        _language = args.lang
    if (interactive and sys.stdin.isatty() and (len(sys.argv) == 1 or '--wizard' in sys.argv)
            and not any(x in ('--batch', '--help', '-h', '--version', '--describe') for x in sys.argv[1:])):
        print(tr('请选择语言'))
        while True:
            try:
                answer = input('1 简体中文 / 2 繁體中文 / 3 English / 4 日本語 / 5 한국어 '
                               + tr('按回车使用默认值 {}').format(LANGS.index(_language) + 1) + ' > ').strip()
            except EOFError:
                break
            if not answer:
                break
            if answer in LANGS:
                _language = answer
                break
            if answer in ('1', '2', '3', '4', '5'):
                _language = LANGS[int(answer) - 1]
                break
            print(tr('请选择 1–5'))
    os.environ['TRIDENT_LANG'] = _language
    if args.lang not in LANGS and preferred not in LANGS and ('--batch' in sys.argv or not sys.stdin.isatty()):
        # Unattended reports choose the reader's language when opened.
        os.environ.pop('TRIDENT_LANG', None)


def tr(text):
    if not isinstance(text, str):
        return text
    if _language == 'zh-Hans':
        return text
    row = _messages.get(text)
    return row[LANGS.index(_language) - 1] if row else text


def completion(reason, inputs, outputs, elapsed):
    status = {'stop': '正常完成', 'length': '达到输出上限', 'tool_calls': '工具调用完成',
              'function_call': '工具调用完成'}.get(reason, '未知')
    return tr('{}, 输入/输出{}/{} tokens 本次耗时{:.1f}秒').format(tr(status), inputs, outputs, elapsed)


def paper_name(paper):
    tier, _, edition = paper.partition('-')
    names = {'quick': '快测', 'standard': '标准', 'extended': '扩展', 'ultimate': '烤机'}
    return tr(names[tier]) + ' ' + edition if tier in names else paper


def error_text(error):
    if isinstance(error, EOFError):
        return tr('输入已结束')
    if isinstance(error, OSError) and error.filename:
        for kind, message in ((FileNotFoundError, '找不到文件或目录'), (PermissionError, '访问被拒绝'),
                              (IsADirectoryError, '路径指向目录'), (FileExistsError, '文件已存在')):
            if isinstance(error, kind):
                return f'{tr(message)}: {error.filename}'
    if isinstance(error, (ConnectionError, TimeoutError, urllib.error.URLError)):
        return tr('无法访问网络，请检查连接和服务地址。')
    if isinstance(error, OSError):
        return tr('文件操作失败，请检查目录权限和剩余空间。')
    text = str(error)
    if text == 'invalid prompt count':
        return tr('输入 token 数无效，请检查模型服务的用量统计。')
    if text in ('invalid usage', 'invalid token count') or re.fullmatch(
            r'invalid (phases|timed_tokens|untimed_tokens|injected_tokens|reprefill_ms|timing_complete)', text):
        return tr('模型返回的计时或用量无效，请检查推理服务。')
    if text in ('Invalid station code', 'TRIDENT_STATION_CODE required'):
        return tr('请检查评分站授权码（TRIDENT_STATION_CODE）。')
    if text in ('Invalid session', 'Station response too large', 'Incompatible station',
                'Incompatible speed workload', 'Unexpected instruction', 'Unsupported tools',
                'Unsupported tool selection') or text.startswith('Invalid '):
        return tr('评分站返回的数据无效，请检查站点地址或更新脚本。')
    text = {'empty completion': '模型响应为空', 'cache counts do not match usage': '缓存计数与用量不符',
            'invalid cache count': '缓存计数无效'}.get(text, text)
    if text in _messages:
        return tr(text)
    for pattern, template in (
        (r'无效的 SSE ([a-z_]+)', '无效的 SSE {}'),
        (r'(\S+) 实际请求超出配置窗口，请检查分词器和服务上下文', '{} 实际请求超出配置窗口，请检查分词器和服务上下文'),
        (r'(\S+) 重测输入 token 数不一致', '{} 重测输入 token 数不一致'),
        (r'评分容器退出 (-?\d+)，见 (.+)', '评分容器退出 {}，见 {}'),
        (r'(\S+) 样本不完整', '{} 样本不完整'), (r'(\S+) API 失败', '{} API 失败'),
        (r'invalid literal for int\(\) with base 10: (.+)', '无效整数 {}'),
    ):
        if match := re.fullmatch(pattern, text):
            return tr(template).format(*match.groups())
    return tr(text)


class HelpFormatter(argparse.ArgumentDefaultsHelpFormatter):
    def _get_help_string(self, action):
        if action.default in (None, ''):
            return action.help
        if isinstance(action.default, bool):
            return action.help + ' (' + tr('默认值') + ': ' + tr('开' if action.default else '关') + ')'
        return super()._get_help_string(action)


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._positionals.title = tr('位置参数')
        self._optionals.title = tr('选项')
        self.add_argument('--lang', choices=LANGS, default=_language, help='界面语言')

    def add_argument(self, *args, **kwargs):
        if kwargs.get('action') == 'help':
            kwargs['help'] = tr('显示帮助并退出')
        elif kwargs.get('action') == 'version':
            kwargs['help'] = tr('显示版本并退出')
        elif 'help' in kwargs:
            kwargs['help'] = tr(kwargs['help'])
        elif args and args[0] in _option_help:
            kwargs['help'] = tr(_option_help[args[0]])
        return super().add_argument(*args, **kwargs)

    def format_help(self):
        help_text = super().format_help().replace('usage: ', tr('用法') + ': ', 1)
        return help_text.replace('(default:', '(' + tr('默认值') + ':')

    def error(self, message):
        # argparse supplies already formatted diagnostics. Preserve option names and user values.
        if message.startswith('argument --context: ') and '32K' in message:
            message = message.removeprefix('argument --context: ')
        for pattern, key in (
            (r'argument (.*?): not allowed with argument (.*)', '不能同时使用 {} 和 {}'),
            (r'argument (.*?): invalid choice: (.*?) \(choose from (.*)\)', '参数 {} 的值 {} 无效，可选 {}'),
            (r'argument (.*?): invalid int value: (.*)', '参数 {} 需要整数，收到 {}'),
            (r'argument (.*?): expected one argument', '参数 {} 需要一个值'),
            (r'unrecognized arguments: (.*)', '无法识别的参数 {}'),
            (r'the following arguments are required: (.*)', '缺少必填参数 {}'),
        ):
            if match := re.fullmatch(pattern, message):
                message = tr(key).format(*match.groups())
                break
        usage = '' if '--wizard' in sys.argv or len(sys.argv) == 1 else self.format_usage().replace('usage: ', tr('用法') + ': ', 1)
        self.exit(2, f'{usage}{self.prog}: {tr("错误")}: {tr(message)}\n')


_option_help = {
    '--owner': '提交者', '--label': '本次标签', '--engine': '引擎及版本', '--gpu': '显卡及数量',
    '--quant': '量化', '--notes': '备注', '--rounds': '测速轮数：1 标准（默认）、2 消抖动、3 压测',
    '--ability-rounds': '能力轮数：1 标准（默认）、2 消抖动、3 压测',
}
_messages = json.loads(Path(__file__).with_name('messages.json').read_bytes())
