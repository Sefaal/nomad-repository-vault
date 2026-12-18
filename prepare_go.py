"""Build a reviewed Go module in Docker on a separate development machine."""
import argparse
import hashlib
import subprocess
import tempfile
from pathlib import Path

RECIPE = """FROM golang:1.25-bookworm
RUN useradd -m builder
ENV HOME=/home/builder GOPATH=/home/builder/go GOTOOLCHAIN=local GOWORK=off
WORKDIR /home/builder/project
COPY --chown=builder:builder . .
RUN chown builder:builder .
USER builder
RUN go mod download all && go mod verify
ENV GOPROXY=off
CMD ["sh","-ec","go mod verify && go build -mod=readonly ./..."]
"""


def run(root, offline):
    archive=root/'go-tools.tar'
    checksum=root/'go-tools.sha256'
    if not offline:
        if archive.exists():
            raise FileExistsError('Use --offline or a fresh extraction')
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            iid=Path(tmp)/'id'
            subprocess.run(['docker','build','--iidfile',str(iid),'-f','-',str(root/'source')],
                           input=RECIPE.encode(),check=True)
            image=iid.read_text().strip()
            subprocess.run(['docker','save','-o',str(archive),image],check=True)
            with archive.open('rb') as src:
                checksum.write_text(hashlib.file_digest(src,'sha256').hexdigest()+'  go-tools.tar\n')
            (root/'go-image.txt').write_text(image)
    else:
        with archive.open('rb') as src:
            if hashlib.file_digest(src,'sha256').hexdigest()!=checksum.read_text().split()[0]:
                raise ValueError('Toolchain archive checksum mismatch')
        image=(root/'go-image.txt').read_text().strip()
        subprocess.run(['docker','load','-i',str(archive)],check=True)
    import re
    if not re.fullmatch('sha256:[0-9a-f]{64}',image):
        raise ValueError('Invalid image identifier')
    subprocess.run(['docker','run','--pull=never','--rm','--network=none','--cap-drop=ALL',
                    '--security-opt=no-new-privileges',image],check=True)
    print('Offline Go build passed for Linux on this architecture.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trust-source',action='store_true',required=True)
    parser.add_argument('--offline',action='store_true')
    run(Path(__file__).resolve().parent,parser.parse_args().offline)
