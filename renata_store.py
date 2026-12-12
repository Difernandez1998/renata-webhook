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
-- RENATA V2.3.3 — pendências persistentes (fila): criada != enviada !=
-- entregue != resolvida. Base para os avisos da V2.3.4.
CREATE TABLE IF NOT EXISTS pendencias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contato TEXT NOT NULL,
    oportunidade_codigo TEXT,
    tipo TEXT NOT NULL,
    descricao TEXT,
    estado TEXT NOT NULL DEFAULT 'criada',
    criada_em TEXT NOT NULL,
    atualizada_em TEXT NOT NULL,
    resolvida_em TEXT
);
CREATE INDEX IF NOT EXISTS idx_pendencias_contato
    ON pendencias (contato, estado);
-- RENATA V2.3.3 — auditoria administrativa (comandos, ecos, controle).
CREATE TABLE IF NOT EXISTS auditoria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    em TEXT NOT NULL,
    ator TEXT NOT NULL,
    acao TEXT NOT NULL,
    contato TEXT,
    oportunidade_codigo TEXT,
    detalhe TEXT
);
-- RENATA V2.3.3 — registro de ecos do app (smb_message_echoes), sem
-- conteúdo da mensagem (só metadados) para comprovação ao vivo.
CREATE TABLE IF NOT EXISTS ecos (
    eco_id TEXT PRIMARY KEY,
    contato TEXT,
    tipo TEXT,
    recebido_em TEXT NOT NULL
);
-- RENATA V2.3.3 — idempotência dos comandos administrativos.
CREATE TABLE IF NOT EXISTS comandos_admin (
    message_id TEXT PRIMARY KEY,
    comando TEXT,
    resultado TEXT,
    processado_em TEXT NOT NULL
);
"""

ESTADOS_PENDENCIA = frozenset({"criada", "enviada", "entregue", "resolvida"})
RESPONSAVEIS = frozenset({"renata", "alex"})
SCHEMA_VERSAO = 3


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
            # V2.3.3: backup ANTES de migrar um banco existente com dados.
            precisa_migrar = self._precisa_migrar_v233()
            if precisa_migrar:
                try:
                    self._backup_pre_migracao()
                except Exception:
                    pass  # backup é proteção extra; migração é aditiva
            self._conn.executescript(_SCHEMA)
            self._migrar_v233()
            self._conn.commit()

    # -- migração V2.3.3 -------------------------------------------------
    def _colunas(self, tabela):
        rows = self._conn.execute(
            "PRAGMA table_info(%s)" % tabela).fetchall()
        return {r["name"] for r in rows}

    def _precisa_migrar_v233(self):
        try:
            tabelas = {r["name"] for r in self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if "contatos" not in tabelas:
                return False
            n = self._conn.execute(
                "SELECT COUNT(*) AS n FROM contatos").fetchone()["n"]
            if not n:
                return False
            if "oportunidades" in tabelas and \
                    "codigo" not in self._colunas("oportunidades"):
                return True
            return "pendencias" not in tabelas
        except sqlite3.DatabaseError:
            return False

    def _backup_pre_migracao(self):
        destino_dir = os.path.join(os.path.dirname(self.db_path), "backups")
        os.makedirs(destino_dir, exist_ok=True)
        nome = "renata-pre-v233-%s.db" % datetime.now(
            timezone.utc).strftime("%Y%m%d-%H%M%S")
        self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        shutil.copyfile(self.db_path, os.path.join(destino_dir, nome))

    def _migrar_v233(self):
        """Migração aditiva e idempotente: oportunidades ganham codigo
        (DF-###) e responsavel; NENHUM contato é desbloqueado —
        responsavel='alex' para quem estava HUMANO_ATIVO ou
        AGUARDANDO_PRODUTOR. Reversível: colunas/tabelas novas podem ser
        ignoradas pela V2.3.2 (backup pré-migração em backups/)."""
        cols = self._colunas("oportunidades")
        if "codigo" not in cols:
            self._conn.execute(
                "ALTER TABLE oportunidades ADD COLUMN codigo TEXT")
        if "responsavel" not in cols:
            self._conn.execute(
                "ALTER TABLE oportunidades ADD COLUMN responsavel"
                " TEXT NOT NULL DEFAULT 'renata'")
        self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_oportunidades_codigo"
            " ON oportunidades (codigo) WHERE codigo IS NOT NULL")
        # Backfill de códigos em ordem de criação.
        sem_codigo = self._conn.execute(
            "SELECT id FROM oportunidades WHERE codigo IS NULL"
            " ORDER BY id").fetchall()
        for row in sem_codigo:
            self._conn.execute(
                "UPDATE oportunidades SET codigo = ? WHERE id = ?",
                (self._proximo_codigo_locked(), row["id"]))
        # Responsável conforme o estado de atendimento do contato.
        self._conn.execute(
            "UPDATE oportunidades SET responsavel = 'alex'"
            " WHERE contato IN (SELECT contato FROM contatos WHERE"
            " estado_atendimento IN ('HUMANO_ATIVO',"
            " 'AGUARDANDO_PRODUTOR'))")
        self._conn.execute(
            "INSERT OR REPLACE INTO metricas (chave, valor, atualizado_em)"
            " VALUES ('schema_versao', ?, ?)",
            (str(SCHEMA_VERSAO), _agora_iso()))

    def _proximo_codigo_locked(self):
        row = self._conn.execute(
            "SELECT valor FROM metricas WHERE chave = 'seq_codigo_df'"
        ).fetchone()
        try:
            seq = int(row["valor"]) if row else 100
        except (TypeError, ValueError):
            seq = 100
        seq += 1
        self._conn.execute(
            "INSERT OR REPLACE INTO metricas (chave, valor, atualizado_em)"
            " VALUES ('seq_codigo_df', ?, ?)", (str(seq), _agora_iso()))
        return "DF-%d" % seq

    def proximo_codigo(self):
        """Próximo código de atendimento DF-### (persistente)."""
        with self._lock:
            codigo = self._proximo_codigo_locked()
            self._conn.commit()
            return codigo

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
    def save_oportunidade(self, contato, dados_dict, oportunidade_id=None,
                          status="aberta", codigo=None, responsavel=None):
        """Insere ou atualiza uma oportunidade e retorna o id.

        Sem ``oportunidade_id`` cria uma nova (com codigo DF-### gerado
        se não informado); com ele, atualiza a existente (ou cria com
        esse id, se nao existir). codigo/responsavel só são gravados
        quando informados (atualização) ou na criação.
        """
        if responsavel is not None and responsavel not in RESPONSAVEIS:
            raise ValueError("responsavel invalido: %r" % (responsavel,))
        agora = _agora_iso()
        dados_json = json.dumps(dados_dict, ensure_ascii=False)
        with self._lock:
            if oportunidade_id is not None:
                sets = "dados_json = ?, status = ?, atualizada_em = ?"
                params = [dados_json, status, agora]
                if codigo is not None:
                    sets += ", codigo = ?"
                    params.append(codigo)
                if responsavel is not None:
                    sets += ", responsavel = ?"
                    params.append(responsavel)
                params.append(oportunidade_id)
                cur = self._conn.execute(
                    "UPDATE oportunidades SET %s WHERE id = ?" % sets, params)
                if cur.rowcount == 0:
                    self._conn.execute(
                        "INSERT INTO oportunidades"
                        " (id, contato, dados_json, status, criada_em,"
                        " atualizada_em, codigo, responsavel)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (oportunidade_id, contato, dados_json, status,
                         agora, agora,
                         codigo or self._proximo_codigo_locked(),
                         responsavel or "renata"),
                    )
                self._conn.commit()
                return oportunidade_id
            cur = self._conn.execute(
                "INSERT INTO oportunidades"
                " (contato, dados_json, status, criada_em, atualizada_em,"
                " codigo, responsavel)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (contato, dados_json, status, agora, agora,
                 codigo or self._proximo_codigo_locked(),
                 responsavel or "renata"),
            )
            self._conn.commit()
            return cur.lastrowid

    @staticmethod
    def _opp_dict(row):
        return {
            "id": row["id"],
            "contato": row["contato"],
            "dados": json.loads(row["dados_json"]),
            "status": row["status"],
            "criada_em": row["criada_em"],
            "atualizada_em": row["atualizada_em"],
            "codigo": row["codigo"],
            "responsavel": row["responsavel"],
        }

    def list_oportunidades(self, contato):
        """Lista as oportunidades de um contato (dicts com id, contato,
        dados decodificados, status, criada_em, atualizada_em, codigo,
        responsavel)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM oportunidades WHERE contato = ? ORDER BY id",
                (contato,),
            ).fetchall()
        return [self._opp_dict(r) for r in rows]

    def get_oportunidade_por_codigo(self, codigo):
        """Oportunidade pelo código DF-### (dict) ou None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM oportunidades WHERE codigo = ?",
                (str(codigo or "").upper(),)).fetchone()
        return self._opp_dict(row) if row else None

    def list_oportunidades_abertas(self):
        """Oportunidades não encerradas (para /pendentes)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM oportunidades WHERE status != 'encerrada'"
                " ORDER BY id").fetchall()
        return [self._opp_dict(r) for r in rows]

    def atualizar_oportunidade(self, codigo, status=None, responsavel=None):
        """Atualiza status/responsavel da oportunidade do código.
        Retorna True se existia."""
        if responsavel is not None and responsavel not in RESPONSAVEIS:
            raise ValueError("responsavel invalido: %r" % (responsavel,))
        sets, params = ["atualizada_em = ?"], [_agora_iso()]
        if status is not None:
            sets.append("status = ?")
            params.append(status)
        if responsavel is not None:
            sets.append("responsavel = ?")
            params.append(responsavel)
        params.append(str(codigo or "").upper())
        with self._lock:
            cur = self._conn.execute(
                "UPDATE oportunidades SET %s WHERE codigo = ?"
                % ", ".join(sets), params)
            self._conn.commit()
            return cur.rowcount > 0

    # -- pendências (V2.3.3) -------------------------------------------
    def criar_pendencia(self, contato, tipo, descricao=None,
                        oportunidade_codigo=None):
        agora = _agora_iso()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO pendencias (contato, oportunidade_codigo,"
                " tipo, descricao, estado, criada_em, atualizada_em)"
                " VALUES (?, ?, ?, ?, 'criada', ?, ?)",
                (contato, oportunidade_codigo, tipo, descricao,
                 agora, agora))
            self._conn.commit()
            return cur.lastrowid

    def atualizar_estado_pendencia(self, pendencia_id, estado):
        if estado not in ESTADOS_PENDENCIA:
            raise ValueError("estado de pendencia invalido: %r" % (estado,))
        agora = _agora_iso()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE pendencias SET estado = ?, atualizada_em = ?,"
                " resolvida_em = ? WHERE id = ?",
                (estado, agora,
                 agora if estado == "resolvida" else None, pendencia_id))
            self._conn.commit()
            return cur.rowcount > 0

    def list_pendencias(self, contato=None, apenas_abertas=True):
        sql = "SELECT * FROM pendencias"
        cond, params = [], []
        if contato:
            cond.append("contato = ?")
            params.append(contato)
        if apenas_abertas:
            cond.append("estado != 'resolvida'")
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY id"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # -- auditoria / ecos / comandos (V2.3.3) ---------------------------
    def registrar_auditoria(self, ator, acao, contato=None,
                            oportunidade_codigo=None, detalhe=None):
        with self._lock:
            self._conn.execute(
                "INSERT INTO auditoria (em, ator, acao, contato,"
                " oportunidade_codigo, detalhe) VALUES (?, ?, ?, ?, ?, ?)",
                (_agora_iso(), ator, acao, contato, oportunidade_codigo,
                 detalhe))
            self._conn.commit()

    def list_auditoria(self, limite=100):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM auditoria ORDER BY id DESC LIMIT ?",
                (int(limite),)).fetchall()
        return [dict(r) for r in rows]

    def registrar_eco(self, eco_id, contato=None, tipo=None):
        """Registra um eco do app (idempotente por eco_id).
        Retorna True se é novo, False se já registrado."""
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO ecos (eco_id, contato, tipo,"
                " recebido_em) VALUES (?, ?, ?, ?)",
                (str(eco_id), contato, tipo, _agora_iso()))
            self._conn.commit()
            return cur.rowcount > 0

    def list_ecos(self, limite=50):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ecos ORDER BY recebido_em DESC LIMIT ?",
                (int(limite),)).fetchall()
        return [dict(r) for r in rows]

    def comando_ja_processado(self, message_id):
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM comandos_admin WHERE message_id = ?",
                (str(message_id),)).fetchone()
        return row is not None

    def marcar_comando_processado(self, message_id, comando=None,
                                  resultado=None):
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO comandos_admin (message_id,"
                " comando, resultado, processado_em) VALUES (?, ?, ?, ?)",
                (str(message_id), comando, resultado, _agora_iso()))
            self._conn.commit()
            return cur.rowcount > 0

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
