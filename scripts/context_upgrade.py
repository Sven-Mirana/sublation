"""Upgrade only the selected project's consultation runtime. No history is rewritten."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

STANDARD_CLASSIC = '8782a4c310baea3ebf48a9e6374aea53b7458f1ddd0bd5fb812ceeb27424a9a9'
VERSION = '6.0.0'
# Fingerprints of the two released, unmodified predecessor templates.
DEC25 = {'antigravity_main.py': '668eabd4889b05b01712b2850d99f4a764a88aed3c2d3b318bed64476a7f7eaf',
 'app/app.js': 'bb24256b88883c9a158868850596e4d6f24145f485bbbcaa09c8241892d7d9e0',
 'app/classic.html': 'd63fba821ec625349c75041a596defc37ed5367312aa0646b05eb53ea88da32a',
 'app/index.html': '06de2e9a29290727c8daf006b3886813031a5cc2f985d49bf5dc8cba7fd7341e',
 'app/live.css': 'ac0384491b23b14ac1db7b8fc096ff6676b8791c2dd10d8cee457623ac49f9cf',
 'app/live.js': 'a56735d2c9167fb55e0022cf5931a03acbba714c20892410b2bc73aa55b96aa8',
 'app/styles.css': '6fb53ee0e2814095c8c016ad888dc01b79915aa5b3c886002ce2bbdbccbb237a',
 'room_classic.py': '534278718cc14471b9f1b3788ab231051dec2a650c3c3e968f2dd5cb56043387',
 'room_live.py': '589611824ee704f9c6f659fb0cc8135e49f71f40f559c69ce81dcd86f113edcb',
 'seat_clients.py': '8f71afc6ccdf5f22301705dedaf54e099321717991b3bf116f1e58de80be3c6d',
 'server.py': 'cf0463533b4715cb0c26091837166f2b438d103845b583b74c59076d0fae806d',
 'window.py': '2ad41c668be7f8b80b3a01df2b11ebd97b90115c79dc4805893a744cd57933ae'}
DEC18 = {**DEC25, **{'app/index.html': 'dcddc803531760bae530a62b166c7446fa8f405618d433e270f721ca90dba049',
 'app/live.css': 'aae26649e48209992df4093945092339e375338d1425da87cfd1b610ca9003dc',
 'app/live.js': 'd61d0b03c27b49f7dec5143a144c880ff63c979ef4d15df94959b36f56f3652a',
 'room_live.py': '6cc2b76210c6c99f2f034dc19d48a17208e1535d0440a1b85ea5145f25640310'}}
KNOWN_LIVE = (DEC25, DEC18)
KNOWN_CLASSIC = {'server.py': STANDARD_CLASSIC, 'app/index.html': DEC25['app/classic.html'],
                 'app/styles.css': DEC25['app/styles.css'], 'app/app.js': DEC25['app/app.js']}
LIVE = (*DEC25, 'app/bridge.js')


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def safe(room, rel):
    target = room / rel
    require(not Path(rel).is_absolute() and '..' not in Path(rel).parts
            and room == room.resolve() and target.resolve() == target and not target.is_symlink()
            and (not target.exists() or target.is_file()), '群文件路径异常，未覆盖 '+rel)
    return target


def read(room, rel):
    return safe(room, rel).read_bytes()


def identity(room, cfg, session):
    participants=session['participants']
    require(cfg['project_id']==session['project_id'] and cfg['host']=='127.0.0.1'
            and cfg['project_root']==str(room.parent) and room.name=='.four-party-chat',
            '项目路径、主机或项目编号不一致')
    raw=[cfg['project_id'], str(room), cfg['created_at'], session['created_at'],
         cfg['port'],session['room_name'],sorted(participants)]
    return dict(project_id=cfg['project_id'],room_id=sha(json.dumps(raw).encode())[:32],
                room_name=session['room_name'],project_root=str(room.parent),host=cfg['host'],port=cfg['port'])


def runtime_hashes(template):
    return {rel: sha(read(template, rel)) for rel in LIVE}


def plan(room: Path, template: Path) -> dict[str, bytes]:
    """Accept only complete, known versions. Never use the room's own manifest as authority."""
    cfg = json.loads(read(room, 'config.json'))
    session = json.loads(read(room, 'data/session.json'))
    meta = identity(room, cfg, session)
    require(not (cfg.get('antigravity_auto') or {}).get('enabled'), '请先核对原群的自动通道')
    pins = safe(room, 'live-bindings.json')
    desired = {key: read(template, key) for key in LIVE}
    target = {k: sha(v) for k, v in desired.items()}
    present = {key: sha(read(room, key)) for key in LIVE if safe(room, key).exists()}
    for base in (room, room / 'app'):
        for f in base.iterdir():
            name = f.relative_to(room).as_posix()
            if f.suffix.lower() in ('.py', '.pyc', '.so', '.js', '.html', '.css'):
                require(name in LIVE, '检测到额外运行文件，请单独核对 '+name)
    if 'room_live.py' not in present:
        require(not pins.exists() and present == KNOWN_CLASSIC and not cfg.get('runtime_version')
                and sorted(session['participants']) == ['claude-code','codex','hermes','user'],
                '非标准经典群，请按原群专属适配流程处理，未覆盖')
        desired['live-bindings.json'] = (json.dumps(dict(identity=meta,legacy={}),
                                                     ensure_ascii=False,indent=2)+'\n').encode()
    else:
        require(pins.exists() and json.loads(pins.read_bytes()).get('identity') == meta,
                '群登记不一致，请先核对原群')
        if 'runtime_version' in cfg or 'runtime_sha256' in cfg:
            require(cfg.get('runtime_version') == VERSION and cfg.get('runtime_sha256') == present == target,
                    '运行版本或文件校验不一致，保留定制内容，未覆盖')
        else:
            require(present in KNOWN_LIVE or present == target,
                    '无法识别的旧群或定制文件，请先单独核对，未覆盖')
    if cfg.get('runtime_version') != VERSION or cfg.get('room_ui') != 'live':
        cfg.update(room_ui='live', runtime_version=VERSION, runtime_sha256=target)
        desired['config.json'] = (json.dumps(cfg, ensure_ascii=False, indent=2)+'\n').encode()
    ignore = safe(room, '.gitignore')
    if not ignore.exists():
        desired['.gitignore'] = b'*\n'
    else:
        require(ignore.read_bytes().strip()==b'*', '请核对原群定制 .gitignore，未覆盖')
    return {k: v for k, v in desired.items() if sha(v) != present.get(k)}


def replace_file(path, raw, mode):
    fd,name=tempfile.mkstemp(dir=path.parent,prefix='.context-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(name,mode)
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)


def backup(room, changes):
    backup_root=Path(tempfile.mkdtemp(dir=room,prefix='.before-context-'))
    files={}
    for rel in sorted(set(changes)|{'config.json','live-bindings.json'}):
        src=safe(room,rel)
        if src.exists():
            copy=backup_root/rel
            copy.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(src,copy)
            files[rel]=sha(copy.read_bytes())
        else:
            files[rel]=None
    history={}
    for name in ('messages.jsonl','room-live.v1.jsonl','tasks.jsonl'):
        path=safe(room,'data/'+name)
        data=path.read_bytes() if path.exists() else b''
        history[name]={'length':len(data),'sha256':sha(data),
                       'ids':[json.loads(x).get('id') for x in data.splitlines() if x.strip()]}
    note=dict(files=files,history=history,after={k:sha(v) for k,v in changes.items()})
    (backup_root/'upgrade.json').write_text(json.dumps(note,indent=2)+'\n')
    return backup_root


def check_prefix(room,root):
    for name,meta in json.loads((root/'upgrade.json').read_bytes())['history'].items():
        path=safe(room,'data/'+name)
        current=path.read_bytes() if path.exists() else b''
        require(sha(current[:meta['length']])==meta['sha256'],'历史记录发生变化，请核对备份 '+str(root))


def restore(room,root):
    # An older backend cannot validate a newly committed context-bound reply.
    note=json.loads((root/'upgrade.json').read_bytes())
    check_prefix(room,root)
    for name, info in note['history'].items():
        path = safe(room, 'data/'+name)
        require((path.stat().st_size if path.exists() else 0) == info['length'],
                '已有新增记录，须保留兼容后端并人工核对 '+str(root))
    for rel,after in note['after'].items():
        path=safe(room,rel)
        original=note['files'][rel]
        current=sha(path.read_bytes()) if path.exists() else None
        require(current in (original,after),'检测到并行修改，保留现状 '+rel)
        if current==original:continue
        if original is None:
            path.unlink()
        else:
            src=root/rel
            require(sha(src.read_bytes())==original,'备份校验失败')
            replace_file(path,src.read_bytes(),stat.S_IMODE(src.stat().st_mode))


def apply(room,changes,root):
    note=json.loads((root/'upgrade.json').read_bytes())
    try:
        for rel,raw in changes.items():
            path=safe(room,rel)
            require((sha(path.read_bytes()) if path.exists() else None)==note['files'][rel],'文件已变 '+rel)
            mode=stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
            replace_file(path,raw,mode)
            require(sha(read(room,rel))==note['after'][rel],'写回校验失败 '+rel)
        check_prefix(room,root)
    except Exception:
        restore(room,root)
        raise
