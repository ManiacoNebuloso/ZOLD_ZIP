import os
import struct
import sys
import threading
import zipfile
import zlib
from pathlib import Path
from tkinter import filedialog, messagebox
import customtkinter as ctk

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    DND_FILES = None
    TkinterDnD = None
    HAS_DND = False


def resource_path(relative_path: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative_path


THEME_FILE = resource_path("themes/zerodup_theme.json")

ctk.set_appearance_mode("dark")
if THEME_FILE.exists():
    ctk.set_default_color_theme(str(THEME_FILE))
else:
    ctk.set_default_color_theme("blue")


class CTkDnD(ctk.CTk, TkinterDnD.DnDWrapper if HAS_DND else object):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if HAS_DND:
            self.TkdndVersion = TkinterDnD._require(self)


class DescompactadorTruncateApp(CTkDnD):
    def __init__(self):
        super().__init__()

        self.title("ZOLD ZIP")
        self.geometry("680x590")
        self.minsize(640, 560)

        self.arquivo_zip: Path | None = None
        self.pasta_destino: Path | None = None
        self.tamanho_inicial = 0
        self.processando = False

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
            text="Arraste um arquivo .ZIP para cá" if HAS_DND else "Use o botão abaixo para escolher um .ZIP",
            font=ctk.CTkFont(size=15, weight="bold"),
        )
        self.lbl_drop_titulo.pack()

        self.lbl_drop_sub = ctk.CTkLabel(
            drop_inner,
            text="O arquivo será lido de trás para frente e truncado a cada item extraído",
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
            paths_card, text="Escolher .ZIP", width=125, command=self._selecionar_zip
        )
        self.btn_zip.grid(row=0, column=2, padx=(6, 16), pady=(14, 6))

        ctk.CTkLabel(paths_card, text="Destino", font=ctk.CTkFont(weight="bold")).grid(
            row=1, column=0, sticky="w", padx=(16, 10), pady=(6, 14)
        )
        self.lbl_dest = ctk.CTkLabel(
            paths_card,
            text="Padrão (mesma pasta do .zip)",
            anchor="w",
            text_color=("#475569", "#CBD5E1"),
        )
        self.lbl_dest.grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 14))
        self.btn_dest = ctk.CTkButton(
            paths_card, text="Pasta Destino", width=125, command=self._selecionar_destino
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
            text="Operação destrutiva: interrupção no meio corrompe o restante do .zip.",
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
        if caminho.suffix.lower() != ".zip" or not caminho.is_file():
            messagebox.showwarning("Arquivo inválido", "Solte um único arquivo .zip válido.")
            return
        self._definir_zip(caminho)

    def _definir_zip(self, caminho: Path):
        self.arquivo_zip = caminho
        self.tamanho_inicial = caminho.stat().st_size
        tamanho_fmt = self._formatar_tamanho(self.tamanho_inicial)

        self.lbl_zip.configure(text=f"{caminho.name} ({tamanho_fmt})")
        self.lbl_drop_titulo.configure(text=caminho.name)
        self.lbl_drop_sub.configure(text=str(caminho.parent))

        self.pasta_destino = caminho.parent / caminho.stem
        self.lbl_dest.configure(text=str(self.pasta_destino))

        self.lbl_orig.configure(text=tamanho_fmt)
        self.lbl_free.configure(text="0 B")
        self.lbl_items.configure(text="0 / 0")
        self.progresso.set(0)

    def _formatar_tamanho(self, bytes_val: int) -> str:
        val = float(bytes_val)
        for unidade in ["B", "KB", "MB", "GB", "TB"]:
            if val < 1024:
                return f"{val:.2f} {unidade}"
            val /= 1024
        return f"{val:.2f} PB"

    def _selecionar_zip(self):
        caminho = filedialog.askopenfilename(
            title="Selecione o arquivo ZIP",
            filetypes=[("Arquivos ZIP", "*.zip")],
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
            messagebox.showwarning("Aviso", "Selecione ou arraste um arquivo .zip válido.")
            return

        ok = messagebox.askyesno(
            "Confirmar extração destrutiva",
            f"'{self.arquivo_zip.name}' será truncado e apagado durante a extração.\n"
            "Faça backup antes se o arquivo for crítico. Continuar?",
        )
        if not ok:
            return

        self._set_locked(True)
        threading.Thread(target=self._processar_zip_reverso, daemon=True).start()

    def _set_locked(self, locked: bool):
        self.processando = locked
        estado = "disabled" if locked else "normal"
        self.btn_iniciar.configure(state=estado, text="Extraindo..." if locked else "Extrair e Truncar")
        self.btn_zip.configure(state=estado)
        self.btn_dest.configure(state=estado)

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
    def _extrair_por_offset(self, f_zip, info, destino):
        if info.is_dir():
            (destino / info.filename).mkdir(parents=True, exist_ok=True)
            return

        caminho_saida = destino / info.filename
        caminho_saida.parent.mkdir(parents=True, exist_ok=True)

        f_zip.seek(info.header_offset)
        cabecalho = f_zip.read(30)
        _, _, _, _, _, _, _, _, _, fname_len, extra_len = struct.unpack(
            "<4sHHHHHIIIHH", cabecalho
        )
        f_zip.seek(fname_len + extra_len, os.SEEK_CUR)

        bytes_restantes = info.compress_size
        bloco = 1024 * 1024

        if info.compress_type == zipfile.ZIP_STORED:
            with open(caminho_saida, "wb") as f_out:
                while bytes_restantes > 0:
                    dados = f_zip.read(min(bloco, bytes_restantes))
                    if not dados:
                        break
                    f_out.write(dados)
                    bytes_restantes -= len(dados)
        elif info.compress_type == zipfile.ZIP_DEFLATED:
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
            raise ValueError(f"Compressão não suportada no fallback: {info.compress_type}")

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
        self.lbl_status.configure(text="Concluído — .zip removido e espaço liberado.")
        messagebox.showinfo("Sucesso", "Extração concluída e arquivo original removido.")

    def _finalizar_erro(self, erro):
        self._set_locked(False)
        self.lbl_status.configure(text=f"Erro: {erro}")
        messagebox.showerror("Erro", f"Falha na extração:\n{erro}")


if __name__ == "__main__":
    app = DescompactadorTruncateApp()
    app.mainloop()
