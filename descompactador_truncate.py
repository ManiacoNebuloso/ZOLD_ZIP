import ctypes
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import filedialog, messagebox
from theme_manager import apply_theme
import customtkinter as ctk
import tkinter as tk

try:
    import rarfile
    HAS_RARFILE = True
except ImportError:
    rarfile = None
    HAS_RARFILE = False


def resource_path(rel_path: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / rel_path


def aplicar_icone_janela(janela) -> None:
    """Aplica o ícone da janela sem quebrar entre Windows e Linux."""
    ico_path = str(resource_path("assets/icon.ico"))
    png_path = str(resource_path("assets/icon.png"))

    if sys.platform.startswith("win") and os.path.exists(ico_path):
        try:
            janela.iconbitmap(ico_path)
            return
        except Exception:
            pass

    if os.path.exists(png_path):
        try:
            img = tk.PhotoImage(file=png_path)
            janela._icon_ref = img  # mantém referência para o Tk/CTk não coletar
            janela.iconphoto(True, img)
        except Exception:
            pass


try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    DND_FILES = None
    TkinterDnD = None
    HAS_DND = False


THEME_FILE = resource_path("themes/zerodup_theme.json")
apply_theme(THEME_FILE, appearance_mode="dark", fallback_base="blue")


@dataclass
class AnaliseRar:
    total_descompactado: int
    maior_item: int
    ram_disponivel: int
    disco_livre: int
    excede_ram: bool
    excede_disco: bool
    ratio_compressao: float


@dataclass
class ItemFila:
    caminho: Path
    partes: list[Path] = field(default_factory=list)
    tipo: str = "zip"  # "zip" | "rar" | "zip_split" | "rar_split"
    partes_faltando: list[str] = field(default_factory=list)
    unificar_na_extracao: bool = False


def _obter_ram_disponivel_bytes() -> int:
    try:
        import psutil  # opcional se quiser adicionar no requirements/CI
        return int(psutil.virtual_memory().available)
    except Exception:
        pass

    if Path("/proc/meminfo").exists():
        try:
            for linha in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
                if linha.startswith("MemAvailable:"):
                    kb = int(linha.split()[1])
                    return kb * 1024
        except Exception:
            pass

    if hasattr(ctypes, "windll"):
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.ullAvailPhys)

    return 0


def _resolver_ferramenta_rar() -> str | None:
    candidatos = [
        resource_path("bin/UnRAR.exe"),
        resource_path("bin/7z.exe"),
        resource_path("bin/unrar"),
    ]
    for p in candidatos:
        if p.exists():
            return str(p)
    return shutil.which("unrar") or shutil.which("7z")


def analisar_rar(caminho_rar: Path, destino: Path) -> AnaliseRar:
    if not HAS_RARFILE:
        raise RuntimeError("Módulo 'rarfile' não instalado.")

    ferramenta = _resolver_ferramenta_rar()
    if ferramenta:
        rarfile.UNRAR_TOOL = ferramenta

    base_dest = destino if destino.exists() else destino.parent
    disco_livre = shutil.disk_usage(base_dest).free if base_dest.exists() else 0
    ram_disponivel = _obter_ram_disponivel_bytes()

    total_descompactado = 0
    maior_item = 0

    with rarfile.RarFile(caminho_rar, "r") as rf:
        for info in rf.infolist():
            if info.is_dir():
                continue
            tam = int(info.file_size or 0)
            total_descompactado += tam
            if tam > maior_item:
                maior_item = tam

    tam_rar = max(1, caminho_rar.stat().st_size)
    ratio = total_descompactado / tam_rar

    # Margem de segurança de 10% no disco para metadados/alocação
    excede_disco = total_descompactado * 1.10 > disco_livre if disco_livre > 0 else False
    excede_ram = total_descompactado > ram_disponivel if ram_disponivel > 0 else False

    return AnaliseRar(
        total_descompactado=total_descompactado,
        maior_item=maior_item,
        ram_disponivel=ram_disponivel,
        disco_livre=disco_livre,
        excede_ram=excede_ram,
        excede_disco=excede_disco,
        ratio_compressao=ratio,
    )


def _detectar_grupo_volume(caminho: Path) -> ItemFila:
    pasta = caminho.parent

    # RAR multipartes: nome.part1.rar / nome.part01.rar
    m_rar = re.match(r"^(.+?)\.part(\d+)\.rar$", caminho.name, re.IGNORECASE)
    if m_rar:
        base, num_str = m_rar.group(1), m_rar.group(2)
        largura = len(num_str)
        candidatos = sorted(
            pasta.glob(f"{base}.part*.rar"),
            key=lambda p: int(re.search(r"\.part(\d+)\.rar$", p.name, re.I).group(1)),
        )
        nums = [int(re.search(r"\.part(\d+)\.rar$", p.name, re.I).group(1)) for p in candidatos]
        esperados = list(range(1, max(nums) + 1)) if nums else []
        faltando = [f"{base}.part{str(n).zfill(largura)}.rar" for n in esperados if n not in nums]
        inicial = candidatos[0] if candidatos else caminho
        return ItemFila(
            caminho=inicial,
            partes=candidatos or [caminho],
            tipo="rar_split",
            partes_faltando=faltando,
            unificar_na_extracao=True,
        )

    # RAR legado arrastado pelo .r00-.r99
    m_r_legado = re.match(r"^(.+?)\.r(\d{2})$", caminho.name, re.IGNORECASE)
    if m_r_legado:
        base = m_r_legado.group(1)
        principal = pasta / f"{base}.rar"
        r_partes = sorted(pasta.glob(f"{base}.r[0-9][0-9]"))
        nums = [int(p.suffix[2:]) for p in r_partes]
        faltando: list[str] = []
        if not principal.exists():
            faltando.append(f"{base}.rar")
        if nums:
            esperados = list(range(0, max(nums) + 1))
            faltando.extend(f"{base}.r{n:02d}" for n in esperados if n not in nums)
        partes = ([principal] if principal.exists() else []) + r_partes
        return ItemFila(
            caminho=principal if principal.exists() else caminho,
            partes=partes or [caminho],
            tipo="rar_split",
            partes_faltando=faltando,
            unificar_na_extracao=True,
        )

    # ZIP dividido: arquivo.zip acompanhado de arquivo.z01, arquivo.z02...
    if caminho.suffix.lower() == ".zip":
        z_partes = sorted(pasta.glob(f"{caminho.stem}.z[0-9][0-9]"))
        if z_partes:
            nums = [int(p.suffix[2:]) for p in z_partes]
            esperados = list(range(1, max(nums) + 1))
            faltando = [f"{caminho.stem}.z{n:02d}" for n in esperados if n not in nums]
            return ItemFila(
                caminho=caminho,
                partes=z_partes + [caminho],
                tipo="zip_split",
                partes_faltando=faltando,
                unificar_na_extracao=True,
            )
        return ItemFila(caminho=caminho, partes=[caminho], tipo="zip")

    # RAR legado: arquivo.rar + arquivo.r00, arquivo.r01...
    if caminho.suffix.lower() == ".rar":
        r_partes = sorted(pasta.glob(f"{caminho.stem}.r[0-9][0-9]"))
        if r_partes:
            nums = [int(p.suffix[2:]) for p in r_partes]
            esperados = list(range(0, max(nums) + 1))
            faltando = [f"{caminho.stem}.r{n:02d}" for n in esperados if n not in nums]
            return ItemFila(
                caminho=caminho,
                partes=[caminho] + r_partes,
                tipo="rar_split",
                partes_faltando=faltando,
                unificar_na_extracao=True,
            )
        return ItemFila(caminho=caminho, partes=[caminho], tipo="rar")

    return ItemFila(caminho=caminho, partes=[caminho], tipo=caminho.suffix.lower().lstrip("."))


class CTkDnD(ctk.CTk, TkinterDnD.DnDWrapper if HAS_DND else object):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if HAS_DND:
            self.TkdndVersion = TkinterDnD._require(self)


class DescompactadorTruncateApp(CTkDnD):
    def __init__(self):
        super().__init__()
        self.after(200, lambda: aplicar_icone_janela(self))

        self.title("ZOLD ZIP")
        self.geometry("700x760")
        self.minsize(650, 720)

        self._estado_lock = threading.Lock()
        self.arquivo_zip: Path | None = None
        self.pasta_destino: Path | None = None
        self.tamanho_inicial = 0
        self.processando = False
        self.analise_rar_atual: AnaliseRar | None = None
        self.fila_arquivos: list[ItemFila] = []
        self._fila_linhas: list[ctk.CTkFrame] = []

        self._criar_interface()
        self._configurar_drop()

    def _criar_interface(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        # Cabeçalho
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 10))
        header.grid_columnconfigure(0, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            title_box,
            text="ZOLD ZIP",
            font=ctk.CTkFont(size=24, weight="bold"),
        ).pack(anchor="w")

        ctk.CTkLabel(
            title_box,
            text="Extração reversa com truncate em tempo real",
            font=ctk.CTkFont(size=12),
            text_color=("#475569", "#94A3B8"),
        ).pack(anchor="w")

        controls = ctk.CTkFrame(header, fg_color="transparent")
        controls.grid(row=0, column=1, sticky="e")

        dnd_text = "DnD ativo" if HAS_DND else "DnD off"
        dnd_color = ("#15803D", "#4ADE80") if HAS_DND else ("#B45309", "#FBBF24")
        ctk.CTkLabel(
            controls,
            text=dnd_text,
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=dnd_color,
        ).pack(side="left", padx=(0, 10))

        self.tema_menu = ctk.CTkOptionMenu(
            controls,
            values=["Dark", "Light"],
            width=90,
            command=self._trocar_tema,
        )
        self.tema_menu.set("Dark")
        self.tema_menu.pack(side="left")

        # Dropzone
        self.drop_card = ctk.CTkFrame(
            self,
            height=112,
            border_width=2,
            border_color=("#0284C7", "#0EA5E9"),
        )
        self.drop_card.grid(row=1, column=0, sticky="ew", padx=24, pady=8)
        self.drop_card.grid_propagate(False)
        self.drop_card.grid_columnconfigure(0, weight=1)
        self.drop_card.grid_rowconfigure(0, weight=1)

        drop_inner = ctk.CTkFrame(self.drop_card, fg_color="transparent")
        drop_inner.grid(row=0, column=0)

        self.lbl_drop_titulo = ctk.CTkLabel(
            drop_inner,
            text="Arraste um ou mais .ZIP / .RAR / partes para cá" if HAS_DND else "Use o botão abaixo para escolher .ZIP ou .RAR",
            font=ctk.CTkFont(size=15, weight="bold"),
        )
        self.lbl_drop_titulo.pack()

        self.lbl_drop_sub = ctk.CTkLabel(
            drop_inner,
            text="ZIP: truncate reverso | RAR e partes: extração unificada na fila",
            font=ctk.CTkFont(size=12),
            text_color=("#64748B", "#94A3B8"),
        )
        self.lbl_drop_sub.pack(pady=(3, 0))

        # Caminhos (Origem e Destino)
        paths_card = ctk.CTkFrame(self)
        paths_card.grid(row=2, column=0, sticky="ew", padx=24, pady=8)
        paths_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(paths_card, text="Arquivo", font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, sticky="w", padx=(16, 10), pady=(14, 6)
        )
        self.lbl_zip = ctk.CTkLabel(
            paths_card,
            text="Nenhum arquivo selecionado",
            anchor="w",
            text_color=("#475569", "#CBD5E1"),
        )
        self.lbl_zip.grid(row=0, column=1, sticky="ew", padx=6, pady=(14, 6))
        self.btn_zip = ctk.CTkButton(
            paths_card, text="Escolher .ZIP/.RAR", width=135, command=self._selecionar_zip
        )
        self.btn_zip.grid(row=0, column=2, padx=(6, 16), pady=(14, 6))

        ctk.CTkLabel(paths_card, text="Destino", font=ctk.CTkFont(weight="bold")).grid(
            row=1, column=0, sticky="w", padx=(16, 10), pady=(6, 14)
        )
        self.lbl_dest = ctk.CTkLabel(
            paths_card,
            text="Padrão (mesma pasta do arquivo)",
            anchor="w",
            text_color=("#475569", "#CBD5E1"),
        )
        self.lbl_dest.grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 14))
        self.btn_dest = ctk.CTkButton(
            paths_card, text="Pasta Destino", width=135, command=self._selecionar_destino
        )
        self.btn_dest.grid(row=1, column=2, padx=(6, 16), pady=(6, 14))

        # Fila de arquivos / volumes
        queue_card = ctk.CTkFrame(self)
        queue_card.grid(row=3, column=0, sticky="ew", padx=24, pady=4)
        queue_card.grid_columnconfigure(0, weight=1)

        queue_top = ctk.CTkFrame(queue_card, fg_color="transparent")
        queue_top.grid(row=0, column=0, sticky="ew", padx=16, pady=(10, 4))
        queue_top.grid_columnconfigure(0, weight=1)

        self.lbl_fila = ctk.CTkLabel(
            queue_top,
            text="Fila: 0 itens",
            anchor="w",
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.lbl_fila.grid(row=0, column=0, sticky="w")

        self.btn_limpar_fila = ctk.CTkButton(
            queue_top,
            text="Limpar fila",
            width=95,
            height=26,
            command=self._limpar_fila,
        )
        self.btn_limpar_fila.grid(row=0, column=1, sticky="e")

        self.progresso_geral = ctk.CTkProgressBar(queue_card, height=8)
        self.progresso_geral.set(0)
        self.progresso_geral.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 6))

        self.lista_fila_scroll = ctk.CTkScrollableFrame(queue_card, height=50,fg_color=("#F1F5F9", "#0F1722"),border_width=0,)
        self.lista_fila_scroll.grid(row=2, column=0, sticky="nsew", padx=12, pady=(2, 10))
        self.lista_fila_scroll.grid_columnconfigure(0, weight=1)

        self.lbl_fila_vazia = ctk.CTkLabel(
            self.lista_fila_scroll,
            text="Nenhum arquivo na fila de extração.",
            text_color=("#64748B", "#94A3B8"),
            font=ctk.CTkFont(size=11),
        )
        self.lbl_fila_vazia.grid(row=0, column=0, sticky="w", padx=4, pady=4)

        # Métricas
        metrics = ctk.CTkFrame(self, fg_color="transparent")
        metrics.grid(row=4, column=0, sticky="ew", padx=24, pady=6)
        for col in range(3):
            metrics.grid_columnconfigure(col, weight=1, uniform="m")

        self.card_orig, self.lbl_orig = self._criar_metrica(metrics, 0, "ORIGINAL", "0 B")
        self.card_free, self.lbl_free = self._criar_metrica(metrics, 1, "LIBERADO", "0 B", accent=True)
        self.card_items, self.lbl_items = self._criar_metrica(metrics, 2, "ITENS", "0 / 0")

        # Progresso e status
        progress_card = ctk.CTkFrame(self)
        progress_card.grid(row=5, column=0, sticky="ew", padx=24, pady=8)
        progress_card.grid_columnconfigure(0, weight=1)

        self.progresso = ctk.CTkProgressBar(progress_card, height=12)
        self.progresso.set(0)
        self.progresso.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))

        self.lbl_status = ctk.CTkLabel(
            progress_card,
            text="Pronto para iniciar",
            anchor="w",
            font=ctk.CTkFont(size=12),
        )
        self.lbl_status.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 14))

        # Rodapé
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=6, column=0, sticky="ew", padx=24, pady=(6, 20))
        footer.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            footer,
            text="ZIP simples: truncate reverso. RAR/partes: extração unificada segura.",
            font=ctk.CTkFont(size=11),
            text_color=("#B45309", "#FBBF24"),
        ).grid(row=0, column=0, sticky="w")

        self.btn_iniciar = ctk.CTkButton(
            footer,
            text="Extrair e Truncar",
            height=42,
            width=190,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color=("#15803D", "#16A34A"),
            hover_color=("#166534", "#22C55E"),
            text_color="#FFFFFF",
            command=self._iniciar_extracao,
        )
        self.btn_iniciar.grid(row=0, column=1, sticky="e")

    def _criar_metrica(self, parent, col, titulo, valor, accent=False):
        card = ctk.CTkFrame(parent)
        card.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 6, 0 if col == 2 else 6))
        ctk.CTkLabel(
            card,
            text=titulo,
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=("#64748B", "#94A3B8"),
        ).pack(anchor="w", padx=14, pady=(10, 0))
        lbl = ctk.CTkLabel(
            card,
            text=valor,
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=("#15803D", "#4ADE80") if accent else ("#0F172A", "#F8FAFC"),
        )
        lbl.pack(anchor="w", padx=14, pady=(0, 10))
        return card, lbl

    def _trocar_tema(self, modo: str):
        ctk.set_appearance_mode(modo.lower())

    def _configurar_drop(self):
        if not HAS_DND:
            return
        for widget in (self, self.drop_card, self.lbl_drop_titulo, self.lbl_drop_sub):
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<DragEnter>>", self._ao_entrar_drop)
            widget.dnd_bind("<<DragLeave>>", self._ao_sair_drop)
            widget.dnd_bind("<<Drop>>", self._ao_soltar_arquivo)

    def _ao_entrar_drop(self, _event):
        with self._estado_lock:
            em_execucao = self.processando
        if not em_execucao:
            self.drop_card.configure(border_color=("#16A34A", "#4ADE80"))

    def _ao_sair_drop(self, _event):
        self.drop_card.configure(border_color=("#0284C7", "#0EA5E9"))

    def _ao_soltar_arquivo(self, event):
        self._ao_sair_drop(event)
        with self._estado_lock:
            if self.processando:
                return
        itens = self.tk.splitlist(event.data)
        if not itens:
            return
        caminhos = [Path(item.strip("{}")) for item in itens]
        validos = [
            p for p in caminhos
            if p.is_file() and (
                p.suffix.lower() in {".zip", ".rar"}
                or re.match(r"^\.(z|r)\d{2}$", p.suffix.lower())
            )
        ]
        if not validos:
            messagebox.showwarning("Arquivo inválido", "Solte um ou mais arquivos .zip, .rar ou partes válidas.")
            return
        self._adicionar_a_fila(validos)

    def _adicionar_a_fila(self, caminhos: list[Path]):
        alertas_partes: list[str] = []
        adicionados = 0

        with self._estado_lock:
            if self.processando:
                return
            existentes = {item.caminho.resolve() for item in self.fila_arquivos}
            for caminho in caminhos:
                grupo = _detectar_grupo_volume(caminho)
                chave = grupo.caminho.resolve()
                if chave in existentes:
                    continue
                existentes.add(chave)
                self.fila_arquivos.append(grupo)
                adicionados += 1
                if grupo.partes_faltando:
                    alertas_partes.append(f"{grupo.caminho.name}: faltam {', '.join(grupo.partes_faltando)}")
            primeiro = self.fila_arquivos[0] if self.fila_arquivos else None

        if adicionados == 0 or primeiro is None:
            return

        self._definir_zip(primeiro.caminho, atualizar_fila_label=False)
        self._atualizar_resumo_fila()

        if alertas_partes:
            messagebox.showwarning(
                "Partes ausentes detectadas",
                "Alguns conjuntos divididos estão incompletos:\n" + "\n".join(alertas_partes),
            )

    def _limpar_fila(self):
        with self._estado_lock:
            if self.processando:
                return
            self.fila_arquivos.clear()
            self.arquivo_zip = None
            self.analise_rar_atual = None
            self.tamanho_inicial = 0

        self.lbl_zip.configure(text="Nenhum arquivo selecionado")
        self.lbl_drop_titulo.configure(
            text="Arraste um ou mais .ZIP / .RAR / partes para cá" if HAS_DND else "Use o botão abaixo para escolher .ZIP ou .RAR"
        )
        self.lbl_drop_sub.configure(text="ZIP: truncate reverso | RAR e partes: extração unificada na fila")
        self.lbl_orig.configure(text="0 B")
        self.lbl_free.configure(text="0 B")
        self.lbl_items.configure(text="0 / 0")
        self.progresso.set(0)
        self.progresso_geral.set(0)
        self.lbl_fila.configure(text="Fila: 0 itens")
        self.lbl_status.configure(text="Pronto para iniciar")
        self.btn_iniciar.configure(text="Extrair e Truncar")
        self._renderizar_lista_fila()

    def _renderizar_lista_fila(self, indice_ativo: int | None = None, concluidos: set[int] | None = None):
        concluidos = concluidos or set()
        for linha in self._fila_linhas:
            linha.destroy()
        self._fila_linhas.clear()

        with self._estado_lock:
            fila_snapshot = list(self.fila_arquivos)

        if not fila_snapshot:
            self.lbl_fila_vazia = ctk.CTkLabel(
                self.lista_fila_scroll,
                text="Nenhum arquivo na fila de extração.",
                text_color=("#64748B", "#94A3B8"),
                font=ctk.CTkFont(size=11),
            )
            self.lbl_fila_vazia.grid(row=0, column=0, sticky="w", padx=4, pady=4)
            return

        for idx, item in enumerate(fila_snapshot, start=1):
            linha = ctk.CTkFrame(self.lista_fila_scroll, fg_color=("#E2E8F0", "#1E293B"))
            linha.grid(row=idx - 1, column=0, sticky="ew", pady=2)
            linha.grid_columnconfigure(0, weight=1)

            if idx in concluidos:
                estado_txt = "✓ Concluído"
                cor_estado = ("#15803D", "#4ADE80")
            elif indice_ativo == idx:
                estado_txt = "▶ Extraindo"
                cor_estado = ("#0284C7", "#38BDF8")
            elif item.partes_faltando:
                estado_txt = "⚠ Faltam partes"
                cor_estado = ("#B45309", "#FBBF24")
            else:
                estado_txt = "Na fila"
                cor_estado = ("#475569", "#CBD5E1")

            if item.unificar_na_extracao:
                badge = f" [UNIFICADO • {len(item.partes)} partes]"
            else:
                badge = f" [{item.tipo.upper()}]"

            texto = f"{idx}. {item.caminho.name}{badge}"
            ctk.CTkLabel(
                linha,
                text=texto,
                anchor="w",
                font=ctk.CTkFont(size=11, weight="bold" if item.unificar_na_extracao else "normal"),
            ).grid(row=0, column=0, sticky="w", padx=10, pady=5)

            ctk.CTkLabel(
                linha,
                text=estado_txt,
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=cor_estado,
            ).grid(row=0, column=1, sticky="e", padx=10, pady=5)

            self._fila_linhas.append(linha)

    def _atualizar_resumo_fila(self):
        with self._estado_lock:
            fila_snapshot = list(self.fila_arquivos)
        total = len(fila_snapshot)
        if total == 0:
            self.lbl_fila.configure(text="Fila: 0 itens")
            self._renderizar_lista_fila()
            return
        split_count = sum(1 for i in fila_snapshot if i.unificar_na_extracao)
        faltando_count = sum(1 for i in fila_snapshot if i.partes_faltando)
        extra = []
        if split_count:
            extra.append(f"{split_count} multi-partes (unificados)")
        if faltando_count:
            extra.append(f"{faltando_count} c/ partes faltando")
        sufixo = f" ({', '.join(extra)})" if extra else ""
        self.lbl_fila.configure(text=f"Fila: {total} item(ns){sufixo}")
        self._renderizar_lista_fila()

    def _definir_zip(self, caminho: Path, atualizar_fila_label: bool = True):
        tamanho_bytes = caminho.stat().st_size
        tamanho_fmt = self._formatar_tamanho(tamanho_bytes)

        with self._estado_lock:
            self.arquivo_zip = caminho
            self.tamanho_inicial = tamanho_bytes
            self.analise_rar_atual = None
            if atualizar_fila_label:
                self.fila_arquivos = [_detectar_grupo_volume(caminho)]
            qtd_fila = len(self.fila_arquivos)

        if atualizar_fila_label:
            self._atualizar_resumo_fila()

        self.lbl_zip.configure(text=f"{caminho.name} ({tamanho_fmt})")
        self.lbl_drop_titulo.configure(text=caminho.name)
        self.lbl_drop_sub.configure(text=str(caminho.parent))

        self.pasta_destino = caminho.parent / caminho.stem
        self.lbl_dest.configure(text=str(self.pasta_destino))

        self.lbl_orig.configure(text=tamanho_fmt)
        self.lbl_free.configure(text="0 B")
        self.lbl_items.configure(text="0 / 0")
        self.progresso.set(0)

        if caminho.suffix.lower() == ".rar":
            self.btn_iniciar.configure(text="Extrair RAR")
            self.lbl_status.configure(text="Analisando tamanho do .rar vs RAM e disco...")
            threading.Thread(
                target=self._executar_analise_rar_bg,
                args=(caminho, self.pasta_destino),
                daemon=True,
            ).start()
        else:
            self.btn_iniciar.configure(text="Extrair Fila" if qtd_fila > 1 else "Extrair e Truncar")
            self.lbl_status.configure(text="Pronto para iniciar")

    def _executar_analise_rar_bg(self, caminho_rar: Path, destino: Path):
        try:
            analise = analisar_rar(caminho_rar, destino)
            self.after(0, self._exibir_analise_rar, caminho_rar, analise)
        except Exception as exc:
            self.after(0, lambda: self.lbl_status.configure(text=f"Aviso RAR: {exc}"))

    def _exibir_analise_rar(self, caminho_rar: Path, analise: AnaliseRar):
        with self._estado_lock:
            if self.arquivo_zip != caminho_rar:
                return
            self.analise_rar_atual = analise
        ram_flag = "EXCEDE RAM" if analise.excede_ram else "OK p/ RAM"
        disco_flag = "SEM ESPAÇO" if analise.excede_disco else "OK p/ disco"
        msg = (
            f"RAR: {self._formatar_tamanho(analise.total_descompactado)} descompactados | "
            f"RAM livre: {self._formatar_tamanho(analise.ram_disponivel)} ({ram_flag}) | "
            f"Disco: {self._formatar_tamanho(analise.disco_livre)} ({disco_flag})"
        )
        self.lbl_status.configure(text=msg)

    def _formatar_tamanho(self, bytes_val: int) -> str:
        val = float(bytes_val)
        for unidade in ["B", "KB", "MB", "GB", "TB"]:
            if val < 1024:
                return f"{val:.2f} {unidade}"
            val /= 1024
        return f"{val:.2f} PB"

    def _selecionar_zip(self):
        caminhos = filedialog.askopenfilenames(
            title="Selecione um ou mais arquivos ZIP, RAR ou partes",
            filetypes=[
                ("Arquivos suportados", "*.zip *.rar *.z* *.r*"),
                ("Arquivos ZIP", "*.zip"),
                ("Arquivos RAR", "*.rar"),
            ],
        )
        if caminhos:
            self._adicionar_a_fila([Path(c) for c in caminhos])

    def _selecionar_destino(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta de destino")
        if pasta:
            self.pasta_destino = Path(pasta)
            self.lbl_dest.configure(text=str(self.pasta_destino))

    def _iniciar_extracao(self):
        with self._estado_lock:
            if self.processando:
                return
            if not self.fila_arquivos:
                if not self.arquivo_zip or not self.arquivo_zip.exists():
                    messagebox.showwarning("Aviso", "Selecione ou arraste um arquivo .zip ou .rar válido.")
                    return
                self.fila_arquivos = [_detectar_grupo_volume(self.arquivo_zip)]
            fila_snapshot = list(self.fila_arquivos)

        faltando_global = [
            f"{item.caminho.name}: {', '.join(item.partes_faltando)}"
            for item in fila_snapshot
            if item.partes_faltando
        ]
        if faltando_global:
            ok_faltando = messagebox.askyesno(
                "Partes ausentes na fila",
                "Os seguintes conjuntos estão com partes ausentes:\n"
                + "\n".join(faltando_global)
                + "\n\nDeseja continuar mesmo assim?",
            )
            if not ok_faltando:
                return

        zip_split_items = [i for i in fila_snapshot if i.tipo == "zip_split"]
        if zip_split_items and not shutil.which("7z"):
            messagebox.showerror(
                "7z obrigatório para ZIP multi-partes",
                "Arquivos ZIP divididos (.z01/.zip) exigem '7z' instalado no sistema/PATH.\n"
                "O 'unzip' comum não é confiável para unificar volumes split.",
            )
            return

        tem_zip_simples = any(i.tipo == "zip" for i in fila_snapshot)
        if tem_zip_simples:
            ok = messagebox.askyesno(
                "Confirmar extração destrutiva",
                "Arquivos .ZIP simples na fila serão truncados e apagados durante a extração.\n"
                "Faça backup antes se algum arquivo for crítico. Continuar?",
            )
            if not ok:
                return

        rar_items = [i for i in fila_snapshot if i.tipo in {"rar", "rar_split"}]
        remover_rar_apos_sucesso = False
        if rar_items:
            destino_base = self.pasta_destino
            avisos: list[str] = []
            for item in rar_items:
                destino_item = destino_base or (item.caminho.parent / item.caminho.stem)
                try:
                    analise = analisar_rar(item.caminho, destino_item)
                    if analise.excede_disco:
                        avisos.append(f"{item.caminho.name}: pode exceder o disco livre.")
                    if analise.excede_ram:
                        avisos.append(
                            f"{item.caminho.name}: excede RAM livre "
                            f"({self._formatar_tamanho(analise.total_descompactado)} vs "
                            f"{self._formatar_tamanho(analise.ram_disponivel)})."
                        )
                    if analise.ratio_compressao > 100:
                        avisos.append(f"{item.caminho.name}: proporção alta ({analise.ratio_compressao:.1f}x).")
                except Exception as exc:
                    avisos.append(f"{item.caminho.name}: análise indisponível ({exc}).")

            texto_aviso = ("\n".join(avisos) + "\n\n") if avisos else ""
            remover_rar_apos_sucesso = messagebox.askyesno(
                "Extração segura de .RAR",
                texto_aviso
                + f"Deseja apagar o(s) {len(rar_items)} arquivo(s) .RAR APÓS extração bem-sucedida?",
            )

        remover_zip_split = False
        if zip_split_items:
            remover_zip_split = messagebox.askyesno(
                "ZIP multipartes (.z01/.zip)",
                "Arquivos ZIP divididos serão extraídos em um único conjunto sem truncate reverso.\n"
                "Deseja apagar todas as partes após validação/extração completa?",
            )

        primeiro_rar = len(fila_snapshot) == 1 and fila_snapshot[0].tipo in {"rar", "rar_split"}
        with self._estado_lock:
            if self.processando:
                return
            self._set_locked(True, is_rar=primeiro_rar)

        threading.Thread(
            target=self._processar_fila,
            args=(fila_snapshot, remover_rar_apos_sucesso, remover_zip_split),
            daemon=True,
        ).start()

    def _set_locked(self, locked: bool, is_rar: bool = False):
        self.processando = locked
        estado = "disabled" if locked else "normal"
        texto_btn = "Extraindo..." if locked else ("Extrair RAR" if is_rar else "Extrair e Truncar")
        self.btn_iniciar.configure(state=estado, text=texto_btn)
        self.btn_zip.configure(state=estado)
        self.btn_dest.configure(state=estado)
        self.btn_limpar_fila.configure(state=estado)

    def _processar_fila(
        self,
        fila_snapshot: list[ItemFila],
        remover_rar_apos_sucesso: bool,
        remover_zip_split: bool,
    ):
        total_fila = len(fila_snapshot)
        total_liberado_fila = 0
        concluidos: set[int] = set()

        try:
            for idx_fila, item in enumerate(fila_snapshot, start=1):
                destino = self.pasta_destino or (item.caminho.parent / item.caminho.stem)
                tamanho_item = item.caminho.stat().st_size if item.caminho.exists() else 0

                with self._estado_lock:
                    self.arquivo_zip = item.caminho
                    self.tamanho_inicial = tamanho_item

                self.after(0, self._atualizar_fila_ui, idx_fila - 1, total_fila, item, set(concluidos))

                if item.tipo == "zip":
                    liberado = self._processar_zip_reverso(
                        caminho_zip=item.caminho,
                        destino=destino,
                        notificar_fim=False,
                    )
                    total_liberado_fila += liberado
                elif item.tipo in {"rar", "rar_split"}:
                    liberado = self._processar_rar_seguro(
                        caminho_rar=item.caminho,
                        destino=destino,
                        remover_apos_sucesso=remover_rar_apos_sucesso,
                        partes=item.partes,
                        notificar_fim=False,
                    )
                    total_liberado_fila += liberado
                elif item.tipo == "zip_split":
                    liberado = self._processar_zip_split_seguro(
                        item=item,
                        destino=destino,
                        remover_apos_sucesso=remover_zip_split,
                    )
                    total_liberado_fila += liberado
                else:
                    raise ValueError(f"Formato não suportado na fila: {item.caminho.name}")

                concluidos.add(idx_fila)
                self.after(0, self._atualizar_fila_ui, idx_fila, total_fila, item, set(concluidos))

            self.after(0, self._finalizar_sucesso, total_liberado_fila)
        except Exception as e:
            self.after(0, self._finalizar_erro, str(e))

    def _atualizar_fila_ui(self, concluido: int, total: int, item_atual: ItemFila, concluidos: set[int]):
        self.progresso_geral.set(concluido / max(1, total))
        sufixo = " [UNIFICADO]" if item_atual.unificar_na_extracao else ""
        self.lbl_fila.configure(text=f"Fila: {concluido} / {total} — {item_atual.caminho.name}{sufixo}")
        ativo = None if concluido >= total else (concluido + 1)
        self._renderizar_lista_fila(indice_ativo=ativo, concluidos=concluidos)

    def _validar_caminhos_7z_zip_slip(self, ferramenta_7z: str, arquivo: Path, destino: Path):
        proc = subprocess.run([ferramenta_7z, "l", "-slt", str(arquivo)], capture_output=True, text=True)
        if proc.returncode != 0:
            return
        destino_resolvido = destino.resolve()
        for linha in proc.stdout.splitlines():
            if linha.startswith("Path = "):
                rel = linha.split(" = ", 1)[1].strip()
                if not rel or rel == arquivo.name:
                    continue
                saida = (destino / rel).resolve()
                if destino_resolvido not in saida.parents and saida != destino_resolvido:
                    raise ValueError(f"Caminho inseguro no ZIP split (Zip Slip): {rel}")

    def _processar_zip_split_seguro(self, item: ItemFila, destino: Path, remover_apos_sucesso: bool) -> int:
        ferramenta = shutil.which("7z")
        if not ferramenta:
            raise RuntimeError(
                f"ZIP multipartes ({item.caminho.name}) requer '7z' no sistema para extração segura."
            )
        destino.mkdir(parents=True, exist_ok=True)
        self._validar_caminhos_7z_zip_slip(ferramenta, item.caminho, destino)

        cmd = [ferramenta, "x", str(item.caminho), f"-o{destino}", "-y"]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or f"Falha ao extrair {item.caminho.name}")

        liberado = 0
        if remover_apos_sucesso:
            for parte in item.partes:
                if parte.exists():
                    liberado += parte.stat().st_size
                    os.remove(parte)
        self.after(0, self._atualizar_ui, 1.0, 1, 1, item.caminho.name, liberado)
        return liberado

    def _processar_rar_seguro(
        self,
        caminho_rar: Path,
        destino: Path,
        remover_apos_sucesso: bool = False,
        partes: list[Path] | None = None,
        notificar_fim: bool = True,
    ) -> int:
        try:
            if not HAS_RARFILE:
                raise RuntimeError("Módulo 'rarfile' não instalado.")
            ferramenta = _resolver_ferramenta_rar()
            if not ferramenta:
                raise RuntimeError("UnRAR/7z não encontrado no pacote nem no PATH.")

            rarfile.UNRAR_TOOL = ferramenta
            destino.mkdir(parents=True, exist_ok=True)
            destino_resolvido = destino.resolve()
            arquivos_alvo = partes or [caminho_rar]
            tamanho_inicial = sum(p.stat().st_size for p in arquivos_alvo if p.exists())

            with rarfile.RarFile(caminho_rar, "r") as rf:
                infos = [i for i in rf.infolist() if not i.is_dir()]
                total = max(1, len(infos))

                for idx, info in enumerate(infos, start=1):
                    saida = (destino / info.filename).resolve()
                    if destino_resolvido not in saida.parents and saida != destino_resolvido:
                        raise ValueError(f"Caminho inseguro no RAR: {info.filename}")
                    rf.extract(info, path=destino)
                    self.after(
                        0,
                        self._atualizar_ui,
                        idx / total,
                        idx,
                        total,
                        info.filename,
                        0,
                    )

            liberado_final = 0
            if remover_apos_sucesso:
                for p in arquivos_alvo:
                    if p.exists():
                        os.remove(p)
                liberado_final = tamanho_inicial

            if notificar_fim:
                self.after(0, self._finalizar_sucesso, liberado_final)
            return liberado_final
        except Exception as e:
            if notificar_fim:
                self.after(0, self._finalizar_erro, str(e))
            raise

    def _processar_zip_reverso(
        self,
        caminho_zip: Path | None = None,
        destino: Path | None = None,
        notificar_fim: bool = True,
    ) -> int:
        with self._estado_lock:
            alvo_zip = caminho_zip or self.arquivo_zip
        if alvo_zip is None:
            raise ValueError("Nenhum arquivo ZIP definido para extração.")
        destino = destino or self.pasta_destino or (alvo_zip.parent / alvo_zip.stem)
        tamanho_inicial = alvo_zip.stat().st_size

        try:
            destino.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(alvo_zip, "r") as zf:
                infos = zf.infolist()

            if not infos:
                raise ValueError("O arquivo ZIP está vazio.")

            # Ordena de trás para frente; em caso de empate, do maior tamanho comprimido
            infos.sort(
                key=lambda info: (info.header_offset, info.compress_size),
                reverse=True,
            )
            total_itens = len(infos)
            tamanho_atual = tamanho_inicial
            limite_truncate = tamanho_inicial

            with open(alvo_zip, "r+b") as f_zip:
                for idx, info in enumerate(infos, start=1):
                    if info.flag_bits & 0x1:
                        raise ValueError(
                            f"Arquivo criptografado não suportado na extração reversa: {info.filename}"
                        )

                    self._extrair_por_offset(f_zip, info, destino)

                    # Só trunca se o offset for estritamente menor que o último corte válido
                    if 0 <= info.header_offset < limite_truncate:
                        f_zip.flush()
                        f_zip.truncate(info.header_offset)
                        limite_truncate = info.header_offset
                        tamanho_atual = info.header_offset

                    liberado = max(0, tamanho_inicial - tamanho_atual)
                    self.after(
                        0,
                        self._atualizar_ui,
                        idx / total_itens,
                        idx,
                        total_itens,
                        info.filename,
                        liberado,
                    )

            if alvo_zip.exists():
                os.remove(alvo_zip)

            if notificar_fim:
                self.after(0, self._finalizar_sucesso, tamanho_inicial)
            return tamanho_inicial

        except Exception as e:
            if notificar_fim:
                self.after(0, self._finalizar_erro, str(e))
            raise

    def _ler_zip64_extra(self, extra: bytes) -> tuple[int | None, int | None]:
        """Lê compress_size e header_offset do bloco ZIP64 (0x0001) no Local File Header."""
        pos = 0
        while pos + 4 <= len(extra):
            header_id, data_size = struct.unpack("<HH", extra[pos : pos + 4])
            pos += 4
            bloco = extra[pos : pos + data_size]
            pos += data_size
            if header_id == 0x0001:
                comp_size = None
                offset = None
                idx = 0
                if len(bloco) >= 16:
                    _, comp_size = struct.unpack("<QQ", bloco[:16])
                    idx = 16
                if len(bloco) >= idx + 8:
                    (offset,) = struct.unpack("<Q", bloco[idx : idx + 8])
                return comp_size, offset
        return None, None

    def _extrair_por_offset(self, f_zip, info, destino):
        if info.is_dir():
            (destino / info.filename).mkdir(parents=True, exist_ok=True)
            return

        caminho_saida = (destino / info.filename).resolve()
        destino_resolvido = destino.resolve()
        if destino_resolvido not in caminho_saida.parents and caminho_saida != destino_resolvido:
            raise ValueError(f"Caminho inseguro no ZIP (Zip Slip): {info.filename}")

        caminho_saida.parent.mkdir(parents=True, exist_ok=True)

        f_zip.seek(info.header_offset)
        cabecalho = f_zip.read(30)
        if len(cabecalho) < 30:
            raise ValueError(f"Cabeçalho local truncado para: {info.filename}")

        sig, _, _, comp_method, _, _, _, comp_size, _, fname_len, extra_len = struct.unpack(
            "<4sHHHHHIIIHH", cabecalho
        )
        if sig != b"PK\x03\x04":
            raise ValueError(f"Assinatura local inválida em {info.filename}: {sig!r}")

        f_zip.seek(fname_len, os.SEEK_CUR)
        extra = f_zip.read(extra_len) if extra_len else b""

        bytes_restantes = info.compress_size or comp_size
        if comp_size == 0xFFFFFFFF or info.header_offset == 0xFFFFFFFF:
            z64_comp, _ = self._ler_zip64_extra(extra)
            if z64_comp is not None:
                bytes_restantes = z64_comp

        bloco = 1024 * 1024

        if comp_method == zipfile.ZIP_STORED:
            with open(caminho_saida, "wb") as f_out:
                while bytes_restantes > 0:
                    dados = f_zip.read(min(bloco, bytes_restantes))
                    if not dados:
                        break
                    f_out.write(dados)
                    bytes_restantes -= len(dados)
        elif comp_method == zipfile.ZIP_DEFLATED:
            descompressor = zlib.decompressobj(-zlib.MAX_WBITS)
            with open(caminho_saida, "wb") as f_out:
                while bytes_restantes > 0:
                    dados = f_zip.read(min(bloco, bytes_restantes))
                    if not dados:
                        break
                    f_out.write(descompressor.decompress(dados))
                    bytes_restantes -= len(dados)
                f_out.write(descompressor.flush())
        else:
            raise ValueError(
                f"Compressão não suportada ({comp_method}) em {info.filename}. "
                "Use ZIP_STORED ou ZIP_DEFLATED."
            )

    def _atualizar_ui(self, progresso_val, idx, total, nome_arquivo, liberado):
        self.progresso.set(progresso_val)
        nome_curto = nome_arquivo if len(nome_arquivo) < 55 else "..." + nome_arquivo[-52:]
        self.lbl_status.configure(text=f"Extraindo: {nome_curto}")
        self.lbl_free.configure(text=self._formatar_tamanho(liberado))
        self.lbl_items.configure(text=f"{idx} / {total}")

    def _finalizar_sucesso(self, tamanho_inicial):
        with self._estado_lock:
            self._set_locked(False)
            self.fila_arquivos.clear()
        self.lbl_fila.configure(text="Fila: 0 itens")
        self._renderizar_lista_fila()
        self.progresso.set(1.0)
        self.progresso_geral.set(1.0)
        self.lbl_free.configure(text=self._formatar_tamanho(tamanho_inicial))
        self.lbl_status.configure(text="Concluído — fila finalizada.")
        messagebox.showinfo("Sucesso", "Extração concluída com sucesso.")

    def _finalizar_erro(self, erro):
        with self._estado_lock:
            self._set_locked(False)
        self.lbl_status.configure(text=f"Erro: {erro}")
        messagebox.showerror("Erro", f"Falha na extração:\n{erro}")


if __name__ == "__main__":
    app = DescompactadorTruncateApp()
    app.mainloop()
