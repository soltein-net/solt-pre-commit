# -*- coding: utf-8 -*-
# Copyright 2025 Soltein SA. de CV.
# License LGPL-3 or later (http://www.gnu.org/licenses/lgpl.html)

"""Advanced XML validations for Odoo modules.

Supports Odoo versions: 17.0, 18.0, 19.0

Detects:
- Deprecated active_id, active_ids, active_model usage
- Alert elements without proper role
- Dates a QWeb report prints in a format of its own instead of the language's
- Other problematic patterns in views
"""

import ast
import re
import warnings
from collections import defaultdict
from typing import Iterator, List, Optional, Tuple

from lxml import etree

from .config_loader import DEFAULT_ODOO_VERSION

# QWeb directives whose value reaches the document. A condition (t-if) prints
# nothing, and an attribute (t-att-*) is read by the browser or by the system
# the XML is for, which set their own format.
QWEB_OUTPUT_DIRECTIVES = {"t-out", "t-esc", "t-raw", "t-value"}
QWEB_FORMAT_STRING_DIRECTIVES = {"t-valuef", "t-valuef.translate"}

# The two ways QWeb interpolates an expression in a format string
QWEB_INTERPOLATION = re.compile(r"#\{(.+?)\}|\{\{(.+?)\}\}")

# <!-- solt-hooks:disable=<check> required-by: <who requires it> -->
EXEMPTION = re.compile(r"^\s*solt-hooks:disable=(?P<check>\w+)(?:\s+required-by:(?P<who>.*))?", re.DOTALL)


def _is_fixed_strftime_format(pattern: str) -> bool:
    """Tell whether a strftime pattern writes a day, a month and a year.

    A month name counts: strftime takes it from the server's locale, never
    from the language of the document.
    """
    codes = set(re.findall(r"%[-_0^#]?([A-Za-z])", pattern.replace("%%", "")))
    return bool(codes & set("DFxc")) or all(codes & set(part) for part in ("de", "mbBh", "yY"))


def _is_fixed_babel_format(pattern: str) -> bool:
    """Tell whether a babel pattern writes a day, a month and a year in figures.

    A month name does not count: babel writes it in the language of the
    document, and the language has no date format with names to use instead.
    """
    fields = [match.group() for match in re.finditer(r"([A-Za-z])\1*", re.sub(r"'[^']*'", "", pattern))]
    return (
        any(field[0] in "dD" for field in fields)
        and any(field in ("M", "MM", "L", "LL") for field in fields)
        and any(field[0] in "yYu" for field in fields)
    )


def _strings(nodes: List[ast.AST]) -> Iterator[str]:
    """Yield the string literals of some expressions."""
    for node in nodes:
        for child in ast.walk(node):
            if isinstance(child, ast.Constant) and isinstance(child.value, str):
                yield child.value


def _fixed_formats_of_expression(expression: str, is_options: bool) -> Iterator[str]:
    """Yield the fixed date formats an expression of a QWeb directive uses."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(" ".join(expression.split("\n")).strip(), mode="eval")
    except (SyntaxError, ValueError):
        return

    for node in ast.walk(tree):
        strftime_args, babel_args = [], []
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            if name == "strftime":
                strftime_args = node.args + [keyword.value for keyword in node.keywords]
            elif name in ("format_date", "format_datetime"):
                babel_args = node.args[1:] + [k.value for k in node.keywords if k.arg in ("date_format", "dt_format")]
            elif name == "dict" and is_options:
                babel_args = [keyword.value for keyword in node.keywords if keyword.arg == "format"]
        elif isinstance(node, ast.Dict) and is_options:
            babel_args = [
                value
                for key, value in zip(node.keys, node.values, strict=True)
                if isinstance(key, ast.Constant) and key.value == "format"
            ]
        yield from filter(_is_fixed_strftime_format, _strings(strftime_args))
        yield from filter(_is_fixed_babel_format, _strings(babel_args))


def _fixed_formats_of_attribute(name: str, value: str) -> Iterator[str]:
    """Yield the fixed date formats a QWeb attribute prints with."""
    if name == "t-options-format":
        yield from _fixed_formats_of_expression(f"{{'format': {value}}}", is_options=True)
    elif name in QWEB_OUTPUT_DIRECTIVES or name == "t-options":
        yield from _fixed_formats_of_expression(value, is_options=name == "t-options")
    elif name in QWEB_FORMAT_STRING_DIRECTIVES:
        for match in QWEB_INTERPOLATION.finditer(value):
            yield from _fixed_formats_of_expression(match.group(1) or match.group(2), is_options=False)


class ChecksOdooModuleXMLAdvanced:
    """Advanced XML validator for Odoo modules."""

    DEPRECATED_CONTEXT_VARS = {
        "active_id": "Use 'default_*' or pass via context explicitly",
        "active_ids": "Use 'default_*' or pass via context explicitly",
        "active_model": "Use 'default_*' or pass via context explicitly",
    }

    # Minimum ID value to report as potentially hardcoded
    # Small numbers (<=100) are often legitimate values like:
    # - Selection field values (1, 2, 3...)
    # - Month numbers (1-12)
    # - Limit values, percentages, etc.
    # Real record IDs in production databases are typically much larger
    HARDCODED_ID_THRESHOLD = 100

    def __init__(self, manifest_datas: List[dict], module_name: str, odoo_version: Optional[str] = None):
        self.module_name = module_name
        self.manifest_datas = manifest_datas
        self.checks_errors = defaultdict(list)
        self.odoo_version = odoo_version or DEFAULT_ODOO_VERSION

        for manifest_data in manifest_datas:
            self._parse_xml_file(manifest_data)

    def _parse_xml_file(self, manifest_data: dict):
        """Parse an XML file."""
        filename = manifest_data["filename"]
        try:
            with open(filename, "rb") as f:
                manifest_data["tree"] = etree.parse(f)
                manifest_data["parse_error"] = None
        except (FileNotFoundError, etree.XMLSyntaxError) as err:
            manifest_data["tree"] = None
            manifest_data["parse_error"] = err

    def check_deprecated_active_id_usage(self):
        """Detect deprecated use of active_id, active_ids, active_model.

        Odoo Warning:
        Using active_id, active_ids and active_model in expressions is deprecated
        """
        pattern = re.compile(r"\b(active_id|active_ids|active_model)\b")

        for manifest_data in self.manifest_datas:
            tree = manifest_data.get("tree")
            if tree is None:
                continue

            filename = manifest_data["filename"]

            search_attrs = [
                "context",
                "domain",
                "attrs",
                "options",
                "filter_domain",
                "default",
                "eval",
            ]

            for attr in search_attrs:
                for node in tree.xpath(f"//*[@{attr}]"):
                    value = node.get(attr, "")
                    matches = pattern.findall(value)

                    for match in matches:
                        self.checks_errors["xml_deprecated_active_id_usage"].append(
                            f'{filename}:{node.sourceline} Deprecated use of "{match}" in {attr}="{value[:50]}..."'
                        )

    def check_alert_missing_role(self):
        """Detect alert elements without proper role.

        Odoo Warning:
        An alert must have an alert, alertdialog or status role
        """
        for manifest_data in self.manifest_datas:
            tree = manifest_data.get("tree")
            if tree is None:
                continue

            filename = manifest_data["filename"]

            for node in tree.xpath("//*[contains(@class, 'alert-')]"):
                classes = node.get("class", "")
                role = node.get("role", "")

                if "alert-link" in classes:
                    continue

                valid_roles = {"alert", "alertdialog", "status"}
                if role not in valid_roles:
                    self.checks_errors["xml_alert_missing_role"].append(
                        f"{filename}:{node.sourceline} "
                        f'Element with class "{classes}" should have '
                        f'role="alert", role="alertdialog", or role="status"'
                    )

    def check_t_raw_usage(self):
        """Detect use of t-raw (deprecated in favor of t-out)."""
        for manifest_data in self.manifest_datas:
            tree = manifest_data.get("tree")
            if tree is None:
                continue

            filename = manifest_data["filename"]

            for node in tree.xpath("//*[@t-raw]"):
                value = node.get("t-raw", "")
                self.checks_errors["xml_deprecated_t_raw"].append(
                    f'{filename}:{node.sourceline} Deprecated t-raw="{value}", use t-out with markup() instead'
                )

    def check_hardcoded_ids(self):
        """Detect hardcoded IDs that should use ref().

        Only reports numbers greater than HARDCODED_ID_THRESHOLD (default: 100)
        to avoid false positives from:
        - Selection field values (1, 2, 3...)
        - Month numbers (1-12)
        - Limit values, percentages
        - Other legitimate small integer values in domains

        Real Odoo record IDs in production are typically much larger numbers.
        """
        id_pattern = re.compile(r"['\"](\d+)['\"]")

        for manifest_data in self.manifest_datas:
            tree = manifest_data.get("tree")
            if tree is None:
                continue

            filename = manifest_data["filename"]

            for attr in ["domain", "context", "eval"]:
                for node in tree.xpath(f"//*[@{attr}]"):
                    value = node.get(attr, "")

                    if "ref(" not in value:
                        matches = id_pattern.findall(value)
                        for match in matches:
                            # Only report IDs larger than threshold
                            # Small numbers are usually selection values, not record IDs
                            if int(match) > self.HARDCODED_ID_THRESHOLD:
                                self.checks_errors["xml_hardcoded_id"].append(
                                    f"{filename}:{node.sourceline} "
                                    f'Possible hardcoded ID "{match}" in {attr}, '
                                    f"consider using ref()"
                                )

    def check_duplicate_view_priority(self):
        """Detect views with same priority inheriting same view."""
        for manifest_data in self.manifest_datas:
            tree = manifest_data.get("tree")
            if tree is None:
                continue

            filename = manifest_data["filename"]

            inherit_groups = defaultdict(list)

            for record in tree.xpath("//record[@model='ir.ui.view']"):
                inherit_node = record.xpath("field[@name='inherit_id']")
                priority_node = record.xpath("field[@name='priority']")

                if not inherit_node:
                    continue

                inherit_ref = inherit_node[0].get("ref", "")
                priority = "16"

                if priority_node:
                    priority = priority_node[0].get("eval", priority_node[0].text or "16")

                key = (inherit_ref, priority)
                inherit_groups[key].append(
                    {
                        "id": record.get("id"),
                        "lineno": record.sourceline,
                    }
                )

            for (inherit_ref, priority), views in inherit_groups.items():
                if len(views) >= 2:
                    view_ids = ", ".join(v["id"] for v in views)
                    self.checks_errors["xml_duplicate_view_priority"].append(
                        f"{filename}:{views[0]['lineno']} "
                        f'Views ({view_ids}) inherit from "{inherit_ref}" '
                        f"with same priority {priority}"
                    )

    def check_report_fixed_date_format(self):
        """Detect dates a QWeb report prints in a format of its own.

        A date must follow the date format of the language (res.lang), which
        t-field and the date and datetime widgets already do. A format an
        authority or another system requires is exempted by a comment right
        before the element, naming who requires it:

            <!-- solt-hooks:disable=xml_report_fixed_date_format required-by: SAT, CFDI 4.0 schema -->
        """
        check = "xml_report_fixed_date_format"
        for manifest_data in self.manifest_datas:
            tree = manifest_data.get("tree")
            if tree is None:
                continue

            filename = manifest_data["filename"]
            with open(filename, encoding="utf-8", errors="replace") as source:
                lines = source.read().split("\n")

            for node, sourceline in self._iter_qweb_elements(tree):
                attributes = node.items()
                if node.tag == "attribute":  # an inheriting template sets one by name
                    attributes = [(node.get("name", ""), node.text or "")]
                formats = [
                    pattern for name, value in attributes for pattern in _fixed_formats_of_attribute(name, value)
                ]
                if not formats:
                    continue
                exemption = self._get_exemption(node, check)
                if exemption:
                    continue
                advice = (
                    "use t-field without format, or t-out with the date/datetime widget"
                    if exemption is None
                    else 'the exemption must name who requires it, "required-by: <who>"'
                )
                for pattern in formats:
                    lineno = self._find_line_in_tag(lines, node.tag, sourceline, pattern)
                    self.checks_errors[check].append(f'{filename}:{lineno} Fixed date format "{pattern}": {advice}')

    @staticmethod
    def _iter_qweb_elements(tree) -> Iterator[Tuple[etree._Element, int]]:
        """Yield the elements of a file with their line, HTML kept as text included.

        A document template may hold its body in a CDATA section, which the XML
        parser gives as the text of the <field>.
        """
        for node in tree.iter(etree.Element):
            yield node, node.sourceline
            if node.tag == "field" and "<" in (node.text or "") and " t-" in node.text:
                body = etree.fromstring(f"<div>{node.text}</div>", etree.HTMLParser())
                for child in body.iter(etree.Element):
                    yield child, node.sourceline + child.sourceline - 1

    @staticmethod
    def _get_exemption(node, check: str) -> Optional[str]:
        """Return who requires what a check reports on an element.

        Returns:
            The text after "required-by:" in the comment right before the
            element, "" if that comment names nobody, None if there is no
            comment disabling the check.
        """
        comment = node.getprevious()
        if comment is None or comment.tag is not etree.Comment or (comment.tail or "").strip():
            return None
        match = EXEMPTION.match(comment.text or "")
        if not match or match["check"] != check:
            return None
        who = (match["who"] or "").strip()
        return who if re.search(r"\w{2}", who) else ""

    @staticmethod
    def _find_line_in_tag(lines: List[str], tag: str, sourceline: int, text: str) -> int:
        """Return the line of a text inside a start tag.

        libxml2 gives the line where the tag ends, which in a tag of several
        lines is not the one to edit.
        """
        name = re.escape(tag.rpartition("}")[2])
        tag_start = re.compile(rf"<(?:[\w.-]+:)?{name}\b")
        for lineno in range(min(sourceline, len(lines)), 0, -1):
            if text in lines[lineno - 1]:
                return lineno
            if tag_start.search(lines[lineno - 1]):
                break
        return sourceline
