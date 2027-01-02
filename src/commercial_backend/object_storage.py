"""Private content addressed PDF bytes. Authorization is by version, never hash."""
from __future__ import annotations
import hashlib, os, re, tempfile
from pathlib import Path
from typing import BinaryIO, Protocol

MAX_BYTES=100*1024*1024
BLOCK=1024*1024
HEX=re.compile(r"[a-f0-9]{64}")
class IntegrityError(ValueError):pass

def key_for(digest:str)->str:
    if not isinstance(digest,str) or not HEX.fullmatch(digest):raise IntegrityError("invalid_hash")
    return f"sha256/{digest[:2]}/{digest}.pdf"

def verified_copy(source:BinaryIO,digest:str,*,limit=MAX_BYTES):
    key_for(digest)
    spool=tempfile.SpooledTemporaryFile(max_size=2*BLOCK,mode="w+b")
    h=hashlib.sha256();n=0
    try:
        while True:
            b=source.read(BLOCK)
            if not b:break
            n+=len(b)
            if n>limit:raise IntegrityError("size_limit")
            h.update(b);spool.write(b)
        if h.hexdigest()!=digest or n==0:raise IntegrityError("hash_mismatch")
        spool.seek(0)
        if spool.read(5)!=b"%PDF-":raise IntegrityError("not_pdf")
        spool.seek(0);return spool,n
    except BaseException:
        spool.close();raise

class ObjectStore(Protocol):
    def put(self,digest:str,source:BinaryIO)->bool:...
    def open_verified(self,digest:str)->tuple[BinaryIO,int]:...

class LocalStore:
    def __init__(self,root:Path):
        self.root=root.resolve()
    def path(self,digest):
        parts=key_for(digest).split("/")
        path=self.root
        for part in parts:
            path=path/part
            if path.is_symlink() or not path.resolve().is_relative_to(self.root):
                raise IntegrityError("unsafe_object_path")
        return path
    def open_verified(self,digest):
        with self.path(digest).open("rb") as f:return verified_copy(f,digest)
    def put(self,digest,source):
        dst=self.path(digest);spool,n=verified_copy(source,digest)
        with spool:
            dst.parent.mkdir(parents=True,exist_ok=True)
            dst=self.path(digest)
            if dst.exists():
                existing,_=self.open_verified(digest);existing.close();return False
            name=None
            try:
                with tempfile.NamedTemporaryFile(dir=dst.parent,delete=False) as out:
                    name=out.name
                    while b:=spool.read(BLOCK):out.write(b)
                    out.flush();os.fsync(out.fileno())
                try:os.link(name,dst)  # atomic no-replace; NTFS and local POSIX
                except FileExistsError:
                    existing,_=self.open_verified(digest);existing.close();return False
                return True
            finally:
                if name:Path(name).unlink(missing_ok=True)

class S3Store:
    """Optional boto3-compatible client; private bucket and no public grants.
    Caller supplies vetted endpoint/client. No network call on construction."""
    def __init__(self,client,bucket):
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]",bucket):
            raise ValueError("invalid_bucket")
        self.client=client;self.bucket=bucket
    def open_verified(self,digest):
        obj=self.client.get_object(Bucket=self.bucket,Key=key_for(digest))
        body=obj["Body"]
        try:return verified_copy(body,digest)
        finally:body.close()
    def put(self,digest,source):
        spool,n=verified_copy(source,digest)
        with spool:
            try:
                self.client.put_object(Bucket=self.bucket,Key=key_for(digest),Body=spool,
                    ContentType="application/pdf",ContentLength=n,IfNoneMatch="*",
                    Metadata={"sha256":digest})
                return True
            except Exception as exc:
                status=getattr(exc,"response",{}).get("ResponseMetadata",{}).get("HTTPStatusCode")
                if status!=412:raise
                existing,_=self.open_verified(digest);existing.close();return False
