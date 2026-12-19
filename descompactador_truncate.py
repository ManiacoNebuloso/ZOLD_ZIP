import ctypes
import os
import shutil
import struct
import sys
import threading
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox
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

ctk.set_appearance_mode("dark")
if THEME_FILE.exists():
    ctk.set_default_color_theme(str(THEME_FILE))
else:
    ctk.set_default_color_theme("blue")


@dataclass
class AnaliseRar:
    total_descompactado: int
    maior_item: int
    ram_disponivel: int
    disco_livre: int
    excede_ram: bool
    excede_disco: bool
    ratio_compressao: float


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
        self.geometry("680x590")
        self.minsize(640, 560)

        self.arquivo_zip: Path | None = None
        self.pasta_destino: Path | None = None
        self.tamanho_inicial = 0
        self.processando = False
        self.analise_rar_atual: AnaliseRar | None = None

        self._criar_interface()
        self._configurar_drop()

    def _criar_interface(self):
        self.grid_columnconfigure(0, weight=1)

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
            height=118,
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
            text="Arraste um arquivo .ZIP ou .RAR para cá" if HAS_DND else "Use o botão abaixo para escolher um .ZIP ou .RAR",
            font=ctk.CTkFont(size=15, weight="bold"),
        )
        self.lbl_drop_titulo.pack()

        self.lbl_drop_sub = ctk.CTkLabel(
            drop_inner,
            text="ZIP: truncate reverso em tempo real | RAR: extração segura com análise de memória",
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

        # Métricas
        metrics = ctk.CTkFrame(self, fg_color="transparent")
        metrics.grid(row=3, column=0, sticky="ew", padx=24, pady=6)
        for col in range(3):
            metrics.grid_columnconfigure(col, weight=1, uniform="m")

        self.card_orig, self.lbl_orig = self._criar_metrica(metrics, 0, "ORIGINAL", "0 B")
        self.card_free, self.lbl_free = self._criar_metrica(metrics, 1, "LIBERADO", "0 B", accent=True)
        self.card_items, self.lbl_items = self._criar_metrica(metrics, 2, "ITENS", "0 / 0")

        # Progresso e status
        progress_card = ctk.CTkFrame(self)
        progress_card.grid(row=4, column=0, sticky="ew", padx=24, pady=8)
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
        footer.grid(row=5, column=0, sticky="ew", padx=24, pady=(6, 20))
        footer.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            footer,
            text="ZIP: truncate destrutivo. RAR: extração sem truncate com análise de RAM/disco.",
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
        if not self.processando:
            self.drop_card.configure(border_color=("#16A34A", "#4ADE80"))

    def _ao_sair_drop(self, _event):
        self.drop_card.configure(border_color=("#0284C7", "#0EA5E9"))

    def _ao_soltar_arquivo(self, event):
        self._ao_sair_drop(event)
        if self.processando:
            return
        itens = self.tk.splitlist(event.data)
        if not itens:
            return
        caminho = Path(itens[0].strip("{}"))
        if caminho.suffix.lower() not in {".zip", ".rar"} or not caminho.is_file():
            messagebox.showwarning("Arquivo inválido", "Solte um único arquivo .zip ou .rar válido.")
            return
        self._definir_zip(caminho)

    def _definir_zip(self, caminho: Path):
        self.arquivo_zip = caminho
        self.tamanho_inicial = caminho.stat().st_size
        tamanho_fmt = self._formatar_tamanho(self.tamanho_inicial)
        self.analise_rar_atual = None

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
            self.btn_iniciar.configure(text="Extrair e Truncar")
            self.lbl_status.configure(text="Pronto para iniciar")

    def _executar_analise_rar_bg(self, caminho_rar: Path, destino: Path):
        try:
            analise = analisar_rar(caminho_rar, destino)
            self.after(0, self._exibir_analise_rar, caminho_rar, analise)
        except Exception as exc:
            self.after(0, lambda: self.lbl_status.configure(text=f"Aviso RAR: {exc}"))

    def _exibir_analise_rar(self, caminho_rar: Path, analise: AnaliseRar):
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
        caminho = filedialog.askopenfilename(
            title="Selecione o arquivo ZIP ou RAR",
            filetypes=[("Arquivos suportados", "*.zip *.rar"), ("Arquivos ZIP", "*.zip"), ("Arquivos RAR", "*.rar")],
        )
        if caminho:
            self._definir_zip(Path(caminho))

    def _selecionar_destino(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta de destino")
        if pasta:
            self.pasta_destino = Path(pasta)
            self.lbl_dest.configure(text=str(self.pasta_destino))

    def _iniciar_extracao(self):
        if self.processando:
            return
        if not self.arquivo_zip or not self.arquivo_zip.exists():
            messagebox.showwarning("Aviso", "Selecione ou arraste um arquivo .zip ou .rar válido.")
            return

        ext = self.arquivo_zip.suffix.lower()
        if ext == ".rar":
            destino = self.pasta_destino or (self.arquivo_zip.parent / self.arquivo_zip.stem)
            analise = self.analise_rar_atual
            if analise is None:
                try:
                    analise = analisar_rar(self.arquivo_zip, destino)
                    self.analise_rar_atual = analise
                except Exception as exc:
                    messagebox.showerror("Erro ao analisar RAR", str(exc))
                    return

            if analise.excede_disco:
                ok_disco = messagebox.askyesno(
                    "Espaço em disco insuficiente",
                    f"O .rar descompactado (~{self._formatar_tamanho(analise.total_descompactado)}) "
                    f"pode exceder o disco livre ({self._formatar_tamanho(analise.disco_livre)}).\n"
                    "Deseja tentar extrair mesmo assim?",
                )
                if not ok_disco:
                    return

            aviso_ram = (
                "ATENÇÃO: O tamanho descompactado EXCEDE a RAM disponível no sistema "
                f"({self._formatar_tamanho(analise.total_descompactado)} vs "
                f"{self._formatar_tamanho(analise.ram_disponivel)} livre).\n"
                "A extração grava em disco, mas pode causar lentidão/swap.\n\n"
                if analise.excede_ram
                else "Tamanho dentro da RAM disponível (extração grava em disco).\n\n"
            )
            if analise.ratio_compressao > 100:
                aviso_ram += f"Alerta: proporção de compressão muito alta ({analise.ratio_compressao:.1f}x).\n\n"

            remover_rar = messagebox.askyesno(
                "Extração segura de .RAR",
                aviso_ram + f"Deseja apagar '{self.arquivo_zip.name}' APÓS a extração bem-sucedida?",
            )
            self._set_locked(True, is_rar=True)
            threading.Thread(
                target=self._processar_rar_seguro,
                args=(self.arquivo_zip, destino, remover_rar),
                daemon=True,
            ).start()
            return

        ok = messagebox.askyesno(
            "Confirmar extração destrutiva",
            f"'{self.arquivo_zip.name}' será truncado e apagado durante a extração.\n"
            "Faça backup antes se o arquivo for crítico. Continuar?",
        )
        if not ok:
            return

        self._set_locked(True, is_rar=False)
        threading.Thread(target=self._processar_zip_reverso, daemon=True).start()

    def _set_locked(self, locked: bool, is_rar: bool = False):
        self.processando = locked
        estado = "disabled" if locked else "normal"
        texto_btn = "Extraindo..." if locked else ("Extrair RAR" if is_rar else "Extrair e Truncar")
        self.btn_iniciar.configure(state=estado, text=texto_btn)
        self.btn_zip.configure(state=estado)
        self.btn_dest.configure(state=estado)

    def _processar_rar_seguro(self, caminho_rar: Path, destino: Path, remover_apos_sucesso: bool = False):
        try:
            if not HAS_RARFILE:
                raise RuntimeError("Módulo 'rarfile' não instalado.")
            ferramenta = _resolver_ferramenta_rar()
            if not ferramenta:
                raise RuntimeError("UnRAR/7z não encontrado no pacote nem no PATH.")

            rarfile.UNRAR_TOOL = ferramenta
            destino.mkdir(parents=True, exist_ok=True)
            destino_resolvido = destino.resolve()
            tamanho_inicial = caminho_rar.stat().st_size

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
            if remover_apos_sucesso and caminho_rar.exists():
                os.remove(caminho_rar)
                liberado_final = tamanho_inicial

            self.after(0, self._finalizar_sucesso, liberado_final)
        except Exception as e:
            self.after(0, self._finalizar_erro, str(e))

    def _processar_zip_reverso(self):
        caminho_zip = self.arquivo_zip
        destino = self.pasta_destino or (caminho_zip.parent / caminho_zip.stem)
        tamanho_inicial = caminho_zip.stat().st_size

        try:
            destino.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(caminho_zip, "r") as zf:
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

            with open(caminho_zip, "r+b") as f_zip:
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

            if caminho_zip.exists():
                os.remove(caminho_zip)

            self.after(0, self._finalizar_sucesso, tamanho_inicial)

        except Exception as e:
            self.after(0, self._finalizar_erro, str(e))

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
        self._set_locked(False)
        self.progresso.set(1.0)
        self.lbl_free.configure(text=self._formatar_tamanho(tamanho_inicial))
        self.lbl_status.configure(text="Concluído — extração finalizada.")
        messagebox.showinfo("Sucesso", "Extração concluída com sucesso.")

    def _finalizar_erro(self, erro):
        self._set_locked(False)
        self.lbl_status.configure(text=f"Erro: {erro}")
        messagebox.showerror("Erro", f"Falha na extração:\n{erro}")


if __name__ == "__main__":
    app = DescompactadorTruncateApp()
    app.mainloop()