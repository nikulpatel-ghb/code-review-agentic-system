"""Build the cohort source package from an explicit, secret-checked allowlist."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    files = [ROOT / name for name in (
        'README.md', 'app.py', 'review_ui.py', 'launch_app.ps1', 'pyproject.toml',
        'requirements.lock.txt', '.env.example', '.gitignore', 'architecture.svg',
        'notebooks/Code_Review_Agent_Project_Playbook.ipynb', 'notebooks/Submission_Code_Review_Agent.ipynb',
        'artifacts/submission-sample.xlsx', 'scripts/build_submission.py',
    )]
    for folder in ('src', 'tests', 'assets'):
        files.extend(p for p in (ROOT / folder).rglob('*')
                     if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc')
    secrets = [value.encode() for key, value in dotenv_values(ROOT / '.env').items()
               if value and len(value) >= 12 and any(word in key.upper() for word in ('KEY', 'TOKEN', 'SECRET', 'PASSWORD'))]
    contents = {}
    for path in sorted(set(files)):
        data = path.read_bytes()
        if any(secret in data for secret in secrets):
            raise RuntimeError(f'Secret-value scan blocked packaging: {path.relative_to(ROOT)}')
        contents[path.relative_to(ROOT).as_posix()] = data
    manifest = {'package': 'N-Code Review Agentic System', 'status_date': '2026-11-30',
                'secrets_scan': 'PASS',
                'files': [{'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                          for name, data in contents.items()]}
    target = ROOT / 'dist' / 'N_Code_Review_Cohort_Submission.zip'
    target.parent.mkdir(exist_ok=True)
    with ZipFile(target, 'w', ZIP_DEFLATED) as archive:
        for name, data in contents.items():
            archive.writestr('N_Code_Review/' + name, data)
        archive.writestr('N_Code_Review/SUBMISSION_MANIFEST.json', json.dumps(manifest, indent=2)+'\n')
    with ZipFile(target) as archive:
        assert archive.testzip() is None
        assert all('/.env' not in name or name.endswith('/.env.example') for name in archive.namelist())
    print(f'Created {target.name}: {len(contents)} files plus manifest; secret scan PASS; ZIP integrity PASS.')


if __name__ == '__main__':
    main()
