"""Build two synthetic targets in isolated private CI. No connected hardware."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    shutil.copyfile(Path(__file__).resolve().parents[1]/'prepare.py',root/'prepare.py')
    shutil.copyfile(Path(__file__).resolve().parents[1]/'prepare_selected.py',root/'prepare_selected.py')
    source=root/'source'
    (source/'src').mkdir(parents=True)
    (source/'src/main.cpp').write_text('#include <Arduino.h>\nvoid setup() {}\nvoid loop() { delay(10); }\n')
    targets=['uno','megaatmega2560']
    (source/'platformio.ini').write_text('[env]\nplatform = atmelavr@5.1.0\nframework = arduino\n'+
        ''.join(f'[env:{t}]\nboard = {t}\n' for t in targets+['invalid_unselected']))
    (root/'targets.txt').write_text('\n'.join(targets))
    (root/'inventory.json').write_text(json.dumps(dict(revision='a'*40,selected_builds=[['PlatformIO',t] for t in targets])))
    for reload in (False,True):
        before=set(root.glob('firmware-*'))
        subprocess.run([sys.executable,'-I','prepare_selected.py','--trust-source']+
                       (['--offline'] if reload else []),cwd=root,check=True)
        output,=set(root.glob('firmware-*'))-before
        report=json.loads((output/'report.json').read_text())
        assert set(report)==set(targets)
        for target,row in report.items():
            assert row['revision']=='a'*40 and row['status']=='Offline build passed'
            binary=(output/target/'firmware.hex').read_bytes()
            assert binary and hashlib.sha256(binary).hexdigest()==row['sha256']['firmware.hex']
        if not reload:
            image=(root/'image.txt').read_text().strip()
            subprocess.run(['docker','image','rm',image],check=True)
            assert subprocess.run(['docker','image','inspect',image],capture_output=True).returncode!=0
            source.rename(root/'withheld')
    print('Two PlatformIO targets passed offline build and recovery')
