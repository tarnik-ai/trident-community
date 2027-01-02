"""Browserless Trident runner. Python 3.11+, no third-party runtime dependencies."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import getpass
import http.client
from http.cookies import SimpleCookie
import ipaddress
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from urllib.parse import urlencode
from pathlib import Path

from . import CLIENT_REVISION, __version__, client, probe, quick, public as website
from .probe import _http_json
from .terminal import Panel
from quick_v3.scripts.cli_i18n import HelpFormatter, Parser, _messages, error_text, paper_name, select_language, tr

_messages.update({
    '未配置平台地址（{}），结果仅保存在本机。': [
        '未設定平台位址（{}），結果只保留在本機。', 'No platform configured ({}). Results saved locally only.',
        'プラットフォーム未設定（{}）。結果はこの端末にのみ保存しました。', '플랫폼이 설정되지 않았습니다({}). 결과는 이 기기에만 저장됩니다.'],
    '平台地址无效，请在 {} 配置 HTTPS 地址或本机 HTTP 地址。结果文件保留在本机。': [
        '平台位址無效，請在 {} 設定 HTTPS 或本機 HTTP 位址。結果檔案保留在本機。',
        'Use HTTPS or loopback HTTP in {}. The result stays on this device.',
        '{} に HTTPS またはループバック HTTP のアドレスを設定してください。結果は端末に残ります。',
        '{}에 HTTPS 또는 루프백 HTTP 주소를 설정하세요. 결과는 이 기기에 남습니다.'],
    '评分站一次性授权码': ['評分站一次性授權碼', 'One-time station code', '採点サーバーのワンタイムコード', '채점 서버 일회용 코드'],
    '确认向评分站提交配置和后续作答？': ['向評分站提交設定與作答？', 'Send settings and answers to this station?', '設定と回答を送信しますか？', '설정과 답변을 전송할까요?'],
    '输入 V 查看将要上传的完整 JSON。': ['輸入 V 查看將要上傳的完整 JSON。', 'Enter V to inspect the exact JSON before upload.', 'V で送信前の JSON 全文を確認できます。', 'V를 입력해 전송할 JSON 전체를 확인하세요.'],
    '授权评分站地址，逐题提交作答与配置': ['授權評分站位址，逐題提交作答與設定', 'Trusted grading station origin for run settings and per-question answers', '設定と各回答を送る信頼済み採点サーバー', '설정과 각 답변을 보낼 신뢰하는 채점 서버'],
    '评分站将收到测试配置、逐题作答（可能含推理和工具调用）、用量及测速结果。': ['評分站將收到測試設定、逐題作答（可能含推理和工具呼叫）、用量及測速結果。', 'The station receives settings, answers (possibly reasoning and tool calls), usage and any speed results.', '採点サーバーに設定、各回答（推論やツール呼び出しを含む場合あり）、使用量と速度結果を送ります。', '채점 서버에 설정, 답변(추론 및 도구 호출 포함 가능), 사용량과 속도 결과를 전송합니다.'],
    '快测': ['快測', 'Quick', 'クイック', '빠른 테스트'],
    '标准': ['標準', 'Standard', '標準', '표준'],
    '扩展': ['擴展', 'Extended', '拡張', '확장'],
    '烤机': ['燒機', 'Ultimate', '耐久', '한계 테스트'],
    '向导需要交互终端。': ['精靈需要互動終端。', 'The wizard needs an interactive terminal.', '対話端末が必要です。', '대화형 터미널이 필요합니다.'],
    '开始测试？': ['開始測試？', 'Start the test?', 'テストを開始しますか？', '테스트를 시작할까요?'],
    '作答将逐题提交到评分站点': ['作答將逐題提交到評分站點', 'Each answer will be sent to the grading station', '回答は一問ずつ採点サイトに送信されます', '각 답변은 채점 서버로 전송됩니다'],
    '已收到投稿回执': ['已收到投稿回執', 'Submission receipt received', '送信の受領確認', '제출 확인 수신'],
    '7 天内打开任一链接即可认领本次测试。认领前请勿分享链接。': [
        '7 天內開啟任一連結即可認領本次測試。認領前請勿分享連結。',
        'Open either link within 7 days to claim this test. Keep both links private until you claim it.',
        '7 日以内にどちらかのリンクを開き、結果をアカウントに保存してください。保存するまでリンクを共有しないでください。',
        '7일 이내에 두 링크 중 하나를 열어 결과를 계정에 저장하세요. 저장하기 전에는 링크를 공유하지 마세요.'],
    '未检测到可用的答题接口。': ['未偵測到可用的答題介面。', 'No usable exam endpoint detected.', '利用可能な試験 API がありません。', '사용 가능한 시험 API를 찾지 못했습니다.'],
    '从断点继续': ['從斷點繼續', 'Resume from a checkpoint', 'チェックポイントから再開', '체크포인트에서 계속'],
    '用原命令加 {} 继续答题': ['用原命令加 {} 繼續答題', 'Resume the exam with the original command and {}', '元のコマンドに {} を追加して試験を再開', '원래 명령에 {} 추가하여 시험 재개'],
    '断点与当前测试配置不一致': ['斷點與目前測試設定不一致', 'Checkpoint does not match the current test settings', 'チェックポイントとテスト設定が異なります', '체크포인트와 현재 테스트 설정이 다릅니다'],
    '评分站连接中断，正在恢复': ['評分站連線中斷，正在恢復', 'Reconnecting to the grading station', '採点サイトに再接続しています', '채점 서버에 다시 연결 중입니다'],
    '测前测后配置不一致或无法核验，结果仅保存在本机。': ['測前測後設定不一致或無法核驗，結果僅儲存在本機。', 'Configuration changed or could not be checked. Results saved locally only.', '設定が変わったか確認できません。結果は端末にのみ保存しました。', '설정이 변경되었거나 확인되지 않았습니다. 결과는 로컬에만 저장됩니다.'],
    '评分站要求的生成参数': ['評分站要求的生成參數', 'Required station settings', '採点サイトの必須設定', '채점 서버의 필수 설정'],
    '交卷回执': ['交卷回執', 'Submission receipt', '提出記録', '제출 확인서'],
    '连接失败': ['連線失敗', 'Connection failed', '接続エラー', '연결 실패'],
    '测试取消': ['測試取消', 'Test cancelled', 'テスト中止', '테스트 취소'],
    '交互式测试向导': ['互動式測試精靈', 'Interactive test wizard', '対話式テストウィザード', '대화형 테스트 마법사'],
    '在终端直接运行进入测试向导。自动化测试可用 TRIDENT_API_KEY。': ['在終端直接執行進入測試精靈。自動化測試可用 TRIDENT_API_KEY。', 'Run without arguments in a terminal for guided testing. Use TRIDENT_API_KEY for automation.', '端末で引数なしで実行するとウィザードが開きます。自動実行には TRIDENT_API_KEY を使えます。', '터미널에서 인수 없이 실행하면 마법사가 열립니다. 자동화에는 TRIDENT_API_KEY를 사용하세요.'],
    '正在查找本机模型服务…': ['正在尋找本機模型服務…', 'Looking for local model services…', 'ローカルモデルサービスを検索中…', '로컬 모델 서비스 검색 중…'],
    '未发现本机模型服务。': ['未發現本機模型服務。', 'No local model services found.', 'ローカルモデルサービスが見つかりません。', '로컬 모델 서비스를 찾지 못했습니다.'],
    '手动输入地址': ['手動輸入位址', 'Enter an address manually', 'アドレスを手入力', '주소 직접 입력'],
    '模型服务地址或本机端口': ['模型服務位址或本機連接埠', 'Model endpoint or local port', 'モデルの接続先またはローカルポート', '모델 주소 또는 로컬 포트'],
    '可能需要认证，请核对地址': ['可能需要驗證，請核對位址', 'May require authentication, verify the address', '認証が必要な場合があります。接続先を確認してください', '인증이 필요할 수 있습니다. 주소를 확인하세요'],
    '未列出模型': ['未列出模型', 'No models listed', 'モデル一覧なし', '표시할 모델 없음'],
    '使用环境变量 TRIDENT_API_KEY？': ['使用環境變數 TRIDENT_API_KEY？', 'Use TRIDENT_API_KEY from the environment?', '環境変数 TRIDENT_API_KEY を使いますか？', '환경 변수 TRIDENT_API_KEY를 사용할까요?'],
    'API Key（显示为 *，回车跳过）': ['API Key（顯示為 *，按 Enter 略過）', 'API key (masked with *, Enter to skip)', 'API キー（* で表示、Enter でスキップ）', 'API 키 (*로 표시, Enter로 건너뛰기)'],
    '调整缓存、分块或设备信息？': ['調整快取、分塊或裝置資訊？', 'Edit cache, chunk size or device settings?', 'キャッシュ、分割サイズ、デバイス設定を変更しますか？', '캐시, 청크 크기 또는 장치 설정을 수정할까요?'],
    '署名（选填）': ['署名（選填）', 'Tester name (optional)', 'テスト担当者（任意）', '테스터 이름(선택)'],
    '输入无效，请重试。': ['輸入無效，請重試。', 'Invalid input. Try again.', '入力が無効です。再入力してください。', '잘못된 입력입니다. 다시 시도하세요.'],
    'v5 试卷（仅限本机）': ['v5 試卷（僅限本機）', 'v5 paper (loopback only)', 'v5 試験（ローカル限定）', 'v5 시험지(로컬 전용)'],
    '可用模型：': ['可用模型：', 'Models:', '利用可能なモデル：', '사용 가능한 모델:'],
    '输入序号或模型 ID': ['輸入序號或模型 ID', 'Enter a number or model ID', '番号またはモデル ID を入力', '번호 또는 모델 ID 입력'],
    '请选择有效序号或输入模型 ID（也可使用 --model）。': ['請選擇有效序號或輸入模型 ID（也可使用 --model）。', 'Choose a valid number or enter a model ID (or use --model).', '有効な番号かモデル ID を入力するか、--model を指定してください。', '유효한 번호 또는 모델 ID를 입력하거나 --model을 사용하세요.'],
    '请求值': ['請求值', 'Requested', '指定値', '요청값'],
    '请检查上下文、槽位、轮数和冷却设置': ['請檢查上下文、槽位、輪數和冷卻設定', 'Check context, slots, rounds and cooldown settings', 'コンテキスト、スロット、回数、冷却設定を確認してください', '컨텍스트, 슬롯, 라운드 및 냉각 설정을 확인하세요'],
    '没有可用模型；请加载模型或使用 --model 指定安全的模型 ID。': ['沒有可用模型；請載入模型或使用 --model 指定安全的模型 ID。', 'No model available; load one or specify a safe ID with --model.', 'モデルがありません。モデルを読み込むか --model で安全な ID を指定してください。', '모델이 없습니다. 모델을 로드하거나 --model로 안전한 ID를 지정하세요.'],
    '多模型服务请用 --model 指定模型 ID。': ['多模型服務請用 --model 指定模型 ID。', 'Multiple models: specify an ID with --model.', '複数のモデルがあります。--model で ID を指定してください。', '모델이 여러 개입니다. --model로 ID를 지정하세요.'],
    '模型 ID 无效，请使用不含路径或密钥的模型别名。': ['模型 ID 無效，請使用不含路徑或密鑰的模型別名。', 'Invalid model ID; use an alias without a path or secret.', 'モデル ID が無効です。パスや秘密を含まない別名を使用してください。', '모델 ID가 잘못되었습니다. 경로나 비밀이 없는 별칭을 사용하세요.'],
    '模型服务认证失败或访问被拒绝；请检查 TRIDENT_API_KEY 和服务权限。': ['模型服務認證失敗或存取遭拒；請檢查 TRIDENT_API_KEY 和服務權限。', 'Model authentication failed or access was denied; check TRIDENT_API_KEY and service permissions.', '認証またはアクセスに失敗しました。TRIDENT_API_KEY と権限を確認してください。', '인증에 실패했거나 접근이 거부되었습니다. TRIDENT_API_KEY와 권한을 확인하세요.'],
    '无法读取模型列表；请检查模型服务地址、连接和模型加载状态。': ['無法讀取模型清單；請檢查模型服務位址、連線和模型載入狀態。', 'Cannot read models; check the service address, connection and model loading.', 'モデル一覧を取得できません。サービスのアドレス、接続とモデルの状態を確認してください。', '모델 목록을 읽을 수 없습니다. 서비스 주소, 연결 및 모델 로딩을 확인하세요.'],
    '配置字段不能包含路径或密钥。': ['設定欄位不能包含路徑或密鑰。', 'Configuration fields cannot contain paths or secrets.', '設定項目にパスや秘密を含めることはできません。', '설정 항목에 경로나 비밀을 포함할 수 없습니다.'],
    '测试配置': ['測試設定', 'Test configuration', 'テスト設定', '테스트 설정'],
    '自动探测': ['自動偵測', 'Detected', '検出値', '감지됨'],
    '实际使用': ['實際使用', 'In use', '使用値', '실제 사용'],
    '手工覆盖': ['手動覆蓋', 'Manual override', '手動指定', '수동 지정'],
    '未知': ['未知', 'Unknown', '不明', '알 수 없음'],
    '本机设备（不代表模型使用）': ['本機裝置（不代表模型使用）', 'Local devices (not necessarily used by model)', 'ローカルデバイス（モデルの使用を保証しません）', '로컬 장치 (모델 사용 여부 미확인)'],
    '模型上下文上限为 {}，低于测试设置 {}；请使用 --context 调整。': ['模型上下文上限為 {}，低於測試設定 {}；請用 --context 調整。', 'Model context limit {} is below test setting {}; adjust --context.', 'モデルの上限 {} は設定値 {} 未満です。--context を調整してください。', '모델 컨텍스트 한도 {}가 설정 {}보다 작습니다. --context를 조정하세요.'],
    '随机种子': ['隨機種子', 'Random seed', '乱数シード', '난수 시드'],
    '思考 token 预算': ['思考 token 預算', 'Thinking token budget', '思考トークン予算', '추론 토큰 한도'],
    '新卷含受限题源，仅限本机回环模型服务': ['試卷僅限本機回環模型服務', 'Licensed papers require a loopback model endpoint.',
                              '試験にはループバック接続が必要です', '시험에는 루프백 모델 주소가 필요합니다'],
    'v5 需要完整安装，由管理员安装授权题源和已验收试卷': [
        'v5 需要完整安裝，由管理員安裝授權題源和已驗收試卷',
        'v5 requires a full installation with operator-installed licensed sources and approved papers.',
        'v5 には完全版と管理者が用意した許諾済み問題と承認済み試験が必要です',
        'v5에는 전체 설치와 관리자가 설치한 라이선스 문제 및 승인된 시험지가 필요합니다'],
})

TIERS = ('quick', 'standard', 'extended', 'ultimate')
PAPERS = tuple(f'{name}-{edition}' for name in TIERS for edition in 'AB')
PLATFORM_URL_ENV = 'TRIDENT_PLATFORM_URL'
SUBMIT_KEY_ENV = 'TRIDENT_SUBMIT_KEY'


def _origin(value, station=False):
    if not value:
        return ''
    value = value.rstrip('/')
    url = quick._address(value + '/v1')
    if url.path != '/v1':
        raise ValueError('Expected a site origin')
    if url.scheme == 'http' and quick.remote(url):
        if not station or not any(ipaddress.ip_address(url.hostname) in ipaddress.ip_network(net)
                                  for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
            raise ValueError('HTTPS required')
    return value


def _confirm_upload(platform, raw, public=True):
    if not sys.stdin.isatty():
        return False
    print(f"Tarnik AI · {platform} · {tr('上传大小')} {len(raw) / 1024:.1f} KB")
    prompt = tr('是否上传并公开成绩？[Y/n] 按回车上传，输入 N 仅保存在本机，V 预览' if public else
                '是否向指定站点上传成绩？[y/N] 输入 Y 上传，按回车跳过，V 预览')
    while True:
        try:
            answer = input(prompt + ' > ').strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = 'n'
        if answer == 'v':
            print(raw.decode())
        elif answer in ('y', 'yes', '是', 'はい', '네') or (not answer and public):
            return True
        elif answer in ('', 'n', 'no', '否', 'いいえ', '아니요'):
            print(tr('已跳过上传；结果文件保留在本机。'))
            return False
        else:
            print(tr('输入无效，请重试。'))


def _diagnostic(stage, data, error):
    # Only fixed choices and numeric settings belong in a public issue draft.
    fields = {'Client': CLIENT_REVISION, 'Stage': stage, 'Error': type(error).__name__}
    if isinstance(error, urllib.error.HTTPError):
        fields['HTTP'] = error.code
    for key in ('mode', 'task', 'paper', 'area', 'message_policy', 'context', 'max_tokens', 'thinking_budget'):
        if data.get(key) is not None:
            fields[key] = data[key]
    body = '\n'.join(f'{name}: {value}' for name, value in fields.items())
    query = urlencode(dict(title=f'[CLI] {stage} · {type(error).__name__}', body=body))
    print(body, file=sys.stderr)
    print(tr('查看 GitHub 问题草稿（未发送）'), 'https://github.com/tarnik-ai/trident-community/issues/new?' + query,
          file=sys.stderr)


def _upload(document):
    """Upload only with explicit consent. Never raises."""
    platform = client.RUNNER_URL or os.environ.get(PLATFORM_URL_ENV, '').rstrip('/')
    if not platform:
        print(tr('未配置平台地址（{}），结果仅保存在本机。').format(PLATFORM_URL_ENV))
        return
    try:
        platform = _origin(platform, station=bool(client.RUNNER_URL))
    except ValueError:
        print(tr('平台地址无效，请在 {} 配置 HTTPS 地址或本机 HTTP 地址。结果文件保留在本机。').format(PLATFORM_URL_ENV))
        return
    key = '' if client.RUNNER_URL else os.environ.get(SUBMIT_KEY_ENV, '')
    public = not client.RUNNER_URL and not key and platform.startswith('https://')
    owner = document.get('trident', {}).get('owner', '')
    if public:
        # The anonymous importer discards private notes, raw GPU samples and host details.
        metadata = document['trident']['metadata']
        fields = (*probe.WEIGHT_FIELDS, *probe.BUILD_FIELDS, *probe.RUNTIME_FIELDS, 'engine_version', 'gpu_count',
                  'gpu_driver', 'kv', 'prefill', 'prefix_cache_slots', 'backend',
                  'gpu_power_limit_w', 'vram_gb', 'vram_per_gpu_gb')
        info = dict(owner=owner, metadata={k: metadata[k] for k in fields if k in metadata})
        document = dict(document, trident=info, notes='', runs=[dict(speed=r['speed']) for r in document['runs']])
    raw = json.dumps(dict(document=document, owner=owner), allow_nan=False).encode()
    url = platform + ('/api/v3/import' if public else '/api/v3/submit')
    if not _confirm_upload(platform, raw, public):
        return
    request = urllib.request.Request(url, raw, {'Content-Type': 'application/json'})
    if key:
        request.add_unredirected_header('X-Submit-Key', key)
    starting = public
    try:
        opener = website.Session(platform).opener
        if public:
            request.add_unredirected_header('X-Trident-Claim', '1')
            # A fresh anonymous session, scoped to this upload. Never use browser or account cookies.
            with opener.open(platform + '/', timeout=30) as page:
                name = '__Host-trident-export'
                cookies = [SimpleCookie(v) for v in page.headers.get_all('Set-Cookie', [])]
                session, = [c[name] for c in cookies if name in c]
                if not session['secure'] or session['domain'] or session['path'] != '/':
                    raise ValueError('Invalid session')
                request.add_unredirected_header('Cookie', session.OutputString(attrs=[]))
                request.add_unredirected_header('Origin', platform)
        starting = False
        with opener.open(request, timeout=30) as response:
            reply = probe.strict_json(response.read(65537))
        ids = reply['ids']
        if (not isinstance(ids, list) or len(ids) != 1 or not isinstance(ids[0], str)
                or not re.fullmatch('[a-zA-Z0-9_-]{1,128}', ids[0])):
            raise ValueError('Invalid receipt')
        print(tr('已收到投稿回执'), json.dumps(ids))
        if public:
            website.result_links(platform, 'speed', ids[0], reply)
    except urllib.error.HTTPError as error:
        _diagnostic('Speed upload', document, error)
        with error:
            if 300 <= error.code < 400:
                print(tr('已拒绝上传重定向（HTTP {}），请配置最终平台地址。结果文件保留在本机。').format(error.code))
                return
            print(tr('无法建立上传会话' if starting else '平台拒绝接收成绩'), f'(HTTP {error.code})')
            if error.code == 429:
                print(tr('请求受到限制，请稍后重试。'))
            elif public:
                print(tr('请检查网络或下载最新版脚本。结果已保存在本机，可在网站选择「导入 JSON」，无需重新测速。'))
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as error:
        _diagnostic('Speed upload', document, error)
        if starting:
            print(tr('无法建立上传会话'), tr('请检查网络或下载最新版脚本。结果已保存在本机，可在网站选择「导入 JSON」，无需重新测速。'))
        else:
            print(tr('上传结果未确认，请先在网站核对。文件已保存在本机。'))


def _local_endpoints():
    # Use loopback only, even when a model server listens on all interfaces.
    ports = (8080, 8000, 11434, 1234, 30000, 18086, 18000, 17880, 9931, 8888, 1337,
             8731, 8090, 1919, 8081, 8082, 18080, 8001, 9000, 5000)
    addresses = [f'127.0.0.1:{port}' for port in ports]
    try:
        output = subprocess.check_output(['ss', '-H', '-ltnp'], stderr=subprocess.DEVNULL,
                                         text=True, errors='replace', timeout=2)
    except (OSError, subprocess.SubprocessError):
        output = ''
    engines = re.compile(r'"(?:onecat|1cat|llama|ollama|vllm|sglang|tarnik|qwen|python|uvicorn|'
                         r'localai|lm[ -]?studio|mlx|litellm|kobold|text-generation|tabbyapi)', re.I)
    for line in output.splitlines():
        columns = line.split(maxsplit=6)
        if len(columns) < 6:
            continue
        host, _, port = columns[3].rpartition(':')
        if not port.isdecimal() or (int(port) not in ports and not engines.search(line)):
            continue
        if host in ('*', '0.0.0.0', '127.0.0.1'):
            addresses.append(f'127.0.0.1:{port}')
        elif host in ('[::]', '[::1]'):
            addresses.append(f'[::1]:{port}')
    return [f'http://{addr}/v1' for addr in dict.fromkeys(addresses)][:64]


def _model_ids(models, key=''):
    return [item['id'] for item in models if isinstance(item, dict) and isinstance(item.get('id'), str)
            and item['id'] and probe._model_id(item['id']) == item['id']
            and not (key and key in item['id'])]


def _candidate(base):
    status, _, body = probe._http_raw(base + '/models', '', timeout=.8)
    if status in (401, 403):
        return f'HTTP {status} · ' + tr('可能需要认证，请核对地址')
    if status == 200:
        try:
            doc = json.loads(body)
        except (ValueError, RecursionError):
            return
        if isinstance(doc, dict) and isinstance(doc.get('data'), list):
            ids = _model_ids(doc['data'])
            if ids or not doc['data'] or any(isinstance(m, dict) and 'id' in m for m in doc['data']):
                return ', '.join(ids[:3]) or tr('未列出模型')


def _hint(default):
    return tr('按回车使用默认值 {}').format(default) if default != '' else tr('按回车跳过')


def _tokens(value):
    value = value.strip().lower()
    if not re.fullmatch(r'[0-9]{1,8}k?', value):
        raise argparse.ArgumentTypeError(tr('上下文长度无效，请输入 32K 或 32768 这样的数值。'))
    return int(value[:-1]) * 1024 if value.endswith('k') else int(value)


def _size(value):
    return f'{value // 1024}K' if value % 1024 == 0 else str(value)


def _context(limit, requested):
    default = min(limit or 10_000_000, requested or limit or 2048)
    print(tr('测试上下文（2K–{}）').format(_size(limit)) if limit else tr('未探测到上下文。自动按 2048 测速，手动上限无法核验。'))
    hint = (tr('按回车使用引擎报告的最大上下文 {}，或输入自定义值').format(_size(limit))
            if limit == default else _hint(_size(default)))
    while True:
        try:
            value = _tokens(input(hint + ' > ').strip() or str(default))
            if 2048 <= value <= (limit or 10_000_000):
                return value
        except argparse.ArgumentTypeError:
            pass
        print(tr('输入无效，请重试。'))


def _number(label, default, choices):
    while True:
        answer = input(f'{tr(label)} · {_hint(default)} > ').strip() or str(default)
        if len(answer) <= 8 and answer.isdecimal() and int(answer) in choices:
            return int(answer)
        print(tr('输入无效，请重试。'))


def _confirm(label, default=False):
    while True:
        hint = tr('按回车开始，输入 N 取消') if label == '开始测试？' else _hint('Y' if default else 'N')
        answer = input(tr(label) + (' [Y/n] ' if default else ' [y/N] ') + hint + ' > ').strip().lower()
        if not answer:
            return default
        if answer in ('y', 'yes', '是', 'はい', '네'):
            return True
        if answer in ('n', 'no', '否', 'いいえ', '아니요'):
            return False
        print(tr('输入无效，请重试。'))


def _read_key(label='API Key（显示为 *，回车跳过）'):
    prompt = tr(label) + ' > '
    if sys.version_info >= (3, 14):
        return getpass.getpass(prompt, echo_char='*')

    # Python 3.11–3.13 lack getpass(echo_char=...). Disable echo before prompting.
    if os.name == 'nt':
        import msvcrt
    else:
        import termios
        import tty
        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        tty.setcbreak(fd)
    try:
        print(prompt, end='', file=sys.stderr, flush=True)
        key = []
        while True:
            char = msvcrt.getwch() if os.name == 'nt' else sys.stdin.read(1)
            if char in ('\r', '\n'):
                return ''.join(key)
            if char in ('', '\x04'):
                raise EOFError
            if char == '\x03':
                raise KeyboardInterrupt
            if char in ('\b', '\x7f'):
                if key:
                    key.pop()
                    print('\b \b', end='', file=sys.stderr, flush=True)
            elif char.isprintable():
                key.append(char)
                print('*', end='', file=sys.stderr, flush=True)
    finally:
        if os.name != 'nt':
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        print(file=sys.stderr)


def _choose_endpoint():
    print(tr('正在查找本机模型服务…'), flush=True)
    bases = _local_endpoints()
    with ThreadPoolExecutor(max_workers=12) as pool:
        found = [(base, info) for base, info in zip(bases, pool.map(_candidate, bases)) if info]
    if found:
        found.sort(key=lambda item: item[1].startswith('HTTP '))
        for i, (base, info) in enumerate(found, 1):
            print(f'  {i}. {base} · {info}')
        print('  0. ' + tr('手动输入地址'))
        index = _number('本机或 HTTPS 模型服务', 1, range(len(found) + 1))
        if index:
            return found[index - 1][0]
    else:
        print(tr('未发现本机模型服务。'))
    return _manual_endpoint()


def _manual_endpoint():
    while True:
        default = 'http://127.0.0.1:8080/v1'
        base = input(tr('模型服务地址或本机端口') + ' · ' + _hint(default) + ' > ').strip().rstrip('/') or default
        if base.isdecimal():
            base = '127.0.0.1:' + base
        if '://' not in base:
            base = 'http://' + base
        if not base.endswith('/v1'):
            base += '/v1'
        try:
            quick.model_endpoint({'endpoint': base})
            return base
        except ValueError as exc:
            print(error_text(exc))


def _choose_model(parser, ids, wizard):
    print(tr('可用模型：' if ids else '未列出模型'))
    for number, model in enumerate(ids, 1):
        print(f'  {number}. {model}')
    invalid = tr('请选择有效序号或输入模型 ID（也可使用 --model）。')
    default = '1' if wizard and ids else ''
    prompt = tr('输入序号或模型 ID' if ids else '模型 ID') + (' · ' + _hint(default) if default else '') + ' > '
    while True:
        try:
            answer = input(prompt).strip() or default
        except EOFError:
            parser.error(invalid)
        if ids and answer.lstrip('+-').isdecimal():
            if answer.isdecimal() and len(answer) <= 8 and 1 <= int(answer) <= len(ids):
                return ids[int(answer) - 1]
        elif answer:
            return answer
        if not wizard:
            parser.error(invalid)
        print(invalid)


def _discover_model(parser, data, wizard=False):
    warnings = []
    response = _http_json(data['endpoint'].rstrip('/') + '/models', data['api_key'], warnings)
    if warnings and not ((wizard or data['model']) and any(f'HTTP {code}' in warnings[0] for code in (404, 405, 501))):
        if any(f'HTTP {code}' in warnings[0] for code in (401, 403)):
            parser.error(tr('模型服务认证失败或访问被拒绝；请检查 TRIDENT_API_KEY 和服务权限。'))
        if 'HTTP 404' in warnings[0]:
            parser.error(tr('没有可用模型；请加载模型或使用 --model 指定安全的模型 ID。'))
        parser.error(tr('无法读取模型列表；请检查模型服务地址、连接和模型加载状态。'))
    models = response.get('data') if isinstance(response, dict) else []
    models = models if isinstance(models, list) else []
    ids = _model_ids(models, data['api_key'])
    if not data['model']:
        if len(ids) == 1 and len(models) == 1:
            data['model'] = ids[0]
        elif not wizard and not ids:
            parser.error(tr('没有可用模型；请加载模型或使用 --model 指定安全的模型 ID。'))
        elif not sys.stdin.isatty():
            parser.error(tr('多模型服务请用 --model 指定模型 ID。'))
        else:
            data['model'] = _choose_model(parser, ids, wizard)
    if (probe._model_id(data['model']) != data['model']
            or data['api_key'] and data['api_key'] in data['model']):
        parser.error(tr('模型 ID 无效，请使用不含路径或密钥的模型别名。'))
    matches = [m for m in models if isinstance(m, dict) and m.get('id') == data['model']]
    if len(matches) == 1:
        params = matches[0].get('supported_parameters')
        flags = matches[0].get('capabilities')
        for key in ('cache_salt', 'cache_namespace'):
            if (isinstance(params, list) and key in params) or (isinstance(flags, dict) and flags.get(key) is True):
                data['cache_field'] = key
                break
    return response


def _choose(label, choices, current):
    print(tr(label))
    for n, name in enumerate(choices.values(), 1):
        print(f'  {n}. {tr(name)}')
    keys = list(choices)
    default = keys.index(current) + 1 if current in keys else 1
    return keys[_number(label, default, range(1, len(keys) + 1)) - 1]


AREAS = dict(all='整卷·含以下全部五类', text='综合与数学', tools='工具调用 · BFCL',
             code='编程', go='Go Agent', terminal='终端操作')


def _default_budget(maximum):
    return min(16384, maximum // 2)


def _show_budget(data):
    print('  ' + tr('每题最多输出 {} tokens').format(data['max_tokens']) + ' · ' + tr('思考预算'), data['thinking_budget'])


def _scope(data, session, limit):
    print(tr('选择测试范围'))
    modes = dict(speed='仅测速', full='完整评测（速度 + 能力）', ability='仅测能力', smoke='环境验收（Smoke）')
    papers = []
    try:
        if session:
            papers = session.papers()
            if papers:
                print(tr('已连接 {} · {} 套试卷可用').format(session.origin, len(papers)))
        else:
            available = client.station()
            if available.get('wire') == client.WIRE:
                if available.get('paper_available') and not quick.remote(quick.model_endpoint(data)):
                    papers = PAPERS
                elif available.get('paper_available'):
                    print(tr('新卷含受限题源，仅限本机回环模型服务'))
                if not available.get('full_available'):
                    modes.pop('smoke')
    except (ValueError, OSError) as error:
        print(error_text(error))
    if not papers:
        del modes['full'], modes['ability']
        modes.pop('smoke', None)
        print(tr('评分站暂无可用试卷，仍可测速。'))
    if data['mode'] not in modes:
        raise ValueError('测试模式或场景无效')
    mode = data['mode'] = _choose('模式', modes, data['mode'])
    speed = mode in ('speed', 'full')
    ability = mode in ('ability', 'full')
    data['context'] = _context(limit, data['context']) if speed else limit or 2048
    if speed:
        for index, task in enumerate(quick.TASKS):
            print(f'  {index}. {quick.performance.scenario(task)}')
        data['task'] = quick.TASKS[_number('测速场景', quick.TASKS.index(data['task']), range(len(quick.TASKS)))]
        data['rounds'] = _number('测速轮数：1 标准（默认）、2 消抖动、3 压测', data['rounds'], (1, 2, 3))
    else:
        data['task'], data['rounds'] = ('all' if ability else 'general'), 1
    if ability:
        tier, edition = data.get('paper', 'standard-A').split('-')
        tiers = {k: v for k, v in zip(TIERS, ('快测', '标准', '扩展', '烤机')) if any(p.startswith(k+'-') for p in papers)}
        tier = _choose('能力试卷', tiers, tier)
        data['area'] = _choose('能力智能测试场景', AREAS, data.get('area', 'all'))
        editions = {'A': 'A 卷（默认）', 'B': 'B 卷（复测）'}
        edition = _choose('卷别', {k: v for k, v in editions.items() if tier+'-'+k in papers}, edition)
        data['paper'] = tier + '-' + edition
        data['ability_rounds'] = _number('能力轮数：1 标准（默认）、2 消抖动、3 压测', data['ability_rounds'], (1, 2, 3))
    cool = speed and data['rounds'] > 1 or ability and data['ability_rounds'] > 1
    data['cooldown'] = _number(tr('轮间冷却显卡降温') + ' (0/120)', data['cooldown'], (0, 120)) if cool else 0
    if ability:
        data['max_tokens'] = _number(tr('单题输出上限（token）') + ' (8192/16384/32768/65536)',
                                     data.get('max_tokens', 32768), (8192, 16384, 32768, 65536))
        maximum = data['max_tokens']
        if maximum <= 16384:
            print(tr('警告：输出上限较低，答案可能被截断并判错。'))
        default = data.get('thinking_budget', _default_budget(maximum))
        if not 1024 <= default < maximum:
            default = _default_budget(maximum)
        data['thinking_budget'] = _number(tr('思考 token 预算') + f' (1024–{maximum-1})', default, range(1024, maximum))
        if data['area'] == 'all':
            data['auto_review'] = _confirm('由 AI 裁判复核未通过的题目', data['auto_review'])
        else:
            data['auto_review'] = False
            print(tr('分项仅自动评分，不上榜，不调用 AI 裁判。'))
        print(f"  {paper_name(data['paper'])} · {tr(AREAS[data['area']])} × {data['ability_rounds']}")
        _show_budget(data)
        print('  AI ' + tr('复核'), tr('开' if data['auto_review'] else '关'))
    print(f"  {data['endpoint']} · {data['model']} · {tr(modes[mode])} · {tr('上下文')} {_size(data['context'])}")
    if cool:
        print(f"  {tr('轮间冷却')} {data['cooldown']} {tr('秒')}")
    if speed:
        print(f"  {quick.performance.scenario(data['task'])} × {data['rounds']}")
        print(tr('测速上限固定：常规 384 token，固定编程题 512 token。'))
    if session and ability:
        print(session.origin, tr('评分站接收配置和逐题作答。成绩发布另行确认。'))
    if client.RUNNER_URL and mode != 'speed':
        print(client.RUNNER_URL, tr('评分站将收到测试配置、逐题作答（可能含推理和工具调用）、用量及测速结果。'))


def _suggest_label(data):
    context, mode = data['context'], data['mode']
    details = [_size(context)]
    if mode == 'smoke':
        details.append(tr('环境验收'))
    if mode in ('speed', 'full'):
        details.append(f"{quick.performance.scenario(data['task'])} x{data['rounds']}")
    if mode in ('ability', 'full'):
        area = '' if data['area'] == 'all' else ' ' + tr(AREAS[data['area']])
        details.append(f"{paper_name(data['paper'])}{area} x{data['ability_rounds']}")
    # Reserve room for the test scope even with long model and GPU names.
    parts = [re.sub(r'-{2,}', '-', data['model'].split('/')[-1][:40])]
    for field in ('engine', 'quant', 'gpu'):
        value = data['metadata'][field]
        if value and value != '未知' and len(' · '.join([*parts, value, *details])) <= 120:
            parts.append(value)
    return ' · '.join([*parts, *details])


_LABELS = dict(engine='引擎', gpu='显卡', quant='量化', engine_version='引擎版本',
               gpu_count='显卡数量', gpu_driver='显卡驱动', gpu_power_limit_w='显卡功耗上限（W）',
               vram_gb='显存总量（GB）', vram_per_gpu_gb='每张显卡的显存（GB）', cpu='处理器', ram_gb='内存（GB）',
               kv='缓存格式', protocols='可用接口', prefill='预填充分块大小', prefix_cache_slots='前缀缓存槽数')


def _options(parser, data, detected, session):
    meta = data['metadata']
    limit = detected.get('context')
    if type(limit) is not int or limit > 10_000_000:
        limit = None
    maximum = 10_000_000 if limit is None else limit
    if maximum < 2048:
        parser.error('可用上下文至少需要 2048 tokens')
    _scope(data, session, limit)
    if _confirm('调整缓存、分块或设备信息？'):
        data['slots'] = _number(tr('前缀缓存槽数') + ' (0–256)', data['slots'], range(257))
        chunk = _number('预填充分块大小', meta.get('prefill', 0), range(10_000_001))
        meta['prefill'] = str(chunk)
        for field in ('engine', 'gpu', 'quant'):
            answer = input(f"{tr(_LABELS[field])} · {_hint(meta[field])} > ").strip()
            if answer:
                if probe._label(answer) != answer or data['api_key'] and data['api_key'] in answer:
                    parser.error(tr('配置字段不能包含路径或密钥。'))
                meta[field] = answer
    data['label'] = data['label'] or _suggest_label(data)
    for field, name in (('owner', '署名（选填）'), ('notes', '备注（选填）'), ('label', '排行榜记录标题')):
        default = data[field]
        prompt = tr(name) + ' · ' + _hint(default)
        data[field] = input(prompt + ' > ').strip() or default


def _summary(parser, data, response, wizard=False, session=None):
    requested_context = data['context']
    if requested_context is not None and not 2048 <= requested_context <= 10_000_000:
        parser.error(tr('请检查上下文、槽位、轮数和冷却设置'))
    for field in ('engine', 'gpu', 'quant'):
        value = data['metadata'][field]
        if value and (probe._label(value) != value or data['api_key'] and data['api_key'] in value):
            parser.error(tr('配置字段不能包含路径或密钥。'))
    try:
        config = dict(endpoint=data['endpoint'], model=data['model'], api_key=data['api_key'], model_response=response)
        config.update(station=bool(wizard and 'message_policy' not in data),
                      minimal_telemetry=data.get('minimal_telemetry', False),
                      no_gpu=data.get('no_gpu', False), engine_args=data.get('engine_args', ''))
        detected = probe.probe(config, []) if wizard else probe.probe(config)
    except (OSError, ValueError, RuntimeError):
        detected = {}
    meta = data['metadata']
    if not data.get('minimal_telemetry'):
        # Keep run context, never unrelated service events, process ids or authentication state.
        for field in (*probe.WEIGHT_FIELDS, *probe.RUNTIME_FIELDS, 'params', 'kv', 'backend', 'prefix_cache_slots',
                      'gpu_count', 'gpu_driver', 'gpu_power_limit_w', 'vram_gb', 'vram_per_gpu_gb', 'cpu', 'cpu_count', 'ram_gb'):
            if field in detected:
                meta.setdefault(field, detected[field])
    slots, chunk = detected.get('prefix_cache_slots'), detected.get('prefill')
    if data['slots'] is None:
        data['slots'] = slots if type(slots) is int and 0 <= slots <= 256 else 4
    if type(chunk) is int and 0 <= chunk <= 10_000_000:
        meta.setdefault('prefill', str(chunk))
    print(tr('测试配置') + ':')
    print(f"  {tr('模型')} · {data['model']}")
    missing = tr('精简模式已跳过' if data.get('minimal_telemetry') else '未知')
    for field in ('engine', 'engine_version', 'gpu', 'quant'):
        value = detected.get(field)
        if field == 'engine_version':
            print(f"  {tr(_LABELS[field])} · {value or missing}")
            continue
        if field == 'gpu' and detected.get('gpu_source') not in ('process', 'api'):
            if value:
                print(f"  {tr('本机设备（不代表模型使用）')}: {value}")
            value = None
        manual = data['metadata'][field]
        if not manual and value:
            data['metadata'][field] = value
        shown = data['metadata'][field] or missing
        print(f"  {tr(_LABELS[field])} · {shown}" + (f" ({tr('手工覆盖')})" if manual else ''))
    for field, label in _LABELS.items():
        if field in detected and field not in ('engine', 'engine_version', 'gpu', 'quant', 'prefill', 'prefix_cache_slots'):
            print(f"  {tr(label)} · {detected[field]}")
    if wizard:
        if detected.get('context'):
            print(f"  {tr('上下文上限')} · {_size(detected['context'])}")
        _options(parser, data, detected, session)
    else:
        limit = detected.get('context')
        if requested_context is None or data['mode'] == 'ability':
            data['context'] = limit if type(limit) is int and 0 < limit <= 10_000_000 else 2048
        elif type(limit) is int and limit < requested_context:
            print(tr('模型上下文上限为 {}，低于测试设置 {}；请使用 --context 调整。')
                  .format(_size(limit), _size(requested_context)))
            data['context'] = limit
        if not limit and data['mode'] in ('speed', 'full'):
            print(tr('未探测到上下文。自动按 2048 测速，手动上限无法核验。'))
        print(f"  {tr('上下文')} · {_size(data['context'])}")
    if data['mode'] in ('ability', 'full'):
        if 'message_policy' not in data and not data.get('minimal_telemetry'):
            scan = detected if wizard else probe._capabilities(quick.model_endpoint(data), data['api_key'], data['model'],
                                                               scan_endpoints=False, station=True, exam_only=True)
            protocols = scan.get('protocols', '').split(', ')
            if 'OpenAI Responses' in protocols:
                data['message_policy'] = 'responses'
            elif 'OpenAI Chat' in protocols:
                data['message_policy'] = 'compatible'
            elif 'Anthropic Messages' in protocols:
                data['message_policy'] = 'messages'
            else:
                parser.error(tr('未检测到可用的答题接口。'))
        policy = data.setdefault('message_policy', 'compatible')
        names = {'strict': 'OpenAI Chat v5.1', 'compatible': 'OpenAI Chat v5.2',
                 'responses': 'OpenAI Responses', 'messages': 'Anthropic Messages'}
        print('  ' + tr('答题接口'), names[policy])
        if policy != 'messages':
            print('  ' + tr('随机种子'), data['seed'])
    if meta['engine'] and meta['engine'] == detected.get('engine') and 'engine_version' in detected:
        meta['engine_version'] = detected['engine_version']
        meta.update({k: detected[k] for k in probe.BUILD_FIELDS if k in detected})
    if meta['gpu'] and meta['gpu'] == detected.get('gpu') and detected.get('gpu_source') in ('process', 'api'):
        meta['gpu_source'] = detected['gpu_source']
    print(f"  {tr('前缀缓存槽数')} {data['slots']} · {tr('预填充分块大小')} {data['metadata'].get('prefill', '0')}")
    if not data.get('minimal_telemetry'):
        if session:
            session.before = website.metadata(detected, data['model'])
        return _identity(detected, response, data['model'])


def _identity(detected, response, model):
    fields = ('engine', 'engine_version', *probe.BUILD_FIELDS, 'quant', 'context', 'kv', 'prefill',
              'prefix_cache_slots', 'gpu', 'gpu_count', *probe.WEIGHT_FIELDS,
              *(k for k in probe.RUNTIME_FIELDS if k not in probe.OBSERVATIONS))
    identity = {name: detected[name] for name in fields if name in detected}
    models = response.get('data') if isinstance(response, dict) else None
    if isinstance(models, list) and any(isinstance(m, dict) and m.get('id') == model for m in models):
        identity['model'] = model
    return identity


def _unchanged(data, before, wizard, session=None):
    if before is None:
        return True
    config = {k: data[k] for k in ('endpoint', 'model', 'api_key', 'no_gpu', 'engine_args')}
    try:
        response = _http_json(data['endpoint'].rstrip('/') + '/models', data['api_key'])
        detected = probe.probe(dict(config, model_response=response, verify_inventory=wizard))
        after = _identity(detected, response, data['model'])
        if session:
            session.after = website.metadata(detected, data['model'])
    except (OSError, ValueError, RuntimeError):
        return False
    return bool(before) and all(after.get(k) == v for k, v in before.items())


def _public_exam(session, data, before, wizard):
    result = session.exam(data)
    if not _unchanged(data, before, wizard, session):
        raise ValueError(tr('测前测后配置不一致或无法核验，结果仅保存在本机。'))

    def confirm(raw):
        return _confirm_upload(session.origin, raw)

    session.finish(data, result, getattr(session, 'after', None), confirm if sys.stdin.isatty() else None)


def main():
    title = f'Tarnik AI Benchmark · CLI {CLIENT_REVISION}'
    if not any(arg in ('--describe', '--version', '-h', '--help') for arg in sys.argv[1:]):
        print(title, flush=True)
    select_language(interactive=True)
    parser = Parser(description=title + ' · ' + tr('在终端直接运行进入测试向导。自动化测试可用 TRIDENT_API_KEY。'),
                    formatter_class=HelpFormatter)
    parser.add_argument('--version', action='version', version=title)
    target = parser.add_mutually_exclusive_group()
    target.add_argument('--station', help=tr('授权评分站地址，逐题提交作答与配置'))
    target.add_argument('--platform', help=tr('公开评分与投稿地址') + ' (' + website.DEFAULT + ')')
    parser.add_argument('--describe', action='store_true', help='用 JSON 显示命令行参数说明')
    parser.add_argument('--minimal-telemetry', action='store_true', default=argparse.SUPPRESS,
                        help='仅从模型列表读取模型 ID 和上下文上限，跳过扩展探测和硬件采样')
    parser.add_argument('--wizard', action='store_true', help='交互式测试向导')
    parser.add_argument('--endpoint', help='本机或 HTTPS 模型服务')
    parser.add_argument('--model', help='被测模型 ID，单模型服务可省略')
    parser.add_argument('--mode', choices=('speed', 'smoke', 'ability', 'full'), default='speed', help='仅测速 / 环境检查 / 仅能力 / 全测')
    parser.add_argument('--task', choices=quick.TASKS, default='all', help='测速场景')
    parser.add_argument('--context', type=_tokens, help='上下文上限')
    parser.add_argument('--rounds', type=int, choices=(1, 2, 3), default=1)
    parser.add_argument('--ability-rounds', type=int, choices=(1, 2, 3), default=1)
    parser.add_argument('--paper', choices=PAPERS, default=argparse.SUPPRESS,
                        help=tr('能力试卷') + ' (standard-A)')
    parser.add_argument('--area', choices=AREAS, default=argparse.SUPPRESS, help='能力智能测试场景')
    parser.add_argument('--max-tokens', type=int, choices=(8192, 16384, 32768, 65536),
                        default=argparse.SUPPRESS, help='单题输出上限（token）')
    parser.add_argument('--auto-review', action=argparse.BooleanOptionalAction, default=True, help='由 AI 裁判复核未通过的题目')
    parser.add_argument('--no-gpu', action='store_true', help='跳过显卡探测及运行采样')
    parser.add_argument('--engine-args', default='', help='引擎启动命令（选填）')
    parser.add_argument('--seed', type=int, default=42, help='随机种子')
    parser.add_argument('--message-policy', choices=('strict', 'compatible', 'responses', 'messages'), default=argparse.SUPPRESS,
                        help='Chat v5.1 (strict) / Chat v5.2 (compatible) / Responses v5.2R / Anthropic Messages')
    parser.add_argument('--thinking-budget', type=int, default=argparse.SUPPRESS,
                        help=tr('思考 token 预算') + ' (1024 ≤ N < --max-tokens)')
    parser.add_argument('--cooldown', type=int, choices=(0, 120), default=120, help='轮间冷却秒数')
    parser.add_argument('--slots', type=int, help='前缀缓存槽数')
    parser.add_argument('--chunk', type=int, help='预填充分块大小')
    for key in ('owner', 'label', 'engine', 'gpu', 'quant', 'notes'):
        parser.add_argument('--' + key, default='')
    parser.add_argument('--out', type=Path, help='工作目录：')
    parser.add_argument('--resume', metavar='ID', help=tr('从断点继续'))
    parser.add_argument('--allow-online', action='store_true', help='确认允许向远程模型发送评测请求')
    data = vars(parser.parse_args())
    try:
        client.RUNNER_URL = _origin(data.pop('station'), station=True)
        platform = _origin(data.pop('platform'))
        session = None if client.RUNNER_URL else website.Session(platform or website.DEFAULT)
        if platform:
            if os.getenv(PLATFORM_URL_ENV, '').rstrip('/') != platform:
                os.environ.pop(SUBMIT_KEY_ENV, None)
            os.environ[PLATFORM_URL_ENV] = platform
    except ValueError:
        parser.error('请使用 HTTPS 站点地址或本机地址。')
    if data.pop('describe'):
        print(json.dumps(dict(version=__version__, client=CLIENT_REVISION, telemetry='full', station=bool(client.RUNNER_URL), options=[
            dict(flags=a.option_strings, choices=list(a.choices) if a.choices else None,
                 type='flag' if a.nargs == 0 else 'integer' if a.type is int else 'string',
                 default=None if a.default == argparse.SUPPRESS else a.default, help=a.help)
            for a in parser._actions]), ensure_ascii=False))
        return
    data.pop('lang')
    resume = data.pop('resume')
    before = None
    wizard = data.pop('wizard') or (len(sys.argv) == 1 and sys.stdin.isatty())
    if wizard and session and not os.environ.get(PLATFORM_URL_ENV):
        os.environ.pop(SUBMIT_KEY_ENV, None)
        os.environ[PLATFORM_URL_ENV] = session.origin
    if wizard and not sys.stdin.isatty():
        parser.error('向导需要交互终端。')
    os.umask(0o077)
    data['metadata'] = {key: data.pop(key) for key in ('engine', 'gpu', 'quant')}
    chunk = data.pop('chunk')
    if chunk is not None and not 0 <= chunk <= 10_000_000:
        parser.error('分块大小无效')
    if chunk is not None:
        data['metadata']['prefill'] = str(chunk)
    station_code = os.environ.pop('TRIDENT_STATION_CODE', '')
    env_key = os.environ.pop('TRIDENT_API_KEY', '')
    data['api_key'] = '' if wizard else env_key
    allowed = data.pop('allow_online')
    stage = 'Model detection'
    try:
        if wizard and not data.get('minimal_telemetry'):
            data['minimal_telemetry'] = _confirm('进一步保护隐私，缩小探测范围？Y 跳过服务发现、硬件采样和试探性生成，N 完整探测')
        if data.get('minimal_telemetry'):
            data.update(no_gpu=True, engine_args='')
        else:
            print(tr('正在检测模型、引擎和硬件（最多 4 次短请求）…'))
        if data['endpoint'] is None:
            data['endpoint'] = 'http://127.0.0.1:8080/v1'
            if wizard:
                data['endpoint'] = _manual_endpoint() if data.get('minimal_telemetry') else _choose_endpoint()
        online = quick.remote(quick.model_endpoint(data))
        if client.RUNNER_URL and online and data['mode'] in ('ability', 'full'):
            parser.error('新卷含受限题源，仅限本机回环模型服务')
        if wizard:
            print(data['endpoint'])
            if online and not allowed and not _confirm('确认连接这个远程模型服务？'):
                return
            if env_key and _confirm('使用环境变量 TRIDENT_API_KEY？'):
                data['api_key'] = env_key
            else:
                data['api_key'] = _read_key()
            quick.model_endpoint(data)
            response = _discover_model(parser, data, True)
            before = _summary(parser, data, response, True, session)
            if not _confirm('开始测试？', True):
                return
        elif online and not allowed:
            parser.error('远程模型请先核对服务地址及题目外发权限，再加 --allow-online')
        if resume and (data['mode'] == 'smoke' or data['mode'] == 'ability' and client.RUNNER_URL):
            parser.error(tr('断点与当前测试配置不一致'))
        review = data.pop('auto_review')
        ability = data['mode'] in ('ability', 'full')
        if ability:
            data.setdefault('paper', 'standard-A')
            data.setdefault('area', 'all')
            maximum = data.setdefault('max_tokens', 32768)
            budget = data.setdefault('thinking_budget', _default_budget(maximum))
            if data['seed'] != 42 or not 1024 <= budget < maximum:
                parser.error(tr('评分站要求的生成参数') + ' · --seed 42 · 1024 <= --thinking-budget < --max-tokens')
            if not wizard:
                _show_budget(data)
                if maximum <= 16384:
                    print(tr('警告：输出上限较低，答案可能被截断并判错。'))
            if data.get('area', 'all') != 'all':
                review = False
            data['self_check'] = False
        else:
            if 'paper' in data or 'area' in data or 'message_policy' in data:
                parser.error('请为能力评测选择试卷、分项或答题接口。')
            for field in ('seed', 'thinking_budget', 'max_tokens'):
                data.pop(field, None)
        default_out = Path('trident-runs')
        probe.ROOT = (data.pop('out') or default_out).expanduser().resolve()
        if not wizard and data['mode'] in ('speed', 'full'):
            print(tr('测速上限固定：常规 384 token，固定编程题 512 token。'))
        if client.RUNNER_URL and data['mode'] != 'speed' and not wizard:
            status = client.station()
            if status.get('wire') != client.WIRE or not status.get('paper_available' if ability else 'full_available'):
                parser.error(tr('能力评分环境未就绪，当前可仅测速。'))
            if not station_code:
                parser.error('请检查评分站授权码（TRIDENT_STATION_CODE）。')
        if not wizard and (data['mode'] == 'speed' or not data['model'] or
                           ability and not data.get('minimal_telemetry')):
            response = _discover_model(parser, data)
            if data['mode'] != 'smoke':
                before = _summary(parser, data, response, session=session)
        elif not wizard and data['mode'] == 'ability':
            # No model list was requested. --context applies only to speed tests.
            data['context'] = None
        if ability:
            data.setdefault('message_policy', 'compatible')
            if client.RUNNER_URL and data['message_policy'] == 'messages' and not (client.station() if wizard else status).get('messages'):
                parser.error(tr('未检测到可用的答题接口。') + ' · /messages')
        if data['context'] is None:
            data['context'] = 2048
        if data['slots'] is None:
            data['slots'] = 4
        cache_field = data.pop('cache_field', None)
        data['label'] = data['label'] or data['model']
        if not wizard and client.RUNNER_URL and data['mode'] != 'speed':
            print(client.RUNNER_URL, tr('评分站将收到测试配置、逐题作答（可能含推理和工具调用）、用量及测速结果。'))
        forecast = None
        if ability:
            selection = f"{data['paper']},{data['area']},{data['max_tokens']}"
            try:
                view = session.request('status?estimate=' + selection) if session else client.station(estimate=selection)
                forecast = view.get('forecast')
            except ValueError:
                pass  # Display metadata is optional on older stations.
        panel = Panel(data, forecast)

        def submit(speed=None):
            def confirm(raw):
                print(client.RUNNER_URL, tr('输入 V 查看将要上传的完整 JSON。'))
                while True:
                    reply = input(tr('确认向评分站提交配置和后续作答？') + ' ' + tr('输入 Y 确认，回车取消') + ' > ').strip().lower()
                    if reply != 'v':
                        return reply in ('y', 'yes', '是', 'はい', '네')
                    print(raw.decode())
            code = station_code or _read_key('评分站一次性授权码')
            return client.run(data, review, speed, code=code, confirm=confirm if wizard else None, panel=panel)

        stage = 'Scoring service'
        if client.RUNNER_URL and data['mode'] in ('smoke', 'ability'):
            return submit()
        public_exam = session if data['mode'] != 'speed' else None
        if public_exam:
            if not wizard:
                papers = session.papers()
                if not papers or ability and data['paper'] not in papers:
                    parser.error(tr('评分站暂无可用试卷，仍可测速。'))
                print(session.origin, tr('评分站接收配置和逐题作答。成绩发布另行确认。'))
            if ability:
                quick._configure(data)
            session.panel = panel
            session.start(data, getattr(session, 'before', None), resume, review=review)
            if data['mode'] == 'smoke':
                return session.exam(data)
            if data['mode'] == 'ability' or session.paused:
                return _public_exam(session, data, before, wizard)
        stage = 'Speed test'
        document = quick.speed(data, panel=panel, cache_field=cache_field, resume=resume, session=public_exam)
        verified = _unchanged(data, before, wizard)
        if not verified:
            # A diagnostic file must not pass as an importable quick-v3 result.
            document['configuration_verified'] = False
        path = probe.ROOT / (document['id'] + '.json')
        with path.open('x', encoding='utf-8') as out:
            json.dump(document, out, ensure_ascii=False, allow_nan=False, indent=2)
        (probe.ROOT / 'quick-jobs' / document['id'] / 'checkpoint.json').unlink(missing_ok=True)
        if not verified:
            print(tr('测前测后配置不一致或无法核验，结果仅保存在本机。'), path)
            raise SystemExit(1)
        print(tr('测速结果已保存在本机'), path)
        stage = 'Scoring service'
        if public_exam:
            (probe.ROOT / 'quick-jobs' / document['id'] / 'session.json').unlink(missing_ok=True)
            return _public_exam(session, data, before, wizard)
        if ability:
            return submit(document)
        if sys.stdin.isatty() or not (client.RUNNER_URL or os.getenv(PLATFORM_URL_ENV)):
            _upload(document)
        else:
            print(tr('未检测到输入终端，不上传；结果文件保留在本机。'))
        print(tr('工作目录：'), probe.ROOT)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit(130) from None
    except (OSError, http.client.HTTPException, ValueError, RuntimeError) as exc:
        _diagnostic(stage, data, exc)
        if isinstance(exc, urllib.error.HTTPError):
            parser.error(tr('模型请求失败（HTTP {}），请检查服务地址、密钥和模型状态。').format(exc.code))
        if isinstance(exc, http.client.HTTPException):
            parser.error(tr('连接失败'))
        parser.error(error_text(exc))


if __name__ == '__main__':
    main()
