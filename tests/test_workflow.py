#!/usr/bin/env python3
"""Tests for the step of .github/workflows/build.yml that commits the build's results and pushes them.

The step's script is taken from the workflow file and run with bash -e (what GitHub runs it with) in a shallow
clone of a local repository, the way actions/checkout leaves one. "origin" is a bare repository in a temporary
directory: no network, nothing leaves the machine.

usage: python3 -I tests/test_workflow.py [path/to/build.yml]"""
import os, subprocess, sys, tempfile, textwrap

YML = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '..', '.github', 'workflows', 'build.yml'))
STEP = 'Save the app list, changelog and per-repository parts'
FAILS = []


def t(cond, msg):
    print(('ok   ' if cond else 'FAIL ') + msg)
    if not cond:
        FAILS.append(msg)


def step_script(name):
    """The `run: |` block of the step with this name."""
    lines = open(YML).read().split('\n')
    at = next(i for i, l in enumerate(lines) if l.strip() == f'- name: {name}')
    run = next(i for i in range(at + 1, len(lines)) if lines[i].strip() == 'run: |')
    indent = len(lines[run]) - len(lines[run].lstrip())
    body = []
    for l in lines[run + 1:]:
        if l.strip() and len(l) - len(l.lstrip()) <= indent:
            break
        body.append(l)
    return textwrap.dedent('\n'.join(body))


def sh(cwd, *cmd, env=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env, timeout=120)


class Repo:
    """A bare origin with one commit on main, the runner's shallow clone of it, and a second clone for "someone else"."""

    def __init__(self, d):
        self.env = dict(os.environ, HOME=d, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0',
                        GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@localhost', GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@localhost')
        self.origin, self.runner, self.other = (os.path.join(d, n) for n in ('origin.git', 'runner', 'other'))
        self.ok = True
        self.git(d, 'init', '-q', '--bare', '-b', 'main', self.origin)
        self.git(d, 'clone', '-q', self.origin, self.other)
        os.makedirs(os.path.join(self.other, 'state'))
        self.write(self.other, 'state/catalog.json', '{"apps": 1}\n')
        self.write(self.other, 'README.md', 'one\n')
        self.git(self.other, 'add', '.')
        self.git(self.other, 'commit', '-q', '-m', 'first')
        self.git(self.other, 'push', '-q', 'origin', 'HEAD:main')
        self.git(d, 'clone', '-q', '--depth', '1', 'file://' + self.origin, self.runner)
        for n in ('changes', 'metrics', 'history', 'stats'):  # there on every run: build.py and stats.py make them
            os.makedirs(os.path.join(self.runner, n), exist_ok=True)

    def git(self, cwd, *args):
        r = sh(cwd, 'git', *args, env=self.env)
        if r.returncode:
            self.ok = False
            print(f'     setup: git {" ".join(args)} failed: {r.stderr.strip()[-200:]}')
        return r.stdout.strip()

    @staticmethod
    def write(repo, path, text):
        os.makedirs(os.path.dirname(os.path.join(repo, path)), exist_ok=True)
        open(os.path.join(repo, path), 'w').write(text)

    def someone_pushes(self, path, text):
        self.write(self.other, path, text)
        self.git(self.other, 'add', '.')
        self.git(self.other, 'commit', '-q', '-m', 'a push during the build')
        self.git(self.other, 'push', '-q', 'origin', 'HEAD:main')

    def run_step(self):
        return sh(self.runner, 'bash', '-e', '-c', SCRIPT, env=self.env)

    def main_log(self):
        return self.git(self.origin, 'log', '--format=%s', 'main').split('\n')

    def at_main(self, path):
        r = sh(self.origin, 'git', 'show', f'main:{path}', env=self.env)
        return r.stdout if r.returncode == 0 else None


SCRIPT = step_script(STEP)
t('git push' in SCRIPT and 'git add state changes' in SCRIPT, f'control: the step script was found in the workflow ({len(SCRIPT.splitlines())} lines)')

with tempfile.TemporaryDirectory() as d:
    R = Repo(d)
    R.write(R.runner, 'state/catalog.json', '{"apps": 2}\n')
    R.write(R.runner, 'changes/2026.jsonl', '{"event": "added"}\n')
    r = R.run_step()
    t(R.ok and r.returncode == 0 and R.at_main('state/catalog.json') == '{"apps": 2}\n' and R.at_main('changes/2026.jsonl') is not None,
      'control: with a quiet main the state is committed and pushed' + ('' if r.returncode == 0 else ': ' + r.stderr.strip()[-200:]))

with tempfile.TemporaryDirectory() as d:
    R = Repo(d)
    R.someone_pushes('README.md', 'two\n')
    R.write(R.runner, 'state/catalog.json', '{"apps": 2}\n')
    r = R.run_step()
    log = R.main_log()
    t(R.ok and r.returncode == 0, f'a push to main during the build does not fail the step (exit {r.returncode})' + ('' if r.returncode == 0 else ': ' + r.stderr.strip()[-200:]))
    t(R.at_main('state/catalog.json') == '{"apps": 2}\n' and R.at_main('README.md') == 'two\n' and len(log) == 3 and log[0].startswith('Index state'),
      f'main then has both: the other push and the state commit on top of it (log: {log})')

with tempfile.TemporaryDirectory() as d:
    R = Repo(d)
    R.someone_pushes('README.md', 'two\n')
    r = R.run_step()
    t(R.ok and r.returncode == 0 and len(R.main_log()) == 2, f'nothing to commit and main has moved: the step still ends well, main is left as it is (exit {r.returncode})')

with tempfile.TemporaryDirectory() as d:
    R = Repo(d)
    R.someone_pushes('state/catalog.json', '{"apps": "edited by hand"}\n')
    R.write(R.runner, 'state/catalog.json', '{"apps": 2}\n')
    r = R.run_step()
    t(R.ok and r.returncode != 0 and R.at_main('state/catalog.json') == '{"apps": "edited by hand"}\n' and len(R.main_log()) == 2,
      f'a push that changed the same state file stops the step; main keeps the other push (exit {r.returncode})')

print(f'{len(FAILS)} failed' if FAILS else 'all passed')
sys.exit(1 if FAILS else 0)
