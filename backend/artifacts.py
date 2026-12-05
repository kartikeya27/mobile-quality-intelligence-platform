"""Read canonical JUnit XML from a downloaded GitHub artifact, without extracting ZIPs."""
from pathlib import PurePosixPath
from zipfile import ZipFile
from defusedxml.ElementTree import fromstring
from .models import Execution

MAX_XML = 2_000_000
MAX_REPORTS = 500

def parse_artifact(path, repository, run_id, environment, artifact_id):
    with ZipFile(path) as archive:
        entries = [x for x in archive.infolist() if not x.is_dir() and
                   PurePosixPath(x.filename).name.startswith('TEST-') and x.filename.endswith('.xml')]
        if len(entries) > MAX_REPORTS:
            raise ValueError('Too many reports')
        if len({x.filename for x in entries}) != len(entries):
            raise ValueError('Duplicate ZIP entry')
        aggregate = {PurePosixPath(x.filename).parent for x in entries if PurePosixPath(x.filename).name == 'TEST-TestSuite.xml'}
        entries = [x for x in entries if not any(PurePosixPath(x.filename).is_relative_to(p / 'junitreports') for p in aggregate)]
        if not entries or sum(x.file_size for x in entries) > MAX_XML * 5:
            raise ValueError('Missing or oversized XML inventory')
        counts = dict(passed=0, failed=0, skipped=0)
        for entry in entries:
            if entry.file_size > MAX_XML:
                raise ValueError('XML report too large')
            with archive.open(entry) as f:
                payload = f.read(MAX_XML + 1)
            if len(payload) > MAX_XML:
                raise ValueError('XML report too large')
            root = fromstring(payload)
            for case in root.iter('testcase'):
                if case.find('failure') is not None or case.find('error') is not None:
                    counts['failed'] += 1
                elif case.find('skipped') is not None:
                    counts['skipped'] += 1
                else:
                    counts['passed'] += 1
        return Execution(repository=repository, run_id=str(run_id), environment=environment,
                         artifact_id=str(artifact_id), total=sum(counts.values()), report_files=len(entries), **counts)
