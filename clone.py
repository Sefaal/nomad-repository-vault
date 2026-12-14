"""Authenticated Git smart HTTP with upload-pack only, no receive-pack."""
import os
import signal
import subprocess
import tempfile
import threading
import zlib
from pathlib import Path
from library import tips, primary
from vault import git

SLOTS = threading.BoundedSemaphore(2)


MAX_REQUEST = 4 * 1024 * 1024


def read_request(handler):
    """Decode one Git RPC. Bound both wire size and gzip expansion."""
    headers = handler.headers
    if headers.get('Content-Type') != 'application/x-git-upload-pack-request':
        return handler.reply('Expected Git request',415)
    try:
        length = int(headers.get('Content-Length','0'))
    except ValueError:
        return handler.reply('Invalid request length',400)
    if not 0 < length <= MAX_REQUEST or headers.get('Transfer-Encoding'):
        return handler.reply('Unsupported request size',413)
    encoding = headers.get('Content-Encoding','identity').strip().lower()
    if encoding not in ('identity','gzip','x-gzip'):
        return handler.reply('Unsupported request encoding',415)
    body = handler.rfile.read(length)
    if len(body) != length:
        return handler.reply('Incomplete Git request',400)
    if encoding == 'identity':
        return body
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        body = decoder.decompress(body, MAX_REQUEST + 1)
    except zlib.error:
        return handler.reply('Invalid gzip request',400)
    if len(body) > MAX_REQUEST:
        return handler.reply('Expanded request too large',413)
    if not body or not decoder.eof or decoder.unused_data:
        return handler.reply('Invalid gzip request',400)
    return body


def serve(handler, path, advertise):
    if not SLOTS.acquire(False):
        return handler.reply('Clone service busy',503)
    try:
        body = b'' if advertise else read_request(handler)
        if body is None:
            return
        with tempfile.TemporaryDirectory() as directory:
            view = Path(directory)
            git(view,'init','--bare')
            names = tips(path)
            if not names:
                return handler.reply('Empty repository',404)
            (view/'objects/info/alternates').write_text(str(path/'objects')+'\n')
            (view/'packed-refs').write_text(''.join(f'{oid} refs/{ref}\n' for ref,oid in sorted(names.items())))
            branch = primary(names)
            if branch.startswith('heads/'):
                (view/'HEAD').write_text('ref: refs/'+branch+'\n')
            cmd = ['git','-c','core.hooksPath=/dev/null','-c','pack.threads=1','upload-pack','--stateless-rpc']
            if advertise:
                cmd.append('--advertise-refs')
            env = dict(PATH=os.environ['PATH'],GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_NOSYSTEM='1')
            with tempfile.TemporaryFile() as request:
                request.write(body)
                request.seek(0)
                with subprocess.Popen(cmd+[directory],stdin=request,stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL,env=env,start_new_session=True) as proc:
                    def terminate():
                        try:
                            os.killpg(proc.pid,signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    timer = threading.Timer(300,terminate)
                    timer.start()
                    try:
                        handler.protocol_version = 'HTTP/1.1'
                        handler.send_response(200)
                        handler.send_header('Connection','close')
                        handler.send_header('Transfer-Encoding','chunked')
                        suffix = 'advertisement' if advertise else 'result'
                        handler.send_header('Content-Type','application/x-git-upload-pack-'+suffix)
                        handler.send_header('Cache-Control','no-store')
                        handler.end_headers()
                        def send(data):
                            handler.wfile.write(f'{len(data):x}\r\n'.encode()+data+b'\r\n')
                        if advertise:
                            send(b'001e# service=git-upload-pack\n0000')
                        while block := proc.stdout.read(65536):
                            send(block)
                        if proc.wait() == 0:
                            send(b'')
                    finally:
                        timer.cancel()
                        if proc.poll() is None:
                            terminate()
    finally:
        SLOTS.release()
