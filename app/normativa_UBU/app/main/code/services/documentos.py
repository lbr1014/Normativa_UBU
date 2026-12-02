"""
Autora: Lydia Blanco Ruiz
Script para gestionar documentos PDF, su sincronización, conversión a Markdown e indexación en la base de datos vectorial.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.exc import SQLAlchemyError
from werkzeug.utils import secure_filename

from app.main.code.extensions import db
from app.main.code.model.chunk import Chunk
from app.main.code.model.documento import STATUS_WITH_MARKDOWN, Documento
from app.main.code.model.embedding import Embedding
from app.main.code.services.markdown.Conversion_markdown import OCR_FAILURE_MARKER, get_pdf_page_count

ALLOWED_EXT = {".pdf"}
MADRID_TZ = ZoneInfo("Europe/Madrid")
logger = logging.getLogger(__name__)
DOCUMENTOS_RECOVERABLE_ERRORS = (OSError, RuntimeError, SQLAlchemyError, ValueError)
REMOTE_CHUNKS_DELETE_ERROR = "No se pudieron eliminar chunks remotos de %s"
UPLOAD_RESTORE_POSITION_ERROR = "Upload: could not restore stream position (%s): %s"


@dataclass(frozen=True)
class DocumentMetadata:
    """
    Metadatos documentales inferidos desde Markdown convertido.
    """

    title: str = ""
    date: str = ""
    issuing_body: str = ""
    document_code: str = ""


METADATA_SCAN_LINE_LIMIT = 140
TITLE_MAX_LENGTH = 220
DOCUMENT_CODE_PATTERNS = (
    re.compile(r"\bCSV\s*[:\-]?\s*([A-Z0-9\-/]{8,})\b", re.IGNORECASE),
    re.compile(r"\bC[ÓO]DIGO\s+SEGURO\s+DE\s+VERIFICACI[ÓO]N\s*[:\-]?\s*([A-Z0-9\-/]{8,})\b", re.IGNORECASE),
    re.compile(r"\bEXP(?:EDIENTE)?\.?\s*(?:N[ÚU]M\.?|N[ºO]\.?|:)?\s*([A-Z0-9][A-Z0-9./\-_ ]{2,60})", re.IGNORECASE),
)
DATE_PATTERNS = (
    re.compile(r"\bFECHA\s*:\s*(\d{1,2}/\d{1,2}/\d{4})(?:\s+\d{1,2}:\d{2})?", re.IGNORECASE),
    re.compile(r"\b(\d{1,2}\s+de\s+[a-záéíóúñ]+\s+de\s+\d{4})\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,2}/\d{1,2}/\d{4})\b"),
)
ISSUING_BODY_PATTERNS = (
    re.compile(r"\b(UNIVERSIDAD\s+DE\s+BURGOS)\b", re.IGNORECASE),
    re.compile(r"\b(SECRETAR[ÍI]A\s+GENERAL)\b", re.IGNORECASE),
    re.compile(r"\b(VICERRECTORADO\s+DE\s+[^#\n]{3,90})", re.IGNORECASE),
    re.compile(r"\b(GERENCIA|RECTORADO|CONSEJO\s+DE\s+GOBIERNO|CLAUSTRO\s+UNIVERSITARIO)\b", re.IGNORECASE),
)

class JobCancelledError(RuntimeError):
    """
    Excepción lanzada cuando un proceso largo se cancela manualmente.
    """


def sha256_file(path: Path) -> str:
    """
    Calcula el hash SHA-256 de un archivo.

    Args:
        path: Ruta del archivo cuyo contenido se va a resumir.

    Returns:
        El hash SHA-256 del archivo en formato hexadecimal.
    """
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)

    return h.hexdigest()

def _normalize_text(value: str) -> str:
    """
    Normaliza un texto para comparaciones flexibles.

    Args:
        value: Texto original que se desea normalizar.

    Returns:
        El texto en minusculas, sin tildes y sin espacios sobrantes.
    """
    normalized = unicodedata.normalize("NFKD", value or "")
    plain = "".join(char for char in normalized if not unicodedata.combining(char))
    return plain.lower().strip()


def _strip_markdown_line(raw_line: str) -> str:
    """
    Limpia sintaxis Markdown/HTML simple para evaluar una línea como metadato.
    """
    line = re.sub(r"<!--.*?-->", " ", raw_line or "")
    line = re.sub(r"^#{1,6}\s+", "", line).strip()
    line = re.sub(r"^\s*[-*]\s+", "", line).strip()
    line = re.sub(r"<[^>]+>", " ", line)
    line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
    line = re.sub(r"\s+", " ", line).strip(" \t\r\n:-")
    return line


def _document_metadata_lines(markdown_content: str | None, limit: int = METADATA_SCAN_LINE_LIMIT) -> list[tuple[str, bool, int]]:
    """
    Devuelve líneas iniciales limpias con señal de si proceden de un encabezado Markdown.
    """
    lines: list[tuple[str, bool, int]] = []
    for index, raw_line in enumerate((markdown_content or "").splitlines()):
        if len(lines) >= limit:
            break
        line = _strip_markdown_line(raw_line)
        if not line:
            continue
        lines.append((line, raw_line.lstrip().startswith("#"), index))
    return lines


def _is_metadata_noise(line: str) -> bool:
    """
    Detecta cabeceras, pies y campos administrativos que no deben convertirse en título.
    """
    normalized = _normalize_text(line)
    if not normalized:
        return True
    ignored_prefixes = (
        "ministerio ",
        "secretaria ",
        "secretaría ",
        "direccion ",
        "dirección ",
        "codigo seguro ",
        "código seguro ",
        "csv ",
        "firmante",
        "fecha ",
        "notas ",
        "pagina ",
        "página ",
        "universidad de burgos",
        "sede electronica",
        "sede electrónica",
    )
    if any(normalized.startswith(prefix) for prefix in ignored_prefixes):
        return True
    if re.fullmatch(r"[\W\d_]+", line):
        return True
    if re.search(r"\b\d{1,2}/\d{1,2}/\d{4}\b", line) and len(line) < 45:
        return True
    return bool(re.match(r"^(CSV|C[ÓO]DIGO SEGURO|FIRMADO POR|FECHA|P[ÁA]GINA)\b", line, flags=re.IGNORECASE))


def _title_candidate_score(line: str, is_heading: bool, position: int) -> int:
    """
    Puntúa una línea como posible título documental.
    """
    if _is_metadata_noise(line) or len(line) < 8 or len(line) > TITLE_MAX_LENGTH:
        return -100

    normalized = _normalize_text(line)
    score = 0
    if is_heading:
        score += 22
    if position < 30:
        score += max(0, 18 - position // 2)
    if re.search(r"\b(reglamento|normativa|normas?|procedimiento|instrucci[oó]n|resoluci[oó]n|convocatoria|acuerdo|protocolo|plan|estatuto|carta|gu[ií]a|bases)\b", normalized):
        score += 28
    if re.search(r"\b(universidad de burgos|ubu|burgos)\b", normalized):
        score += 6
    if re.match(r"^(reglamento|normativa|normas?|procedimiento|instrucci[oó]n|resoluci[oó]n|convocatoria|acuerdo|protocolo|plan|estatuto|bases)\b", normalized):
        score += 16
    if re.match(r"^(t[ií]tulo|cap[ií]tulo|art[íi]culo|anexo|disposici[oó]n|secci[oó]n)\b", normalized):
        score -= 18
    if line.endswith(":"):
        score -= 8

    letters = [char for char in line if char.isalpha()]
    if letters:
        upper_ratio = sum(1 for char in letters if char.isupper()) / len(letters)
        if upper_ratio >= 0.55:
            score += 8
        elif upper_ratio < 0.12 and not is_heading:
            score -= 4

    word_count = len(line.split())
    if 3 <= word_count <= 24:
        score += 8
    elif word_count > 32:
        score -= 12
    return score


def _best_title_candidate(markdown_content: str | None) -> str:
    candidates = _document_metadata_lines(markdown_content)
    if not candidates:
        return ""
    scored = [
        (_title_candidate_score(line, is_heading, position), position, line)
        for line, is_heading, position in candidates
    ]
    scored = [item for item in scored if item[0] >= 0]
    if not scored:
        return ""
    scored.sort(key=lambda item: (-item[0], item[1]))
    title = scored[0][2]
    title = re.sub(r"^\d+\s+(?=[A-ZÁÉÍÓÚÜÑ])", "", title).strip()
    return title


def _first_pattern_match(lines: list[tuple[str, bool, int]], patterns: tuple[re.Pattern, ...]) -> str:
    for line, _is_heading, _position in lines:
        for pattern in patterns:
            match = pattern.search(line)
            if match:
                return match.group(1).strip(" .;-")
    return ""


def extract_document_metadata_from_markdown(markdown_content: str | None, fallback_title: str = "") -> DocumentMetadata:
    """
    Extrae metadatos documentales básicos de forma tolerante a formatos distintos.
    """
    lines = _document_metadata_lines(markdown_content)
    title = _best_title_candidate(markdown_content) or (fallback_title or "").strip()
    return DocumentMetadata(
        title=title,
        date=_first_pattern_match(lines, DATE_PATTERNS),
        issuing_body=_first_pattern_match(lines, ISSUING_BODY_PATTERNS),
        document_code=_first_pattern_match(lines, DOCUMENT_CODE_PATTERNS),
    )


def extract_document_title_from_markdown(markdown_content: str | None, fallback: str = "") -> str:
    """
    Extrae un título documental legible desde Markdown convertido.
    """
    return extract_document_metadata_from_markdown(markdown_content, fallback_title=fallback).title


def extract_pdf_footer_date(markdown_content: str | None) -> str:
    """
    Extrae la fecha documental del pie de página cuando aparece como "FECHA : dd/mm/yyyy hh:mm".
    """
    metadata_date = extract_document_metadata_from_markdown(markdown_content).date
    if metadata_date:
        return metadata_date
    return ""


class DocumentosService:
    """
    Servicio de gestion documental para archivos, Markdown e indexación.
    Proporciona métodos para guardar archivos, sincronizar con el sistema de archivos, convertir a Markdown y preparar documentos para indexación vectorial.
    """

    def __init__(
        self,
        docs_dir: Path,
        delete_chunks=None,
        markdown_converter=None,
    ) -> None:
        """
        Construye el servicio con sus dependencias principales.

        Args:
            docs_dir: Directorio base donde se almacenan los PDFs.
            delete_chunks: Función que elimina chunks previos del indice.
            markdown_converter: Función opcional para convertir PDFs a Markdown.
        """
        self.docs_dir = docs_dir
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        self.delete_chunks = delete_chunks
        self.markdown_converter = markdown_converter


    def filename(self, filename: str) -> str:
        """
        Genera un nombre de archivo seguro.

        Args:
            filename: Nombre de archivo original.

        Returns:
            El nombre seguro para usarlo en disco.
        """
        return secure_filename(filename or "")

    def resolve_pdf_path(self, filename: str) -> Path:
        """
        Resuelve la ruta absoluta de un PDF.

        Args:
            filename: Nombre del archivo PDF.

        Returns:
            La ruta absoluta donde debe almacenarse el PDF.
        """
        safe = self.filename(filename)

        if not safe:
            raise ValueError("Nombre de archivo inválido")

        if Path(safe).suffix.lower() not in ALLOWED_EXT:
            raise ValueError("Extensión no permitida")

        return self.docs_dir / safe

    def _read_stream_window(self, stream, file_storage, size: int) -> bytes:
        """
        Lee una ventana del stream de un archivo subido.

        Args:
            stream (_type_): Stream del archivo subido.
            file_storage (_type_): Almacenamiento del archivo.
            size (int): Tamaño del fragmento a leer.

        Returns:
            bytes: El fragmento de datos leído.
        """
        raw_filename = getattr(file_storage, "filename", "-")
        try:
            position = stream.tell()
        except (OSError, ValueError, AttributeError) as exc:
            logger.debug("Upload: could not tell() stream position (%s): %s", raw_filename, exc)
            position = None

        try:
            stream.seek(0)
            data = stream.read(size)
        except (OSError, ValueError, AttributeError) as exc:
            logger.debug("Upload: could not read stream (%s): %s", raw_filename, exc)
            data = b""
        finally:
            if position is not None:
                try:
                    stream.seek(position)
                except (OSError, ValueError, AttributeError) as exc:
                    logger.debug(UPLOAD_RESTORE_POSITION_ERROR, raw_filename, exc)

        if isinstance(data, str):
            data = data.encode("utf-8", errors="ignore")
        return bytes(data or b"")

    def _is_pdf_upload(self, file_storage) -> bool:  # NOSONAR
        """
        Comprueba extensión y firma del archivo subido sin consumir el stream.

        Args:
            file_storage: Archivo recibido desde un formulario Flask-WTF.

        Returns:
            ``True`` si el nombre termina en ``.pdf`` y el contenido empieza
            con la firma ``%PDF-``.
        """
        filename = self.filename(getattr(file_storage, "filename", ""))
        if not filename or Path(filename).suffix.lower() not in ALLOWED_EXT:
            logger.warning("Upload rechazado: extensión no permitida (%s).", getattr(file_storage, "filename", "-"))
            return False

        stream = getattr(file_storage, "stream", None)

        if stream is None:
            logger.warning("Upload rechazado: stream ausente (%s).", getattr(file_storage, "filename", "-"))
            return False

        # Intentar validar la firma sin consumir el stream.
        # En algunos flujos el puntero no está al inicio cuando llegamos aquí.
        if getattr(stream, "seekable", lambda: hasattr(stream, "seek"))():
            try:
                position = stream.tell()
            except (OSError, ValueError, AttributeError) as exc:
                logger.debug(
                    "Upload: could not tell() stream position (%s): %s",
                    getattr(file_storage, "filename", "-"),
                    exc,
                )
                position = None

            try:
                stream.seek(0)
                header = stream.read(5)
            finally:
                if position is not None:
                    try:
                        stream.seek(position)
                    except (OSError, ValueError, AttributeError) as exc:
                        logger.debug(UPLOAD_RESTORE_POSITION_ERROR, getattr(file_storage, "filename", "-"), exc)

            if isinstance(header, str):
                header = header.encode("utf-8", errors="ignore")

            header_bytes = bytes(header or b"")
            if header_bytes.startswith(b"%PDF-"):
                return True

            try:
                stream.seek(0)
                probe = stream.read(1024)
            finally:
                if position is not None:
                    try:
                        stream.seek(position)
                    except (OSError, ValueError, AttributeError) as exc:
                        logger.debug(UPLOAD_RESTORE_POSITION_ERROR, getattr(file_storage, "filename", "-"), exc)

            if isinstance(probe, str):
                probe = probe.encode("utf-8", errors="ignore")

            ok = b"%PDF-" in bytes(probe or b"")
            if not ok:
                mimetype = (getattr(file_storage, "mimetype", "") or "").lower()
                content_type = (getattr(file_storage, "content_type", "") or "").lower()
                logger.warning(
                    "Upload: firma PDF no encontrada (%s) mimetype=%s content_type=%s header=%r",
                    getattr(file_storage, "filename", "-"),
                    mimetype,
                    content_type,
                    header_bytes[:32],
                )
            return ok

        # Si no es seekable, no podemos comprobar firma sin consumir el stream.
        logger.warning("Upload: stream no seekable (%s). Se acepta por extensión.", getattr(file_storage, "filename", "-"))
        return True

    def list_documents_paginated(self, page: int, per_page: int) -> object:
        """
        Obtiene documentos paginados ordenados por fecha de modificación.

        Args:
            page: Número de página solicitado.
            per_page: Número de elementos por página.

        Returns:
            El objeto de paginación devuelto por SQLAlchemy.
        """

        return Documento.query.order_by(Documento.modified_at.desc()).paginate(
            page=page,
            per_page=per_page,
            error_out=False,
        )

    def has_markdown(self, doc: Documento) -> bool:
        """
        Comprueba si un documento dispone de Markdown valido.

        Args:
            doc: Documento que se va a comprobar.

        Returns:
            ``True`` si el documento tiene Markdown actual y valido.
        """

        markdown = doc.markdown_content or ""
        return bool(markdown.strip()) and OCR_FAILURE_MARKER not in markdown

    def get_markdown_status_map(self, docs: Iterable[Documento]) -> dict[int, bool]:
        """
        Calcula si cada documento de una coleccion tiene Markdown.

        Args:
            docs: Coleccion de documentos a evaluar.

        Returns:
            Un diccionario ``document_id -> tiene_markdown``.
        """

        return {doc.id: self.has_markdown(doc) for doc in docs}


    def count_pending_markdown(self, docs: Iterable[Documento] | None = None) -> int:
        """
        Cuenta cuantos documentos siguen pendientes de Markdown.

        Args:
            docs: Coleccion opcional de documentos a evaluar.
                Si no se proporciona, se evaluarán todos los documentos de la base de datos.

        Returns:
            El Número de documentos sin Markdown disponible.
        """
        if docs is None:
            docs = Documento.query.all()

        return sum(1 for doc in docs if not self.has_markdown(doc))

    def save_uploads(self, files: Iterable) -> int:
        """
        Guarda en disco los archivos subidos y actualiza la base de datos.

        Args:
            files: Coleccion de archivos recibidos en una subida.

        Returns:
            El número de PDFs guardados.
        """
        saved = 0
        for f in files:
            if not f or not f.filename:
                continue

            if not self._is_pdf_upload(f):
                logger.warning("Upload rechazado: no parece PDF válido (%s).", getattr(f, "filename", "-"))
                continue


            dest = self.resolve_pdf_path(f.filename)
            with tempfile.TemporaryDirectory(prefix=".pdf-upload-", dir=dest.parent) as temp:
                pending = Path(temp) / "pending"
                previous = Path(temp) / "previous"
                if getattr(f.stream, "seekable", lambda: False)():
                    f.stream.seek(0)
                f.save(pending)
                with pending.open("rb") as stream:
                    if b"%PDF-" not in stream.read(1024):
                        continue
                Documento.query.filter_by(path=str(dest)).with_for_update().first()
                if dest.exists():
                    if sha256_file(pending) == sha256_file(dest):
                        self._upsert_from_path(dest, status=None)
                        db.session.commit()
                        saved += 1
                        continue
                try:
                    get_pdf_page_count(pending)
                except (RuntimeError, ValueError) as exc:
                    db.session.rollback()
                    logger.warning("PDF rechazado (%s): %s", dest.name, exc)
                    continue
                if dest.exists():
                    shutil.copy2(dest, previous)
                os.replace(pending, dest)
                try:
                    self._upsert_from_path(dest, status="cargado")
                    db.session.commit()
                except Exception:
                    db.session.rollback()
                    if previous.exists():
                        os.replace(previous, dest)
                    else:
                        dest.unlink(missing_ok=True)
                    raise
            saved += 1

        return saved

    def sync_from_folder(self) -> None:
        """
        Sincroniza la base de datos con los PDFs existentes en disco.
        """
        for p in sorted(self.docs_dir.glob("*.pdf")):
            self._upsert_from_path(p, status=None)
        db.session.commit()
        self.purge_missing_files()


    def purge_missing_files(self) -> int:
        """
        Elimina registros y relaciones de documentos que ya no existen.

        Returns:
            El Número de documentos eliminados de la base de datos.

        Raises:
            OSError: Si ocurre un error al eliminar un PDF o sus chunks relacionados.
        """
        deleted = 0
        for doc in Documento.query.all():
            if Path(doc.path).exists():
                continue

            doc.clear_markdown_content()
            try:
                self.delete_chunks(doc.nombre)
            except DOCUMENTOS_RECOVERABLE_ERRORS:
                logger.exception(REMOTE_CHUNKS_DELETE_ERROR, doc.nombre)

            self.delete_document_relations(doc)
            db.session.delete(doc)
            deleted += 1

        if deleted:
            db.session.commit()

        return deleted

    def _upsert_from_path(self, p: Path, status: str | None) -> None:
        """
        Crea o actualiza un documento a partir de un PDF en disco.

        Args:
            p: Ruta del PDF que se va a sincronizar.
            status: Estado opcional que debe asignarse al documento.
        """
        stat = p.stat()
        mtime = datetime.fromtimestamp(stat.st_mtime, MADRID_TZ)
        rel_path = str(p)
        file_hash = sha256_file(p)
        doc = Documento.query.filter_by(path=rel_path).first()

        if not doc:
            doc = Documento.from_pdf_path(p, file_hash, mtime, status=status or "cargado")
            db.session.add(doc)
            return

        doc.sync_from_pdf_path(p, file_hash, mtime, status=status)

    def delete_document(self, doc_id: int) -> None:
        """
        Elimina un documento, su PDF y sus relaciones asociadas.

        Args:
            doc_id: Identificador del documento que se va a borrar.

        Raises:
            OSError: Si ocurre un error al eliminar el PDF o sus chunks relacionados.
            RuntimeError: Si no se puede eliminar el documento.
        """
        doc = db.session.get(Documento, doc_id)
        if not doc:
            return

        try:
            self.delete_chunks(doc.nombre)
        except DOCUMENTOS_RECOVERABLE_ERRORS:
            logger.exception(REMOTE_CHUNKS_DELETE_ERROR, doc.nombre)

        self.delete_document_relations(doc)

        try:
            pdf_path = Path(doc.path)
            if pdf_path.exists():
                pdf_path.unlink()
        except DOCUMENTOS_RECOVERABLE_ERRORS:
            logger.exception("No se pudo eliminar el PDF %s", doc.path)

        doc.clear_markdown_content()
        db.session.delete(doc)
        db.session.commit()

    def clear_markdown_content(self, doc: Documento) -> None:
        """
        Limpia el contenido Markdown asociado a un documento.

        Args:
            doc: Documento cuyo Markdown debe limpiarse.
        """
        doc.clear_markdown_content()


    def _status_for_existing_markdown(self, base_status: str, markdown_content: str | None) -> str:
        """
        Determina el estado correcto cuando ya existe Markdown.

        Args:
            base_status: Estado base del documento.
            markdown_content: Contenido Markdown disponible.

        Returns:
            El estado que debe persistirse para el documento.
        """

        return Documento.status_for_markdown(base_status, markdown_content)


    def delete_document_relations(self, doc: Documento) -> None:
        """
        Elimina chunks y relaciones asociadas a un documento.

        Args:
            doc: Documento cuyas relaciones deben eliminarse.
        """
        doc.delete_vector_relations()


    def convert_document_to_markdown(
        self, doc: Documento, on_page_start=None, *, force: bool = False, should_cancel=None,
    ) -> bool:
        """
        Convierte un documento individual a Markdown si es necesario.

        Args:
            doc: Documento que se quiere convertir.
            on_page_start: Callback opcional invocado al comenzar cada página.

        Returns:
            ``True`` si se genero un Markdown nuevo.
            ``False`` si el documento ya tenía Markdown o no se pudo generar.

        Raises:
            RuntimeError: Si no se pudo generar Markdown y no existía previamente.
            FileNotFoundError: Si el PDF no existe en disco.
        """
        if self.has_markdown(doc) and not force:
            doc.mark_markdown_available()
            db.session.commit()
            return False

        if self.markdown_converter is None:
            raise RuntimeError("No hay conversor de Markdown configurado.")

        pdf_path = Path(doc.path)

        if not pdf_path.exists():

            raise FileNotFoundError(f"PDF no existe en contenedor: {pdf_path}")

        def check_cancelled() -> None:
            if should_cancel is not None and should_cancel():
                raise JobCancelledError("Conversión a Markdown cancelada por el usuario.")

        check_cancelled()
        source_hash = doc.hash
        options = {"check_cancelled": check_cancelled} if should_cancel is not None else {}
        markdown_content = self.markdown_converter(pdf_path, on_page_start=on_page_start, **options)
        check_cancelled()

        if not markdown_content or not markdown_content.strip():
            raise RuntimeError(f"No se pudo guardar el Markdown generado para {doc.nombre}.")
        if OCR_FAILURE_MARKER in markdown_content:
            pages = re.findall(r"<!-- OCR failed on page (\d+/\d+):", markdown_content)
            raise RuntimeError(f"Conversión incompleta por un fallo de OCR. Páginas: {', '.join(pages)}.")
        db.session.refresh(doc, with_for_update=True)
        if doc.hash != source_hash:
            raise RuntimeError("El PDF cambió durante la conversión. Vuelve a convertir el documento.")

        check_cancelled()
        doc.mark_markdown_available(markdown_content)
        db.session.commit()
        return True


    def _collect_pending_markdown_docs(self) -> tuple[list[Documento], int]:
        """
        Separa los documentos pendientes de los ya resueltos.

        Returns:
            Una tupla con la lista de pendientes y el Número de omitidos.
        """
        docs = Documento.query.order_by(Documento.modified_at.desc()).all()
        pending_docs: list[Documento] = []
        skipped = 0
        changed_existing = False

        for doc in docs:
            if self.has_markdown(doc):
                if doc.sync_existing_markdown_status():
                    changed_existing = True
                skipped += 1
                continue

            pending_docs.append(doc)

        if changed_existing:
            db.session.commit()

        return pending_docs, skipped

    def _build_markdown_page_callback(self, on_page_start, doc_index: int, total_docs: int) -> callable | None:
        """
        Crea el callback de progreso por página para Markdown.

        Args:
            on_page_start: Callback externo de progreso por página.
            doc_index: Posicion del documento actual.
            total_docs: Número total de documentos del lote.

        Returns:
            Un callback listo para el conversor o ``None``.
        """
        if on_page_start is None:
            return None


        def page_callback(page: int, total_pages: int) -> None:
            """
            Callback interno que adapta la información de página al formato esperado por el callback externo.
            """
            on_page_start(doc_index, total_docs, page, total_pages)

        return page_callback


    def _process_pending_markdown_doc(
        self,
        doc: Documento,
        doc_index: int,
        total_docs: int,
        on_current_doc=None,
        on_page_start=None,
        should_cancel=None,
    ) -> str:
        """
        Procesa un documento pendiente dentro del lote Markdown.

        Args:
            doc: Documento que se va a procesar.
            doc_index: Posicion del documento actual.
            total_docs: Número total de documentos del lote.
            on_current_doc: Callback opcional al iniciar un documento.
            on_page_start: Callback opcional al iniciar una página.

        Returns:
            ``converted``, ``skipped`` o ``failed`` segun el resultado.
        """
        if on_current_doc:
            on_current_doc(doc.nombre)

        page_callback = self._build_markdown_page_callback(on_page_start, doc_index, total_docs)

        try:
            converted = self.convert_document_to_markdown(
                doc, on_page_start=page_callback, should_cancel=should_cancel,
            )
            return "converted" if converted else "skipped"
        except JobCancelledError:
            raise
        except DOCUMENTOS_RECOVERABLE_ERRORS as exc:
            db.session.rollback()
            doc.mark_failed(exc)
            db.session.commit()
            return "failed"

    def _prepare_document_for_vector_update(self, doc: Documento) -> None:
        """Conserva el índice anterior mientras se preparan los nuevos vectores."""
        doc.mark_vector_processing()

    def _index_vector_document(self, doc: Documento) -> int:
        """Indexa el Markdown guardado, incluyendo la estructura y los metadatos."""
        from .rag.PrototipoRAG import index_markdown

        db.session.refresh(doc, with_for_update=True)
        markdown = doc.markdown_content
        if not self.has_markdown(doc):
            raise ValueError("El documento debe convertirse a Markdown antes de indexarlo.")

        document_metadata = extract_document_metadata_from_markdown(markdown, Path(doc.nombre).stem)
        self._prepare_document_for_vector_update(doc)
        vector_docs = index_markdown(
            markdown,
            filename=Path(doc.path).name,
            title=document_metadata.title,
            pdf_date=document_metadata.date,
            sha256=doc.hash,
            document_id=doc.id,
            issuing_body=document_metadata.issuing_body,
            document_code=document_metadata.document_code,
        )
        if not vector_docs:
            raise RuntimeError("El Markdown no produjo fragmentos indexables.")

        doc.delete_vector_relations()
        update_sql(doc, vector_docs)
        doc.mark_indexed(len(vector_docs))
        db.session.flush()
        self.delete_chunks(Path(doc.path).name, keep_ids=[str(vector_doc.id) for vector_doc in vector_docs])
        db.session.commit()
        return len(vector_docs)

    def _mark_vector_update_failed(self, doc: Documento, error: Exception) -> None:

        """
        Marca como fallida la actualizacion vectorial de un documento.

        Args:
            doc: Documento que ha fallado.
            error: Excepcion que explica el fallo.
        """
        db.session.rollback()
        logger.error("Error de indexación vectorial en %s", doc.nombre, exc_info=error)
        doc.mark_failed(error)
        db.session.commit()

    def convert_pending_to_markdown(
        self,
        on_progress=None,
        on_current_doc=None,
        should_cancel=None,
        on_page_start=None,
    ) -> dict[str, int]:
        """
        Convierte a Markdown todos los documentos pendientes.

        Args:
            on_progress: Callback opcional para informar del progreso total.
            on_current_doc: Callback opcional al comenzar un documento.
            should_cancel: Callback opcional para comprobar cancelacion.
            on_page_start: Callback opcional al comenzar una página.

        Returns:
            Un resumen con convertidos, fallidos, omitidos y total.
        """
        def _apply_result(result: str) -> tuple[int, int, int]:
            """
            Aplica el resultado de procesar un documento.

            Args:
                result (str): Resultado de procesar un documento, puede ser "converted", "skipped" o "failed".

            Returns:
                tuple[int, int, int]: Número de documentos convertidos, fallidos y omitidos.
            """
            if result == "converted":
                return 1, 0, 0
            if result == "skipped":
                return 0, 0, 1
            return 0, 1, 0

        def _convert_one(doc: Documento, index: int, total_docs: int) -> str:
            """
            Convierte un documento a Markdown y maneja cancelación.

            Args:
                doc (Documento): documento que se va a procesar.
                index (int): indice del documento actual en el lote, empezando en 1.
                total_docs (int): total de documentos en el lote, para informar del progreso.

            Raises:
                JobCancelledError: Si se detecta que el proceso ha sido cancelado por el usuario.

            Returns:
                str: El resultado del procesamiento del documento, que puede ser "converted", "skipped" o "failed".
            """
            if should_cancel and should_cancel():
                raise JobCancelledError("Conversión a Markdown cancelada por el usuario.")
            return self._process_pending_markdown_doc(
                doc,
                index,
                total_docs,
                on_current_doc=on_current_doc,
                on_page_start=on_page_start,
                should_cancel=should_cancel,
            )

        converted = 0
        failed = 0
        pending_docs, skipped = self._collect_pending_markdown_docs()
        pending_docs = self._sort_docs_by_page_count(pending_docs, should_cancel=should_cancel)
        total = len(pending_docs)
        if on_progress:
            on_progress(0, total)

        for i, doc in enumerate(pending_docs, start=1):
            result = _convert_one(doc, i, total)
            inc_converted, inc_failed, inc_skipped = _apply_result(result)
            converted += inc_converted
            failed += inc_failed
            skipped += inc_skipped
            if on_progress:
                on_progress(i, total)

        return {
            "converted": converted,
            "failed": failed,
            "skipped": skipped,
            "total": total,
        }

    @staticmethod
    def _page_count_exceptions() -> tuple[type[Exception], ...]:
        """
        Obtiene las excepciones relacionadas con el conteo de páginas.

        Returns:
            tuple[type[Exception], ...]: Una tupla con las clases de excepción que pueden ocurrir al contar páginas de un PDF.
        """
        try:
            from pdf2image.exceptions import (
                PDFInfoNotInstalledError,
                PDFPageCountError,
                PDFSyntaxError,
            )
        except ImportError:
            class PDFInfoNotInstalledError(Exception):
                pass

            class PDFPageCountError(Exception):
                pass

            class PDFSyntaxError(Exception):
                pass

        return (
            OSError,
            RuntimeError,
            ValueError,
            PDFInfoNotInstalledError,
            PDFPageCountError,
            PDFSyntaxError,
        )

    def _sort_docs_by_page_count(self, docs: list[Documento], *, should_cancel=None) -> list[Documento]:
        """
        Ordena los documentos por cantidad de páginas.

        Args:
            docs (list[Documento]): documentos a ordenar.

        Returns:
            list[Documento]: lista con los documentos ya ordenados.
        """
        if not docs:
            return docs
        from app.main.code.services.markdown.Conversion_markdown import (
            get_pdf_page_count,
        )

        errors = self._page_count_exceptions()
        docs_with_pages: list[tuple[int, Documento]] = []
        for doc in docs:
            if should_cancel is not None and should_cancel():
                raise JobCancelledError("Conversión a Markdown cancelada por el usuario.")
            pdf_path = Path(doc.path)
            try:
                pages = int(get_pdf_page_count(pdf_path))
            except errors:
                pages = 10**9
            docs_with_pages.append((pages, doc))
        docs_with_pages.sort(key=lambda item: (item[0], str(item[1].nombre or "")))
        return [doc for _, doc in docs_with_pages]


    def update_vector_db(self, on_progress=None, on_current_doc=None, should_cancel=None) -> dict[str, int]:
        """
        Actualiza la base de datos vectorial con los documentos pendientes.

        Args:
            on_progress: Callback opcional para informar del progreso total.
            on_current_doc: Callback opcional al comenzar un documento.
            should_cancel: Callback opcional para comprobar cancelacion.

        Returns:
            Un resumen con total, indexados y fallidos.
        """
        from .rag.PrototipoRAG import embedding_model

        self.purge_missing_files()
        current_embeddings = (
            db.select(Embedding.id)
            .join(Chunk, Embedding.chunk_id == Chunk.id)
            .where(
                Chunk.document_id == Documento.id,
                Embedding.model_id == embedding_model.model_id,
                Chunk.structural_metadata["source"].as_string() == "markdown",
            )
            .exists()
        )
        docs = Documento.query.filter(
            Documento.markdown_content.is_not(None),
            db.func.trim(Documento.markdown_content) != "",
            ~Documento.markdown_content.contains(OCR_FAILURE_MARKER),
            Documento.status.in_(["cargado", STATUS_WITH_MARKDOWN, "fallido", "procesado"])
            | ((Documento.status == "indexado") & ~current_embeddings)
        ).all()
        total = len(docs)
        indexed = 0
        failed = 0
        if on_progress:
            on_progress(0, total)

        for i, doc in enumerate(docs, start=1):
            if should_cancel and should_cancel():
                raise JobCancelledError("Actualización cancelada por el usuario.")
            if on_current_doc:
                on_current_doc(doc.nombre)

            try:
                self._index_vector_document(doc)
                indexed += 1
            except JobCancelledError:
                raise
            except DOCUMENTOS_RECOVERABLE_ERRORS as ex:
                self._mark_vector_update_failed(doc, ex)
                failed += 1

            if on_progress:
                on_progress(i, total)

        return {"total": total, "indexed": indexed, "failed": failed}

def update_sql(doc, vector_docs) -> None:
    """
    Sincroniza chunks y embeddings en SQL a partir de documentos vectoriales.

    Args:
        doc: Documento al que pertenecen los chunks indexados.
        vector_docs: Coleccion de documentos vectoriales generados al indexar.
    """
    from .rag.PrototipoRAG import embedding_model
    doc.sync_vector_metadata(vector_docs, embedding_model)
