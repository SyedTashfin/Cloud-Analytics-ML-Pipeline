#!/usr/bin/env python3
"""Local native MCP consumer; export only verified deterministic reports."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys

from investigation_pack import ROOT, export_pack, read_pack_file, execute_registered
from clickstream.investigation.handoff import (
    HandoffError, MAX_INTENT_BYTES, MAX_REPORT_BYTES,
    create_handoff, verify_handoff, _checked_pack, OPTIONAL_FIELDS,
)
from clickstream.investigation.registry import canonical_bytes, definition_contract, load_registry


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise HandoffError('invalid_arguments')


def read_regular(path, limit):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise HandoffError('invalid_file')
            data = stream.read(limit + 1)
            if len(data) > limit:
                raise HandoffError('file_too_large')
            return data
    except OSError:
        raise HandoffError('invalid_file') from None


async def fetch_pack(registry_path, investigation):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / 'scripts/serve_investigation_mcp.py'),
                                    '--registry', str(registry_path.resolve())], cwd=str(ROOT))
    with open(os.devnull, 'w') as errlog:
        async with stdio_client(params, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                if sorted(t.name for t in tools) != ['compare_conversion', 'list_investigations']:
                    raise HandoffError('unexpected_tools')
                listed = await session.call_tool('list_investigations', {})
                if listed.isError or not isinstance(listed.structuredContent, dict):
                    raise HandoffError('listing_refused')
                if investigation not in [x.get('id') for x in listed.structuredContent['investigations']]:
                    raise HandoffError('unknown_investigation')
                result = await session.call_tool('compare_conversion', {'investigation_id': investigation})
                if result.isError or not isinstance(result.structuredContent, dict):
                    raise HandoffError('pack_refused')
                return result.structuredContent


def local_model(pack, view):
    # Only IDs/field choices, no values, titles, user data or external endpoint.
    candidates = [{k: x[k] for k in ('evidence_id', 'field')} for x in pack['result']['claims'] if x['field'] in OPTIONAL_FIELDS]
    prompt = canonical_bytes({'intent_version': 1, 'pack_sha256': pack['pack_sha256'], 'view': view, 'optional_claims': candidates})
    try:
        with subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '_local-plan'],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as job:
            try:
                output, _ = job.communicate(input=prompt, timeout=15)
            except BaseException:
                job.kill()
                job.wait()
                raise
            if job.returncode:
                return None, 'model_failed'
            return output, None
    except subprocess.TimeoutExpired:
        return None, 'model_timeout'
    except Exception:
        return None, 'model_failed'


def local_plan_worker():
    # Fixed local endpoint and model, no proxies, redirects, provider keys or shell.
    import http.client
    raw = sys.stdin.buffer.read(MAX_INTENT_BYTES + 1)
    if len(raw) > MAX_INTENT_BYTES:
        return 2
    request = {'model': 'qwen2.5:3b-instruct', 'stream': False, 'format': 'json',
               'options': {'temperature': 0, 'num_predict': 256}, 'messages': [
                   {'role': 'system', 'content': 'Return this JSON exactly or omit some optional_claims. No other fields or text.'},
                   {'role': 'user', 'content': raw.decode('utf-8')} ]}
    conn = http.client.HTTPConnection('127.0.0.1', 11434, timeout=12)
    try:
        conn.request('POST', '/api/chat', body=json.dumps(request), headers={'Content-Type':'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            return 2
        payload = response.read(32769)
        if len(payload) > 32768:
            return 2
        content = json.loads(payload)['message']['content'].encode('utf-8')
        if len(content) > MAX_INTENT_BYTES:
            return 2
        sys.stdout.buffer.write(content)
        return 0
    except Exception:
        return 2
    finally:
        conn.close()


def require_plain_path(path):
    if '..' in path.parts or any(part.is_symlink() for part in (path.absolute(), *path.absolute().parents)):
        raise HandoffError('invalid_output')


def publish(directory, pack, report, receipt):
    """Publish complete private directory atomically, never replacing a target."""
    import ctypes
    import tempfile
    import shutil
    require_plain_path(directory)
    if not directory.name or directory.name in ('.', '..'):
        raise HandoffError('invalid_output')
    parent = directory.parent.resolve(strict=True)
    stage = Path(tempfile.mkdtemp(prefix='.handoff-stage-', dir=parent))
    parent_fd = None
    try:
        os.chmod(stage, 0o700)
        export_pack(stage / 'pack.json', canonical_bytes(pack) + b'\n')
        export_pack(stage / 'report.md', report)
        export_pack(stage / 'receipt.json', canonical_bytes(receipt) + b'\n')
        parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform.startswith('linux'):
            rename = libc.renameat2
            flags = 1  # RENAME_NOREPLACE
        elif sys.platform == 'darwin':
            rename = libc.renameatx_np
            flags = 4  # RENAME_EXCL
        else:
            raise HandoffError('atomic_publish_unsupported')
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(parent_fd, os.fsencode(stage.name), parent_fd, os.fsencode(directory.name), flags) != 0:
            raise HandoffError('atomic_publish_refused')
        os.fsync(parent_fd)
    except BaseException:
        if not stage.exists():
            raise HandoffError('publication_uncertain') from None
        raise
    finally:
        if parent_fd is not None:
            os.close(parent_fd)
        if stage.exists():
            shutil.rmtree(stage)


def main(argv=None):
    parser = Parser(allow_abbrev=False)
    sub = parser.add_subparsers(dest='command', required=True)
    for cmd in ('run', 'verify'):
        p = sub.add_parser(cmd, allow_abbrev=False)
        p.add_argument('--registry', required=True, type=Path)
        p.add_argument('--investigation', required=True)
        p.add_argument('--expected-sha256')
        p.add_argument('--check-source', action='store_true')
        if cmd == 'run':
            p.add_argument('--output', required=True, type=Path)
            p.add_argument('--view', choices=('executive','analyst'), default='executive')
            methods = p.add_mutually_exclusive_group()
            methods.add_argument('--intent-file', type=Path)
            methods.add_argument('--local-model', action='store_true')
        else:
            p.add_argument('--directory', required=True, type=Path)
    try:
        logging.disable(logging.CRITICAL)
        args = parser.parse_args(argv)
        registry = load_registry(args.registry)
        definition = definition_contract(registry[args.investigation])
        if args.command == 'run':
            require_plain_path(args.output)
            if os.path.lexists(args.output):
                raise HandoffError('output_exists')
            intent = read_regular(args.intent_file, MAX_INTENT_BYTES) if args.intent_file else None
            pack = asyncio.run(asyncio.wait_for(fetch_pack(args.registry, args.investigation), timeout=100))
            pack = _checked_pack(pack, definition, args.expected_sha256)
            if args.check_source and execute_registered(registry, args.investigation)['pack_sha256'] != pack['pack_sha256']:
                raise HandoffError('source_refused')
            called = bool(args.local_model and pack['result']['status'] == 'verified')
            if called and definition['source'] != 'synthetic':
                raise HandoffError('model_synthetic_only')
            fallback = None
            if called:
                intent, fallback = local_model(pack, args.view)
            report, receipt = create_handoff(pack, expected_definition=definition, view=args.view, intent=intent,
                                             expected_sha256=args.expected_sha256, model_called=called, fallback_reason=fallback)
            verify_handoff(pack, report, receipt, expected_definition=definition, expected_sha256=args.expected_sha256)
            publish(args.output, pack, report, receipt)
        else:
            require_plain_path(args.directory)
            if set(x.name for x in args.directory.iterdir()) != {'pack.json','report.md','receipt.json'}:
                raise HandoffError('invalid_output')
            pack = read_pack_file(args.directory / 'pack.json')
            receipt = read_pack_file(args.directory / 'receipt.json')
            report = read_regular(args.directory / 'report.md', MAX_REPORT_BYTES)
            verify_handoff(pack, report, receipt, expected_definition=definition, expected_sha256=args.expected_sha256)
            if args.check_source and execute_registered(registry, args.investigation)['pack_sha256'] != pack['pack_sha256']:
                raise HandoffError('source_refused')
        print(json.dumps({'status': 'complete', 'source_rechecked': args.check_source}))
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        code = 'publication_uncertain' if isinstance(exc, HandoffError) and str(exc) == 'publication_uncertain' else 'handoff_refused'
        print(json.dumps({'error': code}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    if sys.argv[1:] == ['_local-plan']:
        raise SystemExit(local_plan_worker())
    def cancel(_signum, _frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, cancel)
    raise SystemExit(main())
