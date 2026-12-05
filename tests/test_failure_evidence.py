import json
from zipfile import ZipFile
import pytest
from scripts.failure_evidence import collect, enrich, read_evidence

RECORD = dict(repository='iOS-framework', run_id='46212809840', environment='iphone16pro', artifact_id='15291766098', passed=1, failed=3, skipped=1, total=5, report_files=1)
XML = '''<testsuite><testcase/><testcase><failure type="org.openqa.selenium.SessionNotCreatedException" message="simulator failed to finish booting">PRIVATE_TOKEN</failure></testcase><testcase><error type="SessionNotCreatedException" message="Unable to launch WebDriverAgent"/></testcase><testcase><failure type="SessionNotCreatedException"/></testcase><testcase><skipped/></testcase></testsuite>'''


def archive(path, xml=XML):
    with ZipFile(path, 'w') as z:
        z.writestr('target/TEST-TestSuite.xml', xml)
        z.writestr('target/junitreports/TEST-duplicate.xml', xml)


def metadata(args):
    return [{'artifacts': [{'id': 15291766098, 'name': 'ios-device-evidence-iphone16pro', 'expired': False, 'size_in_bytes': 1000}]}]


def test_canonical_and_sanitized(tmp_path):
    p = tmp_path / 'a.zip'; archive(p)
    counts, cats, files = read_evidence(p)
    assert counts == {'passed':1, 'failed':3, 'skipped':1}
    assert cats == {'session_creation':1, 'simulator_boot':1, 'webdriveragent_startup':1}
    assert files == 1
    report = collect([RECORD], metadata, lambda repo, aid, dest: archive(dest))
    assert not report['errors'] and len(report['evidence']) == 1
    assert 'PRIVATE_TOKEN' not in json.dumps(report)


def test_mismatch_rejected():
    report = collect([RECORD], metadata, lambda repo, aid, dest: archive(dest, '<testsuite><testcase/></testsuite>'))
    assert report['errors'] and not report['evidence']


def test_expired_rejected():
    def expired(args):
        pages = metadata(args); pages[0]['artifacts'][0]['expired'] = True; return pages
    report = collect([RECORD], expired, lambda *args: pytest.fail('must not download'))
    assert report['errors'] and not report['evidence']


def test_invalid_model_reference_rejected():
    report = collect([RECORD], metadata, lambda repo, aid, dest: archive(dest))
    enrich(report, 'local', lambda *args: {'suggestions':[{'evidence_id':'99','next_check':'check'}]})
    assert report['model_status'] == 'unavailable_or_invalid'
    assert report['evidence'] and 'model_suggestions' not in report


def test_valid_model_reference():
    report = collect([RECORD], metadata, lambda repo, aid, dest: archive(dest))
    enrich(report, 'local', lambda *args: {'suggestions':[{'evidence_id':'0','next_check':'Review simulator readiness'}]})
    assert report['model_status'] == 'accepted_unverified_advice'
    assert report['model_suggestions'][0]['artifact_id'] == RECORD['artifact_id']


def test_conflicting_records():
    with pytest.raises(ValueError):
        collect([RECORD, {**RECORD, 'artifact_id': '1'}])


def test_xml_entity_rejected(tmp_path):
    p = tmp_path / 'a.zip'; archive(p, '<!DOCTYPE x [<!ENTITY a "sensitive">]><testsuite><testcase>&a;</testcase></testsuite>')
    with pytest.raises(Exception):
        read_evidence(p)
