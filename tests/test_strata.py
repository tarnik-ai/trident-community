import json
import time
import unittest
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch
from urllib.parse import urlsplit

from quick_v3.scripts import performance
from quick_v3.scripts.performance import normalize
from trident import probe


class StrataTest(unittest.TestCase):
    def setUp(self):
        self.config = dict(endpoint='http://127.0.0.1:47831/v1', model='glimmer', api_key='test-only')
        self.row = dict(id='glimmer', owned_by='strata', status=dict(value='loaded'), context_length=131072,
                        architecture=dict(input_modalities=['text', 'image']),
                        meta=dict(instanceId='private-instance', gpus=[0], label='Muse GSQ-RCO-IQ3_S'))
        self.item = dict(id='private-instance', apiModelId='glimmer', status='ready', parallel=1, gpus=[0],
                         metrics=dict(engine=dict(backend='cuda', arch='muse-glimmer', version='0.1.99', mtp=0,
                                                  drafting='off', prefix_cache=1, kv_global='q4_1', kv_swa='fp16'),
                                      requests=[dict(caller='private-history')]))
        self.routes = {'/v1/models': dict(data=[self.row]), '/api/native': dict(instances=[self.item]),
                       '/api/hardware': dict(gpus=[dict(index=1, backend='cuda', name='Wrong'),
                                                   dict(index=0, backend='cuda', name='RTX', vramGb=12, id='private-card')]),
                       '/api/monitor': dict(hardware=dict(gpus=[dict(id='private-card', powerW=210, clockMhz=1800)])),
                       '/api/control/status': dict(control=dict(version='0.1.100'))}
        self.get = self.enterContext(patch.object(probe, '_http_json', side_effect=self.read))
        for name, response in [('_gpu_hardware', dict(gpu='Wrong', gpu_count=4)), ('_host_hardware', {}),
                               ('_local_command', []), ('_nvml_gpus', [dict(name='RTX', index=0)])]:
            self.enterContext(patch.object(probe, name, return_value=response))

    def read(self, url, key, *args):
        split = urlsplit(url)
        self.assertEqual(split.port, 47831)
        if split.path in ('/api/native', '/api/hardware', '/api/monitor', '/api/control/status'):
            self.assertFalse(key)
            self.assertEqual(split.hostname, '127.0.0.1')
        return self.routes.get(split.path, {})

    def test_gateway(self):
        result = probe.probe(self.config)
        self.assertEqual(result['engine'], 'Strata')
        for k, v in dict(engine_version='0.1.99', control_version='0.1.100', context=131072, parallel=1,
                         gpu='RTX', gpu_count=1, gpu_source='api', vram_gb=12, quant='GSQ-RCO-IQ3_S',
                         gpu_clock_mhz=1800, gpu_power_w=210, vision_enabled=True, kv='q4_1', kv_swa='fp16',
                         mtp=False, prefix_cache_enabled=True, speculative_mode='off').items():
            self.assertEqual(result[k], v)
        self.assertNotIn('suffix_draft', result)
        self.assertNotIn('private-', json.dumps(result))
        self.assertEqual(probe.strata_gpu_index(urlsplit(self.config['endpoint']), 'glimmer', ''), 0)
        self.assertNotIn('gpu', probe.probe(dict(self.config, no_gpu=True)))

    def test_scope(self):
        self.assertEqual(probe.probe(dict(self.config, minimal_telemetry=True)), {'model': 'glimmer', 'context': 131072})
        self.assertEqual(self.get.call_count, 1)
        remote = probe.probe(dict(self.config, endpoint='https://example.invalid:47831/v1'))
        self.assertEqual(remote['engine'], 'Strata')
        self.assertNotIn('gpu', remote)
        self.item['apiModelId'] = 'another'
        self.assertNotIn('engine_version', probe.probe(self.config))
        self.item['apiModelId'] = 'glimmer'
        self.routes['/api/native']['instances'].append(self.item)
        self.assertNotIn('gpu_source', probe.probe(self.config))
        self.row['engine'] = 'PolyStrata'
        self.assertEqual(probe.probe(self.config)['engine'], 'polystrata')
        self.routes['/v1/models']['data'].append(self.row)
        self.assertNotIn('engine', probe.probe(self.config))

    def test_terminal_selection_and_scope(self):
        self.row['meta'] = dict(n_ctx=131072)
        self.routes['/props'] = dict(model_alias='glimmer', total_slots=4, build_info='Strata 0.1.99')
        doc = dict(schema_version=1, source='server-v1', model=dict(id='glimmer', context=65536, loaded=True),
                   work=dict(slots_effective=2), topology=dict(selected_devices=[2]),
                   devices=[dict(index=1, name='Other'), dict(index=2, name='RTX', mem_total=12 << 30,
                                mem_used=5 << 30, util=0, temp=42, power=80, power_limit=210, pcie_gen=4, pcie_width=8)],
                   recent=[dict(prompt_ms=1)], last_timings=dict(predicted_ms=10), gpu='private-host')
        self.routes['/v1/telemetry'] = doc
        result = probe.probe(self.config)
        for k, v in dict(gpu='RTX', gpu_count=1, gpu_source='api', vram_gb=12, gpu_vram_used_mb=5120,
                         gpu_util_pct=0, gpu_power_limit_w=210, context=65536, parallel=2, engine_version='0.1.99',
                         pcie='Gen4 x8').items():
            self.assertEqual(result.get(k), v, k)
        self.assertFalse(result.keys() & {'recent', 'last_timings', 'predicted_ms', 'prompt_ms'})
        self.assertNotIn('gpu_source', probe.probe(dict(self.config, no_gpu=True)))
        for key, value in [('model', dict(id='other', context=2048, loaded=True)), ('source', 'legacy-adapter'),
                           ('schema_version', True), ('model_id', 'other'), ('devices', doc['devices'] * 2),
                           ('topology', dict(selected_devices=[2, 2]))]:
            with self.subTest(key=key), patch.dict(doc, {key: value}):
                self.assertNotIn('gpu_source', probe.probe(self.config))
        self.assertFalse(any('/api/native' in call.args[0] for call in self.get.call_args_list))

    def test_additional_engines(self):
        for alias, identity in [
            ('deepspeed-mii', 'deepspeed-fastgen'),
            ('mlc_llm', 'mlc-llm'),
            ('llama2-c', 'llama2.c'),
            ('bitnet-cpp', 'bitnet.cpp'),
            ('litgpt.deploy.serve', 'litgpt'),
            ('openllm.__main__', 'openllm'),
            ('tensorrt_llm', 'tensorrt-llm'),
            ('text-generation-inference', 'tgi'),
            ('powerinfer-server', 'powerinfer'),
            ('lmdeploy.serve.openai.api_server', 'lmdeploy'),
            ('lightllm.server.api_server', 'lightllm'),
        ]:
            with self.subTest(engine=identity):
                self.assertEqual(probe._launch([alias])['engine'], identity)
                self.assertEqual(probe._launch(['python', '/env/bin/' + alias])['engine'], identity)
                self.routes['/v1/models'] = dict(data=[dict(id='glimmer', engine_name=alias)])
                self.assertEqual(probe.probe(self.config)['engine'], identity)
                self.assertNotIn('engine', probe._launch([alias + '-other']))
                self.routes['/v1/models'] = dict(data=[dict(id='glimmer', engine=alias, max_model_len=4096)])
                result = probe.probe(self.config)
                self.assertEqual((result['engine'], result['context']), (identity, 4096))
                self.routes['/v1/models'] = dict(data=[dict(id=alias, owned_by=alias)])
                self.assertNotIn('engine', probe.probe(self.config | dict(model=alias)))
        for owner, identity in [('deepspeed-mii', 'deepspeed-fastgen'), ('MLC-LLM', 'mlc-llm'),
                                ('tensorrt_llm', 'tensorrt-llm'), ('lmdeploy', 'lmdeploy'), ('lightllm', 'lightllm')]:
            self.routes['/v1/models'] = dict(data=[dict(id='glimmer', owned_by=owner)])
            self.assertEqual(probe.probe(self.config)['engine'], identity)
        self.routes['/v1/models'] = dict(data=[dict(id='glimmer', owned_by='glimmer')])
        info = dict(router='text-generation-router', model_id='glimmer', max_total_tokens=8192,
                    version='3.3.6', model_sha='a' * 40)
        self.routes['/info'] = info
        result = probe.probe(self.config)
        self.assertEqual((result['engine'], result['engine_version'], result['context']), ('tgi', '3.3.6', 8192))
        self.assertNotIn('engine_build', result)
        for mismatch in [dict(model_id='other'), dict(router='other'), dict(model='other')]:
            self.routes['/info'] = info | mismatch
            self.assertNotIn('engine', probe.probe(self.config))

    def test_mlc_request_metrics(self):
        usage = dict(prompt_tokens=20, completion_tokens=3)
        extra = dict(**usage, prefill_tokens=18, prefill_tokens_per_s=90, decode_tokens=2,
                     decode_tokens_per_s=11, ttft_s=0.25, raw='private')
        for fields in [extra, extra | dict(prompt_tokens=21), dict(decode_tokens_per_s=99)]:
            response = dict(usage=usage | dict(extra=fields))
            performance._request_metrics(response, 'mlc-llm')
            self.assertNotIn('extra', response['usage'])
            if fields == extra:
                self.assertEqual(response['ttft_s'], 0.25)
                self.assertEqual(response['timings'], dict(prefill_tokens_per_second=90, decode_tokens_per_second=11))
            else:
                self.assertNotIn('timings', response)

    def test_model_cards(self):
        defaults = dict(temperature=0, top_p=0.8, top_k=10)
        for owner, fields, routes, expected in [
            ('llamacpp', dict(meta=dict(ftype='Q4_K - Medium', n_vocab=128000, n_ctx=8192)),
             {'/props': dict(model_alias='glimmer', total_slots=3, default_generation_settings=dict(params=defaults))},
             dict(engine='llama.cpp', vocab_size=128000, context=8192, quant='Q4_K_M', parallel=3, default_temp=0)),
            ('seppia', dict(state='ready', input_modalities=['text', 'image'], sampling_defaults=defaults), {},
             dict(engine='seppia', model_state='ready', vision_enabled=True, default_top_p=0.8, default_top_k=10)),
            ('vllm', dict(max_model_len=8192), {'/version': dict(version='0.36.0')},
             dict(engine='vllm', engine_version='0.36.0', context=8192)),
            ('sglang', dict(max_model_len=16384), {}, dict(engine='sglang', context=16384)),
            ('unsloth-studio', dict(display_name='Studio', loaded=False), {},
             dict(engine='Unsloth Studio', model_label='Studio', model_state='unloaded')),
            ('basalt', dict(status=dict(value='loaded'), basalt=dict(slots=4, kv='int8', gpus=2)), {},
             dict(engine='basalt', kv='int8', parallel=4, gpu_count=2)),
            ('pyroclast', {}, {'/health': dict(model='glimmer', engine='pyroclast', version='0.7.6', arch='moe')},
             dict(engine='pyroclast', engine_version='0.7.6', architecture='moe')),
            ('tundra', {}, {'/health': dict(model='glimmer', service='tundra', version='0.3.1')},
             dict(engine='tundra', engine_version='0.3.1')),
            ('', {}, {'/props': dict(model_alias='glimmer', build_info='PolyStrata 0.2.20-poly.19')},
             dict(engine='polystrata', engine_version='0.2.20-poly.19')),
            ('', {}, {'/health': dict(model='glimmer', ablate={}, history_thinking=True, model_label='M3 · Maya-XS',
                                     version='1.2.48')}, dict(engine='project-maya', model_label='M3 - Maya-XS')),
            ('library', {}, {'/api/ps': dict(models=[dict(name='glimmer', model='glimmer', digest='private-id',
                context_length=4096, details=dict(family='llama', quantization_level='Q8_0'))]),
                '/api/version': dict(version='0.40.26')}, dict(engine='ollama', context=4096, architecture='llama')),
        ]:
            row = dict(id='glimmer', owned_by=owner, **fields)
            self.routes = {'/v1/models': dict(data=[dict(id='other', engine='private-model'), row]), **routes}
            with self.subTest(owner=owner):
                result = probe.probe(dict(self.config, endpoint='https://example.invalid:47831/v1'))
                for k, v in expected.items():
                    self.assertEqual(result.get(k), v, k)
                self.assertNotIn('private-', json.dumps(result))
        self.routes['/api/ps']['models'][0]['details'].update(model='other')
        self.assertNotIn('architecture', probe.probe(self.config))
        self.routes['/api/ps']['models'] *= 2
        self.assertNotIn('engine', probe.probe(self.config))
        self.row = dict(id='glimmer', owned_by='seppia', sampling_defaults=dict(model='other', temperature=2))
        self.routes = {'/v1/models': dict(data=[self.row]), '/props': dict(model_alias='other', total_slots=20)}
        self.assertFalse({'default_temp', 'parallel'} & probe.probe(self.config).keys())

    def test_recorded_timings_and_split_frames(self):
        # Strata v0.2.48 docs/bench-results/2026-10-01-community-rtx-5090-5950x/runs/0131-b72.json, short warmup[0].
        timing = dict(cache_n=0, prompt_n=104, prompt_ms=2318.1, prompt_per_second=44.9,
                      predicted_n=236, predicted_ms=5485.3, predicted_per_second=43.0, draft_n=196, draft_n_accepted=157)
        usage = dict(prompt_tokens=104, completion_tokens=236, prompt_tokens_details=dict(cached_tokens=0))

        def replay(timing, usage, ext=None):
            frames = [dict(choices=[dict(delta=dict(content='ok'), finish_reason='stop')], timings=timing)]
            if ext:
                frames.append(dict(choices=[], sglext=ext))
            frames.append(dict(choices=[], usage=usage))
            wire = ''.join('data: ' + json.dumps(f) + '\n\n' for f in frames) + 'data: [DONE]\n\n'
            raw = performance._read_stream(BytesIO(wire.encode()), time.perf_counter())
            sample = normalize(dict(raw=raw, task='general', case='short-first', elapsed_s=7.937, prompt_sha256='a'))
            return sample

        sample = replay(timing, usage)
        self.assertEqual([sample[k] for k in ('tg','decode_ms','draft_n','draft_n_accepted')], [43,5485.3,196,157])
        sample = replay(dict(predicted_ms=200, predicted_per_second=145, thought_n=8, expert_n=400, expert_n_vram=390),
                        dict(prompt_tokens=100, completion_tokens=30))
        self.assertEqual((sample['reasoning_tokens'], sample['expert_n_vram'], sample['tg']), (8,390,145))
        sample = replay(dict(read_ms=12.5, read_per_second=1600, decode_windows=19, decode_window_tokens=55,
                             expert_n=1, expert_n_vram=2, thought_n=237), usage)
        self.assertEqual((sample['read_ms'], sample['read_per_second'], sample['decode_windows']), (12.5,1600,19))
        self.assertFalse(sample.keys() & {'expert_n','expert_n_vram','reasoning_tokens'})
        spec = dict(spec_num_proposed_drafts=2, spec_num_correct_drafts=1, spec_verify_ct=1)
        ext = dict(spec_tokens_details=spec, cached_tokens_details=dict(device=4, host=0, storage_backend='/private'),
                   routed_experts='private', input_ids=[1,2])
        sample = replay({}, dict(prompt_tokens=10, completion_tokens=2, prompt_tokens_details=dict(cached_tokens=4)), ext)
        self.assertEqual([sample[k] for k in ('draft_n','draft_n_accepted','rounds','cached_device','cached_host')], [2,1,1,4,0])
        self.assertFalse(sample.keys() & {'cached_storage','routed_experts','input_ids','storage_backend','decode_measured'})
        self.assertNotIn('draft_n', replay({}, usage, dict(spec_tokens_details=[spec, spec])))

    def test_ollama_and_sglang_requests(self):
        args = SimpleNamespace(model='m', engine='ollama', api_key='', url='http://127.0.0.1:47831/v1')

        def response():
            doc = dict(choices=[dict(message=dict(content='ok'), finish_reason='stop')],
                       usage=dict(prompt_tokens=20, completion_tokens=10, prompt_tokens_details=dict(cached_tokens=4)),
                       timings=dict(prompt_n=20, prompt_ms=2000, prompt_per_second=10, predicted_per_second=10))
            reply = BytesIO(json.dumps(doc).encode())
            reply.headers = {'Content-Type': 'application/json'}
            return reply

        error = HTTPError(args.url, 422, 'unsupported', {}, BytesIO(b'unknown return_cached_tokens_details'))
        with patch('urllib.request.OpenerDirector.open', side_effect=[response(), error, response(), response(), response()]) as send:
            raw = performance.request(args, [], 32)
            sample = normalize(dict(raw=raw, task='general', case='short-first', elapsed_s=3, prompt_sha256='a'))
            self.assertEqual((sample['pp'], sample['cache']), (8,4))
            self.assertFalse(sample.get('cache_unreliable'))
            args.engine = 'sglang'
            for _ in range(2):
                performance.request(args, [], 32)
            performance.request(SimpleNamespace(**(vars(args) | {'_no_extensions': True})), [], 32)
        bodies = [json.loads(c.args[0].data) for c in send.call_args_list]
        for key in ('return_spec_tokens_details', 'return_cached_tokens_details'):
            self.assertEqual([body.get(key) for body in bodies], [None, True, None, None, None])

    def test_counts(self):
        timing = dict(predicted_n=384, predicted_ms=7422.6, draft_n=1242, draft_n_accepted=217,
                      drafter='lookup', draft_ms=22.5, kv_in_vram=1, hit_rate=99.1, unknown='private')
        usage = dict(prompt_tokens=31144, completion_tokens=384, completion_tokens_details=dict(reasoning_tokens=0))
        row = dict(raw=dict(usage=usage, timings=timing), task='code', case='32768-first', elapsed_s=48, prompt_sha256='a')
        sample = normalize(row)
        self.assertTrue(sample['decode_measured'])
        for k in ('draft_n', 'draft_n_accepted', 'drafter', 'draft_ms', 'hit_rate', 'kv_in_vram'):
            self.assertEqual(sample[k], timing[k])
        self.assertNotIn('unknown', sample)
        self.assertEqual(sample['reasoning_tokens'], 0)
        timing.update(draft_n=0, drafter='/tmp/private', predicted_ms=None, predicted_per_second=51.7)
        sample = normalize(row)
        self.assertFalse(set(sample) & {'draft_n', 'draft_n_accepted', 'drafter', 'decode_measured'})
