"""独立文本盲测：先冻结预测，再用独立标注逐格评分。"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

import verify_parse


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_new(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write('\n')


def read_items(path):
    items = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(items, list) or not items:
        raise ValueError('必须是非空 JSON 数组')
    ids = [x.get('id') for x in items]
    if any(not isinstance(x, str) or not x for x in ids) or len(set(ids)) != len(ids):
        raise ValueError('每条 id 必须是唯一非空字符串')
    return items


def predict(samples_path, out):
    if Path(out).exists():
        raise FileExistsError(f'输出文件已存在: {out}')
    samples = read_items(samples_path)
    predictions = []
    for sample in samples:
        if set(sample) != {'id', 'name', 'text', 'instruction', 'columns'} or not isinstance(sample['columns'], list):
            raise ValueError('样本只能包含 id、name、text、instruction、columns，不能包含标注')
    for s in samples:
        result = {'id': s['id'], 'ok': False}
        try:
            payload = verify_parse.payload({'name': s['name'], 'text': s['text'], 'encoding': 'utf-8'})
            detect = verify_parse.post('/internal/v1/parse/detect', {**payload, 'limit': 100})
            result['format'] = detect['detect']['format']
            generated = verify_parse.post('/internal/v1/parse/codegen', {**payload, 'instruction': s['instruction'],
                'columns': s['columns'], 'max_attempts': 3, 'limit': 100})
            preview = generated['preview']
            if not isinstance(preview['columns'], list) or not isinstance(preview['rows'], list) or any(not isinstance(row, list) for row in preview['rows']):
                raise ValueError('解析预览格式不正确')
            result.update(ok=True, columns=preview['columns'], rows=preview['rows'])
        except Exception as exc:
            result['error_type'] = type(exc).__name__
        predictions.append(result)
        print(f"{s['id']}: {'已生成' if result['ok'] else '请求失败'}", flush=True)
    write_new(out, {'at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                    'samples_sha256': digest(samples_path), 'predictions': predictions})
    print('预测 SHA256:', digest(out))
    print('请把预测文件哈希交给独立见证人留存，再由标注方提供答案。')


def exact(a, b):
    return type(a) is type(b) and a == b


def grade(samples_path, predictions_path, labels_path, expected_hash, out):
    if digest(predictions_path) != expected_hash.lower():
        raise ValueError('预测文件哈希与冻结值不符')
    samples = read_items(samples_path)
    labels = read_items(labels_path)
    p = json.loads(Path(predictions_path).read_text(encoding='utf-8'))
    if digest(samples_path) != p['samples_sha256']:
        raise ValueError('样本文件已改变')
    predictions = p['predictions']
    ids = [x['id'] for x in samples]
    if len(predictions) != len(ids) or [x['id'] for x in predictions] != ids or {x['id'] for x in labels} != set(ids):
        raise ValueError('样本、预测及标注的 id 不一致')
    by_id = {x['id']: x for x in labels}
    cases = []
    for pred in predictions:
        label = by_id[pred['id']]
        if set(label) != {'id', 'format', 'columns', 'rows'} or not isinstance(label['rows'], list) or not isinstance(label['columns'], list):
            raise ValueError('标注必须只包含 id、format、columns、rows')
        expected = label['rows']
        if any(not isinstance(row, list) or len(row) != len(label['columns']) for row in expected):
            raise ValueError('每行标注的字段数必须与列数一致')
        actual = pred.get('rows', [])
        total = sum(len(row) for row in expected)
        hit = sum(1 for i, row in enumerate(expected) for j, value in enumerate(row)
                  if i < len(actual) and isinstance(actual[i], list) and j < len(actual[i]) and exact(value, actual[i][j]))
        row_shape = len(actual) == len(expected) and all(isinstance(row, list) and len(row) == len(label['columns']) for row in actual)
        columns_ok = exact(label['columns'], pred.get('columns'))
        format_ok = exact(label['format'], pred.get('format'))
        cases.append({'id': pred['id'], 'request_ok': pred['ok'], 'format_ok': format_ok,
                      'columns_ok': columns_ok, 'rows_ok': row_shape, 'cell_hit': hit, 'cell_total': total,
                      'ok': bool(pred['ok'] and format_ok and columns_ok and row_shape and hit == total)})
    total = sum(c['cell_total'] for c in cases)
    hits = sum(c['cell_hit'] for c in cases)
    report = {'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'samples_sha256': digest(samples_path),
              'predictions_sha256': digest(predictions_path), 'labels_sha256': digest(labels_path),
              'sample_count': len(cases), 'cell_hit': hits, 'cell_total': total,
              'accuracy': hits / total if total else None, 'cases': cases,
              'note': '哈希只能检验文件一致性，样本独立性、冻结时间和人工标注质量仍须第三方见证。'}
    write_new(out, report)
    print(f'严格逐格 {hits}/{total}；整例匹配 {sum(c["ok"] for c in cases)}/{len(cases)}')
    return 0 if total and all(c['ok'] for c in cases) else 1


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='mode', required=True)
    a = sub.add_parser('predict'); a.add_argument('--samples', required=True); a.add_argument('--out', required=True)
    b = sub.add_parser('grade'); b.add_argument('--samples', required=True); b.add_argument('--predictions', required=True)
    b.add_argument('--labels', required=True); b.add_argument('--prediction-sha256', required=True); b.add_argument('--out', required=True)
    args = parser.parse_args()
    if args.mode == 'predict':
        predict(args.samples, args.out); return 0
    return grade(args.samples, args.predictions, args.labels, args.prediction_sha256, args.out)


if __name__ == '__main__':
    sys.exit(main())
