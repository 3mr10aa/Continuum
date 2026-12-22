from __future__ import annotations
import os, tempfile
from pathlib import Path
from ..exceptions import PolicyDenied, ApprovalRequired

class Workspace:
    def __init__(self, roots: list[Path], *, allow_writes: bool=False, require_overwrite_approval: bool=True, audit_path: Path|None=None):
        self.roots=[p.expanduser().resolve() for p in roots]
        self.allow_writes=allow_writes; self.require_overwrite_approval=require_overwrite_approval
        self.audit_path=audit_path
        # A read-only workspace creates nothing. Constructing it is what a read path does, and a
        # directory appearing on a machine where nobody has written anything is a write with no
        # author. The roots and the audit directory are made here only when this workspace may
        # write, and the one place that writes still makes its own parent.
        if self.allow_writes:
            for p in self.roots: p.mkdir(parents=True,exist_ok=True)
            if self.audit_path is not None: self.audit_path.parent.mkdir(parents=True,exist_ok=True)
    def resolve(self, relative_path: str) -> Path:
        raw=Path(relative_path)
        if raw.is_absolute() or ".." in raw.parts: raise PolicyDenied("Path must be relative and cannot traverse parent directories.")
        candidates=[]
        for root in self.roots:
            candidate=(root/raw).resolve()
            try: candidate.relative_to(root)
            except ValueError: continue
            candidates.append(candidate)
        if not candidates: raise PolicyDenied("Path is outside the configured workspace roots.")
        return candidates[0]
    def _audit(self,action:str,path:Path,result:str):
        # Nothing is recorded for a workspace that cannot write: a read changes nothing, so there
        # is nothing to audit, and a read-only workspace must not open a file for writing.
        if self.allow_writes and self.audit_path:
            with self.audit_path.open("a",encoding="utf-8") as f: f.write(f"{action}\t{path}\t{result}\n")
    def list_files(self, relative_path: str=".", limit:int=200)->list[str]:
        p=self.resolve(relative_path)
        if not p.exists(): return []
        if not p.is_dir(): raise PolicyDenied("Requested path is not a directory.")
        out=[]
        for item in sorted(p.iterdir(),key=lambda x:x.name.casefold()):
            try: item.resolve().relative_to(next(r for r in self.roots if item.resolve().is_relative_to(r)))
            except (ValueError,StopIteration): continue
            out.append(str(item.relative_to(next(r for r in self.roots if item.resolve().is_relative_to(r)))))
            if len(out)>=max(1,min(limit,500)): break
        return out
    def read_text(self,relative_path:str,max_chars:int=20000)->str:
        p=self.resolve(relative_path)
        if p.is_symlink() or not p.is_file(): raise PolicyDenied("Only regular workspace files can be read.")
        if p.stat().st_size>1_000_000: raise PolicyDenied("File exceeds the 1 MB read limit.")
        try: result=p.read_text(encoding="utf-8")[:max(1,min(max_chars,50000))]
        except UnicodeDecodeError: raise PolicyDenied("File is not UTF-8 text.") from None
        self._audit("read",p,"success"); return result
    def write_text(self,relative_path:str,content:str,*,approved:bool=False)->dict:
        if not self.allow_writes: raise PolicyDenied("Workspace is read-only. Enable CONTINUUM_ALLOW_FILE_WRITES to allow writes.")
        p=self.resolve(relative_path)
        if p.is_symlink(): raise PolicyDenied("Symbolic-link writes are blocked.")
        if len(content.encode("utf-8"))>1_000_000: raise PolicyDenied("Write exceeds the 1 MB limit.")
        if p.exists(): raise ApprovalRequired("Overwriting existing files is disabled in this release; choose a new output filename.")
        p.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(prefix=".continuum-",dir=str(p.parent))
        try:
            with os.fdopen(fd,"w",encoding="utf-8",newline="") as f: f.write(content); f.flush(); os.fsync(f.fileno())
            os.replace(tmp,p)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        self._audit("write",p,"success")
        root=next(r for r in self.roots if p.is_relative_to(r))
        return {"path":str(p.relative_to(root)),"bytes_written":len(content.encode("utf-8"))}
