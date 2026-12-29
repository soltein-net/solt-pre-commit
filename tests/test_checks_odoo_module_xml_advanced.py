# -*- coding: utf-8 -*-
# Copyright 2026 Soltein SA. de CV.
# License LGPL-3 or later (http://www.gnu.org/licenses/lgpl.html)

"""Tests for checks_odoo_module_xml_advanced.py: ChecksOdooModuleXMLAdvanced's
deprecated active_id/t-raw usage, alert-role, hardcoded-id,
duplicate-view-priority, and fixed-date-format detectors."""

from pathlib import Path

import pytest
import yaml

from solt_pre_commit.checks_odoo_module_xml_advanced import ChecksOdooModuleXMLAdvanced
from solt_pre_commit.config_loader import DEFAULT_SEVERITY, Severity


def _manifest_data(path):
    return {"filename": str(path)}


def _write_xml(tmp_path, name, content):
    path = tmp_path / name
    path.write_text(content)
    return path


class TestParseXmlFile:
    def test_valid_xml_populates_tree_with_no_parse_error(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", "<odoo/>")
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        manifest_data = checks.manifest_datas[0]
        assert manifest_data["tree"] is not None
        assert manifest_data["parse_error"] is None

    def test_malformed_xml_leaves_tree_none_and_records_parse_error(self, tmp_path):
        path = _write_xml(tmp_path, "bad.xml", "<odoo><unclosed>")
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        manifest_data = checks.manifest_datas[0]
        assert manifest_data["tree"] is None
        assert manifest_data["parse_error"] is not None

    def test_missing_file_leaves_tree_none_and_records_parse_error(self, tmp_path):
        missing = tmp_path / "does_not_exist.xml"
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(missing)], "my_module")
        manifest_data = checks.manifest_datas[0]
        assert manifest_data["tree"] is None
        assert manifest_data["parse_error"] is not None

    def test_all_checks_are_no_ops_when_file_failed_to_parse(self, tmp_path):
        missing = tmp_path / "does_not_exist.xml"
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(missing)], "my_module")
        checks.check_deprecated_active_id_usage()
        checks.check_alert_missing_role()
        checks.check_t_raw_usage()
        checks.check_hardcoded_ids()
        checks.check_duplicate_view_priority()
        assert checks.checks_errors == {}


class TestCheckDeprecatedActiveIdUsage:
    def test_detects_active_id_in_context_attribute(self, tmp_path):
        path = _write_xml(
            tmp_path,
            "a.xml",
            '<odoo><field name="x" context="{\'default_partner_id\': active_id}"/></odoo>',
        )
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_deprecated_active_id_usage()
        (message,) = checks.checks_errors["xml_deprecated_active_id_usage"]
        assert 'Deprecated use of "active_id"' in message
        assert 'context="' in message

    def test_detects_active_ids_and_active_model_in_domain(self, tmp_path):
        path = _write_xml(
            tmp_path,
            "a.xml",
            "<odoo><field domain=\"[('id', 'in', active_ids), ('m', '=', active_model)]\"/></odoo>",
        )
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_deprecated_active_id_usage()
        messages = checks.checks_errors["xml_deprecated_active_id_usage"]
        assert len(messages) == 2

    def test_word_boundary_excludes_similarly_named_variables(self, tmp_path):
        # The regex is \b(active_id|active_ids|active_model)\b - "active_idx"
        # doesn't have a word-boundary between "id" and "x", so it's not a
        # false positive.
        path = _write_xml(tmp_path, "a.xml", "<odoo><field context=\"{'x': active_idx}\"/></odoo>")
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_deprecated_active_id_usage()
        assert checks.checks_errors == {}

    def test_attributes_outside_the_search_list_are_not_checked(self, tmp_path):
        # "context", "domain", "attrs", "options", "filter_domain", "default",
        # and "eval" are checked; an arbitrary attribute like "help" is not.
        path = _write_xml(tmp_path, "a.xml", '<odoo><field help="active_id is deprecated"/></odoo>')
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_deprecated_active_id_usage()
        assert checks.checks_errors == {}


class TestCheckAlertMissingRole:
    def test_alert_without_role_is_reported(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", '<odoo><div class="alert alert-warning">x</div></odoo>')
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_alert_missing_role()
        (message,) = checks.checks_errors["xml_alert_missing_role"]
        assert "should have" in message

    def test_alert_with_valid_role_is_not_reported(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", '<odoo><div class="alert alert-warning" role="alert">x</div></odoo>')
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_alert_missing_role()
        assert checks.checks_errors == {}

    def test_alert_with_invalid_role_is_reported(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", '<odoo><div class="alert alert-warning" role="bogus">x</div></odoo>')
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_alert_missing_role()
        assert len(checks.checks_errors["xml_alert_missing_role"]) == 1

    def test_alert_link_is_exempt_even_without_role(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", '<odoo><div class="alert alert-link">x</div></odoo>')
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_alert_missing_role()
        assert checks.checks_errors == {}

    def test_element_without_alert_class_is_ignored(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", '<odoo><div class="btn btn-primary">x</div></odoo>')
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_alert_missing_role()
        assert checks.checks_errors == {}


class TestCheckTRawUsage:
    def test_t_raw_attribute_is_reported(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", '<odoo><field t-raw="some_value"/></odoo>')
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_t_raw_usage()
        (message,) = checks.checks_errors["xml_deprecated_t_raw"]
        assert 't-raw="some_value"' in message
        assert "t-out" in message

    def test_no_t_raw_attribute_is_not_reported(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", '<odoo><field t-out="some_value"/></odoo>')
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_t_raw_usage()
        assert checks.checks_errors == {}


class TestCheckHardcodedIds:
    def test_id_above_threshold_is_reported(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", "<odoo><field domain=\"[('id', '=', '150')]\"/></odoo>")
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_hardcoded_ids()
        (message,) = checks.checks_errors["xml_hardcoded_id"]
        assert 'Possible hardcoded ID "150"' in message

    def test_id_at_or_below_threshold_is_not_reported(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", "<odoo><field domain=\"[('id', '=', '100')]\"/></odoo>")
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_hardcoded_ids()
        assert checks.checks_errors == {}

    def test_value_using_ref_is_exempt_even_with_a_large_number_present(self, tmp_path):
        path = _write_xml(
            tmp_path,
            "a.xml",
            "<odoo><field domain=\"[('id', '=', ref('m.150')), ('x', '=', '999')]\"/></odoo>",
        )
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_hardcoded_ids()
        assert checks.checks_errors == {}

    def test_checks_context_and_eval_attributes_too(self, tmp_path):
        path = _write_xml(tmp_path, "a.xml", "<odoo><field context=\"{'x': '200'}\"/></odoo>")
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_hardcoded_ids()
        assert len(checks.checks_errors["xml_hardcoded_id"]) == 1


class TestCheckDuplicateViewPriority:
    def test_two_views_inheriting_same_view_with_default_priority_is_a_duplicate(self, tmp_path):
        path = _write_xml(
            tmp_path,
            "a.xml",
            """<odoo>
                <record id="v1" model="ir.ui.view">
                    <field name="inherit_id" ref="base.view_x"/>
                </record>
                <record id="v2" model="ir.ui.view">
                    <field name="inherit_id" ref="base.view_x"/>
                </record>
            </odoo>""",
        )
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_duplicate_view_priority()
        (message,) = checks.checks_errors["xml_duplicate_view_priority"]
        assert "v1, v2" in message
        assert 'inherit from "base.view_x"' in message
        assert "priority 16" in message

    def test_different_priority_via_eval_is_not_a_duplicate(self, tmp_path):
        path = _write_xml(
            tmp_path,
            "a.xml",
            """<odoo>
                <record id="v1" model="ir.ui.view">
                    <field name="inherit_id" ref="base.view_x"/>
                </record>
                <record id="v2" model="ir.ui.view">
                    <field name="inherit_id" ref="base.view_x"/>
                    <field name="priority" eval="20"/>
                </record>
            </odoo>""",
        )
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_duplicate_view_priority()
        assert checks.checks_errors == {}

    def test_matching_priority_given_as_plain_text_is_a_duplicate(self, tmp_path):
        path = _write_xml(
            tmp_path,
            "a.xml",
            """<odoo>
                <record id="v1" model="ir.ui.view">
                    <field name="inherit_id" ref="base.view_y"/>
                    <field name="priority">30</field>
                </record>
                <record id="v2" model="ir.ui.view">
                    <field name="inherit_id" ref="base.view_y"/>
                    <field name="priority">30</field>
                </record>
            </odoo>""",
        )
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_duplicate_view_priority()
        assert len(checks.checks_errors["xml_duplicate_view_priority"]) == 1

    def test_view_without_inherit_id_is_ignored(self, tmp_path):
        path = _write_xml(
            tmp_path,
            "a.xml",
            """<odoo>
                <record id="v1" model="ir.ui.view">
                    <field name="name">a standalone view</field>
                </record>
            </odoo>""",
        )
        checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
        checks.check_duplicate_view_priority()
        assert checks.checks_errors == {}


DATE_CHECK = "xml_report_fixed_date_format"


def _date_messages(tmp_path, content):
    """Run the fixed-date-format check over one file and return (path, messages)."""
    path = _write_xml(tmp_path, "report.xml", content)
    checks = ChecksOdooModuleXMLAdvanced([_manifest_data(path)], "my_module")
    checks.check_report_fixed_date_format()
    return path, checks.checks_errors.get(DATE_CHECK, [])


def _qweb(body):
    return f'<odoo><template id="report">{body}</template></odoo>'


class TestCheckReportFixedDateFormat:
    @pytest.mark.parametrize(
        ("body", "pattern"),
        [
            # strftime: the pattern Python writes whatever the language says
            ("""<span t-out="o.date.strftime('%d/%m/%Y')"/>""", "%d/%m/%Y"),
            ("""<span t-esc="o.date.strftime('%Y-%m-%d')"/>""", "%Y-%m-%d"),
            ("""<span t-raw="o.date.strftime('%d-%m-%y')"/>""", "%d-%m-%y"),
            ("""<t t-set="day" t-value="o.date and o.date.strftime('%d/%m/%Y')"/>""", "%d/%m/%Y"),
            ("""<t t-set="day" t-valuef="Day {{ o.date.strftime('%d/%m/%Y') }}"/>""", "%d/%m/%Y"),
            ("""<t t-set="day" t-valuef="Day #{o.date.strftime('%d/%m/%Y')}"/>""", "%d/%m/%Y"),
            ("""<span t-out="' · ' + now.strftime('%d/%m/%Y %H:%M')"/>""", "%d/%m/%Y %H:%M"),
            ("""<span t-out="time.strftime('%-d/%-m/%Y')"/>""", "%-d/%-m/%Y"),
            ("""<span t-out="o.date.strftime('%F')"/>""", "%F"),
            # %B follows the server's locale, never the document's language
            ("""<span t-out="o.date.strftime('%B %d, %Y')"/>""", "%B %d, %Y"),
            # format_date / format_datetime with a pattern of their own
            ("""<t t-out="format_date(o.date, date_format='dd/MM/yyyy')"/>""", "dd/MM/yyyy"),
            ("""<t t-out="format_date(o.date, 'yyyy-MM-dd')"/>""", "yyyy-MM-dd"),
            ("""<t t-out="format_date(o.date, date_format='EEEE dd/MM/yyyy')"/>""", "EEEE dd/MM/yyyy"),
            ("""<t t-out="format_datetime(o.date, dt_format='dd/MM/yyyy HH:mm')"/>""", "dd/MM/yyyy HH:mm"),
            ("""<t t-out="format_datetime(o.date, 'UTC', 'dd/MM/yyyy')"/>""", "dd/MM/yyyy"),
            ("""<t t-out="tools.format_date(env, o.date, date_format='d.M.yy')"/>""", "d.M.yy"),
            # t-options, whole or one key at a time
            ("""<span t-field="o.date" t-options="{'format': 'dd/MM/yyyy'}"/>""", "dd/MM/yyyy"),
            ("""<span t-field="o.date" t-options='{"format": "dd/MM/yyyy"}'/>""", "dd/MM/yyyy"),
            ("""<span t-out="d" t-options="{'widget': 'date', 'format': 'YYYY-MM-dd'}"/>""", "YYYY-MM-dd"),
            ("""<span t-out="d" t-options="dict(widget='date', format='Y-MM-dd')"/>""", "Y-MM-dd"),
            ("""<span t-field="o.date" t-options-format="'dd/MM/yyyy'"/>""", "dd/MM/yyyy"),
            (
                """<span t-field="o.date" t-options="{'format': &quot;dd 'de' MM 'de' yyyy&quot;}"/>""",
                "dd 'de' MM 'de' yyyy",
            ),
        ],
    )
    def test_fixed_format_is_reported_with_its_replacement(self, tmp_path, body, pattern):
        path, messages = _date_messages(tmp_path, _qweb(body))
        assert messages == [
            f'{path}:1 Fixed date format "{pattern}": '
            "use t-field without format, or t-out with the date/datetime widget"
        ]

    @pytest.mark.parametrize(
        "body",
        [
            # what the check asks for
            """<span t-field="o.date"/>""",
            """<span t-field="o.date" t-options="{'date_only': True, 'hide_seconds': True}"/>""",
            """<span t-out="d" t-options="{'widget': 'date'}"/>""",
            """<t t-out="format_date(o.date)"/>""",
            """<t t-out="format_datetime(o.date, tz='America/Mexico_City', dt_format='short')"/>""",
            # time only
            """<span t-out="o.start.strftime('%H:%M')"/>""",
            """<span t-field="o.start" t-options="{'format': 'HH:mm'}"/>""",
            """<t t-out="format_datetime(o.start, dt_format='HH:mm')"/>""",
            # month or year only
            """<span t-out="o.date.strftime('%Y')"/>""",
            """<span t-out="o.date.strftime('%m/%Y')"/>""",
            """<t t-out="format_date(o.date, date_format='MMMM y')"/>""",
            # day and month without the year
            """<span t-out="o.date.strftime('%d/%m')"/>""",
            """<span t-field="o.date" t-options="{'format': 'dd MMM'}"/>""",
            """<t t-out="format_date(o.date, date_format='dd/MM')"/>""",
            # names of days or months: babel writes them in the language
            """<t t-out="format_date(o.date, date_format='EEEE')"/>""",
            """<span t-field="o.date" t-options="{'format': 'd MMM y'}"/>""",
            """<span t-field="o.date" t-options="{'format': 'MMMM d, y'}"/>""",
            # a format that is not a date's
            """<span t-field="o.qty" t-options="{'widget': 'duration', 'format': 'short'}"/>""",
            # read, not printed: a condition, an HTML or XML attribute, a parsed text
            """<div t-if="o.date.strftime('%d-%m-%Y')"/>""",
            """<input type="date" t-att-value="o.date.strftime('%Y-%m-%d')"/>""",
            """<t t-set="day" t-value="datetime.datetime.strptime(o.text, '%Y-%m-%d')"/>""",
            # a pattern that is only text
            """<span t-out="'%d/%m/%Y'"/>""",
            """<p>Write the date as %d/%m/%Y or dd/MM/yyyy</p>""",
            # not an expression Python can read
            """<span t-out="o.date.strftime('%d/%m/%Y'"/>""",
        ],
    )
    def test_legitimate_use_is_not_reported(self, tmp_path, body):
        _path, messages = _date_messages(tmp_path, _qweb(body))
        assert messages == []

    def test_search_domain_and_file_name_are_not_reported(self, tmp_path):
        _path, messages = _date_messages(
            tmp_path,
            """<odoo>
  <record id="search" model="ir.ui.view"><field name="arch" type="xml"><search>
    <filter name="today" domain="[('date', '=', context_today().strftime('%Y-%m-%d'))]"/>
  </search></field></record>
  <record id="action" model="ir.actions.report">
    <field name="print_report_name">'Orders - %s' % time.strftime('%Y-%m-%d')</field>
  </record>
  <record id="cron" model="ir.cron">
    <field name="nextcall" eval="DateTime.now().strftime('%Y-%m-%d %H:%M:%S')"/>
  </record>
</odoo>""",
        )
        assert messages == []

    def test_every_date_of_an_element_is_reported(self, tmp_path):
        _path, messages = _date_messages(
            tmp_path,
            _qweb("""<t t-value="'%s - %s' % (o.a.strftime('%d/%m/%Y'), o.b.strftime('%d/%m/%Y'))" t-set="period"/>"""),
        )
        assert len(messages) == 2

    def test_document_template_body_as_xml_is_checked(self, tmp_path):
        path, messages = _date_messages(
            tmp_path,
            """<odoo noupdate="1">
  <record id="doc" model="solt.document.template">
    <field name="footer_html" type="html">
      <div><span t-out="now.strftime('%d/%m/%Y %H:%M')"/></div>
    </field>
  </record>
</odoo>""",
        )
        assert [message.split(" ")[0] for message in messages] == [f"{path}:4"]

    def test_document_template_body_as_text_is_checked(self, tmp_path):
        path, messages = _date_messages(
            tmp_path,
            """<odoo noupdate="1">
  <record id="doc" model="solt.document.template">
    <field name="body_html"><![CDATA[
      <table><tr>
        <td><t t-out="object.date.strftime('%d/%m/%Y')"/></td>
        <!-- solt-hooks:disable=xml_report_fixed_date_format required-by: SAT, CFDI 4.0 schema -->
        <td t-out="object.stamp.strftime('%d/%m/%Y')"/>
      </tr></table>]]></field>
  </record>
</odoo>""",
        )
        assert [message.split(" ")[0] for message in messages] == [f"{path}:5"]

    def test_text_body_with_a_prefixed_tag_is_checked(self, tmp_path):
        # what a body pasted from Word leaves
        path, messages = _date_messages(
            tmp_path,
            """<odoo><record id="doc" model="solt.document.template">
  <field name="body_html"><![CDATA[<p>
    <o:p t-out="object.date.strftime('%d/%m/%Y')"></o:p></p>]]></field>
</record></odoo>""",
        )
        assert [message.split(" ")[0] for message in messages] == [f"{path}:3"]

    def test_attribute_set_by_an_inheriting_template_is_checked(self, tmp_path):
        path, messages = _date_messages(
            tmp_path,
            """<odoo><template id="report" inherit_id="base.report">
  <xpath expr="//span" position="attributes">
    <attribute name="t-options">{'format': 'dd/MM/yyyy'}</attribute>
    <attribute name="t-if">o.date.strftime('%d/%m/%Y')</attribute>
    <attribute name="class">date</attribute>
    <attribute name="t-out"/>
  </xpath>
</template></odoo>""",
        )
        assert [message.split(" ")[0] for message in messages] == [f"{path}:3"]

    def test_line_is_the_one_of_the_format_inside_a_tag_of_several_lines(self, tmp_path):
        path, messages = _date_messages(
            tmp_path,
            """<odoo>
  <template id="report">
    <span class="date"
          t-out="object.date"
          t-options="{
              'widget': 'date',
              'format': 'dd/MM/yyyy',
          }"
          style="color: red;"/>
  </template>
</odoo>""",
        )
        assert [message.split(" ")[0] for message in messages] == [f"{path}:7"]

    def test_line_stays_in_the_tag_when_it_has_a_namespace_and_the_format_is_escaped(self, tmp_path):
        path, messages = _date_messages(
            tmp_path,
            """<odoo xmlns:doc="http://example.com/doc">
  <p>%d/%m/%Y</p>
  <doc:date t-out="o.date.strftime('%d/&#37;m/%Y')"/>
</odoo>""",
        )
        assert [message.split(" ")[0] for message in messages] == [f"{path}:3"]


class TestReportFixedDateFormatExemption:
    DATE = """<FchEmis t-out="o.date.strftime('%Y-%m-%d')"/>"""

    @pytest.mark.parametrize("separator", ["", " ", "\n    "])
    def test_exemption_naming_who_requires_the_format_is_honoured(self, tmp_path, separator):
        comment = "<!-- solt-hooks:disable=xml_report_fixed_date_format required-by: SII, DTE schema -->"
        _path, messages = _date_messages(tmp_path, _qweb(comment + separator + self.DATE))
        assert messages == []

    @pytest.mark.parametrize("reason", ["", "required-by:", "required-by: -", "because it has always been so"])
    def test_exemption_without_who_requires_it_does_not_count(self, tmp_path, reason):
        comment = f"<!-- solt-hooks:disable=xml_report_fixed_date_format {reason} -->"
        path, messages = _date_messages(tmp_path, _qweb(comment + self.DATE))
        assert messages == [
            f'{path}:1 Fixed date format "%Y-%m-%d": the exemption must name who requires it, "required-by: <who>"'
        ]

    @pytest.mark.parametrize(
        "comment",
        [
            "<!-- solt-hooks:disable=xml_hardcoded_id required-by: SII -->",
            "<!-- required-by: SII -->",
        ],
    )
    def test_comment_that_does_not_disable_this_check_is_not_an_exemption(self, tmp_path, comment):
        _path, messages = _date_messages(tmp_path, _qweb(comment + self.DATE))
        assert len(messages) == 1
        assert "use t-field" in messages[0]

    def test_exemption_covers_only_the_element_after_it(self, tmp_path):
        comment = "<!-- solt-hooks:disable=xml_report_fixed_date_format required-by: SII, DTE schema -->"
        path, messages = _date_messages(
            tmp_path,
            _qweb(
                f"{comment}\n<div>\n{self.DATE}\n</div>\n{comment}\n{self.DATE}\n{self.DATE}\n{comment} text\n{self.DATE}"
            ),
        )
        assert [message.split(" ")[0] for message in messages] == [f"{path}:3", f"{path}:7", f"{path}:9"]


def test_report_fixed_date_format_has_the_same_severity_in_the_code_and_in_the_template():
    template = Path(__file__).parent.parent / "templates" / ".solt-hooks.yaml"
    assert DEFAULT_SEVERITY[DATE_CHECK] == Severity.WARNING
    assert yaml.safe_load(template.read_text(encoding="utf-8"))["severity"][DATE_CHECK] == Severity.WARNING
