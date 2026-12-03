"""用合成数据核验盲测流程；不作为独立盲测结果。"""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'demo'))
spec = importlib.util.spec_from_file_location('verify_parse_blind', ROOT / 'demo/verify_parse_blind.py')
blind = importlib.util.module_from_spec(spec)
spec.loader.exec_module(blind)


def put(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def test_blind_freeze_and_failed_sample_counted(tmp_path, monkeypatch):
    samples = tmp_path / 'samples.json'; predictions = tmp_path / 'predictions.json'
    labels = tmp_path / 'labels.json'; report = tmp_path / 'report.json'
    put(samples, [dict(id='1', name='one.txt', text='synthetic', instruction='extract', columns=['n']),
                  dict(id='2', name='two.txt', text='synthetic', instruction='extract', columns=['n'])])
    put(labels, [dict(id='1', format='text', columns=['n'], rows=[['001']]),
                 dict(id='2', format='text', columns=['n'], rows=[[2]])])
    def post(path, body):
        if body['file_name'] == 'two.txt': raise TimeoutError()
        return {'detect': {'format': 'text'}} if path.endswith('detect') else {'preview': {'columns': ['n'], 'rows': [[1]]}}
    monkeypatch.setattr(blind.verify_parse, 'post', post)
    blind.predict(samples, predictions)
    frozen = hashlib.sha256(predictions.read_bytes()).hexdigest()
    assert blind.grade(samples, predictions, labels, frozen, report) == 1
    result = json.loads(report.read_text())
    assert (result['cell_hit'], result['cell_total']) == (0, 2)
    assert result['cases'][1]['request_ok'] is False
    assert not blind.exact(True, 1)
    with pytest.raises(FileExistsError): blind.predict(samples, predictions)
    predictions.write_text('{}')
    with pytest.raises(ValueError, match='哈希'): blind.grade(samples, predictions, labels, frozen, tmp_path / 'out.json')
