"""Testa instalar, atualizar e remover, com um GitHub simulado e pastas temporárias.

Uso: python .github/teste_instalacao.py exe   (monta e testa o .exe; precisa do PyInstaller)
     python .github/teste_instalacao.py pyw   (testa a versão que usa o Python instalado)
"""
import ctypes as C
import ctypes.wintypes as W
import hashlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import winreg
from pathlib import Path

EXE = sys.argv[1] == "exe"
NOME = "ScreenManager.exe" if EXE else "screen_manager.pyw"
PASTA = Path(__file__).resolve().parent
PROJETO = PASTA.parent
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
REMOVER = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ScreenManager"
SIM, NAO = 6, 7

user32 = C.WinDLL("user32")
user32.FindWindowW.restype = W.HWND
user32.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [W.HWND, C.c_void_p]
falhas = []


def conferir(descricao, ok):
    print("ok   " if ok else "FALHA", descricao, flush=True)
    if not ok:
        falhas.append(descricao)


def esperar(condicao, segundos=60):
    fim = time.time() + segundos
    while time.time() < fim:
        if condicao():
            return True
        time.sleep(0.2)
    return False


def registro(chave, nome):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, chave) as c:
            return winreg.QueryValueEx(c, nome)[0]
    except FileNotFoundError:
        return None


def janela():
    return user32.FindWindowW("RegiaoMeetControle", None)


def processo():
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(janela(), C.byref(pid))
    return pid.value


def responder(resposta):
    if not esperar(lambda: user32.FindWindowW("#32770", "Screen Manager")):
        return conferir("a pergunta apareceu", False)
    time.sleep(1)
    user32.PostMessageW(user32.FindWindowW("#32770", "Screen Manager"), 0x0111, resposta, 0)
    time.sleep(1)


def montar(pasta, versao, porta):
    """Gera o programa com esta versão, consultando o GitHub simulado a cada 2 segundos."""
    codigo = (PROJETO / "screen_manager.pyw").read_text("utf-8")
    linha = next(x for x in codigo.splitlines() if x.startswith("VERSAO = "))
    for de, para in {linha: f'VERSAO = "{versao}"', "time.sleep(60)": "time.sleep(2)", "60_000": "1500",
                     "time.sleep(6 * 60 * 60)": "time.sleep(2)",
                     'f"https://api.github.com/repos/{REPOSITORIO}/releases/latest"': f'"http://127.0.0.1:{porta}/"',
                     }.items():
        assert de in codigo, de
        codigo = codigo.replace(de, para)
    pasta.mkdir(parents=True)
    fonte = pasta / "screen_manager.pyw"
    fonte.write_text(codigo, "utf-8")
    if EXE:
        subprocess.run([sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--name", "ScreenManager",
                        "--icon", PASTA / "icone.ico", "--log-level", "ERROR", "--distpath", pasta,
                        "--workpath", pasta / "build", "--specpath", pasta, fonte], check=True)
    return pasta / NOME


class GitHub(http.server.BaseHTTPRequestHandler):
    novo, digest, consultas = b"", "0" * 64, 0

    def log_message(self, *_):
        pass

    def do_GET(self):
        corpo = GitHub.novo
        if self.path == "/":
            GitHub.consultas += 1
            corpo = json.dumps({"tag_name": "v9.0.1", "assets": [{
                "name": NOME, "digest": "sha256:" + GitHub.digest,
                "browser_download_url": f"http://127.0.0.1:{self.server.server_port}/arquivo"}]}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(corpo)


base = Path(tempfile.mkdtemp(prefix="teste_sm"))
local, roaming = base / "local", base / "roaming"
menu = roaming / "Microsoft/Windows/Start Menu/Programs"
for p in (local, menu):
    p.mkdir(parents=True)
ambiente = {**os.environ, "LOCALAPPDATA": str(local), "APPDATA": str(roaming)}
instalado, dados = local / "Programs/ScreenManager" / NOME, roaming / "ScreenManager/regioes.json"

servidor = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
threading.Thread(target=servidor.serve_forever, daemon=True).start()
antigo = montar(base / "antigo", "9.0.0", servidor.server_port)
GitHub.novo = montar(base / "novo", "9.0.1", servidor.server_port).read_bytes()

inicio_original = registro(RUN, "RegiaoMeet")
user32.PostMessageW(janela(), 0x0010, 0, 0)  # fecha o programa, se estiver aberto
esperar(lambda: not janela(), 10)
try:
    subprocess.Popen([antigo] if EXE else [Path(sys.executable).with_name("pythonw.exe"), antigo], env=ambiente)
    responder(SIM)  # instalar
    responder(SIM)  # iniciar com o Windows
    conferir("instala e abre", esperar(janela) and instalado.exists())
    conferir("cria o atalho no menu Iniciar", (menu / "Screen Manager.lnk").exists())
    conferir("inicia com o Windows", str(instalado) in (registro(RUN, "RegiaoMeet") or ""))
    conferir("aparece em Aplicativos", esperar(lambda: registro(REMOVER, "DisplayVersion") == "9.0.0", 15))

    conferir("consulta o GitHub", esperar(lambda: GitHub.consultas >= 2))
    conferir("recusa um download adulterado", instalado.read_bytes() == antigo.read_bytes())

    GitHub.digest = hashlib.sha256(GitHub.novo).hexdigest()
    pid = processo()
    time.sleep(8)
    conferir("não atualiza com o seletor aberto", instalado.read_bytes() == antigo.read_bytes())
    user32.PostMessageW(janela(), 0x8003, 0, 0)  # fecha o seletor
    conferir("atualiza e reabre sozinho", esperar(lambda: janela() and processo() != pid))
    conferir("o arquivo instalado é o novo", instalado.read_bytes() == GitHub.novo)
    conferir("a versão nova roda", esperar(lambda: registro(REMOVER, "DisplayVersion") == "9.0.1", 15))

    subprocess.Popen(registro(REMOVER, "UninstallString"), env=ambiente)
    responder(SIM)  # remover
    responder(NAO)  # manter os dados
    conferir("remove o programa", esperar(lambda: not instalado.exists() and not janela(), 20))
    conferir("remove o registro e o início automático",
             not registro(REMOVER, "DisplayName") and not registro(RUN, "RegiaoMeet"))
    conferir("mantém os dados", dados.exists())
finally:
    user32.PostMessageW(janela(), 0x0010, 0, 0)
    if inicio_original:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as c:
            winreg.SetValueEx(c, "RegiaoMeet", 0, winreg.REG_SZ, inicio_original)
sys.exit(bool(falhas))
