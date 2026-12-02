# Schemas for the data-based TSD (APA) payments file

The smallest set of schemas needed to validate an APA TSD XBRL GL file offline
with `scripts/validate_tsd_apa.py` (xmllint, `--nonet`).

| Path | Source |
|---|---|
| `gl/2015-03-25/plt/case-apatsd/gl-cor-content-2015-03-25.xsd`, `gl-bus-content-…`, `gl-muc-content-…` | EMTA's APA TSD restrictions (`gl-*-content-2015-03-25-apatsd.xsd`, folder `APA_TSD_XSD_naidised`, https://ncfailid.emta.ee/s/TiG3ajyNdETfLK4, downloaded 2026-11-03), renamed without the `-apatsd` suffix so their relative includes resolve |
| `xbrl/2003/xbrl-instance-2003-12-31.xsd` | EMTA's `xbrl-instance-2003-12-31-apatsd.xsd` (same share) |
| `gl/2015-03-25/{cor,bus,gen,muc}/gl-*-2015-03-25.xsd` | XBRL GL 2015-03-25 taxonomy, https://www.xbrl.org/taxonomy/int/gl/2015-03-25/ (© XBRL International, see http://www.xbrl.org/legal) |
| `xbrl/2003/xbrl-linkbase-…`, `xl-…`, `xlink-…` | XBRL 2.1 base schemas, https://www.xbrl.org/2003/ |
| `gl/2015-03-25/plt/case-apatsd/gl-ext-content-2015-03-25.xsd` | Placeholder written by us: EMTA's schemas import the `gl-ext` namespace but use none of its elements, and EMTA does not publish the file |
| `gl/2015-03-25/plt/case-apatsd/apatsd-entry.xsd` | Written by us: one entry schema importing the instance, linkbase, cor, bus and muc namespaces |
| `catalog.xml` | Maps `http://www.xbrl.org/2003/…` to `xbrl/2003/` so nothing is fetched |
| `rule_categories.json` | Not a schema: EMTA's business-rule codes → black / red / blue / yellow, from `APA_TSD_arireegid_20260724.xlsx` (same share); read by `tsd_apa_corrections.py` |
| `payment_types.json` | Not a schema: EMTA's payment-type matrix `APA_TSD_valjamakseliikide maatrikstabel_20251118.xlsx` (same share, sheet "Väljamakseliigid v.a laevapere", natural-person rows), per type and A1 variant; read by `generate_tsd_apa.py`. Regenerate when EMTA publishes a new matrix |

Checked 2026-11-03: the file e-MTA accepted on 02.11.2026 and EMTA's three
example files validate; a wrong currency, a malformed date and an unknown element
are refused. When EMTA publishes new XSDs, replace the three content files and
the instance schema and rerun `scripts/test_generate_tsd_apa.py`.
