"""No external network, model, GPU, payment or platform account needed."""
import ast
from base64 import b64decode
import hashlib
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build
from trident import client, messages, vps
from quick_v3.scripts import cli_i18n, performance
from types import SimpleNamespace


class Simulation(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        self.server.log.append((self.path, self.headers.get('Authorization')))
        if self.path == '/api/v3/version':
            return self.reply(dict(web='abcdef012345'))
        if self.path.startswith('/api/v3/status?estimate='):
            return self.reply(dict(forecast=dict(total=9, fixed=2, seconds=20)))
        if self.path == '/api/v3/status':
            return self.reply(dict(exam_papers=['quick-A', 'standard-A']))
        if self.path == '/new':
            self.send_response(200)
            self.send_header('Set-Cookie', 'trident_browser=anon; Path=/; HttpOnly')
            self.end_headers()
            return
        if self.path == '/api/v3/runner':
            return self.reply(dict(paper_available=True, wire=client.WIRE))
        if self.path == '/v1/models' and hasattr(self.server, 'models'):
            return self.reply({'data': self.server.models})
        if self.path == '/props' and hasattr(self.server, 'props'):
            return self.reply(self.server.props)
        if self.path == '/api/v1/models' and hasattr(self.server, 'api_models'):
            return self.reply(self.server.api_models)
        if self.path in getattr(self.server, 'inventory', {}):
            return self.reply(self.server.inventory[self.path])
        if getattr(self.server, 'telemetry', None):
            return self.reply({'data': [{'id': 'demo'}]} if self.path == '/v1/models'
                              else self.server.telemetry if self.path == '/v1/telemetry' else {})
        self.reply(dict(data=[dict(id='demo', engine='Example', version='2.5.1', gpu='Test GPU',
                                  quant='Q4_0', model_weight_bytes=222, model_path='/not/a/public/field')],
                        pid=876, last_response_id='hidden', private='example-model-key'))

    def prompt(self, settings):
        args = dict(seed=42, temperature=0, thinking_budget=settings['thinking_budget'])
        if settings['message_policy'] == 'responses':
            return dict(args, input='hello', max_output_tokens=settings['max_tokens'])
        return dict(args, messages=[dict(role='user', content='hello')], max_tokens=settings['max_tokens'])

    def do_POST(self):
        self.server.log.append((self.path, self.headers.get('Authorization')))
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path.startswith('/v1/'):
            self.server.requests.append((self.path, data))
        if self.path == '/v1/messages' and hasattr(self.server, 'messages'):
            return self.reply(dict(type='message', role='assistant', stop_reason='end_turn',
                                   content=[dict(type='thinking', thinking='private'), dict(type='text', text='visible')],
                                   usage=dict(input_tokens=10, output_tokens=7, output_tokens_details=dict(reasoning_tokens=4))))
        if self.path == '/api/v3/browser-submit':
            self.server.published = data, self.headers.get('X-Trident-Claim')
            return self.reply(dict(accepted=True, id='web-' + 'a'*32, claim_token='1999999999.'+'b'*32))
        if self.path == '/api/v3/browser-start':
            if self.headers.get('X-Trident-View') != 'progress':
                return self.send_error(400)
            exam = data['exam']
            self.server.station.append((exam, self.headers.get('Origin'), self.headers.get('Cookie')))
            if 'pause' in exam:
                self.server.paused = exam['pause']
                return self.reply(dict(paused=True))
            if 'restart' in exam:
                if exam['restart'] != self.server.paused or exam.get('detected') != 'e'*48:
                    return self.send_error(403)
                self.server.resumed = True
                return self.reply(dict(token='R'*40))
            if 'plan' in exam:
                return self.reply(dict(run='d'*48))
            if 'probe' in exam:
                return self.reply(dict(probe='e'*48))
            if 'task' in exam:
                if getattr(self.server, 'fail_ticket', None) == sum('task' in s for s, _, _ in self.server.station):
                    return self.send_error(503)
                from quick_v3.scripts.workloads import messages
                return self.reply(dict(messages=messages(exam['task'], exam['size'], exam['round']), proof=['1','2']))
            if 'paper' in exam:
                self.server.exam = exam
                return self.reply(dict(token='T'*40))
            if 'after' in exam or 'digest' in exam:
                return self.reply(dict(locked=True, checked=True))
            settings = self.server.exam
            if 'answer' in exam:
                if getattr(self.server, 'grader_failed', False):
                    self.server.grader_failed = False
                    return self.reply(dict(result=dict(paused=True, progress=0, infrastructure=True)))
                report = {k: settings[k] for k in ('paper', 'area', 'rounds', 'cooldown', 'max_tokens', 'thinking_budget')}
                return self.reply(dict(receipt='a'*64, result=dict(report, revision='v5.2', sections={'tools':[1,1]})))
            return self.reply(dict(progress=1, number=2 if getattr(self.server, 'resumed', False) else 1,
                                   step='b'*32, group='工具调用', suite='bfcl_v4', round=1,
                                   section=['bfcl_v4', 0, 9, 0, 3], prompt=self.prompt(settings)))
        if data.get('thinking_budget') and getattr(self.server, 'disconnect', False):
            self.close_connection = True
            return
        if self.path == '/v1/responses' and hasattr(self.server, 'responses'):
            self.server.responses.append(data)
            return self.reply(dict(status='completed', output=[dict(type='message', role='assistant',
                                   content=[dict(type='output_text', text='ok')])]))
        if self.path == '/v1/chat/completions' and getattr(self.server, 'fail_at', None) == len(self.server.log):
            return self.reply(dict(error='interrupted'))
        if self.path == '/v1/chat/completions' and hasattr(self.server, 'salts'):
            self.server.salts.append(data.get('cache_salt'))
        if self.path == '/api/v3/runner':
            self.server.station.append(data)
            if 'config' in data:
                return self.reply(dict(token='T'*40, wire=client.WIRE))
            if 'answer' in data:
                return self.reply(dict(result=dict(id='done', error='', missing=0, sections={})))
            return self.reply(dict(number=1, step='b'*32, prompt=self.prompt(self.server.station[0]['config'])))
        if data.get('chat_template_kwargs', {}).get('enable_thinking') is False:
            return self.reply(dict(choices=[dict(message=dict(content='import os\nclass A:\n    def run(self): pass',
                                                               reasoning_content='x'*201), finish_reason='stop')],
                                   usage=dict(prompt_tokens=48, completion_tokens=100)))
        self.reply(dict(choices=[dict(message=dict(role='assistant', content='hello example-model-key'),
                                      finish_reason='stop')], usage=dict(prompt_tokens=48, completion_tokens=4,
                                      completion_tokens_details=dict(thinking_budget_hit=True, reasoning_tokens=2)),
                        timings=dict(cache_n=0, prompt_ms=8, predicted_ms=30, predicted_per_second=100,
                                     spec_avg_accept='example-model-key', process_id=777)))


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.client = self.root / 'trident.py'
        self.client.write_bytes(build.build())

    def simulate(self):
        http = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), Simulation))
        http.log, http.station, http.requests = [], [], []
        threading.Thread(target=http.serve_forever, args=(.01,), daemon=True).start()
        self.addCleanup(http.shutdown)
        return http, 'http://127.0.0.1:' + str(http.server_port)

    def cli(self, *args, expected=0):
        env = {k: v for k, v in os.environ.items() if k in ('PATH', 'SYSTEMROOT', 'TEMP', 'TMP')}
        env.update(TRIDENT_API_KEY='example-model-key', TRIDENT_STATION_CODE='ab'*8, PYTHONUTF8='1')
        result = subprocess.run([sys.executable, '-I', self.client, *args], cwd=self.root,
                                env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=15)
        self.assertEqual(result.returncode, expected, result.stderr[-512:])
        self.assertNotIn(b'example-model-key', result.stderr + result.stdout)
        return result.stdout

    def test_reproducible_archive_and_language_schema(self):
        self.assertEqual(build.build(), self.client.read_bytes())
        values = {node.targets[0].id: ast.literal_eval(node.value)
                  for node in ast.parse(self.client.read_bytes()).body if isinstance(node, ast.Assign)}
        data = b64decode(values['PAYLOAD'])
        self.assertEqual(hashlib.sha256(data).hexdigest(), values['DIGEST'])
        with ZipFile(BytesIO(data)) as z:
            self.assertEqual(set(z.namelist()), {*build.FILES, 'quick_v3/SHA256SUMS'})
            for name in build.FILES:
                self.assertEqual(z.read(name), (build.ROOT / name).read_bytes())
        for lang in ('zh-Hans', 'zh-Hant', 'en', 'ja', 'ko'):
            spec = json.loads(self.cli('--describe', '--lang', lang))
            self.assertFalse(spec['station'])
            self.assertEqual(spec['telemetry'], 'full')
            if lang == 'en':
                self.assertNotRegex(self.cli('--help', '--lang', lang).decode(), '[一-龥]')
            self.assertIn('--minimal-telemetry', {f for arg in spec['options'] for f in arg['flags']})
        self.cli('--install', 'kit')
        self.assertTrue((self.root / 'kit/LICENSE').is_file())
        self.assertIn(b'https://ai.tarnik.au', self.cli('--help'))

    def interactive_speed(self, model, base, *extra, answers=()):
        argv = ['trident.py', '--lang', 'en', '--endpoint', model+'/v1', '--model', 'demo', '--no-gpu',
                '--out', str(self.root/'speed'), '--task', 'general', '--context', '2048', *extra]
        if base:
            argv += ['--platform', base]
        with (patch.object(sys, 'argv', argv), patch.object(sys.stdin, 'isatty', return_value=True),
              patch.dict(os.environ, TRIDENT_API_KEY='example-model-key', TRIDENT_PLATFORM_URL='', TRIDENT_SUBMIT_KEY=''),
              patch.object(vps.probe, 'ROOT', self.root), patch.object(os, 'umask'),
              patch('builtins.input', side_effect=answers), patch('sys.stdout', new_callable=StringIO) as out):
            vps.main()
        return out.getvalue()

    def test_speed_uses_public_tickets_and_exact_preview(self):
        for publish in (False, True):
            site, base = self.simulate()
            _, model = self.simulate()
            output = self.interactive_speed(model, base, '--owner', 'Test', '--notes', 'private note',
                                            answers=['v', '' if publish else 'n'])
            steps = [step for step, _, _ in site.station]
            self.assertEqual(steps[1]['plan']['mode'], 'speed')
            self.assertNotIn('thinking_budget', steps[1]['plan'])
            self.assertEqual(sum('task' in step for step in steps), 2)
            self.assertFalse(any('paper' in step or 'answer' in step for step in steps))
            self.assertEqual(steps[0]['probe'], steps[-2]['after'])
            self.assertFalse(any(auth or path.endswith(('/import', '/submit')) for path, auth in site.log))
            self.assertEqual(hasattr(site, 'published'), publish)
            self.assertFalse(list((self.root/'speed').rglob('session.json')))
            if publish:
                body, claim = site.published
                self.assertEqual(claim, '1')
                self.assertEqual(steps[-1]['digest'], vps.website._digest(body))
                self.assertTrue({'report', 'ticket'}.isdisjoint(body))
                self.assertEqual(body['config'], {'owner':'Test', 'context':2048})
                self.assertEqual((len(body['speed']), len(body['ranking']['speed'])), (4, 2))
                self.assertIn(json.dumps(body, ensure_ascii=False), output)
                self.assertIn('/?ranking=speed#claim=', output)
                for secret in ('example-model-key', model, 'private note', 'hello'):
                    self.assertNotIn(secret, json.dumps([steps, body]))

    def test_speed_offline_fallback_never_imports_or_repeats_pairs(self):
        for failed in (0, 2):
            site, base = self.simulate()
            model, url = self.simulate()
            site.fail_ticket = failed
            if not failed:
                site.shutdown()
                site.server_close()
            output = self.interactive_speed(url, base, '--minimal-telemetry')
            self.assertIn('Continuing locally', output)
            self.assertEqual(len(model.requests), 4)
            self.assertFalse(any(p.endswith(('submit', 'import')) for p, _ in site.log))
        self.assertEqual(len(list((self.root/'speed').glob('*.json'))), 2)

    def test_speed_resume_preserves_tickets_or_stays_local(self):
        for online in (True, False):
            site, base = self.simulate()
            model, url = self.simulate()
            model.fail_at = 5
            previous = set((self.root/'speed').rglob('checkpoint.json'))
            with self.assertRaises(SystemExit), patch('sys.stderr', new_callable=StringIO):
                self.interactive_speed(url, base if online else None, '--minimal-telemetry')
            path, = set((self.root/'speed').rglob('checkpoint.json')) - previous
            self.assertEqual(len(json.loads(path.read_bytes())['pairs'][0]), 2)
            self.assertEqual((path.parent/'session.json').exists(), online)
            model.requests.clear()
            self.interactive_speed(url, base, '--minimal-telemetry', '--resume', path.parent.name,
                                   answers=['y'] if online else [])
            self.assertEqual(len(model.requests), 2)
            # Only the interrupted second pair needs a fresh ticket.
            tickets = [s['size'] for s, _, _ in site.station if 'task' in s]
            self.assertEqual(tickets, ['short', '1024', '1024'] if online else [])
            if online:
                body, _ = site.published
                self.assertEqual(len(body['ranking']['speed']), 2)
                self.assertNotIn('metadata', body)
            else:
                self.assertFalse(site.log)

    def test_public_exam_without_private_station(self):
        for mode in ('ability', 'full'):
            http, base = self.simulate()
            _, model = self.simulate()
            output = self.cli('--endpoint', model+'/v1', '--mode', mode, '--paper', 'quick-A', '--area', 'tools',
                              '--cooldown', '0', '--context', '2K', '--task', 'general', '--platform', base,
                              '--no-gpu', '--out', mode, '--lang', 'en').decode()
            self.assertNotIn('\033', output)
            self.assertIn('Overall 4/13' if mode == 'full' else 'Overall 0/9', output)
            self.assertIn('Tool calling 0/9 | BFCL V4 0/3', output)
            self.assertIn('100%', output)
            self.assertIn('Est. total', output)
            steps = [s for s, _, _ in http.station]
            self.assertTrue(all(o == base and c == 'trident_browser=anon' for _,o,c in http.station))
            self.assertFalse(any(auth for _, auth in http.log))
            self.assertEqual(any('task' in s for s in steps), mode == 'full')
            self.assertEqual(steps[1]['plan']['mode'], mode)
            self.assertEqual(steps[1]['plan']['thinking_budget'], 16384)
            self.assertFalse(http.exam['auto_review'])
            self.assertEqual(steps[-3]['answer']['model'], 'browser')
            self.assertEqual(set(steps[-3]['answer']['timings']), set())
            self.assertIn('after', steps[-2])
            self.assertRegex(steps[-1]['digest'], '^[a-f0-9]{64}$')
            self.assertFalse(any(path.endswith(('runner','browser-submit')) for path,_ in http.log))
            self.assertNotIn('example-model-key', json.dumps(steps))
            self.assertNotIn(model, json.dumps(steps))
            file, = (self.root / mode).glob('receipt-*.json')
            self.assertEqual(json.loads(file.read_text())['result']['sections'], {'tools':[1,1]})

    def test_resume_public_exam_in_new_process(self):
        for mode in ('ability', 'full'):
            site, base = self.simulate()
            model, url = self.simulate()
            model.disconnect = True
            args = ['--endpoint', url+'/v1', '--mode', mode, '--area', 'tools', '--paper', 'quick-A',
                    '--message-policy','compatible','--task','general','--context','2K','--no-gpu',
                    '--platform', base, '--out', mode]
            output = self.cli(*args, expected=2)
            file, = (self.root / mode / 'ability-jobs').glob('*/session.json')
            self.assertIn(file.parent.name.encode(), output)
            self.assertGreater(json.loads(file.read_text())['clock']['elapsed'], 0)
            self.assertNotRegex(file.read_text(), 'example-model-key|hello|answer|prompt_text')
            self.assertEqual(file.parent.stat().st_mode & 0o077, 0)
            model.disconnect = False
            calls = len(model.requests)
            self.cli(*args,'--resume',file.parent.name,'--paper','standard-A',expected=2)
            self.assertTrue(file.exists())
            self.cli(*args,'--resume',file.parent.name)
            self.assertFalse(file.exists())
            self.assertEqual(len(model.requests),calls+1)
            self.assertTrue(site.resumed)
            self.assertEqual(sum('paper' in step for step,_,_ in site.station),1)
            self.assertEqual(next(step['number'] for step,_,_ in site.station if 'answer' in step),2)

    def test_grader_pause_resumes_at_next_request(self):
        site, base = self.simulate()
        model, url = self.simulate()
        site.grader_failed = True
        args = ['--endpoint', url+'/v1', '--mode', 'ability', '--area', 'tools', '--paper', 'quick-A',
                '--message-policy', 'compatible', '--no-gpu', '--platform', base, '--out', 'exam']
        self.cli(*args, expected=2)
        file, = (self.root / 'exam' / 'ability-jobs').glob('*/session.json')
        self.assertEqual(site.paused, file.parent.name)
        self.assertFalse(list((self.root / 'exam').glob('receipt-*.json')))
        self.cli(*args, '--resume', site.paused)
        self.assertFalse(file.exists())
        self.assertEqual([s['number'] for s, _, _ in site.station if 'answer' in s], [1, 2])
        self.assertEqual(sum(bool(q.get('thinking_budget')) for _, q in model.requests), 2)

    def test_public_generation_settings_and_receipts(self):
        for policy, maximum, budget in [('compatible', 8192, 4096), ('responses', 16384, 8192),
                                        ('messages', 8192, 2500), ('compatible', 65536, 16384)]:
            with self.subTest(policy=policy, maximum=maximum):
                site, base = self.simulate()
                model, url = self.simulate()
                model.responses, model.messages = [], True
                args = ['--thinking-budget', str(budget), '--no-auto-review'] if policy == 'messages' else []
                out = self.cli('--endpoint', url+'/v1', '--platform', base, '--mode', 'ability', '--lang', 'en',
                               '--paper', 'quick-A', '--message-policy', policy, '--context', '32K', '--no-gpu',
                               '--max-tokens', str(maximum), '--out', str(site.server_port), *args).decode()
                self.assertEqual('marked wrong' in out, maximum <= 16384)
                self.assertIn('BFCL V4', out)
                plan = next(s['plan'] for s, _, _ in site.station if 'plan' in s)
                self.assertEqual(plan['context'], 2048)
                self.assertEqual(plan['thinking_budget'], budget)
                self.assertEqual(site.exam['auto_review'], not args)
                route, payload = model.requests[-1]
                self.assertEqual(payload.get('max_output_tokens', payload.get('max_tokens')), maximum)
                if policy == 'messages':
                    self.assertEqual(route, '/v1/messages')
                    self.assertEqual(payload['thinking'], dict(type='enabled', budget_tokens=budget))
                    self.assertFalse({'seed', 'temperature', 'thinking_budget'} & payload.keys())
                    answer = next(s['answer'] for s, _, _ in site.station if 'answer' in s)
                    self.assertEqual(answer['usage']['completion_tokens_details']['reasoning_tokens'], 4)
                    self.assertEqual(answer['choices'][0]['message']['content'], 'visible')
                else:
                    self.assertEqual((payload['seed'], payload['temperature'], payload['thinking_budget']), (42, 0, budget))
                receipt, = (self.root / str(site.server_port)).glob('receipt-*.json')
                self.assertEqual(json.loads(receipt.read_bytes())['result']['thinking_budget'], budget)

    def test_bad_budget_rejected_before_model_call(self):
        model, url = self.simulate()
        for value in ('1023', '8192', '1.5'):
            self.cli('--mode', 'ability', '--max-tokens', '8192', '--thinking-budget', value,
                     '--endpoint', url+'/v1', '--platform', url, expected=2)
        self.assertFalse(model.log)
        data = dict(mode='ability', endpoint=url+'/v1', model='demo', api_key='', max_tokens=8192, thinking_budget=2500)
        prompt = dict(messages=[dict(role='user', content='hello')], seed=42, temperature=0, max_tokens=8192)
        for extra in ({}, dict(thinking_budget=2499), dict(max_tokens=4096, thinking_budget=2500)):
            with self.assertRaisesRegex(ValueError, 'Invalid generation settings'):
                client.complete(data, prompt | extra)
        self.assertFalse(model.log)

    def test_speed_limits_for_full_run_with_unreported_context(self):
        site, base = self.simulate()
        model, url = self.simulate()
        output = self.cli('--mode', 'full', '--task', 'all', '--context', '48000', '--no-gpu', '--lang', 'en',
                          '--endpoint', url+'/v1', '--platform', base, '--message-policy', 'compatible',
                          '--max-tokens', '8192', '--thinking-budget', '1024').decode()
        self.assertIn('384', output)
        self.assertIn('512', output)
        self.assertIn('Peak decode', output)
        self.assertEqual({req['max_tokens'] for _, req in model.requests[:-1]}, {384, 512})
        self.assertFalse(any('thinking_budget' in req for _, req in model.requests[:-1]))
        self.assertEqual(model.requests[-1][1]['thinking_budget'], 1024)
        plan = next(s['plan'] for s, _, _ in site.station if 'plan' in s)
        self.assertEqual(plan['context'], 48000)

    def test_peak_exclusions_and_draft_privacy(self):
        rows = [dict(tg=12, pp=25, tokens=50), dict(tg=80, pp=170, tokens=30, cache=30, decode_estimated=True),
                dict(tg=100, pp=120, tokens=30, _early_cutoff=True), dict(tg=8, pp=100, tokens=30, _no_prefill=True),
                dict(tg=60, pp=90, tokens=30, code_invalid=True)]
        with patch('builtins.print') as display:
            vps.quick._show_peaks([dict(speed=rows)])
            self.assertEqual([c.args[1] for c in display.call_args_list], ['12.0', '25.0'])
            self.assertFalse(any(k.startswith('_') for row in rows for k in row))
            display.reset_mock()
            vps.quick._show_peaks([dict(speed=[rows[1]])])
            self.assertEqual(display.call_args.args[1], '≈80.0')
            display.reset_mock()
            vps._diagnostic('Speed test', dict(mode='speed', endpoint='private', label='private', api_key='private',
                                              model='private', notes='private'), ValueError('private'))
            self.assertIn('issues/new?', str(display.call_args_list))
            self.assertNotIn('private', str(display.call_args_list))

    def test_stream_estimates_use_network_times_and_prefer_engine_measurements(self):
        start = b'data: {"choices":[{"delta":{"reasoning_content":"a"}}]}\n\n'
        end = (b'data: {"choices":[{"delta":{"content":"b"},"finish_reason":"stop"}]}\n\n'
               b'data: {"choices":[],"usage":{"prompt_tokens":900,"completion_tokens":101}}\n\n'
               b'data: [DONE]\n\n')
        def sample(blocks, **timings):
            with patch.object(performance.time, 'perf_counter', side_effect=[.25, 1.25]):
                raw = performance._read_stream(SimpleNamespace(read1=lambda _: next(blocks, b'')), 0)
            raw['timings'].update(timings)
            return performance.normalize(dict(task='general', case='1024-first', elapsed_s=1.25,
                                              prompt_sha256='test', raw=raw))
        row = sample(iter([start, end]))
        self.assertEqual((row['tg'], row['ttft_ms'], row['decode_sample_ms']), (100, 250, 1000))
        self.assertTrue(row['decode_estimated'])
        row = sample(iter([start, end]), predicted_per_second=83, ttft_ms=110)
        self.assertEqual((row['tg'], row['ttft_ms']), (83, 110))
        self.assertNotIn('decode_estimated', row)
        self.assertIsNone(sample(iter([start+end]))['tg'])
        self.assertIsNone(sample(iter([start, end]), timing_complete=False)['tg'])
        for partial in (dict(timing_complete=False, predicted_per_second=428),
                        dict(untimed_tokens=1, decode_tokens_per_second=180),
                        dict(timing_complete=True, timed_tokens=98, injected_tokens=2, predicted_per_token_ms=5)):
            row = sample(iter([start, end]), **partial)
            self.assertIsNone(row['tg'])
            self.assertFalse(row['timing_complete'])
            self.assertNotIn('decode_estimated', row)
            self.assertEqual(row['end_rate'], 101 / 1.25)
        self.assertEqual(sample(iter([start, end]), timed_tokens=99, injected_tokens=2,
                                decode_tokens_per_second=180)['tg'], 180)

    def test_speed_rejects_invalid_samples_without_replaying_generation(self):
        for content, reason, count in [('', 'stop', 10), ('x', 'content_filter', 10),
                                       ('x', 'length', 385), ('x', 'stop', None)]:
            for stream in (False, True):
                args = SimpleNamespace(model='demo', api_key='', url='http://localhost/v1')
                choice = {'delta' if stream else 'message': {'content':content}, 'finish_reason':reason}
                body = dict(choices=[choice])
                if count:
                    body['usage'] = dict(prompt_tokens=10, completion_tokens=count)
                raw = json.dumps(body).encode()
                response = BytesIO(b'data: '+raw+b'\n\ndata: [DONE]\n\n' if stream else raw)
                response.headers = {'Content-Type':'text/event-stream' if stream else 'application/json'}
                with self.subTest(choice=choice), patch('urllib.request.build_opener') as build_opener:
                    build_opener.return_value.open.return_value = response
                    with self.assertRaises(ValueError):
                        performance.request(args, [], 384)
                    build_opener.return_value.open.assert_called_once()

    def test_minimal_speed_json_no_upload_or_model_responses(self):
        http, base = self.simulate()
        self.cli('--platform', base, '--endpoint', base+'/v1', '--rounds', '1', '--task', 'all', '--context', '2048',
                 '--minimal-telemetry', '--owner', 'Example', '--out', 'measurements')
        path, = (self.root / 'measurements').glob('*.json')
        doc = json.loads(path.read_bytes())
        self.assertEqual(doc['trident']['owner'], 'Example')
        self.assertEqual(doc['protocol'], 'quick-v3')
        self.assertEqual(len(doc['runs'][0]['speed']), 26)
        for sample in doc['runs'][0]['speed'][-2:]:
            self.assertTrue(sample['code_invalid'] and sample['code_thinking'])
            self.assertNotIn('reasoning_content', sample)
        self.assertEqual([p for p, _ in http.log], ['/v1/models'] + ['/v1/chat/completions'] * 26)
        self.assertTrue(all(token == 'Bearer example-model-key' for _, token in http.log))
        for p in (self.root / 'measurements').rglob('*'):
            if p.is_file():
                for value in (b'example-model-key', b'hello', b'127.0.0.1'):
                    self.assertNotIn(value, p.read_bytes())

    def test_station_selects_protocol_before_exam(self):
        for responses, override in ((True, False), (False, False), (True, True)):
            http, base = self.simulate()
            if responses:
                http.responses = []
            flags = ['--message-policy', 'compatible'] if override else []
            self.cli('--station', base, '--endpoint', base+'/v1', '--mode', 'ability', '--no-gpu',
                     '--out', str(http.server_port), *flags)
            policy = http.station[0]['config']['message_policy']
            if responses and not override:
                self.assertEqual(policy, 'responses')
                self.assertEqual([(r['input'], r['max_output_tokens']) for r in http.responses], [('ping', 16), ('hello', 32768)])
                self.assertNotIn('thinking_budget', http.responses[0])
                self.assertEqual(http.responses[1]['thinking_budget'], 16384)
                self.assertFalse(any(path.endswith('/chat/completions') for path, _ in http.log))
            else:
                self.assertEqual(policy, 'compatible')
                if override:
                    self.assertFalse(http.responses)
            self.assertNotIn('example-model-key', json.dumps(http.station))

    def test_busy_endpoint_does_not_switch_exam_protocol(self):
        for status in (None, 429, 503):
            with patch.object(vps.probe, '_post_probe', return_value=(status, '', b'')) as post:
                url = vps.quick.model_endpoint({'endpoint': 'http://127.0.0.1/v1'})
                self.assertFalse(vps.probe._capabilities(url, '', 'demo', False, station=True, exam_only=True))
                post.assert_called_once()

    def test_authorized_station_minimal_round_trip(self):
        http, base = self.simulate()
        self.assertTrue(json.loads(self.cli('--station', base, '--describe'))['station'])
        self.cli('--station', base, '--endpoint', base+'/v1', '--mode', 'ability', '--paper', 'quick-B',
                 '--model', 'demo', '--minimal-telemetry', '--out', 'exam')
        self.assertEqual([p for p, _ in http.log if p.startswith('/v1/')], ['/v1/chat/completions'])
        self.assertEqual(http.station[0]['config']['paper'], 'quick-B')
        self.assertEqual(http.station[0]['config']['message_policy'], 'compatible')
        self.assertEqual(http.station[-1]['answer']['model'], 'demo')
        self.assertTrue(http.station[-1]['answer']['usage']['completion_tokens_details']['thinking_budget_hit'])
        self.assertNotIn('process_id', http.station[-1]['answer']['timings'])
        self.assertNotIn('example-model-key', json.dumps(http.station))
        self.assertNotIn(base, json.dumps(http.station))
        self.assertEqual(http.station[0]['wire'], client.WIRE)
        self.assertEqual(http.station[-1]['step'], 'b'*32)
        self.assertNotIn('code', http.station[-1])
        self.assertNotIn('ab'*8, next((self.root/'exam').glob('receipt-*.json')).read_text())
        self.assertTrue(all(not token for path, token in http.log if path == '/api/v3/runner'))
        self.assertEqual(len(list((self.root / 'exam').glob('receipt-*.json'))), 1)

    def test_reject_ambiguous_or_truncated_wire_data(self):
        bad = dict(model='other', gpu='Other GPU', engine_version='9.9')
        self.assertFalse(vps.probe._model_record({'models': [bad]}, 'demo'))
        self.assertFalse(vps.probe._endpoint_fields(dict(bad, model_alias='demo'), 'demo'))
        for data in (b'{"id":"a","id":"b"}', b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'):
            with self.assertRaises(ValueError):
                messages.read(data)
        for target in ('https://example.net/path', 'https://name@example.net', 'http://example.net', 'https://example.net?x'):
            self.cli('--station', target, '--describe', expected=2)
        self.cli('--endpoint', 'http://example.net/v1', '--allow-online', expected=2)
        self.cli('--endpoint', 'https://example.net/v1', expected=2)

    def test_speed_checkpoint_matches_settings_and_preserves_completed_pairs(self):
        http, base = self.simulate()
        args = ['--endpoint', base+'/v1', '--context', '2048', '--task', 'general', '--minimal-telemetry']
        http.fail_at = 5
        self.cli(*args, expected=2)
        checkpoint, = (self.root / 'trident-runs').rglob('checkpoint.json')
        text = checkpoint.read_text()
        for value in ('example-model-key', base, 'hello'):
            self.assertNotIn(value, text)
        state = json.loads(text)
        saved = state['pairs'][0]
        self.assertEqual(len(saved), 2)
        # A pre-fix checkpoint may include the engine's partial rate.
        saved[0].update(timing_complete=False, tg=428)
        checkpoint.write_text(json.dumps(state))
        resume = ['--resume', checkpoint.parent.name]
        self.cli(*args, *resume, '--rounds', '2', expected=2)
        http.log.clear()
        out = self.cli(*args, *resume, '--lang', 'en')
        self.assertIn(b'Overall 2/4', out)
        self.assertIn(b'Overall 4/4 100%', out)
        self.assertNotIn(b'\033', out)
        self.assertEqual([p for p, _ in http.log], ['/v1/models'] + ['/v1/chat/completions']*2)
        path, = (self.root / 'trident-runs').glob('*.json')
        rows = json.loads(path.read_bytes())['runs'][0]['speed']
        self.assertNotIn('clock', path.read_text())
        self.assertEqual(rows[:2], [dict(saved[0], tg=None), saved[1]])
        self.assertEqual(json.loads(checkpoint.read_bytes())['pairs'][0], saved)
        self.assertEqual(len(rows), 4)

    def test_plain_progress_in_each_language(self):
        _, base = self.simulate()
        for lang, elapsed, overall in [('zh-Hans', '已用', '总进度'), ('zh-Hant', '已用', '總進度'),
                                       ('en', 'Elapsed', 'Overall'), ('ja', '経過', '全体'), ('ko', '경과', '전체')]:
            with self.subTest(lang=lang):
                output = self.cli('--lang', lang, '--endpoint', base+'/v1', '--task', 'general', '--context', '2048',
                                  '--minimal-telemetry', '--out', lang).decode()
                self.assertNotIn('\033', output)
                self.assertIn(elapsed, output)
                self.assertIn(overall + ' 4/4 100%', output)

    def test_post_check_blocks_changed_build_without_upload(self):
        http, base = self.simulate()
        before = dict(engine='Example', engine_version='2.5.1', engine_binary_sha256='a'*64)
        after = dict(before, engine_binary_sha256='b'*64)
        with (patch.object(sys, 'argv', ['trident.py', '--endpoint', base+'/v1', '--model', 'demo',
                                         '--task', 'general', '--out', str(self.root)]),
              patch.object(vps.probe, 'ROOT', self.root), patch.object(vps, '_upload') as upload,
              patch.object(vps.probe, 'probe', side_effect=[before, after]),
              patch.dict(os.environ, TRIDENT_API_KEY=''), patch.object(os, 'umask'), patch('builtins.print'),
              self.assertRaises(SystemExit) as exit_code):
            vps.main()
        self.assertEqual(exit_code.exception.code, 1)
        upload.assert_not_called()
        self.assertFalse(json.loads(next(self.root.glob('*.json')).read_bytes())['configuration_verified'])

    def test_auto_plan_and_per_pair_isolation(self):
        http, base = self.simulate()
        http.models = [dict(id='demo', max_model_len=32768, capabilities={'cache_salt': True})]
        http.salts = []
        self.cli('--endpoint', base+'/v1', '--task', 'general', '--no-gpu', '--out', 'auto')
        doc = json.loads(next((self.root/'auto').glob('*.json')).read_bytes())
        self.assertEqual((doc['context'], doc['rounds']), (32768, 1))
        self.assertEqual(len(http.salts), 6)
        self.assertEqual(http.salts[::2], http.salts[1::2])
        self.assertEqual(len(set(http.salts)), 3)
        self.assertNotIn(http.salts[0], json.dumps(doc))

    def test_gpu_totals_require_exact_process_devices(self):
        cards = [dict(name='V100', power=250, memory=16*1024**3, minor=i) for i in (0, 1)]
        cards.append(dict(name='T1000', power=50, minor=2))
        with patch.object(vps.probe, '_nvml_gpus', return_value=cards):
            gpu = vps.probe._gpu_hardware({0, 1})
            self.assertEqual((gpu['gpu'], gpu['gpu_count'], gpu['gpu_power_limit_w'], gpu['vram_gb']),
                             ('V100', 2, 500, 32))
            self.assertFalse(vps.probe._gpu_hardware({0, 3}))
            self.assertFalse(vps.probe._gpu_hardware(set()))

    def test_model_bound_gpu_alias(self):
        http, base = self.simulate()
        http.telemetry = dict(model='demo', gpu_name='Example GPU', gpu_power_limit_w=245)
        self.cli('--endpoint', base+'/v1', '--context', '2048', '--task', 'general', '--rounds', '1',
                 '--no-gpu', '--out', 'measurements')
        doc = json.loads(next((self.root/'measurements').glob('*.json')).read_bytes())
        meta = doc['trident']['metadata']
        self.assertEqual((doc['gpu'], meta.get('gpu_source'), meta['gpu_power_limit_w']),
                         ('Example GPU', 'api', 245))
        for extra in (dict(model='other'), dict(model=''), dict(gpu='Other GPU')):
            self.assertNotIn('gpu', vps.probe._endpoint_fields(http.telemetry | extra, 'demo'))

    def test_model_quantization_level_is_bound_and_read_only(self):
        http, base = self.simulate()
        http.telemetry = dict(model='demo', engine_name='Tarnik', backend='custom', track='custom', quantization=None)
        row = dict(model='demo', details=dict(quantization_level='custom'))
        config = dict(endpoint=base+'/v1', model='demo', no_gpu=True)
        with (patch.object(vps.probe, '_local_command', return_value=[]),
              patch.object(vps.probe, '_host_hardware', return_value={})):
            for rows in ([dict(row, model='other')], [row, row], [dict(row, details=dict(row['details'], model='other'))],
                         [dict(row, details=dict(quantization_level='/private/path'))]):
                http.inventory = {'/api/ps': dict(models=rows)}
                self.assertNotIn('quant', vps.probe.probe(config))
            for path in ('/api/ps', '/api/tags'):
                http.inventory = {path: dict(models=[row])}
                for scan in (False, True):
                    result = vps.probe.probe(dict(config, verify_inventory=scan))
                    self.assertEqual(result['quant'], 'custom')
                    self.assertEqual(vps.website.metadata(result, 'demo')['quant'], 'custom')
            http.models = [dict(id='demo', quantization='Q4_0')]
            self.assertEqual(vps.probe.probe(dict(config, verify_inventory=True))['quant'], 'q4_0')
            self.assertEqual(vps.probe.probe(dict(config, metadata={'quant': 'manual'}))['quant'], 'manual')
            http.models = [dict(id='demo', details=dict(quantization_level='custom'))]
            http.log.clear()
            self.assertEqual(vps.probe.probe(config)['quant'], 'custom')
            self.assertNotIn(('/api/ps', None), http.log)
        self.assertFalse(http.requests)

    def test_tarnik_model_alias_uses_verified_runtime_telemetry(self):
        http, base = self.simulate()
        primary, alias = 'qwen4-35b-a3b', 'Qwen4-35B-A3B'
        stamp = 'tarnik-0.5.1-rc.1-45091db-rust-host'
        http.models = [dict(id=name, owned_by='qwen4_fast', context_length=131072) for name in (primary, alias)]
        http.props = dict(model_alias=primary, build_info=stamp,
                          default_generation_settings=dict(n_ctx=131072), modalities=dict(vision=True))
        http.api_models = dict(models=[dict(key=name, loaded_instances=[dict(id=primary)])
                                       for name in (primary, alias)])
        http.telemetry = dict(model=primary, service='qwen4_fast', track='iq3_xxs', mode='hybrid',
                              backend='iq3_xxs', gpu_name='NVIDIA GeForce RTX 3080 Ti',
                              memory_type='vram', gpu_vram_total_mb=12288)
        with patch.object(vps.probe, '_is_local', return_value=False):
            for model in (primary, alias):
                result = vps.probe.probe(dict(endpoint=base+'/v1', model=model, no_gpu=True))
                self.assertEqual((result['model'], result['engine'], result['engine_version'], result['engine_variant']),
                                 (model, 'Tarnik', '0.5.1-rc.1', 'rust-host'))
                self.assertEqual((result['gpu'], result['vram_gb'], result['quant'], result['context']),
                                 ('NVIDIA GeForce RTX 3080 Ti', 12, 'iq3_xxs', 131072))
                self.assertTrue(result['vision'])
                self.assertNotIn('engine_build', result)
            self.assertIn(('/api/v1/models', None), http.log)
            alias_result = vps.probe.probe(dict(endpoint=base+'/v1', model=alias, no_gpu=True))
            self.assertEqual(alias_result['model_alias'], primary)
            commit = '45091db' + 'a'*33
            http.telemetry.update(engine_name='Tarnik', engine_version=stamp, build_info=stamp,
                                  engine_build=commit, engine_binary_sha256='b'*64, model_id=primary,
                                  kv_type='int8', prefill_chunk_size=8192, gpu_driver_version='620.85.02',
                                  sampling_enabled=True, vision_enabled=True, vision_device='cpu', kv_resident_tokens=65536,
                                  gpu_temp_c=48, gpu_util_pct=0, sampling_candidate_limit=64, dflash_enabled=True)
            config = dict(endpoint=base+'/v1', model=alias, no_gpu=True)
            current = vps.probe.probe(config)
            self.assertEqual((current['engine_build'], current['engine_binary_sha256']), (commit, 'b'*64))
            public = vps.website.metadata(current, alias)
            self.assertEqual([public[k] for k in ('sampling', 'vision', 'kv_resident', 'gpu_temp_c', 'gpu_util_pct',
                             'sampling_candidate_limit', 'dflash_enabled')], [True, 'cpu', 65536, 48, 0, 64, True])
            self.assertTrue({'pid', 'api_key_valid', 'board', 'storage', 'last_response_id'}.isdisjoint(public))
            self.assertEqual((current['kv'], current['prefill'], current['gpu_driver']), ('int8', 8192, '620.85.02'))
            for invalid in (dict(engine_build='c'*40), dict(engine_build=stamp), dict(engine_name='other'),
                            dict(engine_version=stamp.replace('45091db', '7777777')), dict(model_id=alias)):
                with self.subTest(invalid=invalid), patch.dict(http.telemetry, invalid):
                    self.assertTrue(set(vps.probe.BUILD_FIELDS).isdisjoint(vps.probe.probe(config)))
            http.telemetry['memory_type'] = 'unified'
            self.assertNotIn('vram_gb', vps.probe.probe(dict(endpoint=base+'/v1', model=alias, no_gpu=True)))
            http.telemetry['memory_type'] = 'vram'
            http.log.clear()
            minimal = vps.probe.probe(dict(endpoint=base+'/v1', model=alias, minimal_telemetry=True, no_gpu=True))
            self.assertEqual(minimal, {'model': alias, 'context': 131072})
            self.assertEqual(http.log, [('/v1/models', None)])
            with (patch.object(vps.probe, '_is_local', return_value=True),
                  patch.object(vps.probe, '_host_hardware', return_value={}),
                  patch.object(vps.probe, '_local_command', return_value=[])):
                scanned = vps.probe.probe(dict(endpoint=base+'/v1', model=alias, no_gpu=True, verify_inventory=True))
            self.assertEqual((scanned['engine'], scanned['engine_version'], scanned['gpu'], scanned['vram_gb']),
                             ('Tarnik', '0.5.1-rc.1', 'NVIDIA GeForce RTX 3080 Ti', 12))
        for model, out in ((primary, 'primary'), (alias, 'alias')):
            self.cli('--endpoint', base+'/v1', '--model', model, '--no-gpu', '--context', '2048',
                     '--task', 'general', '--out', out)
            path, = (self.root/out).glob('*.json')
            meta = json.loads(path.read_bytes())['trident']['metadata']
            self.assertEqual((meta['engine'], meta['engine_version'], meta['engine_build'], meta['vram_gb']),
                             ('Tarnik', '0.5.1-rc.1', commit, 12))
        rows = http.api_models['models']
        conflict = dict(key=alias, loaded_instances=[dict(id=alias)])
        for mapping in ([], rows[:1], [rows[0], conflict], [*rows, conflict]):
            http.api_models = dict(models=mapping)
            with self.subTest(mapping=mapping), patch.object(vps.probe, '_is_local', return_value=False):
                isolated = vps.probe.probe(config)
                self.assertTrue({'model_alias', 'gpu', 'engine', 'vram_gb', 'quant', *vps.probe.BUILD_FIELDS}.isdisjoint(isolated))

    def test_full_metadata_and_local_only_by_default(self):
        http, base = self.simulate()
        output = self.cli('--endpoint', base+'/v1', '--rounds', '1', '--task', 'general',
                          '--context', '2048', '--no-gpu', '--out', 'measurements', '--lang', 'en')
        self.assertIn(b'Results saved locally only', output)
        doc = json.loads(next((self.root/'measurements').glob('*.json')).read_bytes())
        metadata = doc['trident']['metadata']
        self.assertEqual((metadata['engine'], metadata['engine_version'], metadata['gpu'], metadata['model_weight_bytes']),
                         ('Example', '2.5.1', 'Test GPU', 222))
        self.assertEqual(metadata['gpu_source'], 'api')
        self.assertIsNone(doc['runs'][0]['speed'][0]['accept'])
        paths = [path for path, _ in http.log]
        self.assertTrue({'/v1/models','/props','/health','/v1/telemetry'} <= set(paths))
        self.assertNotIn('/api/v3/submit', paths)
        for field in ('pid', 'last_response_id', 'model_path'):
            self.assertNotIn(field, metadata)
        for sensitive in ('example-model-key', base, '/not/a/public/field', 'hello'):
            self.assertNotIn(sensitive, json.dumps(doc))

    def test_public_gpu_capacity_matches_browser_schema(self):
        for raw, expected in [('16 | 16', 16), ('16 | 24', None), ('?', None), (24, 24)]:
            info = vps.website.metadata(dict(gpu_source='process', vram_per_gpu_gb=raw), 'demo')
            self.assertEqual(info.get('vram_per_gpu_gb'), expected)

    def test_wizard_public_ability_all_languages(self):
        station, base = self.simulate()
        model, url = self.simulate()
        model.models = [dict(id='demo', context_length=131072)]
        for lang, enter in [('zh-Hans', '回车'), ('zh-Hant', 'Enter'), ('en', 'Enter'), ('ja', 'Enter'), ('ko', 'Enter')]:
            with self.subTest(lang=lang):
                argv = ['trident.py', '--wizard', '--lang', lang, '--platform', base, '--endpoint', url+'/v1',
                        '--no-gpu', '--out', str(self.root/lang)]
                # Accept the web language, then select an exam and decline publication.
                answers = iter(['', '', '3', '1', '', '', '', '8192', '1023', '8192', '2500', 'n', '', '', '', '', '', 'n'])
                prompts = []
                def answer(prompt):
                    prompts.append(prompt)
                    return next(answers)
                with (patch.object(sys, 'argv', argv), patch.object(sys.stdin, 'isatty', return_value=True),
                      patch.dict(os.environ, TRIDENT_API_KEY=''), patch.object(vps, '_read_key', return_value=''),
                      patch.object(os, 'umask'), patch('builtins.input', side_effect=answer), patch('sys.stdout', new_callable=StringIO) as out,
                      patch.object(vps.probe, '_local_command', return_value=[]),
                      patch.object(vps.probe, '_host_hardware', return_value={})):
                    vps.main()
                title = f'Tarnik AI Benchmark · CLI {vps.CLIENT_REVISION}'
                self.assertEqual(out.getvalue().splitlines()[:2], [title, vps.tr('请选择语言')])
                self.assertEqual(out.getvalue().count(title), 1)
                self.assertIn('1 简体中文', prompts[0])
                self.assertIn('[y/N]', prompts[1])
                self.assertIn('4096', prompts[8])
                self.assertEqual(prompts[8], prompts[9])
                self.assertEqual(prompts[9], prompts[10])
                self.assertFalse(station.exam['auto_review'])
                self.assertEqual(station.exam['thinking_budget'], 2500)
                self.assertTrue(station.exam['task_progress'])
                self.assertEqual(model.requests[-1][1]['thinking_budget'], 2500)
                self.assertTrue(all('thinking_budget' not in req for _, req in model.requests[:-1]))
                model.requests.clear()
                self.assertIn('[Y/n]', prompts[-1])
                self.assertTrue(all(enter in prompt for prompt in prompts), prompts)
                self.assertEqual(len(prompts), 18)
                self.assertEqual(len(list((self.root/lang).glob('receipt-*.json'))), 1)
                self.assertFalse(any(path.endswith('browser-submit') for path,_ in station.log))

    def test_context_defaults_and_input(self):
        with patch('builtins.print'), patch('builtins.input', side_effect=['', '129K', '32k', '32768', '', '']) as ask:
            self.assertEqual(vps._context(131072, None), 131072)
            self.assertIn('128K', ask.call_args.args[0])
            self.assertEqual(vps._context(131072, None), 32768)
            self.assertEqual(vps._context(65536, None), 32768)
            self.assertEqual(vps._context(None, None), 2048)
            self.assertIn('2K', ask.call_args.args[0])
            self.assertEqual(vps._context(131072, 32768), 32768)
            self.assertIn('32K', ask.call_args.args[0])

    def test_minimal_exam_uses_context_only_from_existing_model_list(self):
        for args, expected in [([], 131072), (['--model', 'demo'], 2048)]:
            site, base = self.simulate()
            model, url = self.simulate()
            model.models = [dict(id='demo', context_length=131072, gpu='hidden')]
            out = self.cli('--endpoint', url+'/v1', '--platform', base, '--mode', 'ability', '--lang', 'en',
                           '--minimal-telemetry', '--context', '32K', '--out', str(expected), *args)
            self.assertNotIn(b'[y/N]', out)
            plan = next(s['plan'] for s, _, _ in site.station if 'plan' in s)
            self.assertEqual(plan['context'], expected)
            self.assertNotIn('hidden', json.dumps(site.station))
            self.assertEqual([p for p, _ in model.log if p != '/v1/chat/completions'], [] if args else ['/v1/models'])

    def test_minimal_context_is_bound_to_one_selected_model(self):
        selected = dict(id='demo', context_length=131072, max_model_len=65536, gpu='hidden', quant='Q4_0')
        other = dict(id='other', context_length=2048)
        for rows, limit in [([other, selected], 65536), ([selected, selected], None), ([other], None),
                            ([dict(id='demo', meta=dict(context_length='128K'))], 131072),
                            ([dict(id='demo', meta=other)], None), ([dict(id='demo', context=True)], None),
                            ([dict(id='demo', context_length=-1)], None), ([dict(id='demo', context=10**8)], None)]:
            with self.subTest(rows=rows), patch.object(vps.probe, '_http_json', side_effect=AssertionError):
                result = vps.probe.probe(dict(endpoint='http://127.0.0.1:8080/v1', model='demo',
                                              minimal_telemetry=True, model_response=dict(data=rows)))
                self.assertEqual(result, dict(model='demo', context=limit) if limit else dict(model='demo'))

    def test_wizard_full_by_default_and_explicit_opt_out_before_probe(self):
        http, base = self.simulate()
        http.models = [dict(id='demo', context_length=131072, engine='Tarnik', engine_version='0.7.2')]
        for explicit, choice in [(False, ''), (False, 'n'), (False, 'y'), (True, None)]:
            minimal = explicit or choice == 'y'
            privacy_prompts = []
            http.log.clear()
            argv = ['trident.py', '--wizard', '--lang', 'en', '--endpoint', base+'/v1',
                    '--model', 'demo', '--no-gpu', '--platform', base]
            if explicit:
                argv.append('--minimal-telemetry')
            def answer(prompt):
                if 'privacy' in prompt.lower():
                    self.assertFalse(http.log)
                    self.assertFalse(explicit)
                    privacy_prompts.append(prompt)
                    return choice
                return 'n' if '[Y/n]' in prompt else ''
            with (patch.object(sys, 'argv', argv), patch.object(sys.stdin, 'isatty', return_value=True),
                  patch.dict(os.environ, TRIDENT_API_KEY='', TRIDENT_SUBMIT_KEY='old-key',
                             TRIDENT_PLATFORM_URL='https://old.example'),
                  patch.object(vps, '_read_key', return_value=''), patch.object(os, 'umask'),
                  patch('builtins.input', side_effect=answer), patch('sys.stdout', new_callable=StringIO) as out,
                  patch.object(vps.probe, '_host_hardware', return_value={}),
                  patch.object(vps.probe, '_local_command', return_value=[]),
                  patch.object(vps.quick, 'speed', side_effect=AssertionError('start declined'))):
                vps.main()
                self.assertNotIn('TRIDENT_SUBMIT_KEY', os.environ)
            self.assertEqual(len(privacy_prompts), 0 if explicit else 1)
            self.assertIn('128K', out.getvalue())
            paths = [path for path, _ in http.log]
            if minimal:
                self.assertEqual(paths, ['/v1/models', '/api/v3/status'])
                for field in ('Engine', 'Engine version', 'GPU', 'Quantization'):
                    self.assertIn(f'{field} · Skipped in minimal mode', out.getvalue())
                self.assertNotIn('0.7.2', out.getvalue())
            else:
                self.assertIn('0.7.2', out.getvalue())
                self.assertTrue({'/props', '/v1/telemetry', '/v1/responses', '/v1/messages'} <= set(paths))
                self.assertEqual(paths.count('/v1/chat/completions'), 2)
            self.assertNotIn('/api/v3/submit', paths)

    def test_responses_keeps_final_and_valid_metrics_only(self):
        def output(phase, text):
            return dict(type='message', role='assistant', phase=phase, content=[dict(type='output_text', text=text)])
        raw = dict(status='completed', output=[output('commentary', 'plan'), output('final_answer', 'ok')],
                   output_text='planok', usage=dict(input_tokens=15, output_tokens=4, cache_read_input_tokens=7),
                   peak_vram_mib=128, timings=dict(energy_j=2, ttft_ms=51, private='hidden'))
        data = dict(endpoint='http://localhost/v1', model='demo', api_key='', message_policy='responses')
        with patch('urllib.request.build_opener') as opener:
            def send(**changes):
                opener.return_value.open.return_value = BytesIO(json.dumps(raw | changes).encode())
                return client.complete(data, dict(input='hello'))
            result = send()
            self.assertEqual(result['choices'][0]['message'], dict(role='assistant', content='ok'))
            self.assertEqual(result['timings'], dict(energy_j=2, ttft_ms=51, peak_vram_mib=128))
            self.assertEqual(result['usage']['prompt_tokens_details']['cached_tokens'], 7)
            for broken in (dict(output_text='wrong'), dict(output=raw['output'][:1], output_text='plan'),
                           dict(output=[output('final_answer', data['endpoint'])], output_text='')):
                with self.assertRaises(ValueError):
                    send(**broken)
            data['minimal_telemetry'] = True
            self.assertEqual(send()['timings'], dict(ttft_ms=51))

    def test_one_progress_line_per_request_across_rounds_and_recovery(self):
        data = dict(mode='ability', paper='quick-A', area='all', ability_rounds=2)
        first = dict(number=1, step='1'*32, prompt={}, progress=1, round=1, group='综合推理', suite='mmlu_pro')
        second = dict(first, number=2, step='2'*32)
        events = [first, client.StationInterrupted(), dict(first, step='3'*32), second, {'waiting': True},
                  {'waiting': True, 'cooldown': True},
                  dict(first, number=3, step='4'*32, progress=7, round=2), {'result': {}}]
        answer = dict(choices=[dict(finish_reason='stop')], usage=dict(prompt_tokens=105, completion_tokens=250))
        with (patch.object(cli_i18n, '_language', 'zh-Hans'), patch.object(sys, 'stdout', new_callable=StringIO) as output,
              patch.object(client, 'time') as clock, patch.object(client, 'complete', return_value=answer) as complete,
              patch.object(client, 'station', side_effect=events) as exchange):
            clock.monotonic.side_effect = [0, 1.2] * 3
            panel = client.Panel(data, dict(total=6, fixed=1, seconds=5))
            panel.refresh = lambda: None
            client.answer_exam(data, dict(token='A'*40, resume=True), exchange, public=True, panel=panel)
        self.assertEqual(complete.call_count, 3)
        lines = output.getvalue().splitlines()
        self.assertEqual(lines[1], '评分站连接中断，正在恢复')
        self.assertEqual(lines.pop(3), '轮间冷却')
        self.assertEqual(lines[:1] + lines[2:], [
            f'第{r}/2轮第1/6题 综合推理/MMLU-Pro 模型请求{n}: 正常完成, 输入/输出105/250 tokens 本次耗时1.2秒'
            for n, r in enumerate((1, 1, 2), 1)])

    def test_missing_or_invalid_station_progress(self):
        data = dict(mode='ability', ability_rounds=2)
        for value in [None, {}, dict(total=True, fixed=0, seconds=3), dict(total=20, fixed=2, seconds=1)]:
            panel = client.Panel(data, value)
            self.assertEqual(panel.questions, 0)
        panel = client.Panel(data, dict(total=6, fixed=2, seconds=5))
        panel.section = ['mbpp', 0, 6, 0, 0]
        self.assertIsNone(panel.levels()[2])
        panel.section = ['mbpp', 0, 6, 0, 3]
        self.assertEqual(panel.levels()[2][1][1:], (0, 3))

    def test_section_progress_and_token_units(self):
        data = dict(mode='full', paper='standard-B', area='tools', ability_rounds=3)
        for lang, title in [('zh-Hans', '第3/3轮第5/5题'), ('zh-Hant', '第3/3輪第5/5題'),
                            ('en', 'Round 3/3 Question 5/5'), ('ja', '第3/3ラウンド 第5/5問'),
                            ('ko', '3/3라운드 5/5문항')]:
            with self.subTest(lang=lang), patch.object(cli_i18n, '_language', lang):
                event = dict(progress=15, round=3, group='工具调用', suite='bfcl_v4')
                self.assertEqual(client._question_label(data, event, 5), title + ' ' + vps.tr('工具调用') + '/BFCL V4 ')
                if lang.startswith('zh'):
                    self.assertIn('—/— tokens', cli_i18n.completion('length', '—', '—', 2))
                    self.assertEqual(vps.tr('tokens/秒'), 'tokens/秒')
                    self.assertIn('token', cli_i18n.error_text(ValueError('invalid prompt count')))
                    self.assertIn('token', vps.tr('单题输出上限（token）'))

    def test_station_recovery_reuses_answer_only_for_same_prompt(self):
        prompt = dict(messages=[dict(role='user', content='question')])
        item = dict(number=1, step='1'*32, prompt=prompt)
        data = dict(model='demo', api_key='', mode='smoke')
        result = dict(result=dict(error='', id='done'))
        answer = dict(choices=[dict(finish_reason='stop')])
        for text in ('question', 'changed'):
            resumed = dict(item, step='2'*32, prompt=dict(messages=[dict(role='user', content=text)]))
            events = [dict(wire=client.WIRE, token='A'*40, resume=True), item,
                      client.StationInterrupted(), resumed, result]
            with (patch.object(client, 'station', side_effect=events) as station, patch('builtins.print'),
                  patch.object(client.time, 'sleep'), patch.object(client, 'complete', return_value=answer) as complete):
                if text == 'changed':
                    with self.assertRaises(ValueError):
                        client.run(data, False, code='a'*16)
                    self.assertTrue(station.call_args.args[0]['cancel'])
                else:
                    client.run(data, False, code='a'*16)
                    self.assertEqual(station.call_args.args[0]['step'], resumed['step'])
                    self.assertEqual(station.call_args.args[0]['answer'], answer)
                complete.assert_called_once()

    def test_model_bound_build_and_status(self):
        url = vps.quick.model_endpoint({'endpoint': 'http://127.0.0.1/v1'})
        engine = dict(engine='1CatRT', engine_version='2.1.0')
        telemetry = dict(engine, model='demo', engine_build='a'*40, engine_binary_sha256='b'*64,
                         engine_backend_sha256='invalid')
        status = dict(engine, schema_version='1cat-status/v1', model=dict(served_model_name='demo'),
                      gpu_name='Test GPU', devices=[0, 1], kv=dict(prefix_state_slots=8))
        for model in ('demo', 'other'):
            fields = dict(engine, gpu='Test GPU', _telemetry=dict(telemetry, model=model))
            with patch.object(vps.probe, '_http_json', return_value=status):
                vps.probe._bind_telemetry(url, '', 'demo', fields)
            self.assertNotIn('_telemetry', fields)
            self.assertNotIn('engine_backend_sha256', fields)
            if model == 'demo':
                self.assertEqual(fields['engine_binary_sha256'], 'b'*64)
                self.assertEqual((fields['gpu_count'], fields['prefix_cache_slots']), (2, 8))
            else:
                self.assertEqual(fields, dict(engine, gpu='Test GPU'))

    def test_station_cannot_change_destination_or_run_instructions(self):
        data = dict(endpoint='http://127.0.0.1:8000/v1', model='demo', api_key='', max_tokens=8192)
        with patch('urllib.request.build_opener') as opener:
            for extra in (dict(command='test'), dict(endpoint='https://other.example'), dict(max_tokens=8193),
                          dict(tools=[{'type':'web_search'}]), dict(thinking_budget=16385),
                          dict(messages=[dict(role='user', content=[{'type':'file'}])])):
                with self.assertRaises(ValueError):
                    client.complete(data, {'messages': []} | extra)
            opener.assert_not_called()

    def test_localized_speed_output_keeps_sample_ids(self):
        _, base = self.simulate()
        for lang, label in [('zh-Hans', '首字延迟'), ('zh-Hant', '首字延遲'), ('en', 'Time to first token'),
                            ('ja', '最初のトークンまでの時間'), ('ko', '첫 토큰 지연 시간')]:
            output = self.cli('--lang', lang, '--endpoint', base+'/v1', '--minimal-telemetry', '--context', '2K',
                              '--task', 'general', '--out', lang).decode()
            self.assertIn('Tarnik AI', output)
            self.assertIn(label, output)
            self.assertNotRegex(output, r'Trident|TTFT|E2E|general short| · PP | · Decode ')
            if lang == 'zh-Hans':
                for word in ['通用混合', '短输入', '1K 输入', '首次测试', '缓存重测', '正常完成', '预填充', '解码速度', '端到端']:
                    self.assertIn(word, output)
            doc = json.loads(next((self.root/lang).glob('*.json')).read_bytes())
            self.assertEqual(doc['runs'][0]['speed'][0]['case'], 'short-first')

    def test_wizard_language_override_and_public_confirmation(self):
        with (patch.object(sys.stdin, 'isatty', return_value=True), patch.dict(os.environ),
              patch.object(sys, 'argv', ['trident.py', '--wizard', '--lang', 'en']),
              patch('builtins.print'), patch('builtins.input', side_effect=['1', '', 'y', 'n', EOFError, KeyboardInterrupt])):
            vps.select_language(interactive=True)
            self.assertEqual(performance.input_size('32768'), '32K 输入')
            for expected in (True, True, False, False, False):
                self.assertEqual(vps._confirm_upload('https://example.org', b'{}'), expected)
        with patch.object(sys.stdin, 'isatty', return_value=False), patch('builtins.input') as ask:
            self.assertFalse(vps._confirm_upload('https://example.org', b'{}'))
            ask.assert_not_called()

    def test_public_upload_403_reports_stage(self):
        session = vps.website.Session('https://upload.example')
        self.assertIn(vps.CLIENT_REVISION, dict(session.opener.addheaders)['User-Agent'])
        for start in (True, False):
            error = vps.urllib.error.HTTPError(session.origin, 403, 'Forbidden', {}, BytesIO())
            with patch.object(session.opener, 'open', side_effect=error) as send, self.assertRaisesRegex(ValueError, '403'):
                if start:
                    session.start(dict(mode='smoke'), None, None, review=False)
                else:
                    session.cookie = 'example'
                    session.request('browser-submit', {})
            send.assert_called_once()

    def test_public_session_scopes_cookie_to_platform(self):
        session = vps.website.Session('https://upload.example')
        page = BytesIO()
        page.headers = Message()
        page.headers.add_header('Set-Cookie', '__Host-trident-export=test; Path=/; HttpOnly; Secure; SameSite=Strict')
        page.headers.add_header('Set-Cookie', 'unrelated=test; Path=/')
        with patch.object(session.opener, 'open', side_effect=[page, BytesIO(b'{}')]) as send:
            session.start(dict(mode='smoke'), None, None, review=False)
            session.request('browser-submit', {})
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, session.origin + '/api/v3/browser-submit')
        self.assertEqual(request.get_header('Origin'), session.origin)
        self.assertEqual(request.get_header('Cookie'), '__Host-trident-export=test')
        self.assertEqual(request.get_header('X-trident-claim'), '1')

    def test_private_claim_links_for_speed_and_exam_submissions(self):
        origin = 'https://upload.example'
        token = '1999999999.' + 'a' * 32
        suffix = '#claim=' + token
        with patch('builtins.print') as display:
            vps.website.result_links(origin, 'speed', 'anon-123', dict(claim_token=token, added=1))
            display.assert_any_call(origin + '/?ranking=speed' + suffix, origin + '/?detail=anon-123' + suffix, sep='\n')
            for reply in (dict(claim_token=token, skipped=1), dict(claim_token=token + '&other'), {}):
                display.reset_mock()
                vps.website.result_links(origin, 'speed', 'anon-123', reply)
                self.assertNotIn('#claim', str(display.call_args_list))
        for speed in ([], [dict(sample=1)]):
            session = vps.website.Session(origin)
            session.meta, session.cookie, session.speed = {}, 'test', speed
            data = dict(rounds=1, ability_rounds=2, cooldown=120, paper='extended-A', label='Test',
                        notes='', owner='', api_key='')
            uid = 'web-' + 'b' * 32
            reply = json.dumps(dict(accepted=True, id=uid, claim_token=token)).encode()
            with (patch.object(session, 'exchange', return_value=dict(locked=True)),
                  patch.object(session.opener, 'open', return_value=BytesIO(reply)) as send,
                  patch('builtins.print') as display):
                session.finish(data, ({}, 'receipt'), {}, lambda raw: True)
                request = send.call_args.args[0]
                self.assertEqual(request.get_header('X-trident-claim'), '1')
                self.assertNotIn(token.encode(), request.data)
                display.assert_any_call(origin + '/?ranking=capability&paper=extended&edition=A&rounds=2' + suffix,
                                        origin + '/?detail=' + uid + suffix, sep='\n')

    def test_public_upload_requires_anonymous_session(self):
        session = vps.website.Session('https://upload.example')
        page = BytesIO()
        page.headers = Message()
        with patch.object(session.opener, 'open', return_value=page) as send, self.assertRaisesRegex(ValueError, 'Invalid session'):
            session.start(dict(mode='smoke'), None, None, review=False)
        send.assert_called_once_with(session.origin + '/new', timeout=15)

    def test_keyed_upload_never_uses_anonymous_import(self):
        with (patch.dict(os.environ, TRIDENT_PLATFORM_URL='https://upload.example', TRIDENT_SUBMIT_KEY='test'),
              patch.object(sys.stdin, 'isatty', return_value=True),
              patch('builtins.input', side_effect=['', 'y']), patch('builtins.print'),
              patch('urllib.request.build_opener') as opener):
            vps._upload(dict(sample=1))
            opener.assert_not_called()
            opener.return_value.open.return_value = BytesIO(b'{"ids":["test"]}')
            vps._upload(dict(sample=1))
            opener.return_value.open.assert_called_once()
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, 'https://upload.example/api/v3/submit')
            self.assertEqual(request.get_header('X-submit-key'), 'test')
            self.assertFalse(request.has_header('Cookie'))
