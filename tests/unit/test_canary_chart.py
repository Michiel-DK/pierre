import importlib.util
import xml.dom.minidom
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("canary_chart", ROOT / "scripts/analysis/canary_chart.py")
cc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cc)


def test_chart_is_valid_svg_and_committed_one_is_current():
    rows = cc.load(cc.METRICS)
    svg = cc.render(rows)
    xml.dom.minidom.parseString(svg)
    assert svg.count("<rect") == len(rows)
    assert (ROOT / "canary/series.svg").read_text() == svg, "run scripts/analysis/canary_chart.py"
