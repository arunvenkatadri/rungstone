"""Local HTTP(S) proxy that LOGS and REFUSES every request. Point HTTPS_PROXY/HTTP_PROXY at it
(with NO_PROXY=localhost,127.0.0.1) so any attempt by a tool to reach a non-local host is recorded and blocked."""
import socket, sys, threading, time
port=int(sys.argv[1]); log=sys.argv[2]
s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR,1); s.bind(("127.0.0.1",port)); s.listen(50)
def h(c):
    try:
        d=c.recv(4096).split(b"\r\n")[0].decode(errors="replace")
        open(log,"a").write("%s %s\n"%(time.strftime("%H:%M:%S"),d))
        c.sendall(b"HTTP/1.1 403 Blocked by tripwire\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
    except Exception as e: pass
    finally: c.close()
while True:
    c,_=s.accept(); threading.Thread(target=h,args=(c,),daemon=True).start()
