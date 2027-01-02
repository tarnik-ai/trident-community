"""CLI-only progress. The downloadable client ships the same file."""
from contextlib import contextmanager
import math
import os
import signal
import sys
import threading
import time
import unicodedata

from quick_v3.scripts.cli_i18n import _messages, tr
from quick_v3.scripts.workloads import SIZES, TASKS, plan

_messages.update({
    '已用': ['已用', 'Elapsed', '経過', '경과'],
    '预计总计': ['預計總計', 'Est. total', '予想所要', '예상 총시간'],
    '剩余': ['剩餘', 'Left', '残り', '남은 시간'],
    '预计完成': ['預計完成', 'Finish', '完了予定', '완료 예정'],
    '估算中': ['估算中', 'estimating', '計算中', '계산 중'],
    '总进度': ['總進度', 'Overall', '全体', '전체'],
    '第 {}/{} 轮': ['第 {}/{} 輪', 'Round {}/{}', '第 {}/{} ラウンド', '{}/{} 라운드'],
    '等待评分站进度': ['等待評分站進度', 'Waiting for station progress', '採点サーバーの進捗待ち', '채점 서버 진행 상황 대기 중'],
    '轮间冷却': ['輪間冷卻', 'Cooldown', 'ラウンド間の休止', '라운드 간 휴식'],
    '预热': ['預熱', 'Warmup', 'ウォームアップ', '예열'],
    '模型正在回答': ['模型正在回答', 'Generating', '回答を生成中', '답변 생성 중'],
    '评测中断': ['評測中斷', 'Run interrupted', '評価が中断されました', '평가 중단'],
    '评测失败': ['評測失敗', 'Run failed', '評価失敗', '평가 실패'],
})

# Only display known labels. The station supplies the current interval.
SUITES = {
    'beyond_aime': ('数学', 'BeyondAIME'),
    'bfcl_multi': ('工具调用', 'BFCL Multi-Turn'),
    'bfcl_parallel': ('工具调用', 'BFCL Parallel'),
    'bfcl_v4': ('工具调用', 'BFCL V4'),
    'codecontests': ('编程', 'CodeContests'),
    'go_agent': ('Agent 执行', 'Go Agent'),
    'gpqa_diamond': ('综合推理', 'GPQA Diamond'),
    'ifbench': ('综合推理', 'IFBench'),
    'ifeval': ('综合推理', 'IFEval'),
    'imo_answerbench': ('数学', 'IMO AnswerBench'),
    'livecodebench': ('编程', 'LiveCodeBench'),
    'mbpp': ('编程', 'MBPP'),
    'mmlu_pro': ('综合推理', 'MMLU-Pro'),
    'terminal': ('Agent 执行', 'Terminal-Bench 2.1'),
}


def pair_cost(task, size, rate):
    if task == 'peak':
        return .55 + 1024 / rate
    # Offline approximation by context size, independent of the selected workload.
    costs = (.44, .87, 7.165, 13.42, 20.305, 26.342)
    i = tuple(SIZES).index(size)
    return (costs[i] if i < len(costs) else costs[-1] * int(size) / 131072) + 768 / rate


def duration(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f'{minutes // 60:02}:{minutes % 60:02}:{seconds:02}'


def finish_time(now, left):
    end = time.localtime(now + left)
    same_day = time.localtime(now)[:3] == end[:3]
    return time.strftime('%H:%M:%S' if same_day else '%Y-%m-%d %H:%M:%S', end)


def cells(char):
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in 'WF' else 1


def width(text):
    return sum(map(cells, text))


def clip(text, space):
    if width(text) <= space:
        return text
    used = 0
    for i, char in enumerate(text):
        used += cells(char)
        if used >= space:
            return text[:i] + '…'
    return text


def terminal_size(stream):
    try:
        if not stream.isatty() or not sys.stdin.isatty() or os.getenv('TERM') in ('dumb', 'unknown'):
            return None
        if os.name == 'nt':
            import ctypes
            import msvcrt
            mode = ctypes.c_uint()
            handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
            if not ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)) or not mode.value & 4:
                return None
        elif not os.getenv('TERM', '').startswith(('xterm', 'screen', 'tmux', 'rxvt', 'linux', 'vt', 'ansi',
                                                  'alacritty', 'wezterm', 'foot', 'kitty', 'st-', 'konsole')):
            return None
        columns, rows = os.get_terminal_size(stream.fileno())
        if columns >= 42 and rows >= 6:
            return columns - 1, rows
    except (AttributeError, OSError, ValueError):
        pass
    return None


def meter(name, done, total, space):
    count = f' {done}/{total}'
    if space is None:
        return name + count
    label = clip(name, max(1, space - len(count)))
    size = min(32, space - width(label) - len(count) - 3)
    if size < 4:
        return label + count
    filled = size * done // total
    return label + ' [' + '#' * filled + '-' * (size - filled) + ']' + count


class Panel:
    def __init__(self, data, forecast=None):
        self.mode = data['mode']
        self.task = data.get('task', 'all')
        self.rounds = data.get('rounds', 1) if self.mode in ('speed', 'full') else 0
        self.quality = data.get('ability_rounds', 1) if self.mode in ('ability', 'full') else 0
        self.cool = data.get('cooldown', 120)
        self.slots = data.get('slots', 4)
        self.section = None
        self.per_round = self.fixed = self.decode = 0
        if self.quality and isinstance(forecast, dict):
            total, fixed, seconds = (forecast.get(k) for k in ('total', 'fixed', 'seconds'))
            if (type(total) is int and 1 <= total <= 4096 and type(fixed) in (int, float)
                    and type(seconds) in (int, float) and 0 <= fixed <= seconds < 10**7):
                self.per_round, self.fixed, self.decode = total, fixed, seconds - fixed
        self.questions = self.per_round * self.quality
        self.started = time.monotonic()
        self.rates = []
        self.tokens = self.seconds = 0
        self.samples = self.done = 0
        self.active = 0
        self.unknown = self.complete = self.cooling = False
        self.lock = threading.RLock()
        self.stream = sys.stdout
        self.size = self.last_plain = None
        self.color = not os.getenv('NO_COLOR')
        self.configure(data.get('context') or 2048, data.get('metadata', {}).get('prefill', 0))

    def configure(self, context, chunk):
        with self.lock:
            self.context = context
            self.chunk = int(chunk) if str(chunk).isascii() and str(chunk).isdigit() and len(str(chunk)) <= 8 else 0
            self.pairs = list(plan(context, self.task)) if self.rounds else []
            self.speed = len(self.pairs) * 2 * self.rounds
            self.total = self.speed + self.questions
            self.target = time.monotonic() + self.remaining()

    def remaining(self):
        rate = sum(self.rates) / len(self.rates) if self.rates else 300
        pending = 0
        if self.samples < self.speed:
            rounds, i = divmod(self.samples // 2, len(self.pairs))
            costs = [pair_cost(task, size, rate) for task, size in self.pairs]
            warmup = self.slots + 1 if 0 < self.chunk < self.context - 512 else 0
            between = self.cool + warmup * ((self.chunk + 300) / 5000 + 1 / rate)
            future = self.rounds - rounds - 1
            pending = sum(costs[i:]) + future * (sum(costs) + between)
            if rounds and not i:
                pending += between
        if self.questions:
            if self.seconds and self.tokens:
                rate = self.tokens / self.seconds
            ability = (self.quality - 1) * self.cool + self.quality * (self.fixed + self.decode * 300 / rate)
            pending += ability * (self.questions - self.done) / self.questions
        return pending

    def checkpoint(self):
        return dict(elapsed=time.monotonic() - self.started, done=self.done,
                    tokens=self.tokens, seconds=self.seconds)

    def restore(self, saved):
        # Older checkpoints give us a position but no reliable run time.
        if not isinstance(saved, dict):
            return
        elapsed, done = saved.get('elapsed'), saved.get('done')
        tokens, seconds = saved.get('tokens'), saved.get('seconds')
        if (type(elapsed) in (float, int) and 0 <= elapsed < 10**9 and type(done) is int
                and 0 <= done <= self.questions and type(tokens) is int and 0 <= tokens < 10**12
                and type(seconds) in (float, int) and 0 <= seconds <= elapsed):
            self.started -= elapsed
            self.tokens, self.seconds = tokens, seconds
            if self.samples == self.speed:
                self.question(done)

    def start_sample(self):
        with self.lock:
            self.active = self.samples

    def sample(self, rate):
        with self.lock:
            if self.samples >= self.speed:
                return
            if type(rate) in (float, int) and 1e-9 < rate < 1e12:
                self.rates.append(rate)
            self.active = self.samples
            self.samples += 1
            if self.samples % 2 == 0:
                self.target = time.monotonic() + self.remaining()

    def answer(self, tokens, elapsed):
        if (type(tokens) is int and 0 < tokens < 10**9 and type(elapsed) in (float, int)
                and 1e-9 < elapsed < 10**9):
            with self.lock:
                self.tokens += tokens
                self.seconds += elapsed

    def question(self, done, *, starting=True):
        with self.lock:
            if type(done) is not int or not self.done <= done <= self.questions:
                self.unknown = True
                return
            self.unknown = False
            self.active = self.speed + max(0, done if starting else done - 1)
            if done != self.done:
                self.done = done
                self.target = time.monotonic() + self.remaining()

    def cooldown(self):
        if not self.cooling:
            self.cooling = True
            if self.per_round and (self.done + 1) % self.per_round == 0:
                self.question(self.done + 1, starting=False)
            self.log(tr('轮间冷却'), '33')
            self.refresh()

    def station(self, position, section=None):
        self.section = section
        self.cooling = False
        if not self.total:
            return
        if type(position) is int and 1 <= position <= self.questions:
            self.question(position - 1)
        else:
            self.unknown = True
        self.refresh()

    def current_section(self, position):
        return self.section

    def levels(self):
        if self.quality and not self.questions and self.samples >= self.speed:
            return '', tr('等待评分站进度') if not self.complete else tr('能力'), None
        if not self.total:
            return '', tr('环境验收已完成') if self.complete else tr('模型正在回答'), None
        if self.unknown:
            return '', tr('等待评分站进度'), None
        index = min(self.active, self.total - 1)
        if index < self.speed:
            n, i = divmod(index, 2 * len(self.pairs))
            task, size = self.pairs[i // 2]
            group = tr(TASKS[task].split(' · ')[0])
            sub = tr(SIZES[size])
            start = next(j * 2 for j, pair in enumerate(self.pairs) if pair[0] == task)
            total = sum(pair[0] == task for pair in self.pairs) * 2
            within = self.samples - n * len(self.pairs) * 2
            return tr('测速'), tr('第 {}/{} 轮').format(n + 1, self.rounds), (
                (group, within - start, total), (sub, within - i // 2 * 2, 2))
        n, i = divmod(index - self.speed, self.per_round)
        within = self.done - n * self.per_round
        section = self.current_section(index - self.speed + 1)
        if isinstance(section, list) and len(section) == 5:
            suite, start, total, offset, count = section
            if (isinstance(suite, str) and suite in SUITES and all(type(v) is int for v in section[1:])
                    and 0 <= start <= offset <= i < offset + count <= start + total <= self.per_round):
                group, name = SUITES[suite]
                return tr('能力'), tr('第 {}/{} 轮').format(n + 1, self.quality), (
                    (tr(group), within - start, total), (name, within - offset, count))
        return '', tr('等待评分站进度'), None

    def lines(self, space, *, plain=False):
        now = time.monotonic()
        elapsed = int(now - self.started)
        left = 0 if self.complete else math.ceil(self.target - now)
        used = duration(elapsed)
        if self.complete or 0 < left < 10**10 and not self.unknown:
            total = duration(elapsed if self.complete else math.ceil(self.target - self.started))
            remaining, finish = duration(left), finish_time(time.time(), left)
            timing = f"{tr('已用')} {used}  {tr('预计总计')} {total}  {tr('剩余')} {remaining}  {tr('预计完成')} {finish}"
            if width(timing) > space:
                timing = f'{used}/{total} -{remaining} @{finish}'
                if width(timing) > space:
                    timing = f'{used}/{total} -{remaining} @{finish[5:-3]}'
        else:
            timing = f"{tr('已用')} {used}  ·  {tr('估算中')}"
        phase, turn, parts = self.levels()
        done = self.samples + self.done
        overall = tr('总进度')
        detail = turn
        if not self.total or self.quality and not self.questions:
            overall += ' —'
        elif self.unknown:
            overall += ' —/' + str(self.total)
        elif self.total:
            suffix = f'  {phase} {turn}' if parts else ''
            percent = f' {done * 100 // self.total}%'
            overall = meter(overall, done, self.total, None if plain else space - width(suffix + percent)) + percent + suffix
        if parts:
            half = None if plain else (space - 3) // 2
            detail = ' | '.join(meter(*item, half) for item in parts)
        return [clip(line, space) for line in (timing, overall, detail)]

    def style(self, text, code):
        return f'\033[{code}m{text}\033[0m' if self.size and self.color else text

    def write(self, text):
        self.stream.write(text)
        self.stream.flush()

    def reset(self):
        if self.size:
            self.write('\0337\033[r\0338\033[?25h')
            self.size = None

    def draw(self):
        with self.lock:
            size = terminal_size(self.stream)
            if size != self.size:
                self.reset()
                if size:
                    self.size = size
                    self.write('\n' * size[1] + f'\033[?25l\033[4;{size[1]}r\033[4;1H')
            if self.size:
                codes = ('1', '1;32' if self.complete else '1;36', '36')
                lines = self.lines(size[0])
                header = ''.join(f'\033[{i};1H\033[2K' + self.style(line, code)
                                 for i, (line, code) in enumerate(zip(lines, codes), 1))
                self.write('\0337' + header + '\0338')

    def log(self, text, code='36'):
        with self.lock:
            if not self.size:
                print(text, file=self.stream, flush=True)
                return
            stamp = self.style(time.strftime('%H:%M:%S '), '2')
            clean = ''.join(c if c.isprintable() else ' ' for c in text)
            self.write(stamp + self.style(clean, code) + '\r\n')

    def refresh(self):
        with self.lock:
            if self.size:
                self.draw()
            else:
                key = self.samples, self.done, self.active, self.unknown, self.complete, self.section
                if key != self.last_plain:
                    self.log(' · '.join(self.lines(140, plain=True)))
                    self.last_plain = key

    def finish(self):
        with self.lock:
            self.samples, self.done = self.speed, self.questions
            self.active = max(0, self.total - 1)
            self.complete, self.unknown = True, False
            self.refresh()

    @contextmanager
    def live(self):
        stop = threading.Event()

        def tick():
            while not stop.wait(1):
                self.draw()

        def terminate(signum, frame):
            raise SystemExit(128 + signum)

        thread = threading.Thread(target=tick, daemon=True)
        handle_term = (terminal_size(self.stream) and threading.current_thread() is threading.main_thread()
                       and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL)
        try:
            if handle_term:
                signal.signal(signal.SIGTERM, terminate)
            self.draw()
            if self.size:
                thread.start()
            elif self.total:
                self.refresh()
            yield self
        except (Exception, KeyboardInterrupt) as exc:
            if self.size:
                self.log(tr('评测中断' if isinstance(exc, KeyboardInterrupt) else '评测失败'), '1;31')
            raise
        finally:
            stop.set()
            try:
                if thread.ident is not None:
                    thread.join()
            finally:
                if handle_term:
                    signal.signal(signal.SIGTERM, signal.SIG_DFL)
                self.reset()
