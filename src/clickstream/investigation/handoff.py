"""Consumer-owned report boundary: no generated text is published."""
from __future__ import annotations

import hashlib
import json
import re

from .packs import verify_pack
from .registry import canonical_bytes, canonical_sha256, definition_contract

MAX_INTENT_BYTES = 4096
MAX_PACK_BYTES = 65536
MAX_REPORT_BYTES = 16384
VIEWS = ('executive', 'analyst')
OPTIONAL_FIELDS = ('cohorts.0.delta_pp', 'cohorts.1.delta_pp')
REASONS = ('invalid_intent', 'model_timeout', 'model_failed')
RENDERER = 'metric-evidence-handoff-v1'
_SHA = re.compile(r'[0-9a-f]{64}', re.ASCII)
_EVIDENCE = re.compile(r'comparison:[0-9a-f]{24}', re.ASCII)


class HandoffError(ValueError):
    """Fixed code, never includes untrusted content."""


def _must(ok: bool, code: str = 'invalid_intent') -> None:
    if not ok:
        raise HandoffError(code)


def _pairs(pairs):
    out = {}
    for key, value in pairs:
        _must(key not in out)
        out[key] = value
    return out


def _reject(_value):
    raise HandoffError('invalid_intent')


def _keys(obj, keys):
    return type(obj) is dict and set(obj) == set(keys)


def _sha(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _selectors(value):
    _must(type(value) is list and len(value) <= 6)
    seen = set()
    for entry in value:
        _must(_keys(entry, ('evidence_id', 'field')))
        _must(type(entry['evidence_id']) is str and _EVIDENCE.fullmatch(entry['evidence_id']) is not None)
        _must(type(entry['field']) is str and entry['field'] in OPTIONAL_FIELDS)
        pair = (entry['evidence_id'], entry['field'])
        _must(pair not in seen)
        seen.add(pair)
    return value


def parse_intent(encoded: bytes) -> dict:
    """Bounded bytes-only JSON; nested or arbitrary values cannot pass."""
    try:
        _must(type(encoded) is bytes and 0 < len(encoded) <= MAX_INTENT_BYTES)
        obj = json.loads(encoded.decode('utf-8'), object_pairs_hook=_pairs, parse_constant=_reject)
        _must(_keys(obj, ('intent_version', 'pack_sha256', 'view', 'optional_claims')))
        _must(type(obj['intent_version']) is int and obj['intent_version'] == 1)
        _must(_sha(obj['pack_sha256']) and type(obj['view']) is str and obj['view'] in VIEWS)
        _selectors(obj['optional_claims'])
        return obj
    except HandoffError:
        raise
    except (ValueError, UnicodeError, RecursionError, TypeError, OverflowError):
        raise HandoffError('invalid_intent') from None


def _checked_pack(pack, expected_definition, expected_sha256):
    try:
        encoded = canonical_bytes(pack)
        _must(len(encoded) <= MAX_PACK_BYTES, 'pack_refused')
        # Round-trip creates an isolated snapshot; no caller-owned mutable dict is retained.
        frozen = json.loads(encoded)
        verify_pack(frozen, expected_pack_sha256=expected_sha256)
        _must(frozen['definition'] == definition_contract(expected_definition), 'pack_refused')
        return frozen
    except Exception:
        raise HandoffError('pack_refused') from None


def _resolve(pack, selectors):
    catalog = {(x['evidence_id'], x['field']): x['value'] for x in pack['result']['claims']}
    for item in _selectors(selectors):
        _must((item['evidence_id'], item['field']) in catalog)
    return catalog


def _rate(x):
    return f"{x['numerator']}/{x['denominator']} ({100 * x['rate']:.2f}%)"


def _pp(value):
    return f"{0.0 if round(value, 2) == 0 else value:+.2f}"


def _render(pack, view, selectors, status, reason):
    result = pack['result']
    quality, comparison = result['evidence']
    lines = ['# Session conversion handoff', '', f"Before (UTC, inclusive): {' to '.join(result['periods']['before'])}",
             f"After (UTC, inclusive): {' to '.join(result['periods']['after'])}", '',
             'Offline arithmetic and integrity checked; source authenticity and authorization are not established.', '']
    if status == 'abstained':
        lines += ['## Findings withheld', '', f"Reason: `{result['reason']}`.",
                  'Recheck source integrity and complete sessions.' if result['reason'] == 'invalid_data' else 'Obtain sufficient eligible sessions.',
                  'No conversion counts or rates are published.']
        if result['reason'] == 'invalid_data':
            lines += ['Quality codes: ' + ', '.join(sorted(quality['issues']))]
    else:
        if status == 'fallback':
            lines += [f'Deterministic fallback: `{reason}`.', '']
        lines += ['## Verified conversion', '', f"- Before: {_rate(comparison['before'])}",
                  f"- After: {_rate(comparison['after'])}", f"- Change: {_pp(comparison['delta_pp'])} percentage points",
                  f"- Within-daypart component: {_pp(comparison['within_pp'])} pp",
                  f"- Daypart-mix component: {_pp(comparison['mix_pp'])} pp", '',
                  'A converted session has at least one purchase event. This is arithmetic decomposition, not a causal explanation.']
        if view == 'analyst':
            lines += ['', '## Daypart breakdown', '', '| UTC cohort | Before | After |', '| --- | ---: | ---: |']
            for cohort in comparison['cohorts']:
                label = 'AM' if cohort['cohort'] == 'am' else 'PM'
                lines.append(f"| {label} | {_rate(cohort['before'])} | {_rate(cohort['after'])} |")
        if selectors:
            catalog = _resolve(pack, selectors)
            lines += ['', '## Selected detail', '']
            for item in selectors:
                label = 'AM' if item['field'] == OPTIONAL_FIELDS[0] else 'PM'
                value = catalog[(item['evidence_id'], item['field'])]
                lines.append(f"- {label} change: {_pp(value)} pp (`{item['evidence_id']}`)")
    lines += ['', '## Verification', '', f"Pack: `{pack['pack_sha256']}`",
              f"Quality: `{quality['evidence_id']}`", f"Comparison: `{comparison['evidence_id']}`", '',
              'Private aggregate evidence. Review permissions before sharing.', '']
    encoded = '\n'.join(lines).encode()
    _must(len(encoded) <= MAX_REPORT_BYTES, 'report_refused')
    return encoded


def _receipt(pack, report, view, claims, status, reason, model_calls):
    out = {'receipt_version': 1, 'pack_sha256': pack['pack_sha256'],
           'calculation_version': pack['calculation']['version'], 'verification_grade': 'offline',
           'view': view, 'renderer': RENDERER, 'accepted_claims': claims,
           'report_sha256': hashlib.sha256(report).hexdigest(), 'status': status,
           'reason': reason, 'model_calls': model_calls}
    out['receipt_sha256'] = canonical_sha256(out)
    return out


def create_handoff(pack, *, expected_definition, view='executive', intent=None,
                   expected_sha256=None, model_called=False, fallback_reason=None):
    frozen = _checked_pack(pack, expected_definition, expected_sha256)
    _must(type(view) is str and view in VIEWS, 'invalid_view')
    _must(type(model_called) is bool, 'invalid_call_state')
    _must(fallback_reason is None or fallback_reason in REASONS, 'invalid_call_state')
    _must(fallback_reason not in ('model_timeout', 'model_failed') or model_called, 'invalid_call_state')
    _must(fallback_reason is None or intent is None, 'invalid_call_state')
    claims = []
    status, reason = 'verified', None
    if frozen['result']['status'] == 'abstained':
        _must(not model_called, 'invalid_call_state')
        status, reason = 'abstained', frozen['result']['reason']
    elif fallback_reason is not None:
        status, reason = 'fallback', fallback_reason
    elif intent is not None:
        try:
            parsed = parse_intent(intent)
            _must(parsed['pack_sha256'] == frozen['pack_sha256'] and parsed['view'] == view)
            _resolve(frozen, parsed['optional_claims'])
            claims = parsed['optional_claims']
        except HandoffError:
            status, reason = 'fallback', 'invalid_intent'
    elif model_called:
        status, reason = 'fallback', 'model_failed'
    report = _render(frozen, view, claims, status, reason)
    return report, _receipt(frozen, report, view, claims, status, reason, int(model_called))


def verify_handoff(pack, report_bytes, receipt, *, expected_definition, expected_sha256=None):
    """Recompose from the checked pack and whitelisted selectors, not just receipt hashes."""
    frozen = _checked_pack(pack, expected_definition, expected_sha256)
    try:
        _must(type(report_bytes) is bytes and len(report_bytes) <= MAX_REPORT_BYTES, 'receipt_refused')
        _must(type(receipt) is dict, 'receipt_refused')
        view, claims, status, reason, calls = (receipt[k] for k in ('view', 'accepted_claims', 'status', 'reason', 'model_calls'))
        _must(type(view) is str and view in VIEWS and type(calls) is int and calls in (0, 1))
        _resolve(frozen, claims)
        if frozen['result']['status'] == 'abstained':
            _must(status == 'abstained' and reason == frozen['result']['reason'] and not claims and calls == 0)
        elif status == 'fallback':
            _must(reason in REASONS and not claims and (reason == 'invalid_intent' or calls == 1))
        else:
            _must(status == 'verified' and reason is None)
        expected_report = _render(frozen, view, claims, status, reason)
        expected_receipt = _receipt(frozen, expected_report, view, claims, status, reason, calls)
        _must(report_bytes == expected_report and canonical_bytes(receipt) == canonical_bytes(expected_receipt), 'receipt_refused')
    except Exception:
        raise HandoffError('receipt_refused') from None
