# -*- coding: utf-8 -*-
"""Índice, busca e leitura (por faixa de linhas) da biblioteca de scripts.

Layout: <root>/{verified,drafts,reference}/**/*.py + <root>/meta.json (overrides por id).
O id de um script é o caminho relativo em posix, ex.: "verified/Pranchas__Renumerar.py".
Fontes externas SOMENTE LEITURA (ex.: os botões nativos do pyRevit) entram com o prefixo do nome da fonte:
"pyrevit/pyRevitTools.extension/pyRevit.tab/Modify.panel/edit2.stack/ReNumber.pushbutton/script.py".
"""
import ast
import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path

STATUS_DIRS = ("verified", "drafts", "reference")
SKIP_DIRS = {"_internal", "ODAFileConverter", "__pycache__", ".git"}
BUNDLE_SUFFIXES = (".pushbutton", ".smartbutton", ".splitbutton", ".splitpushbutton", ".pulldown", ".urlbutton", ".invokebutton")
YAML_TEXT = re.compile(r"^(title|tooltip):[ \t]*(?:\|?[ \t]*\n((?:[ \t]+.*\n?)*)|(.+))", re.M)
# termos em português -> termos da API (os scripts do pyRevit são em inglês: "vagas" acha OST_Parking)
SYNONYMS = {"vaga": "parking", "porta": "door", "ambiente": "room", "sala": "room", "prancha": "sheet", "nivel": "level",
            "parede": "wall", "janela": "window", "piso": "floor", "etiqueta": "tag", "cota": "dimension",
            "numerar": "number", "renumerar": "renumber", "vista": "view", "tabela": "schedule", "vinculo": "link"}

# chamadas que o rollback de uma transação NÃO desfaz
ROLLBACK_UNSAFE = {
    ".Export(": "exporta arquivos",
    ".Unload(": "descarrega vínculo",
    ".Reload(": "recarrega vínculo",
    ".LoadFrom(": "recarrega vínculo de outro caminho",
    "OpenDocumentFile": "abre outro documento",
    ".SaveAs(": "salva arquivo",
    ".Save(": "salva arquivo",
    "SynchronizeWithCentral": "sincroniza com o central",
    "os.startfile": "abre pasta/arquivo no Windows",
}
EXTERNAL_PROGRAM = re.compile(r"\bsubprocess\b|os\.system\(|\bPopen\(")


class LibraryError(Exception):
    pass


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tokens(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    out = []
    for tok in re.findall(r"[a-z0-9]+", text):
        out.append(tok[:-1] if len(tok) > 3 and tok.endswith("s") else tok)
    return out


def analyze_source(src):
    """Extrai funções, nomes da API do Revit e flags de uso a partir do código."""
    functions, api = [], set()
    doc = None
    try:
        tree = ast.parse(src)
        doc = ast.get_docstring(tree)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                functions.append(node.name)
            elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("Autodesk.Revit"):
                api.update(a.name for a in node.names)
    except SyntaxError:
        functions = re.findall(r"^\s*(?:def|class)\s+(\w+)", src, re.M)
        for m in re.finditer(r"from\s+Autodesk\.Revit\.\w+\s+import\s+\(?([^)]*?)\)?\s*$", src, re.M | re.S):
            api.update(n.strip() for n in m.group(1).replace("\n", ",").split(",") if n.strip())

    categories = sorted(set(re.findall(r"\bOST_(\w+)", src)))
    form_calls = sorted(set(re.findall(r"\bforms\.(\w+)", src)))
    uses_selection = bool(re.search(r"\.Selection\b", src))
    wpf = bool(re.search(r"WPFWindow|show_dialog|\.ShowDialog\(", src))
    external = bool(EXTERNAL_PROGRAM.search(src))
    unsafe = sorted({why for token, why in ROLLBACK_UNSAFE.items() if token in src})
    if external:
        unsafe.append("executa programa externo")
    writes_model = bool(re.search(r"\bTransaction(?:Group)?\(|revit\.Transaction\(", src))

    if wpf or external:
        headless = "no"
    elif form_calls or uses_selection:
        headless = "needs_answers"
    else:
        headless = "yes"
    if headless == "no":
        dry_run = "none"
    elif unsafe:
        dry_run = "partial"
    else:
        dry_run = "full"

    return {
        "doc": doc,
        "functions": functions,
        "api": sorted(api),
        "form_calls": form_calls,
        "uses_selection": uses_selection,
        "wpf": wpf,
        "writes_model": writes_model,
        "unsafe_calls": unsafe,
        "headless": headless,
        "dry_run": dry_run,
        "categories": categories,
    }


def _bundle_text(script_path):
    """Título e dica do bundle.yaml do botão (pt_br, senão en_us). Leitura simples, sem depender de PyYAML."""
    out = {}
    path = Path(script_path).with_name("bundle.yaml")
    if not path.is_file():
        return out
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return out
    for m in YAML_TEXT.finditer(text):
        key, block, inline = m.group(1), m.group(2), m.group(3)
        if inline:
            out[key] = inline.strip().strip("'\"")
            continue
        langs = dict(re.findall(r"^\s+(\w+):\s*(.+)$", block or "", re.M))
        value = langs.get("pt_br") or langs.get("en_us")
        if value:
            out[key] = value.strip().strip("'\"")
    return out


def _bundle_title(rel):
    """'pyRevitTools.extension/pyRevit.tab/Modify.panel/edit2.stack/ReNumber.pushbutton/script.py' -> 'pyRevit / Modify / ReNumber'."""
    parts = Path(rel).parts[:-1]
    names = []
    for part in parts:
        stem, _, kind = part.rpartition(".")
        if kind in ("tab", "panel") or ("." + kind) in BUNDLE_SUFFIXES:
            names.append(stem)
    return " / ".join(names) or rel


class Library:
    def __init__(self, root, max_read_lines=200, external=None):
        """external = {"pyrevit": Path(".../pyRevit-Master/extensions")}: fontes só de leitura, indexadas pelos botões (script.py)."""
        self.root = Path(root)
        self.max_read_lines = max_read_lines
        self.external = {k: Path(v) for k, v in (external or {}).items() if v and Path(v).is_dir()}
        self._cache = {}
        for status in STATUS_DIRS:
            (self.root / status).mkdir(parents=True, exist_ok=True)

    def is_external(self, script_id):
        return isinstance(script_id, str) and script_id.split("/", 1)[0] in self.external

    def draft_name(self, script_id):
        """Nome do rascunho quando um script de fonte externa é copiado para drafts/ (o arquivo de lá se chama sempre script.py)."""
        if not self.is_external(script_id):
            return Path(script_id).name
        parts = _bundle_title(script_id.split("/", 1)[1]).split(" / ")
        clean = [re.sub(r"[^\w]+", "_", unicodedata.normalize("NFKD", p).encode("ascii", "ignore").decode()).strip("_") for p in parts]
        return "__".join(c for c in clean if c) + ".py"

    # ---- meta ----
    @property
    def meta_path(self):
        return self.root / "meta.json"

    def _meta(self):
        if self.meta_path.is_file():
            return json.loads(self.meta_path.read_text(encoding="utf-8"))
        return {}

    def set_meta(self, script_id, **values):
        meta = self._meta()
        meta.setdefault(script_id, {}).update(values)
        self._write_atomic(self.meta_path, json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True))

    def move_meta(self, old_id, new_id, **values):
        meta = self._meta()
        entry = meta.pop(old_id, {})
        entry.update(values)
        meta[new_id] = entry
        self._write_atomic(self.meta_path, json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True))

    @staticmethod
    def _write_atomic(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, path)

    # ---- resolução de ids ----
    def resolve(self, script_id, must_exist=True, writable=False):
        if not isinstance(script_id, str) or not script_id.endswith(".py"):
            raise LibraryError("id inválido (esperado 'pasta/arquivo.py'): {!r}".format(script_id))
        if "\\" in script_id:
            raise LibraryError("use '/' no id")
        parts = script_id.split("/")
        if ".." in parts or any(p in ("", ".") for p in parts):
            raise LibraryError("id fora da biblioteca: {}".format(script_id))
        if parts[0] in self.external:
            if writable:
                raise LibraryError("{}/ é somente leitura (fonte externa); edite uma cópia em drafts/.".format(parts[0]))
            base = self.external[parts[0]]
            path = (base / "/".join(parts[1:])).resolve()
        elif parts[0] in STATUS_DIRS:
            base = self.root
            path = (self.root / script_id).resolve()
        else:
            raise LibraryError("id fora da biblioteca: {}".format(script_id))
        try:
            path.relative_to(base.resolve())
        except ValueError:
            raise LibraryError("id fora da biblioteca: {}".format(script_id))
        if must_exist and not path.is_file():
            raise LibraryError("script não encontrado: {}".format(script_id))
        return path

    def exists(self, script_id):
        try:
            return self.resolve(script_id).is_file()
        except LibraryError:
            return False

    def source(self, script_id):
        path = self.resolve(script_id)
        text = path.read_text(encoding="utf-8-sig")
        return text.replace("\r\n", "\n"), sha256_text(text.replace("\r\n", "\n"))

    def write_source(self, script_id, text):
        path = self.resolve(script_id, must_exist=False, writable=True)
        self._write_atomic(path, text)

    def delete(self, script_id):
        self.resolve(script_id, writable=True).unlink()

    # ---- índice ----
    def _iter_ids(self):
        for status in STATUS_DIRS:
            base = self.root / status
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                for fn in sorted(filenames):
                    if fn.endswith(".py"):
                        yield Path(dirpath, fn).relative_to(self.root).as_posix()
        for name, base in sorted(self.external.items()):
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                if "script.py" in filenames and Path(dirpath).name.endswith(BUNDLE_SUFFIXES):
                    yield name + "/" + Path(dirpath, "script.py").relative_to(base).as_posix()

    def _analyzed(self, script_id):
        """analyze_source com cache por (caminho, data de modificação): a fonte do pyRevit tem centenas de botões."""
        path = self.resolve(script_id)
        key = (str(path), path.stat().st_mtime_ns)
        hit = self._cache.get(script_id)
        if hit and hit[0] == key:
            return hit[1]
        src, sha = self.source(script_id)
        value = (src, sha, analyze_source(src))
        self._cache[script_id] = (key, value)
        return value

    def entry(self, script_id):
        src, sha, info = self._analyzed(script_id)
        meta = self._meta().get(script_id, {})
        status = script_id.split("/")[0]
        if self.is_external(script_id):
            bundle = _bundle_text(self.resolve(script_id))
            title = bundle.get("title") or _bundle_title(script_id.split("/", 1)[1])
            path_title = _bundle_title(script_id.split("/", 1)[1])
            summary = "{} ({}): {}".format(title, path_title, bundle.get("tooltip") or (info["doc"] or "").split("\n")[0] or "botão nativo")
            meta = dict(meta, origin=meta.get("origin", status))
        else:
            title = Path(script_id).stem.replace("__", " / ").replace("_", " ")
            summary = meta.get("summary") or (info["doc"] or "").split("\n")[0] or title
        dry_run = meta.get("dry_run", info["dry_run"])
        entry = {
            "id": script_id,
            "status": status,
            "origin": meta.get("origin", "unknown"),
            "lines": src.count("\n") + 1,
            "sha": sha[:12],
            "summary": summary,
            "functions": info["functions"][:12],
            "api": info["api"],
            "writes_model": info["writes_model"],
            "headless": meta.get("headless", info["headless"]),
            "dry_run": dry_run,
            "unsafe_calls": info["unsafe_calls"],
            "interactive_calls": info["form_calls"],
            "categories": info["categories"][:20],
        }
        return entry

    def list_all(self, status=None):
        out = []
        for sid in self._iter_ids():
            if status and not sid.startswith(status + "/"):
                continue
            out.append(self.entry(sid))
        return out

    def search(self, query="", status=None, limit=8):
        q = set(_tokens(query))
        q |= {SYNONYMS[t] for t in q if t in SYNONYMS}
        scored = []
        for e in self.list_all(status):
            if not q:
                score = 1
            else:
                name_t = set(_tokens(e["id"]))
                sum_t = set(_tokens(e["summary"]))
                fn_t = set(t for f in e["functions"] for t in _tokens(f))
                api_t = set(t for a in e["api"] + e.get("categories", []) for t in _tokens(a))
                score = 5 * len(q & name_t) + 3 * len(q & sum_t) + 2 * len(q & fn_t) + 2 * len(q & api_t)
            if score:
                scored.append((score, e))
        scored.sort(key=lambda p: (-p[0], p[1]["id"]))
        results = []
        for score, e in scored[: max(1, min(int(limit), 25))]:
            results.append(
                {
                    "id": e["id"],
                    "status": e["status"],
                    "summary": e["summary"][:140],
                    "dry_run": e["dry_run"],
                    "headless": e["headless"],
                    "functions": e["functions"][:6],
                    "score": score,
                }
            )
        return results

    def read(self, script_id, start=1, end=None):
        src, sha = self.source(script_id)
        lines = src.split("\n")
        total = len(lines)
        start = max(1, int(start or 1))
        end = total if end is None else min(total, int(end))
        truncated = False
        if end - start + 1 > self.max_read_lines:
            end = start + self.max_read_lines - 1
            truncated = True
        if start > total:
            raise LibraryError("início além do fim do arquivo ({} linhas)".format(total))
        body = "\n".join("{:>4}: {}".format(i, lines[i - 1]) for i in range(start, end + 1))
        return {
            "id": script_id,
            "sha": sha[:12],
            "start": start,
            "end": end,
            "total_lines": total,
            "truncated": truncated,
            "text": body,
        }
