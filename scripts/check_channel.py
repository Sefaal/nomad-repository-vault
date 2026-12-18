"""Read-only public registry check for NOMAD. Does not use saved credentials."""
import argparse
import hashlib
import json
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen

REPO='sefaal/repository-vault'
REGISTRY='https://ghcr.io/'
ACCEPT=', '.join(['application/vnd.docker.distribution.manifest.v2+json',
                  'application/vnd.oci.image.manifest.v1+json',
                  'application/vnd.oci.image.index.v1+json',
                  'application/vnd.docker.distribution.manifest.list.v2+json'])


def digest(tag,token):
    request=Request(REGISTRY+'v2/'+REPO+'/manifests/'+tag,
                    headers={'Accept':ACCEPT,'Authorization':'Bearer '+token})
    try:
        with urlopen(request,timeout=15) as response:
            data=response.read(4194305)
            if len(data)>4194304 or json.loads(data).get('schemaVersion')!=2:
                raise ValueError('Unexpected registry manifest')
            result='sha256:'+hashlib.sha256(data).hexdigest()
            if response.headers.get('Docker-Content-Digest',result)!=result:
                raise ValueError('Registry checksum mismatch')
            return result
    except HTTPError as error:
        if error.code==404:
            return None
        raise


def check(version,channel,expected):
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(-preview)?',version):
        raise ValueError('Expected a fixed release version')
    if channel not in ('stable','preview') or version.endswith('-preview')!=(channel=='preview'):
        raise ValueError('Version and channel do not match')
    if not re.fullmatch('sha256:[a-f0-9]{64}',expected):
        raise ValueError('Supply the approved image digest')
    with urlopen(REGISTRY+'token?service=ghcr.io&scope=repository:'+REPO+':pull',timeout=15) as response:
        token=json.load(response)['token']
    results={tag:digest(tag,token) for tag in (version,channel)}
    for tag,value in results.items():
        print(tag,value or 'unavailable')
    return all(value==expected for value in results.values())


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('version')
    parser.add_argument('channel',choices=['preview','stable'])
    parser.add_argument('digest')
    args=parser.parse_args()
    raise SystemExit(0 if check(args.version,args.channel,args.digest) else 1)
