#!/usr/bin/env python3
"""Launch the original server with the scoped, same-origin room UI."""
import os
import secrets
import sys
from http import HTTPStatus
from urllib.parse import urlparse
import room_classic as classic
from room_live import LiveRoom, Reject, require

class Handler(classic.Handler):
    def end_headers(self):
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','same-origin')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        if not self.path.startswith('/api/'):
            self.send_header('Cache-Control','no-cache')
            self.send_header('Content-Security-Policy',
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        super().end_headers()

    def trusted(self):
        _,port=self.server.server_address[:2]
        host=self.headers.get('Host','')
        if host not in (f'127.0.0.1:{port}',f'localhost:{port}'):return False
        if self.headers.get('Origin') not in (None,'http://'+host):return False
        return self.headers.get('Sec-Fetch-Site','none') not in ('cross-site','same-site') or (
            self.command=='GET' and not self.path.startswith('/api/'))

    def do_GET(self):
        if not self.trusted():return self.send_unauthorized()
        if urlparse(self.path).path=='/api/live':
            return self.live_api('state')
        return super().do_GET()

    def do_POST(self):
        if not self.trusted():return self.send_unauthorized()
        path=urlparse(self.path).path
        if path.startswith('/api/live/'):
            return self.live_api(path[len('/api/live/'):])
        return super().do_POST()

    def live_api(self,action):
        try:
            require(self.bridge_authorized(),'本群需要本机授权',401)
            if self.command=='GET':
                body=self.live.snapshot()
            else:
                require(secrets.compare_digest(self.headers.get('X-Room-Token','').encode(),self.live.token.encode()),
                        '群服务已切换，刷新后重试',403)
                require(self.headers.get_content_type()=='application/json','仅接受 JSON 请求',415)
                require(0<int(self.headers.get('Content-Length','0'))<=131072,'请求长度无效',413)
                body=self.live.dispatch(action,classic.read_json_body(self))
            self.send_json(HTTPStatus.OK,body)
        except Reject as e:self.send_json(e.status,{'error':str(e)})
        except (ValueError,UnicodeError):self.send_json(400,{'error':'请求或本地记录格式有误'})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:
            classic.log_event('live_read_error',error_type=type(e).__name__)
            self.send_json(503,{'error':'读取本机记录失败，已停止本次操作'})

if __name__=='__main__':
    os.umask(0o077)
    Handler.live=LiveRoom(classic.ROOT)
    cfg=Handler.live.meta
    expected=['--host',cfg['host'],'--port',str(cfg['port'])]
    if classic.read_json(classic.CONFIG).get('enable_hermes'):
        expected.append('--enable-hermes')
    if sys.argv[1:] not in ([],expected):
        sys.exit('只允许按登记的项目地址启动')
    classic.Handler=Handler
    raise SystemExit(classic.main())

