"""Armazenamento persistente da RENATA V2 (Banda Di Fernandez).

Substitui os arquivos JSON de estado (api/estado/) por SQLite, para que o
estado sobreviva a reinicios do Render (disco efemero do plano Free).

Uso apenas biblioteca padrao: sqlite3, json, os, shutil, time, threading.

Tabelas
-------
contatos
    Um registro por contato de WhatsApp. O dict completo de estado da
    conversa (status "01"-"09", etapa 1-14, dados do evento, historico,
    processados, ficha etc.) fica serializado em ``estado_json``.
    ``estado_atendimento`` e o estado do atendimento V2:
    AUTOMATICO | AGUARDANDO_CLIENTE | AGUARDANDO_PRODUTOR |
    HUMANO_ATIVO | CONCLUIDO | BLOQUEADO.
oportunidades
    Memoria por EVENTO: um contato pode ter varias oportunidades
    (cada uma com seus proprios dados de evento).
mensagens_processadas
    Deduplicacao do webhook (message_id ja processado).
ativacao
    Marca d'agua unica (id=1): instante de ativacao da Renata.
metricas
    Contadores/indicadores chave-valor (ex.: total_atendimentos).

Migracao
--------
``migrate_from_json(estado_dir)`` importa os *.json de contato, o
.processados_webhook.json e o .ativacao existentes, sem apagar os
arquivos originais.

Nenhum dado sensivel (token, secret, CPF/RG, config.json) passa por aqui.
"""

import json
import os
import shutil
import sqlite3
import threading
from datetime import datetime
import time
from datetime import datetime, timezone

# Diretorio de estado historico (JSONs) — mesmo usado por renata.py/webhook.py.
DEFAULT_ESTADO_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "api", "estado"
)

ESTADOS_ATENDIMENTO = frozenset(
    {
        "AUTOMATICO",
        "AGUARDANDO_CLIENTE",
        "AGUARDANDO_PRODUTOR",
        "HUMANO_ATIVO",
        "CONCLUIDO",
        "BLOQUEADO",
    }
)

ESTADO_ATENDIMENTO_PADRAO = "AUTOMATICO"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS contatos (
    contato TEXT PRIMARY KEY,
    estado_json TEXT NOT NULL,
    estado_atendimento TEXT NOT NULL DEFAULT 'AUTOMATICO',
    atualizado_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS oportunidades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contato TEXT NOT NULL,
    dados_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'aberta',
    criada_em TEXT NOT NULL,
    atualizada_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mensagens_processadas (
    message_id TEXT PRIMARY KEY,
    contato TEXT,
    processada_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ativacao (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    ativacao_em TEXT
);
CREATE TABLE IF NOT EXISTS metricas (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_oportunidades_contato
    ON oportunidades (contato);
CREATE INDEX IF NOT EXISTS idx_processadas_em
    ON mensagens_processadas (processada_em);
"""


def _agora_iso():
    return datetime.now(timezone.utc).isoformat()


class RenataStore:
    """Acesso serializado (thread-safe) ao SQLite da Renata."""

    def __init__(self, db_path=None):
        if db_path is None:
            db_path = os.environ.get("RENATA_DB_PATH") or os.path.join(
                DEFAULT_ESTADO_DIR, "renata.db"
            )
        self.db_path = os.path.abspath(db_path)
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._conn = None
        try:
            self._conectar()
        except sqlite3.DatabaseError:
            # CORREÇÃO GAP-1 (11/12/2026): banco corrompido derrubava a
            # inicialização e o serviço não subia. Quarentena: move o
            # arquivo corrompido (e -wal/-shm) para
            # <nome>.corrompido-<timestamp> e recria um banco vazio —
            # perde-se o histórico, mas o serviço volta a atender.
            self._quarentenar_corrompido()
            self._conectar()

    def _conectar(self):
        """Abre a conexão e garante o schema (levanta DatabaseError se o
        arquivo não for um banco SQLite válido)."""
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def _quarentenar_corrompido(self):
        """Move o banco corrompido (e -wal/-shm) para quarentena."""
        if self._conn is not None:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
            self._conn = None
        sufixo = datetime.now().strftime("%Y%m%d-%H%M%S")
        for extra in ("", "-wal", "-shm"):
            origem = self.db_path + extra
            if os.path.isfile(origem):
                destino = "%s.corrompido-%s%s" % (self.db_path, sufixo, extra)
                try:
                    os.rename(origem, destino)
                except OSError:
                    pass

    # -- contexto ------------------------------------------------------
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def close(self):
        """Fecha a conexao com o banco."""
        with self._lock:
            if getattr(self, "_conn", None) is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    # -- contatos ------------------------------------------------------
    def save_contact(self, contato, estado_dict, estado_atendimento=None):
        """Grava o estado completo de um contato (INSERT OR REPLACE).

        Se ``estado_atendimento`` nao for informado, mantem o valor ja
        gravado; se o contato ainda nao existir, usa 'AUTOMATICO'.
        """
        if estado_atendimento is not None and estado_atendimento not in ESTADOS_ATENDIMENTO:
            raise ValueError(
                "estado_atendimento invalido: %r (validos: %s)"
                % (estado_atendimento, sorted(ESTADOS_ATENDIMENTO))
            )
        with self._lock:
            if estado_atendimento is None:
                row = self._conn.execute(
                    "SELECT estado_atendimento FROM contatos WHERE contato = ?",
                    (contato,),
                ).fetchone()
                estado_atendimento = (
                    row["estado_atendimento"]
                    if row is not None
                    else ESTADO_ATENDIMENTO_PADRAO
                )
            self._conn.execute(
                "INSERT OR REPLACE INTO contatos"
                " (contato, estado_json, estado_atendimento, atualizado_em)"
                " VALUES (?, ?, ?, ?)",
                (
                    contato,
                    json.dumps(estado_dict, ensure_ascii=False),
                    estado_atendimento,
                    _agora_iso(),
                ),
            )
            self._conn.commit()

    def load_contact(self, contato):
        """Retorna o dict de estado do contato, ou None se nao existir."""
        with self._lock:
            row = self._conn.execute(
                "SELECT estado_json FROM contatos WHERE contato = ?", (contato,)
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["estado_json"])

    def get_estado_atendimento(self, contato):
        """Estado de atendimento V2 do contato ('AUTOMATICO' se nao existir)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT estado_atendimento FROM contatos WHERE contato = ?",
                (contato,),
            ).fetchone()
        return row["estado_atendimento"] if row is not None else ESTADO_ATENDIMENTO_PADRAO

    def set_estado_atendimento(self, contato, novo_estado):
        """Troca o estado de atendimento V2 do contato.

        Levanta ValueError se ``novo_estado`` nao for um dos estados
        validos. Se o contato ainda nao existir, cria o registro com
        estado vazio ({}) para nao perder a transicao.
        """
        if novo_estado not in ESTADOS_ATENDIMENTO:
            raise ValueError(
                "estado_atendimento invalido: %r (validos: %s)"
                % (novo_estado, sorted(ESTADOS_ATENDIMENTO))
            )
        with self._lock:
            row = self._conn.execute(
                "SELECT estado_json FROM contatos WHERE contato = ?", (contato,)
            ).fetchone()
            estado_json = row["estado_json"] if row is not None else "{}"
            self._conn.execute(
                "INSERT OR REPLACE INTO contatos"
                " (contato, estado_json, estado_atendimento, atualizado_em)"
                " VALUES (?, ?, ?, ?)",
                (contato, estado_json, novo_estado, _agora_iso()),
            )
            self._conn.commit()

    def list_contacts(self):
        """Lista os contatos (strings) com estado gravado."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT contato FROM contatos ORDER BY contato"
            ).fetchall()
        return [row["contato"] for row in rows]

    # -- oportunidades -------------------------------------------------
    def save_oportunidade(self, contato, dados_dict, oportunidade_id=None, status="aberta"):
        """Insere ou atualiza uma oportunidade e retorna o id.

        Sem ``oportunidade_id`` cria uma nova; com ele, atualiza a
        existente (ou cria com esse id, se nao existir).
        """
        agora = _agora_iso()
        dados_json = json.dumps(dados_dict, ensure_ascii=False)
        with self._lock:
            if oportunidade_id is not None:
                cur = self._conn.execute(
                    "UPDATE oportunidades SET dados_json = ?, status = ?,"
                    " atualizada_em = ? WHERE id = ?",
                    (dados_json, status, agora, oportunidade_id),
                )
                if cur.rowcount == 0:
                    self._conn.execute(
                        "INSERT INTO oportunidades"
                        " (id, contato, dados_json, status, criada_em, atualizada_em)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (oportunidade_id, contato, dados_json, status, agora, agora),
                    )
                self._conn.commit()
                return oportunidade_id
            cur = self._conn.execute(
                "INSERT INTO oportunidades"
                " (contato, dados_json, status, criada_em, atualizada_em)"
                " VALUES (?, ?, ?, ?, ?)",
                (contato, dados_json, status, agora, agora),
            )
            self._conn.commit()
            return cur.lastrowid

    def list_oportunidades(self, contato):
        """Lista as oportunidades de um contato (dicts com id, contato,
        dados decodificados, status, criada_em, atualizada_em)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, contato, dados_json, status, criada_em, atualizada_em"
                " FROM oportunidades WHERE contato = ? ORDER BY id",
                (contato,),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "contato": row["contato"],
                "dados": json.loads(row["dados_json"]),
                "status": row["status"],
                "criada_em": row["criada_em"],
                "atualizada_em": row["atualizada_em"],
            }
            for row in rows
        ]

    # -- deduplicacao --------------------------------------------------
    def is_processed(self, message_id):
        """True se o message_id ja foi registrado como processado."""
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM mensagens_processadas WHERE message_id = ?",
                (message_id,),
            ).fetchone()
        return row is not None

    def mark_processed(self, message_id, contato=None):
        """Registra um message_id como processado (INSERT OR IGNORE)."""
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO mensagens_processadas"
                " (message_id, contato, processada_em) VALUES (?, ?, ?)",
                (message_id, contato, time.time()),
            )
            self._conn.commit()

    def prune_processed(self, keep=2000):
        """Mantem so os ``keep`` message_ids mais recentes; retorna
        quantos foram removidos."""
        with self._lock:
            if keep <= 0:
                cur = self._conn.execute("DELETE FROM mensagens_processadas")
            else:
                cur = self._conn.execute(
                    "DELETE FROM mensagens_processadas WHERE message_id NOT IN"
                    " (SELECT message_id FROM mensagens_processadas"
                    "  ORDER BY processada_em DESC, rowid DESC LIMIT ?)",
                    (keep,),
                )
            self._conn.commit()
            return cur.rowcount

    # -- ativacao ------------------------------------------------------
    def get_ativacao(self):
        """Marca d'agua de ativacao (string ISO) ou None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT ativacao_em FROM ativacao WHERE id = 1"
            ).fetchone()
        return row["ativacao_em"] if row is not None else None

    def set_ativacao(self, iso_str):
        """Grava a marca d'agua de ativacao (id=1)."""
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO ativacao (id, ativacao_em) VALUES (1, ?)",
                (iso_str,),
            )
            self._conn.commit()

    # -- metricas ------------------------------------------------------
    def get_metrica(self, chave):
        """Valor (str) da metrica, ou None se nao existir."""
        with self._lock:
            row = self._conn.execute(
                "SELECT valor FROM metricas WHERE chave = ?", (chave,)
            ).fetchone()
        return row["valor"] if row is not None else None

    def set_metrica(self, chave, valor):
        """Grava a metrica (valor convertido para str)."""
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO metricas (chave, valor, atualizado_em)"
                " VALUES (?, ?, ?)",
                (chave, str(valor), _agora_iso()),
            )
            self._conn.commit()

    def inc_metrica(self, chave, delta=1):
        """Incrementa a metrica em ``delta`` e retorna o novo valor (int)."""
        with self._lock:
            atual = self.get_metrica(chave)
            try:
                novo = int(atual) if atual is not None else 0
            except (TypeError, ValueError):
                novo = 0
            novo += delta
            self.set_metrica(chave, novo)
            return novo

    # -- backup --------------------------------------------------------
    def backup(self, dest_dir=None):
        """Copia o .db (e o -wal, se existir) para ``dest_dir``.

        Padrao: <dir do db>/backups/, com o nome
        renata-AAAAMMDD-HHMMSS.db. Faz checkpoint WAL antes de copiar.
        Retorna o caminho do arquivo de backup.
        """
        if dest_dir is None:
            dest_dir = os.path.join(os.path.dirname(self.db_path), "backups")
        os.makedirs(dest_dir, exist_ok=True)
        nome = "renata-%s.db" % datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        destino = os.path.join(dest_dir, nome)
        with self._lock:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            shutil.copyfile(self.db_path, destino)
            wal = self.db_path + "-wal"
            if os.path.exists(wal):
                shutil.copyfile(wal, destino + "-wal")
        return destino

    # -- migracao ------------------------------------------------------
    def migrate_from_json(self, estado_dir):
        """Importa o estado JSON legado para o SQLite.

        Le os *.json do ``estado_dir`` (cada um e o dict de estado de um
        contato, com campo "contato"), o .processados_webhook.json
        (dict message_id -> timestamp) e o .ativacao (string ISO).
        Nao apaga os arquivos originais. Retorna
        {"contatos": N, "processados": M, "ativacao": True/False}.
        """
        estado_dir = os.path.abspath(estado_dir)
        contatos = 0
        processados = 0
        ativacao = False

        if os.path.isdir(estado_dir):
            for nome in sorted(os.listdir(estado_dir)):
                if not nome.endswith(".json") or nome.startswith("."):
                    continue
                caminho = os.path.join(estado_dir, nome)
                if not os.path.isfile(caminho):
                    continue
                try:
                    with open(caminho, encoding="utf-8") as fh:
                        estado = json.load(fh)
                except (OSError, ValueError):
                    continue
                if not isinstance(estado, dict):
                    continue
                contato = estado.get("contato") or os.path.splitext(nome)[0]
                if not contato:
                    continue
                estado_atendimento = estado.get("estado_atendimento")
                if estado_atendimento not in ESTADOS_ATENDIMENTO:
                    estado_atendimento = None
                # Ids ja processados guardados dentro do estado do contato.
                for mid in estado.get("processados") or []:
                    if isinstance(mid, str):
                        self.mark_processed(mid, contato)
                self.save_contact(contato, estado, estado_atendimento)
                contatos += 1

            proc_path = os.path.join(estado_dir, ".processados_webhook.json")
            if os.path.isfile(proc_path):
                try:
                    with open(proc_path, encoding="utf-8") as fh:
                        dados = json.load(fh)
                except (OSError, ValueError):
                    dados = None
                if isinstance(dados, dict):
                    for mid in dados:
                        self.mark_processed(str(mid))
                        processados += 1

            ativ_path = os.path.join(estado_dir, ".ativacao")
            if os.path.isfile(ativ_path):
                try:
                    with open(ativ_path, encoding="utf-8") as fh:
                        iso = fh.read().strip()
                except OSError:
                    iso = ""
                if iso:
                    self.set_ativacao(iso)
                    ativacao = True

        return {"contatos": contatos, "processados": processados, "ativacao": ativacao}
