"""Publish finished native pages from already-rendered, host-frozen input bytes."""
import hashlib,json,threading,time,uuid
from pathlib import Path
from canvas_snapshot import native_pages
from progress import read_scoped
from user_pages import load,graft,fingerprint

class ProgressiveCanvas:
    def __init__(self,cfg,task,root,send):
        self.cfg,self.task,self.root,self.send=cfg,task,Path(root),send
        self.pending={};self.ready={};self.latest_sha=None;self.latest_seq=0;self._seq=0;self.lock=threading.Lock();self.thread=None;self.last_error=None;self.next_poll=0
    def offer(self,page,source_sha,png,*,seq=None):
        if not isinstance(source_sha,str) or len(source_sha)!=64:return
        with self.lock:
            if seq is None:
                self._seq+=1
                order=max(self._seq,self.latest_seq+1)
            else:
                order=int(seq)
                self._seq=max(self._seq,order)
            prev=self.pending.get(page)
            prev_order=prev[2] if (isinstance(prev,tuple) and len(prev)==3) else 0
            if prev is None or order>=prev_order:
                self.pending[page]=(source_sha,png,order)
            if order>=self.latest_seq:
                self.latest_seq=order
                self.latest_sha=source_sha
        self.poll()
    def poll(self):
        with self.lock:
            if self.thread and self.thread.is_alive() or not self.pending or time.monotonic()<self.next_poll:return
            self.thread=threading.Thread(target=self.synchronize,name='pptx-progressive-canvas',daemon=True);self.thread.start()
    def synchronize(self):
        repoll=False
        try:
            with self.lock:
                batch=dict(self.pending)
                norm={p:(v[0],v[1],v[2] if len(v)==3 else 0) for p,v in batch.items()}
                source_sha=self.latest_sha
                if source_sha is None and norm:
                    source_sha=max(norm.values(),key=lambda item:item[2])[0]
                    if all(item[2]==0 for item in norm.values()):
                        source_sha=list(norm.values())[-1][0]
            if not batch or not source_sha:return
            source=read_scoped(self.root,Path('raw-blobs')/source_sha,80*1024*1024)
            if hashlib.sha256(source).hexdigest()!=source_sha:raise ValueError('Progress render input differs')
            blob_cache={source_sha:source}
            for page,(offered_sha,png,_) in norm.items():
                current_fp=fingerprint(source,page)
                if offered_sha==source_sha:
                    self.ready[page]={'content':current_fp,'png':png}
                    continue
                try:
                    offered=blob_cache.get(offered_sha)
                    if offered is None:
                        offered=read_scoped(self.root,Path('raw-blobs')/offered_sha,80*1024*1024)
                        if hashlib.sha256(offered).hexdigest()!=offered_sha:continue
                        blob_cache[offered_sha]=offered
                    if fingerprint(offered,page)==current_fp:
                        self.ready[page]={'content':current_fp,'png':png}
                except (OSError,ValueError):
                    continue
            overlays,locks=load(self.cfg,self.task,self.send,images=True);artifact=graft(source,overlays);pages=native_pages(artifact);images={};protected={r['page']:r for r in locks}
            for p in pages:
                n=p['number'];p['contentSha256']=fingerprint(artifact,n);record=self.ready.get(n)
                if n in protected:images[n]=protected[n]['png']
                elif record and record['content']==p['contentSha256']:images[n]=record['png']
                p['imageSha256']=hashlib.sha256(images[n]).hexdigest() if n in images else '0'*64
            if not images:return
            sha=hashlib.sha256(artifact).hexdigest();snapshot={'schema':'rickppt-canvas/v1','sha256':sha,'versionId':str(uuid.uuid5(uuid.NAMESPACE_URL,'rickppt-canvas:'+sha)),'createdAt':int(time.time()*1000),'pages':pages,'readyPages':sorted(images)}
            base=f'/api/worker/{self.task["id"]}/canvas?sha256={sha}'
            self.send(self.cfg,base+'&action=artifact',artifact,self.task['lease'])
            from concurrent.futures import ThreadPoolExecutor
            def upload(item):
                n,data=item;return self.send(self.cfg,base+f'&action=page&page={n}',data,self.task['lease'])
            with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(upload,images.items()))
            # Get the same head used by lock loading; CAS prevents a newly saved user page being overwritten.
            # load() retains this host-only parent receipt on its lock list wrapper.
            parent=getattr(locks,'head_sha','')
            result=self.send(self.cfg,base+'&action=manifest&progressive=1&parent='+parent,json.dumps(snapshot,separators=(',',':'),ensure_ascii=False).encode(),self.task['lease'])
            if result.get('ok') is not True:raise ValueError('Progress canvas publication was not acknowledged')
            with self.lock:
                for page,item in batch.items():
                    if self.pending.get(page)==item:self.pending.pop(page,None)
                repoll=bool(self.pending)
            self.last_error=None
        except Exception as error:self.last_error=type(error).__name__;self.next_poll=time.monotonic()+3
        finally:
            if repoll:
                with self.lock:self.thread=None
                self.poll()
