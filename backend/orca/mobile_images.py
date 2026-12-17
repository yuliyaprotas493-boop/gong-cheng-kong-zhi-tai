"""Private request-scoped mobile image attachments with bounded retention."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import stat
import time
from pathlib import Path

import acp_images

class MobileImageError(ValueError): pass

SCOPE_MARKER = ".scope.json"
IMAGE_ID = re.compile(r"[0-9a-f]{32}\Z")
SCOPE_ID = re.compile(r"[0-9a-f]{64}\Z")


def _finite_expiry(value):
    if type(value) not in (int, float): return False
    try: return math.isfinite(value)
    except OverflowError: return False


def authorization_scope(auth):
    if not isinstance(auth, dict): raise MobileImageError('invalid image authorization')
    raw = json.dumps(auth, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()


def _base(data_dir, *, create=True):
    base = Path(data_dir) / 'mobile-images'
    if create:
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
    if base.is_symlink() or not base.is_dir(): raise MobileImageError('unsafe image storage')
    os.chmod(base, 0o700)
    return base


@contextlib.contextmanager
def _locked(base):
    fd = os.open(base / '.lock', os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'a+') as lockfile:
        fcntl.flock(lockfile, fcntl.LOCK_EX)
        yield


def _scope(base, request_id, *, create):
    if not isinstance(request_id, str) or len(request_id) > 128 or not request_id or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in request_id):
        raise MobileImageError('invalid image scope')
    scope = base / hashlib.sha256(request_id.encode()).hexdigest()
    if create:
        scope.mkdir(mode=0o700, exist_ok=True)
    if scope.is_symlink() or not scope.is_dir(): raise MobileImageError('unsafe image storage')
    os.chmod(scope, 0o700)
    return scope


def _write_atomic(scope, name, data):
    tmp = scope / (name + '.tmp-' + secrets.token_hex(8))
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, scope / name)
        dirfd = os.open(scope, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
        try: os.fsync(dirfd)
        finally: os.close(dirfd)
    finally:
        try: tmp.unlink()
        except FileNotFoundError: pass


def _scope_expiry(scope):
    marker = scope / SCOPE_MARKER
    if marker.is_symlink(): raise MobileImageError('unsafe image scope')
    try:
        st = marker.stat()
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                or st.st_mode & 0o077 or st.st_size > 4096):
            raise MobileImageError('unsafe image scope')
        data = json.loads(marker.read_text())
        expiry = data.get('expiresAt') if isinstance(data, dict) else None
        if not _finite_expiry(expiry):
            raise MobileImageError('invalid image scope expiry')
        return expiry
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        if isinstance(exc, MobileImageError): raise
        raise MobileImageError('invalid image scope') from exc


def _clean_expired_locked(base, now):
    removed = 0
    for scope in base.iterdir():
        if not SCOPE_ID.fullmatch(scope.name) or scope.is_symlink() or not scope.is_dir(): continue
        try:
            marker = scope / SCOPE_MARKER
            if not marker.exists() and not marker.is_symlink():
                entries = list(scope.iterdir())
                if not entries or all(not p.is_symlink() and p.is_file() and '.tmp-' in p.name for p in entries):
                    for entry in entries: entry.unlink()
                    scope.rmdir()
                    removed += 1
                continue
            expiry = _scope_expiry(scope)
            if expiry > now: continue
            for child in scope.iterdir():
                if child.is_symlink() or not child.is_file():
                    raise MobileImageError('unsafe image storage entry')
                child.unlink()
            scope.rmdir()
            removed += 1
        except FileNotFoundError:
            continue
        except MobileImageError:
            # Do not delete a scope whose contents no longer match our private layout.
            continue
    return removed


def cleanup_expired(data_dir, *, now=None):
    """Remove private request scopes once their bound authorization expires."""
    path = Path(data_dir) / 'mobile-images'
    if not path.exists() and not path.is_symlink(): return 0
    base = _base(data_dir, create=False)
    now = time.time() if now is None else now
    with _locked(base):
        return _clean_expired_locked(base, now)


def serve_cleanup(data_dir, stop, *, interval=3600):
    """Clean expired scopes on startup and hourly while the owner console runs."""
    while not stop.is_set():
        try: cleanup_expired(data_dir)
        except (OSError, MobileImageError): pass
        if stop.wait(interval): break


def _validate(data, mime):
    if type(data) is not bytes or not data or len(data) > acp_images.MAX_IMAGE_BYTES: raise MobileImageError('invalid image size')
    if mime not in ('image/png','image/jpeg'): raise MobileImageError('unsupported image type')
    try:
        image = acp_images.load_image_bytes(data)
    except acp_images.ImageInputError as exc:
        raise MobileImageError(str(exc)) from exc
    if image.mime_type != mime: raise MobileImageError('image content type mismatch')
    return image


def _ensure_scope_marker(scope, expires_at, now):
    marker = scope / SCOPE_MARKER
    if expires_at is None and (marker.exists() or marker.is_symlink()):
        expires_at = _scope_expiry(scope)
    elif expires_at is None:
        expires_at = now + 86400
    if (not _finite_expiry(expires_at)
            or expires_at <= now):
        raise MobileImageError('invalid image scope expiry')
    if marker.exists() or marker.is_symlink():
        if _scope_expiry(scope) != expires_at: raise MobileImageError('image scope expiry changed')
    else:
        _write_atomic(scope, SCOPE_MARKER, json.dumps({'expiresAt':expires_at},separators=(',',':')).encode())
    return expires_at


def _remove_orphans(scope):
    json_ids, bin_ids = set(), set()
    for entry in scope.iterdir():
        if entry.is_symlink() or not entry.is_file(): raise MobileImageError('unsafe image storage entry')
        match = re.fullmatch(r'([0-9a-f]{32})\.(json|bin)', entry.name)
        if match:
            (json_ids if match.group(2) == 'json' else bin_ids).add(match.group(1))
        elif entry.name == SCOPE_MARKER or entry.name == '.lock':
            continue
        elif '.tmp-' in entry.name:
            entry.unlink()
        else:
            raise MobileImageError('unexpected image storage entry')
    for aid in json_ids ^ bin_ids:
        for ext in ('json','bin'):
            try: (scope / (aid + '.' + ext)).unlink()
            except FileNotFoundError: pass


def _validate_metadata(meta, aid):
    expected = {'id', 'sha256', 'mimeType', 'bytes', 'width', 'height'}
    if (not isinstance(meta, dict) or set(meta) != expected or meta['id'] != aid
            or not isinstance(meta['sha256'], str) or not re.fullmatch(r'[0-9a-f]{64}', meta['sha256'])
            or meta['mimeType'] not in ('image/png', 'image/jpeg')
            or type(meta['bytes']) is not int or not 1 <= meta['bytes'] <= acp_images.MAX_IMAGE_BYTES
            or type(meta['width']) is not int or not 1 <= meta['width'] <= acp_images.MAX_DIMENSION
            or type(meta['height']) is not int or not 1 <= meta['height'] <= acp_images.MAX_DIMENSION
            or meta['width'] * meta['height'] > acp_images.MAX_PIXELS):
        raise MobileImageError('invalid stored image metadata')
    return meta


def _read_metadata(scope, aid):
    path = scope / (aid + '.json')
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
        try:
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                    or st.st_mode & 0o077 or st.st_size > 4096):
                raise MobileImageError('unsafe image metadata')
            raw = os.read(fd, 4097)
        finally: os.close(fd)
    except OSError as exc:
        raise MobileImageError('image reference is not authorized in this request') from exc
    if len(raw) > 4096: raise MobileImageError('stored image metadata too large')
    try: meta = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise MobileImageError('invalid stored image metadata') from exc
    return _validate_metadata(meta, aid)


def upload(data_dir, request_id, data, mime, *, expires_at=None, now=None):
    image = _validate(data, mime)
    base = _base(data_dir)
    now = time.time() if now is None else now
    with _locked(base):
        _clean_expired_locked(base, now)
        scope = _scope(base, request_id, create=True)
        _ensure_scope_marker(scope, expires_at, now)
        _remove_orphans(scope)
        entries = [p for p in scope.iterdir() if IMAGE_ID.fullmatch(p.stem) and p.suffix == '.json']
        if len(entries) >= acp_images.MAX_IMAGES: raise MobileImageError('too many images')
        total = 0
        for entry in entries:
            meta = _read_metadata(scope, entry.stem)
            image_path = scope / (entry.stem + '.bin')
            if image_path.is_symlink(): raise MobileImageError('unsafe image file')
            image_stat = image_path.stat()
            if (not stat.S_ISREG(image_stat.st_mode) or image_stat.st_uid != os.getuid()
                    or image_stat.st_size != meta['bytes']):
                raise MobileImageError('stored image size differs from metadata')
            total += meta['bytes']
        if total + len(data) > acp_images.MAX_TOTAL_BYTES: raise MobileImageError('total image bytes exceeded')
        aid = secrets.token_hex(16)
        digest = hashlib.sha256(data).hexdigest()
        meta = {'id':aid,'sha256':digest,'mimeType':mime,'bytes':len(data),'width':image.width,'height':image.height}
        bin_path = scope / (aid + '.bin')
        try:
            _write_atomic(scope, aid + '.bin', data)
            _write_atomic(scope, aid + '.json', json.dumps(meta,separators=(',',':')).encode())
        except Exception:
            for path in (bin_path, scope / (aid + '.json')):
                try: path.unlink()
                except FileNotFoundError: pass
            raise
        return meta


def resolve(data_dir, request_id, ids, *, now=None):
    if (not isinstance(ids, list) or len(ids)>acp_images.MAX_IMAGES
            or any(not isinstance(aid, str) or not IMAGE_ID.fullmatch(aid) for aid in ids)
            or len(set(ids)) != len(ids)):
        raise MobileImageError('invalid image references')
    base = _base(data_dir, create=False)
    now = time.time() if now is None else now
    with _locked(base):
        scope = _scope(base, request_id, create=False)
        if _scope_expiry(scope) <= now: raise MobileImageError('image authorization expired')
        out=[]; total=0
        for aid in ids:
            if not isinstance(aid,str) or not IMAGE_ID.fullmatch(aid): raise MobileImageError('invalid image reference')
            bp=scope/(aid+'.bin')
            meta=_read_metadata(scope, aid)
            fd=os.open(bp,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0))
            try:
                st=os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_size != meta.get('bytes') or st.st_size>acp_images.MAX_IMAGE_BYTES: raise MobileImageError('unsafe image file')
                data=b''
                while len(data)<=acp_images.MAX_IMAGE_BYTES:
                    b=os.read(fd,min(65536,acp_images.MAX_IMAGE_BYTES+1-len(data)))
                    if not b: break
                    data+=b
            finally: os.close(fd)
            if hashlib.sha256(data).hexdigest()!=meta.get('sha256'): raise MobileImageError('image content changed')
            image=_validate(data,meta.get('mimeType'))
            if (image.width,image.height)!=(meta.get('width'),meta.get('height')): raise MobileImageError('image metadata changed')
            total+=len(data)
            if total>acp_images.MAX_TOTAL_BYTES: raise MobileImageError('total image bytes exceeded')
            out.append(image)
        return tuple(out), [dict(id=i,sha256=x.fingerprint()['sha256'],mimeType=x.mime_type,bytes=len(x.data),width=x.width,height=x.height) for i,x in zip(ids,out)]
