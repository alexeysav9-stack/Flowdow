"""Unified Jinja2 sandbox configuration and strict AST validation for DOCX templates."""

import builtins
import io
import os
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.utils.translation import gettext_lazy as _
from docxtpl import DocxTemplate
from jinja2 import Undefined, meta, nodes, pass_eval_context
from jinja2.exceptions import SecurityError, TemplateError, TemplateSyntaxError
from jinja2.filters import FILTERS as JINJA_DEFAULT_FILTERS
from jinja2.lexer import (
    TOKEN_BLOCK_BEGIN,
    TOKEN_BLOCK_END,
    TOKEN_LINECOMMENT,
    TOKEN_LINECOMMENT_BEGIN,
    TOKEN_LINECOMMENT_END,
    TOKEN_LINESTATEMENT_BEGIN,
    TOKEN_LINESTATEMENT_END,
    TOKEN_RAW_BEGIN,
    TOKEN_RAW_END,
)
from jinja2.sandbox import ImmutableSandboxedEnvironment
from lxml import etree
from markupsafe import escape, soft_str

from apps.core.archive_security import validate_docx_archive

VALID_IDENTIFIER_REGEX = re.compile(r"^[^\W\d]\w*$")

MAX_AST_DEPTH = 32
MAX_AST_NODES = 100_000
MAX_CONST_STRING_LENGTH = 2_000

MAX_XML_SOURCE_LENGTH = 10 * 1024 * 1024
MAX_XML_TEXT_FRAGMENT_LENGTH = 65_536
MAX_JINJA_EXPRESSIONS = 2_000
MAX_JINJA_EXPRESSION_LENGTH = 8_192
MAX_TOTAL_JINJA_EXPRESSION_CHARS = 200_000
MAX_RAW_TAG_NODES_SPAN = 128

MAX_FILTER_CHAIN_DEPTH = 10
MAX_REPLACE_FILTERS_PER_EXPR = 4
MAX_REPLACE_OUTPUT_LENGTH = 100_000

_XML_DECL_RE = re.compile(r"^\s*<\?xml[^?]*\?>")
_CLOSING_DELIM_MAP: dict[str, str] = {
    "{{": "}}",
    "{%": "%}",
    "{#": "#}",
}
_SAFE_XML_PARSER = etree.XMLParser(
    resolve_entities=False,
    no_network=True,
    dtd_validation=False,
    load_dtd=False,
    huge_tree=False,
)

FOOTNOTES_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"
)
CORE_PROPERTY_FIELDS: tuple[str, ...] = (
    "author",
    "comments",
    "identifier",
    "language",
    "subject",
    "title",
)

FORBIDDEN_TOKEN_TYPES: frozenset[str] = frozenset(
    {
        TOKEN_BLOCK_BEGIN,
        TOKEN_BLOCK_END,
        TOKEN_LINESTATEMENT_BEGIN,
        TOKEN_LINESTATEMENT_END,
        TOKEN_LINECOMMENT_BEGIN,
        TOKEN_LINECOMMENT_END,
        TOKEN_LINECOMMENT,
        TOKEN_RAW_BEGIN,
        TOKEN_RAW_END,
    }
)

# Jinja2 globals, context helpers, and sensitive Python/system names never allowed as variables.
FORBIDDEN_IDENTIFIERS: frozenset[str] = frozenset(vars(builtins).keys()) | frozenset(
    {
        "cycler",
        "joiner",
        "lipsum",
        "namespace",
        "range",
        "dict",
        "self",
        "loop",
        "super",
        "varargs",
        "kwargs",
        "caller",
        "true",
        "false",
        "none",
        "os",
        "sys",
        "subprocess",
        "importlib",
        "builtins",
        "ctypes",
        "socket",
        "pathlib",
        "shutil",
        "pickle",
        "marshal",
        "codecs",
        "operator",
        "inspect",
        "traceback",
        "gc",
        "types",
        "config",
        "request",
        "session",
        "g",
        "url_for",
        "get_flashed_messages",
    }
)


@dataclass(frozen=True)
class FilterSpec:
    """Strict argument specification for an allowlisted Jinja2 filter."""

    max_args: int
    allowed_kwargs: frozenset[str] = frozenset()


ALLOWED_FILTER_SPECS: dict[str, FilterSpec] = {
    "upper": FilterSpec(max_args=0),
    "lower": FilterSpec(max_args=0),
    "capitalize": FilterSpec(max_args=0),
    "title": FilterSpec(max_args=0),
    "trim": FilterSpec(max_args=1, allowed_kwargs=frozenset({"chars"})),
    "default": FilterSpec(max_args=2, allowed_kwargs=frozenset({"default_value", "boolean"})),
    "d": FilterSpec(max_args=2, allowed_kwargs=frozenset({"default_value", "boolean"})),
    "replace": FilterSpec(max_args=3, allowed_kwargs=frozenset({"old", "new", "count"})),
}


class TemplateSecurityError(SecurityError):
    """Raised when a DOCX template contains disallowed or dangerous Jinja2 syntax.

    Messages must remain generic and never expose tracebacks, filesystem paths, or internals.
    """


def validate_template_identifier(name: str) -> str:
    """Validates that a template variable name is a safe, non-private, non-builtin identifier."""
    if not isinstance(name, str) or not name:
        raise TemplateSecurityError(_("Шаблон содержит недопустимый идентификатор переменной."))

    # Reject Unicode compatibility homoglyphs (e.g. mathematical bold '𝐜𝐲𝐜𝐥𝐞𝐫' or fullwidth '_').
    if unicodedata.normalize("NFC", name) != unicodedata.normalize("NFKC", name):
        raise TemplateSecurityError(
            _("Шаблон содержит недопустимые Unicode-символы в имени переменной.")
        )

    if name.startswith("_"):
        raise TemplateSecurityError(
            _("Шаблон содержит запрещённое обращение к приватному или служебному имени.")
        )

    if not name.isidentifier() or not VALID_IDENTIFIER_REGEX.match(name):
        raise TemplateSecurityError(_("Шаблон содержит некорректное имя переменной."))

    if name in FORBIDDEN_IDENTIFIERS:
        raise TemplateSecurityError(
            _("Шаблон использует запрещённое зарезервированное имя объекта или модуля.")
        )

    return name


def validate_jinja_tokens(env: "SafeDocxJinjaEnvironment", source: str) -> None:
    """Rejects statement blocks, raw blocks, and line statements before AST parsing."""
    for _lineno, token_type, _value in env.lexer.tokeniter(source, None, None):
        if token_type in FORBIDDEN_TOKEN_TYPES:
            raise TemplateSecurityError(
                _("Шаблон содержит неподдерживаемые управляющие блоки или директивы Jinja2.")
            )


def _validate_ast_node(
    node: nodes.Node,
    depth: int,
    state: dict[str, int],
    *,
    filter_depth: int = 0,
    expr_state: dict[str, int] | None = None,
) -> None:
    """Recursively validates a Jinja2 AST node against a strict allowlist."""
    if depth > MAX_AST_DEPTH:
        raise TemplateSecurityError(
            _("Превышена допустимая глубина вложенности выражений в шаблоне.")
        )

    state["count"] += 1
    if state["count"] > MAX_AST_NODES:
        raise TemplateSecurityError(_("Превышен допустимый объём выражений в шаблоне."))

    node_type = type(node)

    if node_type is nodes.Template:
        if depth != 0 or not isinstance(node.body, list):
            raise TemplateSecurityError(_("Недопустимая структура AST шаблона."))
        for child in node.body:
            if type(child) is not nodes.Output:
                raise TemplateSecurityError(
                    _("Шаблон может содержать только текст и подстановки переменных.")
                )
            _validate_ast_node(child, depth + 1, state)
        return

    if node_type is nodes.Output:
        if not isinstance(node.nodes, list):
            raise TemplateSecurityError(_("Недопустимая структура вывода в шаблоне."))
        for child in node.nodes:
            _validate_ast_node(
                child,
                depth + 1,
                state,
                filter_depth=0,
                expr_state={"replace_count": 0},
            )
        return

    if node_type is nodes.TemplateData:
        return

    if node_type is nodes.Name:
        if node.ctx != "load":
            raise TemplateSecurityError(
                _("Присваивание и изменение переменных в шаблоне запрещено.")
            )
        validate_template_identifier(node.name)
        return

    if node_type is nodes.Const:
        if type(node.value) not in (str, int, float, bool, type(None)):
            raise TemplateSecurityError(_("Недопустимый тип константы в шаблоне."))
        if isinstance(node.value, str) and len(node.value) > MAX_CONST_STRING_LENGTH:
            raise TemplateSecurityError(_("Превышена допустимая длина строковой константы."))
        return

    if node_type is nodes.Filter:
        if node.node is None:
            raise TemplateSecurityError(_("Блочные фильтры в шаблоне запрещены."))
        spec = ALLOWED_FILTER_SPECS.get(node.name)
        if spec is None:
            raise TemplateSecurityError(
                _("Шаблон использует запрещённый или неподдерживаемый фильтр Jinja2.")
            )
        next_filter_depth = filter_depth + 1
        if next_filter_depth > MAX_FILTER_CHAIN_DEPTH:
            raise TemplateSecurityError(_("Превышена допустимая длина цепочки фильтров в шаблоне."))
        active_expr_state = expr_state if expr_state is not None else {"replace_count": 0}
        if node.name == "replace":
            active_expr_state["replace_count"] += 1
            if active_expr_state["replace_count"] > MAX_REPLACE_FILTERS_PER_EXPR:
                raise TemplateSecurityError(
                    _("Превышено допустимое количество фильтров replace в одном выражении.")
                )
        if node.dyn_args is not None or node.dyn_kwargs is not None:
            raise TemplateSecurityError(_("Распаковка аргументов в фильтрах шаблона запрещена."))
        if len(node.args) > spec.max_args:
            raise TemplateSecurityError(_("Недопустимое количество аргументов фильтра в шаблоне."))
        _validate_ast_node(
            node.node,
            depth + 1,
            state,
            filter_depth=next_filter_depth,
            expr_state=active_expr_state,
        )
        for arg in node.args:
            _validate_ast_node(
                arg,
                depth + 1,
                state,
                filter_depth=next_filter_depth,
                expr_state=active_expr_state,
            )
        for kw in node.kwargs:
            if type(kw) is not nodes.Keyword or kw.key not in spec.allowed_kwargs:
                raise TemplateSecurityError(
                    _("Недопустимый именованный аргумент фильтра в шаблоне.")
                )
            _validate_ast_node(
                kw.value,
                depth + 1,
                state,
                filter_depth=next_filter_depth,
                expr_state=active_expr_state,
            )
        return

    raise TemplateSecurityError(
        _("Шаблон содержит запрещённое или неподдерживаемое выражение Jinja2.")
    )


def validate_jinja_ast(ast: nodes.Template) -> None:
    """Validates an entire parsed Jinja2 Template AST against the strict allowlist."""
    if type(ast) is not nodes.Template:
        raise TemplateSecurityError(_("Недопустимый корневой узел шаблона."))
    _validate_ast_node(ast, depth=0, state={"count": 0})


@pass_eval_context
def _safe_replace_filter(
    eval_ctx: Any,
    s: Any,
    old: Any,
    new: Any,
    count: int | None = None,
) -> str:
    """Bounded string replacement filter preventing exponential memory amplification."""
    if count is not None:
        if isinstance(count, bool) or not isinstance(count, int):
            raise TemplateSecurityError(_("Некорректный параметр count в фильтре replace шаблона."))
        count_val = count
    else:
        count_val = -1

    if not eval_ctx.autoescape:
        base_str = str(s)
    elif hasattr(old, "__html__") or hasattr(new, "__html__") and not hasattr(s, "__html__"):
        base_str = escape(s)
    else:
        base_str = soft_str(s)

    old_str = soft_str(old)
    new_str = soft_str(new)

    if len(base_str) > MAX_REPLACE_OUTPUT_LENGTH or len(new_str) > MAX_REPLACE_OUTPUT_LENGTH:
        raise TemplateSecurityError(_("Превышен допустимый размер входных данных фильтра replace."))

    if count_val == 0:
        return base_str

    if old_str == "":
        max_insertions = len(base_str) + 1
        replacements = min(max_insertions, count_val) if count_val > 0 else max_insertions
        estimated_len = len(base_str) + replacements * len(new_str)
    elif len(new_str) > len(old_str):
        occurrences = base_str.count(old_str)
        replacements = min(occurrences, count_val) if count_val > 0 else occurrences
        estimated_len = len(base_str) + replacements * (len(new_str) - len(old_str))
    else:
        estimated_len = len(base_str)

    if estimated_len > MAX_REPLACE_OUTPUT_LENGTH:
        raise TemplateSecurityError(_("Превышен допустимый размер результата фильтра replace."))

    result = base_str.replace(old_str, new_str, count_val)
    if len(result) > MAX_REPLACE_OUTPUT_LENGTH:
        raise TemplateSecurityError(_("Превышен допустимый размер результата фильтра replace."))
    return result


class SafeDocxJinjaEnvironment(ImmutableSandboxedEnvironment):
    """Hardened Jinja2 environment enforcing AST allowlisting, XML escaping, and bounded filters."""

    def __init__(self, *, autoescape: bool = True) -> None:
        super().__init__(
            block_start_string="{%",
            block_end_string="%}",
            variable_start_string="{{",
            variable_end_string="}}",
            comment_start_string="{#",
            comment_end_string="#}",
            line_statement_prefix=None,
            line_comment_prefix=None,
            extensions=(),
            optimized=True,
            undefined=Undefined,
            finalize=None,
            autoescape=autoescape,
            loader=None,
            cache_size=0,
            auto_reload=False,
            bytecode_cache=None,
            enable_async=False,
        )
        self.globals.clear()
        self.filters = {
            name: (_safe_replace_filter if name == "replace" else JINJA_DEFAULT_FILTERS[name])
            for name in ALLOWED_FILTER_SPECS
        }
        self.tests.clear()

    def add_extension(self, extension: Any) -> None:
        raise TemplateSecurityError(_("Расширения Jinja2 отключены политикой безопасности."))

    def overlay(self, *args: Any, **kwargs: Any) -> Any:
        raise TemplateSecurityError(
            _("Модификация защищённой среды выполнения шаблонов запрещена.")
        )

    def is_safe_attribute(self, obj: Any, attr: str, value: Any) -> bool:
        return False

    def is_safe_callable(self, obj: Any) -> bool:
        return False

    def getattr(self, obj: Any, attribute: str) -> Any:
        raise TemplateSecurityError(_("Доступ к атрибутам объектов в шаблоне запрещён."))

    def getitem(self, obj: Any, argument: Any) -> Any:
        raise TemplateSecurityError(_("Индексный доступ к объектам в шаблоне запрещён."))

    def _parse(self, source: str, name: str | None, filename: str | None) -> nodes.Template:
        validate_jinja_tokens(self, source)
        ast = super()._parse(source, name, filename)
        validate_jinja_ast(ast)
        return ast

    def compile(
        self,
        source: str | nodes.Template,
        name: str | None = None,
        filename: str | None = None,
        raw: bool = False,
        defer_init: bool = False,
    ) -> Any:
        if isinstance(source, nodes.Template):
            validate_jinja_ast(source)
        return super().compile(
            source,
            name=name,
            filename=filename,
            raw=raw,
            defer_init=defer_init,
        )


def create_safe_jinja_environment(*, autoescape: bool = True) -> SafeDocxJinjaEnvironment:
    """Factory returning a fresh, hardened Jinja2 environment for DOCX inspection and rendering."""
    return SafeDocxJinjaEnvironment(autoescape=autoescape)


class _JinjaDelimiterScanner:
    """Linear-time O(N) state machine validating Jinja2 delimiters across split XML text runs."""

    def __init__(self) -> None:
        self.open_delim: str | None = None
        self.open_expr_len: int = 0
        self.expr_count: int = 0
        self.total_expr_chars: int = 0
        self.has_jinja: bool = False
        self.pending_open_brace: bool = False
        self.pending_nested_brace: bool = False
        self.pending_close_char: str | None = None
        self.pending_stray_close: bool = False
        self.span_nodes: int = 0

    def step_node(self) -> None:
        """Tracks XML node transitions across open delimiters to block split-node floods."""
        if self.open_delim is not None or self.pending_open_brace:
            self.span_nodes += 1
            if self.span_nodes > MAX_RAW_TAG_NODES_SPAN:
                raise TemplateSecurityError(
                    _(
                        "Выражение Jinja2 в шаблоне DOCX фрагментировано через недопустимо большое число тегов."
                    )
                )

    def feed(self, text: str) -> None:
        """Processes a single text fragment in exact document order."""
        if not text:
            return
        i = 0
        n = len(text)

        while i < n:
            ch = text[i]

            if self.pending_open_brace:
                self.pending_open_brace = False
                if ch in ("{", "%", "#"):
                    self._open_tag("{" + ch)
                    i += 1
                    continue
                self.span_nodes = 0

            if self.pending_nested_brace:
                self.pending_nested_brace = False
                if ch in ("{", "%", "#"):
                    raise TemplateSecurityError(
                        _("Шаблон содержит вложенный или некорректный разделитель Jinja2.")
                    )

            if self.pending_stray_close:
                self.pending_stray_close = False
                if ch == "}":
                    raise TemplateSecurityError(
                        _("Шаблон содержит незакрытый или некорректный разделитель Jinja2.")
                    )

            if self.pending_close_char is not None:
                prev = self.pending_close_char
                self.pending_close_char = None
                expected_close = _CLOSING_DELIM_MAP[self.open_delim]  # type: ignore[index]
                if ch == "}":
                    if prev + "}" == expected_close:
                        self._close_tag(extra_len=1)
                        i += 1
                        continue
                    raise TemplateSecurityError(
                        _("Шаблон содержит несогласованные разделители Jinja2.")
                    )

            if self.open_delim is None:
                if ch == "{":
                    if i + 1 < n:
                        nxt = text[i + 1]
                        if nxt in ("{", "%", "#"):
                            self._open_tag("{" + nxt)
                            i += 2
                            continue
                    else:
                        self.pending_open_brace = True
                        self.span_nodes = 0
                    i += 1
                    continue
                if ch in ("}", "%", "#"):
                    if i + 1 < n and text[i + 1] == "}":
                        raise TemplateSecurityError(
                            _("Шаблон содержит незакрытый или некорректный разделитель Jinja2.")
                        )
                    if i + 1 == n:
                        self.pending_stray_close = True
                i += 1
            else:
                self.open_expr_len += 1
                if self.open_expr_len > MAX_JINJA_EXPRESSION_LENGTH:
                    raise TemplateSecurityError(
                        _("Превышена допустимая длина выражения Jinja2 в шаблоне DOCX.")
                    )

                if ch == "{":
                    if i + 1 < n and text[i + 1] in ("{", "%", "#"):
                        raise TemplateSecurityError(
                            _("Шаблон содержит вложенный или некорректный разделитель Jinja2.")
                        )
                    if i + 1 == n:
                        self.pending_nested_brace = True
                    i += 1
                    continue

                expected_close = _CLOSING_DELIM_MAP[self.open_delim]
                if ch == expected_close[0]:
                    if i + 1 < n:
                        if text[i + 1] == "}":
                            self._close_tag(extra_len=1)
                            i += 2
                            continue
                    else:
                        self.pending_close_char = ch
                        i += 1
                        continue
                elif ch in ("}", "%", "#"):
                    if i + 1 < n and text[i + 1] == "}":
                        raise TemplateSecurityError(
                            _("Шаблон содержит несогласованные разделители Jinja2.")
                        )
                    if i + 1 == n:
                        self.pending_close_char = ch
                        i += 1
                        continue

                i += 1

    def finish(self) -> bool:
        """Verifies no Jinja2 tag remains unclosed and returns whether any Jinja2 tag was found."""
        if self.open_delim is not None:
            raise TemplateSecurityError(_("Шаблон содержит незакрытый тег Jinja2."))
        return self.has_jinja

    def _open_tag(self, delim: str) -> None:
        self.expr_count += 1
        if self.expr_count > MAX_JINJA_EXPRESSIONS:
            raise TemplateSecurityError(
                _("Превышено допустимое количество выражений в шаблоне DOCX.")
            )
        self.open_delim = delim
        self.open_expr_len = 2
        self.has_jinja = True
        self.span_nodes = 0

    def _close_tag(self, *, extra_len: int) -> None:
        expr_len = self.open_expr_len + extra_len
        if expr_len > MAX_JINJA_EXPRESSION_LENGTH:
            raise TemplateSecurityError(
                _("Превышена допустимая длина выражения Jinja2 в шаблоне DOCX.")
            )
        self.total_expr_chars += expr_len
        if self.total_expr_chars > MAX_TOTAL_JINJA_EXPRESSION_CHARS:
            raise TemplateSecurityError(
                _("Превышен допустимый суммарный объём выражений в шаблоне DOCX.")
            )
        self.open_delim = None
        self.open_expr_len = 0
        self.span_nodes = 0


def _validate_plain_text_before_jinja(text: str) -> bool:
    """Validates length and Jinja2 delimiter balance of a plain-text source in O(N) time."""
    if len(text) > MAX_XML_TEXT_FRAGMENT_LENGTH:
        raise TemplateSecurityError(
            _("Размер текстового фрагмента в шаблоне DOCX превышает допустимый лимит.")
        )
    scanner = _JinjaDelimiterScanner()
    scanner.feed(text)
    return scanner.finish()


def validate_xml_before_patch(raw_xml: str) -> bool:
    """Validates DOCX XML fragment sizes and Jinja2 delimiter safety BEFORE docxtpl.patch_xml().

    Prevents quadratic ReDoS in docxtpl.patch_xml() by enforcing fragment size limits,
    expression count/length bounds, and balanced delimiters in strict O(N) time.
    """
    if not raw_xml:
        return False
    if len(raw_xml) > MAX_XML_SOURCE_LENGTH:
        raise TemplateSecurityError(_("Размер XML-компонента шаблона превышает допустимый лимит."))

    xml_for_parse = _XML_DECL_RE.sub("", raw_xml, count=1)
    try:
        root = etree.fromstring(xml_for_parse.encode("utf-8"), parser=_SAFE_XML_PARSER)
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise TemplateSecurityError(_("Документ содержит некорректную XML-разметку.")) from exc

    text_scanner = _JinjaDelimiterScanner()
    for event, elem in etree.iterwalk(root, events=("start", "end")):
        if event == "start":
            for attr_val in elem.attrib.values():
                _validate_plain_text_before_jinja(attr_val)
            if elem.text:
                if len(elem.text) > MAX_XML_TEXT_FRAGMENT_LENGTH:
                    raise TemplateSecurityError(
                        _("Размер текстового фрагмента в шаблоне DOCX превышает допустимый лимит.")
                    )
                text_scanner.feed(elem.text)
            text_scanner.step_node()
        elif elem.tail:
            if len(elem.tail) > MAX_XML_TEXT_FRAGMENT_LENGTH:
                raise TemplateSecurityError(
                    _("Размер текстового фрагмента в шаблоне DOCX превышает допустимый лимит.")
                )
            text_scanner.feed(elem.tail)
            text_scanner.step_node()

    return text_scanner.finish()


def _unescape_amp_in_jinja_tags(xml: str) -> str:
    """Normalizes XML-encoded ampersands inside Jinja2 expressions for autoescaped rendering."""
    if "&amp;" not in xml:
        return xml
    return re.sub(
        r"(?<=\{[\{%])(.*?)(?=[\}%]})",
        lambda m: m.group(0).replace("&amp;", "&"),
        xml,
    )


def _patch_docx_xml(base_patch_fn: Callable[[str], str], raw_xml: str) -> str:
    """Runs O(N) pre-validation before invoking docxtpl's XML patcher."""
    has_jinja = validate_xml_before_patch(raw_xml)
    if not has_jinja and "{{" not in raw_xml and "{%" not in raw_xml and "{#" not in raw_xml:
        return raw_xml
    patched = base_patch_fn(raw_xml)
    return _unescape_amp_in_jinja_tags(patched)


class _SafeDocxTemplate(DocxTemplate):
    """DocxTemplate wrapper applying pre-patch ReDoS checks and separate plain-text properties env."""

    def __init__(self, template_file: Any, *, properties_jinja_env: Any = None) -> None:
        super().__init__(template_file)
        self._properties_jinja_env = properties_jinja_env

    def patch_xml(self, src_xml: str) -> str:
        return _patch_docx_xml(super().patch_xml, src_xml)

    def render_properties(self, context: dict[str, Any], jinja_env: Any = None) -> None:
        effective_env = (
            self._properties_jinja_env if self._properties_jinja_env is not None else jinja_env
        )
        super().render_properties(context, effective_env)


def _normalize_xml_for_jinja(doc: DocxTemplate, raw_xml: str) -> str:
    """Applies bounded pre-validation and exact XML preprocessing used by docxtpl."""
    if isinstance(doc, _SafeDocxTemplate):
        patched = doc.patch_xml(raw_xml)
    else:
        patched = _patch_docx_xml(doc.patch_xml, raw_xml)
    return re.sub(r"<w:p([ >])", r"\n<w:p\1", patched)


def _extract_docx_jinja_parts(doc: DocxTemplate) -> tuple[list[str], list[str]]:
    """Extracts validated XML sources and plain-text core properties separately."""
    doc.init_docx()
    xml_sources: list[str] = []
    property_sources: list[str] = []

    # 1. Main document body
    xml_sources.append(_normalize_xml_for_jinja(doc, doc.get_xml()))

    # 2. Headers and footers
    for uri in (doc.HEADER_URI, doc.FOOTER_URI):
        for _rel_key, part in doc.get_headers_footers(uri):
            xml_sources.append(_normalize_xml_for_jinja(doc, doc.get_part_xml(part)))

    # 3. Footnotes
    seen_footnote_parts: set[int] = set()
    for section in doc.docx.sections:
        for part in section.part.package.parts:
            if part.content_type == FOOTNOTES_CONTENT_TYPE and id(part) not in seen_footnote_parts:
                seen_footnote_parts.add(id(part))
                raw_blob = part.blob.decode("utf-8") if isinstance(part.blob, bytes) else part.blob
                xml_sources.append(_normalize_xml_for_jinja(doc, raw_blob))

    # 4. Core properties (evaluated by DocxTemplate.render_properties as plain text)
    for prop in CORE_PROPERTY_FIELDS:
        value = getattr(doc.docx.core_properties, prop, "")
        if isinstance(value, str) and value:
            _validate_plain_text_before_jinja(value)
            property_sources.append(value)

    return xml_sources, property_sources


def extract_docx_jinja_sources(doc: DocxTemplate) -> list[str]:
    """Extracts every template string from a DOCX that DocxTemplate.render() evaluates."""
    xml_sources, property_sources = _extract_docx_jinja_parts(doc)
    return xml_sources + property_sources


def inspect_and_validate_docx(
    doc: DocxTemplate,
    jinja_env: SafeDocxJinjaEnvironment | None = None,
) -> list[str]:
    """Validates all Jinja2 expressions in a DOCX and returns sorted template variable names."""
    env = jinja_env if jinja_env is not None else create_safe_jinja_environment()
    variables: set[str] = set()

    for source in extract_docx_jinja_sources(doc):
        ast = env.parse(source)
        for var in meta.find_undeclared_variables(ast):
            variables.add(validate_template_identifier(var))

    return sorted(variables)


def _read_template_bytes(template_source: Any, max_file_size: int) -> bytes:
    """Reads validated DOCX bytes once into a bounded buffer for batch reuse."""
    if isinstance(template_source, (str, os.PathLike)):
        with open(template_source, "rb") as fh:
            data = fh.read(max_file_size + 1)
    else:
        stream = getattr(template_source, "file", template_source)
        if hasattr(stream, "seek") and hasattr(stream, "read"):
            initial_pos = stream.tell() if hasattr(stream, "tell") else 0
            try:
                stream.seek(0)
                data = stream.read(max_file_size + 1)
            finally:
                try:
                    stream.seek(initial_pos)
                except Exception:
                    pass
        elif hasattr(template_source, "read"):
            data = template_source.read(max_file_size + 1)
        else:
            raise TemplateSecurityError(_("Неподдерживаемый источник шаблона DOCX."))

    if len(data) > max_file_size:
        raise TemplateSecurityError(_("Размер файла шаблона превышает допустимый лимит."))
    return data


class _PreparedJinjaEnvProxy:
    """Scoped batch proxy serving pre-validated compiled templates from SafeDocxJinjaEnvironment."""

    def __init__(
        self,
        safe_env: SafeDocxJinjaEnvironment,
        compiled_templates: dict[str, Any],
    ) -> None:
        self._safe_env = safe_env
        self._compiled_templates = compiled_templates

    def from_string(self, source: str) -> Any:
        compiled = self._compiled_templates.get(source)
        if compiled is not None:
            return compiled
        return self._safe_env.from_string(source)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._safe_env, name)


class PreparedDocxTemplate:
    """Validated DOCX template container caching archive security & compiled Jinja ASTs."""

    def __init__(
        self,
        template_bytes: bytes,
        safe_env: SafeDocxJinjaEnvironment,
        compiled_templates: dict[str, Any],
        variables: list[str],
        *,
        plain_env: SafeDocxJinjaEnvironment | None = None,
        compiled_properties: dict[str, Any] | None = None,
    ) -> None:
        self.template_bytes = template_bytes
        self.safe_env = safe_env
        self.compiled_templates = compiled_templates
        self.variables = variables
        self.env_proxy = _PreparedJinjaEnvProxy(safe_env, compiled_templates)
        effective_plain_env = (
            plain_env if plain_env is not None else SafeDocxJinjaEnvironment(autoescape=False)
        )
        self.plain_env = effective_plain_env
        self.compiled_properties = compiled_properties if compiled_properties is not None else {}
        self.properties_env_proxy = _PreparedJinjaEnvProxy(
            effective_plain_env, self.compiled_properties
        )


def prepare_docx_template(template_source: Any) -> PreparedDocxTemplate:
    """Validates archive, XML, and Jinja2 AST once and compiles reusable templates."""
    max_template_size = getattr(settings, "FLOWDOW_MAX_TEMPLATE_FILE_SIZE", 10 * 1024 * 1024)
    validate_docx_archive(
        template_source,
        max_file_size=max_template_size,
        error_cls=TemplateSecurityError,
    )
    template_bytes = _read_template_bytes(template_source, max_template_size)
    safe_env = create_safe_jinja_environment(autoescape=True)
    plain_env = create_safe_jinja_environment(autoescape=False)
    doc = _SafeDocxTemplate(io.BytesIO(template_bytes))
    variables: set[str] = set()
    compiled_templates: dict[str, Any] = {}
    compiled_properties: dict[str, Any] = {}

    xml_sources, property_sources = _extract_docx_jinja_parts(doc)

    for source in xml_sources:
        ast = safe_env._parse(source, None, None)
        for var in meta.find_undeclared_variables(ast):
            variables.add(validate_template_identifier(var))
        compiled_templates[source] = safe_env.from_string(source)

    for source in property_sources:
        ast = plain_env._parse(source, None, None)
        for var in meta.find_undeclared_variables(ast):
            variables.add(validate_template_identifier(var))
        compiled_properties[source] = plain_env.from_string(source)

    return PreparedDocxTemplate(
        template_bytes=template_bytes,
        safe_env=safe_env,
        compiled_templates=compiled_templates,
        variables=sorted(variables),
        plain_env=plain_env,
        compiled_properties=compiled_properties,
    )


def render_prepared_docx(prepared: PreparedDocxTemplate, context: dict[str, Any]) -> io.BytesIO:
    """Renders an already-validated PreparedDocxTemplate with cached AST/environment."""
    doc = _SafeDocxTemplate(
        io.BytesIO(prepared.template_bytes),
        properties_jinja_env=prepared.properties_env_proxy,
    )
    doc.render(context, jinja_env=prepared.env_proxy, autoescape=False)
    output_stream = io.BytesIO()
    doc.save(output_stream)
    output_stream.seek(0)
    return output_stream


def render_docx_safely(template_source: Any, context: dict[str, Any]) -> io.BytesIO:
    """Validates archive, XML, and Jinja2 AST before rendering a DOCX in the sandbox."""
    prepared = prepare_docx_template(template_source)
    return render_prepared_docx(prepared, context)


__all__ = [
    "ALLOWED_FILTER_SPECS",
    "FORBIDDEN_IDENTIFIERS",
    "MAX_FILTER_CHAIN_DEPTH",
    "MAX_JINJA_EXPRESSIONS",
    "MAX_JINJA_EXPRESSION_LENGTH",
    "MAX_REPLACE_FILTERS_PER_EXPR",
    "MAX_REPLACE_OUTPUT_LENGTH",
    "MAX_XML_TEXT_FRAGMENT_LENGTH",
    "PreparedDocxTemplate",
    "SafeDocxJinjaEnvironment",
    "TemplateError",
    "TemplateSecurityError",
    "TemplateSyntaxError",
    "create_safe_jinja_environment",
    "extract_docx_jinja_sources",
    "inspect_and_validate_docx",
    "prepare_docx_template",
    "render_docx_safely",
    "render_prepared_docx",
    "validate_jinja_ast",
    "validate_template_identifier",
    "validate_xml_before_patch",
]
