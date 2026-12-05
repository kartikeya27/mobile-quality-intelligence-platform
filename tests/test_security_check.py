from scripts.security_check import scan_status, overall, http_checks, runtime_inventory, running_image
from unittest.mock import patch
from pathlib import Path
import tempfile
import pytest


def test_bandit_threshold():
    assert scan_status('bandit', 1, {'errors': [], 'results': [{'issue_severity':'MEDIUM'}]})['status'] == 'fail'
    assert scan_status('bandit', 0, {'errors': [], 'results': [{'issue_severity':'LOW'}]})['status'] == 'pass'


def test_incomplete_bandit():
    assert scan_status('bandit', 0, {'errors':['failed'], 'results':[]})['status'] == 'error'


def test_pip_advisories():
    assert scan_status('pip', 1, {'dependencies':[{'vulns':[{}]}]})['findings'] == 1
    assert scan_status('pip', 0, {'dependencies':[{'skip_reason':'unknown'}]})['status'] == 'error'


def test_npm_threshold():
    assert scan_status('npm', 0, {'metadata':{'vulnerabilities':{'high':0,'critical':0}}})['status'] == 'pass'
    assert scan_status('npm', 1, {'metadata':{'vulnerabilities':{'high':1,'critical':2}}})['findings'] == 3
    assert scan_status('npm', 1, {'error':{}})['status'] == 'error'


def test_trivy_threshold():
    report = {'SchemaVersion':2,'ArtifactType':'container_image','Results':[{'Vulnerabilities':[{'Severity':'HIGH'}]}]}
    assert scan_status('trivy', 1, report)['status'] == 'fail'
    assert scan_status('trivy', 0, {})['status'] == 'error'
    report['Results'] = [{'Target':'test'}]
    assert scan_status('trivy', 0, report)['status'] == 'pass'


def test_failed_tool_never_passes():
    assert scan_status('bandit', 2, {})['status'] == 'error'
    assert scan_status('bandit', 1, {'errors':[], 'results':[]})['status'] == 'error'
    assert overall({'a':{'status':'fail'}, 'b':{'status':'error'}}) == 'error'


def test_http_protected_routes():
    def reply(path):
        return (200 if path in ('/', '/api/health') else 401, {})
    with patch('scripts.security_check.request', side_effect=reply):
        assert http_checks()['status'] == 'pass'
    with patch('scripts.security_check.request', return_value=(200, {})):
        assert http_checks()['status'] == 'fail'


def test_inventory_validates_pins():
    with tempfile.TemporaryDirectory() as directory:
        with patch('scripts.security_check.docker_output', return_value='fastapi==0.115.0\npytest==8.0.0'):
            assert 'fastapi==0.115.0' in runtime_inventory(Path(directory)).read_text()
        with patch('scripts.security_check.docker_output', return_value='private @ https://example.com/secret'):
            with pytest.raises(ValueError):
                runtime_inventory(Path(directory))


def test_image_requires_one_container():
    with patch('scripts.security_check.docker_output', return_value='abc\ndef'):
        with pytest.raises(ValueError):
            running_image('api')
