"""Settings roots are configurable; shipped hook commands belong to the installer."""
from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest
import shutil

try:
    from session_isolation import isolate_session
except ImportError:
    from tests.session_isolation import isolate_session


def fixture_env(home, config):
    environment = isolate_session(dict(os.environ), config, 'hook-install-fixture')
    environment['HOME'] = home
    return environment


ROOT = Path(__file__).resolve().parents[1]


class HookInstallation(unittest.TestCase):
    def test_both_sets_are_idempotent_when_config_and_installation_share_root(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / 'config'
            scripts = cfg / 'scripts'
            shutil.copytree(ROOT / '.claude/scripts', scripts)
            env = fixture_env(d, cfg)
            wires = [scripts / 'wire-park-hooks.sh', scripts / 'wire-skill-edit-hook.sh',
                     scripts / 'wire-guard-hooks.sh']
            for wire in wires:
                subprocess.run([str(wire)], env=env, capture_output=True, check=True)
            settings = cfg / 'settings.json'
            before = settings.read_bytes()
            backups = sorted(cfg.glob('settings.json.bak-*'))
            for wire in wires:
                result = subprocess.run([str(wire)], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('No changes', result.stdout)
                self.assertEqual(settings.read_bytes(), before)
            self.assertEqual(sorted(cfg.glob('settings.json.bak-*')), backups)

    def test_separate_config_root_wires_and_removes_actual_installed_helpers(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / 'different config root';cfg.mkdir()
            env = fixture_env(d, cfg)
            scripts = ROOT / '.claude/scripts'
            for wire in ['wire-skill-edit-hook.sh', 'wire-park-hooks.sh', 'wire-guard-hooks.sh']:
                r = subprocess.run([str(scripts/wire)], env=env, capture_output=True, text=True)
                self.assertEqual(0, r.returncode, r.stderr)
            data=json.loads((cfg/'settings.json').read_text())
            commands=[h['command'] for rows in data['hooks'].values() for row in rows for h in row['hooks']]
            self.assertTrue(commands)
            self.assertTrue(all(str(scripts) in command for command in commands), commands)
            self.assertFalse(any(str(cfg/'scripts') in command for command in commands))
            for wire in ['wire-skill-edit-hook.sh', 'wire-park-hooks.sh', 'wire-guard-hooks.sh']:
                r=subprocess.run([str(scripts/wire),'--remove'],env=env,capture_output=True,text=True)
                self.assertEqual(0,r.returncode,r.stderr)
            remaining=json.loads((cfg/'settings.json').read_text())['hooks']
            self.assertFalse(any(remaining.values()), remaining)

    def test_symlinked_settings_stay_a_link_and_the_real_file_gets_the_hooks(self):
        for wire in ['wire-skill-edit-hook.sh', 'wire-park-hooks.sh', 'wire-guard-hooks.sh']:
            with self.subTest(wire=wire), tempfile.TemporaryDirectory() as d:
                cfg = Path(d) / 'config'
                dotfiles = Path(d) / 'dot files'
                cfg.mkdir()
                dotfiles.mkdir()
                real = dotfiles / 'settings.json'
                real.write_text('{}')
                (dotfiles / 'link.json').symlink_to('settings.json')
                settings = cfg / 'settings.json'
                settings.symlink_to('../dot files/link.json')
                r = subprocess.run([str(ROOT / '.claude/scripts' / wire)], env=fixture_env(d, cfg),
                                   capture_output=True, text=True)
                self.assertEqual(0, r.returncode, r.stderr)
                self.assertTrue(settings.is_symlink())
                self.assertTrue(json.loads(real.read_text()).get('hooks'))
                self.assertEqual(['link.json', 'settings.json'],
                                 sorted(p.name for p in dotfiles.iterdir()))

    def test_current_config_legacy_commands_migrate_without_duplicates_or_foreign_removal(self):
        with tempfile.TemporaryDirectory() as d:
            cfg=Path(d)/'cfg';cfg.mkdir()
            old=str(cfg/'scripts/skill-edit-marker.sh')
            foreign='"/other/tool.sh"'
            (cfg/'settings.json').write_text(json.dumps({'hooks':{'PostToolUse':[{'matcher':'Write|Edit','hooks':[{'type':'command','command':old,'timeout':5},{'type':'command','command':foreign,'timeout':5}]}]}}))
            env=fixture_env(d, cfg)
            wire=ROOT/'.claude/scripts/wire-skill-edit-hook.sh'
            for _ in range(2):
                r=subprocess.run([str(wire)],env=env,capture_output=True,text=True);self.assertEqual(0,r.returncode,r.stderr)
            commands=[h['command'] for rows in json.loads((cfg/'settings.json').read_text())['hooks'].values() for row in rows for h in row['hooks']]
            self.assertIn(foreign,commands)
            self.assertNotIn(old,commands)
            self.assertEqual(1,sum('skill-edit-marker.sh' in c for c in commands))


    def test_invalid_settings_preserved_and_unknown_old_root_not_claimed_absent(self):
        with tempfile.TemporaryDirectory() as d:
            cfg=Path(d)/'cfg';cfg.mkdir()
            env=fixture_env(d, cfg)
            settings=cfg/'settings.json';settings.write_text('{invalid')
            wire=ROOT/'.claude/scripts/wire-skill-edit-hook.sh'
            r=subprocess.run([str(wire),'--remove'],env=env,capture_output=True,text=True)
            self.assertNotEqual(0,r.returncode)
            self.assertEqual('{invalid',settings.read_text())
            unknown='"/old-root/scripts/skill-edit-marker.sh"'
            settings.write_text(json.dumps({'hooks':{'PostToolUse':[{'matcher':'Write|Edit','hooks':[{'type':'command','command':unknown}]}]}}))
            original=settings.read_bytes()
            r=subprocess.run([str(wire),'--remove'],env=env,capture_output=True,text=True)
            self.assertEqual(0,r.returncode,r.stderr)
            self.assertEqual(original,settings.read_bytes())
            self.assertIn('this installation or current config root',r.stdout)
            self.assertNotIn('already in their target state',r.stdout)


    def test_park_startup_helpers_use_installer_root_and_preserve_foreign_settings(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / 'separate config'; cfg.mkdir()
            settings = cfg / 'settings.json'
            foreign = {'type': 'command', 'command': 'foreign-startup-command', 'timeout': 9}
            initial = {'permissions': {'allow': ['Read']}, 'env': {'KEEP': 'value'},
                       'hooks': {'SessionStart': [{'matcher': 'startup', 'hooks': [foreign]}]}}
            settings.write_text(json.dumps(initial))
            env = fixture_env(d, cfg)
            wire = ROOT / '.claude/scripts/wire-park-hooks.sh'
            for _ in range(2):
                result = subprocess.run([str(wire)], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            added = json.loads(settings.read_text())
            self.assertEqual(added['permissions'], initial['permissions'])
            self.assertEqual(added['env'], initial['env'])
            for event, name in [('SessionStart', 'harness-semantics-check.py'),
                                ('UserPromptSubmit', 'park-preflight.py')]:
                commands = [h['command'] for row in added['hooks'][event] for h in row['hooks']]
                expected = 'python3 "' + str(ROOT / '.claude/scripts' / name) + '"'
                self.assertEqual(commands.count(expected), 1, commands)
                self.assertFalse(any(str(cfg / 'scripts') in c for c in commands))
            result = subprocess.run([str(wire), '--remove'], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            remaining = json.loads(settings.read_text())
            commands = [h['command'] for rows in remaining['hooks'].values() for row in rows for h in row['hooks']]
            self.assertEqual(commands, ['foreign-startup-command'])
            self.assertEqual(remaining['permissions'], initial['permissions'])
            self.assertEqual(remaining['env'], initial['env'])
            self.assertFalse((cfg / 'harness-semantics.json').exists())


    def test_guard_set_wires_pretooluse_guards_and_preserves_foreign_hooks(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / 'cfg'; cfg.mkdir()
            settings = cfg / 'settings.json'
            foreign = {'type': 'command', 'command': 'foreign-pre-tool-check', 'timeout': 5}
            settings.write_text(json.dumps({'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [foreign]}]}}))
            env = fixture_env(d, cfg)
            wire = ROOT / '.claude/scripts/wire-guard-hooks.sh'
            for _ in range(2):
                result = subprocess.run([str(wire)], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            rows = json.loads(settings.read_text())['hooks']['PreToolUse']
            commands = {h['command']: row['matcher'] for row in rows for h in row['hooks']}
            scripts = ROOT / '.claude/scripts'
            vault = 'python3 "' + str(scripts / 'vault-lock-guard.py') + '" || true'
            bash = 'python3 "' + str(scripts / 'bash-guard.py') + '" || true'
            self.assertEqual(commands[bash], '^Bash$')
            for tool in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'Bash',
                         'mcp__obsidian__obsidian_delete_note'):
                self.assertRegex(tool, commands[vault])
            self.assertNotRegex('Read', commands[vault])
            self.assertEqual(commands['foreign-pre-tool-check'], 'Bash')
            self.assertEqual(len(commands), 3)
            result = subprocess.run([str(wire), '--remove'], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = json.loads(settings.read_text())['hooks']['PreToolUse']
            self.assertEqual([h['command'] for row in rows for h in row['hooks']], ['foreign-pre-tool-check'])

    def test_guard_commands_fail_open_without_swallowing_a_deny(self):
        # A missing PreToolUse script exits 2, which blocks every matched tool call.
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / 'cfg'
            scripts = Path(d) / 'install/scripts'
            shutil.copytree(ROOT / '.claude/scripts', scripts)
            env = fixture_env(d, cfg)
            wire = scripts / 'wire-guard-hooks.sh'
            subprocess.run([str(wire)], env=env, capture_output=True, check=True)
            rows = json.loads((cfg / 'settings.json').read_text())['hooks']['PreToolUse']
            commands = [h['command'] for row in rows for h in row['hooks']]
            self.assertEqual(len(commands), 2)
            event = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                                'tool_input': {'command': 'git add -A'}, 'cwd': d})
            bash_cmd = next(c for c in commands if 'bash-guard.py' in c)
            live = subprocess.run(['sh', '-c', bash_cmd], input=event, text=True,
                                  capture_output=True, env=env)
            self.assertEqual(live.returncode, 0, live.stderr)
            self.assertEqual(json.loads(live.stdout)['hookSpecificOutput']['permissionDecision'], 'deny')
            (scripts / 'bash-guard.py').unlink()
            (scripts / 'vault-lock-guard.py').unlink()
            for command in commands:
                gone = subprocess.run(['sh', '-c', command], input=event, text=True,
                                      capture_output=True, env=env)
                self.assertEqual(gone.returncode, 0, gone.stderr)
                self.assertEqual(gone.stdout, '')

    def test_guard_rewire_replaces_commands_wired_without_fail_open(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / 'cfg'; cfg.mkdir()
            scripts = ROOT / '.claude/scripts'
            legacy = ['python3 "%s"' % (scripts / 'vault-lock-guard.py'),
                      'python3 "%s"' % (scripts / 'bash-guard.py')]
            (cfg / 'settings.json').write_text(json.dumps({'hooks': {'PreToolUse': [
                {'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': c} for c in legacy]}]}}))
            env = fixture_env(d, cfg)
            wire = scripts / 'wire-guard-hooks.sh'
            result = subprocess.run([str(wire)], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = json.loads((cfg / 'settings.json').read_text())['hooks']['PreToolUse']
            commands = [h['command'] for row in rows for h in row['hooks']]
            self.assertEqual(sorted(commands), sorted(c + ' || true' for c in legacy))
            (cfg / 'settings.json').write_text(json.dumps({'hooks': {'PreToolUse': [
                {'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': c} for c in legacy]}]}}))
            result = subprocess.run([str(wire), '--remove'], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads((cfg / 'settings.json').read_text())['hooks']['PreToolUse'], [])

    def test_guard_wiring_warns_when_vault_path_is_unusable(self):
        with tempfile.TemporaryDirectory() as d:
            wire = ROOT / '.claude/scripts/wire-guard-hooks.sh'
            vault = Path(d) / 'vault'; vault.mkdir()
            cases = [({}, None, True), ({'VAULT_PATH': str(Path(d) / 'missing')}, None, True),
                     ({'VAULT_PATH': 'relative/vault'}, None, True),
                     ({'VAULT_PATH': str(vault)}, None, False),
                     ({}, {'VAULT_PATH': str(vault)}, False)]
            for n, (extra, settings_env, warns) in enumerate(cases):
                cfg = Path(d) / ('cfg%d' % n); cfg.mkdir()
                if settings_env:
                    (cfg / 'settings.json').write_text(json.dumps({'env': settings_env}))
                env = fixture_env(d, cfg)
                env.pop('VAULT_PATH', None)
                env.update(extra)
                result = subprocess.run([str(wire)], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual('vault part of the guard stays inactive' in result.stdout, warns,
                                 (extra, settings_env, result.stdout))
                removed = subprocess.run([str(wire), '--remove'], env=env, capture_output=True, text=True)
                self.assertNotIn('Warning', removed.stdout)


if __name__ == '__main__':unittest.main()
