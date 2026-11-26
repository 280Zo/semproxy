import json

import pytest

from semproxy.constraints import (
    ConstraintInjector,
    Measurement,
    Telemetry,
    UnitMismatchError,
    constraint_env,
    extract_telemetry,
    load_telemetry,
    render_laws,
)
from semproxy.llm import ScriptedLocal
from semproxy.schema import Constraint


def _t(used, total, used_unit="TB", total_unit="tb"):
    return Telemetry(measurements=[Measurement(name="disk_used", value=used, unit=used_unit),
                                   Measurement(name="disk_total", value=total, unit=total_unit)])


def test_inject_ratio_and_render_hides_raw(sample_frame, libs):
    cs = ConstraintInjector().inject(_t(46.0, 50.0), sample_frame)
    assert len(cs) == 1
    c = cs[0]
    assert (c.id, c.ratio, c.of, c.source_basis) == ("e1.fill", "fill", "e1", "telemetry:disk_used/disk_total")
    assert c.value == pytest.approx(0.92)
    text = render_laws(cs, sample_frame, libs["hydraulics"])
    assert "0.92" in text and "tank" in text
    assert "46" not in text and "50" not in text and "disk" not in text and "TB" not in text


def test_unit_mismatch_raises(sample_frame):
    with pytest.raises(UnitMismatchError):
        ConstraintInjector().inject(_t(46.0, 50.0, "GB", "TB"), sample_frame)


def test_no_telemetry_no_constraints(sample_frame):
    assert ConstraintInjector().inject(Telemetry(), sample_frame) == []


def test_partial_and_zero_denominator_are_skipped(sample_frame):
    partial = Telemetry(measurements=[Measurement(name="disk_used", value=1, unit="TB")])
    assert ConstraintInjector().inject(partial, sample_frame) == []
    assert ConstraintInjector().inject(_t(1.0, 0.0), sample_frame) == []


def test_duplicate_measurement_names_are_rejected(sample_frame):
    t = _t(1.0, 2.0)
    t.measurements.append(Measurement(name="disk_used", value=5, unit="TB"))
    with pytest.raises(ValueError):
        ConstraintInjector().inject(t, sample_frame)


def test_provisional_elements_can_carry_quantities(sample_frame):
    from semproxy.schema import QuantityBinding

    gauge = sample_frame.map.elements[1].model_copy(update={
        "id": "prov-1", "source": "queue", "target": "sump", "status": "provisional",
        "quantities": [QuantityBinding(ratio="fill", numerator="q_len", denominator="q_max")]})
    t = Telemetry(measurements=[Measurement(name="q_len", value=3, unit="items"), Measurement(name="q_max", value=4, unit="items")])
    cs = ConstraintInjector().inject(t, sample_frame.with_provisional(gauge))
    assert [(c.of, c.value) for c in cs] == [("prov-1", 0.75)]


def test_constraint_env_keys():
    cs = [Constraint(id="e1.fill", ratio="fill", of="e1", value=0.5, source_basis="t")]
    assert constraint_env(cs) == {"e1.fill": 0.5}


def test_render_laws_without_constraints_lists_laws(sample_frame, libs):
    text = render_laws([], sample_frame, libs["hydraulics"])
    for law in libs["hydraulics"].laws:
        assert law.text in text


def test_load_and_extract_telemetry(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"measurements": [{"name": "a", "value": 1, "unit": "s"}]}))
    assert load_telemetry(p).measurements[0].name == "a"
    m = ScriptedLocal([Telemetry(measurements=[Measurement(name="b", value=2, unit="ms")])])
    assert extract_telemetry("latency is 2 ms", m).measurements[0].value == 2
    assert "latency is 2 ms" in m.calls[0][-1].content
