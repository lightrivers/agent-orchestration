import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('worker', str(Path(__file__).resolve().parents[1] / 'scripts' / 'run_worker.py'))
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)

class RunnerTests(unittest.TestCase):
 def setUp(self):
  self.config_tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.config_tmp.cleanup)
  self.config_home=Path(self.config_tmp.name)
  self.routing=patch.dict(os.environ,{'AGENT_ORCH_HOME':str(self.config_home),
   'DSH_HOME':str(self.config_home/'dsh'),
   'CLAUDE_CONFIG_DIR':str(self.config_home/'claude'),
   'AGENT_ORCH_DEEPSEEK_CLI':'','AGENT_ORCH_CODEX_CLI':'','AGENT_ORCH_CLAUDE_CLI':'',
   'ANTHROPIC_BASE_URL':'https://relay.example.com',
   'CLAUDE_CODE_USE_BEDROCK':'0','CLAUDE_CODE_USE_VERTEX':'0','CLAUDE_CODE_USE_FOUNDRY':'0'})
  self.routing.start(); self.addCleanup(self.routing.stop)
 def test_default_models(self):
  self.assertEqual(m.default_model('codex'),'gpt-6-astra')
  self.assertEqual(m.default_model('claude'),'claude-opus-5-5')
 def test_resolve_cli_explicit_source(self):
  with tempfile.TemporaryDirectory() as tmp:
   cli=Path(tmp)/'explicit-cli'
   self.assertEqual(m.resolve_cli('codex',explicit=cli,env={}),(str(cli),'explicit-cli'))
 def test_resolve_cli_env_source(self):
  with tempfile.TemporaryDirectory() as tmp:
   cli=Path(tmp)/'env-cli'
   with patch.dict(os.environ,{'AGENT_ORCH_HOME':tmp,'AGENT_ORCH_CODEX_CLI':str(cli)}):
    self.assertEqual(m.resolve_cli('codex'),(str(cli),'env'))
 def test_resolve_cli_config_source(self):
  with tempfile.TemporaryDirectory() as tmp:
   cli=Path(tmp)/'config-cli'
   (Path(tmp)/'config.json').write_text(json.dumps({'cli':{'claude':str(cli)}}))
   with patch.dict(os.environ,{'AGENT_ORCH_HOME':tmp,'AGENT_ORCH_CLAUDE_CLI':''}):
    self.assertEqual(m.resolve_cli('claude'),(str(cli),'config'))
 def test_resolve_cli_builtin_default_source(self):
  with tempfile.TemporaryDirectory() as tmp:
   default=Path(tmp)/'default-cli'
   with patch.dict(os.environ,{'AGENT_ORCH_HOME':tmp,'AGENT_ORCH_DEEPSEEK_CLI':'','AGENT_ORCH_CODEX_CLI':''}), \
     patch.object(m,'DSH_DESKTOP_CLI',str(default)),patch.object(m,'CODEX',str(default)):
    self.assertEqual(m.resolve_cli('deepseek'),(str(default),'desktop-managed-cli'))
    self.assertEqual(m.resolve_cli('codex'),(str(default),'default'))
 def test_resolve_cli_skips_broken_config(self):
  with tempfile.TemporaryDirectory() as tmp:
   (Path(tmp)/'config.json').write_text('{not valid json')
   default=Path(tmp)/'default-cli'
   with patch.dict(os.environ,{'AGENT_ORCH_HOME':tmp,'AGENT_ORCH_CODEX_CLI':''}),patch.object(m,'CODEX',str(default)):
    self.assertEqual(m.resolve_cli('codex'),(str(default),'default'))
 def test_resolve_cli_empty_values_are_unset(self):
  with tempfile.TemporaryDirectory() as tmp:
   config=Path(tmp)/'config.json'; cli=Path(tmp)/'config-cli'
   config.write_text(json.dumps({'cli':{'codex':''}}))
   with patch.dict(os.environ,{'AGENT_ORCH_HOME':tmp,'AGENT_ORCH_CODEX_CLI':''}), \
     patch.object(m,'CODEX',str(Path(tmp)/'default-cli')):
    self.assertEqual(m.resolve_cli('codex'),(str(Path(tmp)/'default-cli'),'default'))
    config.write_text(json.dumps({'cli':{'codex':str(cli)}}))
    self.assertEqual(m.resolve_cli('codex'),(str(cli),'config'))
 def test_resolve_cli_non_darwin_uses_which_and_path_source(self):
  env={'PATH':'/synthetic/bin','AGENT_ORCH_HOME':str(self.config_home)}
  with patch.object(m.sys,'platform','linux'),patch.object(m.shutil,'which',return_value='/opt/tool/cli') as which:
   for provider,name in [('deepseek','dsh'),('codex','codex'),('claude','claude')]:
    self.assertEqual(m.resolve_cli(provider,env=env),('/opt/tool/cli','path'))
    which.assert_called_with(name,path='/synthetic/bin')
  with patch.object(m.sys,'platform','linux'),patch.object(m.shutil,'which',return_value=None):
   self.assertEqual(m.resolve_cli('deepseek',env=env),('dsh','path'))
   self.assertEqual(m.resolve_cli('codex',env=env),('codex','path'))
   self.assertEqual(m.resolve_cli('claude',env=env),(str(Path(m.CLAUDE).expanduser()),'path'))
 def test_popen_group_kwargs_uses_process_group_per_platform(self):
  with patch.object(m.os,'name','nt'),patch.object(subprocess,'CREATE_NEW_PROCESS_GROUP',512,create=True):
   self.assertEqual(m.popen_group_kwargs(),{'creationflags':512})
  with patch.object(m.os,'name','posix'):
   self.assertEqual(m.popen_group_kwargs(),{'start_new_session':True})
 # Windows only: DeepSeek Harness's dsh.cmd layout. Skipped on macOS; Mac-side sessions need not run it.
 @unittest.skipUnless(os.name=='nt','Windows-only DeepSeek Harness layout')
 def test_windows_dsh_cmd_maps_to_electron_launcher(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)/'Deepseek'; resources=root/'resources'; shim=resources/'runtime'/'cli'/'bin'/'dsh.cmd'
   shim.parent.mkdir(parents=True); (root/'DeepSeek Harness.exe').write_bytes(b''); (resources/'app.asar').write_bytes(b'')
   shim.write_text('@echo off\nset "ELECTRON_RUN_AS_NODE=1"\n"%~dp0..\\..\\..\\..\\DeepSeek Harness.exe" --expose-internals '
     '"%~dp0..\\..\\..\\app.asar\\dsh\\node_modules\\@deepseek-ai\\dsh-desktop-host\\lib\\cli.js" %*\n')
   self.assertEqual(m.windows_dsh_launcher(shim),[str(root/'DeepSeek Harness.exe'),'--expose-internals',
     str(resources/'app.asar'/'dsh'/'node_modules'/'@deepseek-ai'/'dsh-desktop-host'/'lib'/'cli.js')])
   other=Path(tmp)/'codex.cmd'; other.write_text('@echo off\n')
   self.assertIsNone(m.windows_dsh_launcher(other))
   (resources/'app.asar').unlink()
   self.assertIsNone(m.windows_dsh_launcher(shim))
   js=resources.joinpath('app',*m.DSH_WIN_CLI_JS); js.parent.mkdir(parents=True); js.write_bytes(b'')
   self.assertEqual(m.windows_dsh_launcher(shim),[str(root/'DeepSeek Harness.exe'),'--expose-internals',str(js)])
 @unittest.skipUnless(os.name=='nt','Windows-only DeepSeek Harness layout')
 def test_windows_dsh_launcher_missing_shim_and_direct_exe(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)/'Deepseek'; resources=root/'resources'; exe=root/'DeepSeek Harness.exe'
   shim=resources/'runtime'/'cli'/'bin'/'dsh.cmd'
   (resources/'runtime').mkdir(parents=True)
   exe.write_bytes(b''); (resources/'app.asar').write_bytes(b'')
   self.assertEqual(m.windows_dsh_launcher(shim),[str(exe),'--expose-internals',str(resources.joinpath('app.asar',*m.DSH_WIN_CLI_JS))])
   (resources/'app.asar').unlink()
   unpacked=resources.joinpath('app.asar.unpacked',*m.DSH_WIN_CLI_JS); unpacked.parent.mkdir(parents=True); unpacked.write_bytes(b'')
   self.assertEqual(m.windows_dsh_launcher(shim),[str(exe),'--expose-internals',str(unpacked)])
   unpacked.unlink()
   app_js=resources.joinpath('app',*m.DSH_WIN_CLI_JS); app_js.parent.mkdir(parents=True); app_js.write_bytes(b'')
   self.assertEqual(m.windows_dsh_launcher(shim),[str(exe),'--expose-internals',str(app_js)])
   self.assertEqual(m.windows_dsh_launcher(exe),[str(exe),'--expose-internals',str(app_js)])
   (resources/'app.asar').write_bytes(b'')
   self.assertEqual(m.windows_dsh_launcher(exe),[str(exe),'--expose-internals',str(resources.joinpath('app.asar',*m.DSH_WIN_CLI_JS))])
   shim.parent.mkdir(parents=True); shim.write_text('@echo off\n')
   self.assertIsNone(m.windows_dsh_launcher(shim))
   shim.unlink()
   other_shim=root/'other'/'a'/'b'/'c'/'dsh.cmd'
   self.assertIsNone(m.windows_dsh_launcher(other_shim))
   (resources/'app.asar').unlink(); app_js.unlink()
   self.assertIsNone(m.windows_dsh_launcher(exe))
   (resources/'app.asar').write_bytes(b''); exe.unlink()
   self.assertIsNone(m.windows_dsh_launcher(shim))
   self.assertIsNone(m.windows_dsh_launcher(exe))
 @unittest.skipUnless(os.name=='nt','Windows-only DeepSeek Harness layout')
 def test_windows_dsh_main_reports_missing_cli_js_and_exe(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)/'Deepseek'; resources=root/'resources'; exe=root/'DeepSeek Harness.exe'
   shim=resources/'runtime'/'cli'/'bin'/'dsh.cmd'
   resources.mkdir(parents=True); exe.write_bytes(b'')
   task=Path(tmp)/'task.txt'; task.write_text('offline check')
   runs=Path(tmp)/'runs'
   with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'fixture-only-key'}):
    for cli in (shim, exe):
     stderr=io.StringIO()
     with self.subTest(cli=cli.name),self.assertRaises(SystemExit) as caught,contextlib.redirect_stderr(stderr):
      self._run(['deepseek','--cwd',tmp,'--task-file',str(task),'--runs-dir',str(runs),'--cli',str(cli)])
     self.assertNotEqual(caught.exception.code,0)
     self.assertIn('cli.js',stderr.getvalue()); self.assertIn('app.asar',stderr.getvalue())
     self.assertNotIn('cmd.exe',stderr.getvalue()); self.assertFalse(runs.exists())
    exe.unlink()
    stderr=io.StringIO()
    with self.assertRaises(SystemExit) as caught,contextlib.redirect_stderr(stderr):
     self._run(['deepseek','--cwd',tmp,'--task-file',str(task),'--runs-dir',str(runs),'--cli',str(shim)])
    self.assertNotEqual(caught.exception.code,0)
    self.assertIn('DeepSeek Harness executable missing',stderr.getvalue())
    self.assertNotIn('cmd.exe',stderr.getvalue()); self.assertFalse(runs.exists())
 def test_stop_group_windows_uses_taskkill_and_kills_survivor(self):
  class FakeProc:
   pid=4321
   def __init__(self):
    self.killed=0; self.waited=0
   def poll(self):
    return None
   def kill(self):
    self.killed+=1
   def wait(self):
    self.waited+=1; return 0
  proc=FakeProc()
  with patch.object(m.os,'name','nt'),patch.object(m.subprocess,'run') as run:
   m.stop_group(proc)
  run.assert_called_once_with(['taskkill','/T','/F','/PID','4321'],capture_output=True,check=False,timeout=15)
  self.assertEqual(proc.killed,1); self.assertEqual(proc.waited,1)
 def test_codex_requires_completed_turn_and_final_message(self):
  events=[{'type':'thread.started','thread_id':'offline-thread'},
          {'type':'item.completed','item':{'type':'agent_message','text':'{"ok":true}'}},
          {'type':'turn.completed','usage':{'input_tokens':10,'output_tokens':3}}]
  summary=m.parse_result('codex','\n'.join(map(json.dumps,events)))
  self.assertTrue(summary['cli_reported_success'])
  self.assertEqual(summary['session_id'],'offline-thread')
  self.assertEqual(summary['usage']['output_tokens'],3)
  events.insert(1,{'type':'error','message':'Reconnecting... 1/5 (stream disconnected)'})
  ok=m.parse_result('codex','\n'.join(map(json.dumps,events)))
  self.assertTrue(ok['cli_reported_success']); self.assertEqual(ok['reconnects'],1)
  self.assertFalse(m.parse_result('codex','\n'.join(map(json.dumps,events+[{'type':'error','message':'fatal'}])))['cli_reported_success'])
  events.append({'type':'turn.failed','error':{'message':'synthetic failure'}})
  self.assertFalse(m.parse_result('codex','\n'.join(map(json.dumps,events)))['cli_reported_success'])
 def test_claude_parser_accepts_json_array_and_lines(self):
  good={'type':'result','is_error':False,'subtype':'success','result':'done'}
  for value in (json.dumps(good), json.dumps([{'type':'message'},good,{'type':'trailer'}]), json.dumps({'type':'message'})+'\n'+json.dumps(good)):
   self.assertTrue(m.parse_result('claude',value)['cli_reported_success'])
  self.assertFalse(m.parse_result('claude',json.dumps({'type':'result','subtype':'error','is_error':True}))['cli_reported_success'])
  with self.assertRaises(ValueError): m.parse_result('claude','[]')
  with self.assertRaises(ValueError): m.parse_result('claude','not json')
 def test_removed_flags_and_providers_are_rejected(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.CODEX_OK)
   common=['--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)]
   for args in [['codebuddy']+common, ['codex']+common+['--sandbox','none'], ['codex']+common+['--network'],
    ['claude']+common+['--skip-permissions'], ['claude']+common+['--stream']]:
    with self.subTest(args=args[:1]+args[-2:]),self.assertRaises(SystemExit),contextlib.redirect_stderr(io.StringIO()):
     self._run(args)
   self.assertFalse((root/'seen-args.json').exists())
 def test_dsh_final_does_not_prove_success(self):
  for kind, expected in [('completed',True),('aborted',False),('error',False)]:
   data=[{'type':'status','phase':'turn_end','reason':{'kind':kind}},{'type':'final','text':'hello'}]
   self.assertEqual(m.parse_result('dsh','\n'.join(map(json.dumps,data)))['cli_reported_success'],expected)
 def test_timeout_and_empty_output(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve()
   cli=root/'fake-cli'
   cli.write_text('#!/usr/bin/python3\nimport time\ntime.sleep(30)\n')
   cli.chmod(0o700)
   task=root/'task.txt'; task.write_text('synthetic local test; no external call')
   args=['run_worker.py','codex','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli),'--timeout','0.1']
   with patch.object(sys,'argv',args),contextlib.redirect_stdout(io.StringIO()):
    self.assertEqual(m.main(),1)
   result=json.loads(next((root/'runs').glob('*/summary.json')).read_text())
   self.assertEqual(result['state'],'timeout')
   self.assertFalse(result['handoff_ok'])
   with self.assertRaises(ProcessLookupError): os.kill(result['pid'],0)

 def _fake(self, root, body):
  cli=root/'fake-cli'; cli.write_text('#!/usr/bin/python3\n'+body); cli.chmod(0o700)
  task=root/'task.txt'; task.write_text('offline check')
  return cli, task
 def _run(self, args):
  with patch.object(sys,'argv',['run_worker.py']+args),contextlib.redirect_stdout(io.StringIO()):
   return m.main()
 CODEX_OK=('import json,sys\nfrom pathlib import Path\nPath("seen-args.json").write_text(json.dumps(sys.argv[1:]))\n'
  'for e in [{"type":"thread.started","thread_id":"t1"},{"type":"item.completed","item":{"type":"agent_message","text":"{\\"ok\\":true}"}},{"type":"turn.completed","usage":{}}]: print(json.dumps(e))\n')
 def test_codex_default_is_workspace_write_persisted_with_long_timeout(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.CODEX_OK)
   self.assertEqual(self._run(['codex','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)]),0)
   argv=json.loads((root/'seen-args.json').read_text())
   self.assertNotIn('--dangerously-bypass-approvals-and-sandbox',argv)
   self.assertIn('sandbox_mode="workspace-write"',argv)
   self.assertIn('sandbox_workspace_write.network_access=false',argv)
   self.assertIn('sandbox_workspace_write.writable_roots=[]',argv)
   self.assertNotIn('--ephemeral',argv)
   self.assertEqual(argv[argv.index('--model')+1],'gpt-6-astra')
   self.assertIn('model_reasoning_effort="high"',argv)
   r=json.loads(next((root/'runs').glob('*/summary.json')).read_text())
   self.assertEqual(r['timeout_seconds'],3600); self.assertEqual(r['session_id'],'t1')
 def test_codex_readonly_resume_and_schema(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.CODEX_OK)
   schema=root/'s.json'; schema.write_text('{"type":"object"}')
   self.assertEqual(self._run(['codex','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli),
     '--sandbox','read-only','--resume','t1','--schema',str(schema),'--model','gpt-6-astra']),0)
   argv=json.loads((root/'seen-args.json').read_text())
   self.assertEqual(argv[:2],['exec','resume'])
   self.assertIn('sandbox_mode="read-only"',argv)
   self.assertNotIn('--dangerously-bypass-approvals-and-sandbox',argv)
   self.assertEqual(argv[argv.index('--')-1],'t1')
   self.assertIn('--output-schema',argv)
   self.assertEqual(argv[argv.index('--model')+1],'gpt-6-astra')
   r=json.loads(next((root/'runs').glob('*/summary.json')).read_text())
   self.assertEqual(r['structured_output'],{'ok':True})
 def test_codex_resume_rejects_ephemeral(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.CODEX_OK)
   with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
    self._run(['codex','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli),'--resume','t1','--ephemeral'])
 def test_windows_batch_shim_is_rejected(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); shim=root/'fake.cmd'; shim.write_text('@echo off\n')
   task=root/'task.txt'; task.write_text('offline check')
   stderr=io.StringIO()
   with patch.dict(os.environ,{'AGENT_ORCH_CODEX_CLI':str(shim)}), \
     self.assertRaises(SystemExit) as caught, contextlib.redirect_stderr(stderr):
    self._run(['codex','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs')])
   self.assertNotEqual(caught.exception.code,0)
   self.assertIn('cmd.exe',stderr.getvalue()); self.assertIn('.exe',stderr.getvalue())
   self.assertFalse((root/'runs').exists())
 def test_idle_timeout_stops_silent_worker(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,'import time\nprint("x",flush=True)\ntime.sleep(30)\n')
   self.assertEqual(self._run(['codex','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli),'--idle-timeout','2']),1)
   r=json.loads(next((root/'runs').glob('*/summary.json')).read_text())
   self.assertEqual(r['state'],'idle_timeout'); self.assertLess(r['elapsed_seconds'],10)
   with self.assertRaises(ProcessLookupError): os.kill(r['pid'],0)
 def test_deepseek_defaults_to_task_patch(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,'import json,os,sys\nfrom pathlib import Path\nPath("seen-args.json").write_text(json.dumps(sys.argv[1:]))\nPath("seen-env.json").write_text(json.dumps({"has_key":bool(os.environ.get("DEEPSEEK_API_KEY"))}))\n')
   with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'fixture-only-key'}):
    self._run(['deepseek','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)])
   argv=json.loads((root/'seen-args.json').read_text())
   self.assertTrue(argv[argv.index('--patch')+1].endswith('dsh-task.patch.yml'))
   self.assertEqual(json.loads((root/'seen-env.json').read_text()),{'has_key':True})
   request=json.loads(next((root/'runs').glob('*/request.json')).read_text())
   self.assertEqual(request['entrypoint'],'explicit-cli')
   self.assertEqual(request['credential_source'],'launch-environment')
   self.assertEqual(request['config_provider'],'deepseek-official')
   self.assertEqual(request['config_model'],'deepseek-flash')
   self.assertEqual(request['config_reasoning_effort'],'high')
   self.assertEqual(request['config_api_host'],'api.deepseek.com')
   for name in ('request.json','summary.json','stdout.log','stderr.log'):
    self.assertNotIn('fixture-only-key',(next((root/'runs').glob('*/'+name))).read_text())
  patch_text=(Path(__file__).resolve().parents[1]/'scripts'/'dsh-task.patch.yml').read_text()
  for expected in ('baseURL: https://api.deepseek.com/anthropic',
                   'provider: deepseek-official', 'model: deepseek-flash',
                   'reasoningEffort: high'):
   self.assertIn(expected,patch_text)
  self.assertNotIn('api.codekey.ai',patch_text)

 # macOS default only; elsewhere resolve_cli searches PATH and could launch a real installed Harness.
 @unittest.skipUnless(sys.platform=='darwin','desktop-managed default exists only on macOS')
 def test_deepseek_uses_desktop_managed_cli_by_default(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,'import json,sys\nfrom pathlib import Path\nPath("seen-args.json").write_text(json.dumps(sys.argv[1:]))\n')
   with patch.object(m,'DSH_DESKTOP_CLI',str(cli)), patch.dict(os.environ,{'DEEPSEEK_API_KEY':'fixture-only-key'}):
    self._run(['deepseek','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs')])
   request=json.loads(next((root/'runs').glob('*/request.json')).read_text())
   self.assertEqual(request['entrypoint'],'desktop-managed-cli')
   argv=json.loads((root/'seen-args.json').read_text())
   self.assertEqual(argv[0],'headless')

 def test_deepseek_loads_saved_credential_without_logging_it(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); credential_file=root/'.credentials.yaml'
   credential_file.write_text('version: 1\nrefs:\n  DEEPSEEK_API_KEY: stored-test-key\n')
   env={'DSH_HOME':str(root),'PATH':os.environ.get('PATH','')}
   result=m.subprocess.CompletedProcess(args=['ruby'],returncode=0,stdout='stored-test-key',stderr='')
   with patch.object(m.shutil,'which',return_value='/usr/bin/ruby'),patch.object(m.subprocess,'run',return_value=result) as reader:
    source=m.deepseek_credential_source(env)
   self.assertEqual(source,'dsh-credentials-file')
   self.assertEqual(env['DEEPSEEK_API_KEY'],'stored-test-key')
   self.assertTrue(reader.call_args.kwargs['capture_output'])
   self.assertNotIn('stored-test-key',str(reader.call_args.args))

 def test_deepseek_credentials_python_fallback(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)
   credentials=root/'.credentials.yaml'
   credentials.write_text('# managed file\nversion: 1\nrefs:\n  # only this key is bridged\n  DEEPSEEK_API_KEY: "fallback-test-key"\n  OTHER_KEY: value\n')
   env={'DSH_HOME':str(root)}
   with patch.object(m.shutil,'which',return_value=None):
    self.assertEqual(m.deepseek_credential_source(env),'dsh-credentials-file')
   self.assertEqual(env['DEEPSEEK_API_KEY'],'fallback-test-key')
   credentials.write_text("refs:\n  DEEPSEEK_API_KEY: 'single-quoted-key'\n")
   single={'DSH_HOME':str(root)}
   with patch.object(m.shutil,'which',return_value=None):
    self.assertEqual(m.deepseek_credential_source(single),'dsh-credentials-file')
   self.assertEqual(single['DEEPSEEK_API_KEY'],'single-quoted-key')
   credentials.write_text('refs:\n  OTHER_KEY: value\n')
   missing={'DSH_HOME':str(root)}
   with patch.object(m.shutil,'which',return_value=None):
    self.assertIsNone(m.deepseek_credential_source(missing))
   self.assertNotIn('DEEPSEEK_API_KEY',missing)

 DESKTOP_OPENCODE=[{'id':'agent-default-model','config':{'provider':'opencode-go','model':'deepseek-v4.1-flash','reasoningEffort':'high'}},
  {'id':'llm-pi-ai','config':{'providers':{'opencode-go':{'models':[{'id':'deepseek-v4.1-flash'}],'apiKeyEnv':'OPENCODE_GO_API_KEY','apiKey':'inline-secret'}}}}]
 def _desktop(self, entries):
  desktop=self.config_home/'dsh'/'profiles'/'desktop'; desktop.mkdir(parents=True,exist_ok=True)
  (desktop/'cordis.patch.yml').write_text('# parsed by a mocked reader\n')
  return patch.object(m,'read_dsh_yaml',return_value=entries)
 SEEN=('import json,os,sys\nfrom pathlib import Path\nPath("seen-args.json").write_text(json.dumps(sys.argv[1:]))\n'
  'Path("seen-env.json").write_text(json.dumps({"opencode":bool(os.environ.get("OPENCODE_GO_API_KEY"))}))\n')
 def test_deepseek_follows_dsh_desktop_selection(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.SEEN)
   with self._desktop(self.DESKTOP_OPENCODE),patch.dict(os.environ,{'OPENCODE_GO_API_KEY':'fixture-only-key'}):
    self._run(['deepseek','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)])
   argv=json.loads((root/'seen-args.json').read_text())
   patches=[argv[i+1] for i,v in enumerate(argv) if v=='--patch']
   self.assertTrue(patches[0].endswith('dsh-task.patch.yml'))
   overlay=json.loads(Path(patches[1]).read_text())
   self.assertEqual(overlay[0]['config'],{'provider':'opencode-go','model':'deepseek-v4.1-flash','reasoningEffort':'high'})
   self.assertNotIn('inline-secret',json.dumps(overlay))
   self.assertEqual(json.loads((root/'seen-env.json').read_text()),{'opencode':True})
   request=json.loads(next((root/'runs').glob('*/request.json')).read_text())
   self.assertEqual((request['config_source'],request['config_provider'],request['config_model'],request['credential_env']),
                    ('dsh-desktop','opencode-go','deepseek-v4.1-flash','OPENCODE_GO_API_KEY'))
   for name in ('request.json','summary.json','dsh-desktop-selection.patch.yml'):
    self.assertNotIn('fixture-only-key',(next((root/'runs').glob('*/'+name))).read_text())
 def test_deepseek_rejects_unauthorized_desktop_provider(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.SEEN)
   chosen=[{'id':'agent-default-model','config':{'provider':'deepseek-account','model':'x'}}]
   with self._desktop(chosen),patch.dict(os.environ,{'DEEPSEEK_API_KEY':'k'}),self.assertRaises(SystemExit),contextlib.redirect_stderr(io.StringIO()):
    self._run(['deepseek','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)])
   self.assertFalse((root/'seen-args.json').exists())
 DESKTOP_PLUGIN=[{'id':'agent-default-model','config':{'provider':'dsh-opencode-go','model':'deepseek-v4.1-flash','reasoningEffort':'high'}},
  {'id':'llm-pi-ai','config':{'providers':{}}},
  {'id':'opencode-go','name':'dsh-opencode-go','config':{'apiKeyEnv':'DSH_OPENCODE_GO_ACCOUNT_X','apiKey':'inline-secret',
   'accounts':[{'id':'x','name':'OpenCode','apiKeyEnv':'DSH_OPENCODE_GO_ACCOUNT_X'}]}}]
 def test_deepseek_maps_plugin_provider_to_builtin_route(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.SEEN)
   with self._desktop(self.DESKTOP_PLUGIN),patch.dict(os.environ,{'DSH_OPENCODE_GO_ACCOUNT_X':'fixture-only-key'}):
    self._run(['deepseek','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)])
   argv=json.loads((root/'seen-args.json').read_text())
   patches=[argv[i+1] for i,v in enumerate(argv) if v=='--patch']
   overlay=json.loads(Path(patches[1]).read_text())
   self.assertEqual(overlay,[{'id':'agent-default-model','config':{'provider':'opencode-go','model':'deepseek-v4.1-flash','reasoningEffort':'high'}},
    {'id':'llm-pi-ai','config':{'providers':{'opencode-go':{'apiKeyEnv':'DSH_OPENCODE_GO_ACCOUNT_X'}}}}])
   request=json.loads(next((root/'runs').glob('*/request.json')).read_text())
   self.assertEqual((request['config_provider'],request['config_desktop_provider'],request['credential_env']),
                    ('opencode-go','dsh-opencode-go','DSH_OPENCODE_GO_ACCOUNT_X'))
   for name in ('request.json','summary.json','dsh-desktop-selection.patch.yml'):
    text=(next((root/'runs').glob('*/'+name))).read_text()
    self.assertNotIn('fixture-only-key',text); self.assertNotIn('inline-secret',text)
 def test_plugin_provider_without_key_ref_fails(self):
  entries=[self.DESKTOP_PLUGIN[0],{'id':'opencode-go','config':{'accounts':[]}}]
  with self._desktop(entries),self.assertRaises(ValueError):
   m.dsh_desktop_selection({'DSH_HOME':str(self.config_home/'dsh')})
 def test_deepseek_explicit_patch_ignores_desktop(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.SEEN)
   with self._desktop(self.DESKTOP_OPENCODE) as reader,patch.dict(os.environ,{'DEEPSEEK_API_KEY':'k'}):
    self._run(['deepseek','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli),'--patch',str(m.DSH_DEFAULT_PATCH)])
   reader.assert_not_called()
   argv=json.loads((root/'seen-args.json').read_text())
   self.assertEqual(argv.count('--patch'),1)
 @unittest.skipUnless(m.shutil.which('ruby'),'ruby parses DSH YAML')
 def test_read_dsh_yaml_handles_js_tags(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'cordis.patch.yml'
   path.write_text("- id: agent-default-model\n  disabled: !!js '!ctx.get(''x'')'\n  config:\n    provider: opencode-go\n    resetsAt: 2026-11-05T10:44:59.000Z\n")
   self.assertEqual(m.read_dsh_yaml(path,os.environ)[0]['config']['provider'],'opencode-go')

 CLAUDE_OK=('import json,os,sys\nfrom pathlib import Path\n'
  'Path("seen-args.json").write_text(json.dumps(sys.argv[1:]))\n'
  'Path("seen-env.json").write_text(json.dumps({"effort":os.environ.get("CLAUDE_CODE_EFFORT_LEVEL"),"nested":os.environ.get("CLAUDECODE"),"auto_memory":os.environ.get("CLAUDE_CODE_DISABLE_AUTO_MEMORY")}))\n'
  'print(json.dumps({"type":"system","subtype":"init","model":"claude-opus-5-5"}))\n'
  'print(json.dumps({"type":"result","subtype":"success","is_error":False,"session_id":"c1","result":"review complete","modelUsage":{"claude-opus-5-5":{"inputTokens":10,"outputTokens":3}},"total_cost_usd":0.01,"num_turns":1}))\n')
 def test_claude_default_is_bounded_opus_medium_without_tools(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.CLAUDE_OK)
   with patch.dict(os.environ,{'CLAUDECODE':'1','CLAUDE_CODE_EFFORT_LEVEL':'high'}):
    self.assertEqual(self._run(['claude','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)]),0)
   argv=json.loads((root/'seen-args.json').read_text())
   for flag,value in [('--model','claude-opus-5-5'),('--effort','medium'),('--max-turns','6'),('--tools',''),('--permission-mode','dontAsk'),('--permission-prompts','none'),('--setting-sources','')]:
    self.assertEqual(argv[argv.index(flag)+1],value)
   for flag in ['--safe-mode','--restricted','--strict-mcp-config','--disable-slash-commands']:
    self.assertIn(flag,argv)
   self.assertNotIn('--fallback-model',argv); self.assertNotIn('--dangerously-skip-permissions',argv)
   self.assertEqual(json.loads(argv[argv.index('--settings')+1]),{'fastMode':False})
   self.assertEqual(json.loads(argv[argv.index('--mcp-config')+1]),{'mcpServers':{}})
   env=json.loads((root/'seen-env.json').read_text())
   self.assertEqual(env,{'effort':'medium','nested':None,'auto_memory':'1'})
   r=json.loads(next((root/'runs').glob('*/summary.json')).read_text())
   self.assertEqual(r['requested_model'],'claude-opus-5-5'); self.assertEqual(r['requested_effort'],'medium')
   self.assertEqual(r['reported_models'],['claude-opus-5-5']); self.assertIsNone(r['max_budget_usd']); self.assertNotIn('--max-budget-usd',argv)
   self.assertEqual(r['session_id'],'c1'); self.assertEqual(r['reported_cost_usd'],0.01)
   self.assertEqual(r['api_host'],'relay.example.com')
 def test_claude_read_tools_resume_stream_and_schema(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve()
   body=self.CLAUDE_OK.replace('"result":"review complete"','"result":"review complete","structured_output":{"ok":true}')
   # The body is Python source, so JSON true must be Python True.
   cli,task=self._fake(root,body.replace('"ok":true','"ok":True'))
   schema=root/'schema.json'; schema.write_text('{"type":"object"}')
   self.assertEqual(self._run(['claude','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli),
    '--tools','Read,Glob,Grep','--schema',str(schema),'--resume','c1','--max-budget-usd','1','--max-turns','3']),0)
   argv=json.loads((root/'seen-args.json').read_text())
   self.assertEqual(argv[argv.index('--allowedTools')+1],'Read,Glob,Grep')
   self.assertEqual(argv[argv.index('--resume')+1],'c1'); self.assertIn('--verbose',argv)
   self.assertEqual(argv[argv.index('--output-format')+1],'stream-json')
   self.assertEqual(json.loads(argv[argv.index('--json-schema')+1]),{'type':'object'})
   r=json.loads(next((root/'runs').glob('*/summary.json')).read_text())
   self.assertEqual(argv[argv.index('--max-budget-usd')+1],'1.0')
   self.assertEqual(r['structured_output'],{'ok':True}); self.assertEqual(r['max_budget_usd'],1)
 def test_claude_rejects_write_execution_bypass_and_invalid_budget(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.CLAUDE_OK)
   base=['claude','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)]
   for flags in [['--tools','Write'],['--tools','Bash'],['--tools','Agent'],['--tools','default'],
    ['--patch','unused'],
    ['--max-budget-usd','0'],['--max-budget-usd','-1'],['--max-budget-usd','nan'],['--max-budget-usd','inf']]:
    with self.subTest(flags=flags),self.assertRaises(SystemExit),contextlib.redirect_stderr(io.StringIO()):
     self._run(base+flags)
   self.assertFalse((root/'seen-args.json').exists())
 def test_claude_errors_limits_and_permission_denials_are_not_success(self):
  for subtype in ['error_max_budget_usd','error_max_turns','error_during_execution']:
   data={'type':'result','subtype':subtype,'is_error':True,'errors':['stopped']}
   self.assertFalse(m.parse_result('claude',json.dumps(data))['cli_reported_success'])
  self.assertFalse(m.parse_result('claude',json.dumps({'type':'result','subtype':'success','is_error':False}))['cli_reported_success'])
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve()
   body=self.CLAUDE_OK.replace('"result":"review complete"','"result":"review complete","permission_denials":[{"tool_name":"Read"}]')
   cli,task=self._fake(root,body)
   self.assertEqual(self._run(['claude','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)]),1)
   r=json.loads(next((root/'runs').glob('*/summary.json')).read_text())
   self.assertTrue(r['transport_ok']); self.assertFalse(r['handoff_ok'])
 def test_claude_result_only_reports_model_and_counts_builtin_retries(self):
  data=[{'type':'system','subtype':'api_retry','attempt':1},
   {'type':'result','subtype':'success','is_error':False,'result':'done',
    'modelUsage':{'claude-opus-5-5':{'inputTokens':100}},'total_cost_usd':0.1}]
  r=m.parse_result('claude','\n'.join(map(json.dumps,data)))
  self.assertEqual(r['reported_models'],['claude-opus-5-5']); self.assertEqual(r['api_retries'],1)
  self.assertTrue(r['cli_reported_success'])
 def test_claude_unexpected_model_tools_mcp_or_fast_mode_fail_handoff(self):
  scenarios=[self.CLAUDE_OK.replace('claude-opus-5-5','different-model'),
   self.CLAUDE_OK.replace('"subtype":"init","model"','"subtype":"init","tools":["Bash"],"model"'),
   self.CLAUDE_OK.replace('"subtype":"init","model"','"subtype":"init","mcp_servers":[{"name":"unwanted"}],"model"'),
   self.CLAUDE_OK.replace('"subtype":"success","is_error"','"subtype":"success","fast_mode_state":"on","is_error"')]
  for body in scenarios:
   with self.subTest(body=body),tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp).resolve(); cli,task=self._fake(root,body)
    self.assertEqual(self._run(['claude','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)]),1)
    r=json.loads(next((root/'runs').glob('*/summary.json')).read_text())
    self.assertTrue(r['transport_ok']); self.assertFalse(r['handoff_ok'])
    self.assertIn('contract_error',r)
 def test_claude_destination_accepts_any_https_relay_but_rejects_unsafe_urls(self):
  self.assertEqual(m.claude_destination({'ANTHROPIC_BASE_URL':'https://relay.example.com'}),'relay.example.com')
  self.assertEqual(m.claude_destination({'ANTHROPIC_BASE_URL':'https://relay.example:8443/v1/'}),'relay.example')
  self.assertEqual(m.claude_destination({}),'api.anthropic.com')
  for url in ['http://relay.example.com', 'https://relay.example.com:invalid', 'https://', 'ftp://relay.example',
   'https://user:secret@relay.example.com', 'https://relay.example.com/?token=secret', 'https://relay.example.com/#private']:
   with self.subTest(url=url),self.assertRaises(ValueError) as caught:
    m.claude_destination({'ANTHROPIC_BASE_URL':url})
   self.assertNotIn('secret',str(caught.exception)); self.assertNotIn('private',str(caught.exception))
  for key in ['CLAUDE_CODE_USE_BEDROCK','CLAUDE_CODE_USE_VERTEX','CLAUDE_CODE_USE_FOUNDRY']:
   with self.subTest(key=key),self.assertRaises(ValueError):
    m.claude_destination({'ANTHROPIC_BASE_URL':'https://relay.example.com',key:'1'})
 def test_claude_insecure_destination_never_launches_cli(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); cli,task=self._fake(root,self.CLAUDE_OK)
   with patch.dict(os.environ,{'ANTHROPIC_BASE_URL':'http://other.example'}),self.assertRaises(SystemExit),contextlib.redirect_stderr(io.StringIO()):
    self._run(['claude','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/'runs'),'--cli',str(cli)])
   self.assertFalse((root/'seen-args.json').exists()); self.assertFalse((root/'runs').exists())
 def test_contract_errors_accumulate_without_overwriting(self):
  summary={'handoff_ok':True}
  m.contract_error(summary,'wrong model'); m.contract_error(summary,'wrong tools')
  self.assertEqual(summary['contract_errors'],['wrong model','wrong tools'])
  self.assertEqual(summary['contract_error'],'wrong model; wrong tools')
  self.assertFalse(summary['handoff_ok'])

 def _dsh_session(self,cwd_folder,sid):
  root=self.config_home/'dsh'
  d=root/'sessions'/cwd_folder/sid; d.mkdir(parents=True); (d/'session.v4.jsonl.zstd').write_text('x')
  c=root/'storages'/'session_projcache'/'sessions'; c.mkdir(parents=True,exist_ok=True); (c/(sid+'.json')).write_text('{}')
  return root
 def test_archive_deepseek_session_removes_empty_workspace_and_restores(self):
  root=self._dsh_session('--D-work-reviews-X--','session-abc')
  r=m.archive_session('deepseek','session-abc',os.environ)
  self.assertEqual(r['errors'],[]); self.assertEqual(len(r['moved']),2)
  self.assertFalse((root/'sessions'/'--D-work-reviews-X--').exists())
  self.assertTrue((root/'sessions').is_dir())
  self.assertFalse((root/'storages'/'session_projcache'/'sessions'/'session-abc.json').exists())
  self.assertTrue((root/'storages'/'session_projcache'/'sessions').is_dir())
  arch=self.config_home/'session-archive'/'deepseek'
  self.assertTrue((arch/'sessions'/'--D-work-reviews-X--'/'session-abc'/'session.v4.jsonl.zstd').is_file())
  back=m.restore_session('deepseek','session-abc',os.environ)
  self.assertEqual(back['errors'],[]); self.assertEqual(len(back['restored']),2)
  self.assertTrue((root/'sessions'/'--D-work-reviews-X--'/'session-abc'/'session.v4.jsonl.zstd').is_file())
  self.assertFalse(m.manifest_path('deepseek','session-abc',os.environ).exists())
  self.assertEqual(m.archive_session('deepseek','session-abc',os.environ)['errors'],[])
 def test_archive_keeps_workspace_with_other_sessions(self):
  root=self._dsh_session('--D-proj--','session-a'); self._dsh_session('--D-proj--','session-b')
  r=m.archive_session('deepseek','session-a',os.environ)
  self.assertEqual(r['removed_empty_dirs'],[])
  self.assertTrue((root/'sessions'/'--D-proj--'/'session-b').is_dir())
 def test_archive_claude_session_file_and_folder(self):
  proj=self.config_home/'claude'/'projects'/'D--work-reviews-X'; (proj/'c1').mkdir(parents=True)
  (proj/'c1.jsonl').write_text('{}'); (proj/'c1'/'subagents.jsonl').write_text('{}')
  r=m.archive_session('claude','c1',os.environ)
  self.assertEqual(r['errors'],[]); self.assertEqual(len(r['moved']),2)
  self.assertFalse(proj.exists())
  m.restore_session('claude','c1',os.environ)
  self.assertTrue((proj/'c1.jsonl').is_file()); self.assertTrue((proj/'c1'/'subagents.jsonl').is_file())
 def test_archive_rejects_unsafe_ids_and_codex(self):
  for bad in ('../x','a/b','a\b','..','',None):
   self.assertIn('skipped',m.archive_session('deepseek',bad,os.environ))
   self.assertEqual(m.session_paths('claude',bad,os.environ),[])
  self.assertIn('skipped',m.archive_session('codex','t1',os.environ))
  self.assertEqual(m.archive_session('deepseek','session-missing',os.environ)['moved'],[])

 CODEX_EVENTS=[{'type':'thread.started','thread_id':'t1'},
  {'type':'item.completed','item':{'type':'agent_message','text':'{"ok":true}'}},
  {'type':'turn.completed','usage':{}}]
 def _mock_codex_popen(self,events=None):
  text='\n'.join(json.dumps(e,ensure_ascii=False) for e in (events or self.CODEX_EVENTS))+'\n'
  seen={}
  class Proc:
   pid=4242
   def __init__(self,cmd,**kwargs):
    seen['cmd']=cmd; kwargs['stdout'].write(text); kwargs['stdout'].flush()
   def wait(self,timeout=None): return 0
   def poll(self): return 0
  return seen,patch.object(m.subprocess,'Popen',Proc)
 def _codex_run(self,root,extra,runs='runs',popen=None):
  cli=root/'codex.exe'; cli.write_bytes(b'')
  task=root/'task.txt'; task.write_text('实现 X。\n',encoding='utf-8')
  args=['codex','--cwd',str(root),'--task-file',str(task),'--runs-dir',str(root/runs),'--cli',str(cli)]+extra
  with popen:
   return self._run(args),next((root/runs).glob('*/summary.json'))
 def test_codex_preset_work_appends_rules(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); seen,popen=self._mock_codex_popen()
   rc,summary_path=self._codex_run(root,['--preset','work'],popen=popen)
   self.assertEqual(rc,0)
   expected='实现 X。\n\n'+m.CODEX_WORK_RULES
   self.assertEqual(seen['cmd'][-1],expected)
   self.assertEqual(summary_path.parent.joinpath('task.txt').read_text(encoding='utf-8'),expected)
   request=json.loads(summary_path.parent.joinpath('request.json').read_text())
   summary=json.loads(summary_path.read_text())
   self.assertEqual(request['preset'],'work'); self.assertEqual(summary['preset'],'work')
   self.assertEqual(request['sandbox'],'workspace-write')
   self.assertEqual(request['requested_model'],'gpt-6-astra')
 def test_codex_preset_review_forces_readonly_and_prepends_rules(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); seen,popen=self._mock_codex_popen()
   rc,summary_path=self._codex_run(root,['--preset','review'],popen=popen)
   self.assertEqual(rc,0)
   expected=m.CODEX_REVIEW_RULES+'\n\n实现 X。\n'
   self.assertEqual(seen['cmd'][-1],expected)
   self.assertIn('sandbox_mode="read-only"',seen['cmd'])
   request=json.loads(summary_path.parent.joinpath('request.json').read_text())
   self.assertEqual((request['preset'],request['sandbox']),('review','read-only'))
 def test_codex_without_preset_keeps_original_task_and_meta(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); seen,popen=self._mock_codex_popen()
   rc,summary_path=self._codex_run(root,[],popen=popen)
   self.assertEqual(rc,0)
   self.assertEqual(seen['cmd'][-1],'实现 X。\n')
   request=json.loads(summary_path.parent.joinpath('request.json').read_text())
   self.assertNotIn('preset',request)
   self.assertEqual((request['sandbox'],request['requested_model'],request['requested_effort']),
                    ('workspace-write','gpt-6-astra','high'))
 def test_codex_preset_review_rejects_workspace_write(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve()
   with self.assertRaises(SystemExit),contextlib.redirect_stderr(io.StringIO()):
    self._run(['codex','--preset','review','--sandbox','workspace-write'])
   self.assertFalse((root/'runs').exists())
 def test_preset_rejected_for_non_codex(self):
  for args in (['deepseek','--preset','work'],['claude','--preset','review']):
   with self.subTest(args=args),self.assertRaises(SystemExit),contextlib.redirect_stderr(io.StringIO()):
    self._run(args)
 def test_codex_model_slots_from_config(self):
  slots={'codex':{'default_model':'slot-default','work_model':'slot-work','review_model':'slot-review','effort':'medium'}}
  (self.config_home/'config.json').write_text(json.dumps(slots))
  cases=[([],'slot-default','medium'),(['--preset','work'],'slot-work','medium'),
   (['--preset','review'],'slot-review','medium'),(['--preset','work','--model','explicit-model'],'explicit-model','medium'),
   (['--preset','work','--effort','low'],'slot-work','low')]
  for index,(extra,model,effort) in enumerate(cases):
   with self.subTest(extra=extra),tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp).resolve(); seen,popen=self._mock_codex_popen()
    rc,summary_path=self._codex_run(root,extra,runs='runs%d'%index,popen=popen)
    self.assertEqual(rc,0)
    request=json.loads(summary_path.parent.joinpath('request.json').read_text())
    self.assertEqual((request['requested_model'],request['requested_effort']),(model,effort))
  (self.config_home/'config.json').write_text(json.dumps({'codex':{'default_model':'fallback-only','effort':'high'}}))
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve(); seen,popen=self._mock_codex_popen()
   self._codex_run(root,['--preset','work'],popen=popen)
   self.assertIn('--model',seen['cmd']); self.assertEqual(seen['cmd'][seen['cmd'].index('--model')+1],'fallback-only')
 def test_codex_routing(self):
  path=self.config_home/'routes.json'
  roles={name:dict(provider='codex',model=name+'-model',effort=effort)
         for name,effort in [('chores','low'),('heavy','xhigh'),('review','medium')]}
  path.write_text(json.dumps({'roles':roles}))
  (self.config_home/'config.json').write_text(json.dumps({'routing_file':str(path)}))
  for args,role in [([], 'chores'),(['--preset','work'],'chores'),(['--preset','review'],'review'),
                    (['--role',' heavy '],'heavy'),(['--model','override','--effort','high'],'chores')]:
   with self.subTest(args=args):
    req=self._routing_request(args)
    self.assertEqual((req['role'],req['routing_file']),(role,str(path)))
    expected=('override','high') if '--model' in args else (roles[role]['model'],roles[role]['effort'])
    self.assertEqual((req['requested_model'],req['requested_effort']),expected)

 def _routing_request(self,args):
  with tempfile.TemporaryDirectory() as tmp:
   seen,popen=self._mock_codex_popen()
   rc,summary=self._codex_run(Path(tmp).resolve(),args,popen=popen)
   self.assertEqual(rc,0)
   return json.loads((summary.parent/'request.json').read_text(encoding='utf-8'))

 def test_codex_routing_fallback(self):
  for preset,effort in [('work','medium'),('review','low')]:
   config={'codex':{'default_model':'legacy',preset+'_effort':effort}}
   path=self.config_home/(preset+'.json')
   for case in ('absent','missing','broken','foreign','invalid'):
    with self.subTest(preset=preset,case=case):
     if case!='absent':
      config['routing_file']=str(path)
     if case=='broken':
      path.write_text('{')
     elif case in ('foreign','invalid'):
      slot=dict(provider='other',model='foreign',effort='xhigh') if case=='foreign' else dict(provider='codex',model=' ',effort='bad')
      path.write_text(json.dumps({'roles':{'review':slot,'chores':slot}}))
     (self.config_home/'config.json').write_text(json.dumps(config))
     req=self._routing_request(['--preset',preset])
     self.assertEqual((req['requested_model'],req['requested_effort']),('legacy',effort))
     self.assertEqual('routing_file' in req,case in ('foreign','invalid'))

 def test_find_windows_store_codex_picks_latest_and_ignores_runtime(self):
  with tempfile.TemporaryDirectory() as tmp:
   apps=Path(tmp)
   def package(name,exe=True):
    resources=apps/name/'app'/'resources'; resources.mkdir(parents=True)
    if exe: (resources/'codex.exe').write_bytes(b'')
   package('OpenAI.Codex_26.999.1.0_x64__2p2nqsd0c76g0')
   package('OpenAI.Codex_26.1123.12889.0_x64__2p2nqsd0c76g0')
   package('OpenAI.Codex_26.1123.9999.0_x64__2p2nqsd0c76g0')
   package('openai.codex_26.1000.1.0_x64__2p2nqsd0c76g0')
   package('OpenAI.CodexPrimaryRuntime.v26-1201-1055-0_x64__2p2nqsd0c76g0')  # decoy: has an exe but wrong prefix
   package('OpenAI.Codex_26.1300.1.0_x64__2p2nqsd0c76g0',exe=False)         # decoy: no codex.exe
   expected=apps/'OpenAI.Codex_26.1123.12889.0_x64__2p2nqsd0c76g0'/'app'/'resources'/'codex.exe'
   self.assertEqual(Path(m.find_windows_store_codex(apps)),expected)
   self.assertIsNone(m.find_windows_store_codex(apps/'missing'))
   empty=apps/'empty'; empty.mkdir()
   self.assertIsNone(m.find_windows_store_codex(empty))
 def test_find_windows_store_codex_falls_back_to_registry(self):
  candidates=[((26,1123,9999,0),Path(r'C:\old\codex.exe')),((26,1123,12889,0),Path(r'C:\new\codex.exe'))]
  with patch.object(m,'_scan_windows_store_codex',return_value=[]), \
    patch.object(m,'_registry_windows_store_codex',return_value=candidates):
   self.assertEqual(m.find_windows_store_codex(),str(Path(r'C:\new\codex.exe')))
  with patch.object(m,'_scan_windows_store_codex',return_value=[]),patch.object(m,'_registry_windows_store_codex',return_value=[]):
   self.assertIsNone(m.find_windows_store_codex())
 def test_resolve_cli_recovers_stale_windows_store_path(self):
  detected=r'C:\Program Files\WindowsApps\OpenAI.Codex_26.1201.1.0_x64__x\app\resources\codex.exe'
  stale={'cli':{'codex':r'C:\Program Files\WindowsApps\OpenAI.Codex_26.1117.4957.0_x64__x\app\resources\codex.exe'}}
  (self.config_home/'config.json').write_text(json.dumps(stale))
  env={'AGENT_ORCH_HOME':str(self.config_home)}
  with patch.object(m.sys,'platform','win32'),patch.object(m,'find_windows_store_codex',return_value=detected):
   self.assertEqual(m.resolve_cli('codex',env=env),(detected,'windows-store-auto'))
   self.assertFalse(m.is_windows_store_codex_path(r'C:\Tools\codex.exe'))
   self.assertTrue(m.is_windows_store_codex_path(r'C:\Program Files\WindowsApps\OpenAI.Codex_1.0_x64__x\app\resources\codex.exe'))
  (self.config_home/'config.json').write_text('{}')
  with patch.object(m.sys,'platform','win32'),patch.object(m,'find_windows_store_codex',return_value=detected):
   shim=str(self.config_home/'codex.cmd')
   with patch.object(m.shutil,'which',return_value=shim):
    self.assertEqual(m.resolve_cli('codex',env=env),(detected,'windows-store-auto'))
   with patch.object(m.shutil,'which',return_value=None):
    self.assertEqual(m.resolve_cli('codex',env=env),(detected,'windows-store-auto'))
   real=str(self.config_home/'codex.exe')
   with patch.object(m.shutil,'which',return_value=real):
    self.assertEqual(m.resolve_cli('codex',env=env),(real,'path'))
  # A non-Store config path is not second-guessed even when it is missing.
  (self.config_home/'config.json').write_text(json.dumps({'cli':{'codex':r'D:\Tools\codex.exe'}}))
  with patch.object(m.sys,'platform','win32'),patch.object(m,'find_windows_store_codex',return_value=detected):
   self.assertEqual(m.resolve_cli('codex',env=env),(r'D:\Tools\codex.exe','config'))
 def test_codex_check_without_task_args(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp); cli=root/'codex.exe'; cli.write_bytes(b'')
   replies=[subprocess.CompletedProcess([],0,'codex-cli 0.120.0\n',''),
            subprocess.CompletedProcess([],1,'Not logged in\n','')]
   stdout=io.StringIO()
   with patch.object(m,'resolve_cli',return_value=(str(cli),'config')), \
     patch.object(m.subprocess,'run',side_effect=replies) as run, \
     patch.object(sys,'argv',['run_worker.py','codex','--check']),contextlib.redirect_stdout(stdout):
    self.assertEqual(m.main(),0)
   report=json.loads(stdout.getvalue())
   self.assertEqual((report['ok'],report['provider'],report['cli_source']),(True,'codex','config'))
   self.assertEqual((report['cli_path'],report['version'],report['login_status'],report['login_exit_code']),
                    (str(cli),'codex-cli 0.120.0','Not logged in',1))
   self.assertIsNone(report['error'])
   self.assertEqual([call.args[0] for call in run.call_args_list],[[str(cli),'--version'],[str(cli),'login','status']])
 def test_codex_check_fails_offline_for_missing_or_batch_cli(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)
   for cli,expected in ((root/'missing.exe','CLI missing'),(root/'codex.cmd','.cmd')):
    if cli.suffix=='.cmd': cli.write_text('@echo off\n')
    stdout=io.StringIO()
    with patch.object(m.subprocess,'run') as run,patch.object(sys,'argv',['run_worker.py','codex','--check','--cli',str(cli)]), \
      contextlib.redirect_stdout(stdout):
     self.assertEqual(m.main(),1)
    report=json.loads(stdout.getvalue())
    self.assertFalse(report['ok']); self.assertIn(expected,report['error'])
    run.assert_not_called()
 def test_codex_check_fails_when_version_command_fails(self):
  with tempfile.TemporaryDirectory() as tmp:
   cli=Path(tmp)/'codex.exe'; cli.write_bytes(b'')
   replies=[subprocess.CompletedProcess([],1,'','broken\n'),
            subprocess.CompletedProcess([],0,'Logged in\n','')]
   stdout=io.StringIO()
   with patch.object(m.subprocess,'run',side_effect=replies),patch.object(sys,'argv',['run_worker.py','codex','--check','--cli',str(cli)]), \
     contextlib.redirect_stdout(stdout):
    self.assertEqual(m.main(),1)
   report=json.loads(stdout.getvalue())
   self.assertFalse(report['ok']); self.assertIn('--version exited 1',report['error'])
   self.assertEqual(report['login_exit_code'],0)

if __name__=='__main__': unittest.main(verbosity=2)
