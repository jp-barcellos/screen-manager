"""Screen Manager: divide a tela em regiões, para organizar janelas e compartilhar no Meet.

Fica na bandeja do Windows. O atalho abre o seletor de regiões; a região escolhida
é copiada ao vivo para uma janela invisível, que o Meet consegue compartilhar.
Arrastar uma janela segurando Shift encaixa essa janela em uma das regiões.
Também fixa janelas no topo. O manual completo está no menu da bandeja (texto em MANUAL).
"""
import ctypes as C
import ctypes.wintypes as W
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import urllib.request
import winreg
from pathlib import Path
from tkinter import messagebox

VERSAO = "1.2.0"  # aumente para publicar uma atualização
REPOSITORIO = "jp-barcellos/screen-manager"

# ---------------------------------------------------------------- Ajustes
# Atalhos padrão. Para trocar, use "Configurar atalhos" no menu da bandeja.
ATALHOS = {
    "abrir": "Ctrl+Alt+R",
    "fixar": "Win+Ctrl+T",
    "encaixar": "Ctrl+Alt+Shift",  # + número da região
}
# Layouts iniciais: tecla -> zonas em % da tela (esquerda, topo, direita, base).
# Os que você salva com Ctrl+F1 a Ctrl+F9 ficam em CONFIG e valem no lugar destes.
LAYOUTS = {
    "F1": [(0, 0, 69, 100), (69, 0, 100, 100)],
    "F2": [(0, 0, 69, 100), (69, 0, 100, 55), (69, 55, 100, 100)],
    "F3": [(0, 0, 55.5, 22), (0, 22, 55.5, 100), (55.5, 0, 100, 100)],
    "F4": [(0, 0, 33.33, 100), (33.33, 0, 66.67, 100), (66.67, 0, 100, 100)],
    "F5": [(0, 0, 25, 100), (25, 0, 75, 100), (75, 0, 100, 100)],
}
QUADROS_POR_SEGUNDO = 30
COR = "#22c55e"
TITULO = "Screen Manager"  # nome que aparece na lista de janelas do Meet
CONFIG = Path(os.environ["APPDATA"]) / "ScreenManager" / "regioes.json"
# Funciona de dois jeitos: como .exe, com o Python embutido, ou como .pyw, com o Python instalado no computador.
EXE = getattr(sys, "frozen", False)
PROGRAMA = Path(sys.executable if EXE else __file__).resolve()
INSTALADO = (Path(os.environ["LOCALAPPDATA"]) / "Programs" / "ScreenManager"
             / ("ScreenManager.exe" if EXE else "screen_manager.pyw"))
MENU_INICIAR = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs" / f"{TITULO}.lnk"

# ---------------------------------------------------------------- Manual
# "# " = título; "tecla :: explicação" = linha em duas colunas; o resto é texto comum.
MANUAL = """
# Abrir o seletor de regiões
{abrir} :: Abre o seletor. Aperte de novo, ou Esc, para fechar.
Ícone na bandeja :: Clique para abrir o seletor. Botão direito para ver o menu.

# Compartilhar parte da tela no Google Meet
1 :: Abra o seletor e escolha a região: Enter usa a verde; um clique ou o número usa outra.
2 :: No Meet, vá em Apresentar agora > Janela > "{titulo}".
Trocar de região :: Abra o seletor e escolha outra. O Meet continua apresentando.
Parar :: Abra o seletor e aperte P.
Deixe a janela do Meet fora da região, para não criar um efeito de espelho infinito.
A moldura verde e o seletor só aparecem para você.

# Criar e ajustar regiões (com o seletor aberto)
Arrastar :: Cria uma região. Ela gruda nas bordas próximas.
Arrastar uma borda :: Ajusta o tamanho. As regiões vizinhas acompanham.
Botão direito :: Apaga a região.
Ctrl+Z :: Desfaz.

# Layouts (com o seletor aberto)
F1 a F9 :: Usa um layout salvo, no monitor onde está o mouse.
Ctrl+F1 a Ctrl+F9 :: Salva as regiões atuais nessa tecla. Substitui o layout que estava nela.

# Encaixar janelas nas regiões
Shift + arrastar :: Arraste a janela segurando Shift e solte na região.
{encaixar}+número :: Encaixa a janela ativa na região com esse número.

# Manter uma janela sempre no topo
{fixar} :: Fixa a janela ativa acima das outras. Aperte de novo para soltar.
A janela fixada ganha uma borda verde fina. Ao sair do programa, todas são soltas.

# Seus dados e atualizações
Onde fica salvo :: Regiões, layouts e atalhos ficam só neste computador, em %APPDATA%\\ScreenManager.
Atualizações :: Se foi instalado, o programa se atualiza sozinho quando não está em uso.
Atualizar agora :: Clique em "Procurar atualização" no menu da bandeja. Ao lado aparece a sua versão.
Remover :: Configurações do Windows > Aplicativos > {titulo}.

# Se algo não funcionar
Atalho não responde :: Outro programa pode estar usando. No PowerToys, desligue o FancyZones e o Always on Top.
Janela não obedece :: Janelas abertas como administrador não podem ser encaixadas nem fixadas.
Região sumiu :: Ela reaparece quando o monitor em que foi criada for conectado.
Não inicia sozinho :: Se a pasta mudou de lugar, desmarque e marque "Iniciar com o Windows" no menu da bandeja.
Mudar os atalhos :: Use "Configurar atalhos" no menu da bandeja, ou aperte A no seletor.
"""

# ---------------------------------------------------------------- API do Windows
user32 = C.WinDLL("user32", use_last_error=True)
gdi32 = C.WinDLL("gdi32")
shell32 = C.WinDLL("shell32")
kernel32 = C.WinDLL("kernel32", use_last_error=True)
dwmapi = C.WinDLL("dwmapi")

WNDPROC = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
WINEVENTPROC = C.WINFUNCTYPE(None, W.HANDLE, W.DWORD, W.HWND, W.LONG, W.LONG, W.DWORD, W.DWORD)


class WNDCLASS(C.Structure):
    _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("cls_extra", C.c_int), ("wnd_extra", C.c_int),
                ("instance", W.HINSTANCE), ("icon", W.HICON), ("cursor", W.HANDLE), ("brush", W.HBRUSH),
                ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]


class NOTIFYICONDATA(C.Structure):
    _fields_ = [("size", W.DWORD), ("hwnd", W.HWND), ("id", W.UINT), ("flags", W.UINT), ("message", W.UINT),
                ("icon", W.HICON), ("tip", W.WCHAR * 128), ("state", W.DWORD), ("state_mask", W.DWORD),
                ("info", W.WCHAR * 256), ("version", W.UINT), ("info_title", W.WCHAR * 64),
                ("info_flags", W.DWORD), ("guid", C.c_byte * 16), ("balloon_icon", W.HICON)]


class CURSORINFO(C.Structure):
    _fields_ = [("size", W.DWORD), ("flags", W.DWORD), ("cursor", W.HANDLE), ("pos", W.POINT)]


class ICONINFO(C.Structure):
    _fields_ = [("is_icon", W.BOOL), ("x", W.DWORD), ("y", W.DWORD), ("mask", W.HBITMAP), ("color", W.HBITMAP)]


class MONITORINFO(C.Structure):
    _fields_ = [("size", W.DWORD), ("monitor", W.RECT), ("util", W.RECT), ("flags", W.DWORD)]


def _api(func, restype, *argtypes):
    func.restype, func.argtypes = restype, argtypes


_INT, _PTR = C.c_int, C.c_void_p
_api(user32.DefWindowProcW, C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_api(user32.CreateWindowExW, W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, _INT, _INT, _INT, _INT,
     W.HWND, W.HMENU, W.HINSTANCE, _PTR)
_api(user32.DestroyWindow, W.BOOL, W.HWND)
_api(user32.ShowWindow, W.BOOL, W.HWND, _INT)
_api(user32.FindWindowW, W.HWND, W.LPCWSTR, W.LPCWSTR)
_api(user32.PostMessageW, W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_api(user32.SetForegroundWindow, W.BOOL, W.HWND)
_api(user32.AllowSetForegroundWindow, W.BOOL, W.DWORD)
_api(user32.GetWindowThreadProcessId, W.DWORD, W.HWND, _PTR)
_api(user32.GetAncestor, W.HWND, W.HWND, W.UINT)
_api(user32.GetWindowLongW, W.LONG, W.HWND, _INT)
_api(user32.SetWindowLongW, W.LONG, W.HWND, _INT, W.LONG)
_api(user32.SetWindowDisplayAffinity, W.BOOL, W.HWND, W.DWORD)
_api(user32.SetTimer, C.c_size_t, W.HWND, C.c_size_t, W.UINT, _PTR)
_api(user32.KillTimer, W.BOOL, W.HWND, C.c_size_t)
_api(user32.UnregisterHotKey, W.BOOL, W.HWND, _INT)
_api(user32.GetKeyState, W.SHORT, _INT)
_api(user32.SendMessageW, C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_api(user32.RegisterHotKey, W.BOOL, W.HWND, _INT, W.UINT, W.UINT)
_api(user32.GetDC, W.HDC, W.HWND)
_api(user32.ReleaseDC, _INT, W.HWND, W.HDC)
_api(user32.UpdateLayeredWindow, W.BOOL, W.HWND, W.HDC, _PTR, _PTR, W.HDC, _PTR, W.DWORD, _PTR, W.DWORD)
_api(user32.GetIconInfo, W.BOOL, W.HANDLE, _PTR)
_api(user32.DrawIconEx, W.BOOL, W.HDC, _INT, _INT, W.HANDLE, _INT, _INT, W.UINT, W.HBRUSH, W.UINT)
_api(user32.CreateIcon, W.HICON, W.HINSTANCE, _INT, _INT, C.c_ubyte, C.c_ubyte, C.c_char_p, C.c_char_p)
_api(user32.CreatePopupMenu, W.HMENU)
_api(user32.AppendMenuW, W.BOOL, W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR)
_api(user32.TrackPopupMenu, _INT, W.HMENU, W.UINT, _INT, _INT, _INT, W.HWND, _PTR)
_api(user32.DestroyMenu, W.BOOL, W.HMENU)
_api(user32.SetWinEventHook, W.HANDLE, W.DWORD, W.DWORD, W.HMODULE, WINEVENTPROC, W.DWORD, W.DWORD, W.DWORD)
_api(user32.LoadCursorW, W.HANDLE, W.HINSTANCE, _PTR)
_api(user32.GetForegroundWindow, W.HWND)
_api(user32.GetClassNameW, _INT, W.HWND, W.LPWSTR, _INT)
_api(user32.GetAsyncKeyState, W.SHORT, _INT)
_api(user32.IsWindow, W.BOOL, W.HWND)
_api(user32.IsZoomed, W.BOOL, W.HWND)
_api(user32.IsHungAppWindow, W.BOOL, W.HWND)
_api(user32.GetWindowRect, W.BOOL, W.HWND, _PTR)
_api(user32.SetWindowPos, W.BOOL, W.HWND, W.HWND, _INT, _INT, _INT, _INT, W.UINT)
_api(user32.MonitorFromPoint, W.HMONITOR, W.POINT, W.DWORD)
_api(user32.GetMonitorInfoW, W.BOOL, W.HMONITOR, _PTR)
_api(dwmapi.DwmSetWindowAttribute, C.c_long, W.HWND, W.DWORD, _PTR, W.DWORD)
_api(dwmapi.DwmGetWindowAttribute, C.c_long, W.HWND, W.DWORD, _PTR, W.DWORD)
_api(kernel32.CreateMutexW, W.HANDLE, _PTR, W.BOOL, W.LPCWSTR)
_api(kernel32.OpenMutexW, W.HANDLE, W.DWORD, W.BOOL, W.LPCWSTR)
_api(kernel32.CloseHandle, W.BOOL, W.HANDLE)
_api(shell32.Shell_NotifyIconW, W.BOOL, W.DWORD, _PTR)
_api(gdi32.CreateCompatibleDC, W.HDC, W.HDC)
_api(gdi32.CreateCompatibleBitmap, W.HBITMAP, W.HDC, _INT, _INT)
_api(gdi32.SelectObject, W.HANDLE, W.HDC, W.HANDLE)
_api(gdi32.DeleteObject, W.BOOL, W.HANDLE)
_api(gdi32.DeleteDC, W.BOOL, W.HDC)
_api(gdi32.BitBlt, W.BOOL, W.HDC, _INT, _INT, _INT, _INT, W.HDC, _INT, _INT, W.DWORD)

WM_DESTROY, WM_CLOSE, WM_TIMER, WM_HOTKEY = 0x0002, 0x0010, 0x0113, 0x0312
WM_LBUTTONUP, WM_RBUTTONUP = 0x0202, 0x0205
WM_BANDEJA, WM_REGIAO, WM_ABRIR, WM_SAIR, WM_ATALHOS = 0x8001, 0x8002, 0x8003, 0x8004, 0x8005
CLASSE_CONTROLE, CLASSE_ESPELHO = "RegiaoMeetControle", "RegiaoMeetEspelho"


def tela_virtual():
    """(x, y, largura, altura) da área que cobre todos os monitores."""
    return tuple(user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))


def janela_comum(hwnd):
    """Falso para a área de trabalho, a barra de tarefas e janelas fechadas ou travadas."""
    classe = C.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, classe, 64)
    return classe.value not in ("", "Progman", "WorkerW", "Shell_TrayWnd") and not user32.IsHungAppWindow(hwnd)


def area_util(x, y):
    """(esquerda, topo, direita, base) do monitor nesse ponto, sem a barra de tarefas."""
    info = MONITORINFO(size=C.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromPoint(W.POINT(x, y), 2), C.byref(info))
    return info.util.left, info.util.top, info.util.right, info.util.bottom


def posicao_mouse():
    pos = W.POINT()
    user32.GetCursorPos(C.byref(pos))
    return pos.x, pos.y


def deixar_passar_cliques(hwnd):
    """O mouse ignora a janela, e ela nunca rouba o foco."""
    user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x20 | 0x08000000)


def ocultar_da_captura(janela):
    """Faz uma janela do Tk aparecer para você, mas não para quem assiste."""
    janela.title("")  # sem título, ela não aparece na lista de janelas do Meet
    janela.update_idletasks()
    hwnd = user32.GetAncestor(janela.winfo_id(), 2)
    user32.SetWindowDisplayAffinity(hwnd, 0x11)
    return hwnd


# ---------------------------------------------------------------- Iniciar com o Windows
CHAVE_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def inicia_com_windows():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHAVE_RUN) as chave:
            winreg.QueryValueEx(chave, "RegiaoMeet")
            return True
    except FileNotFoundError:
        return False


def definir_inicio_com_windows(ligar, arquivo=PROGRAMA):
    # CreateKeyEx porque, em um Windows recém-instalado, essa chave pode ainda não existir.
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, CHAVE_RUN, 0, winreg.KEY_SET_VALUE) as chave:
        if ligar:
            winreg.SetValueEx(chave, "RegiaoMeet", 0, winreg.REG_SZ, subprocess.list2cmdline(comando(arquivo)))
        elif inicia_com_windows():
            winreg.DeleteValue(chave, "RegiaoMeet")


def comando(arquivo, *opcoes):
    """Comando que abre o programa sem janela de terminal."""
    if EXE:
        return [str(arquivo), *opcoes]
    return [str(Path(sys.executable).with_name("pythonw.exe")), str(Path(arquivo).resolve()), *opcoes]


# ---------------------------------------------------------------- Instalar, remover e atualizar
CHAVE_REMOVER = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ScreenManager"
MUTEX = "RegiaoMeetUnico"


def perguntar(texto, **opcoes):
    raiz = tk.Tk()
    raiz.withdraw()
    raiz.attributes("-topmost", True)
    resposta = messagebox.askyesno(TITULO, texto, parent=raiz, **opcoes)
    raiz.destroy()
    return resposta


def fechar_aberto():
    """Pede para o programa aberto sair e espera ele terminar."""
    user32.PostMessageW(user32.FindWindowW(CLASSE_CONTROLE, None), WM_CLOSE, 0, 0)
    for _ in range(50):
        mutex = kernel32.OpenMutexW(0x100000, False, MUTEX)
        if not mutex:
            return
        kernel32.CloseHandle(mutex)
        time.sleep(0.1)


def instalar():
    if "WindowsApps" in sys.base_prefix:  # ele isola os arquivos e o registro, e o início automático não funciona
        return messagebox.showerror(TITULO, "O Python da Microsoft Store não serve para este programa.\n\n"
                                            "Instale o Python de python.org e abra este arquivo de novo.")
    if not perguntar(f"Instalar o {TITULO} {VERSAO} neste computador?\n\n"
                     "- Ele fica na bandeja, perto do relógio.\n"
                     f"- Ele se atualiza sozinho, baixando as versões novas de github.com/{REPOSITORIO}.\n"
                     "- Para remover: Configurações do Windows > Aplicativos."):
        return
    iniciar = perguntar("Abrir automaticamente quando o Windows iniciar?\n\n"
                        "Você pode mudar isso depois, no menu do ícone da bandeja.")
    fechar_aberto()
    trocar_programa(PROGRAMA.read_bytes())
    definir_inicio_com_windows(iniciar, INSTALADO)
    criar_atalho = ("$a = (New-Object -ComObject WScript.Shell).CreateShortcut($env:SM_ATALHO); "
                    "$a.TargetPath = $env:SM_PROGRAMA; $a.Arguments = $env:SM_ARQUIVO; $a.Save()")
    programa, *argumentos = comando(INSTALADO)
    subprocess.run(["powershell", "-NoProfile", "-Command", criar_atalho], creationflags=0x08000000, env={
        **os.environ, "SM_ATALHO": str(MENU_INICIAR), "SM_PROGRAMA": programa,
        "SM_ARQUIVO": subprocess.list2cmdline(argumentos)})
    subprocess.Popen(comando(INSTALADO))


def trocar_programa(novo):
    """Grava esta versão no lugar da instalada. Um .exe aberto não pode ser apagado, mas pode ser renomeado."""
    INSTALADO.parent.mkdir(parents=True, exist_ok=True)
    temporario = INSTALADO.with_suffix(".novo")
    temporario.write_bytes(novo)
    if INSTALADO.exists():
        INSTALADO.replace(INSTALADO.with_suffix(".antigo"))
    temporario.replace(INSTALADO)


def registrar_instalacao():
    """Faz o programa aparecer em Configurações > Aplicativos."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CHAVE_REMOVER) as chave:
        for nome, valor in {"DisplayName": TITULO, "DisplayVersion": VERSAO, "Publisher": REPOSITORIO.split("/")[0],
                            "DisplayIcon": comando(INSTALADO)[0],
                            "UninstallString": subprocess.list2cmdline(comando(INSTALADO, "--remover"))}.items():
            winreg.SetValueEx(chave, nome, 0, winreg.REG_SZ, valor)
        for nome in ("NoModify", "NoRepair"):
            winreg.SetValueEx(chave, nome, 0, winreg.REG_DWORD, 1)


def remover():
    if not perguntar(f"Remover o {TITULO} deste computador?"):
        return
    apagar_dados = perguntar("Apagar também suas regiões, layouts e atalhos?", default="no")
    fechar_aberto()
    definir_inicio_com_windows(False)
    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, CHAVE_REMOVER)
    MENU_INICIAR.unlink(missing_ok=True)
    INSTALADO.replace(Path(tempfile.gettempdir()) / INSTALADO.name)  # o .exe aberto não consegue se apagar
    shutil.rmtree(INSTALADO.parent, ignore_errors=True)
    if apagar_dados:
        shutil.rmtree(CONFIG.parent, ignore_errors=True)


def baixar_atualizacao():
    """Conteúdo da versão mais nova publicada no GitHub, ou None se esta já for a última."""
    def abrir(url):
        return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ScreenManager"}), timeout=60)

    def numeros(versao):
        return [int(n) for n in versao.lstrip("v").split(".")]

    with abrir(f"https://api.github.com/repos/{REPOSITORIO}/releases/latest") as resposta:
        publicada = json.load(resposta)
    if numeros(publicada["tag_name"]) <= numeros(VERSAO):
        return None
    arquivo = next(a for a in publicada["assets"] if a["name"] == INSTALADO.name)
    with abrir(arquivo["browser_download_url"]) as resposta:
        novo = resposta.read()
    if arquivo["digest"] != "sha256:" + hashlib.sha256(novo).hexdigest():
        raise ValueError("download incompleto ou alterado")
    if not EXE:
        compile(novo, INSTALADO.name, "exec")  # não troca por um arquivo que nem abriria
    return novo


def vigiar_atualizacoes(eventos):
    while True:
        time.sleep(60)
        try:
            novo = baixar_atualizacao()
            if novo:
                return eventos.put(("atualizar", novo))
        except Exception:
            pass  # sem internet ou publicação incompleta: tenta de novo mais tarde
        time.sleep(6 * 60 * 60)


# ---------------------------------------------------------------- Bandeja, atalho e espelho
class Nativo(threading.Thread):
    """Thread com o ícone da bandeja, o atalho global e a janela que o Meet compartilha."""

    def __init__(self, eventos, atalhos):
        super().__init__(daemon=True)
        self.atalhos = atalhos
        self.ocupados = set()   # nomes dos atalhos que outro programa já usa
        self.eventos = eventos  # fila de avisos para a interface
        self.regiao = None      # (x, y, largura, altura) ou None
        self.hwnd = self.espelho = self.memoria = self.bitmap = None
        self.tamanho = None
        self.pronto = threading.Event()

    def compartilhar(self, regiao):
        self.regiao = regiao
        user32.PostMessageW(self.hwnd, WM_REGIAO, 0, 0)

    def definir_atalhos(self, atalhos):
        """Passa a usar estes atalhos; None desliga todos até a próxima chamada."""
        self.atalhos = atalhos or self.atalhos
        user32.SendMessageW(self.hwnd, WM_ATALHOS, bool(atalhos), 0)

    def sair(self):
        user32.PostMessageW(self.hwnd, WM_SAIR, 0, 0)
        self.join(2)

    def run(self):
        self._proc = WNDPROC(self._mensagem)  # precisa continuar referenciado
        for nome in (CLASSE_CONTROLE, CLASSE_ESPELHO):
            user32.RegisterClassW(C.byref(WNDCLASS(proc=self._proc, name=nome)))
        self.barra_recriada = user32.RegisterWindowMessageW("TaskbarCreated")
        self.hwnd = user32.CreateWindowExW(0, CLASSE_CONTROLE, None, 0, 0, 0, 0, 0, None, None, None, None)
        self.icone = self._criar_icone()
        self._bandeja(0)
        self._registrar_atalhos()
        if self.ocupados:
            lista = ", ".join(self.atalhos[nome] for nome in sorted(self.ocupados))
            self._bandeja(1, f"Atalhos já usados por outro programa: {lista}. Troque em Configurar atalhos.")
        # Avisa quando o usuário começa (0x0A) e termina (0x0B) de arrastar qualquer janela.
        self._arraste = WINEVENTPROC(self._janela_arrastada)
        self._cursores_redimensionar = {user32.LoadCursorW(None, i) for i in range(32642, 32646)}
        user32.SetWinEventHook(0x0A, 0x0B, None, self._arraste, 0, 0, 2)
        self.pronto.set()
        msg = W.MSG()
        while user32.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            user32.DispatchMessageW(C.byref(msg))

    def _janela_arrastada(self, _hook, evento, hwnd, _objeto, _filho, _thread, _hora):
        if evento == 0x0B:
            shift = user32.GetAsyncKeyState(0x10) < 0
            self.eventos.put(("fim_arraste", hwnd, *posicao_mouse(), shift))
            return
        cursor = CURSORINFO(size=C.sizeof(CURSORINFO))
        user32.GetCursorInfo(C.byref(cursor))
        if cursor.cursor not in self._cursores_redimensionar:  # está movendo, não redimensionando
            self.eventos.put(("inicio_arraste", hwnd))

    def _mensagem(self, hwnd, msg, wparam, lparam):
        if hwnd == self.hwnd and hwnd:
            if msg == WM_TIMER:
                self._copiar_quadro()
                return 0
            if msg == WM_HOTKEY and wparam == 2:
                self.eventos.put(("fixar", user32.GetForegroundWindow()))
                return 0
            if msg == WM_HOTKEY and wparam > 10:
                self.eventos.put(("encaixar", user32.GetForegroundWindow(), wparam - 11))
                return 0
            if msg in (WM_HOTKEY, WM_ABRIR) or (msg == WM_BANDEJA and lparam == WM_LBUTTONUP):
                self.eventos.put(("abrir",))
                return 0
            if msg == WM_BANDEJA and lparam == WM_RBUTTONUP:
                self._menu()
                return 0
            if msg == WM_ATALHOS:
                self._registrar_atalhos(ligar=wparam)
                self._bandeja(1)
                return 0
            if msg == WM_REGIAO:
                self._atualizar_espelho()
                return 0
            if msg == self.barra_recriada:
                self._bandeja(0)
                return 0
            if msg == WM_CLOSE:
                self.eventos.put(("sair",))
                return 0
            if msg == WM_SAIR:
                self.regiao = None
                self._atualizar_espelho()
                self._bandeja(2)
                user32.PostQuitMessage(0)
                return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # --- bandeja
    @staticmethod
    def _criar_icone():
        """Desenha uma tela cinza com uma região verde no meio (32x32)."""
        def pixel(x, y):
            if 10 <= x < 22 and 9 <= y < 23:
                return b"\x5e\xc5\x22\xff"
            if 1 <= x < 31 and 5 <= y < 27:
                return b"\x55\x41\x33\xff" if 3 <= x < 29 and 7 <= y < 25 else b"\xf0\xe8\xe2\xff"
            return b"\0\0\0\0"
        cores = b"".join(pixel(x, y) for y in range(32) for x in range(32))
        return user32.CreateIcon(None, 32, 32, 1, 32, b"\0" * 128, cores)

    def _bandeja(self, acao, aviso=""):
        """acao: 0 = adicionar, 1 = alterar, 2 = remover."""
        dados = NOTIFYICONDATA(hwnd=self.hwnd, id=1, flags=0x7 | (0x10 if aviso else 0), message=WM_BANDEJA,
                               icon=self.icone, tip=f"{TITULO} ({self.atalhos['abrir']})", info=aviso, info_title=TITULO)
        dados.size = C.sizeof(dados)
        shell32.Shell_NotifyIconW(acao, C.byref(dados))

    def _registrar_atalhos(self, ligar=True):
        a = self.atalhos
        todos = [(1, "abrir", a["abrir"]), (2, "fixar", a["fixar"])]
        todos += [(10 + n, "encaixar", f"{a['encaixar']}+{n}") for n in range(1, 10)]
        for numero, *_ in todos:
            user32.UnregisterHotKey(self.hwnd, numero)
        if ligar:
            self.ocupados = {nome for numero, nome, atalho in todos if not self._registrar_atalho(numero, atalho)}

    def _registrar_atalho(self, numero, atalho):
        *mods, tecla = atalho.upper().split("+")
        bits = sum({"ALT": 1, "CTRL": 2, "SHIFT": 4, "WIN": 8}[m] for m in mods)
        codigo = 0x6F + int(tecla[1:]) if len(tecla) > 1 else ord(tecla)  # F1..F24 ou letra/número
        return user32.RegisterHotKey(self.hwnd, numero, bits | 0x4000, codigo)

    def _menu(self):
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, 0, 1, f"Escolher região\t{self.atalhos['abrir']}")
        user32.AppendMenuW(menu, 0 if self.regiao else 1, 2, "Parar de compartilhar")
        user32.AppendMenuW(menu, 0x800, 0, None)
        user32.AppendMenuW(menu, 8 if inicia_com_windows() else 0, 3, "Iniciar com o Windows")
        user32.AppendMenuW(menu, 0, 6, "Configurar atalhos")
        user32.AppendMenuW(menu, 0, 5, "Manual de instruções")
        user32.AppendMenuW(menu, 0, 7, f"Procurar atualização\tversão {VERSAO}")
        user32.AppendMenuW(menu, 0, 4, "Sair")
        x, y = posicao_mouse()
        user32.SetForegroundWindow(self.hwnd)  # sem isso o menu não fecha ao clicar fora
        escolha = user32.TrackPopupMenu(menu, 0x100, x, y, 0, self.hwnd, None)
        user32.DestroyMenu(menu)
        if escolha == 3:
            definir_inicio_com_windows(not inicia_com_windows())
        elif escolha:
            self.eventos.put(({1: "abrir", 2: "parar", 4: "sair", 5: "abrir_manual", 6: "abrir_atalhos",
                               7: "procurar_atualizacao"}[escolha],))

    # --- espelho
    def _atualizar_espelho(self):
        if self.regiao and not self.espelho:
            # Janela em camadas, sem botão na barra de tarefas e que não rouba o foco.
            self.espelho = user32.CreateWindowExW(0x80000 | 0x80 | 0x08000000, CLASSE_ESPELHO, TITULO, 0x80000000,
                                                  0, 0, 0, 0, None, None, None, None)
            self._copiar_quadro()
            user32.ShowWindow(self.espelho, 4)
            user32.SetTimer(self.hwnd, 1, 1000 // QUADROS_POR_SEGUNDO, None)
        elif not self.regiao and self.espelho:
            user32.KillTimer(self.hwnd, 1)
            user32.DestroyWindow(self.espelho)
            gdi32.DeleteDC(self.memoria)
            gdi32.DeleteObject(self.bitmap)
            self.espelho = self.memoria = self.bitmap = self.tamanho = None

    def _copiar_quadro(self):
        regiao = self.regiao
        if not regiao or not self.espelho:
            return
        x, y, larg, alt = regiao
        tela = user32.GetDC(None)
        if self.tamanho != (larg, alt):
            self.memoria = self.memoria or gdi32.CreateCompatibleDC(tela)
            novo = gdi32.CreateCompatibleBitmap(tela, larg, alt)
            gdi32.SelectObject(self.memoria, novo)
            if self.bitmap:
                gdi32.DeleteObject(self.bitmap)
            self.bitmap, self.tamanho = novo, (larg, alt)
        gdi32.BitBlt(self.memoria, 0, 0, larg, alt, tela, x, y, 0x00CC0020)
        self._desenhar_cursor(x, y)
        # Fora da tela: você não vê a janela, mas o Meet continua capturando.
        vx, vy, vlarg, _ = tela_virtual()
        user32.UpdateLayeredWindow(self.espelho, tela, C.byref(W.POINT(vx + vlarg + 100, vy)),
                                   C.byref(W.SIZE(larg, alt)), self.memoria, C.byref(W.POINT(0, 0)), 0, None, 4)
        user32.ReleaseDC(None, tela)

    def _desenhar_cursor(self, x, y):
        info = CURSORINFO(size=C.sizeof(CURSORINFO))
        if not user32.GetCursorInfo(C.byref(info)) or info.flags != 1:
            return
        icone = ICONINFO()
        if user32.GetIconInfo(info.cursor, C.byref(icone)):
            user32.DrawIconEx(self.memoria, info.pos.x - x - icone.x, info.pos.y - y - icone.y,
                              info.cursor, 0, 0, 0, None, 3)
            for bitmap in (icone.mask, icone.color):
                if bitmap:
                    gdi32.DeleteObject(bitmap)


# ---------------------------------------------------------------- Interface
class App:
    def __init__(self):
        self.regioes, self.atual, self.layouts = [], 0, dict(LAYOUTS)
        self.atalhos = dict(ATALHOS)
        pasta_antiga = CONFIG.parent.with_name("RegiaoMeet")  # nome anterior do programa
        if pasta_antiga.exists() and not CONFIG.parent.exists():
            pasta_antiga.rename(CONFIG.parent)
        primeira_vez = not CONFIG.exists()
        if not primeira_vez:
            dados = json.loads(CONFIG.read_text("utf-8"))
            self.regioes, self.atual = [tuple(r) for r in dados["regioes"]], dados["atual"]
            self.layouts.update(dados.get("layouts", {}))
            self.atalhos.update(dados.get("atalhos", {}))
        atualizado = not primeira_vez and dados.get("versao", VERSAO) != VERSAO
        self.salvar()

        self.raiz = tk.Tk()
        self.raiz.withdraw()
        self.seletor = self.moldura = None
        self.arrastada = self.zonas = None  # janela sendo arrastada e as zonas mostradas com Shift
        self.desfazer = []
        self.manual = self.config_atalhos = self.capturando = None
        self.fixadas = set()
        self.encerrado = self.reiniciar = False
        self.eventos = queue.Queue()
        self.nativo = Nativo(self.eventos, self.atalhos)
        self.nativo.start()
        self.nativo.pronto.wait()
        if atualizado:
            self.nativo._bandeja(1, f"Atualizado para a versão {VERSAO}.")
        if primeira_vez:
            self.abrir()
        self.verificar_eventos()

    def salvar(self):
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        temporario = CONFIG.with_suffix(".tmp")  # assim uma queda de energia não corrompe o arquivo
        temporario.write_text(json.dumps({"regioes": self.regioes, "atual": self.atual, "layouts": self.layouts,
                                          "atalhos": self.atalhos, "versao": VERSAO}), "utf-8")
        temporario.replace(CONFIG)

    def verificar_eventos(self):
        while not self.eventos.empty():
            nome, *dados = self.eventos.get()
            getattr(self, nome)(*dados)
            if self.encerrado:
                return
        if self.arrastada:
            self.atualizar_zonas()
        self.raiz.after(20 if self.arrastada else 50, self.verificar_eventos)

    def avisar(self, texto):
        self.nativo._bandeja(1, texto)

    def procurar_atualizacao(self):
        if PROGRAMA != INSTALADO.resolve():
            return self.avisar("Esta cópia roda direto da pasta do código e não se atualiza sozinha.")
        self.avisar("Procurando atualização...")

        def procurar():
            try:
                novo = baixar_atualizacao()
                self.eventos.put(("atualizar", novo, True) if novo else
                                 ("avisar", f"Você já tem a versão mais nova ({VERSAO})."))
            except Exception:
                self.eventos.put(("avisar", "Não consegui procurar. Verifique a internet e tente de novo."))
        threading.Thread(target=procurar, daemon=True).start()

    def atualizar(self, novo, pedida=False):
        """Troca o programa pela versão nova e reabre, mas nunca no meio do uso."""
        if self.nativo.regiao or self.seletor or self.fixadas or self.arrastada or self.config_atalhos:
            if pedida:
                self.avisar("Versão nova baixada. Ela será instalada quando você parar de compartilhar a tela, "
                            "soltar as janelas fixadas e fechar as janelas do programa.")
            return self.raiz.after(60_000, self.atualizar, novo)
        trocar_programa(novo)
        self.reiniciar = True
        self.sair()

    # --- manter no topo
    def fixar(self, hwnd, ligar=None):
        """Liga ou desliga o "sempre no topo"; sem `ligar`, alterna."""
        if not janela_comum(hwnd):
            return
        if ligar is None:
            ligar = not user32.GetWindowLongW(hwnd, -20) & 8
        if not user32.SetWindowPos(hwnd, -1 if ligar else -2, 0, 0, 0, 0, 0x13):
            return self.nativo._bandeja(1, "Não consegui fixar esta janela. Ela deve estar aberta como administrador.")
        (self.fixadas.add if ligar else self.fixadas.discard)(hwnd)
        borda = C.c_uint(int(COR[5:7] + COR[3:5] + COR[1:3], 16) if ligar else 0xFFFFFFFF)  # 0xFF...: cor padrão
        dwmapi.DwmSetWindowAttribute(hwnd, 34, C.byref(borda), 4)

    # --- manual
    def abrir_manual(self):
        self.fechar()
        if self.manual and self.manual.winfo_exists():
            self.manual.deiconify()
        else:
            self.manual = m = tk.Toplevel(self.raiz, bg="white")
            m.title("Manual de instruções")
            m.geometry("+80+40")
            m.bind("<Escape>", lambda e: m.destroy())
            barra = tk.Scrollbar(m)
            barra.pack(side="right", fill="y")
            texto = tk.Text(m, width=100, height=26, wrap="word", font=("Segoe UI", 11), bg="white", fg="#1e293b",
                            padx=28, pady=12, bd=0, spacing1=3, spacing3=3, yscrollcommand=barra.set)
            texto.pack(fill="both", expand=True)
            barra["command"] = texto.yview
            coluna = round(m.winfo_fpixels("165p"))
            texto.tag_configure("titulo", font=("Segoe UI", 14, "bold"), foreground="#15803d", spacing1=10)
            texto.tag_configure("linha", tabs=coluna, lmargin2=coluna)
            texto.tag_configure("tecla", font=("Segoe UI", 11, "bold"))
            for linha in MANUAL.format(titulo=TITULO, **self.atalhos).strip().splitlines():
                tecla, separador, explicacao = linha.partition(" :: ")
                if linha.startswith("# "):
                    texto.insert("end", linha[2:] + "\n", "titulo")
                elif separador:
                    texto.insert("end", tecla, ("linha", "tecla"), f"\t{explicacao}\n", "linha")
                else:
                    texto.insert("end", linha + "\n")
            texto["state"] = "disabled"
        self.manual.lift()
        self.manual.focus_force()

    # --- configurar atalhos
    def abrir_atalhos(self):
        self.fechar()
        if not self.config_atalhos:
            self.config_atalhos = m = tk.Toplevel(self.raiz, bg="white", padx=28, pady=20)
            m.title("Configurar atalhos")
            m.geometry("+80+40")
            m.resizable(False, False)
            fonte, estilo = ("Segoe UI", 11), {"bg": "white", "fg": "#1e293b", "anchor": "w", "justify": "left"}
            tk.Label(m, text="Clique em um atalho e aperte a nova combinação.", font=fonte, **estilo).grid(
                columnspan=2, sticky="w", pady=(0, 12))
            self.botoes = {}
            for linha, (nome, descricao) in enumerate({
                    "abrir": "Abrir o seletor de regiões",
                    "fixar": "Manter a janela ativa no topo",
                    "encaixar": "Encaixar a janela ativa em uma região"}.items(), 1):
                tk.Label(m, text=descricao, font=fonte, **estilo).grid(row=linha, column=0, sticky="w", padx=(0, 24))
                self.botoes[nome] = tk.Button(m, width=26, font=(*fonte, "bold"), command=lambda n=nome: self.capturar(n))
                self.botoes[nome].grid(row=linha, column=1, pady=4)
            self.recado = tk.Label(m, font=fonte, height=2, wraplength=m.winfo_fpixels("400p"), **estilo)
            self.recado.grid(row=4, columnspan=2, sticky="w", pady=(10, 6))
            tk.Button(m, text="Restaurar padrão", font=fonte, command=lambda: self.trocar_atalhos(dict(ATALHOS))).grid(
                row=5, column=1, sticky="e")
            m.bind("<KeyPress>", self.tecla_atalho)
            m.bind("<FocusOut>", lambda e: m.after_idle(self.perdeu_foco))
            m.protocol("WM_DELETE_WINDOW", self.fechar_atalhos)
            self.mostrar_atalhos()
        self.config_atalhos.deiconify()
        self.config_atalhos.lift()
        self.config_atalhos.focus_force()

    def fechar_atalhos(self):
        self.cancelar_captura()
        self.config_atalhos.destroy()
        self.config_atalhos = None

    def mostrar_atalhos(self, recado="", erro=False):
        for nome, botao in self.botoes.items():
            botao["text"] = self.atalhos[nome] + (" + número" if nome == "encaixar" else "")
        self.recado.config(text=recado, fg="#b91c1c" if erro else "#15803d")

    def capturar(self, nome):
        self.cancelar_captura()
        self.capturando = nome
        self.nativo.definir_atalhos(None)  # senão o atalho atual dispararia em vez de chegar aqui
        self.botoes[nome]["text"] = "Aperte as teclas..."
        self.recado.config(fg="#1e293b", text=(
            ("Termine com um número de 1 a 9. " if nome == "encaixar" else "")
            + "Se nada acontecer ao apertar, a combinação já é de outro programa. Esc cancela."))
        self.config_atalhos.focus_force()

    def cancelar_captura(self):
        if self.capturando:
            self.capturando = None
            self.nativo.definir_atalhos(self.atalhos)
            self.mostrar_atalhos()

    def perdeu_foco(self):
        if self.capturando and not self.config_atalhos.focus_displayof():
            self.cancelar_captura()

    def tecla_atalho(self, e):
        if e.keysym == "Escape":
            return self.cancelar_captura() if self.capturando else self.fechar_atalhos()
        funcao = 0x70 <= e.keycode <= 0x87
        if not self.capturando or not (funcao or 0x30 <= e.keycode <= 0x39 or 0x41 <= e.keycode <= 0x5A):
            return  # ainda só Ctrl, Alt, Shift ou Win
        teclas = {"Win": (0x5B, 0x5C), "Ctrl": (0x11,), "Alt": (0x12,), "Shift": (0x10,)}
        mods = [nome for nome, codigos in teclas.items() if any(user32.GetKeyState(c) < 0 for c in codigos)]
        tecla = f"F{e.keycode - 0x6F}" if funcao else chr(e.keycode)
        if not mods or (not funcao and mods in (["Ctrl"], ["Shift"])):
            self.recado.config(fg="#b91c1c", text="Use Alt, Win ou Ctrl+Shift na combinação, para não atrapalhar "
                                                  "a digitação nem atalhos comuns, como Ctrl+C.")
        elif self.capturando == "encaixar" and tecla not in "123456789":
            self.recado.config(fg="#b91c1c", text="Este atalho precisa terminar com um número de 1 a 9.")
        else:
            novo = "+".join(mods if self.capturando == "encaixar" else [*mods, tecla])
            self.trocar_atalhos({**self.atalhos, self.capturando: novo}, self.capturando)
        return "break"

    def trocar_atalhos(self, novos, editado=None):
        self.capturando = None
        antes = self.nativo.ocupados
        self.nativo.definir_atalhos(novos)
        if self.nativo.ocupados - antes or editado in self.nativo.ocupados:
            self.nativo.definir_atalhos(self.atalhos)
            return self.mostrar_atalhos("Essa combinação já é usada por outra função ou outro programa. "
                                        "O atalho anterior foi mantido.", erro=True)
        self.atalhos = novos
        self.salvar()
        if self.manual and self.manual.winfo_exists():
            self.manual.destroy()  # reabre já com os atalhos novos
        self.mostrar_atalhos("Pronto, já está valendo.")

    # --- encaixar janelas
    def inicio_arraste(self, hwnd):
        self.arrastada = hwnd

    def fim_arraste(self, hwnd, x, y, shift):
        if self.arrastada and (shift or self.zonas):
            indice = self.regiao_em(x, y)
            if indice is not None:
                self.encaixar(hwnd, indice)
        self.arrastada = None
        self.esconder_zonas()

    def encaixar(self, hwnd, indice):
        if indice not in self.visiveis() or not janela_comum(hwnd):
            return
        x, y, larg, alt = self.regioes[indice]
        if user32.IsZoomed(hwnd):
            user32.ShowWindow(hwnd, 9)
        redimensiona = user32.GetWindowLongW(hwnd, -16) & 0x40000
        for _ in range(2):  # a segunda vez corrige o tamanho ao trocar para um monitor com outra escala
            # As janelas têm bordas invisíveis; compensa para a parte visível preencher a região.
            fora, visivel = W.RECT(), W.RECT()
            user32.GetWindowRect(hwnd, C.byref(fora))
            if dwmapi.DwmGetWindowAttribute(hwnd, 9, C.byref(visivel), C.sizeof(visivel)):
                visivel = fora
            e, t = visivel.left - fora.left, visivel.top - fora.top
            d, b = fora.right - visivel.right, fora.bottom - visivel.bottom
            user32.SetWindowPos(hwnd, None, x - e, y - t, larg + e + d, alt + t + b, 0x14 | (0 if redimensiona else 1))

    def atualizar_zonas(self):
        if not user32.IsWindow(self.arrastada):
            self.arrastada = None
        if not self.arrastada or user32.GetAsyncKeyState(0x10) >= 0 or not self.visiveis():
            return self.esconder_zonas()
        if not self.zonas:
            vx, vy, larg, alt = tela_virtual()
            self.zonas = z = tk.Toplevel(self.raiz)
            z.overrideredirect(True)
            z.attributes("-topmost", True, "-alpha", 0.5, "-transparentcolor", "#010203")
            z.geometry(f"{larg}x{alt}+{vx}+{vy}")
            z.tela = tk.Canvas(z, bg="#010203", highlightthickness=0)
            z.tela.pack(fill="both", expand=True)
            z.marcada = -1
            deixar_passar_cliques(ocultar_da_captura(z))
        marcada = self.regiao_em(*posicao_mouse())
        if marcada != self.zonas.marcada:
            self.zonas.marcada = marcada
            self.pintar(self.zonas.tela, marcada, "#334155")

    def esconder_zonas(self):
        if self.zonas:
            self.zonas.destroy()
            self.zonas = None

    # --- compartilhamento
    def compartilhar(self, indice):
        if indice not in self.visiveis():
            return
        self.atual = indice
        self.salvar()
        self.fechar()
        self.nativo.compartilhar(self.regioes[indice])
        self.mostrar_moldura(self.regioes[indice])

    def parar(self):
        self.fechar()
        self.nativo.compartilhar(None)
        self.mostrar_moldura(None)

    def sair(self):
        for hwnd in list(self.fixadas):
            self.fixar(hwnd, False)
        self.encerrado = True
        self.nativo.sair()
        self.raiz.destroy()

    def mostrar_moldura(self, regiao):
        if self.moldura:
            self.moldura.destroy()
            self.moldura = None
        if regiao:
            x, y, larg, alt = regiao
            self.moldura = m = tk.Toplevel(self.raiz, bg="#010203", highlightthickness=3,
                                           highlightbackground=COR, highlightcolor=COR)
            m.overrideredirect(True)
            m.attributes("-topmost", True, "-transparentcolor", "#010203")
            m.geometry(f"{larg}x{alt}+{x}+{y}")
            deixar_passar_cliques(ocultar_da_captura(m))

    # --- seletor
    def visiveis(self):
        """Índices das regiões que cabem nos monitores conectados agora."""
        vx, vy, vl, va = tela_virtual()
        return [i for i, (x, y, l, a) in enumerate(self.regioes)
                if x >= vx and y >= vy and x + l <= vx + vl and y + a <= vy + va]

    def abrir(self):
        if self.seletor:
            return self.fechar()  # apertar o atalho de novo fecha
        self.vx, self.vy, larg, alt = tela_virtual()
        self.inicio = self.borda = None
        if self.atual not in self.visiveis():  # ex.: o ultrawide foi desconectado
            self.atual = next(iter(self.visiveis()), 0)
        self.seletor = s = tk.Toplevel(self.raiz)
        s.overrideredirect(True)
        s.attributes("-topmost", True, "-alpha", 0.7)
        s.geometry(f"{larg}x{alt}+{self.vx}+{self.vy}")
        self.tela = tk.Canvas(s, bg="#0f172a", highlightthickness=0, cursor="crosshair")
        self.tela.pack(fill="both", expand=True)
        ocultar_da_captura(s)

        s.bind("<Escape>", lambda e: self.fechar())
        s.bind("<Return>", lambda e: self.compartilhar(self.atual))
        s.bind("<Delete>", lambda e: self.apagar(self.atual))
        s.bind("<Key>", self.tecla)
        s.bind("<Control-z>", lambda e: self.desfazer and self.mudar(*self.desfazer.pop(), guardar=False))
        self.tela.bind("<Motion>", self.passar_mouse)
        self.tela.bind("<Button-1>", self.apertar)
        self.tela.bind("<B1-Motion>", self.arrastar)
        self.tela.bind("<ButtonRelease-1>", self.soltar)
        self.tela.bind("<Button-3>", lambda e: self.apagar(self.regiao_em(e.x + self.vx, e.y + self.vy)))
        self.desenhar()
        s.focus_force()

    def fechar(self):
        if self.seletor:
            if self.borda:  # fechou no meio de um ajuste: descarta
                self.regioes = self.antes
            self.seletor.destroy()
            self.seletor = None

    def pintar(self, tela, marcada, fundo=""):
        tela.delete("all")
        vx, vy, *_ = tela_virtual()
        for i in sorted(self.visiveis(), key=lambda i: -self.regioes[i][2] * self.regioes[i][3]):
            x, y, l, a = self.regioes[i]
            x, y = x - vx, y - vy
            tela.create_rectangle(x + 3, y + 3, x + l - 3, y + a - 3, width=6 if i == marcada else 2,
                                  outline=COR if i == marcada else "white", fill="#14532d" if i == marcada else fundo)
            tela.create_text(x + l / 2, y + a / 2, text=str(i + 1), fill="white", font=("Segoe UI", 60, "bold"))
            tela.create_text(x + l / 2, y + a / 2 + 75, text=f"{l} x {a}", fill="white", font=("Segoe UI", 14))

    def desenhar(self, aviso=""):
        self.pintar(self.tela, self.atual)
        ajuda = ("Enter: compartilhar a verde   |   1-9 ou clique: compartilhar outra   |   "
                 + ("P: parar   |   " if self.nativo.regiao else "") + "M: manual   |   A: atalhos   |   Esc: fechar\n"
                 "Arraste: criar   |   Arraste uma borda: ajustar   |   Botão direito: apagar   |   Ctrl+Z: desfazer\n"
                 "F1 a F9: usar layout   |   Ctrl+F1 a F9: salvar estas regiões como layout")
        if aviso:
            ajuda += f"\n\n{aviso}"
        self.tela.create_text(user32.GetSystemMetrics(0) / 2 - self.vx, 20 - self.vy, text=ajuda, justify="center",
                              anchor="n", fill="white", font=("Segoe UI", 13, "bold"))

    def regiao_em(self, x, y):
        """A menor região sob o ponto da tela, para dar para escolher regiões sobrepostas."""
        dentro = [i for i in self.visiveis() if self.regioes[i][0] <= x < self.regioes[i][0] + self.regioes[i][2]
                  and self.regioes[i][1] <= y < self.regioes[i][1] + self.regioes[i][3]]
        return min(dentro, key=lambda i: self.regioes[i][2] * self.regioes[i][3], default=None)

    def mudar(self, regioes, atual, guardar=True):
        if guardar:
            self.desfazer.append((self.regioes, self.atual))
        self.regioes, self.atual = regioes, atual
        self.salvar()
        self.desenhar()

    def separar_por_monitor(self):
        """Área útil do monitor onde está o mouse, as regiões dele e as dos outros monitores."""
        area = esq, topo, dir_, base = area_util(*posicao_mouse())
        aqui = [r for r in self.regioes if esq <= r[0] + r[2] / 2 < dir_ and topo <= r[1] + r[3] / 2 < base]
        return area, aqui, [r for r in self.regioes if r not in aqui]

    def aplicar_layout(self, tecla):
        """Troca as regiões do monitor onde está o mouse pelas zonas do layout."""
        if tecla not in self.layouts:
            return self.desenhar(f"{tecla} ainda está vazio. Use Ctrl+{tecla} para salvar um layout nele.")
        (esq, topo, dir_, base), _, outras = self.separar_por_monitor()
        novas = []
        for x0, y0, x1, y1 in self.layouts[tecla]:
            x0, x1 = (esq + round((dir_ - esq) * p / 100) for p in (x0, x1))
            y0, y1 = (topo + round((base - topo) * p / 100) for p in (y0, y1))
            novas.append((x0, y0, x1 - x0, y1 - y0))
        self.mudar(outras + novas, len(outras))

    def salvar_layout(self, tecla):
        """Guarda as regiões do monitor onde está o mouse, em % para servir em qualquer tela."""
        (esq, topo, dir_, base), aqui, _ = self.separar_por_monitor()
        if not aqui:
            return self.desenhar("Crie pelo menos uma região antes de salvar.")
        larg, alt = (dir_ - esq) / 100, (base - topo) / 100
        self.layouts[tecla] = [((x - esq) / larg, (y - topo) / alt, (x + l - esq) / larg, (y + a - topo) / alt)
                               for x, y, l, a in aqui]
        self.salvar()
        self.desenhar(f"Layout salvo em {tecla}")

    # --- ajustar bordas
    def borda_em(self, x, y):
        """(eixo, posição) da borda de região perto do mouse; eixo 0 = vertical, 1 = horizontal."""
        ponto = x + self.vx, y + self.vy
        for r in (self.regioes[i] for i in self.visiveis()):
            for eixo in (0, 1):
                if r[1 - eixo] <= ponto[1 - eixo] <= r[1 - eixo] + r[3 - eixo]:
                    for borda in (r[eixo], r[eixo] + r[eixo + 2]):
                        if abs(borda - ponto[eixo]) <= 8:
                            return eixo, borda
        return None

    def passar_mouse(self, e):
        borda = self.borda_em(e.x, e.y)
        self.tela["cursor"] = ("sb_h_double_arrow", "sb_v_double_arrow")[borda[0]] if borda else "crosshair"

    def apertar(self, e):
        self.clique, self.inicio = (e.x, e.y), self.ima(e.x, e.y)
        self.borda, self.antes = self.borda_em(e.x, e.y), self.regioes

    def mover_borda(self, e):
        """Move a borda em todas as regiões que a compartilham, sem deixar nenhuma menor que 100 px."""
        if self.regioes is self.antes and max(abs(e.x - self.clique[0]), abs(e.y - self.clique[1])) < 5:
            return  # ainda pode ser só um clique
        self.regioes = self.antes  # recalcula sempre a partir do original
        eixo, de = self.borda
        para = self.ima(e.x, e.y, ignorar=de)[eixo] + (self.vx, self.vy)[eixo]
        para = max([para] + [r[eixo] + 100 for r in self.antes if r[eixo] + r[eixo + 2] == de])
        para = min([para] + [r[eixo] + r[eixo + 2] - 100 for r in self.antes if r[eixo] == de])
        novas = []
        for r in self.antes:
            r, fim = list(r), r[eixo] + r[eixo + 2]
            if r[eixo] == de:
                r[eixo], r[eixo + 2] = para, fim - para
            elif fim == de:
                r[eixo + 2] = para - r[eixo]
            novas.append(tuple(r))
        self.regioes = novas
        self.desenhar()

    def ima(self, x, y, ignorar=None):
        """Gruda o ponto nas bordas próximas da tela e das outras regiões."""
        esq, topo, dir_, base = area_util(x + self.vx, y + self.vy)
        xs, ys = [esq, dir_], [topo, base]
        for i in self.visiveis():
            rx, ry, l, a = self.regioes[i]
            xs += [rx, rx + l]
            ys += [ry, ry + a]
        perto_x = min((b - self.vx for b in xs if b != ignorar), key=lambda b: abs(b - x), default=x)
        perto_y = min((b - self.vy for b in ys if b != ignorar), key=lambda b: abs(b - y), default=y)
        return perto_x if abs(perto_x - x) <= 15 else x, perto_y if abs(perto_y - y) <= 15 else y

    def retangulo(self, e):
        (x0, y0), (x1, y1) = self.inicio, self.ima(e.x, e.y)
        return min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)

    def arrastar(self, e):
        if not self.inicio:
            return
        if self.borda:
            return self.mover_borda(e)
        x, y, l, a = self.retangulo(e)
        self.tela.delete("nova")
        self.tela.create_rectangle(x, y, x + l, y + a, outline=COR, width=3, dash=(8, 4), tags="nova")
        self.tela.create_text(x + l / 2, y + a / 2, text=f"{l} x {a}", fill="white", font=("Segoe UI", 18), tags="nova")

    def soltar(self, e):
        if not self.inicio:
            return
        x, y, l, a = self.retangulo(e)
        self.inicio = self.borda = None
        if self.regioes is not self.antes:  # ajustou uma borda
            novas, self.regioes = self.regioes, self.antes
            return self.mudar(novas, self.atual)
        if l > 100 and a > 100:  # arrastou: cria e deixa marcada
            return self.mudar(self.regioes + [(x + self.vx, y + self.vy, l, a)], len(self.regioes))
        elif l < 10 and a < 10:  # clicou: compartilha
            indice = self.regiao_em(e.x + self.vx, e.y + self.vy)
            if indice is not None:
                return self.compartilhar(indice)
        self.desenhar()

    def apagar(self, indice):
        if indice in self.visiveis():
            restantes = self.regioes[:indice] + self.regioes[indice + 1:]
            recuar = self.atual > indice or self.atual == len(restantes)
            self.mudar(restantes, max(0, self.atual - recuar))

    def tecla(self, e):
        if e.char.isdigit() and e.char != "0":
            self.compartilhar(int(e.char) - 1)
        elif e.char.lower() == "p":
            self.parar()
        elif e.char.lower() == "m":
            self.abrir_manual()
        elif e.char.lower() == "a":
            self.abrir_atalhos()
        elif e.keysym in [f"F{n}" for n in range(1, 10)]:
            (self.salvar_layout if e.state & 4 else self.aplicar_layout)(e.keysym)


def main():
    user32.SetProcessDpiAwarenessContext(C.c_void_p(-4))  # coordenadas em pixels reais
    if "--teste" in sys.argv:  # usado antes de publicar, para conferir se o programa abre
        return tk.Tk().destroy()
    if "--remover" in sys.argv:
        return remover()
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # o .exe que este abrir roda de forma independente
    instalado = PROGRAMA == INSTALADO.resolve()
    if not instalado and not (PROGRAMA.parent / ".git").exists():  # na pasta do código-fonte, roda direto
        return instalar()
    mutex = kernel32.CreateMutexW(None, False, MUTEX)
    if C.get_last_error() == 183:  # já está aberto: só mostra o seletor
        hwnd, pid = user32.FindWindowW(CLASSE_CONTROLE, None), W.DWORD()
        user32.GetWindowThreadProcessId(hwnd, C.byref(pid))
        user32.AllowSetForegroundWindow(pid)
        user32.PostMessageW(hwnd, WM_ABRIR, 0, 0)
        return
    app = App()
    if instalado:
        registrar_instalacao()
        threading.Thread(target=vigiar_atualizacoes, args=(app.eventos,), daemon=True).start()
    app.raiz.mainloop()
    if app.reiniciar:
        kernel32.CloseHandle(mutex)
        subprocess.Popen(comando(INSTALADO))


if __name__ == "__main__":
    main()
