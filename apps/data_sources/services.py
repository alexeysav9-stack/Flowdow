"""Services for parsing, validating, and managing CSV and XLSX data sources."""

import codecs
import csv
import datetime
import io
import itertools
import logging
import os
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import openpyxl
from django.contrib.auth import get_user_model
from django.core.files.base import File
from django.core.paginator import Page
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils.translation import gettext_lazy as _

from apps.audit.services import AuditService
from apps.core.archive_security import get_actual_stream_size, validate_xlsx_archive
from apps.core.pagination import paginate_queryset
from apps.core.permissions import (
    DataSourcePermissionMixin,
    can_delete_data_source,
    can_manage_data_sources,
    require_permission,
    scope_data_sources,
)
from apps.core.storage import delete_storage_file, get_storage_ref, open_for_processing
from apps.data_sources.constants import (
    ALLOWED_DATA_EXTENSIONS,
    CSV_CANDIDATE_DELIMITERS,
    MAX_DATA_SOURCE_COLUMNS,
    MAX_DATA_SOURCE_FILE_SIZE,
    MAX_DATA_SOURCE_ROWS,
    MAX_XLSX_DECOMPRESSION_RATIO,
    MAX_XLSX_UNCOMPRESSED_SIZE,
)
from apps.data_sources.models import DataRecord, DataSource, DataSourceFormat, DataSourceStatus

logger = logging.getLogger(__name__)
UserModel = get_user_model()


class DataSourceValidationError(Exception):
    """Raised when uploaded file violates security, size, or structure constraints."""

    pass


class DataSourceImportError(Exception):
    """Raised when parsing or database insertion fails."""

    pass


__all__ = [
    "CsvImportService",
    "DataSourceImportError",
    "DataSourceParserService",
    "DataSourcePermissionMixin",
    "DataSourceSecurityValidator",
    "DataSourceService",
    "DataSourceValidationError",
    "XlsxImportService",
    "can_manage_data_sources",
]


class DataSourceSecurityValidator:
    """Validates file size, extensions, magic numbers, and OpenXML integrity."""

    @classmethod
    def validate_file(cls, uploaded_file: Any) -> str:
        """Validates file safety.

        Returns detected format ('csv' or 'xlsx').
        """
        declared_size = getattr(uploaded_file, "size", None)
        actual_size = get_actual_stream_size(uploaded_file)
        size = max(actual_size, int(declared_size or 0))

        if size == 0:
            raise DataSourceValidationError(_("Загруженный файл пуст (0 байт)."))

        if size > MAX_DATA_SOURCE_FILE_SIZE:
            max_mb = MAX_DATA_SOURCE_FILE_SIZE // (1024 * 1024)
            raise DataSourceValidationError(
                _("Размер файла превышает допустимый предел %(max_mb)d МБ.") % {"max_mb": max_mb}
            )

        filename = getattr(uploaded_file, "name", "dataset")
        ext = os.path.splitext(filename)[1].lower()
        if ext not in ALLOWED_DATA_EXTENSIONS:
            raise DataSourceValidationError(
                _("Неподдерживаемый формат файла «%(ext)s». Разрешены только: .csv, .xlsx")
                % {"ext": ext}
            )

        uploaded_file.seek(0)
        prefix = uploaded_file.read(4096)
        uploaded_file.seek(0)

        if ext == ".xlsx":
            cls._validate_xlsx_archive(uploaded_file)
            return DataSourceFormat.XLSX
        else:
            cls._validate_csv_content(prefix)
            return DataSourceFormat.CSV

    @classmethod
    def _validate_xlsx_archive(cls, file_obj: Any) -> None:
        try:
            validate_xlsx_archive(
                file_obj,
                max_file_size=MAX_DATA_SOURCE_FILE_SIZE,
                max_uncompressed_size=MAX_XLSX_UNCOMPRESSED_SIZE,
                max_decompression_ratio=MAX_XLSX_DECOMPRESSION_RATIO,
                error_cls=DataSourceValidationError,
            )
        finally:
            if hasattr(file_obj, "seek"):
                file_obj.seek(0)

    @classmethod
    def _validate_csv_content(cls, prefix: bytes) -> None:
        if b"\x00" in prefix:
            raise DataSourceValidationError(_("Файл CSV содержит бинарные нулевые байты."))


class CsvImportService:
    """Service for streaming CSV parsing with UTF-8 / BOM / cp1251 support and delimiter autodetection."""

    STREAM_CHUNK_SIZE = 64 * 1024

    @classmethod
    def detect_encoding_and_decode(cls, raw_bytes: bytes) -> str:
        """Decodes bytes to text supporting UTF-8, UTF-8 with BOM, and CP1251."""
        try:
            return raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                return raw_bytes.decode("cp1251")
            except UnicodeDecodeError as err:
                raise DataSourceValidationError(
                    _("Не удалось распознать кодировку CSV. Требуется UTF-8 или UTF-8 с BOM.")
                ) from err

    @classmethod
    def detect_stream_encoding(cls, binary_stream: Any) -> str:
        """Detects UTF-8-SIG vs CP1251 across bounded 64 KiB chunks without loading the whole file."""
        stream = getattr(binary_stream, "file", binary_stream)
        for encoding in ("utf-8-sig", "cp1251"):
            if hasattr(stream, "seek"):
                stream.seek(0)
            decoder = codecs.getincrementaldecoder(encoding)("strict")
            has_content = False
            try:
                while True:
                    chunk = stream.read(cls.STREAM_CHUNK_SIZE)
                    if not chunk:
                        tail = decoder.decode(b"", final=True)
                        if tail.strip():
                            has_content = True
                        break
                    text_part = decoder.decode(chunk, final=False)
                    if text_part.strip():
                        has_content = True
                if not has_content:
                    raise DataSourceValidationError(_("Файл CSV пуст или не содержит данных."))
                if hasattr(stream, "seek"):
                    stream.seek(0)
                return encoding
            except UnicodeDecodeError:
                continue

        if hasattr(stream, "seek"):
            stream.seek(0)
        raise DataSourceValidationError(
            _("Не удалось распознать кодировку CSV. Требуется UTF-8 или UTF-8 с BOM.")
        )

    @classmethod
    def detect_delimiter(cls, text_sample: str) -> str:
        """Detects delimiter from a text sample using Sniffer and frequency counting."""
        lines = [line.strip() for line in text_sample.splitlines() if line.strip()]
        if not lines:
            return ","

        sample_for_sniffer = "\n".join(lines[:10])
        try:
            dialect = csv.Sniffer().sniff(sample_for_sniffer, delimiters=CSV_CANDIDATE_DELIMITERS)
            return dialect.delimiter
        except Exception:
            first_line = lines[0]
            counts = {delim: first_line.count(delim) for delim in CSV_CANDIDATE_DELIMITERS}
            best_delim = max(counts, key=counts.get)
            if counts[best_delim] > 0:
                return best_delim
            return ","

    @classmethod
    def _build_csv_reader(cls, text_stream: io.StringIO | io.TextIOBase) -> Any:
        """Detects delimiter on a small head sample without reading the entire text stream."""
        head_lines: list[str] = []
        non_empty_count = 0
        total_chars = 0

        if hasattr(text_stream, "seekable") and text_stream.seekable():
            initial_pos = text_stream.tell() if hasattr(text_stream, "tell") else 0
            while non_empty_count < 10 and total_chars < cls.STREAM_CHUNK_SIZE:
                line = text_stream.readline()
                if not line:
                    break
                total_chars += len(line)
                if line.strip():
                    head_lines.append(line)
                    non_empty_count += 1
            if not head_lines:
                while True:
                    line = text_stream.readline()
                    if not line:
                        break
                    if line.strip():
                        head_lines.append(line)
                        break
            if not head_lines:
                raise DataSourceValidationError(_("Файл CSV пуст или не содержит данных."))
            text_stream.seek(initial_pos)
            delimiter = cls.detect_delimiter("".join(head_lines))
            return csv.reader(text_stream, delimiter=delimiter)

        while non_empty_count < 10 and total_chars < cls.STREAM_CHUNK_SIZE:
            line = text_stream.readline()
            if not line:
                break
            head_lines.append(line)
            total_chars += len(line)
            if line.strip():
                non_empty_count += 1

        if not any(line.strip() for line in head_lines):
            while True:
                line = text_stream.readline()
                if not line:
                    break
                head_lines.append(line)
                if line.strip():
                    break

        if not any(line.strip() for line in head_lines):
            raise DataSourceValidationError(_("Файл CSV пуст или не содержит данных."))

        delimiter = cls.detect_delimiter("".join(line for line in head_lines if line.strip()))
        return csv.reader(itertools.chain(head_lines, text_stream), delimiter=delimiter)

    @classmethod
    def _prepare_stream_reader(
        cls,
        text_stream: io.StringIO | io.TextIOBase,
        max_rows: int | None = None,
    ) -> tuple[list[str], Iterator[dict[str, Any]]]:
        """Validates CSV headers cleanly and returns (headers, lazy_row_iterator)."""
        effective_max_rows = MAX_DATA_SOURCE_ROWS if max_rows is None else max_rows
        reader = cls._build_csv_reader(text_stream)

        raw_headers: list[str] | None = None
        for row in reader:
            if any(cell.strip() for cell in row):
                raw_headers = row
                break

        if raw_headers is None:
            raise DataSourceValidationError(_("Файл CSV не содержит строк с данными."))

        raw_headers_list = [str(c).strip() for c in raw_headers]
        while raw_headers_list and not raw_headers_list[-1]:
            raw_headers_list.pop()

        if not raw_headers_list:
            raise DataSourceValidationError(_("Файл CSV не содержит заголовков колонок."))

        if len(raw_headers_list) > MAX_DATA_SOURCE_COLUMNS:
            raise DataSourceValidationError(
                _("Количество колонок (%(count)d) превышает допустимый лимит %(max)d.")
                % {"count": len(raw_headers_list), "max": MAX_DATA_SOURCE_COLUMNS}
            )

        for idx, h in enumerate(raw_headers_list, start=1):
            if not h:
                raise DataSourceValidationError(
                    _("Колонка №%(idx)d имеет пустой заголовок. Все колонки должны быть названы.")
                    % {"idx": idx}
                )

        counter = Counter(raw_headers_list)
        duplicates = [col for col, count in counter.items() if count > 1]
        if duplicates:
            formatted_dups = ", ".join(f"«{d}»" for d in duplicates)
            raise DataSourceValidationError(
                _("Обнаружены повторяющиеся названия колонок: %(cols)s.") % {"cols": formatted_dups}
            )

        headers = raw_headers_list
        header_len = len(headers)

        def _iter_rows() -> Iterator[dict[str, Any]]:
            emitted_rows = 0
            for row_idx, row in enumerate(reader, start=1):
                if not any(str(cell).strip() for cell in row):
                    continue

                if emitted_rows >= effective_max_rows:
                    raise DataSourceValidationError(
                        _("Файл превышает допустимый лимит строк (максимум %(max)d).")
                        % {"max": effective_max_rows}
                    )

                if len(row) > header_len:
                    extra_cells = [str(c).strip() for c in row[header_len:] if str(c).strip()]
                    if extra_cells:
                        raise DataSourceValidationError(
                            _(
                                "Строка %(row)d содержит %(actual)d колонок при ожидаемых %(expected)d."
                            )
                            % {"row": row_idx, "actual": len(row), "expected": header_len}
                        )

                row_dict = {
                    col_name: (str(row[col_idx]).strip() if col_idx < len(row) else "")
                    for col_idx, col_name in enumerate(headers)
                }
                emitted_rows += 1
                yield row_dict

        return headers, _iter_rows()

    @classmethod
    @contextmanager
    def _open_binary_handle(cls, binary_stream_or_path: Any) -> Iterator[Any]:
        """Yields a seekable binary stream for CSV paths or uploaded file objects."""
        if isinstance(binary_stream_or_path, (str, os.PathLike)):
            with open(binary_stream_or_path, "rb") as file_handle:
                yield file_handle
            return
        raw_stream = getattr(binary_stream_or_path, "file", binary_stream_or_path)
        if hasattr(raw_stream, "seek"):
            raw_stream.seek(0)
        try:
            yield raw_stream
        finally:
            if hasattr(raw_stream, "seek"):
                try:
                    raw_stream.seek(0)
                except Exception:
                    pass

    @classmethod
    @contextmanager
    def open_row_iterator(
        cls,
        binary_stream_or_path: Any,
        max_rows: int | None = None,
    ) -> Iterator[tuple[list[str], Iterator[dict[str, Any]]]]:
        """Streams rows from a binary CSV file path or stream without duplicating it in RAM."""
        with cls._open_binary_handle(binary_stream_or_path) as raw_stream:
            encoding = cls.detect_stream_encoding(raw_stream)
            if hasattr(raw_stream, "seek"):
                raw_stream.seek(0)
            text_wrapper = io.TextIOWrapper(raw_stream, encoding=encoding, newline="")
            try:
                headers, row_iter = cls._prepare_stream_reader(text_wrapper, max_rows=max_rows)
                yield headers, row_iter
            finally:
                try:
                    text_wrapper.detach()
                except Exception:
                    pass

    @classmethod
    def parse_stream(
        cls,
        text_stream: io.StringIO | io.TextIOBase,
        max_rows: int | None = None,
    ) -> tuple[list[str], list[dict[str, Any]]]:
        """Parses CSV text stream into a list of unique headers and record dictionaries."""
        headers, row_iter = cls._prepare_stream_reader(text_stream, max_rows=max_rows)
        rows = list(row_iter)
        if not rows:
            raise DataSourceValidationError(
                _("Файл CSV содержит заголовки, но не содержит строк данных.")
            )
        return headers, rows


class XlsxImportService:
    """Service for parsing XLSX files in streaming read_only mode."""

    @classmethod
    def get_sheet_names(cls, file_obj_or_path: Any) -> list[str]:
        """Returns the list of worksheet names from the workbook after archive/XML validation."""
        DataSourceSecurityValidator._validate_xlsx_archive(file_obj_or_path)
        source = getattr(file_obj_or_path, "file", file_obj_or_path)
        if hasattr(source, "seek"):
            source.seek(0)
        wb = openpyxl.load_workbook(source, read_only=True)
        try:
            return list(wb.sheetnames)
        finally:
            wb.close()
            if hasattr(source, "seek"):
                source.seek(0)

    @classmethod
    @contextmanager
    def open_row_iterator(
        cls,
        file_obj_or_path: Any,
        sheet_name: str | None = None,
        max_rows: int | None = None,
        validate_archive: bool = True,
    ) -> Iterator[tuple[list[str], str, Iterator[dict[str, Any]]]]:
        """Opens an XLSX workbook in read_only mode and yields (headers, sheet, row_iterator)."""
        effective_max_rows = MAX_DATA_SOURCE_ROWS if max_rows is None else max_rows
        if validate_archive:
            DataSourceSecurityValidator._validate_xlsx_archive(file_obj_or_path)

        source = getattr(file_obj_or_path, "file", file_obj_or_path)
        if hasattr(source, "seek"):
            source.seek(0)
        wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
        try:
            available_sheets = wb.sheetnames
            if not available_sheets:
                raise DataSourceValidationError(_("Книга Excel не содержит ни одного листа."))

            if sheet_name is not None and sheet_name != "":
                if sheet_name not in available_sheets:
                    raise DataSourceValidationError(
                        _(
                            "Лист «%(sheet)s» не найден в книге Excel. Доступные листы: %(available)s."
                        )
                        % {
                            "sheet": sheet_name,
                            "available": ", ".join(available_sheets),
                        }
                    )
                active_sheet = wb[sheet_name]
                used_sheet = sheet_name
            else:
                active_sheet = wb.active or wb[available_sheets[0]]
                used_sheet = active_sheet.title

            row_iterator = active_sheet.iter_rows(values_only=True)

            raw_header_row: tuple[Any, ...] | None = None
            for row in row_iterator:
                if any(cell is not None and str(cell).strip() != "" for cell in row):
                    raw_header_row = row
                    break

            if raw_header_row is None:
                raise DataSourceValidationError(
                    _("Лист «%(sheet)s» пуст или не содержит данных.") % {"sheet": used_sheet}
                )

            raw_cells = list(raw_header_row)
            while raw_cells and (raw_cells[-1] is None or str(raw_cells[-1]).strip() == ""):
                raw_cells.pop()

            if not raw_cells:
                raise DataSourceValidationError(
                    _("Лист «%(sheet)s» не содержит заголовков колонок.") % {"sheet": used_sheet}
                )

            if len(raw_cells) > MAX_DATA_SOURCE_COLUMNS:
                raise DataSourceValidationError(
                    _("Количество колонок (%(count)d) превышает лимит %(max)d.")
                    % {"count": len(raw_cells), "max": MAX_DATA_SOURCE_COLUMNS}
                )

            headers = [cls._format_cell_value(cell) for cell in raw_cells]

            for idx, h in enumerate(headers, start=1):
                if not h:
                    raise DataSourceValidationError(
                        _("Колонка №%(idx)d на листе «%(sheet)s» имеет пустой заголовок.")
                        % {"idx": idx, "sheet": used_sheet}
                    )

            counter = Counter(headers)
            duplicates = [col for col, count in counter.items() if count > 1]
            if duplicates:
                formatted_dups = ", ".join(f"«{d}»" for d in duplicates)
                raise DataSourceValidationError(
                    _("На листе «%(sheet)s» обнаружены повторяющиеся заголовки: %(cols)s.")
                    % {"sheet": used_sheet, "cols": formatted_dups}
                )

            def _iter_rows() -> Iterator[dict[str, Any]]:
                emitted_rows = 0
                for row in row_iterator:
                    if not any(cell is not None and str(cell).strip() != "" for cell in row):
                        continue

                    if emitted_rows >= effective_max_rows:
                        raise DataSourceValidationError(
                            _("Превышен допустимый лимит строк на листе (максимум %(max)d).")
                            % {"max": effective_max_rows}
                        )

                    row_dict = {
                        col_name: cls._format_cell_value(
                            row[col_idx] if col_idx < len(row) else None
                        )
                        for col_idx, col_name in enumerate(headers)
                    }
                    emitted_rows += 1
                    yield row_dict

            yield headers, used_sheet, _iter_rows()
        finally:
            wb.close()
            if hasattr(source, "seek"):
                try:
                    source.seek(0)
                except Exception:
                    pass

    @classmethod
    def parse_file(
        cls,
        file_obj_or_path: Any,
        sheet_name: str | None = None,
        max_rows: int | None = None,
    ) -> tuple[list[str], list[dict[str, Any]], str]:
        """Parses an XLSX file using openpyxl in streaming mode after archive/XML validation.

        Returns (headers, rows, sheet_name_used).
        """
        with cls.open_row_iterator(
            file_obj_or_path,
            sheet_name=sheet_name,
            max_rows=max_rows,
            validate_archive=True,
        ) as (headers, used_sheet, row_iter):
            rows = list(row_iter)
            if not rows:
                raise DataSourceValidationError(
                    _("Лист «%(sheet)s» содержит заголовки, но не содержит строк данных.")
                    % {"sheet": used_sheet}
                )
            return headers, rows, used_sheet

    @classmethod
    def _format_cell_value(cls, val: Any) -> str:
        """Formats cell value to a clean string representation."""
        if val is None:
            return ""
        if isinstance(val, (datetime.datetime, datetime.date)):
            if isinstance(val, datetime.datetime) and (val.hour or val.minute or val.second):
                return val.strftime("%Y-%m-%d %H:%M:%S")
            return val.strftime("%Y-%m-%d")
        if isinstance(val, float):
            if val.is_integer():
                return str(int(val))
            return str(val)
        if isinstance(val, bool):
            return "true" if val else "false"
        return str(val).strip()


class DataSourceParserService:
    """Facade service for parsing tabular files, preserving backwards compatibility."""

    @classmethod
    def parse_csv_stream(cls, stream: io.StringIO) -> tuple[list[str], int]:
        """Parses CSV stream, returns (headers, total_rows)."""
        headers, rows = CsvImportService.parse_stream(stream)
        return headers, len(rows)

    @classmethod
    def parse_xlsx_file(cls, file_path: str) -> tuple[list[str], int]:
        """Parses XLSX file, returns (headers, total_rows)."""
        headers, rows, _sheet = XlsxImportService.parse_file(file_path)
        return headers, len(rows)


class DataSourceService:
    """Orchestrates ingestion, persistence, retrieval, and deletion of DataSources."""

    BULK_INSERT_CHUNK_SIZE = 500

    @classmethod
    def _log_import_failure(
        cls,
        name: str,
        user: Any | None,
        error_detail: str,
    ) -> None:
        AuditService.log(
            action="DATA_SOURCE_IMPORT_FAILED",
            resource_type="DataSource",
            resource_id="",
            user=user,
            details={"name": name, "error": error_detail},
        )

    @classmethod
    @contextmanager
    def _open_stored_stream(
        cls,
        file_field: Any,
        detected_format: str,
        sheet_name: str | None = None,
    ) -> Iterator[tuple[list[str], str, Iterator[dict[str, Any]]]]:
        """Opens a stored CSV or XLSX file through Django Storage API for streaming ingestion."""
        with open_for_processing(file_field, suffix=f".{detected_format}") as readable_source:
            if detected_format == DataSourceFormat.CSV:
                with CsvImportService.open_row_iterator(readable_source) as (headers, row_iter):
                    yield headers, "", row_iter
            else:
                with XlsxImportService.open_row_iterator(
                    readable_source,
                    sheet_name=sheet_name,
                    validate_archive=False,
                ) as (headers, used_sheet, row_iter):
                    yield headers, used_sheet, row_iter

    @classmethod
    def _stream_insert_records(
        cls,
        *,
        name: str,
        uploaded_file: Any,
        detected_format: str,
        user: Any | None,
        sheet_name: str | None,
        description: str,
    ) -> DataSource:
        """Persists DataSource file once via Storage and streams DataRecords in bounded batches."""
        created_file_ref: tuple[Any, str] = (None, "")
        try:
            with transaction.atomic():
                if hasattr(uploaded_file, "seek"):
                    uploaded_file.seek(0)

                upload_filename = os.path.basename(getattr(uploaded_file, "name", "") or "dataset")
                file_to_save = (
                    uploaded_file
                    if isinstance(uploaded_file, File)
                    else File(uploaded_file, name=upload_filename)
                )

                data_source = DataSource(
                    name=name,
                    format=detected_format,
                    status=DataSourceStatus.READY,
                    sheet_name=sheet_name or "",
                    headers=[],
                    row_count=0,
                    column_count=0,
                    description=description,
                    error_message="",
                    uploaded_by=user
                    if (user and getattr(user, "is_authenticated", False))
                    else None,
                )
                data_source.file.save(upload_filename, file_to_save, save=False)
                created_file_ref = get_storage_ref(data_source.file)
                data_source.save()

                with cls._open_stored_stream(
                    data_source.file, detected_format, sheet_name=sheet_name
                ) as (headers, used_sheet, row_iter):
                    first_row = next(row_iter, None)
                    if first_row is None:
                        if detected_format == DataSourceFormat.CSV:
                            raise DataSourceValidationError(
                                _("Файл CSV содержит заголовки, но не содержит строк данных.")
                            )
                        raise DataSourceValidationError(
                            _("Лист «%(sheet)s» содержит заголовки, но не содержит строк данных.")
                            % {"sheet": used_sheet}
                        )

                    chunk: list[DataRecord] = []
                    total_rows = 0
                    for idx, row_data in enumerate(itertools.chain([first_row], row_iter), start=1):
                        chunk.append(
                            DataRecord(
                                data_source=data_source,
                                row_number=idx,
                                data=row_data,
                            )
                        )
                        total_rows = idx
                        if len(chunk) >= cls.BULK_INSERT_CHUNK_SIZE:
                            DataRecord.objects.bulk_create(chunk)
                            chunk.clear()

                    if chunk:
                        DataRecord.objects.bulk_create(chunk)
                        chunk.clear()

                resolved_sheet = used_sheet or (sheet_name or "")
                DataSource.objects.filter(pk=data_source.pk).update(
                    headers=headers,
                    column_count=len(headers),
                    row_count=total_rows,
                    sheet_name=resolved_sheet,
                )
                data_source.headers = headers
                data_source.column_count = len(headers)
                data_source.row_count = total_rows
                data_source.sheet_name = resolved_sheet
                return data_source
        except Exception:
            delete_storage_file(*created_file_ref)
            raise

    @classmethod
    def create_data_source(
        cls,
        name: str,
        uploaded_file: Any,
        user: Any | None = None,
        sheet_name: str | None = None,
        description: str = "",
    ) -> DataSource:
        """Validates, streams, and atomically persists a DataSource along with batched DataRecords."""
        if user is not None:
            require_permission(
                can_manage_data_sources(user),
                _("У вашей роли недостаточно прав для загрузки источников данных."),
            )
        detected_format = DataSourceSecurityValidator.validate_file(uploaded_file)

        try:
            data_source = cls._stream_insert_records(
                name=name,
                uploaded_file=uploaded_file,
                detected_format=detected_format,
                user=user,
                sheet_name=sheet_name,
                description=description,
            )
        except DataSourceValidationError as err:
            cls._log_import_failure(name, user, str(err))
            raise
        except DataSourceImportError:
            raise
        except Exception as err:
            logger.exception("Unexpected failure importing data source %r", name)
            cls._log_import_failure(name, user, type(err).__name__)
            safe_error = _(
                "Не удалось обработать файл набора данных. Проверьте корректность структуры файла."
            )
            raise DataSourceImportError(safe_error) from err

        AuditService.log(
            action="DATA_SOURCE_IMPORTED",
            resource_type="DataSource",
            resource_id=str(data_source.id),
            user=user,
            details={
                "name": data_source.name,
                "format": data_source.format,
                "rows": data_source.row_count,
                "columns": data_source.column_count,
                "sheet": data_source.sheet_name,
            },
        )
        return data_source

    @classmethod
    def delete_data_source(cls, data_source_id: int, user: Any | None = None) -> bool:
        """Deletes a DataSource, cascades its records, and removes the file from disk."""
        data_source = DataSource.objects.filter(pk=data_source_id).first()
        if not data_source:
            return False

        if user is not None:
            require_permission(
                can_delete_data_source(user, data_source),
                _("У вас нет прав на удаление данного источника данных."),
            )

        file_ref = get_storage_ref(data_source.file)

        name = data_source.name
        rows = data_source.row_count

        with transaction.atomic():
            data_source.delete()

        delete_storage_file(*file_ref)

        AuditService.log(
            action="DATA_SOURCE_DELETED",
            resource_type="DataSource",
            resource_id=str(data_source_id),
            user=user,
            details={"name": name, "rows_deleted": rows},
        )
        return True

    @classmethod
    def list_for_user(
        cls,
        user: Any,
        *,
        search: str = "",
        file_format: str = "",
    ) -> QuerySet[DataSource]:
        """Returns data sources accessible to user filtered by search term or format."""
        qs = scope_data_sources(
            DataSource.objects.select_related("uploaded_by"),
            user,
        ).order_by("-created_at")
        cleaned_search = (search or "").strip()
        if cleaned_search:
            qs = qs.filter(
                Q(name__icontains=cleaned_search) | Q(description__icontains=cleaned_search)
            )
        cleaned_fmt = (file_format or "").strip().lower()
        if cleaned_fmt in {DataSourceFormat.CSV, DataSourceFormat.XLSX}:
            qs = qs.filter(format=cleaned_fmt)
        return qs

    @classmethod
    def inspect_xlsx_sheets(cls, uploaded_file: Any, *, user: Any | None = None) -> list[str]:
        """Validates an uploaded XLSX stream and returns worksheet tab names for upload UX."""
        if user is not None:
            require_permission(
                can_manage_data_sources(user),
                _("У вашей роли недостаточно прав для загрузки источников данных."),
            )
        if uploaded_file is None:
            raise DataSourceValidationError(_("Файл не передан."))
        detected_format = DataSourceSecurityValidator.validate_file(uploaded_file)
        if detected_format != DataSourceFormat.XLSX:
            return []
        return XlsxImportService.get_sheet_names(uploaded_file)

    @classmethod
    def get_paginated_records(
        cls,
        data_source: DataSource,
        page_number: int = 1,
        page_size: int | None = None,
        *,
        search: str = "",
    ) -> Page:
        """Returns paginated DataRecord query for previewing and searching tabular records."""
        queryset = data_source.records.all().order_by("row_number")
        cleaned = (search or "").strip()
        if cleaned:
            if data_source.row_count > 5000:
                if cleaned.isdigit():
                    queryset = queryset.filter(row_number=int(cleaned))
                else:
                    queryset = queryset.filter(row_number__lte=5000)
                    needle = cleaned.casefold()
                    filtered = [
                        rec
                        for rec in queryset
                        if any(needle in str(val).casefold() for val in rec.data.values())
                    ]
                    queryset = filtered
            else:
                needle = cleaned.casefold()
                filtered = [
                    rec
                    for rec in queryset
                    if needle in str(rec.row_number)
                    or any(needle in str(val).casefold() for val in rec.data.values())
                ]
                queryset = filtered
        return paginate_queryset(
            queryset,
            page_number=page_number,
            page_size=page_size,
            setting_name="FLOWDOW_DATA_RECORDS_PAGE_SIZE",
        )

    @classmethod
    def matching_record_ids(cls, data_source: DataSource, search: str) -> list[int]:
        """Finds matching row IDs throughout the source without retaining cell data in memory."""
        records = data_source.records.order_by("row_number")
        needle = search.strip().casefold()
        if not needle:
            return list(records.values_list("pk", flat=True))
        return [
            pk
            for pk, row_number, data in records.values_list("pk", "row_number", "data").iterator(
                chunk_size=500
            )
            if needle in str(row_number)
            or any(needle in str(value).casefold() for value in data.values())
        ]

    @classmethod
    def get_preview_records(
        cls,
        data_source: DataSource,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Returns the first N rows for quick summary display."""
        records = data_source.records.all().order_by("row_number")[:limit]
        return [r.data for r in records]
